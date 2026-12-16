"""Resolve simultaneous tool and mounting loads, including friction at each clamped position."""

import json
import numpy as np

from joint_mount_chd_foundation_dynamics import FOLDER, GROUP, groups, reactions
from joint_mount_chd_layout import digest

FORCE = 10.0
COUPLE = 0.004
FRICTION = (0.10, 0.20, 0.30)
DIRECTIONS = 64


def demand(points, plane, w, flange, axis, pos, moment_allowance, mu, sign=1.0):
    """Envelope for axial, lateral or combined clamp demand at a single bolt.

    mu=None maximizes signed axial load. mu=0 maximizes shear magnitude. A positive
    mu maximizes axial uplift plus lateral force divided by friction coefficient.
    """
    n = len(points)
    x, y = points.T
    p_inv = np.linalg.pinv(np.array([np.ones(n), y, -x]))
    height, extra = plane
    force = w[:, :3] + extra[:3]
    moment = w[:, 3:] + extra[3:] - np.cross([0, 0, height], force)
    nodal_axial = np.column_stack([force[:, 2], moment[:, :2]]) @ p_inv[pos]
    tangent = np.array([-y[pos], x[pos]]) / np.sum(x * x + y * y)
    b = force[:, :2] / n + moment[:, 2, None] * tangent
    alpha = 0 if mu == 0 else sign
    beta = 0 if mu is None else 1.0 if mu == 0 else 1 / mu
    c = alpha * np.r_[p_inv[pos, 1:], 0.0]
    base = alpha * nodal_axial
    # The moment due to motor centroid uncertainty is in the horizontal plane.
    cg = moment_allowance * np.linalg.norm(c)
    angles = np.arange(DIRECTIONS) * 2 * np.pi / DIRECTIONS
    unit = np.column_stack([np.cos(angles), np.sin(angles)])
    best = -np.inf
    upper = -np.inf
    witness = {}
    for offset in (0.025, 0.050):
        p = flange + axis * offset - [0, 0, height]
        af = np.cross(c, p) + [0, 0, alpha / n]
        if beta == 0:
            candidates = (
                base
                + FORCE * np.linalg.norm(af, axis=1)
                + COUPLE * np.linalg.norm(c)
                + cg
            )
            i = int(candidates.argmax())
            if candidates[i] > best:
                best = upper = float(candidates[i])
                witness = dict(
                    indices=i, offset=offset, force_coeff=af[i], moment_coeff=c
                )
            continue
        # A fast, conservative bound discards states which cannot win.
        rough = (
            base
            + beta * np.linalg.norm(b, axis=1)
            + FORCE
            * (
                np.linalg.norm(af, axis=1)
                + beta
                * (1 / n + np.linalg.norm(tangent) * np.linalg.norm(p[:, :2], axis=1))
            )
            + COUPLE * (np.linalg.norm(c) + beta * np.linalg.norm(tangent))
            + cg
        )

        def evaluate(ids, scale, save):
            nonlocal best, upper, witness
            u = unit * scale
            t = beta * (u @ tangent)
            fx = af[ids, 0, None] + beta * u[:, 0] / n - p[ids, 1, None] * t
            fy = af[ids, 1, None] + beta * u[:, 1] / n + p[ids, 0, None] * t
            norm = np.sqrt(fx * fx + fy * fy + af[ids, 2, None] ** 2)
            support = (
                base[ids, None]
                + beta * (b[ids] @ u.T)
                + FORCE * norm
                + COUPLE * np.sqrt(c @ c + t * t)
                + cg
            )
            ix, j = np.unravel_index(support.argmax(), support.shape)
            value = float(support[ix, j])
            if save and value > best:
                best = value
                i = int(ids[ix])
                witness = dict(
                    indices=i,
                    offset=offset,
                    force_coeff=np.array([fx[ix, j], fy[ix, j], af[i, 2]]),
                    moment_coeff=c + [0, 0, t[j]],
                )
            elif not save:
                upper = max(upper, value)

        evaluate([int(rough.argmax())], 1, True)
        # The inscribed polygon supplies attainable direction bounds. The
        # circumscribed polygon encloses the unit disk. Its convex support
        # function reaches its maximum at one of its vertices.
        active = np.flatnonzero(rough >= best - 1e-10)
        for batch in np.array_split(active, max(1, int(np.ceil(len(active) / 512)))):
            if len(batch):
                evaluate(batch, 1, True)
                evaluate(batch, 1 / np.cos(np.pi / DIRECTIONS), False)
    i = witness["indices"]

    def unit_vec(v):
        return v / max(np.linalg.norm(v), 1e-16)

    f = FORCE * unit_vec(witness["force_coeff"])
    m = COUPLE * unit_vec(witness["moment_coeff"])
    uncertain = moment_allowance * unit_vec(c)
    at = flange[i] + witness["offset"] * axis[i]
    actual = w[i] + np.r_[f, np.cross(at, f) + m + uncertain]
    axial, shear = reactions((points, height, extra), actual[None, :])
    value = alpha * axial[0, pos] + beta * shear[0, pos]
    assert best - 1e-7 <= value <= upper + 1e-7
    return dict(
        lower_n=float(value),
        upper_n=float(max(upper, value)),
        trace_index=i,
        position=pos,
        offset_mm=witness["offset"] * 1000,
        force_n=f.tolist(),
        couple_nm=m.tolist(),
        cg_bend_nm=uncertain.tolist(),
        axial_n=float(axial[0, pos]),
        shear_n=float(shear[0, pos]),
    )


