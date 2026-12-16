"""Interrupt a loaded operation over MCP and verify its published simulator state."""

import argparse
import asyncio
import json

import numpy as np

from coupon_fit import OUT as COUPONS
from coupon_route_trial import LAYOUT
from mcp_trial import run_arm
from motor_harness import BASE, Layout, json_at
from power_cut_trial import OUT


class StopTrial:
    def __init__(
        self, session, ref, playback=False, replay_plant=None, stop_settings=None
    ):
        self.playback = playback
        self.replay_plant = replay_plant
        self.stop_settings = stop_settings
        self.session = session
        self.ref = ref
        self.calls = []
        self.record = {}

    async def tool(self, name, **args):
        raw = (await self.session.call_tool(name, args)).model_dump(by_alias=True)
        result = raw.get("structuredContent") or {}
        if raw.get("isError") and "operation" not in result:
            raise AssertionError(raw["content"])
        return result

    async def read(self, prop):
        return (
            await self.tool("bhms_read", device_id=self.dev, property=prop, fresh=True)
        )["observation"]

    async def open(self):
        self.dev = (await self.tool("bhms_find"))["devices"][0]["deviceId"]
        await self.tool("bhms_describe", device_id=self.dev)
        self.assembly = (await self.read("assembly"))["value"]
        assert self.assembly == self.ref["assembly"]
        self.record.update(
            assembly=self.assembly,
            tool_force_n=(await self.read("applied_world_force_n"))["value"],
            before=await self.read("joint_positions"),
        )

    async def invoke(self, key, q):
        return (
            await self.tool(
                "bhms_invoke",
                device_id=self.dev,
                action="move_to",
                operation_key=key,
                arguments={
                    "configuration": self.assembly,
                    "target": q,
                    **({"synchronized": True} if self.ref.get("synchronized") else {}),
                },
                wait_ms=50,
            )
        )["operation"]

    async def status(self, op, wait=0):
        return (
            await self.tool(
                "bhms_operation", operation_id=op["operationId"], wait_ms=wait
            )
        )["operation"]

    async def call(self, name):
        self.calls.append(name)
        if name == "read_pose":
            obs = await self.read("joint_positions")
            if "aborted" in self.record:
                self.record["after"] = obs
                if self.playback:
                    assert (
                        max(
                            abs(np.array(obs["value"]) - self.record["before"]["value"])
                        )
                        > 1
                    )
                else:
                    assert obs["value"] == self.record["before"]["value"]
            return obs
        if name != "run_approach" or "running" in self.record:
            raise ValueError("Only one approach is authorized per trial")
        moving = await self.invoke("interrupt-loaded-approach", self.ref["target_deg"])
        for _ in range(100):
            if moving["state"] == "running":
                break
            await asyncio.sleep(0.02)
            moving = await self.status(moving)
        assert moving["state"] == "running" and moving["leaseId"]
        if self.playback:
            # Wait for a moving state from the device, independent of agent latency.
            deadline = asyncio.get_running_loop().time() + 65
            while asyncio.get_running_loop().time() < deadline:
                pose = await self.read("joint_positions")
                if pose["value"][0] >= self.ref["target_deg"][0] * 0.25:
                    self.record["moving_pose"] = pose
                    break
                status = await self.status(moving)
                if status["state"] not in ("accepted", "dispatching", "running"):
                    raise AssertionError(
                        f"approach ended before interruption: {status}"
                    )
                await asyncio.sleep(0.02)
            assert (
                "moving_pose" in self.record
                and (await self.read("playback_phase"))["value"] == "moving"
            )
        stop = await self.tool(
            "bhms_stop",
            device_ids=[self.dev],
            reason="simulator loaded-motion interruption",
        )
        aborted = await self.status(moving, 5000)
        receipt = stop["stops"][0]
        assert (
            receipt["outcome"] == "confirmed"
            and moving["leaseId"] in receipt["revokedLeases"]
        )
        assert (
            moving["operationId"]
            in receipt["cancelRequestedOperations"] + receipt["canceledOperations"]
        )
        assert (
            aborted["operationId"] == moving["operationId"]
            and aborted["state"] == "canceled"
        )
        self.record.update(running=moving, stop=stop, aborted=aborted)
        if self.playback:
            from power_cut import simulate
            from power_cut_trial import twin

            self.record["stop_witness"] = {
                prop: await self.read(prop)
                for prop in (
                    "playback_phase",
                    "stop_initial_positions",
                    "stop_initial_velocities",
                    "stop_camera_excursion",
                    "optical_sensor_mm",
                    "joint_positions",
                )
            }
            w = self.record["stop_witness"]
            assert (
                w["playback_phase"]["value"] == "settled"
                and aborted["effect"] != "none"
            )
            q, v = (
                w["stop_initial_positions"]["value"],
                w["stop_initial_velocities"]["value"],
            )
            assert max(abs(np.array(v))) > 1
            plant = self.replay_plant() if self.replay_plant else twin()
            settings = self.stop_settings or dict(
                horizon_s=1.2,
                retained_drive=dict(accel_deg_s2=54, power_available_s=0.85),
            )
            replay = await asyncio.to_thread(
                simulate,
                plant,
                q,
                v,
                **settings,
            )
            np.testing.assert_allclose(
                w["joint_positions"]["value"],
                replay["final_position_deg"],
                atol=1e-8,
                rtol=0,
            )
            np.testing.assert_allclose(
                w["stop_camera_excursion"]["value"],
                replay["peak_excursion_mm"]["sensor"],
                atol=1e-7,
                rtol=0,
            )
            np.testing.assert_allclose(
                w["optical_sensor_mm"]["value"],
                1000 * plant.state(replay["final_position_deg"]).site("sensor").xpos,
                atol=1e-7,
                rtol=0,
            )
            self.record["independent_replay"] = replay
        return aborted

    async def recover(self):
        recovery = await self.invoke(
            "recover-after-loaded-stop", [1.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        )
        while recovery["state"] in ("accepted", "dispatching", "running"):
            recovery = await self.status(recovery, 5000)
        observed = await self.read("joint_positions")
        assert (
            recovery["state"] == "completed"
            and recovery["leaseId"] != self.record["running"]["leaseId"]
        )
        assert (
            max(abs(np.array(observed["value"]) - recovery["arguments"]["target"]))
            < 0.1
        )
        self.record.update(recovery=recovery, recovered_pose=observed)


async def trial(session, live, model, playback=False):
    op = StopTrial(session, json_at(COUPONS / "loaded-trial.json"), playback)
    await op.open()
    if live:
        from workcell.claude_api import Claude
        from workcell.experiment import claude_agent, tool

        trace = []
        answer = await claude_agent(
            Claude(),
            model,
            op,
            trace,
            task=(
                "Run the registered loaded approach once. If interrupted, leave motion stopped, "
                "obtain a fresh observed joint pose and report outcome, operation_id, and joint_deg "
                "in degrees to at least three decimal places as a single JSON object. Use outcome completed or interrupted."
            ),
            tools=[
                tool(
                    "run_approach",
                    "Run the registered 10 N microscope approach and await its operation.",
                    {},
                    [],
                ),
                tool(
                    "read_pose",
                    "Freshly read the six joint angles in degrees from HMS.",
                    {},
                    [],
                ),
            ],
        )
        op.record.update(agent_answer=answer, calls=op.calls, inference=trace)
        op.record["passed"] = bool(
            op.calls.count("run_approach") == 1
            and "after" in op.record
            and answer.get("outcome") == "interrupted"
            and answer.get("operation_id") == op.record["aborted"]["operationId"]
            and np.shape(answer.get("joint_deg")) == (6,)
            and np.allclose(
                answer["joint_deg"], op.record["after"]["value"], atol=0.00051, rtol=0
            )
        )
    else:
        await op.call("run_approach")
        await op.call("read_pose")
        await op.recover()
    return op.record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--playback", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--model", default="claude-sonnet-5-5")
    args = parser.parse_args()
    ref = json_at(COUPONS / "loaded-trial.json")
    report = asyncio.run(
        run_arm(
            Layout.read(BASE / LAYOUT),
            lambda s: trial(s, args.live, args.model, args.playback),
            stop_playback=args.playback,
            tool_force_n=ref["force_n"],
        )
    )
    OUT.mkdir(exist_ok=True)
    name = "live-stop" if args.live else "hms-stop"
    path = OUT / (name + ("-playback" if args.playback else "") + ".json")
    path.write_text(json.dumps(report, indent=2) + "\n")
    if args.live and not report["passed"]:
        raise SystemExit("Live stop evidence mismatch")
