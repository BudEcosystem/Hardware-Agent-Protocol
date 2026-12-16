"""Fit the CHD-25-100 catalog envelope to the indexed post-mounted rotary primitive."""

import csv
import json
from itertools import combinations

import cadquery as cq
import numpy as np

from cad import AL, STEEL, bolt_circle, disc, output_face, ring
from check_fit import overlap
from joint_mount import centers
from joint_mount_chd_adapter import OUT as SMALL, STATOR, cap_thread
from joint_mount_chd_tilt_assembly import named, digest
from seam_service_cad import bbox, nearby

OUT = SMALL.parent / "chd-25"
ROTOR = STATOR + 5
REAR = ROTOR - 104.8
SOURCE = "https://docs.nmotion.in/hardware/actuators/naxis-chd-actuators"


def build():
    stock = {k: s.moved(loc) for k, (s, loc) in named(SMALL / "joint.step").items()}
    parts = {
        k: s
        for k, s in stock.items()
        if k in ("joint-key", "rear-plate")
        or k.startswith(("post-", "rear-screw-", "rear-washer-"))
    }
    housing = ring(45, 6, REAR, STATOR - REAR)
    housing = bolt_circle(housing, STATOR - 6, 6.1, 38.5, 1.25, 8, 0)
    # Nominal through-bore and separate motor-side thread gauges.
    core = ring(23, 6, ROTOR - 8, STATOR - ROTOR + 8)
    parts["CHD-housing-envelope"] = housing.cut(core).clean()
    nose = ring(34, 6, STATOR, 3).fuse(ring(23, 6, STATOR + 3, 2), core)
    parts["CHD-rotor-envelope"] = bolt_circle(
        nose, ROTOR - 8, 8.1, 17.5, 1.65, 8, 22.5
    ).clean()
    carrier = ring(76, 34.2, STATOR, 7).fuse(ring(49, 45.05, STATOR - 1.5, 1.5))
    for x, y, _ in centers(4, 68, 45):
        carrier = carrier.fuse(disc(8, 107, 25, (x, y))).cut(
            disc(2.5, 106.9, 11.1, (x, y))
        )
    rib = cq.Solid.makeBox(19, 6, 15, cq.Vector(46, -3, 117))
    for angle in (45, 135, 225, 315):
        carrier = carrier.fuse(rib.rotate((0, 0, 0), (0, 0, 1), angle))
    parts["stator-carrier"] = bolt_circle(carrier, 131.9, 7.2, 38.5, 1.7, 8, 0).clean()
    hub = output_face(160).fuse(
        ring(26, 9, ROTOR, 150 - ROTOR), ring(26, 23.04, ROTOR - 1.1, 1.1)
    )
    hub = bolt_circle(hub, ROTOR - 0.1, 26, 17.5, 2.25, 8, 22.5)
    parts["rotor-adapter"] = bolt_circle(hub, 150.5, 12, 17.5, 3.8, 8, 22.5).clean()
    for name, d, r, phase, seat, length, face in [
        ("stator", 3, 38.5, 0, 139, 12, STATOR),
        ("rotor", 4, 17.5, 22.5, 150.5, 20, ROTOR),
    ]:
        screw = cap_thread(d, seat, length, face)
        for i, point in enumerate(centers(8, r, phase), 1):
            parts[f"{name}-screw-{i}"] = screw.translate(point)
    return parts, stock


