"""Independent stopped-glass plant for the retained six-shelf transfer study.

The native loader writes action/slot and index pins. These are the *only* motion
inputs. All position, inventory and retention witnesses are read from the plant.
Units are mm. Speeds, switch registration and ideal joint holding are fixture
parameters. This deliberately has no glass strength, servo torque or friction
qualification.
"""

from __future__ import annotations

import math
from importlib import import_module
import threading
import time
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

from .stage_clip_plant import OPEN_ANGLE, StageClip

cassette = import_module("triAct.design.rotor-reader.passive-handoff.gate.geometry")

STAGE_X, STAGE_Y, Z = 0.0, -32.0, 156.0
RACK_X, RACK_Y, CLEAR_X, PITCH = -80.0, -144.0, -174.0, 7.5
LENGTH, WIDTH, THICKNESS = 75.0, 25.0, 1.0
GATE_STROKE, JAW_OPEN = cassette.GATE_STROKE, 2.0
LEGACY_CLIP_OPEN = 1.40


class Action(IntEnum):
    OFF = 0
    X_CLEAR = 1
    Y_STAGE = 2
    Y_SLOT = 3
    INDEX = 4
    X_STAGE = 5
    X_SLOT = 6
    JAW_OPEN = 7
    JAW_GRIP = 8
    CLIP_OPEN = 9
    CLIP_CLOSE = 10
    GATE_OPEN = 11
    GATE_CLOSE = 12
    HOLD = 13


def approach(x, goal, increment):
    if abs(goal - x) <= increment:
        return goal
    return x + math.copysign(increment, goal - x)


def shelf_height(slot):
    if slot not in range(1, 7):
        raise ValueError("Shelf must be 1 through 6")
    return (4 - slot) * PITCH


@dataclass
class Glass:
    uid: str
    x: float
    y: float
    z: float
    shelf: int | None
    thickness: float = THICKNESS


