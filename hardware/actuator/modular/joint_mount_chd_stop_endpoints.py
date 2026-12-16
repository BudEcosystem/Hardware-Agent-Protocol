"""Check loaded terminal socket clearance across every recorded insertion trigger."""

import json
import numpy as np

from joint_mount_chd_commission import COMM, MESH
from joint_mount_chd_engaged_stop import DEST, FOLDER, measure
from joint_mount_chd_foundation_dynamics import FOLDER as FOUNDATION, RUN
from joint_mount_chd_foundation_registration import HomeRegistration
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_precision import matrix
from joint_mount_chd_stop_feedback import powered_run
from joint_mount_chd_trial import candidate_rack, foundation_matrices
from kit import ROOT


def run():
    grid = json.loads((DEST / "delay-window.json").read_bytes())
    log = json.loads((FOUNDATION / "dynamic-reactions.json").read_bytes())
    trace = FOUNDATION / "motion-load-traces.npz"
    assert grid["traces_sha256"] == log["trace_sha256"] == digest(trace)
    with np.load(trace) as f:
        q, v = f["q_rad"], f["v_rad_s"]
    layout = CandidateLayout.read(FOLDER / "layout.json")
    parts = {p: matrix(OUT, p) for p in ("stator-carrier", "rotor-adapter")}
    fe = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    parts.update({k: np.array(v[-1]["compliance"]) for k, v in fe["parts"].items()})
    arm = candidate_rack(layout, MESH, COMM / "acquisition", [])(layout)
    mount = foundation_matrices()
    reg = HomeRegistration(layout, mount)
    cases = []
    for c in grid["cases"]:
        idx, name = c["operation"], c["knob"]
        arm.arbor_roll[name] = c["arbor_deg"]
        (row,) = [
            r
            for r in log["records"]
            if r["model"] == "recorded motion" and r["case"]["operation"] == idx
        ]
        t = slice(row["offset"], row["offset"] + row["samples"])
        pos, vel = q[t], v[t]
        # Same ideal 180 deg/s2 synchronized profile used to rank the rigid endpoints.
        braking_ms = (
            np.maximum(1, np.ceil(np.max(abs(vel), axis=1) / np.deg2rad(180) / 0.002))
            * 2
        )
        bounds = []
        for delay in [20, *range(276, 301, 4)]:
            end = pos + vel * (delay + 0.5 * braking_ms[:, None]) / 1000
            zero = np.zeros_like(end)
            # Once stationary, incremental inertial gearbox torque is zero.
            # The contact solver still includes tool load and compliance of all installed members.
            g = measure(
                layout,
                arm.stations[name],
                name,
                "insert",
                c["arbor_deg"],
                0,
                end,
                zero,
                zero,
                parts,
                slide_override=0,
                foundation=mount,
                registration=reg,
            )
            k = int(np.argmin(g["floor"]))
            bounds.append(
                dict(
                    delay_ms=delay,
                    min_floor_mm=float(g["floor"][k]),
                    trigger=k,
                    floor_crossings=int(np.sum(g["floor"] <= 0)),
                )
            )
        first = next(i for i, r in enumerate(bounds) if r["min_floor_mm"] <= 0)
        near = bounds[first - 1 : first + 1]
        assert near[1]["delay_ms"] - near[0]["delay_ms"] == 4
        matches = []
        for sample in near:
            k = sample["trigger"]
            for delay in (near[0]["delay_ms"], near[1]["delay_ms"]):
                if any(r["trigger"] == k and r["delay_ms"] == delay for r in matches):
                    continue
                print("refining", idx, k, delay, flush=True)
                r = powered_run(
                    arm,
                    np.degrees(pos[k]),
                    np.degrees(vel[k]),
                    dict(knob=name, local_expiry_ms=None, stop_delay_ms=delay),
                    step_s=0.001,
                    foundation=mount,
                    registration=reg,
                )
                matches.append(
                    dict(
                        trigger=k,
                        delay_ms=delay,
                        floor_mm=r["min_floor_margin_mm"],
                        settled=r["powered_rest"],
                        failure=r["phase_failure"],
                        residual_nm=r["load_residual_nm"],
                        iterations=r["load_iterations"],
                    )
                )
        cases.append(
            dict(
                operation=idx,
                knob=name,
                samples=len(pos),
                endpoints=bounds,
                selected_drive_replays=matches,
            )
        )
        print(idx, name, near, matches, flush=True)
    (DEST / "loaded-endpoints.json").write_text(
        json.dumps(
            dict(
                delay_window_sha256=digest(DEST / "delay-window.json"),
                source_trace_sha256=digest(trace),
                cases=cases,
            ),
            indent=2,
        )
        + "\n"
    )


