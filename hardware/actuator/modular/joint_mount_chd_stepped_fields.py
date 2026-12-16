"""Run the current inclined four-axis controller on the enrolled dim and substituted fields."""

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from joint_mount_chd_workcell_mount_trial import acceptance, InclinedMount, INSTALLATION
from joint_mount_chd_stepped_inspection import SteppedInspection
from joint_mount_chd_force_live import model_digest

CASES = ("offset-substitution", "indexed-offset-dim")
HERE = Path(__file__).resolve().parent
OUT = (
    HERE
    / "generated/post-mount/chd-20/arrangement-screen/mount-cone/microscope/stepped-fields"
)


async def acquire(out):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("Unexpected model checkpoint")
    out.mkdir(parents=True, exist_ok=False)
    manifest = dict(
        requested=list(CASES),
        cases={},
        status="started",
        model_digest=acceptance.CHECKPOINT,
        started_at=datetime.now(timezone.utc).isoformat(),
        sources={
            p.name: acceptance.digest(p)
            for p in [
                Path(__file__),
                Path(acceptance.__file__),
                *[
                    HERE / n
                    for n in [
                        "joint_mount_chd_stepped_inspection.py",
                        "joint_mount_chd_camera_steps.py",
                        "joint_mount_chd_workcell_mount.py",
                        "joint_mount_chd_refusal_readback.py",
                    ]
                ],
            ]
        },
    )
    try:
        for name in CASES:
            mount = InclinedMount(2, 170)
            token = INSTALLATION.set(mount)
            try:
                acceptance.save(out / "run.json", manifest)
                captured = await acceptance.run_case(
                    name, out, inspection_type=SteppedInspection
                )
                manifest["cases"][name] = dict(**captured, mount=asdict(mount))
                print(name, "acquired", flush=True)
            finally:
                INSTALLATION.reset(token)
        manifest["status"] = "complete"
    except BaseException as exc:
        manifest.update(status="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        manifest["ended_at"] = datetime.now(timezone.utc).isoformat()
        acceptance.save(out / "run.json", manifest)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    asyncio.run(acquire(p.parse_args().output.resolve()))
