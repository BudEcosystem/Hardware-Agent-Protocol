"""Run the simulated operator recovery, or request parking from a separate local process."""

import argparse
import asyncio
from functools import partial
from pathlib import Path

from joint_mount_chd_workcell_mount_trial import (
    acceptance,
    CASE,
    InclinedMount,
    INSTALLATION,
)
from joint_mount_chd_recovery import RecoveryInspection, send_request


async def acquire(path, seconds):
    if not 0 <= seconds <= 300:
        raise ValueError("request window must be between zero and 300 seconds")
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    token = INSTALLATION.set(InclinedMount(2, 170))
    try:
        capture = await acceptance.run_case(
            CASE,
            path,
            inspection_type=partial(RecoveryInspection, mailbox=path, window=seconds),
        )
        acceptance.save(
            path / "run.json",
            dict(
                capture=capture,
                case=CASE,
                window_s=seconds,
                sources={
                    p.name: acceptance.digest(p)
                    for p in (
                        Path(__file__),
                        Path(__file__).with_name("joint_mount_chd_recovery.py"),
                    )
                },
            ),
        )
    finally:
        INSTALLATION.reset(token)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run")
    run.add_argument("folder", type=Path)
    run.add_argument("--window-s", type=float, default=60)
    sub.add_parser("request").add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.action == "run":
        asyncio.run(acquire(args.folder.resolve(), args.window_s))
    else:
        send_request(args.folder.resolve())
