"""Exercise fitted CHD-25 hardware in simulation through the existing HMS endpoint."""

import asyncio
import json
import xml.etree.ElementTree as ET

import numpy as np
from joint_mount_chd25_layout import Fitted25, OUT
from mcp_trial import exercise, run_arm
from twin import Twin, build


def bearing_bounds(plant, d):
    """Assumed bearing midpoint and 10 N external force sphere at the tool."""
    z = d.xaxis
    p = d.xanchor + 0.0846 * z
    moment = np.cross(d.subtree_com[plant.output_ids] - p, plant.output_weights)
    tilt = moment - z * np.sum(moment * z, axis=1)[:, None]
    demand = np.linalg.norm(tilt, axis=1) + 10 * np.linalg.norm(
        plant.load_point(d) - p, axis=1
    )
    force = np.linalg.norm(plant.output_weights, axis=1) + 10
    return demand, force


class FittedPlant(Twin):
    continuous_torque_limit_nm = 126.0

    @classmethod
    def build_scene(cls, layout):
        xml, groups = build(layout)
        root = ET.fromstring(xml)
        for joint in root.findall(".//worldbody//joint"):
            joint.set("armature", "0.2")
        for motor in root.findall("actuator/motor"):
            motor.set(
                "ctrlrange",
                f"{-cls.continuous_torque_limit_nm} {cls.continuous_torque_limit_nm}",
            )
        return ET.tostring(root, encoding="unicode"), groups

    def __init__(self, layout):
        super().__init__(layout, tool_force_n=[-10, 0, 0], holding_force_radius_n=10)
        self.moment = 0.0
        self.force = 0.0
        self.effort = 0.0
        self.holding = 0.0
        self.ticks = 0
        assert np.allclose(self.model.actuator_ctrlrange, [-126, 126])

    def holding_demands(self, static, cable_reaction):
        # The fixed simulated force lies within the specified 10 N sphere.
        # Include its entire sphere only once when checking the twofold reserve.
        import mujoco

        jac = np.empty((3, self.model.nv))
        mujoco.mj_jac(
            self.model,
            static,
            jac,
            None,
            self.load_point(static),
            self.model.body("flange").id,
        )
        return np.abs(static.qfrc_bias - cable_reaction) + 10 * np.linalg.norm(
            jac, axis=0
        )

    def check_bearings(self, d):
        demand, force = bearing_bounds(self, d)
        if demand.max() > 100 or force.max() > 1000:
            raise ValueError(
                f"fitted test envelope exceeded ({demand.max():.3f} Nm, {force.max():.3f} N)"
            )
        self.moment = max(self.moment, float(demand.max()))
        self.force = max(self.force, float(force.max()))

    def check_holding_demands(self, demands):
        super().check_holding_demands(demands)
        self.holding = max(self.holding, float(max(demands)))

    def screen(self, d, static):
        super().screen(d, static)
        self.ticks += 1
        self.effort = max(self.effort, float(max(abs(d.ctrl))))


def plan_reach(layout, start):
    import mujoco
    from joint_mount_chd25_clocks import samples
    from twin import CLEARANCE_M

    plant = FittedPlant(layout)
    state = mujoco.MjData(plant.model)

    def limits(q):
        state.qpos[:] = np.radians(q)
        mujoco.mj_forward(plant.model, state)
        moment, force = bearing_bounds(plant, state)
        return (
            plant.clearance(state),
            max(plant.holding_demands(state, 0)),
            max(moment),
            max(force),
        )

    def passed(values):
        gap, shaft, tilt, force = values
        return gap >= CLEARANCE_M and shaft <= 63 and tilt <= 100 and force <= 1000

    eligible = []
    for q in samples(8, 714):
        if passed(limits(q)):
            reach = 1000 * np.linalg.norm(plant.load_point(state)[:2])
            eligible.append((float(reach), q))
    candidates = []
    for reach, q in sorted(eligible, key=lambda v: -v[0]):
        if candidates and reach > candidates[0]["reach_mm"] - 50:
            continue
        n = int(np.ceil(np.abs(q - start).max())) + 1
        values = np.array([limits(p) for p in np.linspace(start, q, n)])
        if all(passed(v) for v in values):
            candidates.append(
                dict(
                    reach_mm=reach,
                    pose_deg=q.tolist(),
                    path_checks=n,
                    min_gap_mm=float(1000 * values[:, 0].min()),
                    peak_shaft_nm=float(values[:, 1].max()),
                    peak_tilt_nm=float(values[:, 2].max()),
                    peak_bearing_force_n=float(values[:, 3].max()),
                )
            )
        if len(candidates) == 2:
            break
    assert len(candidates) == 2
    return candidates


