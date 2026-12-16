"""Programs, gateway policy and agent-tool inputs (08-programs.md, 13-security.md, 12-agent-surface.md)."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, Union

from pydantic import Field, model_validator

from bhms.protocol.types._base import (
    AgentOperationKey, ClientOperationKey, Cursor, DeviceId, DeviceStatus, Digest, EffectClass, Name, NonNegInt,
    ObjectSchema, OperationError, PosInt, ProtocolVersion, Reference, ResourceId, Scope, ServerId, Tag, VariableName,
    _bounded_int, _Params, _pattern, _Plain, _Result, _text, _Wire,
)
from bhms.protocol.types.devices import Budget, CapabilityFilter, DevicesDescribeResult, DeviceSummary
from bhms.protocol.types.operations import Operation, Requirement


# --------------------------------------------------------------------------- programs


class ComparisonPredicate(_Wire):
    op: Literal["eq", "ne", "lt", "le", "gt", "ge"]
    left: Any
    right: Any


class WithinPredicate(_Wire):
    op: Literal["within"]
    left: Any
    right: Any
    tolerance: Any


class AllPredicate(_Wire):
    all_: Annotated[list[Predicate], Field(min_length=1, max_length=16)] = Field(alias="all")


class AnyPredicate(_Wire):
    any_: Annotated[list[Predicate], Field(min_length=1, max_length=16)] = Field(alias="any")


class NotPredicate(_Wire):
    not_: Predicate = Field(alias="not")


Predicate = Union[ComparisonPredicate, WithinPredicate, AllPredicate, AnyPredicate, NotPredicate]


class InvokeStep(_Wire):
    kind: Literal["invoke"]
    id: Optional[Name] = None
    device_id: DeviceId
    action: Name
    arguments: dict[str, Any]
    require: Optional[Requirement] = None
    max_sample_age_ms: Optional[Annotated[dict[VariableName, _bounded_int(1, 86_400_000)],
                                          Field(min_length=1, max_length=256)]] = None
    require_quality: Optional[Literal["valid"]] = None
    save_as: Optional[VariableName] = None
    append_to: Optional[VariableName] = None


class ReadStep(_Wire):
    kind: Literal["read"]
    id: Optional[Name] = None
    device_id: DeviceId
    property: Name
    max_age_ms: Optional[NonNegInt] = None
    fresh: Optional[bool] = None
    challenge: Optional[_text(64, 1)] = None
    timeout_ms: Optional[_bounded_int(1, 60_000)] = None
    require_quality: Optional[Literal["valid"]] = None
    save_as: VariableName
    append_to: Optional[VariableName] = None


class WaitUntilStep(_Wire):
    kind: Literal["waitUntil"]
    id: Optional[Name] = None
    device_id: DeviceId
    property: Name
    predicate: Predicate
    timeout_ms: _bounded_int(1, 3_600_000)
    poll_ms: Optional[_bounded_int(ge=10)] = None
    save_as: Optional[VariableName] = None
    append_to: Optional[VariableName] = None


class AssertStep(_Wire):
    kind: Literal["assert"]
    id: Optional[Name] = None
    predicate: Predicate
    message: _text(500, 1)


class SleepStep(_Wire):
    kind: Literal["sleep"]
    id: Optional[Name] = None
    duration_ms: _bounded_int(1, 3_600_000)


class RepeatStep(_Wire):
    kind: Literal["repeat"]
    id: Optional[Name] = None
    times: Union[_bounded_int(1, 1000), Reference]
    as_: Optional[VariableName] = Field(None, alias="as")
    steps: Annotated[list[Step], Field(min_length=1, max_length=256)]


class IfStep(_Wire):
    kind: Literal["if"]
    id: Optional[Name] = None
    predicate: Predicate
    then: Annotated[list[Step], Field(min_length=1, max_length=256)]
    else_: Optional[Annotated[list[Step], Field(min_length=1, max_length=256)]] = Field(None, alias="else")


class LetStep(_Wire):
    kind: Literal["let"]
    id: Optional[Name] = None
    expr: Any
    convert_to: Optional[_text(64, 1)] = None
    save_as: VariableName
    append_to: Optional[VariableName] = None


class BreakIfStep(_Wire):
    kind: Literal["breakIf"]
    id: Optional[Name] = None
    predicate: Predicate


class ParallelStep(_Wire):
    kind: Literal["parallel"]
    id: Optional[Name] = None
    branches: Annotated[list[Annotated[list[Step], Field(min_length=1, max_length=64)]], Field(min_length=2, max_length=16)]


Step = Annotated[Union[InvokeStep, ReadStep, WaitUntilStep, AssertStep, SleepStep, RepeatStep,
                       IfStep, LetStep, BreakIfStep, ParallelStep],
                 Field(discriminator="kind")]


class Program(_Wire):
    bhms_program: ProtocolVersion
    description_digests: Optional[Annotated[dict[DeviceId, Digest], Field(min_length=1, max_length=256)]] = None
    name: Name
    description: _text(1000)
    input: ObjectSchema
    max_duration_ms: _bounded_int(1, 86_400_000)
    steps: Annotated[list[Step], Field(min_length=1, max_length=256)]
    finally_: Optional[Annotated[list[Step], Field(min_length=1, max_length=64)]] = Field(None, alias="finally")
    cleanup_duration_ms: Optional[_bounded_int(1, 3_600_000)] = None
    resumable: Optional[bool] = None
    output: Optional[dict[VariableName, Any]] = None


class ProgramInfo(_Wire):
    digest: Digest
    name: Name
    description: _text(1000)
    input: ObjectSchema
    effect: EffectClass
    worst_case_duration_ms: NonNegInt
    max_duration_ms: PosInt
    step_count: PosInt
    max_executed_steps: NonNegInt
    devices: list[DeviceId]
    resources: list[ResourceId]
    requires_lease: bool


class ProgramsRunParams(_Params):
    program: Optional[Program] = None
    digest: Optional[Digest] = None
    arguments: dict[str, Any]
    operation_key: Optional[ClientOperationKey] = None
    lease_id: Optional[ServerId] = None
    deadline_ms: Optional[PosInt] = None
    wait_ms: Optional[NonNegInt] = None

    @model_validator(mode="after")
    def _one_source(self) -> ProgramsRunParams:
        if (self.program is None) == (self.digest is None):
            raise ValueError("give exactly one of program or digest")
        return self


class ProgramsRunResult(_Result):
    operation: Operation
    replayed: bool


class ProgramsRegisterParams(_Params):
    program: Program


class ProgramsRegisterResult(_Result):
    info: ProgramInfo


class ProgramsGetParams(_Params):
    digest: Digest


class ProgramsGetResult(_Result):
    program: Program
    info: ProgramInfo


class ProgramsListParams(_Params):
    cursor: Optional[Cursor] = None
    limit: Optional[_bounded_int(1, 1000)] = None


class ProgramsSearchParams(ProgramsListParams):
    text: _text(200, 1)


class ProgramsListResult(_Result):
    programs: list[ProgramInfo]
    next_cursor: Optional[Cursor] = None


# --------------------------------------------------------------------------- gateway policy


class ArgumentBound(_Wire):
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    enum: Optional[Annotated[list[Any], Field(min_length=1)]] = None


PolicyActionKey = _pattern(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}/[a-z][a-z0-9_]{0,63}$")


class PolicyPrincipal(_Wire):
    tokens: Optional[list[Digest]] = None
    uids: Optional[list[NonNegInt]] = None
    scopes: list[Scope]
    bounds: Optional[dict[PolicyActionKey, dict[Name, ArgumentBound]]] = None
    budgets: Optional[Annotated[list[Budget], Field(max_length=64)]] = None

    @model_validator(mode="after")
    def _distinct_budgets(self) -> PolicyPrincipal:
        ids = [b.id for b in self.budgets or ()]
        if len(ids) != len(set(ids)):
            raise ValueError("budget ids must be unique per principal (7.4.1)")
        return self


class GatewayPolicy(_Wire):
    principals: dict[_pattern(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"), PolicyPrincipal]


# --------------------------------------------------------------------------- agent tools (snake_case wire)

AgentWait = _bounded_int(0, 60_000)


class AgentFindInput(_Plain):
    text: Optional[_text(200, 1)] = None
    capability: Optional[CapabilityFilter] = None
    tag: Optional[Tag] = None
    status: Optional[DeviceStatus] = None
    cursor: Optional[Cursor] = None
    program_cursor: Optional[Cursor] = None


AgentTopic = Literal["program-grammar"]


class AgentDescribeInput(_Plain):
    device_id: Optional[DeviceId] = None
    topic: Optional[AgentTopic] = None
    program_digest: Optional[Digest] = None

    @model_validator(mode="after")
    def _one_subject(self) -> AgentDescribeInput:
        if sum(x is not None for x in (self.device_id, self.topic, self.program_digest)) != 1:
            raise ValueError("give exactly one of device_id, topic or program_digest")
        return self


class AgentReadInput(_Plain):
    device_id: DeviceId
    property: Optional[Name] = None
    properties: Optional[Annotated[list[Name], Field(min_length=1, max_length=64)]] = None
    max_age_ms: Optional[NonNegInt] = None
    fresh: Optional[bool] = None
    challenge: Optional[_text(64, 1)] = None

    @model_validator(mode="after")
    def _one_selector(self) -> AgentReadInput:
        if (self.property is None) == (self.properties is None):
            raise ValueError("give exactly one of property or properties")
        return self


class AgentInvokeInput(_Plain):
    device_id: DeviceId
    action: Name
    arguments: dict[str, Any]
    operation_key: Optional[AgentOperationKey] = None
    wait_ms: Optional[AgentWait] = None
    require_verified: Optional[bool] = None


class AgentOperationInput(_Plain):
    operation_id: Optional[ServerId] = None
    operation_key: Optional[AgentOperationKey] = None
    wait_ms: Optional[AgentWait] = None

    @model_validator(mode="after")
    def _one_reference(self) -> AgentOperationInput:
        if (self.operation_id is None) == (self.operation_key is None):
            raise ValueError("give exactly one of operation_id or operation_key")
        return self


class AgentCancelInput(_Plain):
    operation_id: ServerId
    reason: Optional[_text(500)] = None


class AgentStopInput(_Plain):
    device_ids: Optional[Annotated[list[DeviceId], Field(min_length=1, max_length=256)]] = None
    all: Optional[Literal[True]] = None
    reason: _text(500, 1)

    @model_validator(mode="after")
    def _one_target(self) -> AgentStopInput:
        if (self.device_ids is None) == (self.all is None):
            raise ValueError("give exactly one of device_ids or all: true")
        return self


class AgentRunProgramInput(_Plain):
    program: Optional[Program] = None
    program_digest: Optional[Digest] = None
    arguments: dict[str, Any]
    operation_key: Optional[AgentOperationKey] = None
    wait_ms: Optional[AgentWait] = None

    @model_validator(mode="after")
    def _one_source(self) -> AgentRunProgramInput:
        if (self.program is None) == (self.program_digest is None):
            raise ValueError("give exactly one of program or program_digest")
        return self


class AgentFindData(_Wire):
    devices: list[DeviceSummary]
    programs: Optional[list[ProgramInfo]] = None
    next_cursor: Optional[Cursor] = None
    next_program_cursor: Optional[Cursor] = None
    total_devices: Optional[NonNegInt] = None


class AgentTopicData(_Wire):
    topic: AgentTopic
    text: str = Field(max_length=4000)


AgentDescribeData = Union[DevicesDescribeResult, AgentTopicData, ProgramsGetResult]


class AgentFunctionResult(_Wire):
    summary: _pattern(r"^[^\n]*$", max_length=200)
    signature: Optional[str] = Field(default=None, max_length=4000)
    data: Optional[dict[str, Any]] = None
    error: Optional[OperationError] = None

    @model_validator(mode="after")
    def _one_payload(self) -> AgentFunctionResult:
        if (self.data is None) == (self.error is None):
            raise ValueError("give exactly one of data or error")
        return self


for _model in (AllPredicate, AnyPredicate, NotPredicate, RepeatStep, WaitUntilStep, AssertStep, Program,
               ProgramsRunParams, ProgramsRegisterParams, ProgramsGetResult, AgentRunProgramInput):
    _model.model_rebuild()
