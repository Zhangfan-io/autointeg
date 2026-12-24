# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Shared helpers for symbolic bit terms.

Config elaboration and netlist flattening both build the same small term
language::

    ("src", EndpointKey)       # or ("net", root_id) inside config elaboration
    ("const", 0 | 1)
    ("op", op, (arg_terms...))

This module is the single place that knows how constant bits fold and how
Verilog unary reductions map onto bit-level terms.
"""
from __future__ import annotations

from ..ir import expr as E


def not_bit(term: tuple) -> tuple:
    if term[0] == "const":
        return ("const", 1 - term[1])
    if term[0] == "op" and term[1] == "~":
        return term[2][0]
    return ("op", "~", (term,))


def not_terms(terms: list[tuple]) -> list[tuple]:
    return [not_bit(term) for term in terms]


def fold_bin(op: str, left: tuple, right: tuple) -> tuple:
    if left[0] == "const" and right[0] == "const":
        x, y = left[1], right[1]
        if op == "&":
            return ("const", x & y)
        if op == "|":
            return ("const", x | y)
        if op == "^":
            return ("const", x ^ y)
        if op in ("~^", "^~"):
            return ("const", 1 - (x ^ y))
    return ("op", op, (left, right))


def fold_unary_reduction(op: str, terms: list[tuple]) -> tuple:
    """Fold a Verilog reduction (or ``!``) over bit terms into one bit term."""
    fold_op, invert = E.unary_reduction_spec(op)
    if fold_op == "&":
        acc: tuple = ("const", 1)
    elif fold_op == "|":
        acc = ("const", 0)
    else:
        acc = ("const", 0)
    for term in terms:
        acc = fold_bin(fold_op, acc, term)
    return not_bit(acc) if invert else acc


def pad_terms(terms: list[tuple], width: int, fill: int = 0) -> list[tuple]:
    if len(terms) >= width:
        return terms[:width]
    return terms + [("const", fill)] * (width - len(terms))
