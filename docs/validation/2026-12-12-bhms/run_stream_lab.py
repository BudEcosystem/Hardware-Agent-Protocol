"""Exercise two authenticated viewers at the advertised gateway stream capacity."""
import argparse
import asyncio
import base64
import hashlib
import json
import os
import secrets
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from bhms import DeviceServer, Policy, token_digest
from bhms.client import Client
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.errors import BhmsError

SERVERS = ("lab", "thermal", "smu")


@asynccontextmanager
async def python_gateway(work, tokens):
    mounts = tuple(UpstreamConfig(name=ns, url=f"unix:{work / ns}.sock") for ns in SERVERS)
    policy = {name: {"tokens": [token_digest(value)], "scopes": ["read"]} for name, value in tokens.items()}
    config = GatewayConfig(id="stream-lab", upstreams=mounts, state_dir=work / "python",
                           principals=policy, connect_wait_ms=5000)
    async with Gateway(config) as gateway:
        listener = await gateway.listen("ws://127.0.0.1:0")
        yield f"ws://127.0.0.1:{listener.address[1]}"
        assert not gateway.router._stream_routes()
        assert not gateway.router._stream_bindings
        assert gateway.streams._remote_streams == 0


@asynccontextmanager
async def node_gateway(work, tokens):
    env = {"PATH": os.environ["PATH"], "TEST_LAB_DIR": str(work), "TEST_OPERATOR": tokens["operator"],
           "TEST_VIEWER": tokens["viewer"]}
    process = await asyncio.create_subprocess_exec(
        "node", str(Path(__file__).with_name("serve_managed_lab.mjs")), "--video", env=env,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
    )
    try:
        address = (await asyncio.wait_for(process.stdout.readline(), 20)).decode().strip()
        assert address.startswith("127.0.0.1:") and address.split(":")[1].isdigit()
        yield "ws://" + address
    finally:
        process.stdin.close()
        try:
            assert await asyncio.wait_for(process.wait(), 8) == 0
        except TimeoutError:
            process.kill()
            await process.wait()
            raise


async def rejected(request, code):
    try:
        await request
    except BhmsError as exc:
        assert exc.bhms_code == code, exc
        return
    raise AssertionError(f"expected {code}")


def payload(identifier, cycle, position):
    return f"{identifier} / cycle {cycle} / sample {position}".encode("ascii")


async def cycle_test(clients, devices, servers, cycle):
    operator, viewer = clients
    # Rotate the eight overlapping instruments. Both viewers receive independent queues.
    names = sorted(devices)
    offset = (cycle % 3) * 8
    slots = [(operator, name, "inline-base64", "drop-oldest") for name in names]
    slots += [(viewer, name, "blob-ref", "drop-newest") for name in names[offset:offset + 8]]
    opens = [agent.streams_open(name, "trace", delivery=delivery, drop_policy=policy, max_buffered=1)
             for agent, name, delivery, policy in slots]
    descriptors = [result.stream for result in await asyncio.gather(*opens)]
    assert len({s.stream_id for s in descriptors}) == 32
    assert all((s.device_id, s.source, s.delivery, s.drop_policy) == (name, "trace", delivery, policy)
               for s, (_, name, delivery, policy) in zip(descriptors, slots, strict=True))
    await rejected(viewer.streams_open(names[0], "trace"), "BUSY")
    await rejected(viewer.streams_pull(descriptors[0].stream_id, timeout_ms=1), "UNAUTHORIZED")
    await rejected(operator.streams_close(descriptors[-1].stream_id), "UNAUTHORIZED")
    for position in range(1, 5):
        await asyncio.gather(*(device.push_frame("trace", payload(name, cycle, position))
                               for name, device in devices.items()))

    async def check(slot, stream):
        agent, name, delivery, policy = slot
        sid = stream.stream_id
        response = await agent.streams_pull(sid, max_frames=1, timeout_ms=500)
        frame, = response.frames
        assert response.dropped == 3 and not response.closed
        position = 4 if policy == "drop-oldest" else 1
        sequence = position  # Each new queue has its own counter.
        assert (frame.device_id, frame.stream_id, frame.source, frame.sequence) == (name, sid, "trace", sequence)
        assert frame.delivery == delivery
        encoded = frame.data_base64
        if delivery == "blob-ref":
            await rejected(operator.blobs_read(frame.blob_id), "INVALID_ARGUMENT")
            encoded = (await agent.blobs_read(frame.blob_id)).data_base64
        raw = base64.b64decode(encoded, validate=True)
        assert raw == payload(name, cycle, position)
        assert len(raw) == frame.byte_length and frame.digest == "sha256:" + hashlib.sha256(raw).hexdigest()
        stats = (await agent.streams_stats(sid)).stats
        assert (stats.produced, stats.delivered, stats.dropped, stats.buffered) == (4, 1, 3, 0)
        assert (await agent.streams_close(sid)).closed
        return raw

    samples = await asyncio.gather(*(check(slot, stream) for slot, stream in zip(slots, descriptors, strict=True)))
    assert all(st.closed and not st.buffer for srv in servers for st in srv.streams._streams.values())
    return samples


