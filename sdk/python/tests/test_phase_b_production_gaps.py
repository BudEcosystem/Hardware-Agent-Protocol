from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from bhms.bridges.core import AgentBridge, tool_definitions
from bhms.bridges.openai_tools import run_agent
from bhms.cli.main import app as cli_app
from bhms.client.client import Client
from bhms.conformance.compact_fixture import SIDECAR as BENCH_SIDECAR
from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig, load_config
from bhms.runtime.authority import Policy
from bhms.server.decorators import Schema
from bhms.server.server import DeviceServer
from bhms.transport.http_octet import http_octet_get_blob, http_octet_put_blob
from bhms.testing.memory import connect_in_process

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)

_IMAGE_OUT = Schema({
    "type": "object",
    "additionalProperties": False,
    "required": ["blobId", "mediaType", "byteLength"],
    "properties": {
        "blobId": {"type": "string"},
        "mediaType": {"type": "string"},
        "byteLength": {"type": "integer", "x-bhms-unit": "By"},
    },
})

_OK_OUT = Schema({
    "type": "object",
    "additionalProperties": False,
    "required": ["sent"],
    "properties": {"sent": {"type": "boolean"}},
})


def _sha_token(raw: str) -> str:
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def _gw_upstream_policy() -> Policy:
    return Policy({"gateway": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}})


def _make_cam_server(*, for_gateway: bool = False) -> DeviceServer:
    kw: dict[str, Any] = {"policy": _gw_upstream_policy()} if for_gateway else {}
    srv = DeviceServer("cam-srv", store=None, **kw)
    cam = srv.device("cam-1", name="Camera", capabilities=["io.bhms.camera.v1"], resources=["cam-1/sensor"])
    gain_val = 1.0

    @cam.property(unit="1", evidence="measured")
    async def gain(challenge: str | None = None) -> float:
        return gain_val

    @cam.action(effect="none", idempotency="idempotent", max_duration_ms=2000, output=_IMAGE_OUT)
    async def snap(ctx) -> dict[str, Any]:
        blob = srv.blobs.write(PNG_1X1, "image/png")
        return {"blobId": blob["blobId"], "mediaType": "image/png", "byteLength": len(PNG_1X1)}

    @cam.action(effect="none", idempotency="idempotent", max_duration_ms=2000, output=_OK_OUT)
    async def emit_frame(ctx) -> dict[str, Any]:
        await srv.streams.push("cam-1", "live", PNG_1X1, media_type="image/png")
        return {"sent": True}

    return srv


