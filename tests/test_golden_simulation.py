"""Independent golden end-to-end simulation with Yosys (optional if installed).

Why: pyslang syntax/semantic compilation proves generated wrappers parse/typecheck,
and our own flattener proves bit-level equivalence, but neither executes the generated
Verilog as an independent simulator would. This test generates wrappers from a cfg,
simulates them with Yosys' ``eval`` pass together with behavioral leaf modules, and
compares outputs against plain Python arithmetic for several input vectors.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.codegen.verilog import render_module
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files

YOSYS = shutil.which("yosys")


LEAF_SIM_RTL = """module leafA #(parameter W = 8) (
    input  wire [W-1:0] a,
    input  wire [W-1:0] b,
    output wire [W-1:0] y
);
    assign y = a ^ b;
endmodule

module leafB (
    input  wire [7:4] a,
    output wire [7:4] y
);
    assign y = ~a;
endmodule
"""

SIM_CFG = """project golden_sim
rtl { file "leaf.v" }
top u_top : Top {
    input  [5:0] ia;
    input  [5:0] ib;
    input  [5:0] ic;
    input        sel;
    output [5:0] oa;
    output [5:0] ob;
    output [7:4] ohi;
}
hierarchy {
    u_w1 : Wrap1 {
        u_w2 : Wrap2 {
            u_l0 : leafA (W = 6);
        }
        u_l1 : leafA (W = 6);
    }
    u_l2 : leafB;
}
connections {
    u_w1.u_w2.u_l0.a = {top.ic[2:0], top.ia[5:3]};
    u_w1.u_w2.u_l0.b = (top.ib << 2) ^ top.ia;
    u_w1.u_l1.a = {top.ia[5:4], {2{top.ib[1:0]}}};
    u_w1.u_l1.b = top.ic ^ 6'h2A;
    u_l2.a = ~top.ic[5:2];
    top.oa = ~u_w1.u_w2.u_l0.y;
    top.ob = top.sel ? u_w1.u_l1.y : ~u_w1.u_l1.y;
    top.ohi = u_l2.y;
}
"""


def _expected(ia: int, ib: int, ic: int, sel: int) -> dict[str, int]:
    def bits(x: int, lo: int, hi: int) -> int:
        return (x >> lo) & ((1 << (hi - lo + 1)) - 1)

    a0 = (bits(ic, 0, 2) << 3) | bits(ia, 3, 5)
    b0 = ((ib << 2) & 0x3F) ^ ia
    y0 = a0 ^ b0
    a1 = (bits(ia, 4, 5) << 4) | (bits(ib, 0, 1) << 2) | bits(ib, 0, 1)
    b1 = ic ^ 0x2A
    y1 = a1 ^ b1
    y_l2 = bits(ic, 2, 5)  # ~(~ic[5:2]) in 4 bits
    return {
        "oa": (~y0) & 0x3F,
        "ob": y1 if sel else (~y1) & 0x3F,
        "ohi": y_l2,
    }


def _build_generated(tmp_path: Path) -> list[Path]:
    (tmp_path / "leaf.v").write_text(LEAF_SIM_RTL, encoding="utf-8")
    (tmp_path / "project.cfg").write_text(SIM_CFG, encoding="utf-8")
    cfg, cdiags = parse_config_file(tmp_path / "project.cfg", root=tmp_path)
    assert cdiags == []
    rtl, _ = parse_rtl_files([(tmp_path / "leaf.v", False)], tmp_path, sink=DiagSink())
    elab = elaborate_config(cfg, rtl, sink=DiagSink())
    errs = [d for d in elab.diagnostics if d.severity.value == "error"]
    assert not errs, [d.format() for d in errs]
    files = []
    for mod in elab.wrapper_modules.values():
        p = tmp_path / f"{mod.name}.v"
        p.write_text(render_module(mod), encoding="utf-8")
        files.append(p)
    return files


@pytest.mark.skipif(YOSYS is None, reason="yosys not installed")
def test_golden_simulation_generated_wrapper_matches_python_model(tmp_path: Path):
    wrapper_files = _build_generated(tmp_path)
    vectors = [
        (0b101010, 0b011001, 0b110011, 1),
        (0b000000, 0b111111, 0b000000, 0),
        (0b111111, 0b000000, 0b101010, 1),
        (0b010101, 0b001100, 0b111100, 0),
    ]
    read_cmds = [f'read_verilog "{tmp_path / "leaf.v"}"']
    read_cmds += [f'read_verilog "{f}"' for f in wrapper_files]
    cmds = read_cmds + ["hierarchy -check -top Top", "proc", "flatten", "opt"]
    for ia, ib, ic, sel in vectors:
        cmds.append(
            f"eval -set ia 6'b{ia:06b} -set ib 6'b{ib:06b} -set ic 6'b{ic:06b} "
            f"-set sel 1'b{sel} -show oa -show ob -show ohi"
        )
    script = "\n".join(cmds)
    p = subprocess.run([YOSYS, "-p", script], cwd=str(tmp_path), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    assert p.returncode == 0, p.stdout[-3000:] + "\n" + p.stderr[-2000:]
    results = re.findall(r"Eval result:\s+\\?([A-Za-z_]\w*)\s*=\s*\d+'([01xz]+)", p.stdout)
    # group in chunks of 3 outputs per eval invocation
    assert len(results) == 3 * len(vectors), p.stdout[-3000:]
    actual = {}
    for k in range(len(vectors)):
        chunk = results[3 * k: 3 * k + 3]
        actual[k] = {name: int(bits, 2) for name, bits in chunk}
    for idx, (ia, ib, ic, sel) in enumerate(vectors):
        exp = _expected(ia, ib, ic, sel)
        assert actual[idx] == exp, (idx, hex(ia), hex(ib), hex(ic), sel, actual[idx], exp)