@asynccontextmanager
async def lab(gateway, *, cameras=None):
    with tempfile.TemporaryDirectory(prefix="bhms-managed-", dir="/tmp") as directory:
        work = Path(directory)
        async with AsyncExitStack() as stack:
            servers, devices = [], {}
            for ns in SERVERS:
                policy = Policy({"gateway": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}})
                srv = DeviceServer(ns + "-srv", state_dir=work / ns, policy=policy)
                for i in range(8):
                    local = f"instrument-{i}"
                    camera = cameras[f"{ns}/{local}"] if cameras else None
                    dev = srv.device(local, resources=[local], tags=camera["tags"] if camera else [])
                    dev.report_alive()

                    @dev.stream(media_type="application/octet-stream")
                    def trace():
                        return None

                    if camera:
                        for source, mode in camera["sources"].items():
                            dev.stream(source, media_type="image/png", description=mode.replace("_", " "))
                    devices[f"{ns}/{local}"] = dev
                servers.append(await stack.enter_async_context(srv))
                await srv.listen(f"unix:{work / ns}.sock")
            tokens = {name: secrets.token_hex(24) for name in ("operator", "viewer")}
            url = await stack.enter_async_context(gateway(work, tokens))
            yield url, tokens, devices, servers


async def trial(gateway, cycles):
    async with lab(gateway) as (url, tokens, devices, servers):
        async with AsyncExitStack() as stack:
            clients = [await stack.enter_async_context(await Client.connect(url, token=value, strict=True))
                       for value in tokens.values()]
            for c in clients:
                assert c.server.capabilities.streams.max_concurrent == 32
                assert {d.device_id async for d in c.iter_devices(limit=7)} == set(devices)
            assert clients[0].server.principal.id != clients[1].server.principal.id
            digest = hashlib.sha256()
            for cycle in range(cycles):
                for raw in await cycle_test(clients, devices, servers, cycle):
                    digest.update(raw + b"\n")
            return {"cycles": cycles, "instruments": len(devices), "viewers": len(clients), "peakStreams": 32,
                    "verifiedInline": cycles * 24, "verifiedBlobs": cycles * 8, "confirmedDrops": cycles * 96,
                    "deniedOtherViewer": cycles * 10, "busy": cycles, "openAfterClose": 0,
                    "payloadDigest": digest.hexdigest()}


async def main(path, cycles):
    results = {"python": await trial(python_gateway, cycles), "typescript": await trial(node_gateway, cycles)}
    assert results["python"] == results["typescript"]
    print(results)
    path.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cycles", type=int, default=24)
    args = parser.parse_args()
    if args.cycles < 1:
        parser.error("cycles must be positive")
    asyncio.run(main(args.output, args.cycles))
