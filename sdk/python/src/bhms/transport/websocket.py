"""WebSocket binding (spec/bhms/02-transports.md §2.3): one message per text frame, subprotocol ``bhms``.

A message larger than ``max_message_bytes`` makes the ``websockets`` library close the
connection with code 1009 (message too big); unlike the byte-stream bindings the session cannot
survive it, because the protocol offers no way to resynchronise inside a frame.
"""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import ipaddress
import socket
import ssl as ssl_module
import struct
from collections.abc import Callable
from http import HTTPStatus
from typing import Any
from urllib.parse import urlparse

from websockets.asyncio.client import ClientConnection, connect as _ws_connect
from websockets.asyncio.server import serve as _ws_serve
from websockets.exceptions import ConnectionClosed

from bhms.transport.base import (DEFAULT_MAX_MESSAGE_BYTES, FrameTooLarge, Peer, Transport, TransportClosed,
                                 check_message_limit)
from bhms.transport.stream import Listener, OnTransport, is_loopback

SUBPROTOCOL = "bhms"
_WS_BIN_VERSION = 0x01
_WS_BIN_VERSION_V2 = 0x02


def encode_ws_binary_frame(stream_id: str, sequence: int, media_type: str, payload: bytes, *,
                           pts_ns: int | None = None, flags: int = 0) -> bytes:
    """Pack one BHMS ``ws-binary`` frame.

    When ``pts_ns`` is omitted (default), uses the compact v1 layout
    ``[ver=1][sid_len:2][seq:8][mime_len:2][sid][mime][payload]``.
    When ``pts_ns`` is supplied, uses v2 layout
    ``[ver=2][flags:1][sid_len:2][seq:8][pts_ns:8][mime_len:2][sid][mime][payload]``.
    """
    sid_b = stream_id.encode("utf-8")
    mime_b = media_type.encode("utf-8")
    if not 0 < len(sid_b) <= 65535 or not 0 < len(mime_b) <= 65535:
        raise ValueError("invalid ws-binary string lengths")
    if not 0 <= flags <= 255 or not 0 <= sequence < 2**64 or (pts_ns is not None and not 0 <= pts_ns < 2**64):
        raise ValueError("invalid ws-binary flags, sequence or pts_ns")
    if pts_ns is None and flags == 0:
        return struct.pack(">BHQH", _WS_BIN_VERSION, len(sid_b), sequence, len(mime_b)) + sid_b + mime_b + payload
    return struct.pack(">BBHQQH", _WS_BIN_VERSION_V2, flags, len(sid_b), sequence, pts_ns or 0,
                       len(mime_b)) + sid_b + mime_b + payload


def decode_ws_binary_frame(frame: bytes) -> tuple[str, int, str, bytes]:
    """Unpack one BHMS ``ws-binary`` frame (v1 or v2) -> ``(stream_id, sequence, media_type, payload)``."""
    sid, seq, mime, payload, _pts, _flags = decode_ws_binary_frame_ex(frame)
    return sid, seq, mime, payload


def decode_ws_binary_frame_ex(frame: bytes) -> tuple[str, int, str, bytes, int | None, int]:
    """Unpack v1 or v2 ``ws-binary`` frame -> ``(stream_id, sequence, media_type, payload, pts_ns, flags)``."""
    if len(frame) < 13:
        raise ValueError("ws-binary frame too short")
    ver = frame[0]
    if ver == _WS_BIN_VERSION:
        _, sid_len, sequence, mime_len = struct.unpack_from(">BHQH", frame, 0)
        pos = 13
        pts_ns = None
        flags = 0
    elif ver == _WS_BIN_VERSION_V2:
        if len(frame) < 22:
            raise ValueError("ws-binary v2 frame too short")
        _, flags, sid_len, sequence, pts_ns, mime_len = struct.unpack_from(">BBHQQH", frame, 0)
        pos = 22
    else:
        raise ValueError(f"unsupported ws-binary frame version {ver}")
    if not sid_len or not mime_len or pos + sid_len + mime_len > len(frame):
        raise ValueError("ws-binary frame truncated")
    sid = frame[pos:pos + sid_len].decode("utf-8")
    pos += sid_len
    mime = frame[pos:pos + mime_len].decode("utf-8")
    pos += mime_len
    return sid, sequence, mime, frame[pos:], pts_ns, flags


