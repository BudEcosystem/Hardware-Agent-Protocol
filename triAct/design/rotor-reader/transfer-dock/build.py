"""Fit the optional XY docking mechanism to the two-reader workstation as a new standalone study."""

from pathlib import Path
import bpy, numpy as np, json, sys, hashlib
from mathutils import Matrix, Vector

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from geometry import *
from fitting import install, linear

BASE = P.parent / "pair/review/Stage-pair-workstation.blend"
NATIVE = P / "review/Transfer-dock.blend"


def add(n, v, f, mat, g, group):
    m = bpy.data.meshes.new(n)
    m.from_pydata(v.tolist(), [], f.tolist())
    m.materials.append(mat)
    o = bpy.data.objects.new(n, m)
    g.objects.link(o)
    o["dock_group"] = group
    return o


def shade(n, rgb, metal=0):
    m = bpy.data.materials.new("Dock | " + n)
    m.diffuse_color = (*rgb, 1)
    m.use_nodes = True
    bs = m.node_tree.nodes["Principled BSDF"]
    bs.inputs["Base Color"].default_value = (*rgb, 1)
    bs.inputs["Metallic"].default_value = metal
    bs.inputs["Roughness"].default_value = 0.30
    return m


def build():
    assert (
        hashlib.sha256(BASE.read_bytes()).hexdigest()
        == "60ee0020c28669b9aa1c72b0c3bff1ebb67a0cbffbd3ffa771f49a1dc2c7194d"
    )
    bpy.ops.wm.open_mainfile(filepath=str(BASE))
    s = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = s
    s.frame_set(1)
    g = bpy.data.collections.new("Stage | positive removable XY dock")
    s.collection.children.link(g)
    mats = {
        n: shade(n, r, m)
        for n, r, m in [
            ("frame", (0.19, 0.28, 0.28), 0.74),
            ("steel", (0.53, 0.61, 0.62), 0.80),
            ("bronze", (0.68, 0.42, 0.17), 0.68),
            ("pad", (0.18, 0.16, 0.16), 0.05),
            ("poly", (0.72, 0.76, 0.71), 0.28),
            ("copper", (0.61, 0.32, 0.13), 0.75),
            ("gold", (0.70, 0.52, 0.19), 0.78),
            ("motor", (0.49, 0.51, 0.49), 0.80),
            ("chip", (0.06, 0.11, 0.115), 0.15),
            ("shuttle", (0.37, 0.48, 0.46), 0.65),
        ]
    }
    q = np.load(P / "cad/dock.npz")
    parts = json.loads((P / "cad/docks.json").read_text())
    controls = {}

    def ctrl(n):
        o = bpy.data.objects.new("Dock motion | " + n, None)
        g.objects.link(o)
        o.empty_display_size = 3
        controls[n] = o
        return o

    for n in ("receiver", "driver", "traveler", "contact", "glass"):
        ctrl(n)
    for k, row in parts.items():
        o = add(
            "Dock | " + row["name"], q[k + "v"], q[k + "f"], mats[row["material"]], g, row["group"]
        )
        if row["group"] in controls:
            o.parent = controls[row["group"]]
    # First four columns are actual stage, drive and plunger positions. At 1950
    # a deliberately misplaced receiver blocks the pin independently of the drive.
    poses = [
        (1, DOCK_X, DOCK_Y, 8, 8),
        (312, DOCK_X, DOCK_Y, 8, 8),
        (314, DOCK_X, DOCK_Y, 0, 0),
        (320, 0, 0, 0, 0),
        (1800, 0, 0, 0, 0),
        (1830, DOCK_X, DOCK_Y, 0, 0),
        (1860, DOCK_X, DOCK_Y, 8, 8),
        (1890, DOCK_X, DOCK_Y, 0, 0),
        (1920, 0, 0, 0, 0),
        (1930, 6 + DOCK_X, DOCK_Y, 0, 0),
        (1950, 6 + DOCK_X, DOCK_Y, 8, 2.80),
    ]
    spring = bpy.data.objects["Dock | FD13 stalled-approach cushion spring"]
    spring.shape_key_add(name="Working compressed height")
    squish = spring.shape_key_add(name="Blocked pin - drive overrun 5.20")
    for pt in squish.data:
        a = min(1, max(0, (pt.co.z - (UP_TIP + 15.625)) / 8.075))
        pt.co.z -= 5.20 * a
    for fr, x, y, act, pl in poses:
        for n in ("receiver", "driver", "traveler", "contact"):
            c = controls[n]
            c.location = (
                (x, y, 0)
                if n == "receiver"
                else (
                    0,
                    0,
                    -act if n == "driver" else -pl + (0.55 if n == "contact" and pl >= 8 else 0),
                )
            )
            c.keyframe_insert("location", frame=fr)
        squish.value = (act - pl) / 5.20
        squish.keyframe_insert("value", frame=fr)
    for n in ("receiver", "driver", "traveler", "contact"):
        linear(controls[n].animation_data.action)
    linear(squish.id_data.animation_data.action)
    s.frame_set(320)
    # Use the actual template pose at frame 1 for the finger pockets and local
    # mounting transforms. The standard exchange begins there.
    s.frame_set(1)
    install(s, g, mats, add, P, controls)
    # This study provides a separate motion proof for the added members.
    # At existing operating frames after 320 the datum release is fully retracted.
    s.frame_end = max(s.frame_end, 1950)
    s.frame_set(350)
    s["dock_parent_sha256"] = hashlib.sha256(BASE.read_bytes()).hexdigest()
    s["dock_study"] = (
        "Independent research derivative; nominal XY pickup study and service poses; hardware unqualified."
    )
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(NATIVE), compress=True)


if __name__ == "__main__":
    build()
