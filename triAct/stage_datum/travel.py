"""Qualify externally bounded released XY step packets. This module has no motion interface."""

import copy
import math
import re
from .reader import canonical, sha

AXES = ("x", "y")
IDS = (
    "stage_calibration_id",
    "stage_reader_uid",
    "stage_mount_id",
    "AX03_uid",
    "AX03_boot",
    "AX03_head_uid",
    "AX03_rotor_calibration_digest",
    "AX03_commission_sha256",
    "AX04_uid",
    "AX04_boot",
    "AX04_head_uid",
    "AX04_rotor_calibration_digest",
    "AX04_commission_sha256",
    "loader_boot",
    "cassette_id",
    "loader_registration_id",
    "clearance_id",
)
EVIDENCE = (
    "kinematics",
    "cross_axis",
    "energize_alignment",
    "released_coast",
    "settling",
    "stationary_window",
    "backlash",
)
FLANKS = ("preloaded_plus", "preloaded_minus", "unresolved")


def receipt_digest(receipt):
    return sha(canonical(receipt))


def number(v, minimum=None):
    if (
        type(v) not in (int, float)
        or not math.isfinite(v)
        or (minimum is not None and v < minimum)
    ):
        raise ValueError("Invalid finite travel measurement or bound.")
    return v


def integer(v, lo, hi):
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError("Invalid integral travel bound.")
    return v


def digest(v):
    if type(v) is not str or not re.fullmatch("[0-9a-f]{64}", v):
        raise ValueError("Missing independent evidence digest.")
    return v


def identity(ids):
    if set(ids) != set(IDS) or any(
        type(v) not in (str, int) or v == "" or (type(v) is int and v < 0)
        for v in ids.values()
    ):
        raise ValueError(
            "Travel registration missing instrument or custody identities."
        )
    for k in (
        "stage_calibration_id",
        "AX03_rotor_calibration_digest",
        "AX04_rotor_calibration_digest",
        "AX03_commission_sha256",
        "AX04_commission_sha256",
    ):
        digest(ids[k])
    if (
        ids["AX03_uid"] == ids["AX04_uid"]
        or ids["AX03_head_uid"] == ids["AX04_head_uid"]
    ):
        raise ValueError(
            "Two different stage drive and removable head identities are required."
        )


def validate_reg(r):
    canonical(r)
    if r["schema"] != "triact.stage-travel-registration/1" or r["source"] not in (
        "fixture",
        "hardware",
    ):
        raise ValueError("Unknown released-travel registration.")
    identity(r["identities"])
    integer(r["max_pulses"], 1, 8)
    integer(r["max_observation_age_ms"], 1, 10000)
    integer(r["drive_period_ms"], 1, 500)
    integer(r["settle_ms"], 1, 5000)
    if set(r["basis"]) != set(EVIDENCE):
        raise ValueError("Missing mechanics, drift or released dynamics bound.")
    for m in r["basis"].values():
        if not m["document"] or m["source"] != r["source"]:
            raise ValueError("Mixed evidence in motion registration.")
        digest(m["sha256"])
    if r["source"] == "hardware" and (
        not r["authority"] or r["authority"].startswith("fixture")
    ):
        raise ValueError(
            "Physical registration requires an identified commissioning authority."
        )
    if not r["gauge_id"] or not r["limits_id"]:
        raise ValueError("Missing independent gauge or hardware motor-window record.")
    if not 0 < number(r["period_tolerance_ms"]) < r["drive_period_ms"] / 2:
        raise ValueError("Missing measured pulse train timing tolerance.")
    for k in (
        "gauge_error_mm",
        "unobserved_motion_mm",
        "settled_drift_mm",
        "grid_tolerance_mm",
    ):
        if number(r[k], 0) == 0:
            raise ValueError("Unmeasured travel uncertainty.")
    for key in (
        "initial_alignment_mm",
        "cross_alignment_mm",
        "max_coast_mm",
        "backlash_mm",
    ):
        number(r[key], 0)
    if (
        set(r["limits_mm"]) != set(AXES)
        or set(r["motor_sign"]) != set(AXES)
        or set(r["directional"]) != set(AXES)
    ):
        raise ValueError("Both stage axes must be enrolled.")
    for axis in AXES:
        lo, hi = r["limits_mm"][axis]
        if number(hi) <= number(lo) or integer(r["motor_sign"][axis], -1, 1) == 0:
            raise ValueError("Invalid travel interval or handedness.")
        if set(r["directional"][axis]) != {"-1", "1"}:
            raise ValueError("Missing bidirectional mechanics.")
        for b in r["directional"][axis].values():
            if number(b["max_mm_per_pulse"], 0) == 0:
                raise ValueError("Missing nonzero maximum transmitted travel.")
            number(b["cross_mm_per_pulse"], 0)


