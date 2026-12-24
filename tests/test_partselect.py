from __future__ import annotations

from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import EndpointKey, flatten_design
from autointeg.codegen.verilog import render_module
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files


def test_config_indexed_part_select_plus_and_minus(tmp_path: Path):
    (tmp_path / "m.v").write_text("module m (input [7:0] a, output [7:0] y); endmodule\n", encoding="utf-8")
    cfg_text = """
project p
rtl { file "m.v" }
top u_top : Top {
    input [7:0] i;
    output [3:0] o_plus;
    output [3:0] o_minus;
    output [7:0] o_leaf;
}
hierarchy { u1 : m; }
connections {
    top.o_plus = top.i[4 +: 4];
    top.o_minus = top.i[7 -: 4];
    u1.a = {top.i[3:0], top.i[7:4]} ? 8'h00 : 8'h00;
}
"""
    # replace ternary (dynamic constant expression handling not the point here) with concat
    cfg_text = cfg_text.replace("u1.a = {top.i[3:0], top.i[7:4]} ? 8'h00 : 8'h00;", "u1.a = {top.i[3:0], top.i[7:4]};")
    (tmp_path / "p.cfg").write_text(cfg_text, encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "p.cfg", root=tmp_path)
    assert cdiags == []
    rtl, _ = parse_rtl_files([(tmp_path / "m.v", False)], tmp_path, sink=DiagSink())
    elab = elaborate_config(cfg, rtl, sink=DiagSink())
    errs = [d for d in elab.diagnostics if d.severity.value == "error"]
    assert not errs, [d.format() for d in errs]
    modules = dict(rtl.modules)
    wnames = set()
    for m in elab.wrapper_modules.values():
        modules[m.name] = m
        wnames.add(m.name)
    flat = flatten_design(modules, wnames, "Top", sink=DiagSink())
    # o_plus = i[4 +: 4] -> normalized bits 4..7
    for b in range(4):
        assert flat.sink_drivers[EndpointKey("top", "", "o_plus", b)] == ("src", EndpointKey("top", "", "i", b + 4))
    # o_minus = i[7 -: 4] -> also bits 4..7
    for b in range(4):
        assert flat.sink_drivers[EndpointKey("top", "", "o_minus", b)] == ("src", EndpointKey("top", "", "i", b + 4))
    # generated Verilog normalizes indexed part-selects to equivalent constant slices
    top_txt = render_module(elab.wrapper_modules[()])
    assert "assign o_plus = i[7:4];" in top_txt
    assert "assign o_minus = i[7:4];" in top_txt
    from autointeg.frontends.rtl_frontend import parse_rtl_text
    from autointeg.source import LineMap
    _, gd = parse_rtl_text(top_txt, LineMap(top_txt, "Top.v"), parse_body=True)
    assert not [d for d in gd if d.severity.value == "error"]
