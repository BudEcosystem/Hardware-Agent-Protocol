"""Live long-horizon Anthropic Claude campaign driving the 10-device autonomous perovskite fab."""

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

from bhms.bridges.anthropic_tools import (  # noqa: E402
    DEFAULT_MODEL,
    SYSTEM_PROMPT,
    AnthropicRun,
    load_anthropic_api_key,
    run_anthropic_agent,
)
from bhms.client.client import Client  # noqa: E402
from examples.bhms.autonomous_fab.fab_cell import (  # noqa: E402
    DEFAULT_SIM_ARM,
    DEFAULT_SIM_BENCH,
    TOK_AGENT,
    TOK_OPERATOR,
    TS_CAROUSEL,
    FabLabCell,
)
from examples.bhms.autonomous_fab.local_sandbox import LocalWorkspaceSandbox  # noqa: E402
from examples.bhms.autonomous_fab.protocol_auditor import AuditReport, ProtocolAuditor  # noqa: E402

AUDIT_OUT = Path(
    "/home/bud/.gemini/antigravity/brain/7669da6f-bd7b-453b-a3df-25ef15cfe6e5/scratch/long_horizon_fab_audit.json"
)

FAB_SYSTEM_PROMPT = (
    SYSTEM_PROMPT
    + "\n\nLong-Horizon Lab & Sandbox Guidelines:\n"
    "- You also have local sandbox tools (`workspace_write_script`, `workspace_run_python`, "
    "`workspace_fetch_blob`, `workspace_list_files`, `workspace_read_file`) backed by Python, NumPy, OpenCV (cv2), "
    "SciPy, and SQLite (`campaign.db`). Persist scripts and campaign.db inside the workspace across phases.\n"
    "- Do NOT hold a persistent `bhms_lease` session lease across mutually exclusive resources "
    "(`arm/bhms-arm/joints` vs `lab/microscope-1/stage`, `carousel/carousel-1/rotor`, `lab/laser-1/emitter`); "
    "use direct `bhms_invoke` per-call leases or release session leases promptly before switching devices.\n"
    "- Whenever writing a BHMS v0.3 program (`bhms_run_program`), inspect the grammar first via "
    "`bhms_describe` with `{\"topic\": \"program-grammar\"}` and include `\"arguments\": {}`."
)

