"""Portable cross-SDK BHMS v0.3/v0.4 ``let.expr`` expression evaluator.

Provides a single deterministic, side-effect-free, lazy short-circuiting micro-grammar
shared identically by Python and TypeScript SDKs:
- Supports JS-style ``&& || ! c ? a : b`` and Python-style ``and or not a if c else b``
- Preserves UTF-8 characters (e.g. ``"50 µL at 25 °C"``) without Latin-1 corruption
- Evaluates Python-style chained comparisons (``0 < x < 10``)
- Enforces strict CPU/RAM DoS ceilings (string/list size, exponent/bit-length, node budget)
"""

from __future__ import annotations

import math
import re
from typing import Any

from bhms.protocol.errors import BhmsError

_MAX_EXPR_LEN = 1024
_MAX_NODES = 128
_MAX_SEQ_BYTES = 65_536
_MAX_EXPONENT = 64
_MAX_INT_BITS = 1024

_TOKEN_RE = re.compile(
    r"""
    \s*(?:
      (?P<FLOAT>\d+\.\d+(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+)
    | (?P<INT>\d+)
    | (?P<STR>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
    | (?P<OP>==|!=|<=|>=|&&|\|\||\*\*|//|[+\-*/%<>()?:.,!\[\]])
    | (?P<IDENT>[A-Za-z_][A-Za-z0-9_]*)
    )
    """,
    re.VERBOSE,
)

_ESCAPES: dict[str, str] = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "\\": "\\",
    '"': '"',
    "'": "'",
    "b": "\b",
    "f": "\f",
}


def _unescape_string(raw: str) -> str:
    """Decode string literal escape sequences without corrupting UTF-8 codepoints."""
    inner = raw[1:-1]
    if "\\" not in inner:
        return inner
    out: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            raise BhmsError("INVALID_ARGUMENT", "unterminated escape sequence in string literal", field="expr")
        esc = inner[i]
        if esc in _ESCAPES:
            out.append(_ESCAPES[esc])
            i += 1
        elif esc == "u" and i + 4 < n:
            hex_s = inner[i + 1 : i + 5]
            try:
                out.append(chr(int(hex_s, 16)))
            except ValueError:
                raise BhmsError("INVALID_ARGUMENT", f"invalid unicode escape \\u{hex_s}", field="expr") from None
            i += 5
        elif esc == "x" and i + 2 < n:
            hex_s = inner[i + 1 : i + 3]
            try:
                out.append(chr(int(hex_s, 16)))
            except ValueError:
                raise BhmsError("INVALID_ARGUMENT", f"invalid hex escape \\x{hex_s}", field="expr") from None
            i += 3
        else:
            out.append(esc)
            i += 1
    return "".join(out)


def _check_finite(val: Any) -> Any:
    if isinstance(val, complex):
        raise BhmsError("OUT_OF_RANGE", "expression produced a complex number", field="expr")
    if isinstance(val, float) and not math.isfinite(val):
        raise BhmsError("OUT_OF_RANGE", "expression produced a non-finite number", field="expr")
    if isinstance(val, int) and not isinstance(val, bool) and val.bit_length() > _MAX_INT_BITS:
        raise BhmsError("OUT_OF_RANGE", "integer magnitude exceeds safe bound", field="expr")
    if isinstance(val, (str, list)) and len(val) > _MAX_SEQ_BYTES:
        raise BhmsError("OUT_OF_RANGE", f"sequence length exceeds {_MAX_SEQ_BYTES}", field="expr")
    return val


def _safe_mul(left: Any, right: Any) -> Any:
    if isinstance(left, (str, list)) and isinstance(right, int):
        if right > 0 and len(left) * right > _MAX_SEQ_BYTES:
            raise BhmsError("OUT_OF_RANGE", f"sequence repetition exceeds {_MAX_SEQ_BYTES}", field="expr")
    elif isinstance(right, (str, list)) and isinstance(left, int):
        if left > 0 and len(right) * left > _MAX_SEQ_BYTES:
            raise BhmsError("OUT_OF_RANGE", f"sequence repetition exceeds {_MAX_SEQ_BYTES}", field="expr")
    return _check_finite(left * right)


def _safe_add(left: Any, right: Any) -> Any:
    if isinstance(left, (str, list)) and isinstance(right, (str, list)):
        if len(left) + len(right) > _MAX_SEQ_BYTES:
            raise BhmsError("OUT_OF_RANGE", f"concatenated sequence exceeds {_MAX_SEQ_BYTES}", field="expr")
    return _check_finite(left + right)


