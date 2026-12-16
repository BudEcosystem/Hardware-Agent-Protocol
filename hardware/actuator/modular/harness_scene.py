"""Editable compact arm, stator fittings and twelve routed leads at the live HMS pose."""

import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "workcell")]
from harness_sleeve import installed_sleeve  # noqa: E402
from kit import Layout, transform  # noqa: E402
from blender import chain, mesh, obj, scene  # noqa: E402

PARTS = HERE / "generated/motor-harness"
profile = next((r for r in ("rack-b", "rack-c", "rack-d", "rack-e", "rack-f") if r in sys.argv), "rack")
OUT = PARTS if profile == "rack" else PARTS / profile
extended = "two-link" in sys.argv
if extended:
    OUT = OUT / "two-link"
loaded_dock = "loaded-dock" in sys.argv
if loaded_dock:
    if profile != "rack-f" or extended:
        raise ValueError("loaded dock uses the compact F rack")
    OUT = HERE / "generated/loaded-dock"
transferred_dock = "transferred-dock" in sys.argv
if transferred_dock:
    if loaded_dock or profile != "rack-f" or not extended:
        raise ValueError("transferred dock requires the two-link F rack")
    OUT = HERE / "generated/two-link-dock"
FILE = OUT / "motor-harness.blend"
LABEL = "Rack arm"
name = ("six-axis-180-2link-ace-" if extended else "six-axis-360-ace-") + profile
if loaded_dock or transferred_dock:
    name += "-inertia-sim"
layout = Layout.read(HERE / "layouts/guided-camera" / (name + ".json"))
pose = json.loads((OUT / "installed-pose.json").read_text())
carrier = json.loads((PARTS / "carrier.json").read_text())
installation = layout.harness


def tube(name, coords, radii, color):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 1
    curve.bevel_depth = 1
    curve.bevel_resolution = 3
    poly = curve.splines.new("POLY")
    poly.points.add(len(coords) - 1)
    for point, co, r in zip(poly.points, coords, radii):
        point.co = (*co, 1)
        point.radius = r
    item = obj(name, data=curve)
    mat = bpy.data.materials.get(color[0]) or bpy.data.materials.new(color[0])
    mat.diffuse_color = color[1]
    curve.materials.append(mat)
    return item


def sleeve_curve(name, path, axis, radius):
    if "sleeves" not in installation:
        # Prescribed-curve revisions export the original 21 boot stations.
        return (
            np.vstack([path[0] - 12 * axis, path[0] - 0.01 * axis, path[:21]]),
            np.r_[radius + 1.5, radius + 1.5, np.linspace(radius + 3, radius + 1, 21)],
        )
    sleeve = installed_sleeve(installation, name)
    distance = np.r_[0, np.linalg.norm(np.diff(path, axis=0), axis=1).cumsum()]
    stations = np.unique(
        np.r_[distance[distance < sleeve.length_mm], [v for v, _ in sleeve.section]]
    )
    coords = np.column_stack([np.interp(stations, distance, col) for col in path.T])
    wall = np.interp(stations, *zip(*sleeve.section))
    return (
        np.vstack([path[0] - 12 * axis, path[0] - 0.01 * axis, coords]),
        np.r_[radius + 1.5, radius + 1.5, radius + wall],
    )


def create():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = scene(LABEL)
    s["assembly"] = layout.identity
    base = obj("Bench origin")
    chain(LABEL, layout, pose["joints_deg"], base)
    frames = layout.frames(pose["joints_deg"])[0]
    for axis, station in enumerate(range(0, 11, 2)):
        parent = s.objects[f"{LABEL} {station + 1:02d} input"]
        clock = transform(roll_z=90 * installation["clocks"][axis])
        entry = obj(f"J{axis + 1} stator support", parent, clock)
        for name in carrier["routed_scene_solids"]:
            mesh("motor-harness/" + name, f"J{axis + 1}", entry)
        for k, (branch, r) in enumerate((("motor", 6), ("feedback", 5))):
            name = f"J{axis + 1}-{branch}"
            path = np.array(pose["spans"][name])
            tube(
                name + " extension",
                path,
                [r] * len(path),
                ("Motor", (0.12, 0.18, 0.27, 1))
                if k == 0
                else ("Encoder", (0.12, 0.54, 0.46, 1)),
            )
            rigid_axis = (frames[station] @ clock)[:3, 1]
            boot, sleeve_radii = sleeve_curve(name, path, rigid_axis, r)
            tube(
                name + " sleeve",
                boot,
                sleeve_radii,
                ("Sleeve", (0.78, 0.40, 0.10, 1)),
            )
            anchor = obj(name + " fixed anchor")
            anchor.location = installation["anchors_mm"][axis][k]
            anchor.empty_display_type = "SPHERE"
            anchor.empty_display_size = 10
    if profile == "rack-f":
        from rack_frame import members
        for part in members(installation["anchors_mm"]):
            vertices, faces = part.mesh()
            data = bpy.data.meshes.new(part.label)
            data.from_pydata(vertices, [], faces)
            data.update()
            item = obj("Frame " + part.label, data=data)
            item["section"] = "Swivel envelope" if part.axis is None else "Rectangular steel tube"
    if loaded_dock:
        registration = json.loads((OUT / "calibration.json").read_text())
        frame = np.eye(4)
        frame[:3,:3] = registration["reference_orientation"]
        frame[:3,3] = registration["reference_center_mm"]
        marker = obj("Registered loaded sensor", matrix=frame)
        marker["units"] = "mm in bench frame"
        s["joint_serials"] = [j.serial for j in layout.joint_inertias]
    if transferred_dock:
        registration = json.loads((OUT / "registration.json").read_text())
        datum = obj("Original bench origin")
        datum.location = -np.asarray(registration["rack_translation_world_mm"])
        datum["units"] = "mm in translated rack coordinates"
        frame = np.eye(4)
        frame[:3, :3] = registration["loaded_sensor_orientation"]
        frame[:3, 3] = registration["loaded_sensor_rack_mm"]
        obj("Loaded sensor at fixed microscope", matrix=frame)
        s["joint_serials"] = [j.serial for j in layout.joint_inertias]
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(FILE), compress=True)


