"""Reconcile source operations, raw local witness packets, electrical cutoffs and HMS receipts."""

import gzip
import json
from collections import Counter
from math import isclose
from assembly_scan.scan_motion.carriage_camera_audit import inference_trace, microscope
from joint_mount_brake_faults import BUILD, OUT, RUNS, cases, read, save
from joint_mount_coupon_load import COUPON, CouponLayout
from transfer_witness import TransferGate, TransferSample

D = OUT / "sampled-controller"


def replay(row):
    brake = row["brake"]
    gate = TransferGate()
    for raw in brake["open_proof"]:
        gate.prove_open(raw["capture_s"], TransferSample(**raw))
    off = row["off_s"]
    command = row["brake_command_s"]
    gate.close_challenge(command)
    accepted = []
    for record in brake["witness_samples"]:
        t = record["time_s"]
        assert t <= off + 1e-10
        ok, bounds = gate.observe(t, TransferSample(**record["packet"]))
        assert bounds == record["bounds"] and ok == record["accepted"]
        if ok:
            truth = record["truth"]
            assert (
                abs(truth["speed_deg_s"]) <= 0.05 and abs(truth["residual_nm"]) <= 0.012
            )
            accepted.append(t)
    success = row["transfer"] == "simulated-witness-confirmed"
    if success:
        assert (
            accepted
            and isclose(accepted[-1], off, abs_tol=1e-10)
            and abs(round(off / 0.004) * 0.004 - off) < 1e-10
        )
        assert row["electrical_failure"] is None
        return "confirmed"
    assert (
        row["transfer"] == "supply-exhausted" and row["electrical_failure"] is not None
    )
    if len(gate.open_samples) < 3:
        return "open load proof missing"
    return "accepted between drive updates" if accepted else "seated proof missing"


def score(rows):
    counts = Counter()
    for r in rows:
        counts[replay(r)] += 1
    return dict(
        cases=len(rows),
        transfers=dict(counts),
        alignment_violations=sum(r["geometry_failure"] is not None for r in rows),
        saturated=sum(r["saturation_s"] > 0 for r in rows),
        max_peak_drive_nm=max(max(r["peak_motor_nm"]) for r in rows),
        max_energy_on_confirmed_axis_j=max(
            (
                max(r["motor_required_j"])
                for r in rows
                if r["electrical_failure"] is None
            ),
            default=None,
        ),
    )


def campaign(folder, step):
    statuses = {}
    coupon = CouponLayout.read(COUPON / "layout.json")
    grouped = {j: [] for j in range(1, 5)}
    for label, names in RUNS.items():
        for name in names:
            _, ep, nom, stock, digest = cases(label, name)
            for j in grouped:
                with gzip.open(D / folder / f"{label}-{name}-J{j}.json.gz", "rt") as f:
                    data = json.load(f)
                assert (
                    data["episode_sha256"] == digest
                    and data["axis"] == j
                    and data["accel_deg_s2"] == 160
                )
                assert (
                    data["commissioned_source"] == stock.identity
                    and data["inertial_model"] == coupon.identity != stock.identity
                )
                rows = data["rows"]
                source = read(OUT / f"{label}-{name}-J{j}.json")["rows"]
                assert [
                    (r["phase"], r["operation"], r["sign"], r["load"]) for r in rows
                ] == [
                    (s["phase"], s["operation"], s["sign"], s["load"]) for s in source
                ]
                assert len(rows) == 2 * len(nom["moves"])
                assert all(
                    r["interval_feedforward"]
                    and r["reaction_preview"]
                    and r["control_period_s"] == 0.004
                    and r["step_s"] == step
                    and r["powered_intermediate_ticks_checked"] > 0
                    for r in rows
                )
                grouped[j].extend(rows)
                for r in rows:
                    key = (label, name, j, r["operation"], r["sign"])
                    assert key not in statuses
                    statuses[key] = (r["transfer"], bool(r["geometry_failure"]))

    field = {j: score(rows) for j, rows in grouped.items()}
    assert sum(v["cases"] for v in field.values()) == 1232
    return field, statuses