def _safe_pow(base: Any, exp: Any) -> Any:
    if not isinstance(base, (int, float)) or isinstance(base, bool) or not isinstance(exp, (int, float)) or isinstance(exp, bool):
        raise BhmsError("INVALID_ARGUMENT", "exponentiation requires numeric operands", field="expr")
    if abs(exp) > _MAX_EXPONENT:
        raise BhmsError("OUT_OF_RANGE", f"exponent exceeds safe bound ({_MAX_EXPONENT})", field="expr")
    if isinstance(base, int) and isinstance(exp, int) and exp > 0 and abs(base) > 1:
        if base.bit_length() * exp > _MAX_INT_BITS:
            raise BhmsError("OUT_OF_RANGE", "exponentiation exceeds safe integer bound", field="expr")
    try:
        res = base ** exp
    except (OverflowError, ZeroDivisionError, ValueError) as exc:
        raise BhmsError("OUT_OF_RANGE", f"exponentiation error: {exc}", field="expr") from None
    return _check_finite(res)


_BUILTINS: dict[str, Any] = {
    "abs": lambda x: _check_finite(abs(x)),
    "min": lambda *xs: min(xs),
    "max": lambda *xs: max(xs),
    "round": lambda x, n=0: _check_finite(round(x, int(n)) if n else round(x)),
    "floor": lambda x: math.floor(x),
    "ceil": lambda x: math.ceil(x),
    "sqrt": lambda x: _check_finite(math.sqrt(x)),
    "clamp": lambda x, lo, hi: max(lo, min(hi, x)),
    "len": lambda x: len(x),
    "int": lambda x: _check_finite(int(x)),
    "float": lambda x: _check_finite(float(x)),
    "str": lambda x: str(x),
    "bool": lambda x: bool(x),
}


def _tokenize(src: str) -> list[tuple[str, str]]:
    if not isinstance(src, str) or not src.strip():
        raise BhmsError("INVALID_ARGUMENT", "expression must be a non-empty string", field="expr")
    if len(src) > _MAX_EXPR_LEN:
        raise BhmsError("OUT_OF_RANGE", f"expression exceeds {_MAX_EXPR_LEN} characters", field="expr")
    tokens: list[tuple[str, str]] = []
    pos = 0
    n = len(src)
    while pos < n:
        if src[pos].isspace():
            pos += 1
            continue
        m = _TOKEN_RE.match(src, pos)
        if not m:
            raise BhmsError("INVALID_ARGUMENT", f"unexpected token near {src[pos:pos + 16]!r}", field="expr")
        kind = m.lastgroup or ""
        val = m.group(kind)
        tokens.append((kind, val))
        pos = m.end()
    tokens.append(("EOF", ""))
    return tokens


