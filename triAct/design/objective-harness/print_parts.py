"""Export the revised hanger and one of five identical removable harness cushions in mm."""

from pathlib import Path
import struct
import sys
import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import layout  # noqa: E402 - local Blender script path

OUT = HERE / "print"
OUT.mkdir(exist_ok=True)


def stl(name, obj, transform):
    ob = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = ob.to_mesh()
    mesh.calc_loop_triangles()
    mm = np.asarray(ob.matrix_world)
    v = np.asarray([v.co[:] for v in mesh.vertices]) @ mm[:3, :3].T + mm[:3, 3]
    f = np.asarray([t.vertices[:] for t in mesh.loop_triangles], dtype=np.int32)
    v = transform(v)
    v -= np.r_[0.5 * (v.max(0)[:2] + v.min(0)[:2]), v.min(0)[2]]
    tri = v[f]
    dtype = np.dtype(
        [("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("unused", "<u2")]
    )
    out = np.zeros(len(f), dtype)
    out["vertices"] = tri
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    out["normal"] = n / np.maximum(np.linalg.norm(n, axis=1)[:, None], 1e-20)
    (OUT / name).write_bytes(b"\0" * 80 + struct.pack("<I", len(f)) + out.tobytes())
    ob.to_mesh_clear()


stl(
    "sensor-hanger-with-loom-rest.stl",
    bpy.data.objects["Readhead | four faceted fork seats"],
    layout.local,
)
stl(
    "soft-stack-rest-print-five.stl",
    bpy.data.objects["OR strain | J1 soft saddle"],
    lambda v: v,
)
