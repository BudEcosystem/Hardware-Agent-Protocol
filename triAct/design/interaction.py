"""Cutaway of the rotary pod, animated at 24 fps for a 120-frame review.

The powered motor turns the idler, whose three face dogs engage a sliding
collar splined to the through-shaft. The user moves the selector axially then
turns the wheel by one dog pitch. The idler stays at rest during the manual
turn. Returning to this aligned phase allows the selector to reengage.

This geometric motion study assumes aligned dogs and rigid, non-slipping
parts. Torque, control interlocks, elastic loads and human forces are outside
its scope.

Verify the saved animation with Blender 4.5 LTS:
    blender -b review/TriAct.blend --python-exit-code 1 -P interaction.py
"""

from math import cos, pi, radians, sin
import re
import json
from pathlib import Path
import sys

import bpy
from mathutils.bvhtree import BVHTree

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import pod


# (frame, motor angle, independent handwheel angle, selector lift)
KEYS = (
    (1, 0, 0, 0),
    (25, 90, 0, 0),
    (31, 90, 0, 0),
    (44, 90, 0, 2.35),
    (50, 90, 0, 2.35),
    (88, 90, 120, 2.35),
    (94, 90, 120, 2.35),
    (105, 90, 120, 0),
    (110, 90, 120, 0),
    (120, 130, 120, 0),
)
RATIO = 17 / 45
PINION_X = -15.5


def parent_to(obj, parent):
    """Reparent source objects without moving their geometry in pod space."""
    obj.parent = parent
    obj.matrix_parent_inverse = parent.matrix_world.inverted()


def make_rig(col, name, pos=(0, 0, 0)):
    obj = bpy.data.objects.new("Study rig | " + name, None)
    col.objects.link(obj)
    obj.empty_display_type = "PLAIN_AXES"
    obj.empty_display_size = 1.2
    obj.location = pos
    return obj


def section(g, obj, material):
    # The removed sector is confined to the stationary enclosure. The release
    # track remains visible at +X, together with the actual retaining wall.
    points = [(0, 0)]
    for i in range(33):
        angle = radians(-169 + i * 161 / 32)
        points.append((32 * cos(angle), 32 * sin(angle)))
    cutter = pod.prism(g, "temporary / section tool", points, -1, 55, material)
    pod.subtract(obj, cutter, "Close inspection cutaway")


def build_interaction(pod_collection):
    col = bpy.data.collections.new("Pod.Interaction")
    bpy.context.scene.collection.children.link(col)
    core = pod.Group(col, "Cutaway")
    rigs = bpy.data.collections.new("Cutaway | Motion")
    col.children.link(rigs)
    motor = make_rig(rigs, "Motor spindle", (PINION_X, 0, 0))
    idler = make_rig(rigs, "Driven gear")
    output = make_rig(rigs, "Output spindle")
    slider = make_rig(rigs, "Stationary selector")
    collar = make_rig(rigs, "Sliding output collar")
    parent_to(collar, output)
    bpy.context.view_layer.update()
    mat = pod.finishes()["dark"]

    for src in list(pod_collection.all_objects):
        name = re.sub(r"\.\d{3}$", "", src.name)
        obj = src.copy()
        core.collection.objects.link(obj)
        obj.name = "Cutaway | " + src.name
        obj["source_part"] = name
        group = src["assembly_group"]
        if name.startswith(
            (
                "Housing • warm pearl",
                "Housing • undercut",
                "Housing • rear parting",
                "Housing • dial reveal",
                "Cradle • front register",
            )
        ):
            section(core, obj, mat)
        if name.startswith(("Housing • light pipe", "Housing • rear service screw")):
            # Suppress small features supported only by the removed wall.
            if name.startswith("Housing • light pipe") or obj.location.y < 0:
                bpy.data.objects.remove(obj, do_unlink=True)
                continue
        if group in ("Manual", "Cup") or name.startswith(
            (
                "Output •",
                "Output bearing • inner race",
                "Sensor • encoder wheel",
                "Sensor • code strip",
            )
        ):
            parent_to(obj, output)
        elif name.startswith(("Gear • 17T", "Motor • pinion shaft")):
            parent_to(obj, motor)
        elif name.startswith(
            (
                "Gear • 45T",
                "Clutch • fixed drive dog",
                "Clutch • free-running gear sleeve",
            )
        ):
            parent_to(obj, idler)
        elif name.startswith(
            ("Clutch • sliding", "Clutch • lifting", "Clutch • selector groove")
        ):
            parent_to(obj, collar)
        elif name.startswith(
            (
                "Release • shifter",
                "Release • fork stem",
                "Release • clutch selector",
                "Release • tactile ridge",
            )
        ):
            parent_to(obj, slider)

    for frame, motor_deg, hand_deg, lift in KEYS:
        for pivot, angle in [
            (motor, motor_deg),
            (idler, -motor_deg * RATIO),
            (output, -motor_deg * RATIO + hand_deg),
        ]:
            pivot.rotation_euler.z = radians(angle)
            pivot.keyframe_insert(data_path="rotation_euler", index=2, frame=frame)
        for guide in (collar, slider):
            guide.location.z = lift
            guide.keyframe_insert(data_path="location", index=2, frame=frame)
    for moving_part in (motor, idler, output, collar, slider):
        for curve in moving_part.animation_data.action.fcurves:
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
    bpy.context.scene.frame_set(1)
    col["frame_range"] = (
        "1–25 powered rotation; 31–44 release; 50–88 manual rotation; 94–105 re-engage; 110–120 powered rotation"
    )
    col["positive_closure_condition"] = (
        "Handwheel finishes one 120 degree dog pitch from the released orientation."
    )
    col["clutch_lift_mm"] = 2.35
    col["scope"] = (
        "Nominal geometric motion of rigid parts; contact torque, actuator capacity and physical fit require test."
    )
    return col


