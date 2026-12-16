"""Compile a model's choice of passive numeric properties into a pinned v0.4 program.

No network calls. The application reviews the requested channels and units before
submission. Retain the plan and operation key to check the original result on replay.
"""
from __future__ import annotations

import json
import sys
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from bhms.protocol import schema
from bhms.protocol import types as t
from bhms.protocol.canonical import canonical, digest
from bhms.protocol.errors import BhmsError
from bhms.protocol.units import UNITS, convert


@dataclass(frozen=True)
class MeasurementChannel:
    """One numeric property and its device name, source unit, evidence and description digest."""

    device_id: str
    property: str
    name: str
    digest: str
    unit: str
    evidence: str
    _schema: bytes = field(repr=False)

    @property
    def units(self) -> tuple[str, ...]:
        """Compatible destination codes from the BHMS registry."""
        return tuple(code for code, u in UNITS.items() if u.dimension == UNITS[self.unit].dimension)


@dataclass(frozen=True)
class Measurement:
    """A converted value and unit with the selected channel and its original observation."""

    channel: MeasurementChannel
    unit: str
    value: float
    observation: t.Observation


@dataclass(frozen=True)
class MeasurementPlan:
    """Ordered outputs. Multiple units of one property share a single challenged acquisition."""

    requests: tuple[tuple[MeasurementChannel, str], ...]
    _challenges: tuple[str, ...]

    @property
    def program(self) -> dict[str, Any]:
        """A new copy on each access. Identical calls retain the same challenges and digest."""
        reads: dict[MeasurementChannel, str] = {}
        steps: list[dict[str, Any]] = []
        output = {}
        for i, (channel, unit) in enumerate(self.requests):
            if channel not in reads:
                key = reads[channel] = f"r{len(reads)}"
                steps.append({"kind": "read", "deviceId": channel.device_id, "property": channel.property,
                              "fresh": True, "challenge": self._challenges[len(reads) - 1], "saveAs": key})
                output[key] = "${" + key + "}"
            key = f"v{i}"
            steps.append({"kind": "let", "expr": "${" + reads[channel] + "}", "convertTo": unit, "saveAs": key})
            output[key] = "${" + key + "}"
        return {"bhmsProgram": "2027-01-15", "name": "measure", "description": "Read and convert measurements.",
                "input": {"type": "object", "properties": {}, "additionalProperties": False},
                "maxDurationMs": 1000 * (len(reads) + 1), "steps": steps, "output": output,
                "descriptionDigests": {c.device_id: c.digest for c in reads}}

    def readings(self, operation: t.Operation, *, operation_key: str) -> tuple[Measurement, ...]:
        """Check the complete recorded observation and conversion for every output or release none.

        This checks evidence at acquisition. Historical results do not imply current state.
        """
        def mismatch() -> BhmsError:
            return BhmsError("UNVERIFIED", "operation does not substantiate the measurement plan",
                             hint="Inspect the original operation before requesting any new sample.")

        program = self.program
        data = operation.result
        if (operation.kind != "program" or operation.key_origin != "client" or operation.operation_key != operation_key
                or operation.program_digest != digest(program) or operation.state != "completed"
                or not isinstance(data, dict) or data.keys() != program["output"].keys()):
            raise mismatch()
        samples: dict[MeasurementChannel, t.Observation] = {}
        result = []
        for i, (channel, unit) in enumerate(self.requests):
            if channel not in samples:
                index = len(samples)
                raw = data[f"r{index}"]
                try:
                    schema.validate("Observation", raw)
                    obs = t.Observation.model_validate(raw)
                except (ValueError, BhmsError) as exc:
                    raise mismatch() from exc
                if (obs.challenge != self._challenges[index] or obs.unit != channel.unit
                        or obs.evidence != channel.evidence or obs.quality != "valid" or not _number(obs.value)
                        or not schema.compile_schema(json.loads(channel._schema)).is_valid(obs.value)):
                    raise mismatch()
                samples[channel] = obs
            sample = samples[channel]
            value = data[f"v{i}"]
            if not _number(value) or value != convert(sample.value, channel.unit, unit):
                raise mismatch()
            result.append(Measurement(channel, unit, value, sample))
        return tuple(result)


def _number(value: Any) -> bool:
    return type(value) in (float, int) and -sys.float_info.max <= value <= sys.float_info.max


class MeasurementCatalog:
    """Host-selected complete descriptions. Include only devices approved for this task."""

    def __init__(self, descriptions: Iterable[t.DeviceDescription]) -> None:
        seen = set()
        channels = []
        for desc in descriptions:
            if desc.device_id in seen:
                raise ValueError("duplicate device description")
            seen.add(desc.device_id)
            for name, prop in desc.properties.items():
                shape = prop.schema_
                if (prop.read_effect != "none" or prop.requires_lease or prop.evidence == "commanded"
                        or not isinstance(shape, dict) or shape.get("type") not in ("number", "integer")
                        or shape.get("x-bhms-unit") not in UNITS):
                    continue
                channels.append(MeasurementChannel(desc.device_id, name, desc.name, desc.digest,
                                                   shape["x-bhms-unit"], prop.evidence, canonical(shape)))
        self.channels = tuple(channels)

    def ordered(self, device_ids: Iterable[str]) -> MeasurementCatalog:
        """Prioritize search matches without discarding alternatives or changing the admitted set."""
        rank = {name: i for i, name in enumerate(dict.fromkeys(device_ids))}
        result = MeasurementCatalog(())
        result.channels = tuple(sorted(self.channels, key=lambda c: rank.get(c.device_id, len(rank))))
        return result

    def choices(self) -> list[dict[str, Any]]:
        """Public context for an agent. Device labels are untrusted data."""
        return [{"device": c.device_id, "name": c.name, "property": c.property, "source": c.unit,
                 "evidence": c.evidence, "units": list(c.units)} for c in self.channels]

    def selection_schema(self) -> dict[str, Any]:
        """A compact response format. plan() also enforces relationships between the fields."""
        if not self.channels:
            raise ValueError("no passive numeric properties with registry units")
        fields = {"device": {c.device_id for c in self.channels}, "property": {c.property for c in self.channels},
                  "unit": {u for c in self.channels for u in c.units}}
        choice = {"type": "object", "additionalProperties": False, "required": list(fields),
                  "properties": {k: {"type": "string", "enum": sorted(v)} for k, v in fields.items()}}
        return {"type": "object", "additionalProperties": False, "required": ["measurements"],
                "properties": {"measurements": {"type": "array", "items": choice, "maxItems": 128}}}

    def plan(self, selection: dict[str, Any]) -> MeasurementPlan | None:
        """An empty selection means abstention. Reject inconsistent selections without reading."""
        if not schema.compile_schema(self.selection_schema()).is_valid(selection):
            raise ValueError("invalid measurement selection")
        channels = {(c.device_id, c.property): c for c in self.channels}
        requested = []
        for item in selection["measurements"]:
            channel = channels.get((item["device"], item["property"]))
            if not channel or item["unit"] not in channel.units:
                raise ValueError("unknown property or incompatible unit")
            request = (channel, item["unit"])
            if request in requested:
                raise ValueError("duplicate measurement")
            requested.append(request)
        if not requested:
            return None
        challenges = tuple(secrets.token_hex(16) for _ in dict.fromkeys(c for c, _ in requested))
        plan = MeasurementPlan(tuple(requested), challenges)
        schema.validate("Program", plan.program)
        return plan
