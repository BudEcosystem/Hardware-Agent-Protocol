"""The program grammar on demand, and program validation with the failing step path (spec 12, 08).

``bhms_run_program`` publishes ``program`` only as ``{"type": "object"}`` plus a pointer (the full ``Program`` schema is
about 1,300 tokens, most of a request's tool budget). A model learns the grammar here: :data:`PROGRAM_GRAMMAR` is served as
the MCP resource ``bhms://grammar/program`` and attached to every refusal of a malformed program, and :func:`check_program`
validates a program against the normative schema step by step, so the refusal names the step (``program.steps[1].arguments``).

Thread-safety: pure functions.
"""

from __future__ import annotations

from typing import Any

from bhms.protocol import schema
from bhms.protocol.errors import BhmsError

GRAMMAR_URI = "bhms://grammar/program"
GRAMMAR_TOPIC = "program-grammar"
GRAMMAR_CALL = 'bhms_describe {"topic":"program-grammar"}'
"""How any host fetches the grammar: a tool call. (MCP hosts may also read the resource :data:`GRAMMAR_URI`; function-tool
hosts have no resources, which is why the tool texts name the call.)"""
PROGRAM_GRAMMAR = """\
BHMS program
{"bhmsProgram":"2027-01-15","name":snake_case,"description":str,"input":{"type":"object","additionalProperties":false,"properties":{...},"required":[...]},"maxDurationMs":int,"cleanupDurationMs":int?,"resumable":bool?,"descriptionDigests":{deviceId:digest,...}?,"steps":[Step,...],"finally":[Step,...]?,"output":{var:"${ref}"}?}
Numeric inputs need "x-bhms-unit". Budget worst case. Pin all or none.
Steps (optional id)
 {"kind":"invoke","deviceId":str,"action":str,"arguments":{...},"require":{"effect":"verified"}?,"maxSampleAgeMs":{var:ms,...}?,"requireQuality":"valid"?,"saveAs":var?,"appendTo":var?}
require needs measured completion. maxSampleAgeMs limits saved read/waitUntil ages and child deadline.
 {"kind":"read","deviceId":str,"property":str,"requireQuality":"valid"?,"saveAs":var,"appendTo":var?,"maxAgeMs":int?,"fresh":bool?,"challenge":str?,"timeoutMs":int?}
Unique challenges. Transactions can consume samples. requireQuality needs quality=valid or valid=true without conflict.
 {"kind":"waitUntil","deviceId":str,"property":str,"predicate":P,"timeoutMs":1..3600000,"pollMs":>=10?,"saveAs":var?,"appendTo":var?}
 {"kind":"assert","predicate":P,"message":str}
 {"kind":"sleep","durationMs":1..3600000}
 {"kind":"let","expr":any,"convertTo":str?,"saveAs":var,"appendTo":var?}
Convert valid observations via "expr":"${sample}","convertTo":"uW".
 {"kind":"if","predicate":P,"then":[Step,...],"else":[Step,...]?}
 {"kind":"repeat","times":1..1000|"${ref}","as":var?,"steps":[Step,...]}
 {"kind":"breakIf","predicate":P}
 {"kind":"parallel","branches":[[Step,...],...]}
Predicate P: {"op":"eq|ne|lt|le|gt|ge","left":v,"right":v} | {"op":"within","left":v,"right":v,"tolerance":v} | {"all":[P..]} | {"any":[P..]} | {"not":P}
Example: {"bhmsProgram":"2027-01-15","name":"sample","description":"Read.","input":{"type":"object","additionalProperties":false,"properties":{}},"maxDurationMs":10000,"steps":[{"kind":"read","deviceId":"meter","property":"power","saveAs":"p"}]}
bhms_find: program_digest."""

_STEP_DEFS = {
    "invoke": "InvokeStep",
    "read": "ReadStep",
    "waitUntil": "WaitUntilStep",
    "assert": "AssertStep",
    "sleep": "SleepStep",
    "repeat": "RepeatStep",
    "let": "LetStep",
    "if": "IfStep",
    "breakIf": "BreakIfStep",
    "parallel": "ParallelStep",
}
_STUB_STEP = {"kind": "sleep", "durationMs": 1}


def _path(parts: list[Any]) -> str:
    out = "program"
    for part in parts:
        out += f"[{part}]" if isinstance(part, int) else f".{part}"
    return out


def _refuse(message: str, path: str, hint: str) -> BhmsError:
    # The complete grammar travels in its own text block. Never cut JSON in the bounded error hint.
    guidance = (f"{hint[:500]}. See {GRAMMAR_CALL} or {GRAMMAR_URI}. "
                'An action step needs "kind":"invoke", deviceId, action and arguments.')
    return BhmsError("INVALID_ARGUMENT", f"{path}: {message}"[:500], field=path, hint=guidance)


def _step(step: Any, where: list[Any]) -> None:
    if not isinstance(step, dict) or step.get("kind") not in _STEP_DEFS:
        kinds = ", ".join(_STEP_DEFS)
        raise _refuse("not a step with a known kind", _path(where), f"each step needs \"kind\" (one of {kinds})")
    kind = step["kind"]
    shallow: dict[str, Any]
    if kind == "repeat" and isinstance(step.get("steps"), list):
        for index, child in enumerate(step["steps"]):
            _step(child, [*where, "steps", index])
        shallow = {**step, "steps": [_STUB_STEP] * max(len(step["steps"]), 1)}
    elif kind == "if" and isinstance(step.get("then"), list):
        for index, child in enumerate(step["then"]):
            _step(child, [*where, "then", index])
        shallow = {**step, "then": [_STUB_STEP] * max(len(step["then"]), 1)}
        if isinstance(step.get("else"), list):
            for index, child in enumerate(step["else"]):
                _step(child, [*where, "else", index])
            shallow["else"] = [_STUB_STEP] * len(step["else"])
    elif kind == "parallel" and isinstance(step.get("branches"), list):
        stub_branches: list[list[dict[str, Any]]] = []
        for b_idx, branch in enumerate(step["branches"]):
            if isinstance(branch, list):
                for s_idx, child in enumerate(branch):
                    _step(child, [*where, "branches", b_idx, s_idx])
                stub_branches.append([_STUB_STEP] * max(len(branch), 1))
            else:
                stub_branches.append(branch)
        shallow = {**step, "branches": stub_branches}
    else:
        shallow = step
    try:
        schema.validate(_STEP_DEFS[kind], shallow)
    except BhmsError as exc:
        member = (exc.field or "").lstrip("/").replace("/", ".")
        path = _path(where) + (f".{member}" if member else "")
        detail = exc.message.split(": ", 1)[-1]
        raise _refuse(f"{kind} step: {detail}", path, f"fix {path}") from None


def check_program(program: Any) -> None:
    """Refuse a malformed inline program with the failing path (``program.steps[1].arguments``) and the grammar."""
    if not isinstance(program, dict):
        raise _refuse("the program must be a JSON object", "program", "send the program as an object")
    for key in ("steps", "finally"):
        steps = program.get(key)
        if isinstance(steps, list):
            for index, step in enumerate(steps):
                _step(step, [key, index])
    try:
        schema.validate("Program", program)
    except BhmsError as exc:
        member = (exc.field or "").lstrip("/").replace("/", ".")
        path = _path([p for p in member.split(".") if p]) if member else "program"
        raise _refuse(exc.message.split(": ", 1)[-1], path, f"fix {path}") from None
