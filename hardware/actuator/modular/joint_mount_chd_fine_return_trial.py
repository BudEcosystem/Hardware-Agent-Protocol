"""Freeze the two escalated first attempts before requiring fitted-angle closure."""

import asyncio
import argparse
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from joint_mount_chd_fine_return import FineReturnInspection
from joint_mount_chd_return_trial import FILE as PREVIOUS, DEST, registration
from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_strip_audit import ROOT, read, digest
from joint_mount_chd_tilt_bench import write_json

FILE = DEST / "fine-enrollment.json"
PAIRS = {"fine-return-lls7": "return-lls7", "fine-return-ac155": "return-ac155"}


def frozen():
    assert (
        digest(PREVIOUS)
        == "92c03d126a6aa2b5bcb031ebda27c10b6437011b54207f9b1c043c3b88219c0a"
    )
    base = registration()
    assert {k: v for k, v in read(PREVIOUS).items() if k != "time"} == base
    return dict(
        base,
        cases={
            name: dict(base["cases"][ref], comparison=ref)
            for name, ref in PAIRS.items()
        },
        controllers=base["controllers"]
        | {
            n: digest(Path(__file__).with_name(n))
            for n in (
                "joint_mount_chd_fine_return.py",
                "joint_mount_chd_fine_return_trial.py",
            )
        },
    )


async def run(name):
    data = read(FILE)
    assert digest(FILE) == FILE.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in data.items() if k != "time"} == frozen()
    case = data["cases"][name]
    if (ROOT / name).exists():
        raise FileExistsError(ROOT / name)
    folder, profile = await selected_inspection(
        case["field"],
        name,
        lambda limit: partial(
            FineReturnInspection, site=case["mark"], wrist_limit=limit
        ),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "site-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=["enroll", *PAIRS])
    name = cli.parse_args().name
    if name == "enroll":
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(name))
