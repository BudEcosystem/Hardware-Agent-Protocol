"""Replay the historical 10 N approach through each commissioned cable installation."""

import asyncio
from dataclasses import replace
import json

import numpy as np

from camera_cable import GuidedCameraCable
from kit import Layout, ROOT
from load_trial import loaded_motion
from mcp_trial import run_arm
from twin import Twin

DEST = ROOT / "generated/guided-elbow"


class TrajectoryRecorder(Twin):
    def __init__(self, layout, force):
        super().__init__(layout, tool_force_n=force)
        self.samples = 0
        self.minimum_gap_mm = 100.0
        self.peak_deg = np.zeros(len(self.camera_cable.budgets))
        self.peak_accel = 0.0

    def clearance(self, d):
        distance = super().clearance(d)
        self.minimum_gap_mm = min(self.minimum_gap_mm, 1000 * distance)
        return distance

    def screen(self, d, static):
        super().screen(d, static)
        self.samples += 1
        twists = self.camera_cable.twists(np.degrees(d.qpos))
        self.peak_deg = np.maximum(self.peak_deg, np.abs(twists))
        self.peak_accel = max(
            self.peak_accel,
            max(abs(i) for i in self.camera_cable.twists(np.degrees(d.qacc))),
        )


async def main():
    reference = json.loads((ROOT / "generated/static-tool-loads.json").read_text())[
        "selected_trip"
    ]
    target = reference["pose"]
    force = reference["loaded_mcp"]["force_n"]
    results = {}
    for rate in (360, 270, 180):
        layout = Layout.read(ROOT / f"layouts/guided-camera/six-axis-{rate}.json")
        cable = GuidedCameraCable.for_layout(layout)
        sim = Twin(layout, tool_force_n=force)
        assert cable.lengths == (182, 192, 192, 192, 192, 182)

        async def trial(session):
            async def read(device, prop):
                r = (
                    await session.call_tool(
                        "bhms_read",
                        {"device_id": device, "property": prop, "fresh": True},
                    )
                ).structured_content
                return r["observation"]["value"]

            found = (await session.call_tool("bhms_find", {})).structured_content
            dev = found["devices"][0]["deviceId"]
            assert await read(dev, "cable_span_limits") == cable.budgets
            assert await read(dev, "cable_span_lengths") == list(cable.lengths)
            receipt = await loaded_motion(
                session,
                target,
                expect_refusal=rate != 360,
                refusal_reason="guided camera cable span",
            )
            twists = await read(dev, "cable_span_twists")
            assert max(map(abs, twists)) < 0.1
            return receipt

        receipt = await run_arm(layout, trial, tool_force_n=force)
        trace = None
        if rate == 360:
            rec = TrajectoryRecorder(layout, force)
            d = rec.move(receipt["start_deg"], target)
            assert np.allclose(
                np.degrees(d.qpos), receipt["observed_deg"], atol=1e-8, rtol=0
            )
            rec.move(receipt["observed_deg"], receipt["start_deg"])
            trace = dict(
                samples=rec.samples,
                min_collision_envelope_gap_mm=rec.minimum_gap_mm,
                peak_twist_by_span_deg=rec.peak_deg.tolist(),
                peak_normal_accel_deg_s2=rec.peak_accel,
            )
        results[str(rate)] = dict(
            trajectory=trace,
            lengths_mm=cable.lengths,
            budgets_deg=cable.budgets,
            hms=receipt,
            modeled_stop=sim.cut(receipt["observed_deg"], 15),
        )
    # Relocate an elbow and co-locate two joint axes. Cancellation is possible only within one span.
    grouped = replace(
        layout, modules=(("joint", 0), ("joint", 2), ("elbow", 1), ("joint", 3))
    )
    cable = GuidedCameraCable.for_layout(grouped)
    assert cable.twists([45, -45, 20]) == [0, 20]
    assert cable.twists([45, 20, -45]) == [65, -45]
    try:
        cable.check_angles([45, 20, -45])
    except ValueError as error:
        assert "span 1" in str(error)
    else:
        raise AssertionError("torsion canceled across a fixed elbow")
    (DEST / "motion.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
