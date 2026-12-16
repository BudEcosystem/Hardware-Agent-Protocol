"""Form two existing electrical pigtails around the fine-focus manual clutch."""

from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from installed import _formed_cable

# Fitted plug and fan-in coordinates remain in the saved scene.
GUIDES = {
    "Focus • fine": [(109, 86, 140), (109, 102, 69), (98, 80, 42)],
    "Nosepiece index": [
        (106, -65, 231),
        (112, -49, 221),
        (103, 20, 202),
        (78, 80, 139),
        (88, 89, 60),
        (90, 91, 22),
    ],
}


def apply():
    for name, guides in GUIDES.items():
        obj = bpy.data.objects[name + " • loom branch"]
        points = obj.data.splines[0].bezier_points
        tip, end = points[0].co.copy(), points[-1].co.copy()
        tangent = (points[0].handle_right - tip).normalized()
        fan = (points[-1].handle_left - end).normalized()
        waypoints = [tip, tip + 16 * tangent, *guides, end + 8.8 * fan, end]

        class ExistingWire:
            line = None

            def wire(self, _, knots, radius, material):
                assert (
                    len(points) == len(knots)
                    and abs(obj.data.bevel_depth - radius) < 0.00001
                )
                for knot, co in zip(points, knots):
                    knot.co = co
                return obj

        _formed_cable(ExistingWire(), obj.name, waypoints, 1.55, 12.5)
        assert (tip - points[0].co).length < 1e-5 and (
            end - points[-1].co
        ).length < 1e-5
    bpy.context.view_layer.update()