def refine():
    endpoints = json.loads((DEST / "loaded-endpoints.json").read_bytes())
    grid = json.loads((DEST / "delay-window.json").read_bytes())
    trace = FOUNDATION / "motion-load-traces.npz"
    assert endpoints["delay_window_sha256"] == digest(DEST / "delay-window.json")
    assert endpoints["source_trace_sha256"] == digest(trace)
    log = json.loads((FOUNDATION / "dynamic-reactions.json").read_bytes())
    layout = CandidateLayout.read(FOLDER / "layout.json")
    arm = candidate_rack(layout, MESH, COMM / "acquisition", [])(layout)
    mount = foundation_matrices()
    reg = HomeRegistration(layout, mount)
    with np.load(trace) as f:
        q, v = f["q_rad"], f["v_rad_s"]
    results = []
    for case, original in zip(endpoints["cases"], grid["cases"], strict=True):
        name = case["knob"]
        assert case["operation"] == original["operation"]
        records = [
            r
            for r in log["records"]
            if r["model"] == "recorded motion"
            and r["case"]["operation"] == case["operation"]
        ]
        assert len(records) == 1
        arm.arbor_roll[name] = original["arbor_deg"]
        for k in sorted({r["trigger"] for r in case["selected_drive_replays"]}):
            j = records[0]["offset"] + k
            for delay in original["loaded_edge_ms"]:
                for dt in (0.001, 0.0005):
                    r = powered_run(
                        arm,
                        np.degrees(q[j]),
                        np.degrees(v[j]),
                        dict(knob=name, local_expiry_ms=None, stop_delay_ms=delay),
                        step_s=dt,
                        foundation=mount,
                        registration=reg,
                        residual_tolerance_nm=0.0001,
                    )
                    results.append(
                        dict(
                            operation=case["operation"],
                            knob=name,
                            trigger=k,
                            delay_ms=delay,
                            step_ms=1000 * dt,
                            settled=r["powered_rest"],
                            failure=r["phase_failure"],
                            floor_mm=r["min_floor_margin_mm"],
                            load_iterations=r["load_iterations"],
                            residual_nm=r["load_residual_nm"],
                        )
                    )
                    print(
                        case["operation"],
                        k,
                        delay,
                        dt,
                        r["powered_rest"],
                        r["min_floor_margin_mm"],
                        flush=True,
                    )
    (DEST / "loaded-refinement.json").write_text(
        json.dumps(
            dict(
                endpoints_sha256=digest(DEST / "loaded-endpoints.json"),
                tolerance_nm=0.0001,
                runs=results,
            ),
            indent=2,
        )
        + "\n"
    )


def verify_results():
    window = json.loads((DEST / "delay-window.json").read_bytes())
    sample = json.loads((DEST / "loaded-endpoints.json").read_bytes())
    fine = json.loads((DEST / "loaded-refinement.json").read_bytes())
    assert fine["endpoints_sha256"] == digest(DEST / "loaded-endpoints.json")
    assert sample["delay_window_sha256"] == digest(DEST / "delay-window.json")
    source = json.loads((RUN / "result.json").read_bytes())
    optics = json.loads((RUN / "replay.json").read_bytes())
    op_ids = [
        i for i, r in enumerate(source["arm_moves"]) if r["phase"].startswith("insert ")
    ]
    assert (
        op_ids
        == [r["operation"] for r in window["cases"]]
        == [r["operation"] for r in sample["cases"]]
    )
    assert window["episode_sha256"] == digest(RUN / "result.json")
    frames = {r["frame_id"] for r in optics["frames"]}
    assert (
        frames
        == set(source["transmission"]["exposure_dials"])
        == {f.stem for f in (RUN / "frames").glob("*.png")}
    )
    moving = set()
    for burst in source["motion_bursts"]:
        for shot in burst["observations"]:
            frame = shot["frame"]
            assert frame["sha256"] == digest(
                RUN / "frames" / (frame["frame_id"] + ".png")
            )
            moving.add(frame["frame_id"])
    assert len(moving) == optics["during_motion"] == 184 and len(frames) == 256
    counts = 0
    results = []
    for base, loaded in zip(window["cases"], sample["cases"], strict=True):
        assert base["sampled_triggers"] == loaded["samples"]
        endpoints = loaded["endpoints"]
        assert [r["delay_ms"] for r in endpoints] == [
            20,
            276,
            280,
            284,
            288,
            292,
            296,
            300,
        ]
        counts += len(endpoints) * loaded["samples"]
        assert endpoints[0]["floor_crossings"] == 0 and endpoints[0]["min_floor_mm"] > 0
        assert all(
            (r["min_floor_mm"] <= 0) == (r["floor_crossings"] > 0) for r in endpoints
        )
        selected = {r["trigger"] for r in loaded["selected_drive_replays"]}
        group = [r for r in fine["runs"] if r["operation"] == base["operation"]]
        keys = {(r["trigger"], r["delay_ms"], r["step_ms"]) for r in group}
        assert len(keys) == len(group) and keys == {
            (t, d, dt)
            for t in selected
            for d in base["loaded_edge_ms"]
            for dt in (0.5, 1)
        }
        for r in group:
            assert r["residual_nm"] < fine["tolerance_nm"]
            assert (r["failure"] is None) == r["settled"] == (r["floor_mm"] > 0)
            if r["failure"]:
                assert r["failure"]["violations"] == ["socket_floor"]
        for t in selected:
            for delay in base["loaded_edge_ms"]:
                items = [
                    r for r in group if r["trigger"] == t and r["delay_ms"] == delay
                ]
                results.append(
                    dict(
                        operation=base["operation"],
                        trigger=t,
                        delay_ms=delay,
                        same_result_at_both_steps=items[0]["settled"]
                        == items[1]["settled"],
                        powered_rest=[r["settled"] for r in items],
                    )
                )
    report = dict(
        rigid_endpoints=sum(
            len(r["rigid_delay_sweep"]) * r["sampled_triggers"] for r in window["cases"]
        ),
        loaded_endpoints=counts,
        refined_replays=len(fine["runs"]),
        classifications=results,
        source_frames=len(frames),
        source_moving_frames=len(moving),
        frame_replay_sha256=digest(RUN / "replay.json"),
        input_sha256={
            n: digest(DEST / n)
            for n in (
                "delay-window.json",
                "loaded-endpoints.json",
                "loaded-refinement.json",
                "relay-acceptance.json",
            )
        },
    )
    (DEST / "endpoint-acceptance.json").write_text(json.dumps(report, indent=2) + "\n")
    print("checked", counts, "loaded endpoints and", len(fine["runs"]), "refined stops")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refine", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        verify_results()
    elif args.refine:
        refine()
    else:
        run()