class RetainedPlant:
    """Six pieces of stock. Glass may be held simultaneously by two mechanisms."""

    def __init__(
        self,
        *,
        initial_slot=4,
        stage_from_slot=None,
        retained=True,
        interrupted_gate="stuck",
        dock_detent=True,
    ):
        self.lift = shelf_height(initial_slot)
        if stage_from_slot is not None:
            shelf_height(stage_from_slot)
        self.x, self.y = CLEAR_X, STAGE_Y
        self.gate, self.jaw, self.brake_release = 0.0, JAW_OPEN, 0.0
        self.stage_cam = StageClip() if retained else None
        self.legacy_clip = 0.0
        if interrupted_gate not in ("stuck", "closed", "open"):
            raise ValueError("Choose interrupted gate response: stuck, closed or open")
        self.retained = retained
        self.interrupted_gate = interrupted_gate
        self.dock_detent = dock_detent
        self.power = self.stage_safe = self.chain = self.rack = self.io_healthy = True
        self.reconcile = False
        self.glass = []
        for i in range(1, 7):
            g = Glass(
                f"etched-{i:02}", RACK_X, RACK_Y, Z + self.lift - shelf_height(i), i
            )
            if i == stage_from_slot:
                g.x, g.y, g.z, g.shelf = STAGE_X, STAGE_Y, Z, None
            self.glass.append(g)
        self.gripped = None
        self.jaw_jammed = self.gate_jammed = False
        self.incidents = []
        self.history = []
        self.last_action = Action.OFF

    @property
    def slot(self):
        return next((i for i in range(1, 7) if self.lift == shelf_height(i)), None)

    def sheet_at(self, x, y):
        return [g for g in self.glass if (g.x, g.y, g.z) == (x, y, Z)]

    @property
    def clip(self):
        return self.stage_cam.travel if self.stage_cam else self.legacy_clip

    @property
    def clip_open(self):
        return (
            self.stage_cam.at(OPEN_ANGLE)
            if self.stage_cam
            else self.clip == LEGACY_CLIP_OPEN
        )

    @property
    def clip_closed(self):
        return self.stage_cam.at(0) if self.stage_cam else self.clip == 0

    def spans_tooth(self, g):
        tooth = RACK_X + (
            cassette.CLOSED_TOOTH_INBOARD_X if self.retained else -LENGTH / 2 - 0.22
        )
        return (
            g.z == Z and g.y == RACK_Y and g.x - LENGTH / 2 < tooth < g.x + LENGTH / 2
        )

    @property
    def jaw_docked(self):
        return (self.x, self.y) == (STAGE_X, STAGE_Y) or (
            (self.x, self.y) == (RACK_X, RACK_Y) and self.slot is not None
        )

    @property
    def jaw_bolt_depth(self):
        # Both station keys retract the same bolt. 1.45 mm withdrawal takes up
        # the clearance, then the bolt progressively enters the 1.60 mm plate.
        if self.y == STAGE_Y:
            retreat = STAGE_X - self.x
        elif self.y == RACK_Y and self.slot is not None:
            retreat = RACK_X - self.x
        else:
            return 1.50
        return min(1.50, max(0.0, retreat - 1.45))

    def holders(self, g):
        holders = []
        if self.jaw == 0 and self.gripped is g:
            if self.retained and self.jaw_bolt_depth >= 0.60:
                holders.append("jaw-travel-bolt")
            elif self.retained and self.dock_detent:
                holders.append(
                    "jaw-dock-overcenter" if self.jaw_docked else "jaw-overcenter"
                )
            elif self.power:
                holders.append("powered-jaw")
        if (g.x, g.y, g.z) == (STAGE_X, STAGE_Y, Z) and self.clip_closed:
            holders.append("stage-clip")
        if (g.x, g.y) == (RACK_X, RACK_Y):
            if self.gate == 0:
                holders.append("rack-tooth")
            if self.retained and abs(g.z - Z) >= PITCH - 0.01:
                holders.append("fixed-mouth-keeper")
        return holders

    def _incident(self, text):
        if text not in self.incidents:
            self.incidents.append(text)

    def _track(self, action):
        if action != self.last_action:
            self.history.append(
                {
                    "action": action.name,
                    "x": self.x,
                    "y": self.y,
                    "lift": self.lift,
                    "jaw": self.jaw,
                    "gate": self.gate,
                    "clip_mm": self.clip,
                    "cam_deg": self.stage_cam.angle if self.stage_cam else None,
                    "jaw_bolt_depth_mm": self.jaw_bolt_depth,
                    "gripped": self.gripped.uid if self.gripped else None,
                }
            )
        self.last_action = action
        for g in self.glass:
            if not self.holders(g):
                self._incident(f"{g.uid}: no positive retention")
            # The archived CAD gives 0.9 mm³ at 30 mm frozen withdrawal when
            # fully returned. Here we screen intersection and do not extrapolate volume.
            if self.spans_tooth(g) and self.gate < 1.1:
                self._incident(f"{g.uid}: returning tooth crosses sheet")

    def _index(self, slot, dt, pins):
        if pins & 4 and self.brake_release == 1 and pins & 1:
            if (self.x, self.y, self.gate, self.jaw) != (CLEAR_X, RACK_Y, 0, JAW_OPEN):
                self._incident("unsafe rack indexing geometry")
                return
            self.lift = approach(self.lift, shelf_height(slot), 540 * dt)
            for g in self.glass:
                if g.shelf is not None and g is not self.gripped:
                    g.z = Z + self.lift - shelf_height(g.shelf)

    def _jaw(self, action, step):
        if self.jaw_jammed:
            return
        if not self.jaw_docked:
            self._incident("jaw commanded away from a supported handoff")
            return
        self.jaw = approach(
            self.jaw, 0.0 if action == Action.JAW_GRIP else JAW_OPEN, step
        )
        if self.jaw == 0 and self.gripped is None:
            aligned = self.sheet_at(self.x, self.y)
            if len(aligned) == 1:
                self.gripped = aligned[0]
        if self.jaw != 0 and self.gripped:
            # Leave glass exactly where the physical jaw released it.
            g = self.gripped
            g.shelf = self.slot if (g.x, g.y) == (RACK_X, RACK_Y) else None
            self.gripped = None

    def advance(self, action, slot, pins, dt):
        """Advance one bounded plant timestep in seconds (fixture speeds)."""
        if not 0 < dt <= 0.01:
            raise ValueError("Use 0 < dt <= 10 ms")
        action = Action(action)
        self.brake_release = approach(
            self.brake_release, float(bool(self.power and pins & 2)), 200 * dt
        )
        if (not self.power or action == Action.OFF) and self.stage_cam:
            self.stage_cam.cut(dt)
        if not self.power:
            if not self.retained:
                self.gate = approach(self.gate, 0.0, 160 * dt)
                self.legacy_clip = approach(self.legacy_clip, 0, 75 * dt)
                self.jaw = approach(self.jaw, JAW_OPEN, 100 * dt)
                if self.jaw > 0:
                    self.gripped = None
            elif 0 < self.gate < GATE_STROKE and self.interrupted_gate != "stuck":
                # At a supported and trapped dock a partly switched gate may
                # settle toward either endpoint. Both limits are exercised.
                end = 0.0 if self.interrupted_gate == "closed" else GATE_STROKE
                self.gate = approach(self.gate, end, 160 * dt)
            if self.retained and self.jaw_bolt_depth == 0 and not self.dock_detent:
                # Fixed key retracts the travel bolt at full depth. With the
                # overcenter spring ineffective, pad/leaf load can open jaws.
                self.jaw = approach(self.jaw, JAW_OPEN, 100 * dt)
                if self.jaw > 0:
                    self.gripped = None
            self._track(Action.OFF)
            return
        if action == Action.INDEX:
            self._index(slot, dt, pins)
        elif action in (Action.JAW_GRIP, Action.JAW_OPEN):
            self._jaw(action, 100 * dt)
        elif action in (Action.GATE_CLOSE, Action.GATE_OPEN) and not self.gate_jammed:
            if self.retained and (
                (self.x, self.y) != (RACK_X, RACK_Y) or self.slot is None
            ):
                self._incident("undocked command cannot move the captive gate")
                self._track(action)
                return
            self.gate = approach(
                self.gate, GATE_STROKE if action == Action.GATE_OPEN else 0.0, 150 * dt
            )
        elif action in (Action.CLIP_CLOSE, Action.CLIP_OPEN):
            if self.stage_cam:
                self.stage_cam.drive(action == Action.CLIP_OPEN, dt)
            else:
                self.legacy_clip = approach(
                    self.legacy_clip,
                    LEGACY_CLIP_OPEN if action == Action.CLIP_OPEN else 0.0,
                    75 * dt,
                )
        elif action in (
            Action.X_CLEAR,
            Action.X_SLOT,
            Action.X_STAGE,
            Action.Y_SLOT,
            Action.Y_STAGE,
        ):
            if self.retained and self.gate not in (0.0, GATE_STROKE):
                self._incident("in-transition gate mechanically captures the carriage")
                return
            if self.jaw not in (0.0, JAW_OPEN) and self.retained:
                self._incident("nonterminal jaw commanded to leave dock")
                return
            old = self.x, self.y
            if action in (Action.Y_STAGE, Action.Y_SLOT):
                if self.x != CLEAR_X:
                    self._incident("side transfer with extended head")
                self.y = approach(
                    self.y, STAGE_Y if action == Action.Y_STAGE else RACK_Y, 1800 * dt
                )
            else:
                goal = {
                    Action.X_CLEAR: CLEAR_X,
                    Action.X_SLOT: RACK_X,
                    Action.X_STAGE: STAGE_X,
                }[action]
                proposed = approach(self.x, goal, 1800 * dt)
                if (
                    self.retained
                    and self.y == RACK_Y
                    and self.jaw == 0
                    and self.gate != GATE_STROKE
                    and self.x <= RACK_X
                    and self.x >= RACK_X - cassette.MAX_QUALIFIED_SWITCHABLE_RETREAT
                    and proposed < self.x
                ):
                    takeup = (
                        cassette.KEY_WELL_WIDTH - cassette.GRIP_ONLY_KEY_WIDTH
                    ) / 2
                    proposed = max(proposed, RACK_X - takeup)
                    self._incident(
                        "closed shutter key blocks departure with gripping jaw"
                    )
                self.x = proposed
            if self.gripped and old != (self.x, self.y):
                g = self.gripped
                if set(self.holders(g)) & {"stage-clip", "rack-tooth"}:
                    self._incident(f"{g.uid}: drag against a retained destination")
                g.x, g.y, g.z, g.shelf = self.x, self.y, Z, None
        self._track(action)

    def contacts(self):
        def empty(x, y):
            return not any(
                g.z == Z and abs(g.y - y) < WIDTH and abs(g.x - x) < LENGTH
                for g in self.glass
            )

        flag = self.slot
        caught = self.sheet_at(self.x, self.y) if self.jaw == 0 else []
        # Model an independent thickness gauge. The 1 mm nominal gauge window
        # is an explicit fixture assumption. Double thickness cannot authorize.
        single = len(caught) == 1 and 0.95 <= caught[0].thickness <= 1.05
        fields = (
            self.power,
            self.chain,
            self.rack,
            self.x == CLEAR_X,
            self.x == STAGE_X,
            self.x == RACK_X,
            self.y == STAGE_Y,
            self.y == RACK_Y,
            flag is not None,
            *[bool(flag and (flag - 1) & (1 << i)) for i in range(3)],
            self.jaw == JAW_OPEN,
            self.jaw == 0,
            bool(caught),
            bool(self.sheet_at(STAGE_X, STAGE_Y)),
            bool(flag and self.sheet_at(RACK_X, RACK_Y)),
            self.clip_open,
            self.clip_closed,
            self.gate == GATE_STROKE,
            self.gate == 0,
            self.brake_release == 0,
            self.io_healthy,
            single,
            self.stage_safe,
            self.reconcile,
            empty(STAGE_X, STAGE_Y),
            bool(flag and empty(RACK_X, RACK_Y)),
            self.jaw == JAW_OPEN,
            self.brake_release == 1,
        )
        return sum(1 << i for i, v in enumerate(fields) if v)

    def snapshot(self):
        return {
            "power": self.power,
            "action": self.last_action.name,
            "slot": self.slot,
            "x_mm": self.x,
            "y_mm": self.y,
            "lift_mm": self.lift,
            "jaw_mm": self.jaw,
            "gate_mm": self.gate,
            "clip_mm": self.clip,
            "cam_deg": self.stage_cam.angle if self.stage_cam else None,
            "cam_settle_target_deg": self.stage_cam.cut_target
            if self.stage_cam
            else None,
            "jaw_bolt_depth_mm": self.jaw_bolt_depth,
            "sensors": self.contacts(),
            "dock_detent": self.dock_detent,
            "incidents": list(self.incidents),
            "glass": [
                {
                    "uid": g.uid,
                    "xyz_mm": [g.x, g.y, g.z],
                    "shelf": g.shelf,
                    "holders": self.holders(g),
                    "spans_gate": self.spans_tooth(g),
                }
                for g in self.glass
            ],
        }


