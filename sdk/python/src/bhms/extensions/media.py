"""Opt-in Extension ``io.bhms.media.v1`` — Out-of-Band Media Plane Sessions (TV / Projector / Speaker / Display).

Keeps BHMS Core (Layer 0) 100% codec- and media-agnostic. Only displays, projectors, speakers,
or high-rate video/audio bridges register this extension to negotiate:

* Unbounded, lease-bound media sessions (bypassing the 24 h finite action ``maxDurationMs`` cap)
* WebRTC (WHIP/WHEP SDP offer/answer + ICE), RTSP/SRT, HLS/DASH, and HDMI/CEC/Cast handoff
* EDID mode/HDR/HDCP/audio sink negotiation & A/V synchronization telemetry (``avSkewMs``, ``ptsNs``)
* Immediate screen blanking / audio muting on ``stop`` or lease expiry (``onLeaseLoss="blank"``)
"""

from __future__ import annotations

import contextlib
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import iso, now_ns

MEDIA_EXT_ID = "io.bhms.media.v1"
MEDIA_EXT_KEY = "io.bhms/media.v1"
MEDIA_TRANSPORTS = ("webrtc", "rtsp", "srt", "hls", "dash", "hdmi-cec", "cast")


@dataclass
class MediaSinkProfile:
    device_id: str
    edid_modes: list[dict[str, Any]]
    audio_codecs: list[str] = field(default_factory=lambda: ["opus", "aac", "pcm_s16le"])
    video_codecs: list[str] = field(default_factory=lambda: ["h265", "h264", "av1"])
    hdcp_version: str = "2.2"
    inputs: list[str] = field(default_factory=lambda: ["hdmi-1", "webrtc", "hls"])
    on_blank: Callable[[str, str], Awaitable[None] | None] | None = None
    on_control: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]] | dict[str, Any]] | None = None


@dataclass
class MediaSession:
    session_id: str
    device_id: str
    transport: str
    principal_id: str
    lease_id: str | None
    on_lease_loss: str
    edid_mode: dict[str, Any]
    tracks: list[dict[str, Any]]
    source_uri: str | None = None
    answer_sdp: str | None = None
    state: str = "playing"  # "playing" | "paused" | "blanked" | "closed"
    volume_db: float = -12.0
    muted: bool = False
    blanked: bool = False
    av_skew_ms: float = 0.4
    bitrate_kbps: int = 18_500
    underrun_count: int = 0
    created_at: str = ""

    def wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "sessionId": self.session_id,
            "deviceId": self.device_id,
            "transport": self.transport,
            "state": self.state,
            "edidMode": self.edid_mode,
            "tracks": list(self.tracks),
            "onLeaseLoss": self.on_lease_loss,
            "volumeDb": self.volume_db,
            "muted": self.muted,
            "blanked": self.blanked,
            "avSkewMs": self.av_skew_ms,
            "bitrateKbps": self.bitrate_kbps,
            "underrunCount": self.underrun_count,
            "createdAt": self.created_at,
        }
        if self.lease_id is not None:
            out["leaseId"] = self.lease_id
        if self.source_uri is not None:
            out["sourceUri"] = self.source_uri
        if self.answer_sdp is not None:
            out["answerSdp"] = self.answer_sdp
        return out


