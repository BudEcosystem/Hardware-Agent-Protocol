"""Sandboxed local workspace tools for Claude to write, run, and verify Python analysis code & blobs."""

from __future__ import annotations

import asyncio
import hashlib
import subprocess
import sys
from pathlib import Path
from typing import Any

from bhms.bridges.core import ToolResult
from bhms.transport.http_octet import http_octet_get_blob


class LocalWorkspaceSandbox:
    """Provides Claude with local script authoring, Python execution, and HTTP-octet blob download tools."""

    def __init__(self, workspace_dir: Path, *, octet_url: str, token: str | None = None) -> None:
        self.workspace_dir = Path(workspace_dir).resolve()
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.octet_url = octet_url
        self.token = token
        self.scripts_written: list[str] = []
        self.scripts_run: list[dict[str, Any]] = []
        self.blobs_fetched: list[dict[str, Any]] = []

    def _safe_path(self, rel: str) -> Path:
        candidate = (self.workspace_dir / rel).resolve()
        if candidate != self.workspace_dir and self.workspace_dir not in candidate.parents:
            raise ValueError(f"Path escapes sandbox workspace: {rel!r}")
        return candidate

    def tool_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "workspace_write_script",
                "description": (
                    "Create or overwrite a Python script or data file inside the local analysis workspace "
                    "(for OpenCV image morphology, SciPy J-V fitting, dial angle OCR, or Bayesian optimization)."
                ),
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["filename", "content"],
                    "properties": {
                        "filename": {"type": "string", "description": "Relative path inside workspace, e.g. 'read_dials.py'"},
                        "content": {"type": "string", "description": "UTF-8 file contents"},
                    },
                },
            },
            {
                "name": "workspace_run_python",
                "description": "Execute a Python script inside the local analysis workspace and return stdout/stderr/exit_code.",
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["filename"],
                    "properties": {
                        "filename": {"type": "string", "description": "Script path relative to workspace"},
                        "args": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional CLI arguments passed to the script",
                        },
                    },
                },
            },
            {
                "name": "workspace_fetch_blob",
                "description": (
                    "Download a raw BHMS blob (PNG camera/microscope frame or CSV J-V sweep) from the Gateway HTTP-octet "
                    "store into a file inside the local workspace so Python scripts can process it."
                ),
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["blob_id", "save_as"],
                    "properties": {
                        "blob_id": {"type": "string"},
                        "save_as": {"type": "string", "description": "Relative output filename, e.g. 'wafer1_z36.png'"},
                    },
                },
            },
            {
                "name": "workspace_list_files",
                "description": "List all files and byte sizes inside the local analysis workspace.",
                "input_schema": {"type": "object", "additionalProperties": False, "properties": {}},
            },
            {
                "name": "workspace_read_file",
                "description": "Read a text/JSON/CSV file from the local analysis workspace.",
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["filename"],
                    "properties": {"filename": {"type": "string"}},
                },
            },
        ]

    async def call_tool(self, name: str, args: dict[str, Any]) -> ToolResult:
        if name == "workspace_write_script":
            rel = str(args["filename"])
            target = self._safe_path(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            text = str(args["content"])
            target.write_text(text, encoding="utf-8")
            self.scripts_written.append(rel)
            return ToolResult(
                summary=f"Wrote {len(text)} chars to workspace/{rel}",
                data={"filename": rel, "bytes": len(text.encode("utf-8"))},
            )

        if name == "workspace_run_python":
            rel = str(args["filename"])
            target = self._safe_path(rel)
            if not target.is_file():
                return ToolResult(
                    summary=f"Script not found: {rel}",
                    error={"bhmsCode": "INVALID_ARGUMENT", "message": f"missing script {rel}"},
                    failed=True,
                )
            cli_args = [str(a) for a in (args.get("args") or [])]

            def _exec() -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(target), *cli_args],
                    cwd=str(self.workspace_dir),
                    capture_output=True,
                    text=True,
                    timeout=30,
                )

            proc = await asyncio.to_thread(_exec)
            rec = {
                "filename": rel,
                "args": cli_args,
                "returncode": proc.returncode,
                "stdout": proc.stdout[-4000:],
                "stderr": proc.stderr[-2000:],
            }
            self.scripts_run.append(rec)
            return ToolResult(
                summary=f"python {rel} exited rc={proc.returncode}",
                data=rec,
                error=(
                    {"bhmsCode": "INTERNAL", "message": f"script exited {proc.returncode}: {proc.stderr[-400:]}"}
                    if proc.returncode != 0
                    else None
                ),
                failed=proc.returncode != 0,
            )

        if name == "workspace_fetch_blob":
            blob_id = str(args["blob_id"])
            rel = str(args["save_as"])
            target = self._safe_path(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            media_type, raw = await http_octet_get_blob(self.octet_url, blob_id, token=self.token)
            target.write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()[:16]
            rec = {"blob_id": blob_id, "save_as": rel, "media_type": media_type, "bytes": len(raw), "sha256_prefix": digest}
            self.blobs_fetched.append(rec)
            return ToolResult(summary=f"Fetched {blob_id} ({media_type}, {len(raw)} B) -> {rel}", data=rec)

        if name == "workspace_list_files":
            entries = [
                {"path": str(p.relative_to(self.workspace_dir)), "bytes": p.stat().st_size}
                for p in sorted(self.workspace_dir.rglob("*"))
                if p.is_file()
            ]
            return ToolResult(summary=f"{len(entries)} files in workspace", data={"files": entries})

        if name == "workspace_read_file":
            rel = str(args["filename"])
            target = self._safe_path(rel)
            if not target.is_file():
                return ToolResult(
                    summary=f"File not found: {rel}",
                    error={"bhmsCode": "INVALID_ARGUMENT", "message": f"missing file {rel}"},
                    failed=True,
                )
            content = target.read_text(encoding="utf-8", errors="replace")[:12000]
            return ToolResult(summary=f"Read {len(content)} chars from {rel}", data={"filename": rel, "content": content})

        return ToolResult(
            summary=f"Unknown workspace tool {name}",
            error={"bhmsCode": "UNSUPPORTED", "message": f"unknown tool {name}"},
            failed=True,
        )
