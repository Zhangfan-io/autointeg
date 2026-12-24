# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Tests for IP-XACT 2014 component verification (private feature/ipxact branch)."""
from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from autointeg.cli import main as cli_main
from autointeg.ipxact import IPXACT_2014_NS
from autointeg.ipxact.verify import parse_literal
from autointeg.service import build_project, export_ipxact, verify_ipxact

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo_soc"
NS = {"ipxact": IPXACT_2014_NS}
Q = lambda tag: f"{{{IPXACT_2014_NS}}}{tag}"  # noqa: E731
ET.register_namespace("ipxact", IPXACT_2014_NS)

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


def _copy_demo(tmp_path: Path, name: str = "proj") -> Path:
    dst = tmp_path / name
    shutil.copytree(
        DEMO, dst,
        ignore=shutil.ignore_patterns("out", ".autointeg", "__pycache__", ".pytest_cache"),
    )
    return dst


def _exported(tmp_path: Path, *, with_design: bool = False) -> tuple[Path, Path]:
    proj = _copy_demo(tmp_path)
    out = tmp_path / "ipxact_out"
    res = export_ipxact(proj, out, include_design=with_design)
    assert res["ok"] is True, [d.format() for d in res["diagnostics"]]
    return proj, out


def _edit_xml(path: Path, fn) -> None:
    tree = ET.parse(path)
    fn(tree.getroot())
    tree.write(path, encoding="utf-8", xml_declaration=True)


def _port_el(root: ET.Element, name: str) -> ET.Element:
    for port in root.findall("ipxact:model/ipxact:ports/ipxact:port", NS):
        if port.findtext("ipxact:name", namespaces=NS) == name:
            return port
    raise AssertionError(f"port {name} not found")


def _parameter_el(root: ET.Element, name: str) -> ET.Element:
    for param in root.findall("ipxact:parameters/ipxact:parameter", NS):
        if param.findtext("ipxact:name", namespaces=NS) == name:
            return param
    raise AssertionError(f"parameter {name} not found")


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


# ---------------------------------------------------------------------------
# Demo pass + design skip + read-only
# ---------------------------------------------------------------------------

def test_verify_demo_soc_exports_pass(tmp_path: Path):
    proj, out = _exported(tmp_path)
    before = _snapshot(proj)
    res = verify_ipxact(proj, out)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["checked"] == 9
    assert res["mismatch_count"] == 0 and res["warning_count"] == 0
    assert res["diagnostics"] == []
    details = res["details"]
    assert [d["name"] for d in details] == EXPECTED_COMPONENTS
    for item in details:
        assert item["status"] == "ok"
        assert item["file"] == f"{item['name']}.xml"
        assert item["vendor"] == "zhangfan.io"
        assert item["library"] == "autointeg"
        assert item["version"] == "1.0"
        assert item["issues"] == []
    # Read-only: no file in the project or IP-XACT directory changed.
    assert _snapshot(proj) == before
    assert sorted(p.name for p in out.iterdir()) == sorted(f"{n}.xml" for n in EXPECTED_COMPONENTS)


def test_verify_ignores_design_xml_with_info_diagnostic(tmp_path: Path):
    proj, out = _exported(tmp_path, with_design=True)
    assert (out / "demo_soc.design.xml").is_file()
    res = verify_ipxact(proj, out)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["checked"] == 9
    assert res["mismatch_count"] == 0 and res["warning_count"] == 0
    assert all(d["status"] == "ok" for d in res["details"])
    infos = [d for d in res["diagnostics"] if d.code == "I_IPXACT_SKIPPED_DESIGN"]
    assert len(res["diagnostics"]) == 1 and len(infos) == 1
    assert infos[0].severity.value == "info"
    assert infos[0].span is not None and infos[0].span.start.file == "demo_soc.design.xml"
    assert "skipped IP-XACT design" in infos[0].message


# ---------------------------------------------------------------------------
# Port mismatches
# ---------------------------------------------------------------------------

