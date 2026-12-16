"""Twin M23 service carrier on two existing TA90-A stator posts. Dimensions in mm."""

from itertools import combinations
import json
import math

import cadquery as cq

from cad import AL, STEEL, OUT, disc, joint
from camera_head_cad import box, inertia
from check_fit import overlap

DEST = OUT / "motor-harness"
POST = 68 / math.sqrt(2)
Z = 48
CHANNELS = ((-20, 6), (20, 5))


def axial(x, y, z, radius, length):
    return cq.Solid.makeCylinder(radius, length, cq.Vector(x, y, z), cq.Vector(0, 1, 0))


def pieces(window=True, *, rear_brake=False):
    # Separate clamp caps squeeze the two posts. At Z24..34 both caps are below the motor.
    deck = box(-60, POST + 0.25, 24, 60, 78, 34)
    deck = deck.fuse(box(-35, 76, 24, 35, 224, 28))
    for x in (-30, 30):
        deck = deck.fuse(box(x - 2, 76, 27, x + 2, 224, 36))
    parts = {}
    for i, x in enumerate((-POST, POST), 1):
        bore = disc(6, 23, 12, (x, POST))
        deck = deck.cut(bore)
        cap = box(x - 12, POST - 11, 24, x + 12, POST - 0.25, 34).cut(bore)
        for side, dx in enumerate((-9, 9), 1):
            cx = x + dx
            if rear_brake and abs(cx) < POST:
                # Reverse the inner screws to keep their heads outside the brake.
                deck = deck.cut(axial(cx, POST, 29, 2.2, 32), axial(cx, 72, 29, 4, 8))
                cap = cap.cut(axial(cx, 39, 29, 1.65, 10))
                shank = axial(cx, 42, 29, 1.63, 30)
                head = axial(cx, 72, 29, 3.5, 4)
            else:
                cap = cap.cut(axial(cx, POST - 12, 29, 2.2, 13))
                deck = deck.cut(axial(cx, POST, 29, 1.65, 14))
                shank = axial(cx, POST - 11, 29, 1.63, 20)
                head = axial(cx, POST - 15, 29, 3.5, 4)
            parts[f"post-screw-{i}-{side}"] = (shank.fuse(head), STEEL)
        if rear_brake:
            cap = cap.cut(disc(55, 23, 7))
        parts[f"post-cap-{i}"] = (cap, AL)
    for label, y, radii in (("shell", 105, (13, 13)), ("jacket", 212, (6, 5))):
        # Two removable split liners. The jacket station takes the external span reaction.
        largest = max(radii) + 1.5
        lower = box(-39, y, 27.5, 39, y + 12, Z - 0.25)
        cap = box(-39, y, Z + 0.25, 39, y + 12, Z + largest + 2)
        for (x, _), r in zip(CHANNELS, radii):
            hole = axial(x, y - 1, Z, r + 1.5, 14)
            lower, cap = lower.cut(hole), cap.cut(hole)
            deck = deck.cut(hole)
            sleeve = axial(x, y, Z, r + 1.5, 12).cut(axial(x, y - 1, Z, r, 14))
            for half, slab in (
                ("lower", box(-40, y - 1, 25, 40, y + 13, Z - 0.25)),
                ("upper", box(-40, y - 1, Z + 0.25, 40, y + 13, 68)),
            ):
                parts[f"{label}-{x}-{half}-liner"] = (sleeve.intersect(slab), 1150.0)
        for k, x in enumerate((-36, 0, 36)):
            top = Z + largest + 2
            cap = cap.cut(disc(1.7, Z, top - Z + 1, (x, y + 6)))
            lower = lower.cut(disc(1.25, Z - 12, 13, (x, y + 6)))
            length = 25 if label == "shell" else 16
            parts[f"{label}-screw-{k}"] = (
                disc(1.23, top - length, length, (x, y + 6)).fuse(
                    disc(2.75, top, 3, (x, y + 6))
                ),
                STEEL,
            )
        deck = deck.fuse(lower)
        parts[label + "-cap"] = (cap, AL)
    if rear_brake:
        deck = deck.cut(disc(55, 23, 7))
    if window:
        opening = (
            cq.Workplane("XY", origin=(0, 165, 22)).slot2D(88, 42, 90).extrude(12).val()
        )
        deck = deck.cut(opening)
    parts["stator-carrier"] = (deck.clean(), AL)
    return parts


