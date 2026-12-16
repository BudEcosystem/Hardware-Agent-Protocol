"""Reconstruct directional focus recovery from raw-verified shutters and issued knob commands."""

from bisect import bisect_right
from math import isclose

from joint_mount_chd_axis_readout import eligible
from joint_mount_chd_strip_audit import read
from rack_bead_focus import axial_center


def directional_references(folder, live, timeline, direct):
    records = read(folder / "directional-returns.json")
    stages = [r["stage"] for r in records]
    assert len(stages) == len(set(stages)) and set(stages) <= {"survey", "refine"}
    calls = live["calls"]
    compact = [c for c in calls if c["name"] in ("stream_frames", "turn_knob")]
    idx = {
        c["result"][-1]["frame_id"]: i
        for i, c in enumerate(compact)
        if c["name"] == "stream_frames"
    }
    by_id = {fs[-1]["frame_id"]: (p, obs, fs) for p, obs, fs in timeline}
    anchors = {r["frame_id"]: r for r in direct.values()}
    claimed = set()
    for rec in records:
        stage = rec["stage"]
        samples = [s for s in live["answer"]["focus_samples"] if s["stage"] == stage]
        assert len(samples) == 7
        pos = [s["dial_deg"] for s in samples]
        dn = [s["signal_dn"] for s in samples]
        ids = [s["frame_ids"][-1] for s in samples]
        commands = [compact[idx[f] - 1]["args"]["target_deg"] for f in ids]
        assert all(q > p for p, q in zip(pos, pos[1:]))
        best = dn.index(max(dn))
        assert 0 < best < 6 and max(dn) - min(dn) >= 8 and max(dn) >= 8
        goal = (
            pos[best]
            if stage == "survey"
            else round(axial_center(pos, dn)["center_deg"], 3)
        )
        assert (
            pos[0] < goal < pos[-1]
            and rec["goal_deg"] == goal
            and rec["peak_dn"] == max(dn)
        )
        k = bisect_right(pos, goal) - 1
        frac = (goal - pos[k]) / (pos[k + 1] - pos[k])
        command = commands[k] + frac * (commands[k + 1] - commands[k])
        assert rec["command_deg"] == round(command, 3) and isclose(
            rec["below_deg"],
            max(q for q in commands if q <= command - 4),
            abs_tol=0.00052,
        )
        missed, first, last = [
            rec[k] for k in ("missed_frame", "approach_frame", "returned_frame")
        ]
        assert [idx[missed], idx[first], idx[last]] == [
            idx[ids[-1]] + i for i in (2, 4, 6)
        ]
        p, o, _ = by_id[missed]
        assert (
            o["stage"] == stage
            and o["local_dn"] < 0.94 * max(dn)
            and abs(p["focus"] - goal) >= 0.1
        )
        for fid, key in ((first, "below_deg"), (last, "command_deg")):
            q, o, _ = by_id[fid]
            assert o["stage"] == stage + "_return"
            assert all(
                abs(q[a] - by_id[ids[0]][0][a]) <= 0.1
                for a in ("light", "stage_x", "stage_y")
            )
            assert compact[idx[fid] - 1]["args"] == dict(
                knob="focus", target_deg=round(rec[key], 3)
            )
            claimed.add(fid)
        assert by_id[first][0]["focus"] <= goal - 2
        q, o, _ = by_id[last]
        if abs(q["focus"] - goal) <= 0.1 and o["local_dn"] >= max(8, 0.94 * max(dn)):
            anchors[last] = dict(
                frame_id=last,
                focus=q["focus"],
                light=q["light"],
                signal_dn=o["local_dn"],
            )
        else:
            assert (
                idx[last] == len(compact) - 1
                and live["answer"]["outcome"] == "unresolved"
            )
    assert {
        f for f, (_, o, _) in by_id.items() if (o["stage"] or "").endswith("_return")
    } == claimed
    if (folder / "fine-position.json").exists():
        fine = read(folder / "fine-position.json")
        holds = set()
        for record in fine:
            samples = [
                s for s in live["answer"]["focus_samples"] if s["stage"] == "refine"
            ]
            pos = [s["dial_deg"] for s in samples]
            dn = [s["signal_dn"] for s in samples]
            ids = [s["frame_ids"][-1] for s in samples]
            cmds = [compact[idx[f] - 1]["args"]["target_deg"] for f in ids]
            target = axial_center(pos, dn)["center_deg"]
            assert target == record["goal_deg"] and max(dn) == record["peak_dn"]
            j = bisect_right(pos, target) - 1
            assert 0 <= j < len(pos) - 1
            predicted = cmds[j] + (target - pos[j]) * (cmds[j + 1] - cmds[j]) / (
                pos[j + 1] - pos[j]
            )
            assert abs(predicted - record["command_deg"]) <= 0.0011
            assert (
                abs(record["below_deg"] - max(v for v in cmds if v <= predicted - 4))
                <= 0.00051
            )
            prev, low, last = [
                record[k]
                for k in ("previous_frame", "approach_frame", "returned_frame")
            ]
            assert prev in anchors and abs(by_id[prev][0]["focus"] - target) > 0.1
            assert [idx[low], idx[last]] == [idx[prev] + 2, idx[prev] + 4]
            for f, cmd in ((low, record["below_deg"]), (last, record["command_deg"])):
                assert by_id[f][1]["stage"] == "fine_closure"
                assert compact[idx[f] - 1]["args"] == dict(
                    knob="focus", target_deg=round(cmd, 3)
                )
                assert all(
                    abs(by_id[f][0][k] - by_id[ids[0]][0][k]) <= 0.1
                    for k in ("stage_x", "stage_y", "light")
                )
                holds.add(f)
            assert by_id[low][0]["focus"] <= target - 2
            q, o, _ = by_id[last]
            if abs(q["focus"] - target) <= 0.1 and o["local_dn"] >= max(
                8, 0.94 * max(dn)
            ):
                anchors[last] = dict(
                    frame_id=last,
                    focus=q["focus"],
                    light=q["light"],
                    signal_dn=o["local_dn"],
                )
            else:
                assert (
                    idx[last] == len(compact) - 1
                    and live["answer"]["outcome"] == "unresolved"
                )
        assert {
            f for f, (_, o, _) in by_id.items() if o["stage"] == "fine_closure"
        } == holds
        native_focus = None
        if (folder/"registered-grid.json").exists():
            from joint_mount_chd_registered_grid_audit import verify_grid
            from bead_volume import SCALE
            acquired=verify_grid(folder,live)
            if acquired and "return_frames" in acquired:
                native_focus=acquired["winning_section"]/SCALE[2]
        if live["answer"]["outcome"] in ("done", "exposure_limited") and native_focus is not None:
            assert abs(live["final_dials"]["focus"]-native_focus)<=.018
        elif live["answer"]["outcome"] in ("done", "exposure_limited"):
            assert (
                abs(
                    live["final_dials"]["focus"]
                    - live["answer"]["axial_fit"]["center_deg"]
                )
                <= 0.1
            )
    ref = None
    qualified = {}
    for p, o, fs in timeline:
        f = fs[-1]["frame_id"]
        ref = anchors.get(f, ref)
        if eligible(ref, p, o["local_dn"]):
            qualified[f] = ref
    return qualified