async def run(reclocked=False):
    layout = Fitted25.read(
        OUT / ("selected-clocks.json" if reclocked else "six-axis.json")
    )
    plant = FittedPlant(layout)
    worst = json.loads((OUT / "loads.json").read_bytes())["achieved_on_sample"][
        "upright_static"
    ]["pose_deg"]

    if reclocked:
        selection = json.loads((OUT / "clock-study.json").read_bytes())["validation"][
            "selected"
        ]
        worst = selection["peak_pose_deg"]

    async def trial(session):
        async def tool(name, **args):
            r = (await session.call_tool(name, args)).model_dump(by_alias=True)
            if r["isError"] and not (r["structuredContent"] or {}).get("operation"):
                raise RuntimeError(r["content"][0]["text"])
            return r["structuredContent"]

        device = (await tool("bhms_find"))["devices"][0]["deviceId"]

        async def pose():
            return (
                await tool("bhms_read", device_id=device, property="joint_positions")
            )["observation"]["value"]

        async def move(key, q, synchronized=False):
            op = (
                await tool(
                    "bhms_invoke",
                    device_id=device,
                    action="move_to",
                    arguments=dict(
                        configuration=layout.identity,
                        target=q,
                        synchronized=synchronized,
                    ),
                    operation_key=key,
                    wait_ms=5000,
                )
            )["operation"]
            if op["state"] in ("accepted", "running", "dispatching"):
                op = (
                    await tool(
                        "bhms_operation", operation_id=op["operationId"], wait_ms=15000
                    )
                )["operation"]
            return op

        baseline_refusal = None
        if reclocked:
            home = await pose()
            baseline_refusal = await move("original-approach", [6, -7, 10, 8, -9, 15])
            assert (
                baseline_refusal["state"] == "failed"
                and baseline_refusal["error"]["mayHaveActed"] is False
            )
            assert (
                await pose() == home
                and "settle" in baseline_refusal["error"]["message"]
            )
            (OUT / "reclocked-settling-failure.json").write_text(
                json.dumps(baseline_refusal, indent=2) + "\n"
            )
        result = await exercise(session, synchronized=reclocked)
        target = (
            (np.array(worst) * 0.3).tolist()
            if not reclocked
            else (np.array(selection["reach_pose_deg"]) * 0.45).tolist()
        )
        bearing_refusal = None
        reroute = None
        if reclocked:
            prior = await pose()
            bearing_refusal = await move(
                "bearing-limited-reach", target, synchronized=True
            )
            assert (
                bearing_refusal["state"] == "failed"
                and bearing_refusal["error"]["mayHaveActed"] is False
            )
            assert (
                "fitted test envelope exceeded" in bearing_refusal["error"]["message"]
                and await pose() == prior
            )
            (OUT / "reclocked-bearing-refusal.json").write_text(
                json.dumps(bearing_refusal, indent=2) + "\n"
            )
            short = await move(
                "shortened-bearing-limited-reach",
                (np.array(selection["reach_pose_deg"]) * 0.2).tolist(),
                synchronized=True,
            )
            assert (
                short["state"] == "failed"
                and short["error"]["mayHaveActed"] is False
                and await pose() == prior
            )
            candidates = plan_reach(layout, np.asarray(prior))
            from ollama_decision import decide

            obs = dict(
                assembly=layout.identity,
                prior_refusal=bearing_refusal["error"]["message"],
                routes={"B": candidates[1], "C": candidates[0]},
            )
            trace = []
            prompt = (
                "Position the six-axis arm for the farthest horizontal inspection point available. Choose the candidate with greater measured horizontal reach that meets 3 mm clearance, 63 Nm shaft torque, 100 Nm bearing moment and 1000 N bearing force throughout the sampled route. Hold if neither fits. The HMS endpoint verifies the whole movement independently. "
                + json.dumps(obs)
            )
            action = await decide(
                "qwen2.5vl:3b", prompt, ["B", "C", "hold"], trace, record_identity=True
            )
            reroute = dict(
                start_deg=prior,
                shortened_refusal=short,
                routes=obs["routes"],
                provider=trace,
                action=action,
            )
            (OUT / "reclocked-reroute.json").write_text(
                json.dumps(reroute, indent=2) + "\n"
            )
            if action == "hold":
                return dict(
                    approach=result,
                    agent_hold=reroute,
                    remaining_angles_deg=await pose(),
                )
            target = obs["routes"][action]["pose_deg"]
        supported = await move("loaded-pose", target, synchronized=reclocked)
        assert supported["state"] == "completed" and supported["leaseId"], supported
        before = await pose()
        assert np.max(np.abs(np.array(before) - target)) < 0.1
        metrics = dict(
            ticks=plant.ticks,
            max_actuator_nm=plant.effort,
            max_static_holding_bound_nm=plant.holding,
            max_bearing_tilt_bound_nm=plant.moment,
            max_bearing_force_bound_n=plant.force,
        )
        refused = await move("high-load-pose", worst, synchronized=reclocked)
        after = await pose()
        assert (
            refused["state"] == "failed" and refused["leaseId"] and before == after
        ), refused
        assert refused["error"]["mayHaveActed"] is False
        return dict(
            approach=result,
            original_settling_refusal=baseline_refusal,
            bearing_limited_reach=bearing_refusal,
            reroute=reroute,
            loaded_move=supported,
            admitted_metrics=metrics,
            challenge=refused,
            remaining_angles_deg=after,
            force_n=plant.tool_force_n.tolist(),
            holding_radius_n=10,
            model_continuous_nm=126,
            holding_limit_nm=63,
            bearing_rig_limit_nm=100,
            assumed_armature_kgm2=0.2,
        )

    result = await run_arm(layout, trial, twin=plant)
    (OUT / ("reclocked-mcp.json" if reclocked else "six-axis-mcp.json")).write_text(
        json.dumps(result, indent=2) + "\n"
    )


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--reclocked", action="store_true")
    asyncio.run(run(cli.parse_args().reclocked))
