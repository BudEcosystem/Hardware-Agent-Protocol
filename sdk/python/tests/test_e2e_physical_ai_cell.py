"""Phase D End-to-End Physical AI Lab Cell Suite:
Coordinates C sim_arm + C sim_bench + Python lab_server + TypeScript carousel_server
simultaneously behind a real BHMS Gateway driven via MCP, OpenAI multimodal vision
loops, CLI, and TypeScript Client / BrowserClient.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from typer.testing import CliRunner

from bhms.bridges.openai_tools import run_agent
from bhms.cli.main import app as cli_app
from bhms.client.client import Client
from bhms.gateway import Gateway, load_config
from bhms.transport.http_octet import http_octet_get_blob, http_octet_put_blob

REPO = Path(__file__).resolve().parents[3]
LAB_CELL = REPO / "examples" / "bhms" / "lab_cell"
ARM_SIDECAR = REPO / "hardware" / "actuator" / "firmware" / "arm.sidecar.json"
BENCH_SIDECAR = REPO / "sdk" / "c" / "tests" / "host" / "bench.sidecar.json"
SIM_ARM = Path(os.environ.get("BHMS_SIM_ARM", "/tmp/build_arm_fw/sim_arm"))
SIM_BENCH = Path(os.environ.get("BHMS_SIM_BENCH", "/tmp/build_sdk_c/sim_bench"))
TS_DIST_INDEX = REPO / "sdk" / "typescript" / "dist" / "src" / "index.js"

TOK_AGENT = "lab-agent-token"
TOK_SAFETY = "lab-safety-token"
TOK_OBSERVER = "lab-observer-token"
TOK_OPERATOR = "lab-operator-token"


def _sha(tok: str) -> str:
    return "sha256:" + hashlib.sha256(tok.encode()).hexdigest()


def _require_prereqs() -> None:
    if not SIM_ARM.is_file():
        pytest.skip(f"sim_arm not found at {SIM_ARM}")
    if not SIM_BENCH.is_file():
        pytest.skip(f"sim_bench not found at {SIM_BENCH}")
    if not TS_DIST_INDEX.is_file():
        pytest.skip(f"TS dist not built at {TS_DIST_INDEX}")


@contextlib.asynccontextmanager
async def live_lab_cell(tmp_path: Path):
    """Boot a real Gateway from a templated gateway.toml mounting C, Python, and TS runtimes."""
    state_dir = tmp_path / "gw_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    fifo = tmp_path / "arm_ctl"
    os.mkfifo(fifo)
    ctl_fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    cfg_path = tmp_path / "gateway.toml"
    cfg_path.write_text(f"""
[gateway]
id = "e2e-lab-cell"
state_dir = "{state_dir}"
connect_wait_ms = 10000
upstream_timeout_ms = 10000
trust_same_uid = false
instructions = "Combined Physical AI Lab Cell E2E."

[topology]
exclusiveWith = {{ "arm/bhms-arm/joints" = ["lab/microscope-1/stage", "carousel/carousel-1/rotor"] }}

[[upstream]]
name = "arm"
type = "compact"
port = "spawn:{SIM_ARM} --epoch {state_dir / 'arm.epoch'} --ctl {fifo}"
sidecar = "{ARM_SIDECAR}"
reply_timeout_ms = 350
hello_timeout_ms = 1000

[[upstream]]
name = "mcu"
type = "compact"
port = "spawn:{SIM_BENCH} --epoch {state_dir / 'mcu.epoch'}"
sidecar = "{BENCH_SIDECAR}"
reply_timeout_ms = 350
hello_timeout_ms = 1000

[[upstream]]
name = "lab"
stdio = "{sys.executable} {LAB_CELL / 'lab_server.py'} --memory"

[[upstream]]
name = "carousel"
stdio = "node {LAB_CELL / 'carousel_server.mjs'} --memory"

