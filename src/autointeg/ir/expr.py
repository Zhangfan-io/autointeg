# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from ..diagnostics import Span


@dataclass
class Expr:
    span: Optional[Span] = field(default=None, compare=False, repr=False, kw_only=True)

    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError


@dataclass
class IntLit(Expr):
    value: int = 0
    width: Optional[int] = None
    signed: bool = False
    base: str = "d"
    raw: str = "0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "int",
            "value": str(self.value),
            "width": self.width,
            "signed": self.signed,
            "base": self.base,
            "raw": self.raw,
        }


@dataclass
class Ident(Expr):
    name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "ident", "name": self.name}


@dataclass
class PathRef(Expr):
    """Dotted endpoint/reference path used by the config DSL."""

    parts: tuple[str, ...] = ()
    root_abs: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "path", "parts": list(self.parts), "root_abs": self.root_abs}


@dataclass
class Index(Expr):
    expr: Optional[Expr] = None
    index: Optional[Expr] = None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "index", "expr": self.expr.to_dict(), "index": self.index.to_dict()}


@dataclass
class Slice(Expr):
    expr: Optional[Expr] = None
    msb: Optional[Expr] = None
    lsb: Optional[Expr] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "slice",
            "expr": self.expr.to_dict(),
            "msb": self.msb.to_dict(),
            "lsb": self.lsb.to_dict(),
        }


@dataclass
class PartSelect(Expr):
    """Indexed part-select: expr[base +: width] or expr[base -: width]."""
    expr: Optional[Expr] = None
    base: Optional[Expr] = None
    width_expr: Optional[Expr] = None
    op: str = "+:"       # "+:" | "-:"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "partselect",
            "expr": self.expr.to_dict(),
            "base": self.base.to_dict(),
            "width": self.width_expr.to_dict(),
            "op": self.op,
        }


@dataclass
class Concat(Expr):
    items: list[Expr] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "concat", "items": [x.to_dict() for x in self.items]}


@dataclass
class Replicate(Expr):
    count: Optional[Expr] = None
    items: list[Expr] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "replicate",
            "count": self.count.to_dict(),
            "items": [x.to_dict() for x in self.items],
        }


@dataclass
class Unary(Expr):
    op: str = ""
    operand: Optional[Expr] = None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "unary", "op": self.op, "operand": self.operand.to_dict()}


@dataclass
class Binary(Expr):
    op: str = ""
    left: Optional[Expr] = None
    right: Optional[Expr] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "binary",
            "op": self.op,
            "left": self.left.to_dict(),
            "right": self.right.to_dict(),
        }


@dataclass
class Ternary(Expr):
    cond: Optional[Expr] = None
    then_expr: Optional[Expr] = None
    else_expr: Optional[Expr] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "ternary",
            "cond": self.cond.to_dict(),
            "then": self.then_expr.to_dict(),
            "else": self.else_expr.to_dict(),
        }


@dataclass
class Paren(Expr):
    expr: Optional[Expr] = None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "paren", "expr": self.expr.to_dict()}


@dataclass
class UnsupportedExpr(Expr):
    raw: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "unsupported", "raw": self.raw, "reason": self.reason}


