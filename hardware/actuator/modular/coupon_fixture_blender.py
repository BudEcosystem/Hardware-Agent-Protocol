"""Create and reopen an adjustable Blender assembly from the machining meshes."""

from pathlib import Path
import sys
import json
import bpy
import numpy as np
from mathutils import Vector

OUT = Path(__file__).resolve().parent / "generated/motor-harness/coupon-bench"
FILE = OUT / "coupon-bench.blend"


def driver(obj, axis, expression, variables):
    d = obj.driver_add("location", axis).driver
    for variable in variables:
        v = d.variables.new()
        v.name = variable
        v.targets[0].id = bpy.data.objects["Bench settings"]
        v.targets[0].data_path = f'["{variable}"]'
    d.expression = expression


def create(folder):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "Coupon bench"
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 0.001
    scene.unit_settings.length_unit = "MILLIMETERS"
    meshes = {}
    for p in folder.glob("*.stl"):
        bpy.ops.wm.stl_import(filepath=str(p))
        imported = bpy.context.selected_objects[0]
        meshes[p.stem] = imported.data
        bpy.data.objects.remove(imported, do_unlink=True)

    def part(name, data=None, parent=None):
        item = bpy.data.objects.new(name, data)
        scene.collection.objects.link(item)
        item.parent = parent
        if data is None:
            item.empty_display_size = 4
        return item

    control = part("Bench settings")
    for key, value, minimum, maximum, desc in [
        (
            "station",
            2,
            0,
            2,
            "Support pair hole index for 60, 80 or 100 mm nominal span",
        ),
        ("diameter", 12.0, 10.0, 18.0, "Unloaded sample diameter in mm"),
        ("stroke", 0.0, 0.0, 2.4, "Nose downward travel in mm from tangent contact"),
    ]:
        control[key] = value
        control.id_properties_ui(key).update(min=minimum, max=maximum, description=desc)
    part("Bed", meshes["base"])
    for name, sign in (("Left support", -1), ("Right support", 1), ("Loading nose", 0)):
        parent = part(name)
        if sign:
            parent.location.z = 12
            driver(parent, 0, f"{sign}*(30+10*station)", ["station"])
            for y in (-27, 27):
                screw = part(name + f" screw {y}", meshes["clamp_screw"], parent)
                screw.location.y = y
        else:
            parent.rotation_euler.x = np.pi
            driver(parent, 2, "94+diameter-stroke", ["diameter", "stroke"])
        for k in ("yoke", "roller", "axle", "washer", "nut"):
            part(name + " " + k, meshes[k], parent)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(FILE), compress=True)


def verify():
    scene = bpy.context.scene
    assert (
        scene.name == "Coupon bench"
        and abs(scene.unit_settings.scale_length - 0.001) < 1e-8
    )
    assert sum(o.type == "MESH" for o in scene.objects) == 20
    ctrl = scene.objects["Bench settings"]
    for index in range(3):
        for diameter, stroke in [
            (10.0, 0.0),
            (12.0, 0.0),
            (18.0, 0.0),
            (10.0, 2.4),
            (18.0, 2.4),
        ]:
            ctrl["station"] = index
            ctrl["diameter"] = diameter
            ctrl["stroke"] = stroke
            ctrl.update_tag()
            bpy.context.view_layer.update()
            for name, expected in [
                ("Left support", [-30 - index * 10, 0, 46]),
                ("Right support", [30 + index * 10, 0, 46]),
                ("Loading nose", [0, 0, 60 + diameter - stroke]),
            ]:
                axis = scene.objects[name + " roller"].matrix_world @ Vector((0, 0, 34))
                np.testing.assert_allclose(axis, expected, atol=0.0001, rtol=0)
                box = np.array(scene.objects[name + " roller"].bound_box)
                np.testing.assert_allclose(
                    box.max(axis=0) - box.min(axis=0), [14, 28, 14], atol=0.02, rtol=0
                )
    (OUT / "blender-readback.json").write_text(
        json.dumps(
            dict(
                editable_mesh_objects=20,
                reopened_setups=15,
                spans_mm=[60, 80, 100],
                stroke_range_mm=[0, 2.4],
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :]
    verify() if args == ["verify"] else create(Path(args[0]))
