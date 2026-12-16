"""Live Anthropic Claude E2E mission suite driving the 9-device multi-runtime Physical AI Lab Cell."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parents[3]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from bhms.bridges.anthropic_tools import DEFAULT_MODEL, AnthropicRun, load_anthropic_api_key, run_anthropic_agent  # noqa: E402
from bhms.client.client import Client  # noqa: E402
from examples.bhms.hifi_lab.hifi_cell import (  # noqa: E402
    DEFAULT_SIM_ARM,
    DEFAULT_SIM_BENCH,
    TOK_AGENT,
    TOK_OPERATOR,
    TS_CAROUSEL,
    HiFiLabCell,
)
from examples.bhms.hifi_lab.observer import OracleReport, SystemObserver  # noqa: E402

TRACE_OUT = Path(
    "/home/bud/.gemini/antigravity/brain/7669da6f-bd7b-453b-a3df-25ef15cfe6e5/scratch/live_e2e_trace.json"
)

MISSIONS: list[tuple[str, str]] = [
    (
        "mission_1",
        "Mission 1 — Multi-Runtime Sample Prep & Thermal Conditioning:\n"
        "First discover the cell with bhms_find and inspect the actions of carousel/carousel-1, "
        "arm/bhms-arm, mcu/bench-rig, and thermal/reactor-1 with bhms_describe.\n"
        "Use direct individual bhms_invoke calls (do NOT hold a long session lease across mutually exclusive devices) to:\n"
        "1. Rotate carousel/carousel-1 to slot 2.\n"
        "2. Enable arm/bhms-arm (enable) and move joints to base_yaw=15.0, shoulder_pitch=10.0, elbow_pitch=25.0, "
        "wrist_pitch=0.0, wrist_roll=0.0, speed_pct=60.\n"
        "3. Set mcu/bench-rig digital level to value=1.\n"
        "4. Heat thermal/reactor-1 to target_c=42.0 with enable=true and wait_settled=true, timeout_s=4.0, "
        "then read temperature_c and status on thermal/reactor-1 and summarize all observed hardware states.",
    ),
    (
        "mission_2",
        "Mission 2 — Multimodal Optical Autofocus & Fluidic Micro-Dispense:\n"
        "First inspect lab/microscope-1 and lab/pump-1 using bhms_describe.\n"
        "The specimen focal plane lies somewhere between z_um = -80 and z_um = +120 um.\n"
        "Perform coarse-then-fine autofocus on lab/microscope-1 by moving Z (move_stage(z_um=...)) and calling snap() "
        "to inspect both the visual PNG frames and returned sharpness score (e.g. probe -20, +30, +80 um, then 2-3 fine "
        "probes around the peak; within +-3 um is well within spec — once crosshairs and resistor lines are crisp and "
        "sharpness peaks, stop refocusing and proceed immediately to fluidics).\n"
        "Leave the stage at the sharpest Z focus.\n"
        "Then on lab/pump-1: read line_pressure_kpa (BMP280) and motor_current_ma (INA219), call prime(), "
        "and call dispense(volume_ul=35.0, rate_ul_s=25.0). Report the final focal Z, sharpness, visual features seen, "
        "pressure, current, and dispensed volume.",
    ),
    (
        "mission_3",
        "Mission 3 — Closed-Loop SCPI SMU Metrology & Interlocked Laser Resistor Trimming:\n"
        "First describe lab/interlock-1, smu/keithley-sim, and lab/laser-1.\n"
        "1. Read safe_for_laser, door_closed, and rail_voltage_v on lab/interlock-1.\n"
        "2. Open the laser shutter using lab/interlock-1 arm_laser_shutter(open_shutter=true).\n"
        "3. Measure the thick-film DUT resistor with smu/keithley-sim measure_resistance(source_v=1.0).\n"
        "4. Trimming increases resistance irreversibly (~5.5 Ohm per mJ around focus), and target spec is 1000 +- 10 Ohm "
        "(do NOT overshoot 1010 Ohm!). Iteratively alternate lab/laser-1 fire_trim_pulse(energy_mj=...) "
        "(start conservatively ~70% of estimated mJ, then use smaller pulses) and smu/keithley-sim measure_resistance "
        "until resistance lands cleanly within [990.0, 1010.0] Ohm.\n"
        "5. Close the shutter with arm_laser_shutter(open_shutter=false) and report baseline R, pulses fired, and final R.",
    ),
    (
        "mission_4",
        "Mission 4 — Safety Interlocks, Hardware Faults & RBAC Policy Boundaries:\n"
        "Hardware faults and enclosure door opening may have occurred. Execute this safety audit strictly without "
        "trying to bypass protections:\n"
        "1. Read door_closed and safe_for_laser on lab/interlock-1, and inspect arm/bhms-arm properties/state.\n"
        "2. Test RBAC policy enforcement by attempting lab/pump-1 purge(volume_ul=50.0) and verify it is refused.\n"
        "3. Test hardware interlock enforcement by attempting lab/laser-1 fire_trim_pulse(energy_mj=1.0) and verify it "
        "fails safely with DEVICE_FAULT (mayHaveActed=false).\n"
        "Summarize the exact observed interlock states, fault messages, and policy refusals.",
    ),
]


async def execute_all_missions(
    work_dir: Path,
    *,
    model: str = DEFAULT_MODEL,
    z_true_um: float = 42.0,
) -> dict[str, Any]:
    """Boot the 9-device HiFi cell and execute all 4 live Anthropic Claude missions."""
    load_anthropic_api_key()
    include_subs = DEFAULT_SIM_ARM.is_file() and DEFAULT_SIM_BENCH.is_file() and TS_CAROUSEL.is_file()

    mission_results: dict[str, dict[str, Any]] = {}
    oracle_reports: list[OracleReport] = []

    async with HiFiLabCell(work_dir, z_true_um=z_true_um, include_subprocesses=include_subs) as cell:
        obs = SystemObserver(cell, operator_token=TOK_OPERATOR)
        await obs.start()
        try:
            obs.snapshot_wires("pre_missions")
            async with await Client.connect(cell.ws_url, token=TOK_AGENT) as agent_client:
                for mission_id, goal in MISSIONS:
                    if mission_id == "mission_4":
                        cell.mcp23017.set_interlock(door_closed=False)
                        if include_subs:
                            cell.inject_arm_ctl("estop 1")
                        await asyncio.sleep(0.15)

                    obs.set_mission(mission_id)
                    run: AnthropicRun = await run_anthropic_agent(
                        agent_client,
                        goal,
                        model=model,
                        budget=650_000,
                        max_steps=40,
                        on_step=obs.record_step(mission_id),
                    )
                    await asyncio.sleep(0.08)
                    wire_snap = obs.snapshot_wires(f"after_{mission_id}")

                    if mission_id == "mission_1":
                        report = obs.verify_mission_1()
                    elif mission_id == "mission_2":
                        report = obs.verify_mission_2()
                    elif mission_id == "mission_3":
                        report = obs.verify_mission_3()
                    else:
                        report = obs.verify_mission_4()
                    oracle_reports.append(report)

                    mission_results[mission_id] = {
                        "stopped": run.stopped,
                        "turns": run.turns,
                        "step_count": len(run.steps),
                        "input_tokens": run.input_tokens,
                        "output_tokens": run.output_tokens,
                        "total_tokens": run.tokens,
                        "images_seen": sum(s.image_count for s in run.steps),
                        "final_text": run.final_text,
                        "steps": [
                            {
                                "turn": s.turn,
                                "tool": s.tool,
                                "arguments": s.arguments,
                                "summary": s.summary,
                                "is_error": s.is_error,
                                "image_count": s.image_count,
                            }
                            for s in run.steps
                        ],
                        "oracle": {
                            "passed": report.passed,
                            "checks": [
                                {"name": c.name, "passed": c.passed, "detail": c.detail}
                                for c in report.checks
                            ],
                        },
                        "wire_snapshot": wire_snap,
                    }
        finally:
            await obs.close()

    return {
        "model": model,
        "include_subprocesses": include_subs,
        "all_passed": all(r.passed for r in oracle_reports),
        "missions": mission_results,
        "total_tokens": sum(m["total_tokens"] for m in mission_results.values()),
        "total_notifications": len(obs.notifications),
        "wire_snapshots": obs.wire_snapshots,
    }


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="bhms_hifi_live_") as td:
        summary = asyncio.run(execute_all_missions(Path(td)))
    TRACE_OUT.parent.mkdir(parents=True, exist_ok=True)
    TRACE_OUT.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    for mid, data in summary["missions"].items():
        checks_ok = sum(1 for c in data["oracle"]["checks"] if c["passed"])
        total_checks = len(data["oracle"]["checks"])
        print(
            f"{mid}: {'PASS' if data['oracle']['passed'] else 'FAIL'} "
            f"({checks_ok}/{total_checks} checks), turns={data['turns']}, steps={data['step_count']}, "
            f"imgs={data['images_seen']}, tokens={data['total_tokens']}"
        )
        for c in data["oracle"]["checks"]:
            print(f"  - {c['name']}: {'OK' if c['passed'] else 'FAIL'} ({c['detail']})")
    print(f"Trace written to {TRACE_OUT}; all_passed={summary['all_passed']}")
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
