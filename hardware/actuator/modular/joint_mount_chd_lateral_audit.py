"""Rebuild stage targets, independent donor-image correlations and all XY return movements."""

import json
import math
from itertools import combinations

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from bead_volume import CENTER, SCALE
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_lateral_trial import FILE, frozen
from joint_mount_chd_lateral_transfer import specification
from joint_mount_chd_native_spot import refine
from joint_mount_chd_site_transfer import DONORS
from joint_mount_chd_strip_audit import burst_for, read, digest

PIN = "feca509eccb3a265acffceef9dd3dee627a2f3fd37e3e27113ef26cd235c47dc"
TRANSFER_PIN = "de0bb1f7003bdad18a7711cf8d4e005cf234d07db5b2dd5aad122ea0ee68560d"


def enrollment(folder):
    path = folder / "lateral-enrollment.json"
    if folder.name.startswith(("rate100-", "rate250-", "native-rate", "offset-", "indexed-offset-")):
        from joint_mount_chd_reference_audit import rate_enrollment

        return rate_enrollment(folder.name)
    if (folder / "reference-transport.json").exists():
        from joint_mount_chd_reference_audit import enrollment as reference_enrollment
        return reference_enrollment()
    if (folder / "section-tracking.json").exists():
        from joint_mount_chd_section_trial import FILE as SECTION, INITIAL, frozen as section_spec

        first = folder.name.startswith("section-")
        path = INITIAL if first else SECTION
        pin = "08fde8f9ed7acead9afbf87a1e850fb03da6895ebd1d9b60909f48c955987b29" if first else "f11a3d813057f350e53f38467b48c9d7901380bb40d63aab85d10106079e7069"
        spec, expected = read(path), section_spec(first=first)
    elif (folder / "parked-gate.json").exists():
        from joint_mount_chd_parked_trial import FILE as PARKED, frozen as parked_spec

        path, pin = (
            PARKED,
            "cde0a6b0f0470703ad7a7e440fbb0624e50a01850ce21db9fbc07b22004c6280",
        )
        spec, expected = read(path), parked_spec()
    elif (folder / "registered-grid.json").exists():
        from joint_mount_chd_registered_grid_trial import (
            FILE as GRID,
            frozen as grid_spec,
        )

        path, pin = (
            GRID,
            "0fb641bd9c331dc828756cbb2be02f52ac3099901f1fbcc5e4da09d082cac27e",
        )
        spec = read(path)
        expected = grid_spec()
    elif path.exists():
        pin = (folder / "lateral-enrollment.sha256").read_text().strip()
        spec = read(path)
        expected = specification({k: v["session"] for k, v in spec["cases"].items()})
    else:
        path, pin = FILE, PIN
        spec = read(path)
        expected = frozen()
    assert (
        digest(path) == pin
        and {k: v for k, v in spec.items() if k != "time"} == expected
    )
    return path, pin


def enrolled_task(folder):
    path, _ = enrollment(folder)
    name = folder.name
    if name.startswith("grid-seat-"):
        from joint_mount_chd_seat_trial import CASES
        from joint_mount_chd_reference_audit import transport

        transport(folder)
        name = CASES[name]
    return read(path)["cases"][name]


def pixels(raw, xy):
    a = decoded(raw)
    i = RegularGridInterpolator((np.arange(48), np.arange(48)), a)
    return i([(xy[1] + y, xy[0] + x) for y in range(-6, 7) for x in range(-6, 7)])


def verify_moves(folder, live):
    task = enrolled_task(folder)
    rec = read(folder / "lateral-readback.json")
    records = rec["corrections"]
    moves = {
        i: c
        for i, c in enumerate(live["calls"])
        if c["name"] == "turn_knob" and c["args"]["knob"] in ("stage_x", "stage_y")
    }
    if (folder / "registered-grid.json").exists():
        from joint_mount_chd_detector_audit import check_sampling

        for i in check_sampling(folder, live):
            moves.pop(i)
    commands = [t for t in live["trace"] if t.get("action") in ("stage_x", "stage_y")]
    indexes = {
        c["result"][-1]["frame_id"]: i
        for i, c in enumerate(live["calls"])
        if c["name"] == "stream_frames"
    }
    shots = live["transmission"]["exposure_dials"]
    extras = set()
    done = set()
    for r, t in zip(records, commands, strict=True):
        k = t["action"]
        j = ("stage_x", "stage_y").index(k)
        obs = json.loads(t["prompt"][t["prompt"].index("{") :])
        assert obs["frame_id"] == r["initial_frame"] and r["axis"] == k
        target = (
            task["mark"]["stage_deg"][j] + (task["mark"]["xy"][j] - CENTER) / SCALE[j]
        )
        assert math.isclose(r["target_deg"], target, abs_tol=1e-10)
        initial = shots[r["initial_frame"]]
        first = shots[r["first_frame"]]
        i = indexes[r["first_frame"]] - 2
        assert moves[i]["args"] == dict(knob=k, target_deg=round(target, 3))
        assert all(abs(first[a] - initial[a]) <= 0.1 for a in initial if a != k)
        done.add(i)
        if abs(first[k] - target) > 0.1:
            if "final_frame" not in r:
                assert (
                    live["answer"]["outcome"] == "unresolved"
                    and live["answer"]["frame_id"] == r["first_frame"]
                )
                continue
            final = shots[r["final_frame"]]
            j = indexes[r["final_frame"]] - 2
            corrected = round(round(target, 3) + target - first[k], 3)
            assert j > i and (target - first[k]) * (first[k] - initial[k]) > 0
            assert (
                moves[j]["args"] == dict(knob=k, target_deg=corrected)
                and corrected == r["correction_command_deg"]
            )
            assert all(abs(final[a] - initial[a]) <= 0.1 for a in initial if a != k)
            assert abs(final[k] - target) <= 0.1 or (
                live["answer"]["outcome"] == "unresolved"
                and live["answer"]["frame_id"] == r["final_frame"]
            )
            extras.add(j)
            done.add(j)
        else:
            assert "final_frame" not in r
    assert done == set(moves)
    return extras


