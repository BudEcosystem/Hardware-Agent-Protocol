"""Check every selected knob movement against a persistent, calibrated native camera."""

import argparse
import asyncio
from functools import partial
from contextlib import nullcontext
import json
from pathlib import Path

from joint_mount_chd_field_motion_trial import FieldMotionInspection
from joint_mount_chd_roboflex_trial import acceptance, acquire
from joint_mount_chd_route_camera import CameraSession
from joint_mount_chd_route_coverage import coverage
from joint_mount_chd_shutter_coverage import OUT
from joint_mount_chd_stage_shutter import StageShutter, analyze, stage_sources


def route_sources(calibration, *, pin_native=False, dense=False):
    paths = [
        Path(__file__),
        Path(__file__).with_name("joint_mount_chd_route_camera.py"),
        Path(__file__).with_name("joint_mount_chd_route_coverage.py"),
    ]
    if dense:
        paths.append(Path(__file__).with_name("joint_mount_chd_shaft_trace.py"))
    if pin_native:
        native = Path(__file__).parent / "workcell/gige"
        paths.extend(
            native / n for n in ("loopback.c", "roi_clock.h", "build_poll_fixture.sh")
        )
    return stage_sources(calibration) | {p.name: p for p in paths}


def evaluate(folder, request, calibration):
    native = folder / "native"
    capture = json.loads((native / "capture.json").read_bytes())
    optics = analyze(
        native,
        request["frames"],
        request["dials"],
        calibration,
        knob=request["knob"],
        spatial_confirmation=request.get("spatial_confirmation", False),
        shaft_trace=request.get("shaft_trace"),
    )
    timing = coverage(capture["frames"], capture["epoch_us"])
    return dict(
        image_state=optics["state"],
        samples=optics["samples"],
        earlier_axis_check=optics["primary_rule_on_native"],
        dial_travel_xy_px=optics["expected_travel_xy_px"],
        frames=optics["frames"],
        largest_gap_ms=optics["largest_gap_ms"],
        timing=timing,
        accepted=bool(timing["accepted"] and optics["state"] == "within window"),
    )


class RouteInspection(StageShutter):
    def __init__(
        self,
        operator,
        *,
        scope,
        sensor_clock=False,
        spatial_confirmation=False,
        dense=False,
        **kwargs,
    ):
        super().__init__(operator, **kwargs)
        self.dense = dense
        self.sensor_clock = sensor_clock
        self.spatial_confirmation = spatial_confirmation
        self.scope = scope
        self.y_count = 0
        self.session = None

    async def observed_drive(self, knob, target):
        from joint_mount_chd_shaft_trace import observe, extract

        selected = self.scope == "all" or knob in ("stage_x", "stage_y")
        with (
            observe(self.rig.paths[knob])
            if self.dense and selected
            else nullcontext() as trace
        ):
            burst = await FieldMotionInspection.observed_drive(self, knob, target)
        if self.scope == "stage" and knob not in ("stage_x", "stage_y"):
            return burst
        if self.session is None:
            self.session = CameraSession(
                self.folder / "route-camera",
                self.executable,
                sensor_clock=self.sensor_clock,
            )
            await self.session.open()
            (self.session.root / "installed-stage-calibration.json").write_bytes(
                self.calibration_bytes
            )
            acceptance.save(
                self.session.root / "configuration.json",
                dict(
                    scope=self.scope,
                    dense=self.dense,
                    sensor_clock=self.sensor_clock,
                    spatial_confirmation=self.spatial_confirmation,
                    fixture=self.fixture,
                    executable_sha256=acceptance.digest(self.executable),
                    serial="HMSbead01",
                ),
            )
        if knob == "stage_y":
            self.y_count += 1
        frames = [s["frame"] for s in self.rig.motion_frames[-1]["observations"]]
        if (frames[0]["frame_id"], frames[-1]["frame_id"]) != (
            burst["first_frame"],
            burst["last_frame"],
        ):
            raise ValueError(
                "native measurement references a different primary segment"
            )
        request = dict(
            field="bright",
            spatial_confirmation=self.spatial_confirmation,
            knob=knob,
            operation=self.rows[-1]["operation"],
            primary_index=len(self.rows) - 1,
            frames=frames,
            dials={
                f["frame_id"]: self.rig.recorded_frame_angles[f["frame_id"]]
                for f in frames
            },
            slip_axis="stage_y" if knob == "stage_y" else "stage_x",
            fixture="between"
            if self.fixture == "y-slip" and knob == "stage_y" and self.y_count == 2
            else "clean",
        )
        if trace is not None:
            request["shaft_trace"] = extract(
                trace, self.rig.motion_frames[-1]["observations"], knob
            )
        folder = await self.session.measure(request)
        if trace is not None:
            acceptance.save(folder / "shaft.json", trace)
        review = evaluate(folder, request, self.calibration)
        acceptance.save(folder / "review.json", review)
        if not review["accepted"]:
            raise ValueError(
                f"native route camera hold on {knob}: {review['image_state']}, timing {review['timing']['accepted']}"
            )
        return burst

    async def inspect(self, *args):
        try:
            return await super().inspect(*args)
        finally:
            if self.session is not None:
                await self.session.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("executable", type=Path)
    p.add_argument("--scope", choices=("stage", "all"), required=True)
    p.add_argument("--fixture", choices=("clean", "y-slip"), required=True)
    p.add_argument("--sensor-clock", action="store_true")
    p.add_argument("--spatial-confirmation", action="store_true")
    a = p.parse_args()
    calibration = OUT / "stage-calibration/calibration.json"
    asyncio.run(
        acquire(
            a.folder,
            1,
            inspection_type=partial(
                RouteInspection,
                scope=a.scope,
                sensor_clock=a.sensor_clock,
                spatial_confirmation=a.spatial_confirmation,
                fixture=a.fixture,
                executable=a.executable,
                calibration=calibration,
            ),
            extra_sources=route_sources(calibration),
        )
    )
