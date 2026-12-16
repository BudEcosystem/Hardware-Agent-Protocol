"""Install one cable from each real fork board to its OR1 JST in the carrier workstation."""

import argparse
from hashlib import sha256
from pathlib import Path
import sys

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import layout as k  # noqa: E402 - local Blender script path

parser = argparse.ArgumentParser()
parser.add_argument("--source", type=Path, required=True)
parser.add_argument(
    "--out", type=Path, default=HERE / "review/Harnessed-workstation.blend"
)
args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
bpy.ops.wm.open_mainfile(filepath=str(args.source.resolve()))
scene = bpy.context.scene
coll = bpy.data.collections.new("Objective | five detachable fork leads")
scene.collection.children.link(coll)
for name in [*(f"Readhead tail {i}" for i in range(1, 5)), "Depth board tail"]:
    bpy.data.objects.remove(bpy.data.objects[name], do_unlink=True)


def material(name, rgb, metal=0):
    m = bpy.data.materials.new("OR loom | " + name)
    m.use_nodes = True
    m.diffuse_color = (*rgb, 1)
    bs = m.node_tree.nodes["Principled BSDF"]
    bs.inputs["Base Color"].default_value = m.diffuse_color
    bs.inputs["Metallic"].default_value = metal
    bs.inputs["Roughness"].default_value = 0.47
    return m


wire_m = [
    material(n, r)
    for n, r in zip(
        k.COLORS,
        [
            (0.45, 0.05, 0.025),
            (0.035, 0.12, 0.32),
            (0.025, 0.028, 0.032),
            (0.76, 0.73, 0.66),
        ],
    )
]
solder = material("solder", (0.44, 0.45, 0.48), 0.82)
nylon = material("braid and tie", (0.07, 0.105, 0.108))
tray = material("loom saddle", (0.135, 0.18, 0.18))
soft = material("protective liner", (0.22, 0.245, 0.245))


def mesh(name, verts, faces, m):
    me = bpy.data.meshes.new(name)
    me.from_pydata(np.asarray(verts).tolist(), [], faces)
    me.materials.append(m)
    me.update()
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


def rings(name, arr, m, inner=None):
    n, sides, _ = arr.shape
    faces = []
    for i in range(n - 1):
        for j in range(sides):
            a = i * sides + j
            b = i * sides + (j + 1) % sides
            faces.append((a, b, b + sides, a + sides))
    off = n * sides
    if inner is None:
        faces += [tuple(reversed(range(sides))), tuple(range(off - sides, off))]
        verts = arr.reshape(-1, 3)
    else:
        verts = np.vstack([arr.reshape(-1, 3), inner.reshape(-1, 3)])
        faces.extend([tuple(off + c for c in reversed(f)) for f in list(faces)])
        for j in range(sides):
            next_side = (j + 1) % sides
            end = off - sides
            faces.extend(
                [
                    (next_side, j, off + j, off + next_side),
                    (end + j, end + next_side, off + end + next_side, off + end + j),
                ]
            )
    return mesh(name, verts, faces, m)


def tube(name, path, r, m, sides=12, inner=None):
    p = np.array(path, float)
    t = np.gradient(p, axis=0)
    t /= np.linalg.norm(t, axis=1)[:, None]
    seed = np.eye(3)[np.argmin(abs(t[0]))]
    u = np.cross(t[0], seed)
    u /= np.linalg.norm(u)
    v = []
    for direction in t:
        u = u - direction * (u @ direction)
        u /= np.linalg.norm(u)
        v.append(u)
    v = np.asarray(v)
    z = np.cross(t, v)
    a = np.arange(sides) * np.pi * 2 / sides
    radial = (
        v[:, None] * np.cos(a)[None, :, None] + z[:, None] * np.sin(a)[None, :, None]
    )
    return rings(
        name,
        p[:, None] + np.broadcast_to(r, len(p))[:, None, None] * radial,
        m,
        None if inner is None else p[:, None] + inner * radial,
    )


