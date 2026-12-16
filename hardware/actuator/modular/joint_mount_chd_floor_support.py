"""Minimum stationary bench mass under the archived four-axis root loads."""

import argparse
import csv
import json
from itertools import product
import numpy as np

from joint_mount_chd_foundation_dynamics import FOLDER, groups
from joint_mount_chd_layout import digest

OUT = FOLDER / "floor-support"
G = 9.81
ANGLE_COUNT = 24


def floor_maps(half):
    a, b = half
    feet = np.array(list(product((-a, a), (-b, b))))
    # Rows map the applied floor-plane [F, M] to the force borne at a foot;
    # the last row uses downward-positive normal force.
    maps = np.zeros((4, 3, 6))
    x, y = feet.T
    maps[:, 0, 0] = maps[:, 1, 1] = 0.25
    maps[:, 0, 5] = -y / (4 * (a * a + b * b))
    maps[:, 1, 5] = x / (4 * (a * a + b * b))
    maps[:, 2, 2] = -0.25
    maps[:, 2, 3] = -y / (4 * b * b)
    maps[:, 2, 4] = x / (4 * a * a)
    return feet, maps


def shifted(wrench, translation):
    result = wrench.copy()
    result[..., 3:] += np.cross(translation, result[..., :3])
    return result


class FloorStudy:
    def __init__(self):
        self.trace_path = FOLDER / "motion-load-traces.npz"
        self.study = json.loads((FOLDER / "dynamic-reactions.json").read_bytes())
        assert digest(self.trace_path) == self.study["trace_sha256"]
        self.records = self.study["records"]
        self.offsets = np.array([r["offset"] for r in self.records])
        static = json.loads((FOLDER / "static-reactions.json").read_bytes())
        self.cg_allowance = static["four_motor_cg_moment_allowance_nm"]
        with np.load(self.trace_path) as log:
            self.w = log["body_reaction"] + groups()[-1][2]
            self.flange, self.axis = log["flange_m"], log["tool_axis"]
            v, a = log["v_rad_s"], log["a_rad_s2"]
        upstream = np.cumsum(abs(v), axis=1) - abs(v)
        self.rotor = 0.20 / 100 * np.sum(abs(a) + abs(v) * upstream, axis=1)
        assert len(self.w) == sum(r["samples"] for r in self.records)

    def assess(self, half, root, cg, mu, force_n, foot_error_n=0.0, *, free_couple_nm=0.004):
        half, root, cg = map(lambda v: np.array(v, dtype=float), (half, root, cg))
        if (
            half.shape != (2,)
            or root.shape != (3,)
            or cg.shape != (2,)
            or not np.all(np.isfinite([*half, *root, *cg, mu, force_n, foot_error_n, free_couple_nm]))
            or min(half) <= 0
            or root[2] < 0
            or mu <= 0
            or free_couple_nm < 0
            or foot_error_n < 0
            or force_n < 0
            or any(abs(cg) >= half)
        ):
            raise ValueError("invalid floor geometry, friction, mass position or force")
        feet, maps = floor_maps(half)
        weight = shifted(np.array([0.0, 0.0, -G, 0.0, 0.0, 0.0]), [*cg, 0])
        w = shifted(self.w, root)
        points = [self.flange + root + s * self.axis for s in (0.025, 0.050)]

        def scalar(row, ids):
            c = row[3:]
            fixed = (
                w[ids] @ row
                + self.cg_allowance * np.linalg.norm(c[:2])
                + (free_couple_nm + self.rotor[ids]) * np.linalg.norm(c)
            )
            # Maximum over process force direction and the two endpoints of the lever.
            return fixed + force_n * np.maximum.reduce(
                [np.linalg.norm(row[:3] + np.cross(c, p[ids]), axis=1) for p in points]
            )

        all_ids = np.arange(len(w))

        def result(value, idx, foot):
            record = self.records[self.offsets.searchsorted(idx, side="right") - 1]
            return dict(
                min_bench_kg=max(0.0, float(value)),
                support=foot,
                trace_index=int(idx),
                mode=record["model"],
                phase=record["phase"],
                tick=int(idx - record["offset"]),
            )

        edges = []
        for axis, sign in product(range(2), (-1, 1)):
            row = np.zeros(6)
            row[2] = half[axis]
            row[[4, 3][axis]] = sign * (1 if axis == 0 else -1)
            vals = scalar(row, all_ids) / (-weight @ row)
            idx = int(vals.argmax())
            edges.append(result(vals[idx], idx, ("x", "y")[axis] + str(sign)))
        friction = []
        lift = []
        angles = 2 * np.pi * np.arange(ANGLE_COUNT) / ANGLE_COUNT
        for j, B in enumerate(maps):
            normal = -B[2]
            kg = -(normal @ weight)
            if kg <= 0:
                raise ValueError(
                    "bench CG does not load every foot in the four-spring model"
                )
            lift_demand = scalar(normal, all_ids) + foot_error_n
            i = int(lift_demand.argmax())
            lift.append(result(lift_demand[i] / kg, i, j))
            # Bound shear norm cheaply for pruning. The independent yaw allowance covers
            # the most adverse tool direction, tool offset, torque and rotor uncertainty.
            tangent = np.linalg.norm(B[:2, 5])
            radius = np.maximum.reduce(
                [np.linalg.norm(p[:, :2], axis=1) for p in points]
            )
            shear_max = (
                np.linalg.norm(w @ B[:2].T, axis=1)
                + force_n * 0.25
                + tangent * (radius * force_n + free_couple_nm + self.rotor)
            )
            circ = 1 / np.cos(np.pi / ANGLE_COUNT)
            rough = lift_demand + circ * shear_max / mu

            def screen(ids):
                lo = np.full(len(ids), -np.inf)
                hi = lo.copy()
                for a in angles:
                    shear = (np.cos(a) * B[0] + np.sin(a) * B[1]) / mu
                    lo = np.maximum(lo, scalar(normal + shear, ids))
                    hi = np.maximum(hi, scalar(normal + circ * shear, ids))
                return lo + foot_error_n, hi + foot_error_n

            seed = screen([rough.argmax()])[0][0]
            ids = all_ids[rough >= seed - 1e-8]
            lower, upper = screen(ids)
            k = int(upper.argmax())
            f = result(upper[k] / kg, ids[k], j)
            f["lower_bound_kg"] = max(0.0, float(lower.max() / kg))
            # Reconstruct an attainable load at the limiting inscribed-polygon direction.
            idx = int(ids[lower.argmax()])
            rows = [normal + (np.cos(a) * B[0] + np.sin(a) * B[1]) / mu for a in angles]
            row = max(rows, key=lambda r: scalar(r, [idx])[0])
            c = row[3:]
            p = max(
                (p[idx] for p in points),
                key=lambda x: np.linalg.norm(row[:3] + np.cross(c, x)),
            )

            def unit(v):
                return v / max(np.linalg.norm(v), 1e-15)

            force = force_n * unit(row[:3] + np.cross(c, p))
            couple = (free_couple_nm + self.rotor[idx]) * unit(c) + np.r_[
                self.cg_allowance * unit(c[:2]), 0
            ]
            load = w[idx] + np.r_[force, np.cross(p, force) + couple]
            actual = (
                np.linalg.norm((B @ load)[:2]) / mu - (B @ load)[2] + foot_error_n
            ) / kg
            assert (
                f["lower_bound_kg"] - 1e-7 <= max(0, actual) <= f["min_bench_kg"] + 1e-7
            )
            f["attainable_witness"] = dict(
                trace_index=idx,
                positive_mass_kg=max(0, float(actual)),
                force_n=force.tolist(),
                point_from_floor_m=p.tolist(),
                extra_moment_nm=couple.tolist(),
                applied_floor_wrench=load.tolist(),
            )
            friction.append(f)
        return dict(
            half_span_m=half.tolist(),
            root_xyz_m=root.tolist(),
            bench_cg_xy_m=cg.tolist(),
            friction=mu,
            foot_error_n=foot_error_n,
            tool_force_n=force_n,
            no_tip=max(edges, key=lambda r: r["min_bench_kg"]),
            all_feet_loaded=max(lift, key=lambda r: r["min_bench_kg"]),
            no_slip=max(friction, key=lambda r: r["min_bench_kg"]),
            no_slip_lower_kg=max(r["lower_bound_kg"] for r in friction),
            per_foot_demand_n=[
                r["min_bench_kg"] * (B[2] @ weight)
                for r, B in zip(friction, maps, strict=True)
            ],
            feet_xy_m=feet.tolist(),
        )


