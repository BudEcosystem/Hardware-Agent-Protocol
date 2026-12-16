"""Prepare the handed cheek, native envelopes and STL inspection for cabinet parts."""

import json
import cadquery as cq
import trimesh
from joint_mount_chd_cabinet_guide import DEST
from joint_mount_chd_cabinet_guide_cad import split_guide


def run():
    parts = split_guide()
    out = []
    for name, v in parts.items():
        b = v.BoundingBox()
        out.append(
            dict(name=name, lo=[b.xmin, b.ymin, b.zmin], hi=[b.xmax, b.ymax, b.zmax])
        )
    (DEST / "component-boxes.json").write_text(json.dumps(out, indent=2) + "\n")
    right = parts["slice-4"]
    cq.exporters.export(right, str(DEST / "opposite-cheek.step"))
    right = right.rotate((0, 0, 0), (1, 0, 0), 90)
    b = right.BoundingBox()
    right.translate(
        (-(b.xmax + b.xmin) / 2, -(b.ymax + b.ymin) / 2, -b.zmin)
    ).exportStl(
        str(DEST / "opposite-cheek-fit.stl"), tolerance=0.03, angularTolerance=0.08
    )
    checks = {}
    for p in [DEST.parent / "carrier-fit.stl", *DEST.glob("*-fit.stl")]:
        mesh = trimesh.load_mesh(p)
        assert (
            mesh.is_watertight
            and mesh.is_winding_consistent
            and mesh.body_count == 1
            and abs(mesh.bounds[0, 2]) < 1e-5
        )
        native = cq.importers.importStep(
            str(p.with_name(p.name.replace("-fit.stl", ".step")))
        ).val()
        err = abs(mesh.volume / native.Volume() - 1)
        assert err < 0.002
        checks[p.name] = dict(
            triangles=len(mesh.faces),
            extent_mm=mesh.extents.tolist(),
            native_volume_mm3=native.Volume(),
            stl_relative_volume_error=err,
        )
    (DEST / "print-readback.json").write_text(json.dumps(checks, indent=2) + "\n")


if __name__ == "__main__":
    run()
