"""Recompute spindle decisions from recorded samples and verify their installation and task receipts."""

from collections import Counter
import csv
import gzip
from hashlib import sha256
from itertools import product
import json

import numpy as np

from inertia_fit import OUT, estimate
from inertia_gain import witness
from kit import Layout, ROOT
from twin import Twin


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def reduce(path, calibration):
    try:
        return estimate(path, calibration)
    except ValueError as exc:
        return dict(decision="invalid", reason=str(exc))


def count(path):
    with gzip.open(path, "rt") as stream:
        return sum(1 for _ in csv.DictReader(stream))


def main():
    cal = read(OUT / "calibration.json")
    ref = read(OUT / "force-calibration.json")
    mech = read(OUT / "geometry.json")
    blender = read(OUT / "blender-readback.json")
    assert mech["step_solids"] == blender["reopened_meshes"] == 20
    assert (
        blender["stations_mm"] == mech["station_radius_mm"] == cal["station_radii_mm"]
    )
    near = cal["station_radii_mm"][0]
    for r in cal["station_radii_mm"]:
        observed = mech["stations"][str(r)]["added_inertia_kgm2"]
        expected = (
            cal["near_tare_kgm2"] + cal["pair_mass_kg"] * (r * r - near * near) * 1e-6
        )
        np.testing.assert_allclose(observed, expected, atol=1e-8, rtol=0)

    narrow = read(OUT / "narrow-band.json")
    counts = Counter()
    for row in narrow["specimens"]:
        p = OUT / row["file"]
        assert digest(p) == row["sha256"]
        fit = reduce(p, narrow["calibration"])
        assert fit["decision"] == row["result"]["decision"]
        counts[fit["decision"]] += 1
    assert counts == {"indeterminate": 4, "in-range": 2}

    planted = {}
    for row in read(OUT / "benchmark.json")["specimens"]:
        planted[row["serial"]] = row["planted_kgm2"]
        if "first_acquisition" in row:
            attempt = row["first_acquisition"]
            p = OUT / attempt["file"]
            assert (
                digest(p) == attempt["sha256"]
                and reduce(p, cal)["decision"] == "invalid"
            )
    planted["CONTROL-load-gain"] = planted["CONTROL-high"]
    requirements = {f"SIM-J{i}": "in-range" for i in range(1, 7)}
    requirements.update(
        {
            "CONTROL-low": "out-of-range",
            "CONTROL-high": "out-of-range",
            "CONTROL-edge": "indeterminate",
            "CONTROL-clock": "invalid",
            "CONTROL-gain": "invalid",
            "CONTROL-load-gain": "invalid",
        }
    )
    installed = read(OUT / "installed.json")
    qualifications = {row["serial"]: row for row in installed["force_qualifications"]}
    witnesses = read(OUT / "force-witness.json")["specimens"]
    assert (
        len(witnesses) == len(requirements)
        and {r["serial"] for r in witnesses} == requirements.keys()
    )
    rows = []
    for row in witnesses:
        serial = row["serial"]
        raw, force = OUT / row["source"], OUT / row["force_samples"]
        assert (
            digest(raw) == row["source_sha256"] and digest(force) == row["force_sha256"]
        )
        fit = reduce(raw, cal)
        check = witness(force, cal, ref, fit)
        assert fit["decision"] == row["added_inertia_decision"]
        assert check["decision"] == row["decision"] == requirements[serial]
        if fit["decision"] != "invalid" and serial != "CONTROL-load-gain":
            lo, hi = fit["interval_kgm2"]
            assert lo <= planted[serial] <= hi
        if serial in qualifications:
            bound = qualifications[serial]
            assert bound["added_inertia_sha256"] == digest(raw) and bound[
                "force_sha256"
            ] == digest(force)
            assert bound["force_calibration_sha256"] == digest(
                OUT / "force-calibration.json"
            )
            assert json.loads(json.dumps(check)) == bound["independent_result"]
        rows.append(
            dict(
                serial=serial,
                sweep_samples=count(raw),
                force_samples=count(force),
                sweep_decision=fit["decision"],
                decision=check["decision"],
            )
        )
    assert len(qualifications) == 6

    field = read(OUT / "optical-transfer.json")
    results = ROOT / "workcell/results/inertia-bench"
    assert field["compact_dock_receipt_sha256"] == digest(
        results / "stop-sync/center.json"
    )
    from tracking_field import geometry
    from tracking_inertia import run as verify_move

    setups = geometry(results / "stop-sync/center.json")
    optical = {}
    for name, identity in installed["layouts"].items():
        layout = Layout.read(ROOT / "layouts/guided-camera" / name)
        assert layout.identity == identity
        for j, receipt in zip(
            layout.joint_inertias, installed["receipts"], strict=True
        ):
            key = sha256(
                json.dumps(
                    receipt, sort_keys=True, separators=(",", ":"), allow_nan=False
                ).encode()
            ).hexdigest()
            assert j.receipt_sha256 == key and j.serial == receipt["serial"]
            assert (
                receipt["calibration_sha256"] == digest(OUT / "calibration.json")
                and receipt["source_sha256"]
                == qualifications[j.serial]["added_inertia_sha256"]
            )
        np.testing.assert_equal(
            Twin(layout).model.dof_armature,
            [j.estimate_kgm2 for j in layout.joint_inertias],
        )
        label = "guided-camera/" + name.removesuffix(".json")
        records = [r for r in field["trials"] if r["layout"] == label]
        assert len(records) == 520
        assert {(r["direction_deg"], r["case"]) for r in records} == {
            (a, i) for a in range(0, 360, 45) for i in range(65)
        }
        worst = max(r["max_transverse_um"] for r in records)
        assert worst <= 2.65 and field["summary"][label]["assembly"] == identity
        nominal = np.array([j.estimate_kgm2 for j in layout.joint_inertias])
        combinations = list(
            product(*[(j.lower_kgm2, j.upper_kgm2) for j in layout.joint_inertias])
        )
        combinations.append([planted[j.serial] for j in layout.joint_inertias])
        for key in ("interval_worst", "heldout_worst"):
            worst_case = field["summary"][label][key]
            args = setups[
                label.replace("-inertia-sim", "-coupon-sim"),
                worst_case["direction_deg"],
            ]
            errors = np.asarray(combinations[worst_case["case"]]) / nominal - 1
            repeated = verify_move((label, errors, 1.0, *args, field["ramp_s"]))
            for metric in ("max_transverse_um", "endpoint_um"):
                np.testing.assert_allclose(
                    repeated[metric], worst_case[metric], rtol=0, atol=1e-6
                )
        optical[name] = dict(
            trials=len(records),
            worst_cross_track_um=worst,
            maximum_endpoint_um=max(r["endpoint_um"] for r in records),
        )

    dock = read(OUT / "dock.json")
    assert dock["rejected_hms"]["operation"]["effect"] == "none"
    assert dock["loaded_round_trip"]["return_operation"]["state"] == "completed"
    runs = {}
    from camera_center import replay
    from camera_interrupt import replay_interruption

    for name, method in (
        ("center-isolated", replay),
        ("stop-sync", replay_interruption),
    ):
        folder = results / name
        record = read(folder / "center.json")
        measured = method(record, folder)
        assert (
            measured["passed"] and record["agent"] == "claude" and record["model_turns"]
        )
        assert np.isclose(np.linalg.norm(record["applied_force"]["value"]), 10)
        runs[name] = dict(
            receipt_sha256=digest(folder / "center.json"),
            model=record["model"],
            passed=measured["passed"],
            frames=measured["frames"],
            native_pdo_transfers=measured["native_pdo_transfers"],
        )
    from camera_roll import replay as replay_roll

    roll_dir = results / "roll-verified"
    roll = read(roll_dir / "roll.json")
    measured = replay_roll(roll, roll_dir)
    assert measured["passed"] and roll["agent"] == "claude" and roll["model_turns"]
    assert (
        roll["assembly"]
        == installed["layouts"]["six-axis-180-2link-ace-rack-f-inertia-sim.json"]
    )
    runs["roll-verified"] = dict(
        receipt_sha256=digest(roll_dir / "roll.json"),
        model=roll["model"],
        passed=measured["passed"],
        frames=measured["frames"],
        native_pdo_transfers=measured["native_pdo_transfers"],
    )
    resolution = read(OUT / "encoder-resolution.json")
    for bits, decision in (
        (12, "invalid"),
        (16, "indeterminate"),
        (18, "in-range"),
        (20, "in-range"),
        (22, "in-range"),
    ):
        assert resolution["decisions"][str(bits)] == {decision: 12}
    assert (
        len(resolution["cases"]) == 72
        and "in-range" not in resolution["controls_at_18_bits"]
    )
    summary = dict(
        source="synthetic spindle samples, simulated motion, archived live Claude calls",
        narrow_band=dict(counts),
        specimens=rows,
        optical=optical,
        resolution_cases=len(resolution["cases"]),
        live=runs,
    )
    (OUT / "qualification.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n"
    )
    print(
        "Verified",
        len(rows),
        "spindle datasets,",
        sum(r["trials"] for r in optical.values()),
        "field cases and three live transcripts.",
    )


if __name__ == "__main__":
    main()
