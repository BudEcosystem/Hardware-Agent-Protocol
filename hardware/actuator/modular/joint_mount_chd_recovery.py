"""Operator-requested withdrawal after an interrupted image reading on the simulated focus station."""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from uuid import uuid4

from joint_mount_chd_camera_loss import dial_observation, compare_dials
from joint_mount_chd_camera_steps import frame_index
from joint_mount_chd_refusal_state import endpoint_summary, ENCODER_COUNT_DEG
from joint_mount_chd_seat_target import register_seat
from joint_mount_chd_stepped_inspection import SteppedInspection
from joint_mount_chd_tilt_bench import write_json
from pickup_rack import target
from rack_bead_focus import Inconclusive


class WindowElapsed(ValueError):
    pass


def publish(path, value):
    """Make a completed local simulation message visible once, without overwriting a prior message."""
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(value, f, indent=2, allow_nan=False)
            f.write("\n")
            f.close()
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def request_for(offer):
    return dict(
        command="withdraw_focus_and_park",
        work_order=offer["work_order"],
        offer_id=offer["offer_id"],
        assembly=offer["assembly"],
        last_operation=offer["last_operation"],
        frame=offer["frame"],
    )


def send_request(folder):
    offer = json.loads((folder / "offer.json").read_bytes())
    publish(folder / "request.json", request_for(offer))


def check_sample(previous, current, folder, expected, *, stationary):
    before, after = previous["joints"], current["joints"]
    status = endpoint_summary(before, after)["net_arm_endpoint"]
    if status == "insufficient_evidence" or stationary and status != "same_endpoint":
        raise ValueError("fresh arm positions do not confirm the expected state")
    if any(abs(x - y) > 0.02 for x, y in zip(expected, after["value"], strict=True)):
        raise ValueError("arm readback differs from the required pose")
    if (
        compare_dials(previous["dials"], [current["dials"]])["status"]
        != "within_window"
    ):
        raise ValueError("downstream dial changed or its readback is stale")
    frames = current["frames"]
    if not isinstance(frames, list) or len(frames) != 3:
        raise ValueError("three fresh camera frames required")
    epoch, seq = frame_index(previous["frames"][-1])
    for i, frame in enumerate(frames):
        next_epoch, next_seq = frame_index(frame)
        if next_epoch != epoch or next_seq <= seq or i and next_seq != seq + 1:
            raise ValueError("camera sequence discontinuity")
        seq = next_seq
        data = (folder / "frames" / (frame["frame_id"] + ".png")).read_bytes()
        if sha256(data).hexdigest() != frame["sha256"]:
            raise ValueError("camera bytes differ from receipt")


class RecoveryInspection(SteppedInspection):
    def __init__(self, *args, mailbox, window, **kwargs):
        super().__init__(*args, **kwargs)
        self.mailbox, self.window = mailbox, window
        self.localizer = self.interrupt_image

    async def snapshot(self):
        return dict(
            joints=await self.op.joints(),
            dials=await dial_observation(self.op),
            frames=await self.op.call("stream_frames", count=3),
        )

    async def interrupt_image(self, preview, model):
        # A controlled outage at the same request boundary as the recorded CLI refusal.
        op = self.op
        prior = dict(
            joints=await op.joints(),
            dials=await dial_observation(op),
            frames=[self.last],
        )
        count = len(op.moves)
        record = dict(
            reason="injected visual provider outage",
            preview_sha256=sha256(preview).hexdigest(),
            before=prior,
            move_count=count,
            observations=[],
            state="held",
        )
        try:
            if not count or op.seat != "focus" or op.fault:
                raise ValueError("focus seat unavailable")
            last = op.moves[-1]
            if (
                last["phase"] != "turn focus"
                or last["state"] != "completed"
                or not last["lease"]
            ):
                raise ValueError(
                    "previous arm operation did not complete a leased focus turn"
                )
            station = op.twin.stations["focus"]
            wrist = prior["joints"]["value"][-1]
            seated = register_seat(
                op.twin.layout, target(station, seated=True, roll=wrist)
            )
            if (
                max(abs(a - b) for a, b in zip(last["target"], seated, strict=True))
                > 0.02
            ):
                raise ValueError("last focus operation differs from observed seat")

            async def observe(previous, expected, stationary):
                sample = await self.snapshot()
                record["observations"].append(sample)
                check_sample(
                    previous, sample, self.folder, expected, stationary=stationary
                )
                if (
                    compare_dials(prior["dials"], [sample["dials"]])["status"]
                    != "within_window"
                ):
                    raise ValueError("downstream dial left original tolerance")
                self.last = sample["frames"][-1]
                return sample

            hold = await observe(prior, seated, True)
            offer = dict(
                work_order=self.mailbox.name,
                offer_id=uuid4().hex,
                assembly=op.digest,
                last_operation=last["operation_id"],
                frame=self.last["frame_id"],
            )
            publish(self.mailbox / "offer.json", offer)
            deadline = monotonic() + self.window
            while (
                monotonic() < deadline and not (self.mailbox / "request.json").exists()
            ):
                await asyncio.sleep(0.1)
            if monotonic() >= deadline:
                raise WindowElapsed("request window elapsed")
            request = json.loads((self.mailbox / "request.json").read_bytes())
            if request != request_for(offer):
                raise ValueError("request does not match the observed work order")
            release = await observe(hold, seated, True)
            if len(op.moves) != count or op.seat != "focus" or monotonic() >= deadline:
                raise ValueError("release no longer current")
            wrist = release["joints"]["value"][-1]
            withdraw = target(station, seated=False, roll=wrist)
            await op.move("withdraw focus", withdraw)
            op.operator.seat = None
            clear = await observe(release, withdraw, False)
            if abs(clear["joints"]["value"][-1] - wrist) > ENCODER_COUNT_DEG:
                raise ValueError("withdrawal changed wrist roll")
            park = target(0, seated=False, roll=0)
            await op.move("park", park)
            parked = await observe(clear, park, False)
            await observe(parked, park, True)
            record.update(state="parked", reason="requested recovery completed")
        except WindowElapsed as exc:
            record.update(state="held", reason=str(exc))
        except (
            ValueError,
            TypeError,
            RuntimeError,
            KeyError,
            IndexError,
            OSError,
        ) as exc:
            record.update(state="stopped", reason=str(exc))
        finally:
            record["operations"] = op.moves[count:]
            write_json(self.folder / "recovery.json", record)
            # End the science order independently of the outcome of the mechanical recovery.
        raise Inconclusive(record["reason"])
