"""Install two removable distal readers into a child of the frozen linked workstation."""

from pathlib import Path
import hashlib
import json
import sys
import math
import bpy
import numpy as np
from mathutils import Matrix, Vector

P = Path(__file__).resolve().parent
sys.path[:0] = [str(P), str(P.parent / "remote-linkage")]
from geometry import SOURCES, QUIET, SIDE, uvw  # noqa: E402
from build_workstation import load  # noqa: E402

COL = "Distal optical readers"
PRE = "DR | "
OLD = P.parent / "remote-linkage/review/Linked-workstation.blend"
OUT = P / "review/Distal-reader-workstation.blend"
materials = {
    "frame": ((0.105, 0.30, 0.30), 0.33),
    "metal": ((0.52, 0.61, 0.63), 0.70),
    "hardware": ((0.55, 0.64, 0.66), 0.78),
    "rubber": ((0.06, 0.065, 0.07), 0.03),
    "white": ((0.86, 0.88, 0.86), 0.05),
    "pcb": ((0.026, 0.21, 0.15), 0.15),
    "black": ((0.031, 0.039, 0.042), 0.1),
    "glass": ((0.045, 0.16, 0.26), 0.72),
    "light": ((0.94, 0.74, 0.38), 0.04),
    "ink": ((0.004, 0.004, 0.004), 0),
    "paper": ((0.92, 0.92, 0.91), 0),
}


def mat(k):
    n = PRE + k
    if n in bpy.data.materials:
        return bpy.data.materials[n]
    c, m = materials[k]
    a = bpy.data.materials.new(n)
    a.diffuse_color = (*c, 1)
    a.use_nodes = True
    bs = a.node_tree.nodes["Principled BSDF"]
    bs.inputs["Base Color"].default_value = (*c, 1)
    bs.inputs["Metallic"].default_value = m
    bs.inputs["Roughness"].default_value = 0.80 if k in ("ink", "paper") else 0.38
    return a


def add(n, v, f, k):
    mesh = bpy.data.meshes.new(PRE + n)
    mesh.from_pydata(v, [], f)
    mesh.update()
    obj = bpy.data.objects.new(PRE + n, mesh)
    bpy.data.collections[COL].objects.link(obj)
    mesh.materials.append(mat(k))
    return obj


def mechanisms():
    return load("distal_iris", "iris/build.py"), load("distal_beam", "beam/patch.py")


def parent(o, motion):
    o["distal_motion"] = motion
    target = {
        "iris_move": "Aperture iris lever",
        "iris_lift": "Iris drive | condenser Z",
        "beam_move": "Phototube beam selector",
    }.get(motion)
    if target:
        o.parent = bpy.data.objects[target]
        o.matrix_parent_inverse = o.parent.matrix_world.inverted()


def target(st, idx, n, grid):
    loc = SOURCES[st]
    org = np.array(loc["centres"][idx])
    u = np.asarray(loc["right"])
    v = np.asarray(loc["down"])
    dir = np.cross(u, v)
    depth = 0.020 if st == "iris" else 0.010
    h = SIDE / 2 + QUIET
    vs = []
    fs = []
    mats = []

    def quad(x, y, a, b, d, k):
        i = len(vs)
        vs.extend(
            org + u * X + v * Y + dir * d for X, Y in ((x, y), (a, y), (a, b), (x, b))
        )
        fs.append([i + 3, i + 2, i + 1, i])
        mats.append(k)

    # Keep four datum vertices for the audited quiet-zone boundary. Tile the face in
    # one plane; overlapping black/white polygons give depth-fighting in a real camera render.
    vs.extend(org + u * X + v * Y for X, Y in ((-h, -h), (h, -h), (h, h), (-h, h)))
    s = SIDE / 2
    for x, y, a, b in ((-h, -h, h, -s), (-h, s, h, h), (-h, -s, -s, s), (s, -s, h, s)):
        quad(x, y, a, b, 0, 0)
    for j, row in enumerate(grid):
        for k, val in enumerate(row):
            quad(
                -s + SIDE * k / 6,
                -s + SIDE * j / 6,
                -s + SIDE * (k + 1) / 6,
                -s + SIDE * (j + 1) / 6,
                0,
                int(val == 0),
            )
    o = add(st + " | Tag " + str(n), vs, fs, "paper")
    o.data.materials.append(mat("ink"))
    for f, k in zip(o.data.polygons, mats):
        f.material_index = k
    o["tag_id"] = n
    o["nominal_black_edge_mm"] = SIDE
    o["world_neutral_center"] = list(org.astype(float))
    o["artwork_to_carrier_face_mm"] = depth
    parent(
        o,
        ("iris_move" if st == "iris" else "beam_move")
        if idx == 2
        else ("iris_lift" if st == "iris" else "fixed"),
    )


def camera(st):
    SOURCES[st]
    e, u, v, n = uvw(st)
    cam = bpy.data.cameras.new(PRE + st + " calibrated view")
    cam.sensor_fit = "HORIZONTAL"
    cam.sensor_width = 36
    cam.lens = 18 / math.tan(math.radians(65 / 2))
    cam.clip_start = 2.0
    cam.clip_end = 550
    ob = bpy.data.objects.new(cam.name, cam)
    bpy.data.collections[COL].objects.link(ob)
    M = Matrix(np.eye(4))
    M.col[0] = Vector((*u, 0))
    M.col[1] = Vector((*-v, 0))
    M.col[2] = Vector((*-n, 0))
    M.col[3] = Vector((*e, 1))
    ob.matrix_world = M
    cam.display_size = 3
    return ob


def main():
    assert (
        hashlib.sha256(OLD.read_bytes()).hexdigest()
        == "83eb3f8b572a66d270ede296b98601af5e3ebee191ef35a01125039d0dd2aab9"
    )
    bpy.ops.wm.open_mainfile(filepath=str(OLD))
    sc = bpy.context.scene
    f = sc.frame_current
    iris, beam = mechanisms()
    iris.height(0)
    iris.pose(0)
    beam.pose(-1)
    c = bpy.data.collections.new(COL)
    sc.collection.children.link(c)
    with np.load(P / "cad/geometry.npz") as ds:
        for i, row in enumerate(json.loads((P / "cad/manifest.json").read_text())):
            o = add(
                row["name"], ds[f"{i}v"].tolist(), ds[f"{i}f"].tolist(), row["material"]
            )
            parent(o, row["motion"])
            o["custom_made"] = row["custom"]
    grids = json.loads((P / "cad/markers.json").read_text())
    for st, loc in SOURCES.items():
        for i, n in enumerate(loc["ids"]):
            target(st, i, n, grids[str(n)])
        camera(st)
    # Force restoring animated donor transforms through normal timeline evaluation.
    sc.frame_set(f + 1)
    sc.frame_set(f)
    bpy.context.view_layer.update()
    c["mechanical_donor_sha256"] = hashlib.sha256(OLD.read_bytes()).hexdigest()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT), compress=True)


if __name__ == "__main__":
    main()