def step_envelope(receipt, axis, direction, pulses=1):
    """Bounds of every prefix and final endpoint, signs relative to requested physical coordinate."""
    if axis not in AXES or type(direction) is not int or direction not in (-1, 1):
        raise ValueError("Invalid physical axis or direction.")
    n = integer(pulses, 1, receipt["max_pulses"])
    b = receipt["directional"][axis][str(direction)]
    low = -receipt["initial_alignment_mm"]
    high = receipt["initial_alignment_mm"] + n * b["max_mm_per_pulse"]
    cross = receipt["cross_alignment_mm"] + n * b["cross_mm_per_pulse"]
    coast = receipt["max_coast_mm"]
    return dict(
        min_along_mm=low,
        max_along_mm=high,
        max_cross_mm=cross,
        max_coast_mm=coast,
        final_min_along_mm=low - coast,
        final_max_along_mm=high + coast,
        final_max_cross_mm=cross + coast,
        settle_ms=receipt["settle_ms"],
        max_pulses=receipt["max_pulses"],
        source=receipt["source"],
    )


def qualify(registration, records):
    """Validate an externally justified physical bound against separate gauge traces; preserve all evidence."""
    r = copy.deepcopy(registration)
    validate_reg(r)
    records = copy.deepcopy(list(records))
    seen = set()
    names = set()
    coverage = set()
    gauge = 2 * r["gauge_error_mm"] + r["unobserved_motion_mm"]
    times = [0.17, 0.50, 0.83]
    for t in records:
        key = digest(t["raw_sha256"])
        if (
            key in seen
            or t["source"] != r["source"]
            or t["gauge_id"] != r["gauge_id"]
            or t["role"] != "held-out"
            or t["registration_sha256"] != receipt_digest(r)
            or t["flank"] not in FLANKS
        ):
            raise ValueError("Invalid, repeated or unrelated held-out gauge record.")
        seen.add(key)
        payload = t["trace"]
        if key != sha(canonical(payload)):
            raise ValueError("Original independent gauge trace differs from receipt.")
        if (
            not isinstance(payload, dict)
            or not isinstance(payload["trace_id"], str)
            or not payload["trace_id"].strip()
            or payload["trace_id"] in names
        ):
            raise ValueError("Gauge trace requires a unique acquisition identifier.")
        names.add(payload["trace_id"])
        axis = t["axis"]
        d = t["direction"]
        n = t["pulses"]
        e = step_envelope(r, axis, d, n)
        if payload["conditions"] != {
            "axis": axis,
            "physical_direction": d,
            "initial_flank": t["flank"],
            "registration_sha256": t["registration_sha256"],
        }:
            raise ValueError(
                "Original gauge record disagrees with axis, registration or starting flank."
            )
        edges = payload["observed_rising_edges_ms"]
        if (
            len(edges) != n
            or any(number(t, 0) <= 0 for t in edges)
            or any(
                abs(b - a - r["drive_period_ms"]) > r["period_tolerance_ms"]
                for a, b in zip(edges, edges[1:])
            )
        ):
            raise ValueError(
                "Independent observed STEP edges differ from registered timing."
            )
        ai = AXES.index(axis)
        ci = 1 - ai
        if (
            payload["motor_sign"] != d * r["motor_sign"][axis]
            or payload["emitted_pulses"] != n
            or payload["drive_period_ms"] != r["drive_period_ms"]
        ):
            raise ValueError(
                "Measured pulse train differs from enrolled direction, count or timing."
            )
        samples = payload["samples"]
        if len(samples) < n + 6:
            raise ValueError("Incomplete physical motion trace.")
        if [s["phase"] for s in samples] != ["start", "aligned"] + ["pulse"] * n + [
            "released"
        ] + ["settled"] * (len(samples) - n - 3):
            raise ValueError(
                "Missing aligned, powered, released or settled observations."
            )
        if [s.get("emitted") for s in samples[: n + 3]] != [0, 0, *range(1, n + 1), n]:
            raise ValueError("Measurement does not cover each actual pulse prefix.")
        if [s["ms"] for s in samples] != sorted(
            set(s["ms"] for s in samples)
        ) or samples[0]["ms"] != 0:
            raise ValueError("Gauge sampling times are not ordered.")
        for sample in samples:
            number(sample["ms"], 0)
            if len(sample["xy"]) != 2:
                raise ValueError("Gauge must measure both coordinates.")
            for i, pos in enumerate(sample["xy"]):
                lo, hi = r["limits_mm"][AXES[i]]
                if not lo <= number(pos) <= hi:
                    raise ValueError(
                        "Measured gauge trace escaped the enrolled rectangle."
                    )
        if any(
            not samples[i + 1]["ms"] < t <= samples[i + 2]["ms"]
            for i, t in enumerate(edges)
        ):
            raise ValueError(
                "Prefix gauges were not bracketed by their actual STEP edges."
            )
        start = samples[0]["xy"]
        released = samples[n + 2]
        for s in samples[1 : 2 + n]:
            along = (s["xy"][ai] - start[ai]) * d
            cross = abs(s["xy"][ci] - start[ci])
            count = s["emitted"]
            b = r["directional"][axis][str(d)]
            if (
                along - gauge < -r["initial_alignment_mm"]
                or along + gauge
                > r["initial_alignment_mm"] + count * b["max_mm_per_pulse"]
                or cross + gauge
                > r["cross_alignment_mm"] + count * b["cross_mm_per_pulse"]
            ):
                raise ValueError(
                    "A measured prefix plus metrology error exceeds the energized envelope."
                )
        end = samples[n + 1]["xy"]
        for s in samples[n + 2 :]:
            if math.dist(s["xy"], end) + gauge > e["max_coast_mm"]:
                raise ValueError(
                    "Measured release excursion exceeds physical coast allowance."
                )
        stable = samples[n + 3 :]
        at = stable[0]["ms"] - released["ms"]
        if (
            not 0 <= at <= r["settle_ms"]
            or stable[-1]["ms"] - stable[0]["ms"] < r["max_observation_age_ms"]
            or any(
                math.dist(a["xy"], b["xy"]) + gauge > r["settled_drift_mm"]
                for a in stable
                for b in stable
            )
        ):
            raise ValueError(
                "Stopped position lacks the registered settling/observation window."
            )
        index = []
        for i, (lo, hi) in enumerate(r["limits_mm"][k] for k in AXES):
            bins = [lo + (hi - lo) * f for f in times]
            j = min(range(3), key=lambda j: abs(start[i] - bins[j]))
            if abs(start[i] - bins[j]) > r["grid_tolerance_mm"]:
                raise ValueError("Held-out start misses its surveyed grid.")
            index.append(j)
        coverage.add((axis, d, n, t["flank"], *index))
    expected = {
        (a, d, n, f, x, y)
        for a in AXES
        for d in (-1, 1)
        for n in {1, r["max_pulses"]}
        for f in FLANKS
        for x in range(3)
        for y in range(3)
    }
    if not expected <= coverage:
        raise ValueError(
            "Missing held-out direction, packet length, initial play or surveyed location."
        )
    return {
        **r,
        "schema": "triact.stage-travel-receipt/1",
        "registration": r,
        "records": records,
        "qualified_cases": len(coverage),
    }


