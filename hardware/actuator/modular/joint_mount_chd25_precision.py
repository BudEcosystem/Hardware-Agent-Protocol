"""Project six fitted adapters, catalog encoder granularity and joint stiffness to the tool."""

import json
from itertools import product
import numpy as np
import mujoco
from joint_mount_chd25_layout import OUT, Fitted25
from joint_mount_chd_arrangement_screen import sampled_pose
from joint_mount_chd_precision import matrix, project
from kit import EXITS, ROOT, transform
from twin import Twin, CLEARANCE_M

BEARING_Z = 84.6


def run(reclocked=False):
    folder = OUT / "reclocked" if reclocked else OUT
    layout = Fitted25.read(
        OUT / ("selected-clocks.json" if reclocked else "six-axis.json")
    )
    twin = Twin(layout)
    fittings = {k: matrix(OUT, k) for k in ("rotor-adapter", "stator-carrier")}
    elastic = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    from hashlib import sha256

    assert (
        sha256((ROOT / "generated/elbow.step").read_bytes()).hexdigest()
        == elastic["step_sha256"]["elbow"]
    )
    elbow = np.asarray(elastic["parts"]["elbow"][-1]["compliance"])
    signs = np.asarray(list(product((-1, 1), repeat=layout.axes)))
    rows = {}
    admitted = 0
    half = np.pi / 65536

    def record(label, value, q, **evidence):
        if label not in rows or rows[label]["mm"] < value:
            rows[label] = dict(mm=float(value), pose_deg=q.tolist(), **evidence)

    for q in sampled_pose(layout.axes):
        d = twin.state(q)
        if twin.clearance(d) < CLEARANCE_M:
            continue
        frames, flange = layout.frames(q)
        tip = flange[:3, 3] + flange[:3, :3] @ layout.work_point_mm
        np.testing.assert_allclose(twin.load_point(d) * 1000, tip, atol=1e-6)
        rigid = np.zeros((3, 3))
        gear = np.zeros_like(rigid)
        bear = np.zeros_like(rigid)
        js = iter(q)
        for (part, _), frame in zip(layout.modules, frames, strict=True):
            end = frame @ EXITS[part]
            if part == "elbow":
                rigid += project(end, tip, elbow)
                continue
            end = end @ transform(roll_z=next(js))
            rigid += project(end, tip, fittings["rotor-adapter"]) + project(
                frame @ transform(z=132), tip, fittings["stator-carrier"]
            )
            lever = tip - frame[:3, 3] - BEARING_Z * frame[:3, 2]
            j = np.cross(frame[:3, :3].T, lever)
            gear += np.outer(j[2], j[2]) / 1000
            bear += j[:2].T @ j[:2] / 1000
        jac = np.empty((3, twin.model.nv))
        mujoco.mj_jac(
            twin.model, d, jac, None, twin.load_point(d), twin.model.body("flange").id
        )
        gravity = np.abs(d.qfrc_bias) + 10 * np.linalg.norm(jac, axis=0)
        is_allowed = gravity.max() <= 63
        admitted += int(is_allowed)
        np.testing.assert_allclose(gear, 1000 * jac @ jac.T, atol=1e-6)
        for name, comp in (
            ("machined_bodies_only", rigid),
            ("bodies_and_bearings", rigid + bear / 125000),
            ("assembled", rigid + bear / 125000 + gear / 13000),
        ):
            ev, vec = np.linalg.eigh(comp)
            label = vec[:, -1]
            record(name, 10 * ev[-1], q, force_n=(10 * label).tolist())
            if is_allowed:
                record(
                    name + "_within_holding_reserve",
                    10 * ev[-1],
                    q,
                    force_n=(10 * label).tolist(),
                )
        # Differential encoder result with independent half-count errors on six axes.
        disp = 1000 * half * signs @ jac.T
        idx = int(np.argmax(np.linalg.norm(disp, axis=1)))
        record(
            "encoder_half_count",
            np.linalg.norm(disp[idx]),
            q,
            signs=signs[idx].tolist(),
        )
    w = rows["encoder_half_count"]
    actual = np.radians(w["pose_deg"]) + half * np.asarray(w["signs"])
    data = mujoco.MjData(twin.model)
    data.qpos[:] = actual
    mujoco.mj_forward(twin.model, data)
    delta = 1000 * np.linalg.norm(
        twin.load_point(data) - twin.load_point(twin.state(w["pose_deg"]))
    )
    assert abs(delta - w["mm"]) < 1e-4
    w["forward_difference_mm"] = float(delta)
    assert (
        json.loads((folder / "loads.json").read_bytes())["assembly"] == layout.identity
    )
    (folder / "precision.json").write_text(
        json.dumps(
            dict(
                assembly=layout.identity,
                screened_upright_within_63_nm=admitted,
                force_n=10,
                gear_nm_rad=13000,
                bearing_nm_rad=125000,
                bearing_datum_mm=BEARING_Z,
                results=rows,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--reclocked", action="store_true")
    a = cli.parse_args()
    run(a.reclocked)
