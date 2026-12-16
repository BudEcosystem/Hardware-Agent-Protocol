"""HTTP binary octet sideband endpoints for BHMS v0.3/v0.4 blobs and bidirectional streams (``http-octet``)."""

from __future__ import annotations

import json
import ssl as ssl_module
from collections.abc import Awaitable, Callable
from typing import Any

from bhms.protocol.errors import BhmsError
from bhms.runtime.streams import BlobStore, StreamManager
from bhms.transport.stream import Listener, is_loopback

try:
    import aiohttp
    from aiohttp import web
except ImportError as exc:  # pragma: no cover
    raise ImportError("http_octet requires aiohttp: pip install 'bhms[http]'") from exc


def _bearer(header: str | None) -> str | None:
    if header and header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    return None


class _OctetListener(Listener):
    def __init__(self, runner: web.AppRunner, address: tuple[str, int]) -> None:
        super().__init__(None, address)
        self._runner = runner

    async def close(self) -> None:
        await self._runner.cleanup()


async def serve_http_octet(
    host: str,
    port: int,
    blobs: BlobStore,
    streams: StreamManager,
    *,
    authenticate: Callable[[str | None], bool] | None = None,
    authenticate_principal: Callable[[str | None], Any | None] | None = None,
    read_blob: Callable[[str, int | None, int | None], Awaitable[tuple[dict[str, Any], bytes]]] | None = None,
    read_blob_for: Callable[[str, int | None, int | None, Any], Awaitable[tuple[dict[str, Any], bytes]]] | None = None,
    write_blob: Callable[[bytes, str, int | None, Any | None, str | None], Awaitable[dict[str, Any]]] | None = None,
    delete_blob: Callable[[str, Any | None], Awaitable[bool]] | None = None,
    pull_stream: Callable[[str, int], Awaitable[list[tuple[dict[str, Any], bytes]]]] | None = None,
    pull_stream_for: Callable[[str, int, Any], Awaitable[list[tuple[dict[str, Any], bytes]]]] | None = None,
    push_stream: Callable[[str, bytes, str | None, int | None, Any | None], Awaitable[dict[str, Any]]] | None = None,
    ssl: ssl_module.SSLContext | None = None,
) -> Listener:
    """Serve ``/blobs`` and ``/streams/{id}`` binary sideband endpoints over HTTP/HTTPS.

    Supports both direct ``DeviceServer`` usage and ``Gateway`` upstream proxying via
    ``read_blob``, ``write_blob``, ``delete_blob``, ``pull_stream``, and ``push_stream`` hooks,
    plus full ``Principal`` scope enforcement when ``authenticate_principal`` is provided.
    """
    if not is_loopback(host) and authenticate is None and authenticate_principal is None:
        raise ValueError("non-loopback http-octet server requires authenticate= or authenticate_principal=")

    def _auth(request: web.Request) -> tuple[Any | None, web.Response | None]:
        tok = _bearer(request.headers.get("Authorization"))
        if authenticate_principal is not None:
            principal = authenticate_principal(tok)
            if principal is None:
                return None, web.Response(status=401, text="unauthorized", headers={"WWW-Authenticate": "Bearer"})
            return principal, None
        if authenticate is not None:
            if not authenticate(tok):
                return None, web.Response(status=401, text="unauthorized", headers={"WWW-Authenticate": "Bearer"})
        return None, None

    async def put_blob(request: web.Request) -> web.Response:
        principal, err = _auth(request)
        if err is not None:
            return err
        if principal is not None and not getattr(principal, "can_blob_write", True):
            return web.json_response(
                {"error": {"bhmsCode": "UNAUTHORIZED", "message": "blobs/write requires blobs:write, invoke, or admin scope"}},
                status=403,
            )
        data = await request.read()
        mime = request.headers.get("Content-Type", "application/octet-stream").split(";")[0].strip()
        ttl_hdr = request.headers.get("BHMS-TTL-Ms")
        ttl = int(ttl_hdr) if ttl_hdr and ttl_hdr.isdigit() else None
        target_device = request.query.get("target") or request.headers.get("BHMS-Target-Device")
        creator = getattr(principal, "id", None) if principal is not None else None
        try:
            if write_blob is not None:
                desc = await write_blob(data, mime, ttl, principal, target_device)
            else:
                desc = blobs.write(data, mime, ttl_ms=ttl, creator=creator)
        except BhmsError as exc:
            status = 403 if exc.bhms_code == "UNAUTHORIZED" else 400
            return web.json_response({"error": exc.to_operation_error()}, status=status)
        return web.json_response({"blob": desc}, status=201)

    async def get_blob(request: web.Request) -> web.Response:
        principal, err = _auth(request)
        if err is not None:
            return err
        if principal is not None and not getattr(principal, "can_read", True):
            return web.json_response(
                {"error": {"bhmsCode": "UNAUTHORIZED", "message": "blobs/read requires read scope"}},
                status=403,
            )
        blob_id = request.match_info["blob_id"]
        offset = int(request.query["offset"]) if "offset" in request.query else None
        length = int(request.query["length"]) if "length" in request.query else None
        try:
            if read_blob_for is not None:
                desc, raw = await read_blob_for(blob_id, offset, length, principal)
            elif read_blob is not None:
                desc, raw = await read_blob(blob_id, offset, length)
            else:
                desc, raw = blobs.read(blob_id, offset=offset, length=length)
        except BhmsError as exc:
            return web.json_response({"error": exc.to_operation_error()}, status=404)
        return web.Response(
            body=raw,
            content_type=desc["mediaType"],
            headers={
                "BHMS-Blob-Id": desc["blobId"],
                "BHMS-Blob-Digest": desc["digest"],
                "Content-Length": str(len(raw)),
            },
        )

    async def remove_blob(request: web.Request) -> web.Response:
        principal, err = _auth(request)
        if err is not None:
            return err
        blob_id = request.match_info["blob_id"]
        try:
            if delete_blob is not None:
                deleted = await delete_blob(blob_id, principal)
            else:
                pid = getattr(principal, "id", None) if principal is not None else None
                is_adm = getattr(principal, "admin", True) if principal is not None else True
                deleted = blobs.delete(blob_id, principal_id=pid, is_admin=is_adm)
        except BhmsError as exc:
            status = 403 if exc.bhms_code == "UNAUTHORIZED" else 400
            return web.json_response({"error": exc.to_operation_error()}, status=status)
        return web.json_response({"deleted": deleted})

    async def get_stream_frame(request: web.Request) -> web.Response:
        principal, err = _auth(request)
        if err is not None:
            return err
        if principal is not None and not getattr(principal, "can_read", True):
            return web.json_response(
                {"error": {"bhmsCode": "UNAUTHORIZED", "message": "streams/pull requires read scope"}},
                status=403,
            )
        stream_id = request.match_info["stream_id"]
        timeout_ms = int(request.query.get("timeoutMs", "1000"))
        try:
            if pull_stream_for is not None:
                items = await pull_stream_for(stream_id, timeout_ms, principal)
            elif pull_stream is not None:
                items = await pull_stream(stream_id, timeout_ms)
            else:
                if principal is not None:
                    streams.require_owner(stream_id, principal.id)
                items = await streams.pull_raw(stream_id, max_frames=1, timeout_ms=timeout_ms)
        except BhmsError as exc:
            return web.json_response({"error": exc.to_operation_error()}, status=403 if exc.bhms_code == "UNAUTHORIZED" else 404)
        if not items:
            return web.Response(status=204)
        header, raw = items[0]
        return web.Response(
            body=raw,
            content_type=header["mediaType"],
            headers={"BHMS-Frame": json.dumps({k: v for k, v in header.items() if k != "dataBase64"},
                                             separators=(",", ":"))},
        )

    async def post_stream_frame(request: web.Request) -> web.Response:
        """Client -> Device sink frame ingest (``POST /streams/{stream_id}`` or ``/streams/{stream_id}/frames``)."""
        principal, err = _auth(request)
        if err is not None:
            return err
        stream_id = request.match_info["stream_id"]
        # A gateway callback resolves the remote endpoint and checks the live grant and lease.
        # For local streams check the actual destination before accepting the frame.
        if principal is not None and push_stream is not None:
            if not (principal.has("streams:write") or any(s.startswith("invoke:") for s in principal.scopes)):
                return web.json_response(
                    {"error": {"bhmsCode": "UNAUTHORIZED", "message": "missing stream write permission"}},
                    status=403,
                )
        if principal is not None and push_stream is None:
            st = streams.get_stream(stream_id)
            if (st is None or not principal.can_read or not principal.can_write_stream(st.device_id, st.source)
                    or (st.principal_id is not None and st.principal_id != principal.id)):
                return web.json_response(
                    {"error": {"bhmsCode": "UNAUTHORIZED", "message": "missing authority for this stream sink"}},
                    status=403,
                )
        data = await request.read()
        mime = request.headers.get("Content-Type", "application/octet-stream").split(";")[0].strip()
        pts_hdr = request.headers.get("BHMS-Pts-Ns")
        pts_ns = int(pts_hdr) if pts_hdr and pts_hdr.lstrip("-").isdigit() else None
        try:
            if push_stream is not None:
                res = await push_stream(stream_id, data, mime, pts_ns, principal)
            else:
                res = await streams.push_sink(stream_id, data, media_type=mime, pts_ns=pts_ns)
        except BhmsError as exc:
            status = 403 if exc.bhms_code == "UNAUTHORIZED" else 400
            return web.json_response({"error": exc.to_operation_error()}, status=status)
        return web.json_response(res, status=202)

    app = web.Application(client_max_size=max(blobs.max_blob_bytes + 4096, 16 * 1024 * 1024))
    app.router.add_put("/blobs", put_blob)
    app.router.add_get("/blobs/{blob_id}", get_blob)
    app.router.add_delete("/blobs/{blob_id}", remove_blob)
    app.router.add_get("/streams/{stream_id}", get_stream_frame)
    app.router.add_get("/streams/{stream_id}/frames/{seq}", get_stream_frame)
    app.router.add_post("/streams/{stream_id}", post_stream_frame)
    app.router.add_post("/streams/{stream_id}/frames", post_stream_frame)
    app.router.add_post("/streams/{stream_id}/frames/{seq}", post_stream_frame)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port, ssl_context=ssl)
    await site.start()
    socks = getattr(site, "_server").sockets  # type: ignore[union-attr]
    addr = socks[0].getsockname()
    return _OctetListener(runner, (addr[0], addr[1]))


