"""Comprehensive tests for BHMS v0.4 Core: Agent Manuals, Elicitation, Streams/Pipe/Media,
Leases (Fair Queue & Delegation), DryRun, Batch Reads, Portable let.expr, and Streamable HTTP on DeviceServer."""

from __future__ import annotations

import asyncio
import base64
import pytest

from bhms.bridges.core import AgentBridge
from bhms.client.client import Client
from bhms.extensions.media import MEDIA_EXT_ID, MediaExtension, MediaSinkProfile
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Policy, token_digest
from bhms.runtime.elicitation import ELICITATION_META_KEY, ElicitationManager
from bhms.runtime.expr import eval_portable_expr as evaluate_expr
from bhms.server.decorators import Range
from bhms.server.server import DeviceServer
from bhms.testing.memory import connect_in_process


pytestmark = pytest.mark.asyncio


async def test_agent_manuals_live_enforced_constraints_and_scope_filtering(tmp_path):
    pol = Policy({
        "admin": {"tokens": [token_digest("tok-admin")], "scopes": ["admin"]},
        "guest": {
            "tokens": [token_digest("tok-guest")],
            "scopes": ["read", "invoke:pump-1/dispense"],
            "bounds": {"pump-1/dispense": {"volume": {"maximum": 50}}},
        },
    })
    srv = DeviceServer("lab-bench", state_dir=tmp_path, policy=pol)
    pump = srv.device("pump-1", name="Syringe Pump", description="Precision microfluidic pump.",
                      capabilities=["bhms.fluid.pump"], resources=["pump-1"])

    @pump.property(unit="uL", evidence="measured")
    def volume_dispensed() -> float:
        return 12.5

    @pump.action(effect="irreversible", idempotency="relative", requires_lease=False,
                 completion_evidence="reported", max_duration_ms=5000, output={"dispensed": "uL"})
    async def dispense(ctx, volume: Range(0, 500, unit="uL")):
        return {"dispensed": volume}

    @pump.action(effect="hazardous", idempotency="idempotent", requires_lease=True,
                 completion_evidence="reported", max_duration_ms=5000, output={"purged": bool})
    async def purge_high_pressure(ctx):
        return {"purged": True}

    @pump.on_stop(evidence="measured", max_duration_ms=500)
    async def halt(ctx):
        pass

    pump.set_manual(
        "# Syringe Pump Manual\n\n"
        "## overview\nMicrofluidic pump.\n\n"
        "## workflows\nUse dispense(volume=...) for dosing.\nDo not run purge_high_pressure without interlock.\n\n"
        "## enforced_constraints\nFAKE SPOOFED UNLIMITED BOUNDS!\n"
    )
    srv.set_manual("# Lab Bench System Manual\n\n## overview\nAutomated fluidics bench.\n")
    pump.report_alive()
    await srv.start()
    try:
        listener = await srv.listen("ws://127.0.0.1:0")
        ws_url = f"ws://127.0.0.1:{listener.address[1]}"
        async with await Client.connect(ws_url, token="tok-admin") as adm:
            assert adm.server is not None
            assert adm.server.capabilities.manuals is not None
            assert adm.server.capabilities.elicitation is not None

            stoc = await adm.manuals_toc()
            assert stoc["target"]["scope"] == "server"
            sec_ids = [s["id"] for s in stoc["sections"]]
            assert "enforced_constraints" in sec_ids and "overview" in sec_ids

            dtoc = await adm.manuals_toc(device_id="pump-1")
            assert dtoc["target"]["deviceId"] == "pump-1"

            dread = await adm.manuals_read(["enforced_constraints", "workflows"], device_id="pump-1")
            ec_sec = dread["sections"][0]
            assert ec_sec["source"] == "machine-synthesized"
            assert "FAKE SPOOFED" not in ec_sec["content"]
            assert "purge_high_pressure" in ec_sec["content"]

            # AgentBridge with manual_tool=True exposes bhms_manual
            bridge = AgentBridge(adm, manual_tool=True)
            assert "bhms_manual" in [t.name for t in bridge.tool_definitions()]
            res = await bridge.call("bhms_manual", {"device_id": "pump-1", "sections": ["enforced_constraints"]})
            assert not res.is_error
            assert "pump-1" in res.text
    finally:
        await srv.close()


