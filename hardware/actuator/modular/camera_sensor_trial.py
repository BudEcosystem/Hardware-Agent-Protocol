"""Exercise six-axis sensor placement through leased HMS actions in the loaded camera twin."""

import asyncio
import json
import numpy as np
import mujoco

from kit import Layout, ROOT
from mcp_trial import run_arm

DEST = ROOT / "generated/camera-head"


async def exercise(session):
    async def call(name, **args):
        result = (await session.call_tool(name, args)).structured_content
        if result is None:
            raise ValueError(f"no result for {name}")
        return result

    did = (await call("bhms_find"))["devices"][0]["deviceId"]
    await call("bhms_describe", device_id=did)

    async def read(name):
        return (await call("bhms_read", device_id=did, property=name, fresh=True))[
            "observation"
        ]["value"]

    config = await read("assembly")

    async def move(name, key, **args):
        op = (
            await call(
                "bhms_invoke",
                device_id=did,
                action=name,
                operation_key=key,
                arguments=dict(configuration=config, **args),
                wait_ms=5000,
            )
        )["operation"]
        while op["state"] in ("accepted", "running", "dispatching"):
            op = (
                await call(
                    "bhms_operation", operation_id=op["operationId"], wait_ms=5000
                )
            )["operation"]
        assert op["leaseId"]
        return op

    q = [6, -7, 10, 8, -9, 15]
    approach = await move("move_to", "approach", target=q)
    assert approach["state"] == "completed", approach
    start = await read("optical_sensor_mm")
    before = await read("joint_positions")
    quat = await read("flange_quaternion")
    mat = np.empty(9)
    mujoco.mju_quat2Mat(mat, np.asarray(quat))
    destination = np.array(start) + mat.reshape(3, 3)[:, 0] * 1.0
    placed = await move(
        "move_sensor",
        "one-mm-scan",
        position_mm=destination.tolist(),
        quaternion_wxyz=quat,
    )
    assert placed["state"] == "completed", placed
    after = await read("joint_positions")
    actual = await read("optical_sensor_mm")
    err = float(np.linalg.norm(np.asarray(actual) - destination))
    assert err <= 0.005 and sum(abs(a - b) > 0.001 for a, b in zip(after, before)) >= 4
    rejected = await move(
        "move_sensor",
        "outside-workspace",
        position_mm=[9000, 9000, 9000],
        quaternion_wxyz=quat,
    )
    assert (
        rejected["state"] == "failed"
        and rejected["effect"] == "none"
        and await read("joint_positions") == after
    )
    returned = await move(
        "move_sensor", "return-camera", position_mm=start, quaternion_wxyz=quat
    )
    assert returned["state"] == "completed", returned
    home = await move("move_to", "return-home", target=[0] * 6)
    assert home["state"] == "completed", home
    return dict(
        assembly=config,
        operations=[approach, placed, rejected, returned, home],
        sensor_start_mm=start,
        destination_mm=destination.tolist(),
        observed_mm=actual,
        error_um=1000 * err,
        before_deg=before,
        after_deg=after,
        refusal_preserved_pose=True,
    )


if __name__ == "__main__":
    layout = Layout.read(ROOT / "layouts/guided-camera/six-axis-360-ace.json")
    force = json.loads((DEST / "compact-motion.json").read_text())["hms"]["force_n"]
    result = asyncio.run(run_arm(layout, exercise, tool_force_n=force))
    (DEST / "sensor-scan.json").write_text(json.dumps(result, indent=2) + "\n")
