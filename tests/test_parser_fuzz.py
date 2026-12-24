from __future__ import annotations

import random
from pathlib import Path

from autointeg.diagnostics import Diagnostic
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_text
from autointeg.source import LineMap


CFG_SEED = """// fuzz seed
project demo
rtl {
    incdir "inc"
    define WIDE = 1
    file "a.v"
}
top u_top : Top {
    input [7:0] i;
    output [3:0] o;
    inout [1:0] gpio;
}
hierarchy {
    u_a : A {
        u_leaf : leaf (W = 8);
    }
    u_w : leaf;
}
connections {
    wire [7:0] bus;
    scope u_a.u_b {
        u_l.a = /top.i;
    }
    u_a.u_leaf.a = {top.i[7:4], top.i[3:0]};
    bus = u_a.u_leaf.y;
    top.o = bus[4 +: 4];
    u_a.u_leaf.pad = top.gpio;
}
include "frag.cfg";
"""

FRAG_SEED = """hierarchy {
    u_c : leaf;
}
connections {
    top.o = 4'b0;
}
"""

VERILOG_SEED = """`include "defs.vh"
module leaf #(parameter W = 8, parameter int N = 2) (
    input logic clk,
    input wire [W-1:0] a, b,
    output reg [W-1:0] y,
    inout wire [7:0] pad
);
    wire [3:0] w;
    assign w = a[3:0];
    sub #(.P(1), 2) u_sub (.clk(clk), .d({~a[0], 1'b0}), .q(y), .z());
endmodule
"""

TOKEN_JUNK = ["{", "}", "(", ")", "[", "]", ";", ":", "=", ",", "\"", "//", "/*", "`", "~", ".", "@", "$", "\n"]


def _mutate(text: str, rng: random.Random) -> str:
    op = rng.randrange(6)
    if not text:
        return text
    if op == 0:  # truncate
        return text[: rng.randrange(len(text) + 1)]
    if op == 1:  # delete slice
        a = rng.randrange(len(text))
        b = min(len(text), a + rng.randint(1, 12))
        return text[:a] + text[b:]
    if op == 2:  # replace char
        i = rng.randrange(len(text))
        return text[:i] + rng.choice(TOKEN_JUNK + list("abcXYZ019_'\t")) + text[i + 1:]
    if op == 3:  # insert junk
        i = rng.randrange(len(text) + 1)
        return text[:i] + rng.choice(TOKEN_JUNK) + text[i:]
    if op == 4:  # duplicate slice
        a = rng.randrange(len(text))
        b = min(len(text), a + rng.randint(1, 30))
        return text[:b] + text[a:b] + text[b:]
    # swap two lines
    lines = text.splitlines(keepends=True)
    if len(lines) >= 2:
        i, j = rng.sample(range(len(lines)), 2)
        lines[i], lines[j] = lines[j], lines[i]
    return "".join(lines)


def test_config_parser_fuzz_never_crashes(tmp_path: Path):
    rng = random.Random(12345)
    cfg_path = tmp_path / "project.cfg"
    (tmp_path / "frag.cfg").write_text(FRAG_SEED, encoding="utf-8")
    for i in range(300):
        mutated = _mutate(CFG_SEED, rng)
        cfg_path.write_text(mutated, encoding="utf-8")
        try:
            cfg, diags = parse_config_file(cfg_path, root=tmp_path, sink=None) if False else parse_config_file(cfg_path, root=tmp_path)
        except Exception as exc:  # pragma: no cover
            raise AssertionError(f"fuzz case {i} crashed: {type(exc).__name__}: {exc}\n---\n{mutated}") from exc
        assert isinstance(diags, list)
        assert all(isinstance(d, Diagnostic) for d in diags)
        for d in diags:
            assert d.code and d.message


def test_config_parser_fuzz_with_surrounding_files(tmp_path: Path):
    # same mutations but ensures includes/fragments exist so more syntax paths are exercised
    rng = random.Random(999)
    cfg_path = tmp_path / "project.cfg"
    (tmp_path / "frag.cfg").write_text(FRAG_SEED, encoding="utf-8")
    for i in range(200):
        mutated = _mutate(CFG_SEED, rng)
        cfg_path.write_text(mutated, encoding="utf-8")
        try:
            cfg, diags = parse_config_file(cfg_path, root=tmp_path)
        except Exception as exc:  # pragma: no cover
            raise AssertionError(f"fuzz case {i} crashed: {type(exc).__name__}: {exc}\n---\n{mutated}") from exc
        assert isinstance(diags, list)


def test_rtl_frontend_fuzz_never_crashes():
    rng = random.Random(54321)
    for i in range(200):
        mutated = _mutate(VERILOG_SEED, rng)
        try:
            rtl, diags = parse_rtl_text(mutated, LineMap(mutated, "fuzz.sv"), parse_body=bool(i % 2))
        except Exception as exc:  # pragma: no cover
            raise AssertionError(f"fuzz case {i} crashed: {type(exc).__name__}: {exc}\n---\n{mutated}") from exc
        assert all(isinstance(d, Diagnostic) for d in diags)
