"""Reopen the real dock, measure register/contact faces, travel clearance and unlatching."""

import hashlib, json, sys
from pathlib import Path
import bpy, numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
DES = HERE.parent
OUT = HERE / "review"
sys.path.insert(0, str(DES / "dry-workstation"))
import verify as dry
from index_check import box_intersects, check_sweep, tree
from gate_check import closed_cube

NATIVE = OUT / "Reader-dock.blend"
bpy.ops.wm.open_mainfile(filepath=str(NATIVE))
sc = bpy.context.scene
sc.frame_set(1)
base = DES / "dry-workstation/review/Dry-workstation.blend"
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
assert sc.collection["reader_dock_source_sha256"] == sha(base)
fixed = bpy.data.collections["Reader dock • fixed receiver"]
frame = bpy.data.collections["Reader dock • removable frame"]
station = bpy.data.collections[dry.STATION]
root = bpy.data.objects["Dock | removable frame origin"]


def is_new(p):
    return (
        fixed in p["original"].users_collection
        or frame in p["original"].users_collection
    )


def is_portable(p):
    return root.name in p["names"]


def geometry():
    return dry.gathered()


def vec(a):
    return [round(float(v), 5) for v in a]


def box(p):
    return np.array([p["lo"], p["hi"]])


def gap(a, b):
    return dry.gap(a, b)


def ray(p, xyz, d):
    result = tree(p).ray_cast(Vector(xyz), Vector(d), 500)[0]
    assert result is not None, (p["name"], xyz, d)
    return np.asarray(result)


def cross(p, q):
    if np.min(np.minimum(p["hi"], q["hi"]) - np.maximum(p["lo"], q["lo"])) < 0.015:
        return False
    if tree(p).overlap(tree(q)):
        return True
    for a, b in ((p, q), (q, p)):
        if np.all(a["lo"] > b["lo"]) and np.all(a["hi"] < b["hi"]):
            pp = tree(b).find_nearest(Vector(a["v"][0]))
            if pp[0] is not None and (Vector(a["v"][0]) - pp[0]).dot(pp[1]) < -0.02:
                return True
    return False


def rotn(p, unit):
    axis = np.asarray(unit)
    axis = axis / np.linalg.norm(axis)
    x = np.cross(axis, [0, 0, 1]) if abs(axis[2]) < 0.97 else np.cross(axis, [0, 1, 0])
    x /= np.linalg.norm(x)
    v = p["v"] @ np.array([x, np.cross(axis, x), axis]).T
    return dict(name=p["name"], v=v, f=p["f"], lo=v.min(0), hi=v.max(0), tree=None)


def service_usb(parts, add):
    (plug,) = [p for p in parts if p["name"] == "Reader | USB service envelope"]
    pos = np.array([-112, -84, 233]) - np.array([-26, -32, 156.635])
    pos /= np.linalg.norm(pos)
    p = rotn(plug, pos)
    obstacles = [rotn(q, pos) for q in add]
    hits = []
    for q in obstacles:
        if box_intersects(p, q, 0, 14) and check_sweep(p, q, 0, 14):
            hits.append(q["name"])
    return hits


parts = geometry()
cmap = {p["name"]: p for p in parts}
add = [p for p in parts if is_new(p)]
rest = [p for p in parts if not is_new(p)]
assert not any(
    n in cmap
    for n in (
        "Reader | removable bench foot",
        "Reader | fixed mast",
        "Reader | cantilever",
    )
)
foot = "Bridge • cast foot.001"
post = "Bridge • anodised upright.001"
shoe = "Dock | fixed shoe and saddle"
cap = "Dock | split clamp cheek"
allowed = {
    (shoe, post),
    (cap, post),
    (shoe, foot),
    (cap, foot),
    ("Dock | head block and bored socket", "Reader | camera positioning stem"),
    ("Dock | captured steel cross pin", "Reader | camera positioning stem"),
}
static = []
actual = []
moving = []
near = []
for p in add:
    for q in rest:
        b, m = dry.envelope(q)
        g = gap(box(p), b)
        if m:
            moving.append((g, p["name"], q["name"]))
        if g == 0 and cross(p, q):
            pair = (p["name"], q["name"])
            (actual if pair in allowed else static).append(pair)
        if g < 0.11 and m:
            near.append((p["name"], q["name"]))
upr = cmap[post]
samples = []
for z in (32, 40, 47):
    for y in (-79, -73, -67):
        for start, d in (([-183, y, z], [1, 0, 0]), ([-98, y, z], [-1, 0, 0])):
            p = ray(upr, start, d)
            samples.append(vec(p))
            assert abs(p[0] - (-154 if d[0] > 0 else -126)) < 0.002
for n, x in ((shoe, -154), (cap, -126)):
    d = [-1, 0, 0] if n == shoe else [1, 0, 0]
    for y in (-79, -73, -67):
        for z in (32, 40, 47):
            assert abs(ray(cmap[n], [-140, y, z], d)[0] - x) < 0.002
