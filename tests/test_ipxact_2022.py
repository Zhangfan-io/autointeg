# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Tests for IP-XACT 2014/2022 export and 2014/2022 component verification.

The test suite itself stays pure standard library and offline.  Local XSD
validation record (performed manually with lxml + official Accellera schemas,
not a project dependency and not invoked here):

* schemas: ``edaa-org/IPXACT-Schema`` ``ieee-1685-2014/index.xsd`` and
  ``ieee-1685-2022/index.xsd`` (namespaces ``.../1685-2014`` and ``.../1685-2022``)
* ``examples/demo_soc`` default export (9 components + 1 design) against the
  2014 XSD: 10/10 VALID; byte-identical to the pre-2022 baseline output.
* ``examples/demo_soc --ipxact-version 2022`` (9 components + 1 design)
  against the 2022 XSD: 10/10 VALID.
* fixture project with ``partSelect`` + ``tiedValue`` + hierarchy wrapper:
  both 2014 and 2022 outputs VALID; verified with the same schemas.
"""
from __future__ import annotations

import hashlib
import shutil
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from autointeg.cli import main as cli_main
from autointeg.ipxact import IPXACT_2014_NS, IPXACT_2022_NS
from autointeg.service import export_ipxact, verify_ipxact

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo_soc"
NS14 = {"ipxact": IPXACT_2014_NS}
NS22 = {"ipxact": IPXACT_2022_NS}
Q14 = lambda tag: f"{{{IPXACT_2014_NS}}}{tag}"  # noqa: E731
Q22 = lambda tag: f"{{{IPXACT_2022_NS}}}{tag}"  # noqa: E731

# Baseline hashes of the default (2014) demo_soc export produced before 2022
# support was added; these must never change.
BASELINE_2014_SHA256 = {
    "demo_soc.xml": "1095e274cf9949639f94bdc78cf86a48df1fa68c597a6088b168f6435e31259d",
    "demo_soc.design.xml": "9febd30e8faec36924ae9e609a5e44e4131793b853348de1ab2ae28f96f25d2d",
}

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

SMALL_RTL = {
    "sink4.v": "module sink4(input wire [3:0] a, output wire [3:0] y); assign y = a; endmodule\n",
    "sink1.v": "module sink1(input wire en, output wire q); assign q = en; endmodule\n",
}


def _copy_demo(tmp_path: Path, name: str = "proj") -> Path:
    dst = tmp_path / name
    shutil.copytree(
        DEMO, dst,
        ignore=shutil.ignore_patterns("out", ".autointeg", "__pycache__", ".pytest_cache"),
    )
    return dst


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _connections(root: ET.Element, ns: str) -> list[dict]:
    q = lambda tag: f"{{{ns}}}{tag}"  # noqa: E731
    out = []
    for c in root.findall(f"{q('adHocConnections')}/{q('adHocConnection')}"):
        tied = c.findtext(q("tiedValue"))
        refs = []
        for pr in c.find(q("portReferences")):
            tag = pr.tag.split("}")[1]
            rng_el = pr.find(f"{q('partSelect')}/{q('range')}")
            if rng_el is None:
                rng = None
            else:
                rng = (int(rng_el.findtext(q("left"))), int(rng_el.findtext(q("right"))))
            refs.append((tag, dict(pr.attrib), rng))
        out.append({
            "name": c.findtext(q("name")),
            "tied": int(tied) if tied is not None else None,
            "refs": refs,
        })
    return out


def _port_el(root: ET.Element, ns: str, name: str) -> ET.Element:
    q = lambda tag: f"{{{ns}}}{tag}"  # noqa: E731
    for port in root.findall(f"{q('model')}/{q('ports')}/{q('port')}"):
        if port.findtext(q("name")) == name:
            return port
    raise AssertionError(f"port {name} not found")


def _edit_xml(path: Path, fn) -> None:
    ET.register_namespace("ipxact", IPXACT_2022_NS)
    tree = ET.parse(path)
    fn(tree.getroot())
    tree.write(path, encoding="utf-8", xml_declaration=True)


# ---------------------------------------------------------------------------
# 2014 default output regression (byte identical)
# ---------------------------------------------------------------------------

def test_2014_default_output_is_byte_identical_and_unchanged(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out_default = tmp_path / "out_default"
    out_explicit = tmp_path / "out_explicit"
    r_default = export_ipxact(proj, out_default, include_design=True)
    r_explicit = export_ipxact(proj, out_explicit, include_design=True, ipxact_version="2014")
    assert r_default["ok"] is True and r_explicit["ok"] is True
    names = sorted(p.name for p in out_default.iterdir())
    assert names == sorted([f"{n}.xml" for n in EXPECTED_COMPONENTS] + ["demo_soc.design.xml"])
    for name in names:
        assert (out_default / name).read_bytes() == (out_explicit / name).read_bytes()

    # Byte-for-byte compatibility with the pre-2022 baseline output.
    for name, digest in BASELINE_2014_SHA256.items():
        assert _sha256(out_default / name) == digest
    for name in names:
        text = (out_default / name).read_text(encoding="utf-8")
        assert f'xmlns:ipxact="{IPXACT_2014_NS}"' in text
        assert "1685-2022" not in text
    design_text = (out_default / "demo_soc.design.xml").read_text(encoding="utf-8")
    assert 'componentRef="u_periph"' in design_text
    assert "componentInstanceRef=" not in design_text


# ---------------------------------------------------------------------------
# 2022 component + design structure
# ---------------------------------------------------------------------------

def test_2022_component_and_design_structure(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "out22"
    res = export_ipxact(proj, out, include_design=True, ipxact_version="2022")
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["components"] == EXPECTED_COMPONENTS
    assert res["designs"] == ["demo_soc"]
    assert res["component_refs"] == 2 and res["connections"] == 28 and res["skipped"] == []
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [f"{n}.xml" for n in EXPECTED_COMPONENTS] + ["demo_soc.design.xml"]
    )
    for p in out.iterdir():
        text = p.read_text(encoding="utf-8")
        assert f'xmlns:ipxact="{IPXACT_2022_NS}"' in text
        assert IPXACT_2014_NS not in text

    # Component structure (same port/parameter/fileSet content as 2014, 2022 ns).
    comp = ET.parse(out / "demo_soc.xml").getroot()
    assert comp.tag == Q22("component")
    assert comp.findtext(Q22("vendor")) == "zhangfan.io"
    assert comp.findtext(Q22("library")) == "autointeg"
    assert comp.findtext(Q22("name")) == "demo_soc"
    assert comp.findtext(Q22("version")) == "1.0"
    ports = comp.findall(f"{Q22('model')}/{Q22('ports')}/{Q22('port')}", NS22)
    assert len(ports) == 28
    by_name = {p.findtext(Q22("name")): p for p in ports}
    pad_wire = by_name["gpio_pad"].find(Q22("wire"), NS22)
    assert pad_wire.findtext(Q22("direction")) == "inout"
    vec = pad_wire.find(f"{Q22('vectors')}/{Q22('vector')}", NS22)
    assert vec.findtext(Q22("left")) == "7" and vec.findtext(Q22("right")) == "0"
    clk_wire = by_name["clk"].find(Q22("wire"), NS22)
    assert clk_wire.findtext(Q22("direction")) == "in"
    assert clk_wire.find(Q22("vectors"), NS22) is None
    fifo = ET.parse(out / "sync_fifo.xml").getroot()
    params = [(p.findtext(Q22("name")), p.findtext(Q22("value")))
              for p in fifo.findall(f"{Q22('parameters')}/{Q22('parameter')}", NS22)]
    assert params == [("WIDTH", "8"), ("DEPTH", "16")]
    files = [f.findtext(Q22("name"))
             for f in fifo.findall(f"{Q22('fileSets')}/{Q22('fileSet')}/{Q22('file')}", NS22)]
    assert files == ["rtl/sync_fifo.v"]

    # Design structure: 2022 uses componentInstanceRef on internalPortReference.
    design = ET.parse(out / "demo_soc.design.xml").getroot()
    assert design.tag == Q22("design")
    assert design.findtext(Q22("name")) == "demo_soc"
    insts = design.findall(f"{Q22('componentInstances')}/{Q22('componentInstance')}", NS22)
    assert [i.findtext(Q22("instanceName")) for i in insts] == ["u_periph", "u_subsys"]
    assert [i.find(Q22("componentRef"), NS22).attrib["name"] for i in insts] == [
        "demo_soc__h_u_periph", "demo_soc__h_u_subsys",
    ]
    assert all(i.find(Q22("componentRef"), NS22).attrib == {
        "vendor": "zhangfan.io", "library": "autointeg",
        "name": i.find(Q22("componentRef"), NS22).attrib["name"], "version": "1.0",
    } for i in insts)

    conns = _connections(design, IPXACT_2022_NS)
    assert len(conns) == 28
    for c in conns:
        assert all(r[1].get("portRef") for r in c["refs"])
        for tag, attrs, _rng in c["refs"]:
            if tag == "internalPortReference":
                assert "componentInstanceRef" in attrs
                assert "componentRef" not in attrs
            else:
                assert tag == "externalPortReference"
                assert "componentInstanceRef" not in attrs
    clk = [c for c in conns if any(r[0] == "externalPortReference" and r[1]["portRef"] == "clk"
                                   for r in c["refs"])][0]
    assert [(r[0], r[1].get("componentInstanceRef"), r[1]["portRef"]) for r in clk["refs"]] == [
        ("internalPortReference", "u_periph", "u_gpio_clk"),
        ("internalPortReference", "u_subsys", "u_fifo_clk"),
        ("externalPortReference", None, "clk"),
    ]
    design_text = (out / "demo_soc.design.xml").read_text(encoding="utf-8")
    assert 'componentInstanceRef="u_periph"' in design_text
    assert 'componentRef="u_periph"' not in design_text


def test_2022_partselect_and_tiedvalue_structure(tmp_path: Path):
    proj = tmp_path / "slice_proj"
    (proj / "rtl").mkdir(parents=True)
    (proj / "design").mkdir()
    for fname, text in SMALL_RTL.items():
        (proj / "rtl" / fname).write_text(text, encoding="utf-8")
    (proj / "rtl.f").write_text("".join(f"rtl/{f}\n" for f in SMALL_RTL), encoding="utf-8")
    (proj / "design" / "top.cfg").write_text(textwrap.dedent("""\
        port top.p input [7:0];
        ip top.u_sink4 : sink4 from "rtl/sink4.v" {
          connect a = top.p[7:4];
        }
        ip top.u_sink1 : sink1 from "rtl/sink1.v" {
          connect en = 1'b1;
        }
        connect top.y = top.u_sink4.y;
        connect top.y1 = top.u_sink1.q;
        connect top.tie = 1'b0;
        """), encoding="utf-8")
    out14, out22 = tmp_path / "out14", tmp_path / "out22"
    r14 = export_ipxact(proj, out14, include_design=True)
    r22 = export_ipxact(proj, out22, include_design=True, ipxact_version="2022")
    assert r14["ok"] is True and r22["ok"] is True
    assert r14["connections"] == 5 and r22["connections"] == 5

    d14 = ET.parse(out14 / "top.design.xml").getroot()
    c14 = _connections(d14, IPXACT_2014_NS)
    part14 = [c for c in c14 if any(r[2] == (7, 4) for r in c["refs"])]
    assert len(part14) == 1
    assert part14[0]["refs"] == [
        ("internalPortReference", {"componentRef": "u_sink4", "portRef": "a"}, None),
        ("externalPortReference", {"portRef": "p"}, (7, 4)),
    ]

    d22 = ET.parse(out22 / "top.design.xml").getroot()
    c22 = _connections(d22, IPXACT_2022_NS)
    part22 = [c for c in c22 if any(r[2] == (7, 4) for r in c["refs"])]
    assert len(part22) == 1
    assert part22[0]["refs"] == [
        ("internalPortReference", {"componentInstanceRef": "u_sink4", "portRef": "a"}, None),
        ("externalPortReference", {"portRef": "p"}, (7, 4)),
    ]
    tied = {(c["tied"], tuple((r[0], r[1].get("componentInstanceRef"), r[1]["portRef"], r[2])
                              for r in c["refs"])) for c in c22 if c["tied"] is not None}
    assert tied == {
        (1, (("internalPortReference", "u_sink1", "en", None),)),
        (0, (("externalPortReference", None, "tie", None),)),
    }
    # partSelect/range child structure under the 2022 namespace
    ext_p = [pr for c in c22 for pr in c["refs"] if pr[1].get("portRef") == "p"][0]
    assert ext_p[2] == (7, 4)
    text22 = (out22 / "top.design.xml").read_text(encoding="utf-8")
    assert f"<ipxact:partSelect>" in text22 or "<ipxact:partSelect>" in text22
    assert "<ipxact:left>7</ipxact:left>" in text22 and "<ipxact:right>4</ipxact:right>" in text22
    assert "<ipxact:tiedValue>1</ipxact:tiedValue>" in text22
    assert "<ipxact:tiedValue>0</ipxact:tiedValue>" in text22
    assert "componentInstanceRef=" in text22 and 'componentRef="u_sink4"' not in text22


# ---------------------------------------------------------------------------
# verify-ipxact with 2022 + mixed directories
# ---------------------------------------------------------------------------

def test_verify_accepts_2022_and_mixed_2014_2022_directories(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out14 = tmp_path / "out14"
    out22 = tmp_path / "out22"
    assert export_ipxact(proj, out14, include_design=True)["ok"] is True
    assert export_ipxact(proj, out22, include_design=True, ipxact_version="2022")["ok"] is True

    res22 = verify_ipxact(proj, out22)
    assert res22["ok"] is True and res22["exit_code"] == 0
    assert res22["checked"] == 9
    assert res22["mismatch_count"] == 0 and res22["warning_count"] == 0
    assert all(d["status"] == "ok" for d in res22["details"])
    assert [d.code for d in res22["diagnostics"]] == ["I_IPXACT_SKIPPED_DESIGN"]
    assert res22["diagnostics"][0].span.start.file == "demo_soc.design.xml"

    # Mixed directory: some components from 2014 export, the rest from 2022.
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    from14 = {"demo_soc.xml", "gpio_ctrl.xml", "sync_fifo.xml", "uart_ctrl.xml"}
    for p in out14.iterdir():
        if p.name in from14:
            shutil.copy2(p, mixed / p.name)
    for p in out22.iterdir():
        if p.name not in from14 and p.name != "demo_soc.design.xml":
            shutil.copy2(p, mixed / p.name)
    shutil.copy2(out14 / "demo_soc.design.xml", mixed / "demo_soc_2014.design.xml")
    shutil.copy2(out22 / "demo_soc.design.xml", mixed / "demo_soc_2022.design.xml")
    # sanity: both namespaces present in the mixed input
    assert any(IPXACT_2014_NS in (mixed / n).read_text(encoding="utf-8")
               for n in ("demo_soc.xml", "demo_soc_2014.design.xml"))
    assert any(IPXACT_2022_NS in (mixed / n).read_text(encoding="utf-8")
               for n in ("pwm_ctrl.xml", "spi_ctrl.xml", "demo_soc_2022.design.xml"))
    res_mixed = verify_ipxact(proj, mixed)
    assert res_mixed["ok"] is True and res_mixed["exit_code"] == 0
    assert res_mixed["checked"] == 9
    assert res_mixed["mismatch_count"] == 0 and res_mixed["warning_count"] == 0
    assert all(d["status"] == "ok" for d in res_mixed["details"])
    # Both design documents (one per schema version) are skipped with info.
    infos = [d for d in res_mixed["diagnostics"] if d.code == "I_IPXACT_SKIPPED_DESIGN"]
    assert len(infos) == 2
    assert all(d.severity.value == "info" for d in infos)


def test_verify_detects_2022_port_direction_and_width_mismatch(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "out22"
    assert export_ipxact(proj, out, ipxact_version="2022")["ok"] is True

    # Direction tamper: inout -> in (leaf gpio_ctrl port 'pad')
    def tamper_dir(root: ET.Element) -> None:
        _port_el(root, IPXACT_2022_NS, "pad").find(
            f"{Q22('wire')}/{Q22('direction')}").text = "in"

    _edit_xml(out / "gpio_ctrl.xml", tamper_dir)
    res = verify_ipxact(proj, out)
    assert res["ok"] is False and res["exit_code"] == 1
    assert res["checked"] == 9
    assert res["mismatch_count"] == 1 and res["warning_count"] == 0
    err = res["diagnostics"][0]
    assert err.code == "E_IPXACT_MISMATCH" and err.severity.value == "error"
    assert err.span is not None and err.span.start.file == "gpio_ctrl.xml"
    assert "gpio_ctrl" in err.message and "pad" in err.message
    assert "expected direction 'inout'" in err.message and "actual 'in'" in err.message
    assert {d["name"]: d["status"] for d in res["details"]}["gpio_ctrl"] == "mismatch"

    # Width/range tamper on a fresh 2022 export: din [7:0] -> [15:0]
    out2 = tmp_path / "out22b"
    assert export_ipxact(proj, out2, ipxact_version="2022")["ok"] is True

    def tamper_width(root: ET.Element) -> None:
        vec = _port_el(root, IPXACT_2022_NS, "din").find(
            f"{Q22('wire')}/{Q22('vectors')}/{Q22('vector')}")
        vec.find(Q22("left")).text = "15"

    _edit_xml(out2 / "gpio_ctrl.xml", tamper_width)
    res2 = verify_ipxact(proj, out2)
    assert res2["ok"] is False and res2["exit_code"] == 1
    assert res2["mismatch_count"] == 1 and res2["warning_count"] == 0
    err2 = res2["diagnostics"][0]
    assert err2.code == "E_IPXACT_MISMATCH"
    assert err2.span is not None and err2.span.start.file == "gpio_ctrl.xml"
    assert "gpio_ctrl" in err2.message and "din" in err2.message
    assert "expected range [7:0] (8 bit)" in err2.message
    assert "actual range [15:0] (16 bit)" in err2.message


def test_verify_rejects_unknown_namespace_and_2022_malformed_xml(tmp_path: Path):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "out"
    assert export_ipxact(proj, out, ipxact_version="2022")["ok"] is True
    (out / "future.xml").write_text(
        '<?xml version="1.0"?>\n<ipxact:component xmlns:ipxact='
        '"http://www.accellera.org/XMLSchema/IPXACT/1685-2099">'
        '<ipxact:vendor>v</ipxact:vendor><ipxact:library>l</ipxact:library>'
        '<ipxact:name>x</ipxact:name><ipxact:version>1</ipxact:version>'
        '</ipxact:component>\n', encoding="utf-8")
    (out / "broken22.xml").write_text(
        f'<?xml version="1.0"?>\n<ipxact:component xmlns:ipxact="{IPXACT_2022_NS}">'
        '<ipxact:vendor>v</ipxact:vendor>', encoding="utf-8")
    res = verify_ipxact(proj, out)
    assert res["ok"] is False and res["exit_code"] == 1
    parse_errs = [d for d in res["diagnostics"] if d.code == "E_IPXACT_PARSE"]
    assert len(parse_errs) == 2
    files = {d.span.start.file for d in parse_errs if d.span is not None}
    assert files == {"future.xml", "broken22.xml"}
    assert any("unexpected namespace" in d.message for d in parse_errs)
    assert any("invalid XML" in d.message for d in parse_errs)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def test_cli_ipxact_version_2022_roundtrip_and_invalid_version(tmp_path: Path, capsys):
    proj = _copy_demo(tmp_path)
    out = tmp_path / "cli_out22"
    rc = cli_main(["export-ipxact", str(proj), "--ipxact-version", "2022",
                   "--design", "-o", str(out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "components: 9" in text and "designs: 1" in text
    assert "component refs: 2" in text and "connections: 28" in text and "skipped: 0" in text
    design = ET.parse(out / "demo_soc.design.xml").getroot()
    assert design.tag == Q22("design")

    rc = cli_main(["verify-ipxact", str(proj), str(out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "checked: 9 component(s)" in text and "mismatch: 0 error(s), warning: 0 warning(s)" in text
    assert "result: OK" in text

    # Default CLI without --ipxact-version remains 2014.
    out_default = tmp_path / "cli_default"
    assert cli_main(["export-ipxact", str(proj), "-o", str(out_default)]) == 0
    capsys.readouterr()
    c14 = ET.parse(out_default / "demo_soc.xml").getroot()
    assert c14.tag == Q14("component")

    # Invalid --ipxact-version is a usage error (argparse exit code 2).
    with pytest.raises(SystemExit) as excinfo:
        cli_main(["export-ipxact", str(proj), "--ipxact-version", "2020"])
    assert excinfo.value.code == 2

    # Service API also rejects an unsupported version cleanly (no files written).
    bad_out = tmp_path / "bad_out"
    res = export_ipxact(proj, bad_out, ipxact_version="2020")
    assert res["ok"] is False and res["exit_code"] == 1
    assert "E_IPXACT_VERSION" in [d.code for d in res["diagnostics"]]
    assert not bad_out.exists()