def audit():
    field, coarse = campaign("campaign-160", 0.001)
    fine, high = campaign("campaign-160-0.0005", 0.0005)
    assert high.keys() == coarse.keys()
    different = {k for k in high if coarse[k] != high[k]}
    all_refined = {}
    for label, names in RUNS.items():
        for name in names:
            for j in range(1, 5):
                with gzip.open(
                    D / "campaign-160-refined" / f"{label}-{name}-J{j}.json.gz", "rt"
                ) as f:
                    rec = json.load(f)
                assert rec["mechanical_step_s"] == 0.00025 and rec["axis"] == j
                for row in rec["rows"]:
                    key = (label, name, j, row["operation"], row["sign"])
                    assert key not in all_refined and row["step_s"] == 0.00025
                    assert (replay(row) == "confirmed") == (
                        row["transfer"] == "simulated-witness-confirmed"
                    )
                    all_refined[key] = (row["transfer"], bool(row["geometry_failure"]))
    assert all_refined.keys() == different
    sensitivity = dict(
        classifications_changed=len(different),
        both_confirmed=sum(
            coarse[k] == high[k] == ("simulated-witness-confirmed", False)
            for k in coarse
        ),
        finer_matches_half_ms=sum(all_refined[k] == high[k] for k in different),
        finer_matches_one_ms=sum(all_refined[k] == coarse[k] for k in different),
        refined_geometry_violations=sum(v[1] for v in all_refined.values()),
    )
    models = {}
    for flavor in ("", "-interval", "-interval-reaction"):
        rows = sum(
            (
                read(OUT / f"transfer-coupon-120-4ms{flavor}-J{j}.json")
                for j in range(1, 5)
            ),
            [],
        )
        models[flavor.strip("-") or "point-sampled"] = {}
        for dt in sorted({r["step_s"] for r in rows}):
            g = [r for r in rows if r["step_s"] == dt]
            assert len({(r["joint"], r["case"], r["sign"]) for r in g}) == 16
            models[flavor.strip("-") or "point-sampled"][str(dt)] = dict(
                cases=len(g),
                exhausted=sum(r["electrical_failure"] is not None for r in g),
                alignment_violations=sum(r["geometry_failure"] is not None for r in g),
            )
    sensed = {}
    for mode, fault in [
        ("witness", "nominal"),
        ("preview", "nominal"),
        ("witness", "stale"),
        ("witness", "tied-to-applied"),
        ("witness", "zero-reaction"),
    ]:
        rows = sum((read(f) for f in sorted(D.glob(f"{mode}-{fault}-J*.json"))), [])
        assert len(rows) == (32 if fault == "nominal" else 8)
        sensed[f"{mode}/{fault}"] = {
            str(dt): score([r for r in rows if r["step_s"] == dt])
            for dt in (0.00025, 0.0005)
        }
    live = {}
    for name, healthy in [("live-healthy", True), ("live-missing-J1", False)]:
        r = read(D / name / "result.json")
        obs = r["observation"]
        receipt = r["stop"]["stops"][0]
        assert inference_trace(r["model_trace"], r["model"])
        assert receipt["outcome"] == ("confirmed" if healthy else "failed")
        assert r["terminal_operation"]["leaseId"] in receipt["revokedLeases"]
        assert healthy or r["refused_retry"]["effect"] == "none"
        assert r["disposition"] == (
            "record standstill" if healthy else "require reconciliation"
        )
        live[name] = dict(
            model=r["model"],
            decisions=len(r["model_trace"]),
            disposition=r["disposition"],
            outcome=receipt["outcome"],
            drive_transfer=obs["drive_transfer"],
            last_powered_s=obs["powered_position"]["last_s"],
        )
    fixture = read(COUPON / "wrist-proof/bench-trial.json")
    tests = []
    for r in fixture["rows"]:
        tr = r["transfer"]
        details = dict(
            brake=r["brake"],
            transfer=tr["release_reason"],
            off_s=tr["motor_off_s"],
            brake_command_s=tr["brake_command_s"],
            electrical_failure=r["electrical_failure"],
        )
        outcome = replay(details)
        assert (outcome == "confirmed") == bool(
            r["side"] != "tare" and r["fault"] is None
        )
        tests.append(
            dict(
                side=r["side"],
                fault=r["fault"],
                step_s=r["dt"],
                result=outcome,
                off_s=tr["motor_off_s"],
            )
        )
    assert len(tests) == 12
    baseline = BUILD / "depth-check/commissioning"
    optical = microscope(
        D / "microscope-holdout/ring-holdout",
        (baseline / "enrollment-pin.txt").read_text().strip(),
        read(baseline / "acquisition/fixture.json")["stations"],
        recorded=False,
    )
    assert optical == read(D / "microscope-holdout/acceptance.json")

    save(
        D / "audit.json",
        dict(
            field_campaign=field,
            field_half_ms=fine,
            sensitivity=sensitivity,
            ideal_sensor_model=models,
            independent_witness=sensed,
            live=live,
            wrist_bench=tests,
            microscope_holdout=optical,
        ),
    )


if __name__ == "__main__":
    audit()