def boolean(target, tool, op):
    mod = target.modifiers.new(op, "BOOLEAN")
    mod.object = tool
    mod.operation = op
    mod.solver = "EXACT"
    bpy.context.view_layer.objects.active = target
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(tool, do_unlink=True)


def box(name, lo, hi, m, local=False):
    xyz = np.array(
        [
            [x, y, z]
            for x in (lo[0], hi[0])
            for y in (lo[1], hi[1])
            for z in (lo[2], hi[2])
        ]
    )
    return mesh(
        name,
        k.world(xyz) if local else xyz,
        [
            (0, 1, 3, 2),
            (4, 6, 7, 5),
            (0, 4, 5, 1),
            (2, 3, 7, 6),
            (0, 2, 6, 4),
            (1, 5, 7, 3),
        ],
        m,
    )


def rounded(ry, rz, r):
    coords = []
    for yy, zz, begin in [(1, 1, 0), (-1, 1, 90), (-1, -1, 180), (1, -1, 270)]:
        az = np.radians(np.linspace(begin, begin + 90, 9))
        coords.extend(
            np.c_[yy * (ry - r) + r * np.cos(az), zz * (rz - r) + r * np.sin(az)]
        )
    return np.asarray(coords)


def band(name, x0, x1, y, z, hy, hz, thickness, local):
    inner = rounded(hy, hz, min(hy, hz) * 0.29)
    outer = rounded(hy + thickness, hz + thickness, min(hy, hz) * 0.29 + thickness)

    def loop(profile):
        coords = np.stack(
            [np.c_[np.full(len(profile), x), profile + [y, z]] for x in (x0, x1)]
        )
        return k.world(coords) if local else coords

    return rings(name, loop(outer), nylon, loop(inner))


for ch in range(5):
    board = bpy.data.objects[
        f"FR4 | strobe {ch + 1}" if ch < 4 else "FR4 | depth sensor"
    ]
    board.data = board.data.copy()
    for pin in range(4):
        name = f"OR wire | J{ch + 1}.{pin + 1} {k.NAMES[pin]}"
        p, n = k.head_pad(ch, pin)
        boolean(
            board,
            tube(
                "Temporary core", k.world([p - 1.4 * n, p + 0.5 * n]), 0.17, solder, 48
            ),
            "DIFFERENCE",
        )
        for offset in [-1.0, 0.0]:
            tube(
                f"OR annulus | J{ch + 1}.{pin + 1} {offset}",
                k.world([p + (offset - 0.005) * n, p + (offset + 0.005) * n]),
                0.39,
                solder,
                40,
                0.17,
            )
        tube(
            f"OR copper | J{ch + 1}.{pin + 1}",
            k.world([p - 1.30 * n, p + 0.45 * n]),
            0.14,
            solder,
            16,
        )
        tube(
            f"OR fillet | J{ch + 1}.{pin + 1}",
            k.world([p - 1.29 * n, p - 1.12 * n, p - 0.999 * n]),
            [0.145, 0.19, 0.33],
            solder,
            32,
            0.13,
        )
        wire = tube(name, k.wire(ch, pin), k.WIRE_R, wire_m[pin], 12)
        wire["connector_pin"] = pin + 1
        wire["connector_reference"] = f"J{ch + 1}"
        wire["sensor_terminal"] = k.NAMES[pin]
        wire["installed_insulated_centerline_mm"] = k.length(k.wire(ch, pin))
        x, y, z = k.INTERFACE["headers"][f"J{ch + 1}"]["contacts"][pin]["xyz"]
        tube(
            f"OR ferrule | J{ch + 1}.{pin + 1}",
            [[x, y, z - 1.47], [x, y, z - 1.25], [x, y, z - 0.85]],
            [0.35, 0.30, 0.19],
            solder,
            24,
            0.128,
        )
        tube(
            f"OR terminal core | J{ch + 1}.{pin + 1}",
            [[x, y, z - 1.75], [x, y, z - 0.80]],
            0.14,
            solder,
            20,
        )
        tube(
            f"OR terminal insulation | J{ch + 1}.{pin + 1}",
            [[x, y, z - 0.80], [x, y, z]],
            k.WIRE_R,
            wire_m[pin],
            20,
        )


