from __future__ import annotations


from autointeg.frontends.rtl_frontend import parse_rtl_text
from autointeg.ir import expr as E
from autointeg.source import LineMap


def _cases():
    cases = []
    for w in range(1, 17):
        vals = {0, 1, (1 << w) - 1}
        if w >= 2:
            vals.add(1 << (w - 1))
            vals.add(int("10" * (w // 2), 2) if w % 2 == 0 else int("1" + "01" * (w // 2), 2))
        # base b for every width
        for v in sorted(vals):
            cases.append((w, "b", format(v, "b").zfill(w), v))
    for w in (4, 8, 12, 16):
        for v in (0, 1, (1 << w) - 1, 0xA5A5 & ((1 << w) - 1), 1 << (w - 1)):
            cases.append((w, "h", format(v, "X"), v))
    for w in (3, 6, 9, 12):
        for v in (0, 1, (1 << w) - 1, 1 << (w - 1)):
            cases.append((w, "o", format(v, "o"), v))
    for w in range(1, 13):
        for v in (0, 1, 7, (1 << w) - 1):
            if v < (1 << w):
                cases.append((w, "d", str(v), v))
    return cases


def test_literal_matrix_parse_render_and_pyslang_roundtrip():
    cases = _cases()
    assert len(cases) > 100
    # 1) our parser / renderer
    for w, base, digits, val in cases:
        raw = f"{w}'{base}{digits}"
        lit = E.parse_verilog_literal(raw)
        assert lit.value == val and lit.width == w and lit.base == base and not lit.signed, raw
        assert E.render_lit(lit) == raw == E.render_expr(lit), raw
    # 2) pyslang CST conversion through our RTL frontend
    for w, base, digits, val in cases[::3]:
        raw = f"{w}'{base}{digits}"
        text = f"module m(output [{w-1}:0] y);\n  assign y = {raw};\nendmodule\n"
        m, ds = parse_rtl_text(text, LineMap(text, "lit.v"), parse_body=True)
        assert not [d for d in ds if d.severity.value == "error"], (raw, [d.format() for d in ds])
        rhs = m.modules["m"].assigns[0].rhs
        assert isinstance(rhs, E.IntLit), (raw, rhs)
        assert rhs.value == val and rhs.width == w, (raw, rhs)
    # 3) all-ones constant runs in expression rendering
    for w in range(1, 17):
        lit_expr = E.expr_from_dict({
            "kind": "int",
            "value": str((1 << w) - 1),
            "width": w, "signed": False, "base": "b", "raw": f"{w}'b" + "1" * w,
        })
        txt = E.render_expr(lit_expr)
        assert txt == f"{w}'b" + "1" * w
        assert E.parse_verilog_literal(txt).value == (1 << w) - 1
