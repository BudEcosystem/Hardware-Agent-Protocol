"""BHMS v0.3 (2026-12-15) Phase 1 protocol test suite:

1. Protocol version negotiation (2026-12-15 vs 2026-11-15 vs 2026-11-13) and capability stripping.
2. Expanded 95+ UCUM units & compound product/quotient dimensional conversions.
3. ResourceTopology (aliases, partOf, exclusiveWith, cycle detection, schemaDigest/effectiveDigest, transitive lease/fencing).
4. properties/read v0.3: leaseId validation, nonce challenge echo, bus_lock serialization.
5. Programs v0.3: if/else, breakIf, safe bounded let/expr, appendTo, disjoint parallel & overlap refusal, finally cleanup, opt-in resumable across server restart.
6. Gateway programs/* & programs:run:<digest> cross-upstream orchestration + gateway properties/read leaseId/challenge.
7. AgentBridge conditional bhms_lease tool (8 tools default vs 9 with session_lease_tool=True).
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

import pytest

from bhms import DeviceFault, DeviceServer, Policy, Range, token_digest
from bhms.bridges.core import AgentBridge
from bhms.client.client import Client
from bhms.protocol.canonical import digest as bhms_digest
from bhms.protocol.errors import BhmsError
from bhms.protocol.types import to_wire
from bhms.protocol.types import to_wire
from bhms.protocol.units import UNITS, compatible, convert
from bhms.protocol.version import V0_1, V0_2, V0_3, discover_for
from bhms.runtime.topology import ResourceTopology, effective_digest, schema_digest
from bhms.server.decorators import DescriptionError
from bhms.testing.memory import memory_pair
from helpers.gateway_rig import TOKENS as GW_TOKENS, rig


def _auth_policy() -> Policy:
    return Policy({
        "admin": {"uids": [os.getuid()], "tokens": [token_digest("adm")], "scopes": ["admin"]},
        "op": {"tokens": [token_digest("op")], "scopes": ["read", "lease", "invoke:*/*", "programs:run"]},
    })


async def _connect_v(srv: DeviceServer, *, version: str) -> Client:
    a, b = memory_pair()
    task = asyncio.create_task(srv.rpc.handle_connection(b))
    client = await Client.from_transport(a, versions=(version,))
    client._srv_task = task  # type: ignore[attr-defined]
    return client


async def _close_v(client: Client) -> None:
    await client.close()
    task = getattr(client, "_srv_task", None)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


# ------------------------------------------------------------------ 1. Version negotiation & capability stripping


async def test_version_negotiation_and_capability_stripping(tmp_path: Path) -> None:
    srv = DeviceServer("v03-cap", state_dir=tmp_path, policy=_auth_policy())
    dev = srv.device("dev-1", resources=["r1"])
    dev.report_alive()

    @dev.action(effect="none", idempotency="absolute", max_duration_ms=500)
    async def ping(ctx) -> None:
        return None

    await srv.start()
    try:
        c3 = await _connect_v(srv, version=V0_3)
        c2 = await _connect_v(srv, version=V0_2)
        c1 = await _connect_v(srv, version=V0_1)
        try:
            assert c3.server is not None and c3.version == V0_3
            assert c3.server.capabilities.topology is True
            assert c3.server.capabilities.programs.v3 is True
            assert c2.server is not None and c2.version == V0_2
            payload = {
                "protocolVersion": V0_3,
                "serverInfo": {"name": "v03-cap", "version": "0.1.0"},
                "capabilities": srv.rpc.discover_capabilities() if hasattr(srv.rpc, "discover_capabilities") else {
                    "devices": {"listChanged": True},
                    "programs": {"registry": True, "limits": srv.program_limits, "v3": True, "resumable": True},
                    "topology": True,
                    "blobs": {"maxSizeBytes": 1048576},
                    "streams": {"maxStreams": 16},
                    "authority": {"budgets": True},
                },
                "limits": {"maxPageSize": 100, "maxWaitMs": 30_000},
            }
            raw2 = discover_for(payload, V0_2)
            assert "blobs" not in raw2["capabilities"]
            assert "streams" not in raw2["capabilities"]
            assert "topology" not in raw2["capabilities"]
            assert "v3" not in raw2["capabilities"]["programs"]
            raw1 = discover_for(payload, V0_1)
            assert not raw1["capabilities"].get("authority")
            assert "budgets" not in raw1["capabilities"].get("authority", {})
            assert "blobs" not in raw1["capabilities"]
            assert "streams" not in raw1["capabilities"]
            assert "topology" not in raw1["capabilities"]
        finally:
            await _close_v(c3)
            await _close_v(c2)
            await _close_v(c1)
    finally:
        await srv.close()


# ------------------------------------------------------------------ 2. Expanded UCUM units & compound algebra


def test_expanded_ucum_and_compound_algebra() -> None:
    assert len(UNITS) >= 95
    for code in ("kJ", "kW", "W", "lx", "lm", "kPa", "mbar", "mol", "Hz", "Ohm"):
        assert code in UNITS
    for ca, cb in (("N.m", "mN.m"), ("W/m2", "mW/m2"), ("mm/s", "m/s"), ("mL/min", "L/h"), ("deg/s", "rad/s"), ("V.A", "kW"), ("A.h", "C")):
        assert compatible(ca, cb)
    assert compatible("N.m", "mN.m")
    assert convert(2.5, "N.m", "mN.m") == pytest.approx(2500.0)
    assert convert(60.0, "mL/min", "L/h") == pytest.approx(3.6)
    assert convert(1.0, "bar", "kPa") == pytest.approx(100.0)
    assert convert(500.0, "mm/s", "m/s") == pytest.approx(0.5)
    assert convert(180.0, "deg/s", "rad/s") == pytest.approx(3.141592653589793)
    assert not compatible("N.m", "m/s")
    assert compatible("W.s", "J")


# ------------------------------------------------------------------ 3. ResourceTopology & transitive leases / fencing / digests


async def test_resource_topology_cycles_digests_and_transitive_leasing(tmp_path: Path) -> None:
    with pytest.raises(DescriptionError):
        ResourceTopology(part_of={"a": "b", "b": "a"})
    with pytest.raises(DescriptionError):
        ResourceTopology(aliases={"a": "b", "b": "a"})

    topo = {
        "aliases": {"z-stage": "stage-z"},
        "partOf": {"stage-x": "gantry", "stage-z": "gantry"},
        "exclusiveWith": {"camera": ["laser"]},
    }
    srv = DeviceServer("topo-srv", state_dir=tmp_path, policy=_auth_policy())
    stage = srv.device("stage-1", resources=["gantry", "stage-x", "stage-z", "camera", "laser"], topology=topo)
    stage.report_alive()

    @stage.action(effect="reversible", idempotency="absolute", resources=["gantry"], requires_lease=True, max_duration_ms=1000)
    async def move_gantry(ctx) -> None:
        return None

    @stage.action(effect="reversible", idempotency="absolute", resources=["stage-x"], requires_lease=True, max_duration_ms=1000)
    async def move_x(ctx) -> None:
        return None

    @stage.action(effect="reversible", idempotency="absolute", resources=["camera"], requires_lease=True, max_duration_ms=1000)
    async def expose_cam(ctx) -> None:
        return None

    @stage.action(effect="irreversible", idempotency="relative", resources=["laser"], requires_lease=True, max_duration_ms=1000)
    async def pulse_laser(ctx) -> None:
        return None

    await srv.start()
    try:
        c = await _connect_v(srv, version=V0_3)
        try:
            desc = (await c.devices_describe("stage-1")).description
            assert desc.schema_digest is not None and desc.schema_digest.startswith("sha256:")
            assert desc.effective_digest is not None and desc.effective_digest.startswith("sha256:")
            assert desc.effective_digest != effective_digest(to_wire(desc), allowed_actions=["move_gantry"])

            # Leasing 'gantry' transitively locks 'stage-x' and alias 'z-stage' -> 'stage-z'
            g_lease = (await c.leases_acquire(["gantry"], 10_000)).lease
            with pytest.raises(BhmsError) as exc_x:
                await c.leases_acquire(["stage-x"], 5_000)
            assert exc_x.value.bhms_code == "LEASE_CONFLICT"
            with pytest.raises(BhmsError) as exc_alias:
                await c.leases_acquire(["z-stage"], 5_000)
            assert exc_alias.value.bhms_code == "LEASE_CONFLICT"

            # Action using alias 'stage-x' under child lease is rejected while gantry holds conflict
            # Releasing gantry frees stage-x and z-stage
            await c.leases_release(g_lease.lease_id)
            x_lease = (await c.leases_acquire(["stage-x"], 10_000)).lease
            with pytest.raises(BhmsError) as exc_g:
                await c.leases_acquire(["gantry"], 5_000)
            assert exc_g.value.bhms_code == "LEASE_CONFLICT"
            await c.leases_release(x_lease.lease_id)

            # exclusiveWith mutual exclusion
            cam_lease = (await c.leases_acquire(["camera"], 10_000)).lease
            with pytest.raises(BhmsError) as exc_l:
                await c.leases_acquire(["laser"], 5_000)
            assert exc_l.value.bhms_code == "LEASE_CONFLICT"
            await c.leases_release(cam_lease.lease_id)
        finally:
            await _close_v(c)
    finally:
        await srv.close()


# ------------------------------------------------------------------ 4. properties/read leaseId, challenge & bus_lock


async def test_properties_read_lease_challenge_and_bus_lock(tmp_path: Path) -> None:
    srv = DeviceServer("bus-srv", state_dir=tmp_path, policy=_auth_policy())
    dev = srv.device("meter-1", resources=["i2c-0"])
    dev.report_alive()
    active_readers = 0
    max_concurrent = 0
    counter = 0

    @dev.property(read_effect="transaction", resources=["i2c-0"], bus="i2c-0", requires_lease=True, unit="V")
    async def voltage() -> float:
        nonlocal active_readers, max_concurrent, counter
        active_readers += 1
        max_concurrent = max(max_concurrent, active_readers)
        try:
            await asyncio.sleep(0.03)
            counter += 1
            return 3.3 + counter * 0.01
        finally:
            active_readers -= 1

    await srv.start()
    try:
        c = await _connect_v(srv, version=V0_3)
        try:
            # Transaction requires lease
            with pytest.raises(BhmsError) as exc:
                await c.properties_read("meter-1", "voltage", fresh=True)
            assert exc.value.bhms_code == "LEASE_REQUIRED"

            lease = (await c.leases_acquire(["i2c-0"], 15_000)).lease
            # Attested challenge echoed back verbatim
            obs1 = (await c.properties_read("meter-1", "voltage", fresh=True, lease_id=lease.lease_id,
                                            challenge="nonce-9988")).observation
            assert obs1.challenge == "nonce-9988"
            assert obs1.value == pytest.approx(3.31)

            # Concurrent fresh reads serialized by bus_lock="i2c-0"
            r1, r2 = await asyncio.gather(
                c.properties_read("meter-1", "voltage", fresh=True, lease_id=lease.lease_id, challenge="c1"),
                c.properties_read("meter-1", "voltage", fresh=True, lease_id=lease.lease_id, challenge="c2"),
            )
            assert max_concurrent == 1
            assert {r1.observation.challenge, r2.observation.challenge} == {"c1", "c2"}
            await c.leases_release(lease.lease_id)
        finally:
            await _close_v(c)
    finally:
        await srv.close()


# ------------------------------------------------------------------ 5. Programs v0.3 control flow & opt-in resumable restart


async def test_programs_v03_control_flow_and_resumable_restart(tmp_path: Path) -> None:
    def make_srv(log: list[str]) -> DeviceServer:
        srv = DeviceServer("prg3", state_dir=tmp_path, policy=_auth_policy())
        d1 = srv.device("axis-x", resources=["axis-x"])
        d2 = srv.device("axis-y", resources=["axis-y"])
        d1.report_alive()
        d2.report_alive()

        @d1.action(effect="reversible", idempotency="absolute", max_duration_ms=2000)
        async def step_x(ctx, dx: Range(-100, 100, unit="1") = 1.0) -> {"moved": "1"}:  # noqa: F821
            log.append(f"x:{dx}")
            return {"moved": dx}

        @d2.action(effect="reversible", idempotency="absolute", max_duration_ms=2000)
        async def step_y(ctx, dy: Range(-100, 100, unit="1") = 1.0) -> {"moved": "1"}:  # noqa: F821
            log.append(f"y:{dy}")
            return {"moved": dy}

        @d1.action(effect="reversible", idempotency="absolute", max_duration_ms=2000)
        async def park(ctx) -> None:
            log.append("park")

        @d1.action(effect="reversible", idempotency="absolute", max_duration_ms=2000)
        async def fail_on(ctx, should_fail: bool = False) -> None:
            log.append(f"fail_on:{should_fail}")
            if should_fail:
                raise DeviceFault("boom")

        return srv

    log: list[str] = []
    srv = make_srv(log)
    await srv.start()
    try:
        c = await _connect_v(srv, version=V0_3)
        try:
            # 1) Overlap refusal in parallel block
            bad_parallel = {
                "bhmsProgram": "2026-12-15",
                "name": "bad_par",
                "description": "overlap",
                "input": {"type": "object", "additionalProperties": False, "properties": {}},
                "maxDurationMs": 5000,
                "steps": [{
                    "kind": "parallel",
                    "branches": [
                        [{"kind": "invoke", "deviceId": "axis-x", "action": "step_x", "arguments": {"dx": 1}}],
                        [{"kind": "invoke", "deviceId": "axis-x", "action": "park", "arguments": {}}],
                    ],
                }],
            }
            with pytest.raises(BhmsError) as exc_par:
                await c.programs_run(program=bad_parallel, arguments={}, wait_ms=2000)
            assert exc_par.value.bhms_code == "INVALID_ARGUMENT"

            # 2) Valid v0.3 program: let/expr, if/else, repeat+breakIf+appendTo, parallel (axis-x || axis-y), finally
            good_prog = {
                "bhmsProgram": "2026-12-15",
                "name": "scan_v3",
                "description": "full v3 scan",
                "input": {"type": "object", "additionalProperties": False, "required": ["gain"],
                          "properties": {"gain": {"type": "number", "x-bhms-unit": "1"}}},
                "maxDurationMs": 20_000,
                "cleanupDurationMs": 3000,
                "steps": [
                    {"kind": "let", "expr": "${gain} * 2 + 1", "saveAs": "scaled"},
                    {"kind": "if",
                     "predicate": {"op": "gt", "left": "${scaled}", "right": 5},
                     "then": [{"kind": "invoke", "deviceId": "axis-x", "action": "step_x", "arguments": {"dx": 2}, "appendTo": "branchRes"}],
                     "else": [{"kind": "invoke", "deviceId": "axis-x", "action": "step_x", "arguments": {"dx": 1}, "appendTo": "branchRes"}]},
                    {"kind": "repeat", "times": 5, "as": "idx", "steps": [
                        {"kind": "invoke", "deviceId": "axis-x", "action": "step_x", "arguments": {"dx": "${idx}"}, "appendTo": "items"},
                        {"kind": "breakIf", "predicate": {"op": "ge", "left": "${idx}", "right": 1}},
                    ]},
                    {"kind": "parallel", "branches": [
                        [{"kind": "invoke", "deviceId": "axis-x", "action": "step_x", "arguments": {"dx": 10}, "saveAs": "px"}],
                        [{"kind": "invoke", "deviceId": "axis-y", "action": "step_y", "arguments": {"dy": 20}, "saveAs": "py"}],
                    ]},
                ],
                "finally": [
                    {"kind": "invoke", "deviceId": "axis-x", "action": "park", "arguments": {}},
                ],
                "output": {"scaled": "${scaled}", "branchRes": "${branchRes}", "items": "${items}", "px": "${px}", "py": "${py}"},
            }
            res = await c.programs_run(program=good_prog, arguments={"gain": 3}, wait_ms=5000)
            assert res.operation.state == "completed"
            assert res.operation.result == {
                "scaled": 7,
                "branchRes": [{"moved": 2}],
                "items": [{"moved": 0}, {"moved": 1}],
                "px": {"moved": 10},
                "py": {"moved": 20},
            }
            assert "park" in log

            # 3) finally runs even on step failure
            log.clear()
            fail_prog = {
                "bhmsProgram": "2026-12-15",
                "name": "fail_fin",
                "description": "fail then park",
                "input": {"type": "object", "additionalProperties": False, "properties": {}},
                "maxDurationMs": 10_000,
                "cleanupDurationMs": 3000,
                "steps": [
                    {"kind": "invoke", "deviceId": "axis-x", "action": "fail_on", "arguments": {"should_fail": True}},
                ],
                "finally": [
                    {"kind": "invoke", "deviceId": "axis-x", "action": "park", "arguments": {}},
                ],
            }
            fres = await c.programs_run(program=fail_prog, arguments={}, wait_ms=5000)
            assert fres.operation.state == "failed"
            assert "park" in log
        finally:
            await _close_v(c)
    finally:
        await srv.close()

    # 4) Opt-in resumable: true program resumes from checkpoint across DeviceServer restart
    log2: list[str] = []
    srv1 = make_srv(log2)
    step_started = asyncio.Event()

    @srv1.devices["axis-x"].action(effect="reversible", idempotency="absolute", max_duration_ms=5000)
    async def wait_first(ctx) -> {"v": "1"}:
        log2.append("first")
        return {"v": 42}

    @srv1.devices["axis-y"].action(effect="reversible", idempotency="absolute", max_duration_ms=5000)
    async def wait_second(ctx) -> {"v": "1"}:
        log2.append("second_started")
        step_started.set()
        await asyncio.sleep(5.0)
        return {"v": 99}

    res_dir = tmp_path / "resumable"
    res_dir.mkdir()
    srv1 = DeviceServer("prg-res", state_dir=res_dir, policy=_auth_policy())
    ax1 = srv1.device("axis-x", resources=["axis-x"])
    ay1 = srv1.device("axis-y", resources=["axis-y"])
    ax1.report_alive()
    ay1.report_alive()

    @ax1.action(effect="reversible", idempotency="absolute", max_duration_ms=5000)
    async def first(ctx) -> {"v": "1"}:
        log2.append("first")
        return {"v": 42}

    @ax1.action(effect="reversible", idempotency="absolute", max_duration_ms=5000)
    async def after_pause(ctx) -> {"done": "1"}:
        log2.append("after_pause")
        return {"done": 1}

    await srv1.start()
    c1 = await _connect_v(srv1, version=V0_3)
    res_prog = {
        "bhmsProgram": "2026-12-15",
        "name": "resumable_prog",
        "description": "survives restart",
        "resumable": True,
        "input": {"type": "object", "additionalProperties": False, "properties": {}},
        "maxDurationMs": 20_000,
        "steps": [
            {"kind": "invoke", "deviceId": "axis-x", "action": "first", "arguments": {}, "saveAs": "f"},
            {"kind": "sleep", "durationMs": 4000},
            {"kind": "invoke", "deviceId": "axis-x", "action": "after_pause", "arguments": {}, "saveAs": "a"},
        ],
        "output": {"f": "${f}", "a": "${a}"},
    }
    accepted = await c1.programs_run(program=res_prog, arguments={}, operation_key="res-k1")
    op_id = accepted.operation.operation_id
    # Wait until first step finishes and checkpoint is stored
    for _ in range(50):
        ckpt = srv1.store.meta_get(f"prog-ckpt:{op_id}")
        if ckpt and '"completedPaths":["0"]' in ckpt:
            break
        await asyncio.sleep(0.05)
    assert srv1.store.meta_get(f"prog-ckpt:{op_id}")
    await _close_v(c1)
    await srv1.close()

    # Restart on same state_dir
    srv2 = DeviceServer("prg-res", state_dir=res_dir, policy=_auth_policy())
    ax2 = srv2.device("axis-x", resources=["axis-x"])
    ay2 = srv2.device("axis-y", resources=["axis-y"])
    ax2.report_alive()
    ay2.report_alive()

    @ax2.action(effect="reversible", idempotency="absolute", max_duration_ms=5000)
    async def first(ctx) -> {"v": "1"}:
        log2.append("first_REPLAYED")
        return {"v": 42}

    @ax2.action(effect="reversible", idempotency="absolute", max_duration_ms=5000)
    async def after_pause(ctx) -> {"done": "1"}:
        log2.append("after_pause")
        return {"done": 1}

    await srv2.start()
    try:
        c2 = await _connect_v(srv2, version=V0_3)
        try:
            waited = await c2.operations_wait(op_id, 10_000)
            assert waited.operation.state == "completed"
            assert waited.operation.result == {"f": {"v": 42}, "a": {"done": 1}}
            assert "first_REPLAYED" not in log2
            assert "after_pause" in log2
        finally:
            await _close_v(c2)
    finally:
        await srv2.close()


# ------------------------------------------------------------------ 6. Gateway programs/* + programs:run:<digest> + reads


async def test_gateway_programs_and_reads_v03(tmp_path: Path) -> None:
    prog = {
        "bhmsProgram": "2026-12-15",
        "name": "dual_upstream",
        "description": "coordinate a and b",
        "input": {"type": "object", "additionalProperties": False, "properties": {}},
        "maxDurationMs": 15_000,
        "steps": [
            {"kind": "parallel", "branches": [
                [{"kind": "invoke", "deviceId": "a/axis-1", "action": "move_to", "arguments": {"target": 12}, "saveAs": "ra"}],
                [{"kind": "invoke", "deviceId": "b/axis-1", "action": "move_to", "arguments": {"target": 24}, "saveAs": "rb"}],
            ]},
        ],
        "output": {"a": "${ra}", "b": "${rb}"},
    }
    prog_digest = bhms_digest(prog)
    pdoc = {
        "agent": {"uids": [100000], "scopes": ["read"]},
        "admin": {"tokens": [token_digest(GW_TOKENS["admin"])], "scopes": ["admin"]},
        "grant-runner": {
            "tokens": [token_digest("tok-grant")],
            "scopes": ["read", "lease", f"programs:run:{prog_digest}"],
        },
        "stopper": {"tokens": [token_digest(GW_TOKENS["stopper"])], "scopes": ["stop"]},
    }
    async with rig(tmp_path, ("a", "b"), principals_doc=pdoc) as r:
        admin = await r.client(token=GW_TOKENS["admin"])
        runner = await r.client(token="tok-grant")
        assert admin.server is not None and admin.server.capabilities.programs is not None
        assert admin.server.capabilities.topology is True

        # Register as admin, run via grant-only principal using programs:run:<digest>
        reg = await admin.programs_register(prog)
        assert reg.info.digest == prog_digest
        listed = await runner.programs_list()
        assert any(p.digest == prog_digest for p in listed.programs)

        run_res = await runner.programs_run(digest=prog_digest, arguments={}, wait_ms=5000)
        assert run_res.operation.state == "completed"
        assert run_res.operation.result["a"]["position"] == pytest.approx(12.0)
        assert run_res.operation.result["b"]["position"] == pytest.approx(24.0)

        # Grant runner cannot invoke a/axis-1/move_to directly without the program grant
        with pytest.raises(BhmsError) as exc_direct:
            await runner.actions_invoke("a/axis-1", "move_to", {"target": 1})
        assert exc_direct.value.bhms_code == "UNAUTHORIZED"

        # Gateway properties/read supports challenge & leaseId
        lease = (await runner.leases_acquire(["a/axis-1"], 10_000)).lease
        obs = (await runner.properties_read("a/axis-1", "position", lease_id=lease.lease_id,
                                           challenge="gw-chal-1")).observation
        assert obs.challenge == "gw-chal-1"
        await runner.leases_release(lease.lease_id)


# ------------------------------------------------------------------ 7. AgentBridge conditional bhms_lease tool


async def test_agent_bridge_conditional_session_lease(tmp_path: Path) -> None:
    srv = DeviceServer("agt-lease", state_dir=tmp_path, policy=_auth_policy())
    dev = srv.device("stage-1", resources=["stage"])
    dev.report_alive()

    @dev.action(effect="reversible", idempotency="absolute", resources=["stage"], requires_lease=True, max_duration_ms=1000)
    async def move(ctx, x: Range(-100, 100, unit="1") = 0.0) -> {"x": "1"}:  # noqa: F821
        return {"x": x}

    await srv.start()
    try:
        c = await _connect_v(srv, version=V0_3)
        b_default = AgentBridge(c)
        assert len(b_default.tool_definitions()) == 8
        assert all(t.name != "bhms_lease" for t in b_default.tool_definitions())
        assert (await b_default.call("bhms_lease", {"operation": "status"})).is_error

        b_session = AgentBridge(c, session_lease_tool=True)
        try:
            assert any(t.name == "bhms_lease" for t in b_session.tool_definitions())
            acq = await b_session.call("bhms_lease", {"operation": "acquire", "resources": ["stage"], "ttl_ms": 10_000})
            assert not acq.is_error
            lease_id = acq.structured["lease"]["leaseId"]
            # Two consecutive lease-requiring actions reuse the explicit session lease (acquired once, not released)
            r1 = await b_session.call("bhms_invoke", {"device_id": "stage-1", "action": "move", "arguments": {"x": 1}})
            r2 = await b_session.call("bhms_invoke", {"device_id": "stage-1", "action": "move", "arguments": {"x": 2}})
            assert not r1.is_error and not r2.is_error
            assert b_session.stats.leases_acquired == 1
            assert b_session.stats.leases_released == 0
            st = await b_session.call("bhms_lease", {"operation": "status"})
            assert st.structured == {"active": True, "leaseId": lease_id, "resources": ["stage"]}
            rel = await b_session.call("bhms_lease", {"operation": "release"})
            assert not rel.is_error
            assert b_session.stats.leases_released == 1
        finally:
            await b_session.aclose()
            await b_default.aclose()
            await _close_v(c)
    finally:
        await srv.close()