def test_port_direction_mismatch(tmp_path: Path):
    proj, out = _exported(tmp_path)

    def tamper(root: ET.Element) -> None:
        _port_el(root, "dout").find("ipxact:wire/ipxact:direction", NS).text = "in"

    _edit_xml(out / "gpio_ctrl.xml", tamper)
    res = verify_ipxact(proj, out)
    assert res["ok"] is False and res["exit_code"] == 1
    assert res["checked"] == 9
    assert res["mismatch_count"] == 1 and res["warning_count"] == 0
    err = res["diagnostics"][0]
    assert err.code == "E_IPXACT_MISMATCH" and err.severity.value == "error"
    assert err.span is not None and err.span.start.file == "gpio_ctrl.xml"
    assert "gpio_ctrl" in err.message and "dout" in err.message
    assert "expected direction 'out'" in err.message and "actual 'in'" in err.message
    by_name = {d["name"]: d for d in res["details"]}
    assert by_name["gpio_ctrl"]["status"] == "mismatch"
    assert len(by_name["gpio_ctrl"]["issues"]) == 1
    assert all(by_name[n]["status"] == "ok" for n in EXPECTED_COMPONENTS if n != "gpio_ctrl")


def test_port_width_and_range_mismatch(tmp_path: Path):
    proj, out = _exported(tmp_path)

    def tamper_width(root: ET.Element) -> None:
        vec = _port_el(root, "din").find("ipxact:wire/ipxact:vectors/ipxact:vector", NS)
        vec.find("ipxact:left", NS).text = "15"  # [7:0] 8 bit -> [15:0] 16 bit

    _edit_xml(out / "gpio_ctrl.xml", tamper_width)
    res = verify_ipxact(proj, out)
    assert res["ok"] is False and res["exit_code"] == 1
    assert res["mismatch_count"] == 1 and res["warning_count"] == 0
    err = res["diagnostics"][0]
    assert err.code == "E_IPXACT_MISMATCH"
    assert err.span is not None and err.span.start.file == "gpio_ctrl.xml"
    assert "gpio_ctrl" in err.message and "din" in err.message
    assert "expected range [7:0] (8 bit)" in err.message
    assert "actual range [15:0] (16 bit)" in err.message
    assert {d["name"]: d["status"] for d in res["details"]}["gpio_ctrl"] == "mismatch"

    # Same width but different left/right must also fail.
    proj2, out2 = _exported(tmp_path / "shift")

    def tamper_range(root: ET.Element) -> None:
        vec = _port_el(root, "din").find("ipxact:wire/ipxact:vectors/ipxact:vector", NS)
        vec.find("ipxact:left", NS).text = "8"
        vec.find("ipxact:right", NS).text = "1"  # [8:1] is still 8 bit

    _edit_xml(out2 / "gpio_ctrl.xml", tamper_range)
    res2 = verify_ipxact(proj2, out2)
    assert res2["ok"] is False and res2["mismatch_count"] == 1
    msg = res2["diagnostics"][0].message
    assert "expected range [7:0] (8 bit)" in msg and "actual range [8:1] (8 bit)" in msg


def test_missing_and_extra_ports(tmp_path: Path):
    proj, out = _exported(tmp_path)

    def drop_port(root: ET.Element) -> None:
        ports = root.find("ipxact:model/ipxact:ports", NS)
        ports.remove(_port_el(root, "rx_valid"))

    _edit_xml(out / "uart_ctrl.xml", drop_port)
    res = verify_ipxact(proj, out)
    assert res["ok"] is False and res["exit_code"] == 1
    assert res["mismatch_count"] == 1 and res["warning_count"] == 0
    err = res["diagnostics"][0]
    assert err.code == "E_IPXACT_MISMATCH"
    assert err.span is not None and err.span.start.file == "uart_ctrl.xml"
    assert "uart_ctrl" in err.message and "rx_valid" in err.message
    assert "expected in [0:0] (1 bit), actual missing" in err.message
    assert {d["name"]: d["status"] for d in res["details"]}["uart_ctrl"] == "mismatch"

    # Extra port in IP-XACT that RTL does not have.
    proj2, out2 = _exported(tmp_path / "extra")

    def add_port(root: ET.Element) -> None:
        ports = root.find("ipxact:model/ipxact:ports", NS)
        port = ET.SubElement(ports, Q("port"))
        ET.SubElement(port, Q("name")).text = "extra_pin"
        wire = ET.SubElement(port, Q("wire"))
        ET.SubElement(wire, Q("direction")).text = "in"

    _edit_xml(out2 / "timer_ctrl.xml", add_port)
    res2 = verify_ipxact(proj2, out2)
    assert res2["ok"] is False and res2["mismatch_count"] == 1
    err2 = res2["diagnostics"][0]
    assert err2.code == "E_IPXACT_MISMATCH"
    assert "timer_ctrl" in err2.message and "extra_pin" in err2.message
    assert "expected absent, actual in [0:0] (1 bit)" in err2.message