# The matched open loom trough is moulded into the replaceable sensor hanger.
hanger = bpy.data.objects["Readhead | four faceted fork seats"]
hanger.data = hanger.data.copy()
# Both LED solder joints sit directly over the old unrelieved seat on the Q5
# support side. Provide two pockets before bonding the real breakout.
for pin in (0, 1):
    pad, normal = k.head_pad(4, pin)
    boolean(
        hanger,
        tube(
            "Q5 solder-cup clearance",
            k.world([pad - 1.75 * normal, pad - 0.65 * normal]),
            0.625,
            tray,
            48,
        ),
        "DIFFERENCE",
    )
boolean(
    hanger,
    tube(
        "Loom spar",
        k.world([[32, -37.33, -21.84], [35.8, -47.5, -11.94]]),
        2.18,
        tray,
        32,
    ),
    "UNION",
)
boolean(
    hanger,
    box("Loom saddle", (33.3, -58.10, -12.8), (42.3, -43.9, -10.62), tray, True),
    "UNION",
)
for a, b in [(-58.10, -57.34), (-44.66, -43.9)]:
    boolean(
        hanger,
        box("Loom shoulder", (33.4, a, -11.0), (42.2, b, -8.9), tray, True),
        "UNION",
    )
band(
    "OR restraint | readhead saddle strap",
    38.0,
    40.5,
    -51,
    -10.075,
    7.14,
    2.775,
    0.50,
    True,
)
box(
    "OR restraint | head strap lock",
    (37.9, -59.52, -12.5),
    (40.8, -58.45, -9.2),
    nylon,
    True,
)
# Cross sections follow the flat loom's actual tangent and gradual roll.
x = np.linspace(34, 142, 175)
center, ey, ez = k.main_section(x)


def sleeve(hy, hz, r):
    p = rounded(hy, hz, r)
    return (
        center[:, None]
        + p[None, :, 0, None] * ey[:, None]
        + p[None, :, 1, None] * ez[:, None]
    )


wrap = rings(
    "OR loom | flattened braided sleeve",
    sleeve(6.18, 1.61, 0.96),
    nylon,
    sleeve(5.95, 1.38, 0.73),
)
wrap["construction"] = (
    "Flat braided sleeving installed before connector termination; lacing at head and case."
)
for ch in range(5):
    yy = k.INTERFACE["headers"]["J" + str(ch + 1)]["west_exit_xyz"][1]
    # A replaceable compliant open saddle supports the wire stack down to the actual case shelf.
    rest = box(
        f"OR strain | J{ch + 1} soft saddle",
        (203.9, yy - 1.15, 191.5),
        (207.6, yy + 1.15, 193.14),
        soft,
    )
    boolean(
        rest,
        tube(
            "Open lower groove",
            [[203.5, yy, 193.50], [208.0, yy, 193.50]],
            0.43,
            soft,
            28,
        ),
        "DIFFERENCE",
    )
    # Straps pass through both real case slots, then under the shelf. Their top
    # loading surface contacts the jacket of the upper conductor in each stack.
    band(
        f"OR restraint | J{ch + 1} removable tie",
        204.5,
        207,
        yy,
        (189.68 + 196.90) / 2,
        3.68,
        (196.90 - 189.68) / 2,
        0.48,
        False,
    )
    box(
        f"OR restraint | J{ch + 1} tie lock",
        (204.35, yy + 3.3, 191.8),
        (207.15, yy + 4.50, 194.3),
        nylon,
    )
coll["carrier_iface_sha256"] = sha256(
    (HERE.parent / "objective-carrier/review/harness-interface.json").read_bytes()
).hexdigest()
coll["source_sha256"] = sha256(args.source.read_bytes()).hexdigest()
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(args.out.resolve()), compress=True)
