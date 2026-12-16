"""Replay the camera-head load challenge and measure what the fixed optical rack must accommodate."""

from dataclasses import replace
import json

import numpy as np
import mujoco

from motor_harness import (
    BASE,
    DEST,
    STARTS,
    Layout,
    carrier_frames,
    fixture_model,
    json_at,
    points,
)
from twin import Twin

OUT = DEST / "loaded-route"


class RecordedTwin(Twin):
    def screen(self, d, static):
        super().screen(d, static)
        self.joint_path.append(np.degrees(d.qpos).copy())


def baseline():
    optical = Layout.read(BASE / "six-axis-360-ace-rack-e.json")
    bare = replace(optical, motor_harness=None)
    source = json_at(DEST.parent / "camera-head/compact-motion.json")["hms"]
    assert bare.identity == source["assembly"]
    twin = RecordedTwin(bare, tool_force_n=source["force_n"])
    twin.joint_path = []
    q = np.array(source["start_deg"])
    legs = []
    for target, operation in (
        (source["target_deg"], source["operation"]),
        (source["start_deg"], source["return_operation"]),
    ):
        offset = len(twin.joint_path)
        q = np.degrees(twin.move(q, target).qpos)
        np.testing.assert_allclose(q, operation["result"], atol=1e-8, rtol=0)
        path = np.array(twin.joint_path[offset:])
        travel = np.r_[0, np.linalg.norm(np.diff(path, axis=0), axis=1).cumsum()]
        ids = np.searchsorted(travel, np.linspace(0, travel[-1], 25))
        legs.append(
            dict(
                states=len(path), settled_deg=q.tolist(), sampled_deg=path[ids].tolist()
            )
        )
    cfg = optical.harness
    samples = [q for leg in legs for q in leg["sampled_deg"]]
    frames = np.array([carrier_frames(optical, q, cfg["clocks"]) for q in samples])
    outlets = np.array([[points(f, STARTS) for f in pose] for pose in frames])
    anchor = np.array(cfg["anchors_mm"])
    reserve = np.array(cfg["lengths_mm"]) - np.linalg.norm(outlets - anchor, axis=-1)
    angle = np.degrees(
        np.arccos(
            np.clip(
                np.einsum("sij,ij->si", frames[:, :, :3, 1], frames[0, :, :3, 1]), -1, 1
            )
        )
    )
    peaks = {}
    for name, layout in (("bare", bare), ("installed_before_cable_reaction", optical)):
        model = Twin(layout, tool_force_n=source["force_n"])
        demand = []
        for q in samples:
            data = model.state(q)
            demand.append(data.qfrc_bias - model.applied_tool_torque(data))
        peaks[name] = np.max(np.abs(demand), axis=0).tolist()
    records = []
    for i in range(6):
        for k in range(2):
            records.append(
                dict(
                    lead=f"J{i + 1}-{('motor', 'feedback')[k]}",
                    free_length_mm=cfg["lengths_mm"][i][k],
                    minimum_chord_reserve_mm=reserve[:, i, k].min(),
                    maximum_outlet_displacement_mm=np.linalg.norm(
                        outlets[:, i, k] - outlets[0, i, k], axis=1
                    ).max(),
                    maximum_exit_rotation_deg=angle[:, i].max(),
                )
            )
    # Separate a stator's own STEP-checked attachment from collisions with other moving parts.
    model, pairs = fixture_model(bare, cfg["clocks"])
    data = mujoco.MjData(model)
    gap = 1e3
    for q in samples:
        data.qpos[:] = np.radians(q)
        mujoco.mj_forward(model, data)
        gap = min(
            gap,
            min(
                1000 * mujoco.mj_geomDistance(model, data, i, j, 0.1, None)
                for i, j in pairs
            ),
        )
    report = dict(
        reference_assembly=bare.identity,
        optical_assembly=optical.identity,
        force_world_n=source["force_n"],
        target_deg=source["target_deg"],
        legs=legs,
        leads=records,
        peak_rigid_holding_nm=peaks,
        min_rigid_carrier_gap_mm=gap,
    )
    OUT.mkdir(exist_ok=True)
    (OUT / "baseline.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    print(baseline()["peak_rigid_holding_nm"])