@pytest.mark.asyncio
async def test_gateway_topology_blob_routing_and_http_octet(tmp_path: Path) -> None:
    srv_a = _make_cam_server(for_gateway=True)
    srv_b = DeviceServer("arm-srv", store=None, policy=_gw_upstream_policy())
    arm = srv_b.device("arm-1", name="Arm", capabilities=["io.bhms.actuator.v1"], resources=["arm-1/workspace"])

    @arm.action(effect="none", idempotency="idempotent", max_duration_ms=1000, output=_OK_OUT)
    async def ping(ctx) -> dict[str, Any]:
        return {"sent": True}

    await srv_a.start()
    await srv_b.start()
    tok_agent = "agent-secret-token"
    cfg_text = f"""
[gateway]
id = "phaseb-gw"
state_dir = "{tmp_path / 'gw_state'}"
http_octet = "http://127.0.0.1:0"
max_blob_bytes = 65536
max_concurrent_streams = 8

[topology]
exclusiveWith = {{ "arm/arm-1/workspace" = ["cam/cam-1/sensor"] }}

[principals.agent]
tokens = ["{_sha_token(tok_agent)}"]
scopes = ["read", "lease", "invoke:cam/*/*", "invoke:arm/*/*", "stop"]
"""
    cfg_path = tmp_path / "gw.toml"
    cfg_path.write_text(cfg_text)
    base_cfg = load_config(cfg_path)
    cfg = GatewayConfig(
        **{k: getattr(base_cfg, k) for k in GatewayConfig.__dataclass_fields__ if k != "upstreams"},
        upstreams=(
            UpstreamConfig(name="cam", connector=lambda: connect_in_process(srv_a.rpc)),  # type: ignore[arg-type]
            UpstreamConfig(name="arm", connector=lambda: connect_in_process(srv_b.rpc)),  # type: ignore[arg-type]
        ),
    )

    gw = Gateway(cfg, memory=True)
    await gw.start()
    octet_listener = await gw.listen_http_octet(cfg.http_octet or "http://127.0.0.1:0")
    ws_listener = await gw.listen("ws://127.0.0.1:0")
    try:
        ws_url = f"ws://127.0.0.1:{ws_listener.address[1]}"
        async with await Client.connect(ws_url, token=tok_agent) as client:
            assert client.server is not None
            assert client.server.capabilities.blobs.max_bytes == 65536  # type: ignore[union-attr]
            assert client.server.capabilities.streams.max_concurrent == 8  # type: ignore[union-attr]

            lease_arm = (await client.leases_acquire(["arm/arm-1/workspace"], 5000)).lease
            with pytest.raises(Exception) as exc_info:
                await client.leases_acquire(["cam/cam-1/sensor"], 5000, wait_ms=0)
            assert exc_info.value.bhms_code == "LEASE_CONFLICT"  # type: ignore[attr-defined]
            await client.leases_release(lease_arm.lease_id)

            bridge = AgentBridge(client, session_lease_tool=True, stream_tools=True)
            names = [t.name for t in bridge.tool_definitions()]
            assert "bhms_lease" in names
            assert "bhms_capture_frame" in names
            assert len(tool_definitions()) == 8

            snap_res = await bridge.call("bhms_invoke", {"device_id": "cam/cam-1", "action": "snap", "arguments": {}})
            assert not snap_res.is_error, snap_res.error
            assert len(snap_res.images) == 1
            assert base64.b64decode(snap_res.images[0][0]) == PNG_1X1

            async def push_soon() -> None:
                await asyncio.sleep(0.05)
                await client.actions_invoke("cam/cam-1", "emit_frame", {}, wait_ms=2000)

            pusher = asyncio.create_task(push_soon())
            cap_res = await bridge.call("bhms_capture_frame", {"device_id": "cam/cam-1", "stream": "live", "timeout_ms": 2000})
            await pusher
            assert not cap_res.is_error, cap_res.error
            assert len(cap_res.images) == 1
            assert base64.b64decode(cap_res.images[0][0]) == PNG_1X1
            await bridge.aclose()

        octet_base = f"http://127.0.0.1:{octet_listener.address[1]}"
        desc = await http_octet_put_blob(octet_base, PNG_1X1, "image/png", token=tok_agent)
        mime, raw = await http_octet_get_blob(octet_base, desc["blobId"], token=tok_agent)
        assert mime == "image/png"
        assert raw == PNG_1X1
    finally:
        await gw.close()
        await srv_a.close()
        await srv_b.close()


class _FakeVisionResponsesLLM:
    def __init__(self) -> None:
        self.turn = 0
        self.seen_images: list[str] = []
        self.responses = self

    async def create(self, **kwargs: Any) -> dict[str, Any]:
        self.turn += 1
        for item in kwargs.get("input", []):
            if item.get("role") == "user" and isinstance(item.get("content"), list):
                for part in item["content"]:
                    if part.get("type") == "input_image":
                        self.seen_images.append(part["image_url"])
        if self.turn == 1:
            return {
                "id": "resp-1",
                "usage": {"input_tokens": 50, "output_tokens": 20},
                "output": [{
                    "type": "function_call",
                    "call_id": "c1",
                    "name": "bhms_invoke",
                    "arguments": json.dumps({"device_id": "cam-1", "action": "snap", "arguments": {}, "operation_key": "k-1"}),
                }],
            }
        return {
            "id": "resp-2",
            "usage": {"input_tokens": 60, "output_tokens": 15},
            "output_text": "Observed 1x1 PNG frame cleanly.",
            "output": [],
        }