def expr_from_dict(d: dict[str, Any]) -> Expr:
    k = d.get("kind")
    if k == "int":
        return IntLit(
            value=int(d["value"]),
            width=d.get("width"),
            signed=bool(d.get("signed", False)),
            base=d.get("base", "d"),
            raw=d.get("raw", "0"),
        )
    if k == "ident":
        return Ident(name=d["name"])
    if k == "path":
        return PathRef(parts=tuple(d["parts"]), root_abs=bool(d.get("root_abs", False)))
    if k == "index":
        return Index(expr=expr_from_dict(d["expr"]), index=expr_from_dict(d["index"]))
    if k == "slice":
        return Slice(expr=expr_from_dict(d["expr"]), msb=expr_from_dict(d["msb"]), lsb=expr_from_dict(d["lsb"]))
    if k == "partselect":
        return PartSelect(expr=expr_from_dict(d["expr"]), base=expr_from_dict(d["base"]),
                          width_expr=expr_from_dict(d["width"]), op=d.get("op", "+:"))
    if k == "concat":
        return Concat(items=[expr_from_dict(x) for x in d["items"]])
    if k == "replicate":
        return Replicate(count=expr_from_dict(d["count"]), items=[expr_from_dict(x) for x in d["items"]])
    if k == "unary":
        return Unary(op=d["op"], operand=expr_from_dict(d["operand"]))
    if k == "binary":
        return Binary(op=d["op"], left=expr_from_dict(d["left"]), right=expr_from_dict(d["right"]))
    if k == "ternary":
        return Ternary(cond=expr_from_dict(d["cond"]), then_expr=expr_from_dict(d["then"]), else_expr=expr_from_dict(d["else"]))
    if k == "paren":
        return Paren(expr=expr_from_dict(d["expr"]))
    if k == "unsupported":
        return UnsupportedExpr(raw=d.get("raw", ""), reason=d.get("reason", ""))
    raise ValueError(f"unknown expr kind: {k!r}")


# ---------------------------------------------------------------------------
# Literal parsing / rendering
# ---------------------------------------------------------------------------

def parse_verilog_literal(raw: str) -> IntLit:
    """Parse a Verilog integer literal token (possibly with size and base)."""
    s = raw.replace("_", "").strip()
    if "'" not in s:
        try:
            return IntLit(value=int(s), width=None, signed=False, base="d", raw=raw)
        except ValueError:
            raise ValueError(f"invalid integer literal: {raw!r}")
    size_part, rest = s.split("'", 1)
    if rest.startswith("s"):
        signed = True
        rest = rest[1:]
    else:
        signed = False
    if not rest:
        raise ValueError(f"invalid literal: {raw!r}")
    base_ch = rest[0].lower()
    digits = rest[1:]
    width: Optional[int] = int(size_part) if size_part else None
    if base_ch == "d":
        base = "d"; radix = 10
    elif base_ch == "h":
        base = "h"; radix = 16
    elif base_ch == "b":
        base = "b"; radix = 2
    elif base_ch == "o":
        base = "o"; radix = 8
    else:
        raise ValueError(f"invalid literal base: {raw!r}")
    if digits == "":
        value = 0
        if width is not None and base_ch in ("b", "h", "o") and digits == "":
            value = 0
    elif any(c in digits.lower() for c in "xz?"):
        raise ValueError(f"x/z literal not supported as constant: {raw!r}")
    else:
        value = int(digits, radix)
    return IntLit(value=value, width=width, signed=signed, base=base, raw=raw)


def render_lit(n: IntLit) -> str:
    if n.raw:
        return n.raw
    return str(n.value)


# ---------------------------------------------------------------------------
# Precedence / rendering
# ---------------------------------------------------------------------------

# Verilog unary reduction operators. ``~^`` and ``^~`` are synonyms.
UNARY_REDUCTION_OPS = ("&", "~&", "|", "~|", "^", "~^", "^~")

# Binary bitwise operators supported as structural (non-constant) expressions.
BITWISE_BINARY_OPS = ("&", "|", "^", "~^", "^~")


def is_unary_reduction(op: str) -> bool:
    return op in UNARY_REDUCTION_OPS


def unary_reduction_spec(op: str) -> tuple[str, bool]:
    """Return ``(fold_op, invert)`` for a Verilog unary reduction (or ``!``).

    ``fold_op`` is one of ``"&"``, ``"|"``, ``"^"``; ``invert`` inverts the
    single-bit folded result.
    """
    if op == "&":
        return "&", False
    if op == "~&":
        return "&", True
    if op == "|":
        return "|", False
    if op == "~|":
        return "|", True
    if op == "^":
        return "^", False
    if op in ("~^", "^~"):
        return "^", True
    if op == "!":
        # logical NOT is a reduction NOR across all operand bits
        return "|", True
    raise ValueError(f"unsupported unary reduction operator: {op!r}")


