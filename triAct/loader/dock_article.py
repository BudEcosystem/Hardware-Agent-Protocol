"""Assess external first-article docking gauge traces, without operating an instrument."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re

from .dock_qualification import load

SHA = re.compile(r"[0-9a-f]{64}")
PHASES = {
    "load": ("free", "held", "load_insert", "parked_held", "clear"),
    "return": ("free", "held", "return_grip", "return_pull", "parked_held", "clear"),
}
FAILURES = {
    "outside",
    "lost_receiver",
    "lost_park",
    "jam",
    "both_contacts",
    "clip_error",
    "power_loss",
    "lost_sampler",
}
CONTACTS = (
    "retracted",
    "seated",
    "focus_clear",
    "clip_open",
    "clip_closed",
    "xy_power",
    "ext_power",
    "extending",
    "exchange_request",
    "power_ok",
    "sampler_alive",
)


def challenge_seen(kind, row, radius, uncertainty, capture):
    """Denial alongside an independently recorded challenge to the active system."""
    if kind == "outside":
        return radius - uncertainty > capture
    if kind == "lost_receiver":
        return row["seated"] == "0"
    if kind == "lost_park":
        return row["focus_clear"] == "0"
    if kind == "jam":
        return (row["retracted"], row["seated"]) == ("0", "0")
    if kind == "both_contacts":
        return (row["retracted"], row["seated"]) == ("1", "1")
    if kind == "clip_error":
        return row["clip_open"] == row["clip_closed"]
    if kind == "power_loss":
        return row["power_ok"] == "0"
    return kind == "lost_sampler" and row["sampler_alive"] == "0"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def bounded(v, lo, hi):
    require(
        type(v) in (int, float) and math.isfinite(v) and lo <= v <= hi,
        "Survey scalar outside its declared finite interval",
    )
    return float(v)


def blob(base, entry):
    name = entry["file"]
    require(
        isinstance(name, str)
        and Path(name).name == name
        and SHA.fullmatch(entry["sha256"]),
        "Use a local file name and SHA-256 for each original",
    )
    path = base / name
    require(
        not path.is_symlink() and path.is_file() and path.stat().st_size <= 32_000_000,
        "Missing or oversized original record",
    )
    raw = path.read_bytes()
    require(
        hashlib.sha256(raw).hexdigest() == entry["sha256"],
        "An original gauge record or certificate has changed",
    )
    return raw


def assess(path, expected_source):
    path = Path(path)
    m = json.loads(path.read_text())
    require(
        m["schema"] == "triact.loader.dock-article/1"
        and m["source"] == expected_source
        and expected_source in ("hardware", "fixture"),
        "Select the independently established survey source",
    )
    design = load()
    require(
        m["design_sha256"] == design["design_sha256"],
        "Gauge records belong to a different locating design",
    )
    for k in (
        "article_id",
        "stand_id",
        "loader_uid",
        "cassette_id",
        "stage_reader_uid",
        "stage_mount_id",
        "gauge_uid",
        "force_gauge_uid",
    ):
        require(isinstance(m[k], str) and 0 < len(m[k]) <= 128, "Missing " + k)
    for k in (
        "stage_calibration_sha256",
        "fixture_setup_sha256",
        "independent_interlock_sha256",
    ):
        require(
            isinstance(m[k], str) and SHA.fullmatch(m[k]),
            "Missing commissioning digest " + k,
        )
    for k in ("dimensional_certificate", "force_certificate", "interlock_drawings"):
        blob(path.parent, m[k])
    bound = design["design_limits"]
    u = bounded(m["gauge_radial_uncertainty_mm"], 1e-5, 0.009)
    test_load = bounded(m["specified_lateral_proof_n"], 20, 1000)
    center = [bounded(q, -20, 20) for q in m["target_gauge_xy_mm"]]
    require(len(center) == 2, "Supply the lateral gauge datum in millimeters")
    seen = set()
    positives = {d: set() for d in PHASES}
    negatives = set()
    worst = 0.0
    minforce = math.inf
    for trace in m["traces"]:
        raw = blob(path.parent, trace)
        require(trace["sha256"] not in seen, "Repeated independent trace")
        seen.add(trace["sha256"])
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf8"))))
        require(len(rows) >= 2, "A single snapshot cannot qualify an exchange")
        last = -1.0
        segments = []
        start = None
        proof = 0.0
        for row in rows:
            for k in CONTACTS:
                require(row[k] in ("0", "1"), "Ambiguous contact value")
            require(
                row["gauge_uid"] == m["gauge_uid"]
                and row["force_gauge_uid"] == m["force_gauge_uid"],
                "Instrument substitution within a trace",
            )
            t = bounded(float(row["time_ms"]), 0, 1e9)
            require(t > last, "Nonmonotonic independent recording")
            last = t
            radius = math.dist(
                [bounded(float(row[k]), -100, 100) for k in ("x_mm", "y_mm")], center
            )
            if start is None:
                start = (float(row["x_mm"]) - center[0], float(row["y_mm"]) - center[1])
            dist = radius + u
            load_n = bounded(float(row["lateral_load_n"]), 0, 2000)
            phase = row["phase"]
            if not segments or segments[-1] != phase:
                segments.append(phase)
            form = trace["kind"]
            if form in FAILURES:
                require(
                    row["challenge"] == form
                    and row["exchange_request"] == "1"
                    and challenge_seen(
                        form, row, radius, u, bound["capture_radius_mm"]
                    ),
                    "No observed fault input challenged an exchange request",
                )
                require(
                    row["extending"] == "0"
                    and row["xy_power"] == "0"
                    and row["ext_power"] == "0",
                    "A denied challenge permitted extension or drive power",
                )
                continue
            require(
                form in PHASES and phase in PHASES[form],
                "Unknown phase in positive transfer",
            )
            require(
                row["challenge"] == "none"
                and row["power_ok"] == "1"
                and row["sampler_alive"] == "1",
                "Positive trace contains a fault or missing sampler",
            )
            if phase == "free":
                require(
                    row["focus_clear"] == "1"
                    and row["retracted"] == "1"
                    and row["seated"] == "0"
                    and row["xy_power"] == "0"
                    and row["ext_power"] == "0"
                    and row["extending"] == "0",
                    "Invalid pre-entry witnesses",
                )
            elif phase == "clear":
                require(
                    row["retracted"] == "1"
                    and row["seated"] == "0"
                    and row["focus_clear"] == "1"
                    and row["ext_power"] == "0"
                    and row["extending"] == "0",
                    "Incomplete de-energized return",
                )
            else:
                require(
                    row["focus_clear"] == "1"
                    and (row["retracted"], row["seated"], row["xy_power"])
                    == ("0", "1", "0"),
                    "Loss of retained pose, optical clearance or XY inhibit",
                )
                require(
                    dist <= bound["seated_radial_error_mm"],
                    "Gauge location plus uncertainty exceeds mechanical seat tolerance",
                )
                worst = max(worst, dist)
                proof = max(proof, load_n)
                if phase in ("load_insert", "return_pull", "return_grip"):
                    wanted_open = phase != "return_grip"
                    require(
                        (row["clip_open"] == "1") == wanted_open
                        and (row["clip_closed"] == "1") != wanted_open
                        and row["ext_power"] == "1"
                        and row["extending"] == "1",
                        "Clip or extension failed the transfer-specific contact condition",
                    )
                elif phase == "held":
                    require(
                        row["ext_power"] == "0" and row["extending"] == "0",
                        "Extension started before verified custody and the clip phase",
                    )
                elif phase == "parked_held":
                    require(
                        row["ext_power"] == "0"
                        and row["extending"] == "0"
                        and row["clip_closed"] == "1"
                        and row["clip_open"] == "0",
                        "Releasing before the clip was closed and power withdrawn",
                    )
        form = trace["kind"]
        if form in FAILURES:
            require(
                segments == ["inhibit"],
                "Fault challenge must cover the observed inhibited interval",
            )
            if form == "outside":
                require(
                    math.hypot(*start) - u > bound["capture_radius_mm"],
                    "Outside challenge is inside the uncertainty band",
                )
            negatives.add(form)
        else:
            require(
                tuple(segments) == PHASES[form],
                "Transfer is missing a gauge/control phase",
            )
            r = math.hypot(*start)
            require(
                r - u >= 0.43 and r + u <= bound["capture_radius_mm"],
                "Edge trial does not bracket the enrolled approach radius",
            )
            octant = math.degrees(math.atan2(start[1], start[0])) % 360
            angle = round(octant / 45) % 8
            require(
                abs((octant - angle * 45 + 180) % 360 - 180) <= 4,
                "Edge trial is off its registered direction",
            )
            require(
                proof >= test_load,
                "No independent lateral proof load in the seated trace",
            )
            positives[form].add(angle)
            minforce = min(minforce, proof)
    require(
        all(len(a) == 8 for a in positives.values()) and negatives == FAILURES,
        "Cover eight directions for loading and return plus all eight independent inhibit challenges",
    )
    return dict(
        schema="triact.loader.dock-article-assessment/1",
        source=expected_source,
        article=m["article_id"],
        input_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        trace_count=len(seen),
        worst_seated_radial_including_gauge_mm=worst,
        smallest_peak_lateral_proof_n=minforce,
        hardware_motion_authorized=False,
        scope="Sampled external records. Independent raw origin, stop-time, structural strength between samples, safety circuit and physical load case require separate examination.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("--source", choices=("hardware", "fixture"), required=True)
    args = p.parse_args()
    print(json.dumps(assess(args.manifest, args.source), indent=2))