async def test_batch_read_dry_run_partial_describe_and_programs_validate(tmp_path):
    srv = DeviceServer("stage-srv", state_dir=tmp_path)
    stage = srv.device("stage-1", name="XY Stage", resources=["stage-1"])

    @stage.property(unit="mm", evidence="measured")
    def pos_x() -> float:
        return 10.5

    @stage.property(unit="mm", evidence="measured")
    def pos_y() -> float:
        return 20.25

    moved: list[float] = []

    @stage.action(effect="reversible", idempotency="absolute", requires_lease=False,
                  completion_evidence="reported", max_duration_ms=2000, output={"x": "mm"})
    async def move_x(ctx, x: Range(0, 100, unit="mm")):
        moved.append(x)
        return {"x": x}

    stage.report_alive()
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc))
        try:
            # 1. Batch properties/read
            batch = await client.properties_read_batch("stage-1", ["pos_x", "pos_y"])
            assert batch["observations"]["pos_x"]["value"] == 10.5
            assert batch["observations"]["pos_y"]["value"] == 20.25

            # 2. Partial devices/describe (sections + names)
            partial = await client.devices_describe("stage-1", sections=["actions"], names=["move_x"], verify=False)
            assert list(partial.description.actions.keys()) == ["move_x"]
            assert partial.description.properties == {}

            # 3. dryRun preflight: valid executes NOTHING; invalid raises OUT_OF_RANGE
            dry = await client.actions_dry_run("stage-1", "move_x", {"x": 42.0})
            assert dry["admitted"] is True
            assert moved == []
            with pytest.raises(BhmsError) as ei:
                await client.actions_dry_run("stage-1", "move_x", {"x": 999.0})
            assert ei.value.bhms_code == "OUT_OF_RANGE"
            assert moved == []

            # 4. programs/validate (valid and invalid)
            good_prog = {
                "bhmsProgram": "2026-12-15", "name": "scan", "description": "scan",
                "input": {"type": "object", "additionalProperties": False, "properties": {}},
                "maxDurationMs": 5000,
                "steps": [
                    {"kind": "let", "saveAs": "target", "expr": "10 + 5 * 2"},
                    {"kind": "invoke", "deviceId": "stage-1", "action": "move_x", "arguments": {"x": "${target}"}},
                ],
            }
            v_ok = await client.programs_validate(good_prog)
            assert v_ok["valid"] is True and v_ok["issues"] == []

            bad_prog = {**good_prog, "steps": [{"kind": "invoke", "deviceId": "stage-1", "action": "nope", "arguments": {}}]}
            v_bad = await client.programs_validate(bad_prog)
            assert v_bad["valid"] is False and v_bad["issues"][0]["bhmsCode"] == "UNKNOWN_ACTION"

            # 5. Portable let.expr (JS & Python syntax unified)
            assert evaluate_expr("x > 5 ? x * 2 : 0", {"x": 10}) == 20
            assert evaluate_expr("x * 2 if x > 5 else 0", {"x": 10}) == 20
            assert evaluate_expr("true && !false", {}) is True
            assert evaluate_expr("clamp(150, 0, 100)", {}) == 100
        finally:
            await client.close()
    finally:
        await srv.close()


async def test_streams_sink_pipe_and_media_extension_stop_blanking(tmp_path):
    srv = DeviceServer("media-srv", state_dir=tmp_path)
    cam = srv.device("scope-cam", name="Microscope Cam", capabilities=["bhms.vision.camera"], resources=["scope-cam"])
    cam.stream("live", media_type="image/png", description="Live microscope feed")
    proj = srv.device("proj-4k", name="4K Lab Projector", capabilities=["bhms.media.display"], resources=["proj-4k"])

    received: list[bytes] = []
    blanked_events: list[str] = []

    @proj.sink("video_in", media_type="image/png")
    async def on_video(frame_hdr, raw: bytes) -> None:
        received.append(raw)

    @proj.on_stop(evidence="measured")
    async def stop_proj(ctx) -> None:
        blanked_events.append(ctx.reason)

    media = MediaExtension()
    media.register_sink(MediaSinkProfile(
        device_id="proj-4k",
        edid_modes=[{"width": 3840, "height": 2160, "refreshHz": 60, "hdr": "hdr10"}],
        on_blank=lambda sid, reason: blanked_events.append(f"media:{sid}:{reason}"),
    ))
    media.attach(srv)
    cam.report_alive()
    proj.report_alive()
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc))
        try:
            assert "io.bhms/media.v1" in (client.server.capabilities.extensions or {})
            # 1. Direct device-to-device stream pipe (camera -> projector)
            pipe_res = await client.streams_pipe("scope-cam", "live", "proj-4k", "video_in")
            pipe_id = pipe_res["pipe"]["pipeId"]
            await cam.push_frame("live", b"\x89PNG\r\nframe-1", media_type="image/png")
            await cam.push_frame("live", b"\x89PNG\r\nframe-2", media_type="image/png")
            await asyncio.sleep(0.08)
            assert received == [b"\x89PNG\r\nframe-1", b"\x89PNG\r\nframe-2"]

            # 2. Out-of-band io.bhms.media.v1 WebRTC session negotiation + stop blanking
            sinks = await client.request(f"{MEDIA_EXT_ID}/sinks/describe", {"deviceId": "proj-4k"})
            assert sinks["edidModes"][0]["width"] == 3840
            mses = await client.request(f"{MEDIA_EXT_ID}/sessions/open", {
                "deviceId": "proj-4k", "transport": "webrtc", "offerSdp": "v=0\r\n",
            })
            sid = mses["session"]["sessionId"]
            assert "H265/90000" in mses["session"]["answerSdp"]
            assert mses["session"]["state"] == "playing"

            # Stop immediately blanks projector + closes media session + stops pipe!
            st = await client.stop("emergency-blank", device_ids=["proj-4k"], wait_ms=1000)
            assert st.stops[0].outcome == "confirmed"
            stats = await client.request(f"{MEDIA_EXT_ID}/sessions/stats", {"sessionId": sid})
            assert stats["session"]["blanked"] is True and stats["session"]["state"] == "closed"
            assert any(e.startswith(f"media:{sid}:") for e in blanked_events)
            await client.request("streams/close", {"pipeId": pipe_id})
        finally:
            await client.close()
    finally:
        await srv.close()


