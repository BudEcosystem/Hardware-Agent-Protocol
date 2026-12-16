"""Static force capacity and incremental tool deflection at the commissioned arm poses."""

import argparse
import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from kit import CONTINUOUS_NM, EXITS, LIMIT_DEG, Layout, ROOT
from mcp_trial import run_arm
from twin import BEARING_EQUIVALENT_N, Twin


def twist(torque):
    """Signed, continuous catalog torque/wind-up law for FHA-17C with ratio >50."""
    t = np.abs(torque)
    return np.sign(torque) * (
        np.minimum(t, 7) / 13000
        + np.clip(t - 7, 0, 18) / 17000
        + np.maximum(t - 25, 0) / 25000
    )


def check_pose(layout, record):
    if layout.identity != record["layout_identity"]:
        raise ValueError("stiffness evidence belongs to another layout")
    q = record["joint_angles_deg"]
    frames, _ = layout.frames(q)
    actuators = [
        frame for (kind, _), frame in zip(layout.modules, frames) if kind == "joint"
    ]
    point_mm = np.array(record["load_point_mm"])
    sim = Twin(layout)
    d = sim.state(q)
    assert np.allclose(sim.load_point(d) * 1000, point_mm, atol=1e-6, rtol=0)
    # Columns of J are analytic pitch/yaw moment arms in mm. Verify by finite differencing the twin.
    J = np.column_stack(
        [np.cross(f[:3, 2], point_mm - (f @ EXITS["joint"])[:3, 3]) for f in actuators]
    )
    dq = 1e-5
    for i, direction in enumerate(np.eye(layout.axes)):
        plus = sim.state(q + np.degrees(dq) * direction)
        minus = sim.state(q - np.degrees(dq) * direction)
        assert np.allclose(
            1000 * (sim.load_point(plus) - sim.load_point(minus)) / (2 * dq),
            J[:, i],
            atol=2e-5,
            rtol=0,
        )
    gravity = -d.qfrc_bias
    moments = np.cross(
        d.subtree_com[sim.output_ids] - d.xpos[sim.output_ids], sim.output_weights
    )
    manual = np.array([f[:3, 2] @ m for f, m in zip(actuators, moments)])
    assert np.allclose(gravity, manual, atol=1e-8)
    # Linear change in bearing angle at its catalog center, 17 mm behind the motor face.
    bearing = np.zeros((3, 3))
    ktilt = 64 / np.deg2rad(1 / 60)
    for f in actuators:
        center = f[:3, 3] + 133 * f[:3, 2]
        for axis in f[:3, :2].T:
            arm = np.cross(axis, point_mm - center)
            bearing += np.outer(arm, arm) / (1000 * ktilt)
    passive = np.array(record["delta_xyz_mm_for_10n_world_xyz"]) / 10
    # Exact torque-only allowance for ANY world force direction at this fixed pose.
    length_m = np.linalg.norm(J, axis=0) * 0.001
    margins = CONTINUOUS_NM / 2 - np.abs(gravity)
    assert np.min(margins) >= 0
    active = np.flatnonzero(length_m > 1e-9)
    torque_limit = None
    if len(active):
        i = int(active[np.argmin(margins[active] / length_m[active])])
        sign = np.sign(gravity[i]) or 1.0
        direction = sign * J[:, i] / (1000 * length_m[i])
        limit = float(margins[i] / length_m[i])
        assert np.isclose(
            abs(gravity[i] + (J.T @ (limit * direction))[i] / 1000), CONTINUOUS_NM / 2
        )
        torque_limit = dict(
            newtons=limit, axis_from_base=i + 1, unit_force_xyz=direction.tolist()
        )
    directions = {
        "x": [1, 0, 0],
        "y": [0, 1, 0],
        "z": [0, 0, 1],
        "reference": record["joint_model"]["combined_peak_direction_xyz"],
    }
    loads = []
    for name, axis in directions.items():
        for sign in (-1, 1):
            force = 10 * sign * np.array(axis)
            loaded = Twin(layout, tool_force_n=force)
            state = loaded.state(q)
            torsion = loaded.applied_tool_torque(state)
            assert np.allclose(torsion, J.T @ force / 1000, atol=1e-8)
            total = gravity + torsion
            gear_delta = J @ (twist(total) - twist(gravity))
            delta = (passive + bearing) @ force + gear_delta
            try:
                loaded.screen(state, loaded.state(q))
                refusal = None
            except ValueError as exc:
                refusal = str(exc)
            loads.append(
                dict(
                    direction=name,
                    force_n=force.tolist(),
                    total_external_axis_torque_nm=total.tolist(),
                    delta_gear_mm=gear_delta.tolist(),
                    delta_tool_mm=delta.tolist(),
                    delta_magnitude_mm=float(np.linalg.norm(delta)),
                    crosses_catalog_breakpoint=bool(
                        np.any((np.abs(gravity) <= 7) != (np.abs(total) <= 7))
                        or np.any((np.abs(gravity) <= 25) != (np.abs(total) <= 25))
                    ),
                    refusal=refusal,
                )
            )
    return dict(
        assembly=layout.identity,
        joint_deg=q,
        gravity_external_axis_torque_nm=gravity.tolist(),
        gear_only_gravity_offset_mm=(J @ twist(gravity)).tolist(),
        torque_only_any_direction_limit=torque_limit,
        loads=loads,
    )


