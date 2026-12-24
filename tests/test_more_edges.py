from __future__ import annotations

from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import EndpointKey, flatten_design
from autointeg.codegen.verilog import render_module
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files


RTL = """
module m #(parameter W = 4) (
    input  logic [W-1:0] a,
    input  logic [7:4] b,
    output logic [W-1:0] y,
    output logic [7:4] z
);
endmodule
"""


def _run(tmp_path: Path, cfg_text: str, rtl_text: str = RTL):
    (tmp_path / "m.v").write_text(rtl_text, encoding="utf-8")
    (tmp_path / "project.cfg").write_text(cfg_text, encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "project.cfg", root=tmp_path)
    rtl, rdiags = parse_rtl_files([(tmp_path / "m.v", False)], tmp_path, sink=DiagSink())
    elab = elaborate_config(cfg, rtl, sink=DiagSink()) if not any(d.code == "E_CFG_SYNTAX" for d in cdiags) else None
    return cfg, cdiags, rtl, rdiags, elab


def _flat_new(elab):
    modules = dict(elab.rtl.modules)
    wnames = set()
    for m in elab.wrapper_modules.values():
        modules[m.name] = m
        wnames.add(m.name)
    top_name = elab.wrapper_modules[()].name
    return flatten_design(modules, wnames, top_name, sink=DiagSink())


def test_nonzero_lsb_slices_and_top_range_preserved(tmp_path: Path):
    cfg_text = """
project p
rtl { file "m.v" }
top u_top : Top {
    input  [7:4] io_in;
    output [7:4] io_out;
}
hierarchy { u1 : m (W = 4); u2 : m; }
connections {
    u1.a = {top.io_in[7:5], 1'b0};
    u1.b[6:5] = ~top.io_in[7:6];
    u2.a = u1.y;
    u2.b = {top.io_in[7:6], 2'b00};
    top.io_out = u1.z;
}
"""
    cfg, cdiags, rtl, rdiags, elab = _run(tmp_path, cfg_text)
    assert cdiags == [] and rdiags == []
    errs = [d for d in elab.diagnostics if d.severity.value == "error"]
    assert not errs, [d.format() for d in errs]
    # partial drive on u1.b (only [6:5] of [7:4] driven) -> 2/4 bits warning
    assert any(d.code == "W_UNDRIVEN_INPUT" and "u1.b" in d.message and "2/4" in d.message for d in elab.diagnostics)
    top = elab.wrapper_modules[()]
    txt = render_module(top)
    assert "output wire  [7:4] io_out," in txt or "output wire  [7:4] io_out\n" in txt
    flat = _flat_new(elab)
    # top output [7:4] normalized bit 0 = lsb (declared bit 4) driven from u1.z normalized bit 0
    assert flat.sink_drivers[EndpointKey("top", "", "io_out", 0)] == ("src", EndpointKey("leaf", "u1", "z", 0))
    assert flat.endpoints[EndpointKey("top", "", "io_out", 0)].lsb == 4
    # u1.a = {io_in[7:5], 1'b0}: a[0]=0, a[1]=io_in bit5 (normalized index 1), ...
    assert flat.sink_drivers[EndpointKey("leaf", "u1", "a", 0)] == ("const", 0)
    assert flat.sink_drivers[EndpointKey("leaf", "u1", "a", 1)] == ("src", EndpointKey("top", "", "io_in", 1))
    assert flat.sink_drivers[EndpointKey("leaf", "u1", "a", 3)] == ("src", EndpointKey("top", "", "io_in", 3))
    # u1.b[6:5] (lsb=4 -> normalized bits 2,1) = ~io_in[7:6] (lsb=4 -> normalized bits 3,2)
    assert flat.sink_drivers[EndpointKey("leaf", "u1", "b", 0)] is None
    assert flat.sink_drivers[EndpointKey("leaf", "u1", "b", 1)] == ("op", "~", (("src", EndpointKey("top", "", "io_in", 2)),))
    assert flat.sink_drivers[EndpointKey("leaf", "u1", "b", 2)] == ("op", "~", (("src", EndpointKey("top", "", "io_in", 3)),))
    assert flat.sink_drivers[EndpointKey("leaf", "u1", "b", 3)] is None
    # u2.b = {io_in[7:6], 2'b00}
    assert flat.sink_drivers[EndpointKey("leaf", "u2", "b", 0)] == ("const", 0)
    assert flat.sink_drivers[EndpointKey("leaf", "u2", "b", 1)] == ("const", 0)
    assert flat.sink_drivers[EndpointKey("leaf", "u2", "b", 2)] == ("src", EndpointKey("top", "", "io_in", 2))
    assert flat.sink_drivers[EndpointKey("leaf", "u2", "b", 3)] == ("src", EndpointKey("top", "", "io_in", 3))


