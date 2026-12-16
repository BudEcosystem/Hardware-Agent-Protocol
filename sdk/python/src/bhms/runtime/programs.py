"""Bounded programs: validation before the first step and execution over the operation machinery (spec/bhms/08).

Validation (:class:`_Validator`, BHMS-PRG-001..007) checks the whole program before anything runs and refuses with a
JSON-RPC error whose ``field`` is a path into the program (``program.steps[1].steps[0].arguments.distance``): size and
step/depth/repeat/variable/executed-step limits (§8.1), devices, actions and properties, references (undefined, defined
later, defined twice or shadowing an input), predicate depth ≤ 4, ``repeat.times`` references (a required integer
input with ``minimum ≥ 1`` and ``maximum ≤ maxRepeat``), literal arguments against the action ``input`` and the caller's
envelope, input references whose bounds must lie inside the action envelope, worst-case duration against the declared
``maxDurationMs``, and authority (``programs:run``, every ``invoke`` scope, fresh ``transaction`` reads) plus a lease
covering every lease-requiring step (BHMS-PRG-006).

Execution (:class:`ProgramRunner`, BHMS-PRG-010..016): one task per run executes steps strictly in order. Each
``invoke`` step creates a child operation through :meth:`bhms.server.executor.Executor.admit` (so every admission
check applies again, including arguments built from saved results) with ``keyOrigin: derived`` and the key of
:func:`~bhms.runtime.operations.derived_key`. A failing step stops the program (``failed`` with the step's error,
``mayHaveActed`` true if an effectful child was dispatched; ``unknown`` if the child is unknown); completed effects are
never rolled back. ``maxDurationMs`` (and ``deadlineMs``) is enforced at run time; ``operations/cancel`` and ``stop``
end the run after cancelling active children. Only opted-in programs with matching durable checkpoints and equipment
can resume. Other programs settle from child history (BHMS-PRG-017).

The registry (``programs/register|get|list``) stores validated programs by digest in the
:class:`~bhms.runtime.store.Store`; registration grants no authority (BHMS-PRG-021).

Thread-safety: one event loop.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import json
import logging
import re
import time
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from bhms.protocol import types
from bhms.protocol.canonical import canonical, digest
from bhms.protocol.errors import BhmsError
from bhms.protocol.quality import measurement_quality
from bhms.protocol.units import UNITS, convert
from bhms.runtime.operations import (OperationRecord, derived_key, intent_digest, key_conflict_error, most_severe,
                                     now_ns, program_outcome, server_key, unknown_error)
from bhms.runtime.store import StoreError, StoreSyncError
from bhms.server.validation import ArgumentValidator, check_units, effective_bounds

if TYPE_CHECKING:
    from bhms.runtime.authority import Principal
    from bhms.runtime.leases import Lease
    from bhms.server.server import DeviceServer

log = logging.getLogger("bhms.programs")

REFERENCE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z0-9_]+|\[[0-9]+\])*)\}$")
_SELECTOR = re.compile(r"\.([A-Za-z0-9_]+)|\[([0-9]+)\]")
_MAX_PREDICATE_DEPTH = 4


# --------------------------------------------------------------------------- values and predicates


def reference(value: Any) -> tuple[str, str] | None:
    """``(variable, selectors)`` when ``value`` is exactly a ``${path}`` reference (§8.2)."""
    if isinstance(value, str):
        match = REFERENCE.match(value)
        if match:
            return match.group(1), match.group(2)
    return None


def _references(value: Any) -> list[str]:
    found = reference(value)
    if found is not None:
        return [found[0]]
    if isinstance(value, dict):
        return [name for item in value.values() for name in _references(item)]
    if isinstance(value, list):
        return [name for item in value for name in _references(item)]
    return []


def resolve(value: Any, variables: dict[str, Any]) -> Any:
    """Replace every reference by the referenced value (type preserved); ``"$${x}"`` is the literal ``"${x}"``."""
    found = reference(value)
    if found is not None:
        name, selectors = found
        current = variables[name]
        for member, index in _SELECTOR.findall(selectors):
            current = current[int(index)] if index else current[member]
        return current
    if isinstance(value, str) and value.startswith("$${"):
        return value[1:]
    if isinstance(value, dict):
        return {k: resolve(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, variables) for v in value]
    return value


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def evaluate(predicate: dict[str, Any], variables: dict[str, Any]) -> bool:
    """Evaluate a predicate (§8.2); ordering and ``within`` on non-numbers are false."""
    if "all" in predicate:
        return all(evaluate(p, variables) for p in predicate["all"])
    if "any" in predicate:
        return any(evaluate(p, variables) for p in predicate["any"])
    if "not" in predicate:
        return not evaluate(predicate["not"], variables)
    left, right = resolve(predicate["left"], variables), resolve(predicate["right"], variables)
    op = predicate["op"]
    if op in ("eq", "ne"):
        same = canonical(left) == canonical(right)
        return same if op == "eq" else not same
    if not (_number(left) and _number(right)):
        return False
    if op == "within":
        tolerance = resolve(predicate["tolerance"], variables)
        return _number(tolerance) and abs(left - right) <= tolerance
    return {"lt": left < right, "le": left <= right, "gt": left > right, "ge": left >= right}[op]


_SAFE_FUNCS: dict[str, Any] = {
    "abs": abs, "min": min, "max": max, "round": round, "len": len,
    "int": int, "float": float, "str": str, "bool": bool,
}


def _eval_ast(node: ast.AST, variables: dict[str, Any], depth: int = 0, budget: list[int] | None = None) -> Any:
    if budget is None:
        budget = [64]
    budget[0] -= 1
    if depth > 16 or budget[0] < 0:
        raise ValueError("expression exceeds depth or node budget")
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body, variables, depth + 1, budget)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, bool, str, type(None))):
            return node.value
        raise ValueError("unsupported constant type")
    if isinstance(node, ast.Name):
        if node.id == "true":
            return True
        if node.id == "false":
            return False
        if node.id == "null":
            return None
        if node.id.startswith("_") or node.id not in variables:
            raise KeyError(node.id)
        return variables[node.id]
    if isinstance(node, ast.List):
        return [_eval_ast(e, variables, depth + 1, budget) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return [_eval_ast(e, variables, depth + 1, budget) for e in node.elts]
    if isinstance(node, ast.Dict):
        return {
            str(_eval_ast(k, variables, depth + 1, budget)): _eval_ast(v, variables, depth + 1, budget)
            for k, v in zip(node.keys, node.values) if k is not None
        }
    if isinstance(node, ast.UnaryOp):
        val = _eval_ast(node.operand, variables, depth + 1, budget)
        if isinstance(node.op, ast.UAdd):
            return +val
        if isinstance(node.op, ast.USub):
            return -val
        if isinstance(node.op, ast.Not):
            return not val
        raise ValueError("unsupported unary operator")
    if isinstance(node, ast.BinOp):
        left = _eval_ast(node.left, variables, depth + 1, budget)
        right = _eval_ast(node.right, variables, depth + 1, budget)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.FloorDiv):
            return left // right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.Pow):
            if isinstance(right, (int, float)) and abs(right) > 16:
                raise ValueError("exponent too large")
            return left ** right
        raise ValueError("unsupported binary operator")
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            res: Any = True
            for val in node.values:
                res = _eval_ast(val, variables, depth + 1, budget)
                if not res:
                    return res
            return res
        if isinstance(node.op, ast.Or):
            res = False
            for val in node.values:
                res = _eval_ast(val, variables, depth + 1, budget)
                if res:
                    return res
            return res
        raise ValueError("unsupported boolean operator")
    if isinstance(node, ast.Compare):
        left = _eval_ast(node.left, variables, depth + 1, budget)
        for op_node, comp in zip(node.ops, node.comparators):
            right = _eval_ast(comp, variables, depth + 1, budget)
            ok = (
                (isinstance(op_node, ast.Eq) and left == right)
                or (isinstance(op_node, ast.NotEq) and left != right)
                or (isinstance(op_node, ast.Lt) and left < right)
                or (isinstance(op_node, ast.LtE) and left <= right)
                or (isinstance(op_node, ast.Gt) and left > right)
                or (isinstance(op_node, ast.GtE) and left >= right)
                or (isinstance(op_node, ast.In) and left in right)
                or (isinstance(op_node, ast.NotIn) and left not in right)
            )
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return _eval_ast(node.body if _eval_ast(node.test, variables, depth + 1, budget) else node.orelse,
                         variables, depth + 1, budget)
    if isinstance(node, ast.Subscript):
        container = _eval_ast(node.value, variables, depth + 1, budget)
        key = _eval_ast(node.slice, variables, depth + 1, budget)
        return container[key]
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCS or node.keywords:
            raise ValueError("unsupported call")
        fn = _SAFE_FUNCS[node.func.id]
        args = [_eval_ast(a, variables, depth + 1, budget) for a in node.args]
        return fn(*args)
    raise ValueError(f"unsupported syntax {type(node).__name__}")


_REF_INLINE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z0-9_]+|\[[0-9]+\])*)\}")


def _eval_expr(expr: Any, variables: dict[str, Any]) -> Any:
    """Bounded safe evaluator for ``let`` step expressions (no ``eval()``, AST node/depth capped)."""
    if isinstance(expr, (int, float, bool)) or expr is None:
        return expr
    if isinstance(expr, list):
        return [_eval_expr(item, variables) for item in expr]
    if isinstance(expr, dict):
        return {k: _eval_expr(v, variables) for k, v in expr.items()}
    if not isinstance(expr, str):
        raise ValueError("unsupported expr type")
    if reference(expr) is not None or expr.startswith("$${"):
        return resolve(expr, variables)
    if "${" not in expr and not any(op in expr for op in ("+", "-", "*", "/", "%", "(", "==", "!=", "<", ">", "?", "&&", "||", "!", " and ", " or ", "not ")):
        # Bare string literal or bare identifier if exact match not expression
        if expr in variables:
            return variables[expr]
        return expr
    # Replace `${path}` references with synthetic safe locals before portable evaluation
    locals_map: dict[str, Any] = {k: v for k, v in variables.items() if not k.startswith("_")}
    counter = 0

    def _sub(match: re.Match[str]) -> str:
        nonlocal counter
        sym = f"bhms_ref_{counter}"
        while sym in locals_map:
            counter += 1
            sym = f"bhms_ref_{counter}"
        counter += 1
        locals_map[sym] = resolve(match.group(0), variables)
        return sym

    rewritten = _REF_INLINE_RE.sub(_sub, expr)
    from bhms.runtime.expr import eval_portable_expr

    return eval_portable_expr(rewritten, locals_map)


# --------------------------------------------------------------------------- validation


@dataclass
class Step:
    """A validated step: its raw object, flattened index, resolved device/spec and child blocks."""

    raw: dict[str, Any]
    index: int
    path: str
    device: Any = None
    spec: Any = None
    body: list[Step] = field(default_factory=list)
    else_body: list[Step] = field(default_factory=list)
    branches: list[list[Step]] = field(default_factory=list)
    times_input: str | None = None
    convert_from: str | None = None


@dataclass
class Plan:
    """A validated program ready to run."""

    program: dict[str, Any]
    digest: str
    steps: list[Step]
    info: dict[str, Any]
    lease_resources: tuple[str, ...]
    input_validator: ArgumentValidator
    shared_steps: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    """``(path, action, resources)`` of every invoke step that uses resources without requiring a lease."""
    finally_steps: list[Step] = field(default_factory=list)
    list_vars: frozenset[str] = frozenset()


def _check_description(srv: DeviceServer, principal: Principal, program: dict[str, Any], name: str) -> None:
    pins = program.get("descriptionDigests")
    if pins is None:
        return
    if name not in pins:
        raise BhmsError("INVALID_ARGUMENT", f"missing reviewed description for {name}",
                        field="program.descriptionDigests", hint="include every device addressed by the program")
    current = srv.program_description_digest(principal, name)
    if pins[name] != current:
        raise BhmsError("STALE", f"{name} changed since program review", bound=current,
                        field=f"program.descriptionDigests.{name}",
                        hint="describe the device again and review units, constraints and dependent steps")


@dataclass(frozen=True)
class _Source:
    schema: Any
    observation: bool = False


class _ProgramUnits:
    """Follow declared schemas through references. Never guess a unit for an arithmetic expression."""

    def __init__(self, inputs: dict[str, Any], lists: set[str]) -> None:
        self.sources = {name: [_Source(schema)] for name, schema in inputs.items()}
        self.lists = lists

    def _lookup(self, value: Any) -> list[_Source]:
        ref = reference(value)
        if ref is None:
            return []
        name, tail = ref
        trail = _SELECTOR.findall(tail)
        if name in self.lists:
            if not trail or not trail[0][1]:
                return []
            trail = trail[1:]
        sources = self.sources.get(name, [])
        if not trail:
            return sources
        found = []
        for source in sources:
            node = source.schema
            for key, index in trail:
                if not isinstance(node, dict):
                    break
                node = node.get("items") if index else node.get("properties", {}).get(key)
            found.append(_Source(node))
        return found

    def _argument(self, target: Any, value: Any, path: str) -> None:
        if not isinstance(target, dict):
            return
        unit = target.get("x-bhms-unit")
        if isinstance(value, list):
            for i, item in enumerate(value):
                self._argument(target.get("items"), item, f"{path}[{i}]")
        elif isinstance(value, dict):
            if unit and "unit" in value and "value" in value:
                self._argument(target, value["value"], f"{path}.value")
            else:
                for key, item in value.items():
                    self._argument(target.get("properties", {}).get(key), item, f"{path}.{key}")
        elif unit:
            for origin in self._lookup(value):
                source = origin.schema.get("x-bhms-unit") if isinstance(origin.schema, dict) else None
                if source and unit != source:
                    raise BhmsError("UNIT_MISMATCH", f"{value} is in {source}, the action takes {unit}",
                                    field=path, bound=unit, hint="convert a whole observation with let.convertTo "
                                    "or supply a value in the declared unit")

    def inspect(self, step: Step) -> None:
        raw = step.raw
        if raw["kind"] in ("read", "waitUntil"):
            origins = [_Source({"properties": {"value": step.spec.schema}}, observation=True)]
        elif raw["kind"] == "invoke":
            self._argument(step.spec.input, raw["arguments"], step.path + ".arguments")
            origins = [_Source(step.spec.output)]
        elif raw["kind"] == "let":
            origins = self._lookup(raw["expr"])
            if "convertTo" in raw:
                target = raw["convertTo"]
                units = set()
                for origin in origins:
                    schema = origin.schema["properties"]["value"] if origin.observation else None
                    if not isinstance(schema, dict) or schema.get("type") not in ("number", "integer"):
                        raise _conversion_error(step)
                    units.add(schema.get("x-bhms-unit"))
                if len(units) != 1:
                    raise _conversion_error(step)
                source = units.pop()
                if source not in UNITS or target not in UNITS:
                    raise BhmsError("INVALID_ARGUMENT", f"unknown registry unit in {source} to {target}",
                                    field=step.path + ".convertTo", hint="use units in the BHMS registry")
                if UNITS[source].dimension != UNITS[target].dimension:
                    raise BhmsError("UNIT_MISMATCH", f"cannot convert {source} to {target}",
                                    field=step.path + ".convertTo", bound=target, hint="check dimensions")
                step.convert_from = source
                origins = [_Source({"type": "number", "x-bhms-unit": target})]
        else:
            return
        for key in ("saveAs", "appendTo"):
            if key in raw:
                dest = self.sources.setdefault(raw[key], [])
                for origin in origins or [_Source(None)]:
                    if origin not in dest:
                        dest.append(origin)


def _conversion_error(step: Step) -> BhmsError:
    return BhmsError("INVALID_ARGUMENT", "conversion needs one known numeric observation unit",
                     field=step.path + ".expr", hint='reference a whole saved read or waitUntil, e.g. "${sample}"')


def _convert_observation(step: Step, sample: Any) -> float:
    if not isinstance(sample, dict) or sample.get("quality") != "valid" or not _number(sample.get("value")):
        raise BhmsError("STALE", "conversion needs a valid numeric observation", field=step.path + ".expr",
                        hint="acquire a valid sample before continuing")
    if sample.get("unit") != step.convert_from:
        raise BhmsError("UNIT_MISMATCH", "observation disagrees with the planned unit", field=step.path + ".expr",
                        bound=step.convert_from, hint="review the current device description")
    return convert(sample["value"], sample["unit"], step.raw["convertTo"])


class _Validator:
    def __init__(self, server: DeviceServer, principal: Principal, program: dict[str, Any]) -> None:
        self.srv, self.principal, self.program = server, principal, program
        self.limits = server.program_limits
        self.count = 0
        self.executed = 0
        self.ids: set[str] = set()
        self.names: set[str] = set()
        self.effects: list[str] = []
        self.devices: set[str] = set()
        self.resources: set[str] = set()
        self.lease_resources: set[str] = set()
        self.shared_steps: list[tuple[str, str, tuple[str, ...]]] = []
        self.inputs: dict[str, Any] = {}
        self.required: set[str] = set()
        self.list_vars: set[str] = set()
        self.samples: set[str] = set()
        self.repeat_depth = 0

    def fail(self, code: str, field: str, message: str, hint: str, bound: Any = None) -> BhmsError:
        return BhmsError(code, message, field=field, bound=bound, hint=hint)

    def run(self) -> Plan:
        program, limits = self.program, self.limits
        size = len(canonical(program))
        if size > limits["maxProgramBytes"]:
            raise self.fail("OUT_OF_RANGE", "program", f"the program is {size} bytes of canonical JSON",
                            f"keep programs under {limits['maxProgramBytes']} bytes", {"maximum": limits["maxProgramBytes"]})
        try:
            types.Program.model_validate(program)
        except Exception as exc:  # noqa: BLE001 - pydantic ValidationError mapped to a program path
            from bhms.protocol.schema import from_pydantic_error

            error = from_pydantic_error(exc, what="program")
            raise self.fail("INVALID_ARGUMENT", f"program.{error.field}" if error.field else "program",
                            error.message, error.hint) from None
        if program["bhmsProgram"] not in self.srv.rpc.supported_versions:  # type: ignore[union-attr]
            raise self.fail("INVALID_ARGUMENT", "program.bhmsProgram", f"programs for {program['bhmsProgram']} are not "
                            "served", "write the program for a supported protocol version",
                            list(self.srv.rpc.supported_versions))  # type: ignore[union-attr]
        try:
            check_units(program["input"], "program.input")
        except ValueError as exc:
            code = getattr(exc, "code", None)  # UnitSpellingError: name the registry code, not the missing-unit fix
            hint = f"write the unit as {code!r}" if code else "give every numeric input x-bhms-unit"
            raise self.fail("INVALID_ARGUMENT", "program.input", str(exc), hint) from None
        if program["maxDurationMs"] > limits["maxDurationMs"]:
            raise self.fail("OUT_OF_RANGE", "program.maxDurationMs", f"maxDurationMs {program['maxDurationMs']} is "
                            f"above this server's limit {limits['maxDurationMs']}",
                            f"declare at most {limits['maxDurationMs']} ms", {"maximum": limits["maxDurationMs"]})
        if "descriptionDigests" in program and program["bhmsProgram"] < "2027-01-15":
            raise self.fail("INVALID_ARGUMENT", "program.descriptionDigests", "descriptionDigests needs a v0.4 program",
                            "use bhmsProgram 2027-01-15 or later with a supporting server")
        self.inputs = program["input"].get("properties", {})
        self.required = set(program["input"].get("required", []))
        self.units = _ProgramUnits(self.inputs, self.list_vars)
        self.names = set(self.inputs)
        defined = set(self.inputs)
        steps, worst = self._steps(program["steps"], "program.steps", 0, 1, defined, set())
        finally_steps: list[Step] = []
        finally_worst = 0
        if program.get("finally"):
            finally_steps, finally_worst = self._steps(program["finally"], "program.finally", 0, 1, defined, set())
            if "cleanupDurationMs" in program:
                worst += program["cleanupDurationMs"]
            else:
                worst += finally_worst
        if self.count > limits["maxSteps"]:
            raise self.fail("OUT_OF_RANGE", "program.steps", f"the program has {self.count} steps",
                            f"use at most {limits['maxSteps']} step objects", {"maximum": limits["maxSteps"]})
        if self.executed > limits["maxExecutedSteps"]:
            raise self.fail("OUT_OF_RANGE", "program.steps", f"the program can execute {self.executed} steps",
                            f"keep worst-case executions at or below {limits['maxExecutedSteps']}",
                            {"maximum": limits["maxExecutedSteps"]})
        if len(self.names) > limits["maxVariables"]:
            raise self.fail("OUT_OF_RANGE", "program", f"the program uses {len(self.names)} variables",
                            f"use at most {limits['maxVariables']} inputs, saveAs names and repeat indices",
                            {"maximum": limits["maxVariables"]})
        for name, value in (program.get("output") or {}).items():
            self._refs(value, f"program.output.{name}", defined, set())
        if worst > program["maxDurationMs"]:
            raise self.fail("OUT_OF_RANGE", "program.maxDurationMs", f"the worst-case duration is {worst} ms, above "
                            f"the declared {program['maxDurationMs']} ms",
                            f"declare maxDurationMs of at least {worst} or shorten the program", worst)
        if "descriptionDigests" in program and program["descriptionDigests"].keys() != self.devices:
            raise self.fail("INVALID_ARGUMENT", "program.descriptionDigests", "unexpected device in descriptionDigests",
                            "include exactly the devices addressed by invoke, read and waitUntil")
        program_digest = digest(program)
        info = {"digest": program_digest, "name": program["name"], "description": program["description"],
                "input": program["input"], "effect": most_severe(self.effects), "worstCaseDurationMs": worst,
                "maxDurationMs": program["maxDurationMs"], "stepCount": self.count,
                "maxExecutedSteps": self.executed, "devices": sorted(self.devices),
                "resources": sorted(self.resources), "requiresLease": bool(self.lease_resources)}
        return Plan(program, program_digest, steps, info, tuple(sorted(self.lease_resources)),
                    ArgumentValidator(program["input"], field_prefix="arguments"), tuple(self.shared_steps),
                    finally_steps, frozenset(self.list_vars))

    def _define(self, name: str, path: str) -> None:
        if name in self.names:
            raise self.fail("INVALID_ARGUMENT", path, f"variable {name!r} is defined twice",
                            "give every input, saveAs and repeat index a distinct name (BHMS-PRG-002)")
        self.names.add(name)

    def _define_append(self, name: str, path: str, defined: set[str]) -> None:
        if name in self.inputs:
            raise self.fail("INVALID_ARGUMENT", path, f"variable {name!r} cannot shadow an input",
                            "use a distinct list variable name for appendTo")
        if name in self.names and name not in self.list_vars:
            raise self.fail("INVALID_ARGUMENT", path, f"variable {name!r} is already defined as a non-list",
                            "choose a distinct name for appendTo")
        self.names.add(name)
        self.list_vars.add(name)
        defined.add(name)

    def _refs(self, value: Any, path: str, defined: set[str], local: set[str]) -> None:
        for name in _references(value):
            if name not in defined and name not in local:
                raise self.fail("INVALID_ARGUMENT", path, f"${{{name}}} is undefined here or defined later",
                                "reference only inputs, earlier saveAs names and enclosing repeat indices")

    def _predicate(self, predicate: dict[str, Any], path: str, defined: set[str], local: set[str],
                   depth: int = 1) -> None:
        if depth > _MAX_PREDICATE_DEPTH:
            raise self.fail("INVALID_ARGUMENT", path, "predicates nest deeper than 4",
                            "flatten the predicate (all/any/not at most 4 levels, BHMS-PRG-002)")
        for key in ("all", "any"):
            if key in predicate:
                for index, child in enumerate(predicate[key]):
                    self._predicate(child, f"{path}.{key}[{index}]", defined, local, depth + 1)
                return
        if "not" in predicate:
            self._predicate(predicate["not"], f"{path}.not", defined, local, depth + 1)
            return
        for member in ("left", "right", "tolerance"):
            if member in predicate:
                self._refs(predicate[member], f"{path}.{member}", defined, local)

    def _steps(self, raw_steps: list[dict[str, Any]], base: str, depth: int, multiplier: int, defined: set[str],
               local: set[str]) -> tuple[list[Step], int]:
        out, worst = [], 0
        for position, raw in enumerate(raw_steps):
            path = f"{base}[{position}]"
            step = Step(raw, self.count, path)
            self.count += 1
            if "id" in raw:
                if raw["id"] in self.ids:
                    raise self.fail("INVALID_ARGUMENT", f"{path}.id", f"step id {raw['id']!r} is used twice",
                                    "step ids must be unique")
                self.ids.add(raw["id"])
            worst += self._step(step, depth, multiplier, defined, local)
            if self.program["bhmsProgram"] >= "2027-01-15":
                self.units.inspect(step)
            elif "convertTo" in raw or "requireQuality" in raw:
                member = "convertTo" if "convertTo" in raw else "requireQuality"
                raise self.fail("INVALID_ARGUMENT", f"{path}.{member}", f"{member} needs a v0.4 program",
                                "use bhmsProgram 2027-01-15 or later")
            out.append(step)
        return out, worst

    def _step(self, step: Step, depth: int, multiplier: int, defined: set[str], local: set[str]) -> int:
        raw, path, kind = step.raw, step.path, step.raw["kind"]
        if kind == "repeat":
            return self._repeat(step, depth, multiplier, defined, local)
        if kind == "if":
            if depth + 1 > self.limits["maxDepth"]:
                raise self.fail("OUT_OF_RANGE", path, f"nesting exceeds {self.limits['maxDepth']}",
                                "flatten nested blocks", {"maxDepth": self.limits["maxDepth"]})
            self._predicate(raw["predicate"], f"{path}.predicate", defined, local)
            then_def = set(defined)
            step.body, then_w = self._steps(raw["then"], f"{path}.then", depth + 1, multiplier, then_def, local)
            else_w = 0
            if raw.get("else"):
                else_def = set(defined)
                step.else_body, else_w = self._steps(raw["else"], f"{path}.else", depth + 1, multiplier, else_def, local)
                defined.update(then_def & else_def)
            return max(then_w, else_w)
        if kind == "parallel":
            if depth + 1 > self.limits["maxDepth"]:
                raise self.fail("OUT_OF_RANGE", path, f"nesting exceeds {self.limits['maxDepth']}",
                                "flatten nested blocks", {"maxDepth": self.limits["maxDepth"]})
            topo = self.srv.topology()
            branch_res: list[set[str]] = []
            branch_worsts: list[int] = []
            merged_defs = set(defined)
            for bi, raw_branch in enumerate(raw["branches"]):
                res_before = set(self.resources)
                b_def = set(defined)
                parsed_b, bw = self._steps(raw_branch, f"{path}.branches[{bi}]", depth + 1, multiplier, b_def, local)
                step.branches.append(parsed_b)
                branch_worsts.append(bw)
                merged_defs.update(b_def)
                # Collect exact resources touched inside this branch
                b_res = self._branch_resources(parsed_b) | (set(self.resources) - res_before)
                for prev_res in branch_res:
                    if topo.overlaps(b_res, prev_res):
                        raise self.fail("INVALID_ARGUMENT", f"{path}.branches[{bi}]",
                                        "parallel branches touch overlapping or coupled resources",
                                        "split conflicting resources across sequential steps rather than parallel")
                branch_res.append(b_res)
            defined.update(merged_defs)
            return max(branch_worsts) if branch_worsts else 0
        self.executed += multiplier
        if kind == "breakIf":
            if self.repeat_depth <= 0:
                raise self.fail("INVALID_ARGUMENT", path, "breakIf is only valid inside a repeat step",
                                "place breakIf inside a repeat body")
            self._predicate(raw["predicate"], f"{path}.predicate", defined, local)
            return 0
        if kind == "let":
            self._refs(raw["expr"], f"{path}.expr", defined, local)
            if isinstance(raw["expr"], str) and "${" in raw["expr"]:
                # Validate references inside expressions too
                for match in _REF_INLINE_RE.finditer(raw["expr"]):
                    rname = match.group(1)
                    if rname not in defined and rname not in local:
                        raise self.fail("INVALID_ARGUMENT", f"{path}.expr",
                                        f"${{{rname}}} is undefined here or defined later",
                                        "reference only earlier variables")
            if raw.get("saveAs"):
                self._define(raw["saveAs"], f"{path}.saveAs")
                defined.add(raw["saveAs"])
            if raw.get("appendTo"):
                self._define_append(raw["appendTo"], f"{path}.appendTo", defined)
            return 0
        if kind in ("invoke", "read", "waitUntil") and raw["deviceId"] not in self.devices:
            _check_description(self.srv, self.principal, self.program, raw["deviceId"])
        if kind == "invoke":
            dev, spec = self.srv.executor.resolve(self.principal, raw["deviceId"], raw["action"],
                                                  field_prefix=f"{path}.")
            step.device, step.spec = dev, spec
            self._arguments(dev, spec, raw["arguments"], f"{path}.arguments", defined, local)
            if "maxSampleAgeMs" in raw:
                if self.program["bhmsProgram"] < "2027-01-15":
                    raise self.fail("INVALID_ARGUMENT", f"{path}.maxSampleAgeMs", "maxSampleAgeMs needs a v0.4 program",
                                    "use bhmsProgram 2027-01-15 or later")
                for name in raw["maxSampleAgeMs"]:
                    if name not in defined or name not in self.samples:
                        raise self.fail("INVALID_ARGUMENT", f"{path}.maxSampleAgeMs.{name}",
                                        f"{name} is not a saved observation in scope",
                                        "name an earlier read or waitUntil saveAs")
            if "require" in raw and self.program["bhmsProgram"] < "2027-01-15":
                raise self.fail("INVALID_ARGUMENT", f"{path}.require", "invoke.require needs a v0.4 program",
                                "set bhmsProgram to 2027-01-15 or later on a supporting server")
            if "require" in raw and spec.completion_evidence != "measured":
                raise self.fail("UNSUPPORTED", f"{path}.require",
                                f"{dev.device_id}/{spec.name} cannot verify its effect",
                                "choose an action with measured completion evidence")
            self.effects.append(spec.effect)
            self.devices.add(dev.device_id)
            self.resources.update(spec.resources)
            if spec.requires_lease:
                self.lease_resources.update(spec.resources)
            elif spec.resources:
                self.shared_steps.append((path, spec.name, tuple(spec.resources)))
            if raw.get("saveAs"):
                self._define(raw["saveAs"], f"{path}.saveAs")
                defined.add(raw["saveAs"])
            if raw.get("appendTo"):
                self._define_append(raw["appendTo"], f"{path}.appendTo", defined)
            return spec.max_duration_ms
        if kind in ("read", "waitUntil"):
            dev = self.srv.visible_device(self.principal, raw["deviceId"], field=f"{path}.deviceId")
            spec = self.srv.observations.spec(dev, raw["property"], field=f"{path}.property")
            step.device, step.spec = dev, spec
            self.devices.add(dev.device_id)
            acquires = kind == "waitUntil" or raw.get("fresh") or raw.get("maxAgeMs") is not None or raw.get("challenge") is not None
            if spec.read_effect == "transaction" and acquires:
                if not self.principal.can_invoke(dev.device_id, spec.name, dev.capabilities):
                    raise self.fail("UNAUTHORIZED", f"{path}.property", f"a fresh read of {dev.device_id}."
                                    f"{spec.name} starts a device transaction",
                                    f"missing scope invoke:{dev.device_id}/{spec.name} (BHMS-PRG-006)")
                res = spec.resources or dev.resources
                self.resources.update(res)
                if spec.requires_lease:
                    self.lease_resources.update(res)
            if kind == "waitUntil":
                self._predicate(raw["predicate"], f"{path}.predicate", defined, local | {"observed"})
            if raw.get("saveAs"):
                self._define(raw["saveAs"], f"{path}.saveAs")
                defined.add(raw["saveAs"])
                self.samples.add(raw["saveAs"])
            if raw.get("appendTo"):
                self._define_append(raw["appendTo"], f"{path}.appendTo", defined)
            return raw["timeoutMs"] if kind == "waitUntil" else raw.get("timeoutMs", 1000)
        if kind == "assert":
            self._predicate(raw["predicate"], f"{path}.predicate", defined, local)
            return 0
        return raw["durationMs"]  # sleep

    @staticmethod
    def _branch_resources(steps: list[Step]) -> set[str]:
        res: set[str] = set()
        for st in steps:
            if st.spec is not None:
                r = getattr(st.spec, "resources", ()) or (st.device.resources if st.device and getattr(st.spec, "read_effect", None) == "transaction" else ())
                res.update(r)
            if st.body:
                res.update(_Validator._branch_resources(st.body))
            if st.else_body:
                res.update(_Validator._branch_resources(st.else_body))
            for br in st.branches:
                res.update(_Validator._branch_resources(br))
        return res

    def _repeat(self, step: Step, depth: int, multiplier: int, defined: set[str], local: set[str]) -> int:
        raw, path = step.raw, step.path
        if depth + 1 > self.limits["maxDepth"]:
            raise self.fail("OUT_OF_RANGE", path, f"repeat nesting exceeds {self.limits['maxDepth']}",
                            "flatten nested repeats", {"maxDepth": self.limits["maxDepth"]})
        times = raw["times"]
        max_repeat = self.limits["maxRepeat"]
        if isinstance(times, str):
            found = reference(times)
            name = found[0] if found and not found[1] else None
            spec = self.inputs.get(name) if name else None
            if spec is None or name not in self.required or spec.get("type") != "integer" \
                    or spec.get("minimum", 0) < 1 or spec.get("maximum", max_repeat + 1) > max_repeat:
                raise self.fail("INVALID_ARGUMENT" if spec is None or spec.get("type") != "integer" else "OUT_OF_RANGE",
                                f"{path}.times", f"repeat.times {times} must name a required integer input with "
                                f"minimum >= 1 and maximum <= {max_repeat}",
                                f"declare the input as {{\"type\": \"integer\", \"minimum\": 1, \"maximum\": "
                                f"{max_repeat}, \"x-bhms-unit\": \"1\"}} and list it in required (BHMS-PRG-003)",
                                {"minimum": 1, "maximum": max_repeat})
            step.times_input = name
            count = spec["maximum"]
        else:
            if times > max_repeat:
                raise self.fail("OUT_OF_RANGE", f"{path}.times", f"repeat.times {times} is above {max_repeat}",
                                f"repeat at most {max_repeat} times", {"maximum": max_repeat})
            count = times
        inner_local = set(local)
        if raw.get("as"):
            self._define(raw["as"], f"{path}.as")
            inner_local.add(raw["as"])
        self.repeat_depth += 1
        try:
            step.body, body_worst = self._steps(raw["steps"], f"{path}.steps", depth + 1, multiplier * count, defined,
                                                inner_local)
        finally:
            self.repeat_depth -= 1
        return count * body_worst

    def _arguments(self, dev: Any, spec: Any, args: dict[str, Any], path: str, defined: set[str],
                   local: set[str]) -> None:
        members = spec.input.get("properties", {})
        bounds = self.principal.bounds_for(dev.device_id, spec.name) or {}
        for name in args:
            if name not in members:
                raise self.fail("INVALID_ARGUMENT", f"{path}.{name}", f"{name} is not an argument of {spec.name}",
                                f"{spec.name} accepts only: {', '.join(sorted(members)) or 'no members'}")
        for name in spec.input.get("required", []):
            if name not in args:
                raise self.fail("INVALID_ARGUMENT", f"{path}.{name}", f"{path}.{name} is required",
                                f"add {name} to the step arguments")
        for name, value in args.items():
            self._refs(value, f"{path}.{name}", defined, local)
            found = reference(value)
            if found is not None:
                if found[0] in self.inputs and not found[1]:
                    self._input_envelope(members[name], bounds.get(name, {}), self.inputs[found[0]], f"{path}.{name}")
                continue  # saved results and nested references are checked when the step is admitted
            if _references(value):
                continue
            single = {"type": "object", "additionalProperties": False, "properties": {name: members[name]}}
            ArgumentValidator(single, field_prefix=path).admit({name: value},
                                                               bounds={name: bounds[name]} if name in bounds else None)

    def _input_envelope(self, node: dict[str, Any], policy: dict[str, Any], source: dict[str, Any],
                        path: str) -> None:
        """An argument that is exactly an input reference: the input's bounds must lie inside the envelope."""
        unit = node.get("x-bhms-unit")
        if unit is not None and source.get("x-bhms-unit") != unit:
            raise self.fail("UNIT_MISMATCH", path, f"the input feeding {path} is in {source.get('x-bhms-unit')!r}, "
                            f"the action takes {unit}", f"declare the input in {unit}", unit)
        envelope = effective_bounds(node, policy)
        problems = []
        if "minimum" in envelope and not ("minimum" in source and source["minimum"] >= envelope["minimum"]):
            problems.append("minimum")
        if "maximum" in envelope and not ("maximum" in source and source["maximum"] <= envelope["maximum"]):
            problems.append("maximum")
        if "enum" in envelope and not ("enum" in source and all(v in envelope["enum"] for v in source["enum"])):
            problems.append("enum")
        if problems:
            bound = {k: v for k, v in envelope.items() if k in problems}
            raise self.fail("OUT_OF_RANGE", path, f"the input feeding {path} allows values outside the action's "
                            f"envelope ({', '.join(problems)})", "narrow the input's bounds to "
                            + ", ".join(f"{k} {v}" for k, v in bound.items()) + " (BHMS-PRG-005)", bound)