class _Parser:
    """Recursive-descent parser producing a compact AST so short-circuit operators stay lazy."""

    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.nodes = 0

    def _tick(self) -> None:
        self.nodes += 1
        if self.nodes > _MAX_NODES:
            raise BhmsError("OUT_OF_RANGE", "expression complexity limit exceeded", field="expr")

    def _peek(self) -> tuple[str, str]:
        return self.tokens[self.pos]

    def _next(self) -> tuple[str, str]:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _match(self, kind: str, val: str | None = None) -> bool:
        k, v = self._peek()
        if k == kind and (val is None or v == val):
            self.pos += 1
            return True
        return False

    def parse(self) -> tuple[Any, ...]:
        ast = self._ternary()
        if self._peek()[0] != "EOF":
            raise BhmsError("INVALID_ARGUMENT", f"unexpected trailing token {self._peek()[1]!r}", field="expr")
        return ast

    def _ternary(self) -> tuple[Any, ...]:
        val = self._or()
        if self._match("OP", "?"):
            self._tick()
            a = self._ternary()
            if not self._match("OP", ":"):
                raise BhmsError("INVALID_ARGUMENT", "expected ':' in ternary expression", field="expr")
            b = self._ternary()
            return ("TERNARY", val, a, b)
        if self._match("IDENT", "if"):
            self._tick()
            cond = self._or()
            if not self._match("IDENT", "else"):
                raise BhmsError("INVALID_ARGUMENT", "expected 'else' in conditional expression", field="expr")
            alt = self._ternary()
            return ("TERNARY", cond, val, alt)
        return val

    def _or(self) -> tuple[Any, ...]:
        left = self._and()
        while self._match("OP", "||") or self._match("IDENT", "or"):
            self._tick()
            right = self._and()
            left = ("OR", left, right)
        return left

    def _and(self) -> tuple[Any, ...]:
        left = self._not()
        while self._match("OP", "&&") or self._match("IDENT", "and"):
            self._tick()
            right = self._not()
            left = ("AND", left, right)
        return left

    def _not(self) -> tuple[Any, ...]:
        if self._match("OP", "!") or self._match("IDENT", "not"):
            self._tick()
            return ("NOT", self._not())
        return self._cmp()

    def _cmp(self) -> tuple[Any, ...]:
        first = self._add()
        ops: list[str] = []
        operands: list[tuple[Any, ...]] = [first]
        while True:
            k, v = self._peek()
            if k == "OP" and v in ("==", "!=", "<", "<=", ">", ">="):
                self._next()
                self._tick()
                ops.append(v)
                operands.append(self._add())
            elif k == "IDENT" and v == "in":
                self._next()
                self._tick()
                ops.append("in")
                operands.append(self._add())
            elif k == "IDENT" and v == "not" and self.pos + 1 < len(self.tokens) and self.tokens[self.pos + 1] == ("IDENT", "in"):
                self._next()
                self._next()
                self._tick()
                ops.append("not in")
                operands.append(self._add())
            else:
                break
        if not ops:
            return first
        return ("CMP", ops, operands)

    def _add(self) -> tuple[Any, ...]:
        left = self._mul()
        while True:
            if self._match("OP", "+"):
                self._tick()
                left = ("BIN", "+", left, self._mul())
            elif self._match("OP", "-"):
                self._tick()
                left = ("BIN", "-", left, self._mul())
            else:
                break
        return left

    def _mul(self) -> tuple[Any, ...]:
        left = self._pow()
        while True:
            if self._match("OP", "*"):
                self._tick()
                left = ("BIN", "*", left, self._pow())
            elif self._match("OP", "/"):
                self._tick()
                left = ("BIN", "/", left, self._pow())
            elif self._match("OP", "//"):
                self._tick()
                left = ("BIN", "//", left, self._pow())
            elif self._match("OP", "%"):
                self._tick()
                left = ("BIN", "%", left, self._pow())
            else:
                break
        return left

    def _pow(self) -> tuple[Any, ...]:
        base = self._unary()
        if self._match("OP", "**"):
            self._tick()
            return ("POW", base, self._pow())
        return base

    def _unary(self) -> tuple[Any, ...]:
        if self._match("OP", "-"):
            self._tick()
            return ("UNARY", "-", self._unary())
        if self._match("OP", "+"):
            self._tick()
            return ("UNARY", "+", self._unary())
        return self._postfix()

    def _postfix(self) -> tuple[Any, ...]:
        node = self._primary()
        while True:
            if self._match("OP", "."):
                self._tick()
                k, attr = self._next()
                if k != "IDENT" or attr.startswith("_"):
                    raise BhmsError("INVALID_ARGUMENT", f"illegal attribute access {attr!r}", field="expr")
                node = ("ATTR", node, attr)
            elif self._match("OP", "["):
                self._tick()
                idx = self._ternary()
                if not self._match("OP", "]"):
                    raise BhmsError("INVALID_ARGUMENT", "expected ']'", field="expr")
                node = ("INDEX", node, idx)
            else:
                break
        return node

    def _primary(self) -> tuple[Any, ...]:
        self._tick()
        k, v = self._next()
        if k == "INT":
            return ("LIT", int(v))
        if k == "FLOAT":
            return ("LIT", float(v))
        if k == "STR":
            return ("LIT", _unescape_string(v))
        if k == "OP" and v == "(":
            inner = self._ternary()
            if not self._match("OP", ")"):
                raise BhmsError("INVALID_ARGUMENT", "missing closing ')'", field="expr")
            return inner
        if k == "OP" and v == "[":
            items: list[tuple[Any, ...]] = []
            if not self._match("OP", "]"):
                while True:
                    items.append(self._ternary())
                    if self._match("OP", "]"):
                        break
                    if not self._match("OP", ","):
                        raise BhmsError("INVALID_ARGUMENT", "expected ',' or ']'", field="expr")
            return ("LIST", items)
        if k == "IDENT":
            if v in ("true", "True"):
                return ("LIT", True)
            if v in ("false", "False"):
                return ("LIT", False)
            if v in ("null", "None"):
                return ("LIT", None)
            if self._match("OP", "("):
                if v not in _BUILTINS:
                    raise BhmsError("INVALID_ARGUMENT", f"unsupported function {v!r} in expression", field="expr")
                args: list[tuple[Any, ...]] = []
                if not self._match("OP", ")"):
                    while True:
                        args.append(self._ternary())
                        if self._match("OP", ")"):
                            break
                        if not self._match("OP", ","):
                            raise BhmsError("INVALID_ARGUMENT", "expected ',' or ')' in call", field="expr")
                return ("CALL", v, args)
            return ("VAR", v)
        raise BhmsError("INVALID_ARGUMENT", f"unexpected token {v!r}", field="expr")


