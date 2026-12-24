from __future__ import annotations

from pathlib import Path

from autointeg.frontends.rtl_frontend import parse_rtl_file, parse_rtl_text
from autointeg.source import LineMap

FIX = Path(__file__).parent / "fixtures"


def test_parse_legacy_leaves():
    leg = FIX / "legacy_demo"
    m, ds = parse_rtl_file(leg / "uart.v", root=leg, parse_body=False)
    assert ds == []
    mod = m.modules["uart"]
    ports = {p.name: (p.direction, p.net_type) for p in mod.ports}
    assert ports["pclk"] == ("input", "wire")
    assert ports["uart_tx"] == ("output", "reg")
    assert mod.ports[2].name == "uart_to_timer"
    assert [p.name for p in mod.ports] == ["pclk", "uart_phantom", "uart_to_timer", "uart_rx", "uart_tx", "signal1", "signal2", "signal3", "no_use_test"]

    pm, d2 = parse_rtl_file(leg / "PinMux.v", root=leg, parse_body=False)
    assert d2 == []
    assert [(p.name, p.direction) for p in pm.modules["PinMux"].ports] == [("uart_rx", "output"), ("uart_tx", "input")]


def test_invalid_timer_reports_syntax_error():
    p = FIX / "invalid_timer" / "timer.v"
    m, ds = parse_rtl_file(p, root=p.parent, parse_body=False)
    errs = [d for d in ds if d.code == "E_RTL_SYNTAX"]
    assert errs and errs[0].severity.value == "error"
    assert errs[0].span is not None and errs[0].span.start.line > 0
    assert "';'" in errs[0].message or "';'" in errs[0].message.lower() or "expected" in errs[0].message.lower()


def test_parse_legacy_wrappers_structure():
    leg = FIX / "legacy_demo" / "output_verilog"
    m, ds = parse_rtl_file(leg / "ApbTop.v", root=leg.parent, parse_body=True)
    assert ds == []
    mod = m.modules["ApbTop"]
    assert [p.name for p in mod.ports] == ["u_PinMux_uart_rx", "uart1_uart_tx", "u_rstn_gen_pclk"]
    assert [(i.module_type, i.instance_name, len(i.connections)) for i in mod.instances] == [("uart", "uart1", 9), ("timer", "timer1", 9), ("uart", "uart2", 6)]
    assert len(mod.wires) == 8


def test_parse_sv_vectors_and_params():
    text = """
module timer #(parameter int W = 8, localparam L = W-1) (
    input logic clk,
    input wire [W-1:0] a, b,
    output logic [3:0] y,
    inout wire [7:0] pad
);
    logic [3:0] w;
    assign w = a[3:0];
    uart #(.P(1)) u_uart (.clk(clk), .d({~a[0], 1'b0}), .q(y), .z());
endmodule
"""
    m, ds = parse_rtl_text(text, LineMap(text, "sv_test.sv"))
    assert ds == []
    mod = m.modules["timer"]
    assert [(p.name, p.direction) for p in mod.ports] == [("clk", "input"), ("a", "input"), ("b", "input"), ("y", "output"), ("pad", "inout")]
    assert [p.kind for p in mod.params] == ["parameter", "localparam"]
    # inherited range/width for 'b' is preserved as [W-1:0] expression
    b = mod.ports[2]
    assert b.range_expr is not None and b.range_expr[0].to_dict()["kind"] == "binary"
    ins = mod.instances[0]
    assert ins.module_type == "uart" and ins.instance_name == "u_uart" and "P" in ins.parameter_overrides
    concat_conn = [c for c in ins.connections if c.port_name == "d"][0]
    assert isinstance(concat_conn.expr, type(concat_conn.expr)) and concat_conn.expr.to_dict()["kind"] == "concat"


def test_parse_sv_interface_port_is_diagnosed():
    text = "interface bus_if; logic valid; endinterface\nmodule m (bus_if bus); endmodule\n"
    m, ds = parse_rtl_text(text, LineMap(text, "if.sv"))
    assert any(d.code == "E_UNSUPPORTED_SV_PORT" for d in ds)


def test_parse_sv_named_struct_and_type_param_ports():
    text = """
package p;
typedef struct packed { logic [7:0] a; logic b; } t_s;
endpackage
module m #(parameter type T = logic [3:0], parameter int W = 8) (
    input p::t_s s,
    input T t,
    output logic [W-1:0] d
);
endmodule
"""
    m, ds = parse_rtl_text(text, LineMap(text, "sem.sv"))
    assert not [d for d in ds if d.code.startswith("E_")], [d.format() for d in ds]
    mod = m.modules["m"]
    by_name = {p.name: p for p in mod.ports}
    assert by_name["s"].type_kind == "vector"
    assert by_name["s"].range_expr is not None
    msb, lsb = by_name["s"].range_expr
    assert msb.value == 8 and lsb.value == 0      # struct packed: 8 + 1 = 9 bits
    assert by_name["t"].type_kind == "vector" and by_name["t"].range_expr[0].value == 3
    assert by_name["d"].range_expr is not None    # ordinary parameterized vector still expression-based
    tparam = [p for p in mod.params if p.name == "T"]
    assert tparam and tparam[0].kind == "type_parameter"


