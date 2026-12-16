"""Local Edge Vision & Natural-Language Trigger Engine (BHMS v0.4 DeviceServer).

Consumes the live BHMS ``qubo/cam360`` ``video_jpeg`` stream continuously at ZERO LLM cost,
running local open-vocabulary object detection (``IDEA-Research/grounding-dino-tiny`` on
CPU or CUDA), lighting/PTZ-invariant object-displacement tracking, ambient luminance
night-vision automation (executing deterministic BHMS Programs via ``programs/run``), and
composite anomaly detection.

Exposes itself as BHMS DeviceServer ``gpu_watcher`` (mounted on the Guardian Gateway as
``vision/gpu_watcher``) so Claude or any BHMS agent can dynamically add, update, disable,
or remove natural-language observation rules and inspect real-time GPU telemetry.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import logging
import math
import os
import re
import secrets
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from pickup_evidence import DoorReferences, SamAppearance, View, valid_box
from pickup_sampling import (
    PickupWindow, RefreshSuperseded, Sample, changed, closed_preview, quiet, refresh_checkpoints,
)
from vision_models import (CATALOG, DEFAULT_LIMIT, DINO, PICKUP_MODELS, ModelStore, ModelUnavailable,
                           pipeline_digest, revisions)
from vision_profiles import DEFAULT_REFRESH_S, FRAME_LIMIT_S, FULL, PROBE_LIMIT_MS, REDUCED, select_pickup_profile

from bhms.client import Client
from bhms.server.context import Canceled, DeviceFault, Reconciled
from bhms.protocol.canonical import digest
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Policy
from bhms.server import DeviceServer, OneOf, Schema, Text

LOGGER = logging.getLogger("bhms.qubo_guardian.gpu_vision")

# Make sure venv site-packages precedes ~/.local so matched torch+torchvision cu128 loads
for _p in list(sys.path):
    if ".venv" in _p and "site-packages" in _p:
        sys.path.remove(_p)
        sys.path.insert(0, _p)
        break


GPU_WATCHER_MANUAL = """# Edge Vision & Trigger Engine (`vision/gpu_watcher`) — BHMS Agent Manual

## overview
`vision/gpu_watcher` runs local vision rules. Grounding DINO supports CPU and CUDA. The fast_cv simulator uses synthetic scene features.
Read vision_readiness for the backend, device and active pickup profile. Rules apply to the qubo/cam360 stream.

## workflows
Use list_vision_models to inspect supported task pipelines, pinned sources and the download budget.
In auto mode call prepare_vision(task="detect") for text detection or prepare_vision(task="pickup")
for detection plus mask comparison. pickup_small selects SAM Small. Check pipelineDigests and
downloadBytes. Pin expected_pipeline and cap max_download_bytes. A watcher with an active pickup
pipeline cannot switch models. Poll the operation until it completes. Inspect vision_readiness.
On CPU, inspect profileTrials for setup timings. If twoFrameOverBudget is true for the selected
profile, short gestures may expire even if fits is true. twoFrameEstimateMs estimates two detector
calls and one pair of masks, excluding queue time. A successful probe cannot guarantee coverage.
refreshAfterMs on the selected CPU profile is the interval before a quiet scene is checked again.
Check cameraFresh, pendingRules, observationGaps, streamDrops and expiredEvaluations.
To locate a pickup view, match cameraDeviceId and cameraStream to the published JPEG source.
Wait for cameraFresh and the viewId returned by the requested movement. Pass that ID as
expected_view_id to scan_latest_frame. Optional comparison_prompts run on the same JPEG.
Verify frameDigest, pose, viewId and age. A candidate view still needs operator confirmation.
Use the same expected_view_id on record_door_reference for both states and on add_rule.
A camera_view_changed gap suspends a view-bound rule. Commission a new view before relying on it.
Subscribe to vision.observation_gap for video interruptions, watcher restarts and changes to door calibration.
After a gap, check pickupConfigured and pendingRules. A fresh feed cannot recover missed activity.
Watch vision.rule_changed for edits, removal, disabling or re-enabling of an installed rule.
Check the enabled flag and ruleDigest in list_rules on each connection before relying on coverage.
streamDrops counts camera queue losses. A loss breaks an active learned pickup sequence.
framesCoalesced counts frames discarded from the bounded inference queue. motionSelections counts
changed images selected for evaluation. quietRefreshes counts redundant pickup checks skipped per rule.
yieldedRefreshes counts CPU resting checks interrupted so a changed image can be processed sooner.
doorInterruptions counts transitions out of the calibrated closed view. These are sampling diagnostics.
Even a fresh feed with no losses can miss brief events.
Subscribe to vision.evaluation_expired for a warning when inference exceeds the frame deadline.
Warnings are limited to one per minute. Read expiredEvaluations for the cumulative count since startup.
Subscribe to vision.trigger_fired and save the cursor. Require manualTest=false and match the
installed ruleDigest before acting on a detection. If the event has snapshotDigest,
call get_trigger_snapshot(trigger_id=triggerId) promptly. Read the returned blob and check
its digest against the event. Snapshots can expire before the event leaves the journal.
For pickup use two operator-labeled frames of the same door at the same camera position.
Run record_door_reference separately for state="open" and state="closed" only when the operator
has confirmed each current view. Never infer a reference label from a generic detection.
Clear the pair with state="clear". References expire at server restart.
Compile user natural-language monitoring instructions into one or more rules via `add_rule`:

1. **`rule_type = "open_vocab_detect"`** (e.g., *"when my little son is in the room alert me"*):
   - `prompts`: list of concise English noun phrases (e.g. `["a young boy", "a small child", "a toddler", "a kid"]`)
   - `min_confidence`: float (default `0.30`)
   - `min_consecutive_frames`: int debounce (default `2`, use `1` for immediate trigger)
   - `cooldown_s`: float minimum seconds between repeat triggers (default `30.0`)
   - `action_mode`: `"alert_agent"` (wakes Claude for multimodal confirmation + WhatsApp) or `"direct_notify"`

**`rule_type = "conditional_pickup"`** watches for a person lifting an object while a door stays closed.
   - Supply two ordered prompts, e.g. `["a bag", "a sofa"]`. The watcher adds person and door prompts.
   - Requires repeated positive evidence of the object on its support, then a visible lift near a person.
     Missing or conflicting door evidence resets the sequence. Review the before/after pair to confirm.

2. **`rule_type = "object_moved"`** (e.g., *"when anything in the room is moved alert me"*):
   - Automatically compares against the clean room baseline while ignoring camera PTZ motion and global lighting changes.
   - `min_change_pct`: float percent of pixels displaced (default `1.2`, range `0.3..30.0`)
   - `cooldown_s`: float (default `20.0`)
   - `action_mode`: `"alert_agent"` (attaches BEFORE/AFTER composite image so Claude sees exactly what moved!)

3. **`rule_type = "luminance_automation"`** (e.g., *"when it's night turn on night vision"*):
   - Runs **100% autonomously with ZERO LLM calls** by executing a registered BHMS Program on the Gateway (`programs/run`) to call `qubo/cam360.set_night_vision`.
   - `dark_threshold`: float 0..255 (default `55.0`), `bright_threshold`: float (default `85.0`)
   - `action_mode`: `"bhms_program"`

4. **`rule_type = "anomaly_watch"`** (e.g., *"when there is an anomaly take control, analyse the room, and WhatsApp me if important"*):
   - Combines open-vocabulary unexpected objects/people (`prompts`), sudden large displacement (`min_change_pct`), and Qubo MQTT hardware alerts.
   - `action_mode`: `"alert_agent"` (instructs Claude to acquire PTZ lease, scan the room, analyze live frames, restore PTZ home, and message WhatsApp if genuinely noteworthy).