async def http_octet_put_blob(base_url: str, data: bytes, media_type: str, *, token: str | None = None,
                              ttl_ms: int | None = None, target: str | None = None,
                              ssl: ssl_module.SSLContext | None = None) -> dict[str, Any]:
    headers = {"Content-Type": media_type}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if ttl_ms is not None:
        headers["BHMS-TTL-Ms"] = str(ttl_ms)
    params = {"target": target} if target else None
    async with aiohttp.ClientSession() as session:
        async with session.put(f"{base_url.rstrip('/')}/blobs", data=data, headers=headers, params=params, ssl=ssl) as resp:
            body = await resp.json()
            if resp.status >= 400:
                raise BhmsError(body["error"]["bhmsCode"], body["error"]["message"])
            return body["blob"]


async def http_octet_get_blob(base_url: str, blob_id: str, *, token: str | None = None,
                              offset: int | None = None, length: int | None = None,
                              ssl: ssl_module.SSLContext | None = None) -> tuple[str, bytes]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    params: dict[str, str] = {}
    if offset is not None:
        params["offset"] = str(offset)
    if length is not None:
        params["length"] = str(length)
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{base_url.rstrip('/')}/blobs/{blob_id}", headers=headers, params=params, ssl=ssl) as resp:
            if resp.status >= 400:
                body = await resp.json()
                raise BhmsError(body["error"]["bhmsCode"], body["error"]["message"])
            raw = await resp.read()
            media_type = resp.headers.get("Content-Type", "application/octet-stream").split(";")[0].strip()
            return media_type, raw