def test_port_order_difference_is_not_an_error(tmp_path: Path):
    proj, out = _exported(tmp_path)

    def reverse_ports(root: ET.Element) -> None:
        ports = root.find("ipxact:model/ipxact:ports", NS)
        children = list(ports)
        for child in children:
            ports.remove(child)
        for child in reversed(children):
            ports.append(child)

    _edit_xml(out / "gpio_ctrl.xml", reverse_ports)
    res = verify_ipxact(proj, out)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["mismatch_count"] == 0 and res["warning_count"] == 0
    assert res["diagnostics"] == []
    assert all(d["status"] == "ok" for d in res["details"])


# ---------------------------------------------------------------------------
# Missing component + strict
# ---------------------------------------------------------------------------

def test_missing_component_warning_and_strict(tmp_path: Path):
    proj, out = _exported(tmp_path)
    (out / "pwm_ctrl.xml").unlink()

    res = verify_ipxact(proj, out)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["checked"] == 9
    assert res["mismatch_count"] == 0 and res["warning_count"] == 1
    warn = res["diagnostics"][0]
    assert warn.code == "W_IPXACT_MISSING_COMPONENT" and warn.severity.value == "warning"
    assert "pwm_ctrl" in warn.message and "missing" in warn.message
    by_name = {d["name"]: d for d in res["details"]}
    assert by_name["pwm_ctrl"]["status"] == "missing"
    assert by_name["pwm_ctrl"]["file"] is None
    assert by_name["pwm_ctrl"]["issues"][0]["code"] == "W_IPXACT_MISSING_COMPONENT"
    assert all(by_name[n]["status"] == "ok" for n in EXPECTED_COMPONENTS if n != "pwm_ctrl")

    strict_res = verify_ipxact(proj, out, strict=True)
    assert strict_res["ok"] is False and strict_res["exit_code"] == 1
    assert strict_res["mismatch_count"] == 1 and strict_res["warning_count"] == 0
    err = strict_res["diagnostics"][0]
    # Code is kept, severity is promoted to error under --strict.
    assert err.code == "W_IPXACT_MISSING_COMPONENT" and err.severity.value == "error"
    assert {d["name"]: d for d in strict_res["details"]}["pwm_ctrl"]["status"] == "missing"
    assert {d["name"]: d for d in strict_res["details"]}["pwm_ctrl"]["issues"][0]["severity"] == "error"


# ---------------------------------------------------------------------------
# Parameters + strict + non-literal skip
# ---------------------------------------------------------------------------

def test_parameter_mismatch_missing_literal_and_nonliteral(tmp_path: Path):
    proj, out = _exported(tmp_path)

    # 1. Literal value mismatch -> warning by default, error under strict.
    def change_width(root: ET.Element) -> None:
        _parameter_el(root, "WIDTH").find("ipxact:value", NS).text = "16"

    _edit_xml(out / "sync_fifo.xml", change_width)
    res = verify_ipxact(proj, out)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["mismatch_count"] == 0 and res["warning_count"] == 1
    warn = res["diagnostics"][0]
    assert warn.code == "W_IPXACT_PARAM_MISMATCH" and warn.severity.value == "warning"
    assert warn.span is not None and warn.span.start.file == "sync_fifo.xml"
    assert "sync_fifo" in warn.message and "WIDTH" in warn.message
    assert "expected '8'" in warn.message and "actual '16'" in warn.message
    by_name = {d["name"]: d for d in res["details"]}
    assert by_name["sync_fifo"]["status"] == "ok"  # port match; only a warning
    assert len(by_name["sync_fifo"]["issues"]) == 1

    strict_res = verify_ipxact(proj, out, strict=True)
    assert strict_res["ok"] is False and strict_res["exit_code"] == 1
    assert strict_res["mismatch_count"] == 1 and strict_res["warning_count"] == 0
    assert strict_res["diagnostics"][0].code == "W_IPXACT_PARAM_MISMATCH"
    assert strict_res["diagnostics"][0].severity.value == "error"
    assert {d["name"]: d for d in strict_res["details"]}["sync_fifo"]["status"] == "mismatch"

    # 2. Missing parameter in IP-XACT -> warning (same code).
    proj2, out2 = _exported(tmp_path / "missing_param")

    def drop_depth(root: ET.Element) -> None:
        params = root.find("ipxact:parameters", NS)
        params.remove(_parameter_el(root, "DEPTH"))

    _edit_xml(out2 / "sync_fifo.xml", drop_depth)
    res2 = verify_ipxact(proj2, out2)
    assert res2["ok"] is True and res2["warning_count"] == 1
    msg2 = res2["diagnostics"][0].message
    assert res2["diagnostics"][0].code == "W_IPXACT_PARAM_MISMATCH"
    assert "DEPTH" in msg2 and "expected '16'" in msg2 and "actual missing" in msg2

    # 3. Non-literal IP-XACT value is skipped (no false warning).
    proj3, out3 = _exported(tmp_path / "nonliteral")

    def set_expr(root: ET.Element) -> None:
        _parameter_el(root, "WIDTH").find("ipxact:value", NS).text = "BASE_WIDTH*2"

    _edit_xml(out3 / "sync_fifo.xml", set_expr)
    res3 = verify_ipxact(proj3, out3)
    assert res3["ok"] is True and res3["exit_code"] == 0
    assert res3["mismatch_count"] == 0 and res3["warning_count"] == 0
    assert res3["diagnostics"] == []

    # 4. Equivalent literal format (Verilog hex) compares numerically.
    proj4, out4 = _exported(tmp_path / "verilog_literal")

    def set_hex(root: ET.Element) -> None:
        _parameter_el(root, "WIDTH").find("ipxact:value", NS).text = "8'h08"

    _edit_xml(out4 / "sync_fifo.xml", set_hex)
    res4 = verify_ipxact(proj4, out4)
    assert res4["ok"] is True and res4["warning_count"] == 0 and res4["diagnostics"] == []