class PlantPump:
    """Context manager for the native --sensors, --actuators file pair.

    power() and parked() optionally mirror independent external input sources.
    before_step(plant, action, dt) may inject a supply/physical failure before
    a step. Both callbacks must be nonblocking. Use .snapshot() for an atomic read.
    """

    def __init__(
        self, plant, sensors, actuators, *, power=None, parked=None, before_step=None
    ):
        self.plant, self.sensors, self.actuators = plant, Path(sensors), Path(actuators)
        self.index = Path(str(self.actuators) + ".index")
        self.power, self.parked, self.before_step = power, parked, before_step
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.error = None
        self.previous_word = None
        self.thread = threading.Thread(
            target=self._run, daemon=True, name="physical-transfer-plant"
        )

    def _publish(self):
        word = self.plant.contacts()
        if word != self.previous_word:
            tmp = self.sensors.with_name(self.sensors.name + ".plant-tmp")
            tmp.write_text(hex(word))
            tmp.replace(self.sensors)
            self.previous_word = word

    def __enter__(self):
        self._publish()
        self.thread.start()
        return self

    def __exit__(self, typ, value, tb):
        self.stop.set()
        self.thread.join(2)
        if self.thread.is_alive():
            raise RuntimeError("Plant transport did not stop")
        if self.error is not None and typ is None:
            raise RuntimeError("Plant transport failed") from self.error

    def snapshot(self):
        with self.lock:
            return self.plant.snapshot()

    def _run(self):
        last = time.monotonic()
        action, slot, pins = Action.OFF, 0, 0
        try:
            while not self.stop.wait(0.001):
                now = time.monotonic()
                # The fixture's discrete-time clock slows during a host pause.
                # It never applies an unknown dwell at a newly observed output.
                dt = min(0.002, now - last)
                last = now
                try:
                    a, s = map(int, self.actuators.read_text().split())
                    action, slot = Action(a), s
                except (FileNotFoundError, ValueError):
                    pass  # The output writer may be between truncate and write.
                try:
                    pins = int(self.index.read_text())
                except FileNotFoundError:
                    pass
                with self.lock:
                    if self.power is not None:
                        self.plant.power = bool(self.power())
                    if self.parked is not None:
                        self.plant.stage_safe = bool(self.parked())
                    if self.before_step:
                        self.before_step(self.plant, action, dt)
                    self.plant.advance(action, slot, pins, dt)
                    self._publish()
        except Exception as exc:
            self.error = exc
