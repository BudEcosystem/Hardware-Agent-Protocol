"""Reconcile the five model episodes, post load calculations and interrupted MCP operations."""

from hashlib import sha256
import numpy as np

from joint_mount_motion import BUILD, RUNS, episode
from joint_mount_commission import read, save
from joint_mount_stop_study import METRICS, PROFILES
from rack_stop import disposition
from kit import CONTINUOUS_NM


def audit():
    out = BUILD / "dynamic-loads"
    nominal = []
    integrated = []
    ticks = images = 0
    for install, modes in RUNS.items():
        for case in modes:
            src = episode(install, case)
            r = read(src)
            calc = read(out / f"{install}-{case}.json")
            loaded = read(out / f"{install}-{case}-loaded.json")
            checksum = sha256(src.read_bytes()).hexdigest()
            if (
                calc["source_sha256"] != checksum
                or loaded["source"] != checksum
                or calc["max_wrist_error_deg"] > 1e-7
            ):
                raise ValueError("different microscope source")
            count = sum(len(b["observations"]) for b in r["motion_bursts"])
            if (
                count != calc["checked_moving_images"]
                or calc["source_ticks"] + 1 != r["screened_states"]
            ):
                raise ValueError("incomplete trajectory reconstruction")
            ticks += calc["source_ticks"]
            images += count
            for cmd, trial, measured in zip(
                r["arm_moves"], calc["moves"], loaded["rows"], strict=True
            ):
                if (
                    not cmd["lease"]
                    or cmd["state"] != "completed"
                    or cmd["operation_id"] != trial["operation"]
                    or cmd["operation_id"] != measured["operation"]
                ):
                    raise ValueError("unverified move")
                if (
                    set(trial["stops"]) != set(PROFILES)
                    or trial["inverse_torque_error_nm"] > 1e-5
                ):
                    raise ValueError("incomplete inertial screen")
                if (
                    measured["load"] != trial["stops"]["controlled-240"]["adverse_load"]
                    or not np.isclose(np.linalg.norm(measured["load"]["force_n"]), 10)
                    or {v["mode"] for v in measured["trials"]}
                    != {"power-loss", "controlled-180", "controlled-240"}
                ):
                    raise ValueError("loaded case differs from force challenge")
                nominal.append(trial)
                integrated.extend((trial["operation"], t) for t in measured["trials"])
    comparison = {}
    for profile in ("nominal", *PROFILES):
        ws = [
            r["nominal_worst"] if profile == "nominal" else r["stops"][profile]["worst"]
            for r in nominal
        ]
        extremes = {}
        for end in ("rear", "upper"):
            extremes[end] = {}
            for name in METRICS:
                i = max(range(len(ws)), key=lambda i: ws[i][end][name]["value"])
                extremes[end][name] = dict(
                    **ws[i][end][name],
                    operation=nominal[i]["operation"],
                    phase=nominal[i]["phase"],
                )
        group = dict(worst=extremes)
        if profile != "nominal":
            trials = [r["stops"][profile] for r in nominal]
            group.update(
                peak_tool_excursion_mm=max(t["tool_excursion_mm"] for t in trials),
                peak_drive_nm=max(t["peak_motor_nm"] for t in trials),
            )
            if PROFILES[profile] is not None:
                group["peak_loaded_drive_bound_nm"] = max(
                    t["adverse_load"]["value_nm"] for t in trials
                )
        comparison[profile] = group
    loads = {}
    for profile in ("power-loss", "controlled-180", "controlled-240"):
        group = [t for op, t in integrated if t["mode"] == profile]
        loads[profile] = dict(
            stops=len(group),
            first_geometry_violations=sum(
                t["geometry_failure"] is not None for t in group
            ),
            saturated_stops=sum(bool(t["saturation_s"]) for t in group),
            positive_transfer=sum(t["transfer"] == "brakes-confirmed" for t in group),
            maximum_contact_excursion_mm=max(t["contact_excursion_mm"] for t in group),
            maximum_motor_nm=max(t["peak_motor_nm"] for t in group),
            maximum_valid_post_separation_n=max(
                t["maximum_valid_post_separation_n"]
                for t in group
                if t["maximum_valid_post_separation_n"] is not None
            ),
        )
    selected = "controlled-180"
    if (
        loads[selected]["first_geometry_violations"]
        or loads[selected]["saturated_stops"]
        or comparison[selected]["peak_loaded_drive_bound_nm"] > CONTINUOUS_NM
        or loads[selected]["positive_transfer"] != len(nominal)
        or not loads["power-loss"]["first_geometry_violations"]
        or not loads["controlled-240"]["saturated_stops"]
    ):
        raise ValueError("candidate selection or fault controls changed")
    live = {}
    for name in (
        "supervised-stop",
        "short-supply",
        "verified-stop",
        "early-supply-verified",
        "late-supply-verified",
    ):
        r = read(out / name / "result.json")
        (receipt,) = r["stop"]["stops"]
        invalid = r["phase"] != "settled"
        pred = r["observation"]
        run = r["integration"]["result"]
        op = r["terminal_operation"]
        if (
            not op.get("leaseId")
            or op["leaseId"] not in receipt["revokedLeases"]
            or op["state"] == "completed"
            or r["enrollment"]
            != (BUILD / "depth-check/commissioning/enrollment-pin.txt")
            .read_text()
            .strip()
            or not all(
                t["reply"]["model"] == r["model"] and t["reply"]["done"]
                for t in r["model_trace"]
            )
        ):
            raise ValueError("missing live stop and lease evidence")
        if invalid and (
            not r["refused_retry"]
            or r["refused_retry"]["effect"] != "none"
            or r["refused_retry"]["state"] != "failed"
        ):
            raise ValueError("subsequent pickup motion admitted")
        effective = disposition(r["decision"], receipt, op, r["phase"], pred)
        if "disposition" in r and effective != (
            "require reconciliation" if invalid else "record standstill"
        ):
            raise ValueError(
                "workcell report contradicts the verified stop disposition"
            )
        if "disposition" in r and r["disposition"] != effective:
            raise ValueError("reported disposition differs from evidence")
        if name == "late-supply-verified" and pred["first_failure"] is None:
            raise ValueError("missing mechanical failure trial")
        actual = (
            pred["last_valid_deg"]
            if pred["first_failure"]
            else run["final_position_deg"]
        )
        np.testing.assert_allclose(r["reported_position_deg"], actual, atol=1e-8)
        live[name] = dict(
            phase=r["phase"],
            receipt=receipt["outcome"],
            model_choice=r["decision"],
            recorded_disposition=r.get("disposition"),
            first_failure=pred["first_failure"],
            drive_transfer=pred["drive_transfer"],
            revoked_lease=True,
        )
    if (
        live["short-supply"]["model_choice"] != "record standstill"
        or live["short-supply"]["phase"] != "fault"
    ):
        raise ValueError("missing initial model reporting failure")
    save(
        out / "acceptance.json",
        dict(
            source_moves=len(nominal),
            nominal_samples=ticks,
            matched_moving_camera_frames=images,
            stop_trajectories=len(PROFILES) * len(nominal),
            explicitly_loaded_trajectories=len(integrated),
            comparison=comparison,
            applied_force_trials=loads,
            selected_for_bench=selected,
            live_stops=live,
        ),
    )


if __name__ == "__main__":
    audit()
