"""Check the manufacture-intent pinion's actual screw helix, seat and assembly sequence."""

from hashlib import sha256
import importlib.util
import json
import math
from pathlib import Path
import bpy
import numpy as np
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
R = HERE / "review"
sp = importlib.util.spec_from_file_location(
    "service_extra_checks", HERE.parent / "motor-cartridge/verify.py"
)
v = importlib.util.module_from_spec(sp)
sp.loader.exec_module(v)
data = bpy.data.objects
pin = data["Service | 17T steel split pinion"]
scr = data["Service | DIN84 M1.2 x 4"]
pintri = v.tris(pin)
st = v.tris(scr)
# Isolate both far-jaw and active screw threads. The bearing head never participates
# in this contact test, even in the deliberately wrong helical phase control.
axis = np.array([0.0, 1.65, 24.23])
radius = np.linalg.norm(pintri[:, :, 1:] - axis[1:], axis=2)
threadpin = pintri[(pintri[:, :, 0].max(1) > -15.395) & (radius.min(1) < 0.66)]
t = v.tree(threadpin)
sth = st[
    (st[:, :, 0].max(1) > -15.397)
    & (np.linalg.norm(st[:, :, 1:] - axis[1:], axis=2).min(1) < 0.65)
]


def driver_pose(deg, dx):
    T = np.array(Matrix.Rotation(math.radians(deg), 4, "X"))
    T[:3, 3] = axis - T[:3, :3] @ axis + [dx, 0, 0]
    return T


travel = []
for ang in (
    0,
    -30,
    -60,
    -90,
    -120,
    -150,
    -180,
    -270,
    -360,
    -540,
    -720,
    -1080,
    -1800,
    -2880,
    -3600,
    -4320,
):
    x = ang / 360 * 0.25
    pairs = t.overlap(v.tree(sth, driver_pose(ang, x)))
    assert not pairs, (ang, x, len(pairs))
    travel.append([ang, x])
wrong = t.overlap(v.tree(sth, driver_pose(180, 0)))
assert wrong, "wrong-phase thread failed to bind"
# Reuse the released shop sequence: stage the gear 1.25 mm low and slide from
# the open -X side before installing the cover and the motor. Transform fixed
# obstacles into the pinion coordinate system, retaining the full mesh BVHs.
obstacles = [
    o
    for o in data
    if o.type == "MESH"
    and (
        o.name.startswith(("Motor mounting", "Floor mounting"))
        or o.name == "Cartridge | Seat with four-way lead comb"
    )
]
pt = v.tree(pintri)
screw = v.tree(st)
cached = {o.name: v.tris(o) for o in obstacles}
hits = []
checked = 0
gearmin = np.minimum(pintri.reshape(-1, 3).min(0), st.reshape(-1, 3).min(0))
gearmax = np.maximum(pintri.reshape(-1, 3).max(0), st.reshape(-1, 3).max(0))
for dx, dz in [
    *((x, -1.25) for x in np.linspace(-25, 0, 101)),
    *((0, z) for z in np.linspace(-1.25, 0, 11)),
]:
    delta = np.array([dx, 0, dz])
    for name, q in cached.items():
        if np.any(q.reshape(-1, 3).min(0) > gearmax + delta) or np.any(
            q.reshape(-1, 3).max(0) < gearmin + delta
        ):
            continue
        ob = v.tree(q - delta)
        if ob.overlap(pt) or ob.overlap(screw):
            hits.append((name, float(dx), float(dz)))
    checked += 1
assert not hits, hits[:5]
out = {
    "native_sha256": sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    "off_shell_insertion_poses": checked,
    "hits": hits,
    "proper_helical_withdrawal_degrees_and_axial_mm": travel,
    "held_axial_wrong_phase_deg": 180,
    "wrong_phase_crossing_triangle_pairs": len(wrong),
}
(R / "service-check.json").write_text(json.dumps(out, indent=2) + "\n")
print(out, flush=True)