def test_parse_literal_formats():
    assert parse_literal("8") == 8
    assert parse_literal(" -16 ") == -16
    assert parse_literal("1_000") == 1000
    assert parse_literal("0x10") == 16
    assert parse_literal("0b101") == 5
    assert parse_literal("8'h10") == 16
    assert parse_literal("8'd16") == 16
    assert parse_literal("8'b0000_1000") == 8
    for non_literal in ("", "   ", "WIDTH", "WIDTH*2", "$clog2(16)", "8'hxz", "1 + 2", "8'b10x1"):
        assert parse_literal(non_literal) is None


# ---------------------------------------------------------------------------
# Malformed XML / namespace variants / file inputs
# ---------------------------------------------------------------------------

def test_malformed_xml_reports_parse_error_without_crash(tmp_path: Path):
    proj, out = _exported(tmp_path)
    bad = out / "broken.xml"
    bad.write_text('<?xml version="1.0"?>\n<ipxact:component xmlns:ipxact="'
                   + IPXACT_2014_NS + '"><ipxact:name>broken', encoding="utf-8")
    res = verify_ipxact(proj, out)
    assert res["ok"] is False and res["exit_code"] == 1
    parse_errs = [d for d in res["diagnostics"] if d.code == "E_IPXACT_PARSE"]
    assert len(parse_errs) == 1
    assert parse_errs[0].severity.value == "error"
    assert parse_errs[0].span is not None and parse_errs[0].span.start.file == "broken.xml"
    assert "invalid XML" in parse_errs[0].message
    # The 9 valid components are still verified.
    assert res["checked"] == 9
    assert all(d["status"] == "ok" for d in res["details"])
    assert res["mismatch_count"] == 1 and res["warning_count"] == 0

    # Single malformed file as the target: no exception, parse error reported.
    res_single = verify_ipxact(proj, bad)
    assert res_single["ok"] is False and res_single["exit_code"] == 1
    assert "E_IPXACT_PARSE" in [d.code for d in res_single["diagnostics"]]


def test_bad_component_structure_and_wrong_root(tmp_path: Path):
    proj, out = _exported(tmp_path)
    # Valid XML, wrong namespace / wrong root.
    (out / "other.xml").write_text("<root><child/></root>", encoding="utf-8")
    # Component missing required VLNV element <ipxact:version>.
    (out / "noversion.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<ipxact:component xmlns:ipxact="{IPXACT_2014_NS}">\n'
        '  <ipxact:vendor>v</ipxact:vendor>\n  <ipxact:library>l</ipxact:library>\n'
        '  <ipxact:name>noversion</ipxact:name>\n</ipxact:component>\n',
        encoding="utf-8",
    )
    res = verify_ipxact(proj, out)
    assert res["ok"] is False and res["exit_code"] == 1
    parse_errs = [d for d in res["diagnostics"] if d.code == "E_IPXACT_PARSE"]
    assert len(parse_errs) == 2
    files = {d.span.start.file for d in parse_errs if d.span is not None}
    assert files == {"other.xml", "noversion.xml"}
    assert any("not in the IP-XACT 2014 namespace" in d.message for d in parse_errs)
    assert any("missing required VLNV" in d.message and "version" in d.message for d in parse_errs)