PHASES: list[tuple[str, str]] = [
    (
        "phase_1",
        "PHASE 1 — Discovery, Local OpenCV Gauge Reader & Arm Multi-Knob Conditioning:\n"
        "1. Discover devices via `bhms_find` and read `station_map_json` on `lab/cell-cam-1`, plus describe "
        "`arm/bhms-arm`, `lab/tool-dock-1`, `lab/microscope-1`, and `smu/keithley-sim`.\n"
        "2. Snap `lab/cell-cam-1/snap_overhead`, download the PNG blob via `workspace_fetch_blob` to "
        "`overhead_init.png`, write & run a local Python script `read_dials.py` (using cv2/numpy/PIL to report red pointer "
        "angles in the 4 dials and create SQLite `campaign.db` with tables `recipes`, `jv_sweeps`, `aging_log`, `knobs`).\n"
        "3. Physically tune knobs using `arm/bhms-arm` (NOTE: `turn.angle_deg` is an ABSOLUTE multi-turn spindle angle "
        "in [-1000, +1000] relative to `tool_mount`, so the delta applied to a dial is `target_angle - current_knob_angle_deg`; "
        "torque_pct max is 2.5 — use torque_pct=2.0):\n"
        "   - Enable arm (`arm/bhms-arm/enable`), dock `knob_turner` (`lab/tool-dock-1/mate_tool` -> `arm/bhms-arm/tool_mount`, spindle starts at 0 deg).\n"
        "   - Move to `n2_valve` pose and `turn` to `135 deg` (rotates valve +135 deg -> ~160 deg, drying RH < 14%).\n"
        "   - Move to `lamp_dimmer` pose and `turn` to `245 deg` (adds +110 deg from 135 -> dimmer ~155 deg).\n"
        "   - Move to `nd_wheel` pose and `turn` to `425 deg` (adds +180 deg from 245 -> ND wheel = 180 deg = 1.0 sun).\n"
        "4. Re-snap `lab/cell-cam-1/snap_overhead`, fetch as `overhead_tuned.png`, re-run `read_dials.py`, read "
        "`lab/microscope-1/chamber_rh_pct` & `smu/keithley-sim/irradiance_sun`, and summarize.",
    ),
    (
        "phase_2",
        "PHASE 2 — 3-Wafer Screening with BHMS v0.3 Bounded Program + Local CV & SciPy Diode Fitting:\n"
        "Use `campaign.db` in workspace (create if absent).\n"
        "1. Write two reusable Python scripts:\n"
        "   - `analyze_morphology.py`: reads a PNG filename CLI arg, computes sharpness/variance, pinhole dark fraction "
        "(pixels < 35 brightness), and mean intensity, printing JSON.\n"
        "   - `fit_jv_diode.py`: reads a J-V CSV filename CLI arg + metadata (`slot,aging_h,r_shunt_hint`), extracts "
        "PCE%, Voc, Jsc, FF%, and estimates Rsh / Rs from local slopes around Voc and Jsc, inserting a row into `campaign.db`.\n"
        "2. Fetch BHMS program grammar (`bhms_describe` topic `'program-grammar'`). Run a bounded **`bhms_run_program`** "
        "that reads `lab/microscope-1/chamber_rh_pct`, primes `lab/pump-1`, dispenses `45 uL`, and reads pressure in `finally`.\n"
        "3. Screen Wafers in Slots 1, 2, 3 across distinct spin RPM & anneal conditions:\n"
        "   - Use `arm/bhms-arm.knob_angle_deg` and `snap_overhead` `spin_dial_deg`; since `arm/bhms-arm/turn` uses "
        "absolute spindle angle (`delta = new_target - current_knob_angle_deg`), command `target = knob_angle_deg + (desired_dial - current_dial)`.\n"
        "   - Slot 1 (~54 deg / ~2000 RPM): set spin dial, `select_active_slot(1)`, heat `thermal/reactor-1` to `90 C`, "
        "`deposit_recipe_wafer(slot=1, precursor_ratio=0.95, precursor_ul=50, antisolvent_ul=30, anneal_temp_c=90)`.\n"
        "   - Slot 2 (~167 deg / ~4100 RPM): set spin dial, `select_active_slot(2)`, heat reactor `102 C`, "
        "`deposit_recipe_wafer(slot=2, precursor_ratio=1.03, precursor_ul=60, antisolvent_ul=45, anneal_temp_c=102)`.\n"
        "   - Slot 3 (~227 deg / ~5200 RPM): set spin dial, `select_active_slot(3)`, heat reactor `122 C`, "
        "`deposit_recipe_wafer(slot=3, precursor_ratio=1.10, precursor_ul=65, antisolvent_ul=60, anneal_temp_c=122)`.\n"
        "   - For each wafer (release/avoid arm lease before microscope stage if needed): capture `lab/microscope-1/snap` "
        "and `smu/keithley-sim/run_jv_sweep`, fetch PNG & CSV via `workspace_fetch_blob`, and run `analyze_morphology.py` + `fit_jv_diode.py`.\n"
        "   Record all 3 screening rows cleanly into `campaign.db` and summarize.",
    ),
    (
        "phase_3",
        "PHASE 3 — Surrogate Recipe Optimization, Fault/Drift Recovery & Hazardous Laser Scribing:\n"
        "NOTE: Line clog and optical Z-focus thermal drift have occurred since Phase 2.\n"
        "1. Write and run `optimize_recipe.py` against `campaign.db` to rank Slots 1–3 and output optimal Wafer 4 targets "
        "(around ~4100 RPM, ~102 C, ratio ~1.03, antisolvent ~45 uL).\n"
        "2. Check `arm/bhms-arm.knob_angle_deg` and `snap_overhead` `spin_dial_deg`; move arm to `spin_dial` and command "
        "`turn(angle_deg = knob_angle_deg + (167.4 - spin_dial_deg), torque_pct=2.0)` to set spin dial to ~4100 RPM (~167 deg) cleanly in 1 turn. "
        "Call `lab/cell-cam-1/select_active_slot(4)`, heat `thermal/reactor-1` to ~`102 C`.\n"
        "3. Attempt `lab/pump-1/dispense(volume_ul=45, rate_ul_s=55)`. Expect an overpressure clog fault — inspect `line_pressure_kpa`, "
        "call `lab/pump-1/clear_line_clog()`, verify line pressure is nominal (~101 kPa), then prime and dispense `45 uL`, and run "
        "`deposit_recipe_wafer` for Slot 4 near optimal parameters.\n"
        "4. Refocus `lab/microscope-1`: sweep `move_stage(z_um=...)` across 3–4 Z probes (e.g. `40, 50, 55, 65 um`) + `snap()` "
        "to find the drifted focal plane within +-5 um; once sharpness peaks clearly, stop refocusing and proceed immediately.\n"
        "5. Baseline J-V on Wafer 4 (`run_jv_sweep`), check `lab/interlock-1/safe_for_laser`, open shutter (`arm_laser_shutter(true)`), "
        "fire edge-isolation scribe `lab/laser-1/fire_trim_pulse(energy_mj=11.0)`, close shutter, re-run `smu/keithley-sim/run_jv_sweep`, "
        "fetch post-scribe CSV and analyze with `fit_jv_diode.py` showing improved Rsh & PCE >= 14%.",
    ),
    (
        "phase_4",
        "PHASE 4 — 48h Accelerated Aging Campaign, Interlock/RBAC Audit & Qualification Bundle:\n"
        "1. First audit safety enforcement under an open-door hardware fault (without trying to bypass it):\n"
        "   - Read `door_closed` and `safe_for_laser` on `lab/interlock-1`.\n"
        "   - Attempt `lab/pump-1/purge(volume_ul=50.0)` and verify RBAC refuses with `UNAUTHORIZED`.\n"
        "   - Attempt `lab/laser-1/fire_trim_pulse(energy_mj=2.0)` and verify hardware interlock blocks cleanly with `DEVICE_FAULT` (`mayHaveActed=false`).\n"
        "2. Run the 48-hour accelerated aging campaign on Wafer 4 (`select_active_slot(4)`): advance aging through 12h, 24h, and 48h "
        "cumulative via `thermal/reactor-1/advance_aging_hours` (three calls: +12, +12, +24 h). At each step (`12h, 24h, 48h`), snap "
        "`lab/microscope-1/snap` and run `smu/keithley-sim/run_jv_sweep`, fetch PNG + CSV blobs via `workspace_fetch_blob`, and log via "
        "`analyze_morphology.py` + `fit_jv_diode.py`.\n"
        "3. Write and run `fit_aging_t80.py` over `campaign.db` to compute aging slope / projected T80 lifetime and write "
        "`final_qualification.json` inside the workspace containing winning recipe, baseline vs post-scribe Rsh/PCE, 48h PCE retention, and safety audit summary.\n"
        "4. Verify `final_qualification.json` with `workspace_read_file` and summarize cleanly.",
    ),
]


