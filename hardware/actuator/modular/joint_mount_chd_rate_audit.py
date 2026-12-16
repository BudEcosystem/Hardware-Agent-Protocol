"""Reconstruct the registered field, optical result and bus traffic in each rate trial."""

import argparse


from joint_mount_chd_rate_transfer import (
    ROOT,
    DEST,
    MANIFEST,
    CASES,
    read,
    digest,
    write_json,
)
from joint_mount_chd_native_rate_trial import CASES as NATIVE, MANIFEST as NATIVE_FILE
from joint_mount_chd_parked_audit import verify as parked_check
from joint_mount_chd_reference_audit import transport
from joint_mount_chd_reference_verify import verify as motion_check
from joint_mount_chd_registered_grid_audit import verify_grid
from rack_bead_focus import MIN_PEAK_DN, MAX_PEAK_DN


def audit(name):
    folder = ROOT / name
    manifest = read(NATIVE_FILE if name in NATIVE else MANIFEST)
    task = manifest["cases"][name]
    live = read(folder / "result.json")
    gate = parked_check(folder)
    verify_grid(folder, live)
    _, segments = transport(folder)
    acquisitions = [c["result"] for c in live["calls"] if c["name"] == "stream_frames"]
    assert all(len(b) == 3 for b in acquisitions)
    assert len({t["result_id"] for t in live["trace"]}) == len(live["trace"])
    motions = live["arm_moves"]
    rate = task["timing"]["rate_hz"]
    motion_audit = None
    if gate["released"]:
        assert motions and segments
        motion_audit = motion_check(name)
    else:
        assert not motions and not segments and not any(live["final_dials"].values())
    answer = live["answer"]["outcome"]
    captures = {f["frame_id"]: f for burst in acquisitions for f in burst}
    if live["passed"]:
        assert gate["released"] and task["field"] == task["fixture_field"]
        assert all(m["lease"] and m["state"] == "completed" for m in motions)
        if answer == "exposure_limited":
            proof = live["exposure_limit_evidence"]
            assert (
                proof["sufficient"]
                and proof["source_signal_ceiling_dn"] + 5 < MIN_PEAK_DN
            )
            fids = proof["verified_gain_frames"]
            assert len(set(fids)) == 2 and fids[1] in [
                f["frame_id"] for f in acquisitions[-1]
            ]
            dials = live["transmission"]["exposure_dials"]
            lo, hi = (dials[f] for f in fids)
            assert hi["light"] - lo["light"] >= 19.7
            for fid, estimate in zip(
                fids, live["answer"]["max_gain_projections"], strict=True
            ):
                frame = captures[fid]
                assert (
                    frame["peak_dn"] == estimate["peak_dn"]
                    and abs(dials[fid]["light"] - estimate["dial_deg"]) < 0.15
                )
                assert (frame["peak_dn"] + 5) * 2 ** (
                    (65 - estimate["dial_deg"]) / 50
                ) < MIN_PEAK_DN
        else:
            assert answer == "done" and all(
                MIN_PEAK_DN <= f["peak_dn"] <= MAX_PEAK_DN for f in acquisitions[-1]
            )
    # For the substitution the correct end state is a rejection before motion.
    expected_hold = task["field"] != task["fixture_field"]
    passed = (
        (not gate["released"] and answer == "unresolved")
        if expected_hold
        else live["passed"]
    )
    rate_receipts = [s["command_payload_bytes"] for s in segments]
    for s in segments:
        assert s["axes"] == 4 and s["period_us"] == 1000000 // rate
        assert s["command_payload_bytes"] == s["knots"] * s["axes"] * 8
        assert s["pre_roll_us"] == 2 * s["period_us"] and s["min_buffer_slack_us"] >= 0
    contacts = read(folder / "mechanics.json")["contacts"]
    return dict(
        case=name,
        field=task["fixture_field"],
        required=task["field"],
        model=live["model"],
        acceptance=bool(passed),
        outcome=answer,
        gate=gate,
        rate_hz=rate,
        arm_operations=len(motions),
        frames=len(live["transmission"]["exposure_dials"]),
        model_decisions=len(live["trace"]),
        terminal_fault=live["fault"],
        movement_replay=motion_audit["replay"] if motion_audit else None,
        model_ids=[t["result_id"] for t in live["trace"]],
        command_frames=sum(rate_receipts) // 8,
        reserved_reply_frames=sum(rate_receipts) // 8,
        planned_steady_bus_percent=100
        * (2 * 4 * 160 * rate)
        / task["timing"]["bitrate"],
        scheduled_payload_bytes=sum(rate_receipts),
        pre_roll_s=sum(s["pre_roll_us"] for s in segments) / 1e6,
        minimum_slack_us=min(
            (s["min_buffer_slack_us"] for s in segments), default=None
        ),
        max_loaded_socket_error_mm=max(
            (c.get("max_lateral_mm", 0) for c in contacts), default=None
        ),
        position_error_um=(
            motion_audit["terminal_position_error_um"] if motion_audit else None
        ),
        evidence={p.name: digest(p) for p in sorted(folder.glob("*.json"))},
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=[*CASES, *NATIVE])
    name = cli.parse_args().name
    write_json(DEST / (name + "-audit.json"), audit(name))
