"""Build and reopen the three vertical spindle arrangements from the bearing qualification."""

import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Euler

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "workcell")]

OUT = ROOT / "generated/bearing-loads"
SCENE = "Spindle bearing load study"
BLEND = OUT / "straight-link-comparison.blend"


def build(records):
    from blender import chain, obj, scene
    from kit import Layout, transform

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene(SCENE)
    for row in records:
        n = row["straight_links"]
        label = f"{n} links"
        layout = Layout((("joint", 0),) + (("link", 0),) * n, 0.25, 70.0)
        assert layout.identity == row["assembly"]
        base = obj(label, matrix=transform(x=300 * n))
        base["assembly_sha256"] = layout.identity
        base["equivalent_load_bound_n"] = row["bounds"][0][3]
        base["admission"] = row["admission"]
        tip = chain(label, layout, [0], base)
        xyz = obj(label + " bearing center", base, transform(z=133))
        xyz.empty_display_type = "SPHERE"
        xyz.empty_display_size = 7
        xyz.show_in_front = True
        force = obj(label + " lateral witness", tip, transform(z=70, pitch=90))
        force.empty_display_type = "SINGLE_ARROW"
        force.empty_display_size = 78
        force.show_in_front = True
        force["world_force_n"] = [450.0, 0.0, 0.0]
        curve = bpy.data.curves.new(label + " result", "FONT")
        curve.align_x = "CENTER"
        curve.size = 11
        decision = "pass" if row["admission"] == "pass" else "hold"
        curve.body = f"{n} straight link{'s' if n != 1 else ''}\n{row['bounds'][0][3]:,.0f} N   {decision}"
        caption = obj(label + " annotation", base, data=curve)
        caption.location = (0, -72, -30)
        caption.rotation_euler.x = math.pi / 2
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            view = area.spaces.active.region_3d
            view.view_perspective = "ORTHO"
            view.view_rotation = Euler(
                (math.radians(83), 0, math.radians(-6))
            ).to_quaternion()
            view.view_location = (300, 0, 205)
            view.view_distance = 1120
            area.spaces.active.clip_end = 10000
            area.spaces.active.shading.color_type = "MATERIAL"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(BLEND), compress=True)


def verify(records):
    s = bpy.data.scenes[SCENE]
    bpy.context.window.scene = s
    bpy.context.view_layer.update()
    assert abs(s.unit_settings.scale_length - 0.001) < 1e-9
    audit = []
    for row in records:
        n = row["straight_links"]
        label = f"{n} links"
        base = s.objects[label]
        force = s.objects[label + " lateral witness"]
        center = s.objects[label + " bearing center"]
        arm_mm = (
            np.array(force.matrix_world.translation) - center.matrix_world.translation
        )
        force_n = np.array(force.matrix_world)[:3, 2] * 450
        np.testing.assert_allclose(arm_mm, [0, 0, 97 + 130 * n], atol=1e-5)
        np.testing.assert_allclose(force_n, force["world_force_n"], atol=1e-4)
        moment = np.linalg.norm(np.cross(arm_mm / 1000, force_n))
        # Small nonzero CAD gravity eccentricity adds up to 0.001 Nm to the lateral witness.
        assert abs(moment - row["lateral_witness"][0][2]) < 0.001
        assert (
            base["assembly_sha256"] == row["assembly"]
            and base["admission"] == row["admission"]
        )
        assert abs(base["equivalent_load_bound_n"] - row["bounds"][0][3]) < 1e-8
        mesh_count = sum(o.type == "MESH" for o in base.children_recursive)
        assert mesh_count == 9 + 2 * n
        audit.append(
            dict(
                straight_links=n,
                mesh_parts=mesh_count,
                bearing_to_load_mm=arm_mm.tolist(),
                applied_moment_nm=moment,
                assembly=base["assembly_sha256"],
            )
        )
    (OUT / "blender-readback.json").write_text(json.dumps(audit, indent=2) + "\n")


if __name__ == "__main__":
    evidence = json.loads((OUT / "straight-links.json").read_text())
    if "verify" in sys.argv:
        verify(evidence)
    else:
        build(evidence)
