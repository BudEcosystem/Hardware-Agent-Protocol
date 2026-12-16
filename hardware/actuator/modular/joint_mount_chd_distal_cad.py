"""Native STEP checks and design-review assembly for the distal routing candidate."""

import json
import math
import cadquery as cq
import numpy as np

from cad import elbow, location
from joint_mount_chd_cable_spans import BASE, CLAMP, JACKET_MM, OUT
from joint_mount_chd_distal_cable import SELECTED, REJECTED, distal_frame, points
from kit import Layout, transform


def cable(frame, a, dress=SELECTED):
    curves = [
        cq.Edge.makeThreePointArc(*(cq.Vector(*p) for p in triplet))
        for triplet in points(frame, a, dress)
    ]
    path = cq.Wire.assembleEdges(curves)
    start = curves[0].startPoint()
    jacket = cq.Solid.sweep(
        cq.Wire.makeCircle(JACKET_MM / 2, start, cq.Vector(0, 0, 1)), [], path
    )
    assert jacket.isValid() and abs(path.Length() - dress.cut_mm) < 1e-7
    assert math.isclose(
        jacket.Volume(), dress.cut_mm * math.pi * (JACKET_MM / 2) ** 2, rel_tol=1e-7
    )
    return jacket


def native(path):
    return cq.importers.importStep(str(path)).val()


def run():
    frame = distal_frame()
    layout = Layout.read(BASE / "layout.json")
    chd = BASE / "chd-20"
    clamp = native(CLAMP / "clamp.step")
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    episode = BASE / "dynamic-loads/power/brake-faults/microscope/bead/result.json"
    focus = next(
        m["target"]
        for m in json.loads(episode.read_bytes())["arm_moves"]
        if m["phase"] == "insert focus"
    )
    # The full arm STEP fixes all rotor and structural parts at this exact pose.
    frames = layout.frames(focus)[0]
    meshes = json.loads((chd / "arm-placement.json").read_bytes())["chd-arm"]
    mounts = [np.array(t) for _, k, t in meshes if k == "joint/rear-plate"]
    np.testing.assert_allclose(mounts, np.array(frames)[[0, 4, 8, 10]], atol=1e-8)
    dressed = cable(frame, np.deg2rad(focus[2])).moved(location(frames[8]))
    assembly = cq.Assembly(name="CHD distal cable routing candidate")
    arm = native(chd / "arm.step")
    hardware = {"structure and socket": arm}
    for i, f in enumerate(mounts):
        hardware[f"J{i + 1} clamp"] = clamp.moved(
            location(f @ transform(roll_z=90 * SELECTED.clock if i == 3 else 0))
        )
    for name, shape in hardware.items():
        assembly.add(shape, name=name, color=cq.Color(0.49, 0.53, 0.55))
    assembly.add(
        dressed, name="J3 to J4 power branch", color=cq.Color(0.95, 0.34, 0.04)
    )
    path = OUT / "distal-routing-arm.step"
    assembly.export(str(path))
    reopened = native(path)
    assert len(reopened.Solids()) == sum(len(s.Solids()) for s in hardware.values()) + 1
    v, f = dressed.tessellate(0.045, 0.08)
    np.savez_compressed(
        OUT / "distal-mesh.npz", vertices=[p.toTuple() for p in v], faces=f
    )

    def compare(wire, obstacles):
        gaps = {}
        for key, solid in obstacles.items():
            gap = wire.distance(solid)
            gaps[key] = dict(
                clearance_mm=gap,
                overlap_mm3=wire.intersect(solid).Volume() if gap < 1e-5 else 0.0,
            )
        return gaps

    report = dict(
        full_focus_pose_deg=focus,
        full_focus=compare(dressed, hardware),
        exported_solids=len(reopened.Solids()),
        distal_motion=[],
    )
    # The fixed joint STEP includes rotor screws and a key at index zero. For
    # moving checks use individual bodies so each rotor follows its true angle.
    from joint_mount_chd_adapter import build

    stock = build()

    def moving_joint(angle):
        fixed, moving = [], []
        for name, (part, _) in stock.items():
            (
                moving
                if name.startswith(("rotor-", "CHD-rotor")) or name == "joint-key"
                else fixed
            ).append(part)
        return cq.Compound.makeCompound(
            fixed
            + [cq.Compound.makeCompound(moving).rotate((0, 0, 0), (0, 0, 1), angle)]
        )

    peak = float(q[:, 2].max())
    failed = cable(frame, peak, REJECTED).intersect(stock["post-2"][0]).Volume()
    assert failed > 110
    report["rejected_quarter_bend_control"] = dict(
        free_cut_mm=REJECTED.cut_mm,
        angle_deg=float(np.rad2deg(peak)),
        j3_post_2_overlap_mm3=failed,
    )
    for angle in np.linspace(0, np.rad2deg(q[:, 2].max()), 11):
        tick = int(np.argmin(abs(q[:, 2] - np.deg2rad(angle))))
        pose = np.rad2deg(q[tick])
        frames = layout.frames(pose)[0]
        inv = np.linalg.inv(frames[8])
        wrist = inv @ frames[10]
        obstacles = {
            "J3": moving_joint(pose[2]),
            "elbow": elbow().moved(location(inv @ frames[9])),
            "J4": moving_joint(pose[3]).moved(location(wrist)),
            "J3 clamp": clamp,
            "J4 clamp": clamp.moved(
                location(wrist @ transform(roll_z=90 * SELECTED.clock))
            ),
        }
        report["distal_motion"].append(
            dict(
                tick=tick,
                pose_deg=pose.tolist(),
                bodies=compare(cable(frame, q[tick, 2]), obstacles),
            )
        )
    checks = [
        report["full_focus"],
        *(sample["bodies"] for sample in report["distal_motion"]),
    ]
    assert all(
        item["clearance_mm"] > 1 and item["overlap_mm3"] == 0
        for group in checks
        for item in group.values()
    )
    (OUT / "distal-cad.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
