"""Add two intact UVC leads, four lighting wires and a removable dry rear loom."""

from pathlib import Path
import sys
import math
import hashlib
import bpy
import numpy as np

P = Path(__file__).resolve().parent
sys.path[:0] = [str(P), str(P.parent)]
import route as r  # noqa: E402
from geometry import world  # noqa: E402

DONOR = P.parent / "review/Distal-reader-workstation.blend"
OUT = P / "review/Dressed-distal-workstation.blend"
SHA = "9da12b89affd6cc97e2140f2d889eb200e8d18697feab5bc2e588bf0e0dbe25d"
PRE = "Reader loom | "
COL = "Distal readers • USB and lighting harness"
COLORS = {
    "jacket": (0.040, 0.050, 0.054),
    "sleeve": (0.075, 0.105, 0.108),
    "ink": (0.83, 0.87, 0.81),
    "red": (0.41, 0.093, 0.058),
    "return": (0.071, 0.131, 0.153),
    "wire": (0.49, 0.55, 0.54),
    "gold": (0.73, 0.47, 0.15),
    "white": (0.84, 0.85, 0.79),
    "labelA": (0.15, 0.45, 0.42),
    "labelB": (0.44, 0.32, 0.21),
    "support": (0.12, 0.24, 0.23),
    "body": (0.14, 0.16, 0.16),
    "blue": (0.11, 0.27, 0.30),
}


def mat(key):
    n = PRE + key
    if n not in bpy.data.materials:
        m = bpy.data.materials.new(n)
        c = COLORS[key]
        m.diffuse_color = (*c, 1)
        m.use_nodes = True
        b = m.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = (*c, 1)
        b.inputs["Roughness"].default_value = (
            0.52 if key not in ("wire", "gold") else 0.30
        )
        b.inputs["Metallic"].default_value = 0.76 if key in ("wire", "gold") else 0.12
    return bpy.data.materials[n]


def mesh(name, v, f, key, role):
    d = bpy.data.meshes.new(PRE + name)
    d.from_pydata(np.asarray(v).tolist(), [], f)
    d.update()
    obj = bpy.data.objects.new(PRE + name, d)
    bpy.data.collections[COL].objects.link(obj)
    d.materials.append(mat(key))
    obj["harness_role"] = role
    return obj


def tube(name, pts, rad, key, inner=None, role="cable", N=16):
    pts = np.array(pts, float)
    pts = pts[np.r_[True, np.linalg.norm(np.diff(pts, axis=0), axis=1) > 0.00001]]
    t = np.gradient(pts, axis=0)
    t /= np.linalg.norm(t, axis=1)[:, None]
    u = np.eye(3)[np.argmin(abs(t[0]))]
    rings = []
    a = np.arange(N) * math.tau / N
    for n in t:
        u = r.unit(u - n * (u @ n))
        v = np.cross(n, u)
        rings.append(np.cos(a)[:, None] * u + np.sin(a)[:, None] * v)
    rings = np.array(rings)
    vs = []
    fs = []
    L = len(pts)
    for j, rr in enumerate((rad, inner) if inner else (rad,)):
        vs.extend((pts[:, None] + rr * rings).reshape(-1, 3))
        for k in range(L - 1):
            for i in range(N):
                x = (j * L + k) * N + i
                y = (j * L + k) * N + (i + 1) % N
                quad = [x, y, y + N, x + N]
                fs.append(quad if j == 0 else quad[::-1])
    if inner:
        for k in (0, L - 1):
            for i in range(N):
                x = k * N + i
                y = k * N + (i + 1) % N
                fs.append([x, y, y + L * N, x + L * N])
    else:
        fs.extend([list(reversed(range(N))), list(range((L - 1) * N, L * N))])
    obj = mesh(name, vs, fs, key, role)
    for poly in obj.data.polygons:
        poly.use_smooth = len(poly.vertices) == 4
    return obj


