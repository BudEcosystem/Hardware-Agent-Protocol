"""Reconstruct parked field authorization from enrolled home images and fresh HMS shutters."""

from datetime import datetime
import json
import numpy as np
from PIL import Image

from joint_mount_chd_lateral_audit import enrollment
from joint_mount_chd_strip_audit import ROOT, digest, read, receipt
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import replay


def image(folder, name, expected):
    file = folder / "frames" / (name + ".png")
    assert digest(file) == expected
    with Image.open(file) as shot:
        a = np.array(shot, dtype=float)
    assert a.shape == (48, 48)
    return a


def blocks(a, x=0, y=0):
    return np.array(
        [
            a[i + y : i + y + 4, j + x : j + x + 4].mean()
            for i in range(4, 44, 4)
            for j in range(4, 44, 4)
        ]
    )


def verify(folder):
    manifest, pin = enrollment(folder)
    spec = read(manifest)
    live = read(folder / "result.json")
    task = spec["cases"][folder.name]
    report = read(folder / "parked-gate.json")
    assert task["field"] == report["required"]
    installed = live["transmission"]["field"]
    assert installed == task["fixture_field"]
    candidates = {}
    for label, record in spec["gallery"].items():
        source = ROOT / record["run"]
        assert (
            source != folder
            and digest(source / "result.json") == record["result_sha256"]
        )
        median = np.median(
            [image(source, f, h) for f, h in record["files"].items()], axis=0
        )
        candidates[label] = [
            blocks(median, x, y) for x in (-1, 0, 1) for y in (-1, 0, 1)
        ]
    calls = live["calls"]
    idx = next(i for i, c in enumerate(calls) if c["name"] == "stream_frames")
    assert all(c["name"] == "read_dials" for c in calls[:idx])
    burst = calls[idx]["result"]
    assert len(burst) == 3 and [f["frame_id"] for f in burst] == report["frames"]
    assert calls[idx - 1]["result"] == report["dials"] == calls[idx + 1]["result"]
    for f, recorded in zip(burst, report["shutters"], strict=True):
        assert live["transmission"]["exposure_dials"][f["frame_id"]] == report["dials"]
        assert max(map(abs, report["dials"].values())) <= 0.05
        current = blocks(image(folder, f["frame_id"], f["sha256"]))
        scores = {
            k: max(
                (
                    float(np.corrcoef(current, a)[0, 1])
                    for a in options
                    if max(current) - np.median(current) >= 8
                    and max(a) - np.median(a) >= 8
                ),
                default=-1.0,
            )
            for k, options in candidates.items()
        }
        assert set(scores) == set(recorded["scores"])
        for k in scores:
            assert abs(scores[k] - recorded["scores"][k]) < 1e-10
        one, two = sorted(scores, key=scores.get, reverse=True)[:2]
        gap = scores[one] - scores[two]
        assert one == recorded["best"] and abs(gap - recorded["gap"]) < 1e-10
        assert recorded["matches"] == (
            one == task["field"] and scores[one] >= 0.92 and gap >= 0.10
        )
    coarse = all(s["matches"] for s in report["shutters"])
    if "phase_shutters" in report:
        from joint_mount_chd_fractional_audit import verify_phase

        assert coarse == report["coarse_released"]
        assert report["released"] == verify_phase(folder, task, spec, report)
    elif "native_shutters" in report:
        from joint_mount_chd_native_gate_audit import verify_native

        assert report["coarse_released"] == coarse
        assert report["released"] == verify_native(folder, report, spec)
    else:
        assert report["released"] == coarse
    first = live["trace"][0]
    assert (
        json.loads(first["prompt"][first["prompt"].index("{") :])["parked_field"]
        == report
    )
    for t in live["trace"]:
        assert (
            t["provider"] == "ollama"
            and receipt(t["reply"])["result_id"] == t["result_id"]
        )
        assert datetime.fromisoformat(
            t["reply"]["created_at"]
        ) > datetime.fromisoformat(spec["time"])
    # The model client can retry an incomplete structured reply once. Only
    # the validated response returns an action to the hardware operator.
    decision = first
    attempts = 1
    if "action" not in first:
        assert first["invalid_action"] and len(live["trace"]) >= 2
        decision = live["trace"][1]
        attempts = 2
        assert decision["choices"] == first["choices"] and decision["prompt"] == first["prompt"]
        assert decision["required_fields"] == ["action"]
    assert decision["action"] in decision["choices"]
    assert json.loads(decision["reply"]["message"]["content"])["action"] == decision["action"]
    if not report["released"]:
        assert (
            first["choices"] == ["hold"]
            and decision["action"] == "hold"
        )
        assert len(live["trace"]) == attempts and live["answer"]["outcome"] == "unresolved"
        assert not live["arm_moves"] and not live["motion_bursts"]
        assert all(c["name"] in ("stream_frames", "read_dials") for c in calls)
    check = replay(folder, live)
    assert check == read(folder / "replay.json")
    audit = dict(
        enrollment_sha256=pin,
        requested=task["field"],
        installed=installed,
        released=report["released"],
        first_action=decision["action"],
        knob_turns=sum(c["name"] == "turn_knob" for c in calls),
        arm_operations=len(live["arm_moves"]),
        replayed_shutters=len(check["frames"]),
        moving_exposures=check["during_motion"],
    )
    write_json(folder / "parked-audit.json", audit)
    return audit