def _tree(obj):
    obj = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = obj.to_mesh()
    transform = obj.matrix_world
    tree = BVHTree.FromPolygons(
        [transform @ v.co for v in mesh.vertices],
        [p.vertices[:] for p in mesh.polygons],
        epsilon=1e-6,
    )
    obj.to_mesh_clear()
    return tree


def check_motion(collection):
    """Run in a scene with the interaction collection linked and evaluated."""
    scene = bpy.context.scene
    original_frame = scene.frame_current
    objects = list(collection.all_objects)
    fixed = [o for o in objects if o.get("source_part") == "Clutch • fixed drive dog"]
    moving = [o for o in objects if o.get("source_part") == "Clutch • sliding dog"]
    assert len(fixed) == len(moving) == 3

    def rig(suffix):
        return next(o for o in objects if o.name.startswith("Study rig | " + suffix))

    def part(prefix):
        return next(o for o in objects if o.get("source_part", "").startswith(prefix))

    motor, idler, output, slider = (
        rig(s)
        for s in (
            "Motor spindle",
            "Driven gear",
            "Output spindle",
            "Stationary selector",
        )
    )
    pinion = part("Gear • 17T")
    driven = part("Gear • 45T")
    frames_checked = 0
    try:
        for f in range(1, 121):
            scene.frame_set(f)
            static_trees = [_tree(o) for o in fixed]
            sliding_trees = [_tree(o) for o in moving]
            assert not any(a.overlap(b) for a in static_trees for b in sliding_trees), (
                f"Dog collision at frame {f}"
            )
            assert not _tree(pinion).overlap(_tree(driven)), (
                f"Gear collision at frame {f}"
            )
            assert abs(idler.rotation_euler.z + RATIO * motor.rotation_euler.z) < 1e-5
            if 50 <= f <= 88:
                assert abs(motor.rotation_euler.z - pi / 2) < 1e-5
                assert abs(slider.location.z - 2.35) < 1e-5
                hand = radians(120 * (f - 50) / (88 - 50))
                assert (
                    abs(output.rotation_euler.z - idler.rotation_euler.z - hand) < 1e-5
                )
            else:
                # Locked-drive segments share instantaneous angular velocity.
                if f <= 31 or f >= 105:
                    pitch = 0 if f <= 31 else 2 * pi / 3
                    assert (
                        abs(output.rotation_euler.z - idler.rotation_euler.z - pitch)
                        < 1e-5
                    )
            frames_checked += 1
        # An intentionally blocked, mis-phased gear pair must intersect.
        scene.frame_set(1)
        motor.rotation_euler.z = pi / 17
        bpy.context.view_layer.update()
        assert _tree(pinion).overlap(_tree(driven)), (
            "Gear collision checker failed its positive control"
        )
        # Similarly, forcing a half-pitch manual turn while still engaged must foul.
        scene.frame_set(1)
        output.rotation_euler.z = radians(60)
        bpy.context.view_layer.update()
        assert any(_tree(a).overlap(_tree(b)) for a in fixed for b in moving), (
            "Dog collision checker failed its positive control"
        )
    finally:
        scene.frame_set(original_frame)
    return {
        "checked_frames": frames_checked,
        "manual_rotation_deg": 120.0,
        "selector_lift_mm": 2.35,
        "gear_collision_frames": 0,
        "dog_collision_frames": 0,
        "collision_positive_controls": 2,
    }


if __name__ == "__main__":
    # Read the delivered animation without relying on which component view
    # layer was last active in the saved file.
    mechanism = bpy.data.collections.get("Pod.Interaction")
    if mechanism is None:
        raise RuntimeError("The opened .blend must contain Pod.Interaction.")
    original = bpy.context.window.scene
    audit = bpy.data.scenes.new("Temporary motion audit")
    audit.collection.children.link(mechanism)
    bpy.context.window.scene = audit
    try:
        print(json.dumps(check_motion(mechanism), indent=2))
    finally:
        bpy.context.window.scene = original
        bpy.data.scenes.remove(audit)
