"""Reconstruct marked-site photometry, controller decisions and motions from original shutters."""

import json
import math
from statistics import median

import cv2
import numpy as np

from bead_volume import SCALE
from joint_mount_chd_axis_readout import replay_focus
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_layout import digest
from joint_mount_chd_site_enrollment import DEST, MANIFEST
from joint_mount_chd_site_transfer import FILE as TRANSFER
from joint_mount_chd_strip_audit import read
from rack_bead_focus import axial_center, bracketed_focus

PIN = "666154f4bf54d3c90391fcda1779f0d31f46c6ab275b3caab2b65a177a863700"


TRANSFER_PIN = "5920749b45d1f3545082da9bb83f8fecb5ddd903766230c440a6b78ae6012c5f"


def filtered(raw):
    a = decoded(raw)
    return cv2.GaussianBlur(a - np.median(a), (9, 9), 1, borderType=cv2.BORDER_REFLECT)


def bilinear(s, x, y):
    i, j = int(x), int(y)
    u, v = x - i, y - j
    return (1 - v) * ((1 - u) * s[j, i] + u * s[j, i + 1]) + v * (
        (1 - u) * s[j + 1, i] + u * s[j + 1, i + 1]
    )


def shutter_report(folder, live):
    path, pin = (
        (TRANSFER, TRANSFER_PIN)
        if folder.name.startswith("site-transfer-")
        else (MANIFEST, PIN)
    )
    if (folder / "directional-returns.json").exists():
        from joint_mount_chd_return_trial import FILE as RETURN

        path, pin = (
            RETURN,
            "92c03d126a6aa2b5bcb031ebda27c10b6437011b54207f9b1c043c3b88219c0a",
        )
    if (folder / "fine-position.json").exists():
        from joint_mount_chd_fine_return_trial import FILE as FINE

        path, pin = (
            FINE,
            "98a5d9131814bc793deea0c2c703da9862afe595cb1ffd62b1120b75607e1184",
        )
    revisit = folder / "revisit-enrollment.json"
    if revisit.exists():
        from datetime import datetime
        from joint_mount_chd_site_revisit import specification

        path = revisit
        pin = (folder / "revisit-enrollment.sha256").read_text().strip()
        spec = read(revisit)
        assert {k: v for k, v in spec.items() if k != "time"} == specification(
            {k: v["donor"] for k, v in spec["cases"].items()}
        )
        assert all(
            datetime.fromisoformat(row["reply"]["created_at"])
            > datetime.fromisoformat(spec["time"])
            for row in live["trace"]
        )
    if (folder/"lateral-readback.json").exists():
        from joint_mount_chd_lateral_audit import enrollment
        path, pin = enrollment(folder)
    assert digest(path) == pin
    spec = read(path)["cases"][folder.name]
    mark = spec["mark"]
    evidence = read(folder / "site-shutters.json")
    assert spec.get("fixture_field", spec["field"]) == live["transmission"]["field"]
    assert evidence["site"] == mark
    calls = live["calls"]
    indexes = [i for i, c in enumerate(calls) if c["name"] == "stream_frames"]
    # Substitute verified local scores only in a private copy used to reconstruct
    # focus references. Actual raw frames, camera metadata and final optical grade remain intact.
    amended = list(calls)
    sample_by_id = {s["frame_ids"][-1]: s for s in live["answer"]["focus_samples"]}
    seen = set()
    timeline = []
    for obs, i in zip(evidence["bursts"], indexes, strict=True):
        c = calls[i]
        burst = c["result"]
        assert (
            len(burst) == 3
            and calls[i - 1]["name"] == calls[i + 1]["name"] == "read_dials"
        )
        assert calls[i - 1]["result"] == calls[i + 1]["result"] == obs["dials"]
        p = obs["dials"]
        xy = (
            [23.5, 23.5]
            if not mark
            else [
                mark["xy"][k] - float(SCALE[k]) * (p[key] - mark["stage_deg"][k])
                for k, key in enumerate(("stage_x", "stage_y"))
            ]
        )
        np.testing.assert_allclose(xy, obs["xy"], rtol=0, atol=1e-10)
        revised = []
        for f, r in zip(burst, obs["rows"], strict=True):
            fid = f["frame_id"]
            assert (
                r["frame_id"] == fid
                and p == live["transmission"]["exposure_dials"][fid]
            )
            path = folder / "frames" / (fid + ".png")
            assert digest(path) == f["sha256"]
            a = filtered(path.read_bytes())
            y, x = np.unravel_index(a.argmax(), a.shape)
            assert r["brightest_xy"] == [int(x), int(y)]
            np.testing.assert_allclose(
                [bilinear(a, *xy), a[y, x]],
                [r["local_dn"], r["brightest_dn"]],
                rtol=0,
                atol=1e-9,
            )
            revised.append(dict(f, spot_signal_dn=r["local_dn"]) if mark else f)
        timeline.append((p, obs, revised))
        amended[i] = dict(c, result=revised)
        assert obs["local_dn"] == median(r["local_dn"] for r in obs["rows"])
        fid = revised[-1]["frame_id"]
        if fid in sample_by_id:
            s = sample_by_id[fid]
            assert s["stage"] == obs["stage"] and s["dial_deg"] == p["focus"]
            assert s["frame_ids"] == [f["frame_id"] for f in revised]
            assert s["signal_dn"] == median(f["spot_signal_dn"] for f in revised)
            seen.add(fid)
    assert seen == set(sample_by_id)
    for t in live["trace"]:
        if "choices" not in t:
            continue
        observation = json.loads(t["prompt"][t["prompt"].index("{") :])
        if mark:
            row = next(
                o
                for _, o, fs in timeline
                if fs[-1]["frame_id"] == observation["frame_id"]
            )
            site = observation["task_site"]
            assert (
                site["reference_xy_px"] == mark["xy"]
                and site["current_xy_px"] == row["xy"]
            )
        else:
            assert "task_site" not in observation
    # Each scan follows a real model decision, with only focus commands until returning.
    for stage in ("survey", "refine"):
        samples = [s for s in sample_by_id.values() if s["stage"] == stage]
        if not samples:
            continue
        events = [t for t in live["trace"] if t.get("action") == stage + "_focus"]
        assert len(events) == 1
        obs = json.loads(events[0]["prompt"][events[0]["prompt"].index("{") :])
        center = float(np.clip(obs["dials"]["focus"], -36, 36))
        commands = (
            list(range(-60, 61, 20))
            if stage == "survey"
            else [center + i for i in range(-24, 25, 8)]
        )
        by_id = {calls[i]["result"][-1]["frame_id"]: i for i in indexes}
        assert len(samples) == 7
        for s, target in zip(samples, commands, strict=True):
            i = by_id[s["frame_ids"][-1]]
            assert calls[i - 2]["args"] == dict(
                knob="focus", target_deg=round(target, 3)
            )
            assert all(
                abs(calls[i - 1]["result"][k] - obs["dials"][k]) < 0.1
                for k in ("light", "stage_x", "stage_y")
            )
        rows = [(p, r, fs) for p, r, fs in timeline if r["stage"] == stage]
        assert len(rows) in (7, 8)
        scores = {s["dial_deg"]: s["signal_dn"] for s in samples}
        if len(rows) == 8:
            fitted = (
                bracketed_focus(scores)
                if stage == "survey"
                else axial_center(list(scores), list(scores.values()))["center_deg"]
            )
            ref = rows[-1][2]
            i = by_id[ref[-1]["frame_id"]]
            assert calls[i - 2]["args"] == dict(
                knob="focus", target_deg=round(fitted, 3)
            )
        elif live["answer"]["reason"] == "spot peak outside acquired bracket":
            assert np.argmax(list(scores.values())) in (0, 6)
    direct = replay_focus(dict(live, calls=amended))
    if (folder / "directional-returns.json").exists():
        from joint_mount_chd_return_audit import directional_references

        return directional_references(folder, live, timeline, direct)
    return direct


