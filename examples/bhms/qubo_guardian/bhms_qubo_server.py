"""BHMS v0.4 DeviceServer for the Qubo Smart Cam 360 3MP (HCP01 / cam3602K3MP14).

Supports TWO operational modes behind an identical BHMS v0.4 interface:
  - ``mode="live"``: connects to the real local Qubo Cam360 3MP via Qubo Cloud REST,
    real-time MQTT over TLS (``mqtt.platform.quboworld.com:8883``), and custom HEVC-in-H.264-RTP
    RTSPS ingest (``wowza.platform.quboworld.com:443``) with automatic session re-minting,
    loading credentials strictly from ``~/.qubopy_session.json`` (never hardcoded).
  - ``mode="sim"``: high-fidelity deterministic room & camera simulator for offline testing,
    CI verification, and high-concurrency stress tests.

Exposes:
  - All camera properties with strict UCUM units and honest evidence grades
  - All PTZ, vision, audio, deterrent, streaming, snapshot, and shadow controls
    (with lease enforcement, ``dryRun`` preflight, and hazardous action guards)
  - Live BHMS ``video_jpeg`` stream (``streams/open`` across ws-binary / http-octet / blob-ref / inline-base64)
  - Live BHMS ``qubo.mqtt_event`` & ``qubo.stream_reconnected`` events (``subscriptions/listen``)
  - Commissioned ``stop`` handler immediately halting PTZ patrol & silencing the siren
  - Authored Agent Manual (``manuals/toc``, ``manuals/read``) + machine-synthesized live constraints
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import secrets
import sys
import time
from pathlib import Path
from typing import Any

from qubo_stream_decoder import (
    QuboLiveJpegDecoder,
    SimRoomStreamProducer,
    SimSceneState,
    render_sim_room_jpeg,
)

from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Policy
from bhms.server import DeviceServer, OneOf, Range, Reading, Schema, Text
from bhms.server.context import Canceled, DeviceFault

LOGGER = logging.getLogger("bhms.qubo_guardian.camera_server")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_QUBO_STUDIO_ROOT = _REPO_ROOT / "qubo_studio"
if str(_QUBO_STUDIO_ROOT) not in sys.path and _QUBO_STUDIO_ROOT.exists():
    sys.path.append(str(_QUBO_STUDIO_ROOT))


QUBO_CAM360_MANUAL = """---
bhmsManual: device.md/1.0
deviceId: cam360
title: Qubo Smart Cam 360 3MP (HCP01) — BHMS Agent Manual
provenance: operator-commissioned
capabilities:
  - bhms.vision.camera
  - bhms.motion.ptz
  - bhms.audio.alert
  - bhms.security.deterrent
safetySummary:
  stopSupported: true
  stopEvidence: reported
  stopMaxDurationMs: 3000
  onDisconnect: stop
  hazardousActions:
    - trigger_siren
    - set_privacy_mode
---

# Qubo Smart Cam 360 3MP (HCP01) — BHMS Agent Manual

## overview
This BHMS DeviceServer exposes the **Qubo Smart Cam 360 3MP (`HCP01`, `cam3602K3MP14`)** as device `cam360` (mounted on the Guardian Gateway as `qubo/cam360`).
It provides full motorized pan/tilt (PTZ), vision & night-vision controls, privacy lens shutter, status LED, WDR, OSD, image flip/mirror, baby-cry audio alerts, intruder siren deterrent, live JPEG streaming (`video_jpeg`), instant high-resolution multimodal frame capture (`capture_frame`), and real-time MQTT telemetry (`qubo.mqtt_event`).

## startup
1. In `live` mode, the server loads the refreshable Qubo Cloud session from `~/.qubopy_session.json`, synchronizes camera shadow state, and subscribes to real-time MQTT telemetry (`mqtt.platform.quboworld.com:8883`).
2. Call `start_stream(quality="high", target_fps=3.0)` (or rely on auto-start) to begin RTSPS HEVC-in-H.264-RTP decoding into the BHMS `video_jpeg` stream. Wowza sessions rotate every 2–5 minutes and are re-minted automatically without dropping downstream BHMS stream consumers.
3. Read `camera_online`, `stream_active`, `pan_deg`, `tilt_deg`, `night_vision_mode`, and `ambient_luma` to verify readiness.

## workflows
- **Physical PTZ Geometry (Empirically Calibrated on Real Cam360 3MP HCP01 Hardware):**
  - **Horizontal Pan (`x`):** `-1000 .. +1000` spans the **TRUE FULL 360° physical circle** (~5.56 units per degree; `x = 0` is front, `x = ±500` are left/right 90°, and `x = -1000` & `x = +1000` meet **directly 180° behind** the camera!).
  - **Vertical Tilt (`y`):** `-500` looks steep down at the floor/rug; `-200` is normal horizontal eye/desk/furniture level; `0` looks up at upper walls, split AC, lights, and ceiling; `+200` rolls inside the top housing shroud (stay within `-500 .. +50`).
<!-- bhms:block actions=[scan_room_360] -->
- **Full 360° + Upper/Ceiling + Floor Room Inspection (PREFERRED FOR "ENTIRE ROOM" OR "FIND X"):**
  - Call **`scan_room_360(include_upper=True, include_floor=True, pan_stops=6, restore_home=True)`** with `wait_ms=58000`!
  - In ONE single action it sweeps ALL 360° around the room including directly behind (`x = -1000, -600, -200, +200, +600, +1000` at `y=-200`), PLUS 3 upper-wall/AC/ceiling angles (`+800, 0, -800` at `y=0`), PLUS a low-floor/rug angle (`0, -450`), waits dynamically for motor settle + fresh Wowza video frames at every stop, restores original PTZ home, and returns all 10 JPEG frames directly to your vision!
<!-- /bhms:block -->
- **Visual Room Inspection (Event-Driven, Zero 24x7 LLM Cost):**
  - Configure local rules on `vision/gpu_watcher` for continuous monitoring. Read `vision_readiness` to check coverage.
  - When woken by an anomaly or user query about the current view, call `capture_frame()` to receive an immediate fresh multimodal JPEG frame.
<!-- bhms:block actions=[pan_tilt_move] -->
- **Single-Angle Motorized Pan/Tilt:**
  - Read `view_id` and the current position before moving. Use the camera PTZ lease.
    For a pickup survey, use only approved positions and pass `expected_view_id` to `pan_tilt_move`.
    Keep the returned `viewId`. A movement receipt alone cannot establish which frame the watcher saw.
    Wait for a stationary matching `viewId` at the watcher. Stop on a mismatch or an uncertain outcome.
    Park on a selected view for ongoing monitoring. Restore the starting view after a clean miss.
<!-- /bhms:block -->
- **Autonomous Night Vision (Zero-LLM-Cost BHMS Program):**
  - Use `set_night_vision(mode="on"|"off"|"auto")` inside a registered BHMS Program triggered by `vision/gpu_watcher`'s luminance watcher when `ambient_luma` drops below dark threshold or enters night hours.
<!-- bhms:block actions=[trigger_siren, set_privacy_mode] -->
- **Hazardous Controls (`trigger_siren`, `set_privacy_mode`):**
  - Both require an active lease and explicit `dryRun` preflight or human-authorized escalation.
  - NEVER sound the intruder siren casually during routine monitoring or testing unless a confirmed intruder emergency requires deterrence.
<!-- /bhms:block -->