def verify(parts, old):
    report = {}
    for key in ("stator-carrier", "rotor-adapter"):
        report[key + "_old_intersection_mm3"] = sum(
            overlap(old[key], parts[k])
            for k in ("CHD-housing-envelope", "CHD-rotor-envelope")
        )
        assert report[key + "_old_intersection_mm3"] > 1
    boxes = {k: bbox(v) for k, v in parts.items()}
    pairs = 0
    for name, s in parts.items():
        assert s.isValid() and len(s.Solids()) == 1, name
    for a, b in combinations(parts, 2):
        if nearby(boxes[a], boxes[b], 0):
            pairs += 1
            volume = overlap(parts[a], parts[b])
            assert volume < 1e-5, (a, b, volume)
    report["tested_close_pairs"] = pairs
    bore = disc(3.75, -3, 172)
    report["jacket_radial_gap_mm"] = min(s.distance(bore) for s in parts.values())
    np.testing.assert_allclose(report["jacket_radial_gap_mm"], 2.25, atol=1e-5)
    for name, pitch, phase, r, seat in [
        ("rotor", 17.5, 22.5, 1.8, 154.5),
        ("stator", 38.5, 0, 1.5, 142),
    ]:
        obstacles = [
            s
            for k, s in parts.items()
            if not k.startswith(name + "-screw-")
            and not (name == "stator" and (k.startswith("rotor-") or k == "joint-key"))
        ]
        tools = [disc(r, seat + 0.001, 45, p[:2]) for p in centers(8, pitch, phase)]
        gap = min(t.distance(s) for t in tools for s in obstacles)
        report[name + "_driver_gap_mm"] = gap
        assert gap > 1
    # Bounding annuli enclose all material of the adapter, fasteners and key.
    swept = ring(26, 23.04, ROTOR - 1.1, 1.1).fuse(
        ring(26, 9, ROTOR, 150 - ROTOR),
        ring(48, 9, 150, 10),
        ring(24, 9, 160, 2),
        ring(36, 32, 160, 3.5),
    )
    report["rotating_adapter_gap_mm"] = min(
        swept.distance(s)
        for k, s in parts.items()
        if k == "stator-carrier" or k.startswith("stator-screw-")
    )
    assert report["rotating_adapter_gap_mm"] > 6
    report["rear_body_to_base_plate_mm"] = REAR - 10
    report["blind_tap_engagement_mm"] = {
        "rotor": ROTOR - (150.5 - 20),
        "stator": STATOR - (139 - 12),
    }
    report["blind_depth_reserve_mm"] = {
        k: d - report["blind_tap_engagement_mm"][k]
        for k, d in (("rotor", 8), ("stator", 6))
    }
    return report


def run():
    OUT.mkdir(exist_ok=True)
    p, old = build()
    result = verify(p, old)
    assy = cq.Assembly(name="TA90-CHD25")
    original = json.loads((SMALL / "simulation/13000/profile.json").read_bytes())
    inertia = {}
    for k, s in p.items():
        assy.add(s, name=k)
        # Preserve the earlier motor mass split as an explicitly unmeasured assumption.
        if k.startswith("CHD-"):
            mass = 1.7 * (1 if "housing" in k else 0.1) / 1.1
        else:
            rho = (
                AL if k in ("rotor-adapter", "stator-carrier", "rear-plate") else STEEL
            )
            mass = s.Volume() * rho * 1e-9
            if k in old and k in (
                "rear-plate",
                "joint-key",
                "post-1",
                "rear-screw-1",
                "rear-washer-1",
            ):
                group = (
                    original["moving"] if k in original["moving"] else original["fixed"]
                )
                assert abs(group[k]["mass_kg"] - mass) < 1e-8
        inertia_tensor = (
            np.asarray(cq.Shape.matrixOfInertia(s)) * mass / s.Volume() * 1e-6
        )
        inertia[k] = dict(
            mass_kg=mass,
            center_m=(np.asarray(s.Center().toTuple()) / 1000).tolist(),
            inertia_kgm2=inertia_tensor.tolist(),
        )
        if k in ("rotor-adapter", "stator-carrier"):
            path = OUT / (k + ".step")
            cq.exporters.export(s, str(path))
            solid = cq.importers.importStep(str(path)).val()
            flat = solid.rotate((0, 0, 0), (1, 0, 0), 180)
            flat = flat.translate((0, 0, -flat.BoundingBox().zmin))
            cq.exporters.export(
                flat,
                str(OUT / (k + "-fit.stl")),
                tolerance=0.025,
                angularTolerance=0.08,
            )
    path = OUT / "joint.step"
    assy.export(str(path))
    loaded = named(path)
    assert set(loaded) == set(p)
    for k, (s, loc) in loaded.items():
        s = s.moved(loc)
        assert abs(s.Volume() - p[k].Volume()) < 1e-4
        np.testing.assert_allclose(
            s.Center().toTuple(), p[k].Center().toTuple(), rtol=0, atol=1e-6
        )
    result.update(
        catalog=SOURCE,
        step_sha256=digest(path),
        solids=len(p),
        joint_mass_kg=sum(v["mass_kg"] for v in inertia.values()),
        inertia=inertia,
    )
    (OUT / "joint-fit.json").write_text(json.dumps(result, indent=2) + "\n")
    with (
        (SMALL / "bom.csv").open() as f,
        (OUT / "bom.csv").open("w", newline="") as out,
    ):
        w = csv.writer(out)
        w.writerow(["Item", "Per rotary joint", "Six-axis arm", "Specification"])
        for row in csv.DictReader(f):
            name = row["Item"].replace("CHD-20-100", "CHD-25-100")
            qty = int(row["Per rotary joint"])
            spec = row["Specification"]
            if name in ("Stator carrier", "Rotor adapter"):
                spec += " using CHD-25 drawing"
            w.writerow([name, qty, 6 * qty, spec])


if __name__ == "__main__":
    run()
