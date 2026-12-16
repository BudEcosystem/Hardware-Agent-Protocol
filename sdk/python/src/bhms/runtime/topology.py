"""Resource topology graphs and compatibility digests (17-drivers-and-topology.md, v0.3)."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable
from typing import Any

from bhms.protocol.canonical import digest
from bhms.server.decorators import DescriptionError


class ResourceTopology:
    """Validated DAG of resource aliases, containment (``partOf``), and mutual exclusion (``exclusiveWith``).

    - ``aliases`` maps alternate resource IDs to a canonical resource ID.
    - ``partOf`` maps child resource IDs to a parent composite resource ID (e.g. ``stage/x -> stage/xyz``).
    - ``exclusiveWith`` maps a resource ID to mutually incompatible resource IDs (symmetrized automatically).
    """

    def __init__(
        self,
        *,
        aliases: dict[str, str] | None = None,
        part_of: dict[str, str] | None = None,
        exclusive_with: dict[str, list[str] | tuple[str, ...]] | None = None,
        operates: dict[str, list[str] | tuple[str, ...]] | None = None,
        operated_by: dict[str, list[str] | tuple[str, ...]] | None = None,
        observes: dict[str, list[str] | tuple[str, ...]] | None = None,
        observed_by: dict[str, list[str] | tuple[str, ...]] | None = None,
        stop_coupled_with: dict[str, list[str] | tuple[str, ...]] | None = None,
    ) -> None:
        self.aliases: dict[str, str] = dict(aliases or {})
        self.part_of: dict[str, str] = {}
        self.children: dict[str, set[str]] = defaultdict(set)
        self.exclusive: dict[str, set[str]] = defaultdict(set)
        self.operates: dict[str, set[str]] = defaultdict(set)
        self.operated_by: dict[str, set[str]] = defaultdict(set)
        self.observes: dict[str, set[str]] = defaultdict(set)
        self.observed_by: dict[str, set[str]] = defaultdict(set)
        self.stop_coupled: dict[str, set[str]] = defaultdict(set)

        # 1. Validate alias chain acyclicity
        for src in self.aliases:
            self._resolve_alias(src, check_cycles=True)

        # 2. Canonicalize & validate partOf DAG
        for child, parent in (part_of or {}).items():
            c = self._resolve_alias(child)
            p = self._resolve_alias(parent)
            if c == p:
                raise DescriptionError(f"topology.partOf cannot map {child!r} to itself")
            self.part_of[c] = p
            self.children[p].add(c)
        for node in self.part_of:
            seen: set[str] = set()
            cur: str | None = node
            while cur is not None:
                if cur in seen:
                    raise DescriptionError(f"cycle in topology.partOf involving {cur!r}")
                seen.add(cur)
                cur = self.part_of.get(cur)

        # 3. Canonicalize & symmetrize exclusiveWith
        for src, targets in (exclusive_with or {}).items():
            a = self._resolve_alias(src)
            for tgt in targets:
                b = self._resolve_alias(tgt)
                if a == b:
                    continue
                self.exclusive[a].add(b)
                self.exclusive[b].add(a)

        # 4. Directed physical mediation, observation & coupled-stop edges (v0.4)
        for src, targets in (operates or {}).items():
            for tgt in targets:
                if src != tgt:
                    self.operates[src].add(tgt)
                    self.operated_by[tgt].add(src)
        for tgt, srcs in (operated_by or {}).items():
            for src in srcs:
                if src != tgt:
                    self.operated_by[tgt].add(src)
                    self.operates[src].add(tgt)
        for src, targets in (observes or {}).items():
            for tgt in targets:
                if src != tgt:
                    self.observes[src].add(tgt)
                    self.observed_by[tgt].add(src)
        for tgt, srcs in (observed_by or {}).items():
            for src in srcs:
                if src != tgt:
                    self.observed_by[tgt].add(src)
                    self.observes[src].add(tgt)
        for src, targets in (stop_coupled_with or {}).items():
            for tgt in targets:
                if src != tgt:
                    self.stop_coupled[src].add(tgt)
                    self.stop_coupled[tgt].add(src)

    @classmethod
    def from_wire(cls, raw: dict[str, Any] | None) -> ResourceTopology:
        if not raw:
            return cls()
        return cls(
            aliases=raw.get("aliases"),
            part_of=raw.get("partOf"),
            exclusive_with=raw.get("exclusiveWith"),
            operates=raw.get("operates"),
            operated_by=raw.get("operatedBy"),
            observes=raw.get("observes"),
            observed_by=raw.get("observedBy"),
            stop_coupled_with=raw.get("stopCoupledWith"),
        )

    @classmethod
    def merge(cls, topologies: Iterable[ResourceTopology]) -> ResourceTopology:
        aliases: dict[str, str] = {}
        part_of: dict[str, str] = {}
        exclusive_with: dict[str, list[str]] = {}
        operates: dict[str, list[str]] = {}
        observes: dict[str, list[str]] = {}
        stop_coupled: dict[str, list[str]] = {}
        for topo in topologies:
            for k, v in topo.aliases.items():
                if k in aliases and aliases[k] != v:
                    raise DescriptionError(f"conflicting alias for resource {k!r}")
                aliases[k] = v
            for c, p in topo.part_of.items():
                if c in part_of and part_of[c] != p:
                    raise DescriptionError(f"conflicting partOf parent for resource {c!r}")
                part_of[c] = p
            for k, vs in topo.exclusive.items():
                exclusive_with.setdefault(k, []).extend(sorted(vs))
            for k, vs in topo.operates.items():
                operates.setdefault(k, []).extend(sorted(vs))
            for k, vs in topo.observes.items():
                observes.setdefault(k, []).extend(sorted(vs))
            for k, vs in topo.stop_coupled.items():
                stop_coupled.setdefault(k, []).extend(sorted(vs))
        return cls(
            aliases=aliases, part_of=part_of, exclusive_with=exclusive_with,
            operates=operates, observes=observes, stop_coupled_with=stop_coupled,
        )

    def stop_coupled_devices(self, device_ids: str | Iterable[str]) -> list[str]:
        """Expand ``device_ids`` across ``stopCoupledWith`` and ``operatedBy`` edges (BHMS-AUTH-028)."""
        out: list[str] = []
        seen: set[str] = set()
        queue = deque([device_ids] if isinstance(device_ids, str) else device_ids)
        while queue:
            cur = queue.popleft()
            if cur in seen:
                continue
            seen.add(cur)
            out.append(cur)
            for nb in sorted(set(self.stop_coupled.get(cur, ())) | set(self.operated_by.get(cur, ()))):
                if nb not in seen:
                    queue.append(nb)
        return out

    def operated_targets_of(self, device_id: str) -> set[str]:
        """Devices physically operated by ``device_id`` (for external-perturbation invalidation)."""
        return set(self.operates.get(device_id, ()))

    def _resolve_alias(self, resource: str, *, check_cycles: bool = False) -> str:
        cur = resource
        seen: set[str] = set()
        while cur in self.aliases:
            if cur in seen:
                if check_cycles:
                    raise DescriptionError(f"cycle in topology.aliases involving {resource!r}")
                break
            seen.add(cur)
            cur = self.aliases[cur]
        return cur

    def canonicalize(self, resource: str) -> str:
        """Resolve any alias for ``resource`` to its canonical resource ID."""
        return self._resolve_alias(resource)

    def cover(self, resources: Iterable[str]) -> tuple[str, ...]:
        """Resources owned by a grant/action over ``resources`` (canonical aliases + transitive descendants)."""
        out: set[str] = set()
        stack = [self.canonicalize(r) for r in resources]
        while stack:
            cur = stack.pop()
            if cur in out:
                continue
            out.add(cur)
            stack.extend(self.children.get(cur, ()))
        return tuple(sorted(out))

    def ancestors(self, resources: Iterable[str]) -> set[str]:
        """All composite ancestor resources containing any resource in ``resources``."""
        out: set[str] = set()
        stack = [self.canonicalize(r) for r in resources]
        while stack:
            cur = stack.pop()
            parent = self.part_of.get(cur)
            if parent is not None and parent not in out:
                out.add(parent)
                stack.append(parent)
        return out

    def conflict_set(self, resources: Iterable[str]) -> set[str]:
        """Full set of canonical resources that conflict with ``resources`` (cover | ancestors | exclusiveWith)."""
        cov = set(self.cover(resources))
        anc = self.ancestors(cov)
        out = cov | anc
        extra: set[str] = set()
        for r in out:
            extra.update(self.exclusive.get(r, ()))
        # Exclusive targets also expand downward across any child parts
        return out | set(self.cover(extra))

    def overlaps(self, a: Iterable[str], b: Iterable[str]) -> bool:
        """Whether two resource sets interfere under aliases, containment, or mutual exclusion."""
        ca = self.conflict_set(a)
        cb = set(self.cover(b))
        cb_all = self.conflict_set(b)
        ca_cov = set(self.cover(a))
        return bool((ca & cb) or (cb_all & ca_cov))

    def wire(self) -> dict[str, Any] | None:
        if not (self.aliases or self.part_of or self.exclusive or self.operates or self.observes or self.stop_coupled):
            return None
        out: dict[str, Any] = {}
        if self.aliases:
            out["aliases"] = dict(sorted(self.aliases.items()))
        if self.part_of:
            out["partOf"] = dict(sorted(self.part_of.items()))
        if self.exclusive:
            out["exclusiveWith"] = {k: sorted(v) for k, v in sorted(self.exclusive.items())}
        if self.operates:
            out["operates"] = {k: sorted(v) for k, v in sorted(self.operates.items())}
        if self.observes:
            out["observes"] = {k: sorted(v) for k, v in sorted(self.observes.items())}
        if self.stop_coupled:
            out["stopCoupledWith"] = {k: sorted(v) for k, v in sorted(self.stop_coupled.items())}
        return out


def schema_digest(description: dict[str, Any]) -> str:
    """Digest of a DeviceDescription's structural interfaces (excluding human prose like name/summary/description)."""
    props = {
        k: {pk: pv for pk, pv in v.items() if pk != "description"}
        for k, v in (description.get("properties") or {}).items()
    }
    actions = {
        k: {ak: av for ak, av in v.items() if ak not in ("description", "preconditions")}
        for k, v in (description.get("actions") or {}).items()
    }
    events = {
        k: {ek: ev for ek, ev in v.items() if ek != "description"}
        for k, v in (description.get("events") or {}).items()
    }
    safety = dict(description.get("safety") or {})
    safety.pop("summary", None)
    body: dict[str, Any] = {
        "deviceId": description["deviceId"],
        "resources": description.get("resources", []),
        "properties": props,
        "actions": actions,
        "safety": safety,
    }
    if events:
        body["events"] = events
    if "topology" in description:
        body["topology"] = description["topology"]
    return digest(body)


def effective_digest(description: dict[str, Any], *, allowed_actions: Iterable[str] | None = None,
                     bounds: dict[str, dict[str, Any]] | None = None) -> str:
    """Digest of a DeviceDescription narrowed to a caller's permitted actions and policy bounds."""
    allowed = set(allowed_actions) if allowed_actions is not None else None
    actions: dict[str, Any] = {}
    for name, spec in (description.get("actions") or {}).items():
        if allowed is not None and name not in allowed:
            continue
        actions[name] = {**spec, **({"policyBounds": bounds[name]} if bounds and name in bounds else {})}
    return digest({
        "schemaDigest": description.get("schemaDigest") or schema_digest(description),
        "actions": actions,
    })
