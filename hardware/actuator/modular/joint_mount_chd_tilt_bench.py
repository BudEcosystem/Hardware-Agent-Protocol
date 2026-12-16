"""Plan and reduce two-axis bearing tilt observations at the adverse CHD root load."""

import argparse
import csv
import hashlib
from itertools import product
import json
from pathlib import Path

import numpy as np
from scipy.optimize import linprog

from joint_mount_chd_guide_tensor import matrix

BASE = Path(__file__).resolve().parent / "generated/post-mount/chd-20/bearing-loads"
OUT = BASE / "tilt-bench"
SOURCE = BASE / "force-direction/bearing-witnesses.csv"
BLOCKS = tuple(product(("A", "B"), ("cold", "warm")))
RAYS = ("+X", "-X", "+Y", "-Y", "+XY", "-XY", "+X-Y", "-X+Y", "service")
LEVELS = (0, 0.5, 1, 0.5, 0)
LOAD = ("fx_n", "fy_n", "fz_n", "mx_nm", "my_nm", "mz_nm")
ANGLES = ("rotor_x_urad", "rotor_y_urad", "housing_x_urad", "housing_y_urad")
OBS = (*LOAD, *ANGLES, "angle_deg", "housing_temp_c")
IDS = ("serial", "fixture_id", "calibration_id")
KEY = ("remount", "thermal", "ray", "step")


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def save(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def witness():
    return max(
        (
            r
            for r in read(SOURCE)
            if r["axis"] == "1" and r["limiting"] == "overturning"
        ),
        key=lambda r: float(r["overturning_nm"]),
    )


def template():
    w = witness()
    mx, my = (float(w[k]) for k in LOAD[3:5])
    peak = np.hypot(mx, my)
    directions = [
        (1, 0),
        (-1, 0),
        (0, 1),
        (0, -1),
        (1, 1),
        (-1, -1),
        (1, -1),
        (-1, 1),
        (mx, my),
    ]
    result = []
    for mount, thermal in BLOCKS:
        for ray, vec in zip(RAYS, directions, strict=True):
            direction = np.array(vec) / np.linalg.norm(vec)
            for step, level in enumerate(LEVELS):
                targets = {k: float(w[k]) for k in (*LOAD, "angle_deg")}
                targets["mx_nm"], targets["my_nm"] = peak * level * direction
                result.append(
                    dict(
                        remount=mount,
                        thermal=thermal,
                        ray=ray,
                        step=str(step),
                        **{"target_" + k: float(v) for k, v in targets.items()},
                        **dict.fromkeys((*IDS, "acquired_s", *OBS), ""),
                    )
                )
    return result


DEFAULT = dict(
    angle_channel_error_urad=0.8,
    moment_component_error_nm=0.05,
    parasitic_force_window_n=1.0,
    force_component_error_n=0.1,
    shaft_moment_window_nm=0.25,
    shaft_angle_window_deg=0.25,
    shaft_angle_error_deg=0.02,
    moment_target_window_nm=1.0,
    holdout_residual_limit_urad=20.0,
    max_block_temperature_span_c=2.0,
    min_warm_cold_separation_c=10.0,
    temperature_error_c=0.25,
)


def constraints(m, y, allowance):
    x, z = m.T
    zeros = np.zeros(len(x))
    A = np.stack([np.c_[x, z, zeros], np.c_[zeros, x, z]], axis=1).reshape(-1, 3)
    return np.r_[A, -A], np.r_[y.ravel(), -y.ravel()] + allowance


def optimize(cost, A, b):
    r = linprog(cost, A_ub=A, b_ub=b, bounds=[(None, None)] * 3, method="highs")
    if r.status == 2:
        return None
    if not r.success:
        raise ValueError("cannot bound bearing compliance: " + r.message)
    return r


def fit(rows, cfg):
    m, y, rays = [], [], []
    for ray in RAYS:
        cycle = [r for r in rows if r["ray"] == ray]
        moment = np.array([[r[k] for k in ("mx_nm", "my_nm")] for r in cycle])
        angles = np.array([[r[k] for k in ANGLES] for r in cycle])
        relative = angles[:, :2] - angles[:, 2:]
        m.extend(moment[1:] - moment[0])
        y.extend(relative[1:] - relative[0])
        rays.extend([ray] * (len(cycle) - 1))
    m, y = np.array(m), np.array(y)
    # Each delta uses two wrench samples and four independently bounded head readings.
    dm = 2 * cfg["moment_component_error_nm"]
    da = 4 * cfg["angle_channel_error_urad"]
    # Select the full positive X and Y reads. Columns form M and Y in Y = C M.
    index = [list(np.flatnonzero(np.array(rays) == ray))[1] for ray in ("+X", "+Y")]
    minimum = np.linalg.svd(m[index], compute_uv=False)[-1] - 2 * dm
    if minimum <= 0:
        return dict(
            status="unresolved", reason="independent transverse loads unresolved"
        )
    upper_norm = (np.linalg.norm(y[index], 2) + 2 * da) / minimum
    allowance = da + np.sqrt(2) * dm * upper_norm
    train = np.isin(rays, RAYS[:4])
    A, b = constraints(m[train], y[train], allowance)
    if optimize([0, 0, 0], A, b) is None:
        return dict(
            status="unresolved",
            reason="axis branches incompatible with one reciprocal compliance",
        )
    bounds = []
    for axis in np.eye(3):
        bounds.append([optimize(axis, A, b).fun, -optimize(-axis, A, b).fun])
    corners = np.array(list(product(*bounds)))
    matrices = np.array([matrix(v) for v in corners])
    eigen = np.linalg.eigvalsh(matrices)
    if eigen.min() <= 0:
        return dict(
            status="unresolved",
            reason="positive stiffness unresolved within measurement uncertainty",
        )
    # Upper bound on lambda_max at box corners. The Rayleigh quotient along
    # one fixed direction gives a lower bound valid for every feasible C.
    _, vectors = np.linalg.eigh(matrix(np.mean(bounds, axis=1)))
    u = vectors[:, -1]
    min_rayleigh = min(u @ c @ u for c in matrices)
    limits = [1e6 / eigen.max(), 1e6 / min_rayleigh]
    predicted = np.einsum("vij,nj->vni", matrices, m[~train])
    residual = float(np.abs(predicted - y[~train]).max() + allowance)
    A_blind, b_blind = constraints(m[~train], y[~train], allowance)
    compatible = (
        optimize([0, 0, 0], np.vstack((A, A_blind)), np.r_[b, b_blind]) is not None
    )
    nominal = np.mean(bounds, axis=1)
    if np.any(A @ nominal > b + 1e-10):
        nominal = optimize([0, 0, 0], A, b).x
    result = dict(
        nominal_compliance_urad_nm=nominal.tolist(),
        weak_axis_stiffness_bounds_nm_rad=limits,
        compliance_bounds_urad_nm=bounds,
        holdout_total_error_bound_urad=residual,
        holdout_compatible=compatible,
        delta_uncertainty_urad=allowance,
    )
    if not compatible or residual > cfg["holdout_residual_limit_urad"]:
        return dict(
            status="unresolved",
            reason="held-out mixed loads failed agreement or error budget",
            **result,
        )
    status = (
        "meets target"
        if limits[0] >= 125000
        else "below target" if limits[1] < 125000 else "unresolved"
    )
    return dict(
        status=status, reason="bounded weakest direction at sampled preload", **result
    )


def reduce(rows, cfg):
    if set(cfg) != set(DEFAULT) or any(
        type(v) not in (float, int) or not np.isfinite(v) or v <= 0
        for v in cfg.values()
    ):
        raise ValueError(
            "all configured measurement error bounds and test windows must be positive finite numbers"
        )
    guide = template()

    def key(r):
        return tuple(r[k] for k in KEY)

    indexed = {key(r): r for r in rows}
    if (
        len(indexed) != len(guide)
        or len(rows) != len(guide)
        or set(indexed) != {key(r) for r in guide}
    ):
        raise ValueError("incomplete or duplicate measurement cycles")
    observed = []
    for plan in guide:
        raw = indexed[key(plan)]
        if any(not str(raw.get(k, "")).strip() for k in IDS):
            raise ValueError("missing specimen, fixture or calibration identity")
        r = {
            **plan,
            **{k: str(raw[k]).strip() for k in IDS},
            **{k: float(raw[k]) for k in OBS},
        }
        if not np.isfinite([r[k] for k in OBS]).all():
            raise ValueError("missing or nonfinite measurement")
        for k in (*LOAD, "angle_deg"):
            if k.startswith("f"):
                window, uncertainty = (
                    cfg["parasitic_force_window_n"],
                    cfg["force_component_error_n"],
                )
            elif k == "angle_deg":
                window, uncertainty = (
                    cfg["shaft_angle_window_deg"],
                    cfg["shaft_angle_error_deg"],
                )
            else:
                window = cfg[
                    (
                        "shaft_moment_window_nm"
                        if k == "mz_nm"
                        else "moment_target_window_nm"
                    )
                ]
                uncertainty = cfg["moment_component_error_nm"]
            if abs(r[k] - plan["target_" + k]) + uncertainty > window:
                return dict(
                    status="unresolved", reason=f"{key(plan)} outside {k} window"
                )
        observed.append(r)
    if len({tuple(r[k] for k in IDS) for r in observed}) != 1:
        raise ValueError(
            "specimen, fixture and calibration identity must be consistent for this worksheet"
        )
    blocks, temperatures = {}, {}
    for mount, thermal in BLOCKS:
        subset = [
            r for r in observed if (r["remount"], r["thermal"]) == (mount, thermal)
        ]
        low = min(r["housing_temp_c"] for r in subset) - cfg["temperature_error_c"]
        high = max(r["housing_temp_c"] for r in subset) + cfg["temperature_error_c"]
        if high - low > cfg["max_block_temperature_span_c"]:
            return dict(
                status="unresolved",
                reason="temperature changed across measurement block",
            )
        temperatures[mount, thermal] = [low, high]
        blocks[mount + "-" + thermal] = dict(
            temperature_c=[low, high], **fit(subset, cfg)
        )
    if any(
        temperatures[m, "warm"][0] - temperatures[m, "cold"][1]
        < cfg["min_warm_cold_separation_c"]
        for m in ("A", "B")
    ):
        return dict(
            status="unresolved", reason="warm/cold separation unresolved", blocks=blocks
        )
    states = {r["status"] for r in blocks.values()}
    return dict(
        status=(
            "below target"
            if "below target" in states
            else "meets target" if states == {"meets target"} else "unresolved"
        ),
        blocks=blocks,
        identity={k: observed[0][k] for k in IDS},
        error_budget=cfg,
    )


CHECK_KEY = ("remount", "thermal", "epoch", "master", "position")


def head_template():
    rows = []
    for mount, temp in BLOCKS:
        for epoch, mode in product(("before", "after"), ("common", "rotor-only")):
            for position, (x, y) in zip(
                ("zero", "+X", "-X", "+Y", "-Y"),
                ((0, 0), (100, 0), (-100, 0), (0, 100), (0, -100)),
                strict=True,
            ):
                target = (x, y, x, y) if mode == "common" else (x, y, 0, 0)
                rows.append(
                    dict(
                        remount=mount,
                        thermal=temp,
                        epoch=epoch,
                        master=mode,
                        position=position,
                        **dict(
                            zip(("nominal_" + k for k in ANGLES), target, strict=True)
                        ),
                        **dict.fromkeys(
                            (
                                *IDS,
                                "master_id",
                                "acquired_s",
                                "housing_temp_c",
                                "reference_error_urad",
                                *("ref_" + k for k in ANGLES),
                                *ANGLES,
                            ),
                            "",
                        ),
                    )
                )
    return rows


def qualified_reduce(rows, cfg, checks):
    load_result = reduce(rows, cfg)

    def keys(r):
        return tuple(r[k] for k in CHECK_KEY)

    plan = head_template()
    indexed = {keys(r): r for r in checks}
    if len(indexed) != len(checks) or set(indexed) != {keys(r) for r in plan}:
        raise ValueError("incomplete or duplicate reference-head checks")
    for mount, thermal in BLOCKS:
        loads = sorted(
            (r for r in rows if (r["remount"], r["thermal"]) == (mount, thermal)),
            key=lambda r: (r["ray"], int(r["step"])),
        )
        probes = [
            indexed[keys(p)]
            for p in plan
            if (p["remount"], p["thermal"]) == (mount, thermal)
        ]
        cycles = [[r for r in loads if r["ray"] == ray] for ray in RAYS]
        cycles.extend(
            [r for r in probes if (r["epoch"], r["master"]) == pair]
            for pair in product(("before", "after"), ("common", "rotor-only"))
        )
        times = [float(r["acquired_s"]) for r in loads + probes]
        if (
            not np.isfinite(times).all()
            or len(set(times)) != len(times)
            or any(
                np.any(np.diff([float(r["acquired_s"]) for r in cycle]) <= 0)
                for cycle in cycles
            )
        ):
            raise ValueError(
                "duplicate or out-of-order acquisition times within measurement cycle"
            )
        start, end = min(float(r["acquired_s"]) for r in loads), max(
            float(r["acquired_s"]) for r in loads
        )
        if any(
            (
                float(r["acquired_s"]) >= start
                if r["epoch"] == "before"
                else float(r["acquired_s"]) <= end
            )
            for r in probes
        ):
            raise ValueError("reference checks must bracket the load readings")
        temperatures = [float(r["housing_temp_c"]) for r in loads + probes]
        if (
            not np.isfinite(temperatures).all()
            or np.ptp(temperatures) + 2 * cfg["temperature_error_c"]
            > cfg["max_block_temperature_span_c"]
        ):
            return dict(
                status="unresolved",
                reason="reference and loaded measurements not at the same thermal condition",
            )
    same_identity = {tuple(str(r[k]).strip() for k in IDS) for r in rows}
    master_ids = {str(r["master_id"]).strip() for r in checks}
    if len(master_ids) != 1 or not all(master_ids):
        raise ValueError("one identified calibrated reference required")
    worst = 0
    for nominal in plan:
        key = keys(nominal)
        r = indexed[key]
        if tuple(str(r[k]).strip() for k in IDS) not in same_identity:
            raise ValueError("reference check identity differs from the load readings")
        ref = np.array([float(r["ref_" + k]) for k in ANGLES])
        head = np.array([float(r[k]) for k in ANGLES])
        uncertainty = float(r["reference_error_urad"])
        if not np.isfinite([*ref, *head, uncertainty]).all() or uncertainty <= 0:
            raise ValueError("missing reference readings or uncertainty")
        if nominal["position"] == "zero":
            base_ref, base_head, base_uncertainty = ref, head, uncertainty
            continue
        actual = ref - base_ref
        due = uncertainty + base_uncertainty
        target = np.array([nominal["nominal_" + k] for k in ANGLES])
        # Verify the reference really exercised both axes and commanded common
        # and relative tilt. A flat reference plus flat heads is insufficient.
        if np.max(np.abs(actual - target)) + due > 5:
            return dict(
                status="unresolved", reason=f"{key} missing reference excursion"
            )
        deviation = float(np.max(np.abs((head - base_head) - actual)))
        worst = max(worst, deviation)
        if deviation > 2 * cfg["angle_channel_error_urad"] + due:
            return dict(
                status="unresolved",
                reason=f"{key} reference and observed angle disagree",
            )
    return dict(
        **load_result,
        reference_checks=len(plan),
        maximum_head_disagreement_urad=worst,
        master_id=next(iter(master_ids)),
    )


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    gen = modes.add_parser("template")
    gen.add_argument("destination", type=Path)
    calc = modes.add_parser("reduce")
    calc.add_argument("sheet", type=Path)
    calc.add_argument("budget", type=Path)
    calc.add_argument("head_checks", type=Path)
    a = parser.parse_args()
    if a.mode == "template":
        a.destination.mkdir(exist_ok=True, parents=True)
        sheet = a.destination / "readings.csv"
        if any(
            (a.destination / n).exists()
            for n in ("readings.csv", "head-checks.csv", "budget.json")
        ):
            parser.error("choose an unused worksheet destination")
        save(sheet, template())
        save(a.destination / "head-checks.csv", head_template())
        write_json(a.destination / "budget.json", DEFAULT)
    else:
        result = qualified_reduce(
            read(a.sheet), json.loads(a.budget.read_text()), read(a.head_checks)
        )
        result["head_checks_sha256"] = hashlib.sha256(
            a.head_checks.read_bytes()
        ).hexdigest()
        result["source_sha256"] = hashlib.sha256(a.sheet.read_bytes()).hexdigest()
        result["budget_sha256"] = hashlib.sha256(a.budget.read_bytes()).hexdigest()
        result["witness_file_sha256"] = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
        result["provisional_target_nm_rad"] = 125000
        result["scope"] = (
            "stationary differential tilt, stated preload, rotor angle and recorded conditions"
        )
        print(json.dumps(result, indent=2, allow_nan=False))