def test_cross_file_package_typedef(tmp_path: Path):
    from autointeg.frontends.rtl_frontend import parse_rtl_files
    from autointeg.diagnostics import DiagSink
    (tmp_path / "pkg.sv").write_text("package mypkg; typedef struct packed { logic [11:0] a; logic [3:0] b; } bus_t; endpackage\n", encoding="utf-8")
    (tmp_path / "mod.sv").write_text("module consumer (input mypkg::bus_t bus, output logic ok); endmodule\n", encoding="utf-8")
    rtl, ds = parse_rtl_files([(tmp_path / "pkg.sv", False), (tmp_path / "mod.sv", False)], tmp_path, sink=DiagSink())
    assert not [d for d in ds if d.code.startswith("E_")], [d.format() for d in ds]
    port = rtl.modules["consumer"].port("bus")
    assert port is not None and port.type_kind == "vector"
    assert port.range_expr[0].value == 15 and port.range_expr[1].value == 0


def test_non_ansi_body_parameter_in_header_only_mode():
    text = """module n (a, y);
  parameter W = 8;
  localparam L = W - 1;
  input [W-1:0] a;
  output [L:0] y;
endmodule
"""
    for parse_body in (True, False):
        m, ds = parse_rtl_text(text, LineMap(text, "pn.v"), parse_body=parse_body)
        assert not [d for d in ds if d.severity.value == "error"], [d.format() for d in ds]
        mod = m.modules["n"]
        assert [p.name for p in mod.params] == ["W", "L"]
        assert [(p.name, p.direction) for p in mod.ports] == [("a", "input"), ("y", "output")]
        assert mod.ports[0].range_expr[0].to_dict()["kind"] == "binary"


def test_preprocessor_include_and_define(tmp_path: Path):
    (tmp_path / "incdir").mkdir()
    (tmp_path / "incdir" / "inc.vh").write_text(
        "`ifdef FAST\n`define WIDTH 12\n`else\n`define WIDTH 4\n`endif\n", encoding="utf-8")
    top = tmp_path / "top.sv"
    text = '`include "inc.vh"\nmodule m (input [`WIDTH-1:0] a, output y); endmodule\n'
    top.write_text(text, encoding="utf-8")
    from autointeg.ir import expr as E
    m, ds = parse_rtl_text(text, LineMap(text, "top.sv"), include_paths=[str(tmp_path / "incdir")],
                           defines=[("FAST", "1")], source_path=str(top))
    assert not [d for d in ds if d.code.startswith("E_")], [d.format() for d in ds]
    a = m.modules["m"].port("a")
    assert a is not None and a.range_expr is not None
    assert E.eval_const(a.range_expr[0], {}) == 11 and E.eval_const(a.range_expr[1], {}) == 0
    # without the define the other include branch gives width 4
    m2, ds2 = parse_rtl_text(text, LineMap(text, "top.sv"), include_paths=[str(tmp_path / "incdir")],
                             defines=[], source_path=str(top))
    assert not [d for d in ds2 if d.code.startswith("E_")], [d.format() for d in ds2]
    a2 = m2.modules["m"].port("a")
    assert a2 is not None and a2.range_expr is not None
    assert E.eval_const(a2.range_expr[0], {}) == 3 and E.eval_const(a2.range_expr[1], {}) == 0


def test_non_ansi_header():
    text = "module n (clk, d, q, pad);\n input clk;\n input [7:0] d;\n output [7:0] q;\n inout pad;\nendmodule\n"
    # header-only mode (used for leaf RTL) must still resolve non-ANSI body declarations
    for parse_body in (True, False):
        m, ds = parse_rtl_text(text, LineMap(text, "non.v"), parse_body=parse_body)
        assert ds == []
        mod = m.modules["n"]
        assert [(p.name, p.direction) for p in mod.ports] == [("clk", "input"), ("d", "input"), ("q", "output"), ("pad", "inout")]
        assert mod.ports[0].range_expr is None and mod.ports[3].range_expr is None
        assert mod.ports[1].range_expr[0].value == 7 and mod.ports[1].range_expr[1].value == 0
        assert mod.ports[2].range_expr[0].value == 7 and mod.ports[2].range_expr[1].value == 0
