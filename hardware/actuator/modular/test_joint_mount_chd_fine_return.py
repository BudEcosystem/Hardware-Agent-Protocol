import asyncio
import csv
import hashlib

import numpy as np
import pytest
from PIL import Image

from joint_mount_chd_return_bench import AXES, COLUMNS, ROLES, reduce_series
from joint_mount_chd_fine_return import FineReturnInspection
from joint_mount_chd_focus_return import ReturnInspection
from rack_bead_focus import Inconclusive


def write_case(path):
    rows = []
    for i, (role, deg, peak) in enumerate(
        zip(
            ROLES,
            [-60, -40, -20, 0, 20, 40, 60, 41.4, 21.4, 40],
            [10, 12, 14, 15, 50, 195, 60, 163, 53, 195],
            strict=True,
        )
    ):
        for j in range(3):
            frame = np.full((48, 48), 10, dtype=np.uint16)
            frame[20:27, 20:27] = peak
            frame[0, 0] = 31 + 3 * i + j
            file = path.parent / f"{i}-{j}.png"
            Image.fromarray(frame).save(file)
            rows.append(
                dict(
                    role=role,
                    shutter=j + 1,
                    file=file.name,
                    sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                    mark_x_px=23,
                    mark_y_px=23,
                    **{
                        a + "_" + when + "_deg": deg if a == "focus" else 0
                        for a in AXES
                        for when in ("before", "after")
                    },
                )
            )
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        w.writerows(rows)


def test_external_angle_and_raw_shutters_both_bound_the_return(tmp_path):
    path = tmp_path / "measurements.csv"
    write_case(path)
    assert reduce_series(path, angle_error_deg=0.01, signal_error_dn=0.5)["passed"]
    assert not reduce_series(path, angle_error_deg=0.06, signal_error_dn=0.5)["passed"]
    with pytest.raises(ValueError, match="missed return is unproven"):
        reduce_series(path, angle_error_deg=0.01, signal_error_dn=20)
    (tmp_path / "9-2.png").write_bytes(b"replaced")
    with pytest.raises(ValueError, match="stale or changed"):
        reduce_series(path, angle_error_deg=0.01, signal_error_dn=0.5)


@pytest.mark.parametrize(
    "initial_error,signal,move_count,held",
    [(1.364, 100, 2, False), (0.05, 100, 0, False), (1.364, 90, 2, True)],
)
def test_fine_return_requires_both_the_fitted_angle_and_shutter(
    monkeypatch, initial_error, signal, move_count, held
):
    ins = object.__new__(FineReturnInspection)
    ins.dials = dict(focus=36, stage_x=0, stage_y=0, light=0)
    ins.samples = []
    ins.fine_returns = []
    ins.limit = 64
    ins.stage = None

    async def ordinary(self, positions, stage):
        self.samples.extend(
            dict(dial_deg=36 + i - 1.364, signal_dn=d)
            for i, d in zip(
                range(-24, 25, 8), [8, 20, 61, 99, 100, 75, 25], strict=True
            )
        )
        self.fit = {"center_deg": 38.413}
        self.last = {"frame_id": "original"}
        self.dials["focus"] = 38.413 + initial_error

    monkeypatch.setattr(ReturnInspection, "focus", ordinary)
    cmds = []

    async def turn(axis, cmd):
        cmds.append(cmd)
        ins.dials[axis] = cmd - 1.364
        ins.last = {"frame_id": str(len(cmds))}
        ins.score = signal

    async def verify(_):
        pass

    ins.turn = turn
    ins.verify_pose = verify
    if held:
        with pytest.raises(Inconclusive, match="required return signal"):
            asyncio.run(ins.focus([], "refine"))
    else:
        asyncio.run(ins.focus([], "refine"))
        assert abs(ins.dials["focus"] - 38.413) <= 0.1
    assert len(cmds) == move_count and ins.stage is None


def test_revisit_enrollment_rejects_duplicate_names_before_reading_a_donor(tmp_path):
    from joint_mount_chd_site_revisit import enroll

    manifest = tmp_path / "cohort.json"
    with pytest.raises(ValueError, match="distinct"):
        enroll(manifest, ["test=old-first", "test=old-second"])
    assert not manifest.exists()


def test_revisit_checks_pinned_digest_before_acquisition(tmp_path):
    from joint_mount_chd_site_revisit import run

    manifest = tmp_path / "cohort.json"
    manifest.write_text("{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        asyncio.run(run(manifest, "f" * 64, "unstarted"))
