"""End-to-End BHMS v0.4 Integration & 112-Device Real MuJoCo 4.1.0 Test Suite for TendoBrick v1.4.0.

Verifies every subsystem of ``universal_arm/bhms_arm_server.py`` (``tendobrick-arm``):
  1. Discovery (``server/discover``, ``devices/list``, ``devices/describe``), live Agent Manuals
     (``manuals/toc``, ``manuals/read`` with machine-synthesized ``enforced_constraints``), and
     ``AgentBridge`` MCP tool surface (``bhms_find``, ``bhms_describe``, ``bhms_manual``,
     ``bhms_skill``, ``bhms_read``, ``bhms_lease``, ``bhms_invoke``, ``bhms_stop``).
  2. Lease exclusivity, renewal, release, ``LEASE_CONFLICT`` / ``LEASE_EXPIRED`` / ``FENCE_STALE``
     rejection, ``dryRun: true`` preflight, and ``operationKey`` idempotent replay & conflict.
  3. ALL 112 REAL-WORLD PHYSICAL DEVICES from ``device_zoo_112.DEVICES`` operated end-to-end
     through real BHMS v0.4 ``actions/invoke`` requests (``operate_device`` for the 100 standard
     devices + ``run_cascaded_tool`` for the 12 cascaded tools) backed by real MuJoCo 4.1.0 physics
     (``mujoco.mj_step``), asserting 112/112 ``state == "completed"``, ``effect == "verified"``,
     ``optical_z_error_um < 0.50`` on ``sci_microscope_fine_focus``, and recoil/settling specs on
     ``cas_nail_gun_into_machine_frame``.
  4. Multi-step BHMS Bounded Program (``programs/validate`` + ``programs/run``) combining K-DOCK
     tool swaps + Optical Microscope fine focus (``< 0.5 um``) + Cascaded Nail Gun into target
     machine frame.
  5. System-1 ``io.bhms/realtime.v1`` 250 Hz ``joint_impedance`` loop: pre-arm warmup -> 250 Hz
     setpoints + VLA action chunk -> CBF deterministic clamping -> 150 ms deadman watchdog ->
     ``HOLD_WORM_LOCK`` 0 W failsafe -> clean recovery.
  6. Dynamic 6-DOF spatial frames (``io.bhms/frames.v1``) updating across K-DOCK swaps
     (``T1 -> T2 -> T4``) and active ``cascaded_tool_tip`` frame.
  7. Live Wrist Camera JPEG stream (``streams/open`` + ``streams/pull`` + ``blobs/read``) returning
     real valid JPEG frames (``\\xff\\xd8...\\xff\\xd9``) with ``ClockMonitor`` metadata.
  8. IEC 60204-1 Stop Cat-0 emergency ``stop`` & post-stop ``rearm`` lockout.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import math
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

_ARM_DIR = Path(__file__).resolve().parents[1]
_SIM_DIR = _ARM_DIR / "sim"
for _p in (str(_ARM_DIR), str(_SIM_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bhms_arm_server as bas  # noqa: E402
import device_zoo_112 as dz  # noqa: E402

from bhms.bridges.core import AgentBridge  # noqa: E402
from bhms.client.client import Client  # noqa: E402
from bhms.extensions.frames import FRAMES_EXT_ID, FRAMES_EXT_KEY  # noqa: E402
from bhms.extensions.realtime import REALTIME_EXT_ID, REALTIME_EXT_KEY  # noqa: E402
from bhms.protocol.errors import BhmsError  # noqa: E402
from bhms.runtime.authority import Policy, token_digest  # noqa: E402
from bhms.testing.memory import connect_in_process  # noqa: E402

pytestmark = pytest.mark.asyncio

DEVICE_ID = "tendobrick-arm"
ALL_RESOURCES = [
    DEVICE_ID,
    f"{DEVICE_ID}/arm",
    f"{DEVICE_ID}/kdock",
    f"{DEVICE_ID}/tsa",
]


def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(by_alias=True, exclude_none=True)
    return dict(obj)


@pytest.fixture(scope="module")
def shared_sim_pool():
    """Shared spawn-context ProcessPoolExecutor for isolated MuJoCo 4.1.0 worker processes."""
    pool = bas.create_sim_pool(min(8, os.cpu_count() or 4))
    try:
        yield pool
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


# =============================================================================
# 1. DISCOVERY, LIVE AGENT MANUALS & AGENTBRIDGE MCP TOOL SURFACE
# =============================================================================

async def test_01_discovery_manuals_and_agent_bridge(tmp_path, shared_sim_pool):
    pol = Policy({
        "admin": {"tokens": [token_digest("tok-admin")], "scopes": ["admin"]},
    })
    srv, plant, _rt, _frames = bas.build_tendobrick_server(
        state_dir=tmp_path,
        policy=pol,
        sim_executor=shared_sim_pool,
    )
    await srv.start()
    try:
        listener = await srv.listen("ws://127.0.0.1:0")
        ws_url = f"ws://127.0.0.1:{listener.address[1]}"
        async with await Client.connect(ws_url, token="tok-admin") as client:
            # 1a. server/discover
            disc = await client.discover()
            assert disc.server_info.name == "tendobrick-arm-server"
            caps = disc.capabilities
            assert caps.manuals is not None
            assert caps.leases is not None
            assert caps.programs is not None
            assert caps.streams is not None
            exts = caps.extensions or {}
            assert REALTIME_EXT_KEY in exts
            assert FRAMES_EXT_KEY in exts

            # 1b. devices/list & devices/describe
            listed = await client.devices_list()
            ids = [d.device_id for d in listed.devices]
            assert ids == [DEVICE_ID]

            described = await client.devices_describe(DEVICE_ID)
            desc = described.description
            assert desc.device_id == DEVICE_ID
            assert desc.safety.stop == "supported"
            assert desc.safety.stop_lockout is True
            assert desc.safety.on_disconnect == "stop"
            for expected_prop in (
                "active_adapter", "kdock_rid_v", "kdock_seated", "vm_motor_v",
                "tsa_force_n", "tcp_force_n", "bus_current_a", "passive_sag_mm",
                "joint_angles_deg", "tcp_pose_mm", "arm_mode", "active_cascaded_tool",
                "last_device_id", "last_device_passed", "last_precision_err", "stop_latched",
                "safety_mode", "light_curtain_interlock_ok",
            ):
                assert expected_prop in desc.properties
            for expected_act in (
                "home", "move_pose", "swap_tool", "operate_device",
                "run_cascaded_tool", "set_tsa_force", "set_safety_mode", "rearm",
            ):
                assert expected_act in desc.actions
            assert desc.actions["run_cascaded_tool"].effect == "hazardous"

            # 1c. Live Agent Manuals (manuals/toc + manuals/read with enforced_constraints)
            toc = await client.manuals_toc(device_id=DEVICE_ID)
            toc_d = _as_dict(toc)
            assert toc_d["target"]["deviceId"] == DEVICE_ID
            toc_sec_ids = [s["id"] for s in toc_d["sections"]]
            assert "enforced_constraints" in toc_sec_ids
            assert "overview" in toc_sec_ids
            assert "recovery_and_rearm" in toc_sec_ids

            mread = await client.manuals_read(
                ["enforced_constraints", "overview", "workflows"],
                device_id=DEVICE_ID,
            )
            mread_d = _as_dict(mread)
            ec = mread_d["sections"][0]
            assert ec["id"] == "enforced_constraints"
            assert ec["source"] == "machine-synthesized"
            assert "run_cascaded_tool" in ec["content"]

            # 1d. AgentBridge MCP tool surface
            bridge = AgentBridge(
                client,
                manual_tool=True,
                skill_tool=True,
                session_lease_tool=True,
                stream_tools=True,
            )
            tool_names = {t.name for t in bridge.tool_definitions()}
            for expected_tool in (
                "bhms_find", "bhms_describe", "bhms_manual", "bhms_skill",
                "bhms_read", "bhms_lease", "bhms_invoke", "bhms_stop", "bhms_capture_frame",
            ):
                assert expected_tool in tool_names

            r_find = await bridge.call("bhms_find", {"text": "tendobrick"})
            assert not r_find.is_error and DEVICE_ID in r_find.text

            r_man = await bridge.call("bhms_manual", {"device_id": DEVICE_ID, "sections": ["enforced_constraints"]})
            assert not r_man.is_error and "tendobrick-arm" in r_man.text

            r_read = await bridge.call(
                "bhms_read",
                {"device_id": DEVICE_ID, "properties": ["vm_motor_v", "active_adapter", "stop_latched"]},
            )
            assert not r_read.is_error

            r_lease = await bridge.call(
                "bhms_lease",
                {"operation": "acquire", "resources": ALL_RESOURCES, "ttl_ms": 15_000},
            )
            assert not r_lease.is_error

            r_mode = await bridge.call(
                "bhms_invoke",
                {
                    "device_id": DEVICE_ID,
                    "action": "set_safety_mode",
                    "arguments": {"mode": "workshop", "interlock_confirmed": True},
                    "operation_key": "bridge-mode-workshop",
                    "wait_ms": 2000,
                    "require_verified": True,
                },
            )
            assert not r_mode.is_error
            assert plant.safety_mode == "workshop" and plant.light_curtain_interlock_ok is True

            r_inv = await bridge.call(
                "bhms_invoke",
                {
                    "device_id": DEVICE_ID,
                    "action": "set_tsa_force",
                    "arguments": {"target_force_n": 22.5},
                    "operation_key": "bridge-tsa-22p5",
                    "wait_ms": 5000,
                    "require_verified": True,
                },
            )
            assert not r_inv.is_error
            assert plant.tsa_force_n == pytest.approx(22.5, abs=0.1)

            r_stop = await bridge.call("bhms_stop", {"device_ids": [DEVICE_ID], "reason": "bridge-stop-verify"})
            assert not r_stop.is_error
            assert plant.vm_motor_v == 0.0

            # Stop revoked the bridge's session lease -> release the stale session entry before rearming
            r_rel = await bridge.call("bhms_lease", {"operation": "release"})
            assert not r_rel.is_error

            r_rearm = await bridge.call(
                "bhms_invoke",
                {
                    "device_id": DEVICE_ID,
                    "action": "rearm",
                    "arguments": {"confirm_safe": True},
                    "operation_key": "bridge-rearm-1",
                    "wait_ms": 3000,
                },
            )
            assert not r_rearm.is_error
            assert plant.vm_motor_v == pytest.approx(11.8, abs=0.1)
    finally:
        await srv.close()


# =============================================================================
# 2. LEASE EXCLUSIVITY, RENEWAL, RELEASE, FENCE_STALE, DRY_RUN & IDEMPOTENCY
# =============================================================================

async def test_02_leases_fencing_dry_run_and_idempotency(tmp_path, shared_sim_pool):
    pol = Policy({
        "alice": {"tokens": [token_digest("tok-alice")], "scopes": ["admin"]},
        "bob": {"tokens": [token_digest("tok-bob")], "scopes": ["admin"]},
    })
    srv, plant, _rt, _frames = bas.build_tendobrick_server(
        state_dir=tmp_path,
        policy=pol,
        sim_executor=shared_sim_pool,
        safety_mode="workshop",
        light_curtain_interlock_ok=True,
    )
    await srv.start()
    try:
        listener = await srv.listen("ws://127.0.0.1:0")
        ws_url = f"ws://127.0.0.1:{listener.address[1]}"
        async with (
            await Client.connect(ws_url, token="tok-alice") as alice,
            await Client.connect(ws_url, token="tok-bob") as bob,
        ):
            # 2a. Lease exclusivity
            l1 = (await alice.leases_acquire(ALL_RESOURCES, 10_000)).lease
            assert l1.fence >= 1
            with pytest.raises(BhmsError) as conflict:
                await bob.leases_acquire([f"{DEVICE_ID}/arm"], 5_000)
            assert conflict.value.bhms_code == "LEASE_CONFLICT"

            # 2b. Lease renewal preserves fence
            ren = (await alice.leases_renew(l1.lease_id, 15_000)).lease
            assert ren.fence == l1.fence and ren.state == "active"

            # 2c. dryRun: true preflight (valid hazardous + out-of-range) executes ZERO motion
            tsa_before = plant.tsa_force_n
            dry_haz = await alice.actions_dry_run(
                DEVICE_ID,
                "run_cascaded_tool",
                {"device_id": "cas_nail_gun_into_machine_frame"},
                lease_id=l1.lease_id,
            )
            assert _as_dict(dry_haz)["admitted"] is True
            assert "operationId" not in _as_dict(dry_haz)
            assert plant.last_device_id == ""

            with pytest.raises(BhmsError) as bad_dry:
                await alice.actions_dry_run(
                    DEVICE_ID,
                    "move_pose",
                    {"x_mm": 650.0, "y_mm": 0.0, "z_mm": 175.0},
                    lease_id=l1.lease_id,
                )
            assert bad_dry.value.bhms_code == "OUT_OF_RANGE"
            assert plant.tsa_force_n == tsa_before

            # Also verify Euclidean 500 mm reach refusal returns failed/OUT_OF_RANGE with effect=none
            oob_op = await alice.actions_invoke(
                DEVICE_ID,
                "move_pose",
                {"x_mm": 490.0, "y_mm": 490.0, "z_mm": 175.0},
                operation_key="oob-reach-move",
                lease_id=l1.lease_id,
                wait_ms=5000,
            )
            assert oob_op.operation.state == "failed"
            assert oob_op.operation.effect == "none"
            assert oob_op.operation.error is not None
            assert oob_op.operation.error.bhms_code == "OUT_OF_RANGE"

            # 2d. operationKey idempotent replay & key-conflict check
            op1 = await alice.actions_invoke(
                DEVICE_ID,
                "set_tsa_force",
                {"target_force_n": 30.0},
                operation_key="idem-tsa-30",
                lease_id=l1.lease_id,
                wait_ms=5000,
                require={"effect": "verified"},
            )
            assert op1.operation.state == "completed"
            assert op1.operation.effect == "verified"
            assert op1.replayed is False

            op2 = await alice.actions_invoke(
                DEVICE_ID,
                "set_tsa_force",
                {"target_force_n": 30.0},
                operation_key="idem-tsa-30",
                lease_id=l1.lease_id,
                wait_ms=5000,
                require={"effect": "verified"},
            )
            assert op2.replayed is True
            assert op2.operation.operation_id == op1.operation.operation_id

            with pytest.raises(BhmsError) as key_conf:
                await alice.actions_invoke(
                    DEVICE_ID,
                    "set_tsa_force",
                    {"target_force_n": 15.0},
                    operation_key="idem-tsa-30",
                    lease_id=l1.lease_id,
                    wait_ms=5000,
                )
            assert key_conf.value.bhms_code in ("IDEMPOTENCY_CONFLICT", "CONFLICT", "KEY_CONFLICT")

            # 2e. Lease release & monotonic fence bump + stale lease/fence rejection
            rel = (await alice.leases_release(l1.lease_id)).lease
            assert rel.state == "released"

            with pytest.raises(BhmsError) as expired_err:
                await alice.actions_invoke(
                    DEVICE_ID,
                    "home",
                    {},
                    operation_key="stale-lease-home",
                    lease_id=l1.lease_id,
                    wait_ms=3000,
                )
            assert expired_err.value.bhms_code in ("LEASE_EXPIRED", "FENCE_STALE")

            l2 = (await bob.leases_acquire(ALL_RESOURCES, 10_000)).lease
            assert l2.fence > l1.fence

            # Explicit stale-fence (FENCED) rejection on System-1 RT channel using old fence l1.fence
            opened = await bob.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": DEVICE_ID, "channel": "joint_impedance", "leaseId": l2.lease_id},
            )
            cid = opened["channel"]["channelId"]
            try:
                with pytest.raises(BhmsError) as stale_fence:
                    await bob.request(
                        f"{REALTIME_EXT_ID}/channels/setpoint",
                        {
                            "channelId": cid,
                            "fence": l1.fence,
                            "sequence": 1,
                            "setpoint": {
                                "j1_deg": 0.0, "j2_deg": 45.0, "j3_deg": -90.0,
                                "j4_deg": 45.0, "j5_deg": 0.0, "j6_deg": 0.0, "force_limit_n": 10.0,
                            },
                        },
                    )
                assert stale_fence.value.bhms_code == "FENCED"
            finally:
                await bob.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})
                await bob.leases_release(l2.lease_id)
    finally:
        await srv.close()


# =============================================================================
# 3. ALL 112 REAL-WORLD DEVICES THROUGH REAL BHMS v0.4 + REAL MuJoCo 4.1.0
# =============================================================================

async def test_03_all_112_real_world_devices_live_mujoco_via_bhms(tmp_path, shared_sim_pool):
    """Execute ALL 112/112 real-world physical devices through real BHMS v0.4 actions/invoke
    (operate_device + run_cascaded_tool) backed by live MuJoCo 4.1.0 physics."""
    t_start = time.perf_counter()
    n_cells = min(8, os.cpu_count() or 4)

    # Spin up an N-cell BHMS v0.4 tendobrick-arm fleet sharing the real MuJoCo worker pool.
    # Every cell enforces full exclusive leases, requiresFresh, measured ctx.verify, and WAL journaling.
    cells: list[tuple[Any, Client, str]] = []
    for i in range(n_cells):
        srv, _plant, _rt, _frames = bas.build_tendobrick_server(
            name=f"tendobrick-cell-{i}",
            state_dir=tmp_path / f"cell_{i}",
            sim_executor=shared_sim_pool,
            camera_fps=2.0,
            safety_mode="workshop",
            light_curtain_interlock_ok=True,
        )
        await srv.start()
        client = await Client.from_transport(await connect_in_process(srv.rpc), timeout=120.0)
        lease = (await client.leases_acquire(ALL_RESOURCES, 300_000)).lease
        cells.append((srv, client, lease.lease_id))

    try:
        # LPT-first ordering so heavy RK4/TSA sims launch immediately across cells (~70s wall time!)
        def _weight(d: dz.DeviceSpec) -> int:
            if d.device_id in ("home_pet_bottle_cap", "sci_bench_psu_vernier_dial", "sci_microscope_fine_focus"):
                return 100
            if d.domain == "cascaded_tools":
                return 80
            if d.mechanism_type == "rotary_fine_optical":
                return 60
            return 10

        queue: asyncio.Queue[dz.DeviceSpec] = asyncio.Queue()
        for dev in sorted(dz.DEVICES, key=lambda d: -_weight(d)):
            queue.put_nowait(dev)

        outcomes: dict[str, dict[str, Any]] = {}

        async def _cell_worker(cell_idx: int) -> None:
            _srv, client, lease_id = cells[cell_idx]
            while True:
                try:
                    dev = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                action_name = "run_cascaded_tool" if dev.domain == "cascaded_tools" else "operate_device"
                res = await client.actions_invoke(
                    DEVICE_ID,
                    action_name,
                    {"device_id": dev.device_id},
                    operation_key=f"all112-{action_name}-{dev.device_id}",
                    lease_id=lease_id,
                    wait_ms=85_000,
                    require={"effect": "verified"},
                    timeout=110.0,
                )
                op = res.operation
                assert op.state == "completed", f"{dev.device_id} state={op.state} err={op.error}"
                assert op.effect == "verified", f"{dev.device_id} effect={op.effect}"
                payload = dict(op.result or {})
                assert payload["passed"] is True, f"{dev.device_id} passed=False"
                assert payload["target_reached"] is True, f"{dev.device_id} target_reached=False"
                assert payload["force_safe"] is True, f"{dev.device_id} force_safe=False"
                assert payload["torque_within_envelope"] is True, f"{dev.device_id} torque envelope failed"
                assert payload["kdock_swap_ok"] is True, f"{dev.device_id} kdock_swap_ok=False"
                assert payload["sim_steps"] > 0, f"{dev.device_id} ran 0 MuJoCo steps!"
                assert 0.1675 <= payload["kdock_rid_voltage_v"] <= 2.3860
                outcomes[dev.device_id] = {
                    "action": action_name,
                    "state": op.state,
                    "effect": op.effect,
                    **payload,
                }
                queue.task_done()

        await asyncio.gather(*(_cell_worker(i) for i in range(n_cells)))

        wall_s = time.perf_counter() - t_start
        assert len(outcomes) == 112
        assert set(outcomes.keys()) == set(dz.DEVICES_BY_ID.keys())

        # Domain & adapter completeness verification
        dom_counts = Counter(o["domain"] for o in outcomes.values())
        assert dict(dom_counts) == dz.EXPECTED_DOMAIN_COUNTS
        adp_counts = Counter(o["required_adapter"] for o in outcomes.values())
        assert set(adp_counts.keys()) == {"T1", "T2", "T3", "T4", "T5"}

        # Total genuine MuJoCo physics steps executed through BHMS
        total_steps = sum(o["sim_steps"] for o in outcomes.values())
        assert total_steps > 500_000

        # Flagship optical microscope sub-500 nm verification
        micro = outcomes["sci_microscope_fine_focus"]
        assert micro["optical_z_error_um"] is not None
        assert micro["optical_z_error_um"] < 0.50

        # Flagship hazardous cascaded nail gun recoil & settlement verification
        nail = outcomes["cas_nail_gun_into_machine_frame"]
        assert nail["action"] == "run_cascaded_tool"
        assert nail["cascaded_tool_tip_frame"] == "cascaded_tool_tip"
        assert nail["peak_arm_deflection_mm"] is not None and nail["peak_arm_deflection_mm"] < 8.0
        assert nail["arm_settling_time_ms"] is not None and nail["arm_settling_time_ms"] < 250.0

        print(
            f"\n[BHMS 112/112 VERIFIED] Passed: 112/112 | MuJoCo steps: {total_steps:,} | "
            f"Microscope err: {micro['optical_z_error_um']:.4f} um | "
            f"NailGun defl: {nail['peak_arm_deflection_mm']:.3f} mm / settle: {nail['arm_settling_time_ms']:.1f} ms | "
            f"Wall: {wall_s:.2f} s"
        )
    finally:
        for srv, client, lease_id in cells:
            try:
                await client.leases_release(lease_id)
            except Exception:
                pass
            await client.close()
            await srv.close()


# =============================================================================
# 4. MULTI-STEP BHMS BOUNDED PROGRAM (K-DOCK + MICROSCOPE + CASCADED NAIL GUN)
# =============================================================================

async def test_04_bhms_bounded_program_microscope_and_nail_gun(tmp_path, shared_sim_pool):
    srv, plant, _rt, frames = bas.build_tendobrick_server(
        state_dir=tmp_path,
        sim_executor=shared_sim_pool,
        safety_mode="workshop",
        light_curtain_interlock_ok=True,
    )
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc), timeout=120.0)
        try:
            lease = (await client.leases_acquire(ALL_RESOURCES, 120_000)).lease
            prog = {
                "bhmsProgram": "2026-12-15",
                "name": "tendobrick_microscope_and_nailgun",
                "description": "Swap to T2 for sub-0.5um microscope fine focus, then swap to T4 for cascaded nail gun drive.",
                "input": {"type": "object", "additionalProperties": False, "properties": {}},
                "maxDurationMs": 240_000,
                "steps": [
                    {
                        "kind": "invoke",
                        "deviceId": DEVICE_ID,
                        "action": "home",
                        "arguments": {},
                        "saveAs": "homed",
                    },
                    {
                        "kind": "invoke",
                        "deviceId": DEVICE_ID,
                        "action": "swap_tool",
                        "arguments": {"adapter_id": "T2"},
                        "saveAs": "t2_dock",
                    },
                    {
                        "kind": "invoke",
                        "deviceId": DEVICE_ID,
                        "action": "operate_device",
                        "arguments": {"device_id": "sci_microscope_fine_focus"},
                        "saveAs": "microscope",
                    },
                    {
                        "kind": "invoke",
                        "deviceId": DEVICE_ID,
                        "action": "swap_tool",
                        "arguments": {"adapter_id": "T4"},
                        "saveAs": "t4_dock",
                    },
                    {
                        "kind": "invoke",
                        "deviceId": DEVICE_ID,
                        "action": "run_cascaded_tool",
                        "arguments": {"device_id": "cas_nail_gun_into_machine_frame"},
                        "saveAs": "nailgun",
                    },
                ],
            }

            val = await client.programs_validate(prog)
            assert val["valid"] is True and val["issues"] == []

            run_res = await client.programs_run(
                program=prog,
                arguments={},
                operation_key="prog-micro-nail-001",
                lease_id=lease.lease_id,
                wait_ms=85_000,
                timeout=110.0,
            )
            pop = run_res.operation
            assert pop.state == "completed", f"program failed: {pop.error}"

            # Inspect child step operations
            children = await client.operations_list(parent_operation_id=pop.operation_id)
            by_action = {c.action: c for c in children.operations}
            assert len(children.operations) == 5
            assert all(c.state == "completed" and c.effect == "verified" for c in children.operations)
            assert by_action["operate_device"].result["optical_z_error_um"] < 0.50
            assert by_action["run_cascaded_tool"].result["passed"] is True
            assert plant.active_adapter == "T4"
            assert plant.active_cascaded_tool == "cas_nail_gun_into_machine_frame"

            # Verify cascaded_tool_tip frame is live in world coordinates
            tip_world = await client.request(
                f"{FRAMES_EXT_ID}/transform",
                {
                    "sourceFrame": "cascaded_tool_tip",
                    "targetFrame": "world",
                    "point": {"x": 0.0, "y": 0.0, "z": 0.0},
                    "unit": "mm",
                },
            )
            assert tip_world["frame"] == "world"
            assert math.isfinite(tip_world["point"]["x"])

            await client.leases_release(lease.lease_id)
        finally:
            await client.close()
    finally:
        await srv.close()


# =============================================================================
# 5. SYSTEM-1 250 Hz REALTIME LOOP, VLA CHUNK, CBF CLAMP & 150 ms DEADMAN
# =============================================================================

async def test_05_realtime_250hz_cbf_vla_chunk_and_deadman(tmp_path, shared_sim_pool):
    srv, plant, _rt, _frames = bas.build_tendobrick_server(
        state_dir=tmp_path,
        sim_executor=shared_sim_pool,
        pre_arm_duration_ms=80,
        pre_arm_min_frames=5,
        deadman_ms=150,
        rate_hz=250.0,
    )
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc))
        try:
            lease = (await client.leases_acquire([DEVICE_ID, f"{DEVICE_ID}/arm"], 20_000)).lease
            opened = await client.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": DEVICE_ID, "channel": "joint_impedance", "leaseId": lease.lease_id},
            )
            ch = opened["channel"]
            cid = ch["channelId"]
            assert ch["state"] == "pre_arm"
            assert ch["rateHz"] == 250.0
            assert ch["deadmanMs"] == 150

            # 5a. Warmup stream (>= 5 frames over >= 80 ms) -> armed
            safe_sp = {
                "j1_deg": 0.0, "j2_deg": 45.0, "j3_deg": -90.0,
                "j4_deg": 45.0, "j5_deg": 0.0, "j6_deg": 0.0, "force_limit_n": 15.0,
            }
            seq = 0
            armed = False
            for _ in range(12):
                seq += 1
                ack = await client.request(
                    f"{REALTIME_EXT_ID}/channels/setpoint",
                    {"channelId": cid, "fence": lease.fence, "sequence": seq, "setpoint": safe_sp},
                )
                if ack["state"] == "armed":
                    armed = True
                    break
                await asyncio.sleep(0.015)
            assert armed, "RT channel failed to promote from pre_arm to armed"

            # 5b. CBF deterministic clamping on out-of-envelope angle + excessive force
            seq += 1
            clamped_ack = await client.request(
                f"{REALTIME_EXT_ID}/channels/setpoint",
                {
                    "channelId": cid,
                    "fence": lease.fence,
                    "sequence": seq,
                    "setpoint": {
                        "j1_deg": 10.0, "j2_deg": 145.0, "j3_deg": -140.0,
                        "j4_deg": 45.0, "j5_deg": 0.0, "j6_deg": 0.0, "force_limit_n": 95.0,
                    },
                },
            )
            assert clamped_ack["applied"] is True
            assert clamped_ack["clamped"] is True
            eff = clamped_ack["effectiveSetpoint"]
            assert eff["j2_deg"] <= 110.0
            assert eff["j3_deg"] >= -110.0
            assert eff["force_limit_n"] <= 50.0

            # 5c. 16-step VLA action chunk playback at 250 Hz
            vla_chunk = [
                {
                    "j1_deg": round(float(k) * 0.5, 2),
                    "j2_deg": 45.0,
                    "j3_deg": -90.0,
                    "j4_deg": 45.0,
                    "j5_deg": 0.0,
                    "j6_deg": round(float(k) * 1.0, 2),
                    "force_limit_n": 12.0,
                }
                for k in range(1, 17)
            ]
            seq += 1
            chunk_ack = await client.request(
                f"{REALTIME_EXT_ID}/channels/setpoint",
                {
                    "channelId": cid,
                    "fence": lease.fence,
                    "sequence": seq,
                    "chunk": vla_chunk,
                    "chunkHz": 250.0,
                },
            )
            assert chunk_ack["applied"] is True
            assert chunk_ack["bufferedSteps"] >= 1
            await asyncio.sleep(0.08)
            stats_mid = (await client.request(f"{REALTIME_EXT_ID}/channels/stats", {"channelId": cid}))["stats"]
            assert stats_mid["appliedFrames"] >= 10
            assert plant.arm_mode == "RT_IMPEDANCE"

            # 5d. Deadman watchdog (stall > 150 ms -> HOLD_WORM_LOCK 0 W passive hold)
            await asyncio.sleep(0.26)
            assert plant.arm_mode == "HOLD_WORM_LOCK"
            assert plant.bus_current_a == 0.0
            assert plant.passive_sag_mm <= 0.50
            assert plant.failsafe_count >= 1
            assert "deadman" in plant.last_failsafe_reason.lower()

            seq += 1
            with pytest.raises(BhmsError) as fs_err:
                await client.request(
                    f"{REALTIME_EXT_ID}/channels/setpoint",
                    {"channelId": cid, "fence": lease.fence, "sequence": seq, "setpoint": safe_sp},
                )
            assert fs_err.value.bhms_code == "PRECONDITION_FAILED"

            # 5e. Clean recovery: close failed channel & re-open cleanly
            await client.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})
            reopened = await client.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": DEVICE_ID, "channel": "joint_impedance", "leaseId": lease.lease_id},
            )
            cid2 = reopened["channel"]["channelId"]
            assert reopened["channel"]["state"] == "pre_arm"
            await client.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid2})
            await client.leases_release(lease.lease_id)
        finally:
            await client.close()
    finally:
        await srv.close()


# =============================================================================
# 6. DYNAMIC 6-DOF SPATIAL FRAMES ACROSS K-DOCK SWAPS (T1 -> T2 -> T4) & TOOL TIP
# =============================================================================

async def test_06_dynamic_6dof_frames_across_kdock_swaps_and_cascaded_tool(tmp_path, shared_sim_pool):
    srv, plant, _rt, _frames = bas.build_tendobrick_server(
        state_dir=tmp_path,
        sim_executor=shared_sim_pool,
        safety_mode="workshop",
        light_curtain_interlock_ok=True,
    )
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc), timeout=120.0)
        try:
            flist = await client.request(f"{FRAMES_EXT_ID}/frames/list", {})
            expected_frames = {
                "world", "base_pedestal", "carousel_j1", "shoulder_j2",
                "elbow_j3", "wrist_j45", "kdock_flange", "active_tool_tcp", "cascaded_tool_tip",
            }
            assert expected_frames.issubset(set(flist["frames"]))

            lease = (await client.leases_acquire(ALL_RESOURCES, 120_000)).lease

            # Verify exact K-DOCK flange -> active_tool_tcp dynamic offset across T1 -> T2 -> T4
            expected_offsets_mm = {"T1": 45.0, "T2": 10.0, "T4": 25.0}
            for adp, exp_mm in expected_offsets_mm.items():
                sw = await client.actions_invoke(
                    DEVICE_ID,
                    "swap_tool",
                    {"adapter_id": adp},
                    operation_key=f"frame-swap-{adp}",
                    lease_id=lease.lease_id,
                    wait_ms=20_000,
                    require={"effect": "verified"},
                )
                assert sw.operation.state == "completed"
                assert sw.operation.effect == "verified"
                assert sw.operation.result["maxwell_contacts"] == 6
                assert 0.1675 <= sw.operation.result["kdock_rid_v"] <= 2.3860

                tf_flange = await client.request(
                    f"{FRAMES_EXT_ID}/transform",
                    {
                        "sourceFrame": "active_tool_tcp",
                        "targetFrame": "kdock_flange",
                        "point": {"x": 0.0, "y": 0.0, "z": 0.0},
                        "unit": "mm",
                    },
                )
                assert tf_flange["point"]["x"] == pytest.approx(exp_mm, abs=1e-3)

                # Also verify world -> active_tool_tcp matches measured tcp_pose_mm
                tf_world = await client.request(
                    f"{FRAMES_EXT_ID}/transform",
                    {
                        "sourceFrame": "active_tool_tcp",
                        "targetFrame": "world",
                        "point": {"x": 0.0, "y": 0.0, "z": 0.0},
                        "unit": "mm",
                    },
                )
                pose_obs = (await client.properties_read(DEVICE_ID, "tcp_pose_mm", fresh=True)).observation.value
                assert tf_world["point"]["x"] == pytest.approx(pose_obs["x"], abs=0.02)
                assert tf_world["point"]["y"] == pytest.approx(pose_obs["y"], abs=0.02)
                assert tf_world["point"]["z"] == pytest.approx(pose_obs["z"], abs=0.02)

            # Before cascaded tool: cascaded_tool_tip coincides with active_tool_tcp
            tip_before = await client.request(
                f"{FRAMES_EXT_ID}/transform",
                {
                    "sourceFrame": "cascaded_tool_tip",
                    "targetFrame": "active_tool_tcp",
                    "point": {"x": 0.0, "y": 0.0, "z": 0.0},
                    "unit": "mm",
                },
            )
            assert tip_before["point"]["x"] == pytest.approx(0.0, abs=1e-3)

            # Execute cascaded tool and confirm dynamic cascaded_tool_tip offset (145, 0, -25) mm
            cas_res = await client.actions_invoke(
                DEVICE_ID,
                "run_cascaded_tool",
                {"device_id": "cas_nail_gun_into_machine_frame"},
                operation_key="frame-cas-nailgun",
                lease_id=lease.lease_id,
                wait_ms=60_000,
                require={"effect": "verified"},
            )
            assert cas_res.operation.state == "completed" and cas_res.operation.effect == "verified"

            tip_after = await client.request(
                f"{FRAMES_EXT_ID}/transform_pose",
                {
                    "sourceFrame": "cascaded_tool_tip",
                    "targetFrame": "active_tool_tcp",
                    "pose": {"position": {"x": 0.0, "y": 0.0, "z": 0.0}, "orientation": [0.0, 0.0, 0.0, 1.0]},
                    "unit": "mm",
                },
            )
            pos = tip_after["pose"]["position"]
            assert pos["x"] == pytest.approx(145.0, abs=1e-3)
            assert pos["y"] == pytest.approx(0.0, abs=1e-3)
            assert pos["z"] == pytest.approx(-25.0, abs=1e-3)

            await client.leases_release(lease.lease_id)
        finally:
            await client.close()
    finally:
        await srv.close()


# =============================================================================
# 7. WRIST CAMERA STREAM (streams/open + streams/pull -> VALID JPEG BYTES)
# =============================================================================

async def test_07_wrist_camera_jpeg_stream(tmp_path, shared_sim_pool):
    srv, _plant, _rt, _frames = bas.build_tendobrick_server(
        state_dir=tmp_path,
        sim_executor=shared_sim_pool,
        camera_fps=15.0,
    )
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc))
        try:
            # 7a. inline-base64 delivery
            opened = _as_dict(await client.streams_open(
                DEVICE_ID, "wrist_camera", delivery="inline-base64", max_buffered=8, drop_policy="drop-oldest",
            ))
            sid = opened["stream"]["streamId"]
            frames_got: list[dict[str, Any]] = []
            for _ in range(5):
                pulled = _as_dict(await client.streams_pull(sid, max_frames=4, timeout_ms=1000))
                frames_got.extend(pulled.get("frames", []))
                if len(frames_got) >= 2:
                    break
            await client.streams_close(sid)

            assert len(frames_got) >= 2
            fr0 = frames_got[0]
            raw = base64.b64decode(fr0["dataBase64"])
            assert raw[:2] == b"\xff\xd8" and raw[-2:] == b"\xff\xd9", "Invalid JPEG SOI/EOI markers"
            im = Image.open(io.BytesIO(raw))
            assert im.format == "JPEG"
            assert im.size == (320, 240)
            meta = fr0.get("metadata") or {}
            assert "clockDomain" in meta and "monotonicNs" in meta and "activeAdapter" in meta

            # 7b. blob-ref delivery + SHA-256 digest verification
            opened_b = _as_dict(await client.streams_open(
                DEVICE_ID, "wrist_camera", delivery="blob-ref", max_buffered=8, drop_policy="drop-oldest",
            ))
            sid_b = opened_b["stream"]["streamId"]
            pulled_b = _as_dict(await client.streams_pull(sid_b, max_frames=2, timeout_ms=1500))
            await client.streams_close(sid_b)
            assert pulled_b["frames"]
            fb = pulled_b["frames"][0]
            blob = _as_dict(await client.blobs_read(fb["blobId"]))
            raw_b = base64.b64decode(blob["dataBase64"])
            assert raw_b[:2] == b"\xff\xd8" and raw_b[-2:] == b"\xff\xd9"
            assert "sha256:" + hashlib.sha256(raw_b).hexdigest() == fb["digest"]
        finally:
            await client.close()
    finally:
        await srv.close()


# =============================================================================
# 8. IEC 60204-1 STOP CAT-0 EMERGENCY STOP & POST-STOP REARM LOCKOUT
# =============================================================================

async def test_08_iec_cat0_emergency_stop_and_rearm_lockout(tmp_path, shared_sim_pool):
    srv, plant, _rt, _frames = bas.build_tendobrick_server(
        state_dir=tmp_path,
        sim_executor=shared_sim_pool,
    )
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc))
        try:
            lease = (await client.leases_acquire(ALL_RESOURCES, 15_000)).lease

            # Pre-stop baseline
            pre = _as_dict(await client.properties_read_batch(
                DEVICE_ID, ["vm_motor_v", "stop_latched", "arm_mode"], fresh=True
            ))["observations"]
            assert pre["vm_motor_v"]["value"] == pytest.approx(11.8, abs=0.1)
            assert pre["stop_latched"]["value"] is False

            # Trigger IEC Cat-0 Emergency Stop
            st = await client.stop("iec-cat0-emergency-test", device_ids=[DEVICE_ID], wait_ms=1000)
            assert st.stops[0].device_id == DEVICE_ID
            assert st.stops[0].outcome == "confirmed"

            # Verify Cat-0 power cut, 0 W passive worm hold, and stop_latched == True
            post = _as_dict(await client.properties_read_batch(
                DEVICE_ID, ["vm_motor_v", "stop_latched", "arm_mode", "bus_current_a", "passive_sag_mm"], fresh=True
            ))["observations"]
            assert post["vm_motor_v"]["value"] == 0.0
            assert post["stop_latched"]["value"] is True
            assert post["arm_mode"]["value"] == "ESTOPPED"
            assert post["bus_current_a"]["value"] == 0.0
            assert post["passive_sag_mm"]["value"] <= 0.50

            # Acquire a new lease (old lease was revoked by stop) and verify motion is STILL rejected while latched!
            lease2 = (await client.leases_acquire(ALL_RESOURCES, 15_000)).lease
            with pytest.raises(BhmsError) as locked_act:
                await client.actions_invoke(
                    DEVICE_ID, "home", {}, operation_key="blocked-while-latched", lease_id=lease2.lease_id, wait_ms=3000
                )
            assert locked_act.value.bhms_code == "PRECONDITION_FAILED"

            with pytest.raises(BhmsError) as locked_rt:
                await client.request(
                    f"{REALTIME_EXT_ID}/channels/open",
                    {"deviceId": DEVICE_ID, "channel": "joint_impedance", "leaseId": lease2.lease_id},
                )
            assert locked_rt.value.bhms_code == "PRECONDITION_FAILED"

            # rearm(confirm_safe=False) must fail cleanly without unlatching (passing active lease2)
            bad_rearm = await client.actions_invoke(
                DEVICE_ID,
                "rearm",
                {"confirm_safe": False},
                operation_key="bad-rearm",
                lease_id=lease2.lease_id,
                wait_ms=2000,
            )
            assert bad_rearm.operation.state == "failed"
            assert bad_rearm.operation.effect == "none"
            assert bad_rearm.operation.error is not None
            assert bad_rearm.operation.error.bhms_code == "PRECONDITION_FAILED"
            assert plant.vm_motor_v == 0.0

            # Explicit rearm(confirm_safe=True) restores VM_MOTOR and clears lockout
            rearm_res = await client.actions_invoke(
                DEVICE_ID,
                "rearm",
                {"confirm_safe": True},
                operation_key="good-rearm",
                lease_id=lease2.lease_id,
                wait_ms=3000,
                require={"effect": "verified"},
            )
            assert rearm_res.operation.state == "completed"
            assert rearm_res.operation.effect == "verified"
            assert rearm_res.operation.result == {"rearmed": True, "stop_latched": False, "vm_motor_v": 11.8}

            # Subsequent home() succeeds cleanly with verified measured evidence
            home_res = await client.actions_invoke(
                DEVICE_ID,
                "home",
                {},
                operation_key="post-rearm-home",
                lease_id=lease2.lease_id,
                wait_ms=10_000,
                require={"effect": "verified"},
            )
            assert home_res.operation.state == "completed"
            assert home_res.operation.effect == "verified"
            await client.leases_release(lease2.lease_id)
        finally:
            await client.close()
    finally:
        await srv.close()


# =============================================================================
# 9. v1.4.0 ISO/TS 15066 COLLABORATIVE VS GUARDED WORKSHOP SAFETY MODE GUARDS
# =============================================================================

async def test_09_iso15066_safety_mode_guards(tmp_path, shared_sim_pool):
    srv, plant, _rt, _frames = bas.build_tendobrick_server(
        state_dir=tmp_path,
        sim_executor=shared_sim_pool,
    )
    await srv.start()
    try:
        client = await Client.from_transport(await connect_in_process(srv.rpc))
        try:
            # 9a. Safe collaborative default at boot
            obs = _as_dict(await client.properties_read_batch(
                DEVICE_ID, ["safety_mode", "light_curtain_interlock_ok"], fresh=True
            ))["observations"]
            assert obs["safety_mode"]["value"] == "collaborative"
            assert obs["light_curtain_interlock_ok"]["value"] is False

            lease = (await client.leases_acquire(ALL_RESOURCES, 30_000)).lease

            # 9b. TSA <= 15.0 N succeeds in collaborative mode
            ok15 = await client.actions_invoke(
                DEVICE_ID,
                "set_tsa_force",
                {"target_force_n": 15.0},
                operation_key="iso-tsa-15n",
                lease_id=lease.lease_id,
                wait_ms=5000,
                require={"effect": "verified"},
            )
            assert ok15.operation.state == "completed" and ok15.operation.effect == "verified"
            assert plant.tsa_force_n == pytest.approx(15.0, abs=0.1)

            # 9c. TSA > 15.0 N & run_cascaded_tool blocked cleanly with PRECONDITION_FAILED / effect=none
            bad_tsa = await client.actions_invoke(
                DEVICE_ID,
                "set_tsa_force",
                {"target_force_n": 25.0},
                operation_key="iso-tsa-25n-blocked",
                lease_id=lease.lease_id,
                wait_ms=5000,
            )
            assert bad_tsa.operation.state == "failed"
            assert bad_tsa.operation.effect == "none"
            assert bad_tsa.operation.error is not None
            assert bad_tsa.operation.error.bhms_code == "PRECONDITION_FAILED"

            bad_cas = await client.actions_invoke(
                DEVICE_ID,
                "run_cascaded_tool",
                {"device_id": "cas_nail_gun_into_machine_frame"},
                operation_key="iso-cas-blocked",
                lease_id=lease.lease_id,
                wait_ms=5000,
            )
            assert bad_cas.operation.state == "failed"
            assert bad_cas.operation.effect == "none"
            assert bad_cas.operation.error is not None
            assert bad_cas.operation.error.bhms_code == "PRECONDITION_FAILED"

            # 9d. Workshop mode refused without interlock_confirmed=True
            bad_mode = await client.actions_invoke(
                DEVICE_ID,
                "set_safety_mode",
                {"mode": "workshop", "interlock_confirmed": False},
                operation_key="iso-workshop-no-interlock",
                lease_id=lease.lease_id,
                wait_ms=2000,
            )
            assert bad_mode.operation.state == "failed"
            assert bad_mode.operation.effect == "none"
            assert bad_mode.operation.error is not None
            assert bad_mode.operation.error.bhms_code == "PRECONDITION_FAILED"
            assert plant.safety_mode == "collaborative"

            # 9e. CBF clamps RT force_limit_n to <= 15.0 N in collaborative mode
            opened = await client.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": DEVICE_ID, "channel": "joint_impedance", "leaseId": lease.lease_id},
            )
            cid = opened["channel"]["channelId"]
            try:
                # Warmup (>= 5 frames over >= 80 ms) -> armed
                seq = 0
                warm_sp = {
                    "j1_deg": 0.0, "j2_deg": 45.0, "j3_deg": -90.0,
                    "j4_deg": 45.0, "j5_deg": 0.0, "j6_deg": 0.0, "force_limit_n": 10.0,
                }
                for _ in range(12):
                    seq += 1
                    w_ack = await client.request(
                        f"{REALTIME_EXT_ID}/channels/setpoint",
                        {"channelId": cid, "fence": lease.fence, "sequence": seq, "setpoint": warm_sp},
                    )
                    if w_ack["state"] == "armed":
                        break
                    await asyncio.sleep(0.015)

                seq += 1
                sp_ack = await client.request(
                    f"{REALTIME_EXT_ID}/channels/setpoint",
                    {
                        "channelId": cid,
                        "fence": lease.fence,
                        "sequence": seq,
                        "setpoint": {
                            "j1_deg": 0.0, "j2_deg": 45.0, "j3_deg": -90.0,
                            "j4_deg": 45.0, "j5_deg": 0.0, "j6_deg": 0.0, "force_limit_n": 40.0,
                        },
                    },
                )
                assert sp_ack["applied"] is True
                assert sp_ack["clamped"] is True
                assert sp_ack["effectiveSetpoint"]["force_limit_n"] <= 15.0
            finally:
                await client.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})

            # 9f. Explicit workshop unlock with light-curtain interlock enables 35 N TSA
            ok_ws = await client.actions_invoke(
                DEVICE_ID,
                "set_safety_mode",
                {"mode": "workshop", "interlock_confirmed": True},
                operation_key="iso-workshop-ok",
                lease_id=lease.lease_id,
                wait_ms=2000,
                require={"effect": "verified"},
            )
            assert ok_ws.operation.state == "completed" and ok_ws.operation.effect == "verified"
            assert ok_ws.operation.result["tsa_force_limit_n"] == 50.0
            assert ok_ws.operation.result["tcp_speed_limit_m_s"] == 0.65

            ok35 = await client.actions_invoke(
                DEVICE_ID,
                "set_tsa_force",
                {"target_force_n": 35.0},
                operation_key="iso-tsa-35n-ws",
                lease_id=lease.lease_id,
                wait_ms=5000,
                require={"effect": "verified"},
            )
            assert ok35.operation.state == "completed" and ok35.operation.effect == "verified"
            assert plant.tsa_force_n == pytest.approx(35.0, abs=0.1)

            # 9g. Returning to collaborative immediately clamps active TSA <= 15.0 N
            back_col = await client.actions_invoke(
                DEVICE_ID,
                "set_safety_mode",
                {"mode": "collaborative", "interlock_confirmed": False},
                operation_key="iso-back-collab",
                lease_id=lease.lease_id,
                wait_ms=2000,
                require={"effect": "verified"},
            )
            assert back_col.operation.state == "completed" and back_col.operation.effect == "verified"
            assert plant.safety_mode == "collaborative"
            assert plant.tsa_force_n <= 15.0

            await client.leases_release(lease.lease_id)
        finally:
            await client.close()
    finally:
        await srv.close()