def load_receipt(receipt, *, identities, source, expected_sha256):
    if digest(expected_sha256) != receipt_digest(receipt):
        raise ValueError("Independent travel-receipt digest does not match.")
    if receipt.get("source") != source or receipt.get("identities") != identities:
        raise ValueError("Travel receipt and current instrument differ.")
    normalized = qualify(receipt["registration"], receipt["records"])
    if canonical(normalized) != canonical(receipt):
        raise ValueError(
            "Travel bounds differ from independently checked registration."
        )
    return normalized


def fixture_receipt(identities):
    """Deterministic bench example with physical +X and inverted Y. Always labeled fixture."""
    import itertools

    r = dict(
        schema="triact.stage-travel-registration/1",
        source="fixture",
        identities=copy.deepcopy(identities),
        limits_mm={"x": [-8.0, 8.0], "y": [-6.0, 6.0]},
        motor_sign={"x": 1, "y": -1},
        max_pulses=8,
        max_observation_age_ms=2000,
        drive_period_ms=4,
        period_tolerance_ms=0.1,
        settle_ms=55,
        gauge_error_mm=0.00025,
        unobserved_motion_mm=0.0004,
        settled_drift_mm=0.004,
        grid_tolerance_mm=0.03,
        initial_alignment_mm=0.004,
        cross_alignment_mm=0.003,
        max_coast_mm=0.006,
        backlash_mm=0.125,
        directional={
            a: {
                str(d): dict(max_mm_per_pulse=rate, cross_mm_per_pulse=0.0005)
                for d in (-1, 1)
            }
            for a, rate in zip(AXES, (0.051, 0.064))
        },
        authority="fixture-stage-travel",
        gauge_id="fixture-orthogonal-gauge",
        limits_id="fixture-enrolled-pulse-windows",
        basis={
            k: dict(
                source="fixture",
                document="Fixture analytic bound for " + k,
                sha256=sha(k.encode()),
            )
            for k in EVIDENCE
        },
    )
    out = []
    reg_sha = receipt_digest(r)
    for j, (axis, d, n, flank, gx, gy) in enumerate(
        itertools.product(
            AXES, (-1, 1), (1, 8), FLANKS, (0.17, 0.5, 0.83), (0.17, 0.5, 0.83)
        )
    ):
        start = [-8 + 16 * gx, -6 + 12 * gy]
        ai = AXES.index(axis)
        ci = 1 - ai

        def row(ms, phase, pulses, along, cross):
            xy = start.copy()
            xy[ai] += along * d
            xy[ci] += cross
            return dict(ms=ms, phase=phase, emitted=pulses, xy=xy)

        trace = [row(0, "start", 0, 0, 0), row(2, "aligned", 0, -0.0005, 0.0001)]
        slack = (
            2
            if flank == "unresolved"
            else int(flank != ("preloaded_plus" if d > 0 else "preloaded_minus"))
        )
        for i in range(1, n + 1):
            along = max(0, i - slack) * (0.05, 0.0625)[ai]
            trace.append(row(2 + 4 * i, "pulse", i, along, 0.0001 * i))
        t = trace[-1]["ms"] + 1
        trace.append(row(t, "released", n, along + 0.001, 0.0001 * n))
        for extra in (35, 55, 2035):
            trace.append(row(t + extra, "settled", n, along + 0.002, 0.0001 * n))
        payload = dict(
            trace_id=f"fixture-gauge-{j:04}",
            samples=trace,
            conditions=dict(
                axis=axis,
                physical_direction=d,
                initial_flank=flank,
                registration_sha256=reg_sha,
            ),
            observed_rising_edges_ms=[5.5 + 4 * i for i in range(n)],
            motor_sign=d * r["motor_sign"][axis],
            emitted_pulses=n,
            drive_period_ms=4,
        )
        out.append(
            dict(
                raw_sha256=sha(canonical(payload)),
                source="fixture",
                gauge_id=r["gauge_id"],
                registration_sha256=reg_sha,
                role="held-out",
                flank=flank,
                axis=axis,
                direction=d,
                pulses=n,
                trace=payload,
            )
        )
    return qualify(r, out)