def verify_early(folder, live):
    references = shutter_report(folder, live)
    samples = live["answer"]["focus_samples"]
    assert (
        not live["fault"]
        and not live["passed"]
        and live["answer"]["outcome"] == "unresolved"
    )
    reason = live["answer"]["reason"]
    if reason == "centroid does not lie in the measured strip":
        from joint_mount_chd_return_audit import verify_strip_hold

        verify_strip_hold(folder, live, references)
    if live["trace"][-1].get("action") == "survey_focus":
        assert {s["stage"] for s in samples} == {"survey"}
        assert not any(
            c["args"].get("knob") in ("stage_x", "stage_y", "light")
            for c in live["calls"]
        )
        v = [s["signal_dn"] for s in samples]
        if reason == "spot peak outside acquired bracket":
            assert np.argmax(v) in (0, len(v) - 1)
        elif reason == "insufficient marked-site contrast across focus":
            assert max(v) - min(v) < 8 or max(v) < 8 / 0.94
        elif reason == "spot signal did not recover after returning to focus":
            returned = read(folder / "site-shutters.json")["bursts"][-1]["local_dn"]
            assert returned < 0.94 * max(v)
        else:
            raise AssertionError(reason)
    return dict(hold=reason)


def verify_lateral_hold(folder, live, last, xy):
    rec = read(folder / "site-shutters.json")
    obs = next(
        o for o in rec["bursts"] if o["rows"][-1]["frame_id"] == last["frame_id"]
    )
    assert (
        math.dist(xy, obs["xy"]) > 3
        and live["answer"]["reason"] == "image location disagrees with the marked site"
    )
