"""Compare installed tool inertia with the reference across the archived motion and stop traces."""

from hashlib import sha256
import json
import numpy as np
import mujoco
from joint_mount_chd_roboflex_loads import CatalogMount, model_for, envelope
from joint_mount_chd_cable_spans import CLAMP
from joint_mount_chd_pickup_mount import PickupMount, PROPERTIES, properties
from joint_mount_chd_cabinet_park_loads import endpoint_load


def run():
    folder = CLAMP / "bench-motion"
    path = folder / "traces.npz"
    with np.load(path) as trace:
        q, v, a = [trace[k] for k in ("q", "v", "a")]
    rows = json.loads((folder / "records.json").read_bytes())["segments"]
    modes = np.full(len(q), -1)
    labels = sorted({s["mode"] for s in rows})
    for r in rows:
        rowslice = slice(r["offset"], r["offset"] + r["samples"])
        assert np.all(modes[rowslice] == -1)
        modes[rowslice] = labels.index(r["mode"])
    assert modes.min() >= 0
    poses, inverse = np.unique(q, axis=0, return_inverse=True)
    result = dict(
        states=len(q),
        unique_poses=len(poses),
        trace_sha256=sha256(path.read_bytes()).hexdigest(),
    )
    for tag, cls in (("reference", CatalogMount), ("installed", PickupMount)):
        m = model_for(cls)
        data = mujoco.MjData(m)
        body = m.body("flange")
        if tag == "installed":
            props = properties()
            assert np.isclose(body.mass[0], props["mass_kg"])
            np.testing.assert_allclose(
                body.ipos, np.array(props["center_mm"]) * 0.001, atol=1e-12
            )
            R = np.zeros(9)
            mujoco.mju_quat2Mat(R, body.iquat)
            R = R.reshape(3, 3)
            np.testing.assert_allclose(
                R @ np.diag(body.inertia) @ R.T, props["inertia_kgm2"], atol=1e-9
            )
        static = envelope(m, poses)[inverse]
        index, axis = np.unravel_index(static.argmax(), static.shape)
        witness = endpoint_load(m, data, np.rad2deg(q[index]).tolist())
        np.testing.assert_allclose(
            witness["max_over_10n_force_nm"], static[index], atol=1e-7
        )
        dyn = np.empty_like(q)
        tcp = m.site("tcp").id
        for i in range(len(q)):
            data.qpos[:] = q[i]
            data.qvel[:] = v[i]
            data.qacc[:] = a[i]
            mujoco.mj_inverse(m, data)
            if data.ncon:
                raise ValueError("unexpected external contact in inverse dynamics")
            axis_world = data.site_xmat[tcp].reshape(3, 3)[:, 2]
            distances = data.site_xpos[tcp] + np.array([[0.025], [0.050]]) * axis_world
            lever = np.linalg.norm(
                np.cross(data.xaxis, distances[:, None] - data.xanchor), axis=2
            ).max(axis=0)
            dyn[i] = np.abs(data.qfrc_inverse) + 10 * lever
        modes_report = {}
        for n, mode in enumerate(labels):
            chosen = np.flatnonzero(modes == n)
            local, axis = np.unravel_index(dyn[chosen].argmax(), (len(chosen), 4))
            modes_report[mode] = dict(
                ticks=len(chosen),
                bound_nm=dyn[chosen].max(0).tolist(),
                limiting_tick=int(chosen[local]),
                axis=int(axis) + 1,
            )
        result[tag] = dict(
            flange_mass_kg=float(body.mass[0]),
            flange_center_m=body.ipos.tolist(),
            static_per_axis_nm=static.max(0).tolist(),
            static_margin_to_14_nm=float(14 - static.max()),
            dynamic_by_mode=modes_report,
        )
    (PROPERTIES.parent / "pickup-loads.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )


if __name__ == "__main__":
    run()
