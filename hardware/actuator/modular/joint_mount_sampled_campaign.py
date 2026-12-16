"""Exercise all commissioned stop starts against the independently sampled output clamp."""

import argparse
import gzip
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from concurrent.futures import ProcessPoolExecutor
from joint_mount_brake_faults import (
    BUILD,
    OUT,
    RUNS,
    cases,
    guarded_rack,
    integrate,
    read,
)
from joint_mount_coupon_load import COUPON, CouponLayout


def run(job):
    label, case, axis, step, refine = job
    folder = (
        OUT
        / "sampled-controller"
        / ("campaign-160" if step == 0.001 else f"campaign-160-{step:g}")
    )
    examine = None
    if refine:
        # Refine every classification change. Reproduce the fixture's arbor
        # state in original operation order even for operations we skip.
        parent = OUT / "sampled-controller"

        def prior(directory):
            with gzip.open(
                parent / directory / f"{label}-{case}-J{axis+1}.json.gz", "rt"
            ) as f:
                return {
                    (r["operation"], r["sign"]): (
                        r["transfer"],
                        bool(r["geometry_failure"]),
                    )
                    for r in json.load(f)["rows"]
                }

        coarse = prior("campaign-160")
        fine = prior("campaign-160-0.0005")
        assert coarse.keys() == fine.keys()
        examine = {k for k in coarse if coarse[k] != fine[k]}
        folder = parent / "campaign-160-refined"
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / f"{label}-{case}-J{axis+1}.json.gz"
    src, ep, nominal, stock, episode = cases(label, case)
    rack = guarded_rack(
        BUILD / "scanner-route/scene.npz", src.parents[1] / "acquisition"
    )(stock)
    layout = CouponLayout.read(COUPON / "layout.json")
    source = read(OUT / f"{label}-{case}-J{axis+1}.json")
    loads = {(s["operation"], s["sign"]): s["load"] for s in source["rows"]}
    assert len(loads) == 2 * len(nominal["moves"]) and source["episode"] == episode
    settings = read(OUT / f"transfer-coupon-120-4ms-J{axis+1}.json")[0]["params"]
    rows = []
    for m, cmd in zip(nominal["moves"], ep["arm_moves"], strict=True):
        assert m["operation"] == cmd["operation_id"] and cmd["lease"]
        phase, _, knob = cmd["phase"].partition(" ")
        if phase in ("insert", "withdraw"):
            rack.arbor_roll[knob] = cmd["target"][-1]
        for sign in (-1, 1):
            if examine is not None and (m["operation"], sign) not in examine:
                continue
            load = loads[m["operation"], sign]
            flank = 1 if load["hold_nm"] > 0 else -1 if load["hold_nm"] < 0 else 0
            params = dict(
                settings,
                initial_flank=flank,
                transfer_witness=dict(sample_period_s=0.001),
            )
            result = integrate(
                rack, m, cmd, load, axis, step, params, layout, 0.004, True, True, 160
            )
            rows.append(
                dict(
                    operation=m["operation"],
                    phase=cmd["phase"],
                    sign=sign,
                    load=load,
                    **result,
                )
            )
    record = dict(
        episode_sha256=episode,
        commissioned_source=stock.identity,
        inertial_model=layout.identity,
        axis=axis + 1,
        accel_deg_s2=160,
        control_period_s=0.004,
        sample_period_s=0.001,
        mechanical_step_s=step,
        rows=rows,
    )
    with NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False) as buffer:
        tmp = Path(buffer.name)
    try:
        with gzip.open(tmp, "wt", compresslevel=5) as f:
            json.dump(record, f, separators=(",", ":"), allow_nan=False)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path.name


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers", default=8, type=int)
    p.add_argument(
        "--step", type=float, choices=(0.001, 0.0005, 0.00025), default=0.001
    )
    p.add_argument(
        "--refine",
        action="store_true",
        help="Retest all 1 and 0.5 ms disagreements at 0.25 ms",
    )
    a = p.parse_args()
    if a.refine and a.step != 0.00025:
        p.error("refinement requires --step .00025")
    jobs = [
        (label, case, axis, a.step, a.refine)
        for label, cases_ in RUNS.items()
        for case in cases_
        for axis in range(4)
    ]
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        for path in pool.map(run, jobs):
            print(path, flush=True)