class _FakeVisionChatLLM:
    def __init__(self) -> None:
        self.turn = 0
        self.seen_images: list[str] = []
        self.chat = self
        self.completions = self

    async def create(self, **kwargs: Any) -> dict[str, Any]:
        self.turn += 1
        for msg in kwargs.get("messages", []):
            if msg.get("role") == "user" and isinstance(msg.get("content"), list):
                for part in msg["content"]:
                    if part.get("type") == "image_url":
                        self.seen_images.append(part["image_url"]["url"])
        if self.turn == 1:
            return {
                "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "tool_calls": [{
                            "id": "tc-1",
                            "function": {
                                "name": "bhms_invoke",
                                "arguments": json.dumps({"device_id": "cam-1", "action": "snap", "arguments": {}, "operation_key": "k-2"}),
                            },
                        }],
                    }
                }],
            }
        return {
            "usage": {"prompt_tokens": 60, "completion_tokens": 15},
            "choices": [{"message": {"role": "assistant", "content": "Chat saw the PNG image."}}],
        }


@pytest.mark.asyncio
async def test_openai_multimodal_vision_forwarding() -> None:
    srv = _make_cam_server()
    await srv.start()
    try:
        async with await Client.from_transport(await connect_in_process(srv.rpc)) as client:
            r_llm = _FakeVisionResponsesLLM()
            res_r = await run_agent(client, "gpt-test", "Snap a picture", budget=20_000, api="responses", llm=r_llm)
            assert res_r.stopped == "final"
            assert len(r_llm.seen_images) == 1
            assert r_llm.seen_images[0].startswith("data:image/png;base64,")

            c_llm = _FakeVisionChatLLM()
            res_c = await run_agent(client, "gpt-test", "Snap a picture", budget=20_000, api="chat", llm=c_llm)
            assert res_c.stopped == "final"
            assert len(c_llm.seen_images) == 1
            assert c_llm.seen_images[0].startswith("data:image/png;base64,")
    finally:
        await srv.close()


@pytest.mark.asyncio
async def test_spawn_compact_upstream_in_gateway(tmp_path: Path) -> None:
    sim_bench = Path(os.environ.get("BHMS_SIM_BENCH", "/tmp/build_sdk_c/sim_bench")).resolve()
    if not sim_bench.is_file():
        pytest.skip(f"sim_bench not found at {sim_bench}. Set BHMS_SIM_BENCH to the built simulator.")
    epoch_file = tmp_path / "bench.epoch"
    cfg_path = tmp_path / "compact_spawn.toml"
    cfg_path.write_text(f"""
[gateway]
id = "spawn-gw"
state_dir = "{tmp_path / 'state'}"
connect_wait_ms = 5000

[[upstream]]
name = "mcu"
type = "compact"
port = "spawn:{sim_bench} --epoch {epoch_file}"
sidecar = "{BENCH_SIDECAR}"
reply_timeout_ms = 300
hello_timeout_ms = 500
""")
    cfg = load_config(cfg_path)
    gw = Gateway(cfg, memory=True)
    await gw.start()
    try:
        for _ in range(40):
            if "mcu/bench-rig" in gw.catalog:
                break
            await asyncio.sleep(0.05)
        assert "mcu/bench-rig" in gw.catalog
        up = gw.upstreams["mcu"]
        for _ in range(40):
            if up.available:
                break
            await asyncio.sleep(0.05)
        assert up.available
    finally:
        await gw.close()


def test_cli_v03_commands_help_and_roundtrip() -> None:
    runner = CliRunner()
    mcp_help = runner.invoke(cli_app, ["mcp", "--help"])
    assert mcp_help.exit_code == 0
    assert "--session-lease-tool" in mcp_help.output
    assert "--stream-tools" in mcp_help.output
    read_help = runner.invoke(cli_app, ["read", "--help"])
    assert read_help.exit_code == 0
    assert "--challenge" in read_help.output
    assert runner.invoke(cli_app, ["blobs", "--help"]).exit_code == 0
    assert runner.invoke(cli_app, ["streams", "--help"]).exit_code == 0
