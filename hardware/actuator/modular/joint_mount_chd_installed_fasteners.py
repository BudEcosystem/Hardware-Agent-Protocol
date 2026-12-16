"""Reopen the installed CHD arm and fit the foundation hardware and pickup screws."""

from hashlib import sha256
import json
from pathlib import Path

import cadquery as cq
import numpy as np
from cad import location
from joint_mount import centers, screw
from kit import Layout

BASE = Path(__file__).resolve().parent / "generated/post-mount"
ARM = (
    BASE
    / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp/cable-spans/root/cabinet/guided/roboflex-25469"
)
OUT = ARM / "installed-hardware"


def parts(path):
    result = {}
    for shape, label, loc, color in cq.Assembly.load(str(path)):
        name = label.rsplit("/", 1)[-1]
        if name in result:
            raise ValueError(f"duplicate occurrence {name}")
        result[name] = shape.moved(loc), color
    return result


def intersects(a, b):
    return sum(s.Volume() for s in a.intersect(b).Solids())


def nearby(a, b):
    return all(
        getattr(a, k + "min") < getattr(b, k + "max") + 1e-5
        and getattr(b, k + "min") < getattr(a, k + "max") + 1e-5
        for k in "xyz"
    )


def run():
    from joint_mount_chd_roboflex_cad import liners
    from joint_mount_chd_cabinet_guide_cad import split_guide
    from joint_mount_chd_cabinet_cad import feedthrough, installed

    OUT.mkdir(exist_ok=True)
    source = ARM / "installed-arm.step"
    foundation = BASE / "chd-20/foundation/root-installation.step"
    body = parts(source)
    panel = feedthrough()
    panel.update(liners(2.75))
    for group, expected in (
        ("feedthrough", installed(panel)),
        ("bend-support", split_guide(3.0)),
    ):
        compound, color = body.pop(group)
        remaining = list(compound.Solids())
        for label, reference in expected.items():
            matches = [
                i
                for i, solid in enumerate(remaining)
                if solid.Center().sub(reference.Center()).Length < 1e-5
                and abs(solid.Volume() - reference.Volume()) < 1e-4
            ]
            if len(matches) != 1:
                raise ValueError(f"No unique installed solid for {group}/{label}")
            body[group + "-" + label] = (remaining.pop(matches[0]), color)
        assert not remaining
    added = {
        name: s
        for name, (s, _) in parts(foundation).items()
        if name.startswith(
            ("Base clock pin", "Base seam", "Plate anchor", "Plate washer")
        )
    }
    assert len(added) == 17
    pose = json.loads((ARM / "native-check.json").read_text())["focus_pose_deg"]
    _, tcp = Layout.read(BASE / "layout.json").frames(pose)
    placement = location(tcp)
    socket = body["Terminal socket"][0].moved(placement.inverse)
    hub = body["11-joint-rotor-adapter"][0].moved(placement.inverse)
    # Four thread gauges fit the M6 tapped face. The head seats at the actual counterbore floor.
    local = screw(6, 12, 3.5, 3.5)
    sample = []
    for i, xy in enumerate(centers(4, 40, 45), 1):
        fastener = local.translate(xy)
        tool = cq.Solid.makeCylinder(2.887, 50, cq.Vector(xy[0], xy[1], 9.51))
        bad = fastener.translate((2, 0, 0))
        sample.append(
            dict(
                head_seat_gap_mm=socket.distance(fastener),
                driver_to_socket_mm=socket.distance(tool),
                shifted_screw_overlap_mm3=intersects(socket, bad),
                hub_gauge_interference_mm3=intersects(hub, fastener),
            )
        )
        added[f"Pickup M6x12 {i}"] = fastener.moved(placement)
    assert all(
        r["head_seat_gap_mm"] < 1e-5
        and r["driver_to_socket_mm"] > 0.1
        and r["shifted_screw_overlap_mm3"] > 1
        and r["hub_gauge_interference_mm3"] < 1e-6
        for r in sample
    )
    bounds = {k: s.BoundingBox() for k, (s, _) in body.items()}
    existing = {k: s for k, (s, _) in body.items()}
    checks = 0
    worst = 0
    for name, shape in added.items():
        box = shape.BoundingBox()
        for other in existing:
            if nearby(box, bounds[other]):
                v = intersects(shape, existing[other])
                checks += 1
                worst = max(worst, v)
                if v > 1e-5:
                    raise ValueError(f"{name} interferes with {other}: {v} mm3")
        existing[name] = shape
        bounds[name] = box
    assy = cq.Assembly(name="Installed CHD arm with foundation and tool hardware")
    for name, (s, col) in body.items():
        assy.add(s, name=name, color=col)
    for name, s in added.items():
        assy.add(s, name=name, color=cq.Color(0.32, 0.36, 0.38))
    target = OUT / "installed-arm.step"
    assy.export(str(target))
    reopened = parts(target)
    counts = {n: len(s.Solids()) for n, (s, _) in reopened.items()}
    assert (
        reopened.keys() == existing.keys()
        and len(counts) == sum(counts.values()) == 375
    )
    for name, (s, _) in reopened.items():
        assert (
            abs(s.Volume() - existing[name].Volume()) < 1e-4
            and s.Center().sub(existing[name].Center()).Length < 1e-6
        )
    mesh = {}
    for name, (s, _) in reopened.items():
        v, f = s.tessellate(0.09, 0.11)
        mesh[name + " vertices"] = np.array([q.toTuple() for q in v])
        mesh[name + " faces"] = np.array(f)
    np.savez_compressed(OUT / "parts-mesh.npz", **mesh)
    tool_mass = socket.Volume() * 2.81e-6
    screws_mass = 4 * local.Volume() * 7.85e-6
    report = dict(
        sources={
            p.name: sha256(p.read_bytes()).hexdigest() for p in (source, foundation)
        },
        installed_sha256=sha256(target.read_bytes()).hexdigest(),
        pose_deg=pose,
        solid_counts=counts,
        total_solids=sum(counts.values()),
        added=list(added),
        nearby_boolean_checks=checks,
        maximum_interference_mm3=worst,
        pickup_checks=sample,
        tool_mass_kg=tool_mass,
        four_screws_mass_kg=screws_mass,
        combined_tool_mass_kg=tool_mass + screws_mass,
        combined_tool_cg_z_mm=(
            socket.Center().z * tool_mass + local.Center().z * screws_mass
        )
        / (tool_mass + screws_mass),
        tcp=tcp.tolist(),
    )
    (OUT / "assembly-audit.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
