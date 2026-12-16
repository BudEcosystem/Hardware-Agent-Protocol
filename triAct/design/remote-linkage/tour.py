"""Bake native motor stops and the connecting shaft poses into Blender's ordinary timeline."""

import bpy
import numpy as np
from mathutils import Euler

from triAct.design import beam_geometry as beam

BASE_FRAME = 350
HOLD = 8


def plan(evidence):
    axes = {"AX07": "iris_pct", "AX08": "beam_path"}
    at = evidence["calibration"]["crank_zero_degrees"].copy()
    rows = [{"frame": BASE_FRAME, "angles": at.copy(), "exposure": "ocular_initial"}]
    exposures = ["camera_narrow", "camera_open", "ocular_return", "camera_return"]
    for index, op in enumerate(evidence["moves"]):
        axis = axes[op["pod_axis"]]
        effect = next(
            e["detail"] for e in evidence["physical_effects"] if e["cause"] == op["id"]
        )
        initial = at[axis]
        goal = effect["crank_deg"]
        pulse_count = abs(op["arguments"]["pulses"])
        assert (
            abs(
                abs(goal - initial)
                - pulse_count * evidence["calibration"]["step_degrees"]
            )
            < 1e-7
        )
        # Each moving frame represents one native motor step. Extra holds
        # allow inspection of the optically evidenced scene at the published stops.
        rows.append({"frame": rows[-1]["frame"] + HOLD, "angles": at.copy()})
        start = rows[-1]["frame"]
        for step in range(1, pulse_count + 1):
            at[axis] = initial + (goal - initial) * step / pulse_count
            rows.append({"frame": start + step, "angles": at.copy()})
        end = rows[-1]
        end.update(
            axis=op["pod_axis"],
            operation_id=op["id"],
            destination=op["linkage_setting"]["observed"],
        )
        if index:
            end["exposure"] = exposures[index - 1]
    return rows


def rotation_channel(obj):
    return {
        "QUATERNION": "rotation_quaternion",
        "AXIS_ANGLE": "rotation_axis_angle",
    }.get(obj.rotation_mode, "rotation_euler")


def channels(obj):
    return {
        attr: tuple(getattr(obj, attr))
        for attr in ("location", rotation_channel(obj), "scale")
    }


def key_rigid(moving, frames, samples):
    for name, attrs in moving.items():
        obj = bpy.data.objects[name]
        for attr in attrs:
            previous = None
            for frame, rigid in zip(frames, samples):
                v = rigid[name][attr]
                if attr == "rotation_euler":
                    v = Euler(v, obj.rotation_mode)
                    if previous is not None:
                        v.make_compatible(previous)
                elif (
                    attr == "rotation_quaternion"
                    and previous is not None
                    and np.dot(previous, v) < 0
                ):
                    v = tuple(-x for x in v)
                setattr(obj, attr, v)
                obj.keyframe_insert(
                    data_path=attr,
                    frame=frame,
                    group="Registered control motion",
                )
                previous = v


def linear(datablocks):
    for datablock in datablocks:
        for fc in datablock.animation_data.action.fcurves:
            for key in fc.keyframe_points:
                key.interpolation = "LINEAR"


def bake(iris, selector, evidence, scene):
    rows = plan(evidence)

    def pose(row, previous=None):
        a = row["angles"]
        if previous is None or previous["angles"]["iris_pct"] != a["iris_pct"]:
            iris.pose(a["iris_pct"])
        if previous is None or previous["angles"]["beam_path"] != a["beam_path"]:
            # Inverse of the artwork's normalized parameter.
            selector.pose(
                2
                * (a["beam_path"] - beam.MIN_ANGLE_DEG)
                / (beam.MAX_ANGLE_DEG - beam.MIN_ANGLE_DEG)
                - 1
            )

    pose(rows[0])
    objects = list(bpy.data.objects)
    initial = {o.name: channels(o) for o in objects}
    moving = {}
    for row in [r for r in rows if "operation_id" in r]:
        pose(row)
        for o in objects:
            for attr, values in channels(o).items():
                if not np.allclose(
                    initial[o.name][attr], values, rtol=0, atol=0.000002
                ):
                    moving.setdefault(o.name, set()).add(attr)
    assert 15 < len(moving) < 200, len(moving)
    for name in moving:
        assert not bpy.data.objects[name].animation_data, ("Existing animation:", name)
    wire = next(
        o
        for o in bpy.data.objects
        if o.name.endswith("Continuous NiTi core") and "lower_ring_base" in o
    )
    n = wire["end_ring_vertices"]
    end_indices = [
        *range(n),
        *range(len(wire.data.vertices) - n, len(wire.data.vertices)),
    ]
    # Sample all computed poses before creating actions; animation evaluation
    # must never feed a previously interpolated pose back into the CAD solver.
    samples = []
    previous = None
    for row in rows:
        pose(row, previous)
        samples.append(
            (
                {name: channels(bpy.data.objects[name]) for name in moving},
                [wire.data.vertices[i].co.copy() for i in end_indices],
            )
        )
        previous = row
    key_rigid(moving, [row["frame"] for row in rows], [rigid for rigid, _ in samples])
    for row, (_, coords) in zip(rows, samples):
        for i, co in zip(end_indices, coords):
            vert = wire.data.vertices[i]
            vert.co = co
            vert.keyframe_insert(data_path="co", frame=row["frame"])
    linear([bpy.data.objects[name] for name in moving] + [wire.data])
    scene.frame_end = max(scene.frame_end, rows[-1]["frame"] + HOLD)
    for row in rows:
        if "exposure" in row or "operation_id" in row:
            label = row.get("exposure", "Camera port selected").replace("_", " ")
            scene.timeline_markers.new(label.capitalize(), frame=row["frame"])
    scene.frame_set(BASE_FRAME)
    return {
        "keyed_object_count": len(moving),
        "wire_vertices_keyed": len(end_indices),
        "animation_start": BASE_FRAME,
        "animation_end": scene.frame_end,
        "motor_step_frames": sum(
            abs(o["arguments"]["pulses"]) for o in evidence["moves"]
        ),
        "stops": [r for r in rows if "operation_id" in r or "exposure" in r],
    }