def box(name, point, xyz, key, role="hardware", axis=(1, 0, 0), bev=0):
    u = r.unit(axis)
    v = r.unit(np.cross([0, 0, 1], u))
    w = np.cross(u, v)
    points = []
    for x, y, z in [
        (-1, -1, -1),
        (1, -1, -1),
        (1, 1, -1),
        (-1, 1, -1),
        (-1, -1, 1),
        (1, -1, 1),
        (1, 1, 1),
        (-1, 1, 1),
    ]:
        points.append(
            np.asarray(point) + (x * u * xyz[0] + y * v * xyz[1] + z * w * xyz[2]) / 2
        )
    o = mesh(
        name,
        points,
        [
            (3, 2, 1, 0),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ],
        key,
        role,
    )
    if bev:
        b = o.modifiers.new("Mould radii", "BEVEL")
        b.width = bev
        b.segments = 3
        b.harden_normals = True
    return o


def sleeve(name, center, axis, rad, inside, key, span, role):
    t = r.unit(axis)
    c = np.asarray(center)
    return tube(
        name, [c - t * (span / 2), c + t * (span / 2)], rad, key, inside, role, 26
    )


def usb(st, end, axis):
    t = r.unit(axis)
    v = r.unit(np.cross([0, 0, 1], t))
    w = np.cross(t, v)

    def shape(s, x, y, z, dim, k, b=0):
        return box(
            st + " USB-A " + s, end + x * t + y * v + z * w, dim, k, "connector", t, b
        )

    shape("relief", 4, 0, 0, (8, 5.3, 4.6), "jacket", 1.1)
    shape("overmould", 15.0, 0, 0, (17.5, 14.8, 7.4), "body", 1.2)
    shape(
        "identity collar",
        10.5,
        0,
        0,
        (2.1, 15, 7.55),
        "labelA" if st == "iris" else "labelB",
        0.7,
    )
    for j, side in enumerate((-1.0, 1.0)):
        shape("shield broad " + str(j), 29.5, 0, side * 2.13, (12, 12, 0.25), "wire")
        shape("shield seam " + str(j), 29.5, side * 5.88, 0, (12, 0.25, 4.12), "wire")
    shape("contact tongue", 28.75, 0, -0.48, (10.8, 10, 0.9), "white", 0.1)
    for j, y in enumerate((-3.5, -1.0, 1.0, 3.5)):
        shape("contact " + str(j + 1), 28.65, y, 0.012, (8, 0.75, 0.10), "gold")


def attach_led_copper(routes):
    for st in ("iris", "beam"):
        for s, sep in [("positive", -1), ("return", 1)]:
            a = world(st, 8 + sep * 1.27, 7, -8.80)
            b = routes[st + " " + s][0]
            tube(st + " LED " + s + " terminal", [a, b], 0.22, "wire", role="lamp")