async def http_octet_delete_blob(base_url: str, blob_id: str, *, token: str | None = None,
                                 ssl: ssl_module.SSLContext | None = None) -> bool:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with aiohttp.ClientSession() as session:
        async with session.delete(f"{base_url.rstrip('/')}/blobs/{blob_id}", headers=headers, ssl=ssl) as resp:
            body = await resp.json()
            if resp.status >= 400:
                raise BhmsError(body["error"]["bhmsCode"], body["error"]["message"])
            return bool(body.get("deleted", False))


async def http_octet_pull_frame(base_url: str, stream_id: str, *, token: str | None = None,
                                timeout_ms: int = 1000,
                                ssl: ssl_module.SSLContext | None = None) -> tuple[dict[str, Any], bytes] | None:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{base_url.rstrip('/')}/streams/{stream_id}", headers=headers,
                               params={"timeoutMs": str(timeout_ms)}, ssl=ssl) as resp:
            if resp.status == 204:
                return None
            if resp.status >= 400:
                body = await resp.json()
                raise BhmsError(body["error"]["bhmsCode"], body["error"]["message"])
            raw = await resp.read()
            hdr = json.loads(resp.headers["BHMS-Frame"])
            return hdr, raw


async def http_octet_push_frame(base_url: str, stream_id: str, data: bytes, media_type: str = "application/octet-stream", *,
                                token: str | None = None, pts_ns: int | None = None,
                                ssl: ssl_module.SSLContext | None = None) -> dict[str, Any]:
    headers = {"Content-Type": media_type}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if pts_ns is not None:
        headers["BHMS-Pts-Ns"] = str(int(pts_ns))
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{base_url.rstrip('/')}/streams/{stream_id}", data=data, headers=headers, ssl=ssl) as resp:
            body = await resp.json()
            if resp.status >= 400:
                raise BhmsError(body["error"]["bhmsCode"], body["error"]["message"])
            return body


__all__ = [
    "http_octet_delete_blob",
    "http_octet_get_blob",
    "http_octet_pull_frame",
    "http_octet_push_frame",
    "http_octet_put_blob",
    "serve_http_octet",
]
