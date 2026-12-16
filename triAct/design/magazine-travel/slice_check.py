"""Verify each delivered mm-scale STL in its supplied orientation and slice every layer."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

PROFILES = {
    "six-slot-cassette": (0.40, 0.15, True),
    "keyed-receiver": (0.40, 0.15, False),
    "six-tooth-comb": (0.25, 0.10, True),
    "slide-envelope-gauge": (0.40, 0.10, False),
}


def inspect(slicer, stl, nozzle, layer, support):
    log = subprocess.check_output([slicer, "--info", str(stl)], text=True)
    info = dict(s.split(" = ", 1) for s in log.splitlines() if " = " in s)
    if info["manifold"].strip() != "yes" or int(info["number_of_parts"]) != 1:
        raise ValueError(f"Open shell or disconnected STL: {stl.name}")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "slice.gcode"
        opts = [
            "--layer-height",
            str(layer),
            "--first-layer-height",
            str(layer),
            "--nozzle-diameter",
            str(nozzle),
            "--perimeters",
            "3",
            "--skirts",
            "0",
            "--fill-density",
            "25%",
        ]
        if support:
            opts.append("--support-material")
        subprocess.run(
            [slicer, "--export-gcode", "--no-binary-gcode", *opts, "--output", str(out), str(stl)],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        lines = out.read_text()
    by_layer = lines.split(";LAYER_CHANGE\n")[1:]
    counts = [len(re.findall(r"^G1 .*\b[XY]-?\d.*\bE[\d.]+", chunk, re.M)) for chunk in by_layer]
    if not counts or min(counts) < 1:
        raise ValueError(f"Missing extrusion on {stl.name}")
    return dict(
        stl=stl.name,
        sha256=hashlib.sha256(stl.read_bytes()).hexdigest(),
        parts=1,
        manifold=True,
        nozzle_mm=nozzle,
        layer_mm=layer,
        support_generated=support,
        fill_percent=25,
        perimeters=3,
        dimensions_mm=[round(float(info["size_" + ax]), 4) for ax in "xyz"],
        volume_mm3=round(float(info["volume"]), 3),
        layers=len(counts),
        minimum_extrusion_paths_per_layer=min(counts),
        engine=lines.splitlines()[0].split(" on ")[0],
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slicer", default="prusa-slicer")
    ap.add_argument("--dir", required=True, type=Path)
    a = ap.parse_args()
    results = [inspect(a.slicer, a.dir / (name + ".stl"), *pro) for name, pro in PROFILES.items()]
    j = dict(
        schema="triact.magazine-print/1",
        pass_all=True,
        parts=results,
        limits="Sliced geometry only. Supports, actual glass fit, finished bores and actuation need bench checks.",
    )
    (a.dir / "print-trials.json").write_text(json.dumps(j, indent=2) + "\n")
    print([(r["stl"], r["layers"]) for r in results])


if __name__ == "__main__":
    main()
