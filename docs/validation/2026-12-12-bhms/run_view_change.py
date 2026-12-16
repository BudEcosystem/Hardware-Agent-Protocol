"""Hold the simulated video feed across two BHMS camera moves. Test matching a scan to the requested pose."""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from guardian_agent import QuboGuardianStack
from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg


async def run(root):
    scene = SimSceneState(sofa_present=True, door_closed=True, bag_pos=(115, 225))
    stack = QuboGuardianStack(root, mode="sim", auto_start_stream=False, sim_scene=scene, vision_backend="fast_cv")
    await stack.start()
    try:
        client = stack._agent_client
        async with asyncio.timeout(5):
            while not stack.vision._running:
                await asyncio.sleep(.02)
            await stack.camera._on_decoded_frame(*render_sim_room_jpeg(scene), {})
            while not stack.vision.frames_processed:
                await asyncio.sleep(.02)
        grant = (await client.leases_acquire(["qubo/cam360/ptz"], 15000)).lease

        async def move(x):
            op = (await client.actions_invoke("qubo/cam360", "pan_tilt_move", {"x": x, "y": 0},
                                              lease_id=grant.lease_id, wait_ms=2000)).operation
            assert op.state == "completed" and op.result["panDeg"] == x
            return op.result.get("viewId")

        try:
            first = await move(400)
            last = await move(800)
            moving = (await client.properties_read("qubo/cam360", "ptz_moving", fresh=True)).observation.value
            assert stack.vision._pose() == (0, 0) and scene.pan_deg == 800
            options = {"expected_view_id": last} if last else {}
            query = ["a bag", "a sofa", "a closed door"]
            op = (await client.actions_invoke("vision/gpu_watcher", "scan_latest_frame",
                                              {"prompts": query, **options}, wait_ms=3000)).operation
            labels = sorted(d["label"] for d in json.loads(op.result["detectionsJson"])) if op.result else []
            return {"moves": [400, 800], "watcherPan": stack.vision._pose()[0], "movingAfterSecondMove": moving,
                    "distinctViews": bool(first and last and first != last), "guardedRequest": bool(last),
                    "scanState": op.state, "labels": labels}
        finally:
            await client.leases_release(grant.lease_id)
    finally:
        await stack.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        result = asyncio.run(run(Path(tmp)))
    args.report.write_text(json.dumps(result, indent=2) + "\n")
    print(result)
    assert result["movingAfterSecondMove"] and result["distinctViews"]
    assert result["guardedRequest"] and result["scanState"] == "failed" and not result["labels"]
