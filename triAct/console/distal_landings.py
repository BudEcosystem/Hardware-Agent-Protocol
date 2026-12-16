"""Validate directional phase enrolment against released gateway receipts and original distal samples."""

from collections import defaultdict
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import ZipFile


def write_landing_survey(path, control, journeys):
    """Package the original completed, single-pulse motion receipts from independent enrolment."""
    path = Path(path)
    raw = (
        json.dumps(
            {"format": 1, "control": control, "journeys": journeys},
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode()
    path.write_bytes(raw)
    return {"path": path.name, "sha256": hashlib.sha256(raw).hexdigest()}


def original(directory, w):
    h = w["sample_sha256"]
    if not isinstance(h, str) or not re.fullmatch("[0-9a-f]{64}", h):
        raise ValueError("Invalid distal sample hash.")
    payload = (directory / (h + ".zip")).read_bytes()
    if hashlib.sha256(payload).hexdigest() != h:
        raise ValueError("Distal sample archive SHA-256 mismatch.")
    with ZipFile(BytesIO(payload)) as z:
        data = json.loads(z.read("measurement.json"))
        if not any(
            n.startswith("originals/") and z.getinfo(n).file_size for n in z.namelist()
        ):
            raise ValueError("Missing original distal sample.")
    return data


def compile_survey(base, samples, control, c, registration):
    from .installed_distal import finite, in_landing, label_at, possible_marks

    ref = c["landing_survey"]
    raw = (base / ref["path"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("Directional metrology survey SHA-256 mismatch.")
    data = json.loads(raw)
    repeat = c["phase_repeatability"]
    if (
        data["format"] != 1
        or data["control"] != control
        or not finite(repeat)
        or repeat < 0
    ):
        raise ValueError("Invalid measured landing qualification.")
    groups = defaultdict(list)
    ids = set()
    hashes = set()
    challenges = set()
    source_registrations = set()
    matches = {
        "source": registration["source"],
        "reader_uid": registration["reader_uid"],
        "calibration_id": registration["calibration_id"],
        "mount_id": c["mount_id"],
        "control": control,
        "unit": c["unit"],
    }
    fields = (
        "challenge",
        "source",
        "reader_uid",
        "calibration_id",
        "mount_id",
        "control",
        "unit",
        "service_epoch",
        "sequence",
        "host_boot_id",
        "started_monotonic_ns",
        "finished_monotonic_ns",
        "position",
        "uncertainty",
    )

    def verify(w):
        h = w["sample_sha256"]
        if h in hashes:
            raise ValueError(
                "Directional enrolment reuses distal acquisition evidence."
            )
        hashes.add(h)
        if w["challenge"] in challenges:
            raise ValueError("Enrolment reuses a distal challenge.")
        challenges.add(w["challenge"])
        source_registrations.add(w["registration_sha256"])
        if len(source_registrations) != 1:
            raise ValueError(
                "Directional surveys use different commissioning registrations."
            )
        d = original(samples, w)
        if (
            w.get("gateway_datum") != c["gateway_datum"]
            or w.get("pod_uid") != c["pod_uid"]
            or w.get("pod_boot") != c["pod_boot"]
            or any(d.get(k) != v for k, v in matches.items())
            or any(w.get(k) != d.get(k) for k in fields)
            or not re.fullmatch("[0-9a-f]{32}", w["challenge"])
            or not finite(w["position"])
            or not finite(w["uncertainty"])
            or not 0 < w["uncertainty"] <= c["max_uncertainty"]
            or not isinstance(w["gateway_epoch"], str)
            or not w["gateway_epoch"]
            or type(w["motor_pulses"]) is not int
            or type(w["encoder_edges"]) is not int
        ):
            raise ValueError(
                "Directional enrolment disagrees with independent, identified metrology."
            )

    for journey in data["journeys"]:
        steps = journey["released_steps"]
        if (
            not steps
            or journey["pod_axis"] != c["axis"]
            or journey["action"] not in ("seek_distal", "supervised_distal_metrology")
        ):
            raise ValueError(
                "Directional enrolment needs complete released single-pulse journeys."
            )
        start = steps[0]["before"]
        finish = journey["distal_witness"]
        src = label_at(c, start["position"], start["uncertainty"])
        dst = label_at(c, finish["position"], finish["uncertainty"])
        if (
            src not in c["marks"]
            or dst not in c["marks"]
            or src == dst
            or not in_landing(c["marks"][src], start["motor_pulses"])
            or not in_landing(c["marks"][dst], finish["motor_pulses"])
        ):
            raise ValueError(
                "Unregistered observed origin or destination in the directional metrology."
            )
        direction = 1 if finish["motor_pulses"] > start["motor_pulses"] else -1
        if direction * c["motor_sign"] * (finish["position"] - start["position"]) <= 0:
            raise ValueError(
                "Survey motion polarity differs from the commissioned mounting."
            )
        samples_by_motor = defaultdict(list)
        prev = None
        for idx, step in enumerate(steps):
            before, after, op = step["before"], step["after"], step["motion"]
            m = start["motor_pulses"] + direction * idx
            if (
                op["id"] in ids
                or not op["id"]
                or op["pod_axis"] != c["axis"]
                or op["action"] != "trim_relative"
                or op["arguments"]["pulses"] != direction
                or (before["motor_pulses"], after["motor_pulses"]) != (m, m + direction)
                or op["result"]["absolute_pulses"] != m + direction
                or op["result"]["hub_port"] != c["axis"]
                or op["result"]["motor_permit"] is not False
                or not 0 <= op["result"]["vm_off_mv"] < 1000
                or op["result"]["encoder_edges"] != after["encoder_edges"]
            ):
                raise ValueError(
                    "Invalid or repeated released motion in directional metrology."
                )
            travel = (
                direction * c["motor_sign"] * (after["position"] - before["position"])
            )
            error = after["uncertainty"] + before["uncertainty"]
            if (
                not -(error + c["overshoot"])
                <= travel
                <= c["max_step"] + c["overshoot"] + error
            ):
                raise ValueError(
                    "Observed directional survey step exceeds the measured global bound."
                )
            ids.add(op["id"])
            for w in (before, after):
                verify(w)
                if (
                    w["gateway_epoch"] != start["gateway_epoch"]
                    or w["service_epoch"] != start["service_epoch"]
                    or w["host_boot_id"] != start["host_boot_id"]
                    or prev is not None
                    and (
                        w["sequence"] <= prev["sequence"]
                        or w["gateway_sequence"] <= prev["gateway_sequence"]
                        or w["started_monotonic_ns"] < prev["finished_monotonic_ns"]
                    )
                ):
                    raise ValueError(
                        "Directional metrology has a gap in its observation history."
                    )
                samples_by_motor[w["motor_pulses"]].append(w)
                prev = w
        verify(finish)
        if (
            finish["motor_pulses"] != prev["motor_pulses"]
            or finish["encoder_edges"] != prev["encoder_edges"]
            or finish["gateway_epoch"] != start["gateway_epoch"]
            or finish["service_epoch"] != start["service_epoch"]
            or finish["sequence"] <= prev["sequence"]
            or finish["started_monotonic_ns"] < prev["finished_monotonic_ns"]
        ):
            raise ValueError(
                "Final directional landing fails its independent repeat observation."
            )
        samples_by_motor[finish["motor_pulses"]].append(finish)
        groups[(src, dst, start["motor_pulses"])].append(samples_by_motor)
    routes = {}
    for key, trials in groups.items():
        source, target, start = key
        marks = c["marks"]
        if len(trials) < 2 or any(list(t) != list(trials[0]) for t in trials):
            raise ValueError(
                "Each directional approach needs two independent, repeatable motor traversals."
            )
        table = {}
        sign = 1 if marks[target]["band"][0] > marks[source]["band"][0] else -1
        a, b = marks[target]["band"]
        hardlo, hardhi = c["hard_range"]
        u = c["max_uncertainty"]
        e = c["edge_uncertainty"]
        step = c["max_step"] + c["overshoot"]
        transit = False
        for i, m in enumerate(trials[0]):
            obs = [w for t in trials for w in t[m]]
            lo = min(w["position"] - w["uncertainty"] for w in obs) - repeat
            hi = max(w["position"] + w["uncertainty"] for w in obs) + repeat
            table[m] = (
                lo,
                hi,
                min(w["encoder_edges"] for w in obs),
                max(w["encoder_edges"] for w in obs),
            )
            if not hardlo < lo <= hi < hardhi:
                raise ValueError("Measured phase envelope reaches the mechanical stop.")
            if i == len(trials[0]) - 1:
                if not a + e < lo - 2 * u <= hi + 2 * u < b - e:
                    raise ValueError(
                        "Measured arriving phase lacks a resolvable complete target seat."
                    )
            else:
                left = lo - 2 * u - (step if sign < 0 else c["overshoot"])
                right = hi + 2 * u + (step if sign > 0 else c["overshoot"])
                if (
                    not hardlo < left <= right < hardhi
                    or (sign > 0 and right >= b - e)
                    or (sign < 0 and left <= a + e)
                ):
                    raise ValueError(
                        "Measured departure phase cannot take one globally bounded pulse safely."
                    )
                if hi + 2 * u >= a - e and lo - 2 * u <= b + e:
                    raise ValueError(
                        "Prior measured phase can already be inside the destination."
                    )
                transit |= not possible_marks(c, (lo + hi) / 2, (hi - lo) / 2 + 2 * u)
        if control == "beam_path" and not transit:
            raise ValueError(
                "Selector phase enrolment has no unequivocal intervening transit."
            )
        routes[key] = table
    if (
        not routes
        or {k[0] for k in routes} != set(c["marks"])
        or any(
            (dst, src, list(table)[-1]) not in routes
            for (src, dst, _), table in routes.items()
        )
    ):
        raise ValueError(
            "Each observed landing needs its own independently surveyed reverse route."
        )
    return routes


def check_phase(table, w):
    cell = table.get(w["motor_pulses"])
    if cell is None or not (
        cell[0]
        <= w["position"] - w["uncertainty"]
        <= w["position"] + w["uncertainty"]
        <= cell[1]
        and cell[2] <= w["encoder_edges"] <= cell[3]
    ):
        raise ValueError(
            "The released spindle/selector is outside the independently measured phase envelope."
        )
