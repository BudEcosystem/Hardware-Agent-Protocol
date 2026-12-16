"""Bind identified cameras, their fixed fiducials, and an independent held-out calibration."""

import hashlib
import json
import math
from pathlib import Path

from .reader import UNITS
from .vision import Target


def digest(data):
    return hashlib.sha256(data).hexdigest()


def calibration(path, *, source):
    path = Path(path)
    data = path.read_bytes()
    profile = json.loads(data)
    if (
        profile.get("format") != "triact.distal-reader/1"
        or profile.get("source") != source
        or not isinstance(profile.get("reader_uid"), str)
        or not profile["reader_uid"].strip()
        or set(profile["controls"]) != set(UNITS)
    ):
        raise ValueError("Expected the fitted two-control distal reader registration.")
    ids = set()
    for control, settings in profile["controls"].items():
        if (
            not isinstance(settings.get("mount_id"), str)
            or not settings["mount_id"].strip()
        ):
            raise ValueError("Missing distal mount identity.")
        key = {int(v) for v in settings["fixed_tags_mm"]} | {settings["moving_tag"]}
        if ids & key:
            raise ValueError("The two stations must have different optical identities.")
        ids |= key
    receipt = profile["validation"]
    checked = (path.parent / receipt["file"]).read_bytes()
    if digest(checked) != receipt["sha256"]:
        raise ValueError("Distal validation receipt changed.")
    results = json.loads(checked)
    if (
        results["source"] != source
        or results["reader_uid"] != profile["reader_uid"]
        or results["settings_sha256"] != settings_hash(profile["controls"])
    ):
        raise ValueError(
            "Distal validation does not cover these settings or this source."
        )
    if source == "hardware":
        validate_mount_survey(profile)
    for k, row in profile["controls"].items():
        proven = results["controls"][k]["observed_error_bound"]
        if not 0 < proven <= row["qualified_error"] < math.inf:
            raise ValueError(
                "Declared distal uncertainty is smaller than the validation error."
            )
    return profile, digest(data)


def validate_mount_survey(profile):
    """Require independent fitted mount measurements before claiming hardware uncertainty."""
    for station in profile["controls"].values():
        survey = station.get("mount_survey", {})
        if (
            survey.get("mount_id") != station["mount_id"]
            or not survey.get("gauge_id")
            or not survey.get("conditions")
            or not survey.get("record_id")
        ):
            raise ValueError(
                "Identify the physical gauge, fitted mount and measurement conditions."
            )
        for key in ("normal_relief_mm", "in_plane_shift_mm", "camera_centre_error_mm"):
            observations = survey.get(key, [])
            uncertainty = survey.get("gauge_error_mm")
            bound = station.get("mount_bounds", {}).get(key)
            if (
                not isinstance(observations, list)
                or len(observations) < 2
                or not all(
                    type(x) in (int, float) and math.isfinite(x) for x in observations
                )
                or type(uncertainty) not in (int, float)
                or not 0 < uncertainty < math.inf
                or type(bound) not in (int, float)
                or not 0 < bound < math.inf
                or max(map(abs, observations)) + uncertainty > bound
            ):
                raise ValueError("Unqualified physical mount error bound: " + key)


def settings_hash(settings):
    # The measured error is an output of validation. Bind all registration inputs.
    bare = {
        k: {a: b for a, b in v.items() if a != "qualified_error"}
        for k, v in settings.items()
    }
    return digest(
        json.dumps(
            bare, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    )


class Acquisition:
    def __init__(self, source, profile, calibration_id):
        if source.source != profile["source"]:
            raise ValueError("A registration can only run on its own evidence source.")
        self.camera = source
        self.source = source.source
        self.uid = profile["reader_uid"]
        self.calibration_id = calibration_id
        self.targets = {k: Target(k, v) for k, v in profile["controls"].items()}

    def mount_id(self, control):
        return self.targets[control].cfg["mount_id"]

    def sample(self, control, issued):
        originals, stream = self.camera.capture(control, issued)
        position, uncertainty, frames = self.targets[control].burst(originals)
        cfg = self.targets[control].cfg
        low, high = cfg["usable_domain"]
        if position < low - uncertainty or position > high + uncertainty:
            raise ValueError(
                "Observed position is beyond the independently gauged working range."
            )
        return dict(
            position=position,
            uncertainty=uncertainty,
            details={"frames": frames, "capture": stream},
            originals={f"frame-{i}.jpg": data for i, data in enumerate(originals, 1)},
        )
