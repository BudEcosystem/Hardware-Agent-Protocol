"""Review compact dark features across independently located, original specimen exposures."""

import hashlib
import json
import math
from pathlib import Path
import re

import cv2
import numpy as np

from triAct.camera.owner import advanced
from triAct.stage_datum.observation import DIGEST
from triAct.stage_datum.replay import verify_archive

from .camera_focus import CAMERA_FIELDS, timestamp
from .specimen_region import accepted_source
from .spot_vision import FieldQuality, features, mark_hypotheses, unique_match


def validate_request(args):
    keys = args.get("frame_keys")
    drop = args.get("minimum_drop")

    def key(v):
        return isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,96}", v)

    if (
        not isinstance(keys, list)
        or len(keys) != 2
        or not all(key(k) for k in keys)
        or keys[0] == keys[1]
        or ("reference_key" in args and not key(args["reference_key"]))
        or type(drop) not in (int, float)
        or not 0 < drop < 1
    ):
        raise ValueError(
            "Choose two different capture keys and a contrast threshold between zero and one."
        )
    if "box" in args:
        b = args["box"]
        if (
            not isinstance(b, list)
            or len(b) != 4
            or any(type(v) is not int for v in b)
            or min(b[:2]) < 0
            or not all(192 <= v <= 1024 for v in b[2:])
        ):
            raise ValueError(
                "Use a native X, Y, width, height box with sides from 192 to 1024."
            )


def controls(frame):
    location = frame["carriage_location"]
    scope = location["scope"]
    seat = frame["objective_identity"]
    return (
        location["travel_sha256"],
        scope["fingerprint"],
        scope["custody"],
        scope["objective"],
        seat["barrel_id"],
        seat["registration"],
        [seat["before"][k] for k in ("uid", "boot", "seat_epoch", "service_epoch")],
        [frame["sensor"][k] for k in CAMERA_FIELDS],
        {
            a: (
                {k: s[k] for k in ("uid", "boot", "clutch_epoch") if k in s}
                if a in ("AX01", "AX03", "AX04")
                else s
            )
            for a, s in scope["spindles"].items()
        },
    )


def check_series(frames):
    previous, last_time = None, -math.inf
    baseline = controls(frames[0])
    operations, ids, photos = set(), set(), set()
    for frame in frames:
        m, loc = frame["sensor"], frame["carriage_location"]
        stamp = (m["sequence"], m["device_timestamp_us"])
        barrier = (m["barrier_sequence"], m["barrier_device_timestamp_us"])
        if (
            controls(frame) != baseline
            or stamp == (None, None)
            or m["operation_id"] in operations
            or m["frame_id"] in ids
            or not advanced(previous, barrier)
            or not advanced(barrier, stamp)
            or not last_time <= timestamp(m["request_utc"]) <= timestamp(m["pull_utc"])
        ):
            raise ValueError(
                "Survey exposures must be fresh and share the same slide, camera and dry optical setup."
            )
        operations.add(m["operation_id"])
        ids.add(m["frame_id"])
        for name in ("before", "after"):
            digest = loc[name]["stage"]["sample_sha256"]
            if digest in photos:
                raise ValueError(
                    "A carriage acquisition was reused across specimen exposures."
                )
            photos.add(digest)
        previous, last_time = stamp, timestamp(m["pull_utc"])


