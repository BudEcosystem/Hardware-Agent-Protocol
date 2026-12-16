"""Orient four rigid fit samples on the print bed and check their actual toolpaths."""

import argparse
from importlib import import_module
import json
from pathlib import Path
import struct

import numpy as np


ROOT = Path(__file__).resolve().parent
RIGID_PARTS = {
    "iris | Reference rail and collar shoe": ("iris-reference-rail", "z", True),
    "beam | Photo arm lower jaw": ("selector-lower-jaw", "z", False),
    "iris | Lamp housing bipod foot": ("iris-camera-cradle", "z", True),
    "beam | Photo arm bridge cradle and reference rail": (
        "selector-camera-cradle",
        "-x",
        True,
    ),
}


def export(path, points, faces, up):
    # Proper rotation keeps the outward normals and puts the broad clamp face on the bed.
    if up == "-x":
        points = points[:, [2, 1, 0]] * [1, 1, -1]
    triangles = (points - points.min(axis=0))[faces]
    normals = np.cross(
        triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    )
    magnitudes = np.linalg.norm(normals, axis=1)
    keep = magnitudes > 1e-10
    with path.open("wb") as output:
        output.write(b"TriAct rigid fit sample in millimetres".ljust(80, b" "))
        output.write(struct.pack("<I", int(keep.sum())))
        for n, t in zip(normals[keep] / magnitudes[keep, None], triangles[keep]):
            output.write(struct.pack("<12fH", *n, *t.flatten(), 0))


def main(slicer):
    inspect = import_module("triAct.design.magazine-travel.slice_check").inspect
    destination = ROOT / "cad/print-fit"
    destination.mkdir(exist_ok=True)
    parts = json.loads((ROOT / "cad/manifest.json").read_text())
    records = {}
    with np.load(ROOT / "cad/geometry.npz") as geometry:
        for i, part in enumerate(parts):
            if part["name"] not in RIGID_PARTS:
                continue
            name, up, support = RIGID_PARTS[part["name"]]
            path = destination / (name + ".stl")
            export(path, geometry[f"{i}v"].astype(float), geometry[f"{i}f"], up)
            row = inspect(slicer, path, 0.25, 0.10, support)
            row["cad_volume_mm3"] = part["volume_mm3"]
            if abs(row["volume_mm3"] / part["volume_mm3"] - 1) > 0.005:
                raise ValueError(f"Sliced volume disagrees with CAD for {name}")
            records[name] = row
    if len(records) != len(RIGID_PARTS):
        raise ValueError("CAD manifest is missing a named rigid component.")
    (destination / "slice-check.json").write_text(json.dumps(records, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--slicer", default="prusa-slicer")
    main(p.parse_args().slicer)
