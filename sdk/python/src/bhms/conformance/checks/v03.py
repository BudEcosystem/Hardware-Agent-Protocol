"""BHMS v0.3 (2026-12-15) strict conformance checks: blobs, streams, challenge-response reads, digests/topology, and v0.3 programs."""

from __future__ import annotations

import base64
import hashlib
import re
from typing import Any

from bhms.conformance.context import SETTLED, Context
from bhms.conformance.core import check
from bhms.conformance.wire import tested_version


def _require_v03(c: Context) -> None:
    if tested_version() < "2026-12-15":
        c.not_applicable(f"BHMS v0.3 check applies only to >= 2026-12-15 (testing {tested_version()})")


@check("v03.blobs-roundtrip", ["BHMS-EVT-031"], generic=True, needs=("cap:blobs",))
async def blobs_roundtrip(c: Context) -> None:
    """blobs/write, blobs/read (full and sliced), digest integrity, blobs/delete, and malformed base64 refusal."""
    _require_v03(c)
    payload = b"bhms-v03-conformance-blob-payload"
    b64 = base64.b64encode(payload).decode("ascii")
    wrote = c.result(await c.call("blobs/write", {"dataBase64": b64, "mediaType": "application/octet-stream"}), "blobs/write")
    blob = wrote.get("blob") or {}
    blob_id = blob.get("blobId")
    c.expect(isinstance(blob_id, str) and len(blob_id) > 0, f"blobs/write did not return a blobId: {wrote!r}")
    expected_digest = "sha256:" + hashlib.sha256(payload).hexdigest()
    c.expect(blob.get("byteLength") == len(payload), f"byteLength {blob.get('byteLength')} != {len(payload)}")
    c.expect(blob.get("digest") == expected_digest, f"digest {blob.get('digest')!r} != {expected_digest!r}")

    full = c.result(await c.call("blobs/read", {"blobId": blob_id}), "blobs/read full")
    c.expect(base64.b64decode(full.get("dataBase64", "")) == payload, "full blobs/read returned corrupted bytes")

    sliced = c.result(await c.call("blobs/read", {"blobId": blob_id, "offset": 5, "length": 3}), "blobs/read slice")
    c.expect(base64.b64decode(sliced.get("dataBase64", "")) == payload[5:8], "sliced blobs/read returned wrong slice")

    deleted = c.result(await c.call("blobs/delete", {"blobId": blob_id}), "blobs/delete")
    c.expect(deleted.get("deleted") is True, f"blobs/delete should return deleted=true, got {deleted!r}")

    c.refused(await c.call("blobs/read", {"blobId": blob_id}), "INVALID_ARGUMENT", what="blobs/read after delete")
    c.refused(await c.call("blobs/write", {"dataBase64": "!!!not-base64!!!", "mediaType": "application/octet-stream"}),
              "INVALID_ARGUMENT", what="blobs/write with invalid base64")


@check("v03.streams-lifecycle", ["BHMS-EVT-032"], generic=True, needs=("cap:streams",))
async def streams_lifecycle(c: Context) -> None:
    """streams/open, streams/stats, streams/pull, streams/close, and unknown stream refusal."""
    _require_v03(c)
    devices = await c.devices()
    online = [d["deviceId"] for d in devices if d.get("status") == "online"]
    if not online:
        c.not_applicable("no online device to open a stream against")
    device_id = online[0]

    opened = c.result(
        await c.call("streams/open", {"deviceId": device_id, "source": "v03_conformance",
                                      "delivery": "inline-base64", "maxBuffered": 4, "dropPolicy": "drop-oldest"}),
        "streams/open",
    )
    stream = opened.get("stream") or {}
    stream_id = stream.get("streamId")
    c.expect(isinstance(stream_id, str) and len(stream_id) > 0, f"streams/open missing streamId: {opened!r}")

    stats = c.result(await c.call("streams/stats", {"streamId": stream_id}), "streams/stats").get("stats") or {}
    c.expect(all(k in stats for k in ("produced", "delivered", "dropped", "buffered", "closed")),
             f"streams/stats missing counters: {stats!r}")

    pulled = c.result(await c.call("streams/pull", {"streamId": stream_id, "maxFrames": 4, "timeoutMs": 10}),
                      "streams/pull")
    c.expect(isinstance(pulled.get("frames"), list) and "dropped" in pulled and "closed" in pulled,
             f"unexpected streams/pull shape: {pulled!r}")

    closed = c.result(await c.call("streams/close", {"streamId": stream_id}), "streams/close")
    c.expect(closed.get("closed") is True, f"streams/close returned {closed!r}")

    c.refused(await c.call("streams/stats", {"streamId": "stream-does-not-exist-000"}),
              "INVALID_ARGUMENT", what="streams/stats for unknown streamId")