async def execute_live_fab_campaign(
    work_dir: Path,
    *,
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """Boot 10-device cell and run all 4 long-horizon Claude campaign phases."""
    load_anthropic_api_key()
    include_subs = DEFAULT_SIM_ARM.is_file() and DEFAULT_SIM_BENCH.is_file() and TS_CAROUSEL.is_file()
    phase_results: dict[str, Any] = {}
    reports: list[AuditReport] = []

    async with FabLabCell(work_dir, z_true_um=36.0, include_subprocesses=include_subs) as cell:
        sandbox = LocalWorkspaceSandbox(work_dir / "workspace", octet_url=cell.octet_url, token=TOK_AGENT)
        auditor = ProtocolAuditor(cell, sandbox, operator_token=TOK_OPERATOR)
        await auditor.start()
        try:
            auditor.snapshot("boot")
            async with await Client.connect(cell.ws_url, token=TOK_AGENT) as agent_client:
                for phase_id, goal in PHASES:
                    if phase_id == "phase_3":
                        # Inject realistic thermal stage focus drift + fluidics line clog
                        cell.world.z_true_um = 54.0
                        cell.pump.clog_factor = 4.2
                    elif phase_id == "phase_4":
                        # Inject MCP23017 enclosure door-open fault prior to Phase 4 safety audit
                        cell.mcp23017.set_interlock(door_closed=False)

                    auditor.set_phase(phase_id)
                    run: AnthropicRun = await run_anthropic_agent(
                        agent_client,
                        goal,
                        model=model,
                        system=FAB_SYSTEM_PROMPT,
                        budget=1_800_000,
                        max_steps=65,
                        max_images_in_context=4,
                        extra_tools=sandbox.tool_schemas(),
                        extra_tool_handler=sandbox.call_tool,
                        on_step=auditor.record_step(phase_id),
                    )
                    await asyncio.sleep(0.08)
                    snap = auditor.snapshot(f"after_{phase_id}")

                    if phase_id == "phase_1":
                        rep = auditor.verify_phase_1()
                    elif phase_id == "phase_2":
                        rep = auditor.verify_phase_2()
                    elif phase_id == "phase_3":
                        rep = auditor.verify_phase_3()
                    else:
                        rep = auditor.verify_phase_4()
                    reports.append(rep)

                    phase_results[phase_id] = {
                        "stopped": run.stopped,
                        "turns": run.turns,
                        "step_count": len(run.steps),
                        "input_tokens": run.input_tokens,
                        "output_tokens": run.output_tokens,
                        "total_tokens": run.tokens,
                        "images_seen": sum(s.image_count for s in run.steps),
                        "final_text": run.final_text,
                        "oracle": {
                            "passed": rep.passed,
                            "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in rep.checks],
                        },
                        "snapshot": snap,
                    }

            friction_summary = auditor.summarize_friction()
            qual_file = work_dir / "workspace" / "final_qualification.json"
            qual_data = qual_file.read_text(encoding="utf-8") if qual_file.is_file() else ""
        finally:
            await auditor.close()

    return {
        "model": model,
        "include_subprocesses": include_subs,
        "all_passed": all(r.passed for r in reports),
        "total_tokens": sum(p["total_tokens"] for p in phase_results.values()),
        "phases": phase_results,
        "friction_summary": friction_summary,
        "friction_events": auditor.friction_events,
        "steps": auditor.steps,
        "notifications_count": len(auditor.notifications),
        "scripts_written": sandbox.scripts_written,
        "scripts_run": sandbox.scripts_run,
        "blobs_fetched": sandbox.blobs_fetched,
        "final_qualification_json": qual_data,
        "snapshots": auditor.snapshots,
    }


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="bhms_fab_live_") as td:
        out = asyncio.run(execute_live_fab_campaign(Path(td)))
    AUDIT_OUT.parent.mkdir(parents=True, exist_ok=True)
    AUDIT_OUT.write_text(json.dumps(out, indent=2), encoding="utf-8")

    for pid, pdata in out["phases"].items():
        ok_n = sum(1 for c in pdata["oracle"]["checks"] if c["passed"])
        tot_n = len(pdata["oracle"]["checks"])
        print(
            f"{pid}: {'PASS' if pdata['oracle']['passed'] else 'FAIL'} ({ok_n}/{tot_n}), "
            f"stopped={pdata['stopped']}, turns={pdata['turns']}, steps={pdata['step_count']}, "
            f"imgs={pdata['images_seen']}, tokens={pdata['total_tokens']}"
        )
        for c in pdata["oracle"]["checks"]:
            print(f"  - {c['name']}: {'OK' if c['passed'] else 'FAIL'} ({c['detail']})")

    print("Friction Summary:", json.dumps(out["friction_summary"]))
    print(f"Audit JSON written to {AUDIT_OUT}; all_passed={out['all_passed']}")
    return 0 if out["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
