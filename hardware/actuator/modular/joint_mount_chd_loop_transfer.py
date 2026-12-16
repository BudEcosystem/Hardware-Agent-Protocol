"""Issue the same alternate transfer through HMS at the two root cable settings."""

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import numpy as np
from joint_mount_chd_loop_microscope import (
    ElasticMount,
    LAYOUT,
    WiredLayout,
    acceptance,
)
from joint_mount_chd_mount_trial import SixJointPlant
from mcp_trial import run_arm

TARGET = [-55, 0, 0, 0]


async def trial(neutral):
    mounting = ElasticMount(2, 170, branch_k_nm_rad=1.2, root_neutral_deg=neutral)

    class Layout(WiredLayout):
        @property
        def identity(self):
            settings = json.dumps(
                [super().identity, 1.2, neutral, 2, 170, 10, [25, 50]]
            )
            return sha256(settings.encode()).hexdigest()

    class Plant(SixJointPlant):
        def build_scene(self, layout):
            xml, groups = super().build_scene(layout)
            return mounting.mass_scene(xml, layout), groups

        def holding_demands(self, static, reaction):
            return mounting.demands(self, static, reaction)

    layout = Layout.read(LAYOUT)
    plant = Plant(layout)
    mounting.configure(plant)

    async def exercise(session):
        async def call(tool, **kwargs):
            result = (await session.call_tool(tool, kwargs)).model_dump(by_alias=True)
            data = result["structuredContent"]
            if result.get("isError") and "operation" not in data:
                raise RuntimeError(str(result["content"]))
            return data

        device = (await call("bhms_find"))["devices"][0]["deviceId"]

        async def position():
            return (
                await call(
                    "bhms_read",
                    device_id=device,
                    property="joint_positions",
                    fresh=True,
                )
            )["observation"]

        initial = await position()
        op = (
            await call(
                "bhms_invoke",
                device_id=device,
                action="move_to",
                arguments=dict(
                    configuration=layout.identity, target=TARGET, synchronized=True
                ),
                operation_key="negative-side-transfer",
                wait_ms=5000,
            )
        )["operation"]
        if op["state"] in ("accepted", "running", "dispatching"):
            op = (
                await call(
                    "bhms_operation", operation_id=op["operationId"], wait_ms=15000
                )
            )["operation"]
        final = await position()
        assert (
            op["leaseId"]
            and initial["value"] == [0] * 4
            and final["epoch"] == initial["epoch"]
        )
        if neutral:
            assert (
                op["state"] == "failed"
                and op["effect"] == "none"
                and not op["error"]["mayHaveActed"]
            )
            assert final["value"] == initial["value"] and mounting.refusal["nm"] > 14
        else:
            assert op["state"] == "completed" and mounting.peak["nm"] < 14
            np.testing.assert_allclose(final["value"], TARGET, atol=0.01, rtol=0)
        return dict(
            neutral_deg=neutral,
            assembly=layout.identity,
            initial=initial,
            operation=op,
            final=final,
            target_deg=TARGET,
            peak=mounting.peak,
            refusal=mounting.refusal,
        )

    return await run_arm(layout, exercise, twin=plant, initial_positions=[0] * 4)


async def run(out):
    out.mkdir(parents=True, exist_ok=False)
    for angle in (0, 15):
        acceptance.save(out / f"neutral-{angle}.json", await trial(angle))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    asyncio.run(run(p.parse_args().output))
