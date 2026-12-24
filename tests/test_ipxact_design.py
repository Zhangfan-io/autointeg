# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Tests for IP-XACT 2014 design export (private feature/ipxact branch)."""
from __future__ import annotations

import shutil
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from autointeg.cli import main as cli_main
from autointeg.diagnostics import DiagSink
from autointeg.ipxact import IPXACT_2014_NS
from autointeg.ipxact.design import _classify_cfg_expr
from autointeg.ir import expr as E
from autointeg.service import build_project, export_ipxact, load_project

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo_soc"
NS = {"ipxact": IPXACT_2014_NS}
Q = lambda tag: f"{{{IPXACT_2014_NS}}}{tag}"  # noqa: E731

EXPECTED_COMPONENTS = [
    "demo_soc",
    "demo_soc__h_u_periph",
    "demo_soc__h_u_subsys",
    "gpio_ctrl",
    "pwm_ctrl",
    "spi_ctrl",
    "sync_fifo",
    "timer_ctrl",
    "uart_ctrl",
]

RTL = {
    "sink8.v": "module sink8(input wire [7:0] a, output wire [7:0] y); assign y = a; endmodule\n",
    "src8.v": "module src8(input wire [7:0] d, output wire [7:0] q); assign q = d; endmodule\n",
    "sink4.v": "module sink4(input wire [3:0] a, output wire [3:0] y); assign y = a; endmodule\n",
    "sink2.v": "module sink2(input wire [1:0] a, output wire [1:0] y); assign y = a; endmodule\n",
    "sink1.v": "module sink1(input wire en, output wire q); assign q = en; endmodule\n",
    "src1.v": "module src1(input wire d, output wire q); assign q = d; endmodule\n",
    "param_sink.v": ("module param_sink #(parameter WIDTH = 4)"
                     "(input wire [3:0] a, output wire [3:0] y); assign y = a; endmodule\n"),
}


def _copy_demo(tmp_path: Path, name: str = "proj") -> Path:
    dst = tmp_path / name
    shutil.copytree(
        DEMO, dst,
        ignore=shutil.ignore_patterns("out", ".autointeg", "__pycache__", ".pytest_cache"),
    )
    return dst


def _write_project(tmp_path: Path, cfg: str, *, name: str = "proj",
                   rtl_names: tuple[str, ...] = tuple(RTL)) -> Path:
    proj = tmp_path / name
    if proj.exists():
        shutil.rmtree(proj)
    (proj / "rtl").mkdir(parents=True)
    (proj / "design").mkdir()
    for fname in rtl_names:
        (proj / "rtl" / fname).write_text(RTL[fname], encoding="utf-8")
    (proj / "rtl.f").write_text("".join(f"rtl/{f}\n" for f in rtl_names), encoding="utf-8")
    (proj / "design" / "top.cfg").write_text(textwrap.dedent(cfg), encoding="utf-8")
    return proj


def _parse(path: Path) -> ET.Element:
    root = ET.parse(path).getroot()
    assert root.tag == Q("design")
    return root


def _connections(root: ET.Element) -> list[dict]:
    out = []
    for c in root.findall("ipxact:adHocConnections/ipxact:adHocConnection", NS):
        tied = c.findtext("ipxact:tiedValue", namespaces=NS)
        refs = []
        for pr in c.find("ipxact:portReferences", NS):
            tag = pr.tag.split("}")[1]
            rng_el = pr.find("ipxact:partSelect/ipxact:range", NS)
            if rng_el is None:
                rng = None
            else:
                rng = (int(rng_el.findtext("ipxact:left", namespaces=NS)),
                       int(rng_el.findtext("ipxact:right", namespaces=NS)))
            refs.append((tag, pr.attrib.get("componentRef"), pr.attrib["portRef"], rng))
        out.append({
            "name": c.findtext("ipxact:name", namespaces=NS),
            "tied": int(tied) if tied is not None else None,
            "refs": refs,
        })
    return out


