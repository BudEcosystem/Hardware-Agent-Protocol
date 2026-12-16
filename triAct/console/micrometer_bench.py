"""Private simulated bench and the BHMS client boundary for geometric metrology."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for source in (ROOT / "sdk/python/src", ROOT / "simlab/src"):
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
from bhms.client.client import Client  # noqa: E402
from bhms.server.context import DeviceFault  # noqa: E402
from simlab.scene import BENCH  # noqa: E402
from simlab.twins import knob_actuator, microscope  # noqa: E402
from simlab.world import World  # noqa: E402

if __package__:
    from .stand_optics import (
        AXES,
        NOMINAL,
        OPTICS,
        PROFILE,
        Illumination,
        build_optics,
        validate_optic,
    )
else:
    from stand_optics import (
        AXES,
        NOMINAL,
        OPTICS,
        PROFILE,
        Illumination,
        build_optics,
        validate_optic,
    )

SCOPE = "microscope-1"
KNOBS = "knob-1"
PITCH_UM = 10.0
REFERENCE = "etched-stage-micrometer-10um-r1"


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf8", dir=path.parent, delete=False
    ) as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.write("\n")
        name = f.name
    os.replace(name, path)


JOG_PROFILE = {
    "focus_fine": ("z_um", 100.0, 5, 85),
    "focus_coarse": ("z_um", 1000.0, 5, 85),
    "stage_x_knob": ("x_um", 500.0, 800, 1250),
    "stage_y_knob": ("y_um", 500.0, 800, 1250),
}


def check_jog(axis, rev, state):
    if axis not in JOG_PROFILE or not math.isfinite(rev) or abs(rev) > 0.75:
        raise ValueError(
            "A single reference-slide jog must be ≤0.75 revolution on one known knob"
        )
    key, rate, lo, hi = JOG_PROFILE[axis]
    if not lo <= state[key] + rev * rate <= hi:
        raise ValueError(
            "Jog exceeds reference-slide "
            + ("focus" if key == "z_um" else "stage")
            + " envelope"
        )


class StandWorld(World):
    def turn_joint(self, name, delta_rad, cause):
        if cause is not None and name in JOG_PROFILE:
            x, y = self.stand_scope.true_xy_um()
            try:
                check_jog(
                    name,
                    delta_rad / math.tau,
                    {"x_um": x, "y_um": y, "z_um": self.stand_scope.true_z_um()},
                )
            except ValueError as exc:
                raise DeviceFault(
                    str(exc),
                    proof="The simulated stand stopped the command before rotation",
                    effect="none",
                ) from exc
        super().turn_joint(name, delta_rad, cause)


class CassetteWorld(StandWorld):
    loader = None

    def require_clear_carriage(self):
        if self.loader is not None and not self.loader.clear:
            raise DeviceFault(
                "Transfer carriage has not cleared the working area",
                proof="Motion inhibited before the axis moved",
                effect="none",
            )

    def turn_joint(self, name, delta_rad, cause):
        if cause is not None:
            self.require_clear_carriage()
        super().turn_joint(name, delta_rad, cause)


class TargetScope(microscope.MicroscopeTwin):
    """A geometric slide using SimLab's normal objective, exposure, defocus and sensor."""

    def __init__(self, world, frames, seed, slide_site="microscope_stage"):
        super().__init__(world, device=SCOPE, frames=frames)
        self.loader = None
        self.illumination = Illumination()
        self.optical_pods_moving = 0
        rng = np.random.default_rng([seed, 1699])
        size = 2048
        yy, xx = np.ogrid[:size, :size]
        cx, cy = 1024 + int(rng.integers(-30, 31)), 1024 + int(rng.integers(-24, 25))
        separation = int(rng.integers(40, 54))
        texture = rng.normal(0, 0.004, (size, size)).astype(np.float32)
        self.target = (0.84 + texture).astype(np.float32)
        # Continuous chromium scale and a separately drawn unknown dimensional feature.
        base = cy - 30
        self.target[base : base + 2, 400:1640] = 0.11
        for index in range(-58, 59):
            x = cx + 10 * index
            height = 16 if index % 10 == 0 else 12 if index % 5 == 0 else 8
            self.target[base - height : base + 1, x : x + 2] = 0.09
        for x in (cx - separation // 2, cx - separation // 2 + separation):
            radius = (xx - x) ** 2 + (yy - cy) ** 2
            self.target[(radius >= 3.1**2) & (radius <= 6.3**2)] = 0.08
        world.ledger.add_container(
            "gauge",
            "slide",
            {},
            slide_site,
            meta={"specimen_z_um": float(rng.uniform(34, 53))},
        )

    def _specimen(self, slide):
        if slide == "gauge":
            return self.illumination.field(slide, self.target)
        return self.illumination.field(
            slide, np.broadcast_to(np.float32(0.84), self.target.shape)
        )

    def _empty_field(self):
        # A clear brightfield aperture transmits illumination even with the glass removed.
        return self.illumination.field(
            None, np.broadcast_to(np.float32(0.90), self.target.shape)
        )

    def capture(self, exposure_ms=20.0, cause=None):
        if self.optical_pods_moving:
            raise microscope.CameraUnavailable("Optical pod travel has not settled")
        if self.loader is not None and not self.loader.clear:
            raise microscope.CameraUnavailable(
                "Glass transfer in progress; wait for the carriage to clear"
            )
        return super().capture(exposure_ms, cause)

    def begin_z(self, um, cause=None):
        if not 5 <= um <= 85:
            raise DeviceFault(
                "Focus exceeds 5–85 µm",
                proof="Stand working envelope checked before motion",
                effect="none",
            )
        if self.loader is not None:
            self.world.require_clear_carriage()
        return super().begin_z(um, cause)

    def begin_xy(self, x_um, y_um, cause=None):
        if not (800 <= x_um <= 1250 and 800 <= y_um <= 1250):
            raise DeviceFault(
                "Stage exceeds 800–1250 µm",
                proof="Stand working envelope checked before motion",
                effect="none",
            )
        if self.loader is not None:
            self.world.require_clear_carriage()
        return super().begin_xy(x_um, y_um, cause)

    def begin_objective(self, index, cause=None):
        if index not in getattr(self, "lens_indices", (1, 2)):
            raise DeviceFault(
                "AX05 has no commissioned detent for this objective",
                proof="Turret index checked before motion",
                effect="none",
            )
        if self.loader is not None:
            self.world.require_clear_carriage()
        return super().begin_objective(index, cause)

    def optics_moving(self):
        return self.optical_pods_moving or self.world.time_s < max(
            self._x.t1, self._y.t1, self._z.t1, self._objective_ready_s
        )


@asynccontextmanager
async def bench(
    directory: Path, seed: int, *, cassette=False, resume=None, driven_scene=None
):
    """Serve both real BHMS devices over private local sockets for this context."""
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if any(
        (directory / name).exists() for name in ("bench.json", "raw", "device-state")
    ):
        raise FileExistsError("Use a fresh directory for each simulated bench")
    world_type = CassetteWorld if cassette else StandWorld
    world = world_type(BENCH, seed=seed, attach_arm=False)
    frames = microscope.FrameStore(directory / "raw")
    scope_type = TargetScope if driven_scene is None else driven_scene.scope_type
    scope = scope_type(
        world, frames, seed, "cassette_slot_04" if cassette else "microscope_stage"
    )
    world.stand_scope = scope
    services = {
        SCOPE: microscope.build_server(
            world, scope, state_dir=directory / "device-state"
        )[0],
        OPTICS: build_optics(
            world,
            scope,
            directory / "device-state",
            read_only=driven_scene is not None,
            beam_reference=bool(getattr(driven_scene, "beam_profile", None)),
        ),
    }
    if driven_scene is None:
        services[KNOBS] = knob_actuator.build_server(
            world, state_dir=directory / "device-state"
        )[0]
    else:
        driven_scene.attach(world, scope)
    if cassette:
        from .slide_loader import LOADER, build_loader

        services[LOADER], scope.loader = build_loader(world, scope, directory, resume)
        world.loader = scope.loader
    async with AsyncExitStack() as stack:
        # AF_UNIX has a short pathname limit. Keep the sockets private even for a long run-dir path.
        sockets = Path(
            stack.enter_context(tempfile.TemporaryDirectory(prefix="triact-bhms-"))
        )
        endpoints = {}
        for ident, server in services.items():
            endpoint = "unix:" + str(sockets / (ident + ".sock"))
            stack.push_async_callback(server.close)
            listener = await server.listen(endpoint)
            stack.push_async_callback(listener.close)
            endpoints[ident] = endpoint
        descriptor = {
            "mode": "simulated",
            "scope_id": SCOPE,
            "knob_id": KNOBS,
            "optics_id": OPTICS,
            "stand_profile": PROFILE,
            "pod_axes": AXES,
            "boot_id": str(uuid4()),
            "mount_revision": "rotary-cuff-r1",
            "camera_revision": "simlab-12bit-256-r1",
            "reference": REFERENCE,
            "endpoints": endpoints,
            "raw_frames": str(frames.directory),
        }
        if cassette:
            descriptor["loader_id"] = LOADER
        manifest = directory / "bench.json"
        write_json(manifest, descriptor)
        try:
            yield descriptor
        finally:
            write_json(manifest, {**descriptor, "closed": True})


class Instrument:
    """Only JSON-RPC operations, measured properties and camera artifact pixels reach the agent."""

    turn_quantum = 0.0  # The continuous stand model accepts fractional turns.

    def __init__(self, descriptor, clients):
        self.descriptor = descriptor
        self.clients = clients
        self.count = 0
        self.scope = descriptor["scope_id"]
        self.knobs = descriptor["knob_id"]
        self.epoch = descriptor["boot_id"]
        self.last_capture_time = None
        self.profile_optics = None

    @classmethod
    @asynccontextmanager
    async def connect(cls, desc):
        if desc.get("closed"):
            raise RuntimeError("Bench session has closed")
        async with AsyncExitStack() as stack:
            clients = {}
            for device, endpoint in desc["endpoints"].items():
                client = await Client.connect(endpoint, strict=True)
                stack.push_async_callback(client.close)
                clients[device] = client
            yield cls(desc, clients)

    async def fingerprint(self):
        descriptions = []
        for ident in (self.scope, self.knobs):
            desc = (
                await self.clients[ident].devices_describe(ident)
            ).description.model_dump(mode="json", by_alias=True)
            # Identity and action contracts, plus the concrete mount/camera revision.
            descriptions.append(
                [
                    ident,
                    desc.get("identity"),
                    desc.get("actions"),
                    desc.get("properties"),
                ]
            )
        config = [
            descriptions,
            self.descriptor["mount_revision"],
            self.descriptor["camera_revision"],
            REFERENCE,
        ]
        observations = await self.optical_state()
        self.profile_optics = {k: observations[k] for k in NOMINAL}
        # At nominal settings the existing imager is bit-identical to the pre-optics profile.
        if self.profile_optics != NOMINAL:
            config += [
                self.descriptor.get("stand_profile", PROFILE),
                self.profile_optics,
            ]
        return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()

    async def optical_state(self):
        if "optics_id" not in self.descriptor:
            return {**NOMINAL, "optics_revision": 0}  # Legacy fixed-optics simulation.
        return (await self.optical_observation()).value

    async def optical_observation(self):
        ident = self.descriptor["optics_id"]
        obs = (
            await self.clients[ident].properties_read(
                ident, "optical_state", fresh=True
            )
        ).observation
        if obs.value is None or obs.quality != "valid":
            raise RuntimeError("Invalid stand optical state")
        return obs

    async def observe(self):
        async def read(prop):
            obs = (
                await self.clients[self.scope].properties_read(
                    self.scope, prop, fresh=True
                )
            ).observation
            if obs.value is None or obs.quality == "invalid":
                raise RuntimeError("Invalid microscope reading: " + prop)
            return obs.value

        z, xy, obj, optical = await asyncio.gather(
            read("z_position"),
            read("xy_position"),
            read("objective_magnification"),
            self.optical_state(),
        )
        return {
            "x_um": round(xy["x"], 3),
            "y_um": round(xy["y"], 3),
            "z_um": round(z, 3),
            "objective": int(obj),
            **optical,
        }

    async def invoke(self, device, action, args):
        self.count += 1
        client = self.clients[device]
        reply = await client.actions_invoke(
            device, action, args, operation_key=uuid4().hex, wait_ms=5000
        )
        op = reply.operation
        if not op.settled:
            op = (await client.operations_wait(op.operation_id, 10000)).operation
        if op.state != "completed":
            raise RuntimeError(f"{device}/{action} {op.state}: {op.error}")
        return op.result, {
            "id": op.operation_id,
            "device": device,
            "action": action,
            "arguments": args,
            "effect": op.effect,
        }

    async def turn(self, axis, rev):
        state = await self.observe()
        check_jog(axis, rev, state)
        _, op = await self.invoke(
            self.knobs, "turn", {"knob": axis, "revolutions": float(rev)}
        )
        return {**op, "pod_axis": AXES[axis]}

    async def objective(self, mag):
        if mag not in (10, 20):
            raise ValueError("This gauge run supports 10× and 20×")
        _, op = await self.invoke(
            self.scope, "set_objective", {"index": 1 if mag == 10 else 2}
        )
        return {**op, "pod_axis": AXES["objective"]}

    async def set_optic(self, control, value):
        ident = self.descriptor.get("optics_id")
        if ident is None:
            raise ValueError("This bench has fixed illumination")
        value = validate_optic(control, value)
        _, op = await self.invoke(ident, "set_" + control, {"value": value})
        return {**op, "pod_axis": AXES[control]}

    async def snap(self):
        result, op = await self.invoke(self.scope, "snap", {"exposure_ms": 20.0})
        captured = result["captured_at_s"]
        if result["device_time_s"] - captured > 0.05 or (
            self.last_capture_time is not None and self.last_capture_time >= captured
        ):
            raise RuntimeError("Camera returned a stale exposure")
        self.last_capture_time = captured
        frame_id = result["frame_id"]
        if Path(frame_id).name != frame_id:
            raise ValueError("Invalid camera frame identifier")
        pixels = np.load(
            Path(self.descriptor["raw_frames"]) / (frame_id + ".npy"),
            allow_pickle=False,
        )
        return frame_id, pixels, op
