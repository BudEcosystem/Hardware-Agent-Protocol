"""Verify the two common bench cord guides in the issued upright orientation."""

import sys, hashlib, json, tempfile, subprocess, re
from pathlib import Path
import trimesh

P = Path(__file__).resolve().parent
reports = {}
with tempfile.TemporaryDirectory() as folder:
    for k in ("RR07", "RR08"):
        filename = P / "cad" / (k + ".stl")
        m = trimesh.load(filename, force="mesh")
        assert m.is_watertight and m.is_winding_consistent and len(m.split()) == 1
        job = Path(folder) / (k + ".gcode")
        opts = [
            "--export-gcode",
            "--no-binary-gcode",
            "--bed-shape",
            "0x0,250x0,250x210,0x210",
            "--center",
            "125,105",
            "--filament-type",
            "PETG",
            "--filament-diameter",
            "1.75",
            "--filament-density",
            "1.27",
            "--nozzle-diameter",
            ".4",
            "--layer-height",
            ".20",
            "--first-layer-height",
            ".20",
            "--perimeters",
            "3",
            "--fill-density",
            "20%",
            "--support-material",
            "--support-material-buildplate-only",
            "--output",
            str(job),
            str(filename),
        ]
        subprocess.run([sys.argv[1], *opts], check=True, capture_output=True)
        raw = job.read_bytes()
        g = raw.decode()
        layers = g.count(";LAYER_CHANGE")
        metric = lambda key: re.search(
            r"^; " + re.escape(key) + r" = (.+)$", g, re.M
        ).group(1)
        assert layers > 100
        reports[k] = {
            "stl_sha256": hashlib.sha256(filename.read_bytes()).hexdigest(),
            "closed_connected_solids": 1,
            "bounding_box_mm": m.extents.tolist(),
            "build_orientation": "world Z up, auto-centered on bed",
            "slicer": g.splitlines()[0],
            "layer_count": layers,
            "actual_filament_g_including_support": float(metric("filament used [g]")),
            "filament_mm": float(metric("filament used [mm]")),
            "machine_time": metric("estimated printing time (normal mode)"),
            "gcode_sha256": hashlib.sha256(raw).hexdigest(),
            "filament": "1.75 mm PETG at 1.27 g/cm³, 3 perimeters, .20 mm layer, 20% fill, build plate supports",
            "qualification": "Real guide bores require support cleanup, go/no-go gauge and physical bench-attachment test.",
        }
(P / "review/guide-slices.json").write_text(json.dumps(reports, indent=2) + "\n")
