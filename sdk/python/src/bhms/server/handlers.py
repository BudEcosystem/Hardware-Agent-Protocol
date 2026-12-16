"""The method handlers of :class:`~bhms.server.server.DeviceServer`: one function per BHMS method.

Each handler authenticates the request (BHMS-SEC-001), applies the scope rules of §7.4 and delegates to the runtime.
The dispatcher (:class:`bhms.jsonrpc.Server`) has already checked ``_meta``, the protocol version, the capability and
the params shape, so ``params`` is the validated pydantic model and ``ctx.params`` the raw request params (used where
the spec digests a request exactly as sent).

Cancellation (BHMS-LIF-050): ``actions/invoke``, ``programs/run``, ``operations/cancel`` and ``stop`` are detached
when the client goes away — the work they started continues and is recorded. ``operations/wait``,
``subscriptions/listen`` and ``leases/acquire`` (whose wait grants nothing until it ends) are cancellable.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

from bhms.jsonrpc.dispatcher import Server as RpcServer
from bhms.jsonrpc.session import RequestContext
from bhms.protocol.errors import BhmsError
from bhms.protocol.observations import advance_age

if TYPE_CHECKING:
    from bhms.server.server import DeviceServer


def _limit(requested: int | None, maximum: int, default: int = 100) -> int:
    return min(requested or min(default, maximum), maximum)


def _capability_matches(pattern: str, capabilities: tuple[str, ...] | list[str]) -> bool:
    if pattern == "*":
        return True
    if pattern.endswith(".*"):
        prefix = pattern[:-1]
        return any(c.startswith(prefix) for c in capabilities)
    return pattern in capabilities


def word_score(text: str, haystack: Any) -> int:
    """How many words of ``text`` occur, ignoring case, in one of the strings of ``haystack`` (the word search of
    BHMS-DEV-013): the text is split at whitespace; one-character words are dropped when a longer word is present."""
    words = list(dict.fromkeys(text.casefold().split()))
    if any(len(word) > 1 for word in words):
        words = [word for word in words if len(word) > 1]
    folded = [str(item).casefold() for item in haystack]
    return sum(1 for word in words if any(word in item for item in folded))


def text_score(text: str, summary: dict[str, Any], device_id: str) -> int:
    """How many words of a ``devices/list`` ``text`` filter a device matches (§4.2, BHMS-DEV-013): :func:`word_score` over
    the device's id, name, summary, tags and capability ids. A device passes the filter when at least one word matches
    (any-word, OR); the count lets a bridge list the best match first."""
    return word_score(text, (device_id, summary["name"], summary["summary"], *summary["tags"], *summary["capabilities"]))


def summary_matches(flt: Any, summary: dict[str, Any], status: str, *, device_id: str | None = None) -> bool:
    """Whether a ``DeviceSummary`` satisfies a ``devices/list`` filter (capability, tag, status, free text; AND).

    Shared by :class:`~bhms.server.server.DeviceServer` and the gateway so both filter identically; the gateway passes
    the ``device_id`` it serves the device under (``<namespace>/<id>``), which is the id the text filter searches.
    """
    if flt is None:
        return True
    if flt.capability is not None and not _capability_matches(flt.capability, summary["capabilities"]):
        return False
    if flt.tag is not None and flt.tag not in summary["tags"]:
        return False
    if flt.status is not None and flt.status != status:
        return False
    return flt.text is None or text_score(flt.text, summary, device_id or summary["deviceId"]) > 0


async def read_batch(names: list[str], specs: Mapping[str, Any],
                     read: Callable[[str], Awaitable[dict[str, Any]]], *,
                     max_age_ms: int | None = None) -> dict[str, Any]:
    """Validate the entire selection first. Each map entry represents one acquisition at most."""
    if not names or len(names) > 64:
        raise BhmsError("INVALID_ARGUMENT", "properties must contain 1..64 property names", field="properties")
    for i, name in enumerate(names):
        if name not in specs:
            raise BhmsError("INVALID_ARGUMENT", f"unknown property {name!r}", field=f"properties[{i}]",
                            hint="describe the device to check available properties")
    observations = {}
    ready = {}
    consumed = False
    for name in dict.fromkeys(names):
        try:
            observations[name] = await read(name)
            ready[name] = time.monotonic()
        except BhmsError as exc:
            if consumed:
                raise BhmsError(exc.bhms_code, exc.message, field=exc.field, bound=exc.bound,
                                operation_id=exc.operation_id, may_have_acted=True, retry="never",
                                hint="An earlier read may have consumed a sample. Do not replay the batch.") from exc
            raise
        consumed |= specs[name].read_effect == "transaction"
    # Even a passive member expiring can make the whole batch unsafe to repeat.
    now = time.monotonic()
    for name, since in ready.items():
        observations[name] = advance_age(observations[name], since, now=now, max_age_ms=max_age_ms,
                                         validity_ms=getattr(specs[name], "validity_ms", None), transaction=consumed)
    return {"observations": observations}


def stream_endpoint(params: dict[str, Any], key: str) -> tuple[str, str]:
    """Validate the source or sink of a streams/pipe call before routing it."""
    value = params.get(key)
    if isinstance(value, dict):
        device, stream = value.get("deviceId"), value.get("stream")
        if isinstance(device, str) and device and isinstance(stream, str) and stream:
            return device, stream
    raise BhmsError("INVALID_ARGUMENT", f"{key}.{{deviceId,stream}} is required", field=key)


def unknown_device(device_id: str, visible: Any, *, field: str | None = "deviceId") -> BhmsError:
    """The ``UNKNOWN_DEVICE`` refusal for ``device_id``. ``visible`` are the ids the caller may read (empty when it may
    read none, BHMS-DEV-010): ids that equal the request ignoring case, or that end in ``/<request>`` (the same device
    behind a gateway namespace), are named in ``hint`` and listed in ``bound``."""
    wanted = device_id.casefold()
    candidates = sorted(v for v in visible if v.casefold() == wanted or v.casefold().endswith("/" + wanted))[:5]
    if candidates:
        return BhmsError("UNKNOWN_DEVICE", f"no device {device_id!r}", field=field, bound=candidates,
                         hint=f"did you mean {' or '.join(candidates)}? devices/list shows the devices you can use")
    return BhmsError("UNKNOWN_DEVICE", f"no device {device_id!r}", field=field,
                     hint="devices/list shows the devices you can use")


def register(srv: DeviceServer, rpc: RpcServer) -> None:  # noqa: C901 - one closure per method, registered together
    """Register every BHMS method of ``srv`` on ``rpc``."""
    from bhms.server.server import _wait_error, decode_cursor, encode_cursor

    rpc.connection_streams = True

    # ------------------------------------------------------------------ devices

    async def devices_list(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if not principal.can_read:
            return {"devices": []}  # BHMS-DEV-010: nothing reveals hidden devices
        limit = _limit(params.limit, srv.max_page_size)
        after = decode_cursor("d", params.cursor) if params.cursor is not None else None
        matches = []
        for dev in sorted(srv.devices.values(), key=lambda d: d.device_id):
            if after is not None and dev.device_id <= after:
                continue
            status = dev.status
            summary = dev.summary(status)
            if not summary_matches(params.filter, summary, status):
                continue
            matches.append(summary)
            if len(matches) > limit:
                break
        result: dict[str, Any] = {"devices": matches[:limit]}
        if len(matches) > limit:
            result["nextCursor"] = encode_cursor("d", matches[limit - 1]["deviceId"])
        return result

    async def devices_describe(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        did = params["deviceId"] if isinstance(params, dict) else params.device_id
        expected_digest = params.get("digest") if isinstance(params, dict) else params.digest
        dev = srv.visible_device(principal, did)
        description = dev.description()
        if expected_digest is not None and expected_digest != description["digest"]:
            raise BhmsError("STALE", f"{dev.device_id}'s description changed", field="digest",
                            bound=description["digest"],
                            hint="describe again without digest and update your cached copy (BHMS-DEV-022)")
        sections = raw_p.get("sections")
        names = raw_p.get("names")
        if isinstance(sections, list) and sections:
            allowed_sec = set(sections)
            filtered = dict(description)
            if "actions" not in allowed_sec:
                filtered["actions"] = {}
            elif isinstance(names, list):
                filtered["actions"] = {k: v for k, v in description["actions"].items() if k in names}
            if "properties" not in allowed_sec:
                filtered["properties"] = {}
            elif isinstance(names, list):
                filtered["properties"] = {k: v for k, v in description["properties"].items() if k in names}
            if "events" not in allowed_sec:
                filtered.pop("events", None)
            if "topology" not in allowed_sec:
                filtered.pop("topology", None)
            if "mediation" not in allowed_sec:
                filtered.pop("mediation", None)
            return {"description": filtered}
        return {"description": description}

    async def properties_read(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if params.properties is not None:
            params = ctx.params
            did = params.get("deviceId")
            dev = srv.visible_device(principal, did)
            async def read_one(pname: str) -> dict[str, Any]:
                return await srv.observations.read(
                    dev, pname,
                    max_age_ms=params.get("maxAgeMs"),
                    fresh=params.get("fresh"),
                    principal=principal,
                    lease_id=params.get("leaseId"),
                    challenge=params.get("challenge"),
                )
            return await read_batch(params["properties"], dev.properties, read_one, max_age_ms=params.get("maxAgeMs"))
        dev = srv.visible_device(principal, params.device_id)
        observation = await srv.observations.read(dev, params.property, max_age_ms=params.max_age_ms,
                                                  fresh=params.fresh, principal=principal,
                                                  lease_id=params.lease_id, challenge=params.challenge)
        return {"observation": observation}

    # ------------------------------------------------------------------ operations

    async def actions_invoke(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        if raw_p.get("dryRun") is True:
            # v0.4 dryRun preflight: run every admission check with zero mutation or physical dispatch.
            did = raw_p.get("deviceId", "")
            act = raw_p.get("action", "")
            args = raw_p.get("arguments") or {}
            device, spec = srv.executor.resolve(principal, did, act)
            if raw_p.get("descriptionDigest") is not None and raw_p["descriptionDigest"] != device.digest:
                raise BhmsError("STALE", f"{device.device_id}'s description changed since you read it",
                                field="descriptionDigest", bound=device.digest,
                                hint="fetch devices/describe again and re-plan")
            admitted = srv.executor.admit_arguments(principal, device, spec, args)
            if raw_p.get("require") is not None and spec.completion_evidence != "measured":
                raise BhmsError("UNSUPPORTED", f"{device.device_id}/{spec.name} cannot verify its effect",
                                field="require")
            srv.executor.check_lease(principal, device, spec, raw_p.get("leaseId"))
            srv.executor.check_state(device, spec)
            if spec.requires_fresh:
                await srv.observations.require_fresh(device, spec.requires_fresh, principal, raw_p.get("leaseId"),
                                                     allow_transactions=False)
                srv.executor.check_lease(principal, device, spec, raw_p.get("leaseId"))
                srv.executor.check_state(device, spec)
            charges = srv.budgets.charges(principal, "dry-run", device.device_id, spec.name, admitted, spec.input)
            return {
                "admitted": True,
                "deviceId": device.device_id,
                "action": spec.name,
                "admittedArguments": admitted,
                "requiredResources": list(spec.resources),
                "requiresLease": bool(spec.requires_lease),
                "projectedCharges": charges.projected_charges() if charges else [],
            }
        rec, replayed = await srv.invoke(principal, params, ctx.params)
        if params.wait_ms:
            rec = await srv.journal.wait(rec, params.wait_ms / 1000)
        return {"operation": srv.journal.view(rec), "replayed": replayed}

    async def operations_get(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        return {"operation": srv.journal.view(srv.operation_for(principal, params.operation_id), history=True)}

    async def operations_wait(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if params.timeout_ms > srv.max_wait_ms:
            raise _wait_error("timeoutMs", params.timeout_ms, srv.max_wait_ms)
        rec = srv.operation_for(principal, params.operation_id)
        rec = await srv.journal.wait(rec, params.timeout_ms / 1000)
        return {"operation": srv.journal.view(rec, history=True)}

    async def operations_list(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        page, cursor = srv.journal.list(principal=None if principal.operations_all else principal.id,
                                        limit=_limit(params.limit, srv.max_page_size), after=params.cursor,
                                        device_id=params.device_id, state=params.state,
                                        parent_id=params.parent_operation_id)
        result: dict[str, Any] = {"operations": page}
        if cursor is not None:
            result["nextCursor"] = cursor
        return result

    async def operations_cancel(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        rec = srv.journal.get(params.operation_id)
        if rec is None or not srv.journal.observable(rec):
            raise BhmsError("INVALID_ARGUMENT", f"no operation {params.operation_id!r}", field="operationId",
                            hint="use an operationId returned to you")
        if rec.principal != principal.id and not principal.admin:
            raise BhmsError("UNAUTHORIZED", "only the principal that created an operation (or admin) may cancel it",
                            field="operationId", hint="ask its owner, or use stop if the device must halt "
                                                      "(BHMS-OPS-054)")
        if rec.op["kind"] == "program":
            await srv.programs.cancel(rec, params.reason)
        else:
            srv.executor.cancel(rec, params.reason)
        return {"operation": srv.journal.view(rec)}

    async def operations_resolve(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        rec = await srv.resolve(principal, params.operation_id, params.resolution)
        return {"operation": srv.journal.view(rec, history=True)}

    async def stop(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        return {"stops": await srv.stopper.stop(principal, params)}

    async def listen(params: Any, ctx: RequestContext) -> Any:
        principal = srv.authenticate(ctx)
        return srv.subscriptions.listen(principal, params, ctx)

    # ------------------------------------------------------------------ leases

    def _lease_principal(ctx: RequestContext) -> Any:
        principal = srv.authenticate(ctx)
        if not principal.has("lease"):
            raise BhmsError("UNAUTHORIZED", "leases need the lease scope", hint="missing scope lease")
        return principal

    async def leases_acquire(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = _lease_principal(ctx)
        if isinstance(params, dict):
            lease = await srv.leases.acquire(
                principal, params["resources"], params["ttlMs"], params.get("waitMs"),
                priority=int(params.get("priority", 0)),
            )
        else:
            lease = await srv.leases.acquire(principal, params.resources, params.ttl_ms, params.wait_ms,
                                             priority=int(getattr(params, "priority", None) or 0))
        return {"lease": lease.wire()}

    async def leases_renew(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = _lease_principal(ctx)
        return {"lease": srv.leases.renew(principal, params.lease_id, params.ttl_ms).wire()}

    async def leases_release(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = _lease_principal(ctx)
        return {"lease": srv.leases.release(principal, params.lease_id).wire()}

    async def leases_delegate(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = _lease_principal(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        parent_id = raw_p.get("parentLeaseId") or raw_p.get("leaseId")
        delegate_to = raw_p.get("delegateTo") or raw_p.get("toPrincipal")
        if not isinstance(parent_id, str) or not isinstance(delegate_to, str) or not delegate_to:
            raise BhmsError("INVALID_ARGUMENT", "parentLeaseId and delegateTo are required")
        sub = srv.leases.delegate(
            principal,
            parent_id,
            delegate_to=delegate_to,
            resources=raw_p.get("resources"),
            ttl_ms=raw_p.get("ttlMs"),
            allowed_actions=raw_p.get("allowedActions"),
        )
        return {"lease": sub.wire()}

    async def leases_list(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "leases/list needs read scope")
        res = srv.leases.list_leases(principal)
        if params.resource:
            res["leases"] = [lease for lease in res["leases"] if params.resource in lease["resources"]]
        return res

    # ------------------------------------------------------------------ events

    async def events_read(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "events/read needs the read scope", hint="missing scope read")
        # read is one global scope in v0.1, so every device event is visible to a reader (BHMS-EVT-013)
        events, cursor, gap = srv.events.read(after=params.after, limit=_limit(params.limit, srv.max_page_size),
                                              device_id=params.device_id, types=params.types)
        return {"events": events, "cursor": cursor, "gap": gap}

    # ------------------------------------------------------------------ programs

    async def programs_run(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if params.wait_ms is not None and params.wait_ms > srv.max_wait_ms:
            raise _wait_error("waitMs", params.wait_ms, srv.max_wait_ms)
        rec, replayed = await srv.programs.run(principal, params, ctx.params)
        if params.wait_ms:
            rec = await srv.journal.wait(rec, params.wait_ms / 1000)
        return {"operation": srv.journal.view(rec), "replayed": replayed}

    async def programs_register(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        return {"info": await srv.programs.register(principal, ctx.params["program"])}

    async def programs_get(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        program, info = srv.programs.get(principal, params.digest)
        return {"program": program, "info": info}

    async def programs_list(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        infos, cursor = srv.programs.list(principal, params.cursor, _limit(params.limit, srv.max_page_size))
        result: dict[str, Any] = {"programs": infos}
        if cursor is not None:
            result["nextCursor"] = cursor
        return result

    async def programs_validate(params: Any, ctx: RequestContext) -> dict[str, Any]:
        from bhms.protocol.canonical import digest as compute_digest

        principal = srv.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        prog = raw_p.get("program")
        if not isinstance(prog, dict):
            raise BhmsError("INVALID_ARGUMENT", "program object is required", field="program")
        try:
            srv.programs.validate_only(principal, prog, arguments=raw_p.get("arguments"))
            return {"valid": True, "digest": compute_digest(prog), "issues": []}
        except BhmsError as exc:
            return {"valid": False, "issues": [{"bhmsCode": exc.bhms_code, "field": exc.field,
                                                "message": exc.message, "hint": exc.hint}]}

    # ------------------------------------------------------------------ manuals (v0.4)

    def _served_desc_for_manual(dev: Any, principal: Any) -> dict[str, Any]:
        import copy

        desc = copy.deepcopy(dev.description())
        actions = desc.get("actions") or {}
        filtered: dict[str, Any] = {}
        for aname, aspec in actions.items():
            if not principal.can_invoke(dev.device_id, aname, dev.capabilities, aspec.get("effect") == "hazardous"):
                continue
            pbounds = principal.bounds_for(dev.device_id, aname)
            if pbounds:
                from bhms.server.validation import effective_bounds

                props = (aspec.get("input") or {}).get("properties") or {}
                for member, bound in pbounds.items():
                    if member in props:
                        props[member] = effective_bounds(props[member], bound)
            filtered[aname] = aspec
        desc["actions"] = filtered
        desc["effectiveDigest"] = dev.effective_digest(principal)
        return desc

    async def manuals_toc(params: Any, ctx: RequestContext) -> dict[str, Any]:
        from bhms.runtime.budgets import principal_wire

        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "manuals/toc needs read scope")
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        did = raw_p.get("deviceId")
        pw = principal_wire(principal, srv.budgets)
        topo_wire = srv.topology().wire()
        if did:
            dev = srv.visible_device(principal, did)
            desc = _served_desc_for_manual(dev, principal)
            return srv.manuals.toc_device(
                desc, principal_id=principal.id, scopes=principal.scopes,
                budgets=pw.get("budgets"), topology=topo_wire,
                all_action_names=set(dev.actions),
            )
        summaries = [d.summary(d.status) for d in sorted(srv.devices.values(), key=lambda x: x.device_id)]
        return srv.manuals.toc_server(
            summaries, principal_id=principal.id, scopes=principal.scopes,
            budgets=pw.get("budgets"), topology=topo_wire, instructions=srv.instructions,
        )

    async def manuals_read(params: Any, ctx: RequestContext) -> dict[str, Any]:
        from bhms.runtime.budgets import principal_wire

        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "manuals/read needs read scope")
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        did = raw_p.get("deviceId")
        sections = raw_p.get("sections") or ["enforced_constraints", "overview"]
        if not isinstance(sections, list) or not all(isinstance(s, str) for s in sections):
            raise BhmsError("INVALID_ARGUMENT", "sections must be a list of section id strings", field="sections")
        pw = principal_wire(principal, srv.budgets)
        topo_wire = srv.topology().wire()
        if did:
            dev = srv.visible_device(principal, did)
            desc = _served_desc_for_manual(dev, principal)
            return srv.manuals.read_device(
                desc, sections, principal_id=principal.id, scopes=principal.scopes,
                budgets=pw.get("budgets"), topology=topo_wire,
                all_action_names=set(dev.actions),
            )
        summaries = [d.summary(d.status) for d in sorted(srv.devices.values(), key=lambda x: x.device_id)]
        return srv.manuals.read_server(
            summaries, sections, principal_id=principal.id, scopes=principal.scopes,
            budgets=pw.get("budgets"), topology=topo_wire, instructions=srv.instructions,
        )

    # ------------------------------------------------------------------ blobs & streams

    async def blobs_write(params: Any, ctx: RequestContext) -> dict[str, Any]:
        import base64
        import binascii

        principal = srv.authenticate(ctx)
        if not principal.can_blob_write:
            raise BhmsError("UNAUTHORIZED", "blobs/write requires blobs:write, invoke, or admin scope",
                            hint="missing scope blobs:write or invoke (BHMS-STR-002)")
        try:
            raw = base64.b64decode(params.data_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise BhmsError("INVALID_ARGUMENT", f"invalid base64 payload: {exc}", field="dataBase64",
                            hint="pass standard base64-encoded bytes") from None
        return {"blob": srv.blobs.write(raw, params.media_type, ttl_ms=params.ttl_ms, creator=principal.id)}

    async def blobs_read(params: Any, ctx: RequestContext) -> dict[str, Any]:
        import base64

        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "blobs/read needs the read scope", hint="missing scope read")
        desc, raw = srv.blobs.read(params.blob_id, offset=params.offset, length=params.length)
        return {"blob": desc, "dataBase64": base64.b64encode(raw).decode("ascii")}

    async def blobs_delete(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "blobs/delete needs authentication", hint="missing scope")
        return {"deleted": srv.blobs.delete(params.blob_id, principal_id=principal.id, is_admin=principal.admin)}

    def admit_sink(principal: Any, sid: str) -> Any:
        """The same authorization and lease rules apply to JSON and binary frames."""
        srv.streams.require_owner(sid, principal.id)
        st = srv.streams.get_stream(sid)
        if st is None:
            raise BhmsError("INVALID_ARGUMENT", f"no stream {sid!r}", field="streamId")
        if not principal.can_write_stream(st.device_id, st.source):
            raise BhmsError("UNAUTHORIZED", f"streams/push requires write permission on {st.device_id}/{st.source}",
                            hint=f"grant invoke:{st.device_id}/{st.source} or streams:write")
        if st.lease_id is not None and principal.id != st.principal_id:
            raise BhmsError("UNAUTHORIZED", "only the lease holder may write to this sink")
        dev = srv.visible_device(principal, st.device_id)
        srv.leases.admit(principal, st.lease_id, dev.resources, required=False,
                         action_ref=f"{st.device_id}/{st.source}")
        return st

    async def streams_open(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else (params if isinstance(params, dict) else {})
        device_id = raw_p.get("deviceId") if isinstance(params, dict) else params.device_id
        source = raw_p.get("source") if isinstance(params, dict) else params.source
        delivery = raw_p.get("delivery", "inline-base64") if isinstance(params, dict) else params.delivery
        max_buffered = raw_p.get("maxBuffered", 16) if isinstance(params, dict) else params.max_buffered
        drop_policy = raw_p.get("dropPolicy", "drop-oldest") if isinstance(params, dict) else params.drop_policy
        mime_type = raw_p.get("mimeType") if isinstance(params, dict) else params.mime_type
        direction = raw_p.get("direction", "source")
        lease_id = raw_p.get("leaseId")
        on_lease_loss = raw_p.get("onLeaseLoss", "blank")
        if not isinstance(device_id, str) or not isinstance(source, str):
            raise BhmsError("INVALID_ARGUMENT", "deviceId and source are required", field="deviceId")
        if direction in ("sink", "duplex"):
            if not principal.can_write_stream(device_id, source):
                raise BhmsError("UNAUTHORIZED", f"sink stream {device_id}/{source} requires write permission",
                                hint=f"grant invoke:{device_id}/{source} or streams:write")
            dev = srv.visible_device(principal, device_id)
            srv.leases.admit(principal, lease_id, dev.resources, required=False, action_ref=f"{device_id}/{source}")
        else:
            if not principal.can_read:
                raise BhmsError("UNAUTHORIZED", "streams/open needs the read scope", hint="missing scope read")
            dev = srv.visible_device(principal, device_id)

        on_frame = None
        transport = getattr(ctx.session, "transport", None)
        if delivery == "unix-shm":
            raise BhmsError("UNSUPPORTED", "this connection cannot transfer a shared memory descriptor",
                            field="delivery", hint="use inline-base64 or blob-ref")
        if delivery == "ws-binary":
            if not hasattr(transport, "send_binary"):
                raise BhmsError("UNSUPPORTED", "binary delivery requires a WebSocket", field="delivery",
                                hint="use inline-base64 or blob-ref over other connections")
            from bhms.transport.websocket import decode_ws_binary_frame_ex, encode_ws_binary_frame

            async def _ws_push(frame: dict[str, Any], raw: bytes) -> None:
                active = srv.authenticate(ctx)
                if not active.can_read or active.id != principal.id or ctx.session.closed:
                    return
                await transport.send_binary(encode_ws_binary_frame(
                    frame["streamId"], frame["sequence"], frame["mediaType"], raw, pts_ns=frame.get("ptsNs")
                ))

            on_frame = _ws_push
            if direction in ("sink", "duplex") and not getattr(transport, "_bhms_stream_sink_installed", False):
                prev_on_binary = getattr(transport, "on_binary", None)

                async def _ws_ingest(data: bytes) -> None:
                    from bhms.transport.base import TransportClosed

                    if len(data) >= 2 and data[:2] == b"BR" and prev_on_binary is not None:
                        res = prev_on_binary(data)
                        if hasattr(res, "__await__"):
                            await res
                        return
                    try:
                        sid, _seq, mime, payload, pts_ns, _flags = decode_ws_binary_frame_ex(data)
                        active = srv.authenticate(ctx)
                        st = admit_sink(active, sid)
                        if st.principal_id != active.id or st.binary_session is not ctx.session:
                            raise BhmsError("UNAUTHORIZED", "binary frame has no matching sink")
                        await srv.streams.push_sink(sid, payload, media_type=mime, pts_ns=pts_ns)
                    except (BhmsError, ValueError) as exc:
                        # There is no JSON-RPC request ID to which a binary refusal can be sent.
                        raise TransportClosed("binary stream frame refused") from exc

                transport.on_binary = _ws_ingest
                transport._bhms_stream_sink_installed = True

        desc = srv.streams.open(
            dev.device_id, source,
            delivery=delivery, max_buffered=max_buffered,
            drop_policy=drop_policy, mime_type=mime_type,
            direction=direction, principal_id=principal.id,
            lease_id=lease_id, on_lease_loss=on_lease_loss, on_frame=on_frame,
        )
        if delivery == "ws-binary" or raw_p.get("closeOnDisconnect"):
            srv.streams.bind_session(desc["streamId"], ctx.session)
        if raw_p.get("closeOnDisconnect"):
            desc["closeOnDisconnect"] = True
        return {"stream": desc}

    async def streams_pull(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "streams/pull needs the read scope", hint="missing scope read")
        srv.streams.require_owner(params.stream_id, principal.id)
        return await srv.streams.pull(
            params.stream_id,
            max_frames=params.max_frames or 16,
            timeout_ms=params.timeout_ms or 0,
        )

    async def streams_push(params: Any, ctx: RequestContext) -> dict[str, Any]:
        import base64
        import binascii

        principal = srv.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        sid = raw_p.get("streamId")
        if not isinstance(sid, str) or not sid:
            raise BhmsError("INVALID_ARGUMENT", "streamId is required", field="streamId")
        admit_sink(principal, sid)
        media_type = params.media_type
        if params.blob_id is not None:
            if not principal.can_read:
                raise BhmsError("UNAUTHORIZED", "reading a blob requires read scope")
            desc, raw = srv.blobs.read(params.blob_id)
            media_type = media_type or desc["mediaType"]
        else:
            try:
                raw = base64.b64decode(params.data_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise BhmsError("INVALID_ARGUMENT", f"invalid base64 payload: {exc}", field="dataBase64") from None
        return await srv.streams.push_sink(
            sid, raw,
            media_type=media_type,
            pts_ns=raw_p.get("ptsNs"),
            metadata=raw_p.get("metadata"),
            eos=bool(raw_p.get("eos", False)),
        )

    async def streams_pipe(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        src_dev, src_name = stream_endpoint(raw_p, "source")
        snk_dev, snk_name = stream_endpoint(raw_p, "sink")
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "streams/pipe needs read scope on source")
        if not principal.can_write_stream(snk_dev, snk_name):
            raise BhmsError("UNAUTHORIZED", f"streams/pipe needs write permission on {snk_dev}/{snk_name}",
                            hint=f"grant invoke:{snk_dev}/{snk_name} or streams:write")
        srv.visible_device(principal, src_dev)
        sdev = srv.visible_device(principal, snk_dev)
        lease_id = raw_p.get("leaseId")
        srv.leases.admit(principal, lease_id, sdev.resources, required=False, action_ref=f"{snk_dev}/{snk_name}")
        info = await srv.streams.pipe(
            src_dev, src_name, snk_dev, snk_name,
            on_source_lost=raw_p.get("onSourceLost", "blank"),
            max_buffered=int(raw_p.get("maxBuffered", 8)),
            principal_id=principal.id, lease_id=lease_id,
        )
        return {"pipe": info}

    async def streams_stats(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "streams/stats needs the read scope", hint="missing scope read")
        srv.streams.require_owner(params.stream_id, principal.id)
        return {"stats": srv.streams.stats(params.stream_id)}

    async def streams_close(params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = srv.authenticate(ctx)
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "streams/close needs the read scope", hint="missing scope read")
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        if isinstance(raw_p.get("pipeId"), str):
            return {"closed": await srv.streams.close_pipe(raw_p["pipeId"], principal_id=principal.id)}
        srv.streams.require_owner(params.stream_id, principal.id)
        return {"closed": await srv.streams.close(params.stream_id)}

    table = {
        "devices/list": devices_list, "devices/describe": devices_describe, "properties/read": properties_read,
        "actions/invoke": actions_invoke, "operations/get": operations_get, "operations/wait": operations_wait,
        "operations/list": operations_list, "operations/cancel": operations_cancel,
        "operations/resolve": operations_resolve, "stop": stop,
        "subscriptions/listen": listen, "leases/acquire": leases_acquire, "leases/renew": leases_renew,
        "leases/release": leases_release, "leases/delegate": leases_delegate, "leases/list": leases_list,
        "events/read": events_read, "programs/run": programs_run,
        "programs/register": programs_register, "programs/get": programs_get, "programs/list": programs_list,
        "programs/validate": programs_validate,
        "manuals/toc": manuals_toc, "manuals/read": manuals_read,
        "blobs/write": blobs_write, "blobs/read": blobs_read, "blobs/delete": blobs_delete,
        "streams/open": streams_open, "streams/pull": streams_pull, "streams/push": streams_push,
        "streams/pipe": streams_pipe, "streams/stats": streams_stats, "streams/close": streams_close,
    }
    for method, handler in table.items():
        rpc.register(method, handler, cancellable=True if method == "leases/acquire" else None)


__all__ = ["register", "summary_matches", "text_score", "unknown_device", "word_score"]
