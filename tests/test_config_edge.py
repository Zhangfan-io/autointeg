from __future__ import annotations

from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import EndpointKey, flatten_design
from autointeg.codegen.verilog import render_module
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_file, parse_rtl_files


EDGE_RTL = """
module leafa #(parameter W = 4) (
    input  logic clk,
    input  logic [W-1:0] a,
    input  logic [W-1:0] b,
    output logic [W-1:0] y,
    inout  wire  [3:0] pad
);
    logic [3:0] unused_w;
    assign y = a;
endmodule

module leafb (
    input  wire [7:0] d,
    output wire [7:0] q,
    inout  wire [3:0] pad
);
endmodule
"""

EDGE_CFG = """
project edge
rtl { file "edge.v" }

top u_top : Top {
    input  clk;
    input  [7:0] in_a;
    input  [7:0] in_b;
    output [7:0] y;
    output [7:0] y2;
    inout  [3:0] gpio;
}

hierarchy {
    u_w : Wrap {
        u_la : leafa (W = 8);
        u_lb : leafb;
    }
}

connections {
    wire [7:0] mid;
    scope u_w {
        u_la.clk = /top.clk;
        u_la.a = /top.in_a;
    }
    u_w.u_la.b[3:0] = {~top.in_b[7:5], 1'b0};
    u_w.u_la.pad = top.gpio;
    u_w.u_lb.pad = top.gpio;
    mid = u_w.u_lb.q;
    u_w.u_lb.d = top.in_b;
    top.y = mid;
    top.y2 = u_w.u_la.y;
}
"""


def _setup_edge(tmp_path: Path):
    (tmp_path / "edge.v").write_text(EDGE_RTL, encoding="utf-8")
    (tmp_path / "project.cfg").write_text(EDGE_CFG, encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "project.cfg", root=tmp_path)
    assert cdiags == []
    rtl, rdiags = parse_rtl_files([(tmp_path / "edge.v", False)], tmp_path, sink=DiagSink())
    assert rdiags == []
    elab = elaborate_config(cfg, rtl, sink=DiagSink())
    return cfg, rtl, elab


