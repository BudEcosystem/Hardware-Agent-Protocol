"""Play a preflighted trajectory in simulator time and integrate an interrupt from its published state."""

import asyncio

import numpy as np
from bhms import Canceled, DeviceFault

from power_cut import simulate


class StopPlayback:
    def __init__(self, twin, current, settings=None):
        self.twin = twin
        self.current = current
        self.settings = (
            dict(settings)
            if settings is not None
            else dict(
                horizon_s=1.2,
                retained_drive=dict(accel_deg_s2=54, power_available_s=0.85),
            )
        )
        self.velocity = np.zeros(twin.model.nv)
        self.phase = "idle"
        self.stopping = None
        self.last = None

    async def play(self, path, abort):
        if self.phase not in ("idle", "settled"):
            raise RuntimeError(f"cannot start playback while {self.phase}")
        if abort.is_set():
            raise Canceled(
                effect="none", detail="preflight interrupted before playback"
            )
        self.stopping = None
        self.last = None
        self.phase = "moving"
        loop = asyncio.get_running_loop()
        start = loop.time()
        dt = self.twin.model.opt.timestep
        consumed = 0
        try:
            while self.phase == "moving" and not abort.is_set():
                index = min(int((loop.time() - start) / dt), len(path) - 1)
                self.advance_samples(path, consumed, index, dt)
                consumed = index
                self.current[:], self.velocity = path[index]
                if index == len(path) - 1:
                    self.phase = "idle"
                    return
                await asyncio.sleep(dt)
        except asyncio.CancelledError:
            await self.stop()
            raise
        await self.stop()
        raise Canceled(
            effect="unverified",
            detail="Simulated motion interrupted after playback started. Read joint_positions for the settled pose.",
        )

    async def stop(self):
        if self.phase == "moving":
            self.phase = "stopping"
            self.stopping = asyncio.create_task(
                self.integrate(list(self.current), self.velocity.copy())
            )
        if self.stopping is not None:
            await asyncio.shield(self.stopping)

    def advance_samples(self, path, first, last, dt):
        """Bare arm playback has no independently integrated accessories."""

    def solve_stop(self, initial, velocity):
        return simulate(self.twin, initial, velocity, **self.settings)

    def record_stop(self, initial, velocity, run):
        self.last = dict(
            start_deg=initial, velocity_deg_s=velocity.tolist(), result=run
        )
        self.current[:] = run["final_position_deg"]
        self.velocity = np.array(run["final_velocity_deg_s"])

    def validate_stop(self, run):
        independent = "independent_brake" in run
        confirmed = "modeled-transfer-complete" if independent else "brakes-confirmed"
        if (self.settings.get("independent_brake") or {}).get(
            "transfer_witness"
        ) is not None:
            confirmed = "simulated-witness-confirmed"
        if independent and (
            not run["within_normal_cable_acceleration"]
            or not run["within_normal_cable_speed"]
            or not run["within_cable_twist"]
            or run["first_route_violations_s"]
        ):
            raise DeviceFault(
                "Simulated retained stop exceeded the installed cable envelope",
                partial="simulated motion and power loss occurred",
            )
        if run["settled_from_s"] is None or (
            run["retained_drive"]["release_reason"] != confirmed
        ):
            raise DeviceFault(
                "Simulated brake seating or terminal rest undemonstrated",
                partial="simulated motion and power loss occurred",
                hint="read playback_phase and the recorded stop observations",
            )

    async def integrate(self, initial, velocity):
        self.phase = "stopping"
        try:
            run = await asyncio.to_thread(self.solve_stop, initial, velocity)
            self.record_stop(initial, velocity, run)
            self.validate_stop(run)
            self.phase = "settled"
        except Exception:
            self.phase = "fault"
            raise