def _instances(root: ET.Element) -> list[tuple[str, dict[str, str]]]:
    out = []
    for inst in root.findall("ipxact:componentInstances/ipxact:componentInstance", NS):
        name = inst.findtext("ipxact:instanceName", namespaces=NS)
        ref = inst.find("ipxact:componentRef", NS)
        assert ref is not None
        out.append((name, dict(ref.attrib)))
    return out


# ---------------------------------------------------------------------------
# demo_soc design
# ---------------------------------------------------------------------------

def test_demo_soc_design_structure_instances_and_connections(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "out"
    res = export_ipxact(proj, out, include_design=True)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["components"] == EXPECTED_COMPONENTS
    assert res["designs"] == ["demo_soc"]
    assert res["design_files"] == ["demo_soc.design.xml"]
    assert res["component_refs"] == 2
    assert res["connections"] == 28
    assert res["skipped"] == []
    assert res["diagnostics"] == []
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [f"{n}.xml" for n in EXPECTED_COMPONENTS] + ["demo_soc.design.xml"]
    )

    root = _parse(out / "demo_soc.design.xml")
    assert root.findtext("ipxact:vendor", namespaces=NS) == "zhangfan.io"
    assert root.findtext("ipxact:library", namespaces=NS) == "autointeg"
    assert root.findtext("ipxact:name", namespaces=NS) == "demo_soc"
    assert root.findtext("ipxact:version", namespaces=NS) == "1.0"

    insts = _instances(root)
    assert [name for name, _attrs in insts] == ["u_periph", "u_subsys"]
    assert insts[0][1] == {"vendor": "zhangfan.io", "library": "autointeg",
                           "name": "demo_soc__h_u_periph", "version": "1.0"}
    assert insts[1][1] == {"vendor": "zhangfan.io", "library": "autointeg",
                           "name": "demo_soc__h_u_subsys", "version": "1.0"}
    for _name, attrs in insts:
        assert attrs["name"] in res["components"]

    conns = _connections(root)
    assert len(conns) == 28
    assert [c["name"] for c in conns] == [f"conn_{i}" for i in range(1, 29)]
    assert all(c["tied"] is None for c in conns)
    for c in conns:
        assert len(c["refs"]) >= 2
        # IP-XACT portReferences choice: internal refs first, then external refs.
        kinds = [r[0] for r in c["refs"]]
        assert kinds == sorted(kinds, key=lambda k: 0 if k == "internalPortReference" else 1)
        for _tag, _comp, _port, rng in c["refs"]:
            assert rng is None  # demo_soc uses only whole-port connections

    def ext_conn(port: str) -> dict:
        hits = [c for c in conns
                if any(r[0] == "externalPortReference" and r[2] == port for r in c["refs"])]
        assert len(hits) == 1, port
        return hits[0]

    assert ext_conn("clk")["refs"] == [
        ("internalPortReference", "u_periph", "u_gpio_clk", None),
        ("internalPortReference", "u_subsys", "u_fifo_clk", None),
        ("externalPortReference", None, "clk", None),
    ]
    assert ext_conn("rst_n")["refs"] == [
        ("internalPortReference", "u_periph", "u_gpio_rst_n", None),
        ("internalPortReference", "u_subsys", "u_fifo_rst_n", None),
        ("externalPortReference", None, "rst_n", None),
    ]
    assert ext_conn("gpio_pad")["refs"] == [
        ("internalPortReference", "u_periph", "u_gpio_pad", None),
        ("externalPortReference", None, "gpio_pad", None),
    ]
    assert ext_conn("uart_tx_data")["refs"] == [
        ("internalPortReference", "u_subsys", "u_fifo_din", None),
        ("externalPortReference", None, "uart_tx_data", None),
    ]

    # Every port of every directly instantiated wrapper is connected exactly once,
    # and every top port appears exactly once (design matches the top wrapper).
    sink = DiagSink()
    _design, units = load_project(proj, sink, elaborate=True, need_flat=False)
    assert not sink.items
    top_mod = units["demo_soc"].elab.wrapper_modules[()]
    expected_internal = set()
    for inst_name in ("u_periph", "u_subsys"):
        wm = units["demo_soc"].elab.wrapper_modules[(inst_name,)]
        for pd in wm.ports:
            expected_internal.add((inst_name, pd.name))
    got_internal = [(r[1], r[2]) for c in conns for r in c["refs"]
                    if r[0] == "internalPortReference"]
    assert len(got_internal) == len(set(got_internal))
    assert set(got_internal) == expected_internal
    got_external = [r[2] for c in conns for r in c["refs"]
                    if r[0] == "externalPortReference"]
    assert len(got_external) == len(set(got_external))
    assert set(got_external) == {p.name for p in top_mod.ports}


