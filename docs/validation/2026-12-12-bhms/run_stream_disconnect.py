"""Disconnect acquisition clients without closing their individual instrument queues."""
import argparse
import asyncio
import base64
import hashlib
import json
from pathlib import Path

from bhms.client import Client
from bhms.protocol.errors import BhmsError
from run_stream_lab import lab, node_gateway, python_gateway


def active(servers):
    return sum(not st.closed for srv in servers for st in srv.streams._streams.values())


async def drain(servers, count):
    async with asyncio.timeout(5):
        while active(servers) != count:
            await asyncio.sleep(.005)


async def run(gateway, rounds, bound):
    async with lab(gateway) as (url, tokens, devices, servers):
        names = sorted(devices)
        # Both acquisitions and the permanent monitor use the same operator account.
        # Opening and closing on separate connections is intentional for the monitor.
        async def connect():
            return await Client.connect(url, token=tokens["operator"], strict=True)

        async with await connect() as owner:
            capacity = owner.server.capabilities.streams.max_concurrent
            monitor = (await owner.streams_open(names[0], "trace", max_buffered=1)).stream.stream_id
        assert capacity == 32 and active(servers) == 1
        digest = hashlib.sha256()
        batches, used, recovered = [], [], 0
        args = {"close_on_disconnect": True} if bound else {}
        async with await connect() as steady:
            for cycle in range(rounds):
                group = names[cycle % 3 * 8:cycle % 3 * 8 + 8]
                opened = []
                async with await connect() as agent:
                    if bound:
                        assert agent.supports_stream_cleanup
                    for index, name in enumerate(group):
                        delivery = "inline-base64" if index % 2 == 0 else "blob-ref"
                        try:
                            stream = (await agent.streams_open(name, "trace", delivery=delivery,
                                                               max_buffered=2, **args)).stream
                        except BhmsError as err:
                            assert err.bhms_code == "BUSY" and not bound
                            break
                        if bound:
                            assert stream.close_on_disconnect
                        opened.append(stream.stream_id)
                    for name in group:
                        await devices[name].push_frame("trace", bytes([cycle % 256]) * 4096)
                    assert active(servers) == len(used) + 1 + len(opened)
                # No streams/close for the acquisition client. Count actual device queues.
                if bound:
                    await drain(servers, 1)
                else:
                    used.extend(opened)
                batches.append({"opened": len(opened), "remaining": active(servers) - 1})
                sample = f"monitor {cycle}".encode()
                await devices[names[0]].push_frame("trace", sample)
                reply = await steady.streams_pull(monitor, timeout_ms=1000)
                frame, = reply.frames
                assert base64.b64decode(frame.data_base64, validate=True) == sample
                digest.update(sample + b"\n")
                if not opened:
                    break
            for sid in used:
                assert (await steady.streams_close(sid)).closed
                recovered += 1
            assert (await steady.streams_close(monitor)).closed
            await drain(servers, 0)
        assert all(not s.buffer for srv in servers for s in srv.streams._streams.values())
        return {"instruments": len(names), "capacity": capacity, "bound": bound, "batches": batches,
                "explicitReclaims": recovered, "monitorDigest": digest.hexdigest(), "remaining": active(servers)}