def test_namespace_prefix_and_default_namespace_are_accepted(tmp_path: Path):
    proj, out = _exported(tmp_path)
    # Different prefix: ipxact -> x
    p1 = out / "gpio_ctrl.xml"
    text = p1.read_text(encoding="utf-8")
    text = (text.replace(f'xmlns:ipxact="{IPXACT_2014_NS}"', f'xmlns:x="{IPXACT_2014_NS}"')
                .replace("<ipxact:", "<x:").replace("</ipxact:", "</x:"))
    p1.write_text(text, encoding="utf-8")
    # Default namespace (no prefix at all)
    p2 = out / "pwm_ctrl.xml"
    text2 = p2.read_text(encoding="utf-8")
    text2 = (text2.replace(f'xmlns:ipxact="{IPXACT_2014_NS}"', f'xmlns="{IPXACT_2014_NS}"')
                 .replace("<ipxact:", "<").replace("</ipxact:", "</"))
    p2.write_text(text2, encoding="utf-8")

    res = verify_ipxact(proj, out)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["mismatch_count"] == 0 and res["warning_count"] == 0
    assert res["diagnostics"] == []
    assert all(d["status"] == "ok" for d in res["details"])


def test_single_xml_file_target_reports_missing_components(tmp_path: Path):
    proj, out = _exported(tmp_path)
    res = verify_ipxact(proj, out / "gpio_ctrl.xml")
    assert res["ok"] is True and res["exit_code"] == 0  # missing components are warnings
    assert res["checked"] == 9
    assert res["mismatch_count"] == 0 and res["warning_count"] == 8
    by_name = {d["name"]: d for d in res["details"]}
    assert by_name["gpio_ctrl"]["status"] == "ok"
    assert by_name["gpio_ctrl"]["file"] == "gpio_ctrl.xml"
    assert all(by_name[n]["status"] == "missing" for n in EXPECTED_COMPONENTS if n != "gpio_ctrl")

    strict_res = verify_ipxact(proj, out / "gpio_ctrl.xml", strict=True)
    assert strict_res["ok"] is False and strict_res["exit_code"] == 1
    assert strict_res["mismatch_count"] == 8 and strict_res["warning_count"] == 0


def test_directory_recursive_scan_and_extra_component_ignored(tmp_path: Path):
    proj, out = _exported(tmp_path, with_design=True)
    nested = out / "nested" / "deep"
    nested.mkdir(parents=True)
    (out / "gpio_ctrl.xml").rename(nested / "gpio_ctrl.xml")
    (out / "sync_fifo.xml").rename(nested / "sync_fifo.xml")
    (out / "demo_soc.design.xml").rename(nested / "demo_soc.design.xml")
    (out / "pwm_ctrl.xml").rename(out / "nested" / "pwm_ctrl.xml")
    # Extra IP-XACT component that has no RTL counterpart: ignored.
    (out / "ghost.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<ipxact:component xmlns:ipxact="{IPXACT_2014_NS}">\n'
        '  <ipxact:vendor>zhangfan.io</ipxact:vendor>\n'
        '  <ipxact:library>autointeg</ipxact:library>\n'
        '  <ipxact:name>ghost</ipxact:name>\n'
        '  <ipxact:version>1.0</ipxact:version>\n'
        '</ipxact:component>\n', encoding="utf-8",
    )
    res = verify_ipxact(proj, out)
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["checked"] == 9
    assert res["mismatch_count"] == 0 and res["warning_count"] == 0
    assert [d.code for d in res["diagnostics"]] == ["I_IPXACT_SKIPPED_DESIGN"]
    assert res["diagnostics"][0].span.start.file == "nested/deep/demo_soc.design.xml"
    by_name = {d["name"]: d for d in res["details"]}
    assert by_name["gpio_ctrl"]["file"] == "nested/deep/gpio_ctrl.xml"
    assert by_name["pwm_ctrl"]["file"] == "nested/pwm_ctrl.xml"
    assert by_name["gpio_ctrl"]["status"] == "ok"


