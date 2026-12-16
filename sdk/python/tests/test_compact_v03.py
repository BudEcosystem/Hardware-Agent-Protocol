"""Python BHMS-Compact v3 verification suite (transport/compact.py, gateway/compact_bridge.py, tools/bhms_digest.py)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
from helpers.compact_rig import BENCH, compact_rig
from helpers.compact_script import Scripted, scripted_rig

from bhms.gateway.compact_bridge import CompactBridge
from bhms.protocol.errors import BhmsError
from bhms.transport import compact as cp


async def test_challenged_read_crosses_the_link_to_native_c(tmp_path, native):
    async with compact_rig(tmp_path, native, bridge_kw={"prefer_v3": True}) as lab:
        assert lab.bridge.hello.v3_caps & cp.V3_READ_CHALLENGE
        for challenge in ["trial-1", "trial-2"]:
            result = await lab.client.properties_read(lab.device, "temp", challenge=challenge)
            read = lab.wire.sent(cp.Read)[-1].message
            value = lab.wire.sent(cp.Value)[-1].message
            assert read.fresh and read.challenge is not None
            assert value.evidence & cp.VEV_CHALLENGE_BIT
            assert value.raw[-4:] == read.challenge.to_bytes(4, "little")
            assert result.observation.challenge == challenge and result.observation.quality == "valid"
        assert len(lab.wire.sent(cp.Read)) == 2


@pytest.mark.parametrize("fault", ["wrong", "absent", "property", "legacy"])
async def test_bridge_never_synthesizes_a_challenge_for_an_unconfirmed_read(tmp_path, fault):
    endpoint = Scripted(cp.digest8_of(BENCH), flags=cp.FLAG_PERSISTENT_EPOCH | cp.FLAG_FENCING | cp.FLAG_STOP_SUPPORTED)
    if fault != "legacy":
        def hello(ep, message):
            ep.say(cp.Hello(ep.flags, ep.digest8, ep.epoch, message.nonce, 0, 4, 2, ep.max_args,
                            version=cp.COMPACT_VERSION_V3, v3_caps=cp.V3_READ_CHALLENGE))
        endpoint.on[cp.HelloReq] = hello

    def answer(ep, request):
        prop = request.prop + (fault == "property")
        evidence, raw = 0, bytes(4)
        if fault != "absent":
            evidence |= cp.VEV_CHALLENGE_BIT
            raw += ((request.challenge or 0) ^ int(fault == "wrong")).to_bytes(4, "little")
        ep.say(cp.Value(request.request, prop, cp.Q_VALID, evidence, 1, 0, raw))

    endpoint.on[cp.Read] = answer
    async with scripted_rig(tmp_path, sidecar=BENCH, scripted=endpoint) as (client, _, ep):
        with pytest.raises(BhmsError) as error:
            await client.properties_read("bench-rig", "temp", challenge="trial")
        assert error.value.bhms_code == ("UNSUPPORTED" if fault == "legacy" else "STALE")
        assert len(ep.of(cp.Read)) == (0 if fault == "legacy" else 1)


class _MemoryPipeStream:
    """Pair of bidirectional in-memory byte streams for CompactLink/CompactBridge testing."""

    def __init__(self, rx: asyncio.Queue[bytes], tx: asyncio.Queue[bytes]) -> None:
        self._rx = rx
        self._tx = tx

    async def read(self) -> bytes:
        chunk = await self._rx.get()
        return chunk

    def write(self, data: bytes, *, urgent: bool = False) -> None:
        self._tx.put_nowait(bytes(data))

    async def close(self) -> None:
        self._rx.put_nowait(b"")


def _pipe_pair() -> tuple[_MemoryPipeStream, _MemoryPipeStream]:
    q1: asyncio.Queue[bytes] = asyncio.Queue()
    q2: asyncio.Queue[bytes] = asyncio.Queue()
    return _MemoryPipeStream(q1, q2), _MemoryPipeStream(q2, q1)


def test_compact_v3_codec_roundtrips() -> None:
    d8 = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    # v2 Hello stays 24 bytes
    h2 = cp.Hello(cp.FLAG_FENCING, d8, 7, 100, 0, 8, 2, 16, version=cp.COMPACT_VERSION)
    raw2 = h2.encode()
    assert len(raw2) == 24
    assert cp.decode(raw2) == h2

    # v3 Hello is 26 bytes with node_id + v3_caps
    h3 = cp.Hello(
        cp.FLAG_FENCING | cp.FLAG_STOP_SUPPORTED,
        d8, 8, 101, 2, 16, 4, 64,
        version=cp.COMPACT_VERSION_V3, node_id=0x09,
        v3_caps=cp.V3_HOLD | cp.V3_MULTIDROP | cp.V3_READ_CHALLENGE | cp.V3_EXT_TYPES,
    )
    raw3 = h3.encode()
    assert len(raw3) == 26
    dec3 = cp.decode(raw3)
    assert isinstance(dec3, cp.Hello) and dec3.version == 3 and dec3.node_id == 0x09

    # HOLD & HOLD_ACK
    hl = cp.Hold(0x0F, 99)
    assert len(hl.encode()) == 6 and cp.decode(hl.encode()) == hl
    ha = cp.HoldAck(0x0F, 0)
    assert len(ha.encode()) == 3 and cp.decode(ha.encode()) == ha

    # READ with 4-byte challenge
    rc = cp.Read(12, 1, cp.READ_FRESH, challenge=0xCAFEBABE)
    raw_r = rc.encode()
    assert len(raw_r) == 9
    dec_r = cp.decode(raw_r)
    assert isinstance(dec_r, cp.Read) and dec_r.challenge == 0xCAFEBABE and dec_r.fresh

    # u64, i64, bytes TLV
    u64_b = cp.encode_value("u64", None, 2**60 + 123)
    assert cp.decode_value("u64", None, u64_b) == 2**60 + 123
    i64_b = cp.encode_value("i64", None, -(2**55))
    assert cp.decode_value("i64", None, i64_b) == -(2**55)
    btlv = cp.encode_bytes_tlv(b"\xde\xad\xbe\xef")
    assert cp.decode_bytes_tlv(btlv) == (b"\xde\xad\xbe\xef", 5)


async def test_compact_v3_link_multidrop_and_bridge_hold() -> None:
    repo = Path(__file__).resolve().parents[3]
    io_sidecar = repo / "sdk/c/firmware/bhms-io-kit/io_kit.sidecar.json"
    sidecar_data = json.loads(io_sidecar.read_text())

    # Test --schema-digest in bhms_digest.py
    out = subprocess.check_output(
        [sys.executable, str(repo / "sdk/c/tools/bhms_digest.py"), str(io_sidecar), "--schema-digest"],
        text=True,
    )
    assert "schema sha256:" in out

    # Live CompactBridge v3 multi-drop node_id=5 session + HOLD + action + READ
    gw_stream, ep_stream = _pipe_pair()
    d8 = cp.digest8_of(sidecar_data)
    ep_link = cp.CompactLink(ep_stream, role="endpoint", node_id=5)
    ep_link.start()
    ep_link.session = 3

    holds: list[tuple[int, int]] = []

    async def _mock_endpoint() -> None:
        while True:
            inc = await ep_link.receive(timeout=2.0)
            if inc is None:
                break
            msg = inc.message
            if isinstance(msg, cp.HelloReq):
                ep_link.send(
                    cp.Hello(cp.FLAG_FENCING | cp.FLAG_STOP_SUPPORTED, d8, 3, msg.nonce, 0, 8, 2, 32,
                           version=msg.version, node_id=5,
                           v3_caps=cp.V3_HOLD | cp.V3_MULTIDROP | cp.V3_READ_CHALLENGE),
                    session=3, kind=cp.STATUS_KIND,
                )
            elif isinstance(msg, cp.Hold):
                holds.append((msg.resource_mask, msg.fence))
                ep_link.send(cp.HoldAck(msg.resource_mask, 0), session=3, kind=cp.STATUS_KIND)
            elif isinstance(msg, cp.Query):
                ep_link.send(cp.Error(cp.QUERY, msg.handle, cp.E_HANDLE_UNKNOWN, 0), session=3, kind=cp.STATUS_KIND)

    ep_task = asyncio.create_task(_mock_endpoint())
    bridge: CompactBridge | None = None
    try:
        bridge = CompactBridge("io5", "pty:/tmp/mock-io5", sidecar_data,
                               opener=lambda _p, _b: asyncio.sleep(0, result=gw_stream),
                               node_id=5, prefer_v3=True)
        await bridge.start()
        for _ in range(50):
            if bridge.ready:
                break
            await asyncio.sleep(0.02)
        assert bridge.ready and bridge.hello is not None
        assert bridge.hello.version == cp.COMPACT_VERSION_V3
        assert bridge.hello.node_id == 5

        ack = await bridge.send_hold(resource_mask=0x03, fence=42)
        assert ack is not None and ack.resource_mask == 0x03 and ack.status == 0
        assert holds == [(0x03, 42)]
    finally:
        if bridge is not None:
            await bridge.close()
        ep_task.cancel()
        await asyncio.gather(ep_task, return_exceptions=True)
        await ep_link.close()
