"""Enroll optical section translation and a substituted field on the microscope arm."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_lateral_trial import DEST, donor_patches
from joint_mount_chd_lateral_transfer import specification
from joint_mount_chd_parked_trial import (
    FILE as PARKED,
    frozen as parked_spec,
    templates,
)
from joint_mount_chd_section_tracking import SectionTrackingInspection

from joint_mount_chd_strip_audit import digest, read
from joint_mount_chd_tilt_bench import write_json

INITIAL = DEST / "section-enrollment.json"
FILE = DEST / "tracked-enrollment.json"
SNAPSHOT = DEST / "section-tracking/first-controller"
CASES = {
    "section-ac155": "adaptive-survey/ac155-gige-final-burst",
    "section-liu13": "native-grid/liu-row-13-pixel-claude",
    "section-swapped": "native-grid/liu-row-8-pixel-claude",
}


FIXED = {name.replace("section-", "tracked-"): donor for name, donor in CASES.items()}


def frozen(first=False):
    parked = read(PARKED)
    assert (
        digest(PARKED)
        == "cde0a6b0f0470703ad7a7e440fbb0624e50a01850ce21db9fbc07b22004c6280"
    )
    assert {k: v for k, v in parked.items() if k != "time"} == parked_spec()
    spec = specification(CASES if first else FIXED)
    for name, task in spec["cases"].items():
        task["fixture_field"] = (
            "liu-row-13" if name.endswith("-swapped") else task["field"]
        )
    spec["controllers"].update(parked["controllers"])
    for n in (
        "joint_mount_chd_section_tracking.py",
        "joint_mount_chd_section_trial.py",
    ):
        spec["controllers"][n] = digest(
            SNAPSHOT / n if first else Path(__file__).with_name(n)
        )
    return dict(spec, gallery=parked["gallery"])


async def run(name):
    data = read(FILE)
    assert digest(FILE) == FILE.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in data.items() if k != "time"} == frozen()
    task = data["cases"][name]
    folder, profile = await selected_inspection(
        task["fixture_field"],
        name,
        lambda limit: partial(
            SectionTrackingInspection,
            site=task["mark"],
            wrist_limit=limit,
            donor_images=donor_patches(task),
            required=task["field"],
            gallery=templates(data["gallery"]),
        ),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "site-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=["enroll", *FIXED])
    n = cli.parse_args().name
    if n == "enroll":
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(n))
