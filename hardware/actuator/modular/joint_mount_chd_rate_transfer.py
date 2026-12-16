"""Preregister and run paired joint update rates on independently recorded microscope sites."""

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_lateral_transfer import specification
from joint_mount_chd_parked_trial import parked
from joint_mount_chd_seat_trial import MANIFEST as SEAT_MANIFEST, design
from joint_mount_chd_reference_trial import (
    FILE,
    OUT,
    ROOT,
    Timing,
    ReferenceBus,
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

DEST = OUT / "rate-transfer"
MANIFEST = DEST / "enrollment.json"
SESSIONS = {
    "fs050": "native-grid/zeiss-fs050-structured",
    "liu17": "integration-time/liu-row-17-claude",
    "liu13": "native-grid/liu-row-13-pixel-claude",
}
CASES = {
    f"rate{rate}-{key}": (key, rate)
    for key in ("fs050", "liu17")
    for rate in (100, 250)
}
CASES.update({"rate100-liu13": ("liu13", 100), "rate100-swap": ("fs050", 100)})


def frozen():
    prior = read(SEAT_MANIFEST)
    assert (
        digest(SEAT_MANIFEST)
        == "7328a3ec24226d7da6af958438bc0f53bea08babfab12cfc16268c4e66746077"
    )
    assert {k: v for k, v in prior.items() if k != "time"} == design()
    base = read(FILE)
    names = {n: SESSIONS[k] for n, (k, _) in CASES.items()}
    spec = specification(names)
    spec["controllers"].update(base["controllers"] | prior["changes"])
    spec["controllers"][Path(__file__).name] = digest(Path(__file__))
    gallery = base["gallery"] | dict(
        parked(ROOT / n)
        for n in ("measured-position-zeiss-fs050", "optical-window-liu-17")
    )
    for n, task in spec["cases"].items():
        task["timing"] = asdict(Timing(rate_hz=CASES[n][1]))
        task["fixture_field"] = "liu-row-17" if n == "rate100-swap" else task["field"]
    return dict(
        spec,
        gallery=gallery,
        parent=digest(SEAT_MANIFEST),
        denominator="All six first runs including field substitution; rates paired within each new field.",
        acceptance="Matched fields must pass the recorded-volume specimen test and exposure decision. The substitution must stop before the first knob operation.",
    )


async def run(name):
    enrolled = read(MANIFEST)
    pin = digest(MANIFEST)
    assert pin == MANIFEST.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in enrolled.items() if k != "time"} == frozen()
    folder = ROOT / name
    if folder.exists():
        raise FileExistsError(folder)
    task = enrolled["cases"][name]
    transport = ReferenceBus(Timing(**task["timing"]))
    context = SIMULATED_REFERENCE_TRANSPORT.set(transport)
    seat = ENABLED.set(True)
    try:
        _, profile = await selected_inspection(
            task["fixture_field"],
            name,
            lambda limit: partial(
                SectionTrackingInspection,
                site=task["mark"],
                wrist_limit=limit,
                donor_images=donor_patches(task),
                required=task["field"],
                gallery=templates(enrolled["gallery"]),
            ),
            reference_field="zeiss-fs000",
        )
        write_json(folder / "site-profile.json", profile)
    finally:
        ENABLED.reset(seat)
        SIMULATED_REFERENCE_TRANSPORT.reset(context)
        if folder.exists():
            write_json(
                folder / "reference-transport.json",
                dict(enrollment=pin, **transport.report()),
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=["enroll", *CASES])
    name = cli.parse_args().case
    if name == "enroll":
        DEST.mkdir(exist_ok=True)
        if MANIFEST.exists():
            raise FileExistsError(MANIFEST)
        write_json(
            MANIFEST, dict(time=datetime.now(timezone.utc).isoformat(), **frozen())
        )
        MANIFEST.with_suffix(".sha256").write_text(digest(MANIFEST) + "\n")
    else:
        asyncio.run(run(name))