def verified_matches(folder, live):
    task = enrolled_task(folder)
    mark = task["mark"]
    donor = []
    for f, xy in zip(
        [f for f in task["files"] if f.endswith(".png")],
        task["shutter_xy"],
        strict=True,
    ):
        p = DONORS / task["donor"] / f
        assert digest(p) == task["files"][f]
        donor.append(pixels(p.read_bytes(), xy))
    matches = read(folder / "lateral-readback.json")["matches"]
    trace_by_id = {t["frame_id"]: t for t in live["trace"] if "visual_measurement" in t}
    verified = {}
    for r in matches:
        fid = r["frame_id"]
        primary = trace_by_id[fid]
        assert fid not in verified
        assert (
            primary["visual_measurement"]["status"] == "located"
            or primary["native_spot_fit"]["reason"]
            == "model and native positions differ"
        )
        burst, raw = burst_for(folder, live, fid)
        pose = live["transmission"]["exposure_dials"][fid]
        xy = [
            mark["xy"][j] - (pose[k] - mark["stage_deg"][j]) * SCALE[j]
            for j, k in enumerate(("stage_x", "stage_y"))
        ]
        assert xy == r["mark_xy"] and r["frames"] == [f["frame_id"] for f in burst]
        centers = []
        confidence = []
        failure = None
        for i, b in enumerate(raw):
            row = r["rows"][i]
            fit, detail = refine(b, dict(status="located", x=xy[0], y=xy[1]))
            assert fit == row["native"] and detail == row["detail"]
            if fit["status"] != "located":
                failure = "native spot disagrees with registered feature"
                break
            v = [fit["x"], fit["y"]]
            centers.append(v)
            a = pixels(b, v)
            correlations = [float(np.corrcoef(a, s)[0, 1]) for s in donor]
            np.testing.assert_allclose(
                correlations, row["donor_correlation"], atol=1e-12, rtol=0
            )
            confidence.extend(correlations)
            assert math.isclose(math.dist(v, xy), row["mark_distance_px"])
            if math.dist(v, xy) > 2.5 or min(correlations) < 0.8:
                failure = "live spot differs from donor registration or image"
                break
        if not failure and any(
            math.dist(a, b) > 0.75 for a, b in combinations(centers, 2)
        ):
            failure = "registered spot moved during stationary shutters"
        assert len(r["rows"]) == i + 1 and r["reason"] == failure
        if failure:
            assert (
                live["answer"]["reason"] == failure
                and live["answer"]["frame_id"] == fid
            )
            verified[fid] = dict(status="hold")
            continue
        centered = all(
            math.dist(c, (CENTER, CENTER)) <= 1.5
            for c in centers + [f["bead_center_px"] for f in burst]
        )
        nexts = [
            t
            for t in live["trace"]
            if "choices" in t
            and json.loads(t["prompt"][t["prompt"].index("{") :])["frame_id"] == fid
        ]
        if not nexts:
            assert (
                not centered
                and live["answer"]["reason"]
                == "final shutters do not center the registered feature"
                and live["answer"]["frame_id"] == fid
            )
            verified[fid] = dict(status="hold")
            continue
        for t in nexts:
            obs = json.loads(t["prompt"][t["prompt"].index("{") :])
            evt = obs["registered_stage"]
            assert (
                obs["center"] == evt["registered_xy_px"] == xy
                and evt["frame_id"] == fid
            )
            assert (
                centers == evt["observed_centroids_px"]
                and centered == evt["all_shutters_centered"]
            )
            assert math.isclose(min(confidence), evt["minimum_patch_correlation"])
            if t.get("action") in ("finish", "report_exposure_limit"):
                assert centered
        verified[fid] = dict(status="located", x=xy[0], y=xy[1])
    for fid in set(trace_by_id) - set(verified):
        assert (
            live["answer"]["outcome"] == "unresolved"
            and live["answer"]["frame_id"] == fid
            and trace_by_id[fid]["visual_measurement"]["status"] == "hold"
        )
    return verified