class MediaExtension:
    """Implements ``io.bhms.media.v1`` methods and wires them cleanly to a ``DeviceServer`` or ``Gateway``."""

    def __init__(self) -> None:
        self.profiles: dict[str, MediaSinkProfile] = {}
        self.sessions: dict[str, MediaSession] = {}

    def register_sink(self, profile: MediaSinkProfile) -> None:
        self.profiles[profile.device_id] = profile

    @property
    def capability(self) -> dict[str, Any]:
        return {
            "version": 1,
            "transports": list(MEDIA_TRANSPORTS),
            "sinks": sorted(self.profiles),
        }

    def attach(self, server: Any) -> None:
        """Register ``io.bhms.media.v1`` capability and RPC handlers on a ``DeviceServer`` or ``Gateway``."""

        def _auth(ctx: Any) -> Any:
            return server.auth.authenticate(ctx) if hasattr(server, "auth") else server.authenticate(ctx)

        async def _capabilities(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "reading media capabilities requires read scope")
            did = params.get("deviceId") if isinstance(params, dict) else None
            if did:
                prof = self.profiles.get(did)
                if prof is None:
                    raise BhmsError("UNKNOWN_DEVICE", f"no media sink registered for {did!r}", field="deviceId")
                return {
                    "deviceId": did,
                    "edidModes": prof.edid_modes,
                    "videoCodecs": prof.video_codecs,
                    "audioCodecs": prof.audio_codecs,
                    "hdcpVersion": prof.hdcp_version,
                    "inputs": prof.inputs,
                }
            return {
                "sinks": {
                    k: {
                        "edidModes": v.edid_modes,
                        "videoCodecs": v.video_codecs,
                        "audioCodecs": v.audio_codecs,
                        "hdcpVersion": v.hdcp_version,
                        "inputs": v.inputs,
                    }
                    for k, v in self.profiles.items()
                }
            }

        async def _open(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            did = params.get("deviceId")
            transport = params.get("transport", "webrtc")
            if not isinstance(did, str) or did not in self.profiles:
                raise BhmsError("UNKNOWN_DEVICE", f"no media sink {did!r}", field="deviceId",
                                bound=sorted(self.profiles))
            if transport not in MEDIA_TRANSPORTS:
                raise BhmsError("INVALID_ARGUMENT", f"unsupported media transport {transport!r}",
                                field="transport", bound=list(MEDIA_TRANSPORTS))
            if not p.can_invoke(did, "media", ()):
                raise BhmsError("UNAUTHORIZED", f"opening media session on {did} requires invoke scope")
            prof = self.profiles[did]
            lease_id = params.get("leaseId")
            # Validate lease if supplied
            if lease_id is not None and hasattr(server, "leases"):
                leases_mgr = server.leases.manager if hasattr(server.leases, "manager") else server.leases
                dev = server.devices.get(did) if hasattr(server, "devices") else None
                res_list = dev.resources if dev is not None else []
                if res_list:
                    leases_mgr.admit(p, lease_id, res_list, required=True)
            req_mode = params.get("edidMode")
            edid = req_mode if isinstance(req_mode, dict) else (
                prof.edid_modes[0] if prof.edid_modes else {"width": 1920, "height": 1080, "refreshHz": 60, "hdr": "sdr"}
            )
            offer_sdp = params.get("offerSdp")
            answer_sdp = None
            if transport == "webrtc":
                # Deterministic SDP answer confirming negotiated codec & EDID resolution
                answer_sdp = (
                    "v=0\r\n"
                    f"o=bhms-media 1 1 IN IP4 127.0.0.1\r\n"
                    f"s={did}\r\n"
                    f"t=0 0\r\n"
                    f"m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
                    f"a=rtpmap:96 H265/90000\r\n"
                    f"a=bhms-edid:{edid.get('width', 1920)}x{edid.get('height', 1080)}@{edid.get('refreshHz', 60)}\r\n"
                    f"m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
                    f"a=rtpmap:111 opus/48000/2\r\n"
                )
                if offer_sdp:
                    answer_sdp += "a=setup:active\r\n"
            tracks = params.get("tracks") or [
                {"id": "v0", "kind": "video", "codec": prof.video_codecs[0], "timescale": 90000, "clockDomain": "ptp-local"},
                {"id": "a0", "kind": "audio", "codec": prof.audio_codecs[0], "timescale": 48000, "clockDomain": "ptp-local"},
            ]
            sid = f"mses-{secrets.token_hex(8)}"
            sess = MediaSession(
                session_id=sid,
                device_id=did,
                transport=transport,
                principal_id=p.id,
                lease_id=lease_id,
                on_lease_loss=params.get("onLeaseLoss", "blank"),
                edid_mode=edid,
                tracks=tracks,
                source_uri=params.get("sourceUri"),
                answer_sdp=answer_sdp,
                created_at=iso(now_ns()),
            )
            self.sessions[sid] = sess
            return {"session": sess.wire()}

        async def _control(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            sid = params.get("sessionId")
            sess = self.sessions.get(sid)
            if sess is None:
                raise BhmsError("INVALID_ARGUMENT", f"no media session {sid!r}", field="sessionId")
            if not p.can_invoke(sess.device_id, "media", ()):
                raise BhmsError("UNAUTHORIZED", f"controlling media session on {sess.device_id} requires invoke scope")
            cmd = params.get("command")
            if cmd == "pause":
                sess.state = "paused"
            elif cmd == "play":
                sess.state = "playing"
                sess.blanked = False
            elif cmd == "blank":
                sess.blanked = True
                sess.state = "blanked"
            elif cmd == "mute":
                sess.muted = bool(params.get("muted", True))
            elif cmd == "volume":
                sess.volume_db = float(params["volumeDb"])
            prof = self.profiles.get(sess.device_id)
            if prof is not None and prof.on_control is not None:
                res = prof.on_control(sid, dict(params))
                if hasattr(res, "__await__"):
                    await res
            return {"session": sess.wire()}

        async def _stats(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "reading media stats requires read scope")
            sid = params.get("sessionId")
            sess = self.sessions.get(sid)
            if sess is None:
                raise BhmsError("INVALID_ARGUMENT", f"no media session {sid!r}", field="sessionId")
            return {"session": sess.wire()}

        async def _close(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            sid = params.get("sessionId")
            sess = self.sessions.get(sid)
            if sess is None:
                return {"closed": False}
            if not p.admin and sess.principal_id != p.id:
                raise BhmsError("UNAUTHORIZED", "only creator or admin may close this media session")
            await self.blank_and_close(sid, reason="closed")
            return {"closed": True}

        server.extension(
            MEDIA_EXT_KEY,
            self.capability,
            {
                f"{MEDIA_EXT_ID}/sinks/describe": _capabilities,
                f"{MEDIA_EXT_ID}/sessions/open": _open,
                f"{MEDIA_EXT_ID}/sessions/control": _control,
                f"{MEDIA_EXT_ID}/sessions/stats": _stats,
                f"{MEDIA_EXT_ID}/sessions/close": _close,
            },
        )
        if hasattr(server, "register_stop_hook"):
            server.register_stop_hook(self.stop_device)

    async def blank_and_close(self, session_id: str, *, reason: str = "stop") -> None:
        sess = self.sessions.get(session_id)
        if sess is None:
            return
        sess.blanked = True
        sess.muted = True
        sess.state = "closed"
        prof = self.profiles.get(sess.device_id)
        if prof is not None and prof.on_blank is not None:
            with contextlib.suppress(Exception):
                res = prof.on_blank(session_id, reason)
                if hasattr(res, "__await__"):
                    await res

    def stop_device(self, device_id: str, reason: str = "stop") -> list[str]:
        """Synchronously blank/mute and close all active media sessions on ``device_id`` when ``stop`` fires."""
        closed: list[str] = []
        for sid, sess in list(self.sessions.items()):
            if sess.device_id == device_id and sess.state != "closed":
                sess.blanked = True
                sess.muted = True
                sess.state = "closed"
                prof = self.profiles.get(device_id)
                if prof is not None and prof.on_blank is not None:
                    with contextlib.suppress(Exception):
                        res = prof.on_blank(sid, reason)
                        if hasattr(res, "__await__"):
                            import asyncio

                            with contextlib.suppress(RuntimeError):
                                asyncio.get_running_loop().create_task(res)
                closed.append(sid)
        return closed


__all__ = ["MEDIA_EXT_ID", "MEDIA_EXT_KEY", "MEDIA_TRANSPORTS", "MediaExtension", "MediaSession", "MediaSinkProfile"]
