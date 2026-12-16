"""Create and verify the adjustable balanced load fixture in Blender."""

import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

OUT = Path(__file__).resolve().parent / "generated/inertia-bench"
FILE = OUT / "inertia-bench.blend"


def create(meshes):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 0.001
    scene.unit_settings.length_unit = "MILLIMETERS"
    rotor = bpy.data.objects.new("Moving fixture", None)
    scene.collection.objects.link(rotor)
    rotor.empty_display_type = "CIRCLE"
    rotor.empty_display_size = 40
    rotor["station"] = 2
    rotor.id_properties_ui("station").update(
        min=0, max=2, description="0 inner 90 mm, 1 middle 205 mm, 2 outer 305 mm"
    )
    for path in sorted(meshes.glob("*.stl")):
        bpy.ops.wm.stl_import(filepath=str(path))
        obj = bpy.context.selected_objects[0]
        obj.name = path.stem
        if path.stem.startswith("joint-") and path.stem != "joint-output-adapter":
            obj.color = (0.28, 0.34, 0.39, 1)
            continue
        obj.parent = rotor
        obj.color = (
            (0.78, 0.43, 0.15, 1)
            if path.stem.startswith("block")
            else (0.55, 0.64, 0.71, 1)
        )
        if path.stem.startswith("block"):
            # The block and screw names encode the signed station followed by optional signed Y.
            sign = -1 if path.stem.startswith(("block--1", "block-screw--1")) else 1
            d = obj.driver_add("location", 0).driver
            var = d.variables.new()
            var.name = "station"
            var.targets[0].id = rotor
            var.targets[0].data_path = '["station"]'
            d.expression = (
                f"{sign}*((90 if station<0.5 else (205 if station<1.5 else 305))-305)"
            )
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            sp = area.spaces.active
            sp.shading.color_type = "OBJECT"
            sp.region_3d.view_distance = 900
            sp.region_3d.view_rotation = Vector((0.65, -1, -0.8)).to_track_quat(
                "-Z", "Y"
            )
            sp.clip_end = 10000
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(FILE))


def verify():
    bpy.ops.wm.open_mainfile(filepath=str(FILE))
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    assert len(meshes) == 20
    rotor = bpy.data.objects["Moving fixture"]

    def center(o):
        return np.mean([o.matrix_world @ Vector(v) for v in o.bound_box], axis=0)

    for i, r in enumerate((90, 205, 305)):
        rotor["station"] = i
        rotor.update_tag()
        bpy.context.view_layer.update()
        for sign in (-1, 1):
            assert abs(center(bpy.data.objects[f"block-{sign}"])[0] - sign * r) < 0.03
            for y in (-23, 23):
                np.testing.assert_allclose(
                    center(bpy.data.objects[f"block-screw-{sign}-{y}"])[:2],
                    [sign * r, y],
                    atol=0.03,
                )
    (OUT / "blender-readback.json").write_text(
        json.dumps(
            dict(
                reopened_meshes=len(meshes),
                stations_mm=[90, 205, 305],
                matched_moving_screws_per_station=4,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :]
    verify() if args == ["verify"] else create(Path(args[0]))
