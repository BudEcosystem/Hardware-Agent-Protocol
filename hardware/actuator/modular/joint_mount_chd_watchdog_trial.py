"""Apply independently timed watchdog outputs to the mounted CHD microscope pickup."""

from math import ceil
import json
from pathlib import Path
import numpy as np

from joint_mount_chd_commission import COMM, MESH
from joint_mount_chd_engaged_stop import DEST, FOLDER
from joint_mount_chd_foundation_dynamics import FOLDER as FOUNDATION
from joint_mount_chd_foundation_registration import HomeRegistration
from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_stop_feedback import powered_run
from joint_mount_chd_trial import candidate_rack, foundation_matrices

WD = DEST / "independent-watchdog/registered"
LIVE = {"receiver-stall": 2, "common-clock-stall": 12, "timer-omitted": 11}


def settings(number, *, initial=False):
    folder = WD.parent if initial else WD
    source = (
        folder / "initial-source"
        if initial
        else Path(__file__).resolve().parent / "workcell/fieldbus/chd_watchdog"
    )
    ev = folder / "logic-trials.json"
    evidence = json.loads(ev.read_bytes())
    for n, h in evidence["source_sha256"].items():
        assert digest(source / n) == h
    assert digest(folder / "watchdog.bin") == evidence["bitstream_sha256"]
    runs = [
        r for r in evidence["trials"] if r["scenario"] == number and r["model"] == "rtl"
    ]
    assert len(runs) == (3 if initial else 5)
    if number == 11:
        # Without an independent electrical expiry the host remains the only
        # stop source in this fault. Use the previously measured suspended host.
        host = DEST / "host-receiver.json"
        bound = max(
            r["elapsed_ms"]
            for r in json.loads(host.read_bytes())["runs"]
            if r["case"] == "receiver suspended"
        )
        extra = dict(fallback_host_sha256=digest(host))
    else:
        bound = max(r["last_witness_to_stop_ms"] for r in runs)
        extra = {}
    return dict(
        local_expiry_ms=None,
        stop_delay_ms=4 * ceil(bound / 4),
        scenario=number,
        measured_or_simulated_bound_ms=bound,
        logic_sha256=digest(ev),
        **extra,
    )


def run():
    grid = json.loads((DEST / "delay-window.json").read_bytes())
    end = json.loads((DEST / "loaded-endpoints.json").read_bytes())
    trace = FOUNDATION / "motion-load-traces.npz"
    assert end["source_trace_sha256"] == grid["traces_sha256"] == digest(trace)
    with np.load(trace) as f:
        q, v = f["q_rad"], f["v_rad_s"]
    motion = json.loads((FOUNDATION / "dynamic-reactions.json").read_bytes())
    layout = CandidateLayout.read(FOLDER / "layout.json")
    arm = candidate_rack(layout, MESH, COMM / "acquisition", [])(layout)
    mount = foundation_matrices()
    reg = HomeRegistration(layout, mount)
    trials = {n: settings(n) for n in (1, 2, 3, 4, 5, 6, 7, 8, 11, 12)}
    rows = []
    for control, loaded in zip(grid["cases"], end["cases"], strict=True):
        name = control["knob"]
        arm.arbor_roll[name] = control["arbor_deg"]
        (record,) = [
            r
            for r in motion["records"]
            if r["model"] == "recorded motion"
            and r["case"]["operation"] == control["operation"]
        ]
        triggers = {r["trigger"] for r in loaded["selected_drive_replays"]}
        for trigger in triggers:
            j = record["offset"] + trigger
            for delay in sorted({s["stop_delay_ms"] for s in trials.values()}):
                scenarios = [
                    n for n, s in trials.items() if s["stop_delay_ms"] == delay
                ]
                r = powered_run(
                    arm,
                    np.degrees(q[j]),
                    np.degrees(v[j]),
                    dict(knob=name, stop_delay_ms=delay, local_expiry_ms=None),
                    step_s=0.001,
                    foundation=mount,
                    registration=reg,
                )
                assert r["powered_rest"] == (11 not in scenarios)
                if r["phase_failure"]:
                    assert r["phase_failure"]["violations"] == ["socket_floor"]
                rows.append(
                    dict(
                        operation=control["operation"],
                        knob=name,
                        trigger=trigger,
                        scenarios=scenarios,
                        delay_ms=delay,
                        settled=r["powered_rest"],
                        failure=r["phase_failure"],
                        floor_mm=r["min_floor_margin_mm"],
                        lateral_mm=r["peak_lateral_mm"],
                        residual_nm=r["load_residual_nm"],
                    )
                )
        print(name, control["operation"], len(rows), flush=True)
    (WD / "plant-replay.json").write_text(
        json.dumps(
            dict(settings=trials, cases=rows, source_trace_sha256=digest(trace)),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
