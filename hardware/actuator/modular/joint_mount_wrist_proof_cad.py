"""Machine model of a reversible deadweight proof lever for the restrained joint."""

import csv
import json
import cadquery as cq
import numpy as np
from cad import disc, input_face, link, clock_pin, location
from check_fit import overlap
from kit import ROOT
from seam_service_cad import seated

B = ROOT / "generated/post-mount"
C = B / "dynamic-loads/power/brake-faults/coupon"
OUT = C / "wrist-proof"
RADIUS = 100
HOLES = (-5.5, 5.5)


def build():
    OUT.mkdir(exist_ok=True)
    arm = input_face()
    for side in (-1, 1):
        x = side * RADIUS
        wing = cq.Solid.makeBox(59, 24, 10, cq.Vector(41 if side > 0 else -100, -12, 0))
        arm = arm.fuse(wing, disc(12, 0, 10, (x, 0)))
        for y in HOLES:
            arm = arm.cut(disc(1.65, -1, 12, (x, y)))
    arm = arm.clean()

    # Captive plug assembly with simplified minor-diameter screw in the tapped region.
    def weight(h):
        slug = disc(21, 10, h, (RADIUS, 0))
        for y in HOLES:
            slug = slug.cut(disc(2.25, 9, h + 2, (RADIUS, y)))
        parts = {"slug": slug.clean()}
        for i, y in enumerate(HOLES, 1):
            stem = disc(1.55, 10 + h - 35, 35 - h, (RADIUS, y)).fuse(
                disc(2, 10, h, (RADIUS, y))
            )
            head = disc(3.5, 10 + h, 4, (RADIUS, y)).cut(
                cq.Workplane("XY")
                .workplane(offset=12 + h)
                .center(RADIUS, y)
                .polygon(6, 3.46)
                .extrude(3)
                .val()
            )
            parts[f"mass-screw-{i}"] = stem.fuse(head).clean()
        return parts

    def mass(h):
        return sum(s.Volume() * 7850e-9 for s in weight(h).values())

    lo, hi = 26, 30
    assert mass(lo) < 0.3 < mass(hi)
    for _ in range(20):
        mid = (lo + hi) / 2
        if mass(mid) < 0.3:
            lo = mid
        else:
            hi = mid
    h = round((lo + hi) / 2, 2)
    mass_parts = weight(h)
    fast = sorted(seated().Solids(), key=lambda s: -s.Volume())
    poses = json.loads((B / "placement.json").read_text())
    module_seam = {
        n: fast[0 if k == "seam/screw" else 1]
        .moved(location(np.asarray(T)))
        .translate((0, 0, -160))
        for n, k, T in poses
        if n.startswith("seam-1-")
    }
    parts = {"lever": arm, **mass_parts, **module_seam}
    densities = {n: 2700e-9 if n == "lever" else 7850e-9 for n in parts}
    for k, a in parts.items():
        assert a.isValid()
        for b, s in parts.items():
            if k < b:
                assert overlap(a, s) < 1e-4, (k, b)
    properties = {}
    for side, name in [(1, "positive"), (-1, "negative"), (0, "tare")]:
        mounted = {
            n: (
                s.rotate((0, 0, 0), (0, 0, 1), 180)
                if n in mass_parts and side < 0
                else s
            )
            for n, s in parts.items()
            if side or n not in mass_parts
        }
        masses = {n: s.Volume() * densities[n] for n, s in mounted.items()}
        total = sum(masses.values())
        centers = {n: np.array(s.Center().toTuple()) for n, s in mounted.items()}
        center = sum(masses[n] * v for n, v in centers.items()) / total
        tensor = np.zeros((3, 3))
        for n, s in mounted.items():
            r = (centers[n] - center) / 1000
            tensor += np.asarray(cq.Shape.matrixOfInertia(s)) * densities[
                n
            ] * 1e-6 + masses[n] * (np.dot(r, r) * np.eye(3) - np.outer(r, r))
        properties[name] = dict(
            mass_kg=total,
            center_mm=center.tolist(),
            inertia_kgm2=tensor.tolist(),
            gravity_nm_at_horizontal=total * 9.81 * center[0] / 1000,
        )
    assy = cq.Assembly()
    joint = cq.importers.importStep(str(C / "restrained-joint.step")).val()
    assy.add(joint, name="restrained-joint")
    plate_z = 290
    assy.add(link().translate((0, 0, 160)), name="straight-link")
    pin = clock_pin().translate((0, 0, plate_z))
    assert overlap(arm.translate((0, 0, plate_z)), pin) < 1e-4
    assy.add(pin, name="link-out-pin")
    for n, s in module_seam.items():
        assy.add(s.translate((0, 0, 160)), name="link-" + n)
    for n, s in parts.items():
        assy.add(s.translate((0, 0, plate_z)), name="proof-" + n)
    assy.export(str(OUT / "proof-assembly.step"))
    for name, s in [("proof-lever", arm), ("proof-slug", mass_parts["slug"])]:
        cq.exporters.export(s, str(OUT / (name + ".step")))
    for name, solid in [
        ("lever", arm),
        ("slug", mass_parts["slug"].translate((-RADIUS, 0, -10))),
    ]:
        target = OUT / (name + "-fit.stl")
        cq.exporters.export(solid, str(target), tolerance=0.03, angularTolerance=0.1)
        dtype = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")])
        with target.open("rb") as f:
            f.seek(80)
            count = int.from_bytes(f.read(4), "little")
            triangles = np.fromfile(f, dtype=dtype)["v"].astype(float)
        vertices, index = np.unique(
            triangles.reshape(-1, 3), axis=0, return_inverse=True
        )
        faces = index.reshape(-1, 3)
        edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
        _, degree = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
        volume = (
            np.einsum(
                "ij,ij->i", triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2])
            ).sum()
            / 6
        )
        assert (
            count == len(faces)
            and np.all(degree == 2)
            and abs(vertices[:, 2].min()) < 0.0001
        )
        assert abs(volume / solid.Volume() - 1) < 0.005

    reopened = cq.importers.importStep(str(OUT / "proof-assembly.step")).val().Solids()
    assert len(reopened) == 58 + 2 + len(module_seam) + len(parts)
    weight_kg = mass(h)
    assert abs(weight_kg - 0.300) < 0.0001
    (OUT / "properties.json").write_text(
        json.dumps(
            dict(
                slug_height_mm=h,
                radius_mm=RADIUS,
                mass_stack_kg=weight_kg,
                stack_bolt_grip_mm=h,
                nominal_thread_penetration_mm=35 - h,
                assembly_solids=len(reopened),
                poses=properties,
            ),
            indent=2,
        )
        + "\n"
    )
    with (OUT / "bom.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerows(
            [
                ["Item", "Quantity", "Specification", "Check"],
                [
                    "Restrained coupon",
                    1,
                    "Bench coupon per restrained-joint.step",
                    "Horizontal shaft in independently restrained fixture",
                ],
                [
                    "Straight link and locating pin",
                    1,
                    "Stock 130 mm link assembly",
                    "Separates lever and output clamp",
                ],
                [
                    "Seam hardware",
                    2,
                    "Four M6 flanged screws and washers per connection",
                    "Eight screws and eight washers total",
                ],
                [
                    "Proof lever",
                    1,
                    "6061-T6; 10 mm plate; common TA90 input face; two 100 mm arms",
                    "Two M4 x 0.7 through taps 11 mm apart per end",
                ],
                [
                    "Proof slug",
                    1,
                    f"Steel nominal density 7850 kg/m3; diameter 42 mm; length {h} mm; two diameter 4.5 mm through holes on 11 mm spacing",
                    "Weigh slug with its screws and measure effective radius after installation",
                ],
                [
                    "Weight screw",
                    2,
                    "M4 x 35 steel socket head cap screw",
                    f"Nominal thread penetration {35-h:.2f} mm; verify grip, retention and mass",
                ],
            ]
        )
    # Surface meshes for a Blender view at the actual horizontal-shaft bench orientation.
    shapes = [("coupon", joint), ("link", link().translate((0, 0, 160))), ("pin", pin)]
    shapes += [("link-" + n, s.translate((0, 0, 160))) for n, s in module_seam.items()]
    shapes += [(n, s.translate((0, 0, plate_z))) for n, s in parts.items()]
    meshes = {}
    placement = []
    for n, s in shapes:
        v, f = s.rotate((0, 0, 0), (1, 0, 0), 90).tessellate(0.08, 0.16)
        meshes[n + " vertices"] = np.array([p.toTuple() for p in v])
        meshes[n + " faces"] = np.array(f)
        placement.append([n, n, np.eye(4).tolist()])
    np.savez_compressed(OUT / "mesh.npz", **meshes)
    (OUT / "placement.json").write_text(json.dumps(placement) + "\n")


if __name__ == "__main__":
    build()
