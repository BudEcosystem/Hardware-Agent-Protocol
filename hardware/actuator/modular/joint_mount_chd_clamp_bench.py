"""Compare motion and stop reactions and size a measured four-pad bench preload."""

import csv
from itertools import product

import numpy as np
from scipy.optimize import linprog
from joint_mount_chd_clamp_motion import DEST, DATA, RUN, acceptance, read
from joint_mount_chd_clamp_floor import HALF, ROOT, G
from joint_mount_chd_floor_support import FloorStudy, floor_maps, compare_weighing


def closure(row):
    feet = np.asarray(row["feet_xy_m"])
    p = np.column_stack([feet, np.zeros(4)])
    A = np.zeros((6, 12))
    for i, pt in enumerate(p):
        A[:3, 3 * i : 3 * i + 3] = np.eye(3)
        A[3:, 3 * i : 3 * i + 3] = np.cross(pt, np.eye(3)).T
    witness = row["no_slip"]["attainable_witness"]
    mass = witness["positive_mass_kg"]
    w = np.asarray(witness["applied_floor_wrench"]) + np.r_[0, 0, -G * mass, 0, 0, 0]
    reaction = np.linalg.lstsq(A, -w, rcond=None)[0].reshape(4, 3)
    foot = row["no_slip"]["support"]
    assert (
        abs(np.linalg.norm(reaction[foot, :2]) - row["friction"] * reaction[foot, 2])
        < 1e-7
    )
    return float(np.max(abs(A @ reaction.ravel() + w)))


class BenchLoads(FloorStudy):
    def __init__(
        self, segments, traces, mode, *, moving=True, actual=False, rotor=False
    ):
        records = [r for r in segments if r["mode"] == mode]
        indexes = np.concatenate(
            [np.arange(r["offset"], r["offset"] + r["samples"]) for r in records]
        )
        self.original_ticks = indexes
        self.offsets = np.cumsum([0] + [r["samples"] for r in records[:-1]])
        self.records = [
            dict(r, offset=int(i)) for i, r in zip(self.offsets, records, strict=True)
        ]
        self.w = traces["body" if moving else "static"][indexes].copy()
        if actual:
            if mode != "inspection":
                raise ValueError(
                    "signed guide reactions only exist on the recorded motion"
                )
            self.w += traces["tool"][indexes]
        self.flange, self.axis = (traces[k][indexes] for k in ("flange", "axis"))
        self.cg_allowance = 0.0
        self.rotor = np.zeros(len(indexes))
        if rotor:
            # Example 0.20 kg m² output-referred spin inertia and 100:1 gearbox.
            # Keep the rotor mass already contained in each CAD drive body.
            v, a = (abs(traces[k][indexes]) for k in ("v", "a"))
            self.rotor = 0.20 / 100 * np.sum(a + v * (v.cumsum(axis=1) - v), axis=1)

    def assessment(self, force, couple, mu=0.2):
        row = self.assess(HALF, ROOT, [0, 0], mu, force, free_couple_nm=couple)
        row["force_equilibrium_residual"] = closure(row)
        idx = row["no_slip"]["attainable_witness"]["trace_index"]
        record = self.records[np.searchsorted(self.offsets, idx, side="right") - 1]
        row["witness_record"] = dict(
            record,
            local_tick=idx - record["offset"],
            absolute_tick=int(self.original_ticks[idx]),
        )
        return row