def test_top_port_to_top_port_and_wire_multi_driver(tmp_path: Path):
    rtl = "module m (input [3:0] a, output [3:0] y); endmodule\n"
    cfg_text = """
project p
rtl { file "m.v" }
top u_top : Top {
    input [3:0] i;
    input [3:0] i2;
    output [3:0] o;
    output [3:0] o2;
    output [3:0] o3;
}
hierarchy { u1 : m; }
connections {
    wire [3:0] w;
    u1.a = top.i;
    top.o = u1.y;
    top.o2 = top.i2;
    top.o3 = ~top.i;
    w = u1.y;
    w = top.i;
}
"""
    cfg, cdiags, rtl_m, rdiags, elab = _run(tmp_path, cfg_text, rtl)
    assert cdiags == [] and rdiags == []
    codes = {d.code for d in elab.diagnostics}
    assert "E_MULTI_DRIVER" in codes, [d.format() for d in elab.diagnostics]
    # fix by removing second w driver; then top-to-top assignments should work
    cfg_text2 = cfg_text.replace("    w = top.i;\n", "")
    cfg2, cdiags2, rtl2, _, elab2 = _run(tmp_path, cfg_text2, rtl)
    errs = [d for d in elab2.diagnostics if d.severity.value == "error"]
    assert not errs, [d.format() for d in errs]
    flat = _flat_new(elab2)
    assert flat.sink_drivers[EndpointKey("top", "", "o2", 0)] == ("src", EndpointKey("top", "", "i2", 0))
    assert flat.sink_drivers[EndpointKey("top", "", "o3", 0)] == ("op", "~", (("src", EndpointKey("top", "", "i", 0)),))
    assert flat.sink_drivers[EndpointKey("leaf", "u1", "a", 0)] == ("src", EndpointKey("top", "", "i", 0))
    txt = render_module(elab2.wrapper_modules[()])
    assert "assign o2 = i2;" in txt
    assert "assign o3 = ~i;" in txt


def test_wire_decl_errors(tmp_path: Path):
    rtl = "module m (input [3:0] a, output [3:0] y); endmodule\n"
    base = """
project p
rtl { file "m.v" }
top u_top : Top { input [3:0] a; output [3:0] y; }
hierarchy { u1 : m; }
connections {
    %s
}
"""
    _, _, _, _, elab = _run(tmp_path, base % "wire [3:0] w;\nwire [3:0] w;\n", rtl)
    assert "E_CFG_DUP" in {d.code for d in elab.diagnostics}
    _, _, _, _, elab = _run(tmp_path, base % "wire [3:0] a;\n", rtl)
    assert "E_WIDTH_MISMATCH" in {d.code for d in elab.diagnostics} or "E_CFG_DUP" in {d.code for d in elab.diagnostics}
    _, _, _, _, elab = _run(tmp_path, base % "unknown_w = top.a;\n", rtl)
    assert "E_UNKNOWN_INSTANCE" in {d.code for d in elab.diagnostics}


def test_include_cycle_and_duplicate(tmp_path: Path):
    (tmp_path / "a.cfg").write_text('include "b.cfg";\n', encoding="utf-8")
    (tmp_path / "b.cfg").write_text('include "a.cfg";\n', encoding="utf-8")
    (tmp_path / "main.cfg").write_text('project p\nrtl { file "m.v" }\ntop t : T { }\ninclude "a.cfg";\n', encoding="utf-8")
    cfg, diags = parse_config_file(tmp_path / "main.cfg", root=tmp_path)
    assert any(d.code == "E_CFG_DUP" for d in diags), [d.format() for d in diags]
    (tmp_path / "frag.cfg").write_text("connections { }\n", encoding="utf-8")
    (tmp_path / "main2.cfg").write_text('project p\nrtl { file "m.v" }\ntop t : T { }\ninclude "frag.cfg";\ninclude "frag.cfg";\n', encoding="utf-8")
    _, diags2 = parse_config_file(tmp_path / "main2.cfg", root=tmp_path)
    assert any(d.code == "E_CFG_DUP" for d in diags2)


def test_hierarchy_errors(tmp_path: Path):
    rtl = "module m (input a, output y); endmodule\nmodule n (input a, output y); endmodule\n"
    base = """
project p
rtl { file "m.v" }
top u_top : Top { input a; output y; }
hierarchy { %s }
connections { }
"""
    _, _, _, _, e1 = _run(tmp_path, base % "u1 : W { ua : m; }; u2 : W { ub : n; };", rtl)
    assert "E_DUP" in {d.code for d in e1.diagnostics}
    _, _, _, _, e2 = _run(tmp_path, base % "u1 : m { ua : n; };", rtl)
    assert "E_DUP_MODULE" in {d.code for d in e2.diagnostics}
    _, _, _, _, e3 = _run(tmp_path, base % "u1 : missing;", rtl)
    assert "E_UNKNOWN_MODULE" in {d.code for d in e3.diagnostics}
    _, _, _, _, e4 = _run(tmp_path, base % "u1 : m (NOPE = 1);", rtl)
    assert "E_UNKNOWN_PARAM" in {d.code for d in e4.diagnostics}
    cfg = """
project p
rtl { file "m.v" }
top u_top : m { input a; output y; }
hierarchy { }
connections { }
"""
    _, _, _, _, e5 = _run(tmp_path, cfg, rtl)
    assert "E_DUP_MODULE" in {d.code for d in e5.diagnostics}
