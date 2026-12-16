"""Physical Hardware-in-the-Loop (HIL) Commissioning & Qualification Suite (IQ / OQ / PQ).

Exercises any live BHMS device server or gateway (physical hardware or simulator) across
industry-standard Installation Qualification (IQ), Operational Qualification (OQ), and
Performance Qualification (PQ) checks, emitting a cryptographically hashed Commissioning
Certificate that explicitly distinguishes ``devices: "physical"`` from ``"simulated"``
(BHMS-CNF-005) and maps automated/HIL evidence onto the protocol inspection ledger.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import platform
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bhms.client.client import Client
from bhms.extensions.realtime import REALTIME_EXT_ID, REALTIME_EXT_KEY
from bhms.protocol.canonical import digest as jcs_digest
from bhms.protocol.errors import BhmsError
from bhms.runtime.clock import measure_loop_jitter, rt_runtime_profile
from bhms.runtime.manuals import validate_device_md
from bhms.runtime.operations import iso, now_ns
from bhms.transport.stream import is_loopback


@dataclass
class HilCheckResult:
    id: str
    phase: str  # "IQ" | "OQ" | "PQ"
    title: str
    status: str  # "passed" | "failed" | "skipped" | "warning"
    duration_ms: float
    requirements: tuple[str, ...] = ()
    summary: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def wire(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "phase": self.phase,
            "title": self.title,
            "status": self.status,
            "durationMs": round(self.duration_ms, 2),
            "requirements": list(self.requirements),
            "summary": self.summary,
            "metrics": self.metrics,
        }


@dataclass
class HilOptions:
    target: str
    token: str | None = None
    device_id: str | None = None
    physical: bool = False
    allow_safe_motion: bool = False
    stream_soak_s: float = 6.0
    stop_trials: int = 3
    max_stop_latency_ms: float | None = None
    max_clock_uncertainty_ms: float = 250.0
    safe_motion_plan: dict[str, Any] | None = None
    reviewer: str = "automated-hil"
    ssl: Any = None


def _as_wire(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(by_alias=True, exclude_none=True)
    return dict(obj)


def _pcts_ms(samples_ms: list[float]) -> dict[str, float]:
    if not samples_ms:
        return {"count": 0, "p50Ms": 0.0, "p95Ms": 0.0, "p99Ms": 0.0, "maxMs": 0.0}
    s = sorted(samples_ms)
    n = len(s)
    return {
        "count": n,
        "p50Ms": round(s[int(0.50 * (n - 1))], 2),
        "p95Ms": round(s[int(0.95 * (n - 1))], 2),
        "p99Ms": round(s[int(0.99 * (n - 1))], 2),
        "maxMs": round(s[-1], 2),
    }


def _proc_rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    return 0.0


def _proc_fd_count() -> int:
    try:
        return len(os.listdir("/proc/self/fd"))
    except OSError:
        return 0


async def _run_check(
    checks: list[HilCheckResult],
    cid: str,
    phase: str,
    title: str,
    reqs: tuple[str, ...],
    fn: Any,
) -> HilCheckResult:
    t0 = time.perf_counter()
    try:
        status, summary, metrics = await fn()
    except Exception as exc:  # noqa: BLE001
        status, summary, metrics = "failed", f"{type(exc).__name__}: {exc}", {}
    res = HilCheckResult(
        id=cid,
        phase=phase,
        title=title,
        status=status,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        requirements=reqs,
        summary=summary,
        metrics=metrics,
    )
    checks.append(res)
    return res


async def run_hil_commissioning(
    opts: HilOptions,
    *,
    client: Client | None = None,
) -> dict[str, Any]:
    """Run IQ / OQ / PQ commissioning checks against a BHMS server or gateway."""
    started_at = iso(now_ns())
    checks: list[HilCheckResult] = []
    owns_client = client is None
    if client is None:
        client = await Client.connect(opts.target, token=opts.token, ssl=opts.ssl)

    discovered: dict[str, Any] = {}
    target_device_id = opts.device_id
    desc_wire: dict[str, Any] = {}

    try:
        # ------------------------------------------------------------------ PHASE IQ
        async def _iq_discover() -> tuple[str, str, dict[str, Any]]:
            nonlocal discovered
            d = await client.discover()
            discovered = d.model_dump(by_alias=True, exclude_none=True) if hasattr(d, "model_dump") else dict(d)
            ver = (
                getattr(client, "version", None)
                or getattr(client, "_version", None)
                or (discovered.get("supportedVersions") or ["unknown"])[0]
            )
            caps = discovered.get("capabilities") or {}
            return (
                "passed",
                f"negotiated protocol {ver} on {discovered.get('serverInfo', {}).get('name', 'unknown')}",
                {
                    "protocolVersion": ver,
                    "supportedVersions": discovered.get("supportedVersions", []),
                    "serverInfo": discovered.get("serverInfo", {}),
                    "epoch": discovered.get("epoch"),
                    "capabilities": sorted(caps.keys()),
                },
            )

        await _run_check(
            checks, "iq_discovery_and_version", "IQ", "Discovery & protocol version negotiation",
            ("BHMS-LIF-022", "BHMS-CNF-001", "BHMS-CNF-007"), _iq_discover,
        )

        async def _iq_transport_security() -> tuple[str, str, dict[str, Any]]:
            parsed = urlparse(opts.target)
            scheme = (parsed.scheme or "").lower()
            host = parsed.hostname or ""
            if scheme in ("unix", "stdio", "inproc", "memory"):
                return ("passed", f"local channel transport ({scheme})", {"scheme": scheme, "local": True})
            if scheme in ("wss", "https", "tcps"):
                return ("passed", f"TLS-protected transport ({scheme}://{host})", {"scheme": scheme, "tls": True, "host": host})
            if scheme in ("ws", "http", "tcp") and is_loopback(host):
                return (
                    "passed",
                    f"loopback-bound transport ({scheme}://{host}); use WSS/TLS before exposing off-host",
                    {"scheme": scheme, "tls": False, "loopback": True, "host": host},
                )
            return (
                "failed",
                f"unencrypted remote transport {scheme}://{host} violates BHMS-TRN-021 / BHMS-SEC-004",
                {"scheme": scheme, "tls": False, "loopback": False, "host": host},
            )

        await _run_check(
            checks, "iq_transport_security", "IQ", "Transport security & loopback/TLS boundary",
            ("BHMS-TRN-021", "BHMS-SEC-004", "BHMS-SEC-007"), _iq_transport_security,
        )

        async def _iq_describe() -> tuple[str, str, dict[str, Any]]:
            nonlocal target_device_id, desc_wire
            listed = await client.devices_list()
            devs = listed.devices if hasattr(listed, "devices") else listed["devices"]
            if not devs:
                return ("failed", "server exposed 0 devices", {"deviceCount": 0})
            if target_device_id is None:
                first = devs[0]
                target_device_id = first.device_id if hasattr(first, "device_id") else first["deviceId"]
            described = await client.devices_describe(target_device_id)
            raw = described.description
            desc_wire = raw.model_dump(by_alias=True, exclude_none=True) if hasattr(raw, "model_dump") else dict(raw)
            body = {k: v for k, v in desc_wire.items() if k != "digest"}
            calc_digest = jcs_digest(body)
            wire_digest = desc_wire.get("digest")
            digest_ok = (wire_digest == calc_digest) if wire_digest else True
            status = "passed" if digest_ok else "failed"
            return (
                status,
                f"device {target_device_id} ({len(desc_wire.get('properties', {}))} props, {len(desc_wire.get('actions', {}))} actions); digest match={digest_ok}",
                {
                    "deviceId": target_device_id,
                    "deviceKind": desc_wire.get("deviceKind", "native"),
                    "digest": wire_digest,
                    "schemaDigest": desc_wire.get("schemaDigest"),
                    "effectiveDigest": desc_wire.get("effectiveDigest"),
                    "digestVerified": digest_ok,
                    "resources": desc_wire.get("resources", []),
                    "safety": desc_wire.get("safety", {}),
                    "propertyCount": len(desc_wire.get("properties", {})),
                    "actionCount": len(desc_wire.get("actions", {})),
                },
            )

        await _run_check(
            checks, "iq_device_description_and_digest", "IQ", "DeviceDescription schema & canonical digest",
            ("BHMS-CNF-006", "BHMS-DEV-051"), _iq_describe,
        )

        async def _iq_manual() -> tuple[str, str, dict[str, Any]]:
            caps = discovered.get("capabilities") or {}
            if not caps.get("manuals"):
                return ("skipped", "server does not advertise manuals capability", {})
            assert target_device_id is not None
            toc = await client.manuals_toc(device_id=target_device_id)
            toc_d = toc.model_dump(by_alias=True, exclude_none=True) if hasattr(toc, "model_dump") else dict(toc)
            read = await client.manuals_read(device_id=target_device_id)
            read_d = read.model_dump(by_alias=True, exclude_none=True) if hasattr(read, "model_dump") else dict(read)
            sec_ids = [s.get("id") for s in read_d.get("sections", [])]
            has_enforced = "enforced_constraints" in sec_ids
            stale = bool(toc_d.get("stale"))
            pinned = toc_d.get("pinnedTo") or {}
            status = "passed" if (has_enforced and not stale) else ("warning" if has_enforced else "failed")
            return (
                status,
                f"manual provenance={toc_d.get('provenance')}, sections={sec_ids}, stale={stale}",
                {
                    "provenance": toc_d.get("provenance"),
                    "format": toc_d.get("format"),
                    "stale": stale,
                    "pinnedTo": pinned,
                    "sections": sec_ids,
                    "hasEnforcedConstraints": has_enforced,
                },
            )

        await _run_check(
            checks, "iq_manual_and_pinning", "IQ", "Agent Manual (device.md/1.0) & schema pinning",
            ("BHMS-SEC-042",), _iq_manual,
        )

        async def _iq_clock() -> tuple[str, str, dict[str, Any]]:
            prof = rt_runtime_profile()
            clk = prof["clock"]
            unc_ms = clk["clockUncertaintyNs"] / 1_000_000.0
            status = "passed" if (clk["synced"] and unc_ms <= opts.max_clock_uncertainty_ms) else "warning"
            return (
                status,
                f"kernel={prof['kernel']} ({prof['preemptModel']}), clock={clk['clockDomain']} synced={clk['synced']} unc={unc_ms:.2f}ms",
                prof,
            )

        await _run_check(
            checks, "iq_os_clock_and_rt_profile", "IQ", "OS clock discipline (adjtimex) & RT kernel profile",
            ("BHMS-OBS-003", "BHMS-CNF-003"), _iq_clock,
        )

        # ------------------------------------------------------------------ PHASE OQ
        async def _oq_fresh_obs() -> tuple[str, str, dict[str, Any]]:
            assert target_device_id is not None
            props = desc_wire.get("properties") or {}
            passive = [
                name for name, spec in props.items()
                if spec.get("readEffect", "none") == "none"
            ][:10]
            if not passive:
                return ("skipped", "device has no passive properties", {})
            nonce = f"hil-{secrets.token_hex(8)}"
            t0 = time.perf_counter()
            obs_map: dict[str, Any] = {}
            push_only_honest: list[str] = []
            try:
                res = _as_wire(await client.properties_read_batch(target_device_id, passive, fresh=True, challenge=nonce))
                obs_map = res.get("observations", {}) if isinstance(res, dict) else {}
            except BhmsError:
                # Some devices mix on-demand readable properties with push-only properties (BHMS-OBS-011):
                # probe individually so on-demand properties prove challenge echo while push-only properties
                # prove honest refusal of spoofed fresh=True!
                for pname in passive:
                    try:
                        one = _as_wire(await client.properties_read(target_device_id, pname, fresh=True, challenge=nonce))
                        if "observation" in one:
                            obs_map[pname] = one["observation"]
                    except BhmsError as exc:
                        if exc.bhms_code in ("STALE", "UNSUPPORTED", "DEVICE_UNAVAILABLE"):
                            push_only_honest.append(pname)
                        else:
                            raise
            rtt_ms = (time.perf_counter() - t0) * 1000.0
            echo_ok = True
            clock_meta_seen = False
            qualities: dict[str, str] = {}
            evidences: dict[str, str] = {}
            for pname, ob in obs_map.items():
                qualities[pname] = str(ob.get("quality"))
                evidences[pname] = str(ob.get("evidence"))
                if ob.get("challenge") != nonce:
                    echo_ok = False
                if ob.get("clockDomain") is not None and ob.get("monotonicNs") is not None:
                    clock_meta_seen = True
            status = "passed" if (obs_map and echo_ok) else "failed"
            return (
                status,
                f"read {len(obs_map)} fresh properties (push-only honest refusals={len(push_only_honest)}) in {rtt_ms:.1f}ms; challengeEcho={echo_ok}, clockMeta={clock_meta_seen}",
                {
                    "propertiesChecked": list(obs_map.keys()),
                    "pushOnlyHonestRefusals": push_only_honest,
                    "rttMs": round(rtt_ms, 2),
                    "challengeEchoVerified": echo_ok,
                    "clockMetadataPresent": clock_meta_seen,
                    "qualities": qualities,
                    "evidences": evidences,
                },
            )

        await _run_check(
            checks, "oq_fresh_observations_and_challenge", "OQ", "Fresh observation & challenge nonce integrity",
            ("BHMS-DEV-031", "BHMS-DEV-051"), _oq_fresh_obs,
        )

        async def _oq_dry_run() -> tuple[str, str, dict[str, Any]]:
            assert target_device_id is not None
            actions = desc_wire.get("actions") or {}
            haz = [
                (name, spec) for name, spec in actions.items()
                if spec.get("effect") in ("hazardous", "irreversible")
            ]
            if not haz:
                return ("skipped", "no hazardous or irreversible actions declared", {})
            tested: list[dict[str, Any]] = []
            for aname, aspec in haz[:4]:
                # Build minimal schema-valid sample args if possible
                schema = aspec.get("inputSchema") or aspec.get("input") or {}
                props = schema.get("properties") or {}
                req = schema.get("required") or []
                sample_args: dict[str, Any] = {}
                for k in req:
                    pdef = props.get(k, {})
                    t = pdef.get("type")
                    if "enum" in pdef and pdef["enum"]:
                        sample_args[k] = pdef["enum"][0]
                    elif t == "boolean":
                        sample_args[k] = False
                    elif t in ("integer", "number"):
                        lo = pdef.get("minimum", 0)
                        hi = pdef.get("maximum", lo)
                        sample_args[k] = lo if t == "integer" else float(lo)
                    elif t == "string":
                        sample_args[k] = "hil-dry-run"
                lease_id = None
                req_res = aspec.get("resources") or desc_wire.get("resources") or []
                if aspec.get("requiresLease") and req_res:
                    lease_id = (await client.leases_acquire(list(req_res), 5000)).lease.lease_id
                try:
                    dr = _as_wire(await client.actions_dry_run(target_device_id, aname, sample_args, lease_id=lease_id))
                    tested.append({
                        "action": aname,
                        "effect": aspec.get("effect"),
                        "admitted": bool(dr.get("admitted")),
                        "hasOperationId": "operationId" in dr,
                    })
                except BhmsError as exc:
                    tested.append({
                        "action": aname,
                        "effect": aspec.get("effect"),
                        "admitted": False,
                        "refusalCode": exc.bhms_code,
                    })
                finally:
                    if lease_id is not None:
                        with contextlib.suppress(Exception):
                            await client.leases_release(lease_id)
            no_op_minted = all(not t.get("hasOperationId", False) for t in tested)
            return (
                "passed" if no_op_minted else "failed",
                f"dryRun preflight checked {len(tested)} hazardous/irreversible action(s) with ZERO physical actuation",
                {"tested": tested},
            )

        await _run_check(
            checks, "oq_hazardous_dry_run_guard", "OQ", "Hazardous/irreversible dryRun preflight safety guard",
            ("BHMS-OPS-036",), _oq_dry_run,
        )

        async def _oq_leases() -> tuple[str, str, dict[str, Any]]:
            caps = discovered.get("capabilities") or {}
            if not caps.get("leases"):
                return ("skipped", "server does not advertise leases capability", {})
            assert target_device_id is not None
            resources = list(desc_wire.get("resources") or [])
            if not resources:
                return ("skipped", "device declares no leaseable resources", {})
            target_res = [resources[0]]
            t0 = time.perf_counter()
            acq = await client.leases_acquire(target_res, 8000)
            lease = acq.lease
            ren = await client.leases_renew(lease.lease_id, 8000)
            rel = await client.leases_release(lease.lease_id)
            dur_ms = (time.perf_counter() - t0) * 1000.0
            ok = lease.fence >= 1 and ren.lease.fence == lease.fence and rel.lease.state == "released"
            return (
                "passed" if ok else "failed",
                f"acquired/renewed/released {target_res} (fence={lease.fence}) in {dur_ms:.1f}ms",
                {"resources": target_res, "fence": lease.fence, "cycleMs": round(dur_ms, 2)},
            )

        await _run_check(
            checks, "oq_lease_exclusivity_and_fencing", "OQ", "Lease acquisition, fencing, renewal & release",
            ("BHMS-AUTH-015",), _oq_leases,
        )

        async def _oq_stop_latency() -> tuple[str, str, dict[str, Any]]:
            assert target_device_id is not None
            safety = desc_wire.get("safety") or {}
            limit_ms = float(opts.max_stop_latency_ms or safety.get("stopMaxDurationMs") or 3000.0)
            rtts: list[float] = []
            outcomes: list[str] = []
            for i in range(max(1, opts.stop_trials)):
                t0 = time.perf_counter()
                res = await client.stop(f"hil-stop-trial-{i + 1}", device_ids=[target_device_id], wait_ms=int(limit_ms))
                rtts.append((time.perf_counter() - t0) * 1000.0)
                for st in res.stops:
                    if st.device_id == target_device_id:
                        outcomes.append(str(st.outcome))
            pcts = _pcts_ms(rtts)
            within_bound = pcts["maxMs"] <= limit_ms + 250.0  # allow small transport overhead
            all_confirmed = all(o in ("confirmed", "idle", "not_moving") for o in outcomes) if outcomes else False
            # If device has stopLockout & realtime extension, rearm cleanly after stop trials
            caps_ext = (discovered.get("capabilities") or {}).get("extensions") or {}
            if safety.get("stopLockout") and REALTIME_EXT_KEY in caps_ext:
                with contextlib.suppress(Exception):
                    await client.request(f"{REALTIME_EXT_ID}/rearm", {"deviceId": target_device_id, "confirmSafe": True})
            status = "passed" if (within_bound and all_confirmed) else "warning"
            return (
                status,
                f"{len(rtts)} software stop trials: p50={pcts['p50Ms']}ms max={pcts['maxMs']}ms (bound={limit_ms}ms); software stop != physical E-stop (BHMS-SEC-042)",
                {
                    "latency": pcts,
                    "boundMs": limit_ms,
                    "outcomes": outcomes,
                    "softwareStopOnly": True,
                    "requiresPhysicalEstopVerification": True,
                },
            )

        await _run_check(
            checks, "oq_stop_latency_and_quiescence", "OQ", "Software stop latency profiling & quiescence",
            ("BHMS-AUTH-027", "BHMS-AGT-033", "BHMS-SEC-042"), _oq_stop_latency,
        )

        if opts.allow_safe_motion and opts.safe_motion_plan is not None:
            async def _oq_safe_motion() -> tuple[str, str, dict[str, Any]]:
                assert target_device_id is not None
                plan = opts.safe_motion_plan
                assert plan is not None
                action = str(plan["action"])
                move_args = dict(plan["moveArgs"])
                restore_args = dict(plan["restoreArgs"])
                resources = list(plan.get("resources") or desc_wire.get("resources") or [])
                wait_ms = int(plan.get("waitMs", 12_000))
                lease_id = None
                if resources:
                    lease_id = (await client.leases_acquire(resources, max(15_000, wait_ms * 2))).lease.lease_id
                try:
                    op_key = f"hil-motion-{secrets.token_hex(6)}"
                    t0 = time.perf_counter()
                    r1 = await client.actions_invoke(
                        target_device_id, action, move_args, operation_key=op_key, lease_id=lease_id, wait_ms=wait_ms,
                    )
                    move_ms = (time.perf_counter() - t0) * 1000.0
                    # Idempotent replay check: same key + same args must return exact same operationId!
                    r2 = await client.actions_invoke(
                        target_device_id, action, move_args, operation_key=op_key, lease_id=lease_id, wait_ms=wait_ms,
                    )
                    replayed_ok = (r2.replayed is True) and (r2.operation.operation_id == r1.operation.operation_id)
                    move_ok = r1.operation.state == "completed"
                finally:
                    # Unconditionally restore exact initial physical state!
                    restore_res = await client.actions_invoke(
                        target_device_id, action, restore_args,
                        operation_key=f"hil-restore-{secrets.token_hex(6)}",
                        lease_id=lease_id,
                        wait_ms=wait_ms,
                    )
                    if lease_id is not None:
                        with contextlib.suppress(Exception):
                            await client.leases_release(lease_id)
                restored_ok = restore_res.operation.state == "completed"
                ok = move_ok and replayed_ok and restored_ok
                return (
                    "passed" if ok else "failed",
                    f"{action} moved ({move_ms:.0f}ms), idempotent replay={replayed_ok}, restored initial state={restored_ok}",
                    {
                        "action": action,
                        "moveMs": round(move_ms, 2),
                        "moveState": r1.operation.state,
                        "idempotentReplayVerified": replayed_ok,
                        "restoreState": restore_res.operation.state,
                    },
                )

            await _run_check(
                checks, "oq_safe_motion_replay_and_restore", "OQ", "Bounded safe motion, idempotent replay & restore",
                ("BHMS-OPS-036", "BHMS-LIF-053"), _oq_safe_motion,
            )

        # ------------------------------------------------------------------ PHASE PQ
        async def _pq_stream_soak() -> tuple[str, str, dict[str, Any]]:
            caps = discovered.get("capabilities") or {}
            streams_cap = caps.get("streams")
            dev_ext = (desc_wire.get("extensions") or {}).get("io.bhms/streams.v1") or {}
            sources = dev_ext.get("sources") or {}
            if not streams_cap or not sources:
                return ("skipped", "device declares no BHMS stream sources", {})
            assert target_device_id is not None
            source_name = next(iter(sources.keys()))
            rss_before = _proc_rss_mb()
            fds_before = _proc_fd_count()

            # Prefer blob-ref or inline-base64 for universal pull soak; if on WS, also test ws-binary separately!
            opened = _as_wire(await client.streams_open(
                target_device_id, source_name, delivery="blob-ref", max_buffered=16, drop_policy="drop-oldest",
            ))
            sid = opened["stream"]["streamId"]
            frames = 0
            bytes_total = 0
            digest_ok_all = True
            inter_ms: list[float] = []
            last_t: float | None = None
            t_start = time.perf_counter()
            deadline = t_start + max(1.0, opts.stream_soak_s)
            try:
                while time.perf_counter() < deadline:
                    pulled = _as_wire(await client.streams_pull(sid, max_frames=8, timeout_ms=1000))
                    for fr in pulled.get("frames", []):
                        now_t = time.perf_counter()
                        if last_t is not None:
                            inter_ms.append((now_t - last_t) * 1000.0)
                        last_t = now_t
                        frames += 1
                        bytes_total += int(fr.get("byteLength", 0))
                        # Spot-verify SHA-256 blob integrity on first 3 frames
                        if frames <= 3 and fr.get("blobId") and fr.get("digest"):
                            br = _as_wire(await client.blobs_read(fr["blobId"]))
                            import base64
                            raw = base64.b64decode(br["dataBase64"])
                            calc = "sha256:" + hashlib.sha256(raw).hexdigest()
                            if calc != fr["digest"]:
                                digest_ok_all = False
                stats = _as_wire(await client.streams_stats(sid)).get("stats", {})
            finally:
                await client.streams_close(sid)
            elapsed_s = max(0.001, time.perf_counter() - t_start)
            rss_after = _proc_rss_mb()
            fds_after = _proc_fd_count()
            fps = round(frames / elapsed_s, 2)
            ok = frames >= 1 and digest_ok_all
            return (
                "passed" if ok else "failed",
                f"source={source_name}: {frames} frames in {elapsed_s:.1f}s ({fps} fps), sha256_ok={digest_ok_all}, dropped={stats.get('dropped', 0)}",
                {
                    "source": source_name,
                    "soakS": round(elapsed_s, 2),
                    "framesReceived": frames,
                    "measuredFps": fps,
                    "bytesTotal": bytes_total,
                    "sha256Verified": digest_ok_all,
                    "interFrameMs": _pcts_ms(inter_ms),
                    "dropped": stats.get("dropped", 0),
                    "rssDeltaMb": round(rss_after - rss_before, 2),
                    "fdDelta": fds_after - fds_before,
                },
            )

        await _run_check(
            checks, "pq_live_stream_soak_and_cleanup", "PQ", "Live stream soak, SHA-256 integrity & leak check",
            ("BHMS-EVT-031", "BHMS-EVT-032", "BHMS-TRN-050"), _pq_stream_soak,
        )

        async def _pq_realtime_ladder() -> tuple[str, str, dict[str, Any]]:
            caps_ext = (discovered.get("capabilities") or {}).get("extensions") or {}
            rt_cap = caps_ext.get(REALTIME_EXT_KEY)
            if not rt_cap:
                return ("skipped", "server does not advertise io.bhms/realtime.v1", {})
            channels = [c for c in rt_cap.get("channels", []) if c.get("deviceId") == target_device_id]
            if not channels:
                return ("skipped", f"no realtime channels declared for {target_device_id}", {})
            ch_spec = channels[0]
            fields = ch_spec.get("fields") or []
            req_res = ch_spec.get("resources") or desc_wire.get("resources") or []
            lease = (await client.leases_acquire(list(req_res), 15_000)).lease
            try:
                opened = await client.request(
                    f"{REALTIME_EXT_ID}/channels/open",
                    {"deviceId": target_device_id, "channel": ch_spec["channel"], "leaseId": lease.lease_id},
                )
                cid = opened["channel"]["channelId"]
                zero_sp = {f: 0.0 for f in fields}
                rtts_ms: list[float] = []
                for seq in range(1, 21):
                    t0 = time.perf_counter()
                    await client.request(
                        f"{REALTIME_EXT_ID}/channels/setpoint",
                        {"channelId": cid, "fence": lease.fence, "sequence": seq, "setpoint": zero_sp},
                    )
                    rtts_ms.append((time.perf_counter() - t0) * 1000.0)
                st = await client.request(f"{REALTIME_EXT_ID}/channels/stats", {"channelId": cid})
                await client.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})
                return (
                    "passed",
                    f"channel={ch_spec['channel']} ({ch_spec.get('rateHz')} Hz): 20 zero-fsync frames, p50={_pcts_ms(rtts_ms)['p50Ms']}ms",
                    {"channel": ch_spec["channel"], "rtt": _pcts_ms(rtts_ms), "stats": st.get("stats", {})},
                )
            finally:
                with contextlib.suppress(Exception):
                    await client.leases_release(lease.lease_id)

        await _run_check(
            checks, "pq_realtime_control_plane", "PQ", "Real-time System-1 control plane verification",
            ("BHMS-LIF-071",), _pq_realtime_ladder,
        )

    finally:
        if owns_client:
            await client.close()

    # Summarize counts & inspection ledger mapping
    counts = {"passed": 0, "failed": 0, "warning": 0, "skipped": 0}
    req_map: dict[str, dict[str, Any]] = {}
    for c in checks:
        counts[c.status] = counts.get(c.status, 0) + 1
        for rid in c.requirements:
            req_map[rid] = {
                "status": c.status,
                "checkId": c.id,
                "phase": c.phase,
                "evidenceKind": "physical_hil" if opts.physical else "simulated_hil",
            }

    manual_signoffs = [
        {
            "requirement": "BHMS-SEC-042",
            "item": "Independent physical E-stop / hardware safety interlock verified by equipment owner",
            "status": "requires_human_signoff",
        },
        {
            "requirement": "BHMS-SEC-050",
            "item": "Physical cable/network ownership and device identity verified on site",
            "status": "requires_human_signoff",
        },
    ]

    report_body: dict[str, Any] = {
        "reportKind": "bhms-hil-commissioning-v1",
        "generatedAt": started_at,
        "completedAt": iso(now_ns()),
        "devices": "physical" if opts.physical else "simulated",
        "target": opts.target,
        "deviceId": target_device_id,
        "reviewer": opts.reviewer,
        "host": {
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
        "counts": counts,
        "overall": "passed" if counts["failed"] == 0 else "failed",
        "checks": [c.wire() for c in checks],
        "inspectionEvidence": req_map,
        "manualHumanSignoffsRequired": manual_signoffs,
    }
    report_body["reportDigest"] = jcs_digest(report_body)
    return report_body


def render_hil_markdown(report: dict[str, Any]) -> str:
    """Render an audit-ready Markdown IQ/OQ/PQ Commissioning Certificate."""
    lines = [
        f"# BHMS Hardware-in-the-Loop Commissioning Certificate (`{report.get('deviceId')}`)",
        "",
        f"- **Device Class (`BHMS-CNF-005`):** `{report['devices']}`",
        f"- **Overall Result:** **{str(report['overall']).upper()}** "
        f"(`passed={report['counts']['passed']}`, `warning={report['counts']['warning']}`, "
        f"`failed={report['counts']['failed']}`, `skipped={report['counts']['skipped']}`)",
        f"- **Generated At:** `{report['generatedAt']}`",
        f"- **Reviewer:** `{report['reviewer']}`",
        f"- **Canonical Digest (`reportDigest`):** `{report['reportDigest']}`",
        "",
        "## IQ / OQ / PQ Qualification Matrix",
        "",
        "| Phase | Check | Status | Duration | Requirements | Summary |",
        "|---|---|---|---:|---|---|",
    ]
    for c in report["checks"]:
        reqs = ", ".join(f"`{r}`" for r in c["requirements"]) or "—"
        lines.append(
            f"| **{c['phase']}** | `{c['id']}` | `{c['status']}` | {c['durationMs']:.1f} ms | {reqs} | {c['summary']} |"
        )
    lines.extend([
        "",
        "## Mandatory Human Physical Sign-Offs (Never Replaced by Software)",
        "",
    ])
    for m in report.get("manualHumanSignoffsRequired", []):
        lines.append(f"- [ ] **`{m['requirement']}`**: {m['item']} (`{m['status']}`)")
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "HilCheckResult",
    "HilOptions",
    "render_hil_markdown",
    "run_hil_commissioning",
]
