"""Time-align the recorded AC−155 movements and moving shutters with slower reference packets."""

import csv
import math
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from assembly_scan.scan_motion.positioner_ik import chain
from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_reference_bus import ReferenceBus, Timing
from joint_mount_chd_reference_trial import OUT
from joint_mount_chd_reversal_audit import read
from joint_mount_chd_strip_audit import ROOT
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_trial import candidate_scene
from pickup_dimensions import LENGTH
from twin import Twin


def output_angles(upstream, previous, datum, half):
    q = np.empty_like(upstream)
    for i, p in enumerate(upstream):
        previous = np.clip(previous, p - datum - half, p - datum + half)
        q[i] = previous
    return q


def tool(layout, degrees):
    transform = chain(layout, np.radians(degrees))
    xyz = transform[:, :3, 3]
    rotation = transform[:, :3, :3]
    return xyz + LENGTH * rotation[:, :, 2], rotation


def path_error(actual, ideal):
    # Distances to the two line segments adjoining the nearest reference vertex.
    # Remove duplicate vertices for stationary or pure-roll operations.
    valid = np.r_[True, np.linalg.norm(np.diff(ideal, axis=0), axis=1) > 1e-10]
    line = ideal[valid]
    if len(line) == 1:
        return np.linalg.norm(actual - line[0], axis=1)
    _, closest = cKDTree(line).query(actual)

    def offset(i):
        i = np.clip(i, 0, len(line) - 2)
        a = line[i]
        v = line[i + 1] - a
        along = np.clip(np.sum((actual - a) * v, axis=1) / np.sum(v * v, axis=1), 0, 1)
        return np.linalg.norm(actual - a - along[:, None] * v, axis=1)

    return np.minimum(offset(closest - 1), offset(closest))


def replay():
    source = ROOT / "tracked-ac155"
    live = read(source / "result.json")
    mech = read(source / "mechanics.json")
    layout = CandidateLayout.read(ROOT.parent / "layout.json")
    assert live["assembly"] == mech["assembly"] == layout.identity
    xml, geoms = candidate_scene(layout, live["station_angles_deg"])

    class Plant(Twin):
        def build_scene(self, layout):
            return xml, geoms

        def screen(self, d, static):
            # The original path was screened with its contact fixtures. Here only
            # replay the motor plant and measure the change in the output path.
            self.demand = max(self.demand, float(max(abs(d.ctrl))))

    schedules = {
        "250Hz immediate": Timing(mode="immediate"),
        "250Hz buffered": Timing(),
        "500Hz immediate 1M": Timing(mode="immediate", rate_hz=500, bitrate=1000000),
        "100Hz buffered": Timing(rate_hz=100),
    }
    plants = {name: Plant(layout) for name in ("original", *schedules)}
    for n, cfg in schedules.items():
        plants[n].reference_transport = ReferenceBus(cfg)
    bursts = iter(live["motion_bursts"])
    play = mech["reversal"]
    half = np.asarray(play["full_width_arcmin"]) / 120
    datum = half * np.asarray(play["home_flank"])
    prev = np.zeros(4)
    rows = []
    for move, h in zip(live["arm_moves"], play["history"], strict=True):
        assert (
            h["accepted"]
            and move["operation_id"] == h["operation_id"]
            and move["lease"]
        )
        np.testing.assert_allclose(prev, h["initial_output_deg"], rtol=0, atol=1e-8)
        motion = (
            next(bursts)["observations"] if move["phase"].startswith("turn ") else []
        )
        for seg in h["segments"]:
            initial = np.asarray(seg["initial_upstream_deg"])
            series = {}
            for name, plant in plants.items():
                samples = []
                plant.demand = 0.0
                plant.move(
                    initial,
                    seg["target_upstream_deg"],
                    samples=samples,
                    sensor_tracking=True,
                )
                assert len(samples) == seg["samples"]
                upstream = np.asarray([p for p, _ in samples])
                series[name] = output_angles(upstream, prev, datum, half)
            reference = series.pop("original")
            prev = reference[-1]
            np.testing.assert_allclose(prev, seg["output_deg"], rtol=0, atol=1e-7)
            xyz, rotation = tool(layout, reference)
            for name, angles in series.items():
                actual, rot = tool(layout, angles)
                deviation = np.linalg.norm(actual - xyz, axis=1)
                angular = np.degrees(
                    Rotation.from_matrix(rotation.transpose(0, 2, 1) @ rot).magnitude()
                )
                observed = []
                for f in motion:
                    i = f["wrist_sample"] - seg["first"]
                    if 0 <= i < len(angles):
                        assert abs(reference[i, -1] - f["wrist_deg"]) < 1e-7
                        observed.append(abs(angles[i, -1] - f["wrist_deg"]))
                i = int(np.argmax(deviation))
                rows.append(
                    dict(
                        policy=name,
                        operation=move["operation_id"],
                        phase=move["phase"],
                        segment=seg["kind"],
                        ticks=len(angles) - 1,
                        max_timed_tool_mm=float(deviation[i]),
                        peak_tick=i,
                        peak_original_xyz_mm=xyz[i].tolist(),
                        peak_sampled_xyz_mm=actual[i].tolist(),
                        max_path_offset_mm=float(path_error(actual, xyz).max()),
                        max_orientation_deg=float(angular.max()),
                        end_tool_mm=float(deviation[-1]),
                        max_drive_nm=plants[name].demand,
                        moving_shutters=len(observed),
                        max_shutter_wrist_deg=max(observed, default=0),
                    )
                )
    assert next(bursts, None) is None
    summary = {}
    for name, cfg in schedules.items():
        rs = [r for r in rows if r["policy"] == name]

        def values(items):
            return {
                k: max(r[k] for r in items)
                for k in (
                    "max_timed_tool_mm",
                    "max_path_offset_mm",
                    "max_orientation_deg",
                    "end_tool_mm",
                    "max_drive_nm",
                    "max_shutter_wrist_deg",
                )
            }

        summary[name] = dict(
            all=values(rs),
            seated_turns=values([r for r in rs if r["phase"].startswith("turn ")]),
            approach_and_withdrawal=values(
                [r for r in rs if r["phase"].split()[0] in ("insert", "withdraw")]
            ),
            moving_shutters=sum(r["moving_shutters"] for r in rs),
            segments=len(rs),
            physics_steps=sum(r["ticks"] for r in rs),
            worst=max(rs, key=lambda r: r["max_timed_tool_mm"]),
        )
        assert summary[name]["moving_shutters"] == 8 * len(live["motion_bursts"])
    write_json(
        OUT / "replay.json",
        dict(
            source=source.name,
            source_sha256={
                f: digest(source / f)
                for f in ("result.json", "mechanics.json", "replay.json")
            },
            work_point_mm=LENGTH,
            operations=len(live["arm_moves"]),
            summary=summary,
        ),
    )
    with (OUT / "trajectory-segments.csv").open("w", newline="") as dst:
        w = csv.DictWriter(dst, rows[0])
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    replay()
