"""Render the verified arm meshes, joint assembly and fit models with Blender in background mode."""

import bpy
import json
import sys
from pathlib import Path
from mathutils import Matrix, Vector
import numpy as np

B = Path(__file__).resolve().parent / "generated/post-mount"
OUT = B / "review"
C = B / "dynamic-loads/power/brake-faults/coupon"
VIEWS = json.loads((OUT / "render-placements.json").read_text())


def material(name, color, metallic):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*color, 1)
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Roughness"].default_value = 0.32
    return mat


def render(name):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    s.cycles.samples = 14
    s.cycles.use_denoising = True
    s.render.threads_mode = "FIXED"
    s.render.threads = 5
    s.world = bpy.data.worlds.new("Studio")
    s.world.use_nodes = True
    s.world.node_tree.nodes["Background"].inputs[0].default_value = (0.8, 0.86, 0.93, 1)
    s.world.node_tree.nodes["Background"].inputs[1].default_value = 0.6
    s.render.film_transparent = True
    s.render.image_settings.color_mode = "RGBA"
    mats = [
        material("Aluminium", (0.49, 0.56, 0.60), 0.65),
        material("Drive housing", (0.045, 0.13, 0.16), 0.55),
        material("Flange", (0.44, 0.20, 0.068), 0.65),
        material("Fasteners", (0.11, 0.145, 0.17), 0.8),
        material("Printed fit model", (0.13, 0.33, 0.40), 0.22),
    ]
    proof = C / "wrist-proof"
    reclocked = name in ("chd25-reclocked", "chd25-reclocked-exploded")
    size25 = reclocked or name in ("chd25-arm", "chd25-exploded")
    six_chd = size25 or name in ("six-chd-arm","six-chd-exploded")
    chd = six_chd or name in ("chd-arm", "chd-exploded-arm")
    if chd:
        folder = B/"chd-20/arrangement-screen" if six_chd else B/"chd-20"
        if size25:
            folder = B / "chd-25"
            if reclocked:
                folder = folder / "reclocked"
        poses = json.loads((folder / "arm-placement.json").read_bytes())[name]
        data = B / "chd-25/arm-mesh.npz" if size25 else B / "chd-20/arm-mesh.npz"
    elif name == "wrist-proof":
        poses = json.loads((proof / "placement.json").read_text())
        data = proof / "mesh.npz"
    elif name.startswith("part-"):
        key = (
            name[5:].replace("coupon-", "coupon/", 1)
            if name.startswith("part-coupon-")
            else name[5:]
        )
        poses = [(key, key, np.eye(4))]
        data = OUT / "print-mesh.npz"
    else:
        poses = VIEWS[name]
        data = (C if name == "brake-coupon" else B) / "mesh.npz"
    pts = []
    cache = {}
    with np.load(data) as db:
        for n, key, t in poses:
            t = np.array(t, dtype=float)
            v = db[key + " vertices"]
            if key not in cache:
                mesh = bpy.data.meshes.new(key)
                mesh.from_pydata((v * 0.001).tolist(), [], db[key + " faces"].tolist())
                mesh.update()
                k = (
                    4
                    if name.startswith("part-")
                    else (
                        1
                        if "drive-envelope" in key or "CHD-housing" in key
                        else (
                            2
                            if any(
                                x in key
                                for x in (
                                    "output-adapter",
                                    "drive-nose",
                                    "facing",
                                    "rotor-adapter",
                                    "CHD-rotor",
                                )
                            )
                            else (
                                3
                                if any(
                                    x in key
                                    for x in (
                                        "screw",
                                        "washer",
                                        "pin",
                                        "post-",
                                        "adjuster",
                                    )
                                )
                                else 0
                            )
                        )
                    )
                )
                if name == "wrist-proof":
                    k = (
                        2
                        if key == "slug"
                        else (
                            1
                            if key == "coupon"
                            else 3
                            if "screw" in key or "seam-" in key
                            else 0
                        )
                    )
                mesh.materials.append(mats[k])
                cache[key] = mesh
            obj = bpy.data.objects.new(n, cache[key])
            s.collection.objects.link(obj)
            pts.append((v @ t[:3, :3].T + t[:3, 3]) * 0.001)
            t[:3, 3] *= 0.001
            obj.matrix_world = Matrix(t.tolist())
    p = np.vstack(pts)
    zup = Vector((0, 0, 1))
    camvec = Vector((1.1, -1.6, 0.84))
    W, H = 1600, 1080
    if name in ("pickup-arm", "exploded-arm") or chd:
        # Long horizontal pickup chain on the XY workbench.
        camvec = Vector((1.00, -1.4, 1.12))
    if name == "six-axis":
        camvec = Vector((1.1, -2, 0.68))
        W, H = 1280, 1480
    if name == "exploded-joint":
        camvec = Vector((1, -2, 0.68))
        W, H = 1050, 1480
    if name == "brake-coupon":
        camvec = Vector((1.2, -1.65, 1.05))
    if name.startswith("part-"):
        W, H = 640, 490
    camvec.normalize()
    right = zup.cross(camvec).normalized()
    up = camvec.cross(right).normalized()
    axes = np.array([right[:], up[:], camvec[:]])
    local = p @ axes.T
    lo, hi = local.min(0), local.max(0)
    center = Vector((axes.T @ ((lo + hi) * 0.5)).tolist())
    span = float(np.ptp(p, axis=0).max())
    cam = bpy.data.cameras.new("Technical view")
    cam.type = "ORTHO"
    cam.ortho_scale = 1.12 * max(hi[0] - lo[0], (hi[1] - lo[1]) * W / H) * max(1, H / W)
    cam.clip_start = 0.0001
    obj = bpy.data.objects.new("Camera", cam)
    s.collection.objects.link(obj)
    obj.location = center + camvec * max(span * 3, 1)
    obj.rotation_euler = (-camvec).to_track_quat("-Z", "Y").to_euler()
    s.camera = obj
    for index, (dir, power, size) in enumerate(
        [((-1, -2, 3), 130, 0.95), ((2, 1, 2), 95, 1.2), ((1, -1, -0.3), 30, 0.9)]
    ):
        light = bpy.data.lights.new("Softbox", "AREA")
        light.energy = power * span**2
        light.shape = "DISK"
        light.size = size * span
        lamp = bpy.data.objects.new(f"Studio {index + 1}", light)
        s.collection.objects.link(lamp)
        lamp.location = center + Vector(dir).normalized() * span * 1.8
        lamp.rotation_euler = (
            (center - lamp.location).to_track_quat("-Z", "Y").to_euler()
        )
    s.render.resolution_x = W
    s.render.resolution_y = H
    s.render.resolution_percentage = 100
    destination = B / "chd-20" if chd else proof if name == "wrist-proof" else OUT
    if six_chd: destination=B/"chd-20/arrangement-screen"
    if size25: destination = folder
    if name in ("wrist-proof", "chd-arm", "six-chd-arm", "chd25-arm", "chd25-reclocked"):
        s.unit_settings.system = "METRIC"
        s.unit_settings.length_unit = "MILLIMETERS"
        s.render.filepath = "//" + name + ".png"
        scene_path = destination / ("arm.blend" if chd else "proof-assembly.blend")
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(scene_path))
        bpy.ops.wm.open_mainfile(filepath=str(scene_path))
        s = bpy.context.scene
        measured = 0.0
        with np.load(data) as source:
            for label, key, t in poses:
                obj = s.objects[label]
                matrix = np.array(obj.matrix_world)
                local = np.array([vertex.co[:] for vertex in obj.data.vertices])
                actual = (local @ matrix[:3, :3].T + matrix[:3, 3]) * 1000
                expected = source[key + " vertices"]
                if chd:
                    t = np.asarray(t)
                    expected = expected @ t[:3, :3].T + t[:3, 3]
                measured = max(
                    measured, float(np.linalg.norm(actual - expected, axis=1).max())
                )
        assert measured < 0.001 and sum(o.type == "MESH" for o in s.objects) == len(
            poses
        )
        (
            destination
            / ("arm-blender-readback.json" if chd else "blender-readback.json")
        ).write_text(
            json.dumps(dict(groups=len(poses), max_vertex_error_mm=measured), indent=2)
            + "\n"
        )
    s.render.filepath = str(destination / (name + ".png"))
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    for view in sys.argv[sys.argv.index("--") + 1 :]:
        render(view)
