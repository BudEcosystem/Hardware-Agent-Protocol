"""Report signed gaps to each active original reference and both compliant replacement jaws."""

import bpy
import hashlib, json
import numpy as np
from pathlib import Path

P = Path(__file__).resolve().parent


def run():
    s = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = s
    report = {}
    for fr in [
        1,
        27,
        130,
        134,
        138,
        164,
        188,
        196,
        223,
        282,
        291,
        292,
        295,
        298,
        312,
        350,
        1845,
        1860,
        1950,
    ]:
        s.frame_set(fr)
        g = bpy.context.evaluated_depsgraph_get()

        def ext(n):
            o = bpy.data.objects[n].evaluated_get(g)
            m = np.asarray(o.matrix_world)
            me = o.to_mesh()
            try:
                v = np.asarray([a.co[:] for a in me.vertices]) @ m[:3, :3].T + m[:3, 3]
            finally:
                o.to_mesh_clear()
            return v.min(0), v.max(0)

        a, b = ext("Glass slide")
        near = ext("Dock | near / FD21 silicone edge")[1]
        far = ext("Dock | far / FD21 silicone edge")[0]
        heel = ext("Dock | heel / FD22 urethane end pad")[1]
        short = ext("Slide register • short edge")[0]
        long = ext("Slide register • long edge")[0]
        row = dict(
            glass_center_mm=np.round((a + b) / 2, 5).tolist(),
            jaw_near_projected_y_gap_mm=float(a[1] - near[1]),
            jaw_far_projected_y_gap_mm=float(far[1] - b[1]),
            heel_projected_x_gap_mm=float(a[0] - heel[0]),
            host_short_projected_x_gap_mm=float(short[0] - b[0]),
            host_long_projected_y_gap_mm=float(long[1] - b[1]),
        )
        if fr in (1, 27, 130, 196, 223, 282, 291, 292, 295):
            assert all(
                abs(row[k]) < 0.003
                for k in (
                    "jaw_near_projected_y_gap_mm",
                    "jaw_far_projected_y_gap_mm",
                    "heel_projected_x_gap_mm",
                )
            ), (fr, row)
        if fr in (1, 295):
            assert (
                abs(row["host_short_projected_x_gap_mm"]) < 0.002
                and abs(row["host_long_projected_y_gap_mm"]) < 0.002
            ), row
        if fr == 292:
            assert abs(row["host_long_projected_y_gap_mm"] - 0.23) < 0.002, row
        if fr == 298:
            assert (
                min(row["jaw_near_projected_y_gap_mm"], row["jaw_far_projected_y_gap_mm"]) > 1.2
            ), row
        report[fr] = row
    (P / "review/contact.json").write_text(
        json.dumps(
            dict(
                native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
                poses=report,
                scope="Signed 1D projections. For glass-free retraction the faces can have overlapping projections on one dimension while separated on another; consult full mesh fit.",
            ),
            indent=2,
        )
        + "\n"
    )


run()
