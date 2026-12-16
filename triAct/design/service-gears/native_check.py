"""Recover transverse contours and check the host in a separately reopened Blender assembly."""

import importlib.util
import json
from pathlib import Path
import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
R = HERE / "review"
spec = importlib.util.spec_from_file_location(
    "service_cartridge_checks", HERE.parent / "motor-cartridge/verify.py"
)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
data = bpy.data.objects
pin = data["Service | 17T steel split pinion"]
idler = data["Service | 45T bronze idler with fixed dogs"]
scr = data["Service | DIN84 M1.2 x 4"]
collar = data["Cartridge | One-piece sliding dog collar"]


def read(o):
    return v.tris(o)


g = [pin, idler, scr]


def section(t, z):
    out = []
    t = t[(t[:, :, 2].min(1) < z) & (t[:, :, 2].max(1) > z)]
    a = t
    b = np.roll(t, -1, axis=1)
    on = (a[:, :, 2] < z) != (b[:, :, 2] < z)
    for a, b, use in zip(a, b, on):
        f = (z - a[use, 2]) / (b[use, 2] - a[use, 2])
        out.append((a[use] + f[:, None] * (b[use] - a[use]))[:, :2])
    return np.array(out)


states = {o.name: read(o) for o in g}
lowhigh = {
    o.name: [a.reshape(-1, 3).min(0).tolist(), a.reshape(-1, 3).max(0).tolist()]
    for o, a in [(o, states[o.name]) for o in g]
}
sections = {
    key: section(states[o.name], 27.03)
    for key, o in [("pinion", pin), ("idler", idler)]
}
assert len(sections["pinion"]) > 100 and len(sections["idler"]) > 200
np.savez_compressed(R / "native-sections.npz", **sections)
own_t = {o.name: v.tree(states[o.name]) for o in g}
host = [
    o
    for o in data
    if o.type in ("MESH", "CURVE") and not o.name.startswith("Gauge |") and o not in g
]
positive = []
for o in host:
    pts = read(o)
    b = pts.reshape(-1, 3)
    lo = b.min(0)
    hi = b.max(0)
    if hi[2] < 23.05 or lo[2] > 30.17:
        continue
    ht = v.tree(pts)
    for k in g:
        if np.any(lo > lowhigh[k.name][1]) or np.any(hi < lowhigh[k.name][0]):
            continue
        if ht.overlap(own_t[k.name]):
            positive.append((k.name, o.name))
assert not positive, positive
# Both flank senses engage the three fixed dogs while engaged. At full release,
# test complete angular free rotation plus the height separation bound.
ct = read(collar)
d = own_t[idler.name]


def doghit(angle, h):
    return bool(d.overlap(v.tree(ct, v.pose(angle, h))))


assert all(doghit(a, 0) for a in (-12, 12))
assert all(not doghit(a, 2.35) for a in np.linspace(0, 360, 73))
released = ct[:, :, 2].min() + 2.35 - lowhigh[idler.name][1][2]
assert released > 1
# Outer and inner thread materials have real flanks; the head bears on a plane.
# A small axial offset deliberately enters thread and seat, while free seated
# overlap is limited to surface contact on the coplanar bearing face.
seatface = -15.5 - 1.55
step = v.pose()
step[0, 3] = 0.125
assert own_t[pin.name].overlap(v.tree(states[scr.name], step))
native_coplanar = own_t[pin.name].overlap(own_t[scr.name])
# Check each intersecting pair. The head spans ±0.8 from its bearing plane.
screwtri = states[scr.name]
realcross = [
    (a, b)
    for a, b in native_coplanar
    if max(abs(screwtri[b, :, 0] - seatface)) > 1e-4
    and min(abs(screwtri[b, :, 0] - seatface)) > 1e-4
]
if realcross:
    pts = np.vstack([screwtri[b].mean(0) for _, b in realcross])
    print(
        "Cross",
        len(realcross),
        pts.min(0),
        pts.max(0),
        pts[np.linspace(0, len(pts) - 1, 8, dtype=int)],
        flush=True,
    )
assert not realcross, realcross[:5]
# Conservative swept cylindrical volumes. Separate pinion body and hub,
# and dog rotor radial bands, to avoid large loose global bounding boxes.
parts = [
    o
    for o in host
    if o.name.startswith(
        (
            "Selected winding",
            "Terminal ",
            "Motor mounting",
            "Floor mounting",
            "Cartridge | Seat",
        )
    )
]
swept = {}
for o, x in ((pin, -15.5), (scr, -15.5), (idler, 0)):
    tri = states[o.name] - [x, 0, 0]
    # Enclose each layer of rotating triangles by maximum outer radius at
    # that Z, then include all radii to the centre (except the motor shaft).
    bands = []
    for z in np.arange(tri[:, :, 2].min() - 0.005, tri[:, :, 2].max(), 0.075):
        selected = tri[(tri[:, :, 2].max(1) >= z) & (tri[:, :, 2].min(1) <= z + 0.075)]
        if len(selected):
            bands.append(
                (z, z + 0.075, np.linalg.norm(selected[:, :, :2], axis=2).max())
            )
    nearest = (999, "")
    for target in parts:
        if "variable shaft" in target.name:
            continue
        tri2 = read(target) - [x, 0, 0]
        rlo, _ = v.radial_ranges(tri2)
        zlo = tri2[:, :, 2].min(1)
        zhi = tri2[:, :, 2].max(1)
        val = 999
        for lo, hi, r in bands:
            val = min(
                val,
                np.hypot(
                    np.maximum(rlo - r, 0),
                    np.maximum(0, np.maximum(lo - zhi, zlo - hi)),
                ).min(),
            )
        nearest = min(nearest, (float(val), target.name))
    assert nearest[0] > 0.095, (o.name, nearest)
    swept[o.name] = nearest
# Tool drive accessible on cartridge bench at its actual seated motor datum.
# Only the standalone cartridge (before external shell installation) is serviced.
screwdriver = v.model.axis_bore(
    "check flat-driver envelope", -25.25, 1.65, 24.23, 0.77, (1, 0, 0), 14.60
)
blocked = v.model.base.check_objects([screwdriver], parts)
bpy.data.objects.remove(screwdriver, do_unlink=True)
assert not blocked, blocked
count, digest = v.model.exterior_hash()
assert (
    count == bpy.context.scene["baseline_exterior_mesh_count"]
    and digest == bpy.context.scene["baseline_exterior_sha256"]
)
out = dict(
    sha256=v.sha(bpy.data.filepath),
    source_sha256=bpy.data.collections["Service | metal gear pair"]["parent_sha256"],
    native_section_sha256=v.sha(R / "native-sections.npz"),
    external_meshes=count,
    external_sha256=digest,
    static_host_overlaps=positive,
    rotating_packaging_bounds_mm=swept,
    dog_blocked_relative_angles_deg=[-12, 12],
    dog_released_free_phases=73,
    released_axial_distance_mm=released,
    installed_clamp_thread_nonseating_intersections=0,
    pitch_halfstep_blocked=True,
    off_shell_screwdriver_swept_radius_mm=0.77,
    driver_stage="Jacket off, before install",
    datum_bounds_mm=lowhigh,
)
(R / "native-check.json").write_text(json.dumps(out, indent=2) + "\n")
print("Saved native checks", out, flush=True)
