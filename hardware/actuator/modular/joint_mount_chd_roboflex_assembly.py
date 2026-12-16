"""Build the complete routed HELU-25469 workcell and audit twist using native CAD tangents."""

import json
import cadquery as cq
import numpy as np
from scipy.spatial.transform import Rotation
from cad import location
from joint_mount_chd_roboflex import DEST, OD, ROOT, MIDDLE, SELECTED
from joint_mount_chd_root_cable import BASE, geometry as root_geometry
from joint_mount_chd_middle_cable import geometry as middle_geometry, sections
from joint_mount_chd_distal_cable import points, distal_frame
from joint_mount_chd_middle_cad import body_at
from joint_mount_chd_middle_assembly import export
from joint_mount_chd_swept_stock import stock
from joint_mount_chd_cabinet_guide import route, LANES
from joint_mount_chd_cabinet_guide_cad import split_guide
from joint_mount_chd_cabinet_cad import feedthrough, installed
from joint_mount_chd_roboflex_cad import liners
from joint_mount_chd_terminal_tray import DEST as TRAY, BREAKOUT_X
from kit import Layout, transform

CLOCKS = (90, 270, 0, 180)
INDICES = (0, 4, 8, 10)


def span_edges(j, lead, angle):
    if j == 2:
        triples = points(distal_frame(), angle)
    else:
        g = (root_geometry if j == 0 else middle_geometry)([angle], lead)
        triples = sections(lead, g, np.array([0, 0.5, 1]))[0]
    return [cq.Edge.makeThreePointArc(*(cq.Vector(*p) for p in row)) for row in triples]


def tube(edges, length):
    path = cq.Wire.assembleEdges(edges)
    s = cq.Solid.sweep(
        cq.Wire.makeCircle(OD / 2, path.startPoint(), edges[0].tangentAt(0)), [], path
    )
    assert s.isValid() and np.isclose(
        s.Volume(), np.pi * (OD / 2) ** 2 * length, rtol=1e-7
    )
    return s


def witness(layout, j, lead, deg):
    pose = [0.0] * 4
    pose[j] = deg
    frames = layout.frames(pose)[0]
    r0 = frames[INDICES[j]][:3, :3]
    target = frames[INDICES[j + 1]][:3, :3] @ transform(roll_z=CLOCKS[j + 1])[:3, :3]
    mark = r0 @ transform(roll_z=CLOCKS[j])[:3, 0]
    tangents = [
        r0 @ np.array(e.tangentAt(float(t)).toTuple())
        for e in span_edges(j, lead, np.deg2rad(deg))
        for t in np.linspace(0, 1, 13)
    ]
    for a, b in zip(tangents, tangents[1:]):
        n = np.cross(a, b)
        mag = np.linalg.norm(n)
        if mag > 1e-10:
            mark = Rotation.from_rotvec(n / mag * np.arctan2(mag, a @ b)).apply(mark)
    assert np.linalg.norm(tangents[-1] - target[:, 2]) < 1e-7
    return np.rad2deg(
        np.arctan2(tangents[-1] @ np.cross(mark, target[:, 0]), mark @ target[:, 0])
    )


def run():
    layout = Layout.read(BASE / "layout.json")
    fit = liners(OD / 2)
    pose = [62, 36, 18, 0]  # Enrolled focus station assembly pose
    frames = layout.frames(pose)[0]
    parts = []
    for name, s in body_at(layout, pose, list(stock())):
        if name.startswith("clamp-"):
            _, index, label = name.split("-", 2)
            j = INDICES.index(int(index))
            if label in fit:
                s = fit[label].moved(
                    location(frames[int(index)] @ transform(roll_z=CLOCKS[j]))
                )
            elif j == 0:
                f = frames[0]
                s = s.moved(
                    location(f @ transform(roll_z=CLOCKS[j]) @ np.linalg.inv(f))
                )
        parts.append((name, s))
    for name in ("scalloped-foot", "support-plate"):
        parts.append(
            (
                name,
                cq.importers.importStep(
                    str(BASE / "chd-20/foundation" / (name + ".step"))
                ).val(),
            )
        )
    routed = {}
    checks = []
    report = json.loads((DEST / "motion.json").read_text())
    for j, leads in enumerate([ROOT, MIDDLE, [SELECTED]]):
        for lead in leads:
            name = (
                f"root-{lead.lane}"
                if j == 0
                else f"middle-{lead.lane}"
                if j == 1
                else "wrist"
            )
            routed[name] = tube(
                span_edges(j, lead, np.deg2rad(pose[j])),
                lead.cut_mm if j == 2 else lead.length,
            ).moved(location(frames[INDICES[j]]))
            row = report["spans"][len(checks)]
            delta = witness(layout, j, lead, row["worst_joint_deg"]) - witness(
                layout, j, lead, row["reference_joint_deg"]
            )
            delta = (delta + 180) % 360 - 180
            assert np.isclose(
                abs(delta), max(map(abs, row["twist_range_deg"])), atol=1e-6
            )
            checks.append(dict(span=name, native_peak_deg=delta))
    bank = list(cq.Assembly.load(str(TRAY / "terminal-tray.step")))
    for s, name, loc, _ in bank:
        name = name.split("/")[-1]
        if name.startswith("jacket-J"):
            i = int(name[-1]) - 1
            end = route(LANES[i])[-1].at(1)
            s = cq.Solid.makeCylinder(
                OD / 2,
                end[0] - BREAKOUT_X,
                cq.Vector(BREAKOUT_X, LANES[i], end[2]),
                cq.Vector(1, 0, 0),
            )
        parts.append(("tray-" + name, s.moved(loc)))
    panel = feedthrough()
    panel.update(fit)
    routed["feedthrough"] = cq.Compound.makeCompound(list(installed(panel).values()))
    support = split_guide(OD / 2 + 0.25)
    routed["bend-support"] = cq.Compound.makeCompound(list(support.values()))
    gaps = []
    for i, y in enumerate(LANES):
        edges = []
        path = route(y)
        for e in path:
            a, m, b = [cq.Vector(*p) for p in e.at([0, 0.5, 1])]
            edges.append(
                cq.Edge.makeThreePointArc(a, m, b)
                if e.radius
                else cq.Edge.makeLine(a, b)
            )
        cable = tube(edges, sum(e.length for e in path))
        gaps.append(
            min(
                cable.distance(support[f"slice-{i}"]),
                cable.distance(support[f"slice-{i + 1}"]),
            )
        )
        routed[f"feed-{i + 1}"] = cable
    assert np.allclose(gaps, 0.25, atol=1e-5)
    routed["stand"] = cq.Solid.makeBox(12, 12, 35, cq.Vector(-211, -1, 0))
    export("installed-arm", parts, routed, directory=DEST)
    count = len(
        cq.importers.importStep(str(DEST / "installed-arm.step")).val().Solids()
    )
    assert count == 354
    (DEST / "native-check.json").write_text(
        json.dumps(
            dict(
                solids=count,
                focus_pose_deg=pose,
                guide_jacket_gaps_mm=gaps,
                independent_twist_witnesses=checks,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
