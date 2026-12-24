from __future__ import annotations

import shutil
from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.codegen.verilog import render_module
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files

FIX = Path(__file__).parent / "fixtures"

LEAF_RTL = """module L1(output [7:0] q); endmodule
module L2(output [7:0] b_q); endmodule
module src(output [7:0] q); endmodule
module dst(input [7:0] d); endmodule
module leaf(input [7:0] a, output [7:0] y); assign y = a; endmodule
"""


def _parse_elab(tmp_path: Path, cfg_text: str, naming: str = "full"):
    (tmp_path / "leaf.v").write_text(LEAF_RTL, encoding="utf-8")
    header = "project p\n" + (f"naming {naming}\n" if naming else "")
    (tmp_path / "p.cfg").write_text(header + cfg_text, encoding="utf-8")
    cfg, cd = parse_config_file(tmp_path / "p.cfg", root=tmp_path)
    assert not cd, [d.format() for d in cd]
    rtl, rd = parse_rtl_files([(tmp_path / "leaf.v", False)], tmp_path, sink=DiagSink())
    assert not rd, [d.format() for d in rd]
    elab = elaborate_config(cfg, rtl, sink=DiagSink())
    assert not [d for d in elab.diagnostics if d.severity.value == "error"], [d.format() for d in elab.diagnostics]
    return cfg, elab


def test_naming_directive_parse_defaults_and_errors(tmp_path: Path):
    base = 'rtl { file "leaf.v" }\ntop u_top : Top { output [7:0] o; }\nhierarchy { u1 : leaf; }\nconnections { top.o = u1.y; }\n'
    # default full
    d0 = tmp_path / "default"; d0.mkdir()
    cfg, cd = parse_config_file(_write(d0, "project p\n" + base), root=d0)
    assert not cd and cfg.naming == "full"
    # explicit shortest
    d1 = tmp_path / "shortest"; d1.mkdir()
    cfg, cd = parse_config_file(_write(d1, "project p\nnaming shortest\n" + base), root=d1)
    assert not cd and cfg.naming == "shortest"
    # explicit full is accepted, remains default
    d2 = tmp_path / "full"; d2.mkdir()
    cfg, cd = parse_config_file(_write(d2, "project p\nnaming full\n" + base), root=d2)
    assert not cd and cfg.naming == "full"
    # invalid value
    d3 = tmp_path / "bad"; d3.mkdir()
    cfg, cd = parse_config_file(_write(d3, "project p\nnaming compact\n" + base), root=d3)
    assert any(d.code == "E_CFG_SYNTAX" and "naming" in d.message for d in cd), [d.format() for d in cd]
    assert cfg.naming == "full"
    # duplicate directive
    d4 = tmp_path / "dup"; d4.mkdir()
    _, cd = parse_config_file(_write(d4, "project p\nnaming shortest\nnaming full\n" + base), root=d4)
    assert any(d.code == "E_CFG_DUP" and "naming" in d.message for d in cd), [d.format() for d in cd]
    # only allowed in the main config, not in an included fragment
    d5 = tmp_path / "inc"; d5.mkdir()
    (d5 / "frag.cfg").write_text("naming shortest\n", encoding="utf-8")
    p_inc = _write(d5, 'project p\n' + base + 'include "frag.cfg";\n')
    _, cd = parse_config_file(p_inc, root=d5)
    assert any(d.code == "E_CFG_SYNTAX" and "only allowed in the main config file" in d.message for d in cd), [d.format() for d in cd]


def _write(d: Path, text: str) -> Path:
    p = d / "p.cfg"
    p.write_text(text, encoding="utf-8")
    return p


