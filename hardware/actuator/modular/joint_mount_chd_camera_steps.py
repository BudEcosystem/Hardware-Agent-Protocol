"""Advance one seated microscope dial through image-acknowledged absolute setpoints."""

from math import ceil, isfinite
from hashlib import sha256
from pathlib import Path
from joint_mount_chd_camera_loss import (
    DIAL_WINDOW_DEG,
    compare_dials,
    dial_observation,
    dial_values,
)

STEP_DEG = 8.0


def setpoints(start, target):
    if not all(isfinite(v) and abs(v) <= 65.01 for v in (start, target)):
        raise ValueError("invalid wrist range for stepped turn")
    count = max(1, ceil(abs(target - start) / STEP_DEG))
    return [start + (target - start) * i / count for i in range(1, count)] + [target]


def frame_index(frame):
    name = frame["frame_id"]
    epoch, separator, index = name.rpartition("-")
    if (
        not separator
        or not epoch
        or Path(name).name != name
        or type(frame["seq"]) is not int
        or str(frame["seq"]) != index
    ):
        raise ValueError("invalid camera frame identity")
    return epoch, frame["seq"]


class CameraSteps:
    def __init__(self, op, folder):
        self.op, self.folder = op, folder
        self.original = op.drive_knob
        self.records = []

    async def drive(self, knob, target):
        joint = await self.op.rpc(
            "bhms_read", device_id=self.op.did, property="joint_positions", fresh=True
        )
        obs = joint["observation"]
        if obs["quality"] != "valid" or not obs["epoch"] or len(obs["value"]) != 4:
            raise ValueError("fresh seated wrist position missing")
        start = obs["value"][-1]
        commands = setpoints(start, target)
        row = dict(
            knob=knob, target_deg=target, before=obs, planned_deg=commands, steps=[]
        )
        self.records.append(row)
        # Establish freshness across knob requests, including the first motion
        # after the stationary field-identification burst.
        anchor = next(
            (
                c["result"][-1]
                for c in reversed(self.op.optical.calls)
                if c["name"] == "stream_frames"
                and c.get("state") == "completed"
                and isinstance(c.get("result"), list)
                and c["result"]
            ),
            None,
        )
        if anchor is None:
            raise ValueError("missing prior camera observation")
        previous = frame_index(anchor)
        row["camera_anchor"] = anchor["frame_id"]
        previous_dial = await dial_observation(self.op)
        start_dials = dial_values(previous_dial)
        row["before_dials"] = previous_dial
        for cmd in commands:
            step = dict(target_deg=cmd, state="issued")
            row["steps"].append(step)
            begin = len(self.op.optical.calls)
            try:
                burst = await self.original(knob, cmd)
                actions = [
                    c
                    for c in self.op.optical.calls[begin:]
                    if c["name"] == "stream_frames"
                ]
                if len(actions) != 1 or actions[0]["state"] != "completed":
                    raise ValueError("missing completed camera operation")
                action = actions[0]
                images = action["result"]
                if (
                    len(images) != 8
                    or images[0]["frame_id"] != burst["first_frame"]
                    or images[-1]["frame_id"] != burst["last_frame"]
                ):
                    raise ValueError("camera acknowledgement does not cover the step")
                for i, f in enumerate(images):
                    epoch, sequence = frame_index(f)
                    if (
                        epoch != previous[0]
                        or sequence <= previous[1]
                        or (i > 0 and sequence != previous[1] + 1)
                    ):
                        raise ValueError("repeated or unordered camera frame")
                    if (
                        sha256(
                            (
                                self.folder / "frames" / (f["frame_id"] + ".png")
                            ).read_bytes()
                        ).hexdigest()
                        != f["sha256"]
                    ):
                        raise ValueError("camera acknowledgement pixel hash differs")
                    previous = epoch, f["seq"]
                dial = await dial_observation(self.op)
                if (
                    compare_dials(previous_dial, [dial])["status"]
                    == "insufficient_evidence"
                ):
                    raise ValueError("stale downstream step observation")
                previous_dial = dial
                step.update(
                    camera_operation=action["operation"],
                    first_frame=burst["first_frame"],
                    last_frame=burst["last_frame"],
                    dials=dial,
                )
                measured = dial_values(dial)
                if abs(measured[knob] - cmd) > 2:
                    raise ValueError("step missed the downstream dial tolerance")
                for other, start_angle in start_dials.items():
                    if (
                        other != knob
                        and abs(measured[other] - start_angle) > DIAL_WINDOW_DEG
                    ):
                        raise ValueError(
                            f"unselected {other} dial moved outside its {DIAL_WINDOW_DEG} degree window"
                        )
                step["state"] = "acknowledged"
            except (
                ValueError,
                RuntimeError,
                OSError,
                KeyError,
                TypeError,
                IndexError,
            ) as exc:
                step.update(state="unacknowledged", reason=str(exc))
                raise ValueError(
                    f"{knob} step at {cmd:.3f} degrees unacknowledged: {exc}"
                ) from exc
        return burst
