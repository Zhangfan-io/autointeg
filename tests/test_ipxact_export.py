# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Tests for IP-XACT 2014 component export (private feature/ipxact branch)."""
from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from autointeg.cli import main as cli_main
from autointeg.diagnostics import DiagSink
from autointeg.ipxact import (
    IPXACT_2014_NS,
    IpxactComponent,
    IpxactFile,
    IpxactParameter,
    IpxactPort,
    render_component,
)
from autointeg.ipxact.component import collect_components
from autointeg.ir import expr as E
from autointeg.ir.rtl_model import ModuleDecl, ParamDecl, PortDecl
from autointeg.project.types import ResolvedIp, ResolvedPort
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
DIRECTION_MAP = {"input": "in", "output": "out", "inout": "inout"}


def _copy_demo(tmp_path: Path, name: str = "proj") -> Path:
    dst = tmp_path / name
    shutil.copytree(
        DEMO, dst,
        ignore=shutil.ignore_patterns("out", ".autointeg", "__pycache__", ".pytest_cache"),
    )
    return dst


def _parse(path: Path) -> ET.Element:
    root = ET.parse(path).getroot()
    assert root.tag == Q("component")
    return root


def _ports(root: ET.Element) -> tuple[dict[str, tuple[str, int | None, int | None]], list[str]]:
    """Return {name: (direction, left, right)} and declaration-order port names."""
    ports: dict[str, tuple[str, int | None, int | None]] = {}
    order: list[str] = []
    for port in root.findall("ipxact:model/ipxact:ports/ipxact:port", NS):
        name = port.findtext("ipxact:name", namespaces=NS)
        wire = port.find("ipxact:wire", NS)
        assert wire is not None
        direction = wire.findtext("ipxact:direction", namespaces=NS)
        # 1685-2014: vector ranges live under <vectors><vector>; 2009-style
        # direct <vector> children are never emitted.
        assert wire.find("ipxact:vector", NS) is None
        vectors = wire.findall("ipxact:vectors/ipxact:vector", NS)
        if not vectors:
            left = right = None
        else:
            assert len(vectors) == 1
            left = int(vectors[0].findtext("ipxact:left", namespaces=NS))
            right = int(vectors[0].findtext("ipxact:right", namespaces=NS))
        ports[name] = (direction, left, right)
        order.append(name)
    return ports, order


def _expected(direction: str, width: int, msb: int, lsb: int) -> tuple[str, int | None, int | None]:
    d = DIRECTION_MAP[direction]
    if width <= 1:
        return (d, None, None)
    return (d, msb, lsb)


def _files(root: ET.Element) -> list[tuple[str, str]]:
    out = []
    for f in root.findall("ipxact:fileSets/ipxact:fileSet/ipxact:file", NS):
        out.append((f.findtext("ipxact:name", namespaces=NS),
                    f.findtext("ipxact:fileType", namespaces=NS)))
    return out


def _parameters(root: ET.Element) -> list[tuple[str, str]]:
    return [
        (p.findtext("ipxact:name", namespaces=NS), p.findtext("ipxact:value", namespaces=NS))
        for p in root.findall("ipxact:parameters/ipxact:parameter", NS)
    ]


