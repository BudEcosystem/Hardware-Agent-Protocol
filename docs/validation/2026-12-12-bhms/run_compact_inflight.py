"""Delay a real Compact frame across a power cycle of a local native simulator."""
import argparse
import asyncio
import json
import tempfile
from contextlib import AsyncExitStack
from itertools import product
from pathlib import Path

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.gateway.compact_bridge import CompactBridge, Timing
from bhms.testing.compact_endpoint import TO_DEVICE, TO_GATEWAY, NativeEndpoint, Wire
from bhms.transport import compact as cp

BENCH = Path(__file__).resolve().parents[3] / "sdk/c/tests/host/bench.sidecar.json"


async def until(predicate):
    async with asyncio.timeout(6):
        while not predicate():
            await asyncio.sleep(.003)


async def trial(root, binary, mode, kind):
    root.mkdir()
    async with AsyncExitStack() as scope:
        endpoint = NativeEndpoint(binary, root, epoch=mode == "persistent")
        wire = Wire(endpoint, str(root / "link.sock"))
        scope.push_async_callback(wire.close)
        await wire.start()
        bridge = CompactBridge("cell", wire.url, BENCH, state_dir=root / "bridge", prefer_v3=True,
                               timing=Timing(probe=2, reply=1, hello=.4))
        scope.push_async_callback(bridge.close)
        await bridge.start()
        client = await scope.enter_async_context(await Client.from_transport(
            await bridge.connector(), client_info={"name": "bhms-gateway", "version": "test"}, strict=True))
        await until(lambda: bridge.ready)
        agent = AgentBridge(client)
        found = await agent.call("bhms_find", {})
        device, = found.data["devices"]
        name = device["deviceId"]
        assert name == "bench-rig"

        async def measure():
            return await agent.call("bhms_read", dict(device_id=name, property="level", fresh=True))

        async def set_level():
            return await agent.call("bhms_invoke", dict(device_id=name, action="set_level",
                                                       operation_key="relay", arguments={"value": 31.7}))

        initial = (await measure()).data["observation"]
        assert (initial["value"], initial["sequence"]) == (0, 1)
        before = bridge.incarnation
        wire.hold(TO_DEVICE)
        request = cp.Invoke if kind == "write" else cp.Read
        count = len(wire.sent(request, TO_DEVICE))
        pending = asyncio.create_task(set_level() if kind == "write" else measure())
        try:
            await until(lambda: len(wire.sent(request, TO_DEVICE)) > count)
            frame = wire.sent(request, TO_DEVICE)[-1]
            assert not frame.delivered
            if mode != "stable":
                await wire.reboot()
                # Three unrelated sensor acquisitions in the new boot. Hide their replies
                # from the bridge. The next VALUE will advance past the old level sequence.
                wire.drop(TO_GATEWAY, 3, match=lambda m: isinstance(m, cp.Value) and m.request >= 60000)
                for seq in range(3):
                    wire.inject(TO_DEVICE, Wire.frame_for(cp.Read(60000 + seq, 1, cp.READ_FRESH),
                                                        session=2 if mode == "persistent" else 1, sequence=seq))
                await until(lambda: len(wire.sent(cp.Value, TO_GATEWAY)) == 4)
                assert all(not s.delivered for s in wire.sent(cp.Value, TO_GATEWAY)[1:])
                assert bridge.incarnation == before
            wire.release(TO_DEVICE)
            reply = await pending
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        errors = [s.message for s in wire.sent(cp.Error, TO_GATEWAY) if s.message.code == cp.E_SESSION_MISMATCH]
        if errors:
            await until(lambda: bridge.ready and bridge.incarnation != before)
        result = reply.data or {}
        op = result.get("operation", {})
        observed = result.get("observation", {})
        error = reply.error or op.get("error") or {}
        current = (await measure()).data["observation"]
        writes = endpoint.count("SET ")
        assert current["value"] == 317 * writes and writes <= 1
        assert len(wire.sent(cp.Invoke, TO_DEVICE)) == int(kind == "write")
        return dict(mode=mode, delayed=kind, tagged=bool(frame.session >> 32),
                    mismatch=bool(errors), epochChanged=initial["epoch"] != current["epoch"],
                    accepted=not reply.is_error, sequence=observed.get("sequence"),
                    error=error.get("bhmsCode"), mayHaveActed=error.get("mayHaveActed"),
                    writes=writes, readback=current["value"])


async def experiment(root, binary):
    return [await trial(root / f"{mode}-{kind}", binary, mode, kind)
            for mode, kind in product(("stable", "persistent", "volatile"), ("read", "write"))]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        rows = asyncio.run(experiment(Path(tmp), args.binary.resolve(strict=True)))
    args.report.write_text(json.dumps(rows, indent=2) + "\n")
    for row in rows:
        print(row["mode"], row["delayed"], "accepted" if row["accepted"] else row["error"], row["writes"])
    if any(r["accepted"] != (r["mode"] == "stable") or r["writes"] != int(
            r["mode"] == "stable" and r["delayed"] == "write") for r in rows):
        raise SystemExit("A command or read crossed a reset, or the stable control failed.")