async def loaded_motion(session, target=None, *, expect_refusal=False, refusal_reason="2x design allowance"):
    async def call(tool, **args):
        r = (await session.call_tool(tool, args)).model_dump(by_alias=True)
        if r.get("isError") and not (
            tool in ("bhms_invoke", "bhms_operation")
            and "operation" in (r.get("structuredContent") or {})
        ):
            raise AssertionError(r["content"])
        return r["structuredContent"]

    dev = (await call("bhms_find"))["devices"][0]["deviceId"]
    await call("bhms_describe", device_id=dev)

    async def read(prop):
        return (await call("bhms_read", device_id=dev, property=prop, fresh=True))[
            "observation"
        ]["value"]

    async def move(key, angles):
        result = await call(
            "bhms_invoke",
            device_id=dev,
            action="move_to",
            operation_key=key,
            arguments=dict(configuration=assembly, target=angles),
            wait_ms=5000,
        )
        op = result["operation"]
        while op["state"] in ("dispatching", "running", "accepted"):
            op = (
                await call(
                    "bhms_operation", operation_id=op["operationId"], wait_ms=5000
                )
            )["operation"]
        return op

    assembly = await read("assembly")
    force = await read("applied_world_force_n")
    before = await read("joint_positions")
    q = [6, -7, 10, 8, -9, 15] if target is None else target
    op = await move("loaded-approach", q)
    after = await read("joint_positions")
    xyz = await read("load_point_mm")
    if expect_refusal:
        assert op["state"] == "failed" and op["effect"] == "none" and after == before
        assert refusal_reason in op["error"]["message"]
        returned = None
    else:
        assert op["state"] == "completed" and np.max(np.abs(np.array(after) - q)) < 0.1, op
        returned = await move("loaded-return", before)
        assert (
            returned["state"] == "completed"
            and max(abs(x) for x in await read("joint_positions")) < 0.1
        )
    assert op["leaseId"]
    return dict(
        force_n=force,
        assembly=assembly,
        start_deg=before,
        target_deg=q,
        operation=op,
        observed_deg=after,
        measured_rigid_load_point_mm=xyz,
        return_operation=returned,
    )


class ForceEnvelope(Twin):
    """Screen static force and bearing reserves along the simulated rigid-body trajectory."""

    radius = 10.0

    def reset_counts(self):
        self.checked = 0
        self.worst_torque = 0.0

    def screen(self, d, static):
        super().screen(d, static)
        axis = static.xmat[self.output_ids].reshape(-1, 3, 3)[:, :, 2]
        bearings = static.xpos[self.output_ids] + 0.133 * axis
        r = self.load_point(static) - bearings
        torque = np.abs(static.qfrc_bias) + self.radius * np.linalg.norm(
            np.cross(axis, r), axis=1
        )
        if np.max(torque) > CONTINUOUS_NM / 2:
            raise ValueError("10 N direction-independent holding allowance exhausted")
        # Conservative simultaneous bounds for the catalog bearing calculation.
        axial_g = np.sum(self.output_weights * axis, axis=1)
        radial = (
            np.linalg.norm(self.output_weights - axial_g[:, None] * axis, axis=1)
            + self.radius
        )
        axial = np.abs(axial_g) + self.radius
        grav_m = np.cross(
            static.subtree_com[self.output_ids] - bearings, self.output_weights
        )
        tilt = np.linalg.norm(
            grav_m - (grav_m * axis).sum(axis=1)[:, None] * axis, axis=1
        ) + self.radius * np.linalg.norm(r, axis=1)
        transverse = radial + 2 * tilt / 0.077
        eq = np.where(
            axial <= 1.5 * transverse,
            transverse + 0.45 * axial,
            0.67 * (transverse + axial),
        )
        if np.any(
            (eq > BEARING_EQUIVALENT_N)
            | (tilt > 188)
            | (axial > 4180)
            | (radial > 2801)
        ):
            raise ValueError("10 N direction-independent bearing allowance exhausted")
        self.checked += 1
        self.worst_torque = max(self.worst_torque, float(np.max(torque)))