# Read the actual native interfaces. A ray fired within the bored plate exits
# at its hole wall; the pin is hit from outside at its true polygon vertex.
plate = cmap["Dock | removable locating plate"]
register = []
for y, n in ((-99, "round"), (-48, "diamond")):
    pin = cmap["Dock | " + n + " locating pin"]
    diam_pin = abs(
        ray(pin, [-186, y, 38], [-1, 0, 0])[0] - ray(pin, [-192, y, 38], [1, 0, 0])[0]
    )
    diam_hole = abs(
        ray(plate, [-189, y, 38], [-1, 0, 0])[0]
        - ray(plate, [-189, y, 38], [1, 0, 0])[0]
    )
    assert abs(diam_pin - 3.999) < 0.001 and abs(diam_hole - 4.0065) < 0.001
    register.append(
        dict(
            form=n,
            pin_x_mm=-189,
            pin_y_mm=y,
            pin_diameter_x_mm=float(diam_pin),
            hole_diameter_x_mm=float(diam_hole),
        )
    )
pads = []
for x, y in ((-207, -100), (-160, -94), (-197, -47)):
    seat_z = float(ray(cmap[shoe], [x, y, 38], [0, 0, -1])[2])
    underside_z = float(ray(plate, [x, y, 35], [0, 0, 1])[2])
    assert abs(seat_z - 36) < 0.002 and abs(underside_z - seat_z) < 0.002
    pads.append(dict(x_mm=x, y_mm=y, shoe_z_mm=seat_z, plate_z_mm=underside_z))
# Captive threaded interfaces alone are intentionally represented by solid
# major diameter in a tap drill. No other moving/fixed dock interface may cross.
internal = []
for p in [p for p in add if is_portable(p)]:
    for q in [p for p in add if not is_portable(p)]:
        if p["name"] == "Dock | captive M5 knob spindle" and q["name"] == shoe:
            continue
        if p is plate and q["name"] == shoe:
            # BVH returns touching planar triangles. Admit only a continuous
            # Z36 interface on a real circular pad, reject any penetrating face.
            centres = np.array([[-207, -100], [-160, -94], [-197, -47]])
            pad_hits = [0, 0, 0]
            for pi, qi in tree(p).overlap(tree(q)):
                pv = p["v"][p["f"][pi]]
                qv = q["v"][q["f"][qi]]
                lower = max(pv[:, 2].min(), qv[:, 2].min())
                upper = min(pv[:, 2].max(), qv[:, 2].max())
                tips = qv[abs(qv[:, 2] - 36) < 0.002]
                assert (
                    abs(lower - 36) < 0.002 and abs(upper - 36) < 0.002 and len(tips)
                ), (pv, qv)
                distance = np.linalg.norm(
                    tips[:, None, :2] - centres[None, :, :], axis=2
                ).max(axis=0)
                nearest = int(np.argmin(distance))
                assert distance[nearest] < 3.102, qv
                pad_hits[nearest] += 1
            assert min(pad_hits) > 0, pad_hits
            continue
        if cross(p, q):
            internal.append([p["name"], q["name"]])
# The original clamp bolts access from the +X side. Finger volume is a rigid
# 25 mm diameter approach to the thumb knob, and the 4 mm hex driver is direct.
probe = closed_cube(
    "unlatch finger space",
    np.array([-212.5, -85.5, 57.6]),
    np.array([-187.5, -60.5, 81.6]),
)
probe_hits = [p["name"] for p in parts if cross(probe, p)]
drivers = []
for y in (-90, -56):
    tool = closed_cube(
        "4 mm tool", np.array([-114.9, y - 2, 38]), np.array([-88, y + 2, 42])
    )
    drivers.append([p["name"] for p in parts if cross(tool, p)])
# Unthread knob by 8 mm, then lift all head/frame components together until
# both datum pins clear the plate and the clamp is free.
sc.frame_set(350)
spindle = cmap["Dock | captive M5 knob spindle"]
# The traveling tip clears the receiver after 8 mm; the full-major thread crest
# remains below the retainer. Pulling farther would bring it to the top tapped lip.
receiver_top = float(ray(cmap[shoe], [-196.8, -73, 39], [0, 0, -1])[2])
tip_z = float(spindle["lo"][2])
cleared = tip_z + 8 - receiver_top
thread_ceiling = max(
    v[2] for v in spindle["v"] if 2.45 < np.linalg.norm(v[:2] - [-200, -73]) < 2.55
)
assert 0.99 < cleared < 1.01 and 1.9 < 42 - (thread_ceiling + 8) < 2.1
for name in ["Dock | knurled M5 thumb knob", "Dock | captive M5 knob spindle"]:
    bpy.data.objects[name].location.z += 8
bpy.context.view_layer.update()
released = geometry()
up = [p for p in released if is_portable(p)]
stays = [p for p in released if not is_portable(p)]
sweep_hits = []
nn = 0
for p in up:
    for q in stays:
        if not box_intersects(p, q, 0.02, 18):
            continue
        nn += 1
        why = check_sweep(p, q, 0.02, 18)
        if why:
            sweep_hits.append([p["name"], q["name"], why])