def verify():
    s = bpy.data.scenes[LABEL]
    bpy.context.window.scene = s
    bpy.context.view_layer.update()
    assert (
        s["assembly"] == layout.identity
        and abs(s.unit_settings.scale_length - 0.001) < 1e-8
    )
    end = layout.frames(pose["joints_deg"])[1]
    flange = s.objects[LABEL + " flange"]
    np.testing.assert_allclose(np.array(flange.matrix_world),end,atol=.001,rtol=0)
    sensor_offset = (0,0,layout.head["sensor_z_mm"])
    sensor = np.array(flange.matrix_world @ Vector(sensor_offset))
    np.testing.assert_allclose(sensor,end[:3,3]+end[:3,:3] @ sensor_offset,atol=.001,rtol=0)
    error = 0.0
    sleeve_error = 0.0
    for axis in range(6):
        entry = s.objects[f"J{axis + 1} stator support"]
        for j, (label, x) in enumerate((("motor", -20), ("feedback", 20))):
            name = f"J{axis + 1}-{label}"
            ref = np.array(pose["spans"][name])
            points = np.array(
                [
                    p.co[:3]
                    for p in s.objects[name + " extension"].data.splines[0].points
                ]
            )
            error = max(error, float(np.linalg.norm(points - ref, axis=1).max()))
            assert (
                np.linalg.norm(
                    points[0] - np.array(entry.matrix_world @ Vector((x, 224, 48)))
                )
                < 0.001
            )
            assert (
                np.linalg.norm(points[-1] - s.objects[name + " fixed anchor"].location)
                < 0.001
            )
            exit_axis = np.array(entry.matrix_world.to_3x3() @ Vector((0, 1, 0)))
            expected, radii = sleeve_curve(
                name, ref, exit_axis, 6 if label == "motor" else 5
            )
            poly = s.objects[name + " sleeve"].data.splines[0].points
            coords = np.array([p.co[:3] for p in poly])
            assert len(coords) == len(expected)
            sleeve_error = max(
                sleeve_error,
                float(np.linalg.norm(coords - expected, axis=1).max()),
                float(np.max(abs(np.array([p.radius for p in poly]) - radii))),
            )
    fixed_parts = 0
    if profile == "rack-f":
        from rack_frame import members
        for part in members(installation["anchors_mm"]):
            import bmesh
            member = s.objects["Frame " + part.label]
            bm = bmesh.new()
            bm.from_mesh(member.data)
            size = np.subtract(part.high,part.low)
            volume = np.prod(size)
            if part.axis is not None:
                inner = size.copy()
                for d in range(3):
                    if d != part.axis:
                        inner[d] -= 2*part.wall
                volume -= np.prod(inner)
            assert np.isclose(bm.calc_volume(signed=True),volume,atol=0.01,rtol=1e-5), part.label
            bm.free()
            box = np.array(member.bound_box)
            np.testing.assert_allclose(box.min(axis=0),part.low,atol=0.001,rtol=0)
            np.testing.assert_allclose(box.max(axis=0),part.high,atol=0.001,rtol=0)
            fixed_parts += 1
    assert sleeve_error < 0.001
    assert error < 0.001
    if loaded_dock:
        registration = json.loads((OUT / "calibration.json").read_text())
        marker = np.array(s.objects["Registered loaded sensor"].matrix_world)
        np.testing.assert_allclose(marker[:3,3],registration["reference_center_mm"],atol=.0001,rtol=0)
        np.testing.assert_allclose(marker[:3,:3],registration["reference_orientation"],atol=1e-6,rtol=0)
        assert list(s["joint_serials"]) == [j.serial for j in layout.joint_inertias]
    transfer_readback = {}
    if transferred_dock:
        registration = json.loads((OUT / "registration.json").read_text())
        assert registration["assembly"] == layout.identity
        assert list(s["joint_serials"]) == [j.serial for j in layout.joint_inertias]
        datum = np.array(s.objects["Original bench origin"].matrix_world)[:3, 3]
        marker = np.array(s.objects["Loaded sensor at fixed microscope"].matrix_world)
        np.testing.assert_allclose(-datum, registration["rack_translation_world_mm"], atol=0.0001, rtol=0)
        np.testing.assert_allclose(marker[:3, :3], registration["loaded_sensor_orientation"], atol=1e-6, rtol=0)
        world = marker[:3, 3] - datum
        np.testing.assert_allclose(world, registration["world_target_mm"], atol=0.0001, rtol=0)
        transfer_readback = dict(loaded_sensor_world_mm=world.tolist(), rack_translation_world_mm=(-datum).tolist())
    (OUT / "blender-readback.json").write_text(
        json.dumps(
            dict(
                assembly=layout.identity,
                **transfer_readback,
                routed_cables=12,
                **({"stationary_frame_members": fixed_parts} if fixed_parts else {}),
                structural_primitives=len(layout.modules),
                working_sensor_mm=sensor.tolist(),
                stator_carriers=6,
                rigid_parts_per_carrier=len(carrier["routed_scene_solids"]),
                max_curve_error_mm=error,
                max_sleeve_error_mm=sleeve_error,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    verify() if "verify" in sys.argv else create()
