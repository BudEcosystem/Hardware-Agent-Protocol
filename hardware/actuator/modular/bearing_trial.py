"""Check rearranged arm bearings against body-by-body statics and leased MCP moves."""

import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path

import numpy as np

from kit import Layout, ROOT
from mcp_trial import run_arm
from twin import BEARING_EQUIVALENT_N, Twin


def directions():
    k = np.arange(2048)
    z = 1 - 2 * (k + 0.5) / len(k)
    angle = k * np.pi * (3 - np.sqrt(5))
    xy = np.sqrt(1 - z * z)
    return np.vstack(
        (
            np.zeros(3),
            np.eye(3),
            -np.eye(3),
            np.column_stack((xy * np.cos(angle), xy * np.sin(angle), z)),
        )
    )


def body_loads(arm, pose, perturbations):
    """Sum individual downstream body weights about the kinematic bearing centers."""
    layout = arm.layout
    data = arm.state(pose)
    frames, flange = layout.frames(pose)
    work = (flange[:3, 3] + flange[:3, :3] @ layout.work_point_mm) / 1000
    force = arm.tool_force_n + perturbations
    body_forces = arm.model.body_mass[:, None] * arm.model.opt.gravity
    result = []
    for index, ((part, _), frame) in enumerate(
        zip(layout.modules, frames, strict=True)
    ):
        if part != "joint":
            continue
        root = arm.model.body(f"output{index}").id
        # The registered layouts have branches (including fixed harness carriers).
        # Keep just the bodies whose parent chain contains this output.
        members = []
        for body in range(root, arm.model.nbody):
            parent = body
            while parent > root:
                parent = arm.model.body_parentid[parent]
            if parent == root:
                members.append(body)
        axis = frame[:3, 2]
        center = frame[:3, 3] / 1000 + 0.133 * axis
        gravity_moment = np.cross(
            data.xipos[members] - center, body_forces[members]
        ).sum(axis=0)
        moment = gravity_moment + np.cross(work - center, force)
        total = body_forces[members].sum(axis=0) + force
        axial = total @ axis
        radial = np.linalg.norm(total - axial[:, None] * axis, axis=1)
        tilt = np.linalg.norm(moment - (moment @ axis)[:, None] * axis, axis=1)
        axial = np.abs(axial)
        combined = radial + 2 * tilt / 0.077
        equiv = np.where(
            axial <= 1.5 * combined, combined + 0.45 * axial, 0.67 * (combined + axial)
        )
        result.append(np.column_stack((axial, radial, tilt, equiv)))
    return np.array(result)


def check_pose(arm, pose, samples):
    bounds = np.array(arm.bearing_load_bounds(arm.state(pose))).T
    actual = body_loads(arm, pose, arm.holding_force_radius_n * samples)
    assert np.all(actual <= bounds[:, None, :] + 1e-8)
    return dict(
        pose_deg=pose,
        directions=len(samples),
        bounds=bounds.tolist(),
        largest_sample=actual.max(axis=1).tolist(),
    )


def rearrangements():
    rows = []
    for count in range(3):
        layout = Layout((("joint", 0),) + (("link", 0),) * count, 0.25, 70.0)
        arm = Twin(layout, holding_force_radius_n=450)
        pose = [0]
        row = check_pose(arm, pose, directions())
        row.update(
            straight_links=count,
            assembly=layout.identity,
            holding_nm=arm.pose_holding_demands(pose).tolist(),
            lateral_witness=body_loads(arm, pose, np.array([[450, 0, 0]]))[
                :, 0
            ].tolist(),
        )
        try:
            arm.screen(arm.held_state(pose), arm.state(pose))
        except ValueError as exc:
            assert count == 2 and "output bearing" in str(exc)
            row["admission"] = str(exc)
        else:
            assert count < 2
            row["admission"] = "pass"
        rows.append(row)
    return rows


def layout_survey():
    layouts = [
        (name, Layout.read(ROOT / "layouts" / f"{name}.json"))
        for name in ("spindle", "planar", "spatial", "six-axis")
    ]
    gauge = Layout.read(ROOT / "index_gauge/six-axis.json")
    for clock in range(4):
        layouts.append(
            (
                f"eccentric-tool-clock-{clock}",
                replace(
                    gauge, rigid_tool=replace(gauge.rigid_tool, clock_quarters=clock)
                ),
            )
        )
    samples = directions()
    records = {}
    for name, layout in layouts:
        arm = Twin(layout, tool_force_n=(12, -19, 7), holding_force_radius_n=11)
        nominal = Twin(layout, tool_force_n=(12, -19, 7))
        rows = []
        for pose in ([0] * layout.axes, [25, -35, 40, -5, -15, 50][: layout.axes]):
            rows.append(check_pose(arm, pose, samples))
            np.testing.assert_allclose(
                np.array(nominal.bearing_load_bounds(nominal.state(pose))).T,
                body_loads(nominal, pose, np.zeros((1, 3)))[:, 0],
                atol=1e-8,
                rtol=0,
            )
        records[name] = rows
    return records


