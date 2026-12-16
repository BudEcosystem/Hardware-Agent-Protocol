"""Export scale-correct fit trials and independently slice every resulting layer."""

from pathlib import Path
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import zipfile
import math
import trimesh

HERE = Path(__file__).resolve().parent
dest = HERE / "fit-prints"
dest.mkdir(exist_ok=True)
slicer = Path(sys.argv[1]).resolve()
if not slicer.is_file():
    raise SystemExit("Pass the PrusaSlicer executable path")
# This exact two-hole jacket is used, unmodified, at eight additional stations.
with zipfile.ZipFile(HERE.parent / "service-fit/review/Cartridge-shop.zip") as f:
    jacket = f.read("Fit-prints/E01C-AX09-two-hole-jacket.stl")
jacket_stl = dest / "S0-two-hole-jacket.stl"
jacket_stl.write_bytes(jacket)
jm = trimesh.load(jacket_stl, force="mesh")
original_volume = jm.volume
original_bounds = jm.bounds.copy()
jm.merge_vertices(digits_vertex=5)
jm.update_faces(jm.nondegenerate_faces() & jm.unique_faces())
jm.remove_unreferenced_vertices()
assert (
    abs(jm.volume - original_volume) < 0.001
    and abs(jm.bounds - original_bounds).max() < 0.00001
)
jm.export(jacket_stl)
for stem in ("S1-long-fork", "S2-keyed-nutplate", "T1-thumb-key"):
    mesh = trimesh.load(HERE / "cad" / (stem + ".stl"), force="mesh")
    assert mesh.is_watertight and mesh.is_winding_consistent and mesh.body_count == 1
    if stem == "S1-long-fork":
        mesh.apply_transform(
            trimesh.transformations.rotation_matrix(math.pi / 2, [0, 1, 0])
        )
    elif stem == "T1-thumb-key":
        mesh.apply_transform(
            trimesh.transformations.rotation_matrix(math.pi, [1, 0, 0])
        )
    lo, hi = mesh.bounds
    mesh.apply_translation([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]])
    mesh.export(dest / (stem + ".stl"))
report = {}
for stl in sorted(dest.glob("*.stl")):
    mesh = trimesh.load(stl, force="mesh")
    assert mesh.is_watertight and mesh.is_winding_consistent and mesh.body_count == 1
    info = subprocess.check_output([slicer, "--info", stl], text=True)
    assert "manifold = yes" in info and re.search(r"number_of_parts = +1\b", info)
    with tempfile.TemporaryDirectory() as td:
        g = Path(td) / "fit.gcode"
        subprocess.run(
            [
                slicer,
                "--export-gcode",
                "--no-binary-gcode",
                "--nozzle-diameter",
                "0.4",
                "--layer-height",
                "0.15",
                "--first-layer-height",
                "0.15",
                "--perimeters",
                "3",
                "--fill-density",
                "35%",
                "--skirts",
                "0",
                "--support-material",
                "--support-material-threshold",
                "45",
                "--output",
                g,
                stl,
            ],
            check=True,
            capture_output=True,
        )
        content = g.read_text()
        layers = content.split(";LAYER_CHANGE\n")[1:]
        assert layers and all(
            re.search(r"^G1 .*\b[XY][-\d.]+.*\bE[\d.]+", layer, re.M)
            for layer in layers
        )
        height = float(re.search(r"^;Z:([\d.]+)", layers[-1], re.M)[1])
        assert abs(height - mesh.extents[2]) < 0.08
        report[stl.name] = dict(
            sha256=hashlib.sha256(stl.read_bytes()).hexdigest(),
            one_manifold=True,
            extents_mm=mesh.extents.round(5).tolist(),
            sliced_layers=len(layers),
            top_z_mm=height,
            filament_cm3=float(
                re.search(r"filament used \[cm3\] = ([\d.]+)", content)[1]
            ),
            slicer_estimated_time=re.search(
                r"estimated printing time \(normal mode\) = ([^\n]+)", content
            )[1],
        )
(HERE / "review/print-check.json").write_text(
    json.dumps(
        {
            "slicer": "PrusaSlicer 2.7.2",
            "S0_source_STL_SHA256": hashlib.sha256(jacket).hexdigest(),
            "S0_weld_mm": 0.00001,
            "S0_volume_delta_mm3": float(jm.volume - original_volume),
            "setup": "0.4 mm nozzle, 0.15 mm layers, three perimeters, 35% infill, 45 degree supports; dimensions and service clearance trials only",
            "files": report,
        },
        indent=2,
    )
    + "\n"
)
