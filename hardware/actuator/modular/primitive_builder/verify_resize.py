"""Check equal mating faces and the rigid relocation of every part after changing one link length."""

import argparse
import json
from pathlib import Path
import sys

import cadquery as cq
import numpy as np
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from compare import leaves  # noqa: E402


def verify(original, changed):
    def read(folder, name):
        return json.loads((folder / name).read_bytes())

    old = read(original, "recipe.json")
    new = read(changed, "recipe.json")
    if {k: v for k, v in old.items() if k != "link_lengths_mm"} != {
        k: v for k, v in new.items() if k != "link_lengths_mm"
    }:
        raise ValueError("Verify two builds that differ only in straight link length")
    locations = [i + 1 for i, (kind, _) in enumerate(old["modules"]) if kind == "link"]
    lens0 = old.get("link_lengths_mm", [130] * len(locations))
    lens1 = new.get("link_lengths_mm", [130] * len(locations))
    changes = [
        (n, x, y) for n, x, y in zip(locations, lens0, lens1, strict=True) if x != y
    ]
    if len(changes) != 1:
        raise ValueError("Expected exactly one resized link")
    station, l0, l1 = changes[0]
    axis = np.array(read(original, "frames.json")["stations"][station - 1]["input_mm"])[
        :3, 2
    ]
    delta = (l1 - l0) * axis
    oldparts, newparts = leaves(original / "structure.step"), leaves(
        changed / "structure.step"
    )
    if oldparts.keys() != newparts.keys():
        raise ValueError("Component inventory changed")
    worst = 0.0
    for name, part in oldparts.items():
        if name == f"{station:02}-link-link":
            continue
        pos = int(name.split("-")[1]) + 1 if name.startswith("seam-") else int(name[:2])
        v = np.array([p.Center().toTuple() for p in part.Vertices()])
        if pos > station or name == f"{station:02}-link-key":
            v += delta
        b = newparts[name]
        u = np.array([p.Center().toTuple() for p in b.Vertices()])
        if abs(b.Volume() - part.Volume()) > 1e-3 or len(u) != len(v):
            raise ValueError(name)
        worst = max(worst, cKDTree(u).query(v)[0].max(), cKDTree(v).query(u)[0].max())

    def body(folder, length):
        if length == 130:
            return leaves(HERE / "stock/link.step")["link"]
        return cq.importers.importStep(
            str(folder / "custom-parts" / f"link-{float(length)}mm.step")
        ).val()

    b0, b1 = body(original, l0), body(changed, l1)
    residual = []
    for z0, z1 in ((0, 0), (l0 - 10, l1 - 10)):

        def end(part, z):
            box = cq.Solid.makeBox(104, 104, 12, cq.Vector(-52, -52, 0))
            return part.translate((0, 0, -z)).intersect(box)

        a, b = end(b0, z0), end(b1, z1)
        residual.append(a.cut(b).Volume() + b.cut(a).Volume())
    volume_delta = b1.Volume() - b0.Volume()
    expected = np.pi * (22**2 - 16**2) * (l1 - l0)
    if worst > 1e-5 or max(residual) > 1e-4 or abs(volume_delta - expected) > 1e-3:
        raise ValueError(
            "Resized link or a downstream part differs from expected geometry"
        )
    t0, t1 = [
        np.array(read(d, "frames.json")["flange_mm"]) for d in (original, changed)
    ]
    np.testing.assert_allclose(t1[:3, 3] - t0[:3, 3], delta, atol=1e-8)
    np.testing.assert_allclose(t1[:3, :3], t0[:3, :3], atol=1e-9)
    return dict(
        station=station,
        original_mm=l0,
        changed_mm=l1,
        volume_change_mm3=volume_delta,
        flange_shift_mm=float(np.linalg.norm(delta)),
        input_end_symmetric_difference_mm3=residual[0],
        output_end_symmetric_difference_mm3=residual[1],
        other_solids_checked=len(oldparts) - 1,
        maximum_vertex_difference_mm=worst,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("original", type=Path)
    p.add_argument("changed", type=Path)
    args = p.parse_args()
    print(json.dumps(verify(args.original, args.changed), indent=2))
