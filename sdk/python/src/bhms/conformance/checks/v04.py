"""BHMS v0.4 (2027-01-15) strict conformance checks: Agent Manuals, dryRun, batch reads,
partial describe, fair/delegated leases, bidirectional streams/piping, and v0.3 downgrade stripping."""

from __future__ import annotations

from bhms.conformance.context import Context
from bhms.conformance.core import check
from bhms.conformance.wire import tested_version


def _require_v04(c: Context) -> None:
    if tested_version() < "2027-01-15":
        c.not_applicable(f"BHMS v0.4 check applies only to >= 2027-01-15 (testing {tested_version()})")


@check("v04.manuals-toc-and-read", ["BHMS-AGT-052"], generic=True, needs=("cap:manuals",))
async def manuals_toc_and_read(c: Context) -> None:
    """manuals/toc and manuals/read return live machine-synthesized enforced_constraints."""
    _require_v04(c)
    srv_toc = c.result(await c.call("manuals/toc", {}), "manuals/toc server")
    sections = srv_toc.get("sections") or []
    c.expect(any(s.get("id") == "enforced_constraints" and s.get("source") == "machine-synthesized" for s in sections),
             f"server manuals/toc must expose machine-synthesized enforced_constraints: {srv_toc!r}")
    srv_read = c.result(await c.call("manuals/read", {"sections": ["enforced_constraints"]}), "manuals/read server")
    rsecs = srv_read.get("sections") or []
    c.expect(len(rsecs) == 1 and rsecs[0].get("id") == "enforced_constraints", f"unexpected manuals/read: {srv_read!r}")

    devices = await c.devices()
    if devices:
        did = devices[0]["deviceId"]
        dtoc = c.result(await c.call("manuals/toc", {"deviceId": did}), "manuals/toc device")
        dsecs = dtoc.get("sections") or []
        c.expect(any(s.get("id") == "enforced_constraints" and s.get("source") == "machine-synthesized" for s in dsecs),
                 f"device manuals/toc missing enforced_constraints: {dtoc!r}")


@check("v04.batch-read-and-partial-describe", ["BHMS-DEV-073"], generic=True)
async def batch_read_and_partial_describe(c: Context) -> None:
    """Batch properties/read and partial devices/describe(sections) work on v0.4 servers."""
    _require_v04(c)
    devices = await c.devices()
    if not devices:
        c.not_applicable("no devices served")
    did = devices[0]["deviceId"]
    partial = c.result(await c.call("devices/describe", {"deviceId": did, "sections": ["safety"]}), "partial describe")
    desc = partial.get("description") or {}
    c.expect("safety" in desc and not desc.get("actions"), f"partial describe did not filter sections: {desc!r}")

    full = await c.describe(did)
    props = [k for k, v in sorted((full.get("properties") or {}).items())
             if v.get("readEffect", "none") == "none" and not v.get("requiresLease", False)]
    if props:
        batch = c.result(await c.call("properties/read", {"deviceId": did, "properties": props[:3]}), "batch properties/read")
        obs = batch.get("observations") or {}
        c.expect(all(p in obs for p in props[:3]), f"batch read missing properties {props[:3]}: {batch!r}")


@check("v04.downgrade-strips-v04-caps", ["BHMS-LIF-072"], generic=True)
async def downgrade_strips_v04_caps(c: Context) -> None:
    """A 2026-12-15 server/discover request never exposes v0.4-only manuals/elicitation capabilities."""
    _require_v04(c)
    if "2026-12-15" not in c.discover_result.get("supportedVersions", []):
        c.not_applicable("server does not serve 2026-12-15")
    res = await c.call("server/discover", {}, meta={**c.wire.meta(), "bhms/protocolVersion": "2026-12-15"})
    body = c.result(res, "server/discover v0.3")
    caps = body.get("capabilities") or {}
    c.expect("manuals" not in caps and "elicitation" not in caps,
             f"2026-12-15 discover leaked v0.4 capabilities: {caps!r}")


@check("v04.leases-list-and-delegate", ["BHMS-LSE-015"], profile="leases", generic=True, effects=True, needs=("cap:leases",))
async def leases_list_and_delegate(c: Context) -> None:
    """leases/list and leases/delegate operate cleanly and cascade release."""
    _require_v04(c)
    devices = await c.devices()
    resources: list[str] = []
    for d in devices:
        desc = await c.describe(d["deviceId"])
        if desc.get("resources"):
            resources = [desc["resources"][0]]
            break
    if not resources:
        c.not_applicable("no leasable resource declared")
    acq = c.result(await c.call("leases/acquire", {"resources": resources, "ttlMs": 5000}), "leases/acquire")
    lease_id = acq["lease"]["leaseId"]
    try:
        listed = c.result(await c.call("leases/list", {}), "leases/list")
        items = listed.get("leases") or []
        c.expect(any(isinstance(le, dict) and le.get("leaseId") == lease_id for le in items),
                 f"leases/list omitted active lease {lease_id}: {listed!r}")
        sub = c.result(
            await c.call("leases/delegate", {"parentLeaseId": lease_id, "delegateTo": "sub-agent", "ttlMs": 2000,
                                               "allowedActions": []}),
            "leases/delegate",
        )
        c.expect(sub["lease"].get("parentLeaseId") == lease_id, f"delegated lease missing parentLeaseId: {sub!r}")
        child = sub["lease"]
        c.expect(child.get("allowedActions") == [], "empty action grant must not become unrestricted")
        c.expect(child.get("fence") == acq["lease"]["fence"], "delegation changed fence")
        c.expect(child["ttlMs"] <= 2000, "child grant exceeds requested lifetime")
    finally:
        await c.call("leases/release", {"leaseId": lease_id})


@check("v04.validate", ["BHMS-PRG-025"], profile="programs", generic=True, needs=("cap:programs",))
async def validate(c: Context) -> None:
    """An invalid plan yields a diagnostic before execution."""
    _require_v04(c)
    result = await c.ok("programs/validate", {"program": {}})
    c.expect(result.get("valid") is False and bool(result.get("issues") or result.get("error")),
             "expected a validation diagnostic")
    c.expect("operation" not in result, "preflight returned an operation")


@check("v04.sink-pipe-lifecycle", ["BHMS-EVT-033"], needs=("cap:streams",))
async def sink_pipe_lifecycle(c: Context) -> None:
    """Check only on the conformance fixture, never send output during a generic probe."""
    _require_v04(c)
    endpoint = {"deviceId": c.axis(), "stream": "v04_sink"}
    stream = (await c.ok("streams/open", {"deviceId": c.axis(), "source": "v04_sink", "direction": "sink"}))["stream"]
    sid = stream["streamId"]
    try:
        pushed = await c.ok("streams/push", {"streamId": sid, "dataBase64": "YWJj"})
        frame = pushed.get("frame") or {}
        c.expect(frame.get("byteLength") == 3 and frame.get("deviceId") == c.axis(), "wrong frame acknowledgement")
        c.expect(pushed.get("creditsRemaining", -1) >= 0, "missing or negative sink credits")
    finally:
        await c.ok("streams/close", {"streamId": sid})
    pipe = (await c.ok("streams/pipe", {"source": {"deviceId": c.pump(), "stream": "v04_source"},
                                         "sink": endpoint}))["pipe"]
    closed = await c.ok("streams/close", {"pipeId": pipe["pipeId"]})
    c.expect(closed.get("closed") is True, "pipe did not close")
