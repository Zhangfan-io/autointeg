# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..ir import expr as E


# Canonical bit terms:
#   terminal  : provided by callback classification
#   ("const", 0|1)
#   ("op", op, (arg_terms...))      # bitwise/unary/logical bit ops
@dataclass
class SourceBitInfo:
    source_id: Any          # endpoint key or root id
    index: int              # normalized LSB-first index within that source


def _lit_bit(b: int, width: int = 1) -> E.IntLit:
    """Build a constant literal for a run of `width` identical bits (all 0 or all 1)."""
    b = 1 if b else 0
    if width <= 1:
        return E.IntLit(value=b, width=1, signed=False, base="b", raw=f"1'b{b}")
    bits = ("1" if b else "0") * width
    val = (1 << width) - 1 if b else 0
    return E.IntLit(value=val, width=width, signed=False, base="b", raw=f"{width}'b{bits}")


def _slice_or_ident(base: E.Expr, hi: int, lo: int, full: bool) -> E.Expr:
    if full:
        return base
    if hi == lo:
        return E.Index(expr=base, index=E.IntLit(value=hi, width=32, base="d", raw=str(hi)))
    return E.Slice(expr=base, msb=E.IntLit(value=hi, width=32, base="d", raw=str(hi)),
                   lsb=E.IntLit(value=lo, width=32, base="d", raw=str(lo)))


def terms_to_vector_expr(
    terms: list[tuple],
    classify: Callable[[tuple], Optional[SourceBitInfo]],
    make_source_slice: Callable[[Any, int, int, int], E.Expr],
) -> E.Expr:
    """Compress LSB-first bit terms into a readable Verilog expression.

    classify(terminal_term) -> SourceBitInfo for pass-through/invert terminals, else None.
    make_source_slice(source_id, lo_norm, hi_norm, run_len) -> Expr for the source slice.
    """

    def single_bit_expr(t: tuple) -> E.Expr:
        if t[0] == "const":
            return _lit_bit(t[1])
        info = classify(t)
        if info is not None:
            return make_source_slice(info.source_id, info.index, info.index, 1)
        if t[0] == "op":
            op = t[1]
            args = t[2]
            if op == "~":
                return E.Unary(op="~", operand=single_bit_expr(args[0]))
            if op in ("&", "|", "^", "~^", "^~", "&&", "||", "==", "!="):
                return E.Binary(op=op, left=single_bit_expr(args[0]), right=single_bit_expr(args[1]))
            if op == "?:":
                return E.Ternary(cond=single_bit_expr(args[0]), then_expr=single_bit_expr(args[1]), else_expr=single_bit_expr(args[2]))
            if op == "!":
                return E.Unary(op="!", operand=single_bit_expr(args[0]))
        # unknown op: fall back to raw repr (should not happen for supported expressions)
        return E.IntLit(value=0, width=1, base="b", raw="1'b0")

    if not terms:
        return E.IntLit(value=0, width=0, base="b", raw="1'b0")

    # build runs LSB-first: each run is dict(kind, const?, source?, length, start_index etc.)
    runs: list[dict[str, Any]] = []

    def classify_inv(t: tuple) -> Optional[tuple[SourceBitInfo, bool]]:
        info = classify(t)
        if info is not None:
            return info, False
        if t[0] == "op" and t[1] == "~":
            inner = t[2][0]
            if inner[0] != "const":
                info2 = classify(inner)
                if info2 is not None:
                    return info2, True
        return None

    i = 0
    n = len(terms)
    while i < n:
        t = terms[i]
        if t[0] == "const":
            # run of same constant
            j = i + 1
            while j < n and terms[j] == t:
                j += 1
            runs.append({"kind": "const", "bit": t[1], "len": j - i})
            i = j
            continue
        ci = classify_inv(t)
        if ci is not None:
            info, inv = ci
            j = i + 1
            expect_src_idx = info.index
            while j < n:
                cj = classify_inv(terms[j])
                if cj is None:
                    break
                info2, inv2 = cj
                if info2.source_id != info.source_id or inv2 != inv or info2.index != expect_src_idx + 1:
                    break
                expect_src_idx += 1
                j += 1
            runs.append({"kind": "inv" if inv else "id", "source": info.source_id,
                         "lo": info.index, "hi": expect_src_idx, "len": j - i})
            i = j
            continue
        # mixed / complex single bit: accumulate into a "bits" run to reduce concat nesting
        runs.append({"kind": "bits", "terms": [t], "len": 1})
        i += 1
        # merge adjacent bits runs
        if len(runs) >= 2 and runs[-2]["kind"] == "bits" and runs[-1]["kind"] == "bits":
            runs[-2]["terms"].extend(runs[-1]["terms"])
            runs[-2]["len"] += 1
            runs.pop()

    # build items MSB-first = reversed(runs)
    items: list[E.Expr] = []
    for r in reversed(runs):
        k = r["kind"]
        if k == "const":
            items.append(_lit_bit(r["bit"], r["len"]))
        elif k in ("id", "inv"):
            lo, hi = r["lo"], r["hi"]
            src_expr = make_source_slice(r["source"], lo, hi, hi - lo + 1)
            if k == "inv":
                src_expr = E.Unary(op="~", operand=src_expr)
            items.append(src_expr)
        else:
            for t in reversed(r["terms"]):
                items.append(single_bit_expr(t))
    if len(items) == 1:
        return items[0]
    return E.Concat(items=items)


# ---------------------------------------------------------------------------
# Lift / flattened canonical terms convenience
# ---------------------------------------------------------------------------

def endpoint_path_parts(key: Any) -> tuple[str, ...]:
    if key.kind == "top":
        return ("top", key.port)
    return tuple(key.path.split(".")) + (key.port,) if key.path else (key.port,)


def build_vector_meta(endpoint_meta: dict[Any, Any]) -> dict[tuple[str, str, str], tuple[int, int]]:
    """Vector-level metadata: (kind, path, port) -> (width, lsb). Build once per flat result."""
    vec_meta: dict[tuple[str, str, str], tuple[int, int]] = {}
    for k, m in endpoint_meta.items():
        if hasattr(k, "kind") and hasattr(k, "path") and hasattr(k, "port"):
            vec_meta[(k.kind, k.path, k.port)] = (m.width, m.lsb)
    return vec_meta


def flat_terms_to_expr(
    terms: list[tuple],
    endpoint_meta: dict[Any, Any],
    vec_meta: Optional[dict[tuple[str, str, str], tuple[int, int]]] = None,
) -> E.Expr:
    """Render canonical flattened bit terms ('src', EndpointKey)/const/op into a cfg Expr."""
    if vec_meta is None:
        vec_meta = build_vector_meta(endpoint_meta)

    def classify(t: tuple):
        if t[0] == "src":
            k = t[1]
            return SourceBitInfo((k.kind, k.path, k.port), k.bit)
        return None

    def make_src(src_id: Any, lo: int, hi: int, run_len: int) -> E.Expr:
        kind, path, port = src_id
        if kind == "top":
            base = E.PathRef(parts=("top", port))
        else:
            base = E.PathRef(parts=tuple(path.split(".")) + (port,) if path else (port,))
        width, lsb = vec_meta.get(src_id, (hi + 1, 0))
        full = (lo == 0 and hi == width - 1 and run_len == width)
        return _slice_or_ident(base, lsb + hi, lsb + lo, full)

    return terms_to_vector_expr(terms, classify, make_src)
