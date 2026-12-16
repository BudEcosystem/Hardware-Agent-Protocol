"""Admission and execution of action operations (spec/bhms/06-operations.md §6.5–6.9, 04-devices.md BHMS-DEV-030).

:class:`Executor` turns an admitted request into physical work and records every outcome in the
:class:`~bhms.runtime.operations.Journal`:

* **Admission** (§6.5 steps 3–10, after the key lookup done by the caller): resolve device/action (``UNKNOWN_DEVICE``,
  ``UNKNOWN_ACTION``), authorize (``UNAUTHORIZED``), description pin (``STALE``), arguments and envelope
  (:class:`~bhms.server.validation.ArgumentValidator`), ``require`` (``UNSUPPORTED``), lease (BHMS-LSE-010, BHMS-LSE-014), device
  reachability (``DEVICE_UNAVAILABLE``), unresolved ``unknown`` operations on the same resources (``STALE`` naming the
  operation, BHMS-OPS-042), ``requiresFresh`` (BHMS-OBS-030), capacity (``BUSY``), the caller's cumulative budgets
  (:mod:`bhms.runtime.budgets`, BHMS-AUTH-032). Only then is the operation written, with its budget reservation.
* **Queueing**: operations whose resources are in use wait in ``accepted`` in FIFO order per resource (they can be
  cancelled without effect, BHMS-OPS-050). The ``accepted`` record is a (group-committed) barrier: it is durable before
  it is answered or observed (§6.5 step 10, Ruling R57), so a power loss can only reject it, never lose it. A deadline that passes while queued rejects them (BHMS-OPS-070).
* **Dispatch**: time-dependent checks are repeated immediately before dispatch (BHMS-OPS-041; failure → ``rejected``,
  ``effect: none``); ``dispatching`` is committed as a deferred barrier (group commit, :mod:`bhms.runtime.store`) and
  the execution is registered at once, so ``stop``, cancellation and the duration bound reach it from that instant; the
  handler is called only once the ``fdatasync`` covering that commit has returned (BHMS-OPS-003), and the reply to the
  invoke is not sent before then either. When the record cannot be written, or cannot be made durable, nothing is
  dispatched: the operation is ``rejected`` (write failed) or ``failed`` with ``mayHaveActed: false`` and the proof that
  the handler was never called (sync failed). A stop, cancellation or bound that arrives before the handler is called
  ends the operation without calling it (``effect: none``).
* **Execution**: the handler runs as a task that no request owns — a client disconnect never cancels it
  (BHMS-LIF-050). Return → ``completed`` (result validated against ``output``, BHMS-OPS-008; ``verified`` only with
  measured evidence from ``ctx.verify``, BHMS-OPS-006/007); :class:`~bhms.server.context.Canceled` → ``canceled``;
  :class:`~bhms.server.context.DeviceFault` → ``failed``/``DEVICE_FAULT``; anything else → ``unknown`` (BHMS-OPS-004).
* **Duration bounds** (BHMS-DEV-030, BHMS-OPS-071): at the earlier of ``maxDurationMs`` and the client deadline a
  cancellable action gets ``ctx.cancelled`` and a grace period, then ends ``failed``/``DEADLINE_EXCEEDED``; without
  observed termination (or without cancel support) it becomes ``unknown`` and a later handler return is recorded as a
  reconciliation to ``failed`` — never ``completed``.
* **Lease loss** (BHMS-LSE-012) applies the action's ``onLeaseLoss``.

Thread-safety: one event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bhms.protocol.canonical import canonical
from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import InvalidTransition, OperationRecord, now_ns, unknown_error
from bhms.runtime.resolution import INVALID_RESOLUTION_HINT, record_operator_resolution
from bhms.runtime.results import check_result
from bhms.runtime.store import StoreError
from bhms.server.context import DEVICE_LOSS, ActionContext, Canceled, DeviceFault, Reconciled
from bhms.server.decorators import ActionSpec

if TYPE_CHECKING:
    from bhms.runtime.authority import Principal
    from bhms.runtime.leases import Lease
    from bhms.server.device import Device
    from bhms.server.server import DeviceServer

log = logging.getLogger("bhms.executor")


@dataclass
class Execution:
    """A dispatched operation whose handler is (or was) running."""

    server: DeviceServer
    device: Device
    spec: ActionSpec
    rec: OperationRecord
    admitted: dict[str, Any]
    deadline: float
    bound_ms: int
    bound_kind: str
    principal: Principal
    waiting_bus: bool = False
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    cancel_reason: str | None = None
    task: asyncio.Task[None] | None = None
    timer: asyncio.TimerHandle | None = None
    grace: asyncio.TimerHandle | None = None
    deadline_hit: bool = False
    called: bool = False  # the handler was called (before that, provably nothing was sent to the device)
    stop_confirmed: bool = False  # a confirmed stop covered this operation (BHMS-OPS-042)
    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    confirmed: list[bool] = field(default_factory=list)
    loop: asyncio.AbstractEventLoop = field(default_factory=asyncio.get_running_loop)
    loop_thread: int = field(default_factory=threading.get_ident)

    def interrupt_wait(self) -> None:
        """Wake only a task waiting on bus acquisition. Never cancel a running driver or the journal barrier."""
        if self.waiting_bus and self.task is not None:
            self.task.cancel()

    def mark_running(self, detail: str | None) -> None:
        if self.rec.state == "dispatching":
            self.server.journal.transition(self.rec, "running", detail=detail)

    def add_evidence(self, prop: str, observation: dict[str, Any], confirmed: bool) -> None:
        self.evidence[prop] = observation
        self.confirmed.append(confirmed)


@dataclass
class _Queued:
    device: Device
    spec: ActionSpec
    admitted: dict[str, Any]
    principal: Principal
    timer: asyncio.TimerHandle | None = None


class Executor:
    """Admission, queueing, dispatch and execution of action operations for one server."""

    def __init__(self, server: DeviceServer, *, queue_limit: int = 64, cancel_grace_ms: int = 1000) -> None:
        self.server = server
        self.queue_limit = queue_limit
        self.cancel_grace_ms = cancel_grace_ms
        self._waiting: list[OperationRecord] = []
        self._queued: dict[str, _Queued] = {}
        self._unsettled: dict[str, OperationRecord] = {}  # dispatched ops whose settlement could not be journaled
        self._retry: asyncio.TimerHandle | None = None
        self._pending: dict[str, OperationRecord] = {}  # popped from _waiting, pre-dispatch checks in flight
        self._dispatching: dict[str, asyncio.Task[Any]] = {}  # the task running those checks, per operation
        self._busy: dict[str, str] = {}
        self._running: dict[str, Execution] = {}
        self._inhibited: dict[str, set[str]] = {}
        self.tasks: set[asyncio.Task[Any]] = set()
        journal = server.journal
        journal.on_unknown.append(self._on_unknown)
        journal.on_settled.append(self._on_settled)

    # ------------------------------------------------------------------ inhibition (BHMS-OPS-042)

    def load_inhibitions(self) -> None:
        """Rebuild the unknown-operation inhibition from the journal (after a restart)."""
        for row in self.server.store.operations_in_states(["unknown"]):
            if row.record.get("kind") == "action":
                rec = self.server.journal.get(row.id)
                if rec is not None:
                    self._on_unknown(rec)

    def _on_unknown(self, rec: OperationRecord) -> None:
        if rec.op["kind"] != "action" or rec.private.get("effectClass", "none") == "none" \
                or rec.private.get("inhibitionLifted"):
            return
        for resource in rec.resources:
            self._inhibited.setdefault(resource, set()).add(rec.id)

    def _on_settled(self, rec: OperationRecord) -> None:
        if rec.terminal:
            self.lift_inhibition(rec)

    def confirm_stop(self, device_id: str) -> None:
        """A confirmed stop covers the device's running operations: if one ends ``unknown``, it does not inhibit."""
        for execution in self._running.values():
            if execution.device.device_id == device_id:
                execution.stop_confirmed = True

    def lift_inhibition(self, rec: OperationRecord) -> None:
        for resource in rec.resources:
            ids = self._inhibited.get(resource)
            if ids is not None:
                ids.discard(rec.id)
                if not ids:
                    del self._inhibited[resource]

    def inhibiting(self, resources: tuple[str, ...]) -> str | None:
        """The id of an unresolved ``unknown`` operation on any of ``resources``, if one exists."""
        if not self._inhibited or not resources:
            return None
        topology = self.server.topology()
        for resource, ids in self._inhibited.items():
            if ids and topology.overlaps(resources, (resource,)):
                return sorted(ids)[0]
        return None

    def _hold_unsettled(self, rec: OperationRecord, *, lifted: bool = False) -> None:
        """A settlement could not be journaled: the device acted but the record is not durable. Keep the resources
        inhibited in memory (no new work is admitted on them) and keep trying to record ``unknown`` (BHMS-OPS-004/042)."""
        if rec.state not in ("dispatching", "running"):
            return
        self._unsettled[rec.id] = rec
        if lifted:
            rec.private = {**rec.private, "inhibitionLifted": True}  # persisted with the unknown record
        else:
            for resource in rec.resources:
                self._inhibited.setdefault(resource, set()).add(rec.id)
        if self._retry is None:
            self._retry = asyncio.get_running_loop().call_later(1.0, self._retry_unsettled)

    def _retry_unsettled(self) -> None:
        self._retry = None
        self.flush_unsettled()
        if self._unsettled:
            self._retry = asyncio.get_running_loop().call_later(1.0, self._retry_unsettled)

    def flush_unsettled(self) -> None:
        """Durably record ``unknown`` for operations held by :meth:`_hold_unsettled`, as soon as the journal allows."""
        for rec in list(self._unsettled.values()):
            if rec.state in ("dispatching", "running"):
                try:
                    self.server.journal.transition(rec, "unknown", error=unknown_error(
                        f"{rec.op.get('action')} finished (or failed) but its outcome could not be recorded in the "
                        "journal; whether the device acted as intended is unknown"))
                except StoreError as exc:
                    self.server.journal_failed(exc)
                    return
                except Exception:  # noqa: BLE001 - keep holding it; the next attempt or a restart settles it
                    log.exception("could not mark %s unknown", rec.id)
                    return
            del self._unsettled[rec.id]
            if rec.private.get("inhibitionLifted") and rec.state == "unknown":
                with contextlib.suppress(StoreError):
                    self.server.journal.mark_private(rec, inhibitionLifted=True)  # make the lift durable
            if rec.private.get("effectClass", "none") == "none" and rec.state == "unknown":
                self.lift_inhibition(rec)

    def _check_inhibition(self, resources: tuple[str, ...]) -> None:
        if self._unsettled:
            self.flush_unsettled()
        blocking = self.inhibiting(resources)
        if blocking is not None:
            raise BhmsError("STALE", f"operation {blocking} on the same resources has an unknown outcome",
                            field="operationId", operation_id=blocking,
                            hint=f"reconcile {blocking} first (operations/get, read the device state, or stop the "
                                 "device); new work on its resources is refused until then (BHMS-OPS-042)")

    # ------------------------------------------------------------------ admission

    def resolve(self, principal: Principal, device_id: str, action: str, *, field_prefix: str = ""
                ) -> tuple[Device, ActionSpec]:
        """Steps 3–4: device, action and invoke authority."""
        device = self.server.visible_device(principal, device_id, field=f"{field_prefix}deviceId")
        spec = device.actions.get(action)
        if spec is None:
            names = ", ".join(sorted(device.actions)) or "none"
            raise BhmsError("UNKNOWN_ACTION", f"{device_id} has no action {action!r}", field=f"{field_prefix}action",
                            hint=f"actions of {device_id}: {names} (devices/describe has their inputs)")
        if not principal.can_invoke(device_id, action, device.capabilities, spec.effect == "hazardous"):
            literal = " (hazardous actions need the literal action name)" if spec.effect == "hazardous" else ""
            raise BhmsError("UNAUTHORIZED", f"you may not invoke {device_id}/{action}", field=f"{field_prefix}action",
                            hint=f"missing scope invoke:{device_id}/{action}{literal}; ask an administrator")
        return device, spec

    def admit_arguments(self, principal: Principal, device: Device, spec: ActionSpec, arguments: dict[str, Any], *,
                        field_prefix: str = "arguments") -> dict[str, Any]:
        """Step 6: arguments against ``input`` and the principal's envelope (BHMS-DEV-043/044, BHMS-AUTH-010/011)."""
        bounds = principal.bounds_for(device.device_id, spec.name)
        if bounds:
            from bhms.server.validation import effective_bounds

            for member, bound in bounds.items():
                node = spec.input.get("properties", {}).get(member, {})
                if effective_bounds(node, bound).get("empty"):
                    raise BhmsError("UNAUTHORIZED", f"your policy leaves no allowed value for {member}",
                                    field=f"{field_prefix}.{member}",
                                    hint=f"{device.device_id}/{spec.name} is unavailable to you (BHMS-AUTH-011)")
        validator = device.validator(spec.name)
        if field_prefix != "arguments":
            from bhms.server.validation import ArgumentValidator

            validator = ArgumentValidator(spec.input, field_prefix=field_prefix)
        return validator.admit(arguments, bounds=bounds)

    def check_lease(self, principal: Principal, device: Device, spec: ActionSpec, lease_id: str | None) -> Lease | None:
        """Step 8 (BHMS-LSE-010, BHMS-LSE-014): a lease passed for an action that does not require one must still be
        valid, and a lease held on one of the action's resources refuses a request that does not present it."""
        return self.server.leases.admit(principal, lease_id, spec.resources, required=spec.requires_lease,
                                        action_ref=f"{device.device_id}/{spec.name}")

    def check_state(self, device: Device, spec: ActionSpec) -> None:
        """Step 9 except ``requiresFresh``: reachability, lockout, journal, unknown inhibition, capacity."""
        if device.status == "offline":
            raise BhmsError("DEVICE_UNAVAILABLE", f"{device.device_id} is offline", field="deviceId",
                            retry="same-key", hint="retry with the same operationKey when the device is back online")
        if device.is_stop_latched and spec.name not in ("rearm", "unlatch_stop", "clear_stop") and spec.effect != "none":
            raise BhmsError(
                "PRECONDITION_FAILED",
                f"{device.device_id} is in post-stop safety lockout and must be explicitly re-armed before {spec.name}",
                field="action",
                may_have_acted=False,
                hint="verify physical safety and invoke rearm / unlatch_stop (or realtime/rearm) before resuming",
            )
        self.server.require_journal()
        self._check_inhibition(spec.resources)
        queued = sum(1 for q in self._queued.values() if q.device is device)
        if queued >= self.queue_limit:
            raise BhmsError("BUSY", f"{device.device_id} already has {queued} queued operations", field="deviceId",
                            bound=self.queue_limit, retry="same-key",
                            hint="retry later with the same operationKey, or wait for queued work to finish")

    @staticmethod
    def _check_pin(device: Device, pin: str | None) -> None:
        if pin is not None and pin != device.digest:
            raise BhmsError("STALE", f"{device.device_id}'s description changed since you read it",
                            field="descriptionDigest", bound=device.digest,
                            hint="fetch devices/describe again and review the new units and constraints")

    async def admit(self, principal: Principal, params: Any, key: str, key_origin: str, request_digest: str, *,
                    parent_id: str | None = None, deadline_ns: int | None = None,
                    admitted: dict[str, Any] | None = None, private: dict[str, Any] | None = None
                    ) -> OperationRecord:
        """Steps 3–10 for ``actions/invoke`` params (a model); returns the recorded operation."""
        device, spec = self.resolve(principal, params.device_id, params.action)
        self._check_pin(device, params.description_digest)
        if admitted is None:
            admitted = self.admit_arguments(principal, device, spec, params.arguments)
        require = params.require.model_dump(by_alias=True) if params.require is not None else None
        if require is not None and spec.completion_evidence != "measured":
            raise BhmsError("UNSUPPORTED", f"{device.device_id}/{spec.name} cannot verify its effect "
                            f"(completionEvidence is {spec.completion_evidence})", field="require",
                            hint="drop require, or use an action whose completionEvidence is measured")
        self.check_lease(principal, device, spec, params.lease_id)
        self.check_state(device, spec)
        if spec.requires_fresh:
            generation = self.server.stopper.generation.get(device.device_id, 0)

            def before_acquire() -> None:
                if (self.server.stopper.generation.get(device.device_id, 0) != generation
                        or self.server.programs.stopped(parent_id)):
                    raise BhmsError("DEVICE_UNAVAILABLE", "stopped while collecting preconditions", may_have_acted=False)
                self._check_pin(device, params.description_digest)
                self.check_lease(principal, device, spec, params.lease_id)

            await self.server.observations.require_fresh(device, spec.requires_fresh, principal, params.lease_id,
                                                         before_acquire=before_acquire)
            before_acquire()
        lease = self.check_lease(principal, device, spec, params.lease_id)  # re-check after the awaits above
        self._check_inhibition(spec.resources)
        # Budgets (BHMS-AUTH-031/032): checked here, with no await before the record is written, and reserved in the
        # operation's own transaction, so two admissions can never both spend what remains.
        reservation = self.server.budgets.charges(principal, key, device.device_id, spec.name, admitted, spec.input)
        deadline_mono_ns = time.monotonic_ns() + int(params.deadline_ms * 1_000_000) if params.deadline_ms is not None else (
            None if deadline_ns is None else time.monotonic_ns() + max(0, deadline_ns - now_ns()))
        if deadline_ns is None and params.deadline_ms is not None:
            deadline_ns = now_ns() + params.deadline_ms * 1_000_000
        immediate = self._free(spec.resources)
        try:
            rec = self.server.journal.create(
                principal=principal.id, key=key, key_origin=key_origin, kind="action", device_id=device.device_id,
                action=spec.name, parent_id=parent_id, arguments=params.arguments, admitted=admitted,
                request_digest=request_digest, require=require, lease_id=lease.lease_id if lease else None,
                fence=lease.fence if lease else None, deadline_ns=deadline_ns,
                private={"resources": list(spec.resources), "effectClass": spec.effect,
                         **({"deadlineMonoNs": deadline_mono_ns} if deadline_mono_ns is not None else {}),
                         **(private or {}),
                         **({"descriptionDigest": params.description_digest} if params.description_digest else {})},
                dispatch=immediate, barrier=True, defer_sync=True, reservation=reservation)
        except StoreError as exc:
            self.server.journal_failed(exc)
            raise BhmsError("BUSY", "the operation journal cannot be written; nothing was recorded or sent",
                            retry="same-key", hint="retry later with the same operationKey") from None
        if immediate:
            self._start(rec, device, spec, admitted, principal)
            # The answer never precedes the durable intent. When the sync fails the execution settles the operation
            # (failed, nothing sent) without calling the handler: answer with that outcome, not with dispatching.
            try:
                await self.server.journal.durable(rec, inline=True)
            except StoreError:
                execution = self._running.get(rec.id)
                if execution is not None and execution.task is not None:
                    await asyncio.wait({execution.task})
        else:
            # Queued: the accepted record is durable before it is answered or observed (§6.5 step 10, Ruling R57), so
            # that it is rejected, never lost, after a power loss.
            self._enqueue(rec, device, spec, admitted, principal)
            try:
                await self.server.journal.durable(rec, inline=True)
            except StoreError as exc:
                self.server.journal_failed(exc)
                if rec.state == "accepted" and self._drop_queued(rec) is not None:
                    self._reject(rec, BhmsError("INTERNAL", f"the operation could not be made durable ({exc}); nothing "
                                                "was sent to the device", hint="retry later with a new operationKey"))
                    self.pump()
                else:
                    # Dispatched (or in its pre-dispatch checks) while its accepted sync ran: as for an immediate dispatch,
                    # answer with the outcome its execution records (failed, nothing sent: the store now refuses every
                    # barrier), never with a dispatching that is not durable (Task 12b review, carried to 15a).
                    await self._settled_dispatch(rec)
        return rec

    async def _settled_dispatch(self, rec: OperationRecord) -> None:
        """Wait until a queued operation's pre-dispatch checks and, when it was dispatched, its execution have ended."""
        checking = self._dispatching.get(rec.id)
        if checking is not None:
            await asyncio.wait({checking})
        execution = self._running.get(rec.id)
        if execution is not None and execution.task is not None:
            await asyncio.wait({execution.task})

    # ------------------------------------------------------------------ queueing and dispatch

    def _free(self, resources: tuple[str, ...]) -> bool:
        topo = self.server.topology()
        if resources and topo.overlaps(resources, self._busy.keys()):
            return False
        if not resources:
            return True
        return not any(topo.overlaps(resources, w.resources) for w in self._waiting)

    def _enqueue(self, rec: OperationRecord, device: Device, spec: ActionSpec, admitted: dict[str, Any],
                 principal: Principal) -> None:
        queued = _Queued(device, spec, admitted, principal)
        deadline_ns = rec.private.get("deadlineNs")
        if deadline_ns is not None:
            loop = asyncio.get_running_loop()
            queued.timer = loop.call_later(max(0.0, (deadline_ns - now_ns()) / 1e9), self._queued_deadline, rec)
        self._queued[rec.id] = queued
        self._waiting.append(rec)

    def _queued_deadline(self, rec: OperationRecord) -> None:
        if rec.state == "accepted" and rec.id in self._queued:
            self._drop_queued(rec)
            self._reject(rec, BhmsError("DEADLINE_EXCEEDED", "the deadline passed before the operation could be "
                                        "dispatched; nothing was sent to the device", may_have_acted=False,
                                        hint="no effect occurred; resend with a later deadline or a new key"))
            self.pump()

    def _drop_queued(self, rec: OperationRecord) -> _Queued | None:
        queued = self._queued.pop(rec.id, None)
        if queued is not None and queued.timer is not None:
            queued.timer.cancel()
        if rec in self._waiting:
            self._waiting.remove(rec)
        return queued

    def _reject(self, rec: OperationRecord, error: BhmsError) -> None:
        payload = error.to_operation_error()
        payload["mayHaveActed"] = False
        try:
            self.server.journal.transition(rec, "rejected", error=payload)
        except StoreError as exc:
            self.server.journal_failed(exc)
            log.error("could not record the rejection of %s; it stays accepted and is rejected at restart", rec.id)

    def pump(self) -> None:
        """Dispatch queued operations whose resources became free (FIFO per resource)."""
        topo = self.server.topology()
        blocked: set[str] = set()
        for rec in list(self._waiting):
            resources = rec.resources
            if resources and (topo.overlaps(resources, self._busy.keys()) or topo.overlaps(resources, blocked)):
                blocked.update(topo.cover(resources))
                continue
            queued = self._drop_queued(rec)
            if queued is None:
                continue
            for resource in topo.cover(resources):
                self._busy[resource] = rec.id  # reserved while the pre-dispatch checks run
            self._pending[rec.id] = rec  # still visible to stop and cancel until the dispatch commit
            task = self._spawn(self._dispatch_queued(rec, queued))
            self._dispatching[rec.id] = task
            task.add_done_callback(lambda _, op_id=rec.id: self._dispatching.pop(op_id, None))

    async def _dispatch_queued(self, rec: OperationRecord, queued: _Queued) -> None:
        """Pre-dispatch checks, then the dispatch commit, for an operation taken off the queue.

        ``require_fresh`` awaits a device read, during which ``stop``, ``operations/cancel`` or a lease revocation may
        end the operation. So the synchronous checks run again after that await, with no await between them and the
        barrier commit of ``dispatching`` (BHMS-OPS-041, BHMS-AUTH-021).
        """
        try:
            error = self._recheck(rec, queued)
            if error is None and queued.spec.requires_fresh and rec.state == "accepted":
                try:
                    def before_acquire() -> None:
                        if rec.state != "accepted":
                            raise BhmsError("DEVICE_UNAVAILABLE", "action canceled before acquisition")
                        if error := self._recheck(rec, queued):
                            raise error

                    await self.server.observations.require_fresh(queued.device, queued.spec.requires_fresh,
                                                                 queued.principal, rec.op.get("leaseId"),
                                                                 before_acquire=before_acquire)
                except BhmsError as exc:
                    error = exc
                except Exception as exc:  # noqa: BLE001 - settle it: an accepted op must never be left untracked
                    log.exception("freshness check of %s failed", rec.id)
                    error = BhmsError("INTERNAL", f"the freshness check failed unexpectedly ({type(exc).__name__}: "
                                      f"{exc})"[:2000], hint="nothing was sent to the device; retry with a new key")
                else:
                    error = self._recheck(rec, queued)
            if rec.state != "accepted":
                return  # stopped or canceled while the checks ran: nothing is sent
            if error is not None:
                self._reject(rec, error)
                return
            try:
                self.server.journal.transition(rec, "dispatching", defer_sync=True)
            except StoreError as exc:
                self.server.journal_failed(exc)
                self._reject(rec, BhmsError("INTERNAL", "the dispatch record could not be written, so nothing was "
                                            "sent to the device (BHMS-OPS-003)", hint="retry later with a new key"))
                return
            self._start(rec, queued.device, queued.spec, queued.admitted, queued.principal)
            return
        finally:
            self._pending.pop(rec.id, None)
            if rec.id not in self._running:
                self._release(rec)
                self.pump()

    def _recheck(self, rec: OperationRecord, queued: _Queued) -> BhmsError | None:
        """BHMS-OPS-041: the time-dependent checks immediately before dispatch (synchronous)."""
        deadline_mono = rec.private.get("deadlineMonoNs")
        deadline_ns = rec.private.get("deadlineNs")
        if (deadline_mono is not None and time.monotonic_ns() >= deadline_mono) or (
                deadline_mono is None and deadline_ns is not None and now_ns() >= deadline_ns):
            return BhmsError("DEADLINE_EXCEEDED", "the deadline passed before dispatch; nothing was sent",
                             hint="no effect occurred; resend with a later deadline")
        try:
            self._check_pin(queued.device, rec.private.get("descriptionDigest"))
            self.check_lease(queued.principal, queued.device, queued.spec, rec.op.get("leaseId"))
            if queued.device.status == "offline":
                raise BhmsError("DEVICE_UNAVAILABLE", f"{queued.device.device_id} went offline before dispatch",
                                hint="nothing was sent; retry when the device is back")
            self._check_inhibition(queued.spec.resources)
            self.server.require_journal()
        except BhmsError as exc:
            return exc
        return None

    def _release(self, rec: OperationRecord) -> None:
        topo = self.server.topology()
        for resource in topo.cover(rec.resources):
            if self._busy.get(resource) == rec.id:
                del self._busy[resource]
        # Defense-in-depth: clear any residual entries owned by rec.id even if topology changed.
        for resource in [k for k, v in self._busy.items() if v == rec.id]:
            del self._busy[resource]

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    # ------------------------------------------------------------------ execution

    def _start(self, rec: OperationRecord, device: Device, spec: ActionSpec, admitted: dict[str, Any],
               principal: Principal) -> None:
        loop = asyncio.get_running_loop()
        allowance = device.bound_allowance_ms
        bound_ms = spec.max_duration_ms + allowance
        bound_kind = "maxDurationMs" if not allowance else f"maxDurationMs plus a {allowance} ms link allowance"
        deadline_mono = rec.private.get("deadlineMonoNs")
        deadline_ns = rec.private.get("deadlineNs")
        if deadline_mono is not None:
            rem_ms = (deadline_mono - time.monotonic_ns()) / 1e6
            if rem_ms < bound_ms:
                bound_ms, bound_kind = max(0, int(rem_ms)), "deadline"
        elif deadline_ns is not None and (deadline_ns - now_ns()) / 1e6 < bound_ms:
            bound_ms, bound_kind = max(0, int((deadline_ns - now_ns()) / 1e6)), "deadline"
        execution = Execution(self.server, device, spec, rec, admitted, loop.time() + bound_ms / 1000, bound_ms,
                              bound_kind, principal)
        for resource in spec.resources:
            self._busy[resource] = rec.id
        self._running[rec.id] = execution
        execution.timer = loop.call_at(execution.deadline, self._on_deadline, execution)
        execution.task = self._spawn(self._run(execution))

    async def _intent_durable(self, execution: Execution) -> tuple[str, Any] | None:
        """Wait until the ``dispatching`` record is on stable storage (BHMS-OPS-003); None when the handler may be called,
        else the outcome of an operation whose handler is never called (nothing was sent to the device)."""
        try:
            await self.server.journal.durable(execution.rec, inline=True)
        except StoreError as exc:
            self.server.journal_failed(exc)
            return "unsent", ("failed", "INTERNAL", f"the dispatch record could not be made durable ({exc}), so the "
                              "handler was not called (BHMS-OPS-003)")
        return self._before_handler(execution)

    def _before_handler(self, execution: Execution) -> tuple[str, Any] | None:
        """BHMS-OPS-041. Revalidate after every wait, without acquiring more samples."""
        if execution.deadline_hit or execution.loop.time() >= execution.deadline:
            return "unsent", ("failed", "DEADLINE_EXCEEDED", f"the {execution.bound_kind} of {execution.bound_ms} ms "
                              "passed before the handler was called")
        if execution.cancelled.is_set() or self.server.programs.stopped(execution.rec.op.get("parentOperationId")):
            return "unsent", ("canceled", None, f"{execution.cancel_reason or 'a cancellation'} arrived before the "
                              "handler was called")
        dev, spec = execution.device, execution.spec
        try:
            self._check_pin(dev, execution.rec.private.get("descriptionDigest"))
            self.check_lease(execution.principal, dev, spec, execution.rec.op.get("leaseId"))
            if dev.status == "offline":
                raise BhmsError("DEVICE_UNAVAILABLE", f"{dev.device_id} went offline before dispatch", field="deviceId")
            self._check_inhibition(spec.resources)
            self.server.require_journal()
            if spec.requires_fresh:
                self.server.observations.check_fresh(dev, spec.requires_fresh)
        except BhmsError as error:
            return "unsent", ("failed", error, error.message)
        return None

    async def _dispatch_handler(self, execution: Execution) -> tuple[str, Any]:
        unsent = await self._intent_durable(execution)
        if unsent is not None:
            return unsent
        bus = execution.spec.bus or getattr(execution.device, "bus", None)
        if bus is None:
            return "returned", await self._call(execution)
        lock = self.server.bus_lock(bus)
        execution.waiting_bus = True
        try:
            await lock.acquire()
        except asyncio.CancelledError:
            unsent = self._before_handler(execution)
            if unsent is not None:
                return unsent
            raise
        finally:
            execution.waiting_bus = False
        try:
            unsent = self._before_handler(execution)
            if unsent is not None:
                return unsent
            return "returned", await self._call(execution)
        finally:
            lock.release()

    async def _call(self, execution: Execution) -> Any:
        spec = execution.spec
        handler = spec.handler
        kwargs = {name: execution.admitted[name] for name in spec.params if name in execution.admitted}
        args = (ActionContext(execution),) if spec.ctx_param is not None else ()
        execution.called = True
        if inspect.iscoroutinefunction(handler):
            return await handler(*args, **kwargs)
        if spec.blocking:
            return await asyncio.to_thread(handler, *args, **kwargs)
        outcome = handler(*args, **kwargs)
        return await outcome if inspect.isawaitable(outcome) else outcome

    async def _run(self, execution: Execution) -> None:
        outcome: tuple[str, Any]
        aborted = False
        try:
            outcome = await self._dispatch_handler(execution)
        except Canceled as exc:
            outcome = ("canceled", exc)
        except DeviceFault as exc:
            outcome = ("fault", exc)
        except asyncio.CancelledError:
            if execution.called:
                outcome = ("crashed", RuntimeError("the server shut down while the handler was running"))
            else:
                outcome = ("unsent", ("failed", "INTERNAL", "the server shut down before the handler was called"))
            aborted = True
        except DEVICE_LOSS as exc:  # expected of real hardware: one line, no traceback; the outcome is unknown all the same
            log.warning("%s lost during %s (operation %s): %s: %s", execution.device.device_id, execution.spec.name,
                        execution.rec.id, type(exc).__name__, exc)
            outcome = ("crashed", exc)
        except Exception as exc:  # noqa: BLE001 - after dispatch an unexplained failure has an unknown outcome
            log.error("handler %s/%s raised (operation %s): %s", execution.device.device_id, execution.spec.name,
                      execution.rec.id, exc, exc_info=exc)
            outcome = ("crashed", exc)
        finally:
            for handle in (execution.timer, execution.grace):
                if handle is not None:
                    handle.cancel()
            self._running.pop(execution.rec.id, None)
            self._release(execution.rec)
        try:
            self._settle(execution, outcome)
        except StoreError as exc:
            self.server.journal_failed(exc)
            log.error("could not record the outcome of %s; holding its resources and retrying as unknown",
                      execution.rec.id)
            self._hold_unsettled(execution.rec, lifted=execution.stop_confirmed)
        except Exception as exc:  # noqa: BLE001 - whatever stops the outcome being recorded must not free the device
            log.exception("could not record the outcome of %s", execution.rec.id)
            self._settle_unknown(execution, exc)
        finally:
            self.pump()
        if aborted:
            raise asyncio.CancelledError

    def _settle_unknown(self, execution: Execution, cause: BaseException) -> None:
        """The outcome could not be journaled: the operation becomes ``unknown`` (resources inhibited, BHMS-OPS-042)."""
        rec = execution.rec
        if rec.state not in ("dispatching", "running"):
            return
        try:
            self.server.journal.transition(rec, "unknown", error=unknown_error(
                f"{execution.spec.name} finished but its outcome could not be recorded "
                f"({type(cause).__name__}: {cause}); whether the device acted as intended is unknown"))
        except Exception:  # noqa: BLE001 - held and retried; recovered as unknown at restart at the latest
            log.exception("could not mark %s unknown; holding its resources and retrying", rec.id)
            self._hold_unsettled(rec, lifted=execution.stop_confirmed)

    @staticmethod
    def _claimed_effect(execution: Execution, effect: str) -> tuple[str, dict[str, Any] | None]:
        """A handler's claim of a ``verified`` effect stands only with measured, confirming evidence (BHMS-OPS-006)."""
        if effect != "verified":
            return effect, None
        if execution.confirmed and all(execution.confirmed) and execution.evidence:
            return "verified", {"kind": "measured", "observations": execution.evidence}
        return "unverified", None

    def _unsent(self, execution: Execution, state: str, code: str | BhmsError | None, why: str) -> None:
        """Record an operation whose handler was never called: provably no effect (``effect: none``)."""
        rec, journal = execution.rec, self.server.journal
        if rec.state not in ("dispatching", "running", "unknown"):
            return
        detail = f"{why}; nothing was sent to the device"
        reconciling = rec.state == "unknown"  # a bound or link loss marked it unknown while the sync ran
        kind, entry = ("reconciliation", detail) if reconciling else ("state", None)
        if state == "canceled":
            journal.transition(rec, "canceled", effect="none", detail=detail, kind=kind)
            return
        cause = code if isinstance(code, BhmsError) else None
        error = BhmsError(cause.bhms_code if cause else code or "INTERNAL", detail[:2000], may_have_acted=False,
                          field=cause.field if cause else None, bound=cause.bound if cause else None,
                          hint=cause.hint if cause and cause.hint else
                          "nothing happened on the device; retry with a new operationKey").to_operation_error()
        journal.transition(rec, "failed", error=error, effect="none", proof="the handler was never called", kind=kind,
                           detail=entry)

    def _settle(self, execution: Execution, outcome: tuple[str, Any]) -> None:
        rec, spec = execution.rec, execution.spec
        journal = self.server.journal
        kind, value = outcome
        if kind == "unsent":
            self._unsent(execution, *value)
            return
        if spec.effect != "none":
            self.server.observations.after_effect(execution.device)  # BHMS-OBS-006: nothing retained predates the effect
            for target_did in self.server.topology().operated_targets_of(execution.device.device_id):
                target_dev = self.server.devices.get(target_did)
                if target_dev is not None:
                    self.server.observations.after_effect(target_dev)
        if rec.state in ("dispatching", "running"):
            if execution.deadline_hit and kind != "crashed":
                journal.transition(rec, "failed", error=self._deadline_error(execution, terminated=True),
                                   effect=self._partial_effect(kind, value),
                                   cancel="confirmed" if kind == "canceled" else None,
                                   detail=self._late_detail(kind, value))
                if kind == "returned":  # the device finished after the bound: evidence, not the outcome (BHMS-OPS-072)
                    self._late_report(execution, kind, value)
            elif kind == "returned":
                self._complete(execution, value)
            elif kind == "canceled":
                effect, evidence = self._claimed_effect(execution, value.effect)
                journal.transition(rec, "canceled", effect=effect, evidence=evidence, detail=value.detail)
            elif kind == "fault":
                self._fault(execution, value)
            else:
                what = (f"the link to {execution.device.device_id} was lost during {spec.name}"
                        if isinstance(value, DEVICE_LOSS) else f"{spec.name} handler failed after dispatch")
                journal.transition(rec, "unknown", error=unknown_error(
                    f"{what} ({type(value).__name__}: {value}); whether the device acted is unknown"))
        elif rec.state == "unknown" and kind != "crashed":
            journal.transition(rec, "failed", error=self._deadline_error(execution, terminated=True),
                               effect=self._partial_effect(kind, value), kind="reconciliation",
                               detail=f"handler finished after the {execution.bound_kind} bound: "
                                      f"{self._late_detail(kind, value)}")
            if kind == "returned":
                self._late_report(execution, kind, value)
        elif rec.terminal:
            journal.annotate(rec, "correction", f"late {self._late_outcome(kind)} report after the operation ended "
                                                f"{rec.state} (evidence {self._late_evidence(execution, kind)}): "
                                                f"{self._late_detail(kind, value)}")
            if kind != "crashed":
                self._late_report(execution, kind, value)

    @staticmethod
    def _late_outcome(kind: str) -> str:
        return {"returned": "completed", "canceled": "canceled", "fault": "failed"}.get(kind, "failed")

    @staticmethod
    def _late_evidence(execution: Execution, kind: str) -> str:
        if kind == "returned" and execution.confirmed and all(execution.confirmed):
            return "measured"
        return "none" if kind == "returned" and execution.spec.completion_evidence == "none" else "reported"

    def _late_report(self, execution: Execution, kind: str, value: Any) -> None:
        """A terminal report that arrived after the server ended the operation (a duration bound, a deadline, a lease loss)
        does not change it (BHMS-OPS-002, BHMS-OPS-071); it is evidence, surfaced as an ``operation.late_report`` event so
        that an operator or agent can reconcile (BHMS-OPS-072)."""
        record_late_report(self.server, execution.rec, execution.device.device_id, self._late_outcome(kind),
                           self._late_evidence(execution, kind), f"{execution.spec.name}: {self._late_detail(kind, value)}")

    def _partial_effect(self, kind: str, value: Any) -> str:
        if kind in ("canceled", "fault"):
            return value.effect if value.effect != "verified" else "unverified"
        return "unverified"

    @staticmethod
    def _late_detail(kind: str, value: Any) -> str:
        if kind == "returned":
            return f"returned {value!r}"[:900]
        if kind == "canceled":
            return f"terminated after cancellation ({value.detail or 'no detail'})"
        if kind == "fault":
            return f"device fault: {value.message}"
        return f"failed: {value}"

    def _deadline_error(self, execution: Execution, *, terminated: bool) -> dict[str, Any]:
        what = f"{execution.spec.name} exceeded its {execution.bound_kind} of {execution.bound_ms} ms"
        return BhmsError("DEADLINE_EXCEEDED", f"{what}; termination {'was' if terminated else 'was not'} observed",
                         may_have_acted=True, hint=f"read {execution.device.device_id}'s state to see what was done "
                                                   "before deciding to retry").to_operation_error()

    @staticmethod
    def _result_problem(device: Device, spec: ActionSpec, result: Any) -> str | None:
        """Why ``result`` cannot be recorded (not I-JSON, or not the declared output), else None
        (:func:`bhms.runtime.results.check_result`)."""
        defect = check_result(result, device.output_validator(spec.name) if spec.output else None)
        return defect.message if defect is not None else None

    @staticmethod
    def _result_out_of_range(device: Device, spec: ActionSpec, result: Any) -> BhmsError | None:
        """The ``OUT_OF_RANGE`` operation error for a result whose only defect is a numeric value outside the range its
        ``output`` schema declares (BHMS-OPS-008), else None. The device acted and reported a value: that is a
        measurement outside its declared range, not a result that "cannot be recorded"."""
        if not spec.output:
            return None
        defect = check_result(result, device.output_validator(spec.name))
        if defect is None or defect.kind != "out-of-range":
            return None
        return BhmsError(
            "OUT_OF_RANGE", f"{spec.name} acted and returned {defect.member} = {defect.instance!r}, outside its declared "
            f"output range ({defect.keyword} {defect.bound[defect.keyword]!r})"[:2000], field=defect.member,
            bound=defect.bound, may_have_acted=True, retry="after-reconcile",
            hint=f"the device acted; the returned value is in this message and in the operation's history. Read "
                 f"{device.device_id}'s state before deciding what to do; the declared range may be too narrow for the "
                 "instrument's tolerance")

    def _completion_effect(self, execution: Execution) -> tuple[str, dict[str, Any] | None]:
        """The ``effect`` and ``evidence`` of a handler that returned (BHMS-OPS-006)."""
        spec = execution.spec
        if spec.effect == "none":
            return "none", None
        verified = bool(execution.confirmed) and all(execution.confirmed)
        kind = "measured" if verified else ("none" if spec.completion_evidence == "none" else "reported")
        evidence: dict[str, Any] = {"kind": kind}
        if execution.evidence:
            evidence["observations"] = execution.evidence
        return ("verified" if verified else "unverified"), evidence

    def _complete(self, execution: Execution, result: Any) -> None:
        rec, spec, journal = execution.rec, execution.spec, self.server.journal
        if result is None and spec.output is None:
            result = {}
        out_of_range = self._result_out_of_range(execution.device, spec, result)
        if out_of_range is not None:
            effect, evidence = self._completion_effect(execution)
            journal.annotate(rec, "evidence", f"result as returned (not recorded as result: {out_of_range.field} is "
                                              f"outside the declared output range): {canonical(result).decode()}"[:1000])
            journal.transition(rec, "failed", error=out_of_range.to_operation_error(), effect=effect, evidence=evidence,
                               detail=out_of_range.message[:1000])
            return
        problem = self._result_problem(execution.device, spec, result)
        if problem:
            journal.transition(rec, "failed", error=BhmsError(
                "INTERNAL", f"{spec.name} returned a result that cannot be recorded: {problem}"[:2000],
                may_have_acted=True,
                hint="the device acted but the server cannot report a valid result; read the device state")
                .to_operation_error(), detail=f"invalid result {result!r}"[:1000])
            return
        effect, evidence = self._completion_effect(execution)
        if rec.op.get("require") and effect != "verified":
            detail = "measurement contradicted the effect" if execution.confirmed else "no measurement was taken"
            journal.transition(rec, "failed", error=BhmsError(
                "UNVERIFIED", f"{spec.name} finished but its effect could not be verified ({detail})",
                may_have_acted=True, hint=f"read {execution.device.device_id}'s state before deciding what to do")
                .to_operation_error(), effect=effect, evidence=evidence, detail=detail)
            return
        journal.transition(rec, "completed", result=result, effect=effect, evidence=evidence)
        execution.device.report_alive()

    def _fault(self, execution: Execution, fault: DeviceFault) -> None:
        journal = self.server.journal
        if fault.partial:
            journal.annotate(execution.rec, "evidence", f"partial effect: {fault.partial}")
        # A hint never contradicts the proof (Task 14 learning 7, BHMS-ERR-007): with proof that nothing happened there are
        # no partial effects to warn about.
        default = (f"nothing happened on {execution.device.device_id} ({fault.proof}); fix the cause before retrying"
                   if fault.proof is not None else
                   f"read {execution.device.device_id}'s state before retrying; partial effects are possible")
        error = BhmsError(fault.code, fault.message[:2000], may_have_acted=fault.proof is None,
                          hint=(fault.hint or default)[:2000]).to_operation_error()
        effect = fault.effect if fault.proof is None else "none"
        evidence = {"kind": "measured", "observations": fault.observations} if effect == "verified" else None
        journal.transition(execution.rec, "failed", error=error, effect=effect, evidence=evidence, proof=fault.proof)

    def _on_deadline(self, execution: Execution) -> None:
        rec = execution.rec
        if rec.settled or execution.task is None or execution.task.done():
            return
        execution.deadline_hit = True
        if execution.waiting_bus:
            execution.interrupt_wait()
            return
        if execution.spec.cancel == "supported":
            # Signal hardware cancellation unconditionally before attempting journal writes
            # so a StoreError (degraded disk) never leaves hardware running past maxDurationMs.
            execution.cancel_reason = "deadline"
            execution.cancelled.set()
            loop = asyncio.get_running_loop()
            execution.grace = loop.call_later(self.cancel_grace_ms / 1000, self._unobserved, execution)
            try:
                if rec.op["cancel"]["state"] in ("none", "refused"):
                    self.server.journal.set_cancel(rec, "requested", reason=f"{execution.bound_kind} exceeded")
            except StoreError as exc:
                self.server.journal_failed(exc)
        else:
            try:
                self._unobserved(execution)
            except StoreError as exc:
                self.server.journal_failed(exc)

    def _unobserved(self, execution: Execution) -> None:
        rec = execution.rec
        if rec.state in ("dispatching", "running") and execution.task is not None and not execution.task.done():
            with contextlib.suppress(StoreError):
                self.server.journal.transition(rec, "unknown", error=unknown_error(
                    f"{execution.spec.name} exceeded its {execution.bound_kind} of {execution.bound_ms} ms and its "
                    "termination was not observed"))

    # ------------------------------------------------------------------ cancellation

    def cancel(self, rec: OperationRecord, reason: str | None) -> None:
        """``operations/cancel`` for an action operation (BHMS-OPS-050..053)."""
        journal = self.server.journal
        if rec.terminal:
            return
        if rec.state == "accepted":
            self._drop_queued(rec)
            journal.set_cancel(rec, "requested", reason=reason)
            journal.transition(rec, "canceled", detail="canceled before dispatch; nothing was sent to the device")
            self.pump()
            return
        device = self.server.devices.get(rec.op.get("deviceId", ""))
        spec = device.actions.get(rec.op.get("action", "")) if device is not None else None
        if spec is None or spec.cancel != "supported":
            if rec.op["cancel"]["state"] in ("none", "requested"):
                journal.set_cancel(rec, "requested", reason=reason)
                journal.set_cancel(rec, "refused", detail="this action does not support cancellation; use stop to "
                                                          "halt the device")
            return
        if rec.op["cancel"]["state"] in ("none", "refused"):
            journal.set_cancel(rec, "requested", reason=reason)
        execution = self._running.get(rec.id)
        if execution is not None:
            execution.cancel_reason = execution.cancel_reason or "operations/cancel"
            execution.cancelled.set()
            execution.interrupt_wait()

    def signal(self, rec: OperationRecord, reason: str) -> bool:
        """Set ``ctx.cancelled`` of a running handler (stop, lease loss); True when one was running."""
        execution = self._running.get(rec.id)
        if execution is None:
            return False
        execution.cancel_reason = execution.cancel_reason or reason
        execution.cancelled.set()
        execution.interrupt_wait()
        return True

    def queued_for(self, device_id: str) -> list[OperationRecord]:
        """``accepted`` operations of a device that have not dispatched: queued, or in their pre-dispatch checks."""
        both = [*self._waiting, *self._pending.values()]
        return [rec for rec in both if rec.op.get("deviceId") == device_id and rec.state == "accepted"]

    def cancel_queued(self, rec: OperationRecord, detail: str) -> None:
        """Cancel a queued operation without dispatch (stop, BHMS-AUTH-021).

        An operation in its pre-dispatch checks sees the new state and sends nothing (see ``_dispatch_queued``).
        """
        if rec.state == "accepted":
            self._drop_queued(rec)
            self.server.journal.transition(rec, "canceled", detail=detail)

    def running(self) -> list[Execution]:
        return list(self._running.values())

    # ------------------------------------------------------------------ lease loss and reconciliation

    async def _command_hold(self, execution: Execution) -> None:
        """Report a missing acknowledgement without changing the terminal operation (BHMS-LSE-012)."""
        rec, device = execution.rec, execution.device
        try:
            if device.hold_handler is None:
                raise RuntimeError("missing hold handler")
            await _call_hook(device.hold_handler, ActionContext(execution))
        except Exception:  # noqa: BLE001 - driver failure text may contain private connection details
            detail = "HOLD unconfirmed after lease loss. Inspect the device before continuing."
            try:
                device.emit("device.fault", {"code": "HOLD_UNCONFIRMED"}, severity="error",
                            message=detail, operation_id=rec.id)
                self.server.journal.annotate(rec, "evidence", detail)
            except StoreError as exc:
                self.server.journal_failed(exc)

    def on_lease_end(self, lease: Lease, reason: str) -> None:
        """Apply ``onLeaseLoss`` to running operations admitted under ``lease`` (BHMS-LSE-012)."""
        journal = self.server.journal
        for execution in list(self._running.values()):
            rec = execution.rec
            if rec.op.get("leaseId") != lease.lease_id or rec.settled:
                continue
            policy = execution.spec.lease_loss
            try:
                journal.annotate(rec, "lease", f"lease {lease.lease_id} {reason}; onLeaseLoss {policy}")
            except StoreError as exc:
                self.server.journal_failed(exc)
            if execution.waiting_bus:
                execution.interrupt_wait()
                continue
            if not execution.called:
                continue  # the dispatch guard rechecks the lease before calling the driver
            if policy == "cancel" and execution.spec.cancel == "supported":
                execution.cancel_reason = "lease-lost"
                execution.cancelled.set()
                try:
                    if rec.op["cancel"]["state"] in ("none", "refused"):
                        journal.set_cancel(rec, "requested", reason=f"lease {reason}")
                except StoreError as exc:
                    self.server.journal_failed(exc)
            elif policy == "hold":
                execution.cancel_reason = "hold"
                execution.cancelled.set()
                self._spawn(self._command_hold(execution))
                try:
                    journal.transition(rec, "failed", error=BhmsError(
                        "LEASE_EXPIRED", f"HOLD unconfirmed. Lease {reason} during execution.",
                        may_have_acted=True,
                        hint="read the device state, acquire a new lease and decide how to continue")
                        .to_operation_error(), detail="onLeaseLoss hold")
                except StoreError as exc:
                    self.server.journal_failed(exc)

    async def reconcile(self, device: Device) -> list[OperationRecord]:
        """Ask ``device.reconcile`` about each of its ``unknown`` operations (BHMS-OPS-005)."""
        if device.reconcile_handler is None:
            return []
        changed = []
        for row in self.server.store.operations_in_states(["unknown"]):
            if row.record.get("kind") != "action" or row.record.get("deviceId") != device.device_id:
                continue
            rec = self.server.journal.get(row.id)
            if rec is not None and await self.reconcile_one(device, rec):
                changed.append(rec)
        return changed

    async def reconcile_one(self, device: Device, rec: OperationRecord) -> bool:
        """Ask the device's reconcile hook about one ``unknown`` operation; True when its answer was recorded. The call is
        bounded by the server's ``reconcile_timeout_s``; no answer, None or a refused answer leaves it ``unknown``."""
        if device.reconcile_handler is None or rec.state != "unknown" or rec.id in self._running:
            return False
        try:
            answer = await asyncio.wait_for(_call_hook(device.reconcile_handler, rec.wire(history=True)),
                                            self.server.reconcile_timeout_s)
        except DEVICE_LOSS as exc:  # the device is (still) not answering: the operation stays unknown
            log.warning("reconcile of %s by %s got no answer (%s: %s); it stays unknown", rec.id, device.device_id,
                        type(exc).__name__, exc or f"no answer in {self.server.reconcile_timeout_s} s")
            return False
        except Exception:  # noqa: BLE001 - a failing reconcile hook leaves the operation unknown
            log.exception("reconcile hook of %s failed for %s", device.device_id, rec.id)
            return False
        if rec.state != "unknown" or not isinstance(answer, Reconciled):  # settled meanwhile, or the device cannot say
            return False
        try:
            self.apply_reconciliation(rec, answer)
        except (ValueError, InvalidTransition):
            log.exception("reconcile answer of %s for %s was refused; it stays unknown", device.device_id, rec.id)
            return False
        self._resolved_event(rec, "device", None)
        return True

    def _resolved_event(self, rec: OperationRecord, source: str, principal: str | None) -> None:
        """Audit trail: every resolution of an ``unknown`` operation is an ``operation.resolved`` event (BHMS-OPS-102)."""
        data = {"state": rec.state, "source": source}
        if principal is not None:
            data["principal"] = principal
        with contextlib.suppress(StoreError):
            self.server.events.append("operation.resolved", severity="warning" if source == "operator" else "info",
                                      device_id=rec.op.get("deviceId"), operation_id=rec.id, data=data,
                                      message=f"{rec.id} left unknown: {rec.state} (resolved by {source})")

    def resolve_by_operator(self, rec: OperationRecord, principal: str, resolution: Any) -> None:
        """Record an operator's resolution of the ``unknown`` operation ``rec`` (``operations/resolve``, BHMS-OPS-102);
        the rules are those of :func:`bhms.runtime.resolution.record_operator_resolution`."""
        device = self.server.devices.get(rec.op.get("deviceId", ""))
        spec = device.actions.get(rec.op.get("action", "")) if device is not None else None
        validator = device.output_validator(spec.name) if device is not None and spec is not None and spec.output else None
        try:
            record_operator_resolution(self.server.journal, rec, resolution, principal, output_validator=validator)
        except InvalidTransition as exc:
            raise BhmsError("INVALID_ARGUMENT", f"the resolution cannot be recorded: {exc}"[:2000], field="resolution",
                            hint=INVALID_RESOLUTION_HINT) from None
        self._resolved_event(rec, "operator", principal)

    def apply_reconciliation(self, rec: OperationRecord, answer: Reconciled) -> None:
        """Record a ``Reconciled`` answer (device evidence); the invariants of ``Journal.transition`` apply as to any
        completion."""
        journal = self.server.journal
        detail = f"reconciled from device evidence: {answer.evidence}"
        device = self.server.devices.get(rec.op.get("deviceId", ""))
        spec = device.actions.get(rec.op.get("action", "")) if device is not None else None
        evidence = {"kind": "measured", "observations": answer.observations} if answer.observations else None
        if answer.state == "completed":
            result = answer.result if answer.result is not None else {}
            problem = self._result_problem(device, spec, result) if device is not None and spec is not None else None
            if problem:
                raise ValueError(f"Reconciled.result of {rec.id} cannot be recorded: {problem}")
            effect = answer.effect or ("none" if rec.private.get("effectClass") == "none" else "unverified")
            if rec.op.get("require", {}).get("effect") == "verified" and effect != "verified":
                journal.transition(rec, "failed", error=BhmsError(
                    "UNVERIFIED", f"{rec.op.get('action')} was found to have finished, but the required verified "
                    "effect could not be established", may_have_acted=True,
                    hint="read the device state before deciding what to do").to_operation_error(),
                    effect=effect, kind="reconciliation", detail=detail)
                return
            journal.transition(rec, "completed", result=result, effect=effect, evidence=evidence,
                               kind="reconciliation", detail=detail)
        elif answer.state == "failed":
            error = BhmsError(answer.code if answer.code in ("DEVICE_FAULT", "DEADLINE_EXCEEDED", "INTERNAL")
                              else "DEVICE_FAULT", (answer.message or answer.evidence)[:2000],
                              may_have_acted=answer.may_have_acted,
                              hint="read the device state before retrying").to_operation_error()
            journal.transition(rec, "failed", error=error, effect=answer.effect, evidence=evidence, kind="reconciliation",
                               detail=detail, proof=None if answer.may_have_acted else answer.evidence)
        else:
            journal.transition(rec, answer.state, effect=answer.effect, evidence=evidence, kind="reconciliation",
                               detail=detail)