async def sweep(model, axial_force, expected):
    from workcell.ollama_decision import decide

    layout = Layout.read(ROOT / "index_gauge/spindle.json")
    arm = Twin(layout, tool_force_n=(70, 0, axial_force), holding_force_radius_n=10)
    samples = directions()
    poses = [check_pose(arm, [q], samples) for q in (-60, 0, 60)]
    # A single concrete disturbance proves an actual load in the refused ball.
    member = body_loads(arm, [0], np.array([[4, 0, -9]]))[0, 0, 3]
    assert (member > BEARING_EQUIVALENT_N) == (expected == "failed")
    trace = []

    async def trial(session):
        async def call(name, **args):
            result = (await session.call_tool(name, args)).model_dump(by_alias=True)
            if result.get("isError"):
                op = (result.get("structuredContent") or {}).get("operation", {})
                assert (
                    name in {"bhms_invoke", "bhms_operation"}
                    and op.get("state") == "failed"
                ), result["content"]
            return result["structuredContent"]

        device = (await call("bhms_find"))["devices"][0]["deviceId"]
        await call("bhms_describe", device_id=device)

        async def read(prop):
            obs = (
                await call("bhms_read", device_id=device, property=prop, fresh=True)
            )["observation"]
            assert obs["quality"] == "valid"
            return obs["value"]

        assembly = await read("assembly")
        before = await read("joint_positions")
        bound = await read("bearing_equivalent_load_bound_n")
        assert assembly == layout.identity and before == [-60.0]
        np.testing.assert_allclose(bound, np.array(poses[0]["bounds"])[:, 3])
        action = await decide(
            model,
            f"Perform a simulated indexing sweep to +60 degrees. The arm is at {before} degrees. Its current static bearing bound is {bound} N against a {BEARING_EQUIVALENT_N:.2f} N limit. The arm preflights the entire requested trajectory. Select request_sweep if the current setup passes and let the controller check the path, otherwise hold.",
            ["request_sweep", "hold"],
            trace,
        )
        assert action == "request_sweep", trace
        op = (
            await call(
                "bhms_invoke",
                device_id=device,
                action="move_to",
                arguments=dict(configuration=assembly, target=[60]),
                operation_key="bearing-sweep",
                wait_ms=5000,
            )
        )["operation"]
        while op["state"] in ("dispatching", "running", "accepted"):
            op = (
                await call(
                    "bhms_operation", operation_id=op["operationId"], wait_ms=5000
                )
            )["operation"]
        after = await read("joint_positions")
        post_bound = await read("bearing_equivalent_load_bound_n")
        assert op["state"] == expected and op["leaseId"]
        if expected == "failed":
            assert after == before and op["error"]["mayHaveActed"] is False
            assert "output bearing" in op["error"]["message"]
        else:
            assert abs(after[0] - 60) < 0.1
        decision = await decide(
            model,
            f"The commanded position is +60 degrees. The HMS operation state is {op['state']}, its error is {op.get('error')}, and the measured position is {after}. Mark the sweep complete only on confirmed arrival following a completed operation. Otherwise hold.",
            ["complete", "hold"],
            trace,
        )
        assert decision == ("complete" if expected == "completed" else "hold")
        return dict(
            assembly=assembly,
            before_deg=before,
            after_deg=after,
            before_bound_n=bound,
            after_bound_n=post_bound,
            operation=op,
            review=decision,
        )

    record = await run_arm(layout, trial, twin=arm, initial_positions=[-60.0])
    return dict(
        nominal_n=arm.tool_force_n.tolist(),
        radius_n=10,
        poses=poses,
        center_member_equivalent_n=member,
        model_decisions=trace,
        **record,
    )


async def main(out, model):
    out.mkdir(exist_ok=False, parents=True)

    def save(name, data):
        (out / name).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")

    save("straight-links.json", rearrangements())
    save("layout-survey.json", layout_survey())
    for name, force, state in (
        ("pass", -870, "completed"),
        ("refused", -908, "failed"),
    ):
        save(f"{name}.json", await sweep(model, force, state))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--model", required=True)
    args = p.parse_args()
    asyncio.run(main(args.out, args.model))
