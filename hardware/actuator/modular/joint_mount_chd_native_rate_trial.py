"""Repeat the paired rate transfer with an enrolled native-pixel parked-field check."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_rate_transfer import (
    CASES as PREVIOUS,
    DEST,
    MANIFEST as PREVIOUS_FILE,
    ROOT,
    read,
    digest,
    write_json,
    templates,
    donor_patches,
    selected_inspection,
    ReferenceBus,
    Timing,
    SIMULATED_REFERENCE_TRANSPORT,
    ENABLED,
)
from joint_mount_chd_parked_native import library, NativeParkedInspection
from joint_mount_chd_reference_audit import rate_enrollment

MANIFEST = DEST / "native-enrollment.json"
CASES = {"native-" + name: name for name in PREVIOUS if name != "rate100-liu13"}


def frozen():
    file, pin = rate_enrollment()
    assert file == PREVIOUS_FILE
    previous = read(file)
    sources = (
        "joint_mount_chd_parked_native.py",
        "joint_mount_chd_native_rate_trial.py",
    )
    return {
        **{
            k: v
            for k, v in previous.items()
            if k not in ("time", "cases", "controllers")
        },
        "cases": {k: previous["cases"][v] for k, v in CASES.items()},
        "parent": pin,
        "controllers": previous["controllers"]
        | {f: digest(Path(__file__).with_name(f)) for f in sources},
        "denominator": "Five first attempts with four matched work orders and one field substitution.",
        "native_gate": "Three parked shutters must each match the coarse top label at 0.92 or higher and the native top label. Native RMS <2 calibration differences; worst quadrant <3; runner-up gap >4. Translation limited to ±1 pixel, scale 0.90–1.10, offset ±2 DN.",
    }


async def run(name):
    data = read(MANIFEST)
    pin = digest(MANIFEST)
    assert pin == MANIFEST.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in data.items() if k != "time"} == frozen()
    folder = ROOT / name
    if folder.exists():
        raise FileExistsError(folder)
    task = data["cases"][name]
    receiver = ReferenceBus(Timing(**task["timing"]))
    ctx = SIMULATED_REFERENCE_TRANSPORT.set(receiver)
    seat = ENABLED.set(True)
    try:
        _, profile = await selected_inspection(
            task["fixture_field"],
            name,
            lambda limit: partial(
                NativeParkedInspection,
                site=task["mark"],
                wrist_limit=limit,
                donor_images=donor_patches(task),
                required=task["field"],
                gallery=templates(data["gallery"]),
                native_library=library(data["gallery"]),
            ),
            reference_field="zeiss-fs000",
        )
        write_json(folder / "site-profile.json", profile)
    finally:
        ENABLED.reset(seat)
        SIMULATED_REFERENCE_TRANSPORT.reset(ctx)
        if folder.exists():
            write_json(
                folder / "reference-transport.json",
                dict(enrollment=pin, **receiver.report()),
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=["enroll", *CASES])
    name = cli.parse_args().case
    if name == "enroll":
        if MANIFEST.exists():
            raise FileExistsError(MANIFEST)
        write_json(
            MANIFEST, dict(time=datetime.now(timezone.utc).isoformat(), **frozen())
        )
        MANIFEST.with_suffix(".sha256").write_text(digest(MANIFEST) + "\n")
    else:
        asyncio.run(run(name))
