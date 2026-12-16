"""An enrolled microscope work order that parks after a measured illumination limit."""

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from joint_mount_chd_stepped_fields import (
    acceptance,
    INSTALLATION,
    InclinedMount,
    model_digest,
    SteppedInspection,
)
from joint_mount_chd_camera_loss import compare_dials, dial_observation, dial_values
from joint_mount_chd_refusal_state import ENCODER_COUNT_DEG, endpoint_summary
from joint_mount_chd_seat_target import register_seat
from pickup_rack import target
from rack_bead_focus import Inconclusive, MIN_PEAK_DN

FIELD = "indexed-offset-dim"


def verify_sample(before, current, expected, original):
    if (
        endpoint_summary(before["joints"], current["joints"])["net_arm_endpoint"]
        == "insufficient_evidence"
    ):
        raise ValueError("Joint readback identity or order changed")
    if np.max(np.abs(np.array(current["joints"]["value"]) - expected)) > 0.02:
        raise ValueError("Joint readback outside endpoint window")
    if any(
        compare_dials(ref["dials"], [current["dials"]])["status"] != "within_window"
        for ref in (before, original)
    ):
        raise ValueError("Instrument dials changed or observation was stale")


class ParkAfterLimit(SteppedInspection):
    park_azimuth_deg = 0.0

    async def closeout_snapshot(self):
        return dict(
            joints=await self.op.joints(), dials=await dial_observation(self.op)
        )

    async def inspect(self, *args):
        outcome, reason = await super().inspect(*args)
        if outcome != "exposure_limited":
            return outcome, reason
        op = self.op
        record = dict(
            science_outcome=outcome,
            submitted_frame=self.last["frame_id"],
            observations=[],
            state="held",
        )
        count = len(op.moves)

        async def snapshot():
            obs = await self.closeout_snapshot()
            record["observations"].append(obs)
            return obs

        try:
            self.require_healthy()
            if (
                op.seat != "light"
                or not count
                or op.moves[-1]["phase"] != "turn light"
                or op.moves[-1]["state"] != "completed"
                or not op.moves[-1]["lease"]
            ):
                raise ValueError("Missing confirmed illumination seat")
            if (
                len(self.light_bounds) != 2
                or not all(0 < m["upper_dn"] < MIN_PEAK_DN for m in self.light_bounds)
                or self.light_bounds[1]["dial_deg"] - self.light_bounds[0]["dial_deg"]
                < 20
            ):
                raise ValueError("Two usable illumination observations required")
            record["last_science_operation"] = op.moves[-1]["operation_id"]
            record["gain_bounds"] = self.light_bounds
            original = await snapshot()
            held = await snapshot()
            station = op.twin.stations["light"]
            wrist = original["joints"]["value"][-1]
            seat = register_seat(
                op.twin.layout, target(station, seated=True, roll=wrist)
            )
            verify_sample(original, held, seat, original)
            if (
                endpoint_summary(original["joints"], held["joints"])["net_arm_endpoint"]
                != "same_endpoint"
            ):
                raise ValueError("Illumination seat changed between joint observations")

            if any(
                abs(dial_values(held["dials"])[k] - self.dials[k]) > 0.05
                for k in self.dials
            ):
                raise ValueError("Instrument moved after the optical report")
            withdraw = target(station, seated=False, roll=wrist)
            await op.move("withdraw light", withdraw)
            op.operator.seat = None
            clear = await snapshot()
            verify_sample(held, clear, withdraw, original)
            if abs(clear["joints"]["value"][-1] - wrist) > ENCODER_COUNT_DEG:
                raise ValueError("Withdrawal changed wrist orientation")
            park = target(self.park_azimuth_deg, seated=False, roll=0)
            await op.move("park", park)
            parked = await snapshot()
            verify_sample(clear, parked, park, original)
            final = await snapshot()
            verify_sample(parked, final, park, original)
            if (
                endpoint_summary(parked["joints"], final["joints"])["net_arm_endpoint"]
                != "same_endpoint"
            ):
                raise ValueError("Park endpoint differs on repeat observation")
            record["state"] = "parked"
        except (
            Inconclusive,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            RuntimeError,
            OSError,
        ) as exc:
            op.operator.fault = f"exposure-limit closeout: {exc}"
            record.update(state="stopped", reason=str(exc))
        finally:
            record["operations"] = op.moves[count:]
            acceptance.save(self.folder / "exposure-park.json", record)
        return outcome, reason


async def run(folder):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("Unexpected model")
    folder.mkdir(parents=True, exist_ok=False)
    mount = InclinedMount(2, 170)
    token = INSTALLATION.set(mount)
    record = dict(
        case=FIELD,
        controller_sha256=acceptance.digest(Path(__file__)),
        step_sha256=acceptance.digest(
            Path(__file__).with_name("joint_mount_chd_camera_steps.py")
        ),
        model_digest=acceptance.CHECKPOINT,
        started_at=datetime.now(timezone.utc).isoformat(),
        state="started",
    )
    try:
        acceptance.save(folder / "run.json", record)
        record["capture"] = await acceptance.run_case(
            FIELD, folder, inspection_type=ParkAfterLimit
        )
        record["state"] = "acquired"
    except BaseException as exc:
        record.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        record.update(
            ended_at=datetime.now(timezone.utc).isoformat(), mount=asdict(mount)
        )
        acceptance.save(folder / "run.json", record)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    asyncio.run(run(p.parse_args().output.resolve()))