# Larger binds tighter.
BINARY_PREC = {
    "**": 14,
    "*": 12, "/": 12, "%": 12,
    "+": 11, "-": 11,
    "<<": 10, ">>": 10, "<<<": 10, ">>>": 10,
    "<": 9, "<=": 9, ">": 9, ">=": 9,
    "==": 8, "!=": 8, "===": 8, "!==": 8,
    "&": 7,
    "^": 6, "~^": 6, "^~": 6,
    "|": 5,
    "&&": 4,
    "||": 3,
}
TERNARY_PREC = 2
UNARY_PREC = 15


def render_expr(e: Expr, parent_prec: int = 0) -> str:
    if isinstance(e, IntLit):
        return render_lit(e)
    if isinstance(e, Ident):
        return e.name
    if isinstance(e, PathRef):
        s = ".".join(e.parts)
        return ("/" + s) if e.root_abs else s
    if isinstance(e, Paren):
        return f"({render_expr(e.expr, 0)})"
    if isinstance(e, Index):
        return f"{render_expr(e.expr, 16)}[{render_expr(e.index, 0)}]"
    if isinstance(e, Slice):
        return f"{render_expr(e.expr, 16)}[{render_expr(e.msb, 0)}:{render_expr(e.lsb, 0)}]"
    if isinstance(e, PartSelect):
        return f"{render_expr(e.expr, 16)}[{render_expr(e.base, 0)} {e.op} {render_expr(e.width_expr, 0)}]"
    if isinstance(e, Concat):
        return "{" + ", ".join(render_expr(x, 0) for x in e.items) + "}"
    if isinstance(e, Replicate):
        return "{" + render_expr(e.count, 0) + "{" + ", ".join(render_expr(x, 0) for x in e.items) + "}}"
    if isinstance(e, Unary):
        s = f"{e.op}{render_expr(e.operand, UNARY_PREC)}"
        return f"({s})" if UNARY_PREC < parent_prec else s
    if isinstance(e, Binary):
        p = BINARY_PREC.get(e.op, 0)
        ls = render_expr(e.left, p)
        rs = render_expr(e.right, p + 1)
        s = f"{ls} {e.op} {rs}"
        return f"({s})" if p < parent_prec else s
    if isinstance(e, Ternary):
        s = f"{render_expr(e.cond, TERNARY_PREC + 1)} ? {render_expr(e.then_expr, TERNARY_PREC)} : {render_expr(e.else_expr, TERNARY_PREC)}"
        return f"({s})" if TERNARY_PREC < parent_prec else s
    if isinstance(e, UnsupportedExpr):
        return e.raw
    raise TypeError(f"cannot render expr {e!r}")


# ---------------------------------------------------------------------------
# Traversal helpers
# ---------------------------------------------------------------------------

def iter_children(e: Expr) -> Iterable[Expr]:
    if isinstance(e, (Index,)):
        yield e.expr; yield e.index
    elif isinstance(e, Slice):
        yield e.expr; yield e.msb; yield e.lsb
    elif isinstance(e, PartSelect):
        yield e.expr; yield e.base; yield e.width_expr
    elif isinstance(e, Concat):
        yield from e.items
    elif isinstance(e, Replicate):
        yield e.count
        yield from e.items
    elif isinstance(e, Unary):
        yield e.operand
    elif isinstance(e, Binary):
        yield e.left; yield e.right
    elif isinstance(e, Ternary):
        yield e.cond; yield e.then_expr; yield e.else_expr
    elif isinstance(e, Paren):
        yield e.expr


def walk(e: Expr) -> Iterable[Expr]:
    yield e
    for c in iter_children(e):
        yield from walk(c)


def collect_refs(e: Expr) -> list[Expr]:
    """Return all Ident/PathRef leaf references in source order (duplicates kept)."""
    out: list[Expr] = []
    for n in walk(e):
        if isinstance(n, (Ident, PathRef)):
            out.append(n)
    return out


