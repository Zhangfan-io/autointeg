from __future__ import annotations

import pytest

from autointeg.ir import expr as E


def test_literal_parse_and_render():
    lit = E.parse_verilog_literal("32'hDEAD_BEEF")
    assert lit.value == 0xDEADBEEF and lit.width == 32 and lit.base == "h"
    assert E.render_lit(lit) == "32'hDEAD_BEEF"
    assert E.render_expr(lit) == "32'hDEAD_BEEF"
    b = E.parse_verilog_literal("1'b0")
    assert b.value == 0 and b.width == 1
    with pytest.raises(ValueError):
        E.parse_verilog_literal("4'bxx")


def test_expr_render_and_precedence():
    e = E.Binary(op="+", left=E.Ident("a"), right=E.Binary(op="*", left=E.Ident("b"), right=E.Ident("c")))
    assert E.render_expr(e) == "a + b * c"
    e2 = E.Binary(op="*", left=E.Binary(op="+", left=E.Ident("a"), right=E.Ident("b")), right=E.Ident("c"))
    assert E.render_expr(e2) == "(a + b) * c"
    concat = E.Concat(items=[E.Unary(op="~", operand=E.Slice(expr=E.Ident("x"), msb=E.IntLit(raw="31", value=31), lsb=E.IntLit(raw="1", value=1))),
                             E.IntLit(raw="1'b0", value=0, width=1, base="b")])
    assert E.render_expr(concat) == "{~x[31:1], 1'b0}"


def test_eval_const():
    env = {"W": 8}
    e = E.Binary(op="-", left=E.Ident("W"), right=E.IntLit(raw="1", value=1))
    assert E.eval_const(e, env) == 7
    assert E.eval_const(E.Binary(op="+", left=E.IntLit(raw="2", value=2), right=E.IntLit(raw="3", value=3)), {}) == 5
    assert E.eval_const(E.Ternary(cond=E.IntLit(raw="1", value=1), then_expr=E.IntLit(raw="4", value=4), else_expr=E.IntLit(raw="5", value=5)), {}) == 4
    with pytest.raises(E.ConstEvalError):
        E.eval_const(E.Ident("UNKNOWN"), {})


def test_expr_dict_roundtrip():
    e = E.Binary(op="+", left=E.IntLit(raw="1", value=1), right=E.Ident("a"))
    e2 = E.expr_from_dict(e.to_dict())
    assert E.render_expr(e2) == E.render_expr(e)
