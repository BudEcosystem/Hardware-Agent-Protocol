"""Acquire or replay a recorded-volume microscope work order under a supplied floor survey."""

import argparse
import asyncio
import json
from pathlib import Path

from joint_mount_chd_clamp_pad_trial import SurveyMount, acquire, survey
from joint_mount_chd_clamp_zone_trial import GuideMount
from joint_mount_chd_clamp_pad_verify import run as replay
from joint_mount_chd_clamp_motion import RUN


async def fresh(path, mode, source):
    # Validate the source before consuming inference or creating an output run.
    survey(source)
    path.mkdir(exist_ok=False, parents=True)
    (path / "survey.csv").write_bytes(source.read_bytes())
    sources = []
    mount = SurveyMount
    if mode == "guide-zone":
        mount = GuideMount
        sources = [
            Path(__file__).with_name(n)
            for n in (
                "joint_mount_chd_clamp_zone_trial.py",
                "joint_mount_chd_clamp_guide_zone.py",
            )
        ]
        sources.append(RUN / "verification.json")
    await acquire(mode, mount_type=mount, extra_sources=sources, folder=path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cli = parser.add_subparsers(dest="cmd", required=True)
    new = cli.add_parser("run")
    new.add_argument("survey", type=Path)
    new.add_argument("output", type=Path)
    new.add_argument("--load-model", choices=["uniform", "guide-zone"], required=True)
    verify = cli.add_parser("verify")
    verify.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.cmd == "run":
        asyncio.run(fresh(args.output.resolve(), args.load_model, args.survey))
    meta = json.loads((args.output / "installation.json").read_bytes())
    replay(meta["floor_load_model"], folder=args.output)
    report = json.loads((args.output / "verified.json").read_bytes())
    print(
        json.dumps(
            {
                k: report[k]
                for k in ("outcome", "last_phase", "operations", "images", "replies")
            }
        )
    )
    raise SystemExit(0 if report["outcome"] == "done" else 2)
