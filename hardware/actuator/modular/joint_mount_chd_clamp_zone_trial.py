"""Use the same diagonal survey with the guide load restricted to its physical workcell."""

import asyncio
from pathlib import Path

import mujoco
import numpy as np
from joint_mount_chd_clamp_pad_trial import DEST, Projection, SurveyMount, acquire
from joint_mount_chd_clamp_guide_zone import candidates
from joint_mount_chd_clamp_motion import read, RUN


class ZoneProjection(Projection):
    def __init__(self, lower, model, rotation, stations):
        super().__init__(lower)
        d = mujoco.MjData(model)
        mujoco.mj_forward(model, d)
        ids = [model.geom("guide-" + s).id for s in stations]
        assert len(ids) == 4
        np.testing.assert_allclose(
            model.geom_size[ids], np.tile([0.015, 0.024, 0.017], (4, 1)), atol=1e-12
        )
        self.centers = rotation.apply(d.geom_xpos[ids])
        self.frames = rotation.as_matrix() @ d.geom_xmat[ids].reshape(-1, 3, 3)
        assert read(RUN / "verification.json")["clearance"]["link_radius_bound_m"] < 2

    def limits(self, q, flange, axis):
        travel = 2 * abs(np.diff(q, axis=0)).sum(1)
        pad = 0.003 + np.maximum(np.r_[0, travel], np.r_[travel, 0])
        near = candidates(flange, axis, self.centers, self.frames, pad)[:, None]
        return np.where(near, 30.0, 10.0), np.where(near, 0.504, 0.004)


class GuideMount(SurveyMount):
    def projector(self, lower, plant, rotation):
        return ZoneProjection(lower, plant.model, rotation, plant.stations)


async def run():
    folder = DEST / "guide-zone"
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "installation.json").exists():
        raise FileExistsError("work order already acquired")
    (folder / "survey.csv").write_bytes((DEST / "diagonal/survey.csv").read_bytes())
    await acquire(
        "guide-zone",
        mount_type=GuideMount,
        extra_sources=[
            Path(__file__),
            Path(__file__).with_name("joint_mount_chd_clamp_guide_zone.py"),
            RUN / "verification.json",
        ],
    )


if __name__ == "__main__":
    asyncio.run(run())
