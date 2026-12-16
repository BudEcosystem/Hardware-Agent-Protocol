"""Render the installed and separated root joint using the STEP assembly and joint scene."""

import json
from pathlib import Path
import sys

import numpy as np

CHD = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
OUT = CHD / "foundation"


def meshes():
    import cadquery as cq

    data = {}
    for solid, path, loc, _ in cq.Assembly.load(str(OUT / "root-installation.step")):
        name = path.split("/")[-1]
        if name == "CHD root joint":
            continue
        vertices, faces = solid.moved(loc).tessellate(0.05, 0.12)
        data[name + " v"] = np.array([v.toTuple() for v in vertices])
        data[name + " f"] = np.array(faces)
    np.savez_compressed(OUT / "installation-mesh.npz", **data)

    inventory = {}
    for name in ("scalloped-foot", "support-plate"):
        shape = cq.importers.importStep(str(OUT / (name + ".step"))).val()
        shaped = shape.translate((0, 0, -shape.BoundingBox().zmin))
        file = OUT / (name + "-fit.stl")
        cq.exporters.export(shaped, str(file), tolerance=0.025, angularTolerance=0.12)
        raw = file.read_bytes()
        triangle = np.dtype(
            [("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attr", "<u2")]
        )
        faces = np.frombuffer(raw, offset=84, dtype=triangle)["vertices"].astype(float)
        assert len(faces) == int.from_bytes(raw[80:84], "little")
        vertices, idx = np.unique(
            np.round(faces.reshape(-1, 3), 5), axis=0, return_inverse=True
        )
        faces_idx = idx.reshape(-1, 3)
        edges = np.concatenate([faces_idx[:, [i, (i + 1) % 3]] for i in range(3)])
        _, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
        volume = (
            np.einsum("ij,ij->", faces[:, 0], np.cross(faces[:, 1], faces[:, 2])) / 6
        )
        assert (
            counts.min() == counts.max() == 2
            and vertices[:, 2].min() == 0
            and abs(volume / shape.Volume() - 1) < 0.002
        )
        inventory[name] = dict(
            triangles=len(faces),
            dimensions_mm=np.ptp(vertices, axis=0).tolist(),
            mesh_volume_mm3=volume,
            cad_volume_mm3=shape.Volume(),
        )
    (OUT / "print-readback.json").write_text(json.dumps(inventory, indent=2) + "\n")


def scene():
    import bpy
    from mathutils import Vector

    bpy.ops.wm.open_mainfile(filepath=str(CHD / "joint.blend"))
    s = bpy.context.scene
    s.frame_set(1)
    parts = [o for o in s.objects if o.type == "MESH"]
    for obj in parts:
        obj.animation_data_clear()
    data = np.load(OUT / "installation-mesh.npz")
    fresh = {}
    for key in data.files:
        if not key.endswith(" v"):
            continue
        name = key[:-2]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata((data[key] * 0.001).tolist(), [], data[name + " f"].tolist())
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        s.collection.objects.link(obj)
        fresh[name] = obj
        color = (
            (0.18, 0.32, 0.38)
            if name == "Support plate"
            else (0.6, 0.38, 0.13)
            if name == "Scalloped foot"
            else (0.33, 0.36, 0.38)
        )
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (*color, 1)
        mat.use_nodes = True
        shader = mat.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = (*color, 1)
        shader.inputs["Metallic"].default_value = 0.6
        mesh.materials.append(mat)
    for obj in parts + list(fresh.values()):
        dz = 0.12
        if obj.name == "Scalloped foot" or obj.name == "Base clock pin":
            dz = 0.047
        elif obj.name == "Support plate":
            dz = 0
        elif obj.name.startswith("Plate "):
            dz = -0.021
        elif obj.name.startswith("Base seam "):
            dz = 0.16
        for frame, z in ((1, 0), (45, dz)):
            obj.location.z = z
            obj.keyframe_insert(data_path="location", frame=frame)
    s.timeline_markers.clear()
    s.timeline_markers.new("Installed", frame=1)
    s.timeline_markers.new("Separated mounting stack", frame=45)
    cam = s.camera
    cam.animation_data_clear()
    cam.data.animation_data_clear()
    for frame, z, span in [(1, 0.063, 0.31), (45, 0.116, 0.42)]:
        center = Vector((0, 0, z))
        cam.location = center + Vector((0.32, -0.62, 0.31))
        cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
        cam.data.ortho_scale = span
        cam.keyframe_insert(data_path="location", frame=frame)
        cam.data.keyframe_insert(data_path="ortho_scale", frame=frame)
    s.frame_set(1)
    bpy.context.preferences.filepaths.save_version = 0
    path = OUT / "root-installation.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path))
    s = bpy.context.scene
    error = 0
    for name in fresh:
        obj = s.objects[name]
        check = np.array([v.co[:] for v in obj.data.vertices]) * 1000
        error = max(
            error, float(np.linalg.norm(check - data[name + " v"], axis=1).max())
        )
    assert error < 0.001 and len(fresh) == 19
    (OUT / "blender-readback.json").write_text(
        json.dumps(
            dict(
                joint_objects=len(parts),
                mounting_objects=len(fresh),
                maximum_mount_vertex_error_mm=error,
            ),
            indent=2,
        )
        + "\n"
    )
    for frame, name in [(1, "installed"), (45, "exploded")]:
        s.frame_set(frame)
        s.render.filepath = str(OUT / (name + ".png"))
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    if "--mesh" in sys.argv:
        meshes()
    else:
        scene()
