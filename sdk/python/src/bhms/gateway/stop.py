"""Plan one upstream's stop requests and check its per-device confirmations."""
from __future__ import annotations

from typing import Any

from bhms.gateway.catalog import CatalogEntry
from bhms.protocol.types import DeviceStop, to_wire
from bhms.runtime.topology import ResourceTopology

_MAX_TARGETS = 256  # StopParams.deviceIds.maxItems


def _independent_batches(entries: list[CatalogEntry]) -> list[list[CatalogEntry]]:
    """Keep each symmetric cascade in one request, without widening to the upstream's scope=all."""
    if len(entries) <= _MAX_TARGETS:
        return [entries]
    graph = ResourceTopology.merge(ResourceTopology.from_wire(e.description.get("topology")) for e in entries)
    remaining = {e.device_id: e for e in entries}
    batches: list[list[CatalogEntry]] = []
    batch: list[CatalogEntry] = []
    for entry in entries:
        if remaining.pop(entry.device_id, None) is None:
            continue
        group = [entry]
        for member in group:
            for peer in sorted(graph.stop_coupled.get(member.device_id, ())):
                other = remaining.pop(peer, None)
                if other is not None:
                    group.append(other)
        if batch and len(batch) + len(group) > _MAX_TARGETS:
            batches.append(batch)
            batch = []
        batch.extend(group)
    return [*batches, batch]


def stop_batches(entries: list[CatalogEntry], inventory: list[CatalogEntry] | None) -> list[tuple[list[CatalogEntry], bool]]:
    """Separate targets whose peer-side expansion could leave the caller's scope.

    Walk backwards from omitted devices, including reverse operatedBy links.
    An older peer can still serve every unaffected component independently.
    """
    ordinary, bounded = entries, []
    if inventory and len(entries) < len(inventory):
        graph = ResourceTopology.merge(ResourceTopology.from_wire(e.description.get("topology")) for e in inventory)
        selected = {e.device_id for e in entries}
        queue = [e.device_id for e in inventory if e.device_id not in selected]
        outside = set(queue)
        for device in queue:
            for peers in (graph.stop_coupled.get(device, ()), graph.operates.get(device, ())):
                for peer in peers:
                    if peer not in outside:
                        outside.add(peer)
                        queue.append(peer)
        ordinary = [e for e in entries if e.device_id not in outside]
        bounded = [e for e in entries if e.device_id in outside]
    batches = [(batch, False) for batch in _independent_batches(ordinary)] if ordinary else []
    batches.extend((bounded[i:i + _MAX_TARGETS], True) for i in range(0, len(bounded), _MAX_TARGETS))
    return batches


def stop_ids(batch: list[CatalogEntry]) -> list[str]:
    # Only a single connected component can exceed the wire limit. Its seeds
    # reach every member (§17.5). Require an actual result for each one below.
    return [e.upstream_id for e in batch[:_MAX_TARGETS]]


def interruption(event: dict[str, Any]) -> str | None:
    """An unsolicited stop can itself be terminal (e.g. Compact STOP_ACK with token zero).

    Ignore only an explicit follow-up to a request the peer already recorded.
    """
    data = event.get("data")
    if event.get("type") == "device.offline":
        return "device offline at upstream"
    if event.get("type") == "device.fault" and isinstance(data, dict) and data.get("code") == "UPSTREAM_EVENTS_GAP":
        return "upstream event history gap"
    if event.get("type") == "stop" and not (
        isinstance(data, dict) and data.get("phase") == "outcome" and data.get("outcome") in ("confirmed", "failed")
    ):
        return "stop reported by upstream"
    return None


def stop_reports(response: dict[str, Any]) -> dict[str, dict[str, Any] | None]:
    """Missing, duplicate or malformed reports cannot establish a stop (AUTH-022)."""
    reports: dict[str, dict[str, Any] | None] = {}
    rows = response.get("stops") if isinstance(response, dict) else None
    if isinstance(rows, list):
        for row in rows:
            key = row.get("deviceId") if isinstance(row, dict) else None
            if not isinstance(key, str):
                continue
            if key in reports:
                reports[key] = None
                continue
            try:
                report = DeviceStop.model_validate(row)
            except ValueError:
                reports[key] = None
            else:
                reports[key] = to_wire(report)
    return reports