def test_design_is_deterministic_and_does_not_change_default_build(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out1, out2 = tmp_path / "out1", tmp_path / "out2"
    r1 = export_ipxact(proj, out1, include_design=True)
    r2 = export_ipxact(proj, out2, include_design=True)
    assert r1["ok"] and r2["ok"]
    for name in ("demo_soc.design.xml",):
        data1 = (out1 / name).read_bytes()
        data2 = (out2 / name).read_bytes()
        assert data1 == data2
        assert data1.startswith(b'<?xml version="1.0" encoding="UTF-8"?>\n')
        assert b"\r\n" not in data1
        assert data1.endswith(b"\n")

    # Default component-only export is unchanged: no design file, no design keys.
    out3 = tmp_path / "out3"
    r3 = export_ipxact(proj, out3)
    assert r3["ok"] is True
    assert "designs" not in r3 and "skipped" not in r3
    assert sorted(p.name for p in out3.iterdir()) == sorted(f"{n}.xml" for n in EXPECTED_COMPONENTS)

    # Default build outputs, manifest and build-state are untouched by design export.
    first = build_project(proj)
    assert first["ok"] is True
    out = proj / "out"
    before = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    manifest_before = (out / ".autointeg-manifest.json").read_bytes()
    state_before = (proj / ".autointeg" / "build-state.json").read_bytes()

    res = export_ipxact(proj, include_design=True)
    assert res["ok"] is True
    assert (out / "ipxact" / "demo_soc.design.xml").is_file()
    assert (out / "ipxact" / "demo_soc.xml").is_file()
    assert (out / ".autointeg-manifest.json").read_bytes() == manifest_before
    assert (proj / ".autointeg" / "build-state.json").read_bytes() == state_before
    after_export = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*")
                    if p.is_file() and not p.relative_to(out).as_posix().startswith("ipxact/")}
    assert after_export == before

    second = build_project(proj)
    assert second["ok"] is True
    assert second["files"] == {"generated": 18, "changed": 0, "unchanged": 18, "removed": 0}
    assert (out / ".autointeg-manifest.json").read_bytes() == manifest_before
    assert (out / "ipxact" / "demo_soc.design.xml").is_file()
    after_rebuild = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*")
                     if p.is_file() and not p.relative_to(out).as_posix().startswith("ipxact/")}
    assert after_rebuild == before


# ---------------------------------------------------------------------------
# Supported simple connections: slices, part-select, constants, wires
# ---------------------------------------------------------------------------

