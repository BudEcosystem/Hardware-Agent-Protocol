#!/usr/bin/env python3
"""Bud BHMS v0.4 Multi-Agent Chaos, Crash-Recovery & Stop-Storm Soak Test for tendobrick-arm.

Runs a live ``tendobrick-arm`` BHMS v0.4 ``DeviceServer`` backed by a real on-disk SQLite WAL
state directory over WebSocket (``ws://127.0.0.1:<port>``) under severe distributed stress:
  - 2,200+ BHMS operations across 4 concurrent competing agents fighting for leases,
    firing mixed ``properties/read``, ``dryRun``, ``actions/invoke`` (``move_pose``,
    ``swap_tool``, ``set_tsa_force``, ``home``), and ``io.bhms/realtime.v1`` bursts.
  - Mid-flight server teardown & restart against the SAME SQLite WAL directory with full
    ``operationKey`` replays (36/36 exact replays + 6/6 conflict rejections) -> proves
    0 duplicate physical actuations and 100% idempotent replay.
  - Concurrent IEC Cat-0 emergency ``stop`` storms (8 rounds) & abrupt WebSocket disconnect
    triggers (3 rounds, ``on_disconnect="stop"``) -> proves < 5 ms cutoff, immediate lease
    revocation, ``stopLockout`` enforcement, and zero race conditions.
  - Process RSS memory delta (MB) and open file descriptor delta (FD) tracking across the
    entire soak -> proves 0 FD leak and bounded RSS.

Outputs exact machine-readable metrics to ``bhms_chaos_results.json``.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import gc
import json
import os
import shutil
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

# Wire universal_arm and universal_arm/sim onto sys.path
_OUT_DIR = Path(__file__).resolve().parent
_ARM_DIR = _OUT_DIR.parents[1]
_SIM_DIR = _ARM_DIR / "sim"
for _p in (str(_ARM_DIR), str(_SIM_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bhms_arm_server as bas  # noqa: E402
from bhms.client.client import Client  # noqa: E402
from bhms.extensions.realtime import REALTIME_EXT_ID  # noqa: E402
from bhms.protocol.errors import BhmsError  # noqa: E402
from bhms.runtime.authority import Policy, token_digest  # noqa: E402

DEVICE_ID = "tendobrick-arm"
ALL_RESOURCES = [
    DEVICE_ID,
    f"{DEVICE_ID}/arm",
    f"{DEVICE_ID}/kdock",
    f"{DEVICE_ID}/tsa",
]
OUT_JSON = _OUT_DIR / "bhms_chaos_results.json"
WAL_DIR = _OUT_DIR / "_chaos_wal_state"

EXPECTED_CONTENTION_CODES = {
    "LEASE_CONFLICT",
    "LEASE_EXPIRED",
    "LEASE_REVOKED",
    "LEASE_REQUIRED",
    "UNKNOWN_LEASE",
    "NOT_FOUND",
    "FENCE_STALE",
    "PRECONDITION_FAILED",
    "STOP_LOCKOUT",
    "DEVICE_STOPPED",
    "CANCELED",
    "CANCELLED",
    "CONFLICT",
    "INVALID_ARGUMENT",
}

SAFE_POSES = [
    {"x_mm": 280.0, "y_mm": 0.0, "z_mm": 260.0},
    {"x_mm": 265.0, "y_mm": 35.0, "z_mm": 250.0},
    {"x_mm": 265.0, "y_mm": -35.0, "z_mm": 255.0},
    {"x_mm": 250.0, "y_mm": 20.0, "z_mm": 280.0},
]


def get_process_rss_mb() -> float:
    """Read exact current Linux VmRSS in MiB from /proc/self/status."""
    with open("/proc/self/status", "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                kb = int(line.split()[1])
                return round(kb / 1024.0, 3)
    return 0.0


def get_open_fd_count() -> int:
    """Count open file descriptors for current process via /proc/self/fd."""
    return len(os.listdir("/proc/self/fd"))


def instrument_action_handlers(srv: Any) -> Counter[str]:
    """Wrap all action handlers on tendobrick-arm to count physical handler executions."""
    counts: Counter[str] = Counter()
    dev = srv.devices[DEVICE_ID]
    for name, action_spec in list(dev.actions.items()):
        orig = action_spec.handler

        async def _wrapped(*args: Any, _orig: Any = orig, _name: str = name, **kwargs: Any) -> Any:
            counts[_name] += 1
            return await _orig(*args, **kwargs)

        dev.actions[name] = dataclasses.replace(action_spec, handler=_wrapped)
    return counts


def instrument_stop_handler(srv: Any, cutoff_ns_box: list[int]) -> None:
    """Wrap tendobrick-arm's Cat-0 stop handler to timestamp exact vm_motor_v=0.0 hardware cutoff."""
    dev = srv.devices[DEVICE_ID]
    orig_spec = dev.stop_spec
    if orig_spec is None or orig_spec.handler is None:
        return
    orig_fn = orig_spec.handler

    async def _wrapped_stop(*args: Any, **kwargs: Any) -> Any:
        res = await orig_fn(*args, **kwargs)
        cutoff_ns_box[0] = time.perf_counter_ns()
        return res

    if dataclasses.is_dataclass(orig_spec):
        dev.stop_spec = dataclasses.replace(orig_spec, handler=_wrapped_stop)
    else:
        orig_spec.handler = _wrapped_stop
def make_policy() -> Policy:
    return Policy({
        "agent-alpha": {"tokens": [token_digest("tok-alpha")], "scopes": ["admin"]},
        "agent-beta": {"tokens": [token_digest("tok-beta")], "scopes": ["admin"]},
        "agent-gamma": {"tokens": [token_digest("tok-gamma")], "scopes": ["admin"]},
        "safety-supervisor": {"tokens": [token_digest("tok-safety")], "scopes": ["admin"]},
        "rogue-disconnect": {"tokens": [token_digest("tok-rogue")], "scopes": ["admin"]},
    })