def verify_strip_hold(folder, live, references):
    """Rebuild the rejected meter and the individual native centroids from the failed burst."""
    from joint_mount_chd_strip_audit import burst_for
    from joint_mount_chd_strip_meter import LETTERS, assess, strips
    from joint_mount_chd_tilt_bench import write_json

    primary = live["trace"][-1]
    fid = primary["frame_id"]
    assert primary["native_spot_fit"]["reason"] == "model and native positions differ"
    assert fid in references and primary["visual_measurement"]["status"] == "hold"
    assert (
        live["answer"]["frame_id"] == fid and live["answer"]["outcome"] == "unresolved"
    )
    assert [
        c["result"][-1]["frame_id"]
        for c in live["calls"]
        if c["name"] == "stream_frames"
    ][-1] == fid
    last = max(i for i, c in enumerate(live["calls"]) if c["name"] == "stream_frames")
    assert all(c["name"] == "read_dials" for c in live["calls"][last + 1 :])
    frames, raw = burst_for(folder, live, fid)
    bins = strips(raw)
    center, checks = assess(
        raw, bins, {k: LETTERS[v["bin"]] for k, v in zip("xy", bins, strict=True)}
    )
    assert center["status"] == "located"
    bounds = [
        [v["edges"][v["bin"]] - 0.5, v["edges"][v["bin"] + 1] - 0.5] for v in bins
    ]
    locations = [s["centroid_xy"] for s in checks["shutters"]]
    outside = [
        a
        for a, (lo, hi) in enumerate(bounds)
        if any(not lo <= xy[a] <= hi for xy in locations)
    ]
    assert outside
    write_json(
        folder / "rejected-strip.json",
        dict(
            frames=[f["sha256"] for f in frames],
            reference=references[fid],
            bounds_px=bounds,
            centroids_px=locations,
            disagreement_axes=outside,
        ),
    )
