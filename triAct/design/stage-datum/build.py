"""Install only the read station in a copy of the checked current workstation."""

import bpy, json, sys
import numpy as np
from pathlib import Path
from mathutils import Vector

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parents[2]))
from triAct.stage_datum.layout import FIXED, MOVING, EYE, AIM, HEIGHT

COL = "Absolute stage witness"
PRE = "XY datum | "
DONOR = P.parent / "clutch-reader/revision-b/review/Clutch-reader-B.blend"
OUT = P / "review/Stage-datum-workstation.blend"


def apply():
    if bpy.data.collections.get(COL):
        raise ValueError("Stage reader already installed")
    c = bpy.data.collections.new(COL)
    bpy.context.scene.collection.children.link(c)
    mats = {}

    def mat(key):
        if key not in mats:
            m = bpy.data.materials.new(PRE + key)
            color = {
                "frame": (0.12, 0.24, 0.22),
                "metal": (0.57, 0.61, 0.59),
                "white": (0.94, 0.93, 0.91),
                "black": (0.03, 0.025, 0.028),
                "hardware": (0.32, 0.33, 0.32),
                "rubber": (0.13, 0.15, 0.15),
                "glass": (0.03, 0.11, 0.16),
                "pcb": (0.04, 0.25, 0.13),
                "ink": (0.012, 0.012, 0.012),
            }[key]
            m.diffuse_color = (*color, 1)
            m.use_nodes = True
            pr = m.node_tree.nodes.get("Principled BSDF")
            pr.inputs["Base Color"].default_value = (*color, 1)
            pr.inputs["Roughness"].default_value = 0.68 if key != "metal" else 0.28
            mats[key] = m
        return mats[key]

    def add(name, v, f, material, group):
        me = bpy.data.meshes.new(PRE + name)
        me.from_pydata(v, [], f)
        me.update()
        ob = bpy.data.objects.new(me.name, me)
        c.objects.link(ob)
        me.materials.append(mat(material))
        ob["datum_group"] = group
        return ob

    with np.load(P / "cad/meshes.npz") as ds:
        for i, r in enumerate(json.loads((P / "cad/parts.json").read_text())):
            add(
                r["name"],
                ds[f"v{i}"].tolist(),
                ds[f"f{i}"].tolist(),
                r["material"],
                r["group"],
            )
    for k, grid in json.loads((P / "cad/grids.json").read_text()).items():
        x, y = (FIXED | MOVING)[k]
        g = "fixed" if k in FIXED else "moving"
        xs = [-3.85] + [-3 + 6 * i / 7 for i in range(8)] + [3.85]
        faces = []
        v = []
        colors = []
        for row in range(9):
            for col in range(9):
                i = len(v)
                v.extend(
                    [
                        (x + xs[a], y - xs[b], HEIGHT)
                        for a, b in (
                            (col, row),
                            (col, row + 1),
                            (col + 1, row + 1),
                            (col + 1, row),
                        )
                    ]
                )
                faces.append([i, i + 1, i + 2, i + 3])
                colors.append(
                    0 if row in (0, 8) or col in (0, 8) or grid[row - 1][col - 1] else 1
                )
        top = np.array(
            [
                (x - 3.85, y - 3.85, HEIGHT),
                (x + 3.85, y - 3.85, HEIGHT),
                (x + 3.85, y + 3.85, HEIGHT),
                (x - 3.85, y + 3.85, HEIGHT),
            ]
        )
        ix = len(v)
        v.extend(top.tolist())
        v.extend((top - [0.0, 0.0, 0.25]).tolist())
        faces.append([ix + 7, ix + 6, ix + 5, ix + 4])
        colors.append(0)
        for a in range(4):
            b = (a + 1) % 4
            faces.append([ix + a, ix + 4 + a, ix + 4 + b, ix + b])
            colors.append(0)
        o = add("Calibrated ID " + k, v, faces, "white", g)
        o.data.materials.append(mat("ink"))
        for poly, index in zip(o.data.polygons, colors):
            poly.material_index = index
    # Isolate moving members for manual editing or inspecting a registered reading window.
    moving = bpy.data.objects.new(PRE + "Two-axis carriage reading position", None)
    c.objects.link(moving)
    moving.empty_display_size = 2.0
    for ob in c.objects:
        if ob.get("datum_group") == "moving":
            ob.parent = moving
    moving["travel_note"] = (
        "Independent marker witness; virtual translation in mm. AX03/04 not controlled."
    )
    cam = bpy.data.cameras.new(PRE + "Readout")
    o = bpy.data.objects.new(cam.name, cam)
    c.objects.link(o)
    o.location = EYE
    o.rotation_euler = (Vector(AIM) - Vector(EYE)).to_track_quat("-Z", "Y").to_euler()
    cam.lens = 28.27
    cam.clip_start = 0.02
    cam.clip_end = 500
    return c


if __name__ == "__main__":
    bpy.context.window.scene = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.scene.frame_set(350)
    if Path(bpy.data.filepath).resolve() != DONOR.resolve():
        raise RuntimeError("Run from released CR01B workstation.")
    apply()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT), compress=True)
