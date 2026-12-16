"""Two double-leaf sprung shoes and one longitudinal spring heel, all mounted on the gripper."""

import json
import numpy as np
import cadquery as cq
from solids import P, T, box, cyl, hole, union, fast

SX = -39.6
L = 8.3


def shoe(sign, d):
    def W(x, y, z):
        return (x, -32 + sign * y, z)

    def block(x, r, z, dx, dr, dz):
        y0 = min(-32 + sign * r, -32 + sign * (r + dr))
        return box(x, y0, z, dx, dr, dz)

    rows = {}
    # Two fixed-guided flexures give a parallel face and retain load when the
    # held glass shifts while the stage retainer closes.
    for j, y0 in enumerate((12.94, 13.29), 1):
        pts = []
        for xx in np.linspace(0, 1, 23):
            bump = d * xx * xx * (3 - 2 * xx)
            pts.append((SX + L * xx, -32 + sign * (y0 + bump)))
        plus = [(x, y + 0.0375) for x, y in pts]
        minus = [(x, y - 0.0375) for x, y in pts]
        rows[f"FD21 leaf {j}"] = (
            cq.Workplane("XY", origin=(0, 0, 155.40))
            .polyline(plus + minus[::-1])
            .close()
            .extrude(1.20)
            .val()
        )
    roots = block(-43, 12.27, 155.35, 3.46, 1.46, 1.30)
    for xx in (-42.30, -40.52):
        roots = hole(roots, xx, -32 + sign * 12.1, 156, 0.46, 2.3, (0, sign, 0))
    rows["FD21 fixed leaf block"] = roots
    for k, xx in enumerate((-42.30, -40.52), 1):
        rows[f"FD21 clamp screw {k}"] = union(
            cyl(xx, -32 + sign * 12.46, 156, 0.48, 3.16, (0, sign, 0)),
            cyl(xx, -32 + sign * 15.53, 156, 0.88, 0.45, (0, sign, 0)),
        )
    rows["FD21 flexure shoe"] = block(SX + L - 0.035, 12.28 + d, 155.36, 2.12, 1.15, 1.28)
    rows["FD21 silicone edge"] = block(SX + L - 0.02, 12.02 + d, 155.51, 2.07, 0.27, 0.98)
    return rows


def heel(d):
    # Two parallel, vertical leaves deflect along X; root bolted to the
    # travelling cantilever, entirely behind the glass's short face.
    parts = {}
    L = 7.8
    for i, x0 in enumerate((-38.38, -38.77), 1):
        pts = []
        for a in np.linspace(0, 1, 22):
            z = 164.15 - a * L
            x = x0 - d * a * a * (3 - 2 * a)
            pts.append((x, z))
        pp = [(x + 0.025, z) for x, z in pts] + [(x - 0.025, z) for x, z in pts[::-1]]
        parts[f"FD22 longitudinal leaf {i}"] = (
            cq.Workplane("XZ", origin=(0, -31.0, 0)).polyline(pp).close().extrude(2.0).val()
        )
    parts["FD22 heel shoe"] = box(-38.94 - d, -33.3, 155.55, 1.81, 2.6, 0.84)
    parts["FD22 urethane end pad"] = box(-37.14 - d, -33.3, 155.56, 0.24, 2.6, 0.82)
    blk = union(
        box(-39.0, -33.35, 164.10, 0.95, 2.7, 3.05),
        box(-57.8, -33.78, 166.90, 19.75, 3.56, 0.75),
        box(-57.8, -33.78, 163.50, 2.60, 3.56, 3.9),
    )
    blk = hole(blk, -56.50, -32, 163.48, 0.73, 4.30)
    parts["FD22 bolted heel bracket"] = blk
    parts["FD22 M1.4 mounting screw"] = union(
        cyl(-56.50, -32, 161.95, 0.67, 5.70), cyl(-56.50, -32, 167.64, 1.08, 0.54)
    )
    return parts


def fill():
    rows = {}
    arr = {}
    for code, d in [("free", 0.0), ("squeezed", 1.0)]:
        body = {
            **{"near / " + k: v for k, v in shoe(-1, d).items()},
            **{"far / " + k: v for k, v in shoe(1, d).items()},
            **{"heel / " + k: v for k, v in heel(d).items()},
        }
        for i, (k, sh) in enumerate(body.items()):
            n = f"S{i:02d}"
            vs, f = sh.tessellate(0.012, 0.15)
            arr[n + code + "v"] = np.array([a.toTuple() for a in vs])
            arr[n + code + "f"] = np.asarray(f)
            rows[n] = k
            if code == "free" and "screw" not in k:
                cq.exporters.export(
                    sh, str(T / (n + "-" + k.split("/")[-1].strip().replace(" ", "-") + ".step"))
                )
    np.savez_compressed(T / "contact.npz", **arr)
    (T / "contact-index.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    fill()
