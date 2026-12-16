"""Exercise a reconfigured six-axis CHD plant through the normal HMS/MCP motion bridge."""

import asyncio
import json
import xml.etree.ElementTree as ET

import numpy as np

from joint_mount_chd_arrangement_screen import DEST
from joint_mount_chd_layout import CandidateLayout
from joint_mount_chd_tilt_bench import write_json
from mcp_trial import exercise, run_arm
from twin import Twin, build, CONTINUOUS_NM


class SixJointPlant(Twin):
    @staticmethod
    def build_scene(layout):
        xml, groups = build(layout)
        config = layout.mount_properties["simulated_motor"]
        root = ET.fromstring(xml)
        for element in root.findall(".//worldbody//joint"):
            element.set("armature", str(config["armature_kgm2"]))
        assert config["drive_effort_cap_nm"] == CONTINUOUS_NM
        return ET.tostring(root, encoding="unicode"), groups

    def __init__(self, layout):
        super().__init__(layout, holding_force_radius_n=10)
        self.peak_ctrl_nm = np.zeros(layout.axes)
        self.bearing_moment = np.zeros(layout.axes)
        self.ticks = 0
        assert np.allclose(self.model.dof_armature, 0.2)

    def check_bearings(self, d):
        config = self.layout.mount_properties["simulated_motor"]
        z = d.xaxis
        centers = d.xanchor + config["bearing_z_mm"] * 0.001 * z
        moment = np.cross(d.subtree_com[self.output_ids] - centers, self.output_weights)
        transverse = moment - z * (moment * z).sum(axis=1)[:, None]
        bound = np.linalg.norm(
            transverse, axis=1
        ) + self.holding_force_radius_n * np.linalg.norm(
            self.load_point(d) - centers, axis=1
        )
        if np.any(bound > config["test_tilt_limit_nm"]) or np.any(
            np.linalg.norm(self.output_weights, axis=1) + self.holding_force_radius_n
            > config["test_static_force_limit_n"]
        ):
            raise ValueError(
                "candidate bearing load exceeds the simulated test envelope"
            )
        np.maximum(self.bearing_moment, bound, out=self.bearing_moment)

    def screen(self, d, static):
        super().screen(d, static)
        self.ticks += 1
        np.maximum(self.peak_ctrl_nm, np.abs(d.ctrl), out=self.peak_ctrl_nm)


async def run():
    layout = CandidateLayout.read(DEST / "six-axis.json")
    plant = SixJointPlant(layout)
    loads = json.loads((DEST / "arrangements.json").read_bytes())["six-axis"]

    async def trial(session):
        healthy = await exercise(session)

        async def call(name, **kw):
            r = (await session.call_tool(name, kw)).model_dump(by_alias=True)
            if r["isError"] and not (r.get("structuredContent") or {}).get("operation"):
                raise RuntimeError(r["content"][0]["text"])
            return r["structuredContent"]

        device = (await call("bhms_find"))["devices"][0]["deviceId"]

        async def read(k):
            return (await call("bhms_read", device_id=device, property=k))[
                "observation"
            ]["value"]

        pose = await read("joint_positions")
        supported = dict(
            ticks=plant.ticks,
            largest_drive_nm=plant.peak_ctrl_nm.tolist(),
            largest_bearing_bound_nm=plant.bearing_moment.tolist(),
            settled_angles=pose,
        )
        args = dict(
            configuration=layout.identity, target=loads["worst"]["upright"]["q_deg"]
        )
        op = (
            await call(
                "bhms_invoke",
                device_id=device,
                action="move_to",
                arguments=args,
                operation_key="full-range-witness",
                wait_ms=5000,
            )
        )["operation"]
        if op["state"] in ("accepted", "dispatching", "running"):
            op = (
                await call(
                    "bhms_operation", operation_id=op["operationId"], wait_ms=10000
                )
            )["operation"]
        assert (
            op["state"] == "failed"
            and op["leaseId"]
            and (await read("joint_positions")) == pose
        )
        return dict(
            healthy=healthy,
            supported=supported,
            challenge=op,
            challenged_q=args["target"],
            remaining_pose=pose,
        )

    result = await run_arm(layout, trial, twin=plant)
    write_json(DEST / "six-axis-mcp.json", result)


if __name__ == "__main__":
    asyncio.run(run())
