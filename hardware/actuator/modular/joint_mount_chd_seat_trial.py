"""Run the original buffered work orders with preselected encoder-grid seating."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_reference_audit import enrollment
from joint_mount_chd_reference_trial import (
    OUT,
    ROOT,
    FILE,
    ReferenceBus,
    Timing,
    read,
    digest,
    write_json,
    selected_inspection,
    SectionTrackingInspection,
    donor_patches,
    templates,
    SIMULATED_REFERENCE_TRANSPORT,
)
from joint_mount_chd_seat_target import ENABLED

MANIFEST = OUT / "seat-enrollment.json"
CASES = {
    f"grid-seat-{sample}": f"bus-buffered-{sample}" for sample in ("ac155", "liu13")
}


def design():
    file, pin = enrollment()
    return dict(
        parent=pin,
        cases=CASES,
        changes={
            f: digest(Path(__file__).with_name(f))
            for f in (
                "joint_mount_chd_seat_target.py",
                "joint_mount_chd_seat_trial.py",
                "joint_mount_chd_reversal.py",
            )
        },
    )


async def run(name):
    manifest = read(MANIFEST)
    assert digest(MANIFEST) == MANIFEST.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in manifest.items() if k != "time"} == design()
    source = read(FILE)
    task = source["cases"][CASES[name]]
    transport = ReferenceBus(Timing(**task["timing"]))
    folder = ROOT / name
    if folder.exists():
        raise FileExistsError(folder)
    bus = SIMULATED_REFERENCE_TRANSPORT.set(transport)
    seat = ENABLED.set(True)
    try:
        _, profile = await selected_inspection(
            task["field"],
            name,
            lambda limit: partial(
                SectionTrackingInspection,
                site=task["mark"],
                wrist_limit=limit,
                donor_images=donor_patches(task),
                required=task["field"],
                gallery=templates(source["gallery"]),
            ),
            reference_field="zeiss-fs000",
        )
        write_json(folder / "site-profile.json", profile)
    finally:
        ENABLED.reset(seat)
        SIMULATED_REFERENCE_TRANSPORT.reset(bus)
        if folder.exists():
            write_json(
                folder / "reference-transport.json",
                dict(enrollment=digest(MANIFEST), **transport.report()),
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=["enroll", *CASES])
    name = cli.parse_args().case
    if name == "enroll":
        if MANIFEST.exists():
            raise FileExistsError(MANIFEST)
        write_json(
            MANIFEST, dict(time=datetime.now(timezone.utc).isoformat(), **design())
        )
        MANIFEST.with_suffix(".sha256").write_text(digest(MANIFEST) + "\n")
    else:
        asyncio.run(run(name))
