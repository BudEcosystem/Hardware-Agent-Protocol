"""Extract the accessible R4 actuator contour from the manufacturer's STEP, in mm."""

import argparse
import hashlib
import json
import math
from pathlib import Path

import cadquery as cq
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

P = Path(__file__).resolve().parent
URL = "https://configured-product-images.s3.amazonaws.com/stp3dmodels/R4AxxxxxxFF0.stp"


def main(path):
    switch = cq.importers.importStep(str(path)).val()
    probe = IntCurvesFace_ShapeIntersector()
    probe.Load(switch.wrapped, 1e-7)

    def heights(x, y):
        probe.Perform(gp_Lin(gp_Pnt(x, y, -30), gp_Dir(0, 0, 1)), 0, 70)
        return [probe.Pnt(i).Z() for i in range(1, probe.NbPnt() + 1)]

    panel_z = min(heights(15, 6.3))
    axes = []
    for face in switch.Faces():
        a = BRepAdaptor_Surface(face.wrapped, True)
        if a.GetType() == GeomAbs_Cylinder:
            c = a.Cylinder()
            if abs(c.Axis().Direction().Y()) > 0.999:
                p = c.Axis().Location()
                axes.append((p.X(), p.Z(), c.Radius()))
    pivot = next((x, z) for x, z, r in axes if abs(x) < 0.01 and abs(r - 1.5) < 0.001)
    curve = next((x, z) for x, z, r in axes if 42.24 < r < 42.26)
    tilt = math.degrees(math.atan2(curve[0] - pivot[0], curve[1] - pivot[1]))
    samples = []
    for x in np.arange(-11.80, 11.801, 0.05):
        z = max(heights(float(x), 1.7))
        samples.append([round(float(x), 5), round(z - panel_z, 6)])
    report = dict(
        source=URL,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        panel_z=panel_z,
        pivot_xz=[round(pivot[0], 5), round(pivot[1] - panel_z, 5)],
        rocker_half_angle_deg=tilt,
        section_y_mm=1.7,
        section_xz=samples,
    )
    (P / "cad/factory-section.json").write_text(json.dumps(report, indent=1) + "\n")
    print(tilt, pivot, curve, panel_z)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("step", type=Path)
    main(parser.parse_args().step)
