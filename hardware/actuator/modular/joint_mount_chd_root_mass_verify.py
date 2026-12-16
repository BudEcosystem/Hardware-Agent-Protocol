"""Reconcile routed mass witnesses with CAD, and the original distribution with MuJoCo."""

import json
import numpy as np
import mujoco
from joint_mount_chd_root_mass import (
    DENSITY,
    FIELD,
    first_moment,
    MIDDLE,
    middle_geometry,
    SELECTED,
)
from joint_mount_chd_root_cable import BASE, CLAMP, DEST, LEADS, geometry
from joint_mount_chd_harness_loads import dressed_xml, spans
from joint_mount_chd_terminal_bus import routes
from joint_mount_chd_swept_cable import chain
from joint_mount_chd_root_clearance import downstream
from joint_mount_chd_middle_clearance import installed_bounds
from kit import Layout
from twin import build


def run():
    reference = json.loads((DEST / "mass-cad-witnesses.json").read_bytes())
    study = json.loads((DEST / "gravity-redistribution.json").read_bytes())
    trace = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    q = trace[[r["tick"] for r in reference]]
    layout = Layout.read(BASE / "layout.json")
    branches = routes(layout.to_spec())
    xml = dressed_xml(build(layout)[0], layout, branches, DENSITY, 0.055, False)
    model = mujoco.MjModel.from_xml_string(xml)
    state = mujoco.MjData(model)
    ids = [i for i in range(model.nbody) if model.body(i).name.startswith("dc-")]
    masses = model.body_mass[ids]
    f = chain(layout, q)
    approx = np.zeros((len(q), 3))
    for j, (leads, solve, clock, index) in enumerate(
        [
            (LEADS, geometry, 90, 0),
            (MIDDLE, middle_geometry, 270, 4),
            ([SELECTED], None, 0, 8),
        ]
    ):
        m, c = first_moment(j + 1, q[:, j], leads, solve, clock)
        h = f[f"{index}-fixed"]
        approx += (h[:, :3, :3] @ m[:, :, None])[:, :, 0] + h[:, :3, 3] * c["kg"] / 1000
    first = list(spans(layout, branches[0], 0.055))
    out = []
    for i, row in enumerate(reference):
        state.qpos[:] = q[i]
        mujoco.mj_forward(model, state)
        old = (state.xipos[ids] * masses[:, None]).sum(axis=0)
        prefix = sum(DENSITY * length * np.array(center) for _, length, center in first)
        native = np.array(row["routed_first_moment_kg_m"])
        center_error = float(np.linalg.norm(native - approx[i]) * 1000 / row["kg"])
        assert (
            abs(row["kg"] - study["relocated_mass_kg"]) < 1e-8 and center_error < 0.12
        )
        moment = np.cross(native - (old - 4 * prefix), FIELD)
        if row["tick"] == study["witness"]["tick"]:
            np.testing.assert_allclose(
                moment, study["witness"]["root_moment_change_Nm"], atol=0.0004
            )
        out.append(
            dict(
                tick=row["tick"],
                volume_vs_line_centroid_mm=center_error,
                native_moment_change_Nm=moment.tolist(),
            )
        )
    covers = downstream(trace, layout)
    # J1 and J2 have parallel Z axes. A quarter turn of the root clamp leaves its Z extrema invariant.
    clamp_high = max(
        hi[2]
        for name, lo, hi in installed_bounds()["0-fixed"]
        if name.startswith("clamp-0-")
    )
    j2 = f["4-fixed"][0]
    np.testing.assert_allclose(j2[:3, 2], [0, 0, 1], atol=1e-12)
    clamp_top = clamp_high - j2[2, 3]
    separated = {
        k: float(np.min(lo[:, 2] - r) - clamp_top) for k, (lo, hi, r) in covers.items()
    }
    assert min(separated.values()) > 0
    (DEST / "mass-and-clamp-check.json").write_text(
        json.dumps(
            dict(
                native_mass_checks=out,
                reclocked_J1_clamp_to_downstream_z_gap_mm=separated,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
