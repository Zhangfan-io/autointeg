from __future__ import annotations

from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import EndpointKey, flatten_design
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files


def _prep(tmp_path: Path, rtl_text: str, cfg_text: str):
    (tmp_path / "leaf.v").write_text(rtl_text, encoding="utf-8")
    (tmp_path / "p.cfg").write_text(cfg_text, encoding="utf-8")
    cfg, cd = parse_config_file(tmp_path / "p.cfg", root=tmp_path)
    rtl, rd = parse_rtl_files([(tmp_path / "leaf.v", False)], tmp_path, sink=DiagSink())
    elab = elaborate_config(cfg, rtl, sink=DiagSink()) if not cd and not rd else None
    return cfg, rtl, elab, cd, rd


RTL = "module leaf(input [3:0] a, input b, output [3:0] y, inout [1:0] pad); endmodule\n"


def test_unused_top_ports_warn_with_cfg_location_and_inout_connected_is_silent(tmp_path: Path):
    cfg_text = """
project p
rtl { file "leaf.v" }
top u_top : Top {
    input  [3:0] used_in;
    input        unused_in;
    input        unused_clk;
    inout  [1:0] gpio;
    inout  [1:0] unused_gpio;
    output [3:0] y;
}
hierarchy { u1 : leaf; }
connections {
    u1.a = top.used_in;
    u1.b = 1'b0;
    u1.pad = top.gpio;
    top.y = u1.y;
}
"""
    cfg, rtl, elab, cd, rd = _prep(tmp_path, RTL, cfg_text)
    assert not cd and not rd
    ws = [d for d in elab.diagnostics if d.code == "W_UNUSED_TOP_PORT"]
    msgs = sorted(d.message for d in ws)
    assert any("unused_in" in m for m in msgs) and any("unused_clk" in m for m in msgs) and any("unused_gpio" in m for m in msgs), msgs
    assert not any("'used_in'" in m or "'gpio'" in m for m in msgs), msgs
    assert all(d.span is not None and d.span.start.file == "p.cfg" for d in ws), [d.format() for d in ws]
    # completeness warnings from config elaboration carry leaf RTL declaration locations
    assert not [d for d in elab.diagnostics if d.code == "W_INOUT_MULTI_DRIVER"]


def test_inout_multi_endpoint_is_not_a_warning_and_generated_flat_is_clean(tmp_path: Path):
    cfg_text = """
project p
rtl { file "leaf.v" }
top u_top : Top { inout [1:0] gpio; input [3:0] ia; input ib; output [3:0] y; }
hierarchy { u1 : leaf; u2 : leaf; }
connections {
    u1.pad = top.gpio;
    u2.pad = top.gpio;
    u1.a = top.ia; u1.b = top.ib; top.y = u1.y;
    u2.a = top.ia; u2.b = top.ib;
}
"""
    cfg, rtl, elab, cd, rd = _prep(tmp_path, RTL, cfg_text)
    assert not [d for d in elab.diagnostics if d.severity.value == "error"], [d.format() for d in elab.diagnostics]
    codes = {d.code for d in elab.diagnostics}
    assert "W_INOUT_MULTI_DRIVER" not in codes and "E_MULTI_DRIVER" not in codes
    mods = dict(rtl.modules)
    names = set()
    for m in elab.wrapper_modules.values():
        mods[m.name] = m
        names.add(m.name)
    fsink = DiagSink()
    flat = flatten_design(mods, names, cfg.top_module, sink=fsink)
    assert not [d for d in fsink.items if d.code == "W_INOUT_MULTI_DRIVER"]
    grp = set()
    for g in flat.inout_groups:
        if EndpointKey("top", "", "gpio", 0) in g:
            grp = set(g)
    assert EndpointKey("leaf", "u1", "pad", 0) in grp and EndpointKey("leaf", "u2", "pad", 0) in grp


def test_identifier_checks_cover_instances_wrapper_and_keywords(tmp_path: Path):
    for label, body, expected in [
        ("bad-instance", "hierarchy { input : leaf; } connections { }", "E_CFG_SYNTAX"),
        ("bad-wrapper", "hierarchy { u1 : input { u2 : leaf; } } connections { }", "E_CFG_SYNTAX"),
    ]:
        d = tmp_path / label
        d.mkdir()
        cfg = f"""
project p
rtl {{ file "leaf.v" }}
top u_top : Top {{ }}
{body}
"""
        c, r, elab, cd, rd = _prep(d, RTL, cfg)
        all_diags = cd + rd + (elab.diagnostics if elab else [])
        assert any(x.code == expected for x in all_diags), (label, [x.format() for x in all_diags])


def test_no_arbitrary_width_cap_supports_wide_vectors(tmp_path: Path):
    W = 1024
    rtl = f"module leaf(input [{W - 1}:0] a, output [{W - 1}:0] y); endmodule\n"
    cfg = f"""
project p
rtl {{ file "leaf.v" }}
top u_top : Top {{ input [{W - 1}:0] ia; output [{W - 1}:0] o; }}
hierarchy {{ u1 : leaf; }}
connections {{ u1.a = top.ia; top.o = ~u1.y; }}
"""
    c, r, elab, cd, rd = _prep(tmp_path, rtl, cfg)
    assert not [d for d in elab.diagnostics if d.severity.value == "error"]
    from autointeg.codegen.verilog import render_module
    txt = render_module(elab.wrapper_modules[()])
    assert f"[{W - 1}:0]" in txt and "assign" in txt


def test_warning_codes_are_limited_to_defined_integration_completeness_set(tmp_path: Path):
    cfg_text = """
project p
rtl { file "leaf.v" }
top u_top : Top { input [3:0] ia; input ib; output [3:0] y; output [3:0] y2; }
hierarchy { u1 : leaf; u2 : leaf; }
connections { u1.a = top.ia; u1.b = top.ib; top.y = u1.y; u2.a = top.ia; }
"""
    d = tmp_path / "codes"; d.mkdir()
    cfg, rtl, elab, cd, rd = _prep(d, RTL, cfg_text)
    assert not [x for x in elab.diagnostics if x.severity.value == "error"]
    codes = {x.code for x in elab.diagnostics if x.severity.value == "warning"}
    allowed = {"W_UNDRIVEN_INPUT", "W_UNDRIVEN_OUTPUT", "W_UNUSED_TOP_PORT", "W_UNUSED_OUTPUT"}
    assert codes <= allowed, codes
    assert "W_UNDRIVEN_INPUT" in codes and "W_UNDRIVEN_OUTPUT" in codes and "W_UNUSED_OUTPUT" in codes
    for x in elab.diagnostics:
        if x.severity.value == "warning":
            assert x.span is not None, x.format()