def transform(e: Expr, fn: Callable[[Expr], Expr]) -> Expr:
    """Bottom-up structural transform."""
    cls = type(e)
    if isinstance(e, Index):
        e = Index(expr=transform(e.expr, fn), index=transform(e.index, fn), span=e.span)
    elif isinstance(e, Slice):
        e = Slice(expr=transform(e.expr, fn), msb=transform(e.msb, fn), lsb=transform(e.lsb, fn), span=e.span)
    elif isinstance(e, PartSelect):
        e = PartSelect(expr=transform(e.expr, fn), base=transform(e.base, fn), width_expr=transform(e.width_expr, fn), op=e.op, span=e.span)
    elif isinstance(e, Concat):
        e = Concat(items=[transform(x, fn) for x in e.items], span=e.span)
    elif isinstance(e, Replicate):
        e = Replicate(count=transform(e.count, fn), items=[transform(x, fn) for x in e.items], span=e.span)
    elif isinstance(e, Unary):
        e = Unary(op=e.op, operand=transform(e.operand, fn), span=e.span)
    elif isinstance(e, Binary):
        e = Binary(op=e.op, left=transform(e.left, fn), right=transform(e.right, fn), span=e.span)
    elif isinstance(e, Ternary):
        e = Ternary(cond=transform(e.cond, fn), then_expr=transform(e.then_expr, fn), else_expr=transform(e.else_expr, fn), span=e.span)
    elif isinstance(e, Paren):
        e = Paren(expr=transform(e.expr, fn), span=e.span)
    return fn(e)


# ---------------------------------------------------------------------------
# Constant evaluation
# ---------------------------------------------------------------------------

class ConstEvalError(Exception):
    pass


def _mask(v: int, width: Optional[int]) -> int:
    if width is None or width <= 0:
        return v
    return v & ((1 << width) - 1)


def _signed(v: int, signed: bool, width: Optional[int]) -> int:
    if not signed or not width:
        return v
    v &= (1 << width) - 1
    if v & (1 << (width - 1)):
        return v - (1 << width)
    return v


def eval_const(e: Expr, env: dict[str, int]) -> int:
    """Evaluate a constant integer expression. Raises ConstEvalError."""
    if isinstance(e, Paren):
        return eval_const(e.expr, env)
    if isinstance(e, IntLit):
        if e.width is not None and e.value >= 0:
            # preserve integer numeric value; Verilog truncation matters for -1 etc.
            return e.value
        return e.value
    if isinstance(e, Ident):
        if e.name in env:
            return env[e.name]
        raise ConstEvalError(f"unknown constant '{e.name}'")
    if isinstance(e, Unary):
        v = eval_const(e.operand, env)
        if e.op == "+":
            return v
        if e.op == "-":
            return -v
        if e.op == "~":
            # width-aware inversion if literal width known
            w = const_width(e.operand, env)
            if w is not None:
                return (~v) & ((1 << w) - 1)
            return ~v
        if e.op == "!":
            return int(not v)
        if e.op in UNARY_REDUCTION_OPS:
            w = const_width(e.operand, env)
            if w is None or w <= 0:
                w = max(1, v.bit_length())
            v &= (1 << w) - 1
            if e.op in ("&", "~&"):
                r = int(v == (1 << w) - 1)
                return 1 - r if e.op == "~&" else r
            if e.op in ("|", "~|"):
                r = int(v != 0)
                return 1 - r if e.op == "~|" else r
            r = v.bit_count() & 1
            return 1 - r if e.op in ("~^", "^~") else r
        raise ConstEvalError(f"unsupported unary operator '{e.op}'")
    if isinstance(e, Binary):
        op = e.op
        if op == "&&":
            return int(bool(eval_const(e.left, env)) and bool(eval_const(e.right, env)))
        if op == "||":
            return int(bool(eval_const(e.left, env)) or bool(eval_const(e.right, env)))
        a = eval_const(e.left, env)
        b = eval_const(e.right, env)
        if op == "+":
            r = a + b
        elif op == "-":
            r = a - b
        elif op == "*":
            r = a * b
        elif op == "/":
            if b == 0:
                raise ConstEvalError("division by zero")
            # Verilog integer division truncates toward zero
            r = int(a / b)
        elif op == "%":
            if b == 0:
                raise ConstEvalError("modulo by zero")
            r = a - int(a / b) * b
        elif op == "**":
            if b < 0:
                raise ConstEvalError("negative exponent")
            r = a ** b
        elif op == "<<":
            r = a << b
        elif op == ">>":
            r = a >> b
        elif op in ("<<<",):
            r = a << b
        elif op in (">>>",):
            r = a >> b
        elif op == "&":
            r = a & b
        elif op == "|":
            r = a | b
        elif op == "^":
            r = a ^ b
        elif op in ("~^", "^~"):
            r = ~(a ^ b)
        elif op == "<":
            r = int(a < b)
        elif op == "<=":
            r = int(a <= b)
        elif op == ">":
            r = int(a > b)
        elif op == ">=":
            r = int(a >= b)
        elif op in ("==", "==="):
            r = int(a == b)
        elif op in ("!=", "!=="):
            r = int(a != b)
        else:
            raise ConstEvalError(f"unsupported binary operator '{op}'")
        # width-mask bitwise results if both literals have widths
        if op in ("&", "|", "^", "~^", "^~", "~"):
            wl = const_width(e.left, env)
            wr = const_width(e.right, env)
            w = max([x for x in (wl, wr) if x is not None], default=None)
            r = _mask(r, w)
        return r
    if isinstance(e, Ternary):
        c = eval_const(e.cond, env)
        return eval_const(e.then_expr if c else e.else_expr, env)
    if isinstance(e, Index):
        base = eval_const(e.expr, env)
        idx = eval_const(e.index, env)
        return (base >> idx) & 1
    if isinstance(e, Slice):
        base = eval_const(e.expr, env)
        msb = eval_const(e.msb, env)
        lsb = eval_const(e.lsb, env)
        if lsb < 0 or msb < lsb:
            raise ConstEvalError("invalid slice bounds")
        return (base >> lsb) & ((1 << (msb - lsb + 1)) - 1)
    if isinstance(e, PartSelect):
        base = eval_const(e.expr, env)
        idx = eval_const(e.base, env)
        w = eval_const(e.width_expr, env)
        if w <= 0:
            raise ConstEvalError("invalid part-select width")
        lo = idx if e.op == "+:" else idx - w + 1
        if lo < 0:
            raise ConstEvalError("negative part-select index")
        return (base >> lo) & ((1 << w) - 1)
    raise ConstEvalError(f"expression is not constant: {type(e).__name__}")


