"""Screen withdrawn, zero-roll rest targets along the previously used azimuth corridor."""

import numpy as np
import mujoco
from joint_mount_chd_cabinet_park_loads import endpoint_load
from joint_mount_chd_routed_inspection import compiled_digest
from pickup_rack import target


def screen(model, station_deg):
    if not 0 < station_deg <= 65:
        raise ValueError("Light station outside this installation's parking study")
    data = mujoco.MjData(model)
    rows = []
    for az in np.arange(0, station_deg + 0.0001, 0.25):
        pose = target(float(az), seated=False, roll=0)
        q = np.deg2rad(pose)
        if ((q < model.jnt_range[:, 0]) | (q > model.jnt_range[:, 1])).any():
            continue
        loads = endpoint_load(model, data, pose)
        worst = max(loads["max_over_10n_force_nm"])
        rows.append(
            dict(
                azimuth_deg=float(az),
                pose_deg=pose,
                rest_torque_nm=loads["rest_torque_nm"],
                total_squared_nm2=float(np.square(loads["rest_torque_nm"]).sum()),
                max_10n_shaft_nm=worst,
            )
        )
    eligible = [r for r in rows if r["max_10n_shaft_nm"] <= 14]
    if not eligible:
        raise ValueError("No withdrawn pose met the installed 14 N m shaft guard")
    return dict(
        compiled_sha256=compiled_digest(model),
        light_azimuth_deg=station_deg,
        spacing_deg=0.25,
        candidates=rows,
        selected=min(eligible, key=lambda r: r["total_squared_nm2"]),
        assumptions="Common four drives, zero tool force during dwell. 10 N proof envelope at both tool depths. Motion and collision checks run on the selected route.",
    )