def test_supported_slice_const_wire_connections(tmp_path: Path):
    cfg = """\
    port top.p input [7:0];
    wire top.w [7:0];
    ip top.u_sink4 : sink4 from "rtl/sink4.v" {
      connect a = top.p[7:4];
    }
    ip top.u_sink2 : sink2 from "rtl/sink2.v" {
      connect a = top.p[3:2];
    }
    ip top.u_sink1 : sink1 from "rtl/sink1.v" {
      connect en = 1'b1;
    }
    ip top.u_src8 : src8 from "rtl/src8.v" {
      connect d = top.p;
    }
    ip top.u_sink8 : sink8 from "rtl/sink8.v" {
      connect a = top.w;
    }
    connect top.w = top.u_src8.q;
    connect top.y = top.u_sink4.y;
    connect top.y2 = top.u_sink2.y;
    connect top.y1 = top.u_sink1.q;
    connect top.y8 = top.u_sink8.y;
    connect top.tie = 1'b0;
    """
    proj = _write_project(tmp_path, cfg)
    out = tmp_path / "out"
    res = export_ipxact(proj, out, include_design=True)
    assert res["ok"] is True, [d.format() for d in res["diagnostics"]]
    assert res["designs"] == ["top"]
    assert res["component_refs"] == 5
    assert res["connections"] == 10
    assert res["skipped"] == []

    root = _parse(out / "top.design.xml")
    insts = _instances(root)
    assert [n for n, _a in insts] == ["u_sink1", "u_sink2", "u_sink4", "u_sink8", "u_src8"]
    assert [a["name"] for _n, a in insts] == ["sink1", "sink2", "sink4", "sink8", "src8"]

    conns = _connections(root)
    assert len(conns) == 10
    got = {(c["tied"], tuple(c["refs"])) for c in conns}
    expected = {
        # p[7:4] feeds u_sink4.a and the same bits of u_src8.d
        (None, (("internalPortReference", "u_sink4", "a", None),
                ("internalPortReference", "u_src8", "d", (7, 4)),
                ("externalPortReference", None, "p", (7, 4)))),
        # p[3:2] feeds u_sink2.a and the same bits of u_src8.d
        (None, (("internalPortReference", "u_sink2", "a", None),
                ("internalPortReference", "u_src8", "d", (3, 2)),
                ("externalPortReference", None, "p", (3, 2)))),
        # p[1:0] only reaches the low bits of u_src8.d
        (None, (("internalPortReference", "u_src8", "d", (1, 0)),
                ("externalPortReference", None, "p", (1, 0)))),
        # internal wire w: u_src8.q drives u_sink8.a (no boundary port involved)
        (None, (("internalPortReference", "u_sink8", "a", None),
                ("internalPortReference", "u_src8", "q", None))),
        (None, (("internalPortReference", "u_sink4", "y", None),
                ("externalPortReference", None, "y", None))),
        (None, (("internalPortReference", "u_sink2", "y", None),
                ("externalPortReference", None, "y2", None))),
        (None, (("internalPortReference", "u_sink1", "q", None),
                ("externalPortReference", None, "y1", None))),
        (None, (("internalPortReference", "u_sink8", "y", None),
                ("externalPortReference", None, "y8", None))),
        # 1'b1 tie on u_sink1.en and 1'b0 tie on top output tie
        (1, (("internalPortReference", "u_sink1", "en", None),)),
        (0, (("externalPortReference", None, "tie", None),)),
    }
    assert got == expected


def test_part_select_plus_minus_and_crossed_bits_not_merged(tmp_path: Path):
    cfg = """\
    port top.p input [7:0];
    ip top.u_a : sink4 from "rtl/sink4.v" {
      connect a = top.p[2 +: 4];
    }
    ip top.u_b : sink2 from "rtl/sink2.v" {
      connect a[0] = top.p[1];
      connect a[1] = top.p[0];
    }
    connect top.y = top.u_a.y;
    connect top.yb = top.u_b.y;
    """
    proj = _write_project(tmp_path, cfg)
    out = tmp_path / "out"
    res = export_ipxact(proj, out, include_design=True)
    assert res["ok"] is True, [d.format() for d in res["diagnostics"]]
    conns = _connections(_parse(out / "top.design.xml"))
    # top.p[2 +: 4] == top.p[5:2]
    c_plus = [c for c in conns if ("externalPortReference", None, "p", (5, 2)) in c["refs"]]
    assert len(c_plus) == 1
    assert c_plus[0]["refs"] == [
        ("internalPortReference", "u_a", "a", None),
        ("externalPortReference", None, "p", (5, 2)),
    ]
    # Crossed single-bit selects must stay as two separate 1-bit connections and
    # must never be merged into a positional vector connection.
    bit_conns = [c["refs"] for c in conns if c["name"] not in (c_plus[0]["name"],)
                 and all(r[2] == "p" or r[2] == "a" for r in c["refs"])
                 and any(r[2] == "p" for r in c["refs"])
                 and any(r[1] == "u_b" for r in c["refs"])]
    assert sorted(bit_conns) == sorted([
        [("internalPortReference", "u_b", "a", (0, 0)),
         ("externalPortReference", None, "p", (1, 1))],
        [("internalPortReference", "u_b", "a", (1, 1)),
         ("externalPortReference", None, "p", (0, 0))],
    ])