# --------------------------------------------------------------------------- execution


class _StepFailed(Exception):
    def __init__(self, error: dict[str, Any]) -> None:
        super().__init__(error.get("message", "step failed"))
        self.error = error


class _StepUnknown(Exception):
    pass


class _Settled(Exception):  # noqa: N818 - control flow: the program was settled where the condition arose
    pass


class _Halted(Exception):  # noqa: N818 - control flow: cancel or stop observed between steps
    pass


class _BreakLoop(Exception):  # noqa: N818 - control flow: breakIf inside repeat
    pass


@dataclass
class _Run:
    rec: OperationRecord
    plan: Plan
    principal: Principal
    lease_id: str | None
    variables: dict[str, Any]
    deadline: float
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    halted: bool = False
    child: OperationRecord | None = None
    done: int = 0
    task: asyncio.Task[None] | None = None
    completed_paths: set[str] = field(default_factory=set)
    child_ids: set[str] = field(default_factory=set)
    resumable: bool = False
    stopped: bool = False
    root: _Run | None = None
    branches: list[_Run] = field(default_factory=list)
    breaks: set[str] = field(default_factory=set)
    decisions: dict[str, bool] = field(default_factory=dict)
    # Names are unique across branches. Keep the actual snapshot for identity checks,
    # never a process-local clock in a durable checkpoint or the public observation.
    samples: dict[str, tuple[dict[str, Any], float]] = field(default_factory=dict)


