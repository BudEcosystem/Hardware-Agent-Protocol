"""Verify transfer, eccentric-load refusal and working-point placement through the arm service."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path

import mujoco
import numpy as np

from kit import Layout, ROOT, transform
from mcp_trial import run_arm
from twin import Twin

HERE = Path(__file__).resolve().parent
POSE = [6.0, -7.0, 10.0, 8.0, -9.0, 15.0]


def transfers(base):
    rows = []
    for name in ("spindle", "planar", "spatial", "six-axis"):
        chain = Layout.read(ROOT / "layouts" / (name + ".json"))
        for clock in range(4):
            tool = replace(base.rigid_tool, clock_quarters=clock)
            layout = replace(base, modules=chain.modules, rigid_tool=tool)
            t = Twin(layout, tool_force_n=[1, 2, -3])
            end = t.move([0.0] * layout.axes, POSE[: layout.axes])
            q = np.degrees(end.qpos)
            pose = t.state(q)
            frames, flange = layout.frames(q)
            mounted = flange @ transform(roll_z=90 * clock)
            point = (mounted @ [*tool.work_point_mm, 1])[:3]
            center = (mounted @ [*tool.center_mm, 1])[:3]
            assert np.linalg.norm(point / 1000 - pose.site("work_point").xpos) < 1e-10
            assert (
                np.linalg.norm(
                    center / 1000 - pose.xipos[t.model.body("rigid_end_tool").id]
                )
                < 1e-10
            )
            # Potential energy difference against an identical chain carrying no tip mass.
            empty = Twin(replace(chain, payload_kg=0, payload_offset_mm=0))
            bare = empty.state(q)
            external_g = -(pose.qfrc_bias - bare.qfrc_bias)
            axes = [
                (f[:3, 2], f[:3, 3])
                for (k, _), f in zip(layout.modules, frames)
                if k == "joint"
            ]

            def moments(at, force):
                return np.array(
                    [z @ np.cross((at - origin) / 1000, force) for z, origin in axes]
                )

            weight = np.array([0, 0, -9.81 * layout.payload_kg])
            ge = float(np.max(np.abs(external_g - moments(center, weight))))
            fe = float(
                np.max(
                    np.abs(t.applied_tool_torque(pose) - moments(point, t.tool_force_n))
                )
            )
            rot = mounted[:3, :3]
            jp = np.column_stack(
                [np.cross(z, (center - origin) / 1000) for z, origin in axes]
            )
            jr = np.column_stack([z for z, _ in axes])
            expected_mass = (
                layout.payload_kg * jp.T @ jp + jr.T @ rot @ tool.tensor @ rot.T @ jr
            )
            total = np.empty((layout.axes, layout.axes))
            base_mass = np.empty_like(total)
            mujoco.mj_fullM(t.model, pose, total)
            mujoco.mj_fullM(empty.model, bare, base_mass)
            mass_error = float(np.max(np.abs(total - base_mass - expected_mass)))
            assert mass_error < 1e-8
            assert ge < 1e-8 and fe < 1e-8
            t.move(q.tolist(), [0.0] * layout.axes)
            rows.append(
                dict(
                    arrangement=name,
                    clock_quarters=clock,
                    digest=layout.identity,
                    endpoint_clearance_mm=t.clearance(end) * 1000,
                    point_mm=point.tolist(),
                    gravity_torque_error_nm=ge,
                    joint_space_inertia_error_kgm2=mass_error,
                    external_torque_error_nm=fe,
                    returned=True,
                )
            )
    return rows


async def operation(session, action, args):
    async def call(tool, **kw):
        r = await session.call_tool(tool, kw)
        val = r.model_dump(by_alias=True)
        if val.get("isError") and "operation" not in (
            val.get("structuredContent") or {}
        ):
            raise ValueError(val["content"][0]["text"])
        return val["structuredContent"]

    did = (await call("bhms_find"))["devices"][0]["deviceId"]

    async def read(key):
        return (await call("bhms_read", device_id=did, property=key, fresh=True))[
            "observation"
        ]["value"]

    before = await read("joint_positions")
    digest = await read("assembly")
    op = (
        await call(
            "bhms_invoke",
            device_id=did,
            action=action,
            arguments={"configuration": digest, **args},
            operation_key="fixture-challenge",
            wait_ms=5000,
        )
    )["operation"]
    while op["state"] in ("running", "accepted", "dispatching"):
        op = (
            await call("bhms_operation", operation_id=op["operationId"], wait_ms=5000)
        )["operation"]
    after = await read("joint_positions")
    result = dict(before=before, after=after, operation=op)
    if action == "move_working_point":
        result["work_point_mm"] = await read("working_point_mm")
    return result


async def verify():
    base = Layout.read(HERE / "spindle.json")
    rows = transfers(base)
    force = [140.0, 0.0, 0.0]
    legacy = replace(base, rigid_tool=None)
    checks = {}
    for label, layout in (("axial_control", legacy), ("eccentric", base)):
        t = Twin(layout, tool_force_n=force)
        torque = float(t.applied_tool_torque(t.state([45]))[0])

        async def move(s):
            return await operation(s, "move_to", dict(target=[45.0]))

        record = await run_arm(layout, move, twin=t)
        checks[label] = dict(torque_at_target_nm=torque, **record)
    assert checks["axial_control"]["operation"]["state"] == "completed"
    refusal = checks["eccentric"]
    assert (
        refusal["before"] == refusal["after"]
        and refusal["operation"]["effect"] == "none"
    )
    assert "2x design allowance" in refusal["operation"]["error"]["message"]
    # Low return lip near the stator, while the primary mounting face is correctly mated.
    bad = replace(
        base.rigid_tool,
        body_bounds_mm=(
            *base.rigid_tool.body_bounds_mm,
            (-20.0, -20.0, -35.0, 20.0, 20.0, -12.0),
        ),
    )
    colliding = Twin(replace(base, rigid_tool=bad))
    try:
        colliding.screen(colliding.state([0]), colliding.state([0]))
    except ValueError as exc:
        if "clearance" not in str(exc):
            raise
        collision = str(exc)
    else:
        raise AssertionError("return lip collision went undetected")
    # Exercise the new Cartesian entry point with the gauge clocked 90 degrees.
    six = replace(
        base,
        modules=Layout.read(ROOT / "layouts/six-axis.json").modules,
        rigid_tool=replace(base.rigid_tool, clock_quarters=1),
    )
    t = Twin(six)
    d = t.move([0.0] * 6, POSE)
    q = np.degrees(d.qpos).tolist()
    target = (t.load_point(d) * 1000 + np.array([2.0, 0.0, 0.0])).tolist()
    quat = np.empty(4)
    mujoco.mju_mat2Quat(quat, d.site("work_point").xmat.ravel())

    async def place(s):
        return await operation(
            s,
            "move_working_point",
            dict(position_mm=target, quaternion_wxyz=quat.tolist()),
        )

    cart = await run_arm(six, place, twin=t, initial_positions=q)
    cart["requested_mm"] = target
    cart["error_mm"] = float(np.linalg.norm(np.asarray(target) - cart["work_point_mm"]))
    assert cart["operation"]["state"] == "completed" and cart["error_mm"] < 0.25

    class ShiftedCandidate(Twin):
        def move(self, *args, **kwargs):
            result = super().move(*args, **kwargs)
            result.qpos[-1] += np.radians(0.8)
            mujoco.mj_forward(self.model, result)
            return result

    shifted = await run_arm(six, place, twin=ShiftedCandidate(six), initial_positions=q)
    assert (
        shifted["operation"]["state"] == "failed"
        and shifted["operation"]["effect"] == "none"
    )
    assert (
        shifted["after"] == shifted["before"]
        and "working point missed" in shifted["operation"]["error"]["message"]
    )
    (HERE / "results/transfer.json").write_text(
        json.dumps(
            dict(
                transfers=rows,
                loaded_move=checks,
                interference=collision,
                cartesian=cart,
                shifted_candidate=shifted,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    asyncio.run(verify())
