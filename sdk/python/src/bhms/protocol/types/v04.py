"""Manual, delegation, elicitation and preflight messages added in protocol 2027-01-15."""

from typing import Annotated, Any, Literal, Union

from pydantic import Field

from ._base import (
    DeviceId,
    Digest,
    NonNegInt,
    PosInt,
    ResourceId,
    ResultMeta,
    ServerId,
    Time,
    _KeyedResult,
    _Params,
    _Wire,
    _text,
)
from .operations import Lease

ManualProvenance = Literal["operator-commissioned", "vendor-signed", "server-declared", "machine-synthesized"]
ManualCacheScope = Literal["private", "principal-scoped", "public"]


class _ManualServerTarget(_Wire):
    scope: Literal["server"]
    server_name: _text(256, 1)


class _ManualDeviceTarget(_Wire):
    scope: Literal["device"]
    device_id: DeviceId


ManualTarget = Union[_ManualServerTarget, _ManualDeviceTarget]


class ManualPinnedTo(_Wire):
    schema_digest: Digest | None = None
    effective_digest: Digest | None = None
    manual_digest: Digest | None = None
    firmware_version: _text(128, 1) | None = None


class ManualReferences(_Wire):
    actions: list[Annotated[str, Field(min_length=1)]] | None = None
    properties: list[Annotated[str, Field(min_length=1)]] | None = None
    programs: list[Annotated[str, Field(min_length=1)]] | None = None
    devices: list[Annotated[str, Field(min_length=1)]] | None = None
    streams: list[Annotated[str, Field(min_length=1)]] | None = None


class ManualTocEntry(_Wire):
    id: _text(128, 1)
    title: _text(256, 1)
    source: Literal["machine-synthesized", "authored", "sidecar"]
    tokens_est: NonNegInt
    summary: _text(512)
    references: ManualReferences | None = None
    stale: bool | None = None


class ManualSection(_Wire):
    id: _text(128, 1)
    title: _text(256, 1)
    source: Literal["machine-synthesized", "authored", "sidecar"]
    tokens_est: NonNegInt
    content: str
    content_digest: Digest | None = None
    references: ManualReferences | None = None
    stale: bool | None = None


class ElicitationDescriptor(_Wire):
    elicitation_id: _text(128, 1)
    mode: Literal["form", "url"]
    request_state: _text(4096, 1) | None = None
    prompt: _text(2000, 1)
    message: _text(2000, 1) | None = None
    expires_at: Time
    schema_spec: dict[str, Any] | None = Field(None, alias="schema")
    requested_schema: dict[str, Any] | None = None
    url: _text(2048, 1) | None = None


class ElicitationOperationStub(_Wire):
    operation_id: ServerId
    state: Literal["awaiting_input"]
    expires_at: Time


class InputRequiredResult(_Wire):
    result_type: Literal["input_required"]
    meta: ResultMeta | None = Field(None, alias="_meta")
    request_state: _text(4096, 1) | None = None
    elicitation: ElicitationDescriptor
    operation: ElicitationOperationStub | None = None


class ManualsTocParams(_Params):
    device_id: DeviceId | None = None


class ManualsReadParams(ManualsTocParams):
    sections: list[_text(128, 1)] | None = None


class ManualsReadResult(_KeyedResult):
    target: dict[str, Any]
    title: str
    provenance: str
    stale: bool
    ttl_ms: NonNegInt
    cache_scope: str
    sections: list[dict[str, Any]]
    pinned_to: dict[str, Any] | None = None
    format: str | None = None


class ManualsTocResult(ManualsReadResult):
    pass


class LeasesDelegateParams(_Params):
    parent_lease_id: ServerId
    delegate_to: _text(128, 1)
    resources: Annotated[list[ResourceId], Field(min_length=1, max_length=64)] | None = None
    ttl_ms: PosInt | None = None
    allowed_actions: list[Annotated[str, Field(min_length=1)]] | None = None


class LeasesDelegateResult(_KeyedResult):
    lease: Lease


class LeasesListParams(_Params):
    resource: ResourceId | None = None


class LeasesListResult(_KeyedResult):
    leases: list[Lease]
    queue_depth: NonNegInt | None = None


class ProgramsValidateParams(_Params):
    # Intentionally accept malformed programs so the handler can return validation issues.
    program: dict[str, Any]
    arguments: dict[str, Any] | None = None


class ProgramsValidateResult(_KeyedResult):
    valid: bool
    digest: Digest | None = None
    issues: list[dict[str, Any]] | None = None
    info: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
