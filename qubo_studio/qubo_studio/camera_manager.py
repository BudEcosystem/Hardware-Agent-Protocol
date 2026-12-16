"""Qubo camera discovery, PTZ/audio/vision controls, presets, and live MQTT telemetry."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from qubopy import QuboClient, QuboMqttEvent, QuboMqttListener
from qubopy.devices import QuboCamera, QuboDevice
from qubopy.exceptions import QuboError

from qubo_studio.session import SessionManager

LOGGER = logging.getLogger("qubo_studio.camera_manager")


def _find_mobile_app_id(devices: list[QuboDevice], unit_id: str | None = None) -> str | None:
    """Return paired mobile app ID matching qubopy CLI resolution."""
    fallback: str | None = None
    for dev in devices:
        d_name = dev.name or ""
        app_id: str | None = None
        if d_name.startswith("Mobile App - "):
            app_id = d_name[len("Mobile App - ") :]
        elif d_name.startswith("MobileApp_"):
            app_id = d_name[len("MobileApp_") :]
        if not app_id:
            continue
        if unit_id and dev.unit_id == unit_id:
            return app_id
        if fallback is None:
            fallback = app_id
    return fallback


def parse_ptz_string(pos: str) -> tuple[int, int]:
    """Parse Qubo `horizontalVerticalPostion` like '0,-181' into (x, y)."""
    if not pos:
        return (0, 0)
    parts = [p.strip() for p in str(pos).split(",")]
    if len(parts) >= 2:
        try:
            return (int(float(parts[0])), int(float(parts[1])))
        except ValueError:
            pass
    return (0, 0)


def extract_shadow_services(device: QuboDevice) -> dict[str, dict[str, Any]]:
    """Extract normalized `{service_name: {attr: value}}` map from device shadow."""
    services: dict[str, dict[str, Any]] = {}
    raw = device.shadow.raw if device.shadow else None
    if isinstance(raw, dict) and isinstance(raw.get("services"), list):
        for entry in raw["services"]:
            if not isinstance(entry, dict):
                continue
            svc_name = entry.get("service")
            attrs = entry.get("attributes") or {}
            if not svc_name or not isinstance(attrs, dict):
                continue
            parsed: dict[str, Any] = {}
            for k, v in attrs.items():
                val = v.get("value") if isinstance(v, dict) else v
                if val is not None:
                    parsed[k] = val
            services[str(svc_name)] = parsed
    # Also include any dict-valued service entries from reported_state
    for k, v in (device.reported_state or {}).items():
        if isinstance(v, dict) and k not in services:
            services[k] = dict(v)
    return services


def serialize_camera(cam: QuboCamera) -> dict[str, Any]:
    x, y = parse_ptz_string(cam.pan_tilt_position)
    services = extract_shadow_services(cam)
    return {
        "device_id": cam.device_id,
        "unit_id": cam.unit_id,
        "entity_id": cam.entity_id,
        "name": cam.name,
        "model": cam.model,
        "device_type": cam.info.device_type,
        "is_camera": True,
        "privacy_mode": cam.is_privacy_mode_on,
        "night_mode": cam.night_mode,
        "motion_tracking": cam.is_motion_tracking_on,
        "siren": cam.is_siren_on,
        "motion_detected": cam.is_motion_detected,
        "person_detected": cam.is_person_detected,
        "ptz": {"x": x, "y": y, "raw": cam.pan_tilt_position},
        "network": {
            "lan_ip": cam.lan_ip_address,
            "wifi_ssid": cam.wifi_ssid,
            "wifi_rssi": cam.wifi_rssi,
        },
        "storage": {
            "sd_status": cam.sd_card_status,
            "free_mb": cam.sd_storage_free_mb,
            "total_mb": cam.sd_storage_total_mb,
        },
        "services": services,
    }


def serialize_device(dev: QuboDevice) -> dict[str, Any]:
    if isinstance(dev, QuboCamera):
        return serialize_camera(dev)
    return {
        "device_id": dev.device_id,
        "unit_id": dev.unit_id,
        "entity_id": dev.entity_id,
        "name": dev.name,
        "model": dev.model,
        "device_type": dev.info.device_type,
        "is_camera": False,
        "services": extract_shadow_services(dev),
    }


class CameraManager:
    """Coordinates Qubo Cloud client, camera commands, presets, and MQTT events."""

    def __init__(
        self,
        session_manager: SessionManager,
        presets_path: Path,
        on_event: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    ) -> None:
        self.session_manager = session_manager
        self.presets_path = presets_path
        self._on_event = on_event

        self._client: QuboClient | None = None
        self._devices: list[QuboDevice] = []
        self._mqtt: QuboMqttListener | None = None
        self._mqtt_connected: bool = False
        self._mqtt_error: str | None = None
        self._events: deque[dict[str, Any]] = deque(maxlen=150)
        self._ptz_cache: dict[str, tuple[int, int]] = {}
        self._lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._client is not None

    def get_mqtt_status(self) -> dict[str, Any]:
        return {
            "connected": self._mqtt_connected,
            "error": self._mqtt_error,
            "recent_events": len(self._events),
        }

    def get_recent_events(self) -> list[dict[str, Any]]:
        return list(self._events)

    def _record_event(self, payload: dict[str, Any]) -> None:
        self._events.appendleft(payload)
        if self._on_event is not None:
            try:
                res = self._on_event(payload)
                if asyncio.iscoroutine(res):
                    asyncio.create_task(res)
            except Exception:
                pass

    async def connect_from_session(self) -> list[dict[str, Any]]:
        """Initialize QuboClient from saved session, load devices, and start MQTT."""
        async with self._lock:
            await self._disconnect_unlocked()
            auth = self.session_manager.build_auth()
            if auth is None:
                return []

            client = QuboClient(auth)
            try:
                devices = await client.get_all_devices()
            except Exception:
                await client.close()
                raise

            self._client = client
            self._devices = devices
            for dev in devices:
                if isinstance(dev, QuboCamera):
                    with contextlib.suppress(Exception):
                        await dev.refresh()
                    self._ptz_cache[dev.device_id] = parse_ptz_string(dev.pan_tilt_position)

            # Start real-time MQTT telemetry listener in background (non-fatal if broker hiccups)
            asyncio.create_task(self._start_mqtt_background(), name="qubo-mqtt-start")
            return self.list_devices()

    async def _start_mqtt_background(self) -> None:
        if self._client is None:
            return
        try:
            listener = QuboMqttListener(self._client)

            def _handle_mqtt_event(event: QuboMqttEvent) -> None:
                params = event.parameters if isinstance(event.parameters, dict) else {}
                # Update cached PTZ if camera reported a new position
                if event.service == "panTiltControl" and "horizontalVerticalPostion" in params:
                    self._ptz_cache[event.device_uuid] = parse_ptz_string(
                        str(params["horizontalVerticalPostion"])
                    )
                self._record_event(
                    {
                        "type": "mqtt_event",
                        "timestamp": time.time(),
                        "device_uuid": event.device_uuid,
                        "service": event.service,
                        "event_name": event.event_name,
                        "parameters": params,
                    }
                )

            listener.add_event_listener(_handle_mqtt_event)
            await listener.start(connect_timeout=12.0)
            await listener.wait_subscribed(timeout=5.0)
            self._mqtt = listener
            self._mqtt_connected = True
            self._mqtt_error = None
            self._record_event(
                {
                    "type": "system",
                    "timestamp": time.time(),
                    "message": "Connected to Qubo Cloud MQTT telemetry broker",
                }
            )
        except Exception as exc:
            self._mqtt_connected = False
            self._mqtt_error = str(exc)
            LOGGER.warning("MQTT listener unavailable: %s", exc)

    async def disconnect(self) -> None:
        async with self._lock:
            await self._disconnect_unlocked()

    async def _disconnect_unlocked(self) -> None:
        if self._mqtt is not None:
            with contextlib.suppress(Exception):
                await self._mqtt.stop()
            self._mqtt = None
        self._mqtt_connected = False
        self._mqtt_error = None

        if self._client is not None:
            with contextlib.suppress(Exception):
                await self._client.close()
            self._client = None
        self._devices = []

    def list_devices(self) -> list[dict[str, Any]]:
        result = []
        for dev in self._devices:
            item = serialize_device(dev)
            if item.get("is_camera") and dev.device_id in self._ptz_cache:
                cx, cy = self._ptz_cache[dev.device_id]
                item["ptz"] = {"x": cx, "y": cy, "raw": f"{cx},{cy}"}
            result.append(item)
        return result

    def list_cameras(self) -> list[dict[str, Any]]:
        return [d for d in self.list_devices() if d.get("is_camera")]

    def get_camera(self, device_id: str | None = None) -> QuboCamera:
        cameras = [d for d in self._devices if isinstance(d, QuboCamera)]
        if not cameras:
            raise QuboError("No Qubo cameras found in this account.")
        if device_id:
            for cam in cameras:
                if cam.device_id == device_id:
                    return cam
            raise QuboError(f"Camera {device_id!r} not found.")
        return cameras[0]

    def resolve_user_app_id(self, cam: QuboCamera) -> str:
        assert self._client is not None
        base = _find_mobile_app_id(self._devices, unit_id=cam.unit_id) or self._client.auth.device_id
        return f"{base}_{cam.device_id}"

    async def refresh_camera(self, device_id: str) -> dict[str, Any]:
        cam = self.get_camera(device_id)
        await cam.refresh()
        if cam.pan_tilt_position:
            self._ptz_cache[cam.device_id] = parse_ptz_string(cam.pan_tilt_position)
        data = serialize_camera(cam)
        if cam.device_id in self._ptz_cache:
            cx, cy = self._ptz_cache[cam.device_id]
            data["ptz"] = {"x": cx, "y": cy, "raw": f"{cx},{cy}"}
        return data

    async def set_ptz(
        self,
        device_id: str,
        *,
        x: int | None = None,
        y: int | None = None,
        dx: int | None = None,
        dy: int | None = None,
    ) -> dict[str, Any]:
        cam = self.get_camera(device_id)
        cur_x, cur_y = self._ptz_cache.get(cam.device_id, parse_ptz_string(cam.pan_tilt_position))
        target_x = x if x is not None else cur_x + (dx or 0)
        target_y = y if y is not None else cur_y + (dy or 0)
        # Clamp to empirically verified Qubo Cam360 3MP hardware range:
        # x in [-1000, +1000] spans the full 360° physical circle (-1000 and +1000 meet directly behind);
        # y in [-500, +150] spans full floor (-500) -> eye/desk (-200) -> upper walls/ceiling (0..+50).
        target_x = max(-1000, min(1000, int(target_x)))
        target_y = max(-500, min(150, int(target_y)))

        resp = await cam.pan_tilt(target_x, target_y)
        self._ptz_cache[cam.device_id] = (target_x, target_y)
        self._record_event(
            {
                "type": "command",
                "timestamp": time.time(),
                "device_uuid": cam.device_id,
                "service": "panTiltControl",
                "event_name": "pan_tilt",
                "parameters": {"x": target_x, "y": target_y},
            }
        )
        return {"x": target_x, "y": target_y, "response": resp}

    async def set_privacy_mode(self, device_id: str, enabled: bool) -> dict[str, Any]:
        cam = self.get_camera(device_id)
        resp = await cam.set_privacy_mode(enabled)
        self._record_event(
            {
                "type": "command",
                "timestamp": time.time(),
                "device_uuid": cam.device_id,
                "service": "cameraFunction",
                "event_name": "privacy_mode",
                "parameters": {"enabled": enabled},
            }
        )
        return {"privacy_mode": enabled, "response": resp}

    async def set_night_mode(self, device_id: str, mode: str) -> dict[str, Any]:
        if mode not in ("auto", "true", "false"):
            raise ValueError("night mode must be 'auto', 'true', or 'false'")
        cam = self.get_camera(device_id)
        resp = await cam.set_night_mode(mode)
        self._record_event(
            {
                "type": "command",
                "timestamp": time.time(),
                "device_uuid": cam.device_id,
                "service": "nightModeControl",
                "event_name": "night_mode",
                "parameters": {"mode": mode},
            }
        )
        return {"night_mode": mode, "response": resp}

    async def set_motion_tracking(self, device_id: str, enabled: bool) -> dict[str, Any]:
        cam = self.get_camera(device_id)
        resp = await cam.set_motion_tracking(enabled)
        self._record_event(
            {
                "type": "command",
                "timestamp": time.time(),
                "device_uuid": cam.device_id,
                "service": "motionTracking",
                "event_name": "motion_tracking",
                "parameters": {"enabled": enabled},
            }
        )
        return {"motion_tracking": enabled, "response": resp}

    async def set_siren(self, device_id: str, enabled: bool) -> dict[str, Any]:
        cam = self.get_camera(device_id)
        services = extract_shadow_services(cam)
        if "intruderAlarmControl" in services:
            resp = await cam.set_service_attribute(
                service="intruderAlarmControl",
                attribute="intruderAlarm",
                value="enable" if enabled else "disable",
            )
        else:
            resp = await cam.set_siren(enabled)
        self._record_event(
            {
                "type": "command",
                "timestamp": time.time(),
                "device_uuid": cam.device_id,
                "service": "intruderAlarmControl" if "intruderAlarmControl" in services else "siren",
                "event_name": "siren",
                "parameters": {"enabled": enabled},
            }
        )
        return {"siren": enabled, "response": resp}

    async def set_service_attribute(
        self, device_id: str, service: str, attribute: str, value: Any
    ) -> dict[str, Any]:
        cam = self.get_camera(device_id)
        resp = await cam.set_service_attribute(service=service, attribute=attribute, value=value)
        self._record_event(
            {
                "type": "command",
                "timestamp": time.time(),
                "device_uuid": cam.device_id,
                "service": service,
                "event_name": f"set_{attribute}",
                "parameters": {attribute: value},
            }
        )
        return {"service": service, "attribute": attribute, "value": value, "response": resp}

    async def get_diagnostics(self, device_id: str) -> dict[str, Any]:
        cam = self.get_camera(device_id)
        storage: dict[str, Any] = {}
        rtsp_info: dict[str, Any] = {}
        events: list[dict[str, Any]] = []
        ooi_events: list[dict[str, Any]] = []

        with contextlib.suppress(Exception):
            await cam.refresh()
        with contextlib.suppress(Exception):
            storage = await cam.get_storage_info()
        with contextlib.suppress(Exception):
            info = await cam.get_rtsp_info()
            rtsp_info = {
                "is_supported": getattr(info, "is_supported", False),
                "stream_url": getattr(info, "stream_url", None),
                "username": getattr(info, "username", None),
            }
        with contextlib.suppress(Exception):
            events = await cam.get_events(version="v2", limit=15)
        with contextlib.suppress(Exception):
            ooi_events = await cam.get_ooi_events(limit=15)

        return {
            "camera": serialize_camera(cam),
            "storage_info": storage,
            "rtsp_info": rtsp_info,
            "recent_events": events,
            "ooi_events": ooi_events,
            "mqtt": self.get_mqtt_status(),
        }

    def make_stream_url_factory(
        self, device_id: str, quality: str = "high"
    ) -> tuple[QuboCamera, Callable[[], Awaitable[tuple[str, Callable[[], Awaitable[None]]]]]]:
        cam = self.get_camera(device_id)
        user_app_id = self.resolve_user_app_id(cam)

        async def _factory() -> tuple[str, Callable[[], Awaitable[None]]]:
            url = await cam.start_stream(quality=quality, user_app_id=user_app_id)
            app_session_id = getattr(url, "app_session_id", None)

            async def _stop_cb() -> None:
                with contextlib.suppress(Exception):
                    await cam.stop_stream(
                        app_session_id=app_session_id,
                        quality=quality,
                        user_app_id=user_app_id,
                    )

            return str(url), _stop_cb

        return cam, _factory

    # --- PTZ Presets (persisted locally as JSON) ---

    def _load_all_presets(self) -> dict[str, list[dict[str, Any]]]:
        if not self.presets_path.exists():
            return {}
        try:
            data = json.loads(self.presets_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_all_presets(self, data: dict[str, list[dict[str, Any]]]) -> None:
        self.presets_path.parent.mkdir(parents=True, exist_ok=True)
        self.presets_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def list_presets(self, device_id: str) -> list[dict[str, Any]]:
        return self._load_all_presets().get(device_id, [])

    def save_preset(self, device_id: str, name: str, x: int, y: int) -> list[dict[str, Any]]:
        all_p = self._load_all_presets()
        items = [p for p in all_p.get(device_id, []) if p.get("name") != name]
        items.append({"name": name, "x": int(x), "y": int(y)})
        all_p[device_id] = items
        self._save_all_presets(all_p)
        return items

    def delete_preset(self, device_id: str, name: str) -> list[dict[str, Any]]:
        all_p = self._load_all_presets()
        items = [p for p in all_p.get(device_id, []) if p.get("name") != name]
        all_p[device_id] = items
        self._save_all_presets(all_p)
        return items
