"""Matched orientation and native PrusaSlicer purchase masses; no implied fabrication quote."""

from pathlib import Path
import hashlib
import re
import subprocess
import sys
import tempfile
import json
import trimesh

P = Path(__file__).resolve().parent


def run(slicer):
    jobs = {}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        old = trimesh.creation.box([99, 131, 3])
        old.apply_translation([49.5, 65.5, 1.5])
        old.export(base / "original-bottom-deck.stl")
        names = ["CR1_base", "CR2_keeper", "original-bottom-deck"]
        for name in names:
            path = (base if name == names[-1] else P / "cad") / (name + ".stl")
            mesh = trimesh.load(path, force="mesh")
            assert (
                mesh.is_watertight
                and mesh.is_winding_consistent
                and len(mesh.split()) == 1
            ), name
            g = base / (name + ".gcode")
            cmd = [
                slicer,
                "--export-gcode",
                "--no-binary-gcode",
                "--bed-shape",
                "0x0,250x0,250x210,0x210",
                "--center",
                "125,105",
                "--filament-type",
                "PETG",
                "--filament-density",
                "1.27",
                "--filament-diameter",
                "1.75",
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
                str(g),
                str(path),
            ]
            subprocess.run(cmd, check=True, capture_output=True)
            s = g.read_text()

            def metric(key):
                return re.search(r"^; " + re.escape(key) + r" = (.*)$", s, re.M)[1]

            jobs[name] = dict(
                stl_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                bounds_mm=mesh.extents.tolist(),
                volume_mm3=mesh.volume,
                print_g=float(metric("filament used [g]")),
                print_time=metric("estimated printing time (normal mode)"),
                layers=s.count(";LAYER_CHANGE"),
                closed_connected_solids=1,
            )
    jobs["comparison"] = {
        "deck_reference": "99×131×3 mm exact donor deck only. Original bronze rails, elastomer feet and 36 polymer lips excluded. Same filament and setup for all three jobs.",
        "PETG_g": round(sum(jobs[k]["print_g"] for k in names[:2]), 2),
        "prior_deck_g": jobs[names[-1]]["print_g"],
        "settings": "PrusaSlicer 2.7.2, 1.75 mm PETG 1.27 g/cm³, 0.4 mm nozzle, 0.20 mm layers, 3 perimeters, 20% infill, build plate supports.",
    }
    (P / "review/slices.json").write_text(json.dumps(jobs, indent=2) + "\n")


if __name__ == "__main__":
    run(sys.argv[1])