sc.frame_set(164)
parts = geometry()
carry = [
    p
    for p in parts
    if (dry.LIFT in p["names"] or dry.SLIDE in p["names"])
    and not p["brake"]
    and not p["name"].startswith(("Lift • ", "Register | "))
]
dock = [p for p in parts if is_new(p)]
service = []
for p in carry:
    for q in dock:
        if box_intersects(p, q, 0.001, 12) and check_sweep(p, q, 0.001, 12):
            service.append([p["name"], q["name"]])
# Tool corridor for both original captive M2 screws.
for y in (-160.1, -128.8):
    tool = closed_cube(
        "cassette register key",
        np.array([-111.8, y - 0.8, 131.82]),
        np.array([-110.2, y + 0.8, 184.0]),
    )
    service.extend([["register key", q["name"]] for q in dock if cross(tool, q)])
usb = service_usb(parts, dock)
for name in ["Dock | knurled M5 thumb knob", "Dock | captive M5 knob spindle"]:
    bpy.data.objects[name].location.z -= 8
sc.frame_set(350)
bpy.context.view_layer.update()
fit = dry.imported("dock_label_fit", dry.READER / "fit.py")
fit.col = station
count, clash, occl = fit.measure(sc, bpy.data.objects["Stage UID mark"], True)
# The original check reports the retained head against our new socket and pin;
# these two explicit bored interfaces are intended and are also dimensioned below.
clash = [a for a in clash if (a[1], a[0]) not in allowed]
parts = geometry()
head = [
    p for p in parts if p["reader"] and p["name"] != "Reader | camera positioning stem"
]
headbox = np.array(
    [np.min([p["lo"] for p in head], axis=0), np.max([p["hi"] for p in head], axis=0)]
)
bounds = np.array(
    [np.min([p["lo"] for p in parts], axis=0), np.max([p["hi"] for p in parts], axis=0)]
)
camera = bpy.data.objects["Camera | Slide label"]
# Tetrahedral mass integration on the actual carrier members. Subtract a
# local origin first, preserving signed contributions from bores and tube voids.
member_volumes = []
for p in parts:
    if not (
        is_portable(p)
        and (is_new(p) or p["name"] == "Reader | camera positioning stem")
    ):
        continue
    origin = (p["hi"] + p["lo"]) / 2
    t = p["v"][p["f"]] - origin
    weights = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])) / 6
    volume = weights.sum()
    assert volume > 0, p["name"]
    center = origin + np.einsum("i,ij->j", weights, t.sum(axis=1)) / (4 * volume)
    member_volumes.append(
        dict(
            name=p["name"].split(" | ")[-1],
            volume_mm3=float(volume),
            center_mm=center.tolist(),
            bounds_mm=[p["lo"].tolist(), p["hi"].tolist()],
        )
    )
report = dict(
    schema="triact.reader-dock-fit/1",
    source_sha256=sha(base),
    model_sha256=sha(NATIVE),
    installed_bounds_mm=bounds.round(4).tolist(),
    clamp_post_section_mm=[28, 23],
    host_contact_samples_mm=samples,
    unexpected_static_intrusions=static,
    witnessed_mating_pairs=actual,
    register_pins=register,
    carrier_solids=member_volumes,
    datum_pads=pads,
    pad_contact_triangle_pairs=pad_hits,
    unexpected_internal_seated_intersections=internal,
    withdrawal=dict(
        turns=10,
        stroke_mm=8,
        lower_clearance_mm=cleared,
        remaining_lost_motion_to_retainer_mm=42 - (thread_ceiling + 8),
    ),
    minimum_motion_aabb_gap_mm=min(moving),
    overlapping_swept_movement_bounds=near,
    thumb_clearance_probe_mm=[25, 25, 24],
    thumb_obstructions=probe_hits,
    hex_driver_obstructions=drivers,
    service_lift=dict(
        mm=18, parts=len(up), fixed=len(stays), candidates=nn, hits=sweep_hits
    ),
    cassette_lift_mm=12,
    cassette_access_intersections=service,
    reader_usb_14mm_obstructions=usb,
    optical=dict(
        frustum_host_members=count,
        clashes=clash,
        occluders=occl,
        camera_matrix_world=np.asarray(camera.matrix_world).tolist(),
        head_bounds_mm=headbox.round(5).tolist(),
        label_center_mm=list(fit.TARGET),
    ),
)
print(
    "DOCK CHECK",
    static,
    near,
    probe_hits,
    drivers,
    sweep_hits,
    service,
    usb,
    clash,
    occl,
    min(moving),
    flush=True,
)
assert not any(
    (
        internal,
        static,
        near,
        probe_hits,
        any(drivers),
        sweep_hits,
        service,
        usb,
        clash,
        occl,
    )
)

report["pass"] = True
(OUT / "dock-fit.json").write_text(json.dumps(report, indent=2) + "\n")