def test_missing_target_and_invalid_project(tmp_path: Path):
    proj, out = _exported(tmp_path)
    res = verify_ipxact(proj, tmp_path / "no_such_ipxact")
    assert res["ok"] is False and res["exit_code"] == 1
    assert res["mismatch_count"] == 1 and res["warning_count"] == 0
    assert [d.code for d in res["diagnostics"]] == ["E_FILE_NOT_FOUND"]
    assert res["details"] == []

    bad = _copy_demo(tmp_path, "bad")
    (bad / "rtl.f").unlink()
    before = _snapshot(bad)
    res_bad = verify_ipxact(bad, out)
    assert res_bad["ok"] is False and res_bad["exit_code"] == 1
    assert res_bad["checked"] == 0 and res_bad["details"] == []
    assert "E_FILE_NOT_FOUND" in [d.code for d in res_bad["diagnostics"]]
    assert _snapshot(bad) == before


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def test_cli_verify_ipxact_stdout_exit_codes_strict_and_usage(tmp_path: Path, capsys):
    proj, out = _exported(tmp_path, with_design=True)
    rc = cli_main(["verify-ipxact", str(proj), str(out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "checked: 9 component(s)" in text
    assert "OK" in text and "demo_soc" in text and "gpio_ctrl" in text
    assert "mismatch: 0 error(s), warning: 0 warning(s)" in text
    assert "I_IPXACT_SKIPPED_DESIGN" in text
    assert "result: OK" in text

    # Port tamper -> MISMATCH + error with file/component/port, exit 1.
    proj_bad, out_bad = _exported(tmp_path / "bad_port")

    def drop_port(root: ET.Element) -> None:
        ports = root.find("ipxact:model/ipxact:ports", NS)
        ports.remove(_port_el(root, "rx_valid"))

    _edit_xml(out_bad / "uart_ctrl.xml", drop_port)
    rc = cli_main(["verify-ipxact", str(proj_bad), str(out_bad)])
    assert rc == 1
    text = capsys.readouterr().out
    assert "MISMATCH" in text and "uart_ctrl" in text
    assert "E_IPXACT_MISMATCH" in text
    assert "uart_ctrl.xml" in text and "rx_valid" in text
    assert "result: MISMATCH" in text

    # Missing component: warning exit 0 by default, exit 1 with --strict.
    proj_miss, out_miss = _exported(tmp_path / "missing")
    (out_miss / "pwm_ctrl.xml").unlink()
    rc = cli_main(["verify-ipxact", str(proj_miss), str(out_miss)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "MISSING" in text and "pwm_ctrl" in text
    assert "W_IPXACT_MISSING_COMPONENT" in text
    assert "warning: 1 warning(s)" in text and "result: OK" in text
    rc = cli_main(["verify-ipxact", str(proj_miss), str(out_miss), "--strict"])
    assert rc == 1
    text = capsys.readouterr().out
    assert "mismatch: 1 error(s), warning: 0 warning(s)" in text
    assert "W_IPXACT_MISSING_COMPONENT" in text and "result: MISMATCH" in text

    # Nonexistent IP-XACT target: exit 1 with E_FILE_NOT_FOUND.
    rc = cli_main(["verify-ipxact", str(proj), str(tmp_path / "nope")])
    assert rc == 1
    assert "E_FILE_NOT_FOUND" in capsys.readouterr().out

    # Missing positional argument -> argparse usage error (exit 2).
    with pytest.raises(SystemExit) as excinfo:
        cli_main(["verify-ipxact", str(proj)])
    assert excinfo.value.code == 2


def test_verify_does_not_change_default_build_check_export(tmp_path: Path):
    proj, out = _exported(tmp_path)
    first = build_project(proj)
    assert first["ok"] is True
    build_out = proj / "out"
    before = _snapshot(build_out)
    manifest_before = (build_out / ".autointeg-manifest.json").read_bytes()
    state_before = (proj / ".autointeg" / "build-state.json").read_bytes()

    res = verify_ipxact(proj, out)
    assert res["ok"] is True
    assert _snapshot(build_out) == before
    assert (build_out / ".autointeg-manifest.json").read_bytes() == manifest_before
    assert (proj / ".autointeg" / "build-state.json").read_bytes() == state_before

    # Default export-ipxact remains component-only and byte-stable.
    out2 = tmp_path / "export_again"
    exp = export_ipxact(proj, out2)
    assert exp["ok"] is True and "designs" not in exp and len(exp["components"]) == 9
    for name in EXPECTED_COMPONENTS:
        assert (out2 / f"{name}.xml").read_bytes() == (out / f"{name}.xml").read_bytes()

    second = build_project(proj)
    assert second["ok"] is True
    assert second["files"] == {"generated": 18, "changed": 0, "unchanged": 18, "removed": 0}
    assert (build_out / ".autointeg-manifest.json").read_bytes() == manifest_before
