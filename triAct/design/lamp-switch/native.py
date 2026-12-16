"""Construct or reopen the additive workstation study; sample all inherited solids against the new parts."""

import hashlib
import json
from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils import Matrix, Vector

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from geometry import MOUNT, cycle, transform  # noqa: E402

sys.path.insert(0, str(P.parent / "service-fit/workstation"))
import check as host  # noqa: E402

SOURCE = P.parent / "distal-reader/cable-dress/review/Dressed-distal-workstation.blend"
SHA = "f5d0e00405acfcd0c060b7051d38ee4b2b0b18c9d02db6f566a042ef27917b9b"
OUT = P / "review/Lamp-rocker-workstation.blend"
PREFIX = "Rocker trial | "


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build():
    assert sha(SOURCE) == SHA
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    c = bpy.data.collections.new("Conditional external lamp rocker")
    bpy.context.scene.collection.children.link(c)
    c["Source SHA256"] = SHA
    rows = json.loads((P / "cad/parts.json").read_text())
    with np.load(P / "cad/parts.npz") as d:
        for i, r in enumerate(rows):
            name = PREFIX + r["name"]
            m = bpy.data.meshes.new(name)
            m.from_pydata(d[f"v{i}"].tolist(), [], d[f"f{i}"].tolist())
            m.update()
            o = bpy.data.objects.new(name, m)
            c.objects.link(o)
            o["lamp_group"] = r["group"]
            o.rotation_mode = "QUATERNION"
            mat = bpy.data.materials.new(name)
            mat.diffuse_color = (*r["color"], 1)
            mat.use_nodes = True
            bs = mat.node_tree.nodes["Principled BSDF"]
            bs.inputs["Base Color"].default_value = mat.diffuse_color
            bs.inputs["Metallic"].default_value = 0.5 if "metal" in r["name"] else 0.23
            m.materials.append(mat)
            o.matrix_world = Matrix(MOUNT.tolist())
    for f in range(350, 441):
        a, q = cycle(f)
        states = {
            g: Matrix((MOUNT @ transform(g, a, q)).tolist())
            for g in {o["lamp_group"] for o in c.objects}
        }
        for o in c.objects:
            g = o["lamp_group"]
            o.matrix_world = states[g]
            if g != "fixed":
                for prop in ("location", "rotation_quaternion", "scale"):
                    o.keyframe_insert(data_path=prop, frame=f)
    bpy.context.scene.frame_set(350)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT), compress=True)


