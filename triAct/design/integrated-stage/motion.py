"""Native, portable one-pitch index/return demonstrations of the actual two positive drives."""

from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils import Matrix
from mathutils.kdtree import KDTree

HERE = Path(__file__).resolve().parent
DESIGN = HERE.parent
sys.path.insert(0, str(DESIGN / "stage-drive"))
from layout import Drive, PITCH, profiles  # noqa: E402

sys.path.insert(0, str(DESIGN / "remote-linkage/beam"))
import pod_motion  # noqa: E402

FRAMES = (1500, 1532, 1564, 1596, 1628, 1660, 1692)
MOVES = {"AX03": (0, 1, 0, 0, 0, 0.5, 0), "AX04": (0, 0, 0, 1, 0, 0.5, 0)}
STATIONS = {"AX03": "Stage X", "AX04": "Stage Y"}


def linear(owner):
    action = owner.animation_data.action
    for curve in action.fcurves:
        for k in curve.keyframe_points:
            k.interpolation = "LINEAR"


def key_curve(owner, path, values, index=None):
    for frame, val in zip(FRAMES, values):
        if index is None:
            setattr(owner, path, float(val))
        else:
            getattr(owner, path)[index] = float(val)
        owner.keyframe_insert(
            data_path=path,
            frame=frame,
            **({"index": index} if index is not None else {}),
        )
    linear(owner)


def pivot(name, location, group):
    obj = bpy.data.objects.new("XY motion | " + name, None)
    obj.empty_display_type = "PLAIN_AXES"
    obj.empty_display_size = 1.5
    obj.location = location
    group.objects.link(obj)
    return obj


def attach(obj, parent):
    assert obj.parent is None, obj.name
    obj.parent = parent
    obj.matrix_parent_inverse = Matrix.Translation(-parent.location)


def belt_keys(obj, g, values):
    # The tessellated STEP has material points on the two actual contours at
    # both side faces. Preserve its mesh indices, neutral positions and cap triangulation.
    outer, inner, *_ = profiles(g)
    initial = np.vstack((g.world(outer), g.world(inner)))
    tree = KDTree(len(initial))
    for i, pt in enumerate(initial):
        tree.insert((pt[0], pt[1], 0), i)
    tree.balance()
    obj.shape_key_add(name="Released neutral STEP", from_mix=False)
    shapes = obj.data.shape_keys
    shapes.use_relative = False
    neutral = np.array([v.co[:] for v in obj.data.vertices], dtype=float)
    map_indices = np.array([tree.find((v[0], v[1], 0))[1] for v in neutral])
    assert set(map_indices) == set(range(len(initial)))
    assert (
        np.max(np.linalg.norm(neutral[:, :2] - initial[map_indices], axis=1)) < 0.00002
    )
    s = np.linspace(0, g.L, len(outer), endpoint=False)
    spacing = 32
    for i in range(1, spacing + 1):
        phase = PITCH * i / spacing
        # Move the smooth *material* points as well as the inner teeth: this
        # retains the order and angular correspondence of the manufactured end faces.
        _, inner, *_ = profiles(g, phase)
        along = np.vstack((g.world(g.sample(s + phase, g.back)), g.world(inner)))
        pts = neutral.copy()
        pts[:, :2] += along[map_indices] - initial[map_indices]
        key = obj.shape_key_add(name=f"Pitch {i:02d} of {spacing}", from_mix=False)
        key.interpolation = "KEY_LINEAR"
        key.data.foreach_set("co", pts.astype(np.float32).ravel())
    shapes.key_blocks[0].interpolation = "KEY_LINEAR"
    last = shapes.key_blocks[-1].frame
    assert last > 0
    key_curve(shapes, "eval_time", np.array(values) * last)


def install(scene, group):
    group.name = "Stage drive first article"
    for ax, st in STATIONS.items():
        g = Drive(ax)
        values = MOVES[ax]
        angle = g.side * np.array(values) * PITCH / g.r
        knob = pivot(ax + " factory knob", (g.o[0], g.o[1], g.z), group)
        remote = pivot(ax + " remote pulley", (g.d[0], g.d[1], g.z), group)
        idler = pivot(ax + " backside roller", (g.idler[0], g.idler[1], g.z), group)
        for o in list(group.objects):
            role = o.get("motion_group")
            part = o.get("stage_part", "")
            if not part.startswith(ax + " "):
                continue
            if role == "belt":
                belt_keys(o, g, values)
            elif role == "knob":
                attach(o, knob)
            elif role == "remote" or (
                role == "bearing" and "spindle bearing" in part and "inner race" in part
            ):
                attach(o, remote)
            elif part.endswith("626-2Z shielded outer race"):
                attach(o, idler)
        factory = (
            "Coaxial stage control.001" if ax == "AX03" else "Coaxial stage control"
        )
        attach(bpy.data.objects[factory], knob)
        key_curve(knob, "rotation_euler", angle, 2)
        key_curve(remote, "rotation_euler", angle, 2)
        key_curve(idler, "rotation_euler", -g.side * np.array(values) * PITCH / g.ri, 2)
        pod_motion.install(st)
        # A pod's local +Z faces world -Z. Place the motor's pivot at its
        # true centre before animating the opposite pinion-to-spindle ratio.
        root = bpy.data.objects[st]
        out = bpy.data.objects[pod_motion.label(st, "output carrier")]
        motor = bpy.data.objects[pod_motion.label(st, "motor carrier")]
        motor_pivot = pivot(ax + " motor axis", (-15.5, 0, 0), root.instance_collection)
        attach(motor, motor_pivot)
        key_curve(out, "rotation_euler", -angle, 2)
        key_curve(motor_pivot, "rotation_euler", angle * 45 / 17, 2)
    scene.frame_end = max(scene.frame_end, FRAMES[-1])
    for frame, n in zip(
        FRAMES,
        (
            "Stage drive neutral",
            "X +1 tooth",
            "X return",
            "Y +1 tooth",
            "Y return",
            "Both +½ tooth",
            "Both return",
        ),
    ):
        scene.timeline_markers.new(n, frame=frame)
    scene["Stage drive animation units"] = (
        "Belt pitch, 2.5 mm. Frame 1500–1692; measured specimen travel per revolution pending."
    )
