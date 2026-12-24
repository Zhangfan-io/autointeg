from __future__ import annotations

from pathlib import Path

from autointeg.frontends.config_parser import parse_config_file
from autointeg.ir import expr as E


SAMPLE = """
// sample config
project demo

rtl {
    file "rtl.v"
}

top u_top : Top {
    input clk;
    input [7:0] din;
    output [7:0] dout;
    inout [3:0] gpio;
}

hierarchy {
    u_a : A {
        u_leaf : leaf (W = 8);
        u_leaf2 : leaf;
    }
    u_w : leaf;
}

connections {
    wire [7:0] bus;
    u_a.u_leaf.clk = top.clk;
    u_a.u_leaf.din = {4'hA, {2{2'b01}}};
    bus = u_a.u_leaf.dout;
    top.dout = bus;
    u_a.u_leaf2.din[3:0] = ~top.din[7:4];
    u_a.u_leaf.pad = top.gpio;
    scope u_a {
        u_leaf2.clk = /top.clk;
        u_leaf2.pad = /top.gpio;
    }
}
"""


def test_parse_sample_config(tmp_path: Path):
    cfg_path = tmp_path / "project.cfg"
    cfg_path.write_text(SAMPLE, encoding="utf-8")
    cfg, diags = parse_config_file(cfg_path)
    assert diags == []
    assert cfg.project == "demo"
    assert cfg.top_instance == "u_top" and cfg.top_module == "Top"
    assert [p.direction for p in cfg.top_ports] == ["input", "input", "output", "inout"]
    assert cfg.rtl_files == ["rtl.v"] and cfg.rtl_explicit_files == ["rtl.v"]
    assert len(cfg.hierarchy) == 2
    a = cfg.hierarchy[0]
    assert a.instance_name == "u_a" and a.module_name == "A" and len(a.children) == 2
    assert a.children[0].params["W"].value == 8
    assert cfg.net_decls[0].name == "bus"
    # scope relative and root-absolute paths
    path_conns = [(c.lhs, c.rhs) for c in cfg.connections if isinstance(c.lhs, E.PathRef) and isinstance(c.rhs, E.PathRef)]
    scoped = [(l, r) for l, r in path_conns if l.parts == ("u_a", "u_leaf2", "clk")]
    assert scoped and scoped[0][1].parts == ("top", "clk")
    assert any(l.parts == ("u_a", "u_leaf2", "pad") and r.parts == ("top", "gpio") for l, r in path_conns)


def test_syntax_error_reports_location(tmp_path: Path):
    p = tmp_path / "bad.cfg"
    p.write_text('project demo\nrtl {\n  file "a.v"\n}\nconnections {\n  a.b = ;\n}\n', encoding="utf-8")
    cfg, diags = parse_config_file(p)
    assert any(d.code == "E_CFG_SYNTAX" for d in diags)
    assert diags[0].span is not None and diags[0].span.start.line == 6


def test_scope_and_include(tmp_path: Path):
    (tmp_path / "frag.cfg").write_text("""
hierarchy {
    u_i : Inner {
        u_l : leaf;
    }
}
connections {
    scope u_i {
        u_l.a = /top.in_a;
    }
}
""", encoding="utf-8")
    main = tmp_path / "main.cfg"
    main.write_text("""
project p
rtl { file "a.v" }
top u_top : Top { input [7:0] in_a; }
include "frag.cfg";
connections {
    top.y = /u_i.u_l.y;
}
""", encoding="utf-8")
    cfg, diags = parse_config_file(main, root=tmp_path)
    assert diags == []
    assert len(cfg.hierarchy) == 1 and cfg.hierarchy[0].instance_name == "u_i"
    assert cfg.hierarchy[0].children[0].instance_name == "u_l"
    assert any(c.lhs.parts == ("u_i", "u_l", "a") and c.rhs.parts == ("top", "in_a") for c in cfg.connections)
    assert any(c.lhs.parts == ("top", "y") and c.rhs.parts == ("u_i", "u_l", "y") for c in cfg.connections)


def test_top_block_rejects_reg(tmp_path: Path):
    p = tmp_path / "x.cfg"
    p.write_text('project p\nrtl { file "a.v" }\ntop t : T { output reg y; }\n', encoding="utf-8")
    cfg, diags = parse_config_file(p)
    assert any(d.code == "E_CFG_UNSUPPORTED" for d in diags)
