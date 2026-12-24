from __future__ import annotations

from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import EndpointKey, flatten_design
from autointeg.codegen.verilog import render_module
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files


LEAF = "module leaf #(parameter W = 4) (input [W-1:0] a, output [W-1:0] y, inout [1:0] pad); endmodule\n"


def test_two_level_nested_wrappers_and_cross_scope_expression(tmp_path: Path):
    (tmp_path / "leaf.v").write_text(LEAF, encoding="utf-8")
    cfg_text = """
project nested
rtl { file "leaf.v" }
top u_top : Top {
    input  [3:0] i;
    output [3:0] o;
    inout  [1:0] gpio;
}
hierarchy {
    u_a : A {
        u_b : B {
            u_l1 : leaf;
        }
        u_l2 : leaf;
    }
    u_c : leaf;
}
connections {
    u_a.u_b.u_l1.a = top.i;
    u_a.u_l2.a = ~u_a.u_b.u_l1.y;
    u_c.a = u_a.u_l2.y;
    top.o = u_c.y;
    u_a.u_b.u_l1.pad = top.gpio;
    u_a.u_l2.pad = top.gpio;
    u_c.pad = top.gpio;
}
"""
    (tmp_path / "p.cfg").write_text(cfg_text, encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "p.cfg", root=tmp_path)
    assert cdiags == []
    rtl, _ = parse_rtl_files([(tmp_path / "leaf.v", False)], tmp_path, sink=DiagSink())
    elab = elaborate_config(cfg, rtl, sink=DiagSink())
    errs = [d for d in elab.diagnostics if d.severity.value == "error"]
    assert not errs, [d.format() for d in errs]
    mods = elab.wrapper_modules
    assert set(mods.keys()) == {(), ("u_a",), ("u_a", "u_b")}
    top_mod, a_mod, b_mod = mods[()], mods[("u_a",)], mods[("u_a", "u_b")]
    assert top_mod.name == "Top" and a_mod.name == "A" and b_mod.name == "B"
    top_txt, a_txt, b_txt = render_module(top_mod), render_module(a_mod), render_module(b_mod)
    # expression ~u_l1.y has LCA = u_a, so the assign lives in module A
    assert "assign" in a_txt and "~" in a_txt
    assert "B" in a_txt and "u_b" in a_txt and "leaf u_l2" in a_txt
    # B only passes y through to A and receives a from A
    assert "leaf u_l1" in b_txt and "leaf #(" not in b_txt
    # Module A exposes boundary nets (input path to nested leaf, output path from u_l2, inout gpio)
    a_ports = {p.name for p in a_mod.ports}
    assert a_ports == {"u_b_u_l1_a", "u_b_u_l1_pad", "u_l2_y"}
    # module A does not need top's output net 'o' (that net is purely top-level)
    assert "o" not in a_ports
    # generated modules parse and semantically compile together with leaf RTL
    import pyslang
    from pyslang.syntax import SyntaxTree
    from pyslang.ast import Compilation
    sm = pyslang.SourceManager()
    comp = Compilation()
    for name, txt in (("leaf.v", LEAF), ("B.v", b_txt), ("A.v", a_txt), ("Top.v", top_txt)):
        comp.addSyntaxTree(SyntaxTree.fromText(txt, sm, name=name, path=name))
    sem_errors = [str(d.code) for d in comp.getAllDiagnostics() if d.isError()]
    assert sem_errors == [], sem_errors
    # flattened semantics
    modules = dict(rtl.modules)
    wnames = set()
    for m in mods.values():
        modules[m.name] = m
        wnames.add(m.name)
    flat = flatten_design(modules, wnames, "Top", sink=DiagSink())
    assert not [d for d in flat.diagnostics if d.severity.value == "error"]
    for b in range(4):
        assert flat.sink_drivers[EndpointKey("leaf", "u_a.u_l2", "a", b)] == (
            "op", "~", (("src", EndpointKey("leaf", "u_a.u_b.u_l1", "y", b)),))
        assert flat.sink_drivers[EndpointKey("leaf", "u_c", "a", b)] == (
            "src", EndpointKey("leaf", "u_a.u_l2", "y", b))
        assert flat.sink_drivers[EndpointKey("top", "", "o", b)] == (
            "src", EndpointKey("leaf", "u_c", "y", b))
    # all three pads are on the top inout net at bit 0
    g0 = set()
    for g in flat.inout_groups:
        if EndpointKey("top", "", "gpio", 0) in g:
            g0 = set(g)
    assert EndpointKey("leaf", "u_a.u_b.u_l1", "pad", 0) in g0
    assert EndpointKey("leaf", "u_a.u_l2", "pad", 0) in g0
    assert EndpointKey("leaf", "u_c", "pad", 0) in g0
