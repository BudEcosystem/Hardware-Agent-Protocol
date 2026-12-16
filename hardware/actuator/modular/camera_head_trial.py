"""Replay and independently inspect the compact camera head's loaded six-axis approach."""

import asyncio
import json

import numpy as np

from guided_camera_trial import TrajectoryRecorder
from kit import Layout, ROOT
from load_trial import loaded_motion
from mcp_trial import run_arm

DEST = ROOT / "generated/camera-head"


async def main():
    layout = Layout.read(ROOT / "layouts/guided-camera/six-axis-360-ace.json")
    old = json.loads((ROOT / "generated/guided-elbow/motion.json").read_text())["360"][
        "hms"
    ]
    receipt = await run_arm(
        layout,
        lambda session: loaded_motion(session, old["target_deg"]),
        tool_force_n=old["force_n"],
    )
    rec = TrajectoryRecorder(layout, old["force_n"])
    initial = receipt["start_deg"]
    d = rec.move(initial, receipt["target_deg"])
    assert np.allclose(np.degrees(d.qpos), receipt["observed_deg"], atol=1e-8, rtol=0)
    assert np.allclose(
        1000 * rec.load_point(d), receipt["measured_rigid_load_point_mm"]
    )
    body = rec.model.body("flange")
    assert np.allclose(body.mass, layout.payload_kg, rtol=1e-7)
    assert np.allclose(body.ipos, layout.head["properties"]["center_m"], atol=1e-11)
    tip = d.site("tcp")
    sensor = 1000 * d.site("sensor").xpos
    assert np.allclose(
        sensor,
        1000 * tip.xpos + tip.xmat.reshape(3, 3)[:, 2] * layout.head["sensor_z_mm"],
    )
    rec.move(receipt["observed_deg"], initial)
    result = dict(
        hms=receipt,
        checked_states=rec.samples,
        min_gap_mm=rec.minimum_gap_mm,
        peak_cable_acceleration_deg_s2=rec.peak_accel,
        sensor_at_approach_mm=sensor.tolist(),
        tool_center_of_mass_mm=(1000 * body.ipos).tolist(),
        force_station_z_mm=layout.load_offset_mm,
    )
    (DEST / "compact-motion.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
