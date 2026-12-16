"""Verify the four-drive circuit study and the proposed dispositions from live model/MCP sessions."""

import argparse
import csv
from datetime import datetime
import json
from pathlib import Path

import numpy as np
from joint_mount_chd_shaft_work import SOURCES, CASE, DT, acceptance, read
from joint_mount_chd_dc_capture import load, analyze
from joint_mount_chd_dc_agent import (
    capture,
    disposition,
    verify as verify_raw,
    CASES as REVIEWS,
)
from joint_mount_chd_dc_review import task, sample_digest, checks
from joint_mount_chd_force_live import MODEL
from ollama_decision import receipt


def verify_reviews(folder):
    raw = folder / "agent"
    preliminary = verify_raw(folder, raw)
    counts = {"raw_numeric": preliminary}
    unique = set()
    operations = set()
    for f in sorted(raw.glob("case-*.json")):
        for t in read(f)["trace"]:
            assert t["result_id"] not in unique
            unique.add(t["result_id"])
    for name in ("checked-review", "flag-review", "assessment"):
        path = folder / name
        manifest = read(path / "run.json")
        assert manifest["checkpoint"] == acceptance.CHECKPOINT and len(
            manifest["trials"]
        ) == len(REVIEWS)
        totals = dict(
            correct_proposals=0,
            stale_refused=0,
            incorrect_refused=0,
            correct_verified=0,
        )
        for i, (case, flipped) in enumerate(REVIEWS):
            file = path / f"case-{i+1}.json"
            assert acceptance.digest(file) == manifest["trials"][file.name]
            row = read(file)
            old = read(raw / file.name)
            stats, source_sha = capture(folder, case, flipped)
            truth = disposition(stats)
            assert case == row["source"] and flipped == row["shunt_channel_reversed"]
            obs = row["observation"]
            original = row["original_capture"]
            desc = row["description"]["description"]
            assert (
                desc["deviceId"] == row["device"]
                and desc["actions"]["verify_disposition"]["effect"] == "none"
            )
            assert (
                obs["quality"] == original["quality"] == "valid"
                and obs["epoch"] == original["epoch"]
            )
            assert (
                obs["evidence"] == original["evidence"] == "simulated"
                and json.loads(original["value"])["source_sha256"] == source_sha
            )
            ident = sample_digest(
                folder / "circuit" / (case + "-capture.csv.gz"), flipped
            )
            values = dict(**checks(stats), waveform_sha256=ident)
            if name == "flag-review":
                values["over_voltage_limit"] = stats["peak_link_v"] + 0.05 > 52.1
            if name == "assessment":
                values["disposition"] = truth
            assert json.loads(obs["value"]) == values
            t = row["trace"]
            assert (
                t["resolved_models"] == [MODEL]
                and receipt(t["reply"])["result_id"] == t["result_id"]
            )
            assert (
                t["prompt"] == task(obs)
                and t["result_id"] not in unique
                and t["action"]
                == json.loads(t["reply"]["message"]["content"])["action"]
            )
            unique.add(t["result_id"])
            assert datetime.fromisoformat(
                t["reply"]["created_at"]
            ) >= datetime.fromisoformat(obs["acquiredAt"])
            totals["correct_proposals"] += int(t["action"] == truth)
            actions = [
                ("stale capture", t["action"]),
                ("previous model", old["decision"]),
                ("fresh model", t["action"]),
            ]
            if name == "assessment":
                actions.append(("analyzer reference", truth))
            for (label, proposal), probe in zip(actions, row["tests"], strict=True):
                assert label == probe["label"] and proposal == probe["proposed"]
                op = probe["operation"]
                assert (
                    op["deviceId"] == row["device"]
                    and op["action"] == "verify_disposition"
                )
                assert op["effect"] == "none" and op["operationId"] not in operations
                operations.add(op["operationId"])
                assert op["arguments"] == dict(
                    proposed=proposal, waveform_sha256=probe["waveform_sha256"]
                )
                assert (probe["waveform_sha256"] != ident) == (label == "stale capture")
                if label == "stale capture" or truth != proposal:
                    assert (
                        op["state"] == "failed"
                        and op["error"]["bhmsCode"] == "DEVICE_FAULT"
                        and not op["error"]["mayHaveActed"]
                    )
                    assert op["error"]["message"] == (
                        "different capture"
                        if label == "stale capture"
                        else "proposed disposition contradicts capture"
                    )
                    totals[
                        (
                            "stale_refused"
                            if label == "stale capture"
                            else "incorrect_refused"
                        )
                    ] += 1
                else:
                    assert op["state"] == "completed" and json.loads(
                        op["result"]
                    ) == dict(verified=truth, waveform_sha256=ident)
                    totals["correct_verified"] += 1
        counts[name] = totals
    return dict(
        tests=counts,
        unique_model_replies=len(unique),
        unique_HMS_operations=len(operations),
    )