## troubleshooting
- Call `reset_baseline()` after intentionally rearranging furniture in the room.
- Read `gpu_inference_ms`, `gpu_vram_mb`, `frames_processed`, and `triggers_fired` to verify GPU pipeline health.
"""


@dataclass
class VisionRule:
    rule_id: str
    description: str
    rule_type: str
    prompts: list[str] = field(default_factory=list)
    min_confidence: float = 0.30
    min_change_pct: float = 1.2
    dark_threshold: float = 55.0
    bright_threshold: float = 85.0
    use_clock: bool = False
    night_start_hour: int = 20
    night_end_hour: int = 6
    min_consecutive_frames: int = 2
    cooldown_s: float = 25.0
    action_mode: str = "alert_agent"  # alert_agent | bhms_program | direct_notify
    agent_action: str = ""  # Exact natural-language instruction of what the agent should do when triggered
    enabled: bool = True
    program_digest: str | None = None
    roi: list[float] | None = None  # optional [x1, y1, x2, y2] normalized 0..1
    created_at: float = field(default_factory=time.time)
    pickup_task: str | None = None
    pipeline_digest: str | None = None
    camera_view_id: str | None = None

    # Runtime tracking state
    consecutive_hits: int = 0
    last_triggered_at: float = 0.0  # wall clock for reports
    cooldown_until: float = 0.0  # monotonic, local to this run
    trigger_count: int = 0
    last_night_state: str | None = None  # "night" | "day"
    pickup: PickupTracker = field(default_factory=lambda: PickupTracker(), repr=False)

    def wire(self) -> dict[str, Any]:
        return {
            "ruleId": self.rule_id,
            "ruleDigest": digest(self.to_persisted()),
            "description": self.description,
            "ruleType": self.rule_type,
            "prompts": list(self.prompts),
            "minConfidence": self.min_confidence,
            "minChangePct": self.min_change_pct,
            "darkThreshold": self.dark_threshold,
            "brightThreshold": self.bright_threshold,
            "useClock": self.use_clock,
            "minConsecutiveFrames": self.min_consecutive_frames,
            "cooldownS": self.cooldown_s,
            "actionMode": self.action_mode,
            "agentAction": self.agent_action,
            "enabled": self.enabled,
            "programDigest": self.program_digest,
            "triggerCount": self.trigger_count,
            "lastTriggeredAt": self.last_triggered_at,
            "createdAt": self.created_at,
            **({"cameraViewId": self.camera_view_id} if self.camera_view_id else {}),
            **({"pickupTask": self.pickup_task, "pipelineDigest": self.pipeline_digest} if self.pickup_task else {}),
        }

    def to_persisted(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "description": self.description,
            "rule_type": self.rule_type,
            "prompts": list(self.prompts),
            "min_confidence": self.min_confidence,
            "min_change_pct": self.min_change_pct,
            "dark_threshold": self.dark_threshold,
            "bright_threshold": self.bright_threshold,
            "use_clock": self.use_clock,
            "night_start_hour": self.night_start_hour,
            "night_end_hour": self.night_end_hour,
            "min_consecutive_frames": self.min_consecutive_frames,
            "cooldown_s": self.cooldown_s,
            "action_mode": self.action_mode,
            "agent_action": self.agent_action,
            "enabled": self.enabled,
            "roi": self.roi,
            "created_at": self.created_at,
            **({"camera_view_id": self.camera_view_id} if self.camera_view_id else {}),
            **({"pickup_task": self.pickup_task, "pipeline_digest": self.pipeline_digest} if self.pickup_task else {}),
        }

    @classmethod
    def from_persisted(cls, data: dict[str, Any]) -> VisionRule:
        return cls(
            rule_id=str(data["rule_id"]),
            description=str(data.get("description") or ""),
            rule_type=str(data.get("rule_type") or "open_vocab_detect"),
            prompts=[str(p) for p in (data.get("prompts") or [])],
            min_confidence=float(data.get("min_confidence", 0.30)),
            min_change_pct=float(data.get("min_change_pct", 1.2)),
            dark_threshold=float(data.get("dark_threshold", 55.0)),
            bright_threshold=float(data.get("bright_threshold", 85.0)),
            use_clock=bool(data.get("use_clock", False)),
            night_start_hour=int(data.get("night_start_hour", 20)),
            night_end_hour=int(data.get("night_end_hour", 6)),
            min_consecutive_frames=int(data.get("min_consecutive_frames", 2)),
            cooldown_s=float(data.get("cooldown_s", 25.0)),
            action_mode=str(data.get("action_mode", "alert_agent")),
            agent_action=str(data.get("agent_action", "")),
            enabled=bool(data.get("enabled", True)),
            roi=data.get("roi"),
            created_at=float(data.get("created_at", time.time())),
            camera_view_id=data.get("camera_view_id"),
            pickup_task=data.get("pickup_task"), pipeline_digest=data.get("pipeline_digest"),
        )


@dataclass
class Detection:
    label: str
    score: float
    box_xyxy: tuple[float, float, float, float]  # pixel coordinates

    def wire(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "score": round(self.score, 3),
            "box": [round(c, 1) for c in self.box_xyxy],
        }


def _words(label: str) -> set[str]:
    return set(re.findall(r"\w+", label.lower())) - {"a", "an", "the"}


@dataclass
class PickupTracker:
    """One transient sequence per rule. Never carry a scene baseline through a restart."""

    anchor: tuple[Detection, Detection, Detection] | None = None
    before: Image.Image | None = None
    resting: int = 0
    lifting: int = 0
    moving_since: float = 0
    last_seen: float = 0

    def reset(self) -> None:
        self.anchor = self.before = None
        self.resting = self.lifting = 0
        self.moving_since = 0
        self.last_seen = 0

    @staticmethod
    def _stable(a: Detection, b: Detection) -> bool:
        x, y, right, bottom = a.box_xyxy
        return all(abs(old - new) <= 0.25 * extent for old, new, extent in
                   zip(a.box_xyxy, b.box_xyxy, (right-x, bottom-y, right-x, bottom-y)))

    def observe(
        self, rule: VisionRule, detections: list[Detection], image: Image.Image, now: float,
    ) -> tuple[Image.Image, list[Detection], list[Detection]] | None:
        if now - self.last_seen > FRAME_LIMIT_S or (self.before and self.before.size != image.size):
            self.reset()
        self.last_seen = now
        roles = [_words(prompt) for prompt in rule.prompts]
        if len(roles) != 2:
            return None
        targets, supports, doors, people = [], [], [], []
        for d in detections:
            if d.score < rule.min_confidence:
                continue
            words = _words(d.label)
            if "door" in words:
                # A generic "door" detection says nothing about whether it is closed.
                if words != {"closed", "door"}:
                    self.reset()
                    return None
                doors.append(d)
            elif words == roles[0]:
                targets.append(d)
            elif words == roles[1]:
                supports.append(d)
            elif words == {"person"}:
                people.append(d)

        # Without identity tracking, refuse ambiguous object, support, or door associations.
        if len(targets) != 1 or len(supports) != 1 or len(doors) != 1:
            self.reset()
            return None
        target, support, door = targets[0], supports[0], doors[0]
        x1, y1, x2, y2 = target.box_xyxy
        left, top, right, bottom = support.box_xyxy
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        on_support = left <= cx <= right and top <= y2 <= bottom
        if self.anchor is not None:
            _, old_support, old_door = self.anchor
            if not self._stable(old_support, support) or not self._stable(old_door, door):
                self.reset()
                return None
        if self.anchor is None or self._stable(self.anchor[0], target):
            if not on_support:
                self.reset()
                return None
            if self.anchor is None:
                self.anchor = target, support, door
            self.resting += 1
            self.lifting = 0
            self.moving_since = 0
            if self.resting >= rule.min_consecutive_frames:
                self.before = image
            return None

        ox, oy, rx, by = self.anchor[0].box_xyxy
        lifted = (oy + by) / 2 - cy >= 0.6 * (by - oy) and y2 < by - 0.4 * (by - oy)
        same_scale = 0.5 <= (y2 - y1) / max(by - oy, 1) <= 2
        if self.before is None or not same_scale or abs(cx - (ox + rx) / 2) > 3 * (rx - ox):
            self.reset()
            return None
        if not self.moving_since:
            self.moving_since = now
        for person in people:
            px, py, pr, pb = person.box_xyxy
            reach = (pr - px) * 0.35
            if px - reach <= cx <= pr + reach and py <= cy <= pb:
                if not lifted:
                    if cy < (oy + by) / 2 and now - self.moving_since <= FRAME_LIMIT_S:
                        self.lifting = 0
                        return None  # allow intermediate frames during a gradual lift
                    break
                self.lifting += 1
                if self.lifting >= rule.min_consecutive_frames:
                    evidence = self.before, list(self.anchor), [target, support, door, person]
                    self.reset()
                    return evidence
                return None
        self.reset()
        return None


class GroundingDinoDetector:
    """Grounding DINO open-vocabulary detector for CPU or CUDA."""

    def __init__(
        self,
        model_id: str = "IDEA-Research/grounding-dino-tiny",
        device: str | None = None,
        max_image_dim: int = 640,
        store: ModelStore | None = None,
    ) -> None:
        if model_id != CATALOG[DINO]["repo"]:
            raise ValueError("model_id must be installed in the reviewed detector catalog")
        self.store = store or ModelStore(Path.home() / ".cache/bhms/vision")
        self.model_id = model_id
        self.max_image_dim = max_image_dim
        self._device = device
        self._processor: Any = None
        self._model: Any = None
        self.loaded = False
        self.device_used = "unloaded"
        self.last_inference_ms: float = 0.0
        self.cpu_attention = "reference"
        self.vram_mb: float = 0.0
        self._lock = asyncio.Lock()

    def load_sync(self, snapshot: Path | None = None, *, optimize_cpu: bool = True) -> None:
        if self.loaded:
            return
        import torch
        from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor

        dev = self._device or ("cuda" if torch.cuda.is_available() else "cpu")
        # Preserve the host's cuDNN policy. Forcing autotuning here also
        # makes the first mask call on a new worker pay for plan selection.
        t0 = time.perf_counter()
        model_path = snapshot or self.store.prepare("detect")[DINO]
        self._processor = AutoProcessor.from_pretrained(model_path, local_files_only=True, trust_remote_code=False)
        self._model = AutoModelForZeroShotObjectDetection.from_pretrained(
            model_path, local_files_only=True, trust_remote_code=False, use_safetensors=True,
        ).to(dev).eval()
        self.device_used = dev
        if dev in ("cpu", "cuda"):
            # Initialize kernels during model setup. A door reference must still be fresh
            # when inference finishes, including the first reference on a CPU-only host.
            dummy = Image.new("RGB", (640, 360), (40, 40, 40))
            inputs = self._processor(
                images=dummy,
                text="a door.",
                return_tensors="pt",
                size={"shortest_edge": 448, "longest_edge": self.max_image_dim},
            ).to(dev)
            with torch.inference_mode(), torch.amp.autocast("cuda", dtype=torch.float16, enabled=dev == "cuda"):
                for _ in range(2 if dev == "cuda" else 1):
                    reference = self._model(**inputs)
                if dev == "cpu" and optimize_cpu:
                    from vision_cpu import enable_cpu_attention

                    if enable_cpu_attention(self._model, inputs, reference):
                        self.cpu_attention = "sdpa"
            del inputs
        if dev == "cuda":
            torch.cuda.synchronize()
            self.vram_mb = round(torch.cuda.memory_allocated() / (1024 ** 2), 1)
        self.loaded = True
        LOGGER.info("Loaded %s on %s in %.2fs (VRAM=%.1f MiB)", self.model_id, dev, time.perf_counter() - t0, self.vram_mb)

    def detect_sync(
        self,
        pil_image: Image.Image,
        prompts: list[str],
        *,
        box_threshold: float = 0.25,
        text_threshold: float = 0.25,
        max_image_dim: int | None = None,
        interrupt: threading.Event | None = None,
    ) -> list[Detection]:
        if not prompts:
            return []
        if not self.loaded:
            self.load_sync()

        import torch

        orig_w, orig_h = pil_image.size
        # Downscale large 2K/HD frames cleanly for fast low-latency GPU inference
        side = max_image_dim or self.max_image_dim
        max_side = max(orig_w, orig_h)
        if max_side > side:
            scale = side / float(max_side)
            infer_img = pil_image.resize((max(1, int(orig_w * scale)), max(1, int(orig_h * scale))), Image.Resampling.BILINEAR)
        else:
            infer_img = pil_image

        # Grounding DINO requires lowercase dot-separated phrases ending in "."
        cleaned = [p.strip().lower().rstrip(".") for p in prompts if p.strip()]
        if not cleaned:
            return []
        prompt_str = ". ".join(dict.fromkeys(cleaned)) + "."

        t0 = time.perf_counter()
        inputs = self._processor(
            images=infer_img,
            text=prompt_str,
            return_tensors="pt",
            size={"shortest_edge": min(448, side), "longest_edge": side},
        ).to(self.device_used)
        with torch.inference_mode():
            if self.device_used == "cuda":
                with torch.amp.autocast("cuda", dtype=torch.float16):
                    outputs = self._model(**inputs)
                torch.cuda.synchronize()
            elif interrupt is not None and self.device_used == "cpu":
                with refresh_checkpoints(self._model, interrupt):
                    outputs = self._model(**inputs)
            else:
                outputs = self._model(**inputs)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.last_inference_ms = round(dt_ms, 2)

        target_size = [(orig_h, orig_w)]
        processed = self._processor.post_process_grounded_object_detection(
            outputs,
            inputs.input_ids,
            threshold=box_threshold,
            text_threshold=text_threshold,
            target_sizes=target_size,
        )[0]
        if self.device_used == "cuda":
            self.vram_mb = round(torch.cuda.memory_allocated() / (1024 ** 2), 1)

        scores = processed["scores"].detach().cpu().tolist()
        boxes = processed["boxes"].detach().cpu().tolist()
        labels = processed["text_labels"] if "text_labels" in processed else (processed.get("labels") or [])
        del inputs, outputs

        _STOP_LABELS = {"", "a", "an", "the", "of", "in", "on", "at"}
        out: list[Detection] = []
        for score, box, label in zip(scores, boxes, labels):
            lbl = str(label).strip()
            if lbl.lower() in _STOP_LABELS:
                continue
            out.append(Detection(label=lbl, score=float(score), box_xyxy=(box[0], box[1], box[2], box[3])))
        return out


class FastCvHeuristicDetector:
    """Zero-download ultra-fast detector for CI/stress tests (detects high-contrast figures/objects)."""

    def __init__(self) -> None:
        self.model_id = "fast-cv-heuristic"
        self.device_used = "cpu"
        self.loaded = True
        self.last_inference_ms = 0.5
        self.vram_mb = 0.0

    def load_sync(self) -> None:
        return

    def detect_sync(
        self,
        pil_image: Image.Image,
        prompts: list[str],
        *,
        box_threshold: float = 0.25,
        text_threshold: float = 0.25,
    ) -> list[Detection]:
        t0 = time.perf_counter()
        arr = np.asarray(pil_image)
        h, w = arr.shape[:2]
        out: list[Detection] = []
        # Detect bright blue shirt region (sim child) or dark charcoal tall figure (sim adult) or orange/tan box
        r, g, b = arr[:, :, 0].astype(np.int16), arr[:, :, 1].astype(np.int16), arr[:, :, 2].astype(np.int16)
        joined = " ".join(prompts).lower()
        # The simulated room uses distinct pigments. Read the compressed pixels, never scene state.
        if "closed door" in joined or "a door" in prompts:
            for label, mask in (
                ("a bag", (r - g > 65) & (b - g > 55)),
                ("a sofa", (g - r > 65) & (g - b > 40)),
                ("a closed door", (g - b > 85) & (g - r > 10) & (r > 100)),
                ("an open door", (r - g > 65) & (g - b > 45)),
            ):
                ys, xs = np.where(mask)
                if len(xs) > 500:
                    box = float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())
                    out.append(Detection(label, 0.9, box))
        if any(k in joined for k in ("child", "boy", "son", "kid", "toddler", "person")):
            blue_shirt = (b - r > 120) & (b > 95) & (g > 50)
            ys, xs = np.where(blue_shirt)
            if len(xs) > 400:
                x1, y1, x2, y2 = float(xs.min()), float(max(0, ys.min() - 40)), float(xs.max()), float(min(h, ys.max() + 50))
                lbl = next((p for p in prompts if any(k in p.lower() for k in ("child", "boy", "son", "kid", "toddler"))), "a small child")
                out.append(Detection(label=lbl, score=0.88, box_xyxy=(x1, y1, x2, y2)))
        if any(k in joined for k in ("person", "intruder", "adult", "man")):
            # Check left-side dark adult torso in sim room
            roi = arr[100:310, 80:200]
            dark_torso = (roi[:, :, 0] < 75) & (roi[:, :, 1] < 75) & (roi[:, :, 2] < 85)
            if int(dark_torso.sum()) > 2200:
                out.append(Detection(label="a person", score=0.82, box_xyxy=(95.0, 85.0, 185.0, 315.0)))
        if any(k in joined for k in ("box", "package", "anomaly", "object")):
            roi_b = arr[210:300, 460:560]
            tan_box = (roi_b[:, :, 0].astype(np.int16) - roi_b[:, :, 2].astype(np.int16) > 55) & (roi_b[:, :, 0] > 110)
            if int(tan_box.sum()) > 900:
                out.append(Detection(label="a package", score=0.79, box_xyxy=(475.0, 220.0, 545.0, 290.0)))
        self.last_inference_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return [d for d in out if d.score >= box_threshold]


def compute_displacement(
    baseline_rgb: np.ndarray,
    current_rgb: np.ndarray,
    *,
    roi: list[float] | None = None,
) -> tuple[float, list[tuple[int, int, int, int]]]:
    """Lighting-normalized structural foreground displacement between baseline and current RGB frames.

    Returns ``(changed_area_pct, list_of_bounding_boxes_xyxy)``.
    Normalizing per-frame luminance mean & std suppresses global lamp/cloud brightness changes
    while sharply isolating physically moved or newly added/removed objects!
    """
    h, w = current_rgb.shape[:2]
    if baseline_rgb.shape[:2] != (h, w):
        baseline_rgb = cv2.resize(baseline_rgb, (w, h), interpolation=cv2.INTER_AREA)

    g1 = cv2.cvtColor(baseline_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    g2 = cv2.cvtColor(current_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)

    if roi and len(roi) == 4:
        x1, y1 = max(0, int(roi[0] * w)), max(0, int(roi[1] * h))
        x2, y2 = min(w, int(roi[2] * w)), min(h, int(roi[3] * h))
        g1 = g1[y1:y2, x1:x2]
        g2 = g2[y1:y2, x1:x2]
        off_x, off_y = x1, y1
    else:
        off_x, off_y = 0, 0

    # Zero-mean / unit-std illumination normalization (immune to uniform room dimming/brightening!)
    g1n = (g1 - g1.mean()) / (g1.std() + 6.0)
    g2n = (g2 - g2.mean()) / (g2.std() + 6.0)

    diff = np.abs(g1n - g2n)
    diff = cv2.GaussianBlur(diff, (7, 7), 0)
    mask = (diff > 0.95).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    total_px = max(1, mask.shape[0] * mask.shape[1])
    changed_pct = (float(np.count_nonzero(mask)) / float(total_px)) * 100.0

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes: list[tuple[int, int, int, int]] = []
    min_box_area = max(150, int(total_px * 0.0015))
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < min_box_area:
            continue
        bx, by, bw, bh = cv2.boundingRect(cnt)
        boxes.append((bx + off_x, by + off_y, bx + bw + off_x, by + bh + off_y))
    boxes.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
    return round(changed_pct, 2), boxes[:8]


def annotate_trigger_image(
    current_img: Image.Image,
    *,
    detections: list[Detection] | None = None,
    displacement_boxes: list[tuple[int, int, int, int]] | None = None,
    baseline_img: Image.Image | None = None,
    banner: str = "",
) -> bytes:
    """Render annotated JPEG (with side-by-side BEFORE/AFTER panel if baseline_img is given)."""
    cur = current_img.copy()
    draw = ImageDraw.Draw(cur)
    for det in detections or []:
        x1, y1, x2, y2 = det.box_xyxy
        draw.rectangle([x1, y1, x2, y2], outline=(255, 65, 54), width=3)
        tag = f"{det.label} ({det.score:.2f})"
        tag_w = min(cur.width - 4, len(tag) * 7 + 10)
        tag_x = max(2, min(cur.width - tag_w - 2, x1))
        # Place label cleanly inside frame bounds (avoid top HUD & bottom edge clipping!)
        tag_y = y1 - 20 if y1 >= 34 else min(cur.height - 22, y1 + 4)
        tag_y = max(26 if not banner else 24, min(cur.height - 22, tag_y))
        draw.rectangle([tag_x, tag_y, tag_x + tag_w, tag_y + 18], fill=(220, 38, 38))
        draw.text((tag_x + 4, tag_y + 2), tag, fill=(255, 255, 255))
    for bx1, by1, bx2, by2 in displacement_boxes or []:
        draw.rectangle([bx1, by1, bx2, by2], outline=(0, 220, 255), width=3)
    if banner:
        draw.rectangle([0, 0, cur.width, 22], fill=(20, 24, 34))
        draw.text((6, 4), banner[:95], fill=(255, 230, 120))

    if baseline_img is not None:
        base = baseline_img.resize(cur.size, Image.Resampling.BILINEAR).copy()
        bdraw = ImageDraw.Draw(base)
        bdraw.rectangle([0, 0, base.width, 22], fill=(20, 24, 34))
        bdraw.text((6, 4), "BEFORE (Baseline)", fill=(160, 230, 180))
        combined = Image.new("RGB", (base.width + cur.width, cur.height))
        combined.paste(base, (0, 0))
        combined.paste(cur, (base.width, 0))
        out_img = combined
    else:
        out_img = cur

    buf = io.BytesIO()
    out_img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


TriggerHandler = Callable[[dict[str, Any]], Awaitable[None] | None]


def _prompt_matches_label(rule_prompts: list[str], detected_label: str) -> bool:
    """Match Grounding DINO output phrase against a rule's natural-language prompt list."""
    det = detected_label.lower().strip()
    if not det:
        return False
    det_words = set(det.replace(".", " ").split()) - {"a", "an", "the", "of"}
    for p in rule_prompts:
        pl = p.lower().strip().rstrip(".")
        if pl in det or det in pl:
            return True
        p_words = set(pl.split()) - {"a", "an", "the", "of"}
        if p_words and (p_words & det_words):
            return True
    return False


