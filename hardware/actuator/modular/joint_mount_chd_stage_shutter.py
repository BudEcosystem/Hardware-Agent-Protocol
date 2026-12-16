"""Acquire a finite-shutter stream on the first X adjustment and check its dial-relative travel."""

import argparse
import asyncio
from functools import partial
import json
from pathlib import Path

import cv2
import numpy as np

from bead_volume import SCALE
from joint_mount_chd_dial_registration import residual
from joint_mount_chd_field_motion import combined_state, register
from joint_mount_chd_field_motion_trial import FieldMotionInspection
from joint_mount_chd_roboflex_trial import acceptance, acquire
from joint_mount_chd_shutter_online import assess, qualification, pinned
from joint_mount_chd_shutter_worker import collect


def stage_matrix(calibration, volume_sha256):
    if (
        calibration["volume_sha256"] != volume_sha256
        or calibration["input_order"] != ["stage_x_deg", "stage_y_deg"]
        or calibration["output_order"] != ["detector_x_px", "detector_y_px"]
    ):
        raise ValueError(
            "calibration belongs to a different optical installation or coordinate system"
        )
    matrix = np.asarray(calibration["matrix_px_per_degree"], dtype=float)
    if (
        matrix.shape != (2, 2)
        or not np.isfinite(matrix).all()
        or np.linalg.cond(matrix) > 10
    ):
        raise ValueError("invalid stage calibration matrix")
    if not all(
        calibration[k]["passed"] for k in ("training", "heldout", "repeated")
    ) or any(calibration[k]["passed"] for k in ("swapped_dials", "reversed_x")):
        raise ValueError("stage calibration failed verification")
    if "observations" in calibration:
        from joint_mount_chd_stage_calibration import fit, evaluate

        observed = calibration["observations"]
        if not np.allclose(matrix, fit(observed["training"]), atol=1e-9, rtol=0):
            raise ValueError("stage calibration differs from measured image travel")
        reports = {
            k: evaluate(matrix, observed[k])
            for k in ("training", "heldout", "repeated")
        }
        reports["swapped_dials"] = evaluate(matrix[:, ::-1], observed["repeated"])
        reports["reversed_x"] = evaluate(
            matrix @ np.diag([-1.0, 1.0]), observed["repeated"]
        )
        if any(
            report["passed"] != calibration[k]["passed"]
            for k, report in reports.items()
        ):
            raise ValueError(
                "stage calibration endpoint checks differ from measurements"
            )
    return matrix


def stage_sources(calibration=None):
    files = [
        Path(__file__),
        Path(__file__).with_name("joint_mount_chd_dial_registration.py"),
    ]
    result = pinned() | {p.name: p for p in files}
    if calibration is not None:
        result["installed-stage-calibration.json"] = calibration
        if "observations" in json.loads(calibration.read_bytes()):
            source = Path(__file__).with_name("joint_mount_chd_stage_calibration.py")
            result[source.name] = source
    return result


def analyze(
    output,
    frames,
    dials,
    calibration=None,
    *,
    knob="stage_x",
    spatial_confirmation=False,
    shaft_trace=None,
):
    capture = json.loads((output / "capture.json").read_bytes())
    measured = assess(output, qualification())
    middle = [
        (0.5 * (s["open_us"] + s["close_us"]) - capture["epoch_us"]) / 1000
        for s in capture["frames"]
    ]
    times = [(f["sim_s"] - frames[0]["sim_s"]) * 1000 for f in frames]
    np.testing.assert_allclose(times, np.arange(8) * 100, atol=1e-6)
    matrix = (
        -np.diag(SCALE[:2])
        if calibration is None
        else stage_matrix(calibration, capture["volume_sha256"])
    )
    axes = ("stage_x", "stage_y", "focus", "light")
    poses = np.array([[dials[f["frame_id"]][axis] for axis in axes] for f in frames])
    if shaft_trace is not None:
        from joint_mount_chd_shutter_coverage import dense_poses

        times, poses = dense_poses(np.asarray(times), poses, shaft_trace)
    positions = np.column_stack(
        [np.interp(middle, times, values) for values in poses[:, :2].T]
    )
    positions = positions @ matrix.T
    images = [
        cv2.imread(str(output / f"{s['slot']}.png"), cv2.IMREAD_UNCHANGED)
        for s in capture["frames"]
    ]
    compensated, old = [], []
    for i in range(1, len(images)):
        compensated.append(
            combined_state(
                [
                    residual(
                        images[k],
                        images[i],
                        positions[i] - positions[k],
                        spatial_confirmation=spatial_confirmation,
                    )
                    for k in (0, i - 1)
                ]
            )
        )
        old.append(
            combined_state(
                [register(images[k], images[i], knob)["state"] for k in (0, i - 1)]
            )
        )
    state = combined_state(compensated)
    return dict(
        frames=len(images),
        complete_slots=measured["complete_slots"],
        cadence_within_enrollment=measured["cadence_within_enrollment"],
        largest_gap_ms=measured["largest_gap_ms"],
        primary_rule_on_native=combined_state(old),
        state=state,
        samples=compensated,
        expected_travel_xy_px=(positions[-1] - positions[0]).tolist(),
        accepted=measured["cadence_within_enrollment"] and state == "within window",
    )


class StageShutter(FieldMotionInspection):
    def __init__(self, operator, *, executable, fixture, calibration=None, **kwargs):
        super().__init__(operator, **kwargs)
        self.executable = executable
        self.fixture = fixture
        self.calibration_bytes = (
            calibration.read_bytes() if calibration is not None else None
        )
        self.calibration = (
            json.loads(self.calibration_bytes)
            if self.calibration_bytes is not None
            else None
        )
        if self.calibration is not None:
            if "observations" not in self.calibration:
                raise ValueError(
                    "fresh stage acquisition requires the calibration endpoint observations"
                )
            stage_matrix(self.calibration, self.rig.camera_model.spec.sha)
        self.stage_sampled = False

    async def observed_drive(self, knob, target):
        burst = await super().observed_drive(knob, target)
        if knob != "stage_x" or self.stage_sampled:
            return burst
        self.stage_sampled = True
        frames = [s["frame"] for s in self.rig.motion_frames[-1]["observations"]]
        if (frames[0]["frame_id"], frames[-1]["frame_id"]) != (
            burst["first_frame"],
            burst["last_frame"],
        ):
            raise ValueError("first X adjustment does not match moving shutter record")
        dest = self.folder / "stage-camera"
        dest.mkdir()
        await collect(
            self.executable, dest, self.fixture, frames, self.rig.recorded_frame_angles
        )
        if self.calibration is not None:
            (dest / "installed-stage-calibration.json").write_bytes(
                self.calibration_bytes
            )
        result = analyze(
            dest / "timed-focus",
            frames,
            self.rig.recorded_frame_angles,
            self.calibration,
        )
        acceptance.save(
            dest / "review.json",
            dict(
                result=result,
                operation=self.rows[-1]["operation"],
                executable_sha256=acceptance.digest(self.executable),
            ),
        )
        if not result["accepted"]:
            raise ValueError(
                f"stage camera hold: {result['state']}, complete shutters {result['complete_slots']}"
            )
        return burst


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("executable", type=Path)
    p.add_argument("--fixture", choices=("clean", "between"), required=True)
    a = p.parse_args()
    asyncio.run(
        acquire(
            a.folder,
            1,
            inspection_type=partial(
                StageShutter, fixture=a.fixture, executable=a.executable
            ),
            extra_sources=stage_sources(),
        )
    )
