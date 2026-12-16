"""Test delivery deadlines against a leased six-axis CHD-25 move on the real HMS transport."""

import asyncio

import numpy as np
from joint_mount_chd25_mcp import FittedPlant
from joint_mount_chd25_layout import Fitted25, OUT as FIT
from joint_mount_chd_reference_bus import Timing, ReferenceBus
from joint_mount_chd_reference_trial import OUT
from joint_mount_chd_tilt_bench import write_json
from mcp_trial import run_arm


async def run(timing, expected_reason):
    layout = Fitted25.read(FIT / "six-axis.json")
    plant = FittedPlant(layout)
    bus = ReferenceBus(timing)
    plant.reference_transport = bus

    async def trial(session):
        async def call(tool, **args):
            res = (await session.call_tool(tool, args)).model_dump(by_alias=True)
            data = res.get("structuredContent") or {}
            if res["isError"] and "operation" not in data:
                raise RuntimeError(res["content"][0]["text"])
            return data

        device = (await call("bhms_find"))["devices"][0]["deviceId"]

        async def pose():
            return (
                await call(
                    "bhms_read",
                    device_id=device,
                    property="joint_positions",
                    fresh=True,
                )
            )["observation"]["value"]

        before = await pose()
        request = dict(
            configuration=layout.identity,
            target=[6, -7, 10, 8, -9, 15],
            synchronized=True,
        )
        op = (
            await call(
                "bhms_invoke",
                device_id=device,
                action="move_to",
                arguments=request,
                operation_key="timed-joint-approach",
                wait_ms=5000,
            )
        )["operation"]
        if op["state"] in ("accepted", "dispatching", "running"):
            op = (
                await call(
                    "bhms_operation", operation_id=op["operationId"], wait_ms=10000
                )
            )["operation"]
        after = await pose()
        assert op["leaseId"]
        if expected_reason:
            assert (
                op["state"] == "failed"
                and op["error"]["message"] == expected_reason
                and op["error"]["mayHaveActed"] is False
            )
            assert op["effect"] == "none" and before == after and not bus.segments
        else:
            assert op["state"] == "completed" and len(bus.segments) == 1
            assert np.max(abs(np.array(after) - request["target"])) < 0.1
        return dict(
            request=request,
            operation=op,
            before=before,
            after=after,
            transport=bus.report(),
            peak_drive_nm=plant.effort,
            peak_bearing_bound_nm=plant.moment,
        )

    return await run_arm(layout, trial, twin=plant)


async def main():
    rows = []
    for c, why in [
        (
            Timing(rate_hz=500),
            "CAN command and feedback slots exceed the publication period",
        ),
        (Timing(), "time-tagged reference unavailable at execution"),
        (Timing(bitrate=1000000), None),
    ]:
        rows.append(await run(c, why))
    write_json(OUT / "six-axis-mcp.json", rows)


if __name__ == "__main__":
    asyncio.run(main())