[principals.agent]
tokens = ["{_sha(TOK_AGENT)}"]
scopes = ["read", "lease", "programs:run", "invoke:arm/*/*", "invoke:arm/bhms-arm/enable", "invoke:mcu/*/*", "invoke:lab/*/*", "invoke:carousel/*/*", "stop"]
bounds = {{ "lab/pump-1/dispense" = {{ volume_ul = {{ maximum = 250 }} }} }}
budgets = [{{ id = "reagent", action = "lab/pump-1/dispense", quantity = "/volume_ul", unit = "uL", total = 400, windowMs = 3600000 }}]

[principals.safety]
tokens = ["{_sha(TOK_SAFETY)}"]
scopes = ["read", "stop"]

[principals.observer]
tokens = ["{_sha(TOK_OBSERVER)}"]
scopes = ["read"]

[principals.operator]
tokens = ["{_sha(TOK_OPERATOR)}"]
scopes = ["admin"]
""")
    cfg = load_config(cfg_path)
    gw = Gateway(cfg)
    await gw.start()
    ws_listener = await gw.listen("ws://127.0.0.1:0")
    http_listener = await gw.listen("http://127.0.0.1:0/bhms")
    octet_listener = await gw.listen_http_octet("http://127.0.0.1:0")
    try:
        expected = {
            "arm/bhms-arm",
            "mcu/bench-rig",
            "lab/microscope-1",
            "lab/pump-1",
            "lab/safety-sensor-1",
            "carousel/carousel-1",
        }
        for _ in range(120):
            if expected.issubset(set(gw.catalog)) and all(
                up.available for up in gw.upstreams.values()
            ):
                break
            await asyncio.sleep(0.05)
        assert expected.issubset(set(gw.catalog)), f"missing devices: {expected - set(gw.catalog)}"
        assert await gw.wait_validated(timeout=15.0)
        yield {
            "gateway": gw,
            "cfg_path": cfg_path,
            "ws_url": f"ws://127.0.0.1:{ws_listener.address[1]}",
            "http_url": f"http://127.0.0.1:{http_listener.address[1]}/bhms",
            "octet_url": f"http://127.0.0.1:{octet_listener.address[1]}",
            "ctl_fd": ctl_fd,
        }
    finally:
        await gw.close()
        with contextlib.suppress(OSError):
            os.close(ctl_fd)


@pytest.mark.asyncio
async def test_e2e_multi_runtime_discovery_bounds_and_http_octet(tmp_path: Path) -> None:
    _require_prereqs()
    async with live_lab_cell(tmp_path) as cell:
        async with await Client.connect(cell["ws_url"], token=TOK_AGENT) as client:
            devices = {d.device_id: d async for d in client.iter_devices()}
            assert set(devices) == {
                "arm/bhms-arm",
                "mcu/bench-rig",
                "lab/microscope-1",
                "lab/pump-1",
                "lab/safety-sensor-1",
                "carousel/carousel-1",
            }
            assert all(d.status == "online" for d in devices.values())

            pump_desc = (await client.devices_describe("lab/pump-1")).description
            vol_prop = pump_desc.actions["dispense"].input["properties"]["volume_ul"]
            assert vol_prop["maximum"] == 250  # narrowed by gateway.toml bounds

            assert "arm/bhms-arm/joints" in (cell["gateway"].topology().wire() or {}).get("exclusiveWith", {})

        # Verify HTTP-octet bearer enforcement (unauthenticated -> 401; authenticated -> roundtrip OK)
        async with aiohttp.ClientSession() as http:
            async with http.put(f"{cell['octet_url']}/blobs", data=b"unauth") as r:
                assert r.status == 401
        blob = await http_octet_put_blob(cell["octet_url"], b"cell-payload", "application/octet-stream", token=TOK_AGENT)
        mime, data = await http_octet_get_blob(cell["octet_url"], blob["blobId"], token=TOK_AGENT)
        assert mime == "application/octet-stream"
        assert data == b"cell-payload"


@pytest.mark.asyncio
async def test_e2e_mcp_client_cross_device_physical_ai_workflow(tmp_path: Path) -> None:
    _require_prereqs()
    async with live_lab_cell(tmp_path) as cell:
        env = dict(os.environ, PYTHONPATH=str(REPO / "sdk" / "python" / "src"))
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "bhms",
                "mcp",
                cell["ws_url"],
                "--token",
                TOK_AGENT,
                "--session-lease-tool",
                "--stream-tools",
            ],
            env=env,
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as mcp:
                init = await mcp.initialize()
                assert "Operate physical devices" in (init.instructions or "")

                tools = {t.name for t in (await mcp.list_tools()).tools}
                assert {
                    "bhms_find",
                    "bhms_describe",
                    "bhms_read",
                    "bhms_invoke",
                    "bhms_operation",
                    "bhms_cancel",
                    "bhms_stop",
                    "bhms_run_program",
                    "bhms_lease",
                    "bhms_capture_frame",
                } <= tools

                found = await mcp.call_tool("bhms_find", {})
                assert not found.isError
                assert len(found.structuredContent["devices"]) == 6

                described = await mcp.call_tool("bhms_describe", {"device_id": "lab/pump-1"})
                assert not described.isError
                assert "reagent" in described.content[0].text

                # Acquire session lease covering TS carousel, C bench, C arm power & joints
                leased = await mcp.call_tool(
                    "bhms_lease",
                    {
                        "operation": "acquire",
                        "resources": [
                            "carousel/carousel-1/rotor",
                            "arm/bhms-arm/power",
                            "arm/bhms-arm/joints",
                        ],
                    },
                )
                assert not leased.isError, leased.content

                # 1) TypeScript carousel: rotate to slot 4
                rot = await mcp.call_tool(
                    "bhms_invoke",
                    {
                        "device_id": "carousel/carousel-1",
                        "action": "rotate",
                        "arguments": {"slot": 4, "duration_ms": 15},
                        "operation_key": "mcp-rot-4",
                    },
                )
                assert not rot.isError, rot.content
                assert rot.structuredContent["operation"]["result"]["slot"] == 4

                # 2) C firmware sim_arm: enable + move_joints
                en = await mcp.call_tool(
                    "bhms_invoke",
                    {
                        "device_id": "arm/bhms-arm",
                        "action": "enable",
                        "arguments": {},
                        "operation_key": "mcp-arm-enable",
                    },
                )
                assert not en.isError, en.content
                mv = await mcp.call_tool(
                    "bhms_invoke",
                    {
                        "device_id": "arm/bhms-arm",
                        "action": "move_joints",
                        "arguments": {
                            "base_yaw": 12.0,
                            "shoulder_pitch": 10.0,
                            "elbow_pitch": 15.0,
                            "wrist_pitch": 0.0,
                            "wrist_roll": 0.0,
                            "speed_pct": 80,
                        },
                        "operation_key": "mcp-arm-move",
                        "wait_ms": 8000,
                    },
                )
                assert not mv.isError, mv.content
                assert mv.structuredContent["operation"]["state"] == "completed"

                # Release arm lease (exclusiveWith microscope stage!) before focusing Python microscope
                rel = await mcp.call_tool("bhms_lease", {"operation": "release"})
                assert not rel.isError, rel.content

                # 3) C firmware sim_bench: set_level
                bench = await mcp.call_tool(
                    "bhms_invoke",
                    {
                        "device_id": "mcu/bench-rig",
                        "action": "set_level",
                        "arguments": {"value": 42.5},
                        "operation_key": "mcp-bench-lvl",
                    },
                )
                assert not bench.isError, bench.content

                # 4) Python microscope: focus -> capture PNG blob -> ImageContent
                foc = await mcp.call_tool(
                    "bhms_invoke",
                    {
                        "device_id": "lab/microscope-1",
                        "action": "focus",
                        "arguments": {"z_um": 240.0, "duration_ms": 15},
                        "operation_key": "mcp-scope-focus",
                    },
                )
                assert not foc.isError, foc.content

                cap = await mcp.call_tool(
                    "bhms_invoke",
                    {
                        "device_id": "lab/microscope-1",
                        "action": "capture",
                        "arguments": {"exposure_ms": 10},
                        "operation_key": "mcp-scope-cap",
                    },
                )
                assert not cap.isError, cap.content
                img_blocks = [c for c in cap.content if getattr(c, "type", None) == "image"]
                assert len(img_blocks) == 1
                assert img_blocks[0].mimeType == "image/png"
                assert base64.b64decode(img_blocks[0].data).startswith(b"\x89PNG\r\n\x1a\n")

                # 5) Opt-in stream capture tool bhms_capture_frame -> real ImageContent
                async def push_after_delay() -> None:
                    await asyncio.sleep(0.15)
                    await mcp.call_tool(
                        "bhms_invoke",
                        {
                            "device_id": "lab/microscope-1",
                            "action": "emit_frames",
                            "arguments": {"count": 1},
                            "operation_key": "mcp-emit-1",
                        },
                    )

                emitter = asyncio.create_task(push_after_delay())
                streamed = await mcp.call_tool(
                    "bhms_capture_frame",
                    {"device_id": "lab/microscope-1", "stream": "camera_live", "timeout_ms": 3000},
                )
                await emitter
                assert not streamed.isError, streamed.content
                s_imgs = [c for c in streamed.content if getattr(c, "type", None) == "image"]
                assert len(s_imgs) == 1
                assert base64.b64decode(s_imgs[0].data).startswith(b"\x89PNG\r\n\x1a\n")


class _ScriptedCellVisionLLM:
    """Multi-turn LLM script driving Responses or Chat APIs against the live combined Lab Cell."""

    def __init__(self, api: str) -> None:
        self.api = api
        self.turn = 0
        self.seen_images: list[str] = []
        self.responses = self
        self.chat = self
        self.completions = self

    async def create(self, **kwargs: Any) -> dict[str, Any]:
        self.turn += 1
        if self.api == "responses":
            for item in kwargs.get("input", []):
                if item.get("role") == "user" and isinstance(item.get("content"), list):
                    for part in item["content"]:
                        if part.get("type") == "input_image":
                            self.seen_images.append(part["image_url"])
        else:
            for msg in kwargs.get("messages", []):
                if msg.get("role") == "user" and isinstance(msg.get("content"), list):
                    for part in msg["content"]:
                        if part.get("type") == "image_url":
                            self.seen_images.append(part["image_url"]["url"])

        script = [
            ("bhms_find", {}),
            ("bhms_invoke", {"device_id": "lab/microscope-1", "action": "capture", "arguments": {"exposure_ms": 10}, "operation_key": f"{self.api}-cap"}),
            (
                "bhms_run_program",
                {
                    "operation_key": f"{self.api}-prog",
                    "program": {
                        "bhmsProgram": "2026-12-15",
                        "name": "e2e_scan",
                        "description": "Coordinate TS carousel, Python microscope, and C bench MCU",
                        "input": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["slot"],
                            "properties": {"slot": {"type": "integer", "x-bhms-unit": "1", "minimum": 1, "maximum": 6}},
                        },
                        "maxDurationMs": 60000,
                        "cleanupDurationMs": 2000,
                        "steps": [
                            {"kind": "let", "expr": "${slot} + 1", "saveAs": "target_slot"},
                            {
                                "kind": "if",
                                "predicate": {"op": "le", "left": "${target_slot}", "right": 6},
                                "then": [
                                    {"kind": "invoke", "deviceId": "carousel/carousel-1", "action": "rotate",
                                     "arguments": {"slot": "${target_slot}", "duration_ms": 10}, "saveAs": "rot"}
                                ],
                                "else": [
                                    {"kind": "invoke", "deviceId": "carousel/carousel-1", "action": "rotate",
                                     "arguments": {"slot": 1, "duration_ms": 10}, "saveAs": "rot_fallback"}
                                ],
                            },
                            {"kind": "invoke", "deviceId": "lab/microscope-1", "action": "focus",
                             "arguments": {"z_um": 310.0, "duration_ms": 10}, "saveAs": "focused"},
                            {
                                "kind": "repeat",
                                "times": 3,
                                "as": "idx",
                                "steps": [
                                    {"kind": "invoke", "deviceId": "mcu/bench-rig", "action": "set_level",
                                     "arguments": {"value": 10.0}, "saveAs": "lvl", "appendTo": "writes"},
                                    {"kind": "breakIf", "predicate": {"op": "ge", "left": "${idx}", "right": 1}},
                                ],
                            },
                        ],
                        "finally": [
                            {"kind": "read", "deviceId": "lab/safety-sensor-1", "property": "interlock_ok", "saveAs": "interlock"},
                        ],
                        "output": {"target_slot": "${target_slot}", "writes": "${writes}", "interlock": "${interlock}"},
                    },
                    "arguments": {"slot": 2},
                },
            ),
            ("bhms_invoke", {"device_id": "lab/pump-1", "action": "dispense", "arguments": {"volume_ul": 50.0}, "operation_key": f"{self.api}-disp"}),
        ]

        if self.turn <= len(script):
            name, args = script[self.turn - 1]
            if self.api == "responses":
                return {
                    "id": f"r-{self.turn}",
                    "usage": {"input_tokens": 120, "output_tokens": 30},
                    "output": [{
                        "type": "function_call",
                        "call_id": f"call-{self.turn}",
                        "name": name,
                        "arguments": json.dumps(args),
                    }],
                }
            return {
                "usage": {"prompt_tokens": 120, "completion_tokens": 30},
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "tool_calls": [{
                            "id": f"tc-{self.turn}",
                            "function": {"name": name, "arguments": json.dumps(args)},
                        }],
                    }
                }],
            }

        final_msg = f"Completed {self.api} run with {len(self.seen_images)} visual frame(s)."
        if self.api == "responses":
            return {"id": "r-final", "usage": {"input_tokens": 140, "output_tokens": 20}, "output_text": final_msg, "output": []}
        return {"usage": {"prompt_tokens": 140, "completion_tokens": 20}, "choices": [{"message": {"role": "assistant", "content": final_msg}}]}


@pytest.mark.asyncio
async def test_e2e_openai_multimodal_agent_loops(tmp_path: Path) -> None:
    _require_prereqs()
    async with live_lab_cell(tmp_path) as cell:
        async with await Client.connect(cell["ws_url"], token=TOK_AGENT) as client:
            for api in ("responses", "chat"):
                llm = _ScriptedCellVisionLLM(api)
                run = await run_agent(client, "gpt-cell-test", "Acquire image, scan, dispense.", budget=50_000, api=api, llm=llm)
                assert run.stopped == "final", f"{api} stopped={run.stopped}, steps={run.steps}"
                assert len(run.steps) == 4
                assert all(not s.is_error for s in run.steps), run.steps
                assert len(set(llm.seen_images)) == 1
                assert llm.seen_images[0].startswith("data:image/png;base64,")


@pytest.mark.asyncio
async def test_e2e_cli_and_typescript_sdk_interop(tmp_path: Path) -> None:
    _require_prereqs()
    async with live_lab_cell(tmp_path) as cell:
        runner = CliRunner()
        base_env = {"BHMS_URL": cell["ws_url"], "BHMS_TOKEN": TOK_AGENT, "COLUMNS": "200"}

        # Run CLI operations in worker thread (typer commands call asyncio.run)
        def run_cli(*args: str):
            return runner.invoke(cli_app, list(args), env=base_env, catch_exceptions=False)

        ls_res = await asyncio.to_thread(run_cli, "ls", "--json")
        assert ls_res.exit_code == 0, ls_res.output
        assert len(json.loads(ls_res.output)) == 6

        read_res = await asyncio.to_thread(run_cli, "read", "lab/safety-sensor-1", "enclosure_closed",
                                           "--challenge", "cli-nonce-99", "--json")
        assert read_res.exit_code == 0, read_res.output
        assert json.loads(read_res.output)["data"]["observation"]["challenge"] == "cli-nonce-99"

        blob_file = tmp_path / "cli_sample.bin"
        blob_file.write_bytes(b"hello-cli-blobs")
        put_res = await asyncio.to_thread(run_cli, "blobs", "put", str(blob_file), "--mime", "application/octet-stream", "--json")
        assert put_res.exit_code == 0, put_res.output
        bid = json.loads(put_res.output)["data"]["blob"]["blobId"]

        out_file = tmp_path / "cli_out.bin"
        get_res = await asyncio.to_thread(run_cli, "blobs", "get", bid, "--out", str(out_file), "--json")
        assert get_res.exit_code == 0, get_res.output
        assert out_file.read_bytes() == b"hello-cli-blobs"

        rm_res = await asyncio.to_thread(run_cli, "blobs", "rm", bid, "--json")
        assert rm_res.exit_code == 0 and json.loads(rm_res.output)["data"]["deleted"] is True

        open_res = await asyncio.to_thread(run_cli, "streams", "open", "carousel/carousel-1", "tray_events", "--json")
        assert open_res.exit_code == 0, open_res.output
        sid = json.loads(open_res.output)["data"]["stream"]["streamId"]
        stats_res = await asyncio.to_thread(run_cli, "streams", "stats", sid, "--json")
        assert stats_res.exit_code == 0, stats_res.output
        close_res = await asyncio.to_thread(run_cli, "streams", "close", sid, "--json")
        assert close_res.exit_code == 0 and json.loads(close_res.output)["data"]["closed"] is True

        # Cross-SDK TypeScript Client (WS) + BrowserClient (HTTP) interop against live Python Gateway
        ts_script = f"""