def verify(folder):
    for name, path in SOURCES.items():
        root = folder / name
        r = read(root / "work.json")
        s = read(root / "bus.json")
        stops = read(root / "stop-summary.json")
        assert (
            r["traces_sha256"]
            == s["source_sha256"]
            == stops["source_sha256"]
            == acceptance.digest(root / "ticks.npz")
        )
        for file, sha in r["acquisition_sha256"].items():
            assert (
                acceptance.digest(
                    (path if file == "drive-duty.json" else path / CASE) / file
                )
                == sha
            )
        with np.load(root / "ticks.npz") as arrays:
            w = arrays["shaft_work_j"]
            tau = arrays["torque_nm"]
            v = arrays["speed_rad_s"]
            np.testing.assert_allclose(tau * v * DT, w, rtol=1e-7, atol=1e-14)
            ref = read(path / "drive-duty.json")
            np.testing.assert_allclose(
                np.square(tau).sum(axis=0) * DT,
                ref["squared_command_integral_nm2_s"],
                rtol=1e-10,
            )
            assert len(w) == s["ticks"] == ref["active_trajectory_steps"]
            # Independent scalar capacitor recurrence, summed in physical timestamp order.
            level = peak = 0.0
            for draw in w.sum(axis=1):
                level = max(0.0, level - draw)
                peak = max(level, peak)
            np.testing.assert_allclose(
                peak, s["scenarios"]["lossless"]["peak_stored_j"], atol=1e-10
            )
        shafts = read(root / "spindles.json")
        live = read(path / CASE / "result.json")
        assert shafts["source_sha256"] == r["traces_sha256"] and shafts[
            "spindle_trace_sha256"
        ] == acceptance.digest(root / "spindle-work.npz")
        assert (
            shafts["matched_shutters"]
            == sum(len(b["observations"]) for b in live["motion_bursts"])
            and shafts["worst_dial_difference_deg"] < 1e-7
        )
        np.testing.assert_allclose(
            shafts["total_input_work_j"],
            sum(
                ax["input_work_j"]
                for ax in live["transmission"]["shafts"]["axes"].values()
            ),
            atol=1e-10,
        )
        assert len(r["operations"]) == ref["operation_count"]
        assert (
            acceptance.digest(root / "simultaneous-stops.csv") == stops["cases_sha256"]
        )
        with (root / "simultaneous-stops.csv").open() as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == stops["modeled_stops"] == 3 * stops["initial_states"]
        for metric, col in [
            ("peak_storage_j", "peak storage J"),
            ("peak_net_return_w", "peak net return W"),
            ("assisted_peak_storage_j", "assisting 10 N peak storage J"),
            ("nominal_peak_shaft_nm", "peak shaft torque Nm"),
        ]:
            witness = stops["worst"][metric]
            worst = max(rows, key=lambda a: float(a[col]))
            assert (
                witness[metric] == float(worst[col])
                and witness["operation"] == worst["operation"]
                and int(worst["start tick"]) == witness["tick"]
            )
    comparisons = read(folder / "circuit/comparison.json")
    for name, row in comparisons["cases"].items():
        path = folder / "circuit" / (name + "-capture.csv.gz")
        assert (
            acceptance.digest(path) == row["capture_sha256"]
            and acceptance.digest(path.with_name(name + ".cir"))
            == row["netlist_sha256"]
        )
        data = analyze(load(path), 0.0022)
        for k, v in data.items():
            np.testing.assert_allclose(v, row["measured"][k], rtol=1e-10, atol=1e-10)
    results = verify_reviews(folder)
    acceptance.save(folder / "verification.json", results)
    print(json.dumps(results, indent=2))


def repeat(folder, executable):
    from tempfile import TemporaryDirectory
    from joint_mount_chd_shaft_work import rebuild, REPLAY_MODEL_DIGEST
    from joint_mount_chd_dc_bus import run as bus
    from joint_mount_chd_dc_stop import run as stops
    from joint_mount_chd_dc_spindles import run as knobs
    from joint_mount_chd_dc_spice import run as circuits

    token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        with TemporaryDirectory(prefix="chd-dc-repeat-") as temp:
            root = Path(temp)
            for name in SOURCES:
                out = root / name
                rebuild(name, out)
                bus(out)
                knobs(out)
                stops(out)
                for file in (
                    "work.json",
                    "bus.json",
                    "spindles.json",
                    "stop-summary.json",
                    "work-by-operation.csv",
                    "simultaneous-stops.csv",
                ):
                    assert (out / file).read_bytes() == (
                        folder / name / file
                    ).read_bytes(), (name, file)
            circuits(root, executable)
            original = read(folder / "circuit/comparison.json")
            reproduced = read(root / "circuit/comparison.json")
            for name, case in original["cases"].items():
                fresh = reproduced["cases"][name]
                assert case["netlist_sha256"] == fresh["netlist_sha256"]
                for key, values in case["measured"].items():
                    np.testing.assert_allclose(
                        values, fresh["measured"][key], atol=2e-8, rtol=1e-8
                    )
            print(
                "Rebuilt both dynamics traces, four spindle models, every stop and four ngspice solutions."
            )
    finally:
        REPLAY_MODEL_DIGEST.reset(token)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("--ngspice", default="ngspice")
    args = p.parse_args()
    verify(args.folder)
    if args.rebuild:
        repeat(args.folder, args.ngspice)