def test_config_elaborate_inout_slice_param_and_scope(tmp_path: Path):
    cfg, rtl, elab = _setup_edge(tmp_path)
    errs = [d for d in elab.diagnostics if d.severity.value == "error"]
    assert not errs, [d.format() for d in errs]
    # partial slice drive on leafa.b: only 4/8 bits are driven, so exactly one partial warning is expected
    undriven = [d for d in elab.diagnostics if d.code == "W_UNDRIVEN_INPUT"]
    assert any("u_w.u_la.b" in d.message and "4/8" in d.message for d in undriven), [d.format() for d in undriven]
    assert all("u_w.u_la.b" in d.message for d in undriven), [d.format() for d in undriven]
    mods = elab.wrapper_modules
    assert () in mods and ("u_w",) in mods
    top = mods[()]
    wrap = mods[("u_w",)]
    assert top.name == "Top" and wrap.name == "Wrap"
    top_txt = render_module(top)
    wrap_txt = render_module(wrap)
    # generated Verilog is syntactically valid structural RTL
    from autointeg.frontends.rtl_frontend import parse_rtl_text
    from autointeg.source import LineMap
    for name, modname, txt in (("top.v", "Top", top_txt), ("wrap.v", "Wrap", wrap_txt)):
        gm, gd = parse_rtl_text(txt, LineMap(txt, name), parse_body=True)
        assert not [d for d in gd if d.severity.value == "error"], [name, [d.format() for d in gd]]
        assert gm.modules[modname].behavioral_features == []
    # semantic compile of leaf RTL + generated wrappers together must be error-free
    import pyslang
    from pyslang.syntax import SyntaxTree
    from pyslang.ast import Compilation
    sm = pyslang.SourceManager()
    comp = Compilation()
    for name, txt in (("edge.v", EDGE_RTL), ("Wrap.v", wrap_txt), ("Top.v", top_txt)):
        comp.addSyntaxTree(SyntaxTree.fromText(txt, sm, name=name, path=name))
    sem_errors = [str(d.code) for d in comp.getAllDiagnostics() if d.isError()]
    assert sem_errors == [], sem_errors
    # parameter override passed to leafa (standard Verilog order: module #(params) inst), leafb stays plain
    assert "leafa #(.W(8)) u_la (" in wrap_txt
    assert "leafb u_lb (" in wrap_txt
    # local naming: top keeps explicit port names; wrapper ports are relative to the wrapper scope
    assert "inout  wire  [3:0] gpio," in top_txt or "inout  wire  [3:0] gpio\n" in top_txt
    assert "inout  wire  [3:0] u_la_pad," in wrap_txt or "inout  wire  [3:0] u_la_pad\n" in wrap_txt
    # partial slice driver lives at the LCA scope (top, because RHS references top.in_b)
    assert "[3:0] = " in top_txt and "~" in top_txt
    assert "1'b0" in top_txt
    # flattened new design: sink drivers verify partial b bits, all other inputs driven, inout group contains both pads + top.gpio
    modules = dict(rtl.modules)
    wnames = set()
    for m in elab.wrapper_modules.values():
        modules[m.name] = m
        wnames.add(m.name)
    flat = flatten_design(modules, wnames, top.name, sink=DiagSink())
    assert not any(d.severity.value == "error" for d in flat.diagnostics)
    b0 = flat.sink_drivers.get(EndpointKey("leaf", "u_w.u_la", "b", 0))
    b3 = flat.sink_drivers.get(EndpointKey("leaf", "u_w.u_la", "b", 3))
    b4 = flat.sink_drivers.get(EndpointKey("leaf", "u_w.u_la", "b", 4))
    assert b0 == ("const", 0)
    assert b3 == ("op", "~", (("src", EndpointKey("top", "", "in_b", 7)),)) or b3[0] == "op"
    assert b4 is None
    # top.y driven from mid = u_lb.q
    y0 = flat.sink_drivers.get(EndpointKey("top", "", "y", 0))
    assert y0 == ("src", EndpointKey("leaf", "u_w.u_lb", "q", 0))
    # inout group includes top.gpio, u_w.u_la.pad and u_w.u_lb.pad at bit 0
    group0 = set()
    for g in flat.inout_groups:
        if EndpointKey("top", "", "gpio", 0) in g:
            group0 = set(g)
    assert EndpointKey("leaf", "u_w.u_la", "pad", 0) in group0
    assert EndpointKey("leaf", "u_w.u_lb", "pad", 0) in group0


def _elab_codes(tmp_path: Path, conns: str, top_extra: str = "") -> set[str]:
    (tmp_path / "m.v").write_text(
        "module m (input [3:0] a, output [3:0] y, inout [3:0] pad); endmodule\n"
        "module m2 (input [3:0] a, output [3:0] y); endmodule\n", encoding="utf-8")
    cfg_text = f"""
project bad
rtl {{ file "m.v" }}
top t : T {{ input [3:0] i; output [3:0] o; inout [3:0] io; {top_extra} }}
hierarchy {{ u1 : m; u2 : m2; }}
connections {{
{conns}
}}
"""
    (tmp_path / "bad.cfg").write_text(cfg_text, encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "bad.cfg", root=tmp_path)
    assert cdiags == [], [d.format() for d in cdiags]
    rtl, _ = parse_rtl_files([(tmp_path / "m.v", False)], tmp_path, sink=DiagSink())
    sink = DiagSink()
    elab = elaborate_config(cfg, rtl, sink=sink)
    return {d.code for d in elab.diagnostics}


def test_config_validation_errors(tmp_path: Path):
    # leaf output used as a driven target
    codes = _elab_codes(tmp_path, "u1.y = top.i;")
    assert "E_DIRECTION" in codes
    # two output sources shorted onto top.o
    codes = _elab_codes(tmp_path, "top.o = u1.y;\ntop.o = u2.y;")
    assert "E_MULTI_DRIVER" in codes
    # width mismatch on expression driver (2-bit expression driving a 4-bit top output)
    ok_codes = _elab_codes(tmp_path, "top.o = {top.i[1:0], 2'b00};\n u1.a = top.i;")
    assert "E_WIDTH_MISMATCH" not in ok_codes
    codes = _elab_codes(tmp_path, "top.o = {top.i[1:0]};\n u1.a = top.i;")
    assert "E_WIDTH_MISMATCH" in codes
    # inout used inside an expression
    codes = _elab_codes(tmp_path, "u1.a = ~top.io;")
    assert "E_INOUT_EXPR" in codes