def bake_height(iris, condenser, evidence, scene):
    """Continue the same camera sequence with the commissioned condenser-height moves."""
    program = evidence["condenser_tour"]
    scale = program["mm_per_pulse"]
    step_deg = program["shaft_degrees_per_pulse"]
    pos = 0
    frame = scene.frame_end
    rows = [(frame, pos)]
    stops = []
    for move in program["moves"]:
        assert abs(move["starting_height_mm"] - pos * scale) < 1e-7
        count = move["operation"]["arguments"]["pulses"]
        direction = 1 if count > 0 else -1
        for i in range(abs(count)):
            pos += direction
            frame += 1
            rows.append((frame, pos))
        label = move["frame_label"]
        assert (
            abs(evidence["frames"][label]["settings"]["condenser_mm"] - pos * scale)
            < 1e-7
        )
        stops.append(
            dict(
                frame=frame,
                exposure=label,
                height_mm=pos * scale,
                shaft_degrees=pos * step_deg,
                operation_id=move["operation"]["id"],
                axis="AX09",
            )
        )
        scene.timeline_markers.new(label.replace("_", " ").capitalize(), frame=frame)
        frame += HOLD
        rows.append((frame, pos))

    def apply(pulses):
        iris.height(pulses * scale)
        condenser.pose(pulses * step_deg)

    scene.frame_set(rows[0][0])
    apply(0)
    initial = {o.name: channels(o) for o in bpy.data.objects}
    apply(35)
    moving = {}
    for o in bpy.data.objects:
        attrs = [
            attr
            for attr, v in channels(o).items()
            if not np.allclose(initial[o.name][attr], v, atol=2e-6, rtol=0)
        ]
        if attrs:
            assert not o.animation_data, (o.name, attrs)
            moving[o.name] = attrs
    assert len(moving) >= 4, moving
    shapes = [
        o.data.shape_keys
        for o in bpy.data.objects
        if o.type == "MESH"
        and o.data.shape_keys
        and "Condenser -2.0 mm" in o.data.shape_keys.key_blocks
    ]
    assert len(shapes) == 2
    assert all(not k.animation_data for k in shapes)
    shape_channels = [
        key for keys in shapes for key in keys.key_blocks if key != keys.reference_key
    ]
    rigid, shape_values = [], []
    for i, p in rows:
        apply(p)
        rigid.append({name: channels(bpy.data.objects[name]) for name in moving})
        shape_values.append([key.value for key in shape_channels])
    key_rigid(moving, [i for i, _ in rows], rigid)
    for (i, _), values in zip(rows, shape_values):
        for key, v in zip(shape_channels, values):
            key.value = v
            key.keyframe_insert(
                data_path="value", frame=i, group="Condenser cable deformation"
            )
    linear([bpy.data.objects[n] for n in moving] + shapes)
    scene.frame_end = frame
    scene.frame_set(BASE_FRAME)
    return dict(
        animation_start=rows[0][0],
        animation_end=frame,
        rotary_step_frames=sum(
            abs(m["operation"]["arguments"]["pulses"]) for m in program["moves"]
        ),
        keyed_rigid_members=list(moving),
        morph_channels=len(shape_channels),
        stops=stops,
    )