class WebSocketTransport(Transport):
    """A :class:`Transport` over a ``websockets`` connection (client or server side)."""

    def __init__(self, connection: Any, peer: Peer, max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
                 on_binary: Callable[[bytes], Any] | None = None) -> None:
        self.peer = peer
        self.max_message_bytes = check_message_limit(max_message_bytes)
        self._ws = connection
        self._closed = False
        self.on_binary = on_binary

    async def send(self, data: bytes) -> None:
        if self._closed:
            raise TransportClosed("transport is closed")
        try:
            await self._ws.send(data.decode("utf-8"))
        except ConnectionClosed as exc:
            raise TransportClosed(str(exc)) from exc

    async def send_binary(self, data: bytes) -> None:
        if self._closed:
            raise TransportClosed("transport is closed")
        try:
            await self._ws.send(bytes(data))
        except ConnectionClosed as exc:
            raise TransportClosed(str(exc)) from exc

    async def receive(self) -> bytes:
        while True:
            if self._closed:
                raise TransportClosed("transport is closed")
            try:
                frame = await self._ws.recv()
            except ConnectionClosed as exc:
                raise TransportClosed(str(exc)) from exc
            if isinstance(frame, str):
                data = frame.encode("utf-8")
                if len(data) > self.max_message_bytes:
                    raise FrameTooLarge(self.max_message_bytes)
                return data
            if self.on_binary is not None:
                res = self.on_binary(bytes(frame))
                if hasattr(res, "__await__"):
                    await res
                continue
            await self._ws.close(1003, "BHMS uses text frames only (BHMS-TRN-030)")
            raise TransportClosed("binary frame received")

    def abort(self) -> None:
        self._closed = True
        transport = getattr(self._ws, "transport", None)
        if transport is not None:
            with contextlib.suppress(Exception):  # an already-finished pipe/socket transport may have no loop left
                transport.abort()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self._ws.close()
        except Exception:  # noqa: BLE001 - close() never raises; websockets can fail oddly on an aborted socket
            pass


def _bearer(header: str | None) -> str | None:
    if header and header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    return None


def _origin_allowed(origin: str, host: str, allowed_origins: set[str] | None) -> bool:
    """CSWSH Origin check (spec/bhms/10-errors.md): reject unlisted cross-origin browser handshakes."""
    if allowed_origins is not None:
        return "*" in allowed_origins or origin in allowed_origins
    # Default safe policy when an Origin header IS sent (browser): permit only loopback origins for loopback listeners.
    if is_loopback(host):
        parsed = urlparse(origin)
        ohost = parsed.hostname or ""
        return parsed.scheme in ("http", "https") and is_loopback(ohost)
    return False


def _peer_cert_info(connection: Any) -> tuple[str | None, str | None]:
    transport = getattr(connection, "transport", None)
    ssl_obj = transport.get_extra_info("ssl_object") if transport is not None else None
    if ssl_obj is None:
        return None, None
    try:
        der = ssl_obj.getpeercert(binary_form=True)
        info = ssl_obj.getpeercert(binary_form=False) or {}
    except Exception:
        return None, None
    if not der:
        return None, None
    fp = "sha256:" + hashlib.sha256(der).hexdigest()
    subj_parts = [f"{k}={v}" for rdn in info.get("subject", ()) for k, v in rdn]
    return fp, ",".join(subj_parts) or None


