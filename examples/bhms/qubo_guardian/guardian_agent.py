"""Event-Triggered Multimodal Claude 4.6 BHMS Guardian Stack & Orchestrator.

Unites three independent BHMS v0.4 DeviceServers under one unified BHMS v0.4 Gateway:
  1. ``qubo/cam360``       — Qubo Smart Cam 360 3MP (live Qubo Cloud/MQTT/RTSPS or simulator)
  2. ``vision/gpu_watcher`` — Local detection, displacement and luminance rules
  3. ``notify/whatsapp``   — Pluggable WhatsApp Cloud API / Twilio / Webhook / Local Outbox

During 24x7 monitoring, ZERO LLM calls occur: ``vision/gpu_watcher`` runs locally
and executes deterministic BHMS Programs (e.g. night vision). Claude 4.6 wakes
up ONLY when:
  - the user gives a natural-language instruction/query (e.g. compiling new detection rules), OR
  - a vision trigger fires with ``actionMode == "alert_agent"`` (e.g. child entered room, object
    moved, or room anomaly requiring active PTZ inspection and WhatsApp notification).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import re
import secrets
import time
from collections import deque
from dataclasses import replace
from pathlib import Path
from typing import Any

from bhms_qubo_server import QuboBhmsController
from gpu_vision_engine import GpuVisionEngineServer
from notifier import AlertNotifierServer
from qubo_stream_decoder import SimSceneState
from vision_client import VisionClient, mentions_pickup, pickup_prompts, pickup_rule
from vision_models import DEFAULT_LIMIT

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.canonical import digest
from bhms.runtime.authority import Policy, token_digest
from bhms.testing.memory import connect_in_process

LOGGER = logging.getLogger("bhms.qubo_guardian.agent")
GUARDIAN_DEVICES = frozenset({"qubo/cam360", "vision/gpu_watcher", "notify/whatsapp"})

GUARDIAN_SYSTEM_PROMPT = """You are **Qubo Guardian**, an autonomous Physical-AI home & room observer operating strictly through the **Bud Hardware Model Standard (BHMS v0.4)** protocol.

ARCHITECTURE PRINCIPLE (CRITICAL):
- NEVER watch the camera 24x7 from the LLM — that is expensive and unnecessary!
- Instead, compile the user's natural-language monitoring requests into:
  1. Local vision rules on `vision/gpu_watcher` (`add_rule`), AND
  2. Deterministic zero-LLM-cost BHMS Programs (e.g., `luminance_automation` automatically runs the registered night-vision BHMS Program).
- You wake up ONLY when a user talks to you OR when `vision/gpu_watcher` fires a real trigger (`alert_agent`).

SAFETY & COURTESY RULES (STRICT):
1. Expected devices (verify availability through BHMS before use):
   - `qubo/cam360`:
     - **`scan_room_360`** (`{include_upper: true, include_floor: true, pan_stops: 6, tilt_lower: -200, tilt_upper: 0, restore_home: true}`, pass `wait_ms=58000`!): Sweeps the **TRUE ENTIRE 360° room end-to-end (`pan -1000..+1000`, where `±1000` looks directly 180° behind the camera!)** PLUS upper walls/AC/ceiling (`tilt=0`) PLUS low floor/rug (`tilt=-450`), captures all 10 fresh angles as multimodal images in ONE call, and automatically restores the camera home! **ALWAYS USE `scan_room_360` when the user asks to inspect the full/entire room, look behind, look everywhere, or find an object not visible in the current frame!**
     - **`capture_frame`** (`{}`): Instant fresh JPEG snapshot of the current camera view.
     - **`pan_tilt_move`** (`{x: -1000..1000, y: -500..150}`) & **`pan_tilt_step`** (`{dx, dy}`): Calibrated real Qubo Cam360 hardware coordinates — `x` spans full 360° (`-1000..+1000`, ~5.56 units/deg, `0` = front, `±500` = sides, `±1000` = directly 180° behind!); `y=-450` is steep floor/rug, `y=-200` is eye/desk/furniture level, `y=0` is upper walls/AC/ceiling (avoid `y>+100` which hits the top shroud). Both wait automatically for rotation + fresh video frame!
     - **`set_night_vision`** (`{mode: "auto"|"on"|"off"}`), **`set_led`**, **`set_wdr`**, **`set_motion_tracking`**, **`set_baby_audio_alert`**, **`ptz_preset_save`**, **`ptz_preset_goto`**, **`get_diagnostics`**.
   - `vision/gpu_watcher`: `list_vision_models`, `prepare_vision`, `vision_readiness` (property). Check cameraFresh, pendingRules, pickupProfile, observationGaps, streamDrops, framesCoalesced, quietRefreshes and expiredEvaluations before claiming coverage. Gaps, skipped samples and late inference can miss activity. The operator labels open and closed door references. Never guess these labels. Use `add_rule`, `remove_rule`, `set_rule_enabled`, `list_rules`, `reset_baseline`, `scan_latest_frame`, `get_trigger_history`.
   - `notify/whatsapp`: `send_alert` (`{message, severity: "info"|"warning"|"critical", rule_id, snapshot_path}`).
