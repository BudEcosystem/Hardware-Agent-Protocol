"""One attempt at a revision-bracketed read of side-effect-free properties."""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from time import monotonic_ns
from typing import TYPE_CHECKING

from bhms.protocol import schema
from bhms.protocol import types as t
from bhms.protocol.errors import BhmsError
from bhms.protocol.version import V0_3

if TYPE_CHECKING:
    from bhms.client.client import Client

_MS = 1_000_000
_MAX_SAFE = 2**53 - 1


@dataclass(frozen=True)
class SampleRef:
    """A property pinned to the device description digest seen during discovery."""

    device_id: str
    property: str
    digest: str


@dataclass(frozen=True)
class ConsistentRead:
    """Observations in request order, aged to one local instant. Retain both revision readings."""

    revision: SampleRef
    samples: tuple[SampleRef, ...]
    before: t.Observation
    observations: tuple[t.Observation, ...]
    after: t.Observation
    max_age_ms: int
    _checked_ns: int = field(repr=False)

    def at_use(self) -> tuple[t.Observation, ...]:
        """Recheck the age of the entire group, including the revision, before delayed use."""
        elapsed = _ceil_ms(monotonic_ns() - self._checked_ns)
        return _aged((self.before, *self.observations, self.after), elapsed, self.max_age_ms)[1:-1]


def _ceil_ms(ns: int) -> int:
    return (max(0, ns) + _MS - 1) // _MS


def _stale(reason: str, member: str) -> BhmsError:
    return BhmsError("STALE", reason, field=member, retry="never",
                     hint="Discard the whole group. Check the station revision, descriptions and acquisition timing.")


def _aged(items: tuple[t.Observation, ...], elapsed: int, limit: int) -> tuple[t.Observation, ...]:
    if any(o.age_ms is None or o.age_ms + elapsed > limit for o in items):
        raise _stale("group exceeds the requested age at use", "maxAgeMs")
    return tuple(o.model_copy(update={"age_ms": o.age_ms + elapsed}) for o in items)


async def read_consistent(client: Client, revision: SampleRef, samples: tuple[SampleRef, ...], *,
                          max_age_ms: int, timeout: float | None) -> ConsistentRead:
    if client.version < V0_3:
        raise BhmsError("UNSUPPORTED_VERSION", "consistent reads require challenged reads",
                        hint="Use BHMS v0.3 or later.")
    if not samples or type(max_age_ms) is not int or not 0 < max_age_ms <= _MAX_SAFE:
        raise BhmsError("INVALID_ARGUMENT", "expected samples and a positive integer age budget",
                        hint="Give at least one property and a positive max_age_ms in milliseconds.")
    refs = (revision, *samples)
    pins: dict[str, str] = {}
    seen: set[tuple[str, str]] = set()
    for ref in refs:
        schema.validate("DeviceId", ref.device_id)
        schema.validate("Name", ref.property)
        schema.validate("Digest", ref.digest)
        key = (ref.device_id, ref.property)
        if key in seen or pins.setdefault(ref.device_id, ref.digest) != ref.digest:
            raise BhmsError("INVALID_ARGUMENT", "duplicate property or conflicting device pins",
                            hint="Use distinct properties and one digest per device, including the revision.")
        seen.add(key)

    deadline: int | None = None

    def check_age(now: int) -> None:
        if deadline is not None and now > deadline:
            raise _stale("group exceeds the requested age at use", "maxAgeMs")

    async def describe() -> dict[str, t.DeviceDescription]:
        descriptions = {}
        for device, pin in pins.items():
            check_age(monotonic_ns())
            desc = (await client.devices_describe(device, digest=pin, timeout=timeout)).description
            if desc.device_id != device or desc.digest != pin:
                raise _stale("device description changed", "digest")
            descriptions[device] = desc
        return descriptions

    descriptions = await describe()
    properties = {}
    for ref in refs:
        prop = descriptions[ref.device_id].properties.get(ref.property)
        if prop is None or not isinstance(prop.schema_, dict) or prop.read_effect != "none" or prop.requires_lease or prop.evidence == "commanded":
            raise BhmsError("UNSUPPORTED", "group contains an ineligible property", field="property",
                            hint="Use described, non-commanded observations without read effects or lease requirements.")
        properties[ref] = prop

    captured = []
    for ref in (*refs, revision):
        prop = properties[ref]
        nonce = secrets.token_hex(16)
        start = monotonic_ns()
        check_age(start)
        obs = (await client.properties_read(ref.device_id, ref.property, max_age_ms=max_age_ms,
                                            fresh=True, challenge=nonce, timeout=timeout)).observation
        if obs is None or obs.challenge != nonce or obs.quality != "valid" or obs.value is None or obs.evidence != prop.evidence:
            raise _stale("unusable observation or unexpected evidence", ref.property)
        if obs.unit != prop.schema_.get("x-bhms-unit") or not schema.compile_schema(prop.schema_).is_valid(obs.value):
            raise _stale("observation does not match its description", ref.property)
        if ref == revision and not ((type(obs.value) is str and obs.value.strip())
                                    or (type(obs.value) is int and 0 <= obs.value <= _MAX_SAFE)):
            raise _stale("expected a nonempty string or nonnegative integer revision", "revision")
        if obs.age_ms is None:
            raise _stale("observation age is unbounded", "maxAgeMs")
        expiry = start + (max_age_ms - obs.age_ms) * _MS
        deadline = min(deadline, expiry) if deadline is not None else expiry
        check_age(monotonic_ns())
        captured.append((start, obs))

    first, last = captured[0][1], captured[-1][1]
    if first.epoch != last.epoch or last.sequence <= first.sequence or first.value != last.value:
        raise _stale("station changed or revision acquisition did not advance", "revision")
    await describe()
    end = monotonic_ns()
    check_age(end)
    aged = tuple(o.model_copy(update={"age_ms": o.age_ms + _ceil_ms(end - start)}) for start, o in captured)
    return ConsistentRead(revision, samples, aged[0], aged[1:-1], aged[-1], max_age_ms, end)