async def link_trial(gateway, cycles):
    async with lab(gateway) as (url, tokens, devices, servers):
        digest = hashlib.sha256()
        counts = []
        async with await Client.connect(url, token=tokens["operator"], strict=True) as agent:
            async def acquire(name, index):
                # A reconnect rebuilds the catalog asynchronously. Only retry an
                # unavailable endpoint, never an ambiguous open or a full queue.
                async with asyncio.timeout(10):
                    while True:
                        try:
                            opened = await agent.streams_open(name, "trace", max_buffered=1, close_on_disconnect=True,
                                                              delivery="blob-ref" if index % 2 else "inline-base64")
                            return opened.stream.stream_id
                        except BhmsError as exc:
                            if exc.bhms_code not in ("DEVICE_UNAVAILABLE", "UNKNOWN_DEVICE", "OFFLINE"):
                                raise
                            await asyncio.sleep(.05)

            monitor = await acquire("smu/instrument-0", 0)
            for cycle in range(cycles):
                index = cycle % 2
                target = servers[index]
                prefix = ("lab", "thermal")[index]
                names = [f"{prefix}/instrument-{i}" for i in range(8)]
                handles = [await acquire(names[i % 8], i) for i in range(31)]
                assert active(servers) == 32
                for name in names:
                    await devices[name].push_frame("trace", b"previous interval")
                session, = target.rpc.sessions
                await session.close()  # end the gateway's Unix socket while keeping the agent alive
                await drain(servers, 1)
                assert all(st.closed and not st.buffer for st in target.streams._streams.values())
                raw = f"unaffected {cycle}".encode()
                await devices["smu/instrument-0"].push_frame("trace", raw)
                frame, = (await agent.streams_pull(monitor, timeout_ms=1000)).frames
                assert base64.b64decode(frame.data_base64, validate=True) == raw
                digest.update(raw + b"\n")
                # Reopen on this same server before trying a stale handle. No
                # explicit cleanup is allowed to create the slot that we need.
                current = await acquire(names[0], cycle)
                assert current not in handles
                await devices[names[0]].push_frame("trace", b"new interval")
                delivered = await agent.streams_pull(current, timeout_ms=1000)
                if not delivered.frames:
                    stats = (await agent.streams_stats(current)).stats
                    failure = {"cycles": cycle, "outcome": "empty_reopen", "openAcknowledged": True,
                               "upstreamQueues": active([target]), "reportedProduced": stats.produced,
                               "reportedClosed": stats.closed, "monitorDelivered": cycle + 1,
                               "monitorDigest": digest.hexdigest(), "lostStreams": (cycle + 1) * 31}
                    await agent.streams_close(current)
                    await agent.streams_close(monitor)
                    await drain(servers, 0)
                    return failure
                frame, = delivered.frames
                encoded = frame.data_base64 or (await agent.blobs_read(frame.blob_id)).data_base64
                assert frame.sequence == 1 and base64.b64decode(encoded, validate=True) == b"new interval"
                try:
                    stale = await agent.streams_pull(handles[0], timeout_ms=1)
                except BhmsError as exc:
                    assert exc.bhms_code in ("INVALID_ARGUMENT", "STALE", "DEVICE_UNAVAILABLE"), exc
                else:
                    assert stale.closed and not stale.frames
                assert (await agent.streams_close(current)).closed
                counts.append(active(servers))
        await drain(servers, 0)
        return {"cycles": cycles, "lostStreams": cycles * 31, "monitorDigest": digest.hexdigest(),
                "reopened": cycles, "peak": 32, "afterRecovery": counts, "remaining": active(servers)}


async def main(args):
    results = {}
    for name, gateway in (("python", python_gateway), ("typescript", node_gateway)):
        if args.links:
            results[name] = await link_trial(gateway, args.cycles)
            print(name, results[name]["lostStreams"], flush=True)
        else:
            results[name] = await run(gateway, args.cycles, not args.retain)
            r = results[name]
            print(name, len(r["batches"]), sum(row["opened"] for row in r["batches"]),
                  r["explicitReclaims"], flush=True)
        args.output.write_text(json.dumps(results, indent=2) + "\n")
    assert not any(row.get("outcome") for row in results.values()), results
    assert results["python"] == results["typescript"]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cycles", type=int, default=48)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--links", action="store_true", help="disconnect an entire bank of instruments")
    mode.add_argument("--retain", action="store_true", help="use ordinary cross-connection handles")
    args = parser.parse_args()
    if args.cycles < 1:
        parser.error("cycles must be positive")
    asyncio.run(main(args))
