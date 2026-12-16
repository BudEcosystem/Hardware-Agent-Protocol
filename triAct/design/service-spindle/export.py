"""Export machinable STEP solids, DXF orthographic views and Blender tessellation."""

import hashlib, json, sys
from pathlib import Path
import cadquery as cq
from cadquery import exporters
import numpy as np
import ezdxf
from parts import build

P = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    scratch = Path(sys.argv[1])
    scratch.mkdir(parents=True, exist_ok=True)
    out = P / "review"
    out.mkdir(exist_ok=True)
    cad = P / "cad"
    cad.mkdir(exist_ok=True)
    meta = {}
    pack = {}
    ass = cq.Assembly(name="ServiceSpindle")
    solids = build()
    for idx, (name, (s, color, group, custom)) in enumerate(solids.items()):
        key = str(idx)
        ass.add(s, name=name)
        if custom:
            dest = cad / (name + ".step")
            exporters.export(s, str(dest))
            reopened = cq.importers.importStep(str(dest)).val()
            assert (
                reopened.isValid()
                and len(reopened.Solids()) == 1
                and abs(reopened.Volume() - s.Volume()) < 0.001
            ), (name, s.Volume(), reopened.Volume())
        v, faces = s.tessellate(0.012, 0.085)
        pack[key + "v"] = np.array([p.toTuple() for p in v], dtype=np.float64)
        pack[key + "f"] = np.array(faces, dtype=np.int32)
        meta[key] = dict(
            name=name,
            color=color,
            group=group,
            volume_mm3=s.Volume(),
            single_solid=True,
        )
        print(name, round(s.Volume(), 3), flush=True)
    assembly_path = cad / "Service spindle assembly.step"
    ass.save(str(assembly_path))
    assembly = cq.importers.importStep(str(assembly_path)).val()
    combined_volume = sum(part["volume_mm3"] for part in meta.values())
    assert assembly.isValid() and len(assembly.Solids()) == len(meta)
    assert abs(assembly.Volume() - combined_volume) < 0.015

    np.savez_compressed(scratch / "parts.npz", **pack)
    (scratch / "parts.json").write_text(json.dumps(meta))
    # True-plane CAD sections (native model axes) for setup and the two D sections.
    doc = ezdxf.new("R2010")
    doc.units = 4
    ms = doc.modelspace()
    for lay in ("SHAFT", "COLLAR", "UPPER_D", "BRIDGE", "FORK"):
        doc.layers.new(lay)
    for tag, name, plane, origin, offset in [
        ("SHAFT", "01 Integral output spindle", "XZ", (0, 0, 0), (0, 0)),
        ("COLLAR", "02 Sliding D dog collar", "XY", (0, 0, 30.5), (30.0, 0)),
        ("UPPER_D", "01 Integral output spindle", "XY", (0, 0, 46.0), (45.0, 0)),
        ("BRIDGE", "06 Lower bearing bridge", "XY", (0, 0, 22.0), (75, 0)),
        ("FORK", "03 Tapped selector fork", "XY", (0, 0, 32.0), (105.0, 0)),
    ]:
        section = (
            cq.Workplane(plane, origin=origin)
            .newObject([solids[name][0]])
            .section()
            .val()
        )
        for edge in section.Edges():
            pp, _ = edge.sample(max(2, round(edge.Length() / 0.07)))
            points = [
                (
                    (p.x if plane == "XZ" else p.x) + offset[0],
                    (p.z if plane == "XZ" else p.y) + offset[1],
                )
                for p in pp
            ]
            ms.add_lwpolyline(points, dxfattribs={"layer": tag})
    doc.saveas(cad / "Manufacturing sections.dxf")
    (out / "cad-check.json").write_text(
        json.dumps(
            {
                "unit": "mm",
                "solids": meta,
                "sha256": {p.name: sha(p) for p in sorted(cad.iterdir())},
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
