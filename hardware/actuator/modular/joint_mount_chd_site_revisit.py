"""Enroll an earlier paired-shutter workcell observation and revisit it through the CHD microscope arm."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
import json
from pathlib import Path
import re

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_fine_return import FineReturnInspection
from joint_mount_chd_fine_return_trial import frozen
from joint_mount_chd_site_transfer import DONORS, reference
from joint_mount_chd_strip_audit import ROOT, digest, read
from joint_mount_chd_tilt_bench import write_json


def specification(cases):
    base = frozen()
    registered = {}
    for name, donor in cases.items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
            raise ValueError("invalid episode directory name")
        path = (DONORS / donor).resolve()
        if not path.is_relative_to(DONORS.resolve()):
            raise ValueError("expected a donor inside the recorded adaptive survey")
        registered[name] = reference(str(path.relative_to(DONORS.resolve())))
    return dict(
        cases=registered,
        checkpoint=base["checkpoint"],
        mechanics=base["mechanics"],
        acceptance=base["acceptance"],
        controllers=base["controllers"] | {Path(__file__).name: digest(Path(__file__))},
    )


def enroll(path, assignments):
    cases = {}
    for arg in assignments:
        name, sep, donor = arg.partition("=")
        if not sep or not donor or name in cases:
            raise ValueError("provide distinct EPISODE=DONOR entries")
        cases[name] = donor
    result = dict(time=datetime.now(timezone.utc).isoformat(), **specification(cases))
    with path.open("x") as f:
        f.write(json.dumps(result, indent=2) + "\n")
    return digest(path)


async def run(path, pin, name):
    if digest(path) != pin:
        raise ValueError("enrollment digest mismatch")
    spec = read(path)
    assert {k: v for k, v in spec.items() if k != "time"} == specification(
        {n: v["donor"] for n, v in spec["cases"].items()}
    )
    task = spec["cases"][name]
    folder, profile = await selected_inspection(
        task["field"],
        name,
        lambda limit: partial(
            FineReturnInspection, site=task["mark"], wrist_limit=limit
        ),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "site-profile.json", profile)
    (folder / "revisit-enrollment.json").write_bytes(path.read_bytes())
    (folder / "revisit-enrollment.sha256").write_text(pin + "\n")
    assert digest(folder / "revisit-enrollment.json") == pin


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    enroll_cli = actions.add_parser("enroll")
    enroll_cli.add_argument("manifest", type=Path)
    enroll_cli.add_argument("cases", nargs="+", metavar="EPISODE=DONOR")
    run_cli = actions.add_parser("run")
    run_cli.add_argument("manifest", type=Path)
    run_cli.add_argument("sha256")
    run_cli.add_argument("name")
    a = cli.parse_args()
    if a.action == "enroll":
        print(enroll(a.manifest, a.cases))
    else:
        asyncio.run(run(a.manifest, a.sha256, a.name))