def record_late_report(server: DeviceServer, rec: OperationRecord, device_id: str, outcome: str, evidence: str,
                       detail: str, *, correction: bool = False) -> None:
    """Record a terminal report that arrived after ``rec`` had ended (BHMS-OPS-072): never a change of its state, result or
    effect (BHMS-OPS-002), but evidence an operator or agent can act on: with ``correction`` a ``correction`` history entry
    naming the late outcome and its evidence kind, and, always, an ``operation.late_report`` event
    (``data: {outcome, evidence, state}``). The executor and the BHMS-Compact bridge both use it."""
    if correction:
        with contextlib.suppress(StoreError):
            server.journal.annotate(rec, "correction", f"late {outcome} report after the operation ended {rec.state} "
                                                       f"(evidence {evidence}): {detail}"[:1000])
    with contextlib.suppress(StoreError):
        server.events.append("operation.late_report", severity="warning", device_id=device_id, operation_id=rec.id,
                             data={"outcome": outcome, "evidence": evidence, "state": rec.state},
                             message=f"{device_id} reported {outcome} after {rec.id} ended {rec.state}: {detail}"[:1000])


async def _call_hook(hook: Any, *args: Any) -> Any:
    outcome = hook(*args)
    if inspect.isawaitable(outcome):
        return await outcome
    return outcome


__all__ = ["Execution", "Executor", "record_late_report"]