def _compare_one(op: str, left: Any, right: Any) -> bool:
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    if op == "<":
        return bool(left < right)
    if op == "<=":
        return bool(left <= right)
    if op == ">":
        return bool(left > right)
    if op == ">=":
        return bool(left >= right)
    if op == "in":
        return bool(left in right)
    if op == "not in":
        return bool(left not in right)
    raise BhmsError("INVALID_ARGUMENT", f"unknown operator {op!r}", field="expr")


def _eval_ast(node: tuple[Any, ...], env: dict[str, Any]) -> Any:
    tag = node[0]
    if tag == "LIT":
        return node[1]
    if tag == "VAR":
        name = node[1]
        if name not in env:
            raise BhmsError("INVALID_ARGUMENT", f"unknown variable {name!r} in expression", field="expr")
        return env[name]
    if tag == "LIST":
        return [_eval_ast(item, env) for item in node[1]]
    if tag == "TERNARY":
        return _eval_ast(node[2], env) if bool(_eval_ast(node[1], env)) else _eval_ast(node[3], env)
    if tag == "OR":
        return True if bool(_eval_ast(node[1], env)) else bool(_eval_ast(node[2], env))
    if tag == "AND":
        return False if not bool(_eval_ast(node[1], env)) else bool(_eval_ast(node[2], env))
    if tag == "NOT":
        return not bool(_eval_ast(node[1], env))
    if tag == "CMP":
        ops, operands = node[1], node[2]
        prev = _eval_ast(operands[0], env)
        for op, rhs_node in zip(ops, operands[1:]):
            cur = _eval_ast(rhs_node, env)
            try:
                ok = _compare_one(op, prev, cur)
            except TypeError as exc:
                raise BhmsError("INVALID_ARGUMENT", f"invalid comparison {op!r}: {exc}", field="expr") from None
            if not ok:
                return False
            prev = cur
        return True
    if tag == "BIN":
        op, lhs, rhs = node[1], _eval_ast(node[2], env), _eval_ast(node[3], env)
        try:
            if op == "+":
                return _safe_add(lhs, rhs)
            if op == "-":
                return _check_finite(lhs - rhs)
            if op == "*":
                return _safe_mul(lhs, rhs)
            if op == "/":
                if rhs == 0:
                    raise BhmsError("INVALID_ARGUMENT", "division by zero in expression", field="expr")
                return _check_finite(lhs / rhs)
            if op == "//":
                if rhs == 0:
                    raise BhmsError("INVALID_ARGUMENT", "division by zero in expression", field="expr")
                return _check_finite(lhs // rhs)
            if op == "%":
                if rhs == 0:
                    raise BhmsError("INVALID_ARGUMENT", "modulo by zero in expression", field="expr")
                return _check_finite(lhs % rhs)
        except BhmsError:
            raise
        except (TypeError, OverflowError, ValueError) as exc:
            raise BhmsError("INVALID_ARGUMENT", f"expression arithmetic error: {exc}", field="expr") from None
    if tag == "POW":
        return _safe_pow(_eval_ast(node[1], env), _eval_ast(node[2], env))
    if tag == "UNARY":
        val = _eval_ast(node[2], env)
        try:
            return _check_finite(-val if node[1] == "-" else +val)
        except TypeError as exc:
            raise BhmsError("INVALID_ARGUMENT", f"invalid unary operand: {exc}", field="expr") from None
    if tag == "ATTR":
        val = _eval_ast(node[1], env)
        attr = node[2]
        if isinstance(val, dict) and attr in val:
            return val[attr]
        raise BhmsError("INVALID_ARGUMENT", f"missing member {attr!r}", field="expr")
    if tag == "INDEX":
        val = _eval_ast(node[1], env)
        idx = _eval_ast(node[2], env)
        try:
            return val[idx]
        except Exception as exc:
            raise BhmsError("INVALID_ARGUMENT", f"index error: {exc}", field="expr") from None
    if tag == "CALL":
        fn = _BUILTINS[node[1]]
        args = [_eval_ast(a, env) for a in node[2]]
        try:
            return _check_finite(fn(*args))
        except BhmsError:
            raise
        except Exception as exc:
            raise BhmsError("INVALID_ARGUMENT", f"error calling {node[1]}(): {exc}", field="expr") from None
    raise BhmsError("INVALID_ARGUMENT", f"unknown AST node {tag!r}", field="expr")


def eval_portable_expr(expr: str, variables: dict[str, Any]) -> Any:
    """Evaluate a BHMS portable ``let.expr`` expression deterministically against ``variables``."""
    tokens = _tokenize(expr)
    ast = _Parser(tokens).parse()
    return _check_finite(_eval_ast(ast, variables))


__all__ = ["eval_portable_expr"]
