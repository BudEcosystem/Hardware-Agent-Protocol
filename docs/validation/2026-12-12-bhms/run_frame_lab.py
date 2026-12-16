"""Two SDK agents select an exposure for each optical station using one-frame captures."""
import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import struct
import zlib
from pathlib import Path

from PIL import Image
from bhms.bridges.core import AgentBridge
from bhms.client import Client
from run_stream_lab import lab, node_gateway, python_gateway

def layout(opaque):
    cameras = {}
    for bank, (ns, role) in enumerate(zip(("lab", "thermal", "smu"), ("dark", "reference", "sample"), strict=True)):
        for n in range(8):
            name = f"{ns}/instrument-{n}"
            i = (n + 1 + bank * 3) % 8 if opaque else n
            sources = {}
            for mode in ("long_exposure", "short_exposure"):
                alias = "ch_" + hashlib.sha256(f"{name}/{mode}".encode()).hexdigest()[:10]
                sources[alias if opaque else mode] = mode
            cameras[name] = {"tags": ["optical", role, f"station-{i}"], "sources": sources, "station": i, "role": role}
    return cameras


def expose(camera, channel):
    i = camera["station"]
    mode = camera["sources"][channel]
    dark = 8 + i
    span = (400 if i % 2 else 200) // (2 if mode == "short_exposure" else 1)
    signal = {"dark": 0, "reference": span, "sample": span * (i + 1) // 10}[camera["role"]]
    # 16x16 grayscale sensor with alternating one-count variation and 8-bit clipping.
    pixels = bytes(min(255, dark + signal + (1 if x % 2 else -1)) for x in range(256))
    # Fixed fixture layout for the small independent Node decoder.
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    rows = b"".join(b"\0" + pixels[i:i+16] for i in range(0, 256, 16))
    header = struct.pack(">IIBBBBB", 16, 16, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))


async def discover(bridge):
    channels = {}
    args = {"tag": "optical"}
    while True:
        found = await bridge.call("bhms_find", args)
        assert not found.is_error, found.error
        for item in found.data["devices"]:
            assert item["status"] == "online"
            name = item["deviceId"]
            reply = await bridge.call("bhms_describe", {"device_id": name})
            assert not reply.is_error, reply.error
            device = reply.data["description"]
            assert (device["deviceId"], device["digest"]) == (name, item["digest"])
            role, = set(device["tags"]).intersection({"dark", "reference", "sample"})
            station, = [t for t in device["tags"] if t.startswith("station-")]
            sources = device["extensions"]["io.bhms/streams.v1"]["sources"]
            for source, info in sources.items():
                if info["mediaType"] != "image/png":
                    continue
                mode = info["description"].replace(" ", "_")
                key = (station, role, mode)
                assert key not in channels and source in reply.block
                channels[key] = (name, source)
        if not found.data.get("nextCursor"):
            break
        args["cursor"] = found.data["nextCursor"]
    assert len(channels) == 48
    return channels


async def python_agent(url, token):
    async with await Client.connect(url, token=token, strict=True) as client:
        bridge = AgentBridge(client, stream_tools=True)
        reads = []

        async def measure(role, mode):
            name, channel = channels[f"station-{i}", role, mode]
            result = await bridge.call("bhms_capture_frame", {"device_id": name, "stream": channel})
            assert not result.is_error, result.error
            ((encoded, mime),) = result.images
            raw = base64.b64decode(encoded, validate=True)
            assert mime == "image/png" and result.data["dropped"] == 0
            frame = result.data["frame"]
            assert (frame["deviceId"], frame["source"], frame["sequence"]) == (name, channel, 1)
            assert frame["digest"] == "sha256:" + hashlib.sha256(raw).hexdigest()
            with Image.open(io.BytesIO(raw)) as im:
                assert im.mode == "L" and im.size == (16, 16)
                pixels = im.tobytes()
            reads.append([name, channel, frame["digest"]])
            return sum(pixels) / len(pixels), max(pixels)

        rows = []
        try:
            channels = await discover(bridge)
            for i in range(8):
                mode = "long_exposure"
                reference, high = await measure("reference", mode)
                if high == 255:
                    mode = "short_exposure"
                    reference, high = await measure("reference", mode)
                dark, _ = await measure("dark", mode)
                sample, top = await measure("sample", mode)
                assert high < 255 and top < 255 and dark < sample < reference
                rows.append([i, mode, dark, reference, sample, 100 * (sample - dark) / (reference - dark)])
        finally:
            await bridge.aclose()
        return {"rows": rows, "reads": reads}


async def node_agent(url, token):
    proc = await asyncio.create_subprocess_exec(
        "node", str(Path(__file__).with_name("frame_agent.mjs")), env={"PATH": os.environ["PATH"]},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(json.dumps([url, token]).encode()), 45)
        assert proc.returncode == 0
        return json.loads(stdout)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def trial(gateway, cameras):
    async with lab(gateway, cameras=cameras) as (url, tokens, devices, servers):
        results = {}
        for name, agent in (("python", python_agent), ("typescript", node_agent)):
            emitted = []

            async def sensors():
                while True:
                    for ns, server in zip(("lab", "thermal", "smu"), servers, strict=True):
                        for st in list(server.streams._streams.values()):
                            if st.closed or st.produced:
                                continue
                            assert st.disconnect and st.max_buffered == 1
                            target = f"{ns}/{st.device_id}"
                            data = expose(cameras[target], st.source)
                            emitted.append([target, st.source, "sha256:" + hashlib.sha256(data).hexdigest()])
                            await devices[target].push_frame(st.source, data, width=16, height=16)
                    await asyncio.sleep(.002)

            producer = asyncio.create_task(sensors())
            try:
                results[name] = await agent(url, tokens["viewer"])
            finally:
                producer.cancel()
                try:
                    await producer
                except asyncio.CancelledError:
                    pass
            assert results[name]["reads"] == emitted and len(emitted) == 28
            assert [row[-1] for row in results[name]["rows"]] == list(range(10, 81, 10))
            assert all(st.closed and not st.buffer for srv in servers for st in srv.streams._streams.values())
        assert results["python"] == results["typescript"]
        return results


async def main(report, opaque):
    cameras = layout(opaque)
    results = {"python": await trial(python_gateway, cameras), "typescript": await trial(node_gateway, cameras)}
    assert results["python"] == results["typescript"]
    print("4 combinations, 112 captures, 32 measurements, 16 switches")
    report.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--opaque", action="store_true", help="permute stations and give every source an opaque name")
    args = parser.parse_args()
    asyncio.run(main(args.output, args.opaque))
