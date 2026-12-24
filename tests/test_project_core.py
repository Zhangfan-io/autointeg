from __future__ import annotations

from pathlib import Path

from autointeg.diagnostics import DiagSink
from autointeg.ir import expr as E
from autointeg.project import ProjectDesign, project_content_sha256
from autointeg.service import load_project


def _base(tmp_path: Path) -> None:
    (tmp_path / "rtl").mkdir(exist_ok=True)
    (tmp_path / "design").mkdir(exist_ok=True)
    (tmp_path / "rtl" / "multi.v").write_text(
        "module uart(input clk, input [7:0] rx, output tx, inout [1:0] pad); assign tx=rx[0]; endmodule\n"
        "module fifo #(parameter W=4)(input clk, input [W-1:0] d, output [W-1:0] q); assign q=d; endmodule\n",
        encoding="utf-8",
    )
    (tmp_path / "rtl.f").write_text("rtl/multi.v\n", encoding="utf-8")


def test_nested_path_inference_multi_module_file_params_inout_and_explicit_decls(tmp_path: Path):
    _base(tmp_path)
    (tmp_path / "design" / "a.cfg").write_text(
        '''// path-based cfg
ip top.wrap1.u1 : uart from "rtl/multi.v";
ip top.wrap1.u2 : fifo (W = 8) from "rtl/multi.v";
wire top.bus [7:0];
port top.extra output [1:0];

connect top.extra = top.wrap1.u2.q[1:0];
connect top.bus = top.wrap1.u2.q;
connect top.wrap1.u1.clk = top.clk;
connect top.wrap1.u1.rx = top.bus;
connect top.wrap1.u1.pad = top.pad;
connect top.wrap1.u2.clk = top.clk;
connect top.wrap1.u2.d = top.bus;
connect top.tx = top.wrap1.u1.tx;
''',
        encoding="utf-8",
    )
    sink = DiagSink()
    design, units = load_project(tmp_path, sink, need_flat=True)
    assert not any(d.severity.value == "error" for d in sink.items), [d.format() for d in sink.items]
    u = units["top"]
    ports = {p.name: (p.direction, p.width_expr_text()) for p in u.cfg.top_ports}
    assert ports["clk"] == ("input", "")
    assert ports["pad"] == ("inout", "[1:0]")
    assert ports["tx"] == ("output", "")
    assert ports["extra"] == ("output", "[1:0]")
    assert "bus" not in ports
    assert u.cfg.naming == "full"
    wrappers = {path: mod.name for path, mod in u.elab.wrapper_modules.items()}
    assert wrappers[()] == "top"
    assert wrappers[("wrap1",)] == "top__h_wrap1"
    conns = [(E.render_expr(c.lhs), E.render_expr(c.rhs)) for c in u.cfg.connections]
    assert ("top.extra", "wrap1.u2.q[1:0]") in conns
    assert ("bus", "wrap1.u2.q") in conns
    assert ("wrap1.u1.rx", "bus") in conns
    assert ("wrap1.u2.d", "bus") in conns
    # no persistent cache/index files are produced by loading
    assert not (tmp_path / ".autointeg").exists()


def test_lazy_resolution_ignores_unreferenced_broken_rtl_and_dedups_filelist(tmp_path: Path):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "good.v").write_text("module good(input a, output y); assign y=a; endmodule\n", encoding="utf-8")
    (tmp_path / "rtl" / "broken.v").write_text("module broken(input a\n", encoding="utf-8")
    (tmp_path / "rtl.f").write_text("rtl/good.v\nrtl/broken.v\nrtl/good.v\n", encoding="utf-8")
    (tmp_path / "design").mkdir()
    (tmp_path / "design" / "top.cfg").write_text(
        'ip top.u1 : good from "rtl/good.v";\nconnect top.u1.a = top.a;\nconnect top.y = top.u1.y;\n', encoding="utf-8")
    sink = DiagSink()
    design, units = load_project(tmp_path, sink, need_flat=True)
    assert not sink.items, [d.format() for d in sink.items]
    assert "top" in units
    # only referenced good.v parsed; broken.v never opened even though rtl.f lost it
    assert design.rtl_inputs is not None
    assert set(design.rtl_inputs._parsed) == {(tmp_path / "rtl" / "good.v").resolve()}