def test_hierarchy_wrapper_instance_used_in_design(tmp_path: Path):
    cfg = """\
    port top.p input [7:0];
    ip top.u_sub.u_sink4 : sink4 from "rtl/sink4.v" {
      connect a = top.p[7:4];
    }
    connect top.y = top.u_sub.u_sink4.y;
    """
    proj = _write_project(tmp_path, cfg)
    out = tmp_path / "out"
    res = export_ipxact(proj, out, include_design=True)
    assert res["ok"] is True, [d.format() for d in res["diagnostics"]]
    assert "top__h_u_sub" in res["components"]
    assert res["designs"] == ["top"]
    root = _parse(out / "top.design.xml")
    insts = _instances(root)
    assert [n for n, _a in insts] == ["u_sub"]
    assert insts[0][1]["name"] == "top__h_u_sub"
    # The wrapper component's own ports define the internal references.
    sink = DiagSink()
    _d, units = load_project(proj, sink, elaborate=True, need_flat=False)
    assert not sink.items
    wm = units["top"].elab.wrapper_modules[("u_sub",)]
    in_port = next(p.name for p in wm.ports if p.direction == "input" and p.range_text() == "[3:0]")
    out_port = next(p.name for p in wm.ports if p.direction == "output" and p.range_text() == "[3:0]")
    conns = _connections(root)
    assert any(c["refs"] == [
        ("internalPortReference", "u_sub", in_port, None),
        ("externalPortReference", None, "p", (7, 4)),
    ] for c in conns)
    assert any(c["refs"] == [
        ("internalPortReference", "u_sub", out_port, None),
        ("externalPortReference", None, "y", None),
    ] for c in conns)
    # The leaf instance is not flattened into the top design.
    assert all(r[1] != "u_sub.u_sink4" for c in conns for r in c["refs"])


# ---------------------------------------------------------------------------
# Unsupported cfg expressions: fail-fast by default, allow-partial opt-in
# ---------------------------------------------------------------------------

UNSUPPORTED_CASES = [
    ("concat", """\
        port top.p input [7:0];
        ip top.u_sink8 : sink8 from "rtl/sink8.v" {
          connect a = {top.p[3:0], top.p[7:4]};
        }
        connect top.y = top.u_sink8.y;
        """, "{top.p[3:0], top.p[7:4]}", "u_sink8.a"),
    ("replicate", """\
        port top.p input [7:0];
        ip top.u_sink8 : sink8 from "rtl/sink8.v" {
          connect a = {2{top.p[3:0]}};
        }
        connect top.y = top.u_sink8.y;
        """, "{2{top.p[3:0]}}", "u_sink8.a"),
    ("invert", """\
        port top.p input [7:0];
        ip top.u_sink8 : sink8 from "rtl/sink8.v" {
          connect a = ~top.p;
        }
        connect top.y = top.u_sink8.y;
        """, "~top.p", "u_sink8.a"),
    ("bitwise", """\
        port top.p input [7:0];
        port top.q input [7:0];
        ip top.u_sink8 : sink8 from "rtl/sink8.v" {
          connect a = top.p ^ top.q;
        }
        connect top.y = top.u_sink8.y;
        """, "top.p ^ top.q", "u_sink8.a"),
    ("reduction", """\
        port top.p input [7:0];
        ip top.u_sink1 : sink1 from "rtl/sink1.v" {
          connect en = &top.p;
        }
        connect top.y1 = top.u_sink1.q;
        """, "&top.p", "u_sink1.en"),
    ("ternary", """\
        port top.p input [7:0];
        port top.q input [7:0];
        port top.sel input;
        ip top.u_sink8 : sink8 from "rtl/sink8.v" {
          connect a = top.sel ? top.p : top.q;
        }
        connect top.y = top.u_sink8.y;
        """, "top.sel ? top.p : top.q", "u_sink8.a"),
    ("multibit_const", """\
        port top.p input [7:0];
        ip top.u_sink8 : sink8 from "rtl/sink8.v" {
          connect a = 8'b0;
        }
        connect top.y = top.u_sink8.y;
        """, "8'b0", "u_sink8.a"),
]