def compare_weighing(study, readings, errors):
    """Apply separate lower bounds for stationary preloads at the four known feet."""
    feet = np.asarray(study["feet_xy_m"])
    measured, errors = np.asarray(readings, dtype=float), np.asarray(
        errors, dtype=float
    )
    if (
        measured.shape != (4,)
        or errors.shape != (4,)
        or not np.isfinite([measured, errors]).all()
        or np.any(errors < 0)
        or np.any(measured <= errors)
    ):
        raise ValueError(
            "four positive pad readings and nonnegative error bounds required"
        )
    lower = measured - errors
    margin = lower - np.array(study["per_foot_demand_n"])
    return dict(
        estimated_bench_mass_kg=float(measured.sum() / G),
        estimated_bench_cg_xy_m=(measured @ feet / measured.sum()).tolist(),
        lower_preload_n=lower.tolist(),
        normal_load_reserve_after_traction_n=margin.tolist(),
        all_pads_have_reserve=bool(np.all(margin > 0)),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--half-span",
        nargs=2,
        type=float,
        default=[0.30, 0.25],
        help="floor contact half-spans in metres",
    )
    parser.add_argument(
        "--root",
        nargs=3,
        type=float,
        default=[0.15, 0, 0.80],
        help="arm root XYZ in metres relative to footprint center at floor",
    )
    parser.add_argument("--bench-cg", nargs=2, type=float, default=[0, 0])
    parser.add_argument("--friction", type=float, default=0.2)
    parser.add_argument("--tool-force", type=float, default=30.0)
    parser.add_argument(
        "--foot-error",
        type=float,
        default=0.0,
        help="bound in newtons on adverse normal-reaction imbalance per foot",
    )
    parser.add_argument(
        "--weighing",
        help="Stationary bench-only scale readings CSV with x_m,y_m,normal_n,error_n",
    )
    args = parser.parse_args()
    result = FloorStudy().assess(
        args.half_span,
        args.root,
        args.bench_cg,
        args.friction,
        args.tool_force,
        args.foot_error,
    )
    if args.weighing:
        with open(args.weighing) as fp:
            rows = list(csv.DictReader(fp))
        keyed = {(float(row["x_m"]), float(row["y_m"])): row for row in rows}
        expected = [tuple(p) for p in result["feet_xy_m"]]
        if len(rows) != 4 or set(keyed) != set(expected):
            parser.error(
                "weighing must cover exactly the four configured pad coordinates"
            )
        result["weighing"] = compare_weighing(
            result,
            [float(keyed[k]["normal_n"]) for k in expected],
            [float(keyed[k]["error_n"]) for k in expected],
        )
    print(json.dumps(result, indent=2))