2. Note on leases: `bhms_invoke` AUTOMATICALLY acquires, renews, and releases per-action leases for `scan_room_360` and `pan_tilt_move`! You do NOT need to manually call `bhms_lease` for a single `scan_room_360` call — and if you ever acquire a session lease manually, ALWAYS release it before finishing.
3. NEVER trigger the loud intruder siren (`trigger_siren(enabled=True)`) unless the user explicitly commands a siren test with `dryRun` or a life-safety emergency — in normal room monitoring/testing, NEVER sound the physical siren!
4. ALWAYS give a complete, clear, direct final answer to the user's question summarizing everything you actually observed across every captured camera angle.
5. When evaluating a vision trigger:
   - Inspect the attached annotated trigger image carefully using your vision.
   - Distinguish genuine notable events from false positives (lighting flicker, shadow, sofa blankets/pillows, empty chair).
   - If genuine and matches what the user wants to know, send a clear, concise WhatsApp alert via `notify/whatsapp` (`send_alert`) including what you saw and any action you took.

RULE COMPILATION CHEAT SHEET (for `vision/gpu_watcher` `add_rule`):
- Always preserve the user's exact natural-language action instructions in the `agent_action` field of `add_rule`!
- Use `min_confidence=0.42` (and `min_consecutive_frames=3`, `cooldown_s=45`) by default for `open_vocab_detect` to minimize false positives on indoor blankets/furniture unless the user requests ultra-high sensitivity.
- "when my little son is in the room alert me" ->
    `rule_id="watch_little_son"`, `rule_type="open_vocab_detect"`,
    `prompts=["a young boy", "a small child", "a toddler"]`,
    `min_confidence=0.42`, `min_consecutive_frames=3`, `cooldown_s=45`, `action_mode="alert_agent"`,
    `agent_action="<user's exact natural-language action>"`
- "when anything in the room is moved alert me" ->
    `rule_id="watch_object_moved"`, `rule_type="object_moved"`,
    `min_change_pct=1.5`, `min_consecutive_frames=3`, `cooldown_s=30`, `action_mode="alert_agent"`,
    `agent_action="<user's exact natural-language action>"`
- "when it's night turn on night vision" ->
    `rule_id="auto_night_vision"`, `rule_type="luminance_automation"`,
    `dark_threshold=55.0`, `bright_threshold=85.0`, `cooldown_s=30`, `action_mode="bhms_program"`,
    `agent_action="<user's exact natural-language action>"`
- "when there is an anomaly take control, analyse the room, and if there is something specific I should know send me a text in WhatsApp" ->
    `rule_id="watch_room_anomaly"`, `rule_type="anomaly_watch"`,
    `prompts=["a person", "an intruder", "a stranger", "a cardboard box", "a package", "smoke", "fire"]`,
    `min_confidence=0.42`, `min_change_pct=2.5`, `min_consecutive_frames=3`, `cooldown_s=45`, `action_mode="alert_agent"`,
    `agent_action="<user's exact natural-language action>"`
