"""Bind mission evidence to the calibrated knob fixture, the microscope data and the harness."""

from pathlib import Path
import json
from shutil import copyfile
from hashlib import sha256

import matplotlib.pyplot as plt
import numpy as np
from joint_mount_chd25_four_knob_review import review
from joint_mount_chd25_can_spans import WORK
from workcell.microscope_acceptance.acceptance import save
from triAct.rotor_reader.dial import DialCalibration, DialReader

HERE = Path(__file__).resolve().parent
BENCH = HERE / "generated/post-mount/reader-target-fixture/native-reader"


def audit_sweep(folder):
    stats = json.loads((folder / "sweep-summary.json").read_bytes())
    path = folder / "acquisitions.json"
    assert sha256(path.read_bytes()).hexdigest() == stats["capture_sha256"]
    data = json.loads(path.read_bytes())
    cal = DialCalibration(**data["profile"])
    rows = data["acquisitions"]
    assert len(rows) == 1042 == len(set(r["challenge"] for r in rows))
    assert len(set(r["reader_boot"] for r in rows)) == 1
    for i, row in enumerate(rows):
        result = DialReader.estimate(row["samples"], cal)
        assert all(result[k] == row[k] for k in result)
        assert (
            row["sequence"] == rows[0]["sequence"] + i
            and row["calibration_digest"] == cal.digest
        )
        assert abs(row["dial_deg"] - (-65 + (i // 2) / 4)) <= row["error_deg"]
    delta = np.array(
        [
            b["dial_deg"] - a["dial_deg"]
            for a, b in zip(rows[::2], rows[1::2], strict=True)
        ]
    )
    assert np.max(abs(delta)) == stats["worst_parked_shift_deg"]
    return delta, stats


def run():
    results = {}
    base = json.loads((WORK / "live-original/mission.json").read_bytes())
    for case, expected in (
        ("control", "verified"),
        ("slipped", "hold"),
        ("matched-healthy", "verified"),
        ("matched-slip", "hold"),
    ):
        folder = WORK / "native-target" / case
        mission = json.loads((folder / "mission.json").read_bytes())
        r = review(folder)
        assert (
            mission["model"] == base["model"]
            and mission["volume_sha256"] == base["volume_sha256"]
        )
        assert all(
            m["provider"] == "ollama" and mission["model"] in m["resolved_models"]
            for m in mission["decisions"]
        )
        assert (
            mission["rounded_harness"]["schedule"]
            == base["rounded_harness"]["schedule"]
        )
        m = mission["magnetic_fixture"]["registration"]["fixture_geometry"]
        source = (
            "matched-journal-grid.json"
            if case.startswith("matched")
            else "initial-geometry.json"
        )
        witness = json.loads((BENCH / source).read_bytes())["witness"]
        assert m == witness.get("analog_mean_deg", witness)
        assert r["agent"] == r["system"] == expected
        assert (
            r["independent_pass"]
            == mission["measurement_pass"]
            == (expected == "verified")
        )
        save(folder / "review.json", r)
        results[case] = dict(
            review=r,
            model=mission["model"],
            field_sha256=mission["volume_sha256"],
            geometry_source=source,
        )
    fig, axes = plt.subplots(2, 1, figsize=(10.2, 7.5))
    for name, label in (
        ("registered-fit-grid", "Initial 0.030 mm clearance"),
        ("matched-journal-grid", "Matched 0.020 mm clearance"),
    ):
        delta, sweep = audit_sweep(BENCH / name)
        grid = json.loads((BENCH / (name + ".json")).read_bytes())
        assert (
            abs(grid["maximum_registered_shift_deg"] - sweep["worst_parked_shift_deg"])
            < 1e-9
        )
        assert grid["witness"]["external_deg"] == sweep["worst_angle_deg"]
        axes[0].plot(np.arange(-65, 65.01, 0.25), abs(delta), lw=0.95, label=label)
    axes[0].axhline(0.6, ls="--", color="#a74b39", label="Mission hold threshold")
    axes[0].set(
        xlabel="Fixed external angle (degrees)",
        ylabel="Apparent movement (degrees)",
        title="Compiled bridge at the limiting geometry for each fit",
    )
    axes[0].legend(fontsize=8, ncol=3)
    for i, name in enumerate(("matched-healthy", "matched-slip")):
        r = results[name]["review"]
        axes[1].barh(
            np.arange(4) + 0.18 * (2 * i - 1),
            [
                r["parked_reader_delta_deg"][k]
                for k in ("light", "stage_x", "stage_y", "focus")
            ],
            height=0.32,
            label="Healthy" if i == 0 else "Five-degree light target shift",
        )
    axes[1].set_yticks(range(4), ["Light", "Stage X", "Stage Y", "Focus"])
    axes[1].axvspan(-0.6, 0.6, color="#a8b8b1", alpha=0.22)
    axes[1].set(
        xlabel="Parked reader change (degrees)",
        title="Real-agent microscope missions with the matched journal",
    )
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(BENCH / "native-reader-results.pdf")
    plt.close(fig)
    save(BENCH / "live-missions.json", results)
    copyfile(HERE / "chd-reader-target-native.md", BENCH / "README.md")
    for k, v in results.items():
        r = v["review"]
        print(k, r["agent"], r["parked_reader_delta_deg"], r["png_count"], flush=True)


if __name__ == "__main__":
    run()
