"""Compare two secondary brake models on the limiting pickup and parking poses."""

from math import pi
import numpy as np
from joint_mount_brake_faults import (
    OUT,
    BUILD,
    cases,
    integrate,
    guarded_rack,
    read,
    save,
)

SHAFT_K = 77e9 * pi * (0.016**4 - 0.012**4) / (32 * 0.143)


def run(
    axis,
    fine=False,
    coupon=False,
    rate=80.0,
    period=None,
    interval_feedforward=False,
    reaction_preview=False,
):
    loads = read(OUT / "acceptance.json")
    play = read(OUT / "play.json")
    rows = []
    stock = dict(
        capacity_nm=6.3,
        stiffness_nm_rad=SHAFT_K,
        half_gap_rad=np.radians(play["reference_reversal_deg"] / 2),
        delay_s=0.020,
        rise_s=0.010,
        handover_s=0.400,
        controlled_seating=True,
    )
    # Performance targets for an output-mounted spring clamp. The benchtop
    # screw-adjusted specimen can measure play and stiffness only.
    target = dict(
        capacity_nm=18.0,
        stiffness_nm_rad=90000.0,
        half_gap_rad=np.radians(0.002),
        delay_s=0.020,
        rise_s=0.010,
        handover_s=0.035,
        controlled_seating=True,
    )
    mass_layout = None
    if coupon:
        from joint_mount_coupon_load import COUPON, CouponLayout

        mass_layout = CouponLayout.read(COUPON / "layout.json")
        target.update(half_gap_rad=np.radians(0.004), seating_rate_rad_s=rate)
    key = f"J{axis+1}"
    for path, tag, op in [
        ("first-bead", "torque", loads[key]["limiting_static"]["operation"]),
        (
            "first-ring-validation",
            "alignment",
            play["joints"][key]["tightest"]["operation"],
        ),
    ]:
        label, case = path.split("-", 1)
        src, ep, nom, layout, _ = cases(label, case)
        rack = guarded_rack(
            BUILD / "scanner-route/scene.npz", src.parents[1] / "acquisition"
        )(layout)
        m = next(r for r in nom["moves"] if r["operation"] == op)
        cmd = next(r for r in ep["arm_moves"] if r["operation_id"] == op)
        for ref in read(OUT / f"{path}-{key}.json")["rows"]:
            if ref["operation"] != op:
                continue
            for name, params in (("shaft", stock), ("output-target", target)):
                # Begin on the opposite flank from the applied external joint torque.
                flank = np.sign(ref["load"]["hold_nm"])
                settings = dict(params, initial_flank=float(flank))
                if (fine or coupon) and name != "output-target":
                    continue
                steps = (
                    (0.002, 0.001, 0.0005, 0.00025)
                    if coupon
                    else ((0.0005, 0.00025) if fine else (0.002, 0.001))
                )
                for dt in steps:
                    result = integrate(
                        rack,
                        m,
                        cmd,
                        ref["load"],
                        axis,
                        dt,
                        settings,
                        mass_layout,
                        period,
                        interval_feedforward,
                        reaction_preview,
                    )
                    rows.append(
                        dict(
                            joint=axis + 1,
                            case=tag,
                            operation=op,
                            sign=ref["sign"],
                            variant=name,
                            params=settings,
                            **result,
                        )
                    )
    label = "fine" if fine else "base"
    if coupon:
        label = "coupon" if rate == 80 else f"coupon-{rate:g}"
    if period is not None:
        label += f"-{1000*period:g}ms"
    if interval_feedforward:
        label += "-interval"
    if reaction_preview:
        label += "-reaction"
    save(OUT / f"transfer-{label}-J{axis+1}.json", rows)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("joint", type=int, choices=range(1, 5))
    p.add_argument("--fine", action="store_true")
    p.add_argument("--coupon", action="store_true")
    p.add_argument("--rate", type=float, default=80.0)
    p.add_argument("--control-period", type=float)
    p.add_argument("--interval-feedforward", action="store_true")
    p.add_argument("--reaction-preview", action="store_true")
    a = p.parse_args()
    run(
        a.joint - 1,
        a.fine,
        a.coupon,
        a.rate,
        a.control_period,
        a.interval_feedforward,
        a.reaction_preview,
    )
