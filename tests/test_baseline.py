from __future__ import annotations

import json
from pathlib import Path

import pytest

from autointeg.analysis.baseline import (
    BaselineError,
    compare_snapshots,
    decode_baseline,
    encode_baseline,
    load_baseline,
    snapshot_from_flat,
)
from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import flatten_design
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files

LEAF = """module leaf(input [3:0] a, input [3:0] b, output [3:0] y);
  assign y = a ^ b;
endmodule
module src(output [3:0] q); assign q = 4'hA; endmodule
module dst(input [3:0] d); endmodule
"""


def _flat(tmp_path: Path, cfg_text: str):
    (tmp_path / "leaf.v").write_text(LEAF, encoding="utf-8")
    (tmp_path / "p.cfg").write_text(cfg_text, encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "p.cfg", root=tmp_path)
    assert not [d for d in cdiags if d.severity.value == "error"]
    rtl, rdiags = parse_rtl_files([(tmp_path / "leaf.v", False)], tmp_path, sink=DiagSink())
    assert not [d for d in rdiags if d.severity.value == "error"]
    elab = elaborate_config(cfg, rtl, sink=DiagSink())
    assert not [d for d in elab.diagnostics if d.severity.value == "error"], [d.format() for d in elab.diagnostics]
    mods = dict(rtl.modules)
    names = set()
    for m in elab.wrapper_modules.values():
        mods[m.name] = m
        names.add(m.name)
    flat = flatten_design(mods, names, cfg.top_module, sink=DiagSink())
    assert not [d for d in flat.diagnostics if d.severity.value == "error"]
    return flat


BASE_CFG = """
project base
rtl { file "leaf.v" }
top u_top : Top {
    input  [3:0] ia;
    input  [3:0] ib;
    output [3:0] o;
}
hierarchy { u_w : OldWrap { u1 : leaf; } }
connections {
    u_w.u1.a = {top.ia[1:0], top.ib[3:2]};
    u_w.u1.b = top.ib ^ top.ia;
    top.o = u_w.u1.y;
}
"""

REFACTOR_CFG = """
project base
rtl { file "leaf.v" }
top u_top : Top {
    output [3:0] o;
    input  [3:0] ib;
    input  [3:0] ia;
}
hierarchy { u_w : RenamedWrap { u1 : leaf; } }
connections {
    wire [3:0] my_alias;
    u_w.u1.a = {top.ia[1:0], top.ib[3:2]};
    u_w.u1.b = top.ia ^ top.ib;
    my_alias = u_w.u1.y;
    top.o = my_alias;
}
"""


def test_baseline_is_name_and_wrapper_structure_independent(tmp_path: Path):
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    d1.mkdir(); d2.mkdir()
    f1 = _flat(d1, BASE_CFG)
    f2 = _flat(d2, REFACTOR_CFG)
    old = snapshot_from_flat(f1, "Top")
    new = snapshot_from_flat(f2, "Top")
    rep = compare_snapshots(old, new)
    assert rep.equivalent, [d.to_dict() for d in rep.differences[:5]]
    assert rep.compared_points == 12  # 4 bits leaf.a + 4 bits leaf.b + 4 bits top.o
    # encoded baseline decodes to an equivalent semantic snapshot
    text = encode_baseline(old)
    assert text == encode_baseline(old)
    decoded = decode_baseline(text)
    rep2 = compare_snapshots(decoded, new)
    assert rep2.equivalent, [d.to_dict() for d in rep2.differences[:5]]
    (d1 / "b.json").write_text(text, encoding="utf-8")
    assert compare_snapshots(load_baseline(d1 / "b.json"), new).equivalent


def test_baseline_detects_driver_changes_and_parameters(tmp_path: Path):
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    d1.mkdir(); d2.mkdir()
    f1 = _flat(d1, BASE_CFG)
    changed = BASE_CFG.replace("top.o = u_w.u1.y;", "top.o = ~u_w.u1.y;")
    f2 = _flat(d2, changed)
    rep = compare_snapshots(snapshot_from_flat(f1, "Top"), snapshot_from_flat(f2, "Top"))
    assert not rep.equivalent
    assert sum(1 for d in rep.differences if d.kind == "changed_driver") == 4
    assert rep.compared_points == 12  # 4 a + 4 b + 4 o
    assert all("u_w.u1.y" in str(d.old) and "~" in str(d.new) for d in rep.differences)


def test_baseline_compact_size_scales_linearly(tmp_path: Path):
    def make(n: int, dirname: str):
        d = tmp_path / dirname
        d.mkdir()
        (d / "leaf.v").write_text(
            "module leaf(input [15:0] a, input [15:0] b, output [15:0] y); endmodule\n", encoding="utf-8")
        lines = ["project p", 'rtl { file "leaf.v" }', "top t : Top {"]
        for i in range(n):
            lines += [f"    input  [15:0] ia{i};", f"    input  [15:0] ib{i};", f"    output [15:0] o{i};"]
        lines.append("}")
        lines.append("hierarchy {")
        for i in range(n):
            w = "W0" if i == 0 else f"W{i}"
            if i == 0:
                lines.append(f"    u{i} : {w} {{ l : leaf; }}")
            else:
                lines.append(f"    u{i} : {w} {{ l : leaf; }}")
        lines.append("}")
        lines.append("connections {")
        for i in range(n):
            lines.append(f"    u{i}.l.a = {{top.ia{i}[7:0], top.ib{i}[7:0]}};")
            lines.append(f"    u{i}.l.b = top.ia{i} ^ top.ib{i};")
            lines.append(f"    top.o{i} = ~u{i}.l.y;")
        lines.append("}")
        (d / "p.cfg").write_text("\n".join(lines), encoding="utf-8")
        cfg, cd = parse_config_file(d / "p.cfg", root=d)
        assert not cd, [x.format() for x in cd]
        rtl, rd = parse_rtl_files([(d / "leaf.v", False)], d, sink=DiagSink())
        assert not rd
        elab = elaborate_config(cfg, rtl, sink=DiagSink())
        assert not [x for x in elab.diagnostics if x.severity.value == "error"], [x.format() for x in elab.diagnostics[:3]]
        mods = dict(rtl.modules)
        names = set()
        for m in elab.wrapper_modules.values():
            mods[m.name] = m
            names.add(m.name)
        flat = flatten_design(mods, names, cfg.top_module, sink=DiagSink())
        text = encode_baseline(snapshot_from_flat(flat, cfg.top_module))
        assert decode_baseline(text)
        return text

    t20 = make(20, "n20")
    t40 = make(40, "n40")
    # 20 leaves x (16*3 bits) = 960 endpoint bits; keep the encoding compact and linear
    assert len(t20.encode("utf-8")) < 120_000
    assert len(t40.encode("utf-8")) < len(t20.encode("utf-8")) * 2.6
    # no pretty-printing whitespace / duplicate key bloat
    data = json.loads(t20)
    assert data["schema"] == "autointeg.baseline/1"
    assert t20.count("\n") == 1


def test_baseline_rejects_bad_inputs(tmp_path: Path):
    for text in ("not json", "{}", json.dumps({"schema": "x"}), json.dumps({"schema": "autointeg.baseline/1"})):
        with pytest.raises(BaselineError):
            decode_baseline(text)
    with pytest.raises(BaselineError):
        load_baseline(tmp_path / "nope.json")
