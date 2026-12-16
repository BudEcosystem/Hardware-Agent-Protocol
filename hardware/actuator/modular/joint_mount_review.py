"""Create CAD-derived render placements and print-fit STL set for the current arm review."""

import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import tempfile

import cadquery as cq
import numpy as np
from cad import link, elbow, clock_pin
from joint_mount import produced_parts, moving_piece
from kit import Layout, transform

B = Path(__file__).resolve().parent / "generated/post-mount"
OUT = B / "review"
C = B / "dynamic-loads/power/brake-faults/coupon"


def read(path):
    return json.loads(path.read_text())


def build():
    OUT.mkdir(exist_ok=True)
    lay = Layout.read(B / "layout.json")
    mission = read(B / "dynamic-loads/power/brake-faults/microscope/bead/result.json")
    assert mission["assembly"] == lay.identity
    pose = next(
        m["target"] for m in mission["arm_moves"] if m["phase"] == "insert focus"
    )
    source = read(B / "placement.json")
    stock = produced_parts()
    views = {}

    def placement(layout, angles, explode=0, fasteners=True):
        frames = layout.frames(angles)[0]
        q = iter(angles)
        pieces = []
        delta = np.zeros(3)
        for i, ((kind, _), T) in enumerate(zip(layout.modules, frames), 1):
            T = T.copy()
            if i > 1:
                delta += T[:3, 2] * explode
            T[:3, 3] += delta
            if kind == "joint":
                spin = T @ transform(roll_z=next(q))
                for name in stock:
                    pieces.append(
                        [
                            f"{i:02}-{kind}-{name}",
                            kind + "/" + name,
                            (spin if moving_piece(name) else T).tolist(),
                        ]
                    )
            else:
                for name in (kind, kind + "-key"):
                    pieces.append(
                        [f"{i:02}-{kind}-{name}", kind + "/" + name, T.tolist()]
                    )
            if i > 1 and fasteners:
                for _, part, orig in [
                    row for row in source if row[0].startswith(f"seam-{i-1}-")
                ]:
                    home_t = lay.frames([0] * lay.axes)[0][i - 1]
                    local = np.linalg.inv(home_t) @ np.array(orig)
                    posed = T @ local
                    posed[:3, 3] -= T[:3, 2] * explode * 0.45
                    pieces.append([f"seam-{len(pieces)}", part, posed.tolist()])
        return pieces

    views["pickup-arm"] = placement(lay, pose)
    views["exploded-arm"] = placement(lay, pose, 70)
    six = Layout.read(B / "six-axis/layout.json")
    views["six-axis"] = placement(
        six, read(B / "six-axis/readback.json")["pose_deg"], fasteners=False
    )
    part_view = []
    for n in stock:
        T = np.eye(4)
        if n.startswith("rear-screw"):
            shift = -55
        elif n.startswith("rear-washer"):
            shift = -32
        elif n == "rear-plate":
            shift = -15
        elif n.startswith("post-"):
            shift = 19
        elif n == "mount-ring":
            shift = 65
        elif n.startswith("housing-"):
            shift = 184 if "screw" in n else 165
        elif n.startswith("drive-"):
            shift = 143
        elif n == "output-adapter":
            shift = 223
        elif n.startswith("rotor-screw"):
            shift = 253
        else:
            shift = 270
        T[2, 3] = shift
        part_view.append([n, "joint/" + n, T.tolist()])
    views["exploded-joint"] = part_view
    views["brake-coupon"] = read(C / "placement.json")
    assert [
        len(views[k])
        for k in ("pickup-arm", "exploded-arm", "six-axis", "brake-coupon")
    ] == [238, 238, 226, 58]
    (OUT / "render-placements.json").write_text(
        json.dumps(views, separators=(",", ":")) + "\n"
    )
    assets = {
        "rear-plate": (stock["rear-plate"][0], 4),
        "mount-ring": (stock["mount-ring"][0], 4),
        "output-adapter": (stock["output-adapter"][0], 4),
        "male-ended-post": (cq.importers.importStep(str(B / "post-1.step")).val(), 16),
        "link": (link(), 2),
        "elbow": (elbow(), 5),
        "locating-pin": (clock_pin(), 11),
    }
    for n in ("mount", "rotor", "shoe", "yoke"):
        assets["coupon/" + n] = (
            cq.importers.importStep(str(C / (n + ".step"))).val(),
            {"mount": 1, "rotor": 1, "shoe": 4, "yoke": 2}[n],
        )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        render_mesh = {}
        stats = []
        for name, (shape, count) in assets.items():
            bb = shape.BoundingBox()
            part = shape.translate(
                (-(bb.xmax + bb.xmin) / 2, -(bb.ymax + bb.ymin) / 2, -bb.zmin)
            )
            asset = root / (name + ".stl")
            asset.parent.mkdir(parents=True, exist_ok=True)
            cq.exporters.export(
                part, str(asset), tolerance=0.035, angularTolerance=0.12
            )
            # Validate the exported binary mesh after welding coordinates for shared edges.
            typ = np.dtype(
                [("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("attribute", "<u2")]
            )
            with asset.open("rb") as f:
                f.seek(80)
                num = int.from_bytes(f.read(4), "little")
                soup = np.fromfile(f, dtype=typ)["v"]
            vertices, indices = np.unique(
                soup.reshape(-1, 3), axis=0, return_inverse=True
            )
            faces = indices.reshape(-1, 3)
            edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
            _, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
            assert len(faces) == num and np.all(counts == 2), name
            volume = (
                np.einsum(
                    "ij,ij->i", soup[:, 0], np.cross(soup[:, 1], soup[:, 2])
                ).sum()
                / 6
            )
            assert 0.995 < volume / part.Volume() < 1.005, name
            stats.append(
                dict(
                    file=name + ".stl",
                    qty=count,
                    triangles=num,
                    dimensions_mm=np.ptp(vertices, axis=0).round(3).tolist(),
                    mesh_volume_mm3=float(volume),
                    cad_volume_mm3=part.Volume(),
                    watertight=True,
                )
            )
            render_mesh[name + " vertices"] = vertices
            render_mesh[name + " faces"] = faces
        (root / "print-inventory.json").write_text(json.dumps(stats, indent=2) + "\n")
        (root / "README.txt").write_text(
            "All STL coordinates are millimetres at 1:1 scale. The seven root files are dimensional fit models for the TA90-A/post-mount-1 pickup arm. The coupon directory contains four additional custom part geometries for the restrained test clamp. Use the inventory for per-assembly quantities. Each part is centered in XY with minimum Z at zero. Inspect orientation and choose supports for your printer. Functional arm and brake qualification require the specified machined metals, fits and purchased hardware. STEP models use simplified thread gauges.\n"
        )
        with ZipFile(OUT / "print-fit-parts.zip", "w", ZIP_DEFLATED) as archive:
            for f in sorted(root.rglob("*")):
                if f.is_file():
                    archive.write(f, f.relative_to(root))
        np.savez_compressed(OUT / "print-mesh.npz", **render_mesh)
        (OUT / "print-inventory.json").write_text(json.dumps(stats, indent=2) + "\n")


if __name__ == "__main__":
    build()
