"""Validate the enrolled, held-out external gauge observations for a physical head."""

import hashlib
import json
from .reader import DIES, STEP, WitnessError, number, signed


def verify_registration(cal, record):
    if (
        not isinstance(record, bytes)
        or hashlib.sha256(record).hexdigest() != cal.gauge_record_sha256
    ):
        raise WitnessError("Physical registration record missing or changed")
    try:
        r = json.loads(record)
        if not isinstance(r, dict) or r.get("schema") != "triact.rotor-registration/1":
            raise WitnessError("Unrecognized physical rotor registration record")
        for key in (
            "axis",
            "reader_uid",
            "pod_uid",
            "head_uid",
            "mount_id",
            "calibration_id",
        ):
            if r.get(key) != getattr(cal, key):
                raise WitnessError(
                    "Physical rotor gauge record belongs to another assembly"
                )
        for key in (
            "gauge_id",
            "electrical_phase_reference_id",
            "operating_envelope",
            "held_out_run_id",
        ):
            if not isinstance(r.get(key), str) or not r[key].strip():
                raise WitnessError(
                    "Missing gauge, independently observed winding phase, or conditions"
                )
        limit = r.get("shared_bound_deg")
        if not number(limit) or not 0 < limit <= cal.shared_error_deg:
            raise WitnessError("Gauge and common-mode bound exceeds registration")
        covered = set()
        rows = r.get("observations")
        if not isinstance(rows, list) or not rows:
            raise WitnessError("Physical commissioning needs held-out encoder samples")
        for row in rows:
            if not isinstance(row, dict):
                raise WitnessError("Malformed physical commissioning row")
            bin_ = row.get("mechanical_bin")
            theta = row.get("gauge_deg")
            approach = row.get("approach")
            if (
                type(bin_) is not int
                or not 0 <= bin_ < 160
                or type(row.get("winding_index")) is not int
                or row["winding_index"] != bin_ % 32
                or approach not in ("CW", "CCW")
                or not number(theta)
                or not 0 <= theta < 360
                or abs(signed(theta - bin_ * STEP)) + limit >= STEP / 2
            ):
                raise WitnessError(
                    "Missing or ambiguous independent winding/gauge registration"
                )
            for die in DIES:
                raw = row.get(die + "_raw")
                if type(raw) is not int or not 0 <= raw < 4096:
                    raise WitnessError("Missing held-out Hall observation")
                residual = abs(signed(cal.angle(die, raw) - theta))
                if residual > getattr(cal, die + "_error_deg") + cal.quantization(die):
                    raise WitnessError(
                        "Held-out residual exceeds declared die uncertainty"
                    )
            covered.add((bin_, approach))
        if len(covered) != 320:
            raise WitnessError(
                "Cover all 160 mechanical bins from each direction with an independent reference"
            )
    except (TypeError, KeyError, UnicodeError, json.JSONDecodeError) as ex:
        raise WitnessError("Invalid physical registration record") from ex