async def select_loaded_trip(layout):
    sim = ForceEnvelope(layout)
    home = np.zeros(layout.axes)
    static = sim.state(home)
    origin = static.site("tcp").xpos.copy()
    candidates = []
    reasons = Counter()
    sim.reset_counts()
    for q in np.random.default_rng(20261201).uniform(
        -LIMIT_DEG, LIMIT_DEG, (2048, layout.axes)
    ):
        d = sim.state(q)
        try:
            sim.screen(d, static)
        except ValueError as exc:
            reasons[str(exc)] += 1
        else:
            candidates.append(
                (float(1000 * np.linalg.norm(d.site("tcp").xpos - origin)), q)
            )
    path_refusals = []
    for distance, q in sorted(candidates, key=lambda row: row[0], reverse=True):
        sim.reset_counts()
        try:
            arrival = sim.move(home, q)
            returned = sim.move(np.degrees(arrival.qpos), home)
        except ValueError as exc:
            path_refusals.append(dict(deg=q.tolist(), reason=str(exc)))
            continue
        assert np.max(np.abs(returned.qpos)) < np.deg2rad(0.1)
        # Select the constant force that consumes the most axial torque budget at this endpoint.
        state = sim.state(q)
        axes = state.xmat[sim.output_ids].reshape(-1, 3, 3)[:, :, 2]
        arms = np.cross(axes, sim.load_point(state) - state.xpos[sim.output_ids])
        i = np.argmax(abs(state.qfrc_bias) + sim.radius * np.linalg.norm(arms, axis=1))
        force = (
            -(np.sign(state.qfrc_bias[i]) or 1.0)
            * sim.radius
            * arms[i]
            / np.linalg.norm(arms[i])
        )

        async def trip(session):
            return await loaded_motion(session, target=q.tolist())

        actual = await run_arm(layout, trip, tool_force_n=force)
        return dict(
            seed=20261201,
            sampled=2048,
            eligible_endpoints=len(candidates),
            endpoint_refusals=dict(reasons),
            attempted_path_refusals=path_refusals,
            pose=q.tolist(),
            flange_displacement_mm=distance,
            measured_displacement_mm=float(
                1000 * np.linalg.norm(arrival.site("tcp").xpos - origin)
            ),
            accepted_round_trip_states=sim.checked,
            worst_any_direction_static_nm=sim.worst_torque,
            loaded_mcp=actual,
        )
    raise ValueError("no screened 10 N return trip")


async def main(out):
    inp = ROOT / "generated/stiffness.json"
    baseline = json.loads(inp.read_text())
    for name, digest in baseline["step_sha256"].items():
        assert (
            sha256((ROOT / "generated" / f"{name}.step").read_bytes()).hexdigest()
            == digest
        )
    poses = {
        key: check_pose(Layout.read(ROOT / "layouts" / (key + ".json")), record)
        for key, record in baseline["layouts"].items()
    }
    layout = Layout.read(ROOT / "layouts/six-axis.json")
    for i, r in enumerate(baseline["six_axis_round_trip_poses"], 1):
        poses[f"six-axis-trip-{i}"] = check_pose(layout, r)
    spindle = Twin(
        Layout.read(ROOT / "layouts/spindle.json"), tool_force_n=[0, 0, -5000]
    )
    d = spindle.state([0])
    assert abs(spindle.applied_tool_torque(d)[0]) < 1e-10
    try:
        spindle.screen(d, spindle.state([0]))
    except ValueError as exc:
        bearing_refusal = str(exc)
        assert "bearing" in bearing_refusal
    else:
        raise AssertionError("axial bearing overload accepted")
    trials = []
    for force in ([0, 10, 0], [0, 20, 0]):

        async def trial(session):
            return await loaded_motion(session, expect_refusal=force[1] == 20)

        trials.append(await run_arm(layout, trial, tool_force_n=force))
    cut = {}
    for tag, force in (("gravity_only", None), ("with_10N", [0, 10, 0])):
        twin = Twin(layout, tool_force_n=force)
        cut[tag] = {
            str(braked): twin.cut([0] * 6, brake_available=braked)
            for braked in (True, False)
        }
    assert (
        cut["with_10N"]["False"]["max_drift_deg"]
        > cut["with_10N"]["True"]["max_drift_deg"]
        > cut["gravity_only"]["True"]["max_drift_deg"]
    )
    out.write_text(
        json.dumps(
            dict(
                stiffness_report_sha256=sha256(inp.read_bytes()).hexdigest(),
                poses=poses,
                selected_trip=await select_loaded_trip(layout),
                leased_trials=trials,
                axial_only_refusal=bearing_refusal,
                power_loss=cut,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    asyncio.run(main(p.parse_args().out))
