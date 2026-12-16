"""Fit-independent validation of the two image readers against external position measurements."""

import json
import math
from pathlib import Path

from .acquisition import digest, settings_hash, validate_mount_survey
from .reader import UNITS
from .vision import Target


def write_new(path, value):
    with Path(path).open("x") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")


def record(
    profile, source, control, directory, reference, reference_error, direction, gauge_id
):
    import time

    if (
        direction not in (-1, 1)
        or not gauge_id.strip()
        or not math.isfinite(reference)
        or not 0 < reference_error < math.inf
        or source.source != profile["source"]
    ):
        raise ValueError(
            "Supply an independent reference, uncertainty, gauge and approach direction."
        )
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    images, timing = source.capture(control, time.monotonic_ns())
    files = []
    for i, data in enumerate(images):
        p = directory / f"frame-{i + 1}.jpg"
        p.write_bytes(data)
        files.append({"file": p.name, "sha256": digest(data)})
    write_new(
        directory / "reference.json",
        dict(
            source=source.source,
            control=control,
            reader_uid=profile["reader_uid"],
            settings_sha256=settings_hash(profile["controls"]),
            timing=timing,
            reference=reference,
            reference_error=reference_error,
            gauge_id=gauge_id,
            direction=direction,
            unit=UNITS[control],
            images=files,
        ),
    )


def qualify(profile, records, out):
    """Validate new frames that did not participate in choosing the plane or intrinsics."""
    out = Path(out)
    if out.exists():
        raise ValueError("Select a new calibration output directory.")
    if profile["source"] == "hardware":
        validate_mount_survey(profile)
    shash = settings_hash(profile["controls"])
    controls = {}
    for control, cfg in profile["controls"].items():
        target = Target(control, {**cfg, "qualified_error": 1.0})
        rows, seen_frames = [], set()
        margin = cfg["additional_error"]
        if not 0 <= margin < math.inf:
            raise ValueError(
                "Supply the measured environmental and between-position allowance."
            )
        paths = sorted(Path(records).glob("*/reference.json"))
        for path in paths:
            data = path.read_bytes()
            entry = json.loads(data)
            if entry["control"] != control:
                continue
            if (
                entry["source"] != profile["source"]
                or entry["reader_uid"] != profile["reader_uid"]
                or entry["settings_sha256"] != shash
                or entry["unit"] != UNITS[control]
                or not entry["gauge_id"]
                or entry["direction"] not in (-1, 1)
                or not 0 < entry["reference_error"] < math.inf
                or not math.isfinite(entry["reference"])
            ):
                raise ValueError(
                    "Independent validation does not belong to this instrument setup."
                )
            arrays = []
            for image in entry["images"]:
                native = (path.parent / image["file"]).read_bytes()
                checksum = digest(native)
                if image["sha256"] != checksum or checksum in seen_frames:
                    raise ValueError("Held-out image changed or was reused.")
                seen_frames.add(checksum)
                arrays.append(native)
            _, _, measurements = target.burst(arrays)
            error = max(
                abs(row["position"] - entry["reference"]) for row in measurements
            )
            rows.append(
                dict(
                    record_sha256=digest(data),
                    images=[r["sha256"] for r in entry["images"]],
                    gauge_id=entry["gauge_id"],
                    reference=entry["reference"],
                    reference_error=entry["reference_error"],
                    direction=entry["direction"],
                    observations=measurements,
                    absolute_error=error,
                )
            )
        # Calibration declares the independent test coordinates and their maximum
        # placement tolerance. Include both endpoints and approach each from both directions.
        checks = cfg["check_positions"]
        tolerance = cfg["check_position_tolerance"]
        if (
            len(checks) < 3
            or checks != sorted(set(checks))
            or not 0 < tolerance < math.inf
            or any(not math.isfinite(q) for q in checks)
            or any(b - a <= 2 * tolerance for a, b in zip(checks, checks[1:]))
            or checks[0] > cfg["usable_domain"][0] + tolerance
            or checks[-1] < cfg["usable_domain"][1] - tolerance
        ):
            raise ValueError(
                "Independent checks do not span the intended operating travel."
            )
        if any(
            not any(
                r["direction"] == d and abs(r["reference"] - q) <= tolerance
                for r in rows
            )
            for d in (-1, 1)
            for q in checks
        ):
            raise ValueError("Missing a directional validation point.")
        bound = max(r["absolute_error"] + r["reference_error"] for r in rows) + margin
        if not 0 < bound <= cfg["maximum_usable_error"]:
            raise ValueError(
                f"{control} metrology exceeded the admitted error: {bound:g} {UNITS[control]}."
            )
        controls[control] = {"observed_error_bound": bound, "observations": rows}
        cfg["qualified_error"] = bound
    if set(controls) != set(UNITS):
        raise ValueError("Both distal control calibrations are required.")
    out.mkdir(parents=True)
    validation = out / "validation.json"
    write_new(
        validation,
        dict(
            source=profile["source"],
            reader_uid=profile["reader_uid"],
            settings_sha256=shash,
            controls=controls,
        ),
    )
    write_new(
        out / "registration.json",
        {
            **profile,
            "validation": {
                "file": validation.name,
                "sha256": digest(validation.read_bytes()),
            },
        },
    )