@check("v03.read-challenge-echo", ["BHMS-OBS-031"], generic=True)
async def read_challenge_echo(c: Context) -> None:
    """A supported challenged acquisition echoes the request nonce only on its own response."""
    _require_v03(c)
    devices = await c.devices()
    refused = 0
    for summary in devices:
        if summary.get("status") != "online":
            continue
        desc = await c.describe(summary["deviceId"])
        for pname, pspec in sorted((desc.get("properties") or {}).items()):
            if pspec.get("readEffect", "none") != "none" or pspec.get("requiresLease", False):
                continue
            params = {"deviceId": summary["deviceId"], "property": pname}
            nonce = c.unique("nonce")
            res = await c.call("properties/read", {**params, "challenge": nonce})
            if res.code in ("STALE", "UNSUPPORTED") and res.data.get("mayHaveActed") is False:
                # A push-only source or legacy Compact device can legitimately refuse.
                refused += 1
                continue
            obs = c.result(res, "properties/read with challenge").get("observation") or {}
            c.expect(obs.get("challenge") == nonce, f"expected echoed challenge {nonce!r}, got {obs.get('challenge')!r}")
            plain = c.result(await c.call("properties/read", params), "ordinary read after challenge")
            c.expect("challenge" not in (plain.get("observation") or {}), "ordinary read replayed a challenge")
            return
    if refused:
        c.skip(f"no challenged acquisition succeeded ({refused} STALE or UNSUPPORTED refusals)")
    c.not_applicable("no online non-transaction property to challenge")


@check("v03.effective-digest-and-topology", ["BHMS-DEV-072"], generic=True)
async def effective_digest_and_topology(c: Context) -> None:
    """DeviceDescription schemaDigest/effectiveDigest/topology fields match v0.3 structure."""
    _require_v03(c)
    devices = await c.devices()
    if not devices:
        c.not_applicable("no devices served")
    for summary in devices[:5]:
        desc = await c.describe(summary["deviceId"])
        for field in ("schemaDigest", "effectiveDigest"):
            if field in desc:
                val = desc[field]
                c.expect(isinstance(val, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", val) is not None,
                         f"{summary['deviceId']}.{field} invalid digest {val!r}")
        if "topology" in desc:
            topo = desc["topology"]
            c.expect(isinstance(topo, dict), f"{summary['deviceId']}.topology is not an object")
            for k in ("aliases", "partOf", "exclusiveWith"):
                if k in topo:
                    c.expect(isinstance(topo[k], dict), f"{summary['deviceId']}.topology.{k} is not an object")


@check("v03.programs-v3-control-flow", ["BHMS-PRG-024"], profile="programs", generic=True, needs=("cap:programs.v3",))
async def programs_v3_control_flow(c: Context) -> None:
    """Check loop termination and append order when a later parallel branch finishes first."""
    _require_v03(c)
    program: dict[str, Any] = {
        "bhmsProgram": "2026-12-15",
        "name": "v03_control_flow",
        "description": "Verify let, if/else, repeat/breakIf/appendTo, and finally",
        "input": {
            "type": "object",
            "additionalProperties": False,
            "required": ["n"],
            "properties": {"n": {"type": "integer", "x-bhms-unit": "1", "minimum": 1, "maximum": 10}},
        },
        "maxDurationMs": 5000,
        "cleanupDurationMs": 1000,
        "steps": [
            {"kind": "let", "expr": "${n} * 2 + 1", "saveAs": "doubled"},
            {
                "kind": "if",
                "predicate": {"op": "gt", "left": "${doubled}", "right": 3},
                "then": [{"kind": "let", "expr": 100, "saveAs": "then_val", "appendTo": "events"}],
                "else": [{"kind": "let", "expr": 0, "saveAs": "else_val", "appendTo": "events"}],
            },
            {
                "kind": "repeat",
                "times": 5,
                "as": "idx",
                "steps": [
                    {"kind": "let", "expr": "${idx}", "saveAs": "last_idx", "appendTo": "events"},
                    {"kind": "parallel", "branches": [
                        [{"kind": "sleep", "durationMs": 20},
                         {"kind": "let", "expr": "${idx} * 10 + 1", "saveAs": "first", "appendTo": "pairs"}],
                        [{"kind": "let", "expr": "${idx} * 10 + 2", "saveAs": "second", "appendTo": "pairs"}],
                    ]},
                    {"kind": "breakIf", "predicate": {"op": "ge", "left": "${idx}", "right": 1}},
                ],
            },
        ],
        "finally": [
            {"kind": "sleep", "durationMs": 5},
        ],
        "output": {
            "doubled": "${doubled}",
            "events": "${events}",
            "pairs": "${pairs}",
            "last": "${second}",
        },
    }
    res = await c.call("programs/run", {"program": program, "arguments": {"n": 2}}, timeout=30)
    op = c.result(res, "programs/run v0.3")["operation"]
    if op["state"] not in SETTLED:
        op = await c.settle(op["operationId"], 15)
    c.expect(op["state"] == "completed", f"v0.3 program ended {op['state']}: {op.get('error')}")
    out = op.get("result") or {}
    c.expect(out.get("doubled") == 5, f"expected doubled=5, got {out!r}")
    c.expect(out.get("events") == [100, 0, 1], f"expected [100, 0, 1], got {out.get('events')!r}")
    c.expect(out.get("pairs") == [1, 2, 11, 12] and out.get("last") == 12,
             f"parallel measurements lost or reordered across iterations: {out!r}")