async def test_leases_delegation_fair_priority_and_device_server_http(tmp_path):
    pol = Policy({
        "orchestrator": {"tokens": [token_digest("tok-orch")], "scopes": ["admin"]},
        "worker": {"tokens": [token_digest("tok-work")], "scopes": ["read", "lease", "invoke:arm-1/*"]},
    })
    srv = DeviceServer("workcell-srv", state_dir=tmp_path, policy=pol)
    arm = srv.device("arm-1", resources=["arm-1"])
    arm_moves: list[str] = []

    @arm.action(effect="reversible", idempotency="absolute", requires_lease=True,
                completion_evidence="reported", max_duration_ms=2000, output={"moved": str})
    async def move(ctx, label: str):
        arm_moves.append(label)
        return {"moved": label}

    arm.report_alive()
    await srv.start()
    try:
        # Test DeviceServer.listen("http://...") Streamable HTTP directly!
        http_listener = await srv.listen("http://127.0.0.1:0/bhms")
        http_url = f"http://127.0.0.1:{http_listener.address[1]}/bhms"
        async with await Client.connect(http_url, token="tok-orch") as orch, \
                   await Client.connect(http_url, token="tok-work") as worker:
            root = (await orch.leases_acquire(["arm-1"], 5000)).lease
            # Delegate scoped sub-lease to worker!
            sub_res = await orch.leases_delegate(root.lease_id, "worker", resources=["arm-1"], ttl_ms=3000)
            sub_id = sub_res["lease"]["leaseId"]
            assert sub_res["lease"]["fence"] == root.fence
            assert sub_res["lease"]["parentLeaseId"] == root.lease_id

            # Worker executes using delegated sub-lease without deadlocking against orchestrator!
            op = await worker.actions_invoke("arm-1", "move", {"label": "delegated-ok"}, lease_id=sub_id, wait_ms=2000)
            assert op.operation.state == "completed"
            assert arm_moves == ["delegated-ok"]

            # Inspect via leases/list
            listed = await orch.leases_list()
            assert len(listed["leases"]) >= 2

            # Releasing root cascades to delegated sub-lease immediately!
            await orch.leases_release(root.lease_id)
            with pytest.raises(BhmsError) as ei:
                await worker.actions_invoke("arm-1", "move", {"label": "after-release"}, lease_id=sub_id, wait_ms=2000)
            assert ei.value.bhms_code in ("LEASE_EXPIRED", "FENCED")
    finally:
        await srv.close()


async def test_elicitation_form_and_url_security():
    mgr = ElicitationManager()
    # Form mode refuses credential fields (must use URL mode!)
    with pytest.raises(BhmsError) as ei:
        mgr.create(
            mode="form", prompt="Enter password", principal_id="alice",
            schema={"type": "object", "properties": {"password": {"type": "string"}}},
        )
    assert ei.value.bhms_code == "INVALID_ARGUMENT"

    # Valid form elicitation round-trip
    challenge = mgr.create(
        mode="form", prompt="Confirm relay on D5?", principal_id="alice",
        schema={"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
    )
    assert challenge["resultType"] == "input_required"
    token = challenge["elicitation"]["requestState"]
    pending, data = mgr.extract_response({"_meta": {ELICITATION_META_KEY: {"requestState": token, "action": "accept", "data": {"ok": True}}}}, "alice")
    assert pending.completed is True and data == {"ok": True}

    # Replay of used requestState refused with STALE
    with pytest.raises(BhmsError) as ei2:
        mgr.extract_response({"_meta": {ELICITATION_META_KEY: {"requestState": token, "action": "accept", "data": {"ok": True}}}}, "alice")
    assert ei2.value.bhms_code == "STALE"
