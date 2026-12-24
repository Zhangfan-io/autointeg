from __future__ import annotations

from pathlib import Path

import pyslang
from pyslang.ast import Compilation
from pyslang.syntax import SyntaxTree

from autointeg.analysis.netlist import EndpointKey
from autointeg.cli import main as cli_main
from autointeg.diagnostics import DiagSink
from autointeg.ir import expr as E
from autointeg.project.cfg import parse_expr_string
from autointeg.service import load_project


LEAF = """module leaf (
  input  wire [1:0] cat_in,
  input  wire [1:0] bits_in,
  input  wire red_and,
  input  wire red_nand,
  input  wire red_nor,
  input  wire red_xnor,
  input  wire red_xnor2,
  input  wire const0,
  input  wire const1,
  output wire y
);
  assign y = ^cat_in ^ ^bits_in ^ red_and ^ red_nand ^ red_nor ^ red_xnor ^ red_xnor2 ^ const0 ^ const1;
endmodule
"""

CFG = '''port expr_top.a input [7:0];
port expr_top.b input [7:0];
port expr_top.y output;
ip expr_top.u : leaf from "rtl/leaf.v" {
    connect cat_in = {expr_top.a[0], ~expr_top.b[0]};
    connect bits_in = {expr_top.a[6], expr_top.a[7]};
    connect red_and = &expr_top.a;
    connect red_nand = ~&expr_top.a;
    connect red_nor = ~|expr_top.b;
    connect red_xnor = ~^expr_top.a;
    connect red_xnor2 = ^~expr_top.b;
    connect const0 = ~&4'b1111;
    connect const1 = ~|4'b0000;
}
connect expr_top.y = expr_top.u.y;
'''


def _expr(text: str) -> E.Expr:
    e, diag = parse_expr_string(text)
    assert diag is None and e is not None, diag
    return e


def test_parse_and_render_verilog_unary_reductions():
    for text, op in [
        ("&a", "&"), ("~&a", "~&"), ("|a", "|"), ("~|a", "~|"),
        ("^a", "^"), ("~^a", "~^"), ("^~a", "^~"),
    ]:
        e = _expr(text)
        assert isinstance(e, E.Unary) and e.op == op
        assert E.render_expr(e) == text


def test_fold_constant_unary_reductions():
    assert E.eval_const(_expr("&4'b1111"), {}) == 1
    assert E.eval_const(_expr("&4'b1110"), {}) == 0
    assert E.eval_const(_expr("~&4'b1111"), {}) == 0
    assert E.eval_const(_expr("~&4'b1110"), {}) == 1
    assert E.eval_const(_expr("~|4'b0000"), {}) == 1
    assert E.eval_const(_expr("~|4'b0001"), {}) == 0
    assert E.eval_const(_expr("~^4'b1001"), {}) == 1
    assert E.eval_const(_expr("^~4'b1000"), {}) == 0
    assert E.eval_const(_expr("-4'd1"), {}) == -1
    assert E.eval_const(_expr("+4'd3"), {}) == 3


def test_expression_project_builds_wrappers_and_flattens_terms(tmp_path: Path, capsys):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "design").mkdir()
    (tmp_path / "rtl" / "leaf.v").write_text(LEAF, encoding="utf-8")
    (tmp_path / "rtl.f").write_text("rtl/leaf.v\n", encoding="utf-8")
    (tmp_path / "design" / "expr_top.cfg").write_text(CFG, encoding="utf-8")

    sink = DiagSink()
    design, units = load_project(tmp_path, sink, need_flat=True)
    assert design is not None and not [d for d in sink.items if d.severity.value == "error"], [d.format() for d in sink.items]
    flat = units["expr_top"].flat
    ep = lambda port: EndpointKey("leaf", "u", port, 0)
    assert flat.sink_drivers[ep("const0")] == ("const", 0)
    assert flat.sink_drivers[ep("const1")] == ("const", 1)
    for port in ("cat_in", "bits_in", "red_and", "red_nand", "red_nor", "red_xnor", "red_xnor2"):
        assert flat.sink_drivers.get(ep(port)) is not None, port

    out = tmp_path / "out"
    assert cli_main(["build", str(tmp_path), "-o", str(out)]) == 0
    text = capsys.readouterr().out
    assert "0 error(s)" in text

    # generated wrappers compile cleanly together with the RTL with pyslang
    sm = pyslang.SourceManager()
    comp = Compilation()
    comp.addSyntaxTree(SyntaxTree.fromText(LEAF, sm, name="leaf.v", path="leaf.v"))
    for p in sorted(out.glob("*.v")):
        comp.addSyntaxTree(SyntaxTree.fromText(p.read_text(encoding="utf-8"), sm, name=p.name, path=p.name))
    sem_errors = [str(d.code) for d in comp.getAllDiagnostics() if d.isError()]
    assert sem_errors == [], sem_errors
