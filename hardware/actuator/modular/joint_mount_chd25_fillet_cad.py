"""Build and reopen the complete workcell with the revised moving cable geometry."""

import argparse
import json
from hashlib import sha256
from itertools import combinations
from pathlib import Path
import cadquery as cq
import numpy as np
from cad import location
from joint_mount_chd25_fillet_fit import OUT, MISSION, LAYOUT, OD, R, world_path
from joint_mount_chd25_power_cad import box_lower, local_wire
from joint_mount_chd25_power_spans import geometry, solve
from joint_mount_chd_installed_fasteners import ARM, parts, nearby, intersects
from joint_mount_chd_arm import placement
from kit import transform


def wire(c, q, frames):
    i, b, ca, cb, *spec = c
    if len(spec) == 1:
        g = geometry(i, ca, cb, b, [q[i - 1]])
        return local_wire(g, solve(g, spec[0])[0]).moved(location(frames[i - 1]))
    points, _, _ = world_path(c, np.array([q]), np.array([frames]), 2)
    points = [cq.Vector(*x) for x in points[0]]
    edges = []
    for j in range(9):
        a, mid, b = points[2 * j : 2 * j + 3]
        edges.append(
            cq.Edge.makeThreePointArc(a, mid, b)
            if j % 2 == 0
            else cq.Edge.makeLine(a, b)
        )
    return cq.Wire.assembleEdges(edges)


def changed(start, end):
    stock = {
        k: None
        for _, k, _ in json.loads(
            (MISSION.parent.parent / "arm-placement.json").read_bytes()
        )["chd25-arm"]
    }
    a = placement(LAYOUT, start, stock)["assembled"]
    b = placement(LAYOUT, end, stock)["assembled"]
    result = {}
    for (name, key, t), (name2, key2, u) in zip(a, b, strict=True):
        assert (name, key) == (name2, key2)
        result[name] = u @ np.linalg.inv(t)
    flange = LAYOUT.frames(end)[1] @ np.linalg.inv(LAYOUT.frames(start)[1])
    for name in ["Terminal socket", *[f"Pickup M6x12 {i}" for i in range(1, 5)]]:
        result[name] = flange
    return result


def run(file, export, critical=False):
    designs = json.loads(file.read_bytes())["rows"]
    seated = json.loads((MISSION / "seated-focus-placement.json").read_bytes())[
        "joint_deg"
    ]
    initial = parts(MISSION / "six-axis-seated-focus.step")
    hardware = {
        n: (s, color)
        for n, (s, color) in parts(ARM / "installed-clamp.step").items()
        if not n.startswith("jacket-") or n == "jacket-cap"
    }
    report = {}
    poses = [("focus", seated), ("park", [0.0] * 6)]
    if critical:
        replay = json.loads(file.with_name(file.stem + "-replay.json").read_bytes())
        assert replay["selection_sha256"] == sha256(file.read_bytes()).hexdigest()
        poses = []
        for key in ("jacket_lower_mm", "fixture_lower_mm", "body_envelope_lower_mm"):
            row = min(replay["rows"], key=lambda r: r[key])
            poses.append((key, row["pose_deg"]))
        transit = min(
            (r for r in replay["rows"] if r["point"] == "transit"),
            key=lambda r: r["body_envelope_lower_mm"],
        )
        poses.append(("transit_body", transit["pose_deg"]))
    for label, q in poses:
        frames = LAYOUT.frames(q)[0][::2]
        delta = changed(seated, q) if label != "focus" else {}
        solids = {
            n: (s.moved(location(delta[n])) if n in delta else s)
            for n, (s, _) in initial.items()
        }
        boxes = {n: s.BoundingBox() for n, s in solids.items()}
        clamps = {}
        hard_hits = []
        clocks = [
            designs[0][2],
            *[next(c[3] for c in designs if c[0] == i) for i in range(1, 6)],
        ]
        for i, (f, clock) in enumerate(zip(frames, clocks, strict=True), 1):
            for off in (0, 2) if i <= 2 else (0,):
                loc = location(f @ transform(roll_z=90 * (clock + off)))
                for n, (s, col) in hardware.items():
                    name = f"J{i}-bank{off}-{n}"
                    part = s.moved(loc)
                    box = part.BoundingBox()
                    for other in solids:
                        if nearby(box, boxes[other]):
                            volume = intersects(part, solids[other])
                            if volume > 1e-5:
                                hard_hits.append([name, other, volume])
                    clamps[name] = part
        solids.update(clamps)
        boxes.update({n: s.BoundingBox() for n, s in clamps.items()})
        paths = {}
        tubes = {}
        contacts = []
        near = []
        lengths = {}
        for c in designs:
            i, b, _, _, *spec = c
            name = f"P{b}-J{i}-J{i + 1}"
            w = wire(c, q, frames)
            expected = spec[0] + (np.pi * R if len(spec) > 1 else 0)
            lengths[name] = [expected, w.Length()]
            assert abs(w.Length() - expected) < 0.002, (name, lengths[name])
            paths[name] = w
            tube = cq.Solid.sweep(
                cq.Wire.makeCircle(OD / 2, w.startPoint(), w.tangentAt(0)), [], w
            )
            assert tube.isValid() and len(tube.Solids()) == 1
            assert abs(tube.Volume() / (np.pi * (OD / 2) ** 2 * expected) - 1) < 0.001
            tubes[name] = tube
            box = w.BoundingBox()
            for other, rigid in solids.items():
                if box_lower(box, boxes[other]) > OD / 2 + 1:
                    continue
                g = w.distance(rigid) - OD / 2
                if g < 0.5:
                    near.append([name, other, g])
                if g < -1e-4:
                    volume = intersects(tube, rigid)
                    contacts.append([name, other, g, volume])
        cable_gap = min(
            (w.distance(paths[b]) - OD, a, b)
            for (a, w), (b, _) in combinations(paths.items(), 2)
        )
        report[label] = dict(
            reference_pose_deg=q,
            lengths_mm=lengths,
            clamp_interference=hard_hits,
            minimum_cable_gap_mm=cable_gap[0],
            closest_pair=cable_gap[1:],
            cable_to_hardware_penetrations=contacts,
            near_hardware=near,
        )
        if export and label == "focus":
            assembly = cq.Assembly(name="Six-axis rounded DC harness fit")
            for name, s in solids.items():
                assembly.add(
                    s,
                    name=name,
                    color=initial[name][1] if name in initial else cq.Color("gray"),
                )
            for name, s in tubes.items():
                assembly.add(s, name=name, color=cq.Color("darkorange"))
            target = OUT / (file.stem + "-fit.step")
            assembly.export(str(target))
            reopened = parts(target)
            assert (
                set(reopened) == set(solids) | set(tubes)
                and sum(len(s.Solids()) for s, _ in reopened.values()) == 481
            )
            report["step_sha256"] = sha256(target.read_bytes()).hexdigest()
        print(label, len(hard_hits), len(contacts), cable_gap, contacts[:5], flush=True)
    report["selection_sha256"] = sha256(file.read_bytes()).hexdigest()
    suffix = "-critical-cad.json" if critical else "-cad.json"
    file.with_name(file.stem + suffix).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--export", action="store_true")
    p.add_argument("--critical", action="store_true")
    a = p.parse_args()
    run(a.file, a.export, a.critical)
