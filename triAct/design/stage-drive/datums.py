"""Independently measure the frozen donor's actual two centres, face openings and host envelopes."""

from pathlib import Path
import sys
import json
import numpy as np
import bpy

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import fit  # noqa: E402
from layout import AXES, Drive  # noqa: E402

assert Path(bpy.data.filepath).resolve() == fit.SOURCE.resolve()
assert fit.sha(fit.SOURCE) == fit.SOURCE_SHA
parts, _ = fit.native.gather()
by = {p.name: p for p in parts}
rows = {}
for axis in AXES:
    g = Drive(axis)
    label = "Stage X" if axis == "AX03" else "Stage Y"
    knob = "Coaxial stage control.001" if axis == "AX03" else "Coaxial stage control"
    p = by[knob]
    centres = []
    for sub in ("split collar", "remote pulley"):
        q = by[f"{label} • {sub} • toothed land"]
        centres.append((q.low + q.high) / 2)
        assert abs(q.high[2] - q.low[2] - 4.8) < 0.001
    c, r = centres
    assert (
        np.max(np.abs(c - [*g.o, g.z])) < 0.001
        and np.max(np.abs(r - [*g.d, g.z])) < 0.001
    )
    flange = label + " • split collar • guide flange"
    facing = by[flange + ".001"].low[2] - by[flange].high[2]
    radius = np.linalg.norm(p.xyz[:, :2] - c[:2], axis=1).max()
    matrix = np.asarray(bpy.data.objects[label].matrix_world)
    assert abs(facing - 4.7) < 0.001 and abs(radius * 2 - g.knob_od) < 0.01
    rows[axis] = dict(
        original_knob_center_mm=c.tolist(),
        original_remote_center_mm=r.tolist(),
        centre_distance_mm=float(np.linalg.norm(c - r)),
        old_face_mm=float(q.high[2] - q.low[2]),
        actual_old_flange_opening_mm=float(facing),
        knob_mesh_maximum_diameter_mm=float(2 * radius),
        knob_native_z_mm=[float(p.low[2]), float(p.high[2])],
        original_pod_matrix=matrix.tolist(),
    )
result = dict(
    optical_workstation_sha256=fit.SOURCE_SHA,
    native_sha256=fit.sha(fit.F),
    axes=rows,
    scope="Measured native CAD coordinates only. The real Gemko XY knobs were not gauged in the supplied dossier.",
)
(P / "review/installed-datums.json").write_text(json.dumps(result, indent=2) + "\n")
