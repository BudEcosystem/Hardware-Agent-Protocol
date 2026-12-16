"""Enroll a recorded-bead session for a registered XY revisit on the microscope arm."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from os.path import relpath
from pathlib import Path
import re

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_lateral import RegisteredXYInspection
from joint_mount_chd_lateral_trial import DEST, FILE as BASE, donor_patches, frozen
from joint_mount_chd_site_transfer import DONORS, reference
from joint_mount_chd_strip_audit import digest, read
from joint_mount_chd_tilt_bench import write_json

ARCHIVE = DONORS.parent


def specification(assignments):
    spec = frozen()
    assert (
        digest(BASE)
        == "feca509eccb3a265acffceef9dd3dee627a2f3fd37e3e27113ef26cd235c47dc"
    )
    cases = {}
    for name, session in assignments.items():
        if not re.fullmatch("[a-z][a-z0-9-]{0,63}", name):
            raise ValueError("invalid episode name")
        folder = (ARCHIVE / session).resolve()
        if not folder.is_relative_to(ARCHIVE.resolve()):
            raise ValueError("choose a recorded-bead session")
        cases[name] = dict(
            reference(relpath(folder, DONORS)),
            session=folder.relative_to(ARCHIVE).as_posix(),
        )
    return dict(
        spec,
        cases=cases,
        controllers=spec["controllers"] | {Path(__file__).name: digest(Path(__file__))},
    )


async def run(path, pin, name):
    if digest(path) != pin:
        raise ValueError("enrollment digest mismatch")
    spec = read(path)
    assert {k: v for k, v in spec.items() if k != "time"} == specification(
        {n: v["session"] for n, v in spec["cases"].items()}
    )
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
    (folder / "lateral-enrollment.json").write_bytes(path.read_bytes())
    (folder / "lateral-enrollment.sha256").write_text(pin + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    en = sub.add_parser("enroll")
    en.add_argument("manifest", type=Path)
    en.add_argument("pairs", nargs="+", metavar="EPISODE=SESSION")
    go = sub.add_parser("run")
    go.add_argument("manifest", type=Path)
    go.add_argument("digest")
    go.add_argument("name")
    a = cli.parse_args()
    if a.action == "enroll":
        pairs = dict(v.split("=", 1) for v in a.pairs)
        if len(pairs) != len(a.pairs):
            cli.error("choose distinct episode names")
        data = dict(time=datetime.now(timezone.utc).isoformat(), **specification(pairs))
        import json

        with a.manifest.open("x") as f:
            f.write(json.dumps(data, indent=2) + "\n")
        print(digest(a.manifest))
    else:
        asyncio.run(run(a.manifest, a.digest, a.name))
