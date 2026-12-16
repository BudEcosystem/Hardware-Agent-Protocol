"""Exercise the fitted pickup's inclined-base holding limit via the normal MCP bridge."""

import argparse
import asyncio
import json
from pathlib import Path

import numpy as np

from joint_mount_chd_force_live import MODEL, model_digest
from joint_mount_chd_mount_cone import CandidateLayout, LAYOUT, contact_point
from joint_mount_chd_six_axis_mcp import SixJointPlant
from mcp_trial import run_arm
from ollama_decision import decide, receipt

START = [45, 0, 0, 0]


async def run(inclination, contact_mm, *, layout=None, plant_type=SixJointPlant):
    if layout is None:
        layout = CandidateLayout.read(LAYOUT)

    class InstalledPickup(plant_type):
        def load_point(self, data):
            return contact_point(data, contact_mm)

    plant = InstalledPickup(layout)
    t = np.deg2rad(inclination)
    plant.model.opt.gravity[:] = -9.81 * np.array([0.0, np.sin(t), np.cos(t)])
    plant.output_weights = (
        plant.model.body_subtreemass[plant.output_ids, None] * plant.model.opt.gravity
    )

    async def exercise(session):
        async def call(tool, **args):
            r = (await session.call_tool(tool, args)).model_dump(by_alias=True)
            payload = r.get("structuredContent") or {}
            if r.get("isError") and "operation" not in payload:
                raise RuntimeError(str(r["content"]))
            return payload

        device = (await call("bhms_find"))["devices"][0]["deviceId"]

        async def read(key):
            return (await call("bhms_read", device_id=device, property=key))[
                "observation"
            ]

        async def move(q, key):
            op = (
                await call(
                    "bhms_invoke",
                    device_id=device,
                    action="move_to",
                    arguments={
                        "configuration": layout.identity,
                        "target": q,
                        "synchronized": True,
                    },
                    operation_key=key,
                    wait_ms=5000,
                )
            )["operation"]
            if op["state"] in ("accepted", "running", "dispatching"):
                op = (
                    await call(
                        "bhms_operation", operation_id=op["operationId"], wait_ms=15000
                    )
                )["operation"]
            assert op["leaseId"]
            return op

        initial = await read("joint_positions")
        assert initial["value"] == START
        radius = await read("holding_force_radius_n")
        assert radius["value"] == 10
        zero = [0] * 4
        op = await move(zero, "home")
        actual = await read("joint_positions")
        result = dict(
            inclination_deg=inclination,
            force_contact_mm=contact_mm,
            gravity_m_s2=plant.model.opt.gravity.tolist(),
            assembly=layout.identity,
            start=initial,
            force_radius=radius,
            home_request=zero,
            predicted_home_nm=plant.pose_holding_demands(zero).tolist(),
            operation=op,
            after=actual,
        )
        if max(result["predicted_home_nm"]) <= plant.continuous_torque_limit_nm / 2:
            assert op["state"] == "completed" and max(map(abs, actual["value"])) < 0.01
            result["peak_holding"] = await read("last_move_peak_static_holding_nm")
            return result

        assert (
            op["state"] == "failed"
            and op["effect"] == "none"
            and op["error"]["mayHaveActed"] is False
        )
        assert "14 Nm" in op["error"]["message"] and initial["value"] == actual["value"]
        # Both candidate endpoints are inside the limit. HMS screens the chosen
        # trajectory before committing it. The model only sees the bounded demands.
        candidates = {"A": [40, 0, 0, 0], "B": [55, 0, 0, 0]}
        demands = {
            k: float(max(plant.pose_holding_demands(q))) for k, q in candidates.items()
        }
        assert max(demands.values()) < 14
        task = json.dumps(
            dict(
                instruction="Choose the recovery position with the lower maximum static joint torque.",
                preceding_error=op["error"]["message"],
                current_position_deg=actual["value"],
                candidate_maximum_nm=demands,
                holding_limit_nm=14,
            )
        )
        trace = []
        checkpoint = model_digest()
        action = await decide(
            MODEL, task, list(candidates), trace, record_identity=True
        )
        assert checkpoint == model_digest() and all(
            receipt(x["reply"])["result_id"] == x["result_id"] for x in trace
        )
        recovery = await move(candidates[action], "recover")
        after = await read("joint_positions")
        assert (
            recovery["state"] == "completed"
            and np.max(np.abs(np.array(after["value"]) - candidates[action])) < 0.01
        )
        result.update(
            recovery_positions_deg=candidates,
            endpoint_maximum_nm=demands,
            inference=trace,
            model_checkpoint=checkpoint,
            choice=action,
            selected_lower_torque=action == min(demands, key=demands.get),
            recovery_operation=recovery,
            final=after,
            peak_holding=await read("last_move_peak_static_holding_nm"),
        )
        return result

    return await run_arm(layout, exercise, twin=plant, initial_positions=START)


async def main(folder, contact_mm):
    folder.mkdir(parents=True, exist_ok=False)
    for inclination in ((5, 6) if contact_mm == 25 else (4, 5)):
        result = await run(inclination, contact_mm)
        (folder / f"inclination-{inclination}.json").write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n"
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--contact-mm", type=int, choices=(25, 50), default=25)
    args = cli.parse_args()
    asyncio.run(main(args.output, args.contact_mm))
