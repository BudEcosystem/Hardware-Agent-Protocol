"""Single-command production launcher, Web UI server, WebSocket event bus, and REST API for BHMS Qubo Guardian.

Usage:
    # Real Qubo Cam360 3MP + RTX 3080 Grounding DINO + Event-Triggered Claude 4.6 Web UI:
    PYTHONPATH=sdk/python/src ANTHROPIC_API_KEY=... \\
      examples/bhms/qubo_guardian/.venv/bin/python examples/bhms/qubo_guardian/run_guardian.py \\
      --mode live --port 8780

    # High-fidelity simulator mode (no camera cloud needed):
    PYTHONPATH=sdk/python/src \\
      examples/bhms/qubo_guardian/.venv/bin/python examples/bhms/qubo_guardian/run_guardian.py \\
      --mode sim --port 8780
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
import time
from pathlib import Path
from typing import Any, Literal

# Ensure venv site-packages + repo SDK + qubo_guardian directory are cleanly on sys.path
_THIS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _THIS_DIR.parents[2]
for _p in list(sys.path):
    if ".venv" in _p and "site-packages" in _p:
        sys.path.remove(_p)
        sys.path.insert(0, _p)
        break
for _extra in (str(_REPO_ROOT / "sdk/python/src"), str(_THIS_DIR)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

import uvicorn  # noqa: E402
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field, StrictInt  # noqa: E402

from guardian_agent import GUARDIAN_DEVICES, QuboGuardianStack  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
LOGGER = logging.getLogger("bhms.qubo_guardian.web")

STATIC_DIR = _THIS_DIR / "static"


class CommandBody(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=4000)


class ModelBody(BaseModel):
    model: str = Field(..., min_length=2, max_length=120)


class PickupSurveyBody(BaseModel, extra="forbid"):
    monitor: str = Field(..., min_length=1, max_length=1000)
    positions: list[tuple[StrictInt, StrictInt]] = Field(default_factory=list)


class NaturalLanguageRuleBody(BaseModel):
    expected_view_id: str | None = Field(None, pattern="^[0-9a-f]{32}$")
    monitor: str = Field(..., min_length=1, max_length=1000, description="Plain English: what should the camera watch for?")
    action: str = Field(
        default="Verify visually, capture a snapshot, and alert me on WhatsApp if genuine.",
        max_length=1000,
        description="Plain English: what should the AI agent do when that happens?",
    )
    use_llm: bool = True


class DoorReferenceBody(BaseModel, extra="forbid"):
    expected_view_id: str | None = Field(None, pattern="^[0-9a-f]{32}$")
    state: Literal["closed", "open", "clear"]


class PickupSceneBody(BaseModel, extra="forbid"):
    scene: Literal["open", "closed", "lift"]


class ToggleRuleBody(BaseModel):
    enabled: bool


class TestRuleBody(BaseModel):
    run_agent: bool = True


class PtzBody(BaseModel):
    x: float | None = None
    y: float | None = None
    dx: float | None = None
    dy: float | None = None
    preset: str | None = None
    save_preset: str | None = None


class CameraControlBody(BaseModel):
    action: str
    value: Any = None


def _snapshot_url_for(path_str: str) -> str:
    if not path_str:
        return ""
    name = Path(path_str).name
    return f"/api/captures/{name}" if name else ""


def _decorate_record(rec: dict[str, Any]) -> dict[str, Any]:
    out = dict(rec)
    if out.get("snapshotPath"):
        out["snapshotUrl"] = _snapshot_url_for(str(out["snapshotPath"]))
    return out


def create_app(stack: QuboGuardianStack) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        await stack.start()
        try:
            yield
        finally:
            await stack.close()

    app = FastAPI(title="BHMS Qubo Guardian Studio", version="0.4.0", lifespan=lifespan)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> Response:
        idx = STATIC_DIR / "index.html"
        if not idx.exists():
            return HTMLResponse("<h1>Qubo Guardian Studio UI not found</h1>", status_code=404)
        return FileResponse(idx, media_type="text/html")

    @app.get("/api/status")
    async def get_status() -> dict[str, Any]:
        return await stack.status()

    @app.get("/api/snapshot.jpg")
    async def get_snapshot(overlay: int = Query(default=0)) -> Response:
        frame = stack.vision.render_live_overlay_jpeg(stack.camera.latest_frame) if overlay else stack.camera.latest_frame
        if not frame:
            raise HTTPException(status_code=503, detail="No camera frame available yet")
        return Response(
            content=frame,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    @app.get("/api/stream.mjpeg")
    async def stream_mjpeg(overlay: int = Query(default=1), fps: float = Query(default=4.0, ge=0.5, le=15.0)) -> StreamingResponse:
        boundary = b"bhmsframe"
        interval = 1.0 / fps

        async def _gen():
            last_frame_at = 0.0
            last_sent_mono = 0.0
            while True:
                raw = stack.camera.latest_frame
                f_at = stack.camera.latest_frame_at
                now = time.monotonic()
                if raw and (f_at != last_frame_at or (now - last_sent_mono) >= 2.0):
                    frame = stack.vision.render_live_overlay_jpeg(raw) if overlay else raw
                    if frame:
                        yield (
                            b"--" + boundary + b"\r\n"
                            b"Content-Type: image/jpeg\r\n"
                            + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                            + frame
                            + b"\r\n"
                        )
                        last_frame_at = f_at
                        last_sent_mono = time.monotonic()
                await asyncio.sleep(max(0.05, interval))

        return StreamingResponse(
            _gen(),
            media_type="multipart/x-mixed-replace; boundary=bhmsframe",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/captures/{filename}")
    async def get_capture_file(filename: str) -> FileResponse:
        # Strict single-segment filename validation against path traversal
        if "/" in filename or "\\" in filename or ".." in filename or not filename.endswith((".jpg", ".jpeg", ".png")):
            raise HTTPException(status_code=400, detail="Invalid capture filename")
        target = (stack.vision.captures_dir / filename).resolve()
        if not str(target).startswith(str(stack.vision.captures_dir.resolve())) or not target.exists():
            raise HTTPException(status_code=404, detail="Capture not found")
        return FileResponse(target, media_type="image/jpeg")

    # ---- Natural Language Rule Composer & Rule Management ----

    @app.get("/api/rules")
    async def list_rules() -> dict[str, Any]:
        return {
            "count": len(stack.vision.rules),
            "rules": [r.wire() for r in stack.vision.rules.values()],
        }

    if stack.mode == "sim":
        @app.post("/api/sim/pickup")
        async def set_pickup_scene(body: PickupSceneBody) -> dict[str, Any]:
            # Only change the rendered room. The watcher sees normal camera frames.
            room = stack.camera.scene
            if body.scene == "lift" and room.door_closed is None:
                raise HTTPException(status_code=409, detail="Place the bag on the sofa first.")
            room.sofa_present = True
            if body.scene != "lift":
                room.door_closed = body.scene == "closed"
            room.adult_present = body.scene == "lift"
            room.bag_pos = (115, 115 if room.adult_present else 225)
            return {"scene": body.scene, "doorClosed": room.door_closed}

    @app.post("/api/vision/prepare")
    async def prepare_vision(task: Literal["detect", "pickup"] = "pickup") -> dict[str, Any]:
        try:
            return await stack.prepare_vision(task)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.post("/api/vision/survey")
    async def survey(body: PickupSurveyBody) -> dict[str, Any]:
        from bhms.protocol.errors import BhmsError
        from bhms.transport.base import TransportError

        try:
            result = await stack.survey_pickup_view(body.monitor, body.positions)
        except (BhmsError, TransportError, TimeoutError) as exc:
            raise HTTPException(status_code=409, detail=f"Survey interrupted. Check camera position. {exc}") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"selected": result["selected"], "finalViewId": result["finalViewId"],
                "finalPosition": result["finalPosition"],
                "views": [{"position": v["position"], "result": v["result"]} for v in result["views"]]}

    @app.post("/api/vision/door-reference")
    async def label_door(body: DoorReferenceBody) -> dict[str, Any]:
        try:
            return await stack.vision_action("record_door_reference", **body.model_dump(exclude_none=True))
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.post("/api/rules/nl")
    async def create_rule_nl(body: NaturalLanguageRuleBody) -> JSONResponse:
        try:
            res = await stack.compile_natural_language_rule(
                body.monitor, body.action, use_llm=body.use_llm, expected_view_id=body.expected_view_id
            )
            return JSONResponse(res)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except Exception as exc:
            LOGGER.exception("Failed to compile natural-language rule")
            raise HTTPException(status_code=500, detail=str(exc)) from None

    @app.post("/api/rules/{rule_id}/toggle")
    async def toggle_rule(rule_id: str, body: ToggleRuleBody) -> dict[str, Any]:
        assert stack._agent_client is not None
        if rule_id not in stack.vision.rules:
            raise HTTPException(status_code=404, detail=f"Rule {rule_id!r} not found")
        try:
            await stack.vision_action("set_rule_enabled", rule_id=rule_id, enabled=body.enabled)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"rule": stack.vision.rules[rule_id].wire(), "operationState": "completed"}

    @app.delete("/api/rules/{rule_id}")
    async def delete_rule(rule_id: str) -> dict[str, Any]:
        assert stack._agent_client is not None
        try:
            result = await stack.vision_action("remove_rule", rule_id=rule_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {
            "removed": result["removed"],
            "ruleId": rule_id,
            "rules": [r.wire() for r in stack.vision.rules.values()],
        }

    @app.post("/api/rules/{rule_id}/test")
    async def test_rule(rule_id: str, body: TestRuleBody | None = None) -> dict[str, Any]:
        if rule_id not in stack.vision.rules:
            raise HTTPException(status_code=404, detail=f"Rule {rule_id!r} not found")
        trig = await stack.vision.trigger_rule_manually(rule_id, fallback_jpeg=stack.camera.latest_frame)
        out: dict[str, Any] = {"trigger": _decorate_record(trig)}
        want_agent = True if body is None else body.run_agent
        if want_agent and trig.get("actionMode") == "alert_agent":
            import os

            if os.environ.get("ANTHROPIC_API_KEY"):
                report = await stack.handle_trigger_with_claude(trig)
                out["agentReport"] = report
            elif stack.auto_handle_triggers_with_claude:
                status = await stack.send_trigger_alert(trig)
                out["agentReport"] = {"note": "No model key configured. Used the alert notifier.",
                                      "status": status or "review_required"}
            else:
                out["agentReport"] = {"note": "No model key configured. Automatic alerts are disabled."}
        return out

    # ---- Free-Form Natural-Language Agent Chat / Live Camera Query ----

    @app.post("/api/agent/model")
    async def set_agent_model(body: ModelBody) -> dict[str, Any]:
        stack.claude_model = body.model.strip()
        stack.broadcast_ui_event("system", {"level": "info", "message": f"Switched active Claude model to {stack.claude_model}"})
        return {"model": stack.claude_model}

    @app.post("/api/command")
    async def run_command(body: CommandBody) -> JSONResponse:
        import os

        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise HTTPException(
                status_code=400,
                detail="ANTHROPIC_API_KEY is not configured on the server; use the Rule Composer (which includes an offline fallback) or set ANTHROPIC_API_KEY.",
            )
        try:
            res = await stack.handle_user_command(body.prompt)
            return JSONResponse(res)
        except Exception as exc:
            LOGGER.exception("Agent command failed")
            raise HTTPException(status_code=500, detail=str(exc)) from None

    # ---- Camera PTZ & Hardware Controls (100% routed through BHMS Gateway + Leases!) ----

    @app.post("/api/camera/ptz")
    async def camera_ptz(body: PtzBody) -> dict[str, Any]:
        from bhms.protocol.errors import BhmsError

        assert stack._agent_client is not None
        try:
            lease = (await stack._agent_client.leases_acquire(["qubo/cam360/ptz"], 15_000, wait_ms=3000)).lease
        except BhmsError as exc:
            if exc.bhms_code == "LEASE_CONFLICT":
                raise HTTPException(
                    status_code=409,
                    detail="Camera PTZ is currently in use by an active agent scan — please wait a few seconds.",
                ) from None
            raise HTTPException(status_code=400, detail=str(exc)) from None
        try:
            if body.save_preset:
                op = await stack._agent_client.actions_invoke(
                    "qubo/cam360", "ptz_preset_save", {"name": body.save_preset},
                    lease_id=lease.lease_id, wait_ms=5000,
                )
            elif body.preset:
                op = await stack._agent_client.actions_invoke(
                    "qubo/cam360", "ptz_preset_goto", {"name": body.preset},
                    lease_id=lease.lease_id, wait_ms=10_000,
                )
            elif body.dx is not None or body.dy is not None:
                op = await stack._agent_client.actions_invoke(
                    "qubo/cam360", "pan_tilt_step", {"dx": float(body.dx or 0.0), "dy": float(body.dy or 0.0), "settle_ms": 1500},
                    lease_id=lease.lease_id, wait_ms=12_000,
                )
            elif body.x is not None and body.y is not None:
                op = await stack._agent_client.actions_invoke(
                    "qubo/cam360", "pan_tilt_move", {"x": float(body.x), "y": float(body.y), "settle_ms": 1500},
                    lease_id=lease.lease_id, wait_ms=12_000,
                )
            else:
                raise HTTPException(status_code=400, detail="Provide x/y, dx/dy, preset, or save_preset")
            return {"ok": op.operation.state == "completed", "result": op.operation.result}
        finally:
            with contextlib.suppress(Exception):
                await stack._agent_client.leases_release(lease.lease_id)

    @app.post("/api/camera/control")
    async def camera_control(body: CameraControlBody) -> dict[str, Any]:
        assert stack._agent_client is not None
        act = body.action
        val = body.value
        if act == "night_vision":
            op = await stack._agent_client.actions_invoke("qubo/cam360", "set_night_vision", {"mode": str(val)}, wait_ms=8000)
            return {"ok": True, "result": op.operation.result}
        if act == "led":
            op = await stack._agent_client.actions_invoke("qubo/cam360", "set_led", {"enabled": bool(val)}, wait_ms=8000)
            return {"ok": True, "result": op.operation.result}
        if act == "wdr":
            op = await stack._agent_client.actions_invoke("qubo/cam360", "set_wdr", {"enabled": bool(val)}, wait_ms=8000)
            return {"ok": True, "result": op.operation.result}
        if act == "motion_tracking":
            op = await stack._agent_client.actions_invoke("qubo/cam360", "set_motion_tracking", {"enabled": bool(val)}, wait_ms=8000)
            return {"ok": True, "result": op.operation.result}
        if act == "baby_audio_alert":
            op = await stack._agent_client.actions_invoke("qubo/cam360", "set_baby_audio_alert", {"enabled": bool(val)}, wait_ms=8000)
            return {"ok": True, "result": op.operation.result}
        if act == "reset_baseline":
            op = await stack._agent_client.actions_invoke("vision/gpu_watcher", "reset_baseline", {}, wait_ms=5000)
            return {"ok": True, "result": op.operation.result}
        if act == "capture_frame":
            op = await stack._agent_client.actions_invoke("qubo/cam360", "capture_frame", {}, wait_ms=20_000)
            return {"ok": True, "result": op.operation.result}
        if act == "reconnect_stream":
            op = await stack._agent_client.actions_invoke("qubo/cam360", "reconnect_stream", {}, wait_ms=10_000)
            return {"ok": True, "result": op.operation.result}
        if act == "siren_dry_run":
            lease = (await stack._agent_client.leases_acquire(["qubo/cam360/audio"], 5000, wait_ms=2000)).lease
            try:
                dry = await stack._agent_client.actions_dry_run(
                    "qubo/cam360", "trigger_siren", {"enabled": True, "duration_s": 5.0}, lease_id=lease.lease_id
                )
                return {"ok": True, "result": dry}
            finally:
                with contextlib.suppress(Exception):
                    await stack._agent_client.leases_release(lease.lease_id)
        raise HTTPException(status_code=400, detail=f"Unsupported control action {act!r}")

    # ---- BHMS Protocol & Agent Manual Inspector ----

    @app.get("/api/bhms/devices")
    async def bhms_devices() -> dict[str, Any]:
        assert stack._agent_client is not None
        devs = (await stack._agent_client.devices_list()).devices
        leases = await stack._agent_client.leases_list()
        programs = await stack._agent_client.programs_list()
        return {
            "protocolVersion": stack._agent_client.version,
            "gatewayWsUrl": stack.ws_url,
            "devices": [d.model_dump(by_alias=True) for d in devs],
            "leases": leases,
            "programs": [p.model_dump(by_alias=True) for p in programs.programs],
        }

    @app.get("/api/bhms/manual")
    async def bhms_manual(device_id: str | None = Query(default=None)) -> dict[str, Any]:
        assert stack._agent_client is not None
        toc = await stack._agent_client.manuals_toc(device_id=device_id or None)
        sec_ids = [s["id"] for s in toc.get("sections", [])]
        content = await stack._agent_client.manuals_read(sections=sec_ids, device_id=device_id or None)
        return {"deviceId": device_id, "toc": toc, "manual": content}

    # ---- Activity, Alerts, Triggers & Software Stop ----

    @app.get("/api/alerts")
    async def get_alerts() -> dict[str, Any]:
        items = [_decorate_record(a) for a in reversed(stack.notifier.history[-50:])]
        return {"count": len(items), "alerts": items}

    @app.get("/api/triggers")
    async def get_triggers() -> dict[str, Any]:
        items = [_decorate_record(t) for t in reversed(stack.received_triggers[-50:])]
        return {"count": len(items), "triggers": items}

    @app.get("/api/activity")
    async def get_activity() -> dict[str, Any]:
        items = []
        for ev in reversed(list(stack.activity_log)):
            d = ev.get("data")
            if isinstance(d, dict) and d.get("snapshotPath"):
                ev = {**ev, "data": _decorate_record(d)}
            items.append(ev)
        return {"count": len(items), "events": items}

    @app.post("/api/stop")
    async def software_stop() -> dict[str, Any]:
        assert stack._agent_client is not None
        t0 = time.perf_counter()
        res = await stack._agent_client.stop("user software stop via Guardian Studio UI", scope="all", wait_ms=3000)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        stops = [s.model_dump(by_alias=True) for s in res.stops]
        # An offline upstream can disappear from the gateway's all-devices reply.
        missing = sorted(GUARDIAN_DEVICES - {s.device_id for s in res.stops})
        pending = [f"{s.device_id} ({s.outcome})" for s in res.stops if s.outcome != "confirmed"]
        pending.extend(f"{device} (no reply)" for device in missing)
        message = ("Software stop unconfirmed for " + ", ".join(pending) if pending else
                   f"Software stop confirmed by {len(stops)} devices in {elapsed_ms} ms")
        result = {"elapsedMs": elapsed_ms, "stops": stops, "confirmed": not pending,
                  "missing": missing, "message": message}
        stack.broadcast_ui_event("system", {"level": "warning" if not pending else "error", **result})
        return result

    # ---- Real-Time WebSocket Event & Telemetry Push ----

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        await websocket.accept()
        q = stack.subscribe_ui()

        async def wait_for_disconnect() -> None:
            while (await websocket.receive())["type"] != "websocket.disconnect":
                pass

        async def send_updates() -> None:
            next_status = 0.0
            while True:
                remaining = next_status - time.monotonic()
                if remaining <= 0:
                    await websocket.send_json({"type": "status", "timestamp": time.time(), "data": await stack.status()})
                    next_status = time.monotonic() + 1.5
                    continue
                try:
                    async with asyncio.timeout(remaining):
                        ev = await q.get()
                except TimeoutError:
                    continue
                if isinstance(ev.get("data"), dict) and ev["data"].get("snapshotPath"):
                    ev = {**ev, "data": _decorate_record(ev["data"])}
                await websocket.send_json(ev)

        # An idle queue cannot signal that the last browser left. Stop both
        # workers when either side closes, even if no other event arrives.
        workers = [asyncio.create_task(wait_for_disconnect()), asyncio.create_task(send_updates())]
        try:
            done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, OSError):
            pass
        finally:
            for task in workers:
                task.cancel()
            stack.unsubscribe_ui(q)
            await asyncio.gather(*workers, return_exceptions=True)

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="BHMS Qubo Guardian Studio Web Server")
    parser.add_argument("--mode", choices=["live", "sim"], default="live")
    parser.add_argument("--device-uuid", help="Select a specific camera. Required for multi-camera accounts.")
    parser.add_argument("--backend", choices=["auto", "grounding_dino_cuda", "fast_cv"], default="grounding_dino_cuda")
    parser.add_argument("--allow-model-downloads", action="store_true", help="Permit fetching pinned vision files")
    parser.add_argument("--model-budget-bytes", type=int, default=900_000_000)
    parser.add_argument("--pickup-profile", choices=["auto", "full"], default="auto",
                        help="Time CPU pickup configurations automatically or preserve full-size inference")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8780)
    parser.add_argument("--fps", type=float, default=2.5)
    parser.add_argument("--work-dir", default=str(_THIS_DIR / "state"))
    parser.add_argument("--auto-claude-triggers", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()

    stack = QuboGuardianStack(
        work_dir=Path(args.work_dir),
        mode=args.mode,
        device_uuid=args.device_uuid,
        vision_backend=args.backend,
        allow_model_downloads=args.allow_model_downloads,
        model_budget_bytes=args.model_budget_bytes,
        pickup_profile=args.pickup_profile,
        default_fps=args.fps,
        auto_handle_triggers_with_claude=args.auto_claude_triggers,
    )
    app = create_app(stack)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
