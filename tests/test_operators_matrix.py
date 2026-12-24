from __future__ import annotations

from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import EndpointKey, flatten_design
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files


def _build_flat(tmp_path: Path, width: int, conns: str):
    (tmp_path / "leaf.v").write_text(
        f"module leaf (input [{width-1}:0] i, output [{width-1}:0] o); endmodule\n", encoding="utf-8")
    cfg_text = f"""
project ops
rtl {{ file "leaf.v" }}
top u_top : Top {{
    input  [{width-1}:0] a;
    input  [{width-1}:0] b;
    input  sel;
    output [{width-1}:0] o_and;
    output [{width-1}:0] o_or;
    output [{width-1}:0] o_xor;
    output [{width-1}:0] o_xnor;
    output [{width-1}:0] o_not;
    output [{width-1}:0] o_shl;
    output [{width-1}:0] o_shr;
    output [{width-1}:0] o_sel;
    output [{width-1}:0] o_const_arith;
    output o_red_and;
    output o_red_or;
    output o_red_xor;
    output o_lnot;
    output [{width-1}:0] o_leaf;
}}
hierarchy {{ u1 : leaf; }}
connections {{
{conns}
    u1.i = top.a;
    top.o_leaf = u1.o;
}}
"""
    (tmp_path / "ops.cfg").write_text(cfg_text, encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "ops.cfg", root=tmp_path)
    assert cdiags == []
    rtl, rdiags = parse_rtl_files([(tmp_path / "leaf.v", False)], tmp_path, sink=DiagSink())
    assert rdiags == []
    elab = elaborate_config(cfg, rtl, sink=DiagSink())
    errs = [d for d in elab.diagnostics if d.severity.value == "error"]
    assert not errs, [d.format() for d in errs]
    modules = dict(rtl.modules)
    wnames = set()
    for m in elab.wrapper_modules.values():
        modules[m.name] = m
        wnames.add(m.name)
    flat = flatten_design(modules, wnames, "Top", sink=DiagSink())
    assert not [d for d in flat.diagnostics if d.severity.value == "error"]
    return flat


def test_dynamic_bitwise_shifts_ternary_and_reductions(tmp_path: Path):
    w = 4
    conns = """
    top.o_and = top.a & top.b;
    top.o_or = top.a | top.b;
    top.o_xor = top.a ^ top.b;
    top.o_xnor = top.a ~^ top.b;
    top.o_not = ~top.a;
    top.o_shl = top.a << 2;
    top.o_shr = top.a >> 1;
    top.o_sel = top.sel ? top.a : top.b;
    top.o_const_arith = (4'd7 + 4'd5) & 4'hF;
    top.o_red_and = &top.a;
    top.o_red_or = |top.a;
    top.o_red_xor = ^top.a;
    top.o_lnot = !top.a;
"""
    flat = _build_flat(tmp_path, w, conns)

    def src(name: str, i: int) -> tuple:
        return ("src", EndpointKey("top", "", name, i))

    def const(b: int) -> tuple:
        return ("const", b)

    def fold(op: str, a: tuple, b: tuple) -> tuple:
        if a[0] == "const" and b[0] == "const":
            x, y = a[1], b[1]
            if op == "&": return const(x & y)
            if op == "|": return const(x | y)
            if op == "^": return const(x ^ y)
            if op == "~^": return const(1 - (x ^ y))
        if op in ("&", "|", "^", "~^"):
            args = sorted([a, b], key=repr)
            return ("op", op, tuple(args))
        return ("op", op, (a, b))

    def not_bit(t: tuple) -> tuple:
        if t[0] == "const":
            return const(1 - t[1])
        if t[0] == "op" and t[1] == "~":
            return t[2][0]
        return ("op", "~", (t,))

    for i in range(w):
        a, b = src("a", i), src("b", i)
        assert flat.sink_drivers[EndpointKey("top", "", "o_and", i)] == fold("&", a, b)
        assert flat.sink_drivers[EndpointKey("top", "", "o_or", i)] == fold("|", a, b)
        assert flat.sink_drivers[EndpointKey("top", "", "o_xor", i)] == fold("^", a, b)
        # our bit-level normalization represents xnor as ~(a ^ b)
        assert flat.sink_drivers[EndpointKey("top", "", "o_xnor", i)] == not_bit(fold("^", a, b))
        assert flat.sink_drivers[EndpointKey("top", "", "o_not", i)] == ("op", "~", (a,))
        assert flat.sink_drivers[EndpointKey("top", "", "o_sel", i)] == ("op", "?:", (src("sel", 0), a, b))
        # constant arithmetic (7 + 5) & 0xF = 12 -> bit 2,3 set; bits 0,1 clear
        assert flat.sink_drivers[EndpointKey("top", "", "o_const_arith", i)] == const((12 >> i) & 1)
    # shifts
    for i in range(w):
        assert flat.sink_drivers[EndpointKey("top", "", "o_shl", i)] == (src("a", i - 2) if i >= 2 else const(0))
        assert flat.sink_drivers[EndpointKey("top", "", "o_shr", i)] == (src("a", i + 1) if i + 1 < w else const(0))
    # reductions: canonical folded tree over bits 0..w-1 starting from 1 for &,| and 0 for ^
    acc_and = const(1); acc_or = const(0); acc_xor = const(0)
    for i in range(w):
        acc_and = fold("&", acc_and, src("a", i))
        acc_or = fold("|", acc_or, src("a", i))
        acc_xor = fold("^", acc_xor, src("a", i))
    assert flat.sink_drivers[EndpointKey("top", "", "o_red_and", 0)] == acc_and
    assert flat.sink_drivers[EndpointKey("top", "", "o_red_or", 0)] == acc_or
    assert flat.sink_drivers[EndpointKey("top", "", "o_red_xor", 0)] == acc_xor
    assert flat.sink_drivers[EndpointKey("top", "", "o_lnot", 0)] == not_bit(acc_or)