"""


class QuboGuardianStack:
    """Complete live/sim Qubo Guardian BHMS Gateway + Camera + GPU Watcher + Notifier + Claude Agent."""

    def __init__(
        self,
        work_dir: Path,
        *,
        mode: str = "live",  # "live" | "sim"
        vision_backend: str = "grounding_dino_cuda",  # "auto" | "grounding_dino_cuda" | "fast_cv"
        allow_model_downloads: bool = False,
        model_budget_bytes: int = DEFAULT_LIMIT,
        pickup_profile: str = "auto",
        session_path: Path | None = None,
        device_uuid: str | None = None,
        sim_scene: SimSceneState | None = None,
        auto_start_stream: bool = True,
        default_fps: float = 2.5,
        claude_model: str | None = None,
        auto_handle_triggers_with_claude: bool = False,
        allow_ptz_during_trigger: bool = True,
        ws_port: int = 0,
    ) -> None:
        if mode != "sim" and vision_backend == "fast_cv":
            raise ValueError("fast_cv requires a simulated camera")
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.mode = mode
        self.vision_backend = vision_backend
        self.claude_model = claude_model or os.environ.get("BHMS_CLAUDE_MODEL", "claude-sonnet-5-5")
        self.auto_handle_triggers_with_claude = auto_handle_triggers_with_claude
        self.allow_ptz_during_trigger = allow_ptz_during_trigger
        self.ws_port = ws_port

        self.agent_token = secrets.token_urlsafe(32)
        self.watcher_token = secrets.token_urlsafe(32)
        self._upstream_policy = Policy.from_document({
            "principals": {
                "gateway": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True},
            }
        })

        self.camera = QuboBhmsController(
            mode=mode,
            state_dir=self.work_dir / "cam_state",
            session_path=session_path,
            device_uuid=device_uuid,
            presets_path=self.work_dir / "presets.json",
            auto_start_stream=auto_start_stream,
            default_fps=default_fps,
            policy=self._upstream_policy,
            sim_scene=sim_scene,
        )
        self.notifier = AlertNotifierServer(
            outbox_dir=self.work_dir / "alerts",
            local_only=mode == "sim",
            policy=self._upstream_policy,
            on_alert=self._on_alert_dispatched,
        )
        self.vision = GpuVisionEngineServer(
            captures_dir=self.work_dir / "captures",
            backend=vision_backend,
            simulated_input=mode == "sim",
            allow_model_downloads=allow_model_downloads,
            model_budget_bytes=model_budget_bytes,
            pickup_profile=pickup_profile,
            camera_device_id="qubo/cam360",
            camera_stream="video_jpeg",
            on_trigger=self._on_gpu_trigger,
            policy=self._upstream_policy,
            rules_path=self.work_dir / "rules.json",
        )
        self.vision._on_rules_changed = lambda rules: self.broadcast_ui_event("rules_changed", {"rules": rules})

        self.gateway: Gateway | None = None
        self._ws_endpoint: Any = None
        self.ws_url: str = ""
        self._watcher_client: Client | None = None
        self._agent_client: Client | None = None
        self._bridge: AgentBridge | None = None
        self._agent_lock = asyncio.Lock()

        # Telemetry & audit counters proving zero-LLM 24x7 operation
        self.llm_calls_total: int = 0
        self.llm_calls_from_user: int = 0
        self.llm_calls_from_triggers: int = 0
        self.received_triggers: list[dict[str, Any]] = []
        self.agent_trigger_reports: list[dict[str, Any]] = []
        self.trigger_failures = 0
        self.last_trigger_failure: dict[str, str] | None = None
        self.activity_log: deque[dict[str, Any]] = deque(maxlen=120)
        self._chat_history: deque[dict[str, str]] = deque(maxlen=12)  # rolling last 6 user/assistant exchanges
        self._ui_subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._trigger_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        self._trigger_worker_task: asyncio.Task[None] | None = None

    def subscribe_ui(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._ui_subscribers.add(q)
        return q

    def unsubscribe_ui(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._ui_subscribers.discard(q)

    def broadcast_ui_event(self, event_type: str, data: dict[str, Any]) -> None:
        ev = {"type": event_type, "timestamp": time.time(), "data": data}
        if event_type in ("agent_start", "agent_tool_call", "agent_done", "trigger_fired", "alert_dispatched", "system"):
            self.activity_log.append(ev)
        for q in list(self._ui_subscribers):
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(ev)

    def _on_alert_dispatched(self, record: dict[str, Any]) -> None:
        self.broadcast_ui_event("alert_dispatched", record)

    def _gateway_principals(self) -> dict[str, dict[str, Any]]:
        return {
            "guardian-agent": {
                "tokens": [token_digest(self.agent_token)],
                "scopes": ["admin"],
            },
            "gpu-watcher": {
                "tokens": [token_digest(self.watcher_token)],
                "scopes": ["read", "lease", "stop", "programs:register", "programs:run",
                           "invoke:qubo/cam360/set_night_vision", "invoke:notify/whatsapp/send_alert"],
            },
        }

    async def start(self) -> None:
        try:
            await self.camera.start()
            await self.notifier.start()
            await self.vision.start()

            gw_cfg = GatewayConfig(
                id="bhms-qubo-guardian-gateway",
                state_dir=self.work_dir / "gw_state",
                upstreams=(
                    UpstreamConfig(name="qubo", connector=lambda: connect_in_process(self.camera.server.rpc)),  # type: ignore[arg-type]
                    UpstreamConfig(name="vision", connector=lambda: connect_in_process(self.vision.server.rpc)),  # type: ignore[arg-type]
                    UpstreamConfig(name="notify", connector=lambda: connect_in_process(self.notifier.server.rpc)),  # type: ignore[arg-type]
                ),
                principals=self._gateway_principals(),
                max_blob_bytes=8 * 1024 * 1024,
                max_concurrent_streams=16,
            )
            self.gateway = Gateway(gw_cfg, memory=False)
            self.gateway.manuals.set_server_manual(
                "# Qubo Guardian BHMS Gateway Manual\n\n"
                "## overview\n"
                "Unified BHMS v0.4 Gateway uniting:\n"
                "- `qubo/cam360` — Qubo Smart Cam 360 3MP (PTZ, night vision, live JPEG stream, MQTT)\n"
                "- `vision/gpu_watcher` — Local vision rules on CPU or CUDA. Read vision_readiness to check coverage.\n"
                "- `notify/whatsapp` — Multi-channel WhatsApp/webhook/outbox alert dispatcher\n\n"
                "## workflows\n"
                "1. Always compile continuous monitoring instructions into vision rules on `vision/gpu_watcher` (zero 24x7 LLM cost).\n"
                "2. Use deterministic BHMS Programs for routine light/night-vision automation.\n"
                "3. Only invoke multimodal Claude reasoning when woken by a trigger or an interactive user question.\n"
            )
            await self.gateway.start()
            self._ws_endpoint = await self.gateway.listen(f"ws://127.0.0.1:{self.ws_port}")
            self.ws_url = f"ws://127.0.0.1:{self._ws_endpoint.address[1]}"

            # Connect both the local GPU watcher client and the Guardian Agent client over BHMS WebSocket
            self._watcher_client = await Client.connect(self.ws_url, token=self.watcher_token)
            self._agent_client = await Client.connect(self.ws_url, token=self.agent_token)
            self._bridge = AgentBridge(
                self._agent_client,
                session_lease_tool=True,
                manual_tool=True,
                stream_tools=True,
            )

            # Wait briefly until all 3 upstreams appear in gateway catalog
            for _ in range(40):
                devs = {d.device_id for d in (await self._agent_client.devices_list()).devices}
                if GUARDIAN_DEVICES <= devs:
                    break
                await asyncio.sleep(0.05)

            await self.vision.attach_to_gateway(self._watcher_client, delivery="inline-base64")
            self._trigger_worker_task = asyncio.create_task(self._trigger_worker(), name="bhms-guardian-trigger-worker")
        except Exception:
            await self.close()
            raise

    def _trigger_failed(self, payload: dict[str, Any], reason: str) -> None:
        self.trigger_failures += 1
        trigger_id = payload["triggerId"]
        self.last_trigger_failure = {"triggerId": trigger_id, "reason": reason}
        LOGGER.warning("Trigger %s requires review (%s)", trigger_id, reason)
        self.broadcast_ui_event("system", {"level": "error", "message": f"Trigger {trigger_id} requires review ({reason})"})

    async def _on_gpu_trigger(self, payload: dict[str, Any]) -> None:
        safe_payload = {k: v for k, v in payload.items() if k != "snapshotBytes"}
        self.received_triggers.append(safe_payload)
        self.broadcast_ui_event("trigger_fired", safe_payload)
        mode = payload.get("actionMode")
        if mode == "alert_agent" and self.auto_handle_triggers_with_claude:
            if payload.get("metadata", {}).get("manualTest") is True:
                return  # The test endpoint alone owns the explicit run_agent choice.
            if os.environ.get("ANTHROPIC_API_KEY"):
                try:
                    self._trigger_queue.put_nowait(payload)
                except asyncio.QueueFull:
                    self._trigger_failed(payload, "agent queue full")
                return
        elif mode != "direct_notify":
            return
        await self.send_trigger_alert(payload)

    async def send_trigger_alert(self, payload: dict[str, Any]) -> str | None:
        message = payload["summary"]
        if payload.get("actionMode") == "alert_agent" and payload.get("agentAction"):
            message += f"\nRequested action: {payload['agentAction']}"
        if self._watcher_client is None:
            self._trigger_failed(payload, "notification client unavailable")
            return
        key = digest({"trigger": payload["triggerId"], "rule": payload["ruleId"], "step": "notify"})
        try:
            receipt = await VisionClient(self._watcher_client, "notify/whatsapp").action(
                "send_alert", operation_key=key, message=message, severity="warning", rule_id=payload["ruleId"],
                snapshot_path=payload.get("snapshotPath", ""),
            )
            status = receipt["status"]
            if status == "rate_limited" or status.startswith("external_outcome_unknown"):
                self._trigger_failed(payload, status)
            return status
        except Exception as exc:
            self._trigger_failed(payload, type(exc).__name__)

    async def _trigger_worker(self) -> None:
        while True:
            try:
                trig = await self._trigger_queue.get()
            except asyncio.CancelledError:
                break
            try:
                report = await self.handle_trigger_with_claude(trig)
                self.agent_trigger_reports.append(report)
            except Exception as exc:
                self._trigger_failed(trig, type(exc).__name__)
            finally:
                self._trigger_queue.task_done()

    async def _run_claude_loop(
        self,
        user_content: list[dict[str, Any]] | str,
        *,
        source: str,
        label: str = "",
        max_turns: int = 24,
        extra_system: str = "",
        include_chat_history: bool = False,
    ) -> dict[str, Any]:
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY environment variable is required for Claude Guardian execution")
        assert self._bridge is not None and self._agent_client is not None

        import anthropic

        async with self._agent_lock:
            run_id = f"run-{int(time.time() * 1000)}"
            self.broadcast_ui_event("agent_start", {
                "runId": run_id,
                "source": source,
                "model": self.claude_model,
                "label": label or (user_content[:180] if isinstance(user_content, str) else "Trigger wakeup"),
            })
            llm = anthropic.AsyncAnthropic(api_key=api_key)
            tools = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in self._bridge.tool_definitions()
            ]
            system = GUARDIAN_SYSTEM_PROMPT + ("\n\n" + extra_system if extra_system else "")
            messages: list[dict[str, Any]] = []
            if include_chat_history and self._chat_history:
                messages.extend(list(self._chat_history))
            messages.append({"role": "user", "content": user_content})
            trace: dict[str, Any] = {
                "runId": run_id,
                "source": source,
                "model": self.claude_model,
                "turns": 0,
                "tool_calls": [],
                "images_seen": 0,
                "final_text": "",
                "duration_s": 0.0,
            }
            if isinstance(user_content, list):
                trace["images_seen"] += sum(1 for b in user_content if b.get("type") == "image")

            t0 = time.monotonic()
            try:
                for turn in range(1, max_turns + 1):
                    trace["turns"] = turn
                    self.llm_calls_total += 1
                    if source == "user":
                        self.llm_calls_from_user += 1
                    else:
                        self.llm_calls_from_triggers += 1

                    resp = await llm.messages.create(
                        model=self.claude_model,
                        max_tokens=2200,
                        system=system,
                        tools=tools,
                        messages=messages,
                    )
                    messages.append({"role": "assistant", "content": resp.content})
                    tool_uses = [b for b in resp.content if b.type == "tool_use"]
                    if not tool_uses:
                        trace["final_text"] = "\n".join(b.text for b in resp.content if b.type == "text").strip()
                        break

                    results_blocks: list[dict[str, Any]] = []
                    for tu in tool_uses:
                        tname = tu.name
                        inp = dict(tu.input or {})
                        # Hard safety guard: never physically sound loud siren on live room camera unless dryRun!
                        if (
                            self.mode == "live"
                            and tname == "bhms_invoke"
                            and inp.get("action") == "trigger_siren"
                            and (inp.get("arguments") or {}).get("enabled") is True
                        ):
                            results_blocks.append({
                                "type": "tool_result",
                                "tool_use_id": tu.id,
                                "is_error": True,
                                "content": "Safety policy blocked physical siren activation during live room monitoring.",
                            })
                            continue

                        # Keep wait_ms within BHMS schema bounds [0, 60000] and give scan_room_360 generous wait_ms!
                        if tname in ("bhms_invoke", "bhms_operation") and "wait_ms" in inp:
                            with contextlib.suppress(TypeError, ValueError):
                                inp["wait_ms"] = max(0, min(60_000, int(inp["wait_ms"])))
                        if tname == "bhms_invoke" and inp.get("action") == "scan_room_360":
                            inp["wait_ms"] = min(60_000, max(58_000, int(inp.get("wait_ms") or 58_000)))

                        trace["tool_calls"].append({"turn": turn, "tool": tname, "input": inp})
                        res = await self._bridge.call(tname, inp)
                        self.broadcast_ui_event("agent_tool_call", {
                            "runId": run_id,
                            "turn": turn,
                            "tool": tname,
                            "deviceId": inp.get("device_id", ""),
                            "action": inp.get("action", inp.get("operation", "")),
                            "summary": res.summary[:240],
                            "isError": res.is_error,
                            "imageCount": len(res.images),
                        })
                        blocks: list[dict[str, Any]] = [
                            {"type": "text", "text": f"{res.summary}\n{json.dumps(res.structured)[:6000]}"}
                        ]
                        # Label multi-frame panorama images cleanly so Claude knows every angle's pan/tilt!
                        frames_meta = (
                            (res.structured.get("operation") or {}).get("result") or {}
                        ).get("frames") if isinstance(res.structured, dict) else None
                        for idx, (img_b64, mime) in enumerate(res.images):
                            trace["images_seen"] += 1
                            if isinstance(frames_meta, list) and idx < len(frames_meta):
                                fm = frames_meta[idx]
                                blocks.append({
                                    "type": "text",
                                    "text": (
                                        f"[Image {idx + 1}/{len(res.images)}: {fm.get('angleLabel', '')} "
                                        f"pan={fm.get('panDeg')}°, tilt={fm.get('tiltDeg')}°, luma={fm.get('ambientLuma')}]"
                                    ),
                                })
                            blocks.append({
                                "type": "image",
                                "source": {"type": "base64", "media_type": mime, "data": img_b64},
                            })
                        results_blocks.append({
                            "type": "tool_result",
                            "tool_use_id": tu.id,
                            "is_error": res.is_error,
                            "content": blocks,
                        })
                    messages.append({"role": "user", "content": results_blocks})

                # GUARANTEED FINAL SYNTHESIS TURN: never exit with empty final_text ("Completed.")!
                if not trace["final_text"]:
                    self.llm_calls_total += 1
                    if source == "user":
                        self.llm_calls_from_user += 1
                    else:
                        self.llm_calls_from_triggers += 1
                    messages.append({
                        "role": "user",
                        "content": (
                            "Tool execution budget is complete. Do NOT call any more tools. "
                            "Synthesize everything you observed across all captured images and tool outputs, "
                            "and directly, thoroughly answer the user's request right now."
                        ),
                    })
                    final_resp = await llm.messages.create(
                        model=self.claude_model,
                        max_tokens=2200,
                        system=system,
                        messages=messages,
                    )
                    trace["turns"] += 1
                    trace["final_text"] = "\n".join(
                        b.text for b in final_resp.content if b.type == "text"
                    ).strip() or "Finished inspecting the camera."
            finally:
                # CRITICAL: Never leak an active session lease across agent runs!
                if self._bridge is not None and getattr(self._bridge, "_session_lease", None) is not None:
                    with contextlib.suppress(Exception):
                        await self._bridge.call("bhms_lease", {"operation": "release"})
                        LOGGER.info("Auto-released leftover agent session lease after run %s", run_id)

            # Save concise user <-> assistant turn into rolling chat memory
            if include_chat_history and isinstance(user_content, str) and trace["final_text"]:
                self._chat_history.append({"role": "user", "content": user_content[:1200]})
                self._chat_history.append({"role": "assistant", "content": trace["final_text"][:4000]})

            trace["duration_s"] = round(time.monotonic() - t0, 2)
            self.broadcast_ui_event("agent_done", {
                "runId": run_id,
                "source": source,
                "turns": trace["turns"],
                "durationS": trace["duration_s"],
                "toolCallsCount": len(trace["tool_calls"]),
                "imagesSeen": trace["images_seen"],
                "finalText": trace["final_text"][:4000],
            })
            return trace

    async def handle_user_command(self, instruction: str) -> dict[str, Any]:
        """Compile natural-language user monitoring commands or answer live room questions via BHMS."""
        return await self._run_claude_loop(
            instruction, source="user", label=instruction[:180], max_turns=24, include_chat_history=True
        )

    _mentions_pickup = staticmethod(mentions_pickup)
    _pickup_prompts = staticmethod(pickup_prompts)

    def _fallback_compile_nl_rule(self, monitor_text: str, action_text: str) -> dict[str, Any]:
        """Deterministic natural-language rule compiler used when ANTHROPIC_API_KEY is not set."""
        combined = f"{monitor_text} {action_text}".lower()
        slug = re.sub(r"[^a-z0-9]+", "_", monitor_text.lower()).strip("_")[:36] or f"rule_{int(time.time())}"
        rule_id = f"nl_{slug}"

        if self._pickup_prompts(monitor_text):
            return pickup_rule(monitor_text, action_text)

        if any(k in combined for k in ("night", "dark", "sunset", "dim", "evening")) and any(
            k in combined for k in ("night vision", "ir", "night mode")
        ):
            return {
                "rule_id": rule_id,
                "description": monitor_text.strip()[:280],
                "rule_type": "luminance_automation",
                "dark_threshold": 55.0,
                "bright_threshold": 85.0,
                "cooldown_s": 30.0,
                "action_mode": "bhms_program",
                "agent_action": action_text.strip()[:950],
            }

        if any(k in monitor_text.lower() for k in ("moved", "moves", "rearranged", "displaced", "shifted", "touched", "taken")):
            return {
                "rule_id": rule_id,
                "description": monitor_text.strip()[:280],
                "rule_type": "object_moved",
                "min_change_pct": 1.2,
                "min_consecutive_frames": 2,
                "cooldown_s": 20.0,
                "action_mode": "alert_agent",
                "agent_action": action_text.strip()[:950],
            }

        if any(k in monitor_text.lower() for k in ("anomaly", "unusual", "suspicious", "strange", "intruder", "emergency")):
            return {
                "rule_id": rule_id,
                "description": monitor_text.strip()[:280],
                "rule_type": "anomaly_watch",
                "prompts": ["a person", "an intruder", "a stranger", "a cardboard box", "a package", "smoke", "fire"],
                "min_confidence": 0.30,
                "min_change_pct": 2.5,
                "min_consecutive_frames": 2,
                "cooldown_s": 30.0,
                "action_mode": "alert_agent",
                "agent_action": action_text.strip()[:950],
            }

        # Open-vocabulary Grounding DINO prompt extraction
        prompts: list[str] = []
        m_low = monitor_text.lower()
        if any(k in m_low for k in ("son", "child", "boy", "kid", "baby", "toddler", "daughter")):
            prompts.extend(["a young boy", "a small child", "a toddler", "a kid"])
        if any(k in m_low for k in ("person", "someone", "anyone", "human", "guest", "visitor")):
            prompts.extend(["a person", "a human"])
        if any(k in m_low for k in ("dog", "puppy", "pet")):
            prompts.extend(["a dog", "a pet"])
        if any(k in m_low for k in ("cat", "kitten")):
            prompts.extend(["a cat", "a kitten"])
        if any(k in m_low for k in ("package", "delivery", "parcel", "box")):
            prompts.extend(["a cardboard box", "a package", "a parcel"])
        if any(k in m_low for k in ("laptop", "phone", "bag", "backpack", "cup", "mug", "door")):
            for noun in ("laptop", "phone", "bag", "backpack", "coffee mug", "cup", "door"):
                if noun.split()[-1] in m_low:
                    prompts.append(f"a {noun}")
        if not prompts:
            cleaned = re.sub(
                r"\b(when|whenever|if|my|the|in|on|at|is|are|enters|entering|appears|shows|up|room|camera|sees|detects|alert|me)\b",
                " ",
                m_low,
            )
            phrase = " ".join(cleaned.split()[:5]).strip()
            prompts = [f"a {phrase}" if phrase else "a person"]

        return {
            "rule_id": rule_id,
            "description": monitor_text.strip()[:280],
            "rule_type": "open_vocab_detect",
            "prompts": list(dict.fromkeys(prompts))[:8],
            "min_confidence": 0.28,
            "min_consecutive_frames": 2,
            "cooldown_s": 25.0,
            "action_mode": "alert_agent",
            "agent_action": action_text.strip()[:950],
        }

    async def vision_action(self, action: str, **arguments: Any) -> dict[str, Any]:
        """Model setup can exceed one RPC wait. Follow the original operation, never redispatch."""
        assert self._agent_client is not None
        return await VisionClient(self._agent_client, "vision/gpu_watcher").action(action, **arguments)

    async def prepare_vision(self, task: str) -> dict[str, Any]:
        assert self._agent_client is not None
        watcher = VisionClient(self._agent_client, "vision/gpu_watcher")
        if task == "pickup":
            ready = await watcher.prepare_pickup()
            return {"device": ready["device"], "modelsJson": json.dumps(ready["activeModels"])}
        return await watcher.prepare(task)

    async def survey_pickup_view(self, instruction: str, positions: list[tuple[int, int]]) -> dict[str, Any]:
        from pickup_survey import survey_pickup

        assert self._agent_client is not None
        watcher = await VisionClient.discover(self._agent_client)
        return await survey_pickup(watcher, instruction, positions)

    async def compile_natural_language_rule(
        self,
        monitor_text: str,
        action_text: str,
        *,
        use_llm: bool = True,
        expected_view_id: str | None = None,
    ) -> dict[str, Any]:
        """Compile a natural-language (Monitor -> Agent Action) pair into local BHMS vision rules."""
        monitor_clean = monitor_text.strip()
        action_clean = action_text.strip() or "Inspect the room visually, verify if it is genuine, and send me a concise WhatsApp alert."
        if not monitor_clean:
            raise ValueError("monitor_text must not be empty")

        pickup = self._pickup_prompts(monitor_clean)
        if expected_view_id is not None and not pickup:
            raise ValueError("A surveyed camera view can only be used with a pickup request.")
        if self._mentions_pickup(monitor_clean) and re.search(r"\bdoor\b", monitor_clean, re.I) and not pickup:
            raise ValueError("Unsupported pickup condition. Specify one object on a support and a closed door.")
        if use_llm and os.environ.get("ANTHROPIC_API_KEY") and not pickup:
            before = {rid: rule for rid, rule in self.vision.rules.items()}
            prompt = (
                "The user authored a new monitoring rule in the Qubo Guardian Web UI in plain natural language:\n"
                f"- WHAT TO MONITOR: {monitor_clean}\n"
                f"- WHAT THE AGENT SHOULD DO WHEN IT HAPPENS: {action_clean}\n\n"
                "INSTRUCTIONS:\n"
                "1. Compile this into local vision rule(s) via `vision/gpu_watcher` `add_rule` "
                "(so continuous 24x7 monitoring runs locally at ZERO LLM cost!).\n"
                "2. Set `description` to a crisp summary of WHAT TO MONITOR.\n"
                "3. ALWAYS store the user's exact requested response verbatim in `agent_action`.\n"
                "4. If it is purely a night/dark -> night vision rule, set `rule_type='luminance_automation'` and "
                "`action_mode='bhms_program'` (zero-LLM deterministic BHMS Program). Otherwise set `action_mode='alert_agent'`.\n"
                "5. Verify the installed rule(s) and return a short, friendly confirmation summarizing the vision trigger and agent action."
            )
            trace = await self._run_claude_loop(
                prompt,
                source="user",
                label=f"Deploy rule: {monitor_clean[:80]} → {action_clean[:80]}",
                max_turns=10,
            )
            created_ids = sorted(rid for rid, rule in self.vision.rules.items() if before.get(rid) is not rule)
            if not created_ids:
                raise RuntimeError("The agent did not install a monitoring rule")
            # Ensure agent_action is guaranteed stored even if model omitted optional field
            updates = {rid: replace(self.vision.rules[rid], agent_action=action_clean) for rid in created_ids
                       if not self.vision.rules[rid].agent_action}
            if updates:
                self.vision._persist_rules({**self.vision.rules, **updates})
            return {
                "compiler": self.claude_model,
                "createdRuleIds": created_ids,
                "rules": [r.wire() for r in self.vision.rules.values()],
                "trace": trace,
            }

        # Offline / no-API-key fallback compiler via BHMS action on vision/gpu_watcher
        assert self._agent_client is not None
        spec = self._fallback_compile_nl_rule(monitor_clean, action_clean)
        watcher = VisionClient(self._agent_client, "vision/gpu_watcher")
        started = time.monotonic()
        rule_wire, rules = await watcher.install(spec, expected_view_id=expected_view_id)
        self.broadcast_ui_event("agent_done", {
            "runId": f"fallback-{int(time.time() * 1000)}",
            "source": "user",
            "turns": 1,
            "durationS": round(time.monotonic() - started, 3),
            "toolCallsCount": watcher.calls,
            "imagesSeen": 0,
            "finalText": (
                f"Installed rule `{spec['rule_id']}` ({spec['rule_type']}) on the local vision watcher.\n"
                f"Monitor: {monitor_clean}\nAction: {action_clean}"
            ),
        })
        return {
            "compiler": "local-nl-fallback",
            "createdRuleIds": [spec["rule_id"]],
            "rule": rule_wire,
            "rules": rules,
        }

    async def handle_trigger_with_claude(self, trigger: dict[str, Any]) -> dict[str, Any]:
        """Wake Claude on a vision trigger event with multimodal snapshot(s) to execute the user's custom NL action."""
        snap_bytes: bytes = trigger.get("snapshotBytes") or b""
        snap_path = trigger.get("snapshotPath", "")
        if not snap_bytes and snap_path and Path(snap_path).exists():
            snap_bytes = Path(snap_path).read_bytes()

        custom_action = str(trigger.get("agentAction") or "").strip()
        action_section = (
            f"USER'S EXACT REQUESTED AGENT ACTION FOR THIS RULE:\n>>> {custom_action}\n\n"
            "Follow the user's requested action faithfully using BHMS tools (while respecting safety rules: "
            "never sound the loud physical siren in live mode, and always restore PTZ coordinates & release any PTZ lease)."
            if custom_action
            else (
                "1. Carefully examine the attached annotated trigger snapshot.\n"
                "2. Capture a fresh frame from `qubo/cam360` (`capture_frame`). "
                + (
                    "If helpful for anomaly analysis, acquire a brief lease on `qubo/cam360/ptz`, do ONE gentle "
                    "inspection pan (e.g. +20 deg), capture a confirmation frame, then ALWAYS restore original PTZ "
                    "coordinates and release the lease!\n"
                    if self.allow_ptz_during_trigger
                    else "Do NOT move PTZ for this check.\n"
                )
                + "3. Decide whether this is a genuine notable event the user should know about or a false positive.\n"
                "4. If genuine, call `notify/whatsapp` `send_alert` with a concise, factual WhatsApp message "
                "describing exactly what you observed, setting `rule_id` and `snapshot_path`."
            )
        )

        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    f"VISION TRIGGER FIRED (event-driven wakeup — do NOT poll 24x7):\n"
                    f"- triggerId: {trigger.get('triggerId')}\n"
                    f"- ruleId: {trigger.get('ruleId')}\n"
                    f"- ruleType: {trigger.get('ruleType')}\n"
                    f"- ruleDescription: {trigger.get('ruleDescription')}\n"
                    f"- summary: {trigger.get('summary')}\n"
                    f"- snapshotPath: {snap_path}\n"
                    f"- metadata: {json.dumps(trigger.get('metadata') or {})}\n\n"
                    f"TASK:\n{action_section}"
                ),
            }
        ]
        if snap_bytes:
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64.b64encode(snap_bytes).decode("ascii"),
                },
            })
        return await self._run_claude_loop(
            content,
            source="trigger",
            label=f"Trigger [{trigger.get('ruleId')}]: {trigger.get('summary', '')[:100]}",
            max_turns=12,
        )

    async def status(self) -> dict[str, Any]:
        age = self.camera.frame_age()
        return {
            "mode": self.mode,
            "wsUrl": self.ws_url,
            "camera": {
                "online": self.camera.camera_online,
                "name": self.camera.cam_name,
                "uuid": self.camera.cam_uuid,
                "panDeg": self.camera.pan_deg,
                "tiltDeg": self.camera.tilt_deg,
                "nightVisionMode": self.camera.night_vision_mode,
                "privacyEnabled": self.camera.privacy_enabled,
                "motionTracking": self.camera.motion_tracking,
                "ledEnabled": self.camera.led_enabled,
                "wdrEnabled": self.camera.wdr_enabled,
                "osdEnabled": self.camera.osd_enabled,
                "sirenActive": self.camera.siren_active,
                "babyAudioAlert": self.camera.baby_audio_alert,
                "wifiRssiDbm": self.camera.wifi_rssi_dbm,
                "lastMqttEvent": self.camera.last_mqtt_event,
                "ambientLuma": self.camera.ambient_luma if age is not None and age <= 3 else None,
                "frameWidth": self.camera.latest_frame_w if age is not None else None,
                "frameHeight": self.camera.latest_frame_h if age is not None else None,
                "streamActive": bool(self.camera._decoder and self.camera._decoder.running),
                "streamFps": self.camera._decoder.measured_fps if self.camera._decoder else 0.0,
                "framesDecoded": self.camera._decoder.frames_decoded if self.camera._decoder else 0,
                "frameAgeSeconds": round(age, 2) if age is not None else None,
                "lastStreamError": self.camera._decoder.last_error if self.camera._decoder else None,
                "reconnects": self.camera._decoder.reconnect_count if self.camera._decoder else 0,
            },
            "gpuVision": {
                "running": self.vision._running,
                "readiness": self.vision.readiness(),
                "model": self.vision.detector.model_id,
                "device": self.vision.detector.device_used,
                "inferenceMs": self.vision.detector.last_inference_ms,
                "vramMb": self.vision.detector.vram_mb,
                "framesProcessed": self.vision.frames_processed,
                "baselineCaptured": self.vision._baseline_rgb is not None,
                "latestChangedPct": self.vision.latest_changed_pct,
                "latestDetections": [d.wire() for d in self.vision.latest_detections[:12]],
                "activeRules": [r.wire() for r in self.vision.rules.values()],
                "triggersFired": self.vision.triggers_fired,
                "autonomousProgramRuns": self.vision.autonomous_program_runs,
            },
            "agent": {
                "model": self.claude_model,
                "hasApiKey": bool(os.environ.get("ANTHROPIC_API_KEY")),
                "autoHandleTriggers": self.auto_handle_triggers_with_claude,
                "whatsappChannel": self.notifier.configured_channel,
                "llmCallsTotal": self.llm_calls_total,
                "llmCallsFromUser": self.llm_calls_from_user,
                "llmCallsFromTriggers": self.llm_calls_from_triggers,
                "alertsSent": len(self.notifier.history),
                "triggerFailures": self.trigger_failures,
                "lastTriggerFailure": self.last_trigger_failure,
                "pendingTriggers": self._trigger_queue.qsize(),
            },
        }

    async def close(self) -> None:
        if self._trigger_worker_task is not None:
            self._trigger_worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._trigger_worker_task
        await self.vision.stop_watching()
        for c in (self._agent_client, self._watcher_client):
            if c is not None:
                with contextlib.suppress(Exception):
                    await c.close()
        if self._ws_endpoint is not None:
            with contextlib.suppress(Exception):
                await self._ws_endpoint.close()
        if self.gateway is not None:
            with contextlib.suppress(Exception):
                await self.gateway.close()
        await self.vision.close()
        await self.notifier.close()
        await self.camera.close()