def audit():
    bpy.ops.wm.open_mainfile(filepath=str(OUT))
    scene = bpy.context.scene
    scene.frame_set(350)
    solids, _ = host.gather()
    background = [s for s in solids if not s.name.startswith(PREFIX)]
    new = [s for s in solids if s.name.startswith(PREFIX)]
    groups = {o.name: o["lamp_group"] for o in scene.objects if "lamp_group" in o}
    near = [
        s
        for s in background
        if np.all(s.high > [4, -183, 0.5]) and np.all(s.low < [75, -97, 66])
    ]
    if "--host-cache" in sys.argv:
        # Include the pull-out corridor. STEP mates remain in the factory housing.
        candidates = [
            s
            for s in background
            if np.all(s.high > [12, -210, -1]) and np.all(s.low < [75, -97, 70])
        ]
        payload = {"names": np.array([o.name for o in candidates])}
        for i, o in enumerate(candidates):
            payload[f"v{i}"] = o.xyz
            payload[f"f{i}"] = o.faces
        np.savez_compressed(sys.argv[sys.argv.index("--host-cache") + 1], **payload)
    expected = {
        ("I lower jaw shoe", "Base • lower shell"),
        ("O lower jaw shoe", "Base • lower shell"),
        ("I clamp swivel pad", "Base • lamp housing"),
        ("O clamp swivel pad", "Base • lamp housing"),
        ("Reference rocker, OFF contour", "Base • lamp housing"),
    }
    collisions = {}
    allcontacts = {}
    vertices = {
        s.name: np.asarray([v.co for v in bpy.data.objects[s.name].data.vertices])
        for s in new
    }
    from mathutils import Vector

    pad_contact = []
    for cx in (19.0, 66.0):
        for source, z, y0, y1, sg in [
            ("Base • lamp housing", 38.50, -110.10, -105.90, 1),
            ("Base • lower shell", 5.50, -108.0, -102.10, -1),
        ]:
            part = next(h for h in background if h.name == source)
            tree = host.mounts.surface(part)
            gaps = []
            for xx in np.linspace(cx - 3.65, cx + 3.65, 9):
                for yy in np.linspace(y0, y1, 9):
                    hit, *_ = tree.ray_cast(
                        Vector((xx, yy, z + sg * 2.5)), Vector((0, 0, -sg)), 8
                    )
                    if hit:
                        gaps.append(round(sg * (z - hit.z), 4))
            pad_contact.append(
                dict(
                    jaw_center_x=cx,
                    host=source,
                    face=81,
                    support_samples=sum(abs(distance) < 0.12 for distance in gaps),
                    max_gap_mm=max(gaps),
                )
            )
    assert all(m["support_samples"] >= 50 for m in pad_contact), pad_contact
    from types import SimpleNamespace

    for f in range(350, 440):
        a, q = cycle(f)
        scene.frame_set(f)
        for s in new:
            g = groups[s.name]
            if f > 350 and g == "fixed":
                continue
            o = bpy.data.objects[s.name]
            v0 = vertices[s.name]
            M = np.asarray(o.matrix_world)
            v = v0 @ M[:3, :3].T + M[:3, 3]
            t = SimpleNamespace(
                name=s.name,
                xyz=v,
                faces=s.faces,
                low=v.min(0),
                high=v.max(0),
                tree=None,
            )
            for h in near:
                if np.any(t.low > h.high + 0.00001) or np.any(t.high < h.low - 0.00001):
                    continue
                if host.solid_hit(t, h):
                    key = (t.name.removeprefix(PREFIX), h.name)
                    target = allcontacts if key in expected else collisions
                    target.setdefault("|".join(key), []).append(f)
    report = dict(
        source_sha256=sha(SOURCE),
        native_sha256=sha(OUT),
        step_sha256=sha(P / "cad/Lamp-rocker-first-article.step"),
        donor_instances=len(background),
        broadphase_candidates=len(near),
        parts=len(new),
        armed_frames_checked=90,
        intended_interface_frames=allcontacts,
        pad_contact=pad_contact,
        unexpected=collisions,
    )
    print(json.dumps(report)[:4000], flush=True)
    (P / "review/host-fit.json").write_text(json.dumps(report, indent=2) + "\n")
    assert not collisions, collisions


def render():
    bpy.ops.wm.open_mainfile(filepath=str(OUT))
    s = bpy.context.scene
    s.frame_set(350)
    c = bpy.data.cameras.new("Study detail")
    o = bpy.data.objects.new("Study detail", c)
    s.collection.objects.link(o)
    o.location = (90, -267, 87)
    target = Vector((37, -139, 30))
    o.rotation_euler = (target - o.location).to_track_quat("-Z", "Y").to_euler()
    c.type = "ORTHO"
    c.ortho_scale = 117
    s.camera = o
    s.render.engine = "BLENDER_WORKBENCH"
    s.display.shading.light = "STUDIO"
    s.display.shading.color_type = "MATERIAL"
    s.display.shading.show_shadows = True
    s.display.shading.show_cavity = True
    s.display.shading.cavity_type = "WORLD"
    s.render.resolution_x = 1000
    s.render.resolution_y = 720
    s.render.resolution_percentage = 100
    s.render.filepath = str(P / "review/Rocker-detail.png")
    s.render.image_settings.file_format = "PNG"
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    globals()[sys.argv[-1]]()