def run():
    path = FOLDER / "dynamic-reactions.json"
    study = json.loads(path.read_bytes())
    trace = FOLDER / "motion-load-traces.npz"
    assert digest(trace) == study["trace_sha256"]
    static = json.loads((FOLDER / "static-reactions.json").read_bytes())
    margin = static["four_motor_cg_moment_allowance_nm"]
    with np.load(trace) as f:
        w = f["body_reaction"]
        flange = f["flange_m"]
        axis = f["tool_axis"]
        tool = f["external_at_root"]
        v = f["v_rad_s"]
        a = f["a_rad_s2"]
    # Sensitivity to a single coaxial equivalent high-speed rotor at each joint.
    # Each axis's turn rate is bounded by the sum of upstream joint speeds.
    upstream = np.cumsum(abs(v), axis=1) - abs(v)
    rotor = 0.20 / 100 * np.sum(abs(a) + abs(v) * upstream, axis=1)
    states = study["records"]
    lookup = np.repeat(np.arange(len(states)), [r["samples"] for r in states])
    assert len(w) == len(lookup)
    summary = {}
    for mode in ("recorded motion", "powered stop"):
        ids = np.flatnonzero(np.array([r["model"] == mode for r in states])[lookup])
        block = {}
        for name, (xy, z, extra) in zip(GROUP, groups(), strict=True):
            actual_ax, actual_shear = reactions((xy, z, extra), w[ids] + tool[ids])
            rows = {}
            for key, mu, sign in [
                ("uplift", None, 1),
                ("compression", None, -1),
                ("shear", 0, 1),
            ] + [(f"preload_mu_{m:.2f}", m, 1) for m in FRICTION]:
                bounds = [
                    demand(
                        xy,
                        (z, extra),
                        w[ids],
                        flange[ids],
                        axis[ids],
                        j,
                        margin,
                        mu,
                        sign,
                    )
                    for j in range(len(xy))
                ]
                best = max(bounds, key=lambda r: r["lower_n"]).copy()
                best["upper_n"] = max(r["upper_n"] for r in bounds)
                best["interval_width_n"] = best["upper_n"] - best["lower_n"]
                i = int(ids[best.pop("trace_index")])
                r = states[lookup[i]]
                best.update(phase=r["phase"], local_tick=i - r["offset"], **r["case"])
                actual = (
                    actual_shear
                    if mu == 0
                    else sign * actual_ax
                    if mu is None
                    else actual_ax + actual_shear / mu
                )
                best["recorded_wrench_peak_n"] = float(actual.max())
                rows[key] = best
            for m in FRICTION:
                # A compressed pad may take less than all of a negative axial
                # reaction as extra clamp. Give it no credit for compression.
                combined = rows[f"preload_mu_{m:.2f}"]
                shear_only = rows["shear"]
                if shear_only["lower_n"] / m > combined["lower_n"]:
                    combined.update(
                        {
                            k: v
                            for k, v in shear_only.items()
                            if k
                            not in (
                                "lower_n",
                                "upper_n",
                                "recorded_wrench_peak_n",
                                "interval_width_n",
                            )
                        }
                    )
                combined["lower_n"] = max(
                    combined["lower_n"], shear_only["lower_n"] / m
                )
                combined["upper_n"] = max(
                    combined["upper_n"], shear_only["upper_n"] / m
                )
                combined["interval_width_n"] = combined["upper_n"] - combined["lower_n"]
                combined["recorded_wrench_peak_n"] = max(
                    combined["recorded_wrench_peak_n"],
                    shear_only["recorded_wrench_peak_n"] / m,
                )
            block[name] = rows
        summary[mode] = dict(
            groups=block, high_speed_rotor_torque_sensitivity_nm=float(rotor[ids].max())
        )
        print(
            mode,
            [
                (
                    name,
                    round(r["shear"]["upper_n"], 2),
                    round(r["preload_mu_0.20"]["upper_n"], 2),
                )
                for name, r in block.items()
            ],
            flush=True,
        )
    result = dict(
        dynamic_sha256=digest(path),
        trace_sha256=digest(trace),
        static_sha256=digest(FOLDER / "static-reactions.json"),
        direction_count=DIRECTIONS,
        tool_force_n=FORCE,
        free_couple_nm=COUPLE,
        gravity_cg_allowance_nm=margin,
        summary=summary,
    )
    (FOLDER / "dynamic-grip.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    run()
