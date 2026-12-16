"""Exercise the published MCP bridge, local HTTP console, nine native pods and raw camera."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import numpy as np

ROOT = Path(__file__).resolve().parents[4]


async def run(work, output):
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "triAct.console",
        "--port",
        "0",
        "--empty",
        "--pace",
        "0",
        "--data",
        str(work),
        cwd=ROOT,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        url = (await proc.stdout.readline()).decode().strip().split()[-1]
        cfg = StdioServerParameters(
            command=sys.executable,
            args=["-m", "triAct.console.agent_stdio", "--url", url],
            cwd=str(ROOT),
            env={**os.environ, "PYTHONPATH": str(ROOT)},
        )
        with open(os.devnull, "w") as log:
            async with (
                stdio_client(cfg, errlog=log) as (rx, tx),
                ClientSession(rx, tx) as mcp,
            ):
                await mcp.initialize()

                async def call(name, **params):
                    r = await mcp.call_tool(name, params)
                    if r.isError:
                        raise RuntimeError(str(r.content[:1])[:1400])
                    return r.structuredContent

                opened = await call(
                    "open_session",
                    goal="Reference both optical ports and reimage the returned camera field.",
                    seed=7,
                    stand="gemko",
                    backend="firmware",
                    beam_reference=True,
                )
                rid = opened["run_id"]
                moves, frames, arrays = [], [], {}
                for i, port in enumerate(("ocular", "camera", "ocular", "camera")):
                    if i:
                        r = await call(
                            "set_optic",
                            run_id=rid,
                            key=f"port-{i}",
                            reason=f"Select and independently reference the {port} port.",
                            control="beam_path",
                            value=port,
                        )
                        move = r["result"]["operation"]
                        assert (
                            move["action"] == "seek_beam_port"
                            and move["beam_reference"]["after"]["port"] == port
                        )
                        moves.append(move)
                    await call(
                        "capture",
                        run_id=rid,
                        key=f"image-{i}",
                        reason=f"Acquire a fresh field at the observed {port} port.",
                    )
                    run_dir = next(work.rglob(rid))
                    event = next(
                        e
                        for e in reversed(
                            [
                                json.loads(s)
                                for s in (run_dir / "events.jsonl")
                                .read_text()
                                .splitlines()
                            ]
                        )
                        if e["kind"] == "frame"
                    )
                    frame = event["frame"]
                    name = Path(frame).stem
                    if not (run_dir / "raw" / (name + ".npy")).exists():
                        name = event.get("frame_id", name)
                    raw = run_dir / "raw" / (name + ".npy")
                    arr = np.load(raw, allow_pickle=False)
                    arrays[f"capture_{i}"] = arr
                    frames.append(
                        dict(
                            port=port,
                            frame_id=name,
                            operation=event["operation"],
                            npy_sha256=hashlib.sha256(raw.read_bytes()).hexdigest(),
                            pixels_sha256=hashlib.sha256(arr.tobytes()).hexdigest(),
                            median=float(np.median(arr)),
                        )
                    )
                assert len({x["frame_id"] for x in frames}) == 4
                assert (
                    frames[1]["median"] > frames[0]["median"] + 100
                    and abs(frames[3]["median"] - frames[1]["median"]) < 20
                    and abs(frames[2]["median"] - frames[0]["median"]) < 10
                )
                assert [x["result"]["move_count"] for x in moves] == [46, 48, 48]
                assert moves[2]["beam_reference"]["previous_arrival"] == 46
                await call(
                    "finish_session",
                    run_id=rid,
                    key="finish",
                    summary="Observed both ports and a fresh returned illuminated field.",
                )
                output.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(output / "frames.npz", **arrays)
                (output / "public-checkout.json").write_text(
                    json.dumps(
                        dict(
                            source="MCP stdio → local HTTP → native firmware rack + independent simulated optics",
                            run=rid,
                            frames=frames,
                            moves=moves,
                            frame_archive_sha256=hashlib.sha256(
                                (output / "frames.npz").read_bytes()
                            ).hexdigest(),
                        ),
                        indent=2,
                    )
                    + "\n"
                )
                print(rid, [f["median"] for f in frames], flush=True)
    finally:
        proc.terminate()
        await proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(run(Path(tmp), parser.parse_args().output))
