"""Compare live six-axis microscope runs with and without a parked target slip."""

import json
import csv
from pathlib import Path
from shutil import copyfile
import numpy as np

from joint_mount_chd25_four_knob_review import review, AXES
from joint_mount_chd25_can_spans import WORK
from triAct.rotor_reader.fixture import fixture_dial_profile
from triAct.rotor_reader.reader import LSB, signed
from workcell.microscope_acceptance.acceptance import save

ROOT = WORK / "park-reader"


def die_deltas(mission, station):
    sequence = [
        w for w in mission["native_reader_witnesses"] if w["axis"] == AXES[station]
    ]
    calibration = fixture_dial_profile(AXES[station])
    rotations = {}
    for die in ("bottom", "top"):

        def counts(witness):
            return np.array([s["raw"] for s in witness["samples"] if s["die"] == die])

        changes = signed((counts(sequence[-1]) - counts(sequence[-2])) * LSB)
        rotations[die] = float(np.median(changes) * getattr(calibration, die + "_sign"))
    return rotations


def run():
    baseline = json.loads((WORK / "live-original/mission.json").read_bytes())
    results = {}
    for name, expected in (("control", "verified"), ("slipped", "hold")):
        folder = ROOT / name
        mission = json.loads((folder / "mission.json").read_bytes())
        item = review(folder)
        assert (
            mission["rounded_harness"]["schedule"]
            == baseline["rounded_harness"]["schedule"]
        )
        assert mission["volume_sha256"] == baseline["volume_sha256"]
        assert item["agent"] == item["system"] == expected
        assert (
            item["independent_pass"]
            == mission["measurement_pass"]
            == (name == "control")
        )
        assert all(
            row["provider"] == "ollama" and mission["model"] in row["resolved_models"]
            for row in mission["decisions"]
        )
        before, parked = mission["observations"][-2:]
        checks = mission["checks"]
        camera_delta = parked["signal_dn"] - before["signal_dn"]
        old_gate = (
            set(checks) == set(AXES)
            and all(
                checks[k]["reader_in_tolerance"] and checks[k]["optical_response"]
                for k in AXES
                if k != "focus"
            )
            and all(
                checks["focus"][k]
                for k in (
                    "bracketed",
                    "reader_in_tolerance",
                    "retained_peak",
                    "improved",
                )
            )
            and max(abs(np.array(parked["center_px"]) - 23.5)) < 1.2
            and abs(camera_delta) < 8
        )
        assert old_gate
        rotations = die_deltas(mission, "light")
        injected = 5.0 if name == "slipped" else 0.0
        assert all(abs(value - injected) < 2 * LSB for value in rotations.values())
        save(folder / "review.json", item)
        results[name] = dict(
            review=item,
            prior_measurement_rule_pass=bool(old_gate),
            parked_signal_change_dn=camera_delta,
            light_raw_die_rotation_deg=rotations,
            provider_model=mission["model"],
            volume_sha256=mission["volume_sha256"],
        )
    save(ROOT / "comparison.json", results)
    with (ROOT / "bench-target-retention.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "dial",
                "test condition",
                "last commanded angle deg",
                "external gauge before deg",
                "external gauge after deg",
                "bottom raw before",
                "bottom raw after",
                "top raw before",
                "top raw after",
                "optical metric before",
                "optical metric after",
                "gauge ID and uncertainty",
                "photos and scope capture",
                "disposition",
            ]
        )
        for station in AXES:
            for condition in (
                "stationary repeat",
                "after withdraw and park",
                "known target offset on restrained fixture",
            ):
                writer.writerow([station, condition] + [""] * 12)
    make_figure(results)
    copyfile(Path(__file__).with_name("chd25-park-reader-trial.md"), ROOT / "README.md")


def make_figure(results):
    import matplotlib.pyplot as plt
    import cv2

    fig, axes = plt.subplots(2, 3, figsize=(9.3, 5.9), width_ratios=[1, 1, 1.65])
    for i, (case, result) in enumerate(results.items()):
        mission = json.loads((ROOT / case / "mission.json").read_bytes())
        for axis, obs in zip(axes[i, :2], mission["observations"][-2:], strict=True):
            frame = obs["frames"][1]
            pixels = cv2.imread(
                str(ROOT / case / (frame["frame_id"] + ".png")), cv2.IMREAD_UNCHANGED
            )
            axis.imshow(pixels, cmap="gray", vmin=0, vmax=2100, interpolation="nearest")
            axis.set_xticks([])
            axis.set_yticks([])
        review = result["review"]
        axes[i, 0].set_ylabel(
            "Control" if case == "control" else "Shifted light target"
        )
        axis = axes[i, 2]
        delta = review["parked_reader_delta_deg"]
        axis.axvspan(-0.6, 0.6, color="#e1eee7")
        axis.scatter([delta[k] for k in AXES], range(4), color="#185b70")
        axis.set_yticks(range(4), ["Focus", "Stage X", "Stage Y", "Light"])
        axis.set_ylim(3.5, -0.5)
        axis.set_xlim(-1, 6)
        axis.set_title("Agent decision: " + review["agent"])
        axis.set_xlabel("Parked reader change (degrees)")
    axes[0, 0].set_title("Before withdrawal")
    axes[0, 1].set_title("After parking")
    fig.suptitle("A shifted reader target can leave the microscope image centered")
    fig.tight_layout()
    fig.savefig(ROOT / "park-reader-results.pdf")
    plt.close(fig)


if __name__ == "__main__":
    run()