def test_export_ipxact_demo_soc_counts_default_and_explicit_out(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    result = export_ipxact(proj)
    assert result["ok"] is True
    assert result["exit_code"] == 0
    default_out = (proj / "out" / "ipxact").resolve()
    assert result["out_dir"] == str(default_out)
    # 3 wrappers (demo_soc + u_subsys + u_periph) + 6 unique leaf IPs
    assert result["components"] == EXPECTED_COMPONENTS
    assert len(result["components"]) == 9
    assert result["diagnostics"] == []
    assert sorted(p.name for p in default_out.iterdir()) == [f"{n}.xml" for n in EXPECTED_COMPONENTS]

    other = tmp_path / "explicit_out"
    result2 = export_ipxact(proj, other)
    assert result2["ok"] is True
    assert result2["out_dir"] == str(other.resolve())
    assert sorted(p.name for p in other.iterdir()) == [f"{n}.xml" for n in EXPECTED_COMPONENTS]
    # explicit-out export is byte-identical to default-out export
    for name in EXPECTED_COMPONENTS:
        assert (other / f"{name}.xml").read_bytes() == (default_out / f"{name}.xml").read_bytes()


def test_demo_soc_top_component_xml_vlnv_ports_and_filesets(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "out"
    assert export_ipxact(proj, out)["ok"] is True

    root = _parse(out / "demo_soc.xml")
    assert root.findtext("ipxact:vendor", namespaces=NS) == "zhangfan.io"
    assert root.findtext("ipxact:library", namespaces=NS) == "autointeg"
    assert root.findtext("ipxact:name", namespaces=NS) == "demo_soc"
    assert root.findtext("ipxact:version", namespaces=NS) == "1.0"

    ports, order = _ports(root)
    assert len(ports) == 28 and len(order) == 28
    # gpio_pad is inout [7:0] -> inout, left=7, right=0
    assert ports["gpio_pad"] == ("inout", 7, 0)
    assert ports["clk"] == ("in", None, None)
    assert ports["uart_tx_data"] == ("out", 7, 0)

    # Ports match the elaborated top wrapper declaration order/direction/width.
    sink = DiagSink()
    design, units = load_project(proj, sink, elaborate=True, need_flat=False)
    assert not sink.items
    top_mod = units["demo_soc"].elab.wrapper_modules[()]
    assert order == [p.name for p in top_mod.ports]
    for pd in top_mod.ports:
        assert DIRECTION_MAP[pd.direction] == ports[pd.name][0]
        if pd.range_expr is None:
            assert ports[pd.name] == (DIRECTION_MAP[pd.direction], None, None)
        else:
            left = E.eval_const(pd.range_expr[0], {})
            right = E.eval_const(pd.range_expr[1], {})
            assert ports[pd.name] == _expected(pd.direction, left - right + 1, left, right)

    # Top wrapper file set: <top>.v + filelist.f
    assert _files(root) == [("demo_soc.v", "verilogSource"), ("filelist.f", "user")]
    assert _parameters(root) == []

    # Intermediate wrapper files and no filelist/parameters.
    subsys = _parse(out / "demo_soc__h_u_subsys.xml")
    assert _files(subsys) == [("demo_soc__h_u_subsys.v", "verilogSource")]
    assert _parameters(subsys) == []
    assert len(_ports(subsys)[1]) > 0


def test_leaf_components_match_resolved_ip(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "out"
    assert export_ipxact(proj, out)["ok"] is True

    sink = DiagSink()
    design, _units = load_project(proj, sink, elaborate=True, need_flat=False)
    assert not sink.items
    by_module: dict[str, ResolvedIp] = {}
    for ip in design.ips:
        by_module.setdefault(ip.module, ip)
    assert sorted(by_module) == ["gpio_ctrl", "pwm_ctrl", "spi_ctrl", "sync_fifo", "timer_ctrl", "uart_ctrl"]

    for module, ip in sorted(by_module.items()):
        root = _parse(out / f"{module}.xml")
        assert root.findtext("ipxact:name", namespaces=NS) == module
        assert root.findtext("ipxact:vendor", namespaces=NS) == "zhangfan.io"
        assert root.findtext("ipxact:library", namespaces=NS) == "autointeg"
        assert root.findtext("ipxact:version", namespaces=NS) == "1.0"

        ports, order = _ports(root)
        assert order == list(ip.ports.keys())
        for name, rp in ip.ports.items():
            assert ports[name] == _expected(rp.direction, rp.width, rp.msb, rp.lsb)
        assert _files(root) == [(ip.rtl_file_str, "verilogSource")]

    fifo = _parse(out / "sync_fifo.xml")
    assert _parameters(fifo) == [("WIDTH", "8"), ("DEPTH", "16")]
    for module in ("gpio_ctrl", "pwm_ctrl", "spi_ctrl", "timer_ctrl", "uart_ctrl"):
        assert _parameters(_parse(out / f"{module}.xml")) == []


def test_export_ipxact_vlnv_overrides(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "out"
    result = export_ipxact(proj, out, vendor="example.org", library="mylib", ip_version="2.3.4")
    assert result["ok"] is True
    for name in EXPECTED_COMPONENTS:
        root = _parse(out / f"{name}.xml")
        assert root.findtext("ipxact:vendor", namespaces=NS) == "example.org"
        assert root.findtext("ipxact:library", namespaces=NS) == "mylib"
        assert root.findtext("ipxact:name", namespaces=NS) == name
        assert root.findtext("ipxact:version", namespaces=NS) == "2.3.4"


def test_export_ipxact_is_byte_deterministic(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out1, out2 = tmp_path / "a", tmp_path / "b"
    assert export_ipxact(proj, out1)["ok"] is True
    assert export_ipxact(proj, out2)["ok"] is True
    files1 = sorted(p.name for p in out1.iterdir())
    files2 = sorted(p.name for p in out2.iterdir())
    assert files1 == files2
    for name in files1:
        data = (out1 / name).read_bytes()
        assert data == (out2 / name).read_bytes()
        assert data.startswith(b'<?xml version="1.0" encoding="UTF-8"?>\n')
        assert b"\r\n" not in data
        assert data.endswith(b"\n")
    # Re-export into the same directory is byte-stable as well.
    res = export_ipxact(proj, out1)
    assert res["ok"] is True
    for name in files1:
        assert (out1 / name).read_bytes() == (out2 / name).read_bytes()


def test_render_component_escapes_special_characters():
    comp = IpxactComponent(
        vendor="a&b", library="lib<x>", name="comp&co", version="1.0",
        ports=(IpxactPort("p&q", "in", 1, 0, 0),),
        parameters=(IpxactParameter("P", "<8>"),),
        files=(IpxactFile("f&g.v"),),
    )
    text = render_component(comp)
    assert "a&amp;b" in text and "lib&lt;x&gt;" in text
    root = ET.fromstring(text)
    assert root.findtext("ipxact:vendor", namespaces=NS) == "a&b"
    assert root.findtext("ipxact:library", namespaces=NS) == "lib<x>"
    assert root.findtext("ipxact:name", namespaces=NS) == "comp&co"
    assert _parameters(root) == [("P", "<8>")]
    assert _files(root) == [("f&g.v", "verilogSource")]


def test_export_ipxact_missing_and_invalid_project_no_output(tmp_path: Path):
    missing_out = tmp_path / "missing_out"
    res = export_ipxact(tmp_path / "does_not_exist", missing_out)
    assert res["ok"] is False and res["exit_code"] == 1
    assert res["out_dir"] is None and res["components"] == []
    assert "E_FILE_NOT_FOUND" in [d.code for d in res["diagnostics"]]
    assert not missing_out.exists()

    # Missing rtl.f -> invalid project; default out/ipxact must not be created.
    bad = _copy_demo(tmp_path, "bad")
    (bad / "rtl.f").unlink()
    res = export_ipxact(bad)
    assert res["ok"] is False and res["exit_code"] == 1
    assert res["out_dir"] is None and res["components"] == []
    assert any(d.severity.value == "error" for d in res["diagnostics"])
    assert not (bad / "out").exists()

    # Broken cfg syntax -> invalid project; explicit output dir not created.
    bad2 = _copy_demo(tmp_path, "bad2")
    (bad2 / "design" / "top.cfg").write_text("ip broken\n", encoding="utf-8")
    bad2_out = tmp_path / "bad2_out"
    res = export_ipxact(bad2, bad2_out)
    assert res["ok"] is False and res["exit_code"] == 1
    assert res["out_dir"] is None and res["components"] == []
    assert "E_CFG_SYNTAX" in [d.code for d in res["diagnostics"]]
    assert not bad2_out.exists()
    assert not (bad2 / "out").exists()


def test_unresolved_width_reports_new_diagnostic_and_skips_port():
    mod = ModuleDecl(
        name="w",
        ports=[
            PortDecl(name="s", direction="input"),
            PortDecl(name="v", direction="output", range_expr=(E.IntLit(value=7, raw="7"),
                                                                E.IntLit(value=0, raw="0"))),
            PortDecl(name="u", direction="inout", range_expr=(E.Ident(name="W"),
                                                              E.IntLit(value=0, raw="0"))),
        ],
    )
    unit = SimpleNamespace(elab=SimpleNamespace(wrapper_modules={(): mod}))
    sink = DiagSink()
    comps = collect_components(SimpleNamespace(ips=[]), {"top": unit}, sink)
    codes = [d.code for d in sink.items]
    assert "E_IPXACT_WIDTH_UNRESOLVED" in codes
    assert len(comps) == 1
    assert [p.name for p in comps[0].ports] == ["s", "v"]
    assert [(p.name, p.direction, p.width, p.left, p.right) for p in comps[0].ports] == [
        ("s", "in", 1, 0, 0),
        ("v", "out", 8, 7, 0),
    ]


def test_leaf_dedupe_by_module_and_parameter_filtering(tmp_path: Path):
    decl = ModuleDecl(name="leaf", ports=[PortDecl(name="a", direction="input")])
    decl.params = [
        ParamDecl(name="P", kind="parameter", default=E.IntLit(value=8, raw="8")),
        ParamDecl(name="Q", kind="parameter", default=E.Ident(name="P")),  # non-constant with {}
        ParamDecl(name="R", kind="parameter", default=None),
        ParamDecl(name="S", kind="localparam", default=E.Paren(expr=E.IntLit(value=5, raw="5"))),
    ]
    ports = {"a": ResolvedPort("a", "input", 1, 0, 0)}

    def mk(rel: str) -> ResolvedIp:
        return ResolvedIp(top="t", rel_path=(rel,), full_path=("t", rel), module="leaf", params={},
                          rtl_file_str="rtl/leaf.v", rtl_file=None, span=None, rtl_span=None,
                          source="design/leaf.cfg", decl=decl, ports=dict(ports))

    sink = DiagSink()
    comps = collect_components(SimpleNamespace(ips=[mk("u1"), mk("u2")]), {}, sink)
    assert not sink.items
    assert [c.name for c in comps] == ["leaf"]
    assert all(p.name == "leaf" for p in comps)
    assert [(p.name, p.value) for p in comps[0].parameters] == [("P", "8"), ("S", "5")]
    assert comps[0].files == (IpxactFile("rtl/leaf.v", "verilogSource"),)


def test_cli_export_ipxact_success_failure_and_usage_error(tmp_path: Path, capsys):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "cli_out"
    rc = cli_main([
        "export-ipxact", str(proj), "-o", str(out),
        "--vendor", "cli.example", "--library", "clilib", "--ip-version", "9.9",
    ])
    assert rc == 0
    text = capsys.readouterr().out
    assert "components: 9" in text
    assert str(out.resolve()) in text
    root = _parse(out / "demo_soc.xml")
    assert root.findtext("ipxact:vendor", namespaces=NS) == "cli.example"
    assert root.findtext("ipxact:library", namespaces=NS) == "clilib"
    assert root.findtext("ipxact:version", namespaces=NS) == "9.9"

    rc = cli_main(["export-ipxact", str(proj)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "components: 9" in text
    assert (proj / "out" / "ipxact" / "demo_soc.xml").is_file()

    rc = cli_main(["export-ipxact", str(tmp_path / "missing")])
    assert rc == 1
    text = capsys.readouterr().out
    assert "E_FILE_NOT_FOUND" in text
    assert not (tmp_path / "missing").exists()

    with pytest.raises(SystemExit) as excinfo:
        cli_main(["export-ipxact"])
    assert excinfo.value.code == 2


def test_default_build_outputs_and_manifest_unaffected_by_ipxact_export(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    first = build_project(proj)
    assert first["ok"] is True and first["exit_code"] == 0
    out = proj / "out"
    before = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    manifest_before = (out / ".autointeg-manifest.json").read_bytes()
    state_before = (proj / ".autointeg" / "build-state.json").read_bytes()
    assert "demo_soc.v" in before and "baseline.json" in before and "report.html" in before

    res = export_ipxact(proj)
    assert res["ok"] is True
    ipxact_dir = out / "ipxact"
    assert sorted(p.name for p in ipxact_dir.iterdir()) == [f"{n}.xml" for n in EXPECTED_COMPONENTS]
    # Export must not touch manifest, build-state or any tracked build output.
    assert (out / ".autointeg-manifest.json").read_bytes() == manifest_before
    assert (proj / ".autointeg" / "build-state.json").read_bytes() == state_before
    after_export = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*")
                    if p.is_file() and not p.relative_to(out).as_posix().startswith("ipxact/")}
    assert after_export == before

    second = build_project(proj)
    assert second["ok"] is True and second["exit_code"] == 0
    assert second["files"] == {"generated": 18, "changed": 0, "unchanged": 18, "removed": 0}
    assert (out / ".autointeg-manifest.json").read_bytes() == manifest_before
    assert sorted(p.name for p in ipxact_dir.iterdir()) == [f"{n}.xml" for n in EXPECTED_COMPONENTS]
    after_rebuild = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*")
                     if p.is_file() and not p.relative_to(out).as_posix().startswith("ipxact/")}
    assert after_rebuild == before