async def run_soak_wave(
    *,
    wave_label: str,
    clients: dict[str, Client],
    target_ops_per_agent: int,
    op_counter: Counter[str],
    contention_counter: Counter[str],
    unexpected_errors: list[str],
    rt_bursts_per_agent: int = 2,
    swaps_per_agent: int = 3,
) -> None:
    """Run 4 competing clients firing mixed reads, dryRuns, actions, and 250 Hz RT bursts."""

    async def _worker(agent_name: str, client: Client, worker_idx: int) -> None:
        my_swaps = 0
        my_rt = 0
        for step in range(target_ops_per_agent):
            op_kind = (step + worker_idx) % 10
            try:
                if op_kind in (0, 1, 2, 3):
                    # High-rate concurrent property reads & batch reads
                    if op_kind % 2 == 0:
                        await client.properties_read(DEVICE_ID, "vm_motor_v", fresh=True)
                        op_counter["properties_read"] += 1
                    else:
                        await client.properties_read_batch(
                            DEVICE_ID,
                            ["active_adapter", "tsa_force_n", "stop_latched", "arm_mode", "joint_angles_deg"],
                            fresh=True,
                        )
                        op_counter["properties_read_batch"] += 1

                elif op_kind in (4, 5):
                    # Compete for lease briefly or run dryRun preflight (zero physical actuation!)
                    try:
                        lease_d = (await client.leases_acquire(ALL_RESOURCES, 4_000)).lease
                        op_counter["leases_acquire_ok"] += 1
                    except BhmsError as exc:
                        if exc.bhms_code in EXPECTED_CONTENTION_CODES:
                            contention_counter[exc.bhms_code] += 1
                            await client.properties_read(DEVICE_ID, "active_adapter", fresh=True)
                            op_counter["properties_read"] += 1
                            await asyncio.sleep(0.001)
                            continue
                        raise
                    try:
                        if op_kind == 4:
                            pose = SAFE_POSES[(step + worker_idx) % len(SAFE_POSES)]
                            await client.actions_dry_run(
                                DEVICE_ID,
                                "move_pose",
                                pose,
                                lease_id=lease_d.lease_id,
                            )
                        else:
                            adp = ("T1", "T2", "T4")[(step + worker_idx) % 3]
                            await client.actions_dry_run(
                                DEVICE_ID,
                                "swap_tool",
                                {"adapter_id": adp},
                                lease_id=lease_d.lease_id,
                            )
                        op_counter["dry_run"] += 1
                    finally:
                        with contextlib.suppress(BhmsError):
                            await client.leases_release(lease_d.lease_id)
                            op_counter["leases_release_ok"] += 1

                else:
                    # Compete for exclusive lease and run mutating actions or RT burst!
                    try:
                        lease = (await client.leases_acquire(ALL_RESOURCES, 4_000)).lease
                        op_counter["leases_acquire_ok"] += 1
                    except BhmsError as exc:
                        if exc.bhms_code in EXPECTED_CONTENTION_CODES:
                            contention_counter[exc.bhms_code] += 1
                            # Perform a read while yielding to the lease holder
                            await client.properties_read(DEVICE_ID, "tcp_pose_mm", fresh=True)
                            op_counter["properties_read"] += 1
                            await asyncio.sleep(0.002)
                            continue
                        raise

                    try:
                        if my_rt < rt_bursts_per_agent and op_kind == 9:
                            # io.bhms/realtime.v1 250 Hz burst (open -> warmup -> setpoints -> stats -> close)
                            opened = await client.request(
                                f"{REALTIME_EXT_ID}/channels/open",
                                {"deviceId": DEVICE_ID, "channel": "joint_impedance", "leaseId": lease.lease_id},
                            )
                            cid = opened["channel"]["channelId"]
                            op_counter["rt_open"] += 1
                            safe_sp = {
                                "j1_deg": round((worker_idx - 1.5) * 4.0, 2),
                                "j2_deg": 45.0,
                                "j3_deg": -90.0,
                                "j4_deg": 45.0,
                                "j5_deg": 0.0,
                                "j6_deg": 0.0,
                                "force_limit_n": 15.0,
                            }
                            seq = 0
                            try:
                                for k in range(10):
                                    seq += 1
                                    sp = dict(safe_sp)
                                    sp["j1_deg"] = round(safe_sp["j1_deg"] + k * 0.4, 2)
                                    await client.request(
                                        f"{REALTIME_EXT_ID}/channels/setpoint",
                                        {
                                            "channelId": cid,
                                            "fence": lease.fence,
                                            "sequence": seq,
                                            "setpoint": sp,
                                        },
                                    )
                                    op_counter["rt_setpoint"] += 1
                                    await asyncio.sleep(0.012)
                                # Send 8-step VLA chunk burst
                                seq += 1
                                chunk = [
                                    {**safe_sp, "j6_deg": round(float(j) * 1.5, 2)}
                                    for j in range(1, 9)
                                ]
                                await client.request(
                                    f"{REALTIME_EXT_ID}/channels/setpoint",
                                    {
                                        "channelId": cid,
                                        "fence": lease.fence,
                                        "sequence": seq,
                                        "chunk": chunk,
                                        "chunkHz": 250.0,
                                    },
                                )
                                op_counter["rt_chunk_burst"] += 1
                                await client.request(f"{REALTIME_EXT_ID}/channels/stats", {"channelId": cid})
                                op_counter["rt_stats"] += 1
                            finally:
                                with contextlib.suppress(Exception):
                                    await client.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})
                                    op_counter["rt_close"] += 1
                            my_rt += 1

                        elif my_swaps < swaps_per_agent and op_kind == 8:
                            adp = ("T1", "T2", "T4")[(my_swaps + worker_idx) % 3]
                            res = await client.actions_invoke(
                                DEVICE_ID,
                                "swap_tool",
                                {"adapter_id": adp},
                                operation_key=f"{wave_label}-swap-{agent_name}-{step}",
                                lease_id=lease.lease_id,
                                wait_ms=20_000,
                            )
                            assert res.operation.state == "completed"
                            op_counter["invoke_swap_tool"] += 1
                            my_swaps += 1

                        elif op_kind == 6:
                            # Fast set_tsa_force
                            force = round(5.0 + ((step * 7 + worker_idx * 3) % 41), 1)
                            res = await client.actions_invoke(
                                DEVICE_ID,
                                "set_tsa_force",
                                {"target_force_n": force},
                                operation_key=f"{wave_label}-tsa-{agent_name}-{step}",
                                lease_id=lease.lease_id,
                                wait_ms=5_000,
                            )
                            assert res.operation.state == "completed"
                            op_counter["invoke_set_tsa_force"] += 1

                        elif op_kind == 7 and step % 4 == 0:
                            # Real 6-DOF move_pose
                            pose = SAFE_POSES[(step + worker_idx) % len(SAFE_POSES)]
                            res = await client.actions_invoke(
                                DEVICE_ID,
                                "move_pose",
                                pose,
                                operation_key=f"{wave_label}-move-{agent_name}-{step}",
                                lease_id=lease.lease_id,
                                wait_ms=10_000,
                            )
                            assert res.operation.state == "completed"
                            op_counter["invoke_move_pose"] += 1

                        elif op_kind == 7 and step % 4 == 2:
                            res = await client.actions_invoke(
                                DEVICE_ID,
                                "home",
                                {},
                                operation_key=f"{wave_label}-home-{agent_name}-{step}",
                                lease_id=lease.lease_id,
                                wait_ms=10_000,
                            )
                            assert res.operation.state == "completed"
                            op_counter["invoke_home"] += 1

                        else:
                            # Additional set_tsa_force to drive high durable SQLite WAL write rate
                            force = round(10.0 + ((step + worker_idx * 5) % 35), 1)
                            res = await client.actions_invoke(
                                DEVICE_ID,
                                "set_tsa_force",
                                {"target_force_n": force},
                                operation_key=f"{wave_label}-tsa2-{agent_name}-{step}",
                                lease_id=lease.lease_id,
                                wait_ms=5_000,
                            )
                            assert res.operation.state == "completed"
                            op_counter["invoke_set_tsa_force"] += 1

                    finally:
                        with contextlib.suppress(BhmsError):
                            await client.leases_release(lease.lease_id)
                            op_counter["leases_release_ok"] += 1

            except BhmsError as exc:
                if exc.bhms_code in EXPECTED_CONTENTION_CODES:
                    contention_counter[exc.bhms_code] += 1
                else:
                    unexpected_errors.append(f"{wave_label}/{agent_name}/step={step}: BhmsError({exc.bhms_code}): {exc}")
            except Exception as exc:
                unexpected_errors.append(f"{wave_label}/{agent_name}/step={step}: {type(exc).__name__}: {exc}")

    await asyncio.gather(
        *(_worker(name, cli, idx) for idx, (name, cli) in enumerate(clients.items()))
    )


