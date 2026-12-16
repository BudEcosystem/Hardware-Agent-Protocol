"""Independent, editable center-out wipe and vertical coupling sequence on the service rig."""

import bpy
import math


def rig(scene, collection):
    def root(name, parent=None):
        ob = bpy.data.objects.new("Service motion | " + name, None)
        collection.objects.link(ob)
        ob.parent = parent
        ob.empty_display_size = 2.0
        return ob

    X = root("select and scan")
    Z = root("force-limited approach", X)
    tools = {name: root(name + " insertion", Z) for name in ("oil", "glass", "lens")}
    stage = root("registered stage Z")
    for q in list(collection.objects):
        g = q.get("service_group")
        if g == "selector":
            q.parent = X
        elif g == "bank":
            q.parent = Z
        elif g in tools:
            q.parent = tools[g]
    for q in list(bpy.data.collections["Installed system"].all_objects):
        if not q.parent and q.get("wet_stage_member"):
            q.parent = stage
    axes = [X, Z, stage, *tools.values()]
    frame = 1

    def step(delay, marker=None, *, x=None, z=None, height=None, tool=None, y=None):
        nonlocal frame
        frame += delay
        if x is not None:
            X.location.x = x
        if z is not None:
            Z.location.z = z
        if height is not None:
            stage.location.z = height
        if tool:
            tools[tool].location.y = y
        for a in axes:
            a.keyframe_insert(data_path="location", frame=frame)
        if marker:
            scene.timeline_markers.new(marker, frame=frame)

    step(0, "Indexed oil objective · service height")
    stroke = 90.123
    step(20, "Oil nozzle enters", tool="oil", y=stroke)
    step(5, "Single measured drop", z=-0.6)
    step(4, z=0)
    step(20, "Droplet image", tool="oil", y=0)
    step(20, "Pupil and etched-glass acquisition", height=4.75)
    step(15, height=4.75)
    step(20, "Lower before any service", height=0)
    for name, center, condition, working, radius in (
        ("lens", -14, 15.5, 1.04, 1.6),
        ("glass", 14, -15.5, -2, 3.5),
    ):
        for kind in ("Blot", "Approved cleaner", "Dry"):
            if kind == "Approved cleaner":
                step(12, name + " fresh patch at cleaner dock", x=condition)
            step(14, kind + " " + name, x=center)
            step(18, tool=name, y=stroke)
            step(4, z=working)
            for i in range(1, 17):
                a = math.tau * i / 16
                rad = radius * i / 16
                step(1, x=center + rad * math.cos(a), tool=name, y=stroke + rad * math.sin(a))
            step(3, z=0)
            step(4, x=center, tool=name, y=stroke)
            step(18, tool=name, y=0)
        step(4, name + " residual-film inspection")
    step(14, "Both faces dry · indexed handoff", x=0)
    for a in axes:
        for curve in a.animation_data.action.fcurves:
            for k in curve.keyframe_points:
                k.interpolation = "LINEAR"
    scene.frame_end = frame
    scene.frame_start = 1
    scene.frame_set(1)
