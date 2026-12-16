"""Export the evaluated stage clip, three steel edges, and animated slide poses from Blender."""

import sys
import bpy
import numpy as np

NAMES = [
    "Glass slide",
    "Stage holder • sprung jaw",
    "Stage holder • finger spine",
    "Stage holder • transverse bar",
    "Stage holder • follower dogleg",
]

# The replacement scene also contains the one-piece cam. Export the follower
# independently so its seated contact can be tested on evaluated geometry.
if "SC1 | one-piece cam and spindle" in bpy.data.objects:
    NAMES.extend(("SC1 | one-piece cam and spindle", "Stage holder • cam contact shoe"))

scene = bpy.context.scene
scene.frame_set(1)
deps = bpy.context.evaluated_depsgraph_get()
arrays = {"names": np.array(NAMES)}
for i, name in enumerate(NAMES):
    obj = scene.objects[name].evaluated_get(deps)
    mesh = obj.to_mesh()
    mesh.calc_loop_triangles()
    arrays[f"vertices{i}"] = np.array([tuple(v.co) for v in mesh.vertices])
    arrays[f"triangles{i}"] = np.array([tuple(t.vertices) for t in mesh.loop_triangles])
    obj.to_mesh_clear()

poses = []
for frame in range(1, 313):
    scene.frame_set(frame)
    poses.append(
        [
            np.array(scene.objects[name].evaluated_get(deps).matrix_world)
            for name in NAMES
        ]
    )
arrays["poses"] = np.array(poses)
np.savez_compressed(sys.argv[sys.argv.index("--") + 1], **arrays)