def test_module_errors_use_clear_codes(tmp_path: Path):
    _base(tmp_path)
    (tmp_path / "rtl" / "alt.v").write_text("module uart(input x, output y); assign y=x; endmodule\n", encoding="utf-8")
    # unknown module in from file
    (tmp_path / "design" / "bad1.cfg").write_text(
        'ip bad1.u1 : missing from "rtl/multi.v";\n', encoding="utf-8")
    sink = DiagSink()
    design, units = load_project(tmp_path, sink)
    assert any(d.code == "E_UNKNOWN_IP_MODULE" for d in sink.items)
    # duplicate ip path and prefix conflicts
    d = tmp_path / "design"
    (d / "bad1.cfg").unlink()
    (d / "bad2.cfg").write_text(
        'ip bad2.u1 : uart from "rtl/multi.v";\nip bad2.u1 : uart from "rtl/multi.v";\n', encoding="utf-8")
    sink = DiagSink(); load_project(tmp_path, sink)
    assert any(d.code == "E_CFG_DUP" for d in sink.items)
    (d / "bad2.cfg").unlink()
    # same module name referenced from two different RTL files
    (tmp_path / "rtl.f").write_text("rtl/multi.v\nrtl/alt.v\n", encoding="utf-8")
    (d / "dup.cfg").write_text(
        'ip t1.u1 : uart from "rtl/multi.v";\nip t2.u1 : uart from "rtl/alt.v";\n', encoding="utf-8")
    sink = DiagSink(); load_project(tmp_path, sink)
    assert any(d.code == "E_DUP_IP_MODULE" for d in sink.items)
    # choose only alt file for t2 works
    (d / "dup.cfg").write_text('ip t2.u1 : uart from "rtl/alt.v";\n', encoding="utf-8")
    sink = DiagSink(); design, units = load_project(tmp_path, sink)
    assert not [d for d in sink.items if d.severity.value == "error"], [d.format() for d in sink.items]


def test_top_signal_inference_rules_and_errors(tmp_path: Path):
    _base(tmp_path)
    cfg = tmp_path / "design" / "t.cfg"
    # expression context infers top input width; constant output infers width
    cfg.write_text(
        '''ip t.u1 : uart from "rtl/multi.v";
connect t.u1.clk = t.clk;
connect t.u1.rx = {8{t.en}};
connect t.tx = ~t.u1.tx;
connect t.u1.pad = t.pad;
''',
        encoding="utf-8",
    )
    sink = DiagSink(); design, units = load_project(tmp_path, sink, need_flat=True)
    assert not sink.items, [d.format() for d in sink.items]
    ports = {p.name: (p.direction, p.width_expr_text()) for p in units["t"].cfg.top_ports}
    assert ports == {"clk": ("input", ""), "en": ("input", ""), "tx": ("output", ""), "pad": ("inout", "[1:0]")}
    # ambiguous source+sink top signal requires explicit wire/port
    cfg.write_text(
        '''ip t.u1 : uart from "rtl/multi.v";
ip t.u2 : fifo (W = 8) from "rtl/multi.v";
connect t.u1.clk = t.clk;
connect t.u1.rx = t.bus;
connect t.bus = t.u2.q;
connect t.u2.d = t.bus;
connect t.u2.clk = t.clk;
connect t.tx = t.u1.tx;
''',
        encoding="utf-8",
    )
    sink = DiagSink(); load_project(tmp_path, sink)
    assert any(d.code == "E_TOP_SIGNAL_AMBIGUOUS" for d in sink.items)
    # declaring wire resolves it
    cfg.write_text(cfg.read_text(encoding="utf-8") + "wire t.bus [7:0];\n", encoding="utf-8")
    sink = DiagSink(); design, units = load_project(tmp_path, sink, need_flat=True)
    assert not [d for d in sink.items if d.severity.value == "error"], [d.format() for d in sink.items]
    # top signal colliding with direct child instance name
    cfg.write_text(
        '''ip t.u1 : uart from "rtl/multi.v";
connect t.u1.clk = t.u1;
''',
        encoding="utf-8",
    )
    sink = DiagSink(); load_project(tmp_path, sink)
    assert any("conflicts with direct child instance" in d.message for d in sink.items)


