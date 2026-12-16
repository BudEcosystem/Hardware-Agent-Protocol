"""Slice each distinct tray member in the supplied flat-bed orientation."""

import argparse
import importlib.util
import json
import subprocess
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "magazine_slicing", HERE.parent / "magazine-travel/slice_check.py"
)
slicing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slicing)

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--slicer", default="prusa-slicer")
    args = p.parse_args()
    out = HERE / "review/print"
    parts = []
    for name, instances in (("deck", 1), ("foot", 4)):
        part = slicing.inspect(args.slicer, out / (name + ".stl"), 0.4, 0.2, False)
        part["installed_quantity"] = instances
        parts.append(part)
    with tempfile.TemporaryDirectory() as tmp:
        toolpaths = []
        for part in parts:
            stl = out / part["stl"]
            code = Path(tmp) / (stl.stem + ".gcode")
            subprocess.run(
                [
                    args.slicer,
                    "--export-gcode",
                    "--no-binary-gcode",
                    "--bed-shape",
                    "0x0,250x0,250x210,0x210",
                    "--center",
                    "125,105",
                    "--nozzle-diameter",
                    "0.4",
                    "--layer-height",
                    "0.2",
                    "--first-layer-height",
                    "0.2",
                    "--perimeters",
                    "3",
                    "--fill-density",
                    "25%",
                    "--filament-type",
                    "PETG",
                    "--temperature",
                    "240",
                    "--first-layer-temperature",
                    "240",
                    "--bed-temperature",
                    "80",
                    "--first-layer-bed-temperature",
                    "80",
                    "--skirts",
                    "0",
                    "--output",
                    str(code),
                    str(stl),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            assert code.read_text().count(";LAYER_CHANGE") == part["layers"]
            toolpaths.append(code)
        with zipfile.ZipFile(
            out / "toolpaths.zip", "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for code in toolpaths:
                archive.write(code, code.name)
    (out / "slice-results.json").write_text(
        json.dumps(
            dict(
                parts=parts,
                scope="PrusaSlicer toolpaths for geometry. No fabricated tray, creep, deflection or finished threads were tested.",
            ),
            indent=2,
        )
        + "\n"
    )