def read_frame(directory, frame, drop, box):
    if not frame.get("carriage_location"):
        raise ValueError(
            "Select a specimen exposure captured at a verified stage waypoint."
        )
    # The command journal and camera sidecar must name the same original.
    _, raw = accepted_source(
        directory, [dict(frame, kind="frame")], frame["frame_id"], frame["pixel_sha256"]
    )
    loc = frame["carriage_location"]
    for name in ("before", "after"):
        obs = loc[name]
        s = obs["stage"]
        digest = s["sample_sha256"]
        if (
            not DIGEST.fullmatch(digest)
            or obs["archive"] != f"stage-datum/{digest}.zip"
        ):
            raise ValueError("Invalid carriage archive name in specimen receipt.")
        path = Path(directory) / "stage-datum" / (digest + ".zip")
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("Invalid carriage evidence path.")
        verify_archive(path, s)
        if (
            obs["xy_mm"] != [s["x_mm"], s["y_mm"]]
            or obs["radius_mm"] < s["uncertainty_mm"]
            or math.dist(obs["xy_mm"], loc["target_mm"]) + obs["radius_mm"]
            > loc["tolerance_mm"]
        ):
            raise ValueError(
                "The archived carriage measurement does not support this field location."
            )
    width, height = frame["sensor"]["width"], frame["sensor"]["height"]
    if box is None:
        w, h = min(width, 512), min(height, 512)
        box = [(width - w) // 2, (height - h) // 2, w, h]
    x, y, w, h = box
    if min(w, h) < 192 or x + w > width or y + h > height:
        raise ValueError(
            "Select an analysis area of at least 192 × 192 within the acquired sensor frame."
        )
    view = features(
        raw[y : y + h, x : x + w],
        dict(box_xywh=box, valid_bits=frame["sensor"]["valid_bits"]),
        drop,
    )
    return view


def patches(first, other):
    """Find a signed shift from distinct texture patches, excluding candidate spots."""
    a, b = first["cells"], other["cells"]
    if a.shape != b.shape:
        raise FieldQuality("The two native analysis areas have different dimensions.")
    h, w = a.shape
    side = max(20, min(h, w) // 6)
    outside = np.zeros((h, w), np.uint8)
    for x, y, sw, sh in first["excluded"]:
        outside[max(0, y - 3) : y + sh + 3, max(0, x - 3) : x + sw + 3] = 1
    found = []
    for y in np.linspace(0, h - side, 4).astype(int):
        for x in np.linspace(0, w - side, 4).astype(int):
            crop = a[y : y + side, x : x + side]
            if np.any(outside[y : y + side, x : x + side]) or crop.std() < 0.008:
                continue
            score = cv2.matchTemplate(b, crop, cv2.TM_CCOEFF_NORMED)
            _, peak, _, (u, v) = cv2.minMaxLoc(score)
            score[max(0, v - 3) : v + 4, max(0, u - 3) : u + 4] = -1
            margin = peak - float(score.max())
            if peak >= 0.80 and margin >= 0.08:
                found.append(
                    dict(
                        origin=[int(x), int(y)],
                        delta=[int(u - x), int(v - y)],
                        correlation=peak,
                        margin=margin,
                    )
                )
    if len(found) < 3:
        raise FieldQuality(
            "Fewer than three independent background patches identified this field."
        )
    d = np.array([p["delta"] for p in found])
    # A second coherent population would also explain the images.
    groups = {
        tuple(np.flatnonzero(np.linalg.norm(d - vec, axis=1) <= 1.05)) for vec in d
    }
    ranked = sorted(groups, key=len, reverse=True)
    best = ranked[0]
    if (
        len(best) < 3
        or len(best) * 4 < len(found) * 3
        or any(len(g) >= 3 and not set(g).intersection(best) for g in ranked[1:])
    ):
        raise FieldQuality(
            "Spatially distinct background patches disagree about field displacement."
        )
    origin = np.array([found[i]["origin"] for i in best], np.float32)
    if cv2.contourArea(cv2.convexHull(origin)) < side**2:
        raise FieldQuality(
            "The corroborating background patches have insufficient two-dimensional spread."
        )
    return np.median(d[list(best)], axis=0) * 2, [found[i] for i in best]


def registration(first, other):
    delta, fwd = patches(first, other)
    reverse, rev = patches(other, first)
    if np.linalg.norm(delta + reverse) > 2:
        raise FieldQuality("Forward and reverse field translations disagree.")
    return dict(shift_xy_px=((delta - reverse) / 2).tolist(), forward=fwd, reverse=rev)


def pair_result(directory, frames, drop, box):
    first, second = frames
    a, b = (f["carriage_location"] for f in frames)
    if (
        a["position_key"] != b["position_key"]
        or a["target_mm"] != b["target_mm"]
        or a["scope"] != b["scope"]
    ):
        raise ValueError(
            "The repeated exposure must retain its waypoint, focus, slide and spindle states."
        )
    views = [read_frame(directory, f, drop, box) for f in frames]
    alignment = registration(*views)
    if math.hypot(*alignment["shift_xy_px"]) > 2.0:
        raise FieldQuality(
            "The field moved between the two stationary specimen exposures."
        )
    marks = []
    for spot in views[0]["spots"]:
        i = unique_match(
            spot, views[1]["spots"], views[0]["spots"], alignment["shift_xy_px"]
        )
        if i is not None:
            other = views[1]["spots"][i]
            marks.append(
                dict(
                    **spot,
                    repeat_xy=other["xy"],
                    score=min(spot["peak_drop"], other["peak_drop"]),
                )
            )
    marks.sort(key=lambda s: (-s["score"], s["xy"]))
    return views[0], marks, alignment


def inspect(directory, frames, *, minimum_drop, box=None, reference_frames=()):
    """Both return observations and the reference pair are derived from the original files."""
    all_frames = [*reference_frames, *frames]
    if any(not f.get("carriage_location") for f in all_frames):
        raise ValueError(
            "Metric inspection requires two waypoint-bound exposures per field."
        )
    check_series(all_frames)
    last = frames[-1]["carriage_location"]
    sources = [
        dict(
            command_key=f["command_key"],
            frame=f["frame"],
            frame_id=f["frame_id"],
            pixel_sha256=f["pixel_sha256"],
            before_sha256=f["carriage_location"]["before"]["stage"]["sample_sha256"],
            after_sha256=f["carriage_location"]["after"]["stage"]["sample_sha256"],
        )
        for f in frames
    ]
    result = dict(
        configuration_sha256=hashlib.sha256(
            json.dumps(
                controls(frames[0]),
                sort_keys=True,
                allow_nan=False,
                separators=(",", ":"),
            ).encode()
        ).hexdigest(),
        position_key=last["position_key"],
        target_mm=last["target_mm"],
        xy_mm=last["after"]["xy_mm"],
        uncertainty_mm=last["after"]["radius_mm"],
        travel_sha256=last["travel_sha256"],
        custody=last["scope"]["custody"],
        objective=last["scope"]["objective"],
        sources=sources,
        minimum_drop=minimum_drop,
        requested_box=box,
        marks=[],
        score=None,
    )
    try:
        current, marks, alignment = pair_result(directory, frames, minimum_drop, box)
        result.update(
            status="observed",
            marks=marks,
            score=marks[0]["score"] if marks else 0,
            box=current["box"],
            stationary_alignment=alignment,
        )
        if reference_frames:
            baseline, prior, _ = pair_result(
                directory, reference_frames, minimum_drop, box
            )
            if (
                last["position_key"]
                == reference_frames[0]["carriage_location"]["position_key"]
            ):
                raise ValueError("A revisit needs a newly verified waypoint.")
            result["reference_sources"] = [f["frame_id"] for f in reference_frames]
            alignment = registration(baseline, current)
            delta = np.array(alignment["shift_xy_px"])
            matched = []
            strongest = "unresolved"
            for k, mark in enumerate(prior):
                if np.linalg.norm(delta) >= 6:
                    options = mark_hypotheses(
                        mark, prior, dict(box=current["box"], spots=marks), delta
                    )
                    if len(options) != 1:
                        continue
                    origin, i = next(iter(options.items()))
                else:
                    i = unique_match(mark, marks, prior, delta)
                    origin = "insufficient_image_shift"
                if i is not None:
                    matched.append(
                        dict(reference_index=k, current_index=i, behavior=origin)
                    )
                    if k == 0:
                        strongest = (
                            "image_fixed" if origin == "image_fixed" else "reobserved"
                        )
            result.update(
                revisit_alignment=alignment,
                matched=matched,
                status=strongest,
            )
            if strongest == "image_fixed":
                result["reason"] = (
                    "The strongest original mark stayed fixed on the sensor while the surrounding field texture moved."
                )
            if result["status"] == "unresolved":
                result["reason"] = (
                    "The strongest original compact feature had no unique matching feature in the return exposure."
                )
    except FieldQuality as exc:
        result.update(status="unresolved", score=None, reason=str(exc))
    return result


def replay_run(directory):
    """Recompute field marks and image-registration decisions from a saved acquisition directory."""
    directory = Path(directory)
    frames = {}
    results = []
    for line in (directory / "events.jsonl").read_text().splitlines():
        event = json.loads(line)
        if event["kind"] == "frame" and event.get("carriage_location"):
            if event["frame_id"] in frames:
                raise ValueError("Repeated specimen frame identity in the run.")
            frames[event["frame_id"]] = event
        if stored := event.get("metric_field"):
            pair = [frames[s["frame_id"]] for s in stored["sources"]]
            reference = [frames[k] for k in stored.get("reference_sources", [])]
            rebuilt = inspect(
                directory,
                pair,
                minimum_drop=stored["minimum_drop"],
                box=stored["requested_box"],
                reference_frames=reference,
            )
            if not equivalent(stored, rebuilt):
                raise ValueError(
                    f"Original images disagree with the field review at event {event['seq']}."
                )
            results.append(
                dict(
                    seq=event["seq"],
                    status=rebuilt["status"],
                    xy_mm=rebuilt["xy_mm"],
                    marks=len(rebuilt["marks"]),
                    score=rebuilt["score"],
                )
            )
    if not results:
        raise ValueError("No reviewed, waypoint-bound specimen fields in this run.")
    return results


def equivalent(expected, measured):
    if isinstance(expected, dict) and isinstance(measured, dict):
        return expected.keys() == measured.keys() and all(
            equivalent(v, measured[k]) for k, v in expected.items()
        )
    if isinstance(expected, list) and isinstance(measured, list):
        return len(expected) == len(measured) and all(
            equivalent(x, y) for x, y in zip(expected, measured)
        )
    if type(expected) is float and type(measured) is float:
        return math.isclose(expected, measured, rel_tol=2e-5, abs_tol=2e-5)
    return type(expected) is type(measured) and expected == measured


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Recalculate a saved field survey from native camera and carriage originals."
    )
    parser.add_argument("run_directory", type=Path)
    print(
        json.dumps(
            replay_run(parser.parse_args().run_directory), indent=2, allow_nan=False
        )
    )
