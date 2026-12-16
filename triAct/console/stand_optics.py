"""Reviewed stand's simulated transmitted-light controls, applied before the 12-bit sensor."""

from __future__ import annotations

import math
import numpy as np
from bhms.server.decorators import OneOf, Range
from simlab import imaging
from simlab.simdevice import TwinHost, make_server, simulated_device

OPTICS = "stand-optics-1"
NOMINAL = dict(brightness_pct=60.0, iris_pct=70.0, beam_path="camera", condenser_mm=0.0)
AXES = {
    "focus_fine": "AX01",
    "focus_coarse": "AX02",
    "stage_x_knob": "AX03",
    "stage_y_knob": "AX04",
    "objective": "AX05",
    "brightness_pct": "AX06",
    "iris_pct": "AX07",
    "beam_path": "AX08",
    "condenser_mm": "AX09",
}
LIMITS = {"brightness_pct": (0, 100), "iris_pct": (20, 100), "condenser_mm": (-2, 2)}
PROFILE = "reviewed-dry-stand-illumination-r1"


def validate_optic(control, value):
    if control == "beam_path":
        if value not in ("ocular", "camera"):
            raise ValueError("Choose the camera or ocular beam path")
        return value
    if control not in LIMITS:
        raise ValueError("Unknown stand optical control")
    lo, hi = LIMITS[control]
    if (
        type(value) not in (float, int)
        or not math.isfinite(value)
        or not lo <= value <= hi
    ):
        raise ValueError(f"{control} must be in [{lo}, {hi}]")
    return float(value)


class Illumination:
    def __init__(self):
        self.settings = NOMINAL.copy()
        self.revision = 0
        self._cache = None

    def read(self):
        return {**self.settings, "optics_revision": self.revision}

    def field(self, slide, source):
        s = self.settings
        if s == NOMINAL:
            return source
        # Preserve ordinary SimLab photon/read noise, camera fault semantics and the raw-frame ledger.
        # Only the incident field changes. Calibrated source pixels are 1 µm across.
        key = (slide, tuple(s.values()))
        if self._cache is None or self._cache[0] != key:
            if s["beam_path"] == "ocular" or s["brightness_pct"] == 0:
                signal = np.broadcast_to(np.float32(0), source.shape)
            else:
                iris = s["iris_pct"] / NOMINAL["iris_pct"]
                h = abs(s["condenser_mm"])
                throughput = (
                    s["brightness_pct"]
                    / NOMINAL["brightness_pct"]
                    * iris**1.25
                    * math.exp(-0.20 * h * h)
                )
                sigma = math.hypot(max(0, 1 / iris - 1) * 1.1, 0.85 * h)
                # Narrow apertures soften the spatial edges. A mispositioned condenser also reduces
                # contrast through modeled stray light. Above nominal aperture the veil rises.
                veil = min(0.45, 0.12 * h + 0.22 * max(0, iris - 1))
                filtered = imaging._gaussian_blur(source, sigma)
                signal = throughput * ((1 - veil) * filtered + veil * 0.84)
            self._cache = key, signal
        return self._cache[1]


def build_optics(world, scope, state_dir, *, read_only=False, beam_reference=False):
    srv = make_server(world, "simlab-triact-stand-optics", state_dir=state_dir)
    dev = simulated_device(
        srv,
        OPTICS,
        name="Stand illumination and beam routing",
        capabilities=["triact.stand-optics"],
        identity={"manufacturer": "TriAct", "model": PROFILE, "firmwareVersion": "1"},
        resources=[OPTICS + "/optics"],
        description="AX06–09 on the reviewed simulated dry stand. Positions are model coordinates; inspect fresh camera pixels for optical evidence.",
    )
    host = TwinHost(world, dev)
    fields = {
        "brightness_pct": "%",
        "iris_pct": "%",
        "condenser_mm": "mm",
        "beam_path": str,
        "optics_revision": Range(0, None, unit="1", integer=True),
    }

    @dev.property(schema=fields, evidence="simulated")
    def optical_state():
        """Settled optical settings of the four bounded simulated stand axes."""
        host.check_sensor("stand_optics")
        return scope.illumination.read()

    if read_only:

        @dev.property(
            schema={"seated": bool, "objective": Range(0, 100, integer=True, unit="1")},
            evidence="simulated",
        )
        def turret_seat():
            """Independent seated barrel at the physical knob. Zero denotes travel between stations."""
            host.check_sensor("stand_optics")
            if getattr(scope, "turret_motor_moving", False):
                raise RuntimeError("Turret motor is moving")
            seated = not getattr(scope, "turret_station_open", False)
            return {
                "seated": seated,
                "objective": int(scope.magnification) if seated else 0,
            }

        if beam_reference:

            @dev.property(evidence="simulated")
            def beam_selector_seat() -> str:
                """Independent downstream port labels, with explicit transit at a released stop."""
                host.check_sensor("stand_optics")
                if scope.beam_motor_moving:
                    raise RuntimeError("Beam selector is moving")
                return scope.beam_selector_read()

        @dev.property(evidence="simulated")
        def optical_drives_settled() -> bool:
            """True when all optical drives have stopped and both selectors occupy detents."""
            host.check_sensor("stand_optics")
            return not bool(
                scope.optical_pods_moving or getattr(scope, "turret_indexing", False)
            )

        return srv

    async def set_axis(ctx, name, value):
        host.begin(ctx)
        value = validate_optic(name, value)
        # A transfer cannot start during optical motion. Check both boundaries before committing.
        if scope.loader is not None:
            world.require_clear_carriage()
        scope.optical_pods_moving += 1
        try:
            await host.elapse(ctx, 0.06)
            if ctx.cancelled.is_set():
                raise host.canceled(ctx, "Optical setting held before settling")
            if scope.loader is not None:
                world.require_clear_carriage()
            if scope.illumination.settings[name] != value:
                scope.illumination.settings[name] = value
                scope.illumination.revision += 1
            world.record(
                OPTICS,
                "optical_pod_set",
                {"pod_axis": AXES[name], "control": name, "value": value},
                ctx.operation_id,
            )
            return host.log.end(ctx.operation_id, scope.illumination.read())
        finally:
            scope.optical_pods_moving -= 1

    action = dict(
        effect="reversible",
        idempotency="absolute",
        completion_evidence="reported",
        cancel="supported",
        max_duration_ms=2500,
        typical_duration_ms=100,
        output=fields,
    )

    @dev.action(**action)
    async def set_brightness_pct(ctx, value: Range(0, 100, unit="%")):
        """AX06. Set lamp dimmer travel in percent."""
        return await set_axis(ctx, "brightness_pct", value)

    @dev.action(**action)
    async def set_iris_pct(ctx, value: Range(20, 100, unit="%")):
        """AX07. Set aperture-lever travel in percent of this profile."""
        return await set_axis(ctx, "iris_pct", value)

    @dev.action(**action)
    async def set_beam_path(ctx, value: OneOf("camera", "ocular")):
        """AX08. Select a photo-port or ocular-only detent."""
        return await set_axis(ctx, "beam_path", value)

    @dev.action(**action)
    async def set_condenser_mm(ctx, value: Range(-2, 2, unit="mm")):
        """AX09. Set condenser height relative to the nominal illumination plane."""
        return await set_axis(ctx, "condenser_mm", value)

    @dev.on_stop(evidence="reported", max_duration_ms=100)
    async def halt(ctx):
        return None

    return srv
