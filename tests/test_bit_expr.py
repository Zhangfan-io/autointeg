from __future__ import annotations

from autointeg.analysis.bit_expr import flat_terms_to_expr
from autointeg.ir import expr as E


def test_const_runs_render_all_ones_and_all_zeros():
    assert E.render_expr(flat_terms_to_expr([("const", 1)] * 8, {})) == "8'b11111111"
    assert E.render_expr(flat_terms_to_expr([("const", 0)] * 5, {})) == "5'b00000"
    # mixed LSB-first: bits [1, 1, 0, 0, 1] -> MSB-first 1_00_11
    ex = flat_terms_to_expr([("const", 1), ("const", 1), ("const", 0), ("const", 0), ("const", 1)], {})
    assert E.render_expr(ex) == "{1'b1, 2'b00, 2'b11}"


def test_all_ones_literal_roundtrip_value():
    ex = E.expand = flat_terms_to_expr([("const", 1)] * 8, {})
    d = ex.to_dict()
    assert d["value"] == "255" and d["width"] == 8 and d["raw"] == "8'b11111111"