## troubleshooting
- **`stream_active` is false or `capture_frame` times out:** Call `start_stream(quality="high", target_fps=3.0)` and check `get_diagnostics()`.
- **`LEASE_CONFLICT` on `pan_tilt_move`:** Another agent or patrol sweep holds `qubo/cam360/ptz`; wait for release or coordinate.
- **Displacement detector false alerts during PTZ:** `ptz_moving` is automatically raised during every pan/tilt command so `vision/gpu_watcher` pauses scene-diff evaluation while the camera rotates.

## shutdown_and_stop
Calling BHMS `stop` on `qubo/cam360` immediately:
1. Cancels any active `ptz_patrol_sweep` or motion operation.
2. Silences the intruder siren (`siren_active = false`) if active.
3. Revokes all active leases while keeping the camera safely online and observable.
4. Note (BHMS-SEC-042): BHMS software `stop` halts software commands and silences the siren over Qubo Cloud/MQTT; physically unplug power for absolute hardware isolation.
"""


class QuboBhmsController:
    """Bridges Qubo Cloud REST/MQTT/RTSPS (or SimSceneState) into a BHMS v0.4 DeviceServer."""

    def __init__(
        self,
        *,
        mode: str = "live",
        state_dir: Path | None = None,
        session_path: Path | None = None,
        presets_path: Path | None = None,
        device_uuid: str | None = None,
        auto_start_stream: bool = False,
        default_fps: float = 2.5,
        policy: Policy | None = None,
        token: str | None = None,
        sim_scene: SimSceneState | None = None,
    ) -> None:
        if mode not in ("live", "sim"):
            raise ValueError(f"mode must be 'live' or 'sim', got {mode!r}")
        self.mode = mode
        self.state_dir = state_dir
        self.session_path = session_path or (Path.home() / ".qubopy_session.json")
        self.presets_path = presets_path or (
            (state_dir / "presets.json") if state_dir else Path("/tmp/qubo_guardian_presets.json")
        )
        self.preferred_device_uuid = device_uuid
        self.auto_start_stream = auto_start_stream
        self.default_fps = default_fps

        # Shared state mirrored cleanly across both live & sim modes
        self.scene = sim_scene or SimSceneState()
        self.cam_uuid: str = device_uuid or ("sim-cam360-3mp" if mode == "sim" else "")
        self.cam_name: str = "Cam360 3MP"
        self.pan_deg = float(self.scene.pan_deg) if mode == "sim" else 0.0
        self.tilt_deg = float(self.scene.tilt_deg) if mode == "sim" else 0.0
        self.night_vision_mode: str = "auto"  # "auto" | "on" | "off"
        self.privacy_enabled: bool = False
        self.motion_tracking: bool = False
        self.led_enabled: bool = True
        self.wdr_enabled: bool = False
        self.osd_enabled: bool = True
        self.osd_prefix: str = "QUBO"
        self.rotation_deg: int = 0
        self.mirror_enabled: bool = False
        self.siren_active: bool = False
        self.baby_audio_alert: bool = False
        self.wifi_rssi_dbm: float | None = -34.0 if mode == "sim" else None
        self.camera_online: bool = False
        self.ptz_moving: bool = False
        # Opaque and per boot. Identical coordinates after a second command
        # must not make a pre-command exposure eligible for a new scan.
        self.view_id = secrets.token_hex(16)
        self.last_mqtt_event: str = "none"
        self.ambient_luma: float | None = None
        self.latest_frame: bytes | None = None
        self.latest_frame_w: int = 640
        self.latest_frame_h: int = 360
        self.latest_frame_at: float = 0.0
        self._frame_mono: float | None = None
        self._frame_event = asyncio.Event()
        self._siren_timer: asyncio.Task[None] | None = None
        self._ptz_settle_task: asyncio.Task[None] | None = None
        self._presets: dict[str, tuple[int, int]] = {"home": (0, 0)}
        self._shadow_overrides: dict[str, dict[str, Any]] = {}
        self.stop_invocations: int = 0

        self._camera_mgr: Any = None
        self._decoder: QuboLiveJpegDecoder | SimRoomStreamProducer | None = None

        # Build BHMS DeviceServer
        self.server = DeviceServer(
            "qubo-cam360-server",
            version="0.4.0",
            title="BHMS Qubo Smart Cam 360 3MP Server",
            instructions=(
                "Exposes the Qubo Smart Cam 360 3MP over BHMS v0.4. Read the Agent Manual "
                "before moving PTZ or invoking hazardous deterrent actions."
            ),
            state_dir=state_dir,
            store=None if state_dir is None else (state_dir / "qubo_cam360.db"),
            policy=policy,
            token=token,
            programs=True,
            include_clock_meta=True,
        )
        self.device = self._build_device()

    def _load_presets(self) -> None:
        if self.presets_path.exists():
            with contextlib.suppress(Exception):
                raw = json.loads(self.presets_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if isinstance(v, list) and len(v) == 2:
                            self._presets[str(k)] = (int(v[0]), int(v[1]))

    def _save_presets(self) -> None:
        with contextlib.suppress(Exception):
            self.presets_path.parent.mkdir(parents=True, exist_ok=True)
            self.presets_path.write_text(
                json.dumps({k: [v[0], v[1]] for k, v in self._presets.items()}, indent=2),
                encoding="utf-8",
            )

    def _mark_ptz_moving(self, settle_s: float = 2.0) -> None:
        self.view_id = secrets.token_hex(16)
        self.ptz_moving = True
        if self._ptz_settle_task is not None and not self._ptz_settle_task.done():
            self._ptz_settle_task.cancel()

        async def _clear() -> None:
            await asyncio.sleep(settle_s)
            # A superseded timer cannot clear a subsequent move.
            if self._ptz_settle_task is asyncio.current_task():
                self.ptz_moving = False

        self._ptz_settle_task = asyncio.create_task(_clear(), name="bhms-qubo-ptz-settle")

    def _reported_position(self, pan: float, tilt: float) -> None:
        if (pan, tilt) != (self.pan_deg, self.tilt_deg):
            self.view_id = secrets.token_hex(16)
            self.pan_deg, self.tilt_deg = pan, tilt

    def frame_age(self) -> float | None:
        return None if self._frame_mono is None else max(0.0, time.monotonic() - self._frame_mono)

    async def _store_frame(self, jpeg: bytes, width: int, height: int, luma: float) -> None:
        self.latest_frame, self.latest_frame_w, self.latest_frame_h = jpeg, width, height
        self.latest_frame_at, self._frame_mono = time.time(), time.monotonic()
        self.ambient_luma = round(luma, 1)
        await self.device.publish("ambient_luma", self.ambient_luma)
        await self.device.publish("frame_age_s", 0.0)
        self._frame_event.set()

    async def _forget_frame(self) -> None:
        self.latest_frame = self.ambient_luma = self._frame_mono = None
        self.latest_frame_at = 0.0
        self._frame_event.clear()
        for name in ("ambient_luma", "frame_age_s"):
            await self.device.publish(name, None, quality="unknown")

    async def _publish_wifi(self) -> None:
        # The cloud snapshot has no acquisition timestamp.
        await self.device.publish("wifi_rssi_dbm", self.wifi_rssi_dbm,
                                  quality="unknown" if self.wifi_rssi_dbm is None else "valid",
                                  latency_ms=None if self.mode == "live" else 0.0)

    async def _on_decoded_frame(
        self, jpeg_bytes: bytes, width: int, height: int, luma: float, meta: dict[str, Any]
    ) -> None:
        if self.privacy_enabled:
            return
        # Publishing properties can yield. Snapshot the decode's pose before
        # that await and never tag an old frame with a newer move's view ID.
        view = self.view_id
        frame_meta = {
            **meta,
            "decodedAt": time.time(),
            "viewId": view,
            "panDeg": self.pan_deg,
            "tiltDeg": self.tilt_deg,
            "ptzMoving": self.ptz_moving,
            "nightVisionMode": self.night_vision_mode,
            "privacyEnabled": self.privacy_enabled,
        }
        await self._store_frame(jpeg_bytes, width, height, luma)
        if self.privacy_enabled or self.view_id != view:
            return
        await self.device.push_frame(
            "video_jpeg",
            jpeg_bytes,
            media_type="image/jpeg",
            width=width,
            height=height,
            metadata=frame_meta,
        )

    async def _on_stream_reconnect(self, count: int, reason: str) -> None:
        self.device.emit(
            "qubo.stream_reconnected",
            severity="info",
            message=f"Qubo RTSPS stream re-minted ({reason}, count={count})",
            data={"reconnectCount": count, "reason": reason},
        )

    def _on_mqtt_event(self, payload: dict[str, Any]) -> None:
        # The account listener receives messages for every camera.
        source = payload.get("device_uuid")
        if self.mode == "live" and (not self.camera_online or not source):
            return
        if source is not None and source != self.cam_uuid:
            return
        svc = str(payload.get("service") or payload.get("type") or "unknown")
        ev_name = str(payload.get("event_name") or payload.get("message") or "event")
        params = payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {}
        if svc == "panTiltControl" and "horizontalVerticalPostion" in params:
            raw_pos = str(params["horizontalVerticalPostion"])
            parts = [p.strip() for p in raw_pos.split(",")]
            if len(parts) >= 2:
                with contextlib.suppress(ValueError):
                    self._reported_position(float(parts[0]), float(parts[1]))
        self.last_mqtt_event = f"{svc}:{ev_name}"[:120]
        if payload.get("type") == "mqtt_event":
            self.device.emit(
                "qubo.mqtt_event",
                severity="warning" if any(k in ev_name.lower() for k in ("person", "baby", "motion", "alarm")) else "info",
                message=f"Qubo MQTT {svc}/{ev_name}",
                data={"service": svc, "eventName": ev_name, "parameters": json.dumps(params)[:500]},
            )

    def _select_camera(self, cameras: list[dict[str, Any]]) -> dict[str, Any]:
        matches = [c for c in cameras if self.preferred_device_uuid is None
                   or c.get("device_id") == self.preferred_device_uuid]
        if len(matches) != 1 or not matches[0].get("device_id"):
            raise RuntimeError("Expected one matching Qubo camera. Check --device-uuid and the account's cameras.")
        return matches[0]

    def _sync_from_live_camera_dict(self, info: dict[str, Any]) -> None:
        if self.cam_uuid and str(info.get("device_id")) != self.cam_uuid:
            raise ValueError("Camera identity changed during status refresh")
        self.cam_uuid = str(info.get("device_id") or self.cam_uuid)
        self.cam_name = str(info.get("name") or self.cam_name)
        ptz = info.get("ptz") or {}
        self._reported_position(float(ptz.get("x", self.pan_deg)), float(ptz.get("y", self.tilt_deg)))
        self.privacy_enabled = bool(info.get("privacy_mode", False))
        nm = str(info.get("night_mode", "auto")).lower()
        self.night_vision_mode = "on" if nm == "true" else ("off" if nm == "false" else "auto")
        self.motion_tracking = bool(info.get("motion_tracking", False))
        self.siren_active = bool(info.get("siren", False))
        net = info.get("network") or {}
        self.wifi_rssi_dbm = None
        with contextlib.suppress(TypeError, ValueError, OverflowError):
            rssi = float(net.get("wifi_rssi"))
            if math.isfinite(rssi):
                self.wifi_rssi_dbm = round(rssi, 1)
        svcs = info.get("services") or {}
        rec_cfg = svcs.get("recordingConfig") or {}
        if "LEDState" in rec_cfg:
            self.led_enabled = str(rec_cfg["LEDState"]).lower() in ("enable", "true", "1", "on")
        wdr = svcs.get("wdrModeState") or {}
        if "state" in wdr:
            self.wdr_enabled = str(wdr["state"]).lower() in ("enable", "true", "1", "on")
        osd = svcs.get("osdSettings") or {}
        if "state" in osd:
            self.osd_enabled = str(osd["state"]).lower() in ("enable", "true", "1", "on")
        if "prefix" in osd:
            self.osd_prefix = str(osd["prefix"])
        baby = svcs.get("babyMonitoring") or {}
        if "state" in baby:
            self.baby_audio_alert = str(baby["state"]).lower() in ("enable", "true", "1", "on")
        rot = svcs.get("videoRotation") or {}
        if "rotation" in rot:
            with contextlib.suppress(Exception):
                self.rotation_deg = 180 if int(rot["rotation"]) == 180 else 0
        if "mirror" in rot:
            self.mirror_enabled = str(rot["mirror"]).lower() in ("true", "1", "enable")

    def _build_device(self) -> Any:
        dev = self.server.device(
            "cam360",
            name="Qubo Smart Cam 360 3MP",
            description=(
                "Motorized 360° PTZ room camera (HCP01 / 2304x1296 HEVC sensor) with night vision, "
                "privacy shutter, intruder siren, baby-cry audio alert, live JPEG stream, and MQTT telemetry."
            ),
            capabilities=[
                "bhms.vision.camera",
                "bhms.motion.ptz",
                "bhms.audio.alert",
                "bhms.security.deterrent",
            ],
            tags=["qubo", "cam360", "hcp01", self.mode],
            resources=["cam360/ptz", "cam360/vision", "cam360/audio", "cam360/stream"],
            identity={
                "manufacturer": "Hero Electronix / Qubo",
                "model": "Cam360 3MP (HCP01)",
                "firmwareVersion": "cam3602K3MP14",
            },
        )
        dev.set_manual(QUBO_CAM360_MANUAL)
        dev.stream(
            "video_jpeg",
            media_type="image/jpeg",
            direction="source",
            description="Continuous live JPEG video frames decoded from Qubo Cam360 RTSPS feed (drop-oldest backpressure).",
        )
        dev.event(
            "qubo.mqtt_event",
            data=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["service", "eventName", "parameters"],
                "properties": {
                    "service": {"type": "string"},
                    "eventName": {"type": "string"},
                    "parameters": {"type": "string"},
                },
            }),
            description="Real-time telemetry event from Qubo Cloud MQTT broker (motion, person, baby-cry, PTZ).",
        )
        dev.event(
            "qubo.stream_reconnected",
            data=Schema({
                "type": "object",
                "additionalProperties": False,
                "required": ["reconnectCount", "reason"],
                "properties": {
                    "reconnectCount": {"type": "integer", "x-bhms-unit": "1"},
                    "reason": {"type": "string"},
                },
            }),
            description="Emitted when the ephemeral Qubo Wowza RTSPS session rotates and auto-remints cleanly.",
        )

        # ---- Properties ----
        reported = "simulated" if self.mode == "sim" else "reported"
        measured = "simulated" if self.mode == "sim" else "measured"

        @dev.property(unit="deg", evidence=reported, description="Current motorized pan coordinate (-1000..+1000 spans full 360°; ±1000 = directly behind).")
        def pan_deg() -> float:
            return round(self.pan_deg, 1)

        @dev.property(unit="deg", evidence=reported, description="Current motorized tilt coordinate (-500 floor .. -200 eye/desk .. 0 upper wall/ceiling).")
        def tilt_deg() -> float:
            return round(self.tilt_deg, 1)

        @dev.property(evidence=reported, description="Night vision IR mode ('auto', 'on', or 'off').")
        def night_vision_mode() -> OneOf("auto", "on", "off"):  # type: ignore[valid-type]
            return self.night_vision_mode

        @dev.property(evidence=reported, description="True when privacy shutter is closed and sensor is disabled.")
        def privacy_enabled() -> bool:
            return self.privacy_enabled

        @dev.property(evidence=reported, description="True when camera hardware auto-motion-tracking is enabled.")
        def motion_tracking() -> bool:
            return self.motion_tracking

        @dev.property(evidence=reported, description="Camera status LED enabled state.")
        def led_enabled() -> bool:
            return self.led_enabled

        @dev.property(evidence=reported, description="Wide Dynamic Range (WDR) enabled state.")
        def wdr_enabled() -> bool:
            return self.wdr_enabled

        @dev.property(evidence=reported, description="On-Screen Display (OSD) watermark enabled state.")
        def osd_enabled() -> bool:
            return self.osd_enabled

        @dev.property(evidence=reported, description="True while the deterrent intruder siren is actively sounding.")
        def siren_active() -> bool:
            return self.siren_active

        @dev.property(evidence=reported, description="True when Qubo baby-cry audio monitoring alert is enabled.")
        def baby_audio_alert() -> bool:
            return self.baby_audio_alert

        @dev.property(evidence=measured, description="True when the live video_jpeg frame stream is running.")
        def stream_active() -> bool:
            return bool(self._decoder is not None and self._decoder.running)

        @dev.property(unit="Hz", evidence=measured, description="Measured live decoded JPEG frame rate.")
        def stream_fps() -> float:
            return float(self._decoder.measured_fps) if self._decoder is not None else 0.0

        @dev.property(unit="1", evidence=measured, description="Cumulative Wowza RTSPS auto-remint reconnect count.")
        def stream_reconnects() -> int:
            return int(self._decoder.reconnect_count) if self._decoder is not None else 0

        @dev.property(unit="s", schema=float, evidence=measured,
                      description="Age in seconds since local decode. Use fresh for a current age.")
        def frame_age_s() -> Reading:
            age = self.frame_age()
            return Reading(None, quality="unknown") if age is None else Reading(round(age, 2))

        # Each decoded frame produces one sample. Re-reading cannot create a new exposure.
        dev.property(name="ambient_luma", schema=float, unit="1", evidence=measured, validity_ms=3000,
                     description="Mean luminance of the last decoded frame. Check quality and ageMs.")
        dev.property(name="wifi_rssi_dbm", schema=float, unit="dBm", evidence=reported,
                     description="Last camera Wi-Fi RSSI. Live cloud acquisition time is unknown.")

        @dev.property(evidence=measured, description="True when camera session is connected and responsive.")
        def camera_online() -> bool:
            return self.camera_online

        @dev.property(evidence=reported, description="True while motorized PTZ is actively moving or settling.")
        def ptz_moving() -> bool:
            return self.ptz_moving

        @dev.property(evidence=reported, description="Opaque camera view ID. Match stationary stream metadata after a move.")
        def view_id() -> str:
            return self.view_id

        @dev.property(evidence=reported, description="Most recent MQTT service:event received from Qubo Cloud.")
        def last_mqtt_event() -> str:
            return self.last_mqtt_event

        # ---- Actions ----
        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=20_000,
            requires_lease=True, resources=["cam360/ptz"],
            description=(
                "Move motorized PTZ head to absolute hardware coordinates (x: -1000..+1000 full 360° pan where ±1000 is "
                "directly behind; y: -500 floor .. -200 eye/desk .. 0 upper wall/ceiling). "
                "Returns the reported position and a new viewId. Require a stationary frame matching that ID before "
                "evaluating the view. Set expected_view_id to require the current stationary view before moving."
            ),
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["panDeg", "tiltDeg", "viewId"],
                "properties": {
                    "viewId": {"type": "string"},
                    "panDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "tiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                },
            }),
        )
        async def pan_tilt_move(
            ctx: Any,
            x: Range(-1000.0, 1000.0, unit="deg"),  # type: ignore[valid-type]
            y: Range(-500.0, 150.0, unit="deg"),  # type: ignore[valid-type]
            settle_ms: Range(0, 8000, unit="ms") = 3000,  # type: ignore[valid-type]
            expected_view_id: Text(max_length=64) = "",  # type: ignore[valid-type]
        ) -> dict[str, Any]:
            if expected_view_id and (expected_view_id != self.view_id or self.ptz_moving
                                     or self.privacy_enabled or self.motion_tracking):
                raise DeviceFault("Camera view changed, moving, private or tracking", code="PRECONDITION_FAILED",
                                  proof="no movement requested", effect="none")
            ix, iy = int(round(x)), int(round(y))
            dist = max(abs(ix - int(round(self.pan_deg))), abs(iy - int(round(self.tilt_deg))))
            extra_s = min(3.5, (dist / 1000.0) * 2.5) if (self.mode == "live" and settle_ms > 0) else 0.0
            wait_s = ((float(settle_ms) / 1000.0) + extra_s) if self.mode == "live" else 0.0
            self._mark_ptz_moving(max(2.2, wait_s + 0.5) if self.mode == "live" else 0.15)
            if self.mode == "live":
                assert self._camera_mgr is not None
                res = await self._camera_mgr.set_ptz(self.cam_uuid, x=ix, y=iy)
                self.pan_deg = float(res["x"])
                self.tilt_deg = float(res["y"])
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
                    self._frame_event.clear()
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self._frame_event.wait(), timeout=2.5)
            else:
                self.pan_deg = float(ix)
                self.tilt_deg = float(iy)
                self.scene.pan_deg = self.pan_deg
                self.scene.tilt_deg = self.tilt_deg
            # Start a distinct interval only after command acknowledgement.
            # Frames decoded during an in-flight request have a different ID.
            self.view_id = secrets.token_hex(16)
            return {"panDeg": self.pan_deg, "tiltDeg": self.tilt_deg, "viewId": self.view_id}

        @dev.action(
            effect="reversible", idempotency="relative", max_duration_ms=20_000,
            requires_lease=True, resources=["cam360/ptz"],
            description="Nudge motorized PTZ head by relative delta (dx, dy) within x∈[-1000..1000], y∈[-500..150] and wait for settle + fresh frame.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["panDeg", "tiltDeg"],
                "properties": {
                    "panDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "tiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                },
            }),
        )
        async def pan_tilt_step(
            ctx: Any,
            dx: Range(-1000.0, 1000.0, unit="deg") = 0.0,  # type: ignore[valid-type]
            dy: Range(-500.0, 500.0, unit="deg") = 0.0,  # type: ignore[valid-type]
            settle_ms: Range(0, 8000, unit="ms") = 2200,  # type: ignore[valid-type]
        ) -> dict[str, Any]:
            nx = max(-1000, min(1000, int(round(self.pan_deg + dx))))
            ny = max(-500, min(150, int(round(self.tilt_deg + dy))))
            wait_s = (float(settle_ms) / 1000.0) if self.mode == "live" else 0.0
            self._mark_ptz_moving(max(2.2, wait_s + 0.5) if self.mode == "live" else 0.15)
            if self.mode == "live":
                assert self._camera_mgr is not None
                res = await self._camera_mgr.set_ptz(self.cam_uuid, x=nx, y=ny)
                self.pan_deg = float(res["x"])
                self.tilt_deg = float(res["y"])
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
                    self._frame_event.clear()
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self._frame_event.wait(), timeout=2.5)
            else:
                self.pan_deg = float(nx)
                self.tilt_deg = float(ny)
                self.scene.pan_deg = self.pan_deg
                self.scene.tilt_deg = self.tilt_deg
            return {"panDeg": self.pan_deg, "tiltDeg": self.tilt_deg}

        @dev.action(
            effect="reversible", idempotency="idempotent", max_duration_ms=120_000,
            cancel="supported", requires_lease=True, resources=["cam360/ptz"],
            description=(
                "Perform a TRUE complete end-to-end 360° room panorama scan spanning x=-1000..+1000 (front, sides, AND "
                "directly behind the camera), plus upper walls/AC/ceiling (y=0) and low floor/rug (y=-450), waiting "
                "dynamically for motor settle + fresh video frame at every stop, capturing all JPEG frames for multimodal "
                "inspection, and automatically restoring original PTZ position."
            ),
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["framesCaptured", "restoredHome", "originPanDeg", "originTiltDeg", "frames"],
                "properties": {
                    "framesCaptured": {"type": "integer", "x-bhms-unit": "1"},
                    "restoredHome": {"type": "boolean"},
                    "originPanDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "originTiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "frames": {
                        "type": "array",
                        "items": {
                            "type": "object", "additionalProperties": False,
                            "required": ["angleLabel", "panDeg", "tiltDeg", "blobId", "mediaType", "width", "height", "ambientLuma"],
                            "properties": {
                                "angleLabel": {"type": "string"},
                                "panDeg": {"type": "number", "x-bhms-unit": "deg"},
                                "tiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                                "blobId": {"type": "string"},
                                "mediaType": {"type": "string"},
                                "width": {"type": "integer", "x-bhms-unit": "1"},
                                "height": {"type": "integer", "x-bhms-unit": "1"},
                                "ambientLuma": {"type": "number", "x-bhms-unit": "1"},
                            },
                        },
                    },
                },
            }),
        )
        async def scan_room_360(
            ctx: Any,
            include_upper: bool = True,
            include_floor: bool = True,
            pan_stops: Schema({"type": "integer", "minimum": 4, "maximum": 8, "x-bhms-unit": "1"}) = 6,  # type: ignore[valid-type]
            tilt_lower: Range(-450.0, 0.0, unit="deg") = -200.0,  # type: ignore[valid-type]
            tilt_upper: Range(-100.0, 100.0, unit="deg") = 0.0,  # type: ignore[valid-type]
            settle_ms: Range(100, 8000, unit="ms") = 2400,  # type: ignore[valid-type]
            restore_home: bool = True,
        ) -> dict[str, Any]:
            orig_x, orig_y = int(round(self.pan_deg)), int(round(self.tilt_deg))
            n_pan = int(pan_stops)
            # Evenly span -1000..+1000 (TRUE full 360° physical pan circle — -1000 & +1000 meet directly behind!)
            step = 2000.0 / max(1, n_pan - 1)
            waypoints: list[tuple[str, int, int]] = [
                (f"eye_360_{i + 1}_of_{n_pan}", int(round(-1000.0 + i * step)), int(round(tilt_lower)))
                for i in range(n_pan)
            ]
            if include_upper:
                # Sweep BACK from +800 -> 0 -> -800 at y=0 (covers upper walls, split AC unit, tube light, ceiling)
                for idx, up_x in enumerate((800, 0, -800), start=1):
                    waypoints.append((f"upper_walls_ceiling_{idx}_of_3", up_x, int(round(tilt_upper))))
            if include_floor:
                # Steep downward floor/rug check at center
                waypoints.append(("low_floor_rug_1_of_1", 0, -450))

            if self.mode == "live" and (self._decoder is None or not self._decoder.running):
                await self.ensure_stream_started(quality="high", target_fps=self.default_fps)

            captured: list[dict[str, Any]] = []
            base_wait_s = (float(settle_ms) / 1000.0) if self.mode == "live" else 0.05
            restored = False

            try:
                prev_x, prev_y = orig_x, orig_y
                for idx, (label, tx, ty) in enumerate(waypoints):
                    if ctx.cancelled.is_set():
                        raise Canceled(detail=f"scan canceled after {len(captured)} frames")
                    if self.privacy_enabled:
                        raise DeviceFault("Panorama unavailable while privacy mode is active")
                    # Distance-proportional settle time so long motor swings (e.g. 1000 units) arrive completely still!
                    dist = max(abs(tx - prev_x), abs(ty - prev_y))
                    extra_s = min(4.0, (dist / 1000.0) * 3.0) if self.mode == "live" else 0.0
                    stop_wait_s = base_wait_s + extra_s
                    self._mark_ptz_moving(max(2.5, stop_wait_s + 1.0) if self.mode == "live" else 0.1)
                    if self.mode == "live":
                        assert self._camera_mgr is not None
                        res = await self._camera_mgr.set_ptz(self.cam_uuid, x=tx, y=ty)
                        self.pan_deg, self.tilt_deg = float(res["x"]), float(res["y"])
                        if await ctx.wait_cancelled(stop_wait_s):
                            raise Canceled(detail="scan canceled during camera movement")
                        # Wait for a genuinely fresh post-rotation frame from Wowza
                        self._frame_event.clear()
                        try:
                            await asyncio.wait_for(self._frame_event.wait(), timeout=6.0)
                        except asyncio.TimeoutError:
                            if self._decoder is not None and (self.frame_age() is None or self.frame_age() > 5.0):
                                self._decoder.force_reconnect("scan-360-stale")
                                with contextlib.suppress(asyncio.TimeoutError):
                                    await asyncio.wait_for(self._frame_event.wait(), timeout=10.0)
                        if not self._frame_event.is_set():
                            raise DeviceFault("No fresh frame at this camera position", partial=label)
                    else:
                        self.pan_deg, self.tilt_deg = float(tx), float(ty)
                        self.scene.pan_deg, self.scene.tilt_deg = self.pan_deg, self.tilt_deg
                        await self._store_frame(*render_sim_room_jpeg(self.scene))
                        if await ctx.wait_cancelled(stop_wait_s):
                            raise Canceled(detail="scan canceled during camera movement")
                    prev_x, prev_y = tx, ty

                    if ctx.cancelled.is_set():
                        raise Canceled(detail="scan canceled before exposure")
                    if not self.latest_frame or self.privacy_enabled:
                        raise DeviceFault("Missing panorama exposure", partial=label)
                    blob = self.server.blobs.write(self.latest_frame, "image/jpeg")
                    captured.append({
                        "angleLabel": label,
                        "panDeg": round(self.pan_deg, 1),
                        "tiltDeg": round(self.tilt_deg, 1),
                        "blobId": blob["blobId"],
                        "mediaType": "image/jpeg",
                        "width": self.latest_frame_w,
                        "height": self.latest_frame_h,
                        "ambientLuma": self.ambient_luma,
                    })
                    await ctx.progress(idx + 1, len(waypoints))
            finally:
                if restore_home and not ctx.cancelled.is_set() and not self.privacy_enabled:
                    with contextlib.suppress(Exception):
                        self._mark_ptz_moving(2.5 if self.mode == "live" else 0.1)
                        if self.mode == "live" and self._camera_mgr is not None:
                            res = await self._camera_mgr.set_ptz(self.cam_uuid, x=orig_x, y=orig_y)
                            self.pan_deg, self.tilt_deg = float(res["x"]), float(res["y"])
                        else:
                            self.pan_deg, self.tilt_deg = float(orig_x), float(orig_y)
                            self.scene.pan_deg, self.scene.tilt_deg = self.pan_deg, self.tilt_deg
                        restored = True

            return {
                "framesCaptured": len(captured),
                "restoredHome": restored,
                "originPanDeg": float(orig_x),
                "originTiltDeg": float(orig_y),
                "frames": captured,
            }

        @dev.action(
            effect="none", idempotency="idempotent", max_duration_ms=2000,
            resources=["cam360/ptz"],
            description="Save the current PTZ coordinates under a named preset.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["name", "panDeg", "tiltDeg"],
                "properties": {
                    "name": {"type": "string"},
                    "panDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "tiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                },
            }),
        )
        async def ptz_preset_save(ctx: Any, name: Text(min_length=1, max_length=48)) -> dict[str, Any]:  # type: ignore[valid-type]
            self._presets[name] = (int(round(self.pan_deg)), int(round(self.tilt_deg)))
            self._save_presets()
            return {"name": name, "panDeg": float(self._presets[name][0]), "tiltDeg": float(self._presets[name][1])}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=10_000,
            requires_lease=True, resources=["cam360/ptz"],
            description="Move PTZ head to a previously saved named preset (e.g. 'home').",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["name", "panDeg", "tiltDeg"],
                "properties": {
                    "name": {"type": "string"},
                    "panDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "tiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                },
            }),
        )
        async def ptz_preset_goto(ctx: Any, name: Text(min_length=1, max_length=48)) -> dict[str, Any]:  # type: ignore[valid-type]
            if name not in self._presets:
                raise BhmsError("INVALID_ARGUMENT", f"unknown PTZ preset {name!r}", field="name",
                                hint=f"known presets: {sorted(self._presets)}")
            tx, ty = self._presets[name]
            self._mark_ptz_moving(2.2 if self.mode == "live" else 0.15)
            if self.mode == "live":
                assert self._camera_mgr is not None
                res = await self._camera_mgr.set_ptz(self.cam_uuid, x=tx, y=ty)
                self.pan_deg, self.tilt_deg = float(res["x"]), float(res["y"])
            else:
                self.pan_deg, self.tilt_deg = float(tx), float(ty)
                self.scene.pan_deg, self.scene.tilt_deg = self.pan_deg, self.tilt_deg
            return {"name": name, "panDeg": self.pan_deg, "tiltDeg": self.tilt_deg}

        @dev.action(
            effect="reversible", idempotency="idempotent", max_duration_ms=60_000,
            cancel="supported", requires_lease=True, resources=["cam360/ptz"],
            description="Execute a multi-waypoint PTZ room patrol sweep; immediately interruptible by cancel or stop.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["visited", "panDeg", "tiltDeg"],
                "properties": {
                    "visited": {"type": "integer", "x-bhms-unit": "1"},
                    "panDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "tiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                },
            }),
        )
        async def ptz_patrol_sweep(
            ctx: Any,
            waypoints: Schema({
                "type": "array", "minItems": 1, "maxItems": 12,
                "items": {
                    "type": "object", "additionalProperties": False, "required": ["x", "y"],
                    "properties": {
                        "x": {"type": "number", "x-bhms-unit": "deg", "minimum": -1000, "maximum": 1000},
                        "y": {"type": "number", "x-bhms-unit": "deg", "minimum": -500, "maximum": 150},
                    },
                },
            }),  # type: ignore[valid-type]
            dwell_ms: Range(100, 10_000, unit="ms") = 1500,  # type: ignore[valid-type]
        ) -> dict[str, Any]:
            visited = 0
            for idx, wp in enumerate(waypoints):
                if ctx.cancelled.is_set():
                    break
                ix, iy = int(round(wp["x"])), int(round(wp["y"]))
                self._mark_ptz_moving(max(0.2, dwell_ms / 1000.0))
                if self.mode == "live":
                    assert self._camera_mgr is not None
                    res = await self._camera_mgr.set_ptz(self.cam_uuid, x=ix, y=iy)
                    self.pan_deg, self.tilt_deg = float(res["x"]), float(res["y"])
                else:
                    self.pan_deg, self.tilt_deg = float(ix), float(iy)
                    self.scene.pan_deg, self.scene.tilt_deg = self.pan_deg, self.tilt_deg
                visited += 1
                await ctx.progress(visited, len(waypoints))
                if idx < len(waypoints) - 1:
                    if await ctx.wait_cancelled(dwell_ms / 1000.0):
                        break
            return {"visited": visited, "panDeg": self.pan_deg, "tiltDeg": self.tilt_deg}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=8000,
            resources=["cam360/vision"],
            description="Set camera IR night vision mode ('auto', 'on', or 'off').",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["mode"],
                "properties": {"mode": {"type": "string", "enum": ["auto", "on", "off"]}},
            }),
        )
        async def set_night_vision(ctx: Any, mode: OneOf("auto", "on", "off")) -> dict[str, Any]:  # type: ignore[valid-type]
            qubo_val = "true" if mode == "on" else ("false" if mode == "off" else "auto")
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_night_mode(self.cam_uuid, qubo_val)
            else:
                self.scene.night_vision_ir_active = (mode == "on") or (mode == "auto" and self.scene.ambient_light < 0.35)
            self.night_vision_mode = mode
            return {"mode": mode}

        @dev.action(
            effect="hazardous", idempotency="absolute", max_duration_ms=8000,
            requires_lease=True, resources=["cam360/vision"],
            description="Enable or disable privacy lens shutter (disables live video capture when enabled).",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["privacyEnabled"],
                "properties": {"privacyEnabled": {"type": "boolean"}},
            }),
        )
        async def set_privacy_mode(ctx: Any, enabled: bool) -> dict[str, Any]:
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_privacy_mode(self.cam_uuid, enabled)
            else:
                self.scene.privacy_shutter_closed = enabled
            self.privacy_enabled = enabled
            if enabled:
                await self._forget_frame()
            return {"privacyEnabled": enabled}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=8000,
            resources=["cam360/ptz"],
            description="Enable or disable on-camera hardware auto motion tracking.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["enabled"],
                "properties": {"enabled": {"type": "boolean"}},
            }),
        )
        async def set_motion_tracking(ctx: Any, enabled: bool) -> dict[str, Any]:
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_motion_tracking(self.cam_uuid, enabled)
            self.motion_tracking = enabled
            return {"enabled": enabled}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=8000,
            resources=["cam360/vision"],
            description="Enable or disable camera front status LED.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["enabled"],
                "properties": {"enabled": {"type": "boolean"}},
            }),
        )
        async def set_led(ctx: Any, enabled: bool) -> dict[str, Any]:
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_service_attribute(
                    self.cam_uuid, "recordingConfig", "LEDState", "enable" if enabled else "disable"
                )
            self.led_enabled = enabled
            return {"enabled": enabled}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=8000,
            resources=["cam360/vision"],
            description="Enable or disable Wide Dynamic Range (WDR) exposure balancing.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["enabled"],
                "properties": {"enabled": {"type": "boolean"}},
            }),
        )
        async def set_wdr(ctx: Any, enabled: bool) -> dict[str, Any]:
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_service_attribute(
                    self.cam_uuid, "wdrModeState", "state", "enable" if enabled else "disable"
                )
            self.wdr_enabled = enabled
            return {"enabled": enabled}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=8000,
            resources=["cam360/vision"],
            description="Configure On-Screen Display (OSD) timestamp overlay.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["enabled", "prefix"],
                "properties": {"enabled": {"type": "boolean"}, "prefix": {"type": "string"}},
            }),
        )
        async def set_osd(ctx: Any, enabled: bool, prefix: Text(min_length=1, max_length=24) = "QUBO") -> dict[str, Any]:  # type: ignore[valid-type]
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_service_attribute(
                    self.cam_uuid, "osdSettings", "state", "enable" if enabled else "disable"
                )
            self.osd_enabled = enabled
            self.osd_prefix = prefix
            return {"enabled": enabled, "prefix": prefix}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=8000,
            resources=["cam360/vision"],
            description="Set image rotation (0 or 180 degrees) and horizontal mirror.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["degrees", "mirror"],
                "properties": {
                    "degrees": {"type": "integer", "enum": [0, 180], "x-bhms-unit": "deg"},
                    "mirror": {"type": "boolean"},
                },
            }),
        )
        async def set_rotation(
            ctx: Any,
            degrees: Schema({"type": "integer", "enum": [0, 180], "x-bhms-unit": "deg"}),  # type: ignore[valid-type]
            mirror: bool = False,
        ) -> dict[str, Any]:
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_service_attribute(self.cam_uuid, "videoRotation", "rotation", str(degrees))
                await self._camera_mgr.set_service_attribute(self.cam_uuid, "videoRotation", "mirror", str(mirror).lower())
            self.rotation_deg = int(degrees)
            self.mirror_enabled = mirror
            return {"degrees": self.rotation_deg, "mirror": self.mirror_enabled}

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=8000,
            resources=["cam360/audio"],
            description="Enable or disable on-camera baby-cry / audio distress monitoring alert.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["enabled"],
                "properties": {"enabled": {"type": "boolean"}},
            }),
        )
        async def set_baby_audio_alert(ctx: Any, enabled: bool) -> dict[str, Any]:
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_service_attribute(
                    self.cam_uuid, "babyMonitoring", "state", "enable" if enabled else "disable"
                )
            self.baby_audio_alert = enabled
            return {"enabled": enabled}

        @dev.action(
            effect="hazardous", idempotency="absolute", max_duration_ms=10_000,
            requires_lease=True, resources=["cam360/audio"],
            description=(
                "HAZARDOUS DETERRENT: Sound or silence the camera's loud intruder siren (auto-stops after duration_s; "
                "immediately silenced on BHMS stop). Always verify with dryRun first unless confirmed emergency."
            ),
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["sirenActive", "autoStopSeconds"],
                "properties": {
                    "sirenActive": {"type": "boolean"},
                    "autoStopSeconds": {"type": "number", "x-bhms-unit": "s"},
                },
            }),
        )
        async def trigger_siren(
            ctx: Any,
            enabled: bool,
            duration_s: Range(1.0, 30.0, unit="s") = 5.0,  # type: ignore[valid-type]
        ) -> dict[str, Any]:
            if self._siren_timer is not None and not self._siren_timer.done():
                self._siren_timer.cancel()
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_siren(self.cam_uuid, enabled)
            self.siren_active = enabled
            if enabled:
                async def _auto_off() -> None:
                    try:
                        await asyncio.sleep(duration_s)
                        if self.siren_active:
                            if self.mode == "live" and self._camera_mgr is not None:
                                with contextlib.suppress(Exception):
                                    await self._camera_mgr.set_siren(self.cam_uuid, False)
                            self.siren_active = False
                    except asyncio.CancelledError:
                        pass
                self._siren_timer = asyncio.create_task(_auto_off(), name="bhms-qubo-siren-autooff")
            return {"sirenActive": self.siren_active, "autoStopSeconds": float(duration_s if enabled else 0.0)}

        @dev.action(
            effect="reversible", idempotency="idempotent", max_duration_ms=15_000,
            resources=["cam360/stream"],
            description="Start continuous live JPEG frame streaming onto BHMS stream 'video_jpeg'.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["running", "targetFps", "mode"],
                "properties": {
                    "running": {"type": "boolean"},
                    "targetFps": {"type": "number", "x-bhms-unit": "Hz"},
                    "mode": {"type": "string"},
                },
            }),
        )
        async def start_stream(
            ctx: Any,
            quality: OneOf("high", "low") = "high",  # type: ignore[valid-type]
            target_fps: Range(0.5, 15.0, unit="Hz") = 3.0,  # type: ignore[valid-type]
        ) -> dict[str, Any]:
            await self.ensure_stream_started(quality=quality, target_fps=float(target_fps))
            return {"running": True, "targetFps": float(target_fps), "mode": self.mode}

        @dev.action(
            effect="reversible", idempotency="idempotent", max_duration_ms=8000,
            resources=["cam360/stream"],
            description="Stop live video_jpeg streaming.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["running"],
                "properties": {"running": {"type": "boolean"}},
            }),
        )
        async def stop_stream(ctx: Any) -> dict[str, Any]:
            await self.stop_stream_decoder()
            return {"running": False}

        @dev.action(
            effect="reversible", idempotency="idempotent", max_duration_ms=10_000,
            resources=["cam360/stream"],
            description="Force an immediate upstream Wowza RTSPS re-mint / stream reconnect.",
            output=Schema({
                "type": "object", "additionalProperties": False, "required": ["reconnecting", "reconnects"],
                "properties": {
                    "reconnecting": {"type": "boolean"},
                    "reconnects": {"type": "integer", "x-bhms-unit": "1"},
                },
            }),
        )
        async def reconnect_stream(ctx: Any) -> dict[str, Any]:
            if self._decoder is None or not self._decoder.running:
                await self.ensure_stream_started(quality="high", target_fps=self.default_fps)
            else:
                self._decoder.force_reconnect("bhms-reconnect-action")
            return {
                "reconnecting": True,
                "reconnects": int(self._decoder.reconnect_count) if self._decoder is not None else 0,
            }

        @dev.action(
            effect="none", idempotency="idempotent", max_duration_ms=22_000,
            resources=["cam360/stream"],
            description=(
                "Capture an immediate fresh JPEG snapshot from the camera and store it in BHMS BlobStore "
                "(auto-projected as a multimodal image to LLM agents). Automatically forces a stream "
                "re-mint if the current video frame is stale (> 3.5 s old)."
            ),
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["blobId", "mediaType", "width", "height", "ambientLuma", "panDeg", "tiltDeg", "frameAgeSeconds"],
                "properties": {
                    "blobId": {"type": "string"},
                    "mediaType": {"type": "string"},
                    "width": {"type": "integer", "x-bhms-unit": "1"},
                    "height": {"type": "integer", "x-bhms-unit": "1"},
                    "ambientLuma": {"type": "number", "x-bhms-unit": "1"},
                    "panDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "tiltDeg": {"type": "number", "x-bhms-unit": "deg"},
                    "frameAgeSeconds": {"type": "number", "x-bhms-unit": "s"},
                },
            }),
        )
        async def capture_frame(ctx: Any) -> dict[str, Any]:
            if self.privacy_enabled:
                raise DeviceFault("Privacy mode is enabled")
            if self.mode == "sim":
                await self._store_frame(*render_sim_room_jpeg(self.scene))
            elif self.mode == "live":
                age = self.frame_age()
                if age is None or age > 3.5:
                    self._frame_event.clear()
                    if self._decoder is None or not self._decoder.running:
                        await self.ensure_stream_started(quality="high", target_fps=self.default_fps)
                    else:
                        LOGGER.warning("capture_frame missing a recent frame. Reconnecting.")
                        self._decoder.force_reconnect("stale-frame")
                    try:
                        await asyncio.wait_for(self._frame_event.wait(), timeout=16.0)
                    except asyncio.TimeoutError:
                        raise BhmsError(
                            "DEVICE_UNAVAILABLE",
                            "timed out waiting for fresh live Qubo RTSPS frame",
                            may_have_acted=False,
                            retry="backoff",
                            hint="another client may be holding Qubo's single-consumer Wowza stream; retry in a few seconds",
                        ) from None
            age = self.frame_age()
            if self.privacy_enabled or self.latest_frame is None or age is None or age > 3.5:
                raise DeviceFault("No recent frame available")
            blob = self.server.blobs.write(self.latest_frame, "image/jpeg")
            age_now = round(age, 2)
            return {
                "blobId": blob["blobId"],
                "mediaType": "image/jpeg",
                "width": self.latest_frame_w,
                "height": self.latest_frame_h,
                "ambientLuma": self.ambient_luma,
                "panDeg": round(self.pan_deg, 1),
                "tiltDeg": round(self.tilt_deg, 1),
                "frameAgeSeconds": age_now,
            }

        @dev.action(
            effect="none", idempotency="idempotent", max_duration_ms=10_000,
            description="Return live camera diagnostics (network, stream metrics, MQTT status, presets).",
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["mode", "deviceUuid", "cameraOnline", "streamActive", "streamFps", "reconnects", "presetsJson"],
                "properties": {
                    "mode": {"type": "string"},
                    "deviceUuid": {"type": "string"},
                    "cameraOnline": {"type": "boolean"},
                    "streamActive": {"type": "boolean"},
                    "streamFps": {"type": "number", "x-bhms-unit": "Hz"},
                    "reconnects": {"type": "integer", "x-bhms-unit": "1"},
                    "wifiRssiDbm": {"type": "number", "x-bhms-unit": "dBm"},
                    "presetsJson": {"type": "string"},
                },
            }),
        )
        async def get_diagnostics(ctx: Any) -> dict[str, Any]:
            if self.mode == "live" and self._camera_mgr is not None:
                try:
                    refreshed = await self._camera_mgr.refresh_camera(self.cam_uuid)
                    self._sync_from_live_camera_dict(refreshed)
                except Exception:
                    self.wifi_rssi_dbm = None
                await self._publish_wifi()
                if self.privacy_enabled:
                    await self._forget_frame()
            return {
                "mode": self.mode,
                "deviceUuid": self.cam_uuid,
                "cameraOnline": self.camera_online,
                "streamActive": bool(self._decoder is not None and self._decoder.running),
                "streamFps": float(self._decoder.measured_fps) if self._decoder is not None else 0.0,
                "reconnects": int(self._decoder.reconnect_count) if self._decoder is not None else 0,
                **({"wifiRssiDbm": self.wifi_rssi_dbm} if self.wifi_rssi_dbm is not None else {}),
                "presetsJson": json.dumps(self._presets),
            }

        @dev.action(
            effect="reversible", idempotency="absolute", max_duration_ms=8000,
            requires_lease=True, resources=["cam360/vision"],
            description="Write any raw Qubo Cloud device shadow service attribute (e.g. pdThdControl, antiFlickerControl, volumeControl).",
            output=Schema({
                "type": "object", "additionalProperties": False,
                "required": ["service", "attribute", "value"],
                "properties": {
                    "service": {"type": "string"},
                    "attribute": {"type": "string"},
                    "value": {"type": "string"},
                },
            }),
        )
        async def set_shadow_attribute(
            ctx: Any,
            service: Text(min_length=1, max_length=64),  # type: ignore[valid-type]
            attribute: Text(min_length=1, max_length=64),  # type: ignore[valid-type]
            value: Text(min_length=1, max_length=128),  # type: ignore[valid-type]
        ) -> dict[str, Any]:
            if self.mode == "live":
                assert self._camera_mgr is not None
                await self._camera_mgr.set_service_attribute(self.cam_uuid, service, attribute, value)
            self._shadow_overrides.setdefault(service, {})[attribute] = value
            return {"service": service, "attribute": attribute, "value": value}

        @dev.on_stop(evidence="reported", max_duration_ms=3000)
        async def on_stop(ctx: Any) -> None:
            self.stop_invocations += 1
            self.view_id = secrets.token_hex(16)
            self.ptz_moving = False
            if self._siren_timer is not None and not self._siren_timer.done():
                self._siren_timer.cancel()
            if self.siren_active:
                if self.mode == "live" and self._camera_mgr is not None:
                    with contextlib.suppress(Exception):
                        await self._camera_mgr.set_siren(self.cam_uuid, False)
                self.siren_active = False

        return dev

    async def start(self) -> None:
        self._load_presets()
        if self.mode == "live":
            from qubo_studio.camera_manager import CameraManager
            from qubo_studio.session import SessionManager

            sm = SessionManager(session_path=self.session_path)
            status = sm.get_status()
            if not status.get("authenticated"):
                raise RuntimeError(f"Qubo session not found or unauthenticated at {self.session_path}")
            self._camera_mgr = CameraManager(
                session_manager=sm,
                presets_path=self.presets_path,
                on_event=self._on_mqtt_event,
            )
            await self._camera_mgr.connect_from_session()
            cams = self._camera_mgr.list_cameras()
            if not cams:
                raise RuntimeError("Connected to Qubo Cloud but no cameras were found in this account.")
            chosen = self._select_camera(cams)
            self._sync_from_live_camera_dict(chosen)
            LOGGER.info("Connected to live Qubo camera %s (%s) PTZ=(%.0f,%.0f) RSSI=%s dBm",
                        self.cam_name, self.cam_uuid, self.pan_deg, self.tilt_deg, self.wifi_rssi_dbm)
        else:
            self.privacy_enabled = self.scene.privacy_shutter_closed

        await self.server.start()
        self.camera_online = True
        await self._publish_wifi()
        if self.mode == "sim" and self.auto_start_stream and not self.privacy_enabled:
            await self._store_frame(*render_sim_room_jpeg(self.scene))
        if self.auto_start_stream:
            await self.ensure_stream_started(quality="high", target_fps=self.default_fps)

    async def ensure_stream_started(self, *, quality: str = "high", target_fps: float = 3.0) -> None:
        if self._decoder is not None and self._decoder.running:
            return
        if self.mode == "live":
            assert self._camera_mgr is not None
            _cam, factory = self._camera_mgr.make_stream_url_factory(self.cam_uuid, quality=quality)
            self._decoder = QuboLiveJpegDecoder(
                url_factory=factory,
                on_frame=self._on_decoded_frame,
                on_reconnect=self._on_stream_reconnect,
                target_fps=target_fps,
                scale_width=960 if quality == "high" else 640,
            )
        else:
            self._decoder = SimRoomStreamProducer(
                scene=self.scene,
                on_frame=self._on_decoded_frame,
                target_fps=target_fps,
            )
        await self._decoder.start()

    async def stop_stream_decoder(self) -> None:
        if self._decoder is not None:
            await self._decoder.stop()
            self._decoder = None

    async def close(self) -> None:
        self.camera_online = False
        if self._siren_timer is not None and not self._siren_timer.done():
            self._siren_timer.cancel()
        if self._ptz_settle_task is not None and not self._ptz_settle_task.done():
            self._ptz_settle_task.cancel()
        await self.stop_stream_decoder()
        if self._camera_mgr is not None:
            with contextlib.suppress(Exception):
                await self._camera_mgr.disconnect()
            self._camera_mgr = None
        await self.server.close()
