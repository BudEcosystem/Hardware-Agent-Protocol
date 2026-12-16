"""Qualify the independent park switch against a complete, externally gauged Z sweep."""

import hashlib
import json
import math
from pathlib import Path
import time


def load_survey(path, expected_digest, reference, *, test_fixture=False):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_digest:
        raise ValueError(
            "Focus park survey hash disagrees with the instrument profile."
        )
    report = json.loads(data)
    expected = "fixture" if test_fixture else "measured"
    if (
        report.get("schema") != "triact.focus-park/1"
        or report.get("evidence") != expected
        or not all(
            isinstance(report.get(k), str) and report[k].strip()
            for k in ("station_id", "qualification_id", "gauge_id")
        )
        or any(report.get(k) != reference[k] for k in ("uid", "mount_id", "scope_id"))
    ):
        raise ValueError(
            "Park survey instrument, independent gauge or evidence does not match."
        )
    survey_time, expires = report.get("surveyed_utc"), report.get("expires_utc")
    error = report.get("uncertainty_mm")
    if not all(
        type(v) in (int, float) and math.isfinite(v)
        for v in (error, survey_time, expires)
    ):
        raise ValueError(
            "Park survey requires finite uncertainty, measurement and expiry times."
        )
    if not 0 < error or not survey_time <= time.time() < expires:
        raise ValueError(
            "Park survey is expired or lacks a positive position uncertainty."
        )
    bounds = []
    for name in ("rising", "falling"):
        rows = report.get(name)
        if not isinstance(rows, list) or len(rows) < 3:
            raise ValueError("Park survey requires two independent traversals.")
        for row in rows:
            if (
                not isinstance(row, list)
                or len(row) != 2
                or type(row[0]) not in (int, float)
                or not math.isfinite(row[0])
                or row[1] not in ("inside", "outside")
            ):
                raise ValueError(
                    "Each settled survey sample needs a gauge reading and switch state."
                )
        if name == "falling":
            rows = rows[::-1]
        if (
            rows[0][0] > -6.5
            or rows[-1][0] < 2.5
            or any(not 0 < b[0] - a[0] <= 0.100001 for a, b in zip(rows, rows[1:]))
        ):
            raise ValueError(
                "Each pass must span the modeled travel at 0.10 mm spacing or finer."
            )
        inside = [i for i, row in enumerate(rows) if row[1] == "inside"]
        if (
            len(inside) < 2
            or inside[0] == 0
            or inside[-1] == len(rows) - 1
            or len(inside) != inside[-1] - inside[0] + 1
        ):
            raise ValueError(
                "Park switch must close in one bounded interval on each traversal."
            )
        bounds.append((rows[inside[0] - 1][0] - error, rows[inside[-1] + 1][0] + error))
    lo, hi = min(r[0] for r in bounds), max(r[1] for r in bounds)
    if lo < -3.9 or hi > -1.8 or max(r[0] for r in bounds) >= min(r[1] for r in bounds):
        raise ValueError(
            "Park switch uncertainty or hysteresis extends beyond the homing start band."
        )
    return dict(
        station_id=report["station_id"],
        qualification_id=report["qualification_id"],
        survey_sha256=expected_digest,
        lo_mm=lo,
        hi_mm=hi,
        expires_utc=expires,
    )
