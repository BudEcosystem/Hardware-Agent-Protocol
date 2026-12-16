"""Two fixed bench guides supplied as STEP/fit-print STLs. Thread before crimping GH plugs."""

from pathlib import Path
import json
import numpy as np
import cadquery as cq
from solids import box, unite

P = Path(__file__).resolve().parent


def build():
    q = np.load(P / "cad/branches.npz")
    meshes = {}
    result = {}
    for key, x in [("RR07", 210.0), ("RR08", 280.0)]:
        pts = []
        directions = []
        lines = []
        for name in q.files:
            w = q[name]
            i = np.argmin(abs(w[:, 0] - x))
            d = w[i + 2] - w[i - 2]
            d /= np.linalg.norm(d)
            p = w[i] + (x - w[i, 0]) / d[0] * d
            pts.append(p)
            directions.append(d)
            lines.append(w)
        pts = np.asarray(pts)
        y0 = pts[:, 1].min() - 4.8
        y1 = pts[:, 1].max() + 4.8
        z = pts[:, 2].max() + 3.9
        solid = unite(
            box(x - 2.15, x + 2.15, y0, y1, 1.5, z),
            box(x - 9.5, x + 9.5, y0 - 1.8, y1 + 1.8, 0, 2.1),
        )
        if key == "RR08":
            # Step over the complete original six-line auxiliary optical loom,
            # including its outside braid and both bench-level returns.
            solid = solid.cut(box(x - 10, x + 10, 173.75, 185.90, -1, 12.5))
        for p, d in zip(pts, directions):
            solid = solid.cut(
                cq.Solid.makeCylinder(
                    1.92, 10.0, cq.Vector(*(p - 5 * d)), cq.Vector(*d)
                )
            )
        assert solid.isValid() and len(solid.Solids()) == 1
        vv, ff = solid.tessellate(0.02, 0.07)
        meshes[key + "v"] = np.array([a.toTuple() for a in vv])
        meshes[key + "f"] = np.asarray(ff)
        cc = P / "cad"
        cq.exporters.export(solid, str(cc / (key + ".step")))
        cq.exporters.export(
            solid, str(cc / (key + ".stl")), tolerance=0.04, angularTolerance=0.08
        )
        maxerr = 0.0
        for p, d, line in zip(pts, directions, lines):
            k = line[abs(line[:, 0] - x) < 2.25] - p
            maxerr = max(
                maxerr, float(np.linalg.norm(k - (k @ d)[:, None] * d, axis=1).max())
            )
        spacing = min(
            np.linalg.norm(p - r) for i, p in enumerate(pts) for r in pts[i + 1 :]
        )
        result[key] = {
            "section_X_mm": x,
            "bore_radius_mm": 1.92,
            "bore_chord_residual_mm": maxerr,
            "nominal_jacket_clearance_mm": 1.92 - 1.5 - maxerr,
            "cross_section_centre_spacing_minimum_mm": float(spacing),
            "volume_mm3": solid.Volume(),
            "workshop": "Thread undressed cable before crimping and positively secure the two-foot base to the bench using removable mounting tape or clamps; adhesive/load rating to be qualified.",
        }
    (P / "review/guide.json").write_text(json.dumps(result, indent=2) + "\n")
    np.savez_compressed(P / "cad/guides.npz", **meshes)


if __name__ == "__main__":
    build()
