from __future__ import annotations

from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import flatten_design
from autointeg.codegen.verilog import render_module
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files


def test_config_wire_name_preferred_for_internal_net(tmp_path: Path):
    (tmp_path / "m.v").write_text(
        "module src (output [3:0] q); endmodule\nmodule dst (input [3:0] d); endmodule\n", encoding="utf-8")
    (tmp_path / "p.cfg").write_text("""
project p
rtl { file "m.v" }
top u_top : Top { }
hierarchy { u_src : src; u_dst : dst; }
connections {
    wire [3:0] my_bus;
    my_bus = u_src.q;
    u_dst.d = my_bus;
}
""", encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "p.cfg", root=tmp_path)
    assert cdiags == []
    rtl, _ = parse_rtl_files([(tmp_path / "m.v", False)], tmp_path, sink=DiagSink())
    elab = elaborate_config(cfg, rtl, sink=DiagSink())
    errs = [d for d in elab.diagnostics if d.severity.value == "error"]
    assert not errs, [d.format() for d in errs]
    top_txt = render_module(elab.wrapper_modules[()])
    assert "wire [3:0] my_bus;" in top_txt
    assert ".d" in top_txt and "(my_bus)" in top_txt
    assert ".q" in top_txt and "(my_bus)" in top_txt
    # no intermediate assign is needed: wire alias merges the two ports
    assert "assign" not in top_txt
    # semantic compile with leaf modules
    import pyslang
    from pyslang.syntax import SyntaxTree
    from pyslang.ast import Compilation
    sm = pyslang.SourceManager()
    comp = Compilation()
    comp.addSyntaxTree(SyntaxTree.fromText((tmp_path / "m.v").read_text(encoding="utf-8"), sm, name="m.v", path="m.v"))
    comp.addSyntaxTree(SyntaxTree.fromText(top_txt, sm, name="Top.v", path="Top.v"))
    errors = [str(d.code) for d in comp.getAllDiagnostics() if d.isError()]
    assert errors == [], errors
