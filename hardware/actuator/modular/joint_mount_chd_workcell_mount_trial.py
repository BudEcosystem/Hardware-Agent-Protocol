"""Run the enrolled bright specimen on a separately identified, inclined installation."""

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent / "workcell/microscope_acceptance"))
import acceptance

acceptance.sources()
from joint_mount_chd_workcell_mount import INSTALLATION, InclinedMount
from joint_mount_chd_force_live import model_digest

CASE = "indexed-offset-bright"
SCENARIOS = {
    "shallow": (2, 170),
    "shallow-stepped": (2, 170),
    "adverse": (8, 170),
    "stage": (5.5, 135),
    "early-readback": (8, 170),
}


async def acquire(folder, scenario):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("model checkpoint differs")
    mount = InclinedMount(*SCENARIOS[scenario])
    folder.mkdir(parents=True, exist_ok=False)
    receipt = dict(
        case=CASE,
        scope="inclined four-axis microscope simulation",
        state="started",
        started_at=datetime.now(timezone.utc).isoformat(),
        scenario=scenario,
        model_sha256=acceptance.CHECKPOINT,
        gravity_m_s2=mount.gravity.tolist(),
        force_radius_n=10,
        contact_range_mm=[25, 50],
        source_sha256={
            p.name: acceptance.digest(p)
            for p in [
                Path(__file__),
                *[
                    Path(__file__).parent / n
                    for n in (
                        "joint_mount_chd_workcell_mount.py",
                        "joint_mount_chd_refusal_readback.py",
                        "joint_mount_chd_refusal_state.py",
                        "joint_mount_chd_camera_loss.py",
                        "joint_mount_chd_camera_steps.py",
                        "joint_mount_chd_stepped_inspection.py",
                        "workcell/microscope_acceptance/acceptance.py",
                        "joint_mount_socket_trial.py",
                        "joint_mount_chd_foundation_registration.py",
                    )
                ],
            ]
        },
    )
    acceptance.save(folder / "installation.json", receipt)
    token = INSTALLATION.set(mount)
    try:
        from joint_mount_chd_refusal_readback import ReadbackInspection

        from joint_mount_chd_stepped_inspection import SteppedInspection

        variant = (
            SteppedInspection if scenario == "shallow-stepped" else ReadbackInspection
        )
        receipt["capture"] = await acceptance.run_case(
            CASE, folder, inspection_type=variant
        )
        readback = folder / CASE / "refusal-readback.json"
        if readback.exists():
            from joint_mount_chd_refusal_state import terminal_state
            import json

            state = terminal_state(json.loads(readback.read_bytes()))
            acceptance.save(folder / "terminal-state.json", state)
            receipt["terminal_state_sha256"] = acceptance.digest(
                folder / "terminal-state.json"
            )
        receipt["state"] = "acquired"
    except BaseException as exc:
        receipt.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        receipt["ended_at"] = datetime.now(timezone.utc).isoformat()
        INSTALLATION.reset(token)
        acceptance.save(
            folder / "installation.json", dict(**receipt, model=asdict(mount))
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    asyncio.run(acquire(args.output.resolve(), args.scenario))
