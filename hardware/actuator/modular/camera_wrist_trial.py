"""Exercise assembled cable limits, reversals, clocking and power cuts in the rigid-body twin."""

import json
import math

import numpy as np

from camera_cable import AxialCameraCable
from kit import Layout, ROOT
from twin import Twin


class Recorder(Twin):
    def __init__(self, layout, **kwargs):
        super().__init__(layout, **kwargs)
        self.samples = 0
        self.peaks = np.zeros(4)
        self.cut_stations = []

    def screen(self, d, static):
        self.samples += 1
        if self.samples % 50 == 1 and self.layout.axes == 1:
            self.cut_stations.append((math.degrees(d.qpos[0]), math.degrees(d.qvel[0])))
        self.peaks = np.maximum(
            self.peaks,
            [abs(math.degrees(sum(x))) for x in (d.qpos, d.qvel, d.qacc)]
            + [max(abs(d.ctrl))],
        )
        super().screen(d, static)


def run():
    main = Layout.read(ROOT / "layouts/camera-wrist.json")
    results = []
    for count in range(3):
        layout = Layout(
            main.modules[: 1 + count], main.payload_kg, main.payload_offset_mm
        )
        twin = Recorder(layout, axial_camera_cable=True, tool_force_n=[0, 10, 0])
        cap = twin.camera_cable.twist_budget_deg
        use = min(65, cap)
        initial = [0.0]
        points = []
        for target in ([use], [-use], [0], [0.5], [10], [0]):
            actual = np.degrees(twin.move(initial, target).qpos).tolist()
            assert abs(actual[0] - target[0]) < 0.1
            points.append(dict(target_deg=target, observed_deg=actual))
            initial = actual
        refusal = None
        if cap < 65:
            try:
                twin.move(initial, [cap + 1])
            except ValueError as exc:
                refusal = str(exc)
            assert refusal and "twist allowance" in refusal
        results.append(
            dict(
                layout=layout.modules,
                free_mm=twin.camera_cable.free_mm,
                twist_budget_deg=cap,
                samples=twin.samples,
                observed_peak_abs_angle_deg=twin.peaks[0],
                observed_peak_abs_speed_deg_s=twin.peaks[1],
                observed_peak_abs_acceleration_deg_s2=twin.peaks[2],
                peak_motor_nm=twin.peaks[3],
                world_tool_force_n=twin.tool_force_n.tolist(),
                legs=points,
                one_degree_over_budget_refusal=refusal,
            )
        )
    normal_cuts = {}
    for braked in (True, False):
        highest_twist = (-1, None, None)
        highest_accel = (-1, None, None)
        exceeded = 0
        for angle, velocity in twin.cut_stations:
            stop = twin.cut([angle], velocity, brake_available=braked)
            highest_twist = max(
                highest_twist, (stop["peak_cable_twist_deg"], angle, velocity)
            )
            highest_accel = max(
                highest_accel, (stop["peak_cable_accel_deg_s2"], angle, velocity)
            )
            exceeded += int(not stop["within_cable_twist"])
        normal_cuts[str(braked)] = dict(
            cuts=len(twin.cut_stations),
            horizon_s=0.8,
            twist_exceedances=exceeded,
            peak_twist_deg=highest_twist[0],
            peak_twist_initial_deg=highest_twist[1],
            peak_twist_initial_deg_s=highest_twist[2],
            peak_accel_deg_s2=highest_accel[0],
            peak_accel_initial_deg=highest_accel[1],
            peak_accel_initial_deg_s=highest_accel[2],
        )
    two = Layout((("joint", 1), ("joint", 3)), 0.5, 70)
    sim = Twin(two, axial_camera_cable=True)
    counter = np.degrees(sim.move([0, 0], [35, -35]).qpos).tolist()
    try:
        sim.move([0, 0], [35, 35])
    except ValueError as exc:
        assert "twist allowance" in str(exc)
    else:
        raise AssertionError("common-axis twists must add")
    assert max(abs(np.array(counter) - [35, -35])) < 0.1
    clocks = []
    for a in range(4):
        for b in range(4):
            for c in range(4):
                reindexed = Layout((("joint", a), ("link", b), ("link", c)), 0.5, 70)
                point = reindexed.frames([65])[1][:3, 3]
                assert (
                    np.allclose(point, [0, 0, 420])
                    and AxialCameraCable.for_layout(reindexed).twist_budget_deg == cap
                )
                clocks.append(reindexed.identity)
    assert len(set(clocks)) == 64
    original = Recorder(main)
    reason = None
    try:
        original.move([0], [65])
    except ValueError as exc:
        reason = str(exc)
    assert reason and "joint travel" in reason
    cut = Twin(main, axial_camera_cable=True)
    report = dict(
        installation="igus CFROBOT8.PLUS.045, 180 deg/m design case",
        single_axis=results,
        equivalent_coaxial_assembly_clocks=len(clocks),
        counterrotation_deg=counter,
        summed_70_deg_refused=True,
        sampled_power_cuts_from_commanded_motion=normal_cuts,
        bare_arm_65_deg_control=dict(
            reason=reason, first_excess_deg=original.peaks[0] - 65
        ),
        power_cut_from_64_deg_at_15_deg_s={
            str(brake): cut.cut([64], 15, brake_available=brake)
            for brake in (True, False)
        },
    )
    (ROOT / "generated/camera-wrist/trajectories.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )


if __name__ == "__main__":
    run()
