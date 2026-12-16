"""Seat the manufactured six-axis arm on the keyed base and check the new contacts."""

from hashlib import sha256
from itertools import combinations, product
import json

import cadquery as cq

from joint_mount_chd_foundation import CHD, material_overlap


def solids(path):
    return {
        name.rsplit("/", 1)[-1]: shape.moved(loc)
        for shape, name, loc, _ in cq.Assembly.load(str(path))
    }


def build():
    folder = CHD.parent / "chd-25"
    out = folder / "foundation"
    out.mkdir(exist_ok=True)
    source = CHD / "foundation/root-installation.step"
    base = solids(source)
    del base["CHD root joint"]
    arm_path = folder / "six-axis.step"
    arm = solids(arm_path)
    assert len(arm) == 294 and len(base) == 19
    tested = 0
    bounds = {name: shape.BoundingBox() for name, shape in (base | arm).items()}
    for a, b in [*product(base, arm), *combinations(base, 2)]:
        x, y = bounds[a], bounds[b]
        if any(
            getattr(x, k + "max") < getattr(y, k + "min") - 1e-6
            or getattr(y, k + "max") < getattr(x, k + "min") - 1e-6
            for k in "xyz"
        ):
            continue
        overlap = material_overlap(base[a], base[b] if b in base else arm[b])
        if overlap > 1e-6:
            raise ValueError((a, b, overlap))
        tested += 1
    fixed = cq.Compound.makeCompound(
        [base[k] for k in ("Base clock pin", "Scalloped foot", "Support plate")]
    )
    joint = cq.Compound.makeCompound(
        [s for k, s in arm.items() if k.startswith("01-joint-")]
    )
    for height in (15, 7.6, 3.5, 2, 1, 0.1, 0):
        assert material_overlap(joint.translate((0, 0, height)), fixed) < 1e-6
    misclock = material_overlap(joint.rotate((0, 0, 0), (0, 0, 1), 45), fixed)
    assert misclock > 100
    mounted = cq.Assembly(name="CHD25 first bench on keyed base")
    for name, shape in (base | arm).items():
        mounted.add(shape, name=name)
    target = out / "six-axis-on-base.step"
    mounted.save(str(target))
    restored = solids(target)
    assert restored.keys() == (base | arm).keys()
    for name, s in (base | arm).items():
        assert len(restored[name].Solids()) == 1
        assert (s.Center() - restored[name].Center()).Length < 1e-6
    rows = {}
    for name, s in base.items():
        # Nominal 6061 foot, steel support and steel screw/key gauges.
        rows[name] = dict(
            mass_kg=s.Volume() * (2.70e-6 if name == "Scalloped foot" else 7.85e-6),
            center_mm=s.Center().toTuple(),
        )
    data = dict(
        sha256={
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in (source, arm_path, target)
        },
        solids=len(restored),
        new_pairs_screened=len(base) * len(arm) + len(list(combinations(base, 2))),
        exact_boolean_pairs=tested,
        misclock_overlap_mm3=misclock,
        stationary_parts=rows,
    )
    (out / "cad-fit.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    build()
