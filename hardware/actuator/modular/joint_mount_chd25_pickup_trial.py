"""Exercise the raised four-station layout through the standard HMS and MCP stack."""

import asyncio
from hashlib import sha256
import json
import numpy as np

from workcell.microscope_acceptance.acceptance import sources


async def run():
    sources()
    from joint_mount_chd25_pickup_rack import (
        DEST,
        Fitted25,
        PickupRack,
        evaluate,
        target,
    )
    from joint_mount_chd25_pickup_precision import Compliance
    from mcp_trial import run_arm
    from ollama_decision import decide
    from pickup_dimensions import STATIONS

    layout = Fitted25.read(DEST / "assembly.json")
    seats = evaluate()["stations"]
    records = {}
    for mounting in ["below", "overhead-script", "overhead-model"]:
        plant = PickupRack(layout, overhead=mounting.startswith("overhead"))
        model = Compliance(plant)
        evidence = {}
        for key, row in seats.items():
            q = row["pose_deg"]
            dist, a, b = plant.closest(plant.state(q))
            met = model.sample(q)
            evidence[key] = dict(
                target=q,
                gap_mm=1000 * dist,
                nearest=[a, b],
                torque_nm=met["holding_nm"],
                bearing_nm=met["bearing_nm"],
                lateral_10n_mm=10 * met["lateral_mm_per_n"],
            )

        async def trial(session):
            async def call(name, **kw):
                response = await session.call_tool(name, kw)
                if response.structured_content is None:
                    raise ValueError(str(response.content))
                return response.structured_content

            device = (await call("bhms_find"))["devices"][0]["deviceId"]

            async def pose():
                return (
                    await call(
                        "bhms_read", device_id=device, property="joint_positions"
                    )
                )["observation"]["value"]

            async def move(label, q):
                op = (
                    await call(
                        "bhms_invoke",
                        device_id=device,
                        action="move_to",
                        arguments=dict(
                            configuration=layout.identity, target=q, synchronized=True
                        ),
                        operation_key=f"{mounting}-{label}",
                        wait_ms=5000,
                    )
                )["operation"]
                while op["state"] in ("accepted", "dispatching", "running"):
                    op = (
                        await call(
                            "bhms_operation",
                            operation_id=op["operationId"],
                            wait_ms=15000,
                        )
                    )["operation"]
                assert op["leaseId"]
                return op

            trace = []
            actions = []
            left = list(STATIONS)
            while left:
                prompt = (
                    "Visit each remaining microscope station at its 25 mm withdrawn flange pose. Select the first listed remaining station with at least 3 mm clearance, holding demand at most 63 Nm and bearing moment at most 100 Nm. Select hold if none meets those criteria. "
                    + json.dumps(
                        [
                            dict(
                                station=k,
                                **{
                                    field: evidence[k][field]
                                    for field in ("gap_mm", "torque_nm", "bearing_nm")
                                },
                            )
                            for k in left
                        ]
                    )
                )
                key = (
                    left[0]
                    if mounting == "overhead-script"
                    else await decide(
                        "qwen2.5vl:3b",
                        prompt,
                        [*left, "hold"],
                        trace,
                        record_identity=True,
                    )
                )
                if key == "hold":
                    break
                start = await pose()
                op = await move(key, seats[key]["pose_deg"])
                finish = await pose()
                assert op["state"] == "completed"
                state = plant.state(finish)
                predicted = target(STATIONS[key], 25)
                actual = np.array(plant.load_point(state)) * 1000
                goal = predicted[:3, 3] + 50 * predicted[:3, 2]
                diff = np.linalg.norm(actual - goal)
                if diff > 0.25:
                    raise ValueError(f"standoff missed by {diff} mm")
                actions.append(
                    dict(
                        station=key,
                        start_deg=start,
                        operation=op,
                        final_deg=finish,
                        mouth_error_mm=diff,
                    )
                )
                left.remove(key)
            worst = max(r["lateral_10n_mm"] for r in evidence.values())
            prompt = f"The inspection requires lateral motion no greater than 0.25 mm at 10 N. The largest predicted lateral motion at the four standoffs is {worst:.4f} mm. Select park if this exceeds 0.25 mm. Otherwise select contact."
            choice = (
                "park"
                if mounting == "overhead-script" or left
                else await decide(
                    "qwen2.5vl:3b",
                    prompt,
                    ["park", "contact"],
                    trace,
                    record_identity=True,
                )
            )
            if choice != "park" or worst <= 0.25:
                raise ValueError(
                    "contact disposition did not match the measured envelope"
                )
            park = await move("park", [0.0] * 6)
            assert park["state"] == "completed"
            finish = await pose()
            assert np.max(np.abs(finish)) < 0.1
            return dict(
                visits=actions,
                stations_remaining=left,
                decision="hold" if left else choice,
                park=park,
                final_deg=finish,
                provider=trace,
                simulated_ticks=plant.ticks,
                peak_drive_nm=plant.effort,
                peak_holding_nm=plant.holding,
                peak_bearing_nm=plant.moment,
            )

        if mounting == "below":
            home = plant.state([0.0] * 6)
            gap, a, b = plant.closest(home)
            assert gap < 0.003
            try:
                await run_arm(layout, trial, twin=plant)
            except ValueError as e:
                if "clearance" not in str(e).lower():
                    raise
                result = dict(
                    status="enrollment refused",
                    reason=str(e),
                    home_gap_mm=gap * 1000,
                    pair=[a, b],
                )
            else:
                raise AssertionError("obstructed home was accepted")
        else:
            result = await run_arm(layout, trial, twin=plant)
        records[mounting] = dict(
            scene_sha256=sha256(plant.build_scene(layout)[0].encode()).hexdigest(),
            endpoint_model=layout.identity,
            standoffs=evidence,
            trial=result,
        )
        (DEST / "rack-trial.json").write_text(json.dumps(records, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(run())
