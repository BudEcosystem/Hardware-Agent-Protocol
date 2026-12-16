"""Leases with TTL and per-resource fences (spec/bhms/07-leases-and-authority.md §7.2–7.3).

* ``acquire`` is all-or-nothing and never holds a subset while it waits (BHMS-LSE-001); a conflict that outlasts
  ``waitMs`` is ``LEASE_CONFLICT`` naming the conflicting resources and when the blocking lease expires, never the
  holder (BHMS-LSE-002).
* Each root grant reserves two durable counter positions before publication. A release or stop can therefore
  advance the fence immediately. Allocation order follows publication order. Restarts skip any unused numbers.
  Renew and delegated leases keep the root fence (BHMS-LSE-003, BHMS-LSE-015).
* TTL and waits are range-checked (BHMS-LSE-004); a lease belongs to its principal (BHMS-LSE-005); expiry runs on the
  monotonic clock, with a timer per lease and a lazy check on every use (BHMS-LSE-006); unknown ids read as expired
  (BHMS-LSE-007).
* :meth:`LeaseManager.check` is the admission and pre-dispatch check of BHMS-LSE-010 with its exact codes;
  :meth:`LeaseManager.admit` is what every enforcement point calls: it validates any lease that was supplied
  (BHMS-LSE-005/007 are unconditional) and refuses a request that presents no lease while one of its resources is leased
  (BHMS-LSE-014), whoever asks.
* :meth:`LeaseManager.revoke_covering` (``stop``) revokes active leases and raises the fence of their resources so a
  superseded holder is ``FENCED``.

Leases are not persisted: after a restart every earlier lease id is unknown (``LEASE_EXPIRED``), while the fence counter
continues. ``on_end(lease, reason)`` lets the server apply ``onLeaseLoss`` to running operations (BHMS-LSE-012) and
record ``lease.expired``/``lease.revoked`` events.

Thread-safety: one event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import iso, new_id, now_ns
from bhms.runtime.store import Store

if TYPE_CHECKING:
    from bhms.runtime.authority import Principal


@dataclass
class _Waiter:
    seq: int
    priority: int
    resources: tuple[str, ...]
    event: asyncio.Event
    grant: _Grant


@dataclass(eq=False)
class _Grant:
    """Unpublished acquisition. A stop or policy change can interrupt waiting or persistence."""

    principal: str
    resources: tuple[str, ...]
    revoked: bool = False

    def check(self) -> None:
        if self.revoked:
            raise BhmsError("FENCED", "lease acquisition interrupted before grant", field="resources",
                            hint="check the equipment and permissions before acquiring a new lease")


@dataclass
class Lease:
    """A lease as held by the server (``expires_mono`` drives expiry; the wall times are for display)."""

    lease_id: str
    principal: str
    resources: tuple[str, ...]
    fence: int
    state: str
    acquired_ns: int
    ttl_ms: int
    expires_mono: float
    expires_ns: int
    timer: asyncio.TimerHandle | None = None
    parent_lease_id: str | None = None
    mode: str = "exclusive"
    allowed_actions: tuple[str, ...] | None = None

    def wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "leaseId": self.lease_id, "resources": list(self.resources), "fence": self.fence,
            "state": self.state, "acquiredAt": iso(self.acquired_ns), "expiresAt": iso(self.expires_ns),
            "ttlMs": self.ttl_ms,
        }
        if self.parent_lease_id is not None:
            out["parentLeaseId"] = self.parent_lease_id
        if self.mode != "exclusive":
            out["mode"] = self.mode
        if self.allowed_actions is not None:
            out["allowedActions"] = list(self.allowed_actions)
        return out


class LeaseManager:
    """Leases of one server; see the module docstring.

    Args:
        store: provides the durable fence counter.
        resources: callable returning the set of resource ids the server knows (BHMS-LSE-004).
        on_end: ``(lease, "expired" | "revoked")`` callback.
    """

    def __init__(self, store: Store, *, resources: Callable[[], set[str]], min_ttl_ms: int = 1000,
                 max_ttl_ms: int = 600_000, max_wait_ms: int = 30_000,
                 on_end: Callable[[Lease, str], None] | None = None, remember: int = 4096,
                 topology: Callable[[], Any] | None = None, max_waiters: int = 256) -> None:
        self.store = store
        self.min_ttl_ms, self.max_ttl_ms, self.max_wait_ms = min_ttl_ms, max_ttl_ms, max_wait_ms
        self._resources = resources
        self._on_end = on_end
        self._topology_fn = topology
        self._leases: OrderedDict[str, Lease] = OrderedDict()
        self._holder: dict[str, str] = {}
        self._highest: dict[str, int] = {}
        self._changed = asyncio.Event()
        self._waiters: list[_Waiter] = []
        self._waiter_seq = 0
        self._preparing: set[_Grant] = set()
        self._last_fence = store.counter("fence")
        self._max_waiters = max_waiters
        self._children: dict[str, set[str]] = {}
        self._remember = remember

    def _topo(self) -> Any:
        from bhms.runtime.topology import ResourceTopology

        return self._topology_fn() if self._topology_fn is not None else ResourceTopology()

    @property
    def capability(self) -> dict[str, int]:
        return {"minTtlMs": self.min_ttl_ms, "maxTtlMs": self.max_ttl_ms, "maxWaitMs": self.max_wait_ms}

    # ------------------------------------------------------------------ queries

    def get(self, lease_id: str) -> Lease | None:
        lease = self._leases.get(lease_id)
        if lease is not None:
            self._expire_if_due(lease)
        return lease

    def active(self) -> list[Lease]:
        return [lease for lease in list(self._leases.values()) if not self._expire_if_due(lease)
                and lease.state == "active"]

    def holder_of(self, resource: str) -> Lease | None:
        topo = self._topo()
        canon = topo.canonicalize(resource)
        for key in (canon, resource):
            lease_id = self._holder.get(key)
            lease = self._leases.get(lease_id) if lease_id else None
            if lease is not None and not self._expire_if_due(lease) and lease.state == "active":
                return lease
        conflicts = topo.conflict_set([canon])
        for lease in self.active():
            if lease.parent_lease_id is not None:
                continue
            if conflicts.intersection(topo.cover(lease.resources)) or topo.overlaps([canon], lease.resources):
                return lease
        return None

    def held_by(self, principal_id: str, resources: Iterable[str]) -> Lease | None:
        """An active lease of ``principal_id`` covering every one of ``resources`` (BHMS-OBS-011)."""
        topo = self._topo()
        needed = set(topo.cover(resources))
        for lease in self.active():
            if lease.principal == principal_id and needed.issubset(topo.cover(lease.resources)):
                return lease
        return None

    # ------------------------------------------------------------------ acquire / renew / release

    def _check_ttl(self, ttl_ms: int) -> None:
        if not self.min_ttl_ms <= ttl_ms <= self.max_ttl_ms:
            raise BhmsError("OUT_OF_RANGE", f"ttlMs {ttl_ms} is outside [{self.min_ttl_ms}, {self.max_ttl_ms}]",
                            field="ttlMs", bound={"minimum": self.min_ttl_ms, "maximum": self.max_ttl_ms},
                            hint=f"send ttlMs between {self.min_ttl_ms} and {self.max_ttl_ms} and renew before it "
                                 "expires")

    def _blocked_by_earlier_waiter(self, topo: Any, expanded: tuple[str, ...], waiter: _Waiter | None) -> bool:
        """Honor strict priority/FIFO handoff to an earlier waiter whose resources are NOW free (preventing
        line-jumping and thundering herd) without holding partial reservations while blocked (BHMS-LSE-001)."""
        if any(topo.overlaps(expanded, pending.resources) for pending in self._preparing):
            return True
        for w in self._waiters:
            if waiter is not None and w is waiter:
                break
            if topo.overlaps(expanded, w.resources):
                # Only yield to an earlier waiter that can actually run right now (all its resources are free),
                # so a multi-resource waiter blocked on resource A never holds or blocks unrelated resource B!
                if (all(self.holder_of(r) is None for r in w.resources)
                        and not any(topo.overlaps(w.resources, p.resources) for p in self._preparing)):
                    return True
        return False

    def _notify_waiters(self) -> None:
        """Selectively wake the earliest runnable waiter(s) in priority-then-FIFO order (no thundering herd)."""
        self._changed.set()
        if not self._waiters:
            return
        topo = self._topo()
        woken: list[str] = []
        for w in self._waiters:
            if any(self.holder_of(r) is not None for r in w.resources):
                continue
            if any(topo.overlaps(w.resources, p.resources) for p in self._preparing):
                continue
            if woken and topo.overlaps(w.resources, woken):
                continue
            w.event.set()
            woken.extend(w.resources)

    async def acquire(self, principal: Principal, resources: list[str], ttl_ms: int,
                      wait_ms: int | None = None, *, priority: int = 0, mode: str = "exclusive") -> Lease:
        """All-or-nothing fair FIFO/priority grant over ``resources`` (BHMS-LSE-001..004, anti-starvation)."""
        self._check_ttl(ttl_ms)
        wait = wait_ms or 0
        if wait > self.max_wait_ms:
            raise BhmsError("OUT_OF_RANGE", f"waitMs {wait} is above the maximum {self.max_wait_ms}", field="waitMs",
                            bound={"maximum": self.max_wait_ms}, hint=f"send waitMs of at most {self.max_wait_ms}")
        known = self._resources()
        topo = self._topo()
        for index, resource in enumerate(resources):
            canon = topo.canonicalize(resource)
            if resource not in known and canon not in known:
                raise BhmsError("INVALID_ARGUMENT", f"resources[{index}] {resource!r} is not a resource of this "
                                "server", field=f"resources[{index}]",
                                hint="use resource ids from the device descriptions (devices/describe .resources)")
        if len(set(resources)) != len(resources):
            raise BhmsError("INVALID_ARGUMENT", "resources lists a resource twice", field="resources",
                            hint="list each resource once")
        expanded = topo.cover(resources)
        ordered = tuple(dict.fromkeys([*resources, *expanded]))
        # Cap priority unless caller is admin
        eff_prio = int(priority) if principal.admin else min(max(int(priority), 0), 10)
        deadline = time.monotonic() + wait / 1000
        waiter: _Waiter | None = None
        pending = _Grant(principal.id, expanded)
        try:
            while True:
                pending.check()
                blocking = [(r, lease) for r in expanded if (lease := self.holder_of(r)) is not None]
                queued_ahead = self._blocked_by_earlier_waiter(topo, expanded, waiter)
                if not blocking and not queued_ahead:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if blocking:
                        soonest = min(lease.expires_mono for _, lease in blocking)
                        expires_in = max(0, math.ceil((soonest - time.monotonic()) * 1000))
                        conflict_res = sorted({r for r, _ in blocking})
                    else:
                        expires_in = 50
                        conflict_res = sorted(expanded)
                    raise BhmsError("LEASE_CONFLICT", f"{', '.join(conflict_res)} "
                                    f"{'is' if len(conflict_res) == 1 else 'are'} leased or reserved by another holder",
                                    field="resources", bound=conflict_res,
                                    hint=f"the blocking lease expires in {expires_in} ms unless renewed; retry later or "
                                         "pass waitMs")
                if waiter is None:
                    if len(self._waiters) >= self._max_waiters:
                        raise BhmsError("BUSY", f"lease wait queue saturated ({self._max_waiters})",
                                        retry="backoff", hint="retry lease acquisition after backoff")
                    self._waiter_seq += 1
                    waiter = _Waiter(self._waiter_seq, eff_prio, expanded, asyncio.Event(), pending)
                    self._waiters.append(waiter)
                    self._waiters.sort(key=lambda w: (-w.priority, w.seq))
                waiter.event.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(waiter.event.wait(), remaining)
        finally:
            if waiter is not None and waiter in self._waiters:
                self._waiters.remove(waiter)
                self._notify_waiters()
        # Reserve all resources through the barrier, but start the TTL and publish the lease only
        # afterwards. Other grants can finish first, so assign the actual fence only at publication.
        self._preparing.add(pending)
        try:
            await self.store.reserve_fences()
            pending.check()
            current = self._topo()
            known = self._resources()
            if (any(r not in known and current.canonicalize(r) not in known for r in resources)
                    or current.cover(resources) != expanded or any(self.holder_of(r) for r in expanded)):
                raise BhmsError("LEASE_CONFLICT", "the resources changed during acquisition", field="resources",
                                hint="refresh the device descriptions before acquiring again")
        except BaseException:
            self._preparing.remove(pending)
            self._notify_waiters()
            raise
        self._preparing.remove(pending)
        self._last_fence += 1
        fence = self._last_fence
        now_mono, wall = time.monotonic(), now_ns()
        lease = Lease(new_id("lease"), principal.id, ordered, fence, "active", wall, ttl_ms,
                      now_mono + ttl_ms / 1000, wall + ttl_ms * 1_000_000, mode=mode)
        for resource in expanded:
            self._holder[resource] = lease.lease_id
            self._highest[resource] = max(self._highest.get(resource, 0), fence)
        self._leases[lease.lease_id] = lease
        self._arm(lease)
        self._trim()
        return lease

    def delegate(self, principal: Principal, parent_lease_id: str, delegate_to: str, *,
                 resources: list[str] | None = None, ttl_ms: int | None = None,
                 allowed_actions: list[str] | None = None) -> Lease:
        """Mint a narrower, shorter-TTL sub-lease bound to ``delegate_to`` sharing the parent's fence.

        Solves BHMS-to-BHMS composite server deadlocks while strictly preserving single-writer fencing:
        if the parent lease expires, is released, or is fenced by ``stop``, all delegated sub-leases end at once.
        """
        parent = self._owned(principal, parent_lease_id)
        if parent.state == "revoked":
            raise BhmsError("FENCED", f"parent lease {parent_lease_id} was revoked", field="parentLeaseId")
        if parent.state != "active":
            raise BhmsError("LEASE_EXPIRED", f"parent lease {parent_lease_id} is {parent.state}", field="parentLeaseId")
        topo = self._topo()
        parent_cov = set(topo.cover(parent.resources))
        req_res = tuple(resources) if resources is not None else parent.resources
        if not req_res or not set(topo.cover(req_res)).issubset(parent_cov):
            raise BhmsError("OUT_OF_RANGE", "delegated resources must be a non-empty subset of parent lease resources",
                            field="resources", bound=list(parent.resources))
        if ttl_ms is not None and (type(ttl_ms) is not int or ttl_ms < 1):
            raise BhmsError("INVALID_ARGUMENT", "ttlMs must be a positive integer", field="ttlMs")
        if allowed_actions is not None and (not isinstance(allowed_actions, list) or
                                            not all(isinstance(a, str) and a for a in allowed_actions)):
            raise BhmsError("INVALID_ARGUMENT", "allowedActions must be an array of action references",
                            field="allowedActions")
        allowed = tuple(allowed_actions) if allowed_actions is not None else parent.allowed_actions
        if parent.allowed_actions is not None and not set(allowed or ()).issubset(parent.allowed_actions):
            raise BhmsError("UNAUTHORIZED", "a sub-lease cannot widen its parent's actions", field="allowedActions")
        rem_ms = max(1, int((parent.expires_mono - time.monotonic()) * 1000))
        eff_ttl = min(ttl_ms, rem_ms) if ttl_ms is not None else rem_ms
        now_mono, wall = time.monotonic(), now_ns()
        child = Lease(
            new_id("lease"), delegate_to, tuple(req_res), parent.fence, "active",
            wall, eff_ttl, min(parent.expires_mono, now_mono + eff_ttl / 1000),
            wall + eff_ttl * 1_000_000, parent_lease_id=parent.lease_id, mode=parent.mode,
            allowed_actions=allowed,
        )
        self._leases[child.lease_id] = child
        self._children.setdefault(parent.lease_id, set()).add(child.lease_id)
        self._arm(child)
        self._trim()
        return child

    def list_leases(self, principal: Principal, *, active_only: bool = True) -> dict[str, Any]:
        """List leases visible to ``principal`` (own leases, or all leases for ``admin``) + queue depth."""
        items = self.active() if active_only else list(self._leases.values())
        visible = [lease.wire() for lease in items if principal.admin or lease.principal == principal.id]
        return {"leases": visible, "queueDepth": len(self._waiters)}

    @property
    def queue_depth(self) -> int:
        return len(self._waiters)

    def _owned(self, principal: Principal, lease_id: str) -> Lease:
        lease = self.get(lease_id)
        if lease is None:
            raise BhmsError("LEASE_EXPIRED", f"lease {lease_id} is unknown or long expired", field="leaseId",
                            hint="acquire a new lease with leases/acquire")
        if lease.principal != principal.id:
            raise BhmsError("LEASE_CONFLICT", f"lease {lease_id} belongs to another principal", field="leaseId",
                            hint="use a lease you acquired yourself")
        return lease

    def renew(self, principal: Principal, lease_id: str, ttl_ms: int) -> Lease:
        """Extend an active lease; the fence is unchanged (BHMS-LSE-003, BHMS-LSE-006)."""
        self._check_ttl(ttl_ms)
        lease = self._owned(principal, lease_id)
        if lease.state == "revoked":
            raise BhmsError("FENCED", f"lease {lease_id} was revoked", field="leaseId",
                            hint="a stop or policy revoked it; acquire a new lease")
        if lease.state != "active":
            raise BhmsError("LEASE_EXPIRED", f"lease {lease_id} is {lease.state}", field="leaseId",
                            hint="acquire a new lease with leases/acquire")
        now_mono, wall = time.monotonic(), now_ns()
        if lease.parent_lease_id is not None:
            parent = self.get(lease.parent_lease_id)
            if parent is None or parent.state != "active":
                raise BhmsError("LEASE_EXPIRED", "parent lease ended", field="leaseId")
            ttl_ms = min(ttl_ms, int((parent.expires_mono - now_mono) * 1000))
            if ttl_ms < 1:
                raise BhmsError("LEASE_EXPIRED", "parent lease is expiring", field="leaseId")
        lease.ttl_ms = ttl_ms
        lease.expires_mono = now_mono + ttl_ms / 1000
        lease.expires_ns = wall + ttl_ms * 1_000_000
        self._arm(lease)
        return lease

    def release(self, principal: Principal, lease_id: str) -> Lease:
        """Release an active lease; fires end hooks and raises fences so running ops under onLeaseLoss react."""
        lease = self._owned(principal, lease_id)
        if lease.state == "active":
            if lease.parent_lease_id is None:
                self._last_fence += 1
                for resource in lease.resources:
                    self._highest[resource] = self._last_fence
            self._end(lease, "released")
        return lease

    # ------------------------------------------------------------------ fencing

    def check(self, principal: Principal, lease_id: str | None, resources: Iterable[str]) -> Lease:
        """The admission/pre-dispatch check of BHMS-LSE-010; returns the lease or raises its exact refusal."""
        topo = self._topo()
        needed = list(topo.cover(resources))
        if lease_id is None:
            raise BhmsError("LEASE_REQUIRED", f"this needs a lease on {', '.join(needed)}", field="leaseId", bound=needed,
                            hint=f"acquire a lease on {', '.join(needed)} with leases/acquire and pass its leaseId")
        lease = self.get(lease_id)
        if lease is None or lease.state in ("expired", "released"):
            state = "unknown" if lease is None else lease.state
            raise BhmsError("LEASE_EXPIRED", f"lease {lease_id} is {state}", field="leaseId",
                            hint="acquire a new lease with leases/acquire")
        if lease.state == "revoked":
            raise BhmsError("FENCED", f"lease {lease_id} was revoked", field="leaseId",
                            hint="a stop or policy revoked it; acquire a new lease")
        if lease.principal != principal.id:
            raise BhmsError("LEASE_CONFLICT", f"lease {lease_id} belongs to another principal", field="leaseId",
                            hint="use a lease you acquired yourself")
        covered = topo.cover(lease.resources)
        missing = [r for r in needed if r not in covered]
        if missing:
            raise BhmsError("LEASE_CONFLICT", f"lease {lease_id} does not cover {', '.join(missing)}",
                            field="leaseId", bound=missing,
                            hint=f"acquire a lease that covers {', '.join(needed)}")
        superseded = [r for r in needed if self._highest.get(r, 0) > lease.fence]
        if superseded:
            raise BhmsError("FENCED", f"lease {lease_id} was superseded on {', '.join(superseded)}", field="leaseId",
                            hint="a newer lease exists for these resources; acquire a new lease")
        return lease

    def admit(self, principal: Principal, lease_id: str | None, resources: Iterable[str], *,
              required: bool, action_ref: str | None = None) -> Lease | None:
        """The lease check of one request that uses ``resources`` (an action, at admission and before dispatch).

        A supplied ``lease_id`` is always validated with :meth:`check`, whether or not the action declares
        ``requiresLease`` (BHMS-LSE-005, BHMS-LSE-007, BHMS-LSE-010). Without one, an action that requires a lease is
        ``LEASE_REQUIRED``; any other is refused with ``LEASE_CONFLICT`` while a lease is ``active`` on one of its
        resources (BHMS-LSE-014) — the refusal names the resources, never the holder, and is the same for every caller,
        the holder included. Returns the lease the request runs under, or None when it needs and has none.
        """
        needed = list(resources)
        if lease_id is not None or required:
            lease = self.check(principal, lease_id, needed)
            if action_ref is not None and lease.allowed_actions is not None and action_ref not in lease.allowed_actions:
                raise BhmsError("UNAUTHORIZED", f"delegated lease does not permit {action_ref}",
                                field="leaseId", bound=list(lease.allowed_actions), may_have_acted=False)
            return lease
        leased = [r for r in needed if self.holder_of(r) is not None]
        if leased:
            raise BhmsError("LEASE_CONFLICT", f"{', '.join(leased)} {'is' if len(leased) == 1 else 'are'} leased and "
                            "this request presents no lease", field="leaseId", bound=leased,
                            hint=f"pass the leaseId of the lease on {', '.join(leased)} if you hold it; otherwise wait "
                                 "until that lease ends and retry (BHMS-LSE-014)")
        return None

    def _interrupt_grants(self, matches: Callable[[_Grant], bool]) -> None:
        for waiter in self._waiters:
            if matches(waiter.grant):
                waiter.grant.revoked = True
                waiter.event.set()
        for pending in self._preparing:
            if matches(pending):
                pending.revoked = True

    def revoke_covering(self, resources: Iterable[str], *, reason: str = "stop") -> list[Lease]:
        """Revoke every active lease covering any of ``resources`` and raise their fences (BHMS-AUTH-021)."""
        topo = self._topo()
        wanted = set(topo.cover(resources))
        self._interrupt_grants(lambda pending: topo.overlaps(wanted, pending.resources))
        revoked = self._revoke([lease for lease in self.active() if topo.overlaps(wanted, lease.resources)])
        if revoked:
            fence = max((self._highest.get(r, 0) for lease in revoked for r in lease.resources), default=0)
            if fence:
                for r in wanted:
                    self._highest[r] = max(self._highest.get(r, 0), fence)
        return revoked

    def revoke(self, lease_id: str) -> Lease | None:
        """Revoke one active lease (a gateway whose upstream lease was lost) and raise the fence of its resources;
        None when it is unknown or not active."""
        lease = self.get(lease_id)
        revoked = self._revoke([lease]) if lease is not None and lease.state == "active" else []
        return revoked[0] if revoked else None

    def _revoke(self, revoked: list[Lease]) -> list[Lease]:
        if not revoked:
            return []
        # A delegated child shares its parent's fence. Revoking only that child denies it
        # by state and must not invalidate its parent or consume the parent's reserved number.
        if any(lease.parent_lease_id is None for lease in revoked):
            self._last_fence += 1
        for lease in revoked:
            if lease.parent_lease_id is None:
                for resource in lease.resources:
                    self._highest[resource] = self._last_fence
            self._end(lease, "revoked")
        return revoked

    def revoke_principal(self, principal_id: str) -> list[Lease]:
        """Revoke the active leases of a principal whose ``lease`` scope was removed (BHMS-AUTH-013)."""
        self._interrupt_grants(lambda pending: pending.principal == principal_id)
        found = [lease for lease in self.active() if lease.principal == principal_id]
        return self._revoke(found)

    # ------------------------------------------------------------------ expiry

    def _arm(self, lease: Lease) -> None:
        if lease.timer is not None:
            lease.timer.cancel()
        loop = asyncio.get_running_loop()
        lease.timer = loop.call_at(loop.time() + max(0.0, lease.expires_mono - time.monotonic()),
                                   self._expire_if_due, lease)

    def _expire_if_due(self, lease: Lease) -> bool:
        """Expire ``lease`` when its TTL has passed on the monotonic clock; True if it is (now) expired."""
        if lease.state != "active":
            return lease.state == "expired"
        if time.monotonic() < lease.expires_mono:
            if lease.timer is None or lease.timer.cancelled():
                self._arm(lease)
            return False
        self._end(lease, "expired")
        return True

    def _end(self, lease: Lease, state: str) -> None:
        if lease.state != "active":
            return
        lease.state = state
        if lease.parent_lease_id is not None:
            self._children.get(lease.parent_lease_id, set()).discard(lease.lease_id)
        if lease.timer is not None:
            lease.timer.cancel()
            lease.timer = None
        for resource in lease.resources:
            if self._holder.get(resource) == lease.lease_id:
                del self._holder[resource]
        # Cascade termination to any delegated child sub-leases immediately
        for child_id in list(self._children.pop(lease.lease_id, ())):
            child = self._leases.get(child_id)
            if child is not None and child.state == "active":
                self._end(child, state)
        self._notify_waiters()
        if self._on_end is not None:
            self._on_end(lease, state)

    def _trim(self) -> None:
        while len(self._leases) > self._remember:
            oldest_id, oldest = next(iter(self._leases.items()))
            if oldest.state == "active":
                self._leases.move_to_end(oldest_id)
                if all(lease.state == "active" for lease in self._leases.values()):
                    return
                continue
            del self._leases[oldest_id]

    def close(self) -> None:
        for lease in self._leases.values():
            if lease.timer is not None:
                lease.timer.cancel()
                lease.timer = None


__all__ = ["Lease", "LeaseManager"]