def test_instance_block_local_lhs_and_inferred_output_comments(tmp_path: Path):
    _base(tmp_path)
    (tmp_path / "design" / "top.cfg").write_text(
        '''// Per-instance block: LHS is a local port name; outputs stay comments.
ip top.wrap.u1 : uart from "rtl/multi.v" {
    connect clk = top.clk; // input
    connect rx = top.wrap.u2.q; // input [7:0]
    connect pad = top.pad; // inout [1:0]
    // output tx -> top.tx
}
ip top.wrap.u2 : fifo (W = 8) from "rtl/multi.v" {
    connect clk = top.clk; // input
    connect d = top.din; // input [7:0]
    // output q [7:0] -> top.wrap.u1.rx
}
connect top.tx = top.wrap.u1.tx; // output
''',
        encoding="utf-8",
    )
    sink = DiagSink()
    design, units = load_project(tmp_path, sink, need_flat=True)
    assert not [d for d in sink.items if d.severity.value == "error"], [d.format() for d in sink.items]
    refs = [tuple(r.parts) for c in design.top_connections["top"]
            for r in E.collect_refs(c.lhs) if isinstance(r, E.PathRef)]
    assert ("top", "wrap", "u1", "clk") in refs and ("top", "wrap", "u2", "d") in refs
    conns = [(E.render_expr(c.lhs), E.render_expr(c.rhs)) for c in units["top"].cfg.connections]
    assert ("wrap.u1.clk", "top.clk") in conns
    assert ("wrap.u1.rx", "wrap.u2.q") in conns
    assert ("wrap.u1.pad", "top.pad") in conns
    assert ("wrap.u2.d", "top.din") in conns
    assert ("top.tx", "wrap.u1.tx") in conns
    assert ("wrap.u1.rx", "wrap.u2.q") in conns
    # hierarchy prefix on a local LHS inside an ip block is rejected
    (tmp_path / "design" / "bad.cfg").write_text(
        'ip top.u9 : uart from "rtl/multi.v" { connect top.u9.clk = top.clk; }\n', encoding="utf-8")
    sink = DiagSink(); load_project(tmp_path, sink)
    assert any(d.code == "E_CFG_SYNTAX" for d in sink.items)


def test_width_direction_errors_and_report_hash_include_design_and_rtl_f(tmp_path: Path):
    _base(tmp_path)
    cfg = tmp_path / "design" / "t.cfg"
    cfg.write_text(
        '''ip t.u1 : uart from "rtl/multi.v";
ip t.u2 : fifo (W = 4) from "rtl/multi.v";
connect t.u1.clk = t.clk;
connect t.u1.rx = top.nope;
''',
        encoding="utf-8",
    )
    sink = DiagSink(); load_project(tmp_path, sink)
    assert any(d.code == "E_UNKNOWN_TOP" or d.code == "E_UNKNOWN_PATH" for d in sink.items)
    cfg.write_text(
        '''ip t.u1 : uart from "rtl/multi.v";
ip t.u2 : fifo (W = 4) from "rtl/multi.v";
connect t.u1.clk = t.clk;
connect t.u1.rx = t.u2.q;
connect t.u2.d = t.u1.rx;
connect t.tx = t.u1.tx;
''',
        encoding="utf-8",
    )
    sink = DiagSink(); design, units = load_project(tmp_path, sink, need_flat=True)
    assert any(d.code == "E_WIDTH_MISMATCH" for d in sink.items)
    # content hash changes with design cfg and rtl.f text
    h1 = project_content_sha256(tmp_path)
    cfg.write_text(cfg.read_text(encoding="utf-8") + "\n// note\n", encoding="utf-8")
    assert project_content_sha256(tmp_path) != h1
    h2 = project_content_sha256(tmp_path)
    (tmp_path / "rtl.f").write_text((tmp_path / "rtl.f").read_text(encoding="utf-8") + "// changed\n", encoding="utf-8")
    assert project_content_sha256(tmp_path) != h2
