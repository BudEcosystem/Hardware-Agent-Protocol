"""FastAPI backend for Qubo Camera Studio."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from qubopy.exceptions import QuboError

from qubo_studio.camera_manager import CameraManager
from qubo_studio.session import DEFAULT_SESSION_PATH, SessionManager
from qubo_studio.stream_relay import StreamRelay

LOGGER = logging.getLogger("qubo_studio.server")

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"


# --- Request Schemas ---


class EmailLoginRequest(BaseModel):
    email: str
    password: str
    device_name: str = "QuboStudio"


class PhoneOtpRequest(BaseModel):
    phone: str
    isd_code: str = "+91"
    device_name: str = "QuboStudio"


class PhoneOtpVerifyRequest(BaseModel):
    otp: str
    profile_index: int | None = None
    phone: str | None = None
    isd_code: str | None = None


class StreamStartRequest(BaseModel):
    device_id: str | None = None
    quality: str = Field(default="high", pattern="^(high|low)$")
    mode: str = Field(default="live", pattern="^(live|demo)$")


class PtzRequest(BaseModel):
    x: int | None = None
    y: int | None = None
    dx: int | None = None
    dy: int | None = None


class PresetRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    x: int
    y: int


class ToggleRequest(BaseModel):
    enabled: bool


class NightModeRequest(BaseModel):
    mode: str = Field(pattern="^(auto|true|false)$")


class AttributeRequest(BaseModel):
    service: str = Field(min_length=1)
    attribute: str = Field(min_length=1)
    value: Any


class CaptureLabelRequest(BaseModel):
    label: str = "capture"


class EventHub:
    """Broadcasts JSON events (MQTT, stream status, commands) to browser WebSockets."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self._clients:
            return
        text = json.dumps(payload, default=str)
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)


