"""Replay trigger, individual phase steps, optical holds and final return of registered native sampling."""

import math
from statistics import median

from bead_volume import CENTER, SCALE
from joint_mount_chd_strip_audit import read
from rack_bead_focus import MIN_PEAK_DN


def verify_grid(folder, live):
    decisions = read(folder / "registered-grid.json")
    sampling = read(folder / "detector-sampling.json")
    calls = live["calls"]
    shots = live["transmission"]["exposure_dials"]
    bursts = {
        c["result"][-1]["frame_id"]: c["result"]
        for c in calls
        if c["name"] == "stream_frames"
    }
    assert len(decisions) <= 1
    if not decisions:
        assert "initial" not in sampling and not sampling["adjustments"]
        return None
    d = decisions[0]
    pose = shots[d["frame"]]
    assert pose == d["initial"]
    upper = (max(f["peak_dn"] for f in bursts[d["frame"]]) + 5) * 2 ** (
        (65 - pose["light"]) / 50
    )
    assert d["projected_ceiling_dn"] == upper and d["triggered"] == (
        upper < MIN_PEAK_DN
    )
    fit = live["answer"]["axial_fit"]
    assert abs(pose["focus"] - fit["center_deg"]) <= 0.1
    if not d["triggered"]:
        assert "initial" not in sampling and not sampling["adjustments"]
        return None
    assert sampling["initial"] == pose
    rows = [r for r in sampling["adjustments"] if r["axis"] != "light"]
    idx = 0
    bias = {}
    current = pose

    def take(axis, target):
        nonlocal idx, current
        for _ in range(3):
            cmd = target + bias.get(axis, 0)
            requests = [("grid readback", cmd)]
            if current[axis] >= target - 0.15:
                requests.insert(0, ("positive flank approach", target - 5))
            for purpose, angle in requests:
                row = rows[idx]
                idx += 1
                assert (
                    row["axis"] == axis
                    and row["purpose"] == purpose
                    and row["requested_deg"] == round(angle, 3)
                )
                assert row["before"] == current
                current = row["after"]
            bias[axis] = row["requested_deg"] - current[axis]
            if abs(target - current[axis]) <= 0.018:
                return row["frames"]
        raise AssertionError("missing closed-loop grid readback")

    for j, key in enumerate(("stage_x", "stage_y")):
        take(key, (round(pose[key] * SCALE[j] - 0.5) + 0.5) / SCALE[j])
    mid = round(pose["focus"] * SCALE[2])
    values = []
    reason = None
    from joint_mount_chd_section_audit import SectionHold, SectionReplay

    tracking = None
    if (folder / "section-tracking.json").exists():
        from joint_mount_chd_lateral_audit import enrollment

        manifest, _ = enrollment(folder)
        tracking = SectionReplay(folder, live, read(manifest)["cases"][folder.name])

    def at_section(section, winner=False):
        if tracking:
            tracking.restore(take)
        ids = take("focus", section / SCALE[2])
        return tracking.verify(ids, take, winner=winner) if tracking else ids

    try:
        for j in range(5):
            section = mid + j - 2
            ids = at_section(section)
            s = sampling["sections"][j]
            assert s["section"] == section and ids == s["frames"]
            fs = bursts[ids[-1]]
            vals = [f["peak_dn"] for f in fs]
            assert median(vals) == s["median_peak_dn"]
            values.append(median(vals))
            if (
                min(vals) < 8
                or max(vals) >= 4090
                or any(
                    math.dist(f["bead_center_px"], [CENTER, CENTER]) > 2.5 for f in fs
                )
            ):
                raise SectionHold(
                    "native grid shutter is uncentered, dark or saturated"
                )
        k = values.index(max(values))
        if k in (0, 4) or values[k] <= max(values[k - 1], values[k + 1]) + 5:
            raise SectionHold("native grid lacks an interior intensity maximum")
        section = mid + k - 2
        ids = at_section(section, winner=True)
        if median(f["peak_dn"] for f in bursts[ids[-1]]) < values[k] - 5:
            raise SectionHold("native grid maximum did not recover")
        assert (
            sampling["winning_section"] == section and sampling["return_frames"] == ids
        )
    except SectionHold as stopped:
        reason = str(stopped)
    assert len(values) == len(sampling["sections"])
    if tracking:
        tracking.exhausted()
    assert idx == len(rows)
    if reason:
        assert (
            "return_frames" not in sampling
            and live["answer"]["outcome"] == "unresolved"
            and live["answer"]["reason"] == reason
        )
    return sampling
