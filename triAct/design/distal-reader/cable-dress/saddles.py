"""Manufacturing master for the lamp and desk crossing guides. XY is the print face."""

from pathlib import Path
from importlib import import_module
import argparse
import json
import sys
import numpy as np
import cadquery as cq

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[3]))
from route import CROSSING_Z, SADDLE_BASE_Z  # noqa: E402


def make(slicer, basename, base_z):
    directory = ROOT / "cad"
    directory.mkdir(exist_ok=True)
    z = CROSSING_Z - base_z
    # A broad base tapers to two elastic fingers around a round-bottom trough.
    # The opening sits above both lighting wires. Y on the print face is installed height.
    foot = min(2.1, z - 1.67)
    right = [
        (9, 0),
        (9, foot * 0.75),
        (8.5, foot),
        (6.4, foot),
        (3.9, max(1.85, z - 8)),
        (3.35, z + 2.0),
        (2.70, z + 4.20),
        (2.04, z + 4.58),
        (1.25, z + 3.36),
        (1.25, z + 3.08),
        (2.05, z + 2.38),
        (2.05, z + 0.20),
    ]
    wp = cq.Workplane("XY").moveTo(-9, 0).polyline(right, includeCurrent=True)
    wp = wp.threePointArc((0, z - 1.62), (-2.05, z + 0.20))
    wp = wp.polyline(
        [(-x, y) for x, y in reversed(right[1:-1])], includeCurrent=True
    ).close()
    s = wp.extrude(9).val()
    assert s.isValid() and len(s.Solids()) == 1
    step = directory / (basename + ".step")
    stl = directory / (basename + ".stl")
    cq.exporters.export(s, str(step))
    cq.exporters.export(s, str(stl), tolerance=0.007, angularTolerance=0.06)
    verts, tris = s.tessellate(0.007, 0.06)
    np.savez_compressed(
        directory / (basename + ".npz"),
        v=np.array([p.toTuple() for p in verts]),
        f=np.array(tris, dtype=np.int32),
    )
    inspect = import_module("triAct.design.magazine-travel.slice_check").inspect
    row = inspect(slicer, stl, 0.4, 0.15, False)
    assert abs(row["volume_mm3"] - s.Volume()) < s.Volume() * 0.003
    row.update(
        quantity=1,
        material="PETG fit trial",
        cad_volume_mm3=s.Volume(),
        installed_usb_center_above_pad_mm=z,
        footprint_mm=[18, 9],
        neck_clear_mm=2.50,
        channel_depth_below_USB_center_mm=1.62,
        positioning="STL print face flat. Rotate thickness onto cable axis on installation.",
    )
    return row


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--slicer", default="prusa-slicer")
    args = p.parse_args()
    result = {
        name: make(args.slicer, name, z)
        for name, z in zip(
            ("lamp-crossing-saddle", "desk-crossing-saddle"), SADDLE_BASE_Z
        )
    }
    (ROOT / "cad/slice.json").write_text(json.dumps(result, indent=2) + "\n")