import {{ Client, BrowserClient, BrowserHttpTransport }} from {json.dumps(str(TS_DIST_INDEX))};

const client = await Client.connect({json.dumps(cell['ws_url'])}, {{ token: {json.dumps(TOK_AGENT)} }});
try {{
  const listed = await client.devicesList({{}});
  if (listed.devices.length !== 6) throw new Error("expected 6 devices over TS WS, got " + listed.devices.length);
  const obs = await client.propertiesRead("lab/safety-sensor-1", "interlock_ok", {{ challenge: "ts-ws-nonce" }});
  if (obs.observation.challenge !== "ts-ws-nonce") throw new Error("challenge mismatch over TS WS");
  const bw = await client.blobsWrite(Buffer.from("ts-interop-blob", "utf8").toString("base64"), "text/plain");
  const br = await client.blobsRead(bw.blob.blobId);
  if (Buffer.from(br.dataBase64, "base64").toString("utf8") !== "ts-interop-blob") throw new Error("blob mismatch over TS WS");
  await client.blobsDelete(bw.blob.blobId);
  const lease = (await client.leasesAcquire(["carousel/carousel-1/rotor"], 5000)).lease;
  try {{
    const rot = await client.actionsInvoke(
      "carousel/carousel-1",
      "rotate",
      {{ slot: 3, duration_ms: 10 }},
      {{ operationKey: "ts-rot-3", leaseId: lease.leaseId, waitMs: 5000 }}
    );
    if (rot.operation.state !== "completed" || rot.operation.result.slot !== 3) throw new Error("carousel rotate failed");
  }} finally {{
    await client.leasesRelease(lease.leaseId);
  }}
}} finally {{
  await client.close();
}}

const browser = new BrowserClient(new BrowserHttpTransport({json.dumps(cell['http_url'])}, {json.dumps(TOK_AGENT)}));
try {{
  const disc = await browser.discover();
  if (!disc.capabilities?.gateway) throw new Error("BrowserClient did not see gateway capability");
  const listed = await browser.devicesList({{}});
  if (listed.devices.length !== 6) throw new Error("BrowserClient saw wrong device count");
  const obs = await browser.propertiesRead("lab/microscope-1", "z_um", {{ challenge: "browser-nonce" }});
  if (obs.observation.challenge !== "browser-nonce") throw new Error("BrowserClient challenge mismatch");
}} finally {{
  await browser.close();
}}
console.log("TS_INTEROP_OK");
"""
        node_proc = await asyncio.create_subprocess_exec(
            "node", "--input-type=module", "-e", ts_script,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(node_proc.communicate(), timeout=20.0)
        assert node_proc.returncode == 0, f"TS interop failed:\nSTDOUT: {out.decode()}\nSTDERR: {err.decode()}"
        assert "TS_INTEROP_OK" in out.decode()
