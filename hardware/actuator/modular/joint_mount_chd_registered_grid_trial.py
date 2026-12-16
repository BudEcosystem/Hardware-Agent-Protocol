"""Freeze two corrective dim-field acquisitions with the registered native grid."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_lateral_trial import DEST, FILE as FIRST, donor_patches
from joint_mount_chd_lateral_transfer import specification
from joint_mount_chd_registered_grid import RegisteredGridInspection
from joint_mount_chd_strip_audit import read, digest
from joint_mount_chd_tilt_bench import write_json

FILE = DEST / "grid-enrollment.json"
CASES = {
    "reg-grid-liu13": "native-grid/liu-row-13-pixel-claude",
    "reg-grid-ac155": "adaptive-survey/ac155-gige-final-burst",
}


def frozen():
    spec = specification(CASES)
    spec["controllers"].update(
        {
            n: digest(Path(__file__).with_name(n))
            for n in (
                "joint_mount_chd_registered_grid_trial.py",
                "joint_mount_chd_registered_grid.py",
            )
        }
    )
    return spec


async def run(name):
    spec = read(FILE)
    assert (
        digest(FILE) == FILE.with_suffix(".sha256").read_text().strip()
        and {k: v for k, v in spec.items() if k != "time"} == frozen()
    )
    task = spec["cases"][name]
    folder, profile = await selected_inspection(
        task["field"],
        name,
        lambda limit: partial(
            RegisteredGridInspection,
            site=task["mark"],
            wrist_limit=limit,
            donor_images=donor_patches(task),
        ),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "site-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=["enroll", *CASES])
    n = cli.parse_args().name
    if n == "enroll":
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(n))
