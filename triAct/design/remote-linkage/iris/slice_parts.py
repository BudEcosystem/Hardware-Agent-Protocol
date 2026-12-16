"""Export the service members in print orientation and run a physical-size toolpath check."""

import argparse
import json
from pathlib import Path
import re
import sys

import cadquery as cq

P = Path(__file__).resolve().parent
sys.path[:0] = [str(P), str(P.parents[1] / "magazine-travel")]
from solids import emit
from slice_check import inspect


def run(binary):
    out = P / "review/print"
    out.mkdir(exist_ok=True)
    result = []
    for n, (s, mat, _kin, process) in emit().items():
        if process != "print":
            continue
        # Print the large crossbeam on its flat aft face, with the shoulder bore along Z;
        # the receiver's hex pocket remains accessible from the shoe side for the pause.
        if n.startswith(("One-piece", "Front reaction", "Front jaw", "Rear jaw")):
            s = s.rotate((0, 0, 0), (1, 0, 0), 90)
        b = s.BoundingBox()
        s = s.translate((-b.xmin, -b.ymin, -b.zmin))
        p = out / (re.sub(r"[^A-Za-z0-9]+", "-", n.lower()).strip("-") + ".stl")
        cq.exporters.export(s, str(p), tolerance=0.025, angularTolerance=0.10)
        trial = inspect(binary, p, 0.40, 0.15, True)
        result.append(
            dict(
                part=n, material="TPU" if mat == "rubber" else "PETG fit print", **trial
            )
        )
    (P / "review/slices.json").write_text(
        json.dumps(
            dict(
                parts=result,
                hardware_test=False,
                scale="millimetres",
                notes="Slicer path continuity only. Print orientation independent from installed CAD. Ream liner and dowel holes to fit, finish clamp pads and select production material against creep.",
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--slicer", default="prusa-slicer")
    run(ap.parse_args().slicer)
