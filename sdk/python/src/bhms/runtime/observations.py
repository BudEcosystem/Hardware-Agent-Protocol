"""Observations: acquisition, retention, freshness and rate-limited subscriptions (spec/bhms/05-observations.md).

:class:`ObservationHub` owns one retained sample per ``(deviceId, property)`` and turns samples into ``Observation``
objects at response time:

* a getter that raises, times out or returns ``None`` (or a value that fails the property schema) yields
  ``quality: "invalid"`` and ``value: null`` — never zero, a default or the previous sample (BHMS-OBS-001);
* ``ageMs`` is computed on the monotonic clock from the *start* of the acquisition plus the declared bounded latency,
  so it never under-states the age and wall-clock steps cannot shrink it; an unbounded latency gives
  ``acquiredAt``/``ageMs`` ``null`` and fails every ``maxAgeMs`` (BHMS-OBS-003); re-reading never refreshes it;
* ``sequence`` increases by one per acquisition; ``epoch`` is minted per process because sequences restart with it
  (BHMS-OBS-004); numeric values carry ``unit`` (BHMS-OBS-005);
* ``properties/read`` honours ``maxAgeMs`` and ``fresh`` or answers ``STALE`` naming the parameter (BHMS-OBS-010); a
  fresh acquisition of a ``transaction`` property needs an ``invoke`` scope on ``<deviceId>/<property>`` and, when the
  property requires one, a lease (BHMS-OBS-011, BHMS-AUTH-012); an unknown property is ``INVALID_ARGUMENT`` listing
  the property names (BHMS-OBS-012);
* :meth:`ObservationHub.require_fresh` enforces an action's ``requiresFresh`` (BHMS-OBS-030);
* subscriptions are delivered at most once per ``max(minIntervalMs, capabilities.observations.minIntervalMs)`` per
  subscriber, with the latest sample sent when the floor ends, except that a change of ``quality`` is delivered at once
  (BHMS-OBS-021, BHMS-LIF-043). While a property with a getter and ``readEffect: "none"`` has subscribers it is polled
  at that rate; ``transaction`` properties are never polled (BHMS-OBS-022). Values over 64 KiB are never sent
  (BHMS-EVT-030).

Thread-safety: one event loop.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import secrets
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bhms.protocol import schema as schema_module
from bhms.protocol.canonical import canonical
from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import iso, now_ns
from bhms.server.context import Reading
from bhms.server.decorators import FreshnessRequirement, PropertySpec

if TYPE_CHECKING:
    from bhms.runtime.authority import Principal
    from bhms.server.device import Device
    from bhms.server.server import DeviceServer

log = logging.getLogger("bhms.observations")
MAX_NOTIFICATION_BYTES = 64 * 1024


@dataclass
class Sample:
    """One acquisition as retained by the server."""

    value: Any
    quality: str
    evidence: str
    started_mono: float | None  # monotonic start of the acquisition
    acquired_ns: int | None
    received_ns: int
    latency_ms: float | None  # None when acquisition latency is unbounded (ageMs/acquiredAt null on wire)
    sequence: int
    uncertainty: float | None = None
    source: str | None = None
    epoch: str | None = None  # the device's own boot epoch (BHMS-CMP-060); None: the hub's


@dataclass
class _Subscriber:
    deliver: Callable[[dict[str, Any]], None]
    floor_s: float
    last_mono: float = -math.inf
    last_quality: str | None = None
    pending: asyncio.TimerHandle | None = None


@dataclass
class _PropertyState:
    sample: Sample | None = None
    generation: int = 0
    last_effect_mono: float | None = None
    sequence: int = 0
    subscribers: list[_Subscriber] = field(default_factory=list)
    poller: asyncio.Task[None] | None = None


class ObservationHub:
    """Retained observations and their subscribers for one server; see the module docstring."""

    def __init__(self, server: DeviceServer, *, min_interval_ms: int = 50,
                 clock_monitor: Any = None) -> None:
        self.server = server
        self.min_interval_ms = min_interval_ms
        self.clock_monitor = clock_monitor
        self.epoch = f"{server.store.epoch}:{secrets.token_hex(4)}"
        self._state: dict[tuple[str, str], _PropertyState] = {}
        self._validators: dict[tuple[str, str], Any] = {}
        # A source whose boot counter may repeat can restart without a link event.
        # Age alone cannot establish continuity for passive measurements on these devices.
        self.volatile_sources: set[str] = set()

    def _refresh_passive(self, device: Device, spec: PropertySpec) -> bool:
        return (device.device_id in self.volatile_sources and spec.getter is not None
                and spec.read_effect == "none")

    def _slot(self, device_id: str, prop: str) -> _PropertyState:
        state = self._state.get((device_id, prop))
        if state is None:
            state = self._state[(device_id, prop)] = _PropertyState()
        return state

    def reset_device(self, device: Device) -> None:
        """Discard all evidence from an earlier producer, including transactions in flight.

        A new boot can reset even consuming properties. Keep subscribers attached
        but never deliver a pending sample from the previous boot.
        """
        for prop in device.properties:
            state = self._state.get((device.device_id, prop))
            if state is None:
                continue
            state.generation += 1
            state.sample = None
            # A reconnect to the same boot can still deliver a pre-effect frame.
            # Keep the effect time until a new acquisition establishes order again.
            for sub in state.subscribers:
                if sub.pending is not None:
                    sub.pending.cancel()
                    sub.pending = None
                sub.last_mono = -math.inf
                sub.last_quality = None

    def after_effect(self, device: Device) -> None:
        """Forget the retained samples of ``device`` that can be acquired on demand (BHMS-OBS-006).

        An action that may have changed the device has just finished: a sample taken before it must not be presented as
        the current state, so the next plain read acquires a new one. Push-only properties (no getter) keep theirs, and so do ``readEffect: transaction`` properties: a plain
        read of them must stay a retained read (BHMS-OBS-011), never start a device transaction.
        """
        settled = time.monotonic()
        for prop, spec in device.properties.items():
            if spec.getter is not None and spec.read_effect != "transaction":
                # Even the first unsolicited sample can have been in flight at settlement.
                state = self._slot(device.device_id, prop)
                state.generation += 1
                state.sample = None
                state.last_effect_mono = settled

    # ------------------------------------------------------------------ presentation

    def local_age(self, device_id: str, prop: str, observation: dict[str, Any]) -> int | None:
        """Current age of this exact acquisition for an adapter sharing this process's monotonic clock."""
        state = self._state.get((device_id, prop))
        sample = state.sample if state else None
        if (sample is None or sample.sequence != observation.get("sequence")
                or (sample.epoch or self.epoch) != observation.get("epoch")):
            return None
        return self._age(sample)

    @staticmethod
    def _age(sample: Sample) -> int | None:
        if sample.started_mono is None or sample.latency_ms is None:
            return None
        return math.ceil((time.monotonic() - sample.started_mono) * 1000 + sample.latency_ms)

    def present(self, spec: PropertySpec, sample: Sample) -> dict[str, Any]:
        """The ``Observation`` of ``sample`` as of now (age and staleness are computed at response time)."""
        age = self._age(sample)
        quality = sample.quality
        if quality == "valid" and spec.validity_ms is not None and (age is None or age > spec.validity_ms):
            quality = "stale"
        obs: dict[str, Any] = {"value": sample.value if sample.quality in ("valid", "stale") else None}
        if spec.unit is not None:
            obs["unit"] = spec.unit
        obs.update(evidence=sample.evidence, quality=quality,
                   acquiredAt=iso(sample.acquired_ns) if (sample.acquired_ns is not None and sample.latency_ms is not None) else None,
                   receivedAt=iso(sample.received_ns), ageMs=age)
        if sample.uncertainty is not None:
            obs["uncertainty"] = sample.uncertainty
        obs.update(sequence=sample.sequence, epoch=sample.epoch or self.epoch)
        if sample.source is not None:
            obs["source"] = sample.source[:128]
        if self.clock_monitor is not None:
            clk = self.clock_monitor.snapshot()
            obs["clockDomain"] = clk.clock_domain
            obs["clockUncertaintyNs"] = clk.clock_uncertainty_ns
            obs["monotonicNs"] = (
                int(sample.started_mono * 1_000_000_000)
                if sample.started_mono is not None else clk.monotonic_ns
            )
        return obs

    def _validator(self, device: Device, spec: PropertySpec) -> Any:
        key = (device.device_id, spec.name)
        found = self._validators.get(key)
        if found is None:
            found = self._validators[key] = schema_module.compile_schema(spec.schema)
        return found

    def _record(self, device: Device, spec: PropertySpec, value: Any, quality: str, *, evidence: str | None,
                started_mono: float | None, acquired_ns: int | None, latency_ms: float | None,
                uncertainty: float | None, source: str | None, sequence: int | None = None,
                epoch: str | None = None) -> Sample:
        state = self._slot(device.device_id, spec.name)
        if quality in ("valid", "stale"):
            if value is None and not _allows_null(spec.schema):
                quality, value = "invalid", None
            elif not self._validator(device, spec).is_valid(value):
                log.error("%s.%s produced %r, which does not match its schema; reported as invalid",
                          device.device_id, spec.name, value)
                quality, value = "invalid", None
        else:
            value = None
        if latency_ms is None or not math.isfinite(latency_ms) or latency_ms < 0:
            latency_ms = None
            acquired_ns = None
        sample = Sample(value, quality, evidence or spec.evidence, started_mono, acquired_ns, now_ns(),
                        float(latency_ms) if latency_ms is not None else None,
                        sequence if sequence is not None else state.sequence + 1, uncertainty, source, epoch)
        previous = state.sample
        if sequence is not None and epoch is not None and previous is not None and previous.epoch == epoch:
            # Only a later sequence in a retained post-effect sample's epoch establishes
            # order without a clock. An older reply still belongs to its caller.
            if sequence <= previous.sequence:
                return sample
        elif state.last_effect_mono is not None and (started_mono is None or started_mono < state.last_effect_mono):
            # A push can predate the last effect even if it arrives after a new read.
            # Reserve the returned sequence, but do not retain or broadcast that value.
            state.sequence = sample.sequence
            return sample
        state.sequence = sample.sequence
        state.sample = sample
        if quality == "valid":
            device.report_alive()
        self._fan_out(device, spec, state, sample, previous)
        return sample

    # ------------------------------------------------------------------ acquisition

    async def acquire(self, device: Device, spec: PropertySpec, *, challenge: str | None = None,
                      before_read: Callable[[], None] | None = None) -> Sample | None:
        """Return None if an effect settled during acquisition. Do not publish a superseded reading."""
        if spec.getter is None:
            raise BhmsError("STALE", f"{device.device_id}.{spec.name} has no getter; its values are published by the "
                            "device", field="fresh", bound=True,
                            hint="read without fresh/maxAgeMs to get the latest published value, or subscribe")
        slot = self._slot(device.device_id, spec.name)
        bus = spec.bus or getattr(device, "bus", None)
        async with self.server.bus_lock(bus) if bus is not None else nullcontext():
            # Refused authority is a request error. Only driver errors become invalid samples.
            if before_read:
                before_read()
            generation = slot.generation
            started = time.monotonic()
            acquired = now_ns()
            try:
                value = await self._call_getter(device, spec, challenge=challenge)
            except asyncio.TimeoutError:
                if challenge is not None:
                    raise BhmsError("STALE", "challenged acquisition timed out", field="challenge",
                                    may_have_acted=spec.read_effect == "transaction", retry="never") from None
                log.warning("%s.%s acquisition exceeded %d ms", device.device_id, spec.name, spec.timeout_ms)
                value = Reading(None, quality="invalid", source=f"timeout after {spec.timeout_ms} ms")
            except Exception as exc:  # noqa: BLE001 - a failed measurement is reported, never substituted
                if challenge is not None:
                    if isinstance(exc, BhmsError):
                        raise
                    raise BhmsError("STALE", "challenged acquisition failed", field="challenge",
                                    may_have_acted=spec.read_effect == "transaction", retry="never") from exc
                log.warning("%s.%s acquisition failed: %s", device.device_id, spec.name, exc)
                value = Reading(None, quality="invalid")
        if slot.generation != generation:
            return None
        if isinstance(value, Reading):
            return self._record(device, spec, value.value, value.quality, evidence=value.evidence,
                                started_mono=started, acquired_ns=value.acquired_at_ns or acquired,
                                latency_ms=value.latency_ms, uncertainty=value.uncertainty, source=value.source,
                                sequence=value.sequence, epoch=value.epoch)
        return self._record(device, spec, value, "valid", evidence=None, started_mono=started, acquired_ns=acquired,
                            latency_ms=0.0, uncertainty=None, source=None)

    async def _call_getter(self, device: Device, spec: PropertySpec, *, challenge: str | None = None) -> Any:
        getter = spec.getter
        assert getter is not None
        kwargs = spec.getter_arguments(device, challenge=challenge)
        timeout = spec.timeout_ms / 1000
        if inspect.iscoroutinefunction(getter):
            return await asyncio.wait_for(getter(**kwargs), timeout)
        if spec.blocking:
            return await asyncio.wait_for(asyncio.to_thread(getter, **kwargs), timeout)
        return getter(**kwargs)

    async def publish(self, device: Device, prop: str, value: Any, *, quality: str = "valid",
                      uncertainty: float | None = None, source: str | None = None,
                      latency_ms: float | None = 0.0, evidence: str | None = None, sequence: int | None = None,
                      epoch: str | None = None) -> dict[str, Any]:
        """Record a value the device pushed; returns its ``Observation``. ``sequence`` and ``epoch`` are the device's
        own numbering (a compact endpoint's VALUE sequence and boot epoch, BHMS-CMP-060)."""
        spec = self.spec(device, prop)
        if quality not in ("valid", "stale", "invalid", "unknown"):
            raise ValueError("publish quality must be valid, stale, invalid or unknown")
        if latency_ms is not None and (not math.isfinite(latency_ms) or latency_ms < 0):
            latency_ms = None
        started = time.monotonic() - latency_ms / 1000 if latency_ms is not None else None
        sample = self._record(device, spec, value, quality, evidence=evidence, started_mono=started,
                              acquired_ns=now_ns() - int((latency_ms or 0) * 1e6), latency_ms=None if latency_ms is None
                              else 0.0, uncertainty=uncertainty, source=source, sequence=sequence, epoch=epoch)
        return self.present(spec, sample)

    # ------------------------------------------------------------------ reads

    def spec(self, device: Device, prop: str, field: str = "property") -> PropertySpec:
        spec = device.properties.get(prop)
        if spec is None:
            names = ", ".join(sorted(device.properties)) or "none"
            raise BhmsError("INVALID_ARGUMENT", f"{device.device_id} has no property {prop!r}", field=field,
                            hint=f"properties of {device.device_id}: {names}")
        return spec

    def _authorize_acquisition(self, device: Device, spec: PropertySpec, principal: Principal | None,
                               lease_id: str | None, *, implicit: bool = True) -> Callable[[], None] | None:
        if spec.read_effect != "transaction" or principal is None:
            return
        if not principal.can_invoke(device.device_id, spec.name, device.capabilities):
            raise BhmsError("UNAUTHORIZED", f"a fresh read of {device.device_id}.{spec.name} starts a device "
                            "transaction and needs an invoke scope", field="property",
                            hint=f"ask for scope invoke:{device.device_id}/{spec.name}, or read the retained "
                                 "observation without fresh/maxAgeMs (BHMS-AUTH-012)")
        resources = spec.resources or device.resources
        held = (self.server.leases.held_by(principal.id, resources)
                if implicit and spec.requires_lease and lease_id is None else None)
        effective_lease = lease_id or (held.lease_id if held is not None else None)
        # Pin any implicit grant now. An identical replacement after a bus wait
        # is a new decision by the caller, never authority for this old request.
        generation = self.server.stopper.generation.get(device.device_id, 0)

        def check() -> None:
            if self.server.stopper.generation.get(device.device_id, 0) != generation:
                raise BhmsError("DEVICE_UNAVAILABLE", "stopped before the device transaction", may_have_acted=False)
            self.server.leases.admit(principal, effective_lease, resources, required=bool(spec.requires_lease))

        check()
        return check

    async def read(self, device: Device, prop: str, *, max_age_ms: int | None = None, fresh: bool | None = None,
                   principal: Principal | None = None, lease_id: str | None = None,
                   challenge: str | None = None, internal: bool = False,
                   before_acquire: Callable[[], None] | None = None) -> dict[str, Any]:
        """``properties/read`` semantics (§5.2); ``internal`` reads run under an operation's own authority."""
        spec = self.spec(device, prop)
        state = self._slot(device.device_id, prop)
        requested = time.monotonic()
        sample = state.sample
        # Challenges belong to a single response and never to the retained sample.
        want_fresh = (bool(fresh) or challenge is not None
                      or (max_age_ms is not None and self._refresh_passive(device, spec)))
        if not want_fresh and sample is not None:
            if max_age_ms is None:
                return self.present(spec, sample)
            current = self.present(spec, sample)
            if current["ageMs"] is not None and current["ageMs"] <= max_age_ms:
                return current
        if spec.getter is None:
            if sample is None and not want_fresh and max_age_ms is None:
                return self._unknown(spec)
            what, bound = ("fresh", True) if want_fresh else ("maxAgeMs", max_age_ms)
            raise BhmsError("STALE", f"{device.device_id}.{prop} cannot be acquired on demand and its latest value "
                            f"does not satisfy {what}", field=what, bound=bound,
                            hint="this property is published by the device; read it without fresh/maxAgeMs, or "
                                 "subscribe to it")
        guard = None if internal else self._authorize_acquisition(device, spec, principal, lease_id)
        def check() -> None:
            if before_acquire:
                before_acquire()
            if guard:
                guard()

        sample = await self.acquire(device, spec, challenge=challenge, before_read=check)
        if sample is None:
            transaction = spec.read_effect == "transaction"
            raise BhmsError("STALE", f"{device.device_id}.{prop}: the device changed during acquisition",
                            field="fresh", bound=True, may_have_acted=transaction,
                            retry="never" if transaction else "backoff",
                            hint=("Check device state before requesting another transaction." if transaction
                                  else "request a new observation of the current state"))
        observation = self.present(spec, sample)
        if want_fresh and (sample.started_mono is None or sample.started_mono < requested):
            raise BhmsError("STALE", f"{device.device_id}.{prop}: no acquisition started after the request",
                            field="fresh", bound=True, hint="retry; the device did not acquire a new value")
        if max_age_ms is not None and (observation["ageMs"] is None or observation["ageMs"] > max_age_ms):
            if spec.read_effect == "transaction":
                raise BhmsError("STALE", f"{device.device_id}.{prop}: transaction result did not meet maxAgeMs",
                                field="maxAgeMs", bound=max_age_ms, may_have_acted=True, retry="never",
                                hint="The acquisition may have consumed a sample. Check device state before another read.")
            if observation["ageMs"] is None:  # unbounded acquisition latency: no age can satisfy a bound (BHMS-OBS-003)
                raise BhmsError("STALE", f"{device.device_id}.{prop}: the age of the newest observation is unknown "
                                "(the device reports no bounded acquisition latency), so it cannot satisfy maxAgeMs "
                                f"{max_age_ms}", field="maxAgeMs", bound=max_age_ms,
                                hint="read it without maxAgeMs and judge acquiredAt yourself, or give the device a "
                                     "bounded acquisition latency")
            raise BhmsError("STALE", f"{device.device_id}.{prop}: the newest observation is "
                            f"{observation['ageMs']} ms old, above maxAgeMs {max_age_ms}", field="maxAgeMs",
                            bound=max_age_ms, hint="ask for a larger maxAgeMs or check the device's acquisition "
                                                   "latency")
        if challenge is not None:
            observation["challenge"] = challenge
        return observation

    def _unknown(self, spec: PropertySpec) -> dict[str, Any]:
        obs: dict[str, Any] = {"value": None}
        if spec.unit is not None:
            obs["unit"] = spec.unit
        obs.update(evidence=spec.evidence, quality="unknown", acquiredAt=None, receivedAt=iso(now_ns()), ageMs=None,
                   sequence=0, epoch=self.epoch)
        return obs

    def _source(self, device: Device, req: FreshnessRequirement) -> Device:
        if req.device_id is None or req.device_id == device.device_id:
            return device
        source = self.server.devices.get(req.device_id)
        if source is None or source.status == "offline":
            raise BhmsError("DEVICE_UNAVAILABLE", f"required sensor {req.device_id} is unavailable",
                            hint="check the source device and its observation history")
        return source

    async def require_fresh(self, device: Device, requirements: tuple[FreshnessRequirement, ...],
                            principal: Principal | None, lease_id: str | None, *,
                            allow_transactions: bool = True,
                            before_acquire: Callable[[], None] | None = None) -> dict[str, dict[str, Any]]:
        """Hold a ``valid`` observation no older than ``maxAgeMs`` for each requirement, or refuse with ``STALE``
        naming ``requiresFresh[i]`` (BHMS-OBS-030)."""
        for index, req in enumerate(requirements):
            source = self._source(device, req)
            prop, max_age = req.property, req.max_age_ms
            spec = self.spec(source, prop)
            state = self._slot(source.device_id, prop)
            obs = self.present(spec, state.sample) if state.sample is not None else None
            if ((not _fresh_enough(obs, max_age) or self._refresh_passive(source, spec)) and spec.getter is not None
                    and (allow_transactions or spec.read_effect != "transaction")):
                permitted = True
                guard = None
                if spec.read_effect == "transaction" and principal is not None:
                    if not principal.can_invoke(source.device_id, spec.name, source.capabilities):
                        permitted = False
                    else:
                        guard = self._authorize_acquisition(source, spec, principal, lease_id, implicit=False)
                if permitted:
                    def check(req: FreshnessRequirement = req, guard: Callable[[], None] | None = guard) -> None:
                        if before_acquire:
                            before_acquire()
                        self._source(device, req)
                        if guard:
                            guard()

                    sample = await self.acquire(source, spec, before_read=check)
                    obs = self.present(spec, sample) if sample is not None else None
            self._check_requirement(source, index, prop, max_age, obs)
        # A later getter may have taken long enough to invalidate the first.
        return self.check_fresh(device, requirements)

    def check_fresh(self, device: Device, requirements: tuple[FreshnessRequirement, ...]) -> dict[str, dict[str, Any]]:
        """Recheck the latest retained values together, without starting another transaction under a bus lock."""
        held = {}
        for index, req in enumerate(requirements):
            source = self._source(device, req)
            prop = req.property
            sample = self._slot(source.device_id, prop).sample
            obs = self.present(self.spec(source, prop), sample) if sample is not None else None
            self._check_requirement(source, index, prop, req.max_age_ms, obs)
            if obs is not None:
                held[f"{source.device_id}/{prop}" if req.device_id else prop] = obs
        return held

    @staticmethod
    def _check_requirement(device: Device, index: int, prop: str, max_age: int, obs: dict[str, Any] | None) -> None:
        if not _fresh_enough(obs, max_age):
            quality = obs["quality"] if obs else "unknown"
            age = obs["ageMs"] if obs else None
            raise BhmsError("STALE", f"{device.device_id}.{prop} has no valid observation within {max_age} ms",
                            field=f"requiresFresh[{index}]", bound={"property": prop, "maxAgeMs": max_age},
                            hint=f"{prop} is {quality} (age {age} ms). Restore the sensor or wait for a valid reading.")

    # ------------------------------------------------------------------ subscriptions

    def subscribe(self, device: Device, prop: str, min_interval_ms: int | None,
                  deliver: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Deliver ``{"deviceId", "property", "observation"}`` on new acquisitions; returns the unsubscribe function."""
        spec = self.spec(device, prop)
        state = self._slot(device.device_id, prop)
        floor_ms = max(min_interval_ms or 0, self.min_interval_ms)
        sub = _Subscriber(deliver, floor_ms / 1000)
        state.subscribers.append(sub)
        self._ensure_poller(device, spec, state)

        def unsubscribe() -> None:
            if sub in state.subscribers:
                state.subscribers.remove(sub)
            if sub.pending is not None:
                sub.pending.cancel()
            if not state.subscribers and state.poller is not None:
                state.poller.cancel()
                state.poller = None

        return unsubscribe

    def _ensure_poller(self, device: Device, spec: PropertySpec, state: _PropertyState) -> None:
        if state.poller is not None or spec.getter is None or spec.read_effect != "none" or not state.subscribers:
            return
        state.poller = asyncio.get_running_loop().create_task(self._poll(device, spec, state),
                                                              name=f"bhms-poll-{device.device_id}.{spec.name}")

    async def _poll(self, device: Device, spec: PropertySpec, state: _PropertyState) -> None:
        try:
            while state.subscribers:
                interval = min(s.floor_s for s in state.subscribers)
                if spec.max_rate_hz:
                    interval = max(interval, 1 / spec.max_rate_hz)
                started = time.monotonic()
                await self.acquire(device, spec)
                await asyncio.sleep(max(0.0, interval - (time.monotonic() - started)))
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - polling stops but the server keeps running
            log.exception("polling %s.%s failed", device.device_id, spec.name)
        finally:
            if state.poller is asyncio.current_task():
                state.poller = None

    def _fan_out(self, device: Device, spec: PropertySpec, state: _PropertyState, sample: Sample,
                 previous: Sample | None) -> None:
        if not state.subscribers:
            return
        loop = asyncio.get_running_loop()
        for sub in list(state.subscribers):
            now = time.monotonic()
            quality_changed = sub.last_quality is not None and sub.last_quality != sample.quality
            if now - sub.last_mono >= sub.floor_s or quality_changed:
                if sub.pending is not None:
                    sub.pending.cancel()
                    sub.pending = None
                self._deliver(device, spec, state, sub)
            elif sub.pending is None:
                sub.pending = loop.call_at(loop.time() + (sub.last_mono + sub.floor_s - now),
                                           self._deliver, device, spec, state, sub)

    def _deliver(self, device: Device, spec: PropertySpec, state: _PropertyState, sub: _Subscriber) -> None:
        sub.pending = None
        if state.sample is None or sub not in state.subscribers:
            return
        params = {"deviceId": device.device_id, "property": spec.name,
                  "observation": self.present(spec, state.sample)}
        if len(canonical(params["observation"])) > MAX_NOTIFICATION_BYTES:
            log.error("%s.%s observation exceeds 64 KiB; not sent (BHMS-EVT-030)", device.device_id, spec.name)
            return
        sub.last_mono = time.monotonic()
        sub.last_quality = state.sample.quality
        sub.deliver(params)

    def close(self) -> None:
        for state in self._state.values():
            if state.poller is not None:
                state.poller.cancel()
            for sub in state.subscribers:
                if sub.pending is not None:
                    sub.pending.cancel()


def _allows_null(schema: dict[str, Any]) -> bool:
    kind = schema.get("type")
    return kind == "null" or (isinstance(kind, list) and "null" in kind) or None in schema.get("enum", [0])


def _fresh_enough(obs: dict[str, Any] | None, max_age: int) -> bool:
    return obs is not None and obs["quality"] == "valid" and obs["ageMs"] is not None and obs["ageMs"] <= max_age


__all__ = ["MAX_NOTIFICATION_BYTES", "ObservationHub", "Sample"]
