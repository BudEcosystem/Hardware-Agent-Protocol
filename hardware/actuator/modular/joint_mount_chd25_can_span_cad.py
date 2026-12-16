"""Build the combined DC/CAN workcell and inspect the native solids at reference poses."""

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
import re
import cadquery as cq
import numpy as np
from cad import location
from joint_mount_chd_installed_fasteners import parts, intersects, nearby
from joint_mount_chd25_fillet_cad import changed, wire as dc_wire
from joint_mount_chd25_can_spans import WORK, OUT, DATA, LAYOUT, transform, path


def cable_wire(j, mounts, pose, design, frames):
    coords = path(j, mounts, np.array([pose[j]]), design, 2)[0][0]
    xyz = [cq.Vector(*p) for p in coords]
    edges = [
        cq.Edge.makeThreePointArc(*xyz[i : i + 3])
        if i % 4
        else cq.Edge.makeLine(xyz[i], xyz[i + 2])
        for i in range(0, 14, 2)
    ]
    wire = cq.Wire.assembleEdges(edges).moved(location(frames[j]))
    assert abs(wire.Length() - design[0]) < 0.001
    return wire


def tube(w, r):
    s = cq.Solid.sweep(cq.Wire.makeCircle(r, w.startPoint(), w.tangentAt(0)), [], w)
    assert (
        s.isValid()
        and len(s.Solids()) == 1
        and abs(s.Volume() / (np.pi * r * r * w.Length()) - 1) < 1e-4
    )
    return s


def run(critical):
    mounts = json.loads((WORK / "grip-replay.json").read_bytes())
    designs = json.loads((WORK / "full-span-design.json").read_bytes())["rows"]
    dc = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    base = parts(DATA / "installed-selection-fit.step")
    focus = json.loads((WORK / "focus-fit.json").read_bytes())["pose_deg"]
    ff = LAYOUT.frames(focus)[0][::2]
    grip = parts(OUT / "single-can-grip.step")
    del grip["nominal-cable-gauge"]
    poses = {"focus": focus, "park": [0] * 6}
    if critical:
        rep = json.loads((WORK / "span-replay.json").read_bytes())["samples"]
        poses = {
            f"{case} {k}": v["pose_deg"]
            for case, res in rep.items()
            for k, v in res.items()
        }
    report = {}
    for label, q in poses.items():
        frames = LAYOUT.frames(q)[0][::2]
        installed = {n: s for n, (s, col) in base.items()}
        if q != focus:
            delta = changed(focus, q)
            for n in list(installed):
                m = re.match(r"J(\d+)-bank", n)
                if m:
                    k = int(m[1]) - 1
                    installed[n] = installed[n].moved(
                        location(frames[k] @ np.linalg.inv(ff[k]))
                    )
                elif n in delta:
                    installed[n] = installed[n].moved(location(delta[n]))
            for r in dc:
                i, b = r[:2]
                installed[f"P{b}-J{i}-J{i + 1}"] = tube(dc_wire(r, q, frames), 2.75)
        assert len(installed) == 481
        bounds = {k: s.BoundingBox() for k, s in installed.items()}
        hits = []
        add = {}
        for j, m in enumerate(mounts["placements"]):
            loc = location(
                frames[j] @ transform(z=m["shift_z_mm"], roll_z=m["clock_deg"])
            )
            same_grip = {}
            for k, (s, _) in grip.items():
                name = f"CAN-J{j + 1}-{k}"
                part = s.moved(loc)
                box = part.BoundingBox()
                for other in installed:
                    if nearby(box, bounds[other]):
                        vol = intersects(part, installed[other])
                        if vol > 1e-5:
                            hits.append([name, other, vol])
                same_grip[name] = part
                bounds[name] = box
            installed.update(same_grip)
            add.update(same_grip)
        for j, r in enumerate(designs):
            w = cable_wire(j, mounts, q, r, frames)
            part = tube(w, 4.75)
            name = f"CAN-span-J{j + 1}-J{j + 2}"
            box = part.BoundingBox()
            for other in installed:
                if (
                    nearby(box, bounds[other])
                    and w.distance(installed[other]) < 4.75 - 1e-5
                ):
                    vol = intersects(part, installed[other])
                    if vol > 1e-5:
                        hits.append([name, other, vol])
            installed[name] = add[name] = part
            bounds[name] = box
        report[label] = dict(pose_deg=q, intersections_mm3=hits)
        if label == "focus":
            target = WORK / "six-axis-dc-can.step"
            asm = cq.Assembly(name="Six axis arm with power and CAN")
            for k, s in installed.items():
                col = (
                    base[k][1]
                    if k in base
                    else cq.Color(0.02, 0.56, 0.86)
                    if "span-J" in k
                    else cq.Color(0.40, 0.46, 0.49)
                )
                asm.add(s, name=k, color=col)
            asm.export(str(target))
            reopened = parts(target)
            assert (
                set(reopened) == set(installed)
                and sum(len(s.Solids()) for s, _ in reopened.values()) == 558
            )
            report[label]["step_sha256"] = sha256(target.read_bytes()).hexdigest()
            build_bom(add)
        print(label, len(hits), hits[:3], flush=True)
    filename = "span-critical-cad.json" if critical else "span-cad.json"
    (WORK / filename).write_text(json.dumps(report, indent=2) + "\n")


def build_bom(added):
    def read(p):
        with p.open() as f:
            return list(csv.reader(f))

    def save(name, rows):
        with (WORK / name).open("w", newline="") as f:
            csv.writer(f).writerows(rows)

    bom = read(DATA / "six-axis-workcell-bom.csv")
    mapping = read(DATA / "step-to-bom.csv")
    bom[0][-1] = "occurrences in 558-solid STEP"
    lookup = {"bridge": 91, "jacket-cap": 92, "inner-liner": 93, "outer-liner": 93}
    coupon = read(OUT / "coupon-bom.csv")[1:7]
    for i, (item, qty, spec) in enumerate(coupon, 91):
        bom.append(
            [
                str(i),
                "CAN grips",
                item,
                str(int(qty) * 6),
                "each",
                spec,
                "First article",
                0,
            ]
        )
    for n in sorted(added):
        if n.startswith("CAN-span-"):
            line = 46
        else:
            suffix = n.split("-", 2)[2]
            if suffix.startswith("post-cap"):
                line = 94
            elif suffix.startswith("post-screw"):
                line = 95
            elif suffix.startswith("cover-screw"):
                line = 96
            else:
                line = lookup[suffix]
        mapping.append([n, str(line), *bom[line][1:3]])
    bom[46][5] = (
        "NLink through J6. Five grip-to-grip portions modeled for igus CFROBOT8.PLUS.022. Size cabinet feed and connector tails separately."
    )
    counts = Counter(int(row[1]) for row in mapping[1:])
    for i, row in enumerate(bom[1:], 1):
        row[-1] = counts[i]
    assert sum(counts.values()) == 558 and len(set(r[0] for r in mapping[1:])) == 558
    save("six-axis-workcell-bom.csv", bom)
    save("step-to-bom.csv", mapping)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--critical", action="store_true")
    run(parser.parse_args().critical)
