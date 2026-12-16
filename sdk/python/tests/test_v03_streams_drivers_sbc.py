"""BHMS v0.3 Phase 2 test suite: binary blobs/streams (zero-copy unix-shm, ws-binary, http-octet), MCP images,
bhms.drivers, and Raspberry Pi SBC hardening (group-commit async sync, StopWatchdogThread, monotonic budgets).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from bhms import DeviceServer, Policy, Schema, token_digest
from bhms.bridges.core import AgentBridge
from bhms.bridges.mcp import call_tool_result
from bhms.client.client import Client
from bhms.drivers import (
    CANOpenDriver,
    CameraDriver,
    Driver,
    DriverState,
    I2CDriver,
    LoopbackByteChannel,
    ManagedDevice,
    ModbusDriver,
    SCPIDriver,
    SPIDriver,
    SerialDriver,
    modbus_crc16,
)
from bhms.protocol.errors import BhmsError
from bhms.runtime.budgets import Budget, BudgetLedger
from bhms.runtime.operations import Journal
from bhms.runtime.stop_thread import StopWatchdogThread
from bhms.runtime.store import Store
from bhms.runtime.streams import BlobStore, ShmRing, StreamManager, recv_shm_fd, send_shm_fd
from bhms.testing.memory import memory_pair
from bhms.transport.http_octet import http_octet_get_blob, http_octet_pull_frame, http_octet_put_blob, serve_http_octet
from bhms.transport.websocket import decode_ws_binary_frame, encode_ws_binary_frame, serve_websocket
from helpers.gateway_rig import TOKENS as GW_TOKENS, rig


def _policy() -> Policy:
    return Policy({"admin": {"uids": [os.getuid()], "tokens": [token_digest("adm")], "scopes": ["admin"]}})


async def _connect(srv: DeviceServer) -> Client:
    a, b = memory_pair()
    task = asyncio.create_task(srv.rpc.handle_connection(b))
    c = await Client.from_transport(a)
    c._srv_task = task  # type: ignore[attr-defined]
    return c


async def _disconnect(c: Client) -> None:
    await c.close()
    t = getattr(c, "_srv_task", None)
    if t is not None:
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)


# ------------------------------------------------------------------ 1. Blobs, Streams, shm, ws-binary, http-octet


async def test_blobs_and_streams_all_deliveries_and_drop_policies(tmp_path: Path) -> None:
    srv = DeviceServer("cam-srv", state_dir=tmp_path, policy=_policy())
    cam = srv.device("cam-1", resources=["cam-1"])
    cam.report_alive()

    @cam.stream(media_type="image/png")
    def video():
        return None

    await srv.start()
    try:
        c = await _connect(srv)
        try:
            assert c.server is not None
            assert c.server.capabilities.blobs is not None
            assert c.server.capabilities.streams is not None
            assert "unix-shm" not in c.server.capabilities.streams.transports
            with pytest.raises(BhmsError) as unsupported:
                await c.streams_open("cam-1", "video", delivery="unix-shm")
            assert unsupported.value.bhms_code == "UNSUPPORTED"

            # blobs write / sliced read / digest / delete
            raw = b"\x89PNG\r\n\x1a\n" + os.urandom(32)
            wr = await c.blobs_write(base64.b64encode(raw).decode("ascii"), "image/png", ttl_ms=30_000)
            bid = wr.blob.blob_id
            assert wr.blob.digest == "sha256:" + hashlib.sha256(raw).hexdigest()
            rd = await c.blobs_read(bid, offset=4, length=8)
            assert base64.b64decode(rd.data_base64) == raw[4:12]
            assert (await c.blobs_delete(bid)).deleted is True
            with pytest.raises(BhmsError):
                await c.blobs_read(bid)

            # inline-base64 + drop-oldest
            s_old = (await c.streams_open("cam-1", "video", delivery="inline-base64",
                                           max_buffered=2, drop_policy="drop-oldest")).stream
            for i in range(4):
                await cam.push_frame("video", f"frame-{i}".encode(), width=64, height=48)
            pulled = await c.streams_pull(s_old.stream_id, max_frames=10, timeout_ms=100)
            assert [base64.b64decode(f.data_base64) for f in pulled.frames] == [b"frame-2", b"frame-3"]
            assert pulled.dropped == 2
            assert (await c.streams_pull(s_old.stream_id, timeout_ms=1)).dropped == 2
            st = (await c.streams_stats(s_old.stream_id)).stats
            assert (st.produced, st.delivered, st.dropped, st.buffered, st.closed) == (4, 2, 2, 0, False)
            assert (await c.streams_close(s_old.stream_id)).closed is True

            # blob-ref + drop-newest
            s_new = (await c.streams_open("cam-1", "video", delivery="blob-ref",
                                           max_buffered=1, drop_policy="drop-newest")).stream
            await cam.push_frame("video", b"keep-me")
            await cam.push_frame("video", b"drop-me")
            p2 = await c.streams_pull(s_new.stream_id, max_frames=10, timeout_ms=100)
            assert len(p2.frames) == 1 and p2.dropped == 1
            bref = await c.blobs_read(p2.frames[0].blob_id)
            assert base64.b64decode(bref.data_base64) == b"keep-me"
            await c.streams_close(s_new.stream_id)

            # block-producer backpressure
            s_blk = (await c.streams_open("cam-1", "video", delivery="inline-base64",
                                           max_buffered=1, drop_policy="block-producer")).stream
            await cam.push_frame("video", b"first")
            second_done = asyncio.Event()

            async def _push_blocked() -> None:
                await cam.push_frame("video", b"second")
                second_done.set()

            ptask = asyncio.create_task(_push_blocked())
            await asyncio.sleep(0.03)
            assert not second_done.is_set()
            got1 = await c.streams_pull(s_blk.stream_id, max_frames=1, timeout_ms=100)
            assert base64.b64decode(got1.frames[0].data_base64) == b"first"
            await asyncio.wait_for(second_done.wait(), 1.0)
            await ptask
            got2 = await c.streams_pull(s_blk.stream_id, max_frames=1, timeout_ms=100)
            assert base64.b64decode(got2.frames[0].data_base64) == b"second"
            await c.streams_close(s_blk.stream_id)
        finally:
            await _disconnect(c)
    finally:
        await srv.close()


async def test_unix_shm_scm_rights_ws_binary_and_http_octet(tmp_path: Path) -> None:
    blobs = BlobStore()
    streams = StreamManager(blobs)
    try:
        # 1) Zero-copy memfd + SCM_RIGHTS FD transfer over Unix socketpair
        desc = streams.open("cam-1", "raw", delivery="unix-shm", max_buffered=4)
        sid = desc["streamId"]
        ring = streams.get_shm(sid)
        assert isinstance(ring, ShmRing)
        payload = b"\x00\x01\x02\x03" * 256
        await streams.push("cam-1", "raw", payload, media_type="application/octet-stream")
        pulled = await streams.pull(sid, max_frames=1)
        frame = pulled["frames"][0]
        assert frame["delivery"] == "unix-shm"
        s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            send_shm_fd(s1, ring.fd, {"size": ring.size, "offset": frame["shmOffset"], "len": frame["byteLength"]})
            rx_fd, meta = recv_shm_fd(s2)
            try:
                import mmap

                with mmap.mmap(rx_fd, meta["size"], mmap.MAP_SHARED, mmap.PROT_READ) as mv:
                    assert bytes(mv[meta["offset"]:meta["offset"] + meta["len"]]) == payload
            finally:
                os.close(rx_fd)
        finally:
            s1.close()
            s2.close()

        # 2) ws-binary framing + binary WS transport path
        pkt = encode_ws_binary_frame(sid, 7, "image/jpeg", b"JPEGDATA")
        assert decode_ws_binary_frame(pkt) == (sid, 7, "image/jpeg", b"JPEGDATA")
        rx_bin: list[bytes] = []
        done = asyncio.Event()

        async def _on_ws(transport: Any) -> None:
            transport.on_binary = lambda b: (rx_bin.append(b), done.set())
            with pytest.raises(Exception):
                await transport.receive()

        ws_listener = await serve_websocket("127.0.0.1", 0, _on_ws)
        try:
            from bhms.transport.websocket import connect_websocket

            cli_ws = await connect_websocket(f"ws://127.0.0.1:{ws_listener.address[1]}")
            try:
                await cli_ws.send_binary(pkt)
                await asyncio.wait_for(done.wait(), 2.0)
                assert rx_bin == [pkt]
                assert decode_ws_binary_frame(rx_bin[0]) == (sid, 7, "image/jpeg", b"JPEGDATA")
            finally:
                await cli_ws.close()
        finally:
            await ws_listener.close()

        # 3) http-octet sideband PUT/GET blobs and GET /streams/{id}
        s_http = streams.open("cam-1", "http_src", delivery="http-octet", max_buffered=4)
        await streams.push("cam-1", "http_src", b"HTTPFRAME", media_type="image/webp", width=16, height=16)
        http_listener = await serve_http_octet("127.0.0.1", 0, blobs, streams,
                                               authenticate=lambda tok: tok == "tok-oct")
        base_url = f"http://127.0.0.1:{http_listener.address[1]}"
        try:
            bdesc = await http_octet_put_blob(base_url, b"OCTETBLOB", "application/octet-stream", token="tok-oct")
            mt, got = await http_octet_get_blob(base_url, bdesc["blobId"], token="tok-oct")
            assert mt == "application/octet-stream" and got == b"OCTETBLOB"
            fhdr, fbytes = await http_octet_pull_frame(base_url, s_http["streamId"], token="tok-oct")  # type: ignore[misc]
            assert fbytes == b"HTTPFRAME" and fhdr["width"] == 16
        finally:
            await http_listener.close()
    finally:
        await streams.close_all()


# ------------------------------------------------------------------ 2. Gateway streams + MCP ImageContent projection


async def test_gateway_streams_and_mcp_image_projection(tmp_path: Path) -> None:
    tiny_png = base64.b64encode(b"\x89PNG-FAKE-DATA").decode("ascii")
    big_bytes = b"\x00" * 4096

    srv = DeviceServer("img-srv", state_dir=tmp_path / "srv", policy=_policy())
    cam = srv.device("cam-1", resources=["cam-1"])
    cam.report_alive()

    @cam.action(effect="none", idempotency="idempotent")
    async def snap(ctx) -> Schema({"type": "object", "additionalProperties": True}):
        return {"mediaType": "image/png", "dataBase64": tiny_png}

    @cam.action(effect="none", idempotency="idempotent")
    async def snap_blob(ctx) -> Schema({"type": "object", "additionalProperties": True}):
        bdesc = srv.blobs.write(b"BLOB-PNG-BYTES", "image/png")
        return {"mediaType": "image/png", "blobId": bdesc["blobId"], "byteLength": bdesc["byteLength"]}

    @cam.action(effect="none", idempotency="idempotent")
    async def snap_too_big(ctx) -> Schema({"type": "object", "additionalProperties": True}):
        bdesc = srv.blobs.write(big_bytes, "image/png")
        return {"mediaType": "image/png", "blobId": bdesc["blobId"], "byteLength": bdesc["byteLength"]}

    await srv.start()
    try:
        c = await _connect(srv)
        bridge = AgentBridge(c, image_projection_max_bytes=1024)
        try:
            r1 = await bridge.call("bhms_invoke", {"device_id": "cam-1", "action": "snap", "arguments": {}})
            assert r1.images == ((tiny_png, "image/png"),)
            mcp_res1 = call_tool_result(r1)
            assert len(mcp_res1.content) == 2
            assert mcp_res1.content[1].type == "image" and mcp_res1.content[1].data == tiny_png

            r2 = await bridge.call("bhms_invoke", {"device_id": "cam-1", "action": "snap_blob", "arguments": {}})
            assert r2.images == ((base64.b64encode(b"BLOB-PNG-BYTES").decode("ascii"), "image/png"),)

            r3 = await bridge.call("bhms_invoke", {"device_id": "cam-1", "action": "snap_too_big", "arguments": {}})
            assert r3.images == ()
        finally:
            await bridge.aclose()
            await _disconnect(c)
    finally:
        await srv.close()

    # Gateway blobs & streams route cleanly
    async with rig(tmp_path / "gw", ("a",)) as r:
        client = await r.client(token=GW_TOKENS["admin"])
        b = await client.blobs_write(tiny_png, "image/png")
        rd = await client.blobs_read(b.blob.blob_id)
        assert rd.data_base64 == tiny_png
        sd = (await client.streams_open("a/axis-1", "telemetry", delivery="inline-base64")).stream
        assert sd.device_id == "a/axis-1"
        await r.gateway.streams.push("a/axis-1", "telemetry", b"pos=1.0", media_type="text/plain")
        frames = await client.streams_pull(sd.stream_id, max_frames=2, timeout_ms=50)
        assert frames.frames == [] or frames.frames[0].device_id == "a/axis-1"
        await client.streams_close(sd.stream_id)


# ------------------------------------------------------------------ 3. bhms.drivers


async def test_drivers_lifecycle_bus_camera_and_instruments(tmp_path: Path) -> None:
    # 1) ManagedDevice fail -> ready -> health fail -> automatic reconnect
    class FlakyDriver(Driver):
        name = "flaky"

        def __init__(self) -> None:
            self.attempts = 0
            self.healthy = True

        async def connect(self) -> None:
            self.attempts += 1
            if self.attempts == 1:
                raise OSError("usb not ready")

        async def health_check(self) -> bool:
            return self.healthy

    srv = DeviceServer("drv-srv", state_dir=tmp_path, policy=_policy())
    dev = srv.device("cam-dev", resources=["cam-dev"])

    @dev.stream(media_type="image/png")
    def live():
        return None

    await srv.start()
    try:
        flaky = FlakyDriver()
        mgr = ManagedDevice(dev, flaky, health_interval_s=0.05, backoff_initial_s=0.02, backoff_max_s=0.1)
        await mgr.start(wait_ready_s=2.0)
        assert mgr.state == DriverState.READY
        assert flaky.attempts >= 2
        assert dev.status == "online"
        flaky.healthy = False
        for _ in range(40):
            if mgr.reconnects >= 1 and dev.status == "offline":
                break
            await asyncio.sleep(0.02)
        flaky.healthy = True
        for _ in range(40):
            if mgr.reconnects >= 1 and mgr.state == DriverState.READY and dev.status == "online":
                break
            await asyncio.sleep(0.02)
        assert mgr.state == DriverState.READY and dev.status == "online"
        await mgr.close()

        # 2) SerialDriver & SCPIDriver
        serial = SerialDriver("ttyUSB0", channel=LoopbackByteChannel(lambda raw: b"OK:" + raw))
        await serial.connect()
        assert await serial.query_text("MOVE 10") == "OK:MOVE 10"
        await serial.disconnect()

        scpi = SCPIDriver("TCPIP::10.0.0.5::INSTR", channel=LoopbackByteChannel(
            lambda raw: b"ACME,ModelX,001,1.0\n" if b"*IDN?" in raw else b"1\n"))
        await scpi.connect()
        assert "ACME,ModelX" in await scpi.idn()
        await scpi.reset()
        await scpi.disconnect()

        # 3) Shared bus_lock across I2CDriver, SPIDriver, and ModbusDriver (RTU CRC-16)
        bus_lock = asyncio.Lock()
        active = 0
        max_active = 0

        async def slow_i2c(op: str, addr: int, reg: int, data: bytes) -> bytes:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.02)
            active -= 1
            return b"\xab"

        def fake_modbus(req: bytes) -> bytes:
            unit, func, body = ModbusDriver.verify_pdu(req)
            if func == 0x03:
                return ModbusDriver.build_pdu(unit, 0x03, b"\x02\x01\x02")
            return ModbusDriver.build_pdu(unit, func, body)

        i2c = I2CDriver("i2c-1", 0x48, backend=slow_i2c, bus_lock=bus_lock)
        spi = SPIDriver("spi-0", 0, bus_lock=bus_lock)
        mb = ModbusDriver("rs485", unit_id=3, exchange_fn=fake_modbus, bus_lock=bus_lock)
        r_i2c, _, r_mb = await asyncio.gather(
            i2c.read_register(0x01, 1),
            spi.transfer(b"\x9f\x00"),
            mb.read_holding_registers(0, 1),
        )
        assert max_active == 1
        assert r_i2c == b"\xab"
        assert r_mb == [0x0102]
        assert modbus_crc16(b"\x01\x03\x00\x00\x00\x01") == 0x0A84

        # 4) CANopen SDO helper
        can = CANOpenDriver("can0", 5, exchange_fn=lambda cid, p: (0x585, b"\x43\x00\x10\x00\x2a\x00\x00\x00"))
        assert await can.sdo_read_u32(0x1000) == 42

        # 5) CameraDriver streaming into StreamManager
        sdesc = srv.streams.open("cam-dev", "live", delivery="inline-base64", max_buffered=4)
        cam = CameraDriver("mono", lambda: b"CAMBYTES", media_type="image/png", fps=50.0)
        await cam.connect()
        cam.start_streaming(dev, "live")
        pulled = await srv.streams.pull(sdesc["streamId"], max_frames=2, timeout_ms=500)
        assert len(pulled["frames"]) >= 1
        assert base64.b64decode(pulled["frames"][0]["dataBase64"]) == b"CAMBYTES"
        await cam.disconnect()
    finally:
        await srv.close()


# ------------------------------------------------------------------ 4. SBC Hardening


async def test_sbc_group_commit_out_of_band_stop_and_monotonic_budgets(tmp_path: Path) -> None:
    # 1) Store async_sync + coalesce_ms batches concurrent deferred barriers
    store = Store(tmp_path / "sbc.sqlite3", durability="dispatch", async_sync=True, coalesce_ms=15.0)
    try:
        tickets = []
        for i in range(5):
            with store.transaction(barrier=True, defer_sync=True):
                store.meta_set(f"k-{i}", "v")
            tickets.append(store.commit_seq)
        await asyncio.gather(*(store.wait_synced(t, inline=True) for t in tickets))
        assert store.synced_seq >= tickets[-1]
        assert store.sync_calls < 5
    finally:
        store.close()

    # 2) StopWatchdogThread fires even while the asyncio loop thread is frozen
    fired_at: list[float] = []
    reasons: list[str] = []
    wd = StopWatchdogThread(lambda r: (fired_at.append(time.monotonic()), reasons.append(r)))
    try:
        trigger_thread = threading.Timer(0.05, lambda: wd.trigger("hw-estop"))
        trigger_thread.start()
        t_start = time.monotonic()
        time.sleep(0.18)  # Simulates blocking the asyncio event loop thread completely
        trigger_thread.join(timeout=1.0)
        assert wd.fired.wait(timeout=1.0)
        assert reasons == ["hw-estop"]
        # Fired BEFORE time.sleep(0.18) ended!
        assert fired_at[0] - t_start < 0.14
    finally:
        wd.close()

    # 3) BudgetLedger windowMs uses monotonic clock, immune to backward NTP wall-clock jumps
    wall = [1_700_000_000_000_000_000]
    mono = [10_000_000_000]
    bstore = Store(None)
    try:
        bjournal = Journal(bstore)
        ledger = BudgetLedger(bstore, bjournal, mono_clock=lambda: mono[0], wall_clock=lambda: wall[0])
        from bhms.runtime.authority import Principal

        budget = Budget.from_wire({"id": "vol", "action": "pump-1/dispense", "quantity": "/v",
                                   "unit": "mL", "total": 100.0, "windowMs": 5000})
        princ = Principal("p1", ("read", "invoke:*/*"), budgets=(budget,))
        in_schema = {"type": "object", "properties": {"v": {"type": "number", "x-bhms-unit": "mL"}}}
        res = ledger.charges(princ, "k1", "pump-1", "dispense", {"v": 80}, in_schema)
        assert res is not None
        with bstore.transaction():
            res.write()
        res.commit()

        # Simulate NTP jumping wall clock backwards by 1 hour while monotonic advances by 6 seconds
        wall[0] -= 3600 * 1_000_000_000
        mono[0] += 6 * 1_000_000_000
        rem, _ = ledger.remaining("p1", budget)
        assert rem == pytest.approx(100.0)
    finally:
        bstore.close()
