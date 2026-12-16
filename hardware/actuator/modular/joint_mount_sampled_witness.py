"""Replay independent torque and encoder observations through the 4 ms drive handover."""

import argparse
from joint_mount_brake_faults import (
    BUILD,
    OUT,
    cases,
    guarded_rack,
    integrate,
    read,
    save,
)
from joint_mount_coupon_load import COUPON, CouponLayout


def run(joint, fault, preview):
    layout = CouponLayout.read(COUPON / "layout.json")
    output = []
    source = read(OUT / f"transfer-coupon-120-4ms-J{joint}.json")
    for case, label in [("torque", "bead"), ("alignment", "ring-validation")]:
        src, ep, nominal, stock, _ = cases("first", label)
        rack = guarded_rack(
            BUILD / "scanner-route/scene.npz", src.parents[1] / "acquisition"
        )(stock)
        for ref in source:
            if ref["case"] != case or ref["step_s"] != 0.0005:
                continue
            op = ref["operation"]
            m = next(r for r in nominal["moves"] if r["operation"] == op)
            cmd = next(r for r in ep["arm_moves"] if r["operation_id"] == op)
            load = next(
                r["load"]
                for r in read(OUT / f"first-{label}-J{joint}.json")["rows"]
                if r["operation"] == op and r["sign"] == ref["sign"]
            )
            for dt in (0.0005, 0.00025):
                witness = dict(sample_period_s=0.001, fault=fault)
                params = dict(ref["params"], transfer_witness=witness)
                result = integrate(
                    rack,
                    m,
                    cmd,
                    load,
                    joint - 1,
                    dt,
                    params,
                    layout,
                    0.004,
                    True,
                    preview,
                )
                output.append(
                    dict(
                        case=case,
                        joint=joint,
                        operation=op,
                        sign=ref["sign"],
                        witness=witness,
                        **result,
                    )
                )
    folder = OUT / "sampled-controller"
    folder.mkdir(exist_ok=True)
    variant = "preview" if preview else "witness"
    save(folder / f"{variant}-{fault or 'nominal'}-J{joint}.json", output)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("joint", type=int, choices=range(1, 5))
    p.add_argument("--fault", choices=("stale", "tied-to-applied", "zero-reaction"))
    p.add_argument("--reaction-preview", action="store_true")
    a = p.parse_args()
    run(a.joint, a.fault, a.reaction_preview)
