"""Reopen the installed MJCF and compare the two observed closeout moves with the recovered model."""

import argparse
import json
from pathlib import Path

import mujoco
import numpy as np


def check(folder):
    model = mujoco.MjModel.from_xml_path(str(folder / "installed-workcell.xml"))
    state = mujoco.MjData(model)

    def torque(q):
        state.qpos[:] = q
        state.qvel[:] = 0
        mujoco.mj_forward(model, state)
        return (state.qfrc_bias - state.qfrc_spring).copy()

    rec = json.loads((folder / "park-loads.json").read_bytes())
    with np.load(folder / "park-trajectory.npz", allow_pickle=False) as path:
        dt = float(path["dt_s"])
        times = []
        totals = []
        for key, expected in zip(
            ("withdraw_rad", "park_rad"), rec["transitions"], strict=True
        ):
            poses = path[key]
            effort = np.array([torque(q) for q in poses])
            duration = (len(poses) - 1) * dt
            cost = dt * np.sum((effort[:-1] ** 2 + effort[1:] ** 2) / 2, axis=0)
            np.testing.assert_allclose(
                [duration], [expected["seconds"]], atol=1e-9, rtol=0
            )
            np.testing.assert_allclose(
                cost, expected["rest_torque_squared_integral_nm2_s"], atol=1e-6, rtol=0
            )
            times.append(duration)
            totals.append(cost)
        parked = rec["policies"]["withdraw and park"]
        q = parked["endpoint"]["joints_deg"]
        np.testing.assert_allclose(
            np.rad2deg(path["park_rad"][-1]), q, atol=0.02, rtol=0
        )
        result = (
            np.sum(totals, axis=0) + (600 - sum(times)) * torque(np.deg2rad(q)) ** 2
        )
        np.testing.assert_allclose(
            result, parked["squared_torque_nm2_s"]["600"], atol=1e-6, rtol=0
        )
        return dict(
            model_version=mujoco.__version__,
            dt_s=dt,
            operations=path["operation_ids"].tolist(),
            withdrawal_ticks=len(path["withdraw_rad"]) - 1,
            park_ticks=len(path["park_rad"]) - 1,
            movement_s=sum(times),
            combined_600s_nm2_s=float(result.sum()),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(check(parser.parse_args().folder), indent=2))