def program_step_scopes(program: dict[str, Any]) -> tuple[str, ...]:
    """The literal ``invoke`` scopes a program-scoped grant implies (BHMS-PRG-023): one ``invoke:<deviceId>/<action>`` per
    ``invoke`` step and one ``invoke:<deviceId>/<property>`` per ``read``/``waitUntil`` step (a fresh ``transaction``
    read is an effect, BHMS-AUTH-012), nested v0.3 blocks included."""
    found: list[str] = []

    def walk(steps: Any) -> None:
        for step in steps if isinstance(steps, list) else ():
            if not isinstance(step, dict):
                continue
            kind = step.get("kind")
            if kind == "repeat":
                walk(step.get("steps"))
            elif kind == "if":
                walk(step.get("then"))
                walk(step.get("else"))
            elif kind == "parallel":
                for branch in step.get("branches") or ():
                    walk(branch)
            elif kind == "invoke" and isinstance(step.get("deviceId"), str) and isinstance(step.get("action"), str):
                found.append(f"invoke:{step['deviceId']}/{step['action']}")
            elif kind in ("read", "waitUntil") and isinstance(step.get("deviceId"), str) and \
                    isinstance(step.get("property"), str):
                found.append(f"invoke:{step['deviceId']}/{step['property']}")

    walk(program.get("steps"))
    walk(program.get("finally"))
    return tuple(dict.fromkeys(found))