def main():
    DEST.mkdir(exist_ok=True)
    parts = pieces()
    for key, (part, _) in parts.items():
        assert part.isValid() and len(part.Solids()) == 1, key
    for a, b in combinations(parts, 2):
        assert overlap(parts[a][0], parts[b][0]) < 1e-5, (a, b)
    assembly = cq.Assembly(name="dual-M23-stator-support")
    for name, (shape, _) in parts.items():
        assembly.add(shape, name=name)
    test_parts = {}
    for (x, r), label in zip(CHANNELS, ("motor", "feedback")):
        # The additional inline mating half is a design allocation.
        test_parts[label + "-connector"] = axial(x, 80, Z, 13, 60)
        test_parts[label + "-mate"] = axial(x, 140, Z, 13, 60)
        test_parts[label + "-jacket"] = axial(x, 200, Z, r, 24)
    for name, shape in test_parts.items():
        for key, (p, _) in parts.items():
            assert overlap(shape, p) < 1e-5, (name, key)
        assembly.add(shape, name=name)
    carrier = cq.Compound.makeCompound([v[0] for v in parts.values()])
    stock = cq.Compound.makeCompound([v[0] for v in joint().values()])
    fits = []
    for clock in range(4):
        oriented = carrier.rotate((0, 0, 0), (0, 0, 1), 90 * clock)
        fits.append(overlap(oriented, stock))
    assert max(fits) < 1e-5
    assembly.export(str(DEST / "carrier.step"))
    for key in ("stator-carrier", "shell-cap", "jacket-cap", "post-cap-1"):
        cq.exporters.export(parts[key][0], str(DEST / (key + ".step")))
    reopened = cq.importers.importStep(str(DEST / "carrier.step")).val()
    assert reopened.isValid() and len(reopened.Solids()) == len(parts) + len(test_parts)
    # A straight neutral molding replaces the two jacket liner halves in the guided variant.
    # Rigs must measure its deformed centerline and tangent with the intended cable installed.
    boots = {}
    for (x, r), label in zip(CHANNELS, ("motor", "feedback")):
        outer = axial(x, 212, Z, r + 1.5, 12).fuse(
            cq.Solid.makeCone(
                r + 3.0, r + 1.0, 120.0, cq.Vector(x, 224, Z), cq.Vector(0, 1, 0)
            )
        )
        sleeve = outer.cut(axial(x, 211, Z, r, 134)).clean()
        for key, (part, _) in parts.items():
            if not (key.startswith("jacket-") and key.endswith("liner")):
                assert overlap(sleeve, part) < 1e-5, key
        for key, part in test_parts.items():
            assert overlap(sleeve, part) < 1e-5, key
        weight = sleeve.Volume() * 1150e-9
        assert weight < 0.015
        boots[label] = dict(
            mass_kg=weight,
            free_length_mm=120,
            wall_mm=[3, 1],
            shank_mm=12,
            bore_mm=2 * r,
        )
        cq.exporters.export(sleeve, str(DEST / (label + "-boot.step")))
    model_parts = {
        k: v[0]
        for k, v in parts.items()
        if not (k.startswith("jacket-") and k.endswith("liner"))
    }
    model_parts.update(test_parts)
    for name, part in model_parts.items():
        cq.exporters.export(
            part, str(DEST / (name + ".stl")), tolerance=0.12, angularTolerance=0.15
        )
    # Check removal travel after releasing the jacket clamp and retracting the extension.
    for (x, _), label in zip(CHANNELS, ("motor", "feedback")):
        for stroke in range(0, 12):
            shifted = test_parts[label + "-mate"].translate((0, stroke, 0))
            for key, (part, _) in parts.items():
                assert overlap(shifted, part) < 1e-5, (label, key, stroke)
    mass = inertia(parts)
    data = dict(
        unwindowed_support_kg=inertia(pieces(False))["mass_kg"],
        boot_moldings=boots,
        routed_scene_solids=list(model_parts),
        checked_retraction_mm=11,
        parts=len(parts),
        step_solids=len(reopened.Solids()),
        support=mass,
        post_clock_interference_mm3=fits,
        accessories_excluded_from_mass=list(test_parts),
        allocation={
            "connector_od_mm": 26,
            "connector_length_mm": 60,
            "mating_half_length_mm": 60,
            "shell_y_mm": [80, 140],
            "mate_y_mm": [140, 200],
            "free_drop_start_local_mm": [[x, 224, Z] for x, _ in CHANNELS],
        },
        component_mass_kg={k: s.Volume() * d * 1e-9 for k, (s, d) in parts.items()},
    )
    (DEST / "carrier.json").write_text(json.dumps(data, indent=2) + "\n")
    print(mass["mass_kg"], fits)


if __name__ == "__main__":
    main()