def optimize_preload(demands, cg_range=0.05, cg_error=0.01, pad_error=5):
    # Variables are mass, mass*x_cg, mass*y_cg. Each foot is verified at
    # the adverse corner of the installed CG uncertainty box.
    feet, _ = floor_maps(HALF)
    half = np.array(HALF)
    signs = np.sign(feet)
    cg_term = 1 - np.sum(cg_error / half)
    factors = G / 4 * np.column_stack([np.full(4, cg_term), signs / half])
    A = -factors
    bounds = np.array(
        [[-cg_range, 1, 0], [-cg_range, -1, 0], [-cg_range, 0, 1], [-cg_range, 0, -1]]
    )
    b = np.r_[-np.asarray(demands) - pad_error, np.zeros(4)]
    result = linprog(
        [1, 0, 0],
        A_ub=np.vstack([A, bounds]),
        b_ub=b,
        bounds=[(0, None), (None, None), (None, None)],
        method="highs",
    )
    if not result.success:
        raise ValueError(result.message)
    mass = result.x[0]
    cg = result.x[1:] / mass
    cases = []
    for corner in product((-cg_error, cg_error), repeat=2):
        normal = mass * G / 4 * (1 + np.sum(signs * (cg + corner) / half, axis=1))
        cases.append(normal - pad_error - np.asarray(demands))
    assert np.min(cases) > -1e-8
    return dict(
        minimum_mass_kg=mass,
        cg_xy_m=cg.tolist(),
        per_axis_cg_limit_m=cg_range,
        per_axis_cg_error_m=cg_error,
        additional_pad_uncertainty_n=pad_error,
        worst_reserve_n=np.min(cases, axis=0).tolist(),
        centered_mass_kg=float(
            4 * max(np.asarray(demands) + pad_error) / (G * cg_term)
        ),
    )


def run():
    meta = read(DEST / "records.json")
    assert meta["sources"]["traces.npz"] == acceptance.digest(DEST / "traces.npz")
    with np.load(DEST / "traces.npz") as archive:
        t = {k: archive[k] for k in archive}
    seg = meta["segments"]
    rows = {}
    for mode in ("inspection", "stop-0", "stop-20", "stop-80"):
        if mode == "inspection":
            static = BenchLoads(seg, t, mode, moving=False)
            rows["quasistatic-10N"] = static.assessment(10, 0.004)
            signed = BenchLoads(seg, t, mode, actual=True)
            rows["observed-process"] = signed.assessment(0, 0)
        loads = BenchLoads(seg, t, mode)
        rows[mode + "-10N"] = loads.assessment(10, 0.004)
        uncertain = BenchLoads(seg, t, mode, rotor=True)
        # Design sensitivity: two independent 10 N and 20 N forces, each
        # anywhere on the 25–50 mm interval. Replace by resultant at one
        # endpoint and allow 20 N * .025 m independent residual moment.
        rows[mode + "-30N"] = uncertain.assessment(30, 0.504)
    worst = np.max(
        [r["per_foot_demand_n"] for k, r in rows.items() if k.endswith("-30N")], axis=0
    )
    opt = optimize_preload(worst)
    report = dict(
        rows=rows,
        optimized=opt,
        combined_per_foot_demand_n=worst.tolist(),
        records_sha256=acceptance.digest(DEST / "records.json"),
    )
    acceptance.save(DEST / "floor-study.json", report)
    with (DEST / "load-cases.csv").open("w", newline="") as f:
        csvout = csv.writer(f)
        csvout.writerow(
            [
                "Case",
                "Tip threshold kg",
                "Four positive pads kg",
                "Slip lower kg",
                "Slip sufficient kg",
                "Limiting movement",
                "Segment",
                "Trigger sample",
            ]
        )
        for k, r in rows.items():
            s = r["witness_record"]
            csvout.writerow(
                [
                    k,
                    r["no_tip"]["min_bench_kg"],
                    r["all_feet_loaded"]["min_bench_kg"],
                    r["no_slip_lower_kg"],
                    r["no_slip"]["min_bench_kg"],
                    s["phase"],
                    s["segment"],
                    s.get("trigger_tick", ""),
                ]
            )
    with (DEST / "pad-survey.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "x_m",
                "y_m",
                "minimum_lower_preload_n",
                "measured_bench_only_n",
                "absolute_error_n",
            ]
        )
        for (x, y), demand in zip(floor_maps(HALF)[0], worst):
            w.writerow([x, y, demand, "", ""])


if __name__ == "__main__":
    run()