def granted_principal(principal: Principal, program: dict[str, Any]) -> Principal:
    """The principal a run under a program-scoped grant acts as: the same id, bounds and budgets, plus literal ``invoke``
    scopes for exactly the program's steps (:func:`program_step_scopes`). Leases, envelopes, budgets, hazard rules and
    every admission check then apply to each step as to any action (BHMS-PRG-023); nothing outside the program is
    authorized."""
    extra = tuple(s for s in program_step_scopes(program) if s not in principal.scopes)
    return replace(principal, scopes=principal.scopes + extra)


class ProgramRunner:
    """``programs/*`` for one server; see the module docstring."""

    def __init__(self, server: DeviceServer) -> None:
        self.server = server
        self._runs: dict[str, _Run] = {}

    # ------------------------------------------------------------------ validation and registry

    def validate(self, principal: Principal, program: dict[str, Any]) -> Plan:
        if program.get("resumable") is True and not self.server.store.durable:
            raise BhmsError("UNSUPPORTED", "resumable programs require a durable journal", field="program.resumable")
        return _Validator(self.server, principal, program).run()

    def validate_only(self, principal: Principal, program: dict[str, Any], *,
                      arguments: dict[str, Any] | None = None) -> Plan:
        """Dry-run validation of a program (and optional arguments) with zero durable or physical effects."""
        if principal.program_grant(digest(program)):
            principal = granted_principal(principal, program)
        plan = self.validate(principal, program)
        if arguments is not None and isinstance(program.get("input"), dict):
            ArgumentValidator(program["input"], field_prefix="arguments").admit(arguments)
        return plan

    async def register(self, principal: Principal, program: dict[str, Any]) -> dict[str, Any]:
        if not principal.has("programs:register"):
            raise BhmsError("UNAUTHORIZED", "programs/register needs the programs:register scope",
                            hint="missing scope programs:register")
        plan = self.validate(principal, program)
        self.server.store.put_program(plan.digest, program, plan.info, now_ns())
        stored = self.server.store.get_program(plan.digest)
        return stored[1] if stored else plan.info

    def get(self, principal: Principal, program_digest: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "programs/get needs the read scope", hint="missing scope read")
        stored = self.server.store.get_program(program_digest)
        if stored is None:
            raise BhmsError("INVALID_ARGUMENT", f"no registered program {program_digest}", field="digest",
                            hint="register it with programs/register, or run it inline (BHMS-PRG-020)")
        return stored

    def list(self, principal: Principal, cursor: str | None, limit: int) -> tuple[list[dict[str, Any]], str | None]:
        from bhms.server.server import decode_cursor, encode_cursor

        if not principal.can_read:
            raise BhmsError("UNAUTHORIZED", "programs/list needs the read scope", hint="missing scope read")
        after = decode_cursor("p", cursor) if cursor is not None else None
        rows = self.server.store.list_programs(after=after, limit=limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        return rows, encode_cursor("p", rows[-1]["digest"]) if more and rows else None

    # ------------------------------------------------------------------ run

    async def run(self, principal: Principal, params: Any, raw: dict[str, Any]) -> tuple[OperationRecord, bool]:
        """``programs/run`` from key lookup to the start of execution; returns (operation, replayed)."""
        srv = self.server
        key = params.operation_key
        if key is not None and key.startswith("g-") and not principal.gateway:
            raise BhmsError("INVALID_ARGUMENT", "operationKey prefix g- is reserved for gateways", field="operationKey",
                            hint="use a key that does not start with d- or g- (BHMS-OPS-037)")
        program = raw.get("program")
        program_digest = params.digest if params.digest is not None else digest(program)
        request_digest = intent_digest("programs/run", {"digest": program_digest, "arguments": raw["arguments"],
                                                        "deadlineMs": raw.get("deadlineMs")})
        if key is None:
            return await self._admit(principal, params, raw, program, program_digest, server_key(), "server",
                                     request_digest), False
        async with srv.journal.admission(principal.id, key):
            existing = srv.journal.lookup_key(principal.id, key)
            if existing is not None:
                if existing.op["requestDigest"] != request_digest:
                    raise key_conflict_error(existing, key)
                return existing, True
            return await self._admit(principal, params, raw, program, program_digest, key, "client",
                                     request_digest), False

    async def _admit(self, principal: Principal, params: Any, raw: dict[str, Any], program: dict[str, Any] | None,
                     program_digest: str, key: str, origin: str, request_digest: str) -> OperationRecord:
        srv = self.server
        if program is None:
            stored = srv.store.get_program(program_digest)
            if stored is None:
                raise BhmsError("INVALID_ARGUMENT", f"no registered program {program_digest}", field="digest",
                                hint="register it with programs/register, or send it inline (BHMS-PRG-020)")
            program = stored[0]
        if not principal.can_run_program(program_digest):
            raise BhmsError("UNAUTHORIZED", f"you may not run program {program_digest}", field="program" if
                            raw.get("program") is not None else "digest",
                            hint=f"missing scope programs:run (with an invoke scope for every step) or the program-scoped "
                                 f"grant programs:run:{program_digest}; a changed program has another digest (BHMS-PRG-023)")
        if principal.program_grant(program_digest):
            principal = granted_principal(principal, program)  # exactly this program's steps (BHMS-PRG-023)
        plan = self.validate(principal, program)
        admitted = plan.input_validator.admit(raw["arguments"])
        resumable = bool(program.get("resumable"))
        cursors = await self._program_cursors(plan.info["devices"]) if resumable else {}
        lease: Lease | None = None
        if plan.lease_resources or params.lease_id is not None:
            lease = srv.leases.check(principal, params.lease_id, plan.lease_resources)
        if lease is not None:
            self._check_shared_steps(plan, lease)
        srv.require_journal()
        private = {"resources": list(plan.info["resources"]), "effectClass": plan.info["effect"],
                   "devices": plan.info["devices"], "resumable": resumable, "lastCompletedStep": None,
                   "equipment": self._equipment(plan.info["devices"])}
        if resumable:
            private["programCursors"] = cursors
            # Store the actual admitted grant (including program-scoped permissions), never credentials.
            private["programAuthority"] = {
                "scopes": list(principal.scopes), "bounds": principal.bounds, "gateway": principal.gateway,
                "budgets": [budget.wire() for budget in principal.budgets],
            }
        deadline_ns = now_ns() + params.deadline_ms * 1_000_000 if params.deadline_ms is not None else None
        try:
            rec = srv.journal.create(
                principal=principal.id, key=key, key_origin=origin, kind="program", program_digest=program_digest,
                arguments=raw["arguments"], admitted=admitted, request_digest=request_digest,
                lease_id=lease.lease_id if lease else None, fence=lease.fence if lease else None,
                deadline_ns=deadline_ns, progress={"stepsCompleted": 0, "stepsTotal": plan.info["maxExecutedSteps"]},
                private=private,
                barrier=True, defer_sync=True)  # hidden until durable (Ruling R57)
        except StoreError as exc:
            srv.journal_failed(exc)
            raise BhmsError("BUSY", "the operation journal cannot be written; nothing was recorded or run",
                            retry="same-key", hint="retry later with the same operationKey") from None
        bound = plan.program["maxDurationMs"] / 1000
        if deadline_ns is not None:
            bound = min(bound, (deadline_ns - now_ns()) / 1e9)
        run = _Run(rec, plan, principal, lease.lease_id if lease else None, dict(admitted),
                   time.monotonic() + bound, resumable=resumable)
        # Register before the first wait. Stops must see a program even while its intent is hidden
        # from observers. A disconnect cannot abandon a written operation or open its key to replay.
        self._runs[rec.id] = run
        preparing = asyncio.create_task(self._prepare(run), name=f"bhms-program-admit-{rec.id}")
        run.task = preparing
        try:
            await asyncio.shield(preparing)
        except asyncio.CancelledError:
            await preparing
            raise
        return rec

    async def _prepare(self, run: _Run) -> None:
        srv, rec = self.server, run.rec
        try:
            try:
                await srv.journal.durable(rec, inline=True)
                if run.resumable and not run.halted:
                    await self._save_checkpoint(run)
            except StoreError as exc:
                srv.journal_failed(exc)
                try:
                    self._fail(run, BhmsError(
                        "INTERNAL", f"cannot make program admission or initial checkpoint durable ({exc}); no step ran",
                        may_have_acted=False, hint="retry later with a new operationKey").to_operation_error())
                except StoreError:
                    raise BhmsError("BUSY", "the admission and rejection could not be made durable; no step ran",
                                    retry="after-reconcile", hint="inspect the operation journal") from None
                return
            if run.halted:
                self._halt(run)
                self._clear_checkpoint(rec.id)
                return
            run.task = asyncio.create_task(self._execute(run), name=f"bhms-program-{rec.id}")
        finally:
            if run.task is asyncio.current_task():
                self._runs.pop(rec.id, None)

    async def _program_cursors(self, device_ids: list[str], previous: dict[str, str] | None = None) -> dict[str, str]:
        """Gateways additionally bind a program to each remote server's equipment history."""
        return {}

    def _equipment(self, device_ids: list[str]) -> dict[str, Any]:
        try:
            return {name: self.server.devices[name].digest for name in device_ids}
        except KeyError:
            raise BhmsError("DEVICE_UNAVAILABLE", "a program device is no longer available",
                            may_have_acted=False) from None

    @staticmethod
    def _checkpoint_checksum(rec: OperationRecord, checkpoint: dict[str, Any]) -> str:
        """Check consistency across the separately persisted operation and progress records."""
        return digest({"checkpoint": checkpoint, "owner": rec.principal, "created": str(rec.created_ns),
                       "request": rec.op["requestDigest"], "deadline": str(rec.private.get("deadlineNs")),
                       "authority": rec.private["programAuthority"], "equipment": rec.private["equipment"],
                       "cursors": rec.private["programCursors"]})

    async def _save_checkpoint(self, run: _Run) -> None:
        if not run.resumable:
            return
        payload = {
            "operationId": run.rec.id,
            "program": run.plan.program,
            "variables": run.variables,
            "completedPaths": sorted(run.completed_paths),
            "children": sorted(run.child_ids),
            "breaks": sorted(run.breaks),
            "decisions": run.decisions,
            "done": run.done,
        }
        payload["checksum"] = self._checkpoint_checksum(run.rec, payload)
        await self.server.store.meta_set_durable(f"prog-ckpt:{run.rec.id}", json.dumps(payload, separators=(",", ":")))

    def _clear_checkpoint(self, op_id: str) -> None:
        with contextlib.suppress(StoreError):
            self.server.store.meta_delete(f"prog-ckpt:{op_id}")

    async def resume_after_restart(self) -> None:
        """Resume opt-in ``resumable: true`` programs from their last durable step checkpoint."""
        rows = self.server.journal.store.operations_in_states(["accepted", "dispatching", "running"])
        for row in rows:
            if row.record.get("kind") != "program" or not row.private.get("resumable"):
                continue
            rec = self.server.journal.get(row.id)
            if rec is None or rec.settled:
                continue
            try:
                run = self._restore_run(rec)
                await self._program_cursors(run.plan.info["devices"], rec.private["programCursors"])
                if time.monotonic() >= run.deadline:
                    raise ValueError("deadline expired while verifying the equipment")
            except (BhmsError, KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError) as exc:
                # A stale checkpoint or missing device must not prevent unrelated equipment from starting.
                log.warning("cannot resume program %s (%s)", rec.id, type(exc).__name__)
                self.server.journal._settle_program_after_restart(rec)
                self._clear_checkpoint(rec.id)
                continue
            self._runs[rec.id] = run
            run.task = asyncio.get_running_loop().create_task(self._execute(run), name=f"bhms-program-resume-{rec.id}")

    def _restore_run(self, rec: OperationRecord) -> _Run:
        from bhms.runtime.authority import Principal
        from bhms.runtime.budgets import Budget

        if rec.op.get("leaseId") or rec.op["cancel"]["state"] != "none":
            raise ValueError("lease or cancellation cannot be carried through restart")
        ckpt = json.loads(self.server.store.meta_get(f"prog-ckpt:{rec.id}") or "{}")
        if ckpt.pop("checksum") != self._checkpoint_checksum(rec, ckpt) or ckpt["operationId"] != rec.id:
            raise ValueError("invalid checkpoint")
        # A prior checkpoint can have the same children but lack a completed reading or decision.
        if ckpt["done"] != rec.op["progress"]["stepsCompleted"]:
            raise ValueError("program progress and saved values disagree")
        program = ckpt["program"]
        if not program["resumable"] or digest(program) != rec.op["programDigest"]:
            raise ValueError("checkpoint does not identify the admitted program")
        grant = rec.private["programAuthority"]
        principal = Principal(rec.principal, tuple(grant["scopes"]), grant["bounds"], grant["gateway"],
                              tuple(Budget.from_wire(item) for item in grant["budgets"]))
        plan = self.validate(principal, program)
        if (not principal.can_run_program(plan.digest) or plan.lease_resources
                or rec.private["equipment"] != self._equipment(plan.info["devices"])):
            raise ValueError("the program's grant or equipment no longer matches")
        end = rec.created_ns + program["maxDurationMs"] * 1_000_000
        remaining = min(end, rec.private.get("deadlineNs", end)) - now_ns()
        if remaining <= 0 or remaining > program["maxDurationMs"] * 1_000_000:
            raise ValueError("program exceeded its original time limit or the clock moved backwards")
        paths = set(ckpt["completedPaths"])
        keys = {derived_key(rec.id, path) for path in paths}
        children = self.server.journal.children(rec.id)
        if (sorted(c.id for c in children) != ckpt["children"] or any(
                c.state != "completed" or c.principal != rec.principal or c.op["operationKey"] not in keys
                for c in children)):
            raise ValueError("child outcome not covered by the checkpoint")
        return _Run(rec, plan, principal, None, dict(ckpt["variables"]), time.monotonic() + remaining / 1e9,
                    done=ckpt["done"], completed_paths=paths, child_ids=set(ckpt["children"]), resumable=True,
                    breaks=set(ckpt["breaks"]), decisions=dict(ckpt["decisions"]))

    # ------------------------------------------------------------------ execution

    async def _execute(self, run: _Run) -> None:
        journal = self.server.journal
        main_error: BaseException | None = None
        main_outcome: str = "completed"
        started_any = run.rec.state != "accepted"
        try:
            try:
                try:
                    await self._steps(run, run.plan.steps, "")
                except _BreakLoop:
                    pass
                if run.halted:
                    main_outcome = "halted"
            except _Halted:
                main_outcome = "halted"
            except _Settled:
                main_outcome = "settled"
            except _StepUnknown:
                main_outcome = "unknown"
            except _StepFailed as failure:
                main_outcome = "failed"
                main_error = failure

            # Shutdown suspends the main body. It must never dispatch cleanup before recovery.
            # An explicit device stop also forbids further dispatch, including cleanup.
            if (run.plan.finally_steps and not run.stopped and main_outcome != "settled"
                    and (started_any or run.rec.state != "accepted" or run.done > 0)):
                if run.resumable:
                    # A crash in cleanup must never return to an earlier step of the main program.
                    await self.server.store.meta_set_durable(f"prog-ckpt:{run.rec.id}", "")
                    run.resumable = False
                # A stop during the recovery barrier must also suppress cleanup.
                run.halted = run.stopped
                if "cleanupDurationMs" in run.plan.program:
                    cleanup_ms = int(run.plan.program["cleanupDurationMs"])
                    # Grant an explicit fresh cleanup window even if the main body expired its deadline,
                    # so safety shutoff steps in finally (e.g. heater/laser off) always get their declared budget.
                    run.deadline = time.monotonic() + cleanup_ms / 1000
                elif time.monotonic() >= run.deadline:
                    # Without explicit cleanupDurationMs, reserve a bounded grace window for cleanup.
                    run.deadline = time.monotonic() + min(5.0, run.plan.program["maxDurationMs"] / 1000)
                try:
                    await self._steps(run, run.plan.finally_steps, "finally/")
                except _StepUnknown:
                    main_outcome = "unknown"
                except _StepFailed as failure:
                    if main_outcome != "unknown":
                        main_outcome, main_error = "failed", failure
                except _Halted:
                    if main_outcome == "completed":
                        main_outcome = "halted"

            if main_outcome == "settled":
                pass
            elif main_outcome == "halted":
                self._halt(run)
            elif main_outcome == "unknown":
                journal.transition(run.rec, "unknown", error=unknown_error(
                    f"step outcome unknown (child {run.child.id if run.child else '?'}); the program stopped"))
            elif main_outcome == "failed" and isinstance(main_error, _StepFailed):
                self._fail(run, main_error.error)
            else:
                output = resolve(run.plan.program.get("output") or {}, run.variables)
                journal.transition(run.rec, "completed", result=output, **self._outcome(run))
            if run.rec.settled:
                self._clear_checkpoint(run.rec.id)
        except asyncio.CancelledError:
            raise  # server shutdown: the program stays in flight and is settled at restart (BHMS-PRG-017)
        except StoreError as exc:
            self.server.journal_failed(exc)
            try:
                if not run.rec.settled:
                    self._fail(run, BhmsError("INTERNAL", "program journal failed").to_operation_error())
                self._clear_checkpoint(run.rec.id)
            except StoreError:
                log.error("could not record the outcome of program %s; it is settled at restart", run.rec.id)
        except Exception:  # noqa: BLE001 - a coordinator bug must still settle the program honestly
            log.exception("program %s failed unexpectedly", run.rec.id)
            with contextlib.suppress(Exception):
                if run.rec.state == "accepted":
                    journal.transition(run.rec, "rejected", error=BhmsError(
                        "INTERNAL", "the program could not start", hint="this is a server bug").to_operation_error())
                elif not run.rec.settled:
                    journal.transition(run.rec, "unknown", error=unknown_error("the program coordinator failed"))
        finally:
            self._runs.pop(run.rec.id, None)

    def _children(self, run: _Run) -> list[OperationRecord]:
        return self.server.journal.children(run.rec.id)

    def _outcome(self, run: _Run) -> dict[str, Any]:
        return program_outcome(self._children(run))

    def _acted(self, run: _Run) -> bool:
        return bool(run.rec.private.get("transactionRead")) or any(
            c.dispatched and c.private.get("effectClass", "none") != "none" for c in self._children(run))

    def _fail(self, run: _Run, error: dict[str, Any]) -> None:
        journal = self.server.journal
        acted = self._acted(run)
        payload = {**error, "mayHaveActed": acted}
        if payload.get("bhmsCode") in ("DEVICE_FAULT", "UNVERIFIED") and not acted:
            payload["bhmsCode"] = "INTERNAL"
        if run.rec.state == "accepted":
            journal.transition(run.rec, "rejected", error={**payload, "mayHaveActed": False})
            return
        journal.transition(run.rec, "failed", error=payload, **self._outcome(run),
                           proof=None if acted else "no effectful step was dispatched")

    def _halt(self, run: _Run) -> None:
        journal = self.server.journal
        if run.rec.settled:
            return
        if run.rec.state == "accepted":
            journal.transition(run.rec, "canceled", detail="canceled before the first step")
        else:
            journal.transition(run.rec, "canceled", **self._outcome(run),
                               detail=f"no further steps after {run.done} completed step(s)")

    def _check_boundary(self, run: _Run, step: Step | None = None) -> None:
        if run.halted or (run.root or run).stopped:
            raise _Halted
        try:
            if step is not None and step.device is not None:
                name = step.device.device_id
                _check_description(self.server, run.principal, run.plan.program, name)
                if self._equipment([name])[name] != run.rec.private["equipment"][name]:
                    raise BhmsError("STALE", f"{name} changed after admission", may_have_acted=False)
        except BhmsError as exc:
            raise _StepFailed(exc.to_operation_error()) from None
        if time.monotonic() >= run.deadline:
            raise _StepFailed(BhmsError("DEADLINE_EXCEEDED", "the program exceeded its maxDurationMs or deadline; no "
                                        "further step started", may_have_acted=True,
                                        hint="inspect the child operations before running a compensating program")
                              .to_operation_error())
        if run.lease_id is not None:
            try:
                self.server.leases.check(run.principal, run.lease_id, run.plan.lease_resources)
            except BhmsError as exc:
                raise _StepFailed(exc.to_operation_error()) from None

    async def _begin(self, run: _Run) -> None:
        """Move the program to ``running`` (a barrier commit via ``dispatching``) before its first step can act. A
        ``dispatching`` record that was committed but could not be made durable started nothing: the program ends
        ``failed`` with ``mayHaveActed: false`` at once (BHMS-OPS-003; Task 12b review), and no step runs."""
        if run.rec.state == "accepted":
            journal = self.server.journal
            try:
                journal.transition(run.rec, "dispatching", defer_sync=True)
                await journal.durable(run.rec, inline=True)
            except StoreSyncError as exc:
                self.server.journal_failed(exc)
                journal.transition(run.rec, "failed", error=BhmsError(
                    "INTERNAL", f"the program's dispatch record could not be made durable ({exc}); no step was started",
                    may_have_acted=False, hint="nothing ran; retry later with a new operationKey").to_operation_error(),
                    effect="none", proof="no step was started: the dispatch record was not durable")
                raise _Settled from None
            self._check_boundary(run)
            journal.transition(run.rec, "running", detail="first step started")

    def _start_step(self, run: _Run, step: Step, path: str, child: OperationRecord | None = None) -> None:
        journal = self.server.journal
        journal.annotate(run.rec, "step", f"{step.raw['kind']} {path}", step_index=step.index,
                         child_operation_id=child.id if child is not None else None)

    async def _finish_step(self, run: _Run, step: Step, path: str) -> None:
        root = run.root or run
        root.done += 1
        run.completed_paths.add(path)
        self.server.journal.complete_step(run.rec, step.index, root.done, run.plan.info["maxExecutedSteps"])
        if run.resumable:
            await self._save_checkpoint(run)

    @staticmethod
    def _record_target(run: _Run, raw: dict[str, Any], value: Any) -> None:
        # Check even when a completed action has no assignment. Keep its outcome in the journal.
        if "requireQuality" in raw:
            quality = measurement_quality(value)
            if quality != "valid":
                error = BhmsError("STALE", f"{raw['kind']} on {raw['deviceId']} returned {quality or 'missing'} quality",
                                  hint="check the measurement and any consumed samples before retrying")
                raise _StepFailed(error.to_operation_error())
        if raw.get("saveAs"):
            run.variables[raw["saveAs"]] = value
        if raw.get("appendTo"):
            target = run.variables.setdefault(raw["appendTo"], [])
            if isinstance(target, list):
                target.append(value)

    async def _steps(self, run: _Run, steps: list[Step], prefix: str) -> None:
        for position, step in enumerate(steps):
            path = f"{prefix}{position}"
            kind = step.raw["kind"]
            if path in run.completed_paths and kind not in ("repeat", "if", "parallel"):
                if path in run.breaks:
                    raise _BreakLoop
                continue
            if kind == "repeat":
                times = run.variables[step.times_input] if step.times_input else step.raw["times"]
                name = step.raw.get("as")
                try:
                    for iteration in range(times):
                        if name:
                            run.variables[name] = iteration
                        await self._steps(run, step.body, f"{path}/{iteration}/")
                except _BreakLoop:
                    pass
                finally:
                    if name:
                        run.variables.pop(name, None)
                continue
            if run.rec.state == "accepted":
                self._check_boundary(run, step)
                await self._begin(run)
            if kind == "if":
                self._check_boundary(run)
                self._start_step(run, step, path)
                if path not in run.decisions:
                    run.decisions[path] = evaluate(step.raw["predicate"], run.variables)
                cond = run.decisions[path]
                if cond:
                    await self._steps(run, step.body, f"{path}/then/")
                elif step.else_body:
                    await self._steps(run, step.else_body, f"{path}/else/")
                continue
            if kind == "parallel":
                self._check_boundary(run)
                self._start_step(run, step, path)
                await self._parallel(run, step, path)
                continue
            self._check_boundary(run, step)
            if kind == "breakIf":
                self._start_step(run, step, path)
                if evaluate(step.raw["predicate"], run.variables):
                    run.breaks.add(path)
                    await self._finish_step(run, step, path)
                    raise _BreakLoop
            elif kind == "invoke":
                await self._invoke(run, step, path)
            else:
                self._start_step(run, step, path)
                if kind == "let":
                    try:
                        val = _eval_expr(step.raw["expr"], run.variables)
                        if step.convert_from is not None:
                            val = _convert_observation(step, val)
                    except BhmsError as exc:
                        raise _StepFailed(exc.to_operation_error()) from None
                    except Exception as exc:  # noqa: BLE001
                        raise _StepFailed(BhmsError("INVALID_ARGUMENT", f"step {path} expression failed: {exc}",
                                                    field=f"program.steps[{path}].expr",
                                                    hint="check variable names and operators in expr")
                                          .to_operation_error()) from None
                    self._record_target(run, step.raw, val)
                elif kind == "read":
                    await self._read(run, step)
                elif kind == "waitUntil":
                    await self._wait_until(run, step)
                elif kind == "assert":
                    if not evaluate(step.raw["predicate"], run.variables):
                        raise _StepFailed(BhmsError("STALE", f"assert failed: {step.raw['message']}",
                                                    hint=step.raw["message"]).to_operation_error())
                else:
                    await self._sleep(run, step.raw["durationMs"] / 1000)
            await self._finish_step(run, step, path)

    async def _parallel(self, run: _Run, step: Step, path: str) -> None:
        """Stop unfinished siblings on failure. Join every branch before cleanup or parent settlement."""
        # Each branch sees the same pre-join values. Only appendTo targets are mutable.
        before = dict(run.variables)
        lengths = {key: len(before.get(key, [])) for key in run.plan.list_vars}

        def snapshot() -> dict[str, Any]:
            return {k: list(v) if k in lengths else v for k, v in before.items()}

        run.branches = [
            _Run(run.rec, run.plan, run.principal, run.lease_id, snapshot(), run.deadline,
                 root=run.root or run, completed_paths=run.completed_paths, breaks=run.breaks, decisions=run.decisions,
                 samples=run.samples)
            for _ in step.branches
        ]
        failures: list[Exception] = []

        async def execute(index: int, branch: _Run) -> None:
            try:
                await self._steps(branch, step.branches[index], f"{path}/b{index}/")
            except Exception as exc:  # noqa: BLE001 - preserve and propagate after joining
                failures.append(exc)
                if len(failures) == 1:
                    for other in run.branches:
                        if other is not branch:
                            self._interrupt(other, "parallel branch ended early")

        try:
            await asyncio.gather(*(execute(i, branch) for i, branch in enumerate(run.branches)))
            if failures:
                raise next((e for e in failures if isinstance(e, _StepUnknown)), failures[0])
            for branch in run.branches:
                for key, value in branch.variables.items():
                    if key in lengths:
                        run.variables.setdefault(key, []).extend(value[lengths[key]:])
                    elif key not in before or value is not before[key]:
                        run.variables[key] = value
            if run.resumable:
                await self._save_checkpoint(run)
        finally:
            run.branches = []

    async def _sleep(self, run: _Run, seconds: float) -> None:
        """Sleep the full duration (bounded by the program deadline); cancellation or stop ends it early."""
        truncated = time.monotonic() + seconds > run.deadline
        end = min(time.monotonic() + seconds, run.deadline)
        while (remaining := end - time.monotonic()) > 0:
            run.wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(run.wake.wait(), remaining)
            if run.halted:
                raise _Halted
        if truncated:
            self._check_boundary(run)

    @staticmethod
    def _check_shared_steps(plan: Plan, lease: Lease) -> None:
        """BHMS-PRG-006: a step that does not require a lease but uses a resource the program's own lease holds runs under
        that lease, so the lease must cover all of that step's resources. Refused before the first step, naming the step:
        at run time the step would be refused by the program's own lease, which reads as a conflict with nobody."""
        held = set(lease.resources)
        for path, action, resources in plan.shared_steps:
            missing = sorted(set(resources) - held)
            if held.intersection(resources) and missing:
                covered = sorted(held.intersection(resources))
                raise BhmsError(
                    "LEASE_CONFLICT", f"program.steps[{path}] ({action}) uses {', '.join(resources)}; the lease you run "
                    f"the program under holds {', '.join(covered)} but not {', '.join(missing)}", field="leaseId",
                    bound=missing, hint=f"acquire one lease that also covers {', '.join(missing)} and run the program "
                    "under it: a step that uses a leased resource must present a lease covering all of its resources "
                    "(BHMS-PRG-006, BHMS-LSE-014)")

    def _step_lease(self, run: _Run, spec: Any) -> str | None:
        """The lease an invoke step presents: the program's lease when the step requires one or when that lease holds
        any resource the step uses (a held lease refuses a request that does not present it, BHMS-LSE-014; admission
        made sure it then covers all of them, BHMS-PRG-006)."""
        if run.lease_id is None or spec.requires_lease:
            return run.lease_id if spec.requires_lease else None
        lease = self.server.leases.get(run.lease_id)
        if lease is not None and set(spec.resources).intersection(lease.resources):
            return run.lease_id
        return None

    @staticmethod
    def _child_deadline(run: _Run, step: Step) -> float:
        deadline = run.deadline
        for name, limit in step.raw.get("maxSampleAgeMs", {}).items():
            saved = run.samples.get(name)
            if saved and saved[0] is run.variables.get(name):
                sample, received = saved
                age = sample.get("ageMs")
                if sample.get("quality") == "valid" and type(age) is int and 0 <= age < limit:
                    expires = received + (limit - age) / 1000
                    if expires > time.monotonic():
                        deadline = min(deadline, expires)
                        continue
            raise _StepFailed(BhmsError(
                "STALE", f"cannot establish a valid {name} sample younger than {limit} ms",
                field=f"{step.path}.maxSampleAgeMs.{name}", bound=limit,
                hint="check earlier acquisitions and obtain a current observation before another attempt",
            ).to_operation_error())
        return deadline

    async def _invoke(self, run: _Run, step: Step, path: str) -> None:
        srv, journal = self.server, self.server.journal
        deadline = self._child_deadline(run, step)
        try:
            arguments = resolve(step.raw["arguments"], run.variables)
        except (KeyError, IndexError, TypeError) as exc:
            raise _StepFailed(BhmsError("INVALID_ARGUMENT", f"step {path}: a reference could not be resolved ({exc})",
                                        field=f"program.steps[{path}].arguments",
                                        hint="check the saved value the step refers to").to_operation_error()) from None
        intent = {"deviceId": step.device.device_id, "action": step.spec.name, "arguments": arguments}
        pin = run.plan.program.get("descriptionDigests", {}).get(step.device.device_id)
        if pin is not None:
            intent["descriptionDigest"] = pin
        requirement = None
        if "require" in step.raw:
            intent["require"] = step.raw["require"]
            requirement = types.Requirement.model_validate(step.raw["require"])
        params = SimpleNamespace(device_id=step.device.device_id, action=step.spec.name, arguments=arguments,
                                 lease_id=self._step_lease(run, step.spec), deadline_ms=None,
                                 require=requirement, description_digest=pin)
        key = derived_key(run.rec.id, path)
        request_digest = intent_digest("actions/invoke", intent)
        deadline_ns = now_ns() + int(max(0.0, deadline - time.monotonic()) * 1e9)
        # The program is durably dispatching before its first child exists, so a crash never leaves a dispatched child
        # under a program that still reads accepted (BHMS-PRG-017, BHMS-OPS-080).
        try:
            child = await srv.executor.admit(run.principal, params, key, "derived", request_digest,
                                             parent_id=run.rec.id, deadline_ns=deadline_ns)
        except BhmsError as exc:
            if (run.root or run).stopped and not exc.may_have_acted:
                raise _Halted from None
            raise _StepFailed(exc.to_operation_error()) from None
        run.child = child
        if run.halted and not child.settled:
            # cancelled or stopped while admit waited for the child's intent to be durable: forward it as cancel would
            srv.executor.cancel(child, run.rec.op["cancel"].get("reason") or "program canceled")
        self._start_step(run, step, path, child)
        while not child.settled:
            remaining = run.deadline - time.monotonic()
            if remaining <= 0 and child.op["cancel"]["state"] == "none":
                srv.executor.cancel(child, "program maxDurationMs exceeded")
                remaining = srv.cancel_grace_ms / 1000
            await journal.wait(child, max(0.01, remaining))
            if not child.settled and run.deadline + srv.cancel_grace_ms / 1000 < time.monotonic():
                break
        if child.state == "completed":
            (run.root or run).child_ids.add(child.id)
            self._record_target(run, step.raw, child.op.get("result"))
            return
        if child.state == "unknown" or not child.settled:
            raise _StepUnknown
        if run.halted and child.state == "canceled":
            raise _Halted
        if time.monotonic() >= run.deadline:
            self._check_boundary(run)
        error = child.op.get("error") or BhmsError("INTERNAL", f"step {path} ended {child.state}",
                                                   may_have_acted=child.dispatched,
                                                   hint="inspect the child operation").to_operation_error()
        raise _StepFailed({**error, "message": f"step {path} ({step.spec.name}): {error['message']}"[:2000]})

    def _prop_lease(self, run: _Run, spec: Any) -> str | None:
        """Pass the program lease to a property read only when the property has ``readEffect == 'transaction'``."""
        if getattr(spec, "read_effect", "none") != "transaction":
            return None
        return self._step_lease(run, spec)

    async def _before_acquisition(self, run: _Run, step: Step) -> None:
        # A transaction can consume a sample without producing a replayable child operation.
        if step.spec.read_effect != "transaction":
            return
        if not run.rec.private.get("transactionRead"):
            self.server.journal.mark_private(run.rec, transactionRead=True)
        if (run.root or run).resumable:
            await self.server.store.meta_set_durable(f"prog-ckpt:{run.rec.id}", "")
            self._check_boundary(run, step)

    async def _sample(self, run: _Run, step: Step, **options: Any) -> dict[str, Any]:
        observation = await self.server.observations.read(
            step.device, step.spec.name, principal=run.principal, lease_id=self._prop_lease(run, step.spec),
            before_acquire=lambda: self._check_boundary(run, step), **options)
        if name := step.raw.get("saveAs"):
            run.samples[name] = (observation, time.monotonic())
        return observation

    async def _read(self, run: _Run, step: Step) -> None:
        raw = step.raw
        # An empty cache can trigger a getter even without an explicit freshness request.
        await self._before_acquisition(run, step)
        timeout = min(raw.get("timeoutMs", 1000) / 1000, max(0.0, run.deadline - time.monotonic()))
        try:
            observation = await asyncio.wait_for(self._sample(
                run, step, max_age_ms=raw.get("maxAgeMs"), fresh=raw.get("fresh"),
                challenge=raw.get("challenge")), timeout)
        except asyncio.TimeoutError:
            raise _StepFailed(BhmsError("DEADLINE_EXCEEDED", f"read of {step.device.device_id}.{step.spec.name} "
                                        "timed out", may_have_acted=True, hint="check the sensor")
                              .to_operation_error()) from None
        except BhmsError as exc:
            raise _StepFailed(exc.to_operation_error()) from None
        if "descriptionDigests" in run.plan.program:
            self._check_boundary(run, step)
        self._record_target(run, raw, observation)

    async def _wait_until(self, run: _Run, step: Step) -> None:
        raw = step.raw
        poll = max(10, raw.get("pollMs", 100)) / 1000
        until = min(time.monotonic() + raw["timeoutMs"] / 1000, run.deadline)
        fresh = step.spec.getter is not None
        if fresh:
            await self._before_acquisition(run, step)
        while True:
            self._check_boundary(run, step)
            remaining = until - time.monotonic()
            if remaining <= 0:
                raise _StepFailed(BhmsError("DEADLINE_EXCEEDED", f"waitUntil on {step.device.device_id}."
                                            f"{step.spec.name} timed out after {raw['timeoutMs']} ms",
                                            may_have_acted=True, hint="the condition never held on a valid "
                                                                      "observation (BHMS-PRG-013)")
                                  .to_operation_error())
            try:
                observation = await asyncio.wait_for(self._sample(run, step, fresh=fresh or None), remaining)
            except (BhmsError, asyncio.TimeoutError):
                observation = None
            if run.halted:
                raise _Halted
            if "descriptionDigests" in run.plan.program:
                self._check_boundary(run, step)
            if time.monotonic() < until and observation is not None and observation["quality"] == "valid" and \
                    evaluate(raw["predicate"], {**run.variables, "observed": observation}):
                self._record_target(run, raw, observation)
                return
            sleep_for = min(poll, max(0.0, until - time.monotonic()))
            if sleep_for <= 0:
                raise _StepFailed(BhmsError("DEADLINE_EXCEEDED", f"waitUntil on {step.device.device_id}."
                                            f"{step.spec.name} timed out after {raw['timeoutMs']} ms",
                                            may_have_acted=True, hint="the condition never held on a valid "
                                                                      "observation (BHMS-PRG-013)")
                                  .to_operation_error())
            run.wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(run.wake.wait(), sleep_for)
            if run.halted:
                raise _Halted

    # ------------------------------------------------------------------ cancel, stop, lease loss

    def _interrupt(self, run: _Run, reason: str) -> None:
        run.halted = True
        run.wake.set()
        if run.child is not None and not run.child.settled:
            self.server.executor.cancel(run.child, reason)
        for branch in run.branches:
            self._interrupt(branch, reason)

    async def cancel(self, rec: OperationRecord, reason: str | None) -> None:
        """``operations/cancel`` on a program: no further steps; the running child is cancelled (BHMS-PRG-014)."""
        journal = self.server.journal
        if rec.terminal:
            return
        if rec.op["cancel"]["state"] in ("none", "refused"):
            journal.set_cancel(rec, "requested", reason=reason)
        run = self._runs.get(rec.id)
        if run is None:
            return
        self._interrupt(run, reason or "program canceled")

    def block_dispatch(self, device_id: str) -> None:
        """Freeze the whole program synchronously, before stop fan-out can yield to the next step."""
        for run in self._runs.values():
            if device_id in run.plan.info["devices"]:
                run.stopped = True
                run.halted = True

    def stopped(self, parent_id: str | None) -> bool:
        run = self._runs.get(parent_id) if parent_id else None
        return run is not None and run.stopped

    def stop_device(self, device_id: str, reason: str) -> bool:
        """Stop every running program with steps on ``device_id``; returns True if the journal could not be written."""
        degraded = False
        for run in list(self._runs.values()):
            if device_id not in run.plan.info["devices"] or run.rec.settled:
                continue
            try:
                self.server.journal.annotate(run.rec, "stop", f"stop of {device_id}: {reason}")
                if run.rec.op["cancel"]["state"] in ("none", "refused"):
                    self.server.journal.set_cancel(run.rec, "requested", reason=f"stop: {reason}")
            except StoreError as exc:
                degraded = True
                self.server.journal_failed(exc)
            run.stopped = True
            self._interrupt(run, f"stop: {reason}")
        return degraded

    def on_lease_end(self, lease: Lease, reason: str) -> None:
        """No new step starts under an ended lease (BHMS-LSE-012): wake runs and parallel branches."""
        for run in self._runs.values():
            if run.lease_id == lease.lease_id:
                run.wake.set()
                for br in getattr(run, "branches", ()):
                    br.wake.set()

    async def close(self) -> None:
        tasks = [run.task for run in self._runs.values() if run.task is not None and not run.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


__all__ = ["Plan", "ProgramRunner", "evaluate", "reference", "resolve"]
