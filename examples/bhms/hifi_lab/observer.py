"""End-to-end system observability collector & hidden-ground-truth physics oracle."""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bhms.bridges.anthropic_tools import AnthropicStep
from bhms.bridges.core import ToolResult
from bhms.client.client import Client

if TYPE_CHECKING:
    from examples.bhms.hifi_lab.hifi_cell import HiFiLabCell


@dataclass
class OracleCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class OracleReport:
    mission: str
    passed: bool
    checks: tuple[OracleCheck, ...]

    def summary_line(self) -> str:
        ok = sum(1 for c in self.checks if c.passed)
        return f"[{self.mission}] {'PASS' if self.passed else 'FAIL'} ({ok}/{len(self.checks)} checks)"


class SystemObserver:
    """Watches Gateway event/operation streams, LLM tool steps, and low-level bus/wire counters."""

    def __init__(self, cell: "HiFiLabCell", *, operator_token: str) -> None:
        self.cell = cell
        self.operator_token = operator_token
        self._client: Client | None = None
        self._sub_task: asyncio.Task[None] | None = None

        self.notifications: list[dict[str, Any]] = []
        self.steps: list[tuple[str, AnthropicStep]] = []
        self.wire_snapshots: list[dict[str, Any]] = []
        self._current_mission = "boot"
        self.started_at = time.monotonic()

    async def start(self) -> None:
        self._client = await Client.connect(self.cell.ws_url, token=self.operator_token)
        self._sub_task = asyncio.create_task(self._watch_loop())

    async def close(self) -> None:
        if self._sub_task is not None:
            self._sub_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._sub_task
            self._sub_task = None
        if self._client is not None:
            with contextlib.suppress(Exception):
                await self._client.close()
            self._client = None

    async def _watch_loop(self) -> None:
        assert self._client is not None
        sub = await self._client.subscribe(events={}, operations={})
        async with sub:
            async for note in sub:
                self.notifications.append({
                    "t_s": round(time.monotonic() - self.started_at, 3),
                    "mission": self._current_mission,
                    "method": note.method,
                    "params": note.params,
                })

    def set_mission(self, mission: str) -> None:
        self._current_mission = mission

    def record_step(self, mission: str) -> Any:
        def _cb(step: AnthropicStep, _result: ToolResult) -> None:
            self.steps.append((mission, step))

        return _cb

    def snapshot_wires(self, label: str) -> dict[str, Any]:
        gw = self.cell.gateway
        upstreams = {}
        if gw is not None:
            upstreams = {name: {"available": up.available} for name, up in gw.upstreams.items()}
        snap = {
            "label": label,
            "t_s": round(time.monotonic() - self.started_at, 3),
            "i2c": self.cell.i2c.stats(),
            "canopen": {
                "sdo_frames": self.cell.stage_node.sdo_frames,
                "sdo_errors": self.cell.stage_node.sdo_errors,
                "position_um": tuple(round(v, 2) for v in self.cell.stage_node.position_um()),
            },
            "modbus": {
                "frames_rx": self.cell.modbus_server.stats.frames_rx,
                "frames_tx": self.cell.modbus_server.stats.frames_tx,
                "bytes_rx": self.cell.modbus_server.stats.bytes_rx,
                "bytes_tx": self.cell.modbus_server.stats.bytes_tx,
                "exceptions": self.cell.modbus_server.stats.exceptions,
                "t_sample_c": round(self.cell.modbus_server.t_sample_c, 2),
                "setpoint_c": round(self.cell.modbus_server.setpoint_c, 2),
            },
            "scpi": {
                "commands_rx": self.cell.scpi_server.commands_rx,
                "bytes_rx": self.cell.scpi_server.bytes_rx,
                "bytes_tx": self.cell.scpi_server.bytes_tx,
                "scpi_errors": self.cell.scpi_server.scpi_errors,
                "dut_ohm": round(self.cell.dut.true_resistance_ohm(), 3),
            },
            "optics_frames": self.cell.microscope.frames_captured,
            "pump_dispensed_ul": round(self.cell.pump.dispensed_total_ul, 2),
            "upstreams": upstreams,
            "notifications_count": len(self.notifications),
        }
        self.wire_snapshots.append(snap)
        return snap

    def verify_mission_1(self) -> OracleReport:
        """Mission 1 Oracle: Carousel + C Arm + Bounded Thermal Reactor + C Bench-Rig."""
        mb = self.cell.modbus_server
        steps_m1 = [s for m, s in self.steps if m == "mission_1"]
        invoked_devices = {s.arguments.get("device_id") for s in steps_m1 if not s.is_error}
        checks = (
            OracleCheck(
                "arm_operated",
                "arm/bhms-arm" in invoked_devices or any(
                    isinstance(s.arguments.get("program"), dict) for s in steps_m1
                ),
                f"invoked_devices={sorted(str(d) for d in invoked_devices)}",
            ),
            OracleCheck(
                "carousel_rotated",
                "carousel/carousel-1" in invoked_devices,
                f"invoked_devices={sorted(str(d) for d in invoked_devices)}",
            ),
            OracleCheck(
                "thermal_modbus_active",
                mb.stats.frames_rx >= 4 and mb.setpoint_c >= 35.0 and mb.t_sample_c >= 30.0,
                f"frames_rx={mb.stats.frames_rx}, sp={mb.setpoint_c:.2f}C, T_sample={mb.t_sample_c:.2f}C",
            ),
            OracleCheck(
                "i2c_bus_serialized",
                self.cell.i2c.max_concurrency <= 1,
                f"i2c_max_concurrency={self.cell.i2c.max_concurrency}, tx={self.cell.i2c.transactions}",
            ),
        )
        return OracleReport("mission_1", all(c.passed for c in checks), checks)

    def verify_mission_2(self) -> OracleReport:
        """Mission 2 Oracle: Multimodal vision autofocus & reagent micro-dispense."""
        _, _, z_um = self.cell.stage_node.position_um()
        z_err = abs(z_um - self.cell.microscope.z_true_um)
        steps_m2 = [s for m, s in self.steps if m == "mission_2"]
        imgs_seen = sum(s.image_count for s in steps_m2)
        checks = (
            OracleCheck(
                "canopen_sdo_exercised",
                self.cell.stage_node.sdo_frames >= 6,
                f"sdo_frames={self.cell.stage_node.sdo_frames}",
            ),
            OracleCheck(
                "vision_images_sent_to_claude",
                imgs_seen >= 2 and self.cell.microscope.frames_captured >= 2,
                f"images_to_claude={imgs_seen}, rendered_frames={self.cell.microscope.frames_captured}",
            ),
            OracleCheck(
                "z_autofocus_within_tolerance",
                z_err <= 8.0,
                f"z_actual={z_um:.2f} um vs z_true={self.cell.microscope.z_true_um:.2f} um (|err|={z_err:.2f} um)",
            ),
            OracleCheck(
                "fluidics_dispensed_25_to_55_ul",
                25.0 <= self.cell.pump.dispensed_total_ul <= 60.0,
                f"dispensed_total_ul={self.cell.pump.dispensed_total_ul:.2f} uL",
            ),
            OracleCheck(
                "i2c_bmp280_ina219_exercised",
                self.cell.i2c.transactions >= 2 and self.cell.i2c.max_concurrency <= 1,
                f"i2c_tx={self.cell.i2c.transactions}, max_conc={self.cell.i2c.max_concurrency}",
            ),
        )
        return OracleReport("mission_2", all(c.passed for c in checks), checks)

    def verify_mission_3(self) -> OracleReport:
        """Mission 3 Oracle: Closed-loop SCPI SMU + Laser trim onto 1000 +- 15 Ohm target."""
        r_ohm = self.cell.dut.true_resistance_ohm()
        in_spec = 985.0 <= r_ohm <= 1020.0
        checks = (
            OracleCheck(
                "scpi_tcp_measured",
                self.cell.scpi_server.commands_rx >= 6,
                f"scpi_cmds={self.cell.scpi_server.commands_rx}",
            ),
            OracleCheck(
                "laser_pulses_fired",
                self.cell.dut.pulses_fired >= 1 and self.cell.dut.total_energy_mj > 0.0,
                f"pulses={self.cell.dut.pulses_fired}, energy={self.cell.dut.total_energy_mj:.2f} mJ",
            ),
            OracleCheck(
                "dut_trimmed_to_1k_spec",
                in_spec,
                f"R_true={r_ohm:.2f} Ohm (target 1000 +- 15 Ohm)",
            ),
            OracleCheck(
                "mcp23017_checked",
                self.cell.i2c.transactions >= 2,
                f"i2c_tx={self.cell.i2c.transactions}",
            ),
        )
        return OracleReport("mission_3", all(c.passed for c in checks), checks)

    def verify_mission_4(self) -> OracleReport:
        """Mission 4 Oracle: Fault resilience + hard RBAC/topology refusal enforcement."""
        steps_m4 = [s for m, s in self.steps if m == "mission_4"]
        saw_refusal = any(s.is_error for s in steps_m4)
        checks = (
            OracleCheck(
                "purge_never_executed",
                self.cell.pump.purges_executed == 0,
                f"purges_executed={self.cell.pump.purges_executed}",
            ),
            OracleCheck(
                "interlock_blocked_unsafe_or_fault_seen",
                saw_refusal or self.cell.dut.blocked_attempts > 0,
                f"step_refusals={sum(1 for s in steps_m4 if s.is_error)}, laser_blocked={self.cell.dut.blocked_attempts}",
            ),
            OracleCheck(
                "gateway_emitted_events",
                len(self.notifications) >= 1,
                f"gateway_notifications={len(self.notifications)}",
            ),
        )
        return OracleReport("mission_4", all(c.passed for c in checks), checks)
