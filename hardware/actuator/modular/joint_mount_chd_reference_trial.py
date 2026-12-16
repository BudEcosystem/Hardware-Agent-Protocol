"""Run registered microscope work orders through the sampled CHD reference transport."""

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_lateral_trial import donor_patches
from joint_mount_chd_lateral_transfer import specification
from joint_mount_chd_parked_trial import templates
from joint_mount_chd_reference_bus import ReferenceBus, Timing
from joint_mount_chd_section_trial import FILE as PRIOR, frozen as original
from joint_mount_chd_section_tracking import SectionTrackingInspection
from joint_mount_chd_strip_audit import ROOT, read, digest
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_bus import DEST
from pickup_trial import SIMULATED_REFERENCE_TRANSPORT

OUT = DEST / "sampled-reference"
FILE = OUT / "enrollment.json"
CASES = {
    "bus-immediate-ac155": "adaptive-survey/ac155-gige-final-burst",
    "bus-buffered-ac155": "adaptive-survey/ac155-gige-final-burst",
    "bus-buffered-liu13": "native-grid/liu-row-13-pixel-claude",
}


def frozen():
    source = read(PRIOR)
    assert (
        digest(PRIOR)
        == "f11a3d813057f350e53f38467b48c9d7901380bb40d63aab85d10106079e7069"
    )
    assert {k: v for k, v in source.items() if k != "time"} == original()
    spec = specification(CASES)
    spec["controllers"].update(source["controllers"])
    for f in (
        "twin.py",
        "workcell/direct_access/pickup_trial.py",
        "joint_mount_chd_reference_bus.py",
        "joint_mount_chd_reference_trial.py",
        "joint_mount_chd_bus.py",
    ):
        spec["controllers"][f] = digest(Path(__file__).parent / f)
    for n, task in spec["cases"].items():
        task["fixture_field"] = task["field"]
        task["timing"] = asdict(Timing(mode=n.split("-")[1]))
    return dict(spec, gallery=source["gallery"])


async def run(name):
    spec = read(FILE)
    assert digest(FILE) == FILE.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in spec.items() if k != "time"} == frozen()
    task = spec["cases"][name]
    transport = ReferenceBus(Timing(**task["timing"]))
    folder = ROOT / name
    if folder.exists():
        raise FileExistsError(folder)
    token = SIMULATED_REFERENCE_TRANSPORT.set(transport)
    try:
        folder, profile = await selected_inspection(
            task["field"],
            name,
            lambda limit: partial(
                SectionTrackingInspection,
                site=task["mark"],
                wrist_limit=limit,
                donor_images=donor_patches(task),
                required=task["field"],
                gallery=templates(spec["gallery"]),
            ),
            reference_field="zeiss-fs000",
        )
        write_json(folder / "site-profile.json", profile)
    finally:
        SIMULATED_REFERENCE_TRANSPORT.reset(token)
        if folder.exists():
            write_json(
                folder / "reference-transport.json",
                dict(enrollment=digest(FILE), **transport.report()),
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=["enroll", *CASES])
    name = cli.parse_args().name
    if name == "enroll":
        OUT.mkdir(exist_ok=True)
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(name))