class GpuVisionEngineServer:
    """BHMS v0.4 DeviceServer (`gpu_watcher`) running continuous vision triggers over a BHMS camera stream."""

    def __init__(
        self,
        captures_dir: Path,
        *,
        backend: str = "grounding_dino_cuda",  # "auto" | "grounding_dino_cuda" | "fast_cv"
        model_id: str = "IDEA-Research/grounding-dino-tiny",
        camera_device_id: str = "qubo/cam360",
        camera_stream: str = "video_jpeg",
        on_trigger: TriggerHandler | None = None,
        policy: Policy | None = None,
        motion_gate: bool = False,
        heartbeat_s: float = 5.0,
        rules_path: Path | None = None,
        allow_model_downloads: bool = False,
        model_budget_bytes: int = DEFAULT_LIMIT,
        pickup_profile: str = "auto",
        simulated_input: bool = False,
    ) -> None:
        self.captures_dir = Path(captures_dir)
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        self.rules_path = Path(rules_path) if rules_path is not None else (self.captures_dir.parent / "rules.json")
        self.backend = backend
        self.simulated_input = simulated_input
        self.camera_device_id = camera_device_id
        self.camera_stream = camera_stream
        self._on_trigger = on_trigger
        self.motion_gate = motion_gate
        self.heartbeat_s = heartbeat_s

        if backend not in ("fast_cv", "grounding_dino_cuda", "auto"):
            raise ValueError("unsupported detector backend")
        self.store = ModelStore(self.captures_dir.parent / "models", downloads=allow_model_downloads,
                                limit=model_budget_bytes)
        self.detector: GroundingDinoDetector | FastCvHeuristicDetector = (
            FastCvHeuristicDetector() if backend == "fast_cv" else GroundingDinoDetector(model_id=model_id, store=self.store)
        )
        self.appearance: SamAppearance | None = None
        self._pickup_task: str | None = None
        if pickup_profile not in ("auto", "full"):
            raise ValueError("pickup profile must be auto or full")
        self._profile_policy = pickup_profile
        self._profile = FULL
        self._profile_trials: list[dict] = []
        self._refresh_after_s = DEFAULT_REFRESH_S
        self.door = DoorReferences()
        self._reference_views: dict[str, str | None] = {}
        self._recovering = False
        self._view_version = 0
        self._latest_at = 0.0
        self._last_decoded_at: float | None = None
        self._stream_drops = 0
        self._received_decoded_at: float | None = None
        self._frames_received = 0
        self._window = PickupWindow()
        self._door_interruptions = 0
        self._pickup_epoch = 0
        self._quiet_refreshes = 0
        self._yielded_refreshes = 0
        self._rest_refresh: tuple[float, threading.Event] | None = None
        self._observation_gaps = 0
        self._interrupted = False
        self._last_gap_reason: str | None = None
        self._last_door_state = "unknown"
        self._setup_error: str | None = None
        self.rules: dict[str, VisionRule] = {}
        self.triggers: deque[dict[str, Any]] = deque(maxlen=100)
        self._snapshots: deque[tuple[str, str, dict]] = deque(maxlen=100)
        self.frames_processed: int = 0
        self.triggers_fired: int = 0
        self.autonomous_program_runs: int = 0
        self.last_luma: float = 128.0
        self._luma_ema: float | None = None
        self._baseline_rgb: np.ndarray | None = None
        self._baseline_img: Image.Image | None = None
        self._baseline_ptz: tuple[float, float] | None = None
        self._seen_view_id: str | None = None
        self._ptz_settle_until: float = 0.0
        self._prev_gray_small: np.ndarray | None = None
        self._last_dino_at: float = 0.0
        self._latest_frame_jpeg: bytes | None = None
        self._latest_frame_meta: dict[str, Any] = {}
        self._reference_age_ms: float | None = None
        self._expired_references = 0
        self._expired_evaluations = 0
        self._next_expiry_warning = 0.0
        self.latest_detections: list[Detection] = []
        self.latest_displacement_boxes: list[tuple[int, int, int, int]] = []
        self.latest_changed_pct: float = 0.0
        self._running: bool = False
        self._stop_event = asyncio.Event()
        self._stream_task: asyncio.Task[None] | None = None
        self._mqtt_task: asyncio.Task[None] | None = None
        self._gw_client: Client | None = None
        self._night_program_digest: str | None = None
        self._infer_lock = asyncio.Lock()
        self._on_rules_changed: Callable[[list[dict[str, Any]]], Any] | None = None

        self.server = DeviceServer(
            "gpu-vision-watcher-server",
            version="0.4.0",
            title="BHMS Edge Vision & Trigger Server",
            state_dir=self.captures_dir.parent / "vision_state",
            policy=policy,
        )
        self.device = self._build_device()

    def _pending(self, rule: VisionRule) -> str | None:
        if rule.camera_view_id:
            if rule.camera_view_id != self._seen_view_id:
                return "commissioned camera view"
            if self.backend != "fast_cv" and not self._labels_match(rule.camera_view_id):
                return "door labels for commissioned view"
        if rule.pickup_task and (rule.pickup_task != self._pickup_task
                                 or rule.pipeline_digest != pipeline_digest(rule.pickup_task)):
            return "commissioned pickup pipeline"
        if self.backend == "fast_cv":
            return None
        if rule.rule_type in ("open_vocab_detect", "anomaly_watch") and not self.detector.loaded:
            return "detector"
        if rule.rule_type == "conditional_pickup":
            if self.appearance is None:
                return "pickup models"
            if not self.door.ready:
                return "door labels"
        return None

    def readiness(self) -> dict[str, Any]:
        fresh = self._fresh()
        return {"backend": self.backend, "device": self.detector.device_used, "detectorLoaded": self.detector.loaded,
                "setupError": self._setup_error,
                "pendingRules": {r.rule_id: reason for r in self.rules.values() if r.enabled
                                 and (reason := self._pending(r))},
                "segmentationLoaded": self.appearance is not None,
                "activePickupTask": self._pickup_task,
                "storedPickupDigests": sorted({
                    (rule.pipeline_digest or "") if rule.pickup_task else pipeline_digest("pickup")
                    for rule in self.rules.values() if rule.rule_type == "conditional_pickup"
                }),
                "pipelineDigest": pipeline_digest(self._pickup_task) if self._pickup_task else None,
                "activeModels": (revisions(self._pickup_task or "detect")
                                 if self.detector.loaded and self.backend != "fast_cv" else {}),
                "pickupProfile": self._profile.wire() if self.appearance is not None else None,
                "profileTrials": self._profile_trials,
                "lastReferenceAgeMs": self._reference_age_ms,
                "expiredReferences": self._expired_references,
                "expiredEvaluations": self._expired_evaluations,
                "streamDrops": self._stream_drops, "observationGaps": self._observation_gaps,
                "framesReceived": self._frames_received, "framesCoalesced": self._window.coalesced,
                "motionSelections": self._window.selected, "doorInterruptions": self._door_interruptions,
                "quietRefreshes": self._quiet_refreshes, "yieldedRefreshes": self._yielded_refreshes,
                "observationInterrupted": self._interrupted, "lastGapReason": self._last_gap_reason,
                "lastDetectorMs": self.detector.last_inference_ms,
                "cpuAttention": getattr(self.detector, "cpu_attention", None) if self.detector.device_used == "cpu" else None,
                "cameraDeviceId": self.camera_device_id, "cameraStream": self.camera_stream,
                "viewId": self._latest_frame_meta.get("viewId") if fresh else None,
                "references": sorted(self.door.views), "cameraFresh": fresh,
                "lastDoorState": self._last_door_state if fresh else "unknown",
                "pickupConfigured": self.backend == "fast_cv" or (self.appearance is not None and self.door.ready)}

    def _reset_sequences(self) -> None:
        self._pickup_epoch += 1
        self._window.clear()
        self._view_version += 1
        self._last_door_state = "unknown"
        for rule in self.rules.values():
            rule.pickup.reset()
            rule.consecutive_hits = 0

    async def _forget_scene(self) -> None:
        self._baseline_img = self._baseline_rgb = None
        self._latest_frame_jpeg = None
        self._luma_ema = None
        self._prev_gray_small = None
        self.latest_detections = []
        self.latest_displacement_boxes = []
        self._reset_sequences()
        await self.device.publish("last_luma", None, quality="unknown")

    async def _observation_gap(self, reason: str) -> None:
        self._window.clear()
        if self._interrupted:
            return
        self._interrupted = True
        await self._forget_scene()
        self._report_gap(reason)

    def _report_gap(self, reason: str) -> None:
        self._observation_gaps += 1
        self._last_gap_reason = reason
        self.device.emit(
            "vision.observation_gap", severity="warning",
            message="Video evidence was interrupted. Activity may have been missed.",
            data={"reason": reason, "observationGaps": self._observation_gaps, "streamDrops": self._stream_drops},
        )

    async def _prepare(self, task: str, cancelled: asyncio.Event | None = None, *,
                       max_download_bytes: int | None = None) -> None:
        if not isinstance(self.detector, GroundingDinoDetector):
            raise ModelUnavailable("the fast_cv simulator cannot activate learned models")

        def check_cancel() -> None:
            if cancelled is not None and cancelled.is_set():
                raise Canceled(effect="unverified", detail="Activation canceled. Staged model files may remain cached.")

        async with self._infer_lock:
            check_cancel()
            mask = PICKUP_MODELS.get(task)
            if mask:
                if self._pickup_task and self._pickup_task != task:
                    raise ModelUnavailable("another pickup pipeline is active")
                for rule in self.rules.values():
                    if rule.rule_type == "conditional_pickup" and (
                            (rule.pickup_task or "pickup") != task or
                            (rule.pickup_task and rule.pipeline_digest != pipeline_digest(task))):
                        raise ModelUnavailable("stored rule requires a different pickup pipeline")
            options = {} if max_download_bytes is None else {"max_download_bytes": max_download_bytes}
            paths = await asyncio.to_thread(self.store.prepare, task, **options)
            check_cancel()
            # Native inference and file staging cannot be interrupted mid-call. Keep new
            # models private until the whole request is ready and still authorized.
            detector = self.detector
            if not detector.loaded:
                detector = GroundingDinoDetector(detector.model_id, detector._device, detector.max_image_dim, self.store)
                await asyncio.to_thread(detector.load_sync, paths[DINO])
                check_cancel()
            if mask and self.appearance is None:
                if detector.device_used == "cpu" and self._profile_policy == "auto":
                    profile, masks, trials = await asyncio.to_thread(
                        select_pickup_profile, detector.detect_sync, paths[mask],
                    )
                    check_cancel()
                    self._profile_trials = trials
                    if profile is None or masks is None:
                        raise ModelUnavailable(
                            f"No CPU pickup profile met the {PROBE_LIMIT_MS:.0f} ms setup budget. "
                            "Check vision_readiness.profileTrials and reduce compute load before retrying."
                        )
                    if trials and "refreshAfterMs" in trials[-1]:
                        self._refresh_after_s = trials[-1]["refreshAfterMs"] / 1000
                else:
                    profile = FULL
                    masks = await asyncio.to_thread(SamAppearance, paths[mask], detector.device_used)
                    check_cancel()
                self._profile, self.appearance, self._pickup_task = profile, masks, task
                self._reset_sequences()
            self.detector = detector

    def _pose(self) -> tuple[float, float]:
        return float(self._latest_frame_meta["panDeg"]), float(self._latest_frame_meta["tiltDeg"])

    def _fresh(self) -> bool:
        meta = self._latest_frame_meta
        return bool(self._latest_frame_jpeg and time.monotonic() - self._latest_at < FRAME_LIMIT_S
                    and "panDeg" in meta and "tiltDeg" in meta and not meta.get("ptzMoving")
                    and not meta.get("privacyEnabled") and time.monotonic() >= self._ptz_settle_until)

    def _labels_match(self, view_id: str) -> bool:
        return self.door.ready and all(self._reference_views.get(s) == view_id for s in ("open", "closed"))

    def _calibration_changed(self, was_ready: bool) -> None:
        self._reset_sequences()
        # A healthy stream can continue indefinitely without any pickup evaluations.
        # Warn once when an in-use pair is lost or replaced. Recording a missing
        # label is recovery, and cannot establish that a lift was observed.
        if was_ready and self.backend != "fast_cv" and any(
            r.enabled and r.rule_type == "conditional_pickup" for r in self.rules.values()
        ):
            self._report_gap("door_calibration_changed" if self.door.ready else "door_calibration_cleared")

    async def _record_reference(self, state: str, ctx: Any, expected_view_id: str = "") -> str:
        if state == "clear":
            if expected_view_id:
                raise ValueError("clearing labels does not use a camera view")
            was_ready = self.door.ready
            self.door = DoorReferences()
            self._reference_views.clear()
            self._calibration_changed(was_ready)
            return ""
        if self.appearance is None:
            raise ValueError("prepare the pickup models before recording references")
        async with self._infer_lock:
            frame = self._latest_frame_jpeg
            if not self._fresh() or not frame:
                raise ValueError("no fresh stationary camera view")
            view_id = self._latest_frame_meta.get("viewId")
            if expected_view_id and view_id != expected_view_id:
                raise ValueError("camera view does not match the requested move")
            if expected_view_id and any(key != state and self._reference_views.get(key) != view_id
                                        for key in self.door.views):
                raise ValueError("Clear door labels from the previous camera view before labeling this one")
            pose, version, acquired = self._pose(), self._view_version, self._latest_at
            with Image.open(io.BytesIO(frame)) as im:
                image = im.convert("RGB")
            candidates = await asyncio.to_thread(self.detector.detect_sync, image, ["a door"],
                                                 box_threshold=0.5, text_threshold=0.25,
                                                 max_image_dim=self._profile.reference)
            # New arrivals can keep the stream fresh while this particular image expires.
            age = time.monotonic() - acquired
            self._reference_age_ms = round(age * 1000, 1)
            if ctx.cancelled.is_set():
                raise ValueError("door calibration was canceled")
            if version != self._view_version:
                raise ValueError("camera view changed during door calibration")
            if age >= FRAME_LIMIT_S:
                self._expired_references += 1
                raise ValueError(f"door reference expired during inference (frame age {age:.2f} s, limit 3 s). "
                                 "Check compute load before labeling a new frame.")
            if not self._fresh() or pose != self._pose() or view_id != self._latest_frame_meta.get("viewId"):
                raise ValueError("camera view changed during door calibration")
            doors = [d for d in candidates if _words(d.label) == {"door"}]
            if len(doors) != 1:
                raise ValueError("the reference must show one unambiguous door")
            was_ready = self.door.ready
            self.door.record(state, View.sample(image, pose, doors[0].box_xyxy))
            self._reference_views[state] = view_id
            self._calibration_changed(was_ready)
            return hashlib.sha256(frame).hexdigest()

    def _build_device(self) -> Any:
        dev = self.server.device(
            "gpu_watcher",
            name="Edge Vision & Trigger Server",
            description=(
                "Evaluates local detection, displacement and luminance rules on BHMS camera streams. "
                "Read vision_readiness for the runtime and active pickup configuration."
            ),
            capabilities=["bhms.vision.trigger-engine"],
            resources=["gpu_watcher/rules", "gpu_watcher/gpu"],
        )
        dev.set_manual(GPU_WATCHER_MANUAL)
        dev.event(
            "vision.trigger_fired",
            data=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["triggerId", "ruleId", "ruleType", "actionMode", "summary", "snapshotPath"],
                "properties": {
                    "triggerId": {"type": "string"},
                    "ruleId": {"type": "string"},
                    "ruleDigest": {"type": "string"},
                    "manualTest": {"type": "boolean"},
                    "pipelineDigest": {"type": "string"},
                    "ruleType": {"type": "string"},
                    "actionMode": {"type": "string"},
                    "summary": {"type": "string"},
                    "snapshotPath": {"type": "string"},
                    "snapshotDigest": {"type": "string"},
                },
            }),
            description="Fired by local vision/displacement/luminance watcher when a user rule matches.",
        )
        dev.event(
            "vision.rule_changed",
            data=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["ruleId", "change", "previousDigest"],
                "properties": {
                    "ruleId": {"type": "string"},
                    "change": {"type": "string", "enum": ["removed", "replaced", "disabled", "enabled"]},
                    "previousDigest": {"type": "string"},
                    "ruleDigest": {"type": "string"},
                },
            }),
            description="An existing rule changed. Check list_rules for the current enabled state and digest.",
        )
        dev.event(
            "vision.observation_gap",
            data=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["reason", "observationGaps", "streamDrops"],
                "properties": {
                    "reason": {"type": "string"},
                    "observationGaps": {"type": "integer", "x-bhms-unit": "1"},
                    "streamDrops": {"type": "integer", "x-bhms-unit": "1"},
                },
            }),
            description="One warning per interruption until another valid video sample arrives.",
        )
        dev.event(
            "vision.evaluation_expired",
            data=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["expiredEvaluations", "frameAgeMs", "frameLimitMs"],
                "properties": {
                    "expiredEvaluations": {"type": "integer", "x-bhms-unit": "1"},
                    "frameAgeMs": {"type": "number", "x-bhms-unit": "ms"},
                    "frameLimitMs": {"type": "integer", "x-bhms-unit": "ms"},
                },
            }),
            description="A live evaluation exceeded the frame deadline. At most one warning per minute.",
        )

        @dev.property(evidence="reported", description="Local models, labeled reference states and pickup readiness as JSON.")
        def vision_readiness() -> str:
            return json.dumps(self.readiness())

        @dev.action(effect="none", idempotency="idempotent", max_duration_ms=2000,
                    description="Inspect the local model catalog with tasks, sources, revisions, sizes and download policy.",
                    output={"catalogJson": str})
        async def list_vision_models(ctx: Any) -> dict[str, Any]:
            catalog = self.store.catalog()
            catalog["pickup"] = {"policy": self._profile_policy, "frameLimitMs": int(FRAME_LIMIT_S * 1000),
                                 "cpuProbeLimitMs": int(PROBE_LIMIT_MS),
                                 "profiles": [FULL.wire(), REDUCED.wire()]}
            return {"catalogJson": json.dumps(catalog)}

        @dev.action(effect="reversible", idempotency="absolute", max_duration_ms=240_000, cancel="supported",
                    resources=["gpu_watcher/gpu"], output={"modelsJson": str, "device": str},
                    description="Verify and load the operator-approved models for detect or pickup. May download files.")
        async def prepare_vision(
            ctx: Any,
            task: OneOf("detect", "pickup", "pickup_small"),
            expected_pipeline: Text(min_length=0, max_length=71) = "",
            max_download_bytes: Schema({"type": "integer", "minimum": 0, "x-bhms-unit": "1"}) = DEFAULT_LIMIT,
        ) -> dict[str, Any]:
            if expected_pipeline and expected_pipeline != pipeline_digest(task):
                raise DeviceFault("pipeline changed since inspection", code="PRECONDITION_FAILED",
                                  proof="no setup attempted", effect="none")
            try:
                await self._prepare(task, ctx.cancelled, max_download_bytes=max_download_bytes)
            except (ModelUnavailable, OSError, RuntimeError, ImportError, ValueError) as exc:
                msg = str(exc) if isinstance(exc, ModelUnavailable) else type(exc).__name__
                self._setup_error = msg
                raise DeviceFault(f"Model setup failed: {msg}", hint="Check model files, disk and compute availability") from exc
            self._setup_error = None
            result = {"modelsJson": json.dumps(revisions(task)),
                      "device": self.detector.device_used}
            # A durable receipt commits local activation. A process crash may leave staged files
            # behind without a committed activation. Never infer completion from the files alone.
            self.server.store.meta_set("vision:activation", json.dumps({"operation": ctx.operation_id,
                                                                         "result": result}), barrier=True)
            return result

        @dev.reconcile
        async def reconcile(op: dict[str, Any]) -> Reconciled | None:
            if not self._recovering or op.get("action") != "prepare_vision":
                return None
            receipt = json.loads(self.server.store.meta_get("vision:activation") or "{}")
            if receipt.get("operation") == op["operationId"]:
                return Reconciled("completed", "durable activation receipt for this operation", result=receipt["result"])
            return Reconciled("failed", "worker restarted without committing model activation",
                              message="Setup interrupted. Verified model files may remain cached.",
                              effect="unverified", may_have_acted=True)

        @dev.action(effect="reversible", idempotency="relative", max_duration_ms=10000,
                    resources=["gpu_watcher/gpu", "gpu_watcher/rules"],
                    description="Label the current stationary door view after operator confirmation, or clear both labels.",
                    output={"ready": bool, "frameSha256": str})
        async def record_door_reference(ctx: Any, state: OneOf("open", "closed", "clear"),
                                        expected_view_id: Text(min_length=0, max_length=64) = "") -> dict[str, Any]:
            try:
                digest = await self._record_reference(state, ctx, expected_view_id)
            except ValueError as exc:
                raise DeviceFault(str(exc), effect="none", proof="reference not installed",
                                  code="PRECONDITION_FAILED") from exc
            return {"ready": self.door.ready, "frameSha256": digest}

        @dev.property(evidence="measured", description="True when stream consumer loop is actively watching frames.")
        def engine_running() -> bool:
            return self._running

        @dev.property(evidence="reported", description="Active local vision model identifier.")
        def model_name() -> str:
            return self.detector.model_id

        @dev.property(evidence="reported", description="Compute device executing inference ('cuda', 'cpu' or 'unloaded').")
        def device_type() -> str:
            return self.detector.device_used

        @dev.property(unit="ms", evidence="measured", description="Most recent detector inference latency in ms.")
        def gpu_inference_ms() -> float:
            return float(self.detector.last_inference_ms)

        @dev.property(unit="1", evidence="measured", description="Allocated GPU VRAM in MiB.")
        def gpu_vram_mb() -> float:
            return float(self.detector.vram_mb)

        @dev.property(unit="1", evidence="measured", description="Total live camera frames evaluated by the vision server.")
        def frames_processed() -> int:
            return self.frames_processed

        @dev.property(unit="1", evidence="reported", description="Number of currently enabled observation rules.")
        def active_rules_count() -> int:
            return sum(1 for r in self.rules.values() if r.enabled)

        @dev.property(unit="1", evidence="measured", description="Total trigger events fired across all rules.")
        def triggers_fired() -> int:
            return self.triggers_fired

        @dev.property(unit="1", evidence="measured", description="Zero-LLM-cost autonomous BHMS Program executions.")
        def autonomous_program_runs() -> int:
            return self.autonomous_program_runs

        dev.property(name="last_luma", schema=float, unit="1", validity_ms=int(FRAME_LIMIT_S * 1000),
                     evidence="simulated" if self.simulated_input else "estimated",
                     description="Smoothed luminance from decoded images (0..255). Check quality and ageMs.")

        @dev.property(evidence="reported", description="True once a clean room baseline image has been captured.")
        def baseline_captured() -> bool:
            return self._baseline_rgb is not None

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=5000,
            resources=["gpu_watcher/rules"],
            description=(
                "Register or update a local rule. Set create_only to reject an occupied rule ID. "
                "For conditional_pickup, supply [object, support] prompts. It also requires a closed door and a person."
            ),
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["ruleId", "ruleType", "actionMode", "activeRulesCount"],
                "properties": {
                    "ruleId": {"type": "string"},
                    "ruleType": {"type": "string"},
                    "actionMode": {"type": "string"},
                    "ruleDigest": {"type": "string"},
                    "activeRulesCount": {"type": "integer", "x-bhms-unit": "1"},
                },
            }),
        )
        async def add_rule(
            ctx: Any,
            rule_id: Text(min_length=1, max_length=64),  # type: ignore[valid-type]
            description: Text(min_length=1, max_length=300),  # type: ignore[valid-type]
            rule_type: OneOf("open_vocab_detect", "object_moved", "luminance_automation", "anomaly_watch", "conditional_pickup"),  # type: ignore[valid-type]
            prompts: Schema({"type": "array", "items": {"type": "string"}, "maxItems": 16}) = (),  # type: ignore[valid-type]
            min_confidence: Schema({"type": "number", "minimum": 0.05, "maximum": 0.99, "x-bhms-unit": "1"}) = 0.30,  # type: ignore[valid-type]
            min_change_pct: Schema({"type": "number", "minimum": 0.2, "maximum": 40.0, "x-bhms-unit": "%"}) = 1.2,  # type: ignore[valid-type]
            dark_threshold: Schema({"type": "number", "minimum": 5.0, "maximum": 200.0, "x-bhms-unit": "1"}) = 55.0,  # type: ignore[valid-type]
            bright_threshold: Schema({"type": "number", "minimum": 10.0, "maximum": 240.0, "x-bhms-unit": "1"}) = 85.0,  # type: ignore[valid-type]
            min_consecutive_frames: Schema({"type": "integer", "minimum": 1, "maximum": 20, "x-bhms-unit": "1"}) = 2,  # type: ignore[valid-type]
            cooldown_s: Schema({"type": "number", "minimum": 0.5, "maximum": 3600.0, "x-bhms-unit": "s"}) = 25.0,  # type: ignore[valid-type]
            action_mode: OneOf("alert_agent", "bhms_program", "direct_notify") = "alert_agent",  # type: ignore[valid-type]
            agent_action: Text(min_length=0, max_length=1000) = "",  # type: ignore[valid-type]
            use_clock: bool = False,
            create_only: bool = False,
            expected_pipeline: Text(min_length=0, max_length=71) = "",
            expected_view_id: Text(min_length=0, max_length=64) = "",
        ) -> dict[str, Any]:
            if expected_view_id and (rule_type != "conditional_pickup" or not self._fresh()
                                     or self._latest_frame_meta.get("viewId") != expected_view_id
                                     or self._seen_view_id != expected_view_id
                                     or (self.backend != "fast_cv" and not self._labels_match(expected_view_id))):
                raise DeviceFault("Camera or labels do not match the surveyed view", code="PRECONDITION_FAILED",
                                  proof="rule was not installed", effect="none")
            if create_only and rule_id in self.rules:
                raise DeviceFault("rule ID already in use", code="PRECONDITION_FAILED",
                                  proof="original rule retained", effect="none")
            rule = VisionRule(
                rule_id=rule_id,
                description=description,
                rule_type=rule_type,
                camera_view_id=expected_view_id or None,
                prompts=[str(p).strip() for p in (prompts or []) if str(p).strip()],
                min_confidence=float(min_confidence),
                min_change_pct=float(min_change_pct),
                dark_threshold=float(dark_threshold),
                bright_threshold=float(bright_threshold),
                min_consecutive_frames=int(min_consecutive_frames),
                cooldown_s=float(cooldown_s),
                action_mode=action_mode,
                agent_action=str(agent_action or "").strip(),
                use_clock=bool(use_clock),
                program_digest=self._night_program_digest if rule_type == "luminance_automation" else None,
            )
            if expected_pipeline and (rule_type != "conditional_pickup" or not self._pickup_task
                                      or pipeline_digest(self._pickup_task) != expected_pipeline):
                raise DeviceFault("commissioned pipeline is not active", code="PRECONDITION_FAILED",
                                  proof="rule was not installed", effect="none")
            if rule_type == "conditional_pickup":
                if self._pickup_task:
                    rule.pickup_task = self._pickup_task
                    rule.pipeline_digest = pipeline_digest(self._pickup_task)
                if self.backend != "fast_cv":
                    rule.min_confidence = max(0.50, rule.min_confidence)
                roles = [_words(p) for p in rule.prompts]
                if len(roles) != 2 or not all(roles) or roles[0] == roles[1] or any(
                    words & {"door", "person"} for words in roles
                ):
                    raise BhmsError("INVALID_ARGUMENT", "provide two distinct prompts [object, support]", field="prompts")
            if rule_type == "conditional_pickup" and not self.readiness()["pickupConfigured"]:
                raise DeviceFault("prepare pickup models and label both door states first", code="PRECONDITION_FAILED",
                                  proof="rule was not installed", effect="none")
            if rule_type in ("open_vocab_detect", "anomaly_watch") and not self.detector.loaded:
                raise DeviceFault("prepare detector first", code="PRECONDITION_FAILED",
                                  proof="rule was not installed", effect="none")
            self._persist_rules({**self.rules, rule_id: rule})
            return {
                "ruleId": rule.rule_id,
                "ruleType": rule.rule_type,
                "actionMode": rule.action_mode,
                "ruleDigest": digest(rule.to_persisted()),
                "activeRulesCount": sum(1 for r in self.rules.values() if r.enabled),
            }

        @dev.action(
            effect="reversible", idempotency="idempotent", max_duration_ms=2000,
            resources=["gpu_watcher/rules"],
            description="Remove a registered observation rule by rule_id.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["removed", "ruleId"],
                "properties": {"removed": {"type": "boolean"}, "ruleId": {"type": "string"}},
            }),
        )
        async def remove_rule(ctx: Any, rule_id: Text(min_length=1, max_length=64)) -> dict[str, Any]:  # type: ignore[valid-type]
            removed = rule_id in self.rules
            if removed:
                self._persist_rules({key: rule for key, rule in self.rules.items() if key != rule_id})
            return {"removed": removed, "ruleId": rule_id}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=2000,
            resources=["gpu_watcher/rules"],
            description="Enable or disable an existing rule without deleting it.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["ruleId", "enabled"],
                "properties": {"ruleId": {"type": "string"}, "enabled": {"type": "boolean"}},
            }),
        )
        async def set_rule_enabled(ctx: Any, rule_id: Text(min_length=1, max_length=64), enabled: bool) -> dict[str, Any]:  # type: ignore[valid-type]
            if rule_id not in self.rules:
                raise BhmsError("INVALID_ARGUMENT", f"no rule {rule_id!r}", field="rule_id")
            if self.rules[rule_id].enabled != enabled:
                updated = replace(self.rules[rule_id], enabled=enabled, pickup=PickupTracker(), consecutive_hits=0)
                self._persist_rules({**self.rules, rule_id: updated})
            return {"ruleId": rule_id, "enabled": enabled}

        @dev.action(
            effect="none", idempotency="idempotent", max_duration_ms=2000,
            description="List all registered observation rules and their trigger counters.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["count", "rulesJson"],
                "properties": {
                    "count": {"type": "integer", "x-bhms-unit": "1"},
                    "rulesJson": {"type": "string"},
                },
            }),
        )
        async def list_rules(ctx: Any) -> dict[str, Any]:
            return {
                "count": len(self.rules),
                "rulesJson": json.dumps([r.wire() for r in self.rules.values()]),
            }

        @dev.action(
            effect="reversible", idempotency="idempotent", max_duration_ms=2000,
            resources=["gpu_watcher/rules"],
            description="Capture the current camera view as the new clean baseline for object-movement detection.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["reset"],
                "properties": {"reset": {"type": "boolean"}},
            }),
        )
        async def reset_baseline(ctx: Any) -> dict[str, Any]:
            self._reset_sequences()
            self._baseline_rgb = None
            self._baseline_img = None
            self._baseline_ptz = None
            if self._fresh() and self._latest_frame_jpeg is not None:
                self._baseline_ptz = self._pose()
                with Image.open(io.BytesIO(self._latest_frame_jpeg)) as im:
                    rgb_im = im.convert("RGB")
                    self._baseline_img = rgb_im.copy()
                    self._baseline_rgb = np.asarray(rgb_im)
            return {"reset": True}

        @dev.action(
            effect="none", idempotency="idempotent", max_duration_ms=2000,
            description="Inspect recent trigger history recorded by the vision watcher.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["count", "triggersJson"],
                "properties": {
                    "count": {"type": "integer", "x-bhms-unit": "1"},
                    "triggersJson": {"type": "string"},
                },
            }),
        )
        async def get_trigger_history(ctx: Any) -> dict[str, Any]:
            return {
                "count": len(self.triggers),
                "triggersJson": json.dumps([{**t, "snapshotPath": ""} for t in list(self.triggers)[-20:]]),
            }

        @dev.action(
            effect="none", idempotency="idempotent", max_duration_ms=2000,
            description="Fetch a recent annotated JPEG by trigger ID. Read the blob before it expires.",
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["triggerId", "ruleId", "blobId", "mediaType", "digest", "byteLength", "expiresAt"],
                "properties": {
                    "triggerId": {"type": "string"}, "ruleId": {"type": "string"},
                    "blobId": {"type": "string"}, "mediaType": {"type": "string"},
                    "digest": {"type": "string"}, "expiresAt": {"type": "string"},
                    "byteLength": {"type": "integer", "x-bhms-unit": "1"},
                },
            }),
        )
        async def get_trigger_snapshot(ctx: Any, trigger_id: Text(min_length=1, max_length=128)) -> dict[str, Any]:
            for tid, rid, desc in reversed(self._snapshots):
                if tid == trigger_id and self.server.blobs.exists(desc["blobId"]):
                    return {"triggerId": tid, "ruleId": rid, **desc}
            raise DeviceFault("Snapshot unavailable or expired", code="PRECONDITION_FAILED",
                              proof="no snapshot returned", effect="none")

        @dev.action(
            effect="none", idempotency="idempotent", max_duration_ms=15_000,
            description=("Scan a fresh stationary frame for custom prompts. After a PTZ move pass its viewId as "
                         "expected_view_id. The result identifies the actual source frame and camera pose."),
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["inferenceMs", "detectionsCount", "detectionsJson"],
                "properties": {
                    "inferenceMs": {"type": "number", "x-bhms-unit": "ms"},
                    "detectionsCount": {"type": "integer", "x-bhms-unit": "1"},
                    "detectionsJson": {"type": "string"}, "comparisonJson": {"type": "string"},
                    "cameraDeviceId": {"type": "string"}, "cameraStream": {"type": "string"},
                    "viewId": {"type": "string"}, "frameDigest": {"type": "string"},
                    "panDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "tiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "frameAgeMs": {"type": "number", "x-bhms-unit": "ms"},
                    "width": {"type": "integer", "x-bhms-unit": "1"},
                    "height": {"type": "integer", "x-bhms-unit": "1"},
                },
            }),
        )
        async def scan_latest_frame(
            ctx: Any,
            prompts: Schema({"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 16}),  # type: ignore[valid-type]
            min_confidence: Schema({"type": "number", "minimum": 0.05, "maximum": 0.99, "x-bhms-unit": "1"}) = 0.25,  # type: ignore[valid-type]
            expected_view_id: Text(min_length=0, max_length=64) = "",
            comparison_prompts: Schema({"type": "array", "items": {"type": "string"}, "maxItems": 16}) = (),
        ) -> dict[str, Any]:
            async with self._infer_lock:
                if not self.detector.loaded or self._latest_frame_jpeg is None or not self._fresh():
                    raise DeviceFault("no detector or fresh stationary frame", proof="scan did not run", effect="none")
                view_id = self._latest_frame_meta.get("viewId", "")
                if expected_view_id and view_id != expected_view_id:
                    raise DeviceFault("Camera view does not match the requested move", code="PRECONDITION_FAILED",
                                      proof="scan did not run", effect="none")
                acquired, version, pose = self._latest_at, self._view_version, self._pose()
                frame = self._latest_frame_jpeg
                with Image.open(io.BytesIO(frame)) as im:
                    rgb_im = im.convert("RGB").copy()
                elapsed = 0.0
                batches = []
                for query in (prompts, comparison_prompts):
                    if not query:
                        continue
                    found = await asyncio.to_thread(
                        self.detector.detect_sync, rgb_im, list(query),
                        box_threshold=float(min_confidence),
                        text_threshold=min(0.25, float(min_confidence)) if expected_view_id else float(min_confidence),
                        **({"max_image_dim": self._profile.detection} if expected_view_id and self.appearance else {}),
                    )
                    elapsed += float(self.detector.last_inference_ms)
                    age = time.monotonic() - acquired
                    if (ctx.cancelled.is_set() or version != self._view_version or age >= FRAME_LIMIT_S
                            or not self._fresh() or self._pose() != pose
                            or view_id != self._latest_frame_meta.get("viewId", "")):
                        raise DeviceFault("scan canceled or frame no longer current",
                                          proof="scan result discarded", effect="none")
                    batches.append([d.wire() for d in found])
            return {
                "inferenceMs": elapsed,
                "viewId": view_id, "panDeg": pose[0], "tiltDeg": pose[1],
                "cameraDeviceId": self.camera_device_id, "cameraStream": self.camera_stream,
                "frameDigest": "sha256:" + hashlib.sha256(frame).hexdigest(),
                "width": rgb_im.width, "height": rgb_im.height, "frameAgeMs": round(age * 1000, 2),
                "detectionsCount": len(batches[0]),
                "detectionsJson": json.dumps(batches[0]),
                **({"comparisonJson": json.dumps(batches[1])} if comparison_prompts else {}),
            }

        @dev.on_stop(evidence="reported", max_duration_ms=2000)
        async def on_stop(ctx: Any) -> None:
            self._reset_sequences()

        return dev

    def _persist_rules(self, updated: dict[str, VisionRule]) -> None:
        """Publish to observers only after atomic replacement succeeds."""
        previous = self.rules
        try:
            self.rules_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.rules_path.parent) as stage:
                path = Path(stage) / "rules.json"
                with path.open("x", encoding="utf-8") as out:
                    json.dump([r.to_persisted() for r in updated.values()], out, indent=2)
                    out.flush()
                    os.fsync(out.fileno())
                path.replace(self.rules_path)
                self.rules = updated
                self._pickup_epoch += 1
                self._window.clear()
        except OSError as exc:
            if self.rules is updated:
                LOGGER.warning("Could not clean up temporary rule directory after save")
            else:
                raise DeviceFault("Could not save monitoring rules", effect="none",
                                  proof="rule replacement did not occur") from exc
        for key, old in previous.items():
            new = updated.get(key)
            if new is old:
                continue
            data = {"ruleId": key, "previousDigest": digest(old.to_persisted()), "change": "removed"}
            if new is not None:
                data["ruleDigest"] = digest(new.to_persisted())
                if data["ruleDigest"] == data["previousDigest"]:
                    continue
                if replace(old, enabled=new.enabled).to_persisted() == new.to_persisted():
                    data["change"] = "enabled" if new.enabled else "disabled"
                else:
                    data["change"] = "replaced"
            self.device.emit("vision.rule_changed", data=data, severity="info" if data["change"] == "enabled" else "warning")
        if self._on_rules_changed is not None:
            with contextlib.suppress(Exception):
                self._on_rules_changed([r.wire() for r in self.rules.values()])

    def _load_persisted_rules(self) -> None:
        if not self.rules_path.exists():
            return
        try:
            raw = json.loads(self.rules_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and item.get("rule_id"):
                        rule = VisionRule.from_persisted(item)
                        self.rules[rule.rule_id] = rule
        except Exception as exc:
            LOGGER.warning("Could not load persisted rules from %s: %s", self.rules_path, exc)

    def render_live_overlay_jpeg(self, raw_jpeg: bytes | None = None) -> bytes | None:
        """Render the latest live frame with current detections & displacement boxes (no top banner clash)."""
        src = raw_jpeg or self._latest_frame_jpeg
        if not src:
            return None
        if not self.latest_detections and not self.latest_displacement_boxes:
            return src
        try:
            with Image.open(io.BytesIO(src)) as im:
                rgb_im = im.convert("RGB")
                return annotate_trigger_image(
                    rgb_im,
                    detections=self.latest_detections,
                    displacement_boxes=self.latest_displacement_boxes,
                    banner="",
                )
        except Exception:
            return src

    async def trigger_rule_manually(
        self, rule_id: str, *, reason: str = "Manual user test trigger", fallback_jpeg: bytes | None = None
    ) -> dict[str, Any]:
        """Manually fire a registered rule on the latest live camera frame for interactive testing."""
        if rule_id not in self.rules:
            raise BhmsError("INVALID_ARGUMENT", f"no rule {rule_id!r}", field="rule_id")
        rule = self.rules[rule_id]
        rgb_im = self._decode_latest_pil()
        if rgb_im is None and fallback_jpeg:
            with contextlib.suppress(Exception):
                with Image.open(io.BytesIO(fallback_jpeg)) as im:
                    rgb_im = im.convert("RGB").copy()
        dets = list(self.latest_detections)
        if rule.rule_type == "luminance_automation":
            target_nv = "on" if self.last_luma <= rule.dark_threshold else "auto"
            ok = await self._execute_night_vision_program(target_nv)
            return await self._fire_trigger(
                rule,
                summary=f"[Manual Test] Autonomous BHMS Program executed: set_night_vision(mode={target_nv!r}) (ok={ok})",
                current_img=rgb_im,
                metadata={"manualTest": True, "nightVisionTarget": target_nv, "programExecuted": ok},
            )
        return await self._fire_trigger(
            rule,
            summary=f"[Manual Test] {reason} for rule '{rule.description}'",
            current_img=rgb_im,
            detections=dets,
            displacement_boxes=self.latest_displacement_boxes if rule.rule_type == "object_moved" else None,
            baseline_img=self._baseline_img if rule.rule_type == "object_moved" else None,
            metadata={"manualTest": True, "detections": [d.wire() for d in dets]},
        )

    async def start(self) -> None:
        self._load_persisted_rules()
        self._recovering = True
        try:
            await self.server.start()
        finally:
            self._recovering = False
        if any(r.enabled for r in self.rules.values()):
            await self._observation_gap("watcher_restarted")
        if self.backend != "fast_cv":
            needs = {r.rule_type for r in self.rules.values() if r.enabled}
            try:
                if "conditional_pickup" in needs:
                    saved = next(r for r in self.rules.values() if r.enabled and r.rule_type == "conditional_pickup")
                    selected = saved.pickup_task or "pickup"
                    if selected not in PICKUP_MODELS:
                        raise ModelUnavailable("unrecognized stored pickup pipeline")
                    # A startup cannot renew a previously bounded download grant.
                    bound = any(r.pickup_task for r in self.rules.values())
                    await self._prepare(selected, max_download_bytes=0 if bound else None)
                elif self.backend == "grounding_dino_cuda" or needs & {"open_vocab_detect", "anomaly_watch"}:
                    await self._prepare("detect")
            except (OSError, RuntimeError, ImportError, ValueError) as exc:
                if self.backend != "auto":
                    raise
                # Allow an operator to inspect and repair setup over BHMS without auto-retrying per frame.
                self._setup_error = str(exc) if isinstance(exc, ModelUnavailable) else type(exc).__name__
                LOGGER.warning("Stored rules waiting for vision setup: %s", self._setup_error)

    async def attach_to_gateway(self, gw_client: Client, *, delivery: str = "inline-base64") -> None:
        """Start watching ``camera_device_id/camera_stream`` and MQTT events via the BHMS Gateway."""
        self._gw_client = gw_client
        # Register the deterministic zero-LLM-cost night-vision BHMS Program on the Gateway!
        night_program = {
            "bhmsProgram": "2026-11-13",
            "name": "qubo_autonomous_night_vision",
            "description": "Deterministically switches Qubo Cam360 IR night vision mode at zero LLM cost.",
            "input": {
                "type": "object",
                "additionalProperties": False,
                "required": ["mode"],
                "properties": {
                    "mode": {"type": "string", "enum": ["auto", "on", "off"]},
                },
            },
            "maxDurationMs": 12_000,
            "steps": [
                {
                    "kind": "invoke",
                    "deviceId": self.camera_device_id,
                    "action": "set_night_vision",
                    "arguments": {"mode": "${mode}"},
                }
            ],
        }
        try:
            reg = await gw_client.programs_register(night_program)
            self._night_program_digest = reg.info.digest
            for r in self.rules.values():
                if r.rule_type == "luminance_automation" and not r.program_digest:
                    r.program_digest = self._night_program_digest
        except Exception as exc:
            LOGGER.warning("Could not pre-register night vision BHMS program (fallback to invoke): %s", exc)

        self._stop_event.clear()
        self._running = True
        self._stream_task = asyncio.create_task(
            self._consume_bhms_stream(gw_client, delivery=delivery),
            name="bhms-gpu-vision-stream-loop",
        )
        events = await gw_client.subscribe(
            events={"deviceIds": [self.camera_device_id], "types": ["qubo.mqtt_event"]}
        )
        self._mqtt_task = asyncio.create_task(
            self._consume_mqtt_events(events),
            name="bhms-gpu-vision-mqtt-loop",
        )

    async def _consume_bhms_stream(self, client: Client, *, delivery: str = "inline-base64") -> None:
        # Reopen only the passive stream. Never start a camera or issue a physical command on reconnect.
        delay = 0.25
        while not self._stop_event.is_set():
            before = self.frames_processed
            try:
                await self._watch_stream_once(client, delivery)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.warning("Video stream interrupted, retrying in %.2fs: %s", delay, exc)
            if self._stop_event.is_set():
                break
            await asyncio.sleep(delay)
            delay = 0.25 if self.frames_processed > before else min(delay * 2, 8.0)

    def _check_camera_motion(self, meta: dict[str, Any]) -> None:
        pose = (float(meta.get("panDeg", 0)), float(meta.get("tiltDeg", 0)))
        view_id = meta.get("viewId")
        changed_view = self._seen_view_id is not None and view_id != self._seen_view_id
        if changed_view and any(r.enabled and r.camera_view_id == self._seen_view_id for r in self.rules.values()):
            self._report_gap("camera_view_changed")
        self._seen_view_id = view_id
        if changed_view or meta.get("ptzMoving") or (self._baseline_ptz is not None and pose != self._baseline_ptz):
            self._reset_sequences()
            self._ptz_settle_until = time.monotonic() + 2.0
            self._baseline_rgb = self._baseline_img = None
            self._baseline_ptz = pose

    def _preview_pickup(self, jpeg: bytes, meta: dict[str, Any], pickups: list[VisionRule]) -> bool:
        """Observe the calibrated door even while a previous detector request runs."""
        with Image.open(io.BytesIO(jpeg)) as frame:
            image = frame.convert("RGB")
        pose = (meta.get("panDeg"), meta.get("tiltDeg"))
        self._check_camera_motion(meta)
        closed = time.monotonic() >= self._ptz_settle_until and closed_preview(self.door, image, pose)
        window = self._window
        if window.door_closed != closed:
            if window.door_closed is True:
                self._door_interruptions += 1
            window.clear()
            self._pickup_epoch += 1
            self._last_door_state = "unknown"
            for rule in pickups:
                rule.pickup.reset()
            window.door_closed = closed
        return closed and any(
            tracker.before is not None and tracker.anchor is not None
            and changed(image, tracker.before, tracker.anchor[0].box_xyxy)
            for tracker in (r.pickup for r in pickups)
        )

    async def _drain_video(self) -> None:
        """Exactly one evaluator per stream. No queued frame survives a scene invalidation."""
        while self._window.pending and not self._stop_event.is_set():
            needed = max((r.min_consecutive_frames - r.pickup.lifting for r in self.rules.values()
                          if r.enabled and r.pickup.before is not None), default=0)
            frame, break_lift = self._window.take(needed)
            if break_lift:
                for rule in self.rules.values():
                    rule.pickup.lifting = 0
                    rule.pickup.moving_since = 0
            if time.monotonic() - frame.acquired >= FRAME_LIMIT_S:
                await self._observation_gap("timeout")
                return
            await self.evaluate_frame(frame.jpeg, frame.meta, pickup_only=bool(self._window.pending),
                                      acquired_mono=frame.acquired)

    async def _watch_stream_once(self, client: Client, delivery: str) -> None:
        import base64

        stream_id: str | None = None
        worker: asyncio.Task[None] | None = None
        try:
            opened = await client.streams_open(
                self.camera_device_id,
                self.camera_stream,
                delivery=delivery,
                close_on_disconnect=client.supports_stream_cleanup,
                # Drain promptly. Keep the bounded selection for inference on the watcher.
                max_buffered=1,
                drop_policy="drop-oldest",
            )
            if (opened.stream.device_id, opened.stream.source) != (self.camera_device_id, self.camera_stream):
                raise ValueError("wrong video stream producer")
            stream_id = opened.stream.stream_id
            last_sequence = -1
            drops = 0
            last_sample = time.monotonic()
            self._running = True
            while not self._stop_event.is_set():
                pulled = await client.streams_pull(stream_id, max_frames=1, timeout_ms=500)
                if self._stop_event.is_set():
                    break
                if worker is not None and worker.done():
                    worker.result()
                    worker = None
                frames = pulled.frames
                # BHMS reports a cumulative queue counter scoped to this stream.
                missed = max(0, pulled.dropped - drops)
                self._stream_drops += missed
                drops = pulled.dropped
                if pulled.closed:
                    break
                if not frames:
                    if time.monotonic() - last_sample >= FRAME_LIMIT_S:
                        await self._observation_gap("timeout")
                    continue
                latest = frames[-1]
                if (latest.stream_id != stream_id or latest.device_id != self.camera_device_id
                        or latest.source != self.camera_stream or latest.sequence <= last_sequence
                        or latest.media_type != "image/jpeg" or "decodedAt" not in (latest.metadata or {})):
                    await self._observation_gap("invalid_frame")
                    continue
                skipped = missed or (last_sequence >= 0 and latest.sequence > last_sequence + 1)
                last_sequence = latest.sequence
                encoded = latest.data_base64
                if not encoded and latest.blob_id:
                    encoded = (await client.blobs_read(latest.blob_id)).data_base64
                try:
                    jpeg_bytes = base64.b64decode(encoded or "", validate=True)
                except ValueError:
                    jpeg_bytes = b""
                if (not jpeg_bytes or len(jpeg_bytes) != latest.byte_length
                        or "sha256:" + hashlib.sha256(jpeg_bytes).hexdigest() != latest.digest):
                    await self._observation_gap("invalid_frame")
                    continue
                meta = dict(latest.metadata)
                decoded = meta["decodedAt"]
                age = time.time() - decoded if type(decoded) in (int, float) else -1
                if (not 0 <= age < FRAME_LIMIT_S or meta.get("privacyEnabled")
                        or (self._received_decoded_at is not None and decoded <= self._received_decoded_at)):
                    await self._observation_gap("privacy" if meta.get("privacyEnabled") else "invalid_timestamp")
                    continue
                if self._received_decoded_at is not None and decoded - self._received_decoded_at >= FRAME_LIMIT_S:
                    await self._observation_gap("timeout")
                if skipped and self.backend != "fast_cv" and any(
                    r.enabled and r.rule_type == "conditional_pickup" and not self._pending(r)
                    for r in self.rules.values()
                ):
                    await self._observation_gap("stream_drops")
                pickups = [r for r in self.rules.values() if r.enabled and r.rule_type == "conditional_pickup"
                           and not self._pending(r)] if self.backend != "fast_cv" else []
                if worker is not None and worker.done():
                    worker.result()
                    worker = None
                self._received_decoded_at = decoded
                self._frames_received += 1
                last_sample = time.monotonic() - age
                if not pickups and worker is None:
                    await self.evaluate_frame(jpeg_bytes, meta)
                    continue
                if pickups and any(type(meta.get(k)) not in (float, int) or not math.isfinite(meta[k])
                                   for k in ("panDeg", "tiltDeg")):
                    await self._observation_gap("invalid_frame")
                    continue
                motion = bool(pickups) and self._preview_pickup(jpeg_bytes, meta, pickups)
                self._window.offer(Sample(jpeg_bytes, meta, motion, last_sample))
                # The producer never touches a model or modifies a detection.
                refresh = self._rest_refresh
                if motion and refresh is not None and last_sample < refresh[0]:
                    refresh[1].set()
                if worker is None:
                    worker = asyncio.create_task(self._drain_video(), name="bhms-pickup-evaluator")
        finally:
            self._running = False
            if self._stop_event.is_set():
                await self._forget_scene()
            else:
                await self._observation_gap("stream_interrupted")
            if stream_id is not None:
                with contextlib.suppress(Exception):
                    await client.streams_close(stream_id)
            if worker is not None:
                await worker

    async def _consume_mqtt_events(self, subscription: Any) -> None:
        """Listen to typed BHMS events from the specific camera upstream."""
        async with subscription:
            async for note in subscription:
                if self._stop_event.is_set():
                    break
                if note.method != "notifications/event":
                    continue
                event = note.params.event
                if event.device_id != self.camera_device_id or event.type != "qubo.mqtt_event":
                    continue
                data = event.data or {}
                ev_name = str(data.get("eventName") or "").lower()
                if any(tok in ev_name for tok in ("person", "baby", "cry", "motion", "intruder")):
                    now = time.monotonic()
                    for rule in list(self.rules.values()):
                        if not rule.enabled or rule.rule_type != "anomaly_watch" or self._pending(rule):
                            continue
                        if now < rule.cooldown_until:
                            continue
                        await self._fire_trigger(
                            rule,
                            summary=f"Qubo hardware MQTT alert ({data.get('service')}/{data.get('eventName')})",
                            current_img=self._decode_latest_pil(),
                            metadata={"mqttEvent": data},
                        )

    def _decode_latest_pil(self) -> Image.Image | None:
        if not self._latest_frame_jpeg:
            return None
        with contextlib.suppress(Exception):
            with Image.open(io.BytesIO(self._latest_frame_jpeg)) as im:
                return im.convert("RGB").copy()
        return None

    async def _pickup_detections(self, image: Image.Image, prompts: list[str], *,
                                 rest_until: float | None = None) -> list[Detection] | None:
        """Keep the closed/open decision independent of prompt competition and other active rules."""
        if not self.door.ready or self.appearance is None or not self._fresh():
            self._last_door_state = "unknown"
            return []
        pose, acquired, epoch = self._pose(), self._latest_at, self._pickup_epoch
        async with self._infer_lock:
            options = {}
            if rest_until is not None and self.detector.device_used == "cpu":
                interrupt = threading.Event()
                self._rest_refresh = (rest_until, interrupt)
                if any(s.motion and s.acquired < rest_until for s in self._window.pending):
                    interrupt.set()
                options["interrupt"] = interrupt
            try:
                detections = await asyncio.to_thread(self.detector.detect_sync, image,
                                                     [*prompts, "a door", "a person"],
                                                     box_threshold=0.50, text_threshold=0.25,
                                                     max_image_dim=self._profile.detection, **options)
            except RefreshSuperseded:
                self._yielded_refreshes += 1
                return None  # no observation, including no change to last_seen
            finally:
                self._rest_refresh = None
        self._last_door_state = "unknown"
        if (epoch != self._pickup_epoch or time.monotonic() - acquired >= FRAME_LIMIT_S
                or not self._fresh() or self._pose() != pose):
            return []
        doors = [d for d in detections if "door" in _words(d.label)]
        if len(doors) != 1 or _words(doors[0].label) != {"door"}:
            return []
        door = doors[0]
        try:
            view = View.sample(image, pose, door.box_xyxy)
        except ValueError:
            return []
        self._last_door_state = self.door.classify(view)
        # Keep DINO's localization confidence separate from the calibrated state estimate.
        return [Detection(f"a {self._last_door_state} door", d.score, d.box_xyxy) if d is door else d
                for d in detections if valid_box(d.box_xyxy, image.size)]

    async def evaluate_frame(self, jpeg_bytes: bytes, metadata: dict[str, Any] | None = None, *,
                             pickup_only: bool = False, acquired_mono: float | None = None) -> list[dict[str, Any]]:
        """Evaluate a live JPEG, keeping pickup prompts independent of other query batches."""
        pickup_epoch = self._pickup_epoch
        meta = dict(metadata or {})
        # Camera adapter and watcher share the same host clock. Include stream backlog in frame age.
        decoded = meta.get("decodedAt")
        age = 0.0
        if "decodedAt" in meta:
            age = time.time() - decoded if type(decoded) in (float, int) else -1
        if acquired_mono is not None and age >= 0:
            age = max(age, time.monotonic() - acquired_mono)
        reordered = (age >= 0 and decoded is not None and self._last_decoded_at is not None
                     and decoded <= self._last_decoded_at)
        self._latest_frame_meta = meta
        if not 0 <= age < FRAME_LIMIT_S or reordered or meta.get("privacyEnabled"):
            await self._observation_gap("privacy" if meta.get("privacyEnabled") else "invalid_timestamp")
            return []
        if decoded is not None and self._last_decoded_at is not None and decoded - self._last_decoded_at >= FRAME_LIMIT_S:
            await self._observation_gap("timeout")
        with Image.open(io.BytesIO(jpeg_bytes)) as im:
            rgb_im = im.convert("RGB").copy()
        self._interrupted = False
        if decoded is not None:
            self._last_decoded_at = decoded
        self._latest_at = time.monotonic() - age
        if acquired_mono is not None:
            self._latest_at = min(self._latest_at, acquired_mono)
        acquired = self._latest_at
        self._latest_frame_jpeg = jpeg_bytes

        rgb_arr = np.asarray(rgb_im)
        gray = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2GRAY)
        if not pickup_only:
            raw_luma = float(gray.mean())
            self._luma_ema = raw_luma if self._luma_ema is None else (0.7 * self._luma_ema + 0.3 * raw_luma)
            self.last_luma = round(self._luma_ema, 1)
            version = self._view_version
            await self.device.publish("last_luma", self.last_luma, latency_ms=max(0, time.monotonic() - acquired) * 1000)
            if version != self._view_version:
                return []

        now = time.monotonic()
        fired_list: list[dict[str, Any]] = []
        if acquired_mono is None:
            self._check_camera_motion(meta)
        ptz_now = (float(meta.get("panDeg", 0.0)), float(meta.get("tiltDeg", 0.0)))
        if self._baseline_rgb is None and now >= self._ptz_settle_until and not bool(meta.get("privacyEnabled", False)):
            self._baseline_rgb = rgb_arr.copy()
            self._baseline_img = rgb_im.copy()
            self._baseline_ptz = ptz_now

        active_rules = [r for r in self.rules.values() if r.enabled and not self._pending(r)
                        and (not pickup_only or r.rule_type == "conditional_pickup")]
        if not active_rules:
            self.frames_processed += 1
            return fired_list

        version = self._view_version

        def expired() -> bool:
            if version != self._view_version:
                return True
            checked = time.monotonic()
            if checked - acquired < FRAME_LIMIT_S:
                return False
            self._expired_evaluations += 1
            self.latest_detections = []
            self.latest_displacement_boxes = []
            self._reset_sequences()
            if checked >= self._next_expiry_warning:
                self.device.emit(
                    "vision.evaluation_expired", severity="warning",
                    message="The frame expired during evaluation. Activity may have been missed.",
                    data={"expiredEvaluations": self._expired_evaluations,
                          "frameAgeMs": round(1000 * (checked - acquired), 1),
                          "frameLimitMs": int(FRAME_LIMIT_S * 1000)},
                )
                self._next_expiry_warning = checked + 60
            return True

        # 1. Zero-LLM-cost Luminance / Night-Vision Automation Rules (via BHMS programs/run!)
        for rule in active_rules:
            if rule.rule_type != "luminance_automation":
                continue
            if expired():
                break
            is_night_clock = False
            if rule.use_clock:
                hr = datetime.now().hour
                if rule.night_start_hour > rule.night_end_hour:
                    is_night_clock = (hr >= rule.night_start_hour) or (hr < rule.night_end_hour)
                else:
                    is_night_clock = rule.night_start_hour <= hr < rule.night_end_hour
            want_night = (self.last_luma <= rule.dark_threshold) or is_night_clock
            want_day = (self.last_luma >= rule.bright_threshold) and not is_night_clock
            target_state: str | None = None
            if want_night and rule.last_night_state != "night":
                target_state = "night"
            elif want_day and rule.last_night_state != "day":
                target_state = "day"
            if target_state is not None and (now >= rule.cooldown_until or rule.last_night_state is None):
                rule.last_night_state = target_state
                target_nv = "on" if target_state == "night" else "auto"
                prog_ok = await self._execute_night_vision_program(target_nv)
                trig = await self._fire_trigger(
                    rule,
                    summary=(
                        f"Autonomous night-vision BHMS Program executed: luma={self.last_luma:.1f} -> "
                        f"set_night_vision(mode={target_nv!r}) (program_ok={prog_ok}, 0 LLM tokens)"
                    ),
                    current_img=rgb_im,
                    metadata={"ambientLuma": self.last_luma, "nightVisionTarget": target_nv, "programExecuted": prog_ok},
                )
                fired_list.append(trig)

        # 2. Scene Object-Displacement Calculation (PTZ-safe, lighting-normalized!)
        displacement_needed = any(r.rule_type in ("object_moved", "anomaly_watch") for r in active_rules)
        changed_pct = 0.0
        disp_boxes: list[tuple[int, int, int, int]] = []
        if displacement_needed and self._baseline_rgb is not None and now >= self._ptz_settle_until:
            changed_pct, disp_boxes = compute_displacement(self._baseline_rgb, rgb_arr)
        self.latest_changed_pct = changed_pct
        self.latest_displacement_boxes = disp_boxes

        # 3. Single batched detection pass across ALL open-vocab + anomaly rules!
        all_prompts: list[str] = []
        min_box_thr = 0.99
        for rule in active_rules:
            if rule.rule_type == "conditional_pickup" and now < self._ptz_settle_until:
                rule.pickup.reset()
                continue
            if rule.rule_type == "conditional_pickup" and self.backend != "fast_cv":
                continue
            if rule.rule_type in ("open_vocab_detect", "anomaly_watch", "conditional_pickup") and rule.prompts:
                all_prompts.extend(rule.prompts)
                if rule.rule_type == "conditional_pickup":
                    all_prompts.extend(["a closed door", "an open door", "a person"])
                min_box_thr = min(min_box_thr, rule.min_confidence)
        unique_prompts = list(dict.fromkeys(all_prompts))

        detections: list[Detection] = []
        if unique_prompts:
            run_dino = True
            if self.motion_gate and self._prev_gray_small is not None and not any(
                r.rule_type == "conditional_pickup" for r in active_rules
            ):
                small = cv2.resize(gray, (160, 90))
                delta = float(np.abs(small.astype(np.float32) - self._prev_gray_small.astype(np.float32)).mean())
                self._prev_gray_small = small
                if delta < 1.2 and (now - self._last_dino_at) < self.heartbeat_s:
                    run_dino = False
            else:
                self._prev_gray_small = cv2.resize(gray, (160, 90))

            if run_dino:
                async with self._infer_lock:
                    detections = await asyncio.to_thread(
                        self.detector.detect_sync,
                        rgb_im,
                        unique_prompts,
                        box_threshold=max(0.15, min_box_thr),
                        text_threshold=max(0.15, min_box_thr),
                    )
                self._last_dino_at = now
                if not expired():
                    self.latest_detections = detections
        elif not any(r.rule_type == "conditional_pickup" for r in active_rules):
            self.latest_detections = []

        pickup_cache: dict[tuple[str, ...], list[Detection]] = {}
        # 4. Evaluate each semantic / displacement / anomaly rule
        for rule in active_rules:
            if expired():
                break
            if self.rules.get(rule.rule_id) is not rule or not rule.enabled:
                continue  # removed, replaced or disabled while inference was in flight
            if rule.rule_type == "conditional_pickup":
                if now < self._ptz_settle_until or pickup_epoch != self._pickup_epoch:
                    continue
                observed = detections
                if self.backend != "fast_cv":
                    tracker = rule.pickup
                    stationary = (tracker.before is not None and tracker.anchor is not None and not tracker.moving_since
                                  and self._window.door_closed and quiet(rgb_im, tracker.before)
                                  and not changed(rgb_im, tracker.before, tracker.anchor[0].box_xyxy))
                    if stationary and acquired - tracker.last_seen < self._refresh_after_s:
                        # An unchanged thumbnail cannot confirm an observation or extend its lifetime.
                        self._quiet_refreshes += 1
                        continue
                    key = tuple(rule.prompts)
                    if key not in pickup_cache:
                        # Keep the original capture-time bound. Only a redundant
                        # refresh can yield. Establishing rest or lifting cannot.
                        until = tracker.last_seen + FRAME_LIMIT_S if stationary and acquired_mono is not None else None
                        found = await self._pickup_detections(rgb_im, rule.prompts, rest_until=until)
                        if expired():
                            break
                        if found is None:
                            continue
                        pickup_cache[key] = found
                        self.latest_detections = detections + [d for group in pickup_cache.values() for d in group]
                    if (version != self._view_version or pickup_epoch != self._pickup_epoch
                            or self.rules.get(rule.rule_id) is not rule
                            or not rule.enabled):
                        continue
                    if self._window.door_closed is False:
                        tracker.reset()
                        if self._last_door_state == "closed":
                            self._last_door_state = "unknown"
                        continue
                    observed = pickup_cache[key]
                # Compare the times the camera produced the images. Slow inference
                # on one image can otherwise hide a gap before the next one.
                evidence = rule.pickup.observe(rule, observed, rgb_im, acquired)
                if evidence and now >= rule.cooldown_until:
                    before, previous, current = evidence
                    details = {}
                    if self.backend != "fast_cv":
                        if not self.appearance:
                            continue
                        mask_started = time.monotonic()
                        async with self._infer_lock:
                            comparison = await asyncio.to_thread(self.appearance.compare,
                                before, previous[0].box_xyxy, rgb_im, current[0].box_xyxy)
                        if (expired() or pickup_epoch != self._pickup_epoch or comparison is None or not rule.enabled
                                or self.rules.get(rule.rule_id) is not rule or not self._fresh()):
                            continue
                        details = {"maskInferenceMs": round(1000 * (time.monotonic() - mask_started), 1),
                                   "pickupProfile": self._profile.wire(),
                                   "frameAgeMs": round(1000 * (time.monotonic() - acquired), 1),
                                   "masks": comparison, "doorEvidence": "paired-reference",
                                   "models": revisions(self._pickup_task or "pickup")}
                    fired_list.append(await self._fire_trigger(
                        rule,
                        summary=(f"Possible pickup of {rule.prompts[0]} from {rule.prompts[1]} "
                                 "near a person while the door appeared closed."),
                        current_img=rgb_im, baseline_img=before, detections=current,
                        metadata={"before": [d.wire() for d in previous], "after": [d.wire() for d in current],
                                  "evidence": "estimated", "inferenceMs": self.detector.last_inference_ms, **details},
                    ))
            elif rule.rule_type == "open_vocab_detect":
                if unique_prompts and not run_dino:
                    continue
                matched = [
                    d for d in detections
                    if d.score >= rule.min_confidence and _prompt_matches_label(rule.prompts, d.label)
                ]
                if matched:
                    rule.consecutive_hits += 1
                    if rule.consecutive_hits >= rule.min_consecutive_frames and now >= rule.cooldown_until:
                        labels_str = ", ".join(f"{d.label} ({d.score:.2f})" for d in matched[:4])
                        trig = await self._fire_trigger(
                            rule,
                            summary=f"Watcher detected [{labels_str}] matching rule '{rule.description}'",
                            current_img=rgb_im,
                            detections=matched,
                            metadata={"detections": [d.wire() for d in matched], "inferenceMs": self.detector.last_inference_ms},
                        )
                        fired_list.append(trig)
                else:
                    rule.consecutive_hits = 0

            elif rule.rule_type == "object_moved":
                # Upper cap (45%) guards against camera cover/complete washout
                if rule.min_change_pct <= changed_pct <= 45.0 and disp_boxes:
                    rule.consecutive_hits += 1
                    if rule.consecutive_hits >= rule.min_consecutive_frames and now >= rule.cooldown_until:
                        trig = await self._fire_trigger(
                            rule,
                            summary=(
                                f"Object movement detected: {changed_pct:.2f}% scene displacement "
                                f"({len(disp_boxes)} region(s) shifted)"
                            ),
                            current_img=rgb_im,
                            displacement_boxes=disp_boxes,
                            baseline_img=self._baseline_img,
                            metadata={"changedPct": changed_pct, "regions": disp_boxes},
                        )
                        fired_list.append(trig)
                        # Advance baseline after firing so subsequent motion is tracked cleanly
                        self._baseline_rgb = rgb_arr.copy()
                        self._baseline_img = rgb_im.copy()
                else:
                    rule.consecutive_hits = 0

            elif rule.rule_type == "anomaly_watch":
                matched = [
                    d for d in detections
                    if d.score >= rule.min_confidence and _prompt_matches_label(rule.prompts, d.label)
                ]
                disp_hit = (rule.min_change_pct <= changed_pct <= 45.0) and bool(disp_boxes)
                if matched or disp_hit:
                    rule.consecutive_hits += 1
                    if rule.consecutive_hits >= rule.min_consecutive_frames and now >= rule.cooldown_until:
                        parts = []
                        if matched:
                            parts.append("objects=[" + ", ".join(f"{d.label}:{d.score:.2f}" for d in matched[:4]) + "]")
                        if disp_hit:
                            parts.append(f"displacement={changed_pct:.2f}%")
                        trig = await self._fire_trigger(
                            rule,
                            summary=f"Room anomaly detected ({'; '.join(parts)}) — escalating for multimodal inspection",
                            current_img=rgb_im,
                            detections=matched,
                            displacement_boxes=disp_boxes if disp_hit else None,
                            baseline_img=self._baseline_img if disp_hit else None,
                            metadata={
                                "detections": [d.wire() for d in matched],
                                "changedPct": changed_pct,
                                "inferenceMs": self.detector.last_inference_ms,
                            },
                        )
                        fired_list.append(trig)
                else:
                    rule.consecutive_hits = 0

        self.frames_processed += 1
        return fired_list

    async def _execute_night_vision_program(self, mode: str) -> bool:
        """Execute deterministic night-vision BHMS Program directly on Gateway (ZERO LLM cost!)."""
        if self._gw_client is None:
            return False
        try:
            if self._night_program_digest:
                res = await self._gw_client.programs_run(
                    digest=self._night_program_digest,
                    arguments={"mode": mode},
                    wait_ms=8000,
                )
                ok = res.operation.state == "completed"
            else:
                res = await self._gw_client.actions_invoke(
                    self.camera_device_id, "set_night_vision", {"mode": mode}, wait_ms=8000
                )
                ok = res.operation.state == "completed"
            if ok:
                self.autonomous_program_runs += 1
            return ok
        except Exception as exc:
            LOGGER.warning("Autonomous night-vision BHMS program failed: %s", exc)
            return False

    async def _fire_trigger(
        self,
        rule: VisionRule,
        *,
        summary: str,
        current_img: Image.Image | None,
        detections: list[Detection] | None = None,
        displacement_boxes: list[tuple[int, int, int, int]] | None = None,
        baseline_img: Image.Image | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        if (metadata or {}).get("manualTest") is not True:
            rule.last_triggered_at = now
            rule.cooldown_until = time.monotonic() + rule.cooldown_s
            rule.consecutive_hits = 0
        rule.trigger_count += 1
        self.triggers_fired += 1

        # The direct notifier keys effects by trigger ID. A process-local counter
        # can repeat after a restart if the wall clock repeats a millisecond.
        trig_id = f"trig-{int(now * 1000)}-{secrets.token_hex(12)}"
        snap_path = ""
        snap_bytes = b""
        media = {}
        if current_img is not None:
            try:
                snap_bytes = annotate_trigger_image(
                    current_img,
                    detections=detections,
                    displacement_boxes=displacement_boxes,
                    baseline_img=baseline_img,
                    banner=f"[{rule.rule_id}] {summary}",
                )
            except (OSError, ValueError) as exc:
                LOGGER.warning("Trigger %s image unavailable (%s)", trig_id, type(exc).__name__)
        if snap_bytes:
            # A capture file and a short-lived blob are independent. Losing
            # either or both must not suppress an already observed event.
            safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", rule.rule_id)
            out_file = self.captures_dir / f"{trig_id}_{safe_id}.jpg"
            try:
                out_file.write_bytes(snap_bytes)
                snap_path = str(out_file)
            except OSError as exc:
                LOGGER.warning("Trigger %s local capture unavailable (%s)", trig_id, type(exc).__name__)
            try:
                blob = self.server.blobs.write(snap_bytes, "image/jpeg", ttl_ms=300_000)
                self._snapshots.append((trig_id, rule.rule_id, {k: v for k, v in blob.items() if k != "createdAt"}))
                media["snapshotDigest"] = blob["digest"]
            except (BhmsError, OSError) as exc:
                LOGGER.warning("Trigger %s remote snapshot unavailable (%s)", trig_id, type(exc).__name__)

        payload: dict[str, Any] = {
            "triggerId": trig_id,
            "timestamp": now,
            "ruleId": rule.rule_id,
            "ruleDescription": rule.description,
            "ruleType": rule.rule_type,
            "actionMode": rule.action_mode,
            "agentAction": rule.agent_action,
            "summary": summary,
            "snapshotPath": snap_path,
            **media,
            "metadata": dict(metadata or {}),
        }
        self.triggers.append(payload)
        self.device.emit(
            "vision.trigger_fired",
            severity="warning" if rule.action_mode == "alert_agent" else "info",
            message=summary[:250],
            data={
                "triggerId": trig_id,
                "ruleId": rule.rule_id,
                "ruleDigest": digest(rule.to_persisted()),
                "manualTest": (metadata or {}).get("manualTest") is True,
                **({"pipelineDigest": rule.pipeline_digest} if rule.pipeline_digest else {}),
                "ruleType": rule.rule_type,
                "actionMode": rule.action_mode,
                "summary": summary[:300],
                "snapshotPath": "",
                **media,
            },
        )
        if self._on_trigger is not None:
            cb_payload = {**payload, "snapshotBytes": snap_bytes}
            try:
                res = self._on_trigger(cb_payload)
                if asyncio.iscoroutine(res):
                    asyncio.create_task(res, name=f"bhms-trigger-cb-{trig_id}")
            except Exception as exc:
                LOGGER.warning("Trigger callback error for %s: %s", trig_id, exc)
        return payload

    async def stop_watching(self) -> None:
        self._stop_event.set()
        self._running = False
        self._reset_sequences()
        if self._stream_task and not self._stream_task.done():
            # Let a pending 500 ms pull finish before closing its stream. Bound shutdown
            # separately so a disconnected sensor cannot prevent local cleanup.
            await asyncio.wait({self._stream_task}, timeout=0.6)
        for t in (self._stream_task, self._mqtt_task):
            if t is not None:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
        self._stream_task = None
        self._mqtt_task = None

    async def close(self) -> None:
        await self.stop_watching()
        await self.server.close()
