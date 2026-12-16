"""Agent Harness Configuration Generators for Claude Code, Codex CLI, OpenCode, and Pi.

Produces ready-to-drop MCP server configuration snippets (JSON / TOML) and skill installation
hints so any coding/autonomous agent harness can consume BHMS servers and ``devices/*/SKILL.md``
immediately without bespoke glue code.
"""

from __future__ import annotations

import json
import sys
from typing import Any

SUPPORTED_HARNESSES = ("claude-code", "codex", "opencode", "pi", "mcp-json")


def build_mcp_command(
    target: str,
    *,
    python_bin: str | None = None,
    manual_tool: bool = True,
    skill_tool: bool = True,
    auto_lease_tool: bool = True,
    stream_tools: bool = False,
    resolve_tool: bool = False,
) -> tuple[str, list[str]]:
    cmd = python_bin or sys.executable
    args = ["-m", "bhms", "mcp", target]
    if manual_tool:
        args.append("--manual-tool")
    if skill_tool:
        args.append("--skill-tool")
    if auto_lease_tool:
        args.append("--auto-lease-tool")
    if stream_tools:
        args.append("--stream-tools")
    if resolve_tool:
        args.append("--resolve-tool")
    return cmd, args


def generate_harness_config(
    harness: str,
    target: str,
    *,
    server_name: str = "bhms",
    state_dir: str | None = None,
    token_env: str = "BHMS_TOKEN",
    skills_dir: str | None = None,
    manual_tool: bool = True,
    skill_tool: bool = True,
    auto_lease_tool: bool = True,
    stream_tools: bool = False,
    resolve_tool: bool = False,
) -> str:
    """Render configuration text for ``claude-code``, ``codex``, ``opencode``, ``pi``, or generic ``mcp-json``."""
    h = harness.lower().strip()
    if h not in SUPPORTED_HARNESSES:
        raise ValueError(f"unsupported harness {harness!r}; choose from {', '.join(SUPPORTED_HARNESSES)}")
    cmd, args = build_mcp_command(
        target,
        manual_tool=manual_tool,
        skill_tool=skill_tool,
        auto_lease_tool=auto_lease_tool,
        stream_tools=stream_tools,
        resolve_tool=resolve_tool,
    )
    env: dict[str, str] = {}
    if state_dir:
        env["BHMS_STATE_DIR"] = state_dir
    if target.startswith(("ws://", "wss://", "http://", "https://", "tcp://", "tcps://")):
        env["BHMS_TOKEN"] = f"${{{token_env}}}"

    if h in ("claude-code", "mcp-json"):
        doc: dict[str, Any] = {
            "mcpServers": {
                server_name: {
                    "type": "stdio",
                    "command": cmd,
                    "args": args,
                    **({"env": env} if env else {}),
                }
            }
        }
        return json.dumps(doc, indent=2) + "\n"

    if h == "codex":
        lines = [
            f"[mcp_servers.{server_name}]",
            f"command = {json.dumps(cmd)}",
            f"args = {json.dumps(args)}",
        ]
        if env:
            lines.append(f"[mcp_servers.{server_name}.env]")
            for k, v in env.items():
                lines.append(f"{k} = {json.dumps(v)}")
        if skills_dir:
            lines.append(f"# Copy or symlink {skills_dir}/*/SKILL.md into ~/.codex/skills/")
        return "\n".join(lines) + "\n"

    if h == "opencode":
        doc = {
            "mcp": {
                server_name: {
                    "type": "local",
                    "command": [cmd, *args],
                    "enabled": True,
                    **({"environment": env} if env else {}),
                }
            }
        }
        return json.dumps(doc, indent=2) + "\n"

    # Pi coding agent (extension / MCP bridge + skills path)
    doc = {
        "bhms": {
            "transport": "mcp-stdio",
            "command": cmd,
            "args": args,
            **({"env": env} if env else {}),
            "skillsDir": skills_dir or "./devices",
            "recommendedSettings": {"parallelToolCalls": False},
        }
    }
    return json.dumps(doc, indent=2) + "\n"


__all__ = ["SUPPORTED_HARNESSES", "build_mcp_command", "generate_harness_config"]
