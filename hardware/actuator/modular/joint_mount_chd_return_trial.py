"""Enroll and run a matched first-attempt test of the measured focus return."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_focus_return import ReturnInspection
from joint_mount_chd_site_audit import PIN, TRANSFER_PIN
from joint_mount_chd_site_enrollment import DEST as SITE, MANIFEST, verified
from joint_mount_chd_site_transfer import FILE as DONORS, frozen
from joint_mount_chd_strip_audit import ROOT, digest, read
from joint_mount_chd_tilt_bench import write_json

DEST = SITE / "directional-return"
FILE = DEST / "enrollment.json"
PAIRS = {
    "return-lls7": "site-focus-lls7",
    "return-ac155": "site-transfer-ac155",
    "return-fw075": "site-transfer-fw075",
    "return-blank": "site-focus-blank",
}


def registration():
    assert digest(MANIFEST) == PIN and digest(DONORS) == TRANSFER_PIN
    local = verified()
    cross = read(DONORS)
    assert {k: v for k, v in cross.items() if k != "time"} == frozen()
    cases = local["cases"] | cross["cases"]
    return dict(
        cases={
            n: dict(
                baseline=b,
                field=cases[b]["field"],
                mark=cases[b]["mark"],
                baseline_sha256=digest(ROOT / b / "result.json"),
            )
            for n, b in PAIRS.items()
        },
        controllers=local["controllers"]
        | {
            f: digest(Path(__file__).with_name(f))
            for f in (
                "joint_mount_chd_focus_return.py",
                "joint_mount_chd_return_trial.py",
            )
        },
        checkpoint=local["model"],
        mechanics=local["reference_mechanics"],
        acceptance=local["acceptance"],
        source_enrollments=[PIN, TRANSFER_PIN],
    )


async def run(name):
    spec = read(FILE)
    assert digest(FILE) == FILE.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in spec.items() if k != "time"} == registration()
    case = spec["cases"][name]
    if (ROOT / name).exists():
        raise FileExistsError(ROOT / name)
    folder, profile = await selected_inspection(
        case["field"],
        name,
        lambda limit: partial(ReturnInspection, site=case["mark"], wrist_limit=limit),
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
        write_json(
            FILE, dict(time=datetime.now(timezone.utc).isoformat(), **registration())
        )
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(name))