def create_app(
    *,
    session_path: Path | None = None,
    captures_dir: Path | None = None,
    presets_path: Path | None = None,
) -> FastAPI:
    captures = captures_dir or (BASE_DIR / "captures")
    presets = presets_path or (BASE_DIR / "presets.json")
    hub = EventHub()
    session_mgr = SessionManager(session_path=session_path or DEFAULT_SESSION_PATH)

    async def _broadcast_stream_status(status: dict[str, Any]) -> None:
        await hub.broadcast({"type": "stream_status", "data": status})

    async def _broadcast_camera_event(event: dict[str, Any]) -> None:
        await hub.broadcast(event)

    relay = StreamRelay(captures_dir=captures, on_status_change=_broadcast_stream_status)
    cam_mgr = CameraManager(
        session_manager=session_mgr,
        presets_path=presets,
        on_event=_broadcast_camera_event,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if session_mgr.load_session_dict():
            try:
                await cam_mgr.connect_from_session()
                LOGGER.info("Loaded existing Qubo session from %s", session_mgr.session_path)
            except Exception as exc:
                LOGGER.warning("Existing Qubo session could not connect: %s", exc)
        yield
        await relay.stop()
        await cam_mgr.disconnect()

    app = FastAPI(title="Qubo Camera Studio", version="0.1.0", lifespan=lifespan)
    app.state.session_mgr = session_mgr
    app.state.cam_mgr = cam_mgr
    app.state.relay = relay
    app.state.hub = hub

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/favicon.ico")
    async def favicon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            '<rect width="64" height="64" rx="14" fill="#131822"/>'
            '<circle cx="32" cy="32" r="18" fill="none" stroke="#3b82f6" stroke-width="5"/>'
            '<circle cx="32" cy="32" r="7" fill="#22c55e"/>'
            "</svg>"
        )
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "auth": session_mgr.get_status(),
            "connected": cam_mgr.is_connected,
            "stream": relay.get_status(),
            "mqtt": cam_mgr.get_mqtt_status(),
        }

    # --- Auth Routes ---

    @app.get("/api/auth/status")
    async def auth_status() -> dict[str, Any]:
        status = session_mgr.get_status()
        status["connected"] = cam_mgr.is_connected
        status["camera_count"] = len(cam_mgr.list_cameras())
        return status

    @app.post("/api/auth/login/email")
    async def login_email(req: EmailLoginRequest) -> dict[str, Any]:
        try:
            status = await session_mgr.login_email(req.email, req.password, req.device_name)
            devices = await cam_mgr.connect_from_session()
            return {"status": status, "devices": devices}
        except QuboError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/auth/login/phone/request")
    async def login_phone_request(req: PhoneOtpRequest) -> dict[str, Any]:
        try:
            return await session_mgr.request_phone_otp(
                req.phone, isd_code=req.isd_code, device_name=req.device_name
            )
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/auth/login/phone/verify")
    async def login_phone_verify(req: PhoneOtpVerifyRequest) -> dict[str, Any]:
        try:
            res = await session_mgr.verify_phone_otp(
                req.otp,
                profile_index=req.profile_index,
                phone=req.phone,
                isd_code=req.isd_code,
            )
            if res.get("needs_profile_selection"):
                return res
            devices = await cam_mgr.connect_from_session()
            return {"status": res, "devices": devices}
        except QuboError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/auth/reload")
    async def auth_reload() -> dict[str, Any]:
        try:
            devices = await cam_mgr.connect_from_session()
            return {"status": session_mgr.get_status(), "devices": devices}
        except Exception as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @app.post("/api/auth/logout")
    async def auth_logout() -> dict[str, Any]:
        await relay.stop()
        await cam_mgr.disconnect()
        session_mgr.clear_session()
        return {"status": session_mgr.get_status()}

    # --- Devices & Camera Controls ---

    @app.get("/api/devices")
    async def list_devices() -> dict[str, Any]:
        return {
            "authenticated": session_mgr.get_status().get("authenticated", False),
            "connected": cam_mgr.is_connected,
            "devices": cam_mgr.list_devices(),
            "cameras": cam_mgr.list_cameras(),
            "mqtt": cam_mgr.get_mqtt_status(),
        }

    @app.post("/api/cameras/{device_id}/refresh")
    async def refresh_camera(device_id: str) -> dict[str, Any]:
        try:
            return await cam_mgr.refresh_camera(device_id)
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cameras/{device_id}/ptz")
    async def control_ptz(device_id: str, req: PtzRequest) -> dict[str, Any]:
        try:
            return await cam_mgr.set_ptz(device_id, x=req.x, y=req.y, dx=req.dx, dy=req.dy)
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/cameras/{device_id}/presets")
    async def get_presets(device_id: str) -> dict[str, Any]:
        return {"presets": cam_mgr.list_presets(device_id)}

    @app.post("/api/cameras/{device_id}/presets")
    async def save_preset(device_id: str, req: PresetRequest) -> dict[str, Any]:
        return {"presets": cam_mgr.save_preset(device_id, req.name, req.x, req.y)}

    @app.delete("/api/cameras/{device_id}/presets/{name}")
    async def delete_preset(device_id: str, name: str) -> dict[str, Any]:
        return {"presets": cam_mgr.delete_preset(device_id, name)}

    @app.post("/api/cameras/{device_id}/privacy")
    async def control_privacy(device_id: str, req: ToggleRequest) -> dict[str, Any]:
        try:
            return await cam_mgr.set_privacy_mode(device_id, req.enabled)
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cameras/{device_id}/night-mode")
    async def control_night_mode(device_id: str, req: NightModeRequest) -> dict[str, Any]:
        try:
            return await cam_mgr.set_night_mode(device_id, req.mode)
        except (QuboError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cameras/{device_id}/motion-tracking")
    async def control_motion_tracking(device_id: str, req: ToggleRequest) -> dict[str, Any]:
        try:
            return await cam_mgr.set_motion_tracking(device_id, req.enabled)
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cameras/{device_id}/siren")
    async def control_siren(device_id: str, req: ToggleRequest) -> dict[str, Any]:
        try:
            return await cam_mgr.set_siren(device_id, req.enabled)
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cameras/{device_id}/attribute")
    async def control_attribute(device_id: str, req: AttributeRequest) -> dict[str, Any]:
        try:
            return await cam_mgr.set_service_attribute(
                device_id, req.service, req.attribute, req.value
            )
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/cameras/{device_id}/diagnostics")
    async def camera_diagnostics(device_id: str) -> dict[str, Any]:
        try:
            return await cam_mgr.get_diagnostics(device_id)
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Streaming Routes ---

    @app.get("/api/stream/status")
    async def stream_status() -> dict[str, Any]:
        return relay.get_status()

    @app.post("/api/stream/start")
    async def stream_start(req: StreamStartRequest) -> dict[str, Any]:
        if req.mode == "demo":
            return await relay.start_demo(quality=req.quality)

        if not cam_mgr.is_connected:
            raise HTTPException(
                status_code=401,
                detail="Not signed in to Qubo Cloud. Sign in first or use demo mode.",
            )
        try:
            cam, factory = cam_mgr.make_stream_url_factory(req.device_id or "", quality=req.quality)
            return await relay.start_live(
                device_id=cam.device_id,
                device_name=cam.name,
                url_factory=factory,
                quality=req.quality,
            )
        except QuboError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/stream/stop")
    async def stream_stop() -> dict[str, Any]:
        return await relay.stop()

    @app.websocket("/ws/stream")
    async def ws_stream(ws: WebSocket) -> None:
        await ws.accept()
        q = relay.subscribe()
        try:
            while True:
                kind, payload = await q.get()
                if kind == "mime":
                    await ws.send_text(json.dumps({"type": "mime", "mime": payload}))
                elif kind in ("init", "frag"):
                    assert isinstance(payload, bytes)
                    await ws.send_bytes(payload)
                elif kind == "eof":
                    await ws.send_text(json.dumps({"type": "eof"}))
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            relay.unsubscribe(q)

    @app.get("/api/stream/live.mp4")
    async def stream_live_mp4() -> StreamingResponse:
        if not relay.is_running:
            raise HTTPException(status_code=409, detail="Stream is not running.")

        async def _gen() -> AsyncIterator[bytes]:
            q = relay.subscribe()
            try:
                while True:
                    kind, payload = await q.get()
                    if kind in ("init", "frag") and isinstance(payload, bytes):
                        yield payload
                    elif kind == "eof":
                        break
            finally:
                relay.unsubscribe(q)

        return StreamingResponse(_gen(), media_type="video/mp4")

    @app.get("/api/stream/mjpeg")
    async def stream_mjpeg() -> StreamingResponse:
        if not relay.is_running:
            raise HTTPException(status_code=409, detail="Stream is not running.")

        async def _gen() -> AsyncIterator[bytes]:
            while relay.is_running:
                frame = await relay.render_jpeg_frame()
                if frame:
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(frame)}\r\n\r\n".encode()
                        + frame
                        + b"\r\n"
                    )
                await asyncio.sleep(0.35)

        return StreamingResponse(
            _gen(), media_type="multipart/x-mixed-replace; boundary=frame"
        )

    # --- Captures (Snapshots & MP4 Recordings) ---

    @app.post("/api/capture/snapshot")
    async def capture_snapshot(req: CaptureLabelRequest | None = None) -> dict[str, Any]:
        try:
            label = req.label if req else "snapshot"
            return await relay.capture_snapshot(label=label)
        except Exception as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/capture/record/start")
    async def record_start(req: CaptureLabelRequest | None = None) -> dict[str, Any]:
        try:
            label = req.label if req else "recording"
            return await relay.start_recording(label=label)
        except Exception as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/capture/record/stop")
    async def record_stop() -> dict[str, Any]:
        try:
            return await relay.stop_recording()
        except Exception as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/captures")
    async def list_captures() -> dict[str, Any]:
        return {"captures": relay.list_captures()}

    @app.get("/api/captures/{filename}")
    async def download_capture(filename: str) -> FileResponse:
        path = relay.get_capture_path(filename)
        if path is None:
            raise HTTPException(status_code=404, detail="Capture not found.")
        return FileResponse(path, filename=path.name)

    @app.delete("/api/captures/{filename}")
    async def remove_capture(filename: str) -> dict[str, Any]:
        ok = relay.delete_capture(filename)
        if not ok:
            raise HTTPException(status_code=404, detail="Capture not found.")
        return {"deleted": filename}

    # --- Real-time Events WebSocket ---

    @app.get("/api/events")
    async def get_events() -> dict[str, Any]:
        return {
            "events": cam_mgr.get_recent_events(),
            "mqtt": cam_mgr.get_mqtt_status(),
        }

    @app.websocket("/ws/events")
    async def ws_events(ws: WebSocket) -> None:
        await hub.connect(ws)
        try:
            await ws.send_text(
                json.dumps(
                    {
                        "type": "snapshot",
                        "stream": relay.get_status(),
                        "mqtt": cam_mgr.get_mqtt_status(),
                        "events": cam_mgr.get_recent_events()[:30],
                    },
                    default=str,
                )
            )
            while True:
                # Keep alive; ignore client pings
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(ws.receive_text(), timeout=30.0)
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            hub.disconnect(ws)

    return app


app = create_app()