def lighting_tail(routes):
    for st, sg in [("iris", 1), ("beam", -1)]:
        a = routes[st + " positive"][-1]
        b = routes[st + " return"][-1]
        tube(
            st + " series resistor first lead",
            [a, a + [-3.1, 0, 0]],
            0.23,
            "wire",
            role="lighting termination",
        )
        tube(
            st + " 220 ohm resistor",
            [a + [-3.1, 0, 0], a + [-9.4, 0, 0]],
            1.08,
            "blue",
            role="lighting termination",
        )
        tube(
            st + " series resistor 5V lead",
            [a + [-9.4, 0, 0], (108, 242.3, 8.5)],
            0.23,
            "wire",
            role="lighting termination",
        )
        tube(
            st + " separate 0V splice",
            [b, b + [-4.0, 0, -1.4], (108, 244.55, 6.9)],
            0.36,
            "return",
            role="lighting termination",
        )
    # Removable sleeve around the two resistors and two return splices.
    sleeve(
        "Lighting Y heatshrink body",
        (114.5, 243.5, 8.0),
        (1, 0, 0),
        4.0,
        3.55,
        "jacket",
        18.0,
        "lighting termination",
    )
    for j, (pol, offset, p0) in enumerate(
        (("5V", -1, (108, 242.3, 8.5)), ("0V", 1, (108, 244.55, 6.9)))
    ):
        z = 4.9
        a = np.array((40.0, 243.5 + offset, z))
        wire = r.formed(
            [p0, (97, 243.5 + offset, 6.2), (68, 243.5 + offset, z), a], 3.3
        )
        tube(
            "Protected 5V lead " + pol,
            wire,
            0.46,
            "red" if j == 0 else "return",
            role="lighting termination",
        )
        box(
            "PH2 contact " + pol,
            (37.25, 243.5 + offset, z),
            (5.7, 0.72, 0.55),
            "wire",
            "connector",
        )
    c = np.array((36.6, 243.5, 4.9))
    box(
        "PH2 polarized rear shell bottom",
        c + [0, 0, -1.85],
        (6.85, 5.8, 0.8),
        "white",
        "connector",
    )
    box(
        "PH2 polarized rear shell top",
        c + [0, 0, 1.85],
        (6.85, 5.8, 0.8),
        "white",
        "connector",
    )
    for k, y in enumerate((-2.56, 0, 2.56)):
        box(
            "PH2 cavity side " + str(k),
            c + [0, y, 0],
            (6.85, 0.50, 3.4),
            "white",
            "connector",
        )
    box(
        "PH2 locking ramp",
        c + [-0.7, 0, 2.30],
        (3.1, 2.5, 0.7),
        "white",
        "connector",
        bev=0.16,
    )


def main():
    assert hashlib.sha256(DONOR.read_bytes()).hexdigest() == SHA
    bpy.ops.wm.open_mainfile(filepath=str(DONOR))
    col = bpy.data.collections.new(COL)
    bpy.context.scene.collection.children.link(col)
    col["source_sha256"] = SHA
    for st in ("iris", "beam"):
        bpy.data.objects.remove(
            bpy.data.objects["DR | " + st + " | USB proximal cable"], do_unlink=True
        )
    routes, ends = r.network()
    for n, p in routes.items():
        tube(
            n,
            p,
            r.USB_RADIUS if n.endswith("USB") else r.LED_RADIUS,
            "jacket"
            if n.endswith("USB")
            else ("red" if n.endswith("positive") else "return"),
            role="conductor",
        )
    for st, v in ends.items():
        usb(st, v["terminal"], v["terminal_axis"])
    cm = r.common(0, 0)
    tube(
        "Expandable rear protective sleeve",
        cm,
        r.SLEEVE_R,
        "sleeve",
        r.SLEEVE_IN,
        "sleeve",
        28,
    )
    for j, i in enumerate((1, len(cm) - 2)):
        sleeve(
            "Woven sleeve end finish " + str(j + 1),
            cm[i],
            cm[i + 1] - cm[i - 1],
            4.45,
            4.15,
            "jacket",
            4.3,
            "sleeve",
        )
    attach_led_copper(routes)
    lighting_tail(routes)
    # Releasable wraps hold the two lighting conductors to each intact USB jacket.
    for st, gaps in [
        ("beam", [87, 106, 150, 196, 238, 280]),
        ("iris", [88, 145, 198, 265, 330]),
    ]:
        p = ends[st]["branch"]
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
        _, v, w = r.frame(p)
        for j, dist in enumerate(gaps):
            i = np.searchsorted(s, dist)
            c = p[i] + 0.62 * w[i]
            sleeve(
                st + " reusable branch tie " + str(j + 1),
                c,
                p[i + 1] - p[i - 1],
                2.81,
                2.55,
                "sleeve",
                2.3,
                "tie",
            )
    import restraints

    restraints.apply(sys.modules[__name__], ends)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT), compress=True)


if __name__ == "__main__":
    main()
