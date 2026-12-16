"""Use weighed CAD bodies to exercise a simulated torque witness on a horizontal wrist."""

import numpy as np
from joint_mount_brake_faults import OUT, read, save
from joint_mount_coupon_load import COUPON, CouponLayout
from kit import RigidTool
from rack_power import Supply, capture, evaluate
from power_cut import simulate
from twin import Twin

FOLDER = COUPON / "wrist-proof"


def plant(name, properties):
    p = properties["poses"][name]
    center = p["center_mm"]
    tensor = np.array(p["inertia_kgm2"])
    tool = RigidTool(
        center,
        [float(x) for x in tensor[[0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2]]],
        [0, 0, 10],
        [-112, -48, 0, 112, 48, 10],
        (
            []
            if name == "tare"
            else (
                [[79, -21, 10, 121, 21, 44]]
                if name == "positive"
                else [[-121, -21, 10, -79, 21, 44]]
            )
        ),
    )
    layout = CouponLayout(
        (("joint", 0), ("link", 0)),
        p["mass_kg"],
        center[2],
        rigid_tool=tool,
        joint_mount="TA90-A/output-clamp-bench-1",
    )
    twin = Twin(layout)
    # Local +Z is the physical horizontal output axis; +Y points upward.
    twin.model.opt.gravity[:] = [0, -9.81, 0]
    return twin


def run():
    props = read(FOLDER / "properties.json")
    settings = read(OUT / "transfer-coupon-120-4ms-J4.json")[0]["params"]
    bench = {n: plant(n, props) for n in props["poses"]}
    torque_check = []
    for ang in (-15, 0, 15):
        tare = float(bench["tare"].state([ang]).qfrc_bias[0])
        for name, sign in [("positive", 1), ("negative", -1)]:
            measured = float(bench[name].state([ang]).qfrc_bias[0]) - tare
            expected = (
                sign
                * props["mass_stack_kg"]
                * 9.81
                * props["radius_mm"]
                / 1000
                * np.cos(np.radians(ang))
            )
            np.testing.assert_allclose(measured, expected, atol=1e-7)
            torque_check.append(
                dict(side=name, angle_deg=ang, torque_nm=measured, analytic_nm=expected)
            )
    records = []
    for dt in (0.0005, 0.00025):
        for name, fault in [
            ("positive", None),
            ("negative", None),
            ("tare", None),
            ("positive", "stale"),
            ("negative", "tied-to-applied"),
            ("positive", "reversed-reaction"),
        ]:
            twin = bench[name]
            # Exercise breakaway from the flank opposite the applied moment.
            hold = twin.state([0]).qfrc_bias[0]
            options = dict(
                retained_drive=dict(
                    accel_deg_s2=160,
                    power_available_s=0.4,
                    control_period_s=0.004,
                    interval_feedforward=True,
                    reaction_preview=True,
                ),
                independent_brake=dict(
                    settings,
                    axis=0,
                    initial_flank=float(np.sign(hold)),
                    transfer_witness=dict(sample_period_s=0.001, fault=fault),
                ),
                brake_available=False,
                step_s=dt,
                horizon_s=0.55,
            )
            ref, tau, spd = capture(twin, [0], [1.0], options)
            # Power cabinet model retains four independently budgeted channels.
            # Only channel 4 drives this fixture. Other channels have zero shaft work.
            tt = np.zeros((len(tau), 4))
            vv = tt.copy()
            tt[:, 3], vv[:, 3] = tau[:, 0], spd[:, 0]
            budget = evaluate(Supply(), ref, tt, vv, dt)
            if budget["supply_dropout_s"] is not None:
                options["retained_drive"] = dict(
                    options["retained_drive"],
                    power_available_s=budget["supply_dropout_s"],
                )
            actual = simulate(twin, [0], [1.0], **options)
            records.append(
                dict(
                    side=name,
                    fault=fault,
                    dt=dt,
                    holding_nm=hold,
                    energy_j=budget["required_motor_j"][3],
                    electrical_failure=budget["first_failure"],
                    transfer=actual["retained_drive"],
                    brake=actual["independent_brake"],
                    final_velocity_deg_s=actual["final_velocity_deg_s"],
                )
            )
    save(FOLDER / "bench-trial.json", dict(gravity_check=torque_check, rows=records))


if __name__ == "__main__":
    run()