async def serve_websocket(host: str, port: int, on_transport: OnTransport, *,
                          authenticate: Callable[[str | None], bool] | None = None,
                          ssl: ssl_module.SSLContext | None = None,
                          max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
                          allowed_origins: set[str] | list[str] | tuple[str, ...] | None = None) -> Listener:
    """Listen for WebSocket clients speaking subprotocol ``bhms``.

    ``authenticate(token)`` receives the ``Authorization: Bearer`` token (or None) and returns
    whether to accept; a refusal answers HTTP 401 (BHMS-TRN-031). A listener reachable from beyond
    loopback must supply it. Browser ``Origin`` headers are verified against ``allowed_origins``
    (defaulting to loopback-only on loopback listeners) and refused with HTTP 403 (CSWSH protection).
    """
    check_message_limit(max_message_bytes)
    if not is_loopback(host) and authenticate is None:
        raise ValueError(f"refusing to listen on {host!r} without authenticate=: a WebSocket server reachable "
                         "beyond loopback must require a bearer token (BHMS-TRN-031)")
    origin_set = set(allowed_origins) if allowed_origins is not None else None

    def process_request(connection: Any, request: Any) -> Any:
        origin = request.headers.get("Origin")
        if origin is not None and not _origin_allowed(origin, host, origin_set):
            return connection.respond(HTTPStatus.FORBIDDEN, f"origin {origin!r} is not allowed (CSWSH guard)\n")
        offered = [p.strip() for v in request.headers.get_all("Sec-WebSocket-Protocol") for p in v.split(",")]
        if SUBPROTOCOL not in offered:
            return connection.respond(HTTPStatus.BAD_REQUEST, f"subprotocol {SUBPROTOCOL!r} is required\n")
        token = _bearer(request.headers.get("Authorization"))
        cert_fp, cert_subj = _peer_cert_info(connection)
        if authenticate is not None and cert_fp is None and not authenticate(token):
            response = connection.respond(HTTPStatus.UNAUTHORIZED, "missing or invalid bearer token\n")
            response.headers["WWW-Authenticate"] = "Bearer"
            return response
        connection.bhms_token = token
        connection.bhms_cert_fp = cert_fp
        connection.bhms_cert_subj = cert_subj
        return None

    async def handler(connection: Any) -> None:
        remote = connection.remote_address
        address = f"{remote[0]}:{remote[1]}" if isinstance(remote, tuple) and len(remote) >= 2 else None
        cert_fp = getattr(connection, "bhms_cert_fp", None)
        cert_subj = getattr(connection, "bhms_cert_subj", None)
        if cert_fp is None:
            cert_fp, cert_subj = _peer_cert_info(connection)
        transport = WebSocketTransport(
            connection,
            Peer("ws", address=address, token=getattr(connection, "bhms_token", None),
                 cert_fingerprint=cert_fp, cert_subject=cert_subj),
            max_message_bytes)
        try:
            await on_transport(transport)
        finally:
            await transport.close()

    server = await _ws_serve(handler, host, port, subprotocols=[SUBPROTOCOL], process_request=process_request,
                             max_size=max_message_bytes, compression=None, ssl=ssl)
    sockname = server.sockets[0].getsockname()
    return Listener(server, (sockname[0], sockname[1]))


async def connect_websocket(url: str, *, token: str | None = None, ssl: ssl_module.SSLContext | None = None,
                            spki_fingerprint: str | None = None,
                            direct: bool = False,
                            max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES) -> WebSocketTransport:
    """Connect to ``ws://`` / ``wss://`` offering subprotocol ``bhms`` and an optional bearer token."""
    check_message_limit(max_message_bytes)
    options: dict[str, Any] = {}
    if direct:
        # Link-local discoveries must stay on the operator's link, even with an environment proxy.
        if "proxy" in inspect.signature(_ws_connect).parameters:
            options["proxy"] = None
        host = urlparse(url).hostname or ""
        address, separator, interface = host.partition("%25")
        if separator:
            if not ipaddress.IPv6Address(address).is_link_local or not interface:
                raise ValueError("expected a link-local IPv6 address and an interface name")
            options["host"] = f"{address}%{socket.if_nametoindex(interface)}"
            options["server_hostname"] = address
    if spki_fingerprint is not None:
        if urlparse(url).scheme != "wss":
            raise ValueError("WebSocket key pinning requires wss://")
        from bhms.runtime.auth_enterprise import cert_spki_fingerprint

        class PinnedConnection(ClientConnection):
            async def handshake(self, *args: Any, **kwargs: Any) -> None:
                # Check the same TLS session that will carry Authorization, before the HTTP upgrade.
                # A separate preflight socket would leave a gap on redirection or reconnect.
                session = self.transport.get_extra_info("ssl_object")
                cert = session.getpeercert(binary_form=True) if session else None
                if not cert or cert_spki_fingerprint(cert) != spki_fingerprint:
                    raise ssl_module.SSLCertVerificationError("BHMS server public key does not match its pin")
                await super().handshake(*args, **kwargs)

        options["create_connection"] = PinnedConnection
    headers = {"Authorization": f"Bearer {token}"} if token else None
    connection = await _ws_connect(url, subprotocols=[SUBPROTOCOL], additional_headers=headers,
                                   max_size=max_message_bytes, compression=None, ssl=ssl, **options)
    if connection.subprotocol != SUBPROTOCOL:
        await connection.close()
        raise TransportClosed(f"server did not negotiate subprotocol {SUBPROTOCOL!r} (BHMS-TRN-030)")
    remote = connection.remote_address
    address = f"{remote[0]}:{remote[1]}" if isinstance(remote, tuple) and len(remote) >= 2 else url
    return WebSocketTransport(connection, Peer("ws", address=address), max_message_bytes)
