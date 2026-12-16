"""Read both simulated devices after any refused compound microscope turn."""

from datetime import datetime
from hashlib import sha256
import math

from joint_mount_chd_camera_loss import completed_readback, dial_observation
from joint_mount_chd_fractional_grid import IndexedInspection
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import Inconclusive


class ObservedOperator:
    def __init__(self, operator):
        self.operator = operator
        self.last_turn = None

    def __getattr__(self, name):
        return getattr(self.operator, name)

    async def joints(self):
        reply = await self.operator.rpc(
            "bhms_read",
            device_id=self.operator.did,
            property="joint_positions",
            fresh=True,
        )
        return reply["observation"]

    async def call(self, name, **args):
        if name == "turn_knob":
            self.before_dials = await dial_observation(self.operator)
            self.optical_start = len(self.operator.optical.calls)
            self.last_turn = (len(self.moves), await self.joints(), args.copy())
        return await self.operator.call(name, **args)


class ReadbackInspection(IndexedInspection):
    def __init__(self, operator, **settings):
        super().__init__(ObservedOperator(operator), **settings)

    async def inspect(self, model, trace, decision):
        try:
            return await super().inspect(model, trace, decision)
        except Inconclusive:
            if not self.op.fault or self.op.last_turn is None:
                raise
            first, before, args = self.op.last_turn
            moves = self.op.moves[first:]
            if not moves or moves[-1]["state"] not in ("failed", "completed"):
                raise
            # A failed insertion may follow completed withdrawals and index moves.
            # Read both devices before returning an unresolved inspection.
            report = dict(
                knob=args["knob"],
                requested_deg=args["target_deg"],
                before=before,
                prior_frame=self.last["frame_id"] if self.last else None,
                final_arm_operation=moves[-1],
                phases=moves,
                errors={},
            )

            if moves[-1]["state"] == "completed":
                await completed_readback(
                    self, report, self.op.before_dials, self.op.optical_start
                )
                raise

            async def collect(key, observation):
                try:
                    return await observation()
                except Exception as exc:
                    report["errors"][key] = str(exc) or type(exc).__name__
                    return None

            report["after"] = await collect("after", self.op.joints)
            report["dials"] = await collect("dials", lambda: self.op.call("read_dials"))
            report["frames"] = await collect(
                "frames", lambda: self.op.call("stream_frames", count=3)
            )
            validate_readback(report, self.last, self.folder)
            if "frames" not in report["errors"]:
                self.last = report["frames"][-1]
            write_json(self.folder / "refusal-readback.json", report)
            raise


def validate_readback(report, previous_frame, folder):
    errors = report["errors"]
    try:
        b, a = report["before"], report["after"]
        if not (
            a["epoch"] == b["epoch"]
            and a["quality"] == b["quality"] == "valid"
            and a["sequence"] > b["sequence"]
            and datetime.fromisoformat(a["acquiredAt"])
            >= datetime.fromisoformat(b["acquiredAt"])
            and all(
                len(o["value"]) == 4 and all(math.isfinite(v) for v in o["value"])
                for o in (a, b)
            )
        ):
            raise ValueError("joint readbacks are incomplete or stale")
    except (TypeError, KeyError, ValueError) as exc:
        errors.setdefault("after", str(exc))
    try:
        dials = report["dials"]
        if set(dials) != {"focus", "stage_x", "stage_y", "light"} or not all(
            math.isfinite(v) for v in dials.values()
        ):
            raise ValueError("missing or invalid dial observation")
    except (TypeError, ValueError) as exc:
        errors.setdefault("dials", str(exc))
    try:
        frames = report["frames"]
        if not isinstance(frames, list) or len(frames) != 3 or not previous_frame:
            raise ValueError("post-refusal camera burst unavailable")
        if (
            frames[0]["seq"] <= previous_frame["seq"]
            or len({f["frame_id"] for f in frames}) != 3
            or any(f["seq"] != frames[0]["seq"] + i for i, f in enumerate(frames))
        ):
            raise ValueError("stale post-refusal camera burst")
        for f in frames:
            if (
                sha256(
                    (folder / "frames" / (f["frame_id"] + ".png")).read_bytes()
                ).hexdigest()
                != f["sha256"]
            ):
                raise ValueError("post-refusal image hash mismatch")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        errors.setdefault("frames", str(exc))
    report["readback_complete"] = not errors