def const_width(e: Expr, env: dict[str, int]) -> Optional[int]:
    """Best-effort self-determined width for constant expressions (for masking)."""
    if isinstance(e, Paren):
        return const_width(e.expr, env)
    if isinstance(e, IntLit):
        return e.width
    if isinstance(e, Ident):
        return None
    if isinstance(e, Unary):
        if e.op == "!" or e.op in UNARY_REDUCTION_OPS:
            return 1
        return const_width(e.operand, env)
    if isinstance(e, Binary):
        if e.op in ("<", "<=", ">", ">=", "==", "!=", "===", "!==", "&&", "||"):
            return 1
        if e.op in ("<<", ">>", "<<<", ">>>"):
            return const_width(e.left, env)
        wl = const_width(e.left, env); wr = const_width(e.right, env)
        if wl is None: return wr
        if wr is None: return wl
        return max(wl, wr)
    if isinstance(e, Ternary):
        wl = const_width(e.then_expr, env); wr = const_width(e.else_expr, env)
        if wl is None: return wr
        if wr is None: return wl
        return max(wl, wr)
    if isinstance(e, Index):
        return 1
    if isinstance(e, Slice):
        try:
            return eval_const(e.msb, env) - eval_const(e.lsb, env) + 1
        except ConstEvalError:
            return None
    if isinstance(e, PartSelect):
        try:
            return eval_const(e.width_expr, env)
        except ConstEvalError:
            return None
    if isinstance(e, Concat):
        total = 0
        for it in e.items:
            w = const_width(it, env)
            if w is None:
                return None
            total += w
        return total
    if isinstance(e, Replicate):
        try:
            n = eval_const(e.count, env)
        except ConstEvalError:
            return None
        inner = const_width(Concat(items=e.items), env)
        return None if inner is None else n * inner
    return None
