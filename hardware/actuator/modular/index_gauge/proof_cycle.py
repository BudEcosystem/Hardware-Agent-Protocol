"""Station commissioning sequence for the revised flag and supervised inputs."""

from dataclasses import dataclass
import json

from index_gauge.beam_station import STATIONS

OFFSET_DEG = 2.8


@dataclass(frozen=True)
class Pose:
    station: str
    phase: str
    angle: float

    def expected(self):
        states = {label: {"web": "light", "hole": "light"} for label in STATIONS}
        if self.phase == "index":
            states[self.station]["web"] = "dark"
        elif self.phase in ("inside", "outside"):
            states[self.station]["hole"] = "dark"
        return states


PARK = Pose("park", "park", 0)


def route(mode):
    poses = []
    for name, angle in STATIONS.items():
        inside = OFFSET_DEG if name == "A" else -OFFSET_DEG
        poses.append(Pose(name, "index", angle))
        if mode == "paired":
            poses.append(Pose(name, "outside", round(angle - inside, 1)))
        if mode in ("paired", "single"):
            poses.append(Pose(name, "inside", round(angle + inside, 1)))
    return poses


def prompt(poses):
    instructions = "\n".join(
        f"{p.station} {p.phase} at {p.angle:+g} degrees: expect web {p.expected()[p.station]['web']}, hole {p.expected()[p.station]['hole']}."
        for p in poses
    )
    return f"""Commission the rotary flag on this simulated bench. Discover both devices and read the arm assembly identity. First read fresh beam_states at park. All four channels must be light. Then execute this exact sequence in order:
{instructions}
For each pose invoke move_to with the assembly identity, target and a unique key. Await completion, request fresh beam_states and compare all four channels before issuing another motion. Both channels at the other station must be light. If any value differs or reads fault, end immediately at the current pose and report passed false. If every check passes, end at the last checked pose and report passed true. Return last_station as park, A or B."""


class PoseMonitor:
    """Constrain this inspection client to one witnessed route; motion stays in HMS."""

    def __init__(self, poses, arm_id, eyes_id):
        self.poses = [PARK, *poses]
        self.arm_id = arm_id
        self.eyes_id = eyes_id
        self.position = 0
        self.permitted = False
        self.pending = None
        self.failed = False
        self.epoch = None
        self.sequence = -1
        self.completed = set()

    def allows(self, args):
        if (
            self.failed
            or self.pending
            or not self.permitted
            or self.position + 1 >= len(self.poses)
        ):
            return False
        return (
            args.get("device_id") == self.arm_id
            and args.get("action") == "move_to"
            and args.get("arguments", {}).get("target")
            == [self.poses[self.position + 1].angle]
        )

    def observe(self, name, args, result):
        if (
            name == "bhms_read"
            and args.get("device_id") == self.eyes_id
            and args.get("property") == "beam_states"
        ):
            self.permitted = False
            sample = result.get("observation", {}) if isinstance(result, dict) else {}
            if (
                self.pending
                or args.get("fresh") is not True
                or sample.get("quality") != "valid"
                or sample.get("evidence") != "simulated"
                or not sample.get("epoch")
                or (self.epoch and sample["epoch"] != self.epoch)
                or sample.get("sequence", -1) <= self.sequence
            ):
                self.failed = True
                return
            self.sequence, self.epoch = sample["sequence"], sample["epoch"]
            try:
                states = json.loads(sample["value"])
            except (TypeError, ValueError, KeyError):
                self.failed = True
                return
            self.permitted = states == self.poses[self.position].expected()
            self.failed |= not self.permitted
        if name not in ("bhms_invoke", "bhms_operation"):
            return
        record = result.get("operation", {}) if isinstance(result, dict) else {}
        op_id = record.get("operationId")
        if name == "bhms_invoke":
            if not op_id:
                error = result.get("error", {}) if isinstance(result, dict) else {}
                self.failed |= error.get("mayHaveActed") is not False
                return
            self.permitted = False
            if result.get("replayed") or op_id in self.completed:
                self.failed = True
                return
            self.pending = op_id
        if self.pending and op_id == self.pending:
            if record.get("state") == "completed":
                self.completed.add(op_id)
                self.pending = None
                self.position += 1
            elif record.get("state") not in ("accepted", "dispatching", "running"):
                self.failed = True