@pytest.mark.parametrize("case,cfg,expr,endpoint", UNSUPPORTED_CASES,
                         ids=[c[0] for c in UNSUPPORTED_CASES])
def test_unsupported_expression_fails_fast_and_writes_nothing(
        tmp_path: Path, case: str, cfg: str, expr: str, endpoint: str):
    cfg = textwrap.dedent(cfg)
    proj = _write_project(tmp_path, cfg, name=f"proj_{case}")
    out = tmp_path / f"out_{case}"
    res = export_ipxact(proj, out, include_design=True)
    assert res["ok"] is False
    assert res["exit_code"] == 1
    assert res["out_dir"] is None
    assert res["components"] == []
    assert res["designs"] == []
    assert not out.exists()

    errs = [d for d in res["diagnostics"] if d.code == "E_IPXACT_UNSUPPORTED_EXPR"]
    assert len(errs) == 1
    msg = errs[0]
    assert endpoint in msg.message and expr in msg.message
    assert msg.span is not None
    assert msg.span.start.file == "design/top.cfg"
    expected_line = next(i for i, line in enumerate(cfg.splitlines(), 1) if expr in line)
    assert msg.span.start.line == expected_line
    assert f"design/top.cfg:{expected_line}:" in msg.format()

    # Pre-existing output directory is left byte-for-byte untouched.
    out.mkdir()
    (out / "keep.txt").write_text("keep", encoding="utf-8")
    res2 = export_ipxact(proj, out, include_design=True)
    assert res2["ok"] is False
    assert sorted(p.name for p in out.iterdir()) == ["keep.txt"]
    assert (out / "keep.txt").read_text(encoding="utf-8") == "keep"

    # Component-only export (default behavior) is unaffected by design checks.
    comp_only = export_ipxact(proj, tmp_path / f"comp_{case}")
    assert comp_only["ok"] is True


def test_classify_cfg_expr_supported_and_dynamic_boundaries():
    p = E.PathRef(parts=("top", "p"))
    one = E.IntLit(value=1, width=1, raw="1'b1")
    assert _classify_cfg_expr(p)[0] == "path"
    assert _classify_cfg_expr(one)[0] == "const"
    assert _classify_cfg_expr(E.Index(expr=p, index=E.IntLit(value=3, raw="3")))[0] == "path"
    assert _classify_cfg_expr(E.Slice(expr=p, msb=E.IntLit(value=3, raw="3"),
                                      lsb=E.IntLit(value=0, raw="0")))[0] == "path"
    assert _classify_cfg_expr(E.PartSelect(expr=p, base=E.IntLit(value=2, raw="2"),
                                           width_expr=E.IntLit(value=4, raw="4"), op="+:"))[0] == "path"
    # Dynamic selects / non-constant part-select are classified as unsupported.
    for expr in (
        E.Index(expr=p, index=E.Ident(name="i")),
        E.Slice(expr=p, msb=E.Ident(name="i"), lsb=E.IntLit(value=0, raw="0")),
        E.PartSelect(expr=p, base=E.Ident(name="i"), width_expr=E.IntLit(value=4, raw="4"), op="+:"),
        E.PartSelect(expr=p, base=E.IntLit(value=2, raw="2"),
                     width_expr=E.Ident(name="n"), op="-:"),
        E.Index(expr=E.Index(expr=p, index=E.IntLit(value=1, raw="1")),
                index=E.IntLit(value=0, raw="0")),
    ):
        kind, reason = _classify_cfg_expr(expr)
        assert kind == "unsupported" and reason
    # Other non-representable forms.
    for expr in (
        E.Concat(items=[p, p]),
        E.Replicate(count=E.IntLit(value=2, raw="2"), items=[p]),
        E.Unary(op="~", operand=p),
        E.Binary(op="&", left=p, right=p),
        E.Ternary(cond=E.Ident(name="s"), then_expr=p, else_expr=p),
        E.IntLit(value=0, width=8, raw="8'b0"),
    ):
        kind, reason = _classify_cfg_expr(expr)
        assert kind == "unsupported" and reason


