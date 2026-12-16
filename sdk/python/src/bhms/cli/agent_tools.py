"""CLI commands for Agent Manuals (``bhms manual``), Device Skills (``bhms skill``), and Harness Configs (``bhms agent-config``)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from bhms.bridges.harness_configs import SUPPORTED_HARNESSES, generate_harness_config
from bhms.bridges.skills import export_device_skills, validate_device_skill_md
from bhms.cli.targets import CliError, open_client, run
from bhms.protocol.types import to_wire
from bhms.runtime.manuals import render_device_md, validate_device_md


def register(app: typer.Typer) -> None:
    manual_app = typer.Typer(help="Create and validate standardized BHMS device.md Agent Manuals.")
    skill_app = typer.Typer(help="Export and validate agent-ready BHMS device SKILL.md skills.")

    @manual_app.command("init")
    def manual_init(
        target: Annotated[str, typer.Argument(help="Gateway/server URL, server .py, or gateway .toml.")],
        device_id: Annotated[str, typer.Option("--device", "-d", help="Device ID to scaffold a device.md manual for.")],
        out: Annotated[Path | None, typer.Option("--out", "-o", help="Output path (default stdout).")] = None,
        token: Annotated[str | None, typer.Option("--token", envvar="BHMS_TOKEN")] = None,
    ) -> None:
        """Generate a starter device.md/1.0 Agent Manual from a live device's description."""
        async def go() -> str:
            async with open_client(target, token=token) as client:
                desc = to_wire((await client.devices_describe(device_id)).description)
                return render_device_md(desc)

        text = run(go())
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            print(f"wrote {out}")
        else:
            print(text, end="")

    @manual_app.command("validate")
    def manual_validate(path: Annotated[Path, typer.Argument(help="Path to a device.md manual file.")]) -> None:
        """Validate a device.md/1.0 manual file against structural requirements."""
        if not path.is_file():
            raise CliError(f"file not found: {path}", "", code=2)
        issues = validate_device_md(path.read_text(encoding="utf-8"))
        if issues:
            for iss in issues:
                print(f"ERROR: {iss}")
            raise typer.Exit(1)
        print(f"OK: {path} is a valid device.md/1.0 manual")

    @skill_app.command("export")
    def skill_export(
        target: Annotated[str, typer.Argument(help="Gateway/server URL, server .py, or gateway .toml.")],
        out_dir: Annotated[Path, typer.Option("--out", "-o", help="Directory where <device-id>/SKILL.md files are written.")] = Path("devices"),
        token: Annotated[str | None, typer.Option("--token", envvar="BHMS_TOKEN")] = None,
    ) -> None:
        """Export device.md and SKILL.md files for every visible device on target."""
        async def go() -> list[Path]:
            async with open_client(target, token=token) as client:
                return await export_device_skills(client, out_dir)

        written = run(go())
        print(f"exported {len(written)} device skill(s) into {out_dir}")

    @skill_app.command("validate")
    def skill_validate(path: Annotated[Path, typer.Argument(help="Path to a SKILL.md file.")]) -> None:
        """Validate a BHMS device SKILL.md file."""
        if not path.is_file():
            raise CliError(f"file not found: {path}", "", code=2)
        issues = validate_device_skill_md(path.read_text(encoding="utf-8"))
        if issues:
            for iss in issues:
                print(f"ERROR: {iss}")
            raise typer.Exit(1)
        print(f"OK: {path} is a valid BHMS device SKILL.md")

    @app.command("agent-config")
    def agent_config(
        harness: Annotated[str, typer.Argument(help=f"Target harness: {', '.join(SUPPORTED_HARNESSES)}.")],
        target: Annotated[str, typer.Argument(help="BHMS target URL, gateway .toml, or server .py.")],
        name: Annotated[str, typer.Option("--name", help="MCP server name in config.")] = "bhms",
        state_dir: Annotated[str | None, typer.Option("--state-dir", help="Explicit BHMS_STATE_DIR env var.")] = None,
        skills_dir: Annotated[str | None, typer.Option("--skills-dir", help="Path to devices/ skills directory.")] = None,
        stream_tools: Annotated[bool, typer.Option("--stream-tools")] = False,
    ) -> None:
        """Generate ready-to-use MCP & skills config for Claude Code, Codex, OpenCode, or Pi."""
        try:
            text = generate_harness_config(
                harness, target, server_name=name, state_dir=state_dir,
                skills_dir=skills_dir, stream_tools=stream_tools,
            )
        except ValueError as exc:
            raise CliError(str(exc), f"choose from: {', '.join(SUPPORTED_HARNESSES)}", code=2) from None
        print(text, end="")

    @app.command("hil")
    def hil_commission(
        target: Annotated[str, typer.Argument(help="BHMS target URL, gateway .toml, or server .py.")],
        device_id: Annotated[str | None, typer.Option("--device", "-d", help="Specific device ID to qualify.")] = None,
        physical: Annotated[bool, typer.Option("--physical", help="Mark target as real physical hardware (BHMS-CNF-005).")] = False,
        stream_soak_s: Annotated[float, typer.Option("--stream-soak", help="PQ stream soak duration in seconds.")] = 5.0,
        stop_trials: Annotated[int, typer.Option("--stop-trials", help="Number of software stop latency trials.")] = 3,
        out_json: Annotated[Path | None, typer.Option("--json-out", help="Write JSON HIL commissioning report to path.")] = None,
        out_md: Annotated[Path | None, typer.Option("--md-out", help="Write Markdown Commissioning Certificate to path.")] = None,
        token: Annotated[str | None, typer.Option("--token", envvar="BHMS_TOKEN")] = None,
    ) -> None:
        """Run IQ/OQ/PQ Hardware-in-the-Loop commissioning checks against a BHMS server or gateway."""
        import json as _json
        from bhms.conformance.hil import HilOptions, render_hil_markdown, run_hil_commissioning

        async def go() -> dict[str, object]:
            async with open_client(target, token=token) as client:
                return await run_hil_commissioning(
                    HilOptions(
                        target=target,
                        token=token,
                        device_id=device_id,
                        physical=physical,
                        stream_soak_s=stream_soak_s,
                        stop_trials=stop_trials,
                    ),
                    client=client,
                )

        report = run(go())
        if out_json is not None:
            out_json.parent.mkdir(parents=True, exist_ok=True)
            out_json.write_text(_json.dumps(report, indent=2) + "\n", encoding="utf-8")
        if out_md is not None:
            out_md.parent.mkdir(parents=True, exist_ok=True)
            out_md.write_text(render_hil_markdown(report), encoding="utf-8")
        print(_json.dumps(report, indent=2))
        if report.get("overall") != "passed":
            raise typer.Exit(1)

    @app.command("rt-bench")
    def rt_bench(
        rate_hz: Annotated[float, typer.Option("--rate-hz", help="Target loop frequency in Hz.")] = 500.0,
        ticks: Annotated[int, typer.Option("--ticks", help="Number of periodic ticks to measure.")] = 250,
    ) -> None:
        """Measure host OS real-time readiness, clock uncertainty (adjtimex), and loop jitter."""
        import json as _json
        from bhms.runtime.clock import measure_loop_jitter, rt_runtime_profile

        out = {
            "profile": rt_runtime_profile(),
            "pythonLoopJitter": measure_loop_jitter(rate_hz=rate_hz, ticks=ticks),
        }
        print(_json.dumps(out, indent=2))

    app.add_typer(manual_app, name="manual")
    app.add_typer(skill_app, name="skill")
