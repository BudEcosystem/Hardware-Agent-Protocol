"""Re-measure archived reader pixels and verify each linked motor step and specimen frame."""

import argparse
import io
import json
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from .acquisition import calibration, digest
from .vision import Target


def replay(directory, profile):
    directory = Path(directory)
    run = json.loads((directory / "Installed-run.json").read_text())
    config, calibration_id = calibration(profile, source="fixture")
    assert calibration_id == run["reader_calibration"]
    targets = {k: Target(k, v) for k, v in config["controls"].items()}
    data = (directory / "Camera-originals.zip").read_bytes()
    assert digest(data) == run["archive_sha256"]
    measurements, images, challenges, sequences = {}, set(), set(), {}
    with ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if not name.startswith("samples/"):
                continue
            pair = archive.read(name)
            key = digest(pair)
            assert name == f"samples/{key}.zip" and key not in measurements
            with ZipFile(io.BytesIO(pair)) as source:
                row = json.loads(source.read("measurement.json"))
                originals = [source.read(f"originals/frame-{n}.jpg") for n in (1, 2)]
            assert (
                row["calibration_id"] == calibration_id and row["source"] == "fixture"
            )
            position, uncertainty, _ = targets[row["control"]].burst(originals)
            assert abs(position - row["position"]) < 1e-8
            assert abs(uncertainty - row["uncertainty"]) < 1e-8
            for frame in originals:
                checksum = digest(frame)
                assert checksum not in images
                images.add(checksum)
            assert row["challenge"] not in challenges
            challenges.add(row["challenge"])
            epoch = row["service_epoch"]
            timing = sequences.setdefault(epoch, {})
            assert row["sequence"] not in timing
            timing[row["sequence"]] = (
                row["started_monotonic_ns"],
                row["finished_monotonic_ns"],
            )
            measurements[key] = row
        for frame in run["frames"]:
            pixels = np.load(
                io.BytesIO(archive.read("specimen/" + frame["raw_file"])),
                allow_pickle=False,
            )
            assert (
                digest(pixels.tobytes())
                == frame["pixel_sha256"]
                == frame["distal_reference"]["pixel_sha256"]
            )
            assert np.median(pixels) == frame["median"]
    for epoch in sequences.values():
        intervals = [epoch[i] for i in sorted(epoch)]
        assert all(a < b for a, b in intervals)
        assert all(a[1] <= b[0] for a, b in zip(intervals, intervals[1:]))

    def verify_links(node):
        if isinstance(node, list):
            return sum(verify_links(v) for v in node)
        if not isinstance(node, dict):
            return 0
        if "sample_sha256" in node:
            source = measurements[node["sample_sha256"]]
            keys = source.keys() - {"acquisition"}
            if "requested" in node:
                keys = {"position", "uncertainty", "unit", "source"}
            assert all(node[k] == source[k] for k in keys)
            return 1
        return sum(verify_links(v) for v in node.values())

    witness_links = verify_links(run)
    assert witness_links > 0
    steps = [s for move in run["moves"] for s in move["released_steps"]]
    assert len({s["motion"]["id"] for s in steps}) == len(steps)
    for step in steps:
        assert abs(step["motion"]["arguments"]["pulses"]) == 1
        assert (
            step["motion"]["result"]["vm_off_mv"] == 0
            and not step["motion"]["result"]["motor_permit"]
        )
        assert step["before"]["sequence"] < step["after"]["sequence"]
    assert run["failed_vm_mv"] == 0 and not run["failed_permit"]
    live = {}
    path = directory / "Control-activity.json"
    if path.is_file():
        activity = json.loads(path.read_text())
        assert activity["run"] == run["run"]
        pulses = activity["pulses"]
        expected = {s["motion"]["id"]: s for s in steps}
        assert len({p["operation_id"] for p in pulses}) == len(pulses)
        assert [p["seq"] for p in pulses] == sorted({p["seq"] for p in pulses})
        for p in pulses:
            a = measurements[p["before_sample_sha256"]]
            b = measurements[p["after_sample_sha256"]]
            assert a["control"] == b["control"] == p["control"]
            assert a["finished_monotonic_ns"] <= b["started_monotonic_ns"]
            assert (
                a["sequence"] < b["sequence"]
                and a["service_epoch"] == b["service_epoch"]
            )
            assert all(
                p[k] == b[k] for k in ("position", "uncertainty", "unit", "source")
            )
            assert p["vm_off_mv"] == 0 and abs(p["pulses"]) == 1
            if p["operation_id"] in expected:
                step = expected.pop(p["operation_id"])
                assert p["before_sample_sha256"] == step["before"]["sample_sha256"]
                assert p["after_sample_sha256"] == step["after"]["sample_sha256"]
        assert not expected
        stopped = activity["inspected_after_fault"]
        assert (
            stopped["beam_path"]["status"] == "motion_quarantine"
            and not stopped["beam_path"]["eligible"]
        )
        assert stopped["iris_pct"]["eligible"]
        assert verify_links(stopped) == 2
        live = dict(streamed_releases=len(pulses), inhibited_control="beam_path")
    return dict(
        scope=run["scope"],
        source_archive_sha256=digest(data),
        calibration_id=calibration_id,
        unique_measurements=len(measurements),
        unique_jpegs_remeasured=len(images),
        independently_checked_witness_links=witness_links,
        released_single_pulse_moves=len(steps),
        specimen_frame_medians=[f["median"] for f in run["frames"]],
        **live,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory", type=Path)
    ap.add_argument("profile", type=Path)
    args = ap.parse_args()
    cv2.setNumThreads(1)
    print(json.dumps(replay(args.directory, args.profile), indent=2))
