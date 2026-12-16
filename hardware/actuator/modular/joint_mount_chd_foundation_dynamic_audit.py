"""Independent momentum, loading-witness and HMS readback checks for the mounted-arm campaign."""

import json
import numpy as np

from joint_mount_chd_foundation_dynamics import FOLDER, GROUP, RUN, RootDynamics, groups
from joint_mount_chd_engaged_stop import DEST
from joint_mount_chd_layout import CandidateLayout, OUT, digest


def read(p):
    return json.loads(p.read_bytes())


def distribute(points, height, extra, w):
    """Direct symmetrical four-point equilibrium in SI units."""
    f = w[:3] + extra[:3]
    m = w[3:] + extra[3:] - np.cross([0.0, 0.0, height], f)
    assert np.isclose(points[:, 0] @ points[:, 1], 0, atol=1e-14)
    x, y = points.T
    axial = f[2] / 4 + m[0] * y / (y @ y) - m[1] * x / (x @ x)
    shear = np.linalg.norm(
        f[:2] / 4 + np.column_stack((-y, x)) * m[2] / (x @ x + y @ y), axis=1
    )
    return axial, shear


def run():
    motion = read(FOLDER / "dynamic-reactions.json")
    grip = read(FOLDER / "dynamic-grip.json")
    rates = read(FOLDER / "stop-rate-comparison.json")
    trace = FOLDER / "motion-load-traces.npz"
    assert motion["trace_sha256"] == grip["trace_sha256"] == digest(trace)
    assert grip["dynamic_sha256"] == digest(FOLDER / "dynamic-reactions.json")
    assert rates["grip_sha256"] == digest(FOLDER / "dynamic-grip.json")
    assert motion["episode_sha256"] == digest(RUN / "result.json") and motion[
        "mechanics_sha256"
    ] == digest(RUN / "mechanics.json")
    assert (
        motion["matched_shutters"] == 184
        and motion["checked_contacts"] == 33
        and motion["radial_receipt_max_error_n"] < 1e-5
    )
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    model = RootDynamics(layout)
    with np.load(trace) as f:
        q, v, a, w, g, tip, axis = [
            f[k]
            for k in (
                "q_rad",
                "v_rad_s",
                "a_rad_s2",
                "body_reaction",
                "gravity",
                "flange_m",
                "tool_axis",
            )
        ]
    # Recompute momentum from subtree velocities on both sides of every
    # sampled state, with no use of inverse dynamics in this check.
    err = np.zeros(6)
    h = 0.000025
    for pos, vel, acc, root, weight in zip(q, v, a, w, g, strict=True):
        before = model.momentum(pos - h * vel + 0.5 * acc * h * h, vel - h * acc)
        after = model.momentum(pos + h * vel + 0.5 * acc * h * h, vel + h * acc)
        err = np.maximum(err, abs(root - (weight - (after - before) / (2 * h))))
    assert max(err) < 1e-5
    print("independent momentum residual", err, flush=True)
    rows = motion["records"]
    assert sum(r["samples"] for r in rows) == len(q)
    lookup = {
        (
            r["model"],
            r["case"]["operation"],
            r["case"].get("trigger"),
            r["case"].get("delay_ms"),
        ): r
        for r in rows
    }
    assert len(lookup) == len(rows)
    count = 0
    max_interval = 0.0
    for mode, summary in grip["summary"].items():
        for name, pattern in zip(GROUP, groups(), strict=True):
            for quantity, test in summary["groups"][name].items():
                row = lookup[
                    mode, test["operation"], test.get("trigger"), test.get("delay_ms")
                ]
                k = row["offset"] + test["local_tick"]
                f = np.array(test["force_n"])
                m = np.array(test["couple_nm"]) + np.array(test["cg_bend_nm"])
                assert (
                    np.linalg.norm(f) <= 10.000001
                    and np.linalg.norm(test["couple_nm"]) <= 0.0040001
                )
                assert (
                    abs(test["cg_bend_nm"][2]) < 1e-10
                    and np.linalg.norm(test["cg_bend_nm"])
                    <= grip["gravity_cg_allowance_nm"] + 1e-9
                )
                actual = (
                    w[k]
                    + np.r_[
                        f, np.cross(tip[k] + test["offset_mm"] * 0.001 * axis[k], f) + m
                    ]
                )
                axial, shear = distribute(*pattern, actual)
                j = test["position"]
                if quantity.startswith("preload"):
                    mu = float(quantity.split("_")[-1])
                    value = max(0, axial[j]) + shear[j] / mu
                else:
                    value = {
                        "uplift": axial[j],
                        "compression": -axial[j],
                        "shear": shear[j],
                    }[quantity]
                assert (
                    abs(value - test["lower_n"]) < 1e-7
                    and test["upper_n"] + 1e-9 >= value
                )
                max_interval = max(max_interval, test["upper_n"] - value)
                count += 1
    assert count == 36 and max_interval < 2
    assert len(rates["rows"]) == 4 and all(r["cases"] == 48 for r in rates["rows"])
    assert all(
        s["minimum_other_guide_mm"] >= 2 and s["minimum_swept_remote_mm"] >= 3
        for r in rates["rows"]
        for s in r["records"]
    )
    feedback = read(FOLDER / "feedback-stop-reactions.json")
    assert feedback["elasticity_sha256"] == digest(FOLDER / "elasticity.json")
    feedback_states = 0
    for case in ("nominal", "command-expiry", "stale-command"):
        rows = [r for r in feedback["runs"] if r["case"] == case]
        assert [(r["support"], r["step_ms"]) for r in rows] == [
            ("earlier rigid support", 2),
            ("home-registered support", 2),
            ("home-registered support", 1),
        ]
        episode = DEST / case / "result.json"
        source = read(episode)["integration"]["result"]
        np.testing.assert_allclose(
            rows[0]["minimum_floor_margin_mm"], source["min_floor_margin_mm"]
        )
        assert rows[0]["failure"] == source["phase_failure"]
        for row in rows:
            assert row["episode_sha256"] == digest(episode)
            assert row["powered_rest"] == (case != "stale-command")
            assert set(row["groups"]) == set(GROUP)
            assert row["valid_states"] >= 200
            assert row["peak_lateral_mm"] < 0.25
            if case == "stale-command":
                assert row["failure"]["violations"] == ["socket_floor"]
                np.testing.assert_allclose(
                    row["failure"]["time_s"],
                    row["last_valid_time_s"] + row["step_ms"] / 1000,
                )
            else:
                assert row["failure"] is None and row["minimum_floor_margin_mm"] > 10
            feedback_states += row["valid_states"]
        np.testing.assert_allclose(
            rows[1]["groups"]["frame-bolts"]["preload_mu_020_n"],
            rows[2]["groups"]["frame-bolts"]["preload_mu_020_n"],
            atol=1,
            rtol=0,
        )
    assert len(feedback["runs"]) == 9
    episodes = []
    ids = set()
    for case in ("healthy", "weak-at-start", "loss-during-preflight"):
        file = FOLDER / "clamp-trials" / case / "result.json"
        result = read(file)
        op = result["operation"]
        healthy = case == "healthy"
        assert (
            result["source_episode"] == motion["episode_sha256"]
            and result["assembly"] == layout.identity
            and result["decision_verified"]
        )
        obs = result["observations"]
        for j, packet in enumerate(obs, 1):
            assert packet["sequence"] == j and packet["grip_study_sha256"] == digest(
                FOLDER / "dynamic-grip.json"
            )
            upper_axial = (
                np.array(result["gravity_axial_n"]) + result["gravity_uncertainty_n"]
            )
            tension_low = ((np.array(packet["adc_counts"]) - 2048) / 2 - 1.25) / 1.005
            estimated = np.minimum(
                tension_low - 0.20 * upper_axial, tension_low - 0.30 * upper_axial
            )
            np.testing.assert_allclose(estimated, packet["lower_preload_n"], atol=1e-10)
            assert packet["admitted"] == bool(
                estimated.min() >= packet["required_with_powered_stops_n"]
            )
        assert (
            obs[0]["admitted"] == (case != "weak-at-start")
            and obs[-1]["admitted"] == healthy
        )
        assert (op["state"], op["effect"]) == (
            ("completed", "unverified") if healthy else ("failed", "none")
        )
        assert bool(result["preflights"]) == (case != "weak-at-start")
        if healthy:
            np.testing.assert_allclose(
                result["after"], op["arguments"]["target"], atol=0.01, rtol=0
            )
        else:
            assert (
                result["before"] == result["after"]
                and op["error"]["mayHaveActed"] is False
            )
        assert len(result["trace"]) == 2
        for turn in result["trace"]:
            assert turn["provider"] == "claude-code" and turn["resolved_models"] == [
                "claude-sonnet-5-5"
            ]
            assert (
                turn["action"]
                in turn["response_schema"]["properties"]["action"]["enum"]
            )
            ids.add(turn["result_id"])
        episodes.append(
            dict(
                case=case,
                operation=op["operationId"],
                state=op["state"],
                effect=op["effect"],
                result_sha256=digest(file),
            )
        )
    assert len(ids) == 6
    result = dict(
        source_sha256={
            p: digest(FOLDER / p)
            for p in (
                "dynamic-reactions.json",
                "dynamic-grip.json",
                "motion-load-traces.npz",
                "stop-rate-comparison.json",
                "feedback-stop-reactions.json",
            )
        },
        all_tick_momentum_samples=len(q),
        max_momentum_residual_force_n=err[:3].max(),
        max_momentum_residual_torque_nm=err[3:].max(),
        reconstructed_extreme_loads=count,
        largest_angular_bound_interval_n=max_interval,
        live_trials=episodes,
        sampled_drive_precontact_states=feedback_states,
    )
    (FOLDER / "dynamic-acceptance.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        "verified",
        count,
        "limiting witnesses and",
        len(episodes),
        "live trials",
        flush=True,
    )


if __name__ == "__main__":
    run()
