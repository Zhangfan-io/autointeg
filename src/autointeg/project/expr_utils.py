# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Expression/range helpers for path-cfg validation and top-boundary inference."""
from __future__ import annotations

from typing import Optional

from ..diagnostics import DiagSink, Span
from ..ir import expr as E


def literal_range(msb: int, lsb: int) -> Optional[tuple[E.Expr, E.Expr]]:
    if msb == 0 and lsb == 0:
        return None
    return (E.IntLit(value=msb, width=32, base="d", raw=str(msb)),
            E.IntLit(value=lsb, width=32, base="d", raw=str(lsb)))

def _unwrap_paren(e: E.Expr) -> E.Expr:
    while isinstance(e, E.Paren):
        e = e.expr
    return e

def _base_ref(e: Optional[E.Expr]) -> Optional[E.PathRef]:
    if e is None:
        return None
    e = _unwrap_paren(e)
    while isinstance(e, (E.Index, E.Slice, E.PartSelect)):
        e = _unwrap_paren(e.expr)
    return e if isinstance(e, E.PathRef) else None

def _prefix_lvalue(e: E.Expr, prefix: tuple[str, ...]) -> E.Expr:
    """Prefix the base path of a local LHS while keeping its selects intact."""
    if isinstance(e, E.Paren):
        return E.Paren(expr=_prefix_lvalue(e.expr, prefix), span=e.span)
    if isinstance(e, E.Index):
        return E.Index(expr=_prefix_lvalue(e.expr, prefix), index=e.index, span=e.span)
    if isinstance(e, E.Slice):
        return E.Slice(expr=_prefix_lvalue(e.expr, prefix), msb=e.msb, lsb=e.lsb, span=e.span)
    if isinstance(e, E.PartSelect):
        return E.PartSelect(expr=_prefix_lvalue(e.expr, prefix), base=e.base,
                            width_expr=e.width_expr, op=e.op, span=e.span)
    if isinstance(e, E.PathRef):
        return E.PathRef(parts=tuple(prefix) + tuple(e.parts), root_abs=False, span=e.span)
    return e

def _selected_width(e: E.Expr, base_width: int) -> Optional[int]:
    e = _unwrap_paren(e)
    if isinstance(e, E.PathRef):
        return base_width
    # collect selectors chain outermost-to-inner
    chain: list[E.Expr] = []
    cur = e
    while isinstance(cur, (E.Index, E.Slice, E.PartSelect)):
        chain.append(cur)
        cur = _unwrap_paren(cur.expr)
    if not isinstance(cur, E.PathRef):
        return None
    width = base_width
    for node in reversed(chain):
        if isinstance(node, E.Index):
            width = 1
        elif isinstance(node, E.Slice):
            try:
                hi = E.eval_const(node.msb, {})
                lo = E.eval_const(node.lsb, {})
            except E.ConstEvalError:
                return None
            if hi < lo:
                return None
            width = hi - lo + 1
        else:
            try:
                w = E.eval_const(node.width_expr, {})
            except E.ConstEvalError:
                return None
            if w <= 0:
                return None
            width = w
    return width

def _eval_range_range(rng: Optional[tuple[E.Expr, E.Expr]], what: str, span: Optional[Span],
                      sink: DiagSink) -> tuple[Optional[tuple[E.Expr, E.Expr]], int, int, int]:
    if rng is None:
        return None, 0, 0, 1
    try:
        msb = E.eval_const(rng[0], {})
        lsb = E.eval_const(rng[1], {})
    except E.ConstEvalError as exc:
        sink.error("E_WIDTH_UNRESOLVED", f"cannot evaluate {what} range: {exc}", span)
        return rng, 0, 0, 1
    if msb < lsb:
        sink.error("E_CFG_SYNTAX", f"ascending {what} range [{msb}:{lsb}] is not supported", span)
        return rng, 0, 0, 1
    if lsb < 0:
        sink.error("E_CFG_SYNTAX", f"negative index in {what} range [{msb}:{lsb}]", span)
        return rng, 0, 0, 1
    return rng, msb, lsb, msb - lsb + 1

def _expr_width(e: Optional[E.Expr], resolver) -> Optional[int]:
    """Best-effort expression width for top-boundary signal inference."""
    if e is None:
        return None
    if isinstance(e, E.Paren):
        return _expr_width(e.expr, resolver)
    if isinstance(e, E.IntLit):
        return e.width if e.width is not None else 32
    if isinstance(e, E.Ident):
        return None
    if isinstance(e, E.PathRef):
        return resolver(e)
    if isinstance(e, E.Index):
        return 1
    if isinstance(e, E.Slice):
        try:
            hi = E.eval_const(e.msb, {})
            lo = E.eval_const(e.lsb, {})
        except E.ConstEvalError:
            return None
        return abs(hi - lo) + 1
    if isinstance(e, E.PartSelect):
        try:
            w = E.eval_const(e.width_expr, {})
        except E.ConstEvalError:
            return None
        return w if w > 0 else None
    if isinstance(e, E.Unary):
        if e.op in ("!", "&", "|", "^", "~&", "~|", "~^", "^~"):
            return 1
        return _expr_width(e.operand, resolver)
    if isinstance(e, E.Binary):
        if e.op in ("<", "<=", ">", ">=", "==", "!=", "===", "!==", "&&", "||"):
            return 1
        if e.op in ("<<", ">>", "<<<", ">>>"):
            return _expr_width(e.left, resolver)
        wl = _expr_width(e.left, resolver)
        wr = _expr_width(e.right, resolver)
        if wl is None or wr is None:
            return None
        return max(wl, wr)
    if isinstance(e, E.Ternary):
        wt = _expr_width(e.then_expr, resolver)
        we = _expr_width(e.else_expr, resolver)
        if wt is None or we is None:
            return None
        return max(wt, we)
    if isinstance(e, E.Concat):
        total = 0
        for it in e.items:
            w = _expr_width(it, resolver)
            if w is None:
                return None
            total += w
        return total
    if isinstance(e, E.Replicate):
        try:
            n = E.eval_const(e.count, {})
        except E.ConstEvalError:
            return None
        inner = 0
        for it in e.items:
            w = _expr_width(it, resolver)
            if w is None:
                return None
            inner += w
        return None if n < 0 else n * inner
    return None