def test_shortest_naming_progressive_prefix_conflicts_and_suffix(tmp_path: Path):
    # 3 nested wrappers whose leaves expose the same port name 'q' driving internal top nets.
    # 'q' is taken first; next root adds nearest instance prefix 'l_q'; third root adds one
    # more path segment 'a3_l_q' instead of a numeric suffix.
    cfg_progressive = """
rtl { file "leaf.v" }
top u_top : Top { output [7:0] oa; output [7:0] ob; output [7:0] oc; }
hierarchy {
  a1 : WA { l : L1; }
  a2 : WB { l : L1; }
  a3 : WC { l : L1; }
  z1 : dst; z2 : dst; z3 : dst;
}
connections {
  z1.d = a1.l.q;
  z2.d = a2.l.q;
  z3.d = a3.l.q;
}
"""
    d = tmp_path / "prog"; d.mkdir()
    cfg, elab = _parse_elab(d, cfg_progressive, "shortest")
    top = elab.wrapper_modules[()]
    assert sorted(w.name for w in top.wires) == ["a3_l_q", "l_q", "q"]
    top_txt = render_module(top)
    assert "wire [7:0] q;" in top_txt and "wire [7:0] l_q;" in top_txt and "wire [7:0] a3_l_q;" in top_txt
    # per-module local naming: each child wrapper keeps its own short local port name 'q'
    for p in (("a1",), ("a2",), ("a3",)):
        mod = elab.wrapper_modules[p]
        assert [port.name for port in mod.ports] == ["q"]
        assert "output wire  [7:0] q" in render_module(mod)
    # full policy keeps full relative-path names at the top scope
    d_full = tmp_path / "prog_full"; d_full.mkdir()
    _, elab_full = _parse_elab(d_full, cfg_progressive, "full")
    assert sorted(w.name for w in elab_full.wrapper_modules[()].wires) == ["a1_l_q", "a2_l_q", "a3_l_q"]

    # conflict until all prefix candidates are used -> deterministic _2 suffix
    cfg_suffix = """
rtl { file "leaf.v" }
top u_top : Top { output [7:0] oa; output [7:0] ob; output [7:0] oc; }
hierarchy {
  u_w : W {
    a : L1;
    b : L1;
    c : L2;
  }
}
connections {
  top.oa = u_w.a.q;
  top.ob = u_w.b.q;
  top.oc = u_w.c.b_q;
}
"""
    d2 = tmp_path / "suffix"; d2.mkdir()
    _, elab2 = _parse_elab(d2, cfg_suffix, "shortest")
    w = elab2.wrapper_modules[("u_w",)]
    assert sorted(p.name for p in w.ports) == ["b_q", "b_q_2", "q"]
    w_txt = render_module(w)
    assert "output wire  [7:0] b_q_2" in w_txt
    assert "b_q_2" in w_txt and "(b_q_2)" in w_txt


def test_shortest_naming_reserves_top_ports_and_cfg_wire_names(tmp_path: Path):
    cfg_text = """
rtl { file "leaf.v" }
top u_top : Top { input [7:0] d; output [7:0] o; }
hierarchy { u_src : src; u_dst : dst; u_src2 : src; u_dst2 : dst; }
connections {
  u_dst.d = u_src.q;
  wire [7:0] bus;
  bus = u_src2.q;
  u_dst2.d = bus;
}
"""
    d = tmp_path / "prio"; d.mkdir()
    _, elab = _parse_elab(d, cfg_text, "shortest")
    top = elab.wrapper_modules[()]
    # top port names fixed; internal wire cannot steal 'd' and falls back to next candidate
    assert sorted(p.name for p in top.ports) == ["d", "o"]
    assert sorted(w.name for w in top.wires) == ["bus", "u_dst_d"]
    txt = render_module(top)
    assert "wire [7:0] bus;" in txt and "wire [7:0] u_dst_d;" in txt
    assert ".d                  (bus)" in txt and ".d                  (u_dst_d)" in txt
    # full naming produces the same names here; top port reservation is not accidental
    d_full = tmp_path / "prio_full"; d_full.mkdir()
    _, elab_full = _parse_elab(d_full, cfg_text, "full")
    assert sorted(w.name for w in elab_full.wrapper_modules[()].wires) == ["bus", "u_dst_d"]