def test_allow_partial_skips_unsupported_and_reports_skipped(tmp_path: Path):
    cfg = """\
    port top.p input [7:0];
    port top.q input [7:0];
    ip top.u_sink8 : sink8 from "rtl/sink8.v" {
      connect a = ~top.p;
    }
    ip top.u_src8 : src8 from "rtl/src8.v" {
      connect d = top.q;
    }
    connect top.y = top.u_sink8.y;
    connect top.z = top.u_src8.q;
    """
    proj = _write_project(tmp_path, textwrap.dedent(cfg))
    out = tmp_path / "out"
    res = export_ipxact(proj, out, include_design=True, allow_partial=True)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["designs"] == ["top"]
    assert len(res["skipped"]) == 1
    entry = res["skipped"][0]
    assert entry["top"] == "top"
    assert entry["file"] == "design/top.cfg"
    assert entry["line"] == 4
    assert entry["column"] >= 1
    assert entry["endpoint"] == "u_sink8.a"
    assert entry["expression"] == "~top.p"
    assert "Unary" in entry["reason"]
    assert "u_sink8.a = ~top.p" in entry["message"]
    assert not [d for d in res["diagnostics"] if d.severity.value == "error"]
    assert sorted(p.name for p in out.iterdir()) == sorted(
        ["top.design.xml", "sink8.xml", "src8.xml", "top.xml"]
    )
    conns = _connections(_parse(out / "top.design.xml"))
    # The three supported connections are present; nothing references u_sink8.a.
    assert len(conns) == 3
    assert all(not (r[1] == "u_sink8" and r[2] == "a") for c in conns for r in c["refs"])
    assert any(c["refs"] == [
        ("internalPortReference", "u_src8", "d", None),
        ("externalPortReference", None, "q", None),
    ] for c in conns)
    assert any(c["refs"] == [
        ("internalPortReference", "u_src8", "q", None),
        ("externalPortReference", None, "z", None),
    ] for c in conns)
    assert any(c["refs"] == [
        ("internalPortReference", "u_sink8", "y", None),
        ("externalPortReference", None, "y", None),
    ] for c in conns)


# ---------------------------------------------------------------------------
# Parameter overrides, CLI, multi-top
# ---------------------------------------------------------------------------

def test_direct_child_parameter_override_must_match_component_default(tmp_path: Path):
    base = """\
    port top.p input [3:0];
    ip top.u_ps : param_sink ({params}) from "rtl/param_sink.v" {{
      connect a = top.p;
    }}
    connect top.y = top.u_ps.y;
    """
    # Override equal to component default: allowed.
    proj_ok = _write_project(tmp_path, textwrap.dedent(base.format(params="WIDTH = 4")),
                             name="proj_ok")
    res_ok = export_ipxact(proj_ok, tmp_path / "out_ok", include_design=True)
    assert res_ok["ok"] is True, [d.format() for d in res_ok["diagnostics"]]
    root = _parse(tmp_path / "out_ok" / "top.design.xml")
    assert _instances(root) == [("u_ps", {
        "vendor": "zhangfan.io", "library": "autointeg",
        "name": "param_sink", "version": "1.0",
    })]

    # Non-default override cannot be expressed (no configurableElementValues).
    proj_bad = _write_project(tmp_path, textwrap.dedent(base.format(params="WIDTH = 8")),
                              name="proj_bad")
    out_bad = tmp_path / "out_bad"
    res_bad = export_ipxact(proj_bad, out_bad, include_design=True)
    assert res_bad["ok"] is False and res_bad["exit_code"] == 1
    assert "E_IPXACT_UNSUPPORTED_PARAM" in [d.code for d in res_bad["diagnostics"]]
    assert not out_bad.exists()


