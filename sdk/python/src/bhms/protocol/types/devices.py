"""Discovery, device descriptions and observations (03-lifecycle.md, 04-devices.md, 05-observations.md)."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import AfterValidator, Field, model_validator

from bhms.protocol.types._base import (
    CapabilityId, CompactType, CompletionEvidence, Cursor, DeviceId, DeviceStatus, Digest, EffectClass, EventType,
    EvidenceKind, Extensions, Idempotency, Implementation, JsonSchema, Name, NonNegInt, ObjectSchema, OperationError,
    PositiveNumber, PosInt, ProtocolVersion, Quality, ResourceId, Scope, ServerId, Tag, Time, _bounded_int,
    _check_numeric_unit, _Params, _pattern, _Result, _text, _Wire,
)
from bhms.protocol.types.streams import StreamDelivery


# --------------------------------------------------------------------------- discovery


class ProgramLimits(_Wire):
    max_steps: _bounded_int(1, 256)
    max_repeat: _bounded_int(1, 1000)
    max_depth: _bounded_int(1, 4)
    max_executed_steps: _bounded_int(1, 4096)
    max_variables: _bounded_int(1, 64)
    max_program_bytes: _bounded_int(1024, 65536)
    max_duration_ms: _bounded_int(1, 86_400_000)


class DevicesCapability(_Wire):
    list_changed: bool


class ObservationsCapability(_Wire):
    subscribe: bool
    min_interval_ms: NonNegInt


class OperationsCapability(_Wire):
    durable: bool
    cancel: bool
    key_retention_s: NonNegInt
    resolve: Optional[bool] = None


class StopCapability(_Wire):
    pass


class SubscriptionsCapability(_Wire):
    max_observations: NonNegInt
    max_operation_ids: NonNegInt


class LeasesCapability(_Wire):
    min_ttl_ms: PosInt
    max_ttl_ms: PosInt
    max_wait_ms: NonNegInt


class EventsCapability(_Wire):
    retention_s: NonNegInt
    max_page_size: PosInt


class ProgramsCapability(_Wire):
    registry: bool
    limits: ProgramLimits
    grants: Optional[bool] = None
    v3: Optional[bool] = None
    resumable: Optional[bool] = None


class BlobsCapability(_Wire):
    max_bytes: PosInt
    default_ttl_ms: Optional[PosInt] = None


class StreamsCapability(_Wire):
    max_concurrent: PosInt
    transports: list[StreamDelivery]


class ManualsCapability(_Wire):
    scopes: list[Literal["server", "device"]]


class ElicitationCapability(_Wire):
    modes: list[Literal["form", "url"]]
    default_ttl_ms: Optional[PosInt] = None


class CompactCapability(_Wire):
    links: NonNegInt


class GatewayCapability(_Wire):
    cross_device_leases: bool
    upstreams: NonNegInt


class AuthorityCapability(_Wire):
    budgets: Optional[bool] = None


class ServerCapabilities(_Wire):
    devices: Optional[DevicesCapability] = None
    observations: Optional[ObservationsCapability] = None
    operations: OperationsCapability
    stop: StopCapability
    subscriptions: SubscriptionsCapability
    leases: Optional[LeasesCapability] = None
    events: Optional[EventsCapability] = None
    programs: Optional[ProgramsCapability] = None
    compact: Optional[CompactCapability] = None
    gateway: Optional[GatewayCapability] = None
    authority: Optional[AuthorityCapability] = None
    blobs: Optional[BlobsCapability] = None
    streams: Optional[StreamsCapability] = None
    manuals: Optional[ManualsCapability] = None
    elicitation: Optional[ElicitationCapability] = None
    topology: Optional[bool] = None
    extensions: Optional[Extensions] = None


class Limits(_Wire):
    max_message_bytes: _bounded_int(ge=1_048_576)
    max_page_size: PosInt
    max_wait_ms: NonNegInt


BudgetId = _pattern(r"^[a-z][a-z0-9_-]{0,63}$")
BudgetAction = Annotated[str, Field(min_length=3, max_length=256, pattern=r"^.+/[^/]+$")]
BudgetPointer = Annotated[str, Field(min_length=2, max_length=256, pattern=r"^(/[^/]+)+$")]


class Budget(_Wire):
    """A cumulative budget of a grant (07-leases-and-authority.md 7.4.1)."""

    id: BudgetId
    action: BudgetAction
    quantity: BudgetPointer
    unit: _text(64, 1)
    total: Annotated[float, Field(gt=0)]
    window_ms: Optional[_bounded_int(1000, 31_536_000_000)] = None


class BudgetState(_Wire):
    """A budget of the caller with what remains of it (``server/discover`` ``principal.budgets``)."""

    id: BudgetId
    action: BudgetAction
    quantity: BudgetPointer
    unit: _text(64, 1)
    total: Annotated[float, Field(gt=0)]
    window_ms: Optional[_bounded_int(1000, 31_536_000_000)] = None
    remaining: Annotated[float, Field(ge=0)]
    resets_at: Optional[Time] = None


class Principal(_Wire):
    id: _text(128, 1)
    scopes: list[Scope]
    budgets: Optional[Annotated[list[BudgetState], Field(max_length=64)]] = None


class DiscoverParams(_Params):
    pass


class DiscoverResult(_Result):
    supported_versions: Annotated[list[ProtocolVersion], Field(min_length=1)]
    server_info: Implementation
    capabilities: ServerCapabilities
    epoch: _text(128, 1)
    limits: Limits
    instructions: Optional[_text(8000)] = None
    principal: Optional[Principal] = None


# --------------------------------------------------------------------------- devices


class DeviceSummary(_Wire):
    device_id: DeviceId
    name: _text(80, 1)
    summary: _text(280)
    capabilities: list[CapabilityId]
    tags: list[Tag]
    status: DeviceStatus
    digest: Digest
    actions: list[Name]
    properties: list[Name]


CapabilityFilter = _pattern(r"^(\*|[a-z][a-z0-9-]*(\.[a-z0-9-]+)*(\.\*)?)$", max_length=128)
"""A capability id, a prefix ending in ``.*``, or ``*`` for any capability (``devices/list`` and ``bhms_find``)."""


class DevicesListFilter(_Wire):
    capability: Optional[CapabilityFilter] = None
    tag: Optional[Tag] = None
    text: Optional[_text(200, 1)] = None
    status: Optional[DeviceStatus] = None


class DevicesListParams(_Params):
    filter: Optional[DevicesListFilter] = None
    cursor: Optional[Cursor] = None
    limit: Optional[_bounded_int(1, 1000)] = None


class DevicesListResult(_Result):
    devices: list[DeviceSummary]
    next_cursor: Optional[Cursor] = None


class CompactField(_Wire):
    name: Name
    type: CompactType
    scale: Optional[PositiveNumber] = None


class CompactCheck(_Wire):
    property: Name
    argument: Optional[Name] = None
    equals: Optional[bool | int | Annotated[float, Field(allow_inf_nan=False)]] = None
    tolerance: Optional[Annotated[float, Field(ge=0, allow_inf_nan=False)]] = None

    @model_validator(mode="after")
    def _target(self) -> CompactCheck:
        if (self.argument is None) == (self.equals is None):
            raise ValueError("a Compact check requires exactly one of argument or equals")
        if isinstance(self.equals, bool) and self.tolerance is not None:
            raise ValueError("a boolean check cannot declare a tolerance")
        return self


class CompactActionLayout(_Wire):
    checks: Optional[Annotated[list[CompactCheck], Field(min_length=1)]] = None
    index: _bounded_int(0, 255)
    args: list[CompactField]
    result: list[CompactField]
    run_guard_ms: Optional[_bounded_int(100, 60000)] = None


class CompactValue(_Wire):
    index: _bounded_int(0, 255)
    type: CompactType
    scale: Optional[PositiveNumber] = None


class PropertyDescription(_Wire):
    description: _text(1000)
    schema_: Annotated[JsonSchema, AfterValidator(_check_numeric_unit)] = Field(alias="schema")
    evidence: EvidenceKind
    observable: bool
    max_rate_hz: Optional[PositiveNumber] = None
    read_effect: Literal["none", "transaction"]
    requires_lease: Optional[bool] = None
    resources: Optional[list[ResourceId]] = None
    compact: Optional[CompactValue] = None


class FreshnessRequirement(_Wire):
    property: Name
    max_age_ms: NonNegInt
    device_id: Optional[DeviceId] = None


class ActionDescription(_Wire):
    description: _text(1000)
    input: ObjectSchema
    output: Optional[JsonSchema] = None
    effect: EffectClass
    idempotency: Idempotency
    cancel: Literal["supported", "unsupported"]
    completion_evidence: CompletionEvidence
    verified_by: Optional[list[Name]] = None
    typical_duration_ms: Optional[NonNegInt] = None
    max_duration_ms: _bounded_int(1, 86_400_000)
    requires_lease: bool
    resources: list[ResourceId]
    on_lease_loss: Optional[Literal["finish", "cancel", "hold"]] = None
    requires_fresh: Optional[Annotated[list[FreshnessRequirement], Field(max_length=16)]] = None
    preconditions: Optional[_text(500)] = None
    compact: Optional[CompactActionLayout] = None

    @model_validator(mode="after")
    def _lease_requirements(self) -> ActionDescription:
        if self.compact and self.compact.checks:
            checked = [check.property for check in self.compact.checks]
            if (self.completion_evidence != "measured" or self.effect == "none" or len(set(checked)) != len(checked)
                    or sorted(checked) != sorted(self.verified_by or [])):
                raise ValueError("checks must cover each verifiedBy property of a measured effect exactly once")
            for check in self.compact.checks:
                if check.argument and check.argument not in self.input.get("properties", {}):
                    raise ValueError("check names an unknown argument")
        if self.compact and self.compact.run_guard_ms is not None and (not self.requires_lease or self.on_lease_loss != "hold"):
            raise ValueError("runGuardMs requires a leased action with onLeaseLoss hold")
        if self.effect == "hazardous" and not self.requires_lease:
            raise ValueError("a hazardous action must declare requiresLease: true (BHMS-DEV-033)")
        return self


class EventTypeDescription(_Wire):
    description: _text(1000)
    data: Optional[JsonSchema] = None


class SafetyDescription(_Wire):
    stop: Literal["supported", "unsupported"]
    stop_evidence: CompletionEvidence
    stop_max_duration_ms: Optional[_bounded_int(0, 86_400_000)] = None
    on_disconnect: Literal["continue", "hold", "stop", "unknown"]
    stop_lockout: Optional[bool] = None
    summary: _text(1000)


class DeviceIdentity(_Wire):
    manufacturer: Optional[_text(128)] = None
    model: Optional[_text(128)] = None
    serial_number: Optional[_text(128)] = None
    hardware_revision: Optional[_text(128)] = None
    firmware_version: Optional[_text(128)] = None


class ResourceTopology(_Wire):
    aliases: Optional[dict[str, ResourceId]] = None
    part_of: Optional[dict[str, ResourceId]] = None
    exclusive_with: Optional[dict[str, list[ResourceId]]] = None
    operates: Optional[dict[str, list[DeviceId]]] = None
    operated_by: Optional[dict[str, list[DeviceId]]] = None
    observes: Optional[dict[str, list[DeviceId]]] = None
    observed_by: Optional[dict[str, list[DeviceId]]] = None
    stop_coupled_with: Optional[dict[str, list[DeviceId]]] = None


class DeviceDescription(_Wire):
    device_id: DeviceId
    name: _text(80, 1)
    description: _text(4000)
    capabilities: list[CapabilityId]
    tags: list[Tag]
    resources: list[ResourceId]
    device_kind: Optional[Literal["native", "passive-mediated", "coupled-bhms", "coupled-mediated", "composite", "virtual"]] = None
    mediation: Optional[dict[str, Any]] = None
    identity: Optional[DeviceIdentity] = None
    properties: dict[Name, PropertyDescription]
    actions: dict[Name, ActionDescription]
    events: Optional[dict[EventType, EventTypeDescription]] = None
    safety: SafetyDescription
    extensions: Optional[Extensions] = None
    topology: Optional[ResourceTopology] = None
    schema_digest: Optional[Digest] = None
    effective_digest: Optional[Digest] = None
    digest: Digest


class DevicesDescribeParams(_Params):
    device_id: DeviceId
    digest: Optional[Digest] = None
    sections: Optional[list[str]] = None
    names: Optional[list[str]] = None


class DevicesDescribeResult(_Result):
    description: DeviceDescription


# --------------------------------------------------------------------------- observations


class Observation(_Wire):
    _NULLABLE = frozenset({"acquiredAt", "ageMs"})
    value: Any
    unit: Optional[_text(32, 1)] = None
    evidence: EvidenceKind
    quality: Quality
    acquired_at: Optional[Time]
    received_at: Time
    age_ms: Optional[NonNegInt]
    uncertainty: Optional[Annotated[float, Field(ge=0)]] = None
    sequence: NonNegInt
    epoch: _text(128, 1)
    source: Optional[_text(128)] = None
    challenge: Optional[_text(64, 1)] = None
    clock_domain: Optional[Literal["monotonic_ns", "ptp_tai_ns", "ntp_utc_ns", "device_tick"]] = None
    clock_uncertainty_ns: Optional[NonNegInt] = None
    monotonic_ns: Optional[NonNegInt] = None

    @model_validator(mode="after")
    def _honest(self) -> Observation:
        if self.quality in ("invalid", "unknown") and self.value is not None:
            raise ValueError(f"quality {self.quality} requires value null (never a substituted value)")
        if isinstance(self.value, (int, float)) and not isinstance(self.value, bool) and self.unit is None:
            raise ValueError("a numeric value requires unit")
        return self


class PropertiesReadParams(_Params):
    device_id: DeviceId
    property: Optional[Name] = None
    properties: Optional[Annotated[list[Name], Field(min_length=1, max_length=64)]] = None
    max_age_ms: Optional[NonNegInt] = None
    fresh: Optional[bool] = None
    lease_id: Optional[ServerId] = None
    challenge: Optional[_text(64, 1)] = None

    @model_validator(mode="after")
    def _one_target(self) -> PropertiesReadParams:
        if (self.property is None) == (self.properties is None):
            raise ValueError("give exactly one of property or properties")
        return self


class PropertiesReadResult(_Result):
    observation: Optional[Observation] = None
    device_id: Optional[DeviceId] = None
    observations: Optional[dict[Name, Observation]] = None
    errors: Optional[dict[Name, OperationError]] = None

    @model_validator(mode="after")
    def _one_result(self) -> PropertiesReadResult:
        if (self.observation is None) == (self.observations is None):
            raise ValueError("result must carry exactly one of observation or observations")
        return self
