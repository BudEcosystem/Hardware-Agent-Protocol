"""Freeze four paired-shutter lateral revisits before acquiring new images."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_lateral import RegisteredXYInspection, patch
from joint_mount_chd_return_trial import DEST as BASE
from joint_mount_chd_site_revisit import specification
from joint_mount_chd_site_transfer import DONORS
from joint_mount_chd_strip_audit import ROOT, read, digest
from joint_mount_chd_tilt_bench import write_json

DEST = BASE / "registered-xy"
FILE = DEST / "enrollment.json"
PAIRS = {
    "lateral-fs075": "zeiss-fs075/claude/acquisition",
    "lateral-ac180": "zeiss-ac180/claude/acquisition",
    "lateral-fw075": "fw075-gige-claude",
    "lateral-ac155": "ac155-gige-final-burst",
}


def frozen():
    spec = specification(PAIRS)
    spec["controllers"].update(
        {
            f: digest(Path(__file__).with_name(f))
            for f in ("joint_mount_chd_lateral.py", "joint_mount_chd_lateral_trial.py")
        }
    )
    return spec


def donor_patches(case):
    return [
        patch((DONORS / case["donor"] / f).read_bytes(), xy)
        for f, xy in zip(
            [f for f in case["files"] if f.endswith(".png")],
            case["shutter_xy"],
            strict=True,
        )
    ]


async def run(name):
    spec = read(FILE)
    assert digest(FILE) == FILE.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in spec.items() if k != "time"} == frozen()
    task = spec["cases"][name]
    folder, profile = await selected_inspection(
        task["field"],
        name,
        lambda limit: partial(
            RegisteredXYInspection,
            site=task["mark"],
            wrist_limit=limit,
            donor_images=donor_patches(task),
        ),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "site-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=["enroll", *PAIRS])
    name = cli.parse_args().name
    if name == "enroll":
        DEST.mkdir(exist_ok=True)
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(name))
