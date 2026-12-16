"""Machine two corrected stationary ID-21 parts without moving its optical plane."""

from pathlib import Path
import numpy as np
import cadquery as cq

P = Path(__file__).resolve().parent


def rod(a, b, r):
    a, b = np.array(a), np.array(b)
    d = b - a
    return cq.Solid.makeCylinder(
        r, float(np.linalg.norm(d)), cq.Vector(*a), cq.Vector(*d)
    )


x, y = 46.0, 24.0
target = (65.0, 23.0)
z = 171.65
bond = rod((x, y, 155), (x, y, 155.13), 2.95)
foot = (
    rod((x, y, 155.13), (x, y, 171.85), 1.80)
    .fuse(
        rod((x, y, 155.13), (x, y, 156.23), 2.95),
        rod((x, y, z), (*target, z), 1.05),
        cq.Solid.makeBox(
            7.70, 7.70, 0.90, cq.Vector(target[0] - 3.85, target[1] - 3.85, 171.85)
        ),
    )
    .clean()
)
ass = cq.Assembly()
data = {}
for name, obj in [("standoff", foot), ("bondline", bond)]:
    assert obj.isValid() and len(obj.Solids()) == 1
    ass.add(obj, name=name)
    vs, fs = obj.tessellate(0.045, 0.08)
    data[name + "v"] = np.array([v.toTuple() for v in vs])
    data[name + "f"] = np.array(fs)
np.savez_compressed(P / "replacement.npz", **data)
ass.save(str(P / "Fixed 21 rear target.step"))