def test_cli_design_summary_vlnv_and_usage_errors(tmp_path: Path, capsys):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "cli_out"
    rc = cli_main(["export-ipxact", str(proj), "--design", "-o", str(out),
                   "--vendor", "cli.example", "--library", "clilib", "--ip-version", "9.9"])
    assert rc == 0
    text = capsys.readouterr().out
    assert "components: 9" in text
    assert "designs: 1" in text
    assert "component refs: 2" in text
    assert "connections: 28" in text
    assert "skipped: 0" in text
    assert str(out.resolve()) in text
    root = _parse(out / "demo_soc.design.xml")
    assert root.findtext("ipxact:vendor", namespaces=NS) == "cli.example"
    assert root.findtext("ipxact:library", namespaces=NS) == "clilib"
    assert root.findtext("ipxact:version", namespaces=NS) == "9.9"
    inst = _instances(root)[0][1]
    assert inst == {"vendor": "cli.example", "library": "clilib",
                    "name": "demo_soc__h_u_periph", "version": "9.9"}

    # --allow-partial without --design is a usage error (exit 2).
    rc = cli_main(["export-ipxact", str(proj), "--allow-partial"])
    assert rc == 2
    assert "--allow-partial requires --design" in capsys.readouterr().err

    # CLI default (no --design): unchanged output, no design file.
    out_default = tmp_path / "cli_default"
    rc = cli_main(["export-ipxact", str(proj), "-o", str(out_default)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "components: 9" in text and "designs:" not in text
    assert not (out_default / "demo_soc.design.xml").exists()

    # CLI fail-fast on unsupported expression; partial mode prints skipped.
    bad_cfg = """\
    port top.p input [7:0];
    ip top.u_sink8 : sink8 from "rtl/sink8.v" {
      connect a = ~top.p;
    }
    connect top.y = top.u_sink8.y;
    """
    bad = _write_project(tmp_path, textwrap.dedent(bad_cfg), name="bad")
    bad_out = tmp_path / "bad_out"
    rc = cli_main(["export-ipxact", str(bad), "--design", "-o", str(bad_out)])
    assert rc == 1
    text = capsys.readouterr().out
    assert "E_IPXACT_UNSUPPORTED_EXPR" in text
    assert not bad_out.exists()

    partial_out = tmp_path / "partial_out"
    rc = cli_main(["export-ipxact", str(bad), "--design", "--allow-partial", "-o", str(partial_out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "skipped: 1" in text
    assert "u_sink8.a = ~top.p" in text
    assert (partial_out / "top.design.xml").is_file()


def test_multitop_designs_reference_own_wrappers(tmp_path: Path):
    proj = tmp_path / "multi"
    (proj / "rtl").mkdir(parents=True)
    (proj / "design").mkdir()
    (proj / "rtl" / "sink8.v").write_text(RTL["sink8.v"], encoding="utf-8")
    (proj / "rtl.f").write_text("rtl/sink8.v\n", encoding="utf-8")
    (proj / "design" / "top_a.cfg").write_text(textwrap.dedent("""\
        port top_a.p input [7:0];
        ip top_a.u : sink8 from "rtl/sink8.v" {
          connect a = top_a.p;
        }
        connect top_a.y = top_a.u.y;
        """), encoding="utf-8")
    (proj / "design" / "top_b.cfg").write_text(textwrap.dedent("""\
        port top_b.p input [7:0];
        ip top_b.u : sink8 from "rtl/sink8.v" {
          connect a = top_b.p;
        }
        connect top_b.y = top_b.u.y;
        """), encoding="utf-8")
    out = tmp_path / "out"
    res = export_ipxact(proj, out, include_design=True)
    assert res["ok"] is True, [d.format() for d in res["diagnostics"]]
    assert res["components"] == ["sink8", "top_a", "top_b"]
    assert res["designs"] == ["top_a", "top_b"]
    assert res["component_refs"] == 2
    assert res["connections"] == 4
    for top in ("top_a", "top_b"):
        root = _parse(out / f"{top}.design.xml")
        assert [n for n, _a in _instances(root)] == ["u"]
        assert _instances(root)[0][1]["name"] == "sink8"
        conns = _connections(root)
        assert len(conns) == 2
        assert any(c["refs"] == [
            ("internalPortReference", "u", "a", None),
            ("externalPortReference", None, "p", None),
        ] for c in conns)
        assert any(c["refs"] == [
            ("internalPortReference", "u", "y", None),
            ("externalPortReference", None, "y", None),
        ] for c in conns)
