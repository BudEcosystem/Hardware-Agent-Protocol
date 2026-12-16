"""Reconstruct the sampled native sections and signed auxiliary XY commands."""

import json
from statistics import median
import numpy as np
from bead_volume import SCALE


def check_sampling(folder, result):
    data = json.loads((folder / "detector-sampling.json").read_bytes())
    shots = result["transmission"]["exposure_dials"]
    calls = result["calls"]
    trace = {r["result_id"]: r for r in result["trace"]}
    frames = {
        f["frame_id"]: f
        for c in calls
        if c["name"] == "stream_frames"
        for f in c["result"]
    }
    extra = set()
    order = []
    mechanics = json.loads((folder / "mechanics.json").read_bytes())
    assert data["command_limit_deg"] == 65 - mechanics["reversal"][
        "full_width_arcmin"
    ] / 60 - 2 * (360 / 65536)
    registered=(folder/"registered-grid.json")
    checked = not registered.exists() or any(r["triggered"] for r in json.loads(registered.read_bytes()))
    if result["answer"]["outcome"] == "done" and checked:
        assert data.get("return_frames") and data.get("initial")
    assert all(
        max(abs(v) for v in segment["target_upstream_deg"]) <= 65
        for operation in mechanics["reversal"]["history"]
        for segment in operation["segments"]
    )
    for row in data["adjustments"]:
        i = row["call"]
        order.append(i)
        axis = row["axis"]
        call = calls[i]
        assert call["name"] == "turn_knob" and call["args"] == dict(
            knob=axis, target_deg=row["requested_deg"]
        )
        assert (
            abs(row["requested_deg"]) <= round(data["command_limit_deg"], 3)
            and "error" not in call["result"]
        )
        action = trace[row["action_id"]]["action"]
        assert action == ("adjust_light" if axis == "light" else "refine_focus")
        burst = next(
            c["result"] for c in calls[i + 1 :] if c["name"] == "stream_frames"
        )
        assert [f["frame_id"] for f in burst] == row["frames"]
        assert (
            shots[row["frames"][-1]] == row["after"]
            and shots[row["frame_before"]] == row["before"]
        )
        assert all(
            abs(row["before"][k] - v) <= 0.10
            for k, v in row["after"].items()
            if k != axis
        )
        if axis in ("stage_x", "stage_y"):
            extra.add(i)
    assert order == sorted(set(order))
    if (folder / "section-tracking.json").exists():
        from joint_mount_chd_registered_grid_audit import verify_grid

        verify_grid(folder, result)
        return extra
    if "initial" not in data:
        return extra
    # Replay the positive-direction positioning algorithm against actual receipts:
    # intermediate preloads, issued setpoints, downstream readback and iteration cap.
    rows = iter(r for r in data["adjustments"] if r["axis"] != "light")
    bias = {}
    current = data["initial"]

    def sample(axis, target):
        nonlocal current

        def take(purpose, cmd):
            nonlocal current
            row = next(rows)
            assert (
                row["axis"] == axis
                and row["purpose"] == purpose
                and row["requested_deg"] == round(cmd, 3)
            )
            current = row["after"]
            return row

        for _ in range(3):
            cmd = target + bias.get(axis, 0)
            if current[axis] >= target - 0.15:
                take("positive flank approach", target - 5)
            row = take("grid readback", cmd)
            bias[axis] = row["requested_deg"] - current[axis]
            if abs(current[axis] - target) <= 0.018:
                return row["frames"]
        raise AssertionError("return did not reach requested dial")

    if "return_frames" in data:
        for j, axis in enumerate(("stage_x", "stage_y")):
            s = SCALE[j]
            sample(axis, (round(s * data["initial"][axis] - 0.5) + 0.5) / s)
        middle = round(data["initial"]["focus"] * SCALE[2])
        values = []
        assert len(data["sections"]) == 5
        for section, row in zip(
            range(middle - 2, middle + 3), data["sections"], strict=True
        ):
            ids = sample("focus", section / SCALE[2])
            val = median(frames[f]["peak_dn"] for f in ids)
            assert row == dict(section=section, frames=ids, median_peak_dn=val)
            values.append(val)
        i = int(np.argmax(values))
        assert 0 < i < 4 and values[i] > max(values[i - 1], values[i + 1]) + 5
        assert data["winning_section"] == middle + i - 2
        assert (
            sample("focus", data["winning_section"] / SCALE[2]) == data["return_frames"]
        )
        assert (
            median(frames[f]["peak_dn"] for f in data["return_frames"]) >= values[i] - 5
        )
        assert next(rows, None) is None
    return extra