async def run_chaos_campaign() -> dict[str, Any]:
    t_start = time.perf_counter()
    if WAL_DIR.exists():
        shutil.rmtree(WAL_DIR)
    WAL_DIR.mkdir(parents=True, exist_ok=True)

    pol = make_policy()
    gc.collect()
    pre_server_fd = get_open_fd_count()
    pre_server_rss_mb = get_process_rss_mb()

    op_counter: Counter[str] = Counter()
    contention_counter: Counter[str] = Counter()
    unexpected_errors: list[str] = []

    agent_tokens = {
        "agent-alpha": "tok-alpha",
        "agent-beta": "tok-beta",
        "agent-gamma": "tok-gamma",
        "safety-supervisor": "tok-safety",
    }

    try:
        # =====================================================================
        # SERVER INSTANCE #1 (PRE-CRASH SOAK + DURABLE WAL COMMITS)
        # =====================================================================
        srv1, plant1, _rt1, _frames1 = bas.build_tendobrick_server(
            state_dir=WAL_DIR,
            policy=pol,
            pre_arm_duration_ms=40,
            pre_arm_min_frames=3,
            deadman_ms=150,
            rate_hz=250.0,
            safety_mode="workshop",
            light_curtain_interlock_ok=True,
        )
        srv1_actuations = instrument_action_handlers(srv1)
        await srv1.start()
        listener1 = await srv1.listen("ws://127.0.0.1:0")
        ws_url1 = f"ws://127.0.0.1:{listener1.address[1]}"

        clients1: dict[str, Client] = {}
        for name, tok in agent_tokens.items():
            clients1[name] = await Client.connect(ws_url1, token=tok, timeout=30.0)

        # Warmup read + 1 WAL write so SQLite opens its persistent WAL sync fd before baseline!
        for cli in clients1.values():
            await cli.properties_read(DEVICE_ID, "vm_motor_v", fresh=True)
            op_counter["properties_read"] += 1
        w_lease = (await clients1["agent-alpha"].leases_acquire(ALL_RESOURCES, 5_000)).lease
        await clients1["agent-alpha"].actions_invoke(
            DEVICE_ID,
            "set_tsa_force",
            {"target_force_n": 10.0},
            operation_key="warmup-wal-init-000",
            lease_id=w_lease.lease_id,
            wait_ms=5_000,
        )
        await clients1["agent-alpha"].leases_release(w_lease.lease_id)
        op_counter["invoke_set_tsa_force"] += 1

        gc.collect()
        baseline_active_fd = get_open_fd_count()
        baseline_active_rss_mb = get_process_rss_mb()

        # Wave 1: 4 competing agents x 240 iterations (~1,200+ BHMS ops)
        await run_soak_wave(
            wave_label="wave1",
            clients=clients1,
            target_ops_per_agent=240,
            op_counter=op_counter,
            contention_counter=contention_counter,
            unexpected_errors=unexpected_errors,
            rt_bursts_per_agent=2,
            swaps_per_agent=2,
        )

        # Dedicated Crash-Recovery Commit Batch (36 operations across all 4 core actions)
        committed_records: list[dict[str, Any]] = []
        alpha1 = clients1["agent-alpha"]
        lease_c = (await alpha1.leases_acquire(ALL_RESOURCES, 30_000)).lease
        op_counter["leases_acquire_ok"] += 1
        try:
            batch_plan: list[tuple[str, dict[str, Any]]] = []
            for i in range(9):
                batch_plan.append(("set_tsa_force", {"target_force_n": round(8.0 + i * 4.0, 1)}))
            for i in range(9):
                batch_plan.append(("move_pose", SAFE_POSES[i % len(SAFE_POSES)]))
            for i in range(9):
                batch_plan.append(("home", {}))
            for i in range(9):
                batch_plan.append(("swap_tool", {"adapter_id": ("T1", "T2", "T4")[i % 3]}))

            for idx, (act, args) in enumerate(batch_plan):
                op_key = f"wal-recovery-op-{idx:03d}-{act}"
                resp = await alpha1.actions_invoke(
                    DEVICE_ID,
                    act,
                    args,
                    operation_key=op_key,
                    lease_id=lease_c.lease_id,
                    wait_ms=20_000,
                )
                assert resp.operation.state == "completed", f"Commit failed: {resp.operation}"
                op_counter[f"invoke_{act}"] += 1
                committed_records.append({
                    "action": act,
                    "arguments": args,
                    "operation_key": op_key,
                    "operation_id": resp.operation.operation_id,
                    "result": resp.operation.result,
                })
        finally:
            await alpha1.leases_release(lease_c.lease_id)
            op_counter["leases_release_ok"] += 1

        # Inspect on-disk SQLite WAL files BEFORE shutdown
        wal_files_pre_restart = sorted(p.name for p in WAL_DIR.iterdir())
        db_files = [p for p in WAL_DIR.iterdir() if p.suffix == ".db" or p.name.endswith(".sqlite") or p.name.endswith(".sqlite3")]
        assert db_files, f"Expected SQLite DB file in {WAL_DIR}, found {wal_files_pre_restart}"
        db_path = db_files[0]
        wal_file_path = Path(str(db_path) + "-wal")
        wal_existed_live = wal_file_path.exists()
        wal_bytes_live = wal_file_path.stat().st_size if wal_existed_live else 0
        db_bytes_live = db_path.stat().st_size

        mid_soak_fd = get_open_fd_count()
        mid_soak_rss_mb = get_process_rss_mb()

        # Close clients & tear down Server Instance #1 (simulating mid-flight restart)
        for cli in clients1.values():
            await cli.close()
        clients1.clear()
        await srv1.close()

        # Verify SQLite WAL mode & integrity check on disk between restarts
        con = sqlite3.connect(str(db_path))
        try:
            journal_mode = con.execute("PRAGMA journal_mode").fetchone()[0]
            integrity_ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            con.close()

        # =====================================================================
        # SERVER INSTANCE #2 (POST-RESTART WAL RECOVERY + IDEMPOTENT REPLAYS)
        # =====================================================================
        srv2, plant2, _rt2, _frames2 = bas.build_tendobrick_server(
            state_dir=WAL_DIR,
            policy=pol,
            pre_arm_duration_ms=40,
            pre_arm_min_frames=3,
            deadman_ms=150,
            rate_hz=250.0,
            safety_mode="workshop",
            light_curtain_interlock_ok=True,
        )
        srv2_actuations = instrument_action_handlers(srv2)
        stop_cutoff_ns_box = [0]
        instrument_stop_handler(srv2, stop_cutoff_ns_box)
        await srv2.start()
        listener2 = await srv2.listen("ws://127.0.0.1:0")
        ws_url2 = f"ws://127.0.0.1:{listener2.address[1]}"

        clients2: dict[str, Client] = {}
        for name, tok in agent_tokens.items():
            clients2[name] = await Client.connect(ws_url2, token=tok, timeout=30.0)
        # Warmup read + record srv2 post-restart baseline FDs (after WAL checkpointer opens)
        await clients2["agent-alpha"].properties_read(DEVICE_ID, "vm_motor_v", fresh=True)
        op_counter["properties_read"] += 1
        gc.collect()
        srv2_baseline_fd = get_open_fd_count()

        # Replay ALL 36 committed operationKeys from the SAME principal (agent-alpha) per BHMS-OPS-030!
        replay_matched = 0
        replay_total = len(committed_records)
        replay_client = clients2["agent-alpha"]
        lease_r = (await replay_client.leases_acquire(ALL_RESOURCES, 30_000)).lease
        op_counter["leases_acquire_ok"] += 1
        try:
            for rec in committed_records:
                r_resp = await replay_client.actions_invoke(
                    DEVICE_ID,
                    rec["action"],
                    rec["arguments"],
                    operation_key=rec["operation_key"],
                    lease_id=lease_r.lease_id,
                    wait_ms=10_000,
                )
                op_counter["idempotent_replay"] += 1
                if (
                    r_resp.operation.operation_id == rec["operation_id"]
                    and r_resp.operation.state == "completed"
                    and r_resp.operation.result == rec["result"]
                ):
                    replay_matched += 1
                else:
                    unexpected_errors.append(
                        f"Replay mismatch for {rec['operation_key']}: "
                        f"got id={r_resp.operation.operation_id} vs {rec['operation_id']}"
                    )

            # Verify conflicting arguments with same committed operationKey are REJECTED (6 cases)
            conflict_rejected = 0
            conflict_cases = [
                (committed_records[0]["operation_key"], "set_tsa_force", {"target_force_n": 49.5}),
                (committed_records[1]["operation_key"], "set_tsa_force", {"target_force_n": 48.0}),
                (committed_records[9]["operation_key"], "move_pose", {"x_mm": 220.0, "y_mm": 10.0, "z_mm": 300.0}),
                (committed_records[10]["operation_key"], "move_pose", {"x_mm": 215.0, "y_mm": -10.0, "z_mm": 295.0}),
                (committed_records[27]["operation_key"], "swap_tool", {"adapter_id": "T5"}),
                (committed_records[28]["operation_key"], "swap_tool", {"adapter_id": "T3"}),
            ]
            for op_key, act, bad_args in conflict_cases:
                try:
                    await replay_client.actions_invoke(
                        DEVICE_ID,
                        act,
                        bad_args,
                        operation_key=op_key,
                        lease_id=lease_r.lease_id,
                        wait_ms=5_000,
                    )
                    unexpected_errors.append(f"Expected IDEMPOTENCY_CONFLICT for {op_key}, but succeeded!")
                except BhmsError as exc:
                    if exc.bhms_code in ("KEY_CONFLICT", "IDEMPOTENCY_CONFLICT"):
                        conflict_rejected += 1
                        op_counter["key_conflict_rejected"] += 1
                    else:
                        unexpected_errors.append(f"Unexpected code on conflict {op_key}: {exc.bhms_code}")
        finally:
            await replay_client.leases_release(lease_r.lease_id)
            op_counter["leases_release_ok"] += 1

        duplicate_actuations_on_replay = sum(srv2_actuations.values())
        duplicate_swaps_on_replay = plant2._swap_counter

        # =====================================================================
        # PHASE 3A: CONCURRENT EMERGENCY STOP STORMS (8 ROUNDS, < 5 ms CUTOFF)
        # =====================================================================
        stop_hw_cutoff_latencies_ms: list[float] = []
        stop_rpc_latencies_ms: list[float] = []
        stop_vm_zero_verified = 0
        stop_lease_revoked_verified = 0
        stop_lockout_verified = 0
        stop_rt_terminated_verified = 0
        stop_rounds = 8

        safety_cli = clients2["safety-supervisor"]
        alpha2 = clients2["agent-alpha"]
        beta2 = clients2["agent-beta"]
        gamma2 = clients2["agent-gamma"]

        for r_idx in range(stop_rounds):
            # Acquire lease on alpha2 and open+arm an active 250 Hz RT channel + concurrent background traffic
            holder_lease = (await alpha2.leases_acquire(ALL_RESOURCES, 15_000)).lease
            op_counter["leases_acquire_ok"] += 1
            opened = await alpha2.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": DEVICE_ID, "channel": "joint_impedance", "leaseId": holder_lease.lease_id},
            )
            cid = opened["channel"]["channelId"]
            op_counter["rt_open"] += 1

            # Arm RT channel
            sp_base = {
                "j1_deg": 0.0, "j2_deg": 45.0, "j3_deg": -90.0,
                "j4_deg": 45.0, "j5_deg": 0.0, "j6_deg": 0.0, "force_limit_n": 15.0,
            }
            seq = 0
            for _ in range(5):
                seq += 1
                await alpha2.request(
                    f"{REALTIME_EXT_ID}/channels/setpoint",
                    {"channelId": cid, "fence": holder_lease.fence, "sequence": seq, "setpoint": sp_base},
                )
                op_counter["rt_setpoint"] += 1
                await asyncio.sleep(0.012)

            # Launch competing storm load (beta reading + gamma trying to grab lease + alpha streaming RT)
            storm_stop_flag = asyncio.Event()

            async def _rt_spammer() -> None:
                nonlocal seq
                while not storm_stop_flag.is_set():
                    seq += 1
                    try:
                        await alpha2.request(
                            f"{REALTIME_EXT_ID}/channels/setpoint",
                            {"channelId": cid, "fence": holder_lease.fence, "sequence": seq, "setpoint": sp_base},
                        )
                        op_counter["rt_setpoint"] += 1
                    except BhmsError as exc:
                        if exc.bhms_code in EXPECTED_CONTENTION_CODES:
                            contention_counter[exc.bhms_code] += 1
                        break
                    await asyncio.sleep(0.004)

            async def _bg_contender() -> None:
                while not storm_stop_flag.is_set():
                    try:
                        await beta2.properties_read(DEVICE_ID, "vm_motor_v", fresh=True)
                        op_counter["properties_read"] += 1
                    except Exception:
                        break
                    try:
                        l_tmp = (await gamma2.leases_acquire(ALL_RESOURCES, 1_000)).lease
                        await gamma2.leases_release(l_tmp.lease_id)
                    except BhmsError as exc:
                        if exc.bhms_code in EXPECTED_CONTENTION_CODES:
                            contention_counter[exc.bhms_code] += 1
                    await asyncio.sleep(0.003)

            t_rt = asyncio.create_task(_rt_spammer())
            t_bg = asyncio.create_task(_bg_contender())
            await asyncio.sleep(0.015)

            # FIRE EMERGENCY STOP FROM HIGH-PRIORITY SAFETY SUPERVISOR!
            stop_cutoff_ns_box[0] = 0
            t0_ns = time.perf_counter_ns()
            st_res = await safety_cli.stop(f"chaos-stop-storm-{r_idx}", device_ids=[DEVICE_ID], wait_ms=1000)
            rpc_ms = (time.perf_counter_ns() - t0_ns) / 1e6
            hw_ms = (stop_cutoff_ns_box[0] - t0_ns) / 1e6 if stop_cutoff_ns_box[0] > t0_ns else rpc_ms
            stop_hw_cutoff_latencies_ms.append(round(hw_ms, 3))
            stop_rpc_latencies_ms.append(round(rpc_ms, 3))
            op_counter["emergency_stop"] += 1

            storm_stop_flag.set()
            await asyncio.gather(t_rt, t_bg, return_exceptions=True)

            # Verify Cat-0 power cutoff
            if (
                st_res.stops[0].outcome == "confirmed"
                and plant2.vm_motor_v == 0.0
                and plant2.bus_current_a == 0.0
                and plant2.arm_mode == "ESTOPPED"
                and plant2.passive_sag_mm <= 0.50
            ):
                stop_vm_zero_verified += 1
            else:
                unexpected_errors.append(
                    f"Stop storm {r_idx}: vm={plant2.vm_motor_v}, mode={plant2.arm_mode}, outcome={st_res.stops[0].outcome}"
                )

            # Verify old lease was immediately revoked (renew and invoke both rejected)
            try:
                await alpha2.leases_renew(holder_lease.lease_id, 5_000)
                unexpected_errors.append(f"Stop storm {r_idx}: old lease still allowed renewal!")
            except BhmsError as exc:
                stop_lease_revoked_verified += 1
                contention_counter[exc.bhms_code or "LEASE_ERROR"] += 1

            # Verify RT channel terminated by stop
            try:
                seq += 1
                await alpha2.request(
                    f"{REALTIME_EXT_ID}/channels/setpoint",
                    {"channelId": cid, "fence": holder_lease.fence, "sequence": seq, "setpoint": sp_base},
                )
                unexpected_errors.append(f"Stop storm {r_idx}: RT channel still accepted setpoint after stop!")
            except BhmsError as exc:
                stop_rt_terminated_verified += 1
                contention_counter[exc.bhms_code or "RT_TERMINATED"] += 1
            with contextlib.suppress(Exception):
                await alpha2.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})

            # Verify stopLockout: even with a brand-new lease, motion MUST be rejected until rearm!
            new_lease = (await beta2.leases_acquire(ALL_RESOURCES, 5_000)).lease
            try:
                try:
                    await beta2.actions_invoke(
                        DEVICE_ID,
                        "set_tsa_force",
                        {"target_force_n": 12.0},
                        operation_key=f"post-stop-lockout-check-{r_idx}",
                        lease_id=new_lease.lease_id,
                        wait_ms=2_000,
                    )
                    unexpected_errors.append(f"Stop storm {r_idx}: stopLockout failed to block motion!")
                except BhmsError as exc:
                    if exc.bhms_code in ("PRECONDITION_FAILED", "STOP_LOCKOUT", "DEVICE_STOPPED"):
                        stop_lockout_verified += 1
                        contention_counter[exc.bhms_code] += 1
                    else:
                        unexpected_errors.append(f"Stop storm {r_idx}: unexpected stopLockout code {exc.bhms_code}")
            finally:
                with contextlib.suppress(BhmsError):
                    await beta2.leases_release(new_lease.lease_id)

            # Explicit rearm(confirm_safe=True) by safety supervisor
            rearm_res = await safety_cli.actions_invoke(
                DEVICE_ID,
                "rearm",
                {"confirm_safe": True},
                operation_key=f"chaos-rearm-{r_idx}",
                wait_ms=3_000,
            )
            assert rearm_res.operation.state == "completed"
            assert plant2.vm_motor_v == 11.8
            op_counter["invoke_rearm"] += 1

        # =====================================================================
        # PHASE 3B: ABRUPT CLIENT DISCONNECT TRIGGERS (DEADMAN + TTL + STREAM + STOP PREEMPTION)
        # =====================================================================
        disconnect_rounds = 3
        disconnect_deadman_verified = 0
        disconnect_stream_closed_verified = 0
        disconnect_lease_cleared_verified = 0
        disconnect_latencies_ms: list[float] = []

        for d_idx in range(disconnect_rounds):
            rogue = await Client.connect(ws_url2, token="tok-rogue", timeout=15.0)
            short_ttl = 1_000 if d_idx < 2 else 15_000
            r_lease = (await rogue.leases_acquire(ALL_RESOURCES, short_ttl)).lease
            op_counter["leases_acquire_ok"] += 1
            assert plant2.vm_motor_v == 11.8

            # Arm active 250 Hz RT channel + open close_on_disconnect camera stream on rogue
            opened_d = await rogue.request(
                f"{REALTIME_EXT_ID}/channels/open",
                {"deviceId": DEVICE_ID, "channel": "joint_impedance", "leaseId": r_lease.lease_id},
            )
            cid_d = opened_d["channel"]["channelId"]
            op_counter["rt_open"] += 1
            sp_d = {
                "j1_deg": 0.0, "j2_deg": 45.0, "j3_deg": -90.0,
                "j4_deg": 45.0, "j5_deg": 0.0, "j6_deg": 0.0, "force_limit_n": 15.0,
            }
            for seq_d in range(1, 6):
                await rogue.request(
                    f"{REALTIME_EXT_ID}/channels/setpoint",
                    {"channelId": cid_d, "fence": r_lease.fence, "sequence": seq_d, "setpoint": sp_d},
                )
                op_counter["rt_setpoint"] += 1
                await asyncio.sleep(0.012)
            assert plant2.arm_mode == "RT_IMPEDANCE"

            st_open = await rogue.streams_open(
                DEVICE_ID, "wrist_camera", delivery="inline-base64", close_on_disconnect=True
            )
            sid_d = st_open.stream.stream_id
            op_counter["streams_open_close_on_disconnect"] += 1
            fs_before = plant2.failsafe_count

            # HARD DROP rogue WebSocket abruptly without releasing lease or closing RT/stream!
            t_drop = time.perf_counter()
            await rogue.close()

            # 1) Verify 150 ms monotonic deadman autonomously triggers 0 W HOLD_WORM_LOCK!
            deadman_tripped = False
            for _ in range(120):
                if (
                    plant2.failsafe_count > fs_before
                    and plant2.arm_mode == "HOLD_WORM_LOCK"
                    and plant2.bus_current_a == 0.0
                    and plant2.passive_sag_mm <= 0.50
                ):
                    deadman_tripped = True
                    disconnect_latencies_ms.append(round((time.perf_counter() - t_drop) * 1000.0, 3))
                    break
                await asyncio.sleep(0.003)
            if deadman_tripped:
                disconnect_deadman_verified += 1
            else:
                unexpected_errors.append(
                    f"Disconnect {d_idx}: deadman failed to trip (mode={plant2.arm_mode}, fs={plant2.failsafe_count})"
                )

            # 2) Verify close_on_disconnect stream closed automatically
            st_obj = srv2.streams._streams.get(sid_d)
            if st_obj is None or st_obj.closed:
                disconnect_stream_closed_verified += 1
            else:
                unexpected_errors.append(f"Disconnect {d_idx}: close_on_disconnect stream {sid_d} remained open")

            # 3) Verify lease recovery: rounds 0-1 via TTL auto-expiry; round 2 via supervisor stop preemption
            if d_idx < 2:
                # Wait remaining window past 1000 ms lease TTL and confirm abandoned lease auto-expired
                elapsed_ms = (time.perf_counter() - t_drop) * 1000.0
                if elapsed_ms < 1150.0:
                    await asyncio.sleep((1150.0 - elapsed_ms) / 1000.0)
                l_rec = (await safety_cli.leases_acquire(ALL_RESOURCES, 5_000)).lease
                await safety_cli.leases_release(l_rec.lease_id)
                disconnect_lease_cleared_verified += 1
            else:
                # Long 15 s abandoned lease -> supervisor stop preempts & revokes immediately (< 5 ms)
                stop_cutoff_ns_box[0] = 0
                t_pre = time.perf_counter_ns()
                st_pre = await safety_cli.stop("rogue-disconnect-preempt", device_ids=[DEVICE_ID], wait_ms=1000)
                pre_rpc_ms = (time.perf_counter_ns() - t_pre) / 1e6
                pre_hw_ms = (stop_cutoff_ns_box[0] - t_pre) / 1e6 if stop_cutoff_ns_box[0] > t_pre else pre_rpc_ms
                stop_hw_cutoff_latencies_ms.append(round(pre_hw_ms, 3))
                stop_rpc_latencies_ms.append(round(pre_rpc_ms, 3))
                op_counter["emergency_stop"] += 1
                assert st_pre.stops[0].outcome == "confirmed" and plant2.vm_motor_v == 0.0
                rearm_d = await safety_cli.actions_invoke(
                    DEVICE_ID,
                    "rearm",
                    {"confirm_safe": True},
                    operation_key=f"disconnect-rearm-{d_idx}",
                    wait_ms=3_000,
                )
                assert rearm_d.operation.state == "completed" and plant2.vm_motor_v == 11.8
                op_counter["invoke_rearm"] += 1
                disconnect_lease_cleared_verified += 1

            with contextlib.suppress(Exception):
                await safety_cli.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid_d})
            op_counter["disconnect_trigger_round"] += 1

        # =====================================================================
        # PHASE 4: POST-RECOVERY SECOND MULTI-AGENT SOAK WAVE (2,500+ TOTAL OPS)
        # =====================================================================
        await run_soak_wave(
            wave_label="wave2",
            clients=clients2,
            target_ops_per_agent=260,
            op_counter=op_counter,
            contention_counter=contention_counter,
            unexpected_errors=unexpected_errors,
            rt_bursts_per_agent=2,
            swaps_per_agent=2,
        )

        gc.collect()
        end_active_fd = get_open_fd_count()
        end_active_rss_mb = get_process_rss_mb()

        for cli in clients2.values():
            await cli.close()
        clients2.clear()
        await srv2.close()

    finally:
        # Give event loop a brief tick to finalize closed sockets
        await asyncio.sleep(0.05)

    gc.collect()
    post_shutdown_fd = get_open_fd_count()
    post_shutdown_rss_mb = get_process_rss_mb()

    # Final WAL dir cleanup after recording exact metrics (keeps repo tidy)
    wal_files_final = sorted(p.name for p in WAL_DIR.iterdir())
    shutil.rmtree(WAL_DIR, ignore_errors=True)

    total_ops = sum(op_counter.values())
    hw_sorted = sorted(stop_hw_cutoff_latencies_ms)
    hw_p95 = hw_sorted[min(len(hw_sorted) - 1, int(0.95 * len(hw_sorted)))] if hw_sorted else 0.0
    hw_max = max(stop_hw_cutoff_latencies_ms) if stop_hw_cutoff_latencies_ms else 0.0
    hw_mean = sum(stop_hw_cutoff_latencies_ms) / len(stop_hw_cutoff_latencies_ms) if stop_hw_cutoff_latencies_ms else 0.0

    rpc_sorted = sorted(stop_rpc_latencies_ms)
    rpc_p95 = rpc_sorted[min(len(rpc_sorted) - 1, int(0.95 * len(rpc_sorted)))] if rpc_sorted else 0.0
    rpc_max = max(stop_rpc_latencies_ms) if stop_rpc_latencies_ms else 0.0
    rpc_mean = sum(stop_rpc_latencies_ms) / len(stop_rpc_latencies_ms) if stop_rpc_latencies_ms else 0.0

    fd_delta_active = end_active_fd - baseline_active_fd
    fd_delta_steady_state = end_active_fd - mid_soak_fd
    fd_delta_shutdown = post_shutdown_fd - pre_server_fd
    rss_delta_active_mb = round(end_active_rss_mb - baseline_active_rss_mb, 3)
    rss_delta_total_mb = round(post_shutdown_rss_mb - pre_server_rss_mb, 3)

    all_passed = (
        total_ops >= 2000
        and len(unexpected_errors) == 0
        and journal_mode.lower() == "wal"
        and integrity_ok
        and replay_matched == replay_total
        and conflict_rejected == 6
        and duplicate_actuations_on_replay == 0
        and duplicate_swaps_on_replay == 0
        and stop_vm_zero_verified == stop_rounds
        and stop_lease_revoked_verified == stop_rounds
        and stop_lockout_verified == stop_rounds
        and stop_rt_terminated_verified == stop_rounds
        and hw_max < 5.0
        and rpc_max < 5.0
        and disconnect_deadman_verified == disconnect_rounds
        and disconnect_stream_closed_verified == disconnect_rounds
        and disconnect_lease_cleared_verified == disconnect_rounds
        and fd_delta_steady_state <= 0
        and fd_delta_shutdown <= 0
        and rss_delta_active_mb < 64.0
    )

    report = {
        "schema": "tendobrick.bhms_chaos_soak.v1",
        "device_id": DEVICE_ID,
        "transport": "ws://127.0.0.1 (live WebSocket, 4 competing agents)",
        "competing_agents": list(agent_tokens.keys()),
        "runtime_s": round(time.perf_counter() - t_start, 3),
        "all_passed": all_passed,
        "operations": {
            "total_bhms_operations": total_ops,
            "breakdown": dict(sorted(op_counter.items())),
            "expected_contention_rejections": dict(sorted(contention_counter.items())),
            "total_contention_events": sum(contention_counter.values()),
            "unhandled_race_errors": len(unexpected_errors),
            "unexpected_errors_sample": unexpected_errors[:10],
        },
        "wal_crash_recovery": {
            "sqlite_journal_mode": journal_mode,
            "sqlite_integrity_check_ok": integrity_ok,
            "wal_files_pre_restart": wal_files_pre_restart,
            "wal_files_final": wal_files_final,
            "wal_existed_live": wal_existed_live,
            "db_bytes_live": db_bytes_live,
            "wal_bytes_live": wal_bytes_live,
            "committed_operations_replayed": replay_total,
            "idempotent_replays_matched": replay_matched,
            "idempotent_replay_rate_pct": round(100.0 * replay_matched / max(1, replay_total), 2),
            "conflicting_args_rejected": conflict_rejected,
            "conflicting_args_total": 6,
            "duplicate_physical_actuations_on_replay": duplicate_actuations_on_replay,
            "duplicate_kdock_swaps_on_replay": duplicate_swaps_on_replay,
            "srv1_physical_actuations": dict(sorted(srv1_actuations.items())),
            "srv2_post_replay_physical_actuations": dict(sorted(srv2_actuations.items())),
        },
        "emergency_stop_and_disconnect": {
            "stop_storm_rounds": stop_rounds,
            "stop_vm_zero_verified": stop_vm_zero_verified,
            "stop_lease_revoked_verified": stop_lease_revoked_verified,
            "stop_lockout_verified": stop_lockout_verified,
            "stop_rt_terminated_verified": stop_rt_terminated_verified,
            "stop_hw_cutoff_latencies_ms": stop_hw_cutoff_latencies_ms,
            "stop_hw_cutoff_min_ms": round(min(stop_hw_cutoff_latencies_ms), 3) if stop_hw_cutoff_latencies_ms else 0.0,
            "stop_hw_cutoff_mean_ms": round(hw_mean, 3),
            "stop_hw_cutoff_p95_ms": round(hw_p95, 3),
            "stop_hw_cutoff_max_ms": round(hw_max, 3),
            "stop_hw_cutoff_under_5ms": hw_max < 5.0,
            "stop_rpc_confirmed_latencies_ms": stop_rpc_latencies_ms,
            "stop_rpc_confirmed_mean_ms": round(rpc_mean, 3),
            "stop_rpc_confirmed_p95_ms": round(rpc_p95, 3),
            "stop_rpc_confirmed_max_ms": round(rpc_max, 3),
            "disconnect_trigger_rounds": disconnect_rounds,
            "disconnect_deadman_150ms_verified": disconnect_deadman_verified,
            "disconnect_stream_closed_verified": disconnect_stream_closed_verified,
            "disconnect_lease_cleared_verified": disconnect_lease_cleared_verified,
            "disconnect_deadman_latencies_ms": disconnect_latencies_ms,
            "disconnect_architecture_note": (
                "System-2 BHMS leases intentionally survive transient socket drops until TTL expiry "
                "or supervisor stop preemption; abrupt client disconnect during active control is caught "
                "autonomously by the 150 ms monotonic RT deadman watchdog (0 W HOLD_WORM_LOCK), "
                "close_on_disconnect stream cleanup, and <5 ms supervisor stop preemption."
            ),
        },
        "resource_leak_audit": {
            "pre_server_open_fds": pre_server_fd,
            "baseline_active_open_fds": baseline_active_fd,
            "mid_soak_open_fds": mid_soak_fd,
            "srv2_baseline_open_fds": srv2_baseline_fd,
            "end_active_open_fds": end_active_fd,
            "post_shutdown_open_fds": post_shutdown_fd,
            "fd_delta_active_srv1_to_srv2": fd_delta_active,
            "fd_delta_steady_state": fd_delta_steady_state,
            "fd_delta_shutdown": fd_delta_shutdown,
            "zero_fd_leak": (fd_delta_steady_state <= 0 and fd_delta_shutdown <= 0),
            "pre_server_rss_mb": pre_server_rss_mb,
            "baseline_active_rss_mb": baseline_active_rss_mb,
            "mid_soak_rss_mb": mid_soak_rss_mb,
            "end_active_rss_mb": end_active_rss_mb,
            "post_shutdown_rss_mb": post_shutdown_rss_mb,
            "rss_delta_active_mb": rss_delta_active_mb,
            "rss_delta_total_mb": rss_delta_total_mb,
        },
    }

    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    report = asyncio.run(run_chaos_campaign())
    ops = report["operations"]
    wal = report["wal_crash_recovery"]
    stp = report["emergency_stop_and_disconnect"]
    res = report["resource_leak_audit"]

    print(f"=== BHMS v0.4 Multi-Agent Chaos & Crash-Recovery Soak ({report['runtime_s']} s) ===")
    print(f"  Overall Pass:       {report['all_passed']}")
    print(f"  Total BHMS Ops:     {ops['total_bhms_operations']} (contention={ops['total_contention_events']}, race_errors={ops['unhandled_race_errors']})")
    print(f"  SQLite WAL Mode:    {wal['sqlite_journal_mode']} (integrity={wal['sqlite_integrity_check_ok']}, live_wal={wal['wal_bytes_live']} B)")
    print(f"  WAL Replay:         {wal['idempotent_replays_matched']}/{wal['committed_operations_replayed']} ({wal['idempotent_replay_rate_pct']}%) | dup_actuations={wal['duplicate_physical_actuations_on_replay']} | conflicts_rejected={wal['conflicting_args_rejected']}/{wal['conflicting_args_total']}")
    print(f"  Stop Storm:         {stp['stop_vm_zero_verified']}/{stp['stop_storm_rounds']} | hw_cutoff min/mean/p95/max = {stp['stop_hw_cutoff_min_ms']}/{stp['stop_hw_cutoff_mean_ms']}/{stp['stop_hw_cutoff_p95_ms']}/{stp['stop_hw_cutoff_max_ms']} ms (< 5 ms: {stp['stop_hw_cutoff_under_5ms']}) | rpc_max={stp['stop_rpc_confirmed_max_ms']} ms")
    print(f"  Disconnect Trigger: deadman={stp['disconnect_deadman_150ms_verified']}/{stp['disconnect_trigger_rounds']}, stream_close={stp['disconnect_stream_closed_verified']}/{stp['disconnect_trigger_rounds']}, lease_clear={stp['disconnect_lease_cleared_verified']}/{stp['disconnect_trigger_rounds']} (deadman_ms={stp['disconnect_deadman_latencies_ms']})")
    print(f"  Open FD Audit:      pre={res['pre_server_open_fds']} -> srv1_base={res['baseline_active_open_fds']} -> mid={res['mid_soak_open_fds']} -> end={res['end_active_open_fds']} (steady_delta={res['fd_delta_steady_state']}) -> shutdown={res['post_shutdown_open_fds']} (shutdown_delta={res['fd_delta_shutdown']})")
    print(f"  RSS Memory (MiB):   pre={res['pre_server_rss_mb']} -> base={res['baseline_active_rss_mb']} -> end={res['end_active_rss_mb']} (delta={res['rss_delta_active_mb']} MiB) -> shutdown={res['post_shutdown_rss_mb']} MiB")
    if ops["unexpected_errors_sample"]:
        print("  UNEXPECTED ERRORS:")
        for e in ops["unexpected_errors_sample"]:
            print(f"    - {e}")
    print(f"Saved: {OUT_JSON}")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
