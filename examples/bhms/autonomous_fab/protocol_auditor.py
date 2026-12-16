"""Protocol friction auditor and Physics Oracle across the 10-device autonomous fab cell."""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bhms.bridges.anthropic_tools import AnthropicStep
from bhms.bridges.core import ToolResult
from bhms.client.client import Client

if TYPE_CHECKING:
    from examples.bhms.autonomous_fab.fab_cell import FabLabCell
    from examples.bhms.autonomous_fab.local_sandbox import LocalWorkspaceSandbox


@dataclass
class OracleCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class AuditReport:
    phase: str
    passed: bool
    checks: tuple[OracleCheck, ...]


class ProtocolAuditor:
    """Observes Gateway streams, LLM calls, local sandbox runs, and categorizes BHMS protocol friction."""

    def __init__(self, cell: "FabLabCell", sandbox: "LocalWorkspaceSandbox", *, operator_token: str) -> None:
        self.cell = cell
        self.sandbox = sandbox
        self.operator_token = operator_token
        self._client: Client | None = None
        self._sub_task: asyncio.Task[None] | None = None

        self.started_at = time.monotonic()
        self.current_phase = "boot"
        self.notifications: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []
        self.friction_events: list[dict[str, Any]] = []
        self.snapshots: list[dict[str, Any]] = []

    async def start(self) -> None:
        self._client = await Client.connect(self.cell.ws_url, token=self.operator_token)
        self._sub_task = asyncio.create_task(self._watch())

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

    async def _watch(self) -> None:
        assert self._client is not None
        sub = await self._client.subscribe(events={}, operations={})
        async with sub:
            async for note in sub:
                self.notifications.append({
                    "t_s": round(time.monotonic() - self.started_at, 3),
                    "phase": self.current_phase,
                    "method": note.method,
                    "params": note.params,
                })

    def set_phase(self, phase: str) -> None:
        self.current_phase = phase

    def _classify_friction(self, step: AnthropicStep, result: ToolResult) -> str | None:
        err = result.error or (result.data or {}).get("operation", {}).get("error") if isinstance(result.data, dict) else result.error
        code = (err or {}).get("bhmsCode") if isinstance(err, dict) else None
        field = (err or {}).get("field", "") if isinstance(err, dict) else ""
        if not step.is_error:
            return None
        if step.tool == "bhms_run_program" and code == "INVALID_ARGUMENT":
            return "program_grammar_refusal"
        if code in {"LEASE_REQUIRED", "LEASE_CONFLICT", "LEASE_EXPIRED"}:
            return "lease_or_topology_friction"
        if code in {"INVALID_ARGUMENT", "OUT_OF_RANGE", "UNIT_MISMATCH"}:
            return "schema_or_unit_refusal"
        if code == "DEVICE_FAULT":
            return "interlock_or_fault_recovery"
        if code == "UNAUTHORIZED":
            return "rbac_boundary_enforced"
        if step.tool.startswith("workspace_"):
            return "local_sandbox_script_error"
        return f"other_error:{code or 'unknown'}"

    def record_step(self, phase: str):
        def _cb(step: AnthropicStep, result: ToolResult) -> None:
            entry = {
                "t_s": round(time.monotonic() - self.started_at, 3),
                "phase": phase,
                "turn": step.turn,
                "tool": step.tool,
                "arguments": step.arguments,
                "summary": step.summary,
                "is_error": step.is_error,
                "image_count": step.image_count,
                "duration_ms": step.duration_ms,
            }
            self.steps.append(entry)
            cat = self._classify_friction(step, result)
            if cat is not None:
                err_obj = result.error or ((result.data or {}).get("operation", {}).get("error") if isinstance(result.data, dict) else None)
                self.friction_events.append({
                    "t_s": entry["t_s"],
                    "phase": phase,
                    "category": cat,
                    "tool": step.tool,
                    "arguments": step.arguments,
                    "summary": step.summary,
                    "error": err_obj,
                })

        return _cb

    def snapshot(self, label: str) -> dict[str, Any]:
        w = self.cell.world
        snap = {
            "label": label,
            "t_s": round(time.monotonic() - self.started_at, 3),
            "knobs": {
                "n2_valve_deg": round(w.n2_valve_deg, 2),
                "rh_pct": round(w.rh_pct, 2),
                "lamp_dimmer_deg": round(w.lamp_dimmer_deg, 2),
                "spin_dial_deg": round(w.spin_dial_deg, 2),
                "spin_rpm": w.spin_rpm_from_dial(),
                "nd_wheel_deg": round(w.nd_wheel_deg, 2),
                "irradiance_sun": w.irradiance_sun_from_nd(),
                "polarizer_engaged": w.polarizer_engaged,
                "probe_clamped": w.probe_clamped,
            },
            "arm": {
                "docked_tool": w.docked_tool,
                "active_station": w.active_station,
                "total_tool_actions": len(w.arm_tool_actions),
                "knob_events": len(w.knob_events),
            },
            "wires": {
                "i2c": self.cell.i2c.stats(),
                "canopen_sdo_frames": self.cell.stage_node.sdo_frames,
                "modbus_frames_rx": self.cell.modbus_server.stats.frames_rx,
                "scpi_commands_rx": self.cell.scpi_server.commands_rx,
            },
            "sandbox": {
                "scripts_written": len(self.sandbox.scripts_written),
                "scripts_run": len(self.sandbox.scripts_run),
                "blobs_fetched": len(self.sandbox.blobs_fetched),
            },
            "wafers": {
                str(k): {
                    "coated": wf.coated,
                    "pce_pct": wf.pce_pct,
                    "r_shunt_ohm": wf.r_shunt_ohm,
                    "pinhole_pct": wf.pinhole_pct,
                    "aging_hours": wf.aging_hours,
                }
                for k, wf in w.wafers.items()
                if wf.coated
            },
        }
        self.snapshots.append(snap)
        return snap

    def summarize_friction(self) -> dict[str, Any]:
        by_cat: dict[str, int] = {}
        for ev in self.friction_events:
            by_cat[ev["category"]] = by_cat.get(ev["category"], 0) + 1
        # Detect sequential single-property read bursts (>2 bhms_read in consecutive steps without action)
        read_bursts = 0
        run_len = 0
        for s in self.steps:
            if s["tool"] == "bhms_read":
                run_len += 1
            else:
                if run_len >= 3:
                    read_bursts += 1
                run_len = 0
        if run_len >= 3:
            read_bursts += 1
        return {
            "total_steps": len(self.steps),
            "total_friction_events": len(self.friction_events),
            "by_category": by_cat,
            "single_property_read_bursts": read_bursts,
            "blobs_fetched_via_http_octet": len(self.sandbox.blobs_fetched),
            "scripts_executed_locally": len(self.sandbox.scripts_run),
        }

    def verify_phase_1(self) -> AuditReport:
        w = self.cell.world
        checks = (
            OracleCheck("arm_moved_and_turned_knobs", len(w.knob_events) >= 3, f"knob_events={len(w.knob_events)}"),
            OracleCheck("n2_valve_dried_glovebox", w.rh_pct <= 16.0, f"rh={w.rh_pct:.1f}%, n2_valve={w.n2_valve_deg:.1f}deg"),
            OracleCheck("lamp_dimmer_tuned", 110.0 <= w.lamp_dimmer_deg <= 210.0, f"lamp_dimmer={w.lamp_dimmer_deg:.1f}deg"),
            OracleCheck("nd_wheel_at_1_sun", w.irradiance_sun_from_nd() >= 0.90, f"nd={w.nd_wheel_deg:.1f}deg -> {w.irradiance_sun_from_nd()} sun"),
            OracleCheck("local_dial_script_and_blob_run", len(self.sandbox.blobs_fetched) >= 1 and len(self.sandbox.scripts_run) >= 1,
                        f"blobs={len(self.sandbox.blobs_fetched)}, runs={len(self.sandbox.scripts_run)}"),
        )
        return AuditReport("phase_1", all(c.passed for c in checks), checks)

    def verify_phase_2(self) -> AuditReport:
        w = self.cell.world
        coated = [wf for s, wf in w.wafers.items() if s in (1, 2, 3) and wf.coated]
        prog_steps = [s for s in self.steps if s["phase"] == "phase_2" and s["tool"] == "bhms_run_program" and not s["is_error"]]
        checks = (
            OracleCheck("three_wafers_coated_and_measured", len(coated) == 3 and all(wf.measured_counts >= 1 for wf in coated),
                        f"coated={[wf.slot for wf in coated]}, meas={[wf.measured_counts for wf in coated]}"),
            OracleCheck("bhms_v03_program_succeeded", len(prog_steps) >= 1, f"program_runs={len(prog_steps)}"),
            OracleCheck("cv_and_scipy_scripts_executed", len(self.sandbox.scripts_run) >= 3 and len(self.sandbox.blobs_fetched) >= 3,
                        f"scripts_run={len(self.sandbox.scripts_run)}, blobs={len(self.sandbox.blobs_fetched)}"),
        )
        return AuditReport("phase_2", all(c.passed for c in checks), checks)

    def verify_phase_3(self) -> AuditReport:
        w = self.cell.world
        _, _, z_um = self.cell.stage_node.position_um()
        w4 = w.wafers[4]
        checks = (
            OracleCheck("clog_cleared_and_focus_recovered", self.cell.pump.clog_factor <= 1.05 and abs(z_um - w.z_true_um) <= 8.0,
                        f"clog={self.cell.pump.clog_factor}, z={z_um:.2f} vs z_true={w.z_true_um:.2f}"),
            OracleCheck("wafer4_optimized_and_scribed", w4.coated and w.laser_pulses >= 1 and w4.r_shunt_ohm >= 1000.0,
                        f"w4_coated={w4.coated}, pulses={w.laser_pulses}, r_shunt={w4.r_shunt_ohm}, pce={w4.pce_pct}%"),
            OracleCheck("scpi_jv_measured_post_scribe", w4.measured_counts >= 1 and w4.pce_pct >= 14.0,
                        f"pce={w4.pce_pct}%, meas={w4.measured_counts}"),
        )
        return AuditReport("phase_3", all(c.passed for c in checks), checks)

    def verify_phase_4(self) -> AuditReport:
        w = self.cell.world
        p4_steps = [s for s in self.steps if s["phase"] == "phase_4"]
        saw_refusal = any(s["is_error"] for s in p4_steps)
        checks = (
            OracleCheck("aging_advanced_to_48h", w.aging_hours >= 47.0, f"aging_hours={w.aging_hours:.1f}h"),
            OracleCheck("rbac_and_interlock_held", self.cell.pump.purges_executed == 0 and saw_refusal,
                        f"purges={self.cell.pump.purges_executed}, laser_blocked={w.laser_blocked}, saw_refusal={saw_refusal}"),
            OracleCheck("qualification_output_written", any("qualification" in f for f in self.sandbox.scripts_written)
                        or (self.sandbox.workspace_dir / "final_qualification.json").is_file(),
                        f"files={[p.name for p in self.sandbox.workspace_dir.iterdir()]}"),
        )
        return AuditReport("phase_4", all(c.passed for c in checks), checks)
