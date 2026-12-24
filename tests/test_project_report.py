from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from autointeg.cli import main


class _Audit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids: set[str] = set()
        self.hrefs: list[str] = []
        self.css: list[str] = []
        self.scripts = 0
        self.srcs: list[str] = []
        self.forms = 0

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if "id" in d:
            self.ids.add(d["id"])
        if tag == "a" and "href" in d:
            self.hrefs.append(d["href"])
        if tag == "link" and d.get("rel") == "stylesheet":
            self.css.append(d.get("href", ""))
        if tag == "script":
            self.scripts += 1
        if tag in ("script", "img", "iframe") and "src" in d:
            self.srcs.append(d["src"])
        if tag == "form":
            self.forms += 1


def _audit_tree(out: Path):
    audits = {}
    raw = {}
    for f in sorted(out.rglob("*.html")):
        rel = f.relative_to(out).as_posix()
        text = f.read_text(encoding="utf-8")
        a = _Audit()
        a.feed(text)
        audits[rel] = a
        raw[rel] = text
        assert len(a.css) == 1, rel
        assert (f.parent / a.css[0]).resolve().is_file(), (rel, a.css)
        assert re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text) is None, rel
        assert re.search(r"\sstyle\s*=", text) is None, rel
        assert "http://" not in text and "https://" not in text, rel
        if rel.endswith("report/signals.html"):
            assert set(a.srcs) == {"search-data.js", "search.js"}, rel
            assert a.forms == 1
        else:
            assert a.scripts == 0 and not a.srcs and a.forms == 0, rel
    bad = []
    for rel, a in audits.items():
        for href in a.hrefs:
            if href.startswith(("http:", "https:", "//", "mailto:", "javascript:")):
                bad.append((rel, href, "external"))
                continue
            path, _, frag = href.partition("#")
            base = (out / rel).parent
            target = (base / path).resolve() if path else (out / rel).resolve()
            try:
                tgt_rel = target.relative_to(out.resolve()).as_posix()
            except ValueError:
                bad.append((rel, href, "outside"))
                continue
            if not target.exists():
                bad.append((rel, href, "missing"))
                continue
            if frag and tgt_rel in audits and frag not in audits[tgt_rel].ids:
                bad.append((rel, href, "anchor"))
    assert not bad, bad[:10]
    return audits, raw


def _project(tmp_path: Path, *, second: bool = False) -> Path:
    (tmp_path / "rtl").mkdir(parents=True, exist_ok=True)
    (tmp_path / "design").mkdir(exist_ok=True)
    (tmp_path / "rtl" / "uart.v").write_text(
        "module uart(input clk, input [7:0] rx, output tx, output [7:0] status); assign tx=rx[0]; assign status=rx; endmodule\n",
        encoding="utf-8")
    (tmp_path / "rtl" / "fifo.v").write_text(
        "module fifo #(parameter W=4)(input clk, input [W-1:0] d, output [W-1:0] q); assign q=d; endmodule\n",
        encoding="utf-8")
    (tmp_path / "rtl.f").write_text("rtl/uart.v\nrtl/fifo.v\n", encoding="utf-8")
    (tmp_path / "design" / "chip.cfg").write_text(
        '''ip chip.wrap.u1 : uart from "rtl/uart.v";
ip chip.u2 : fifo (W = 8) from "rtl/fifo.v";
connect chip.wrap.u1.clk = chip.clk;
connect chip.wrap.u1.rx = chip.rx;
connect chip.u2.clk = chip.clk;
connect chip.u2.d = chip.wrap.u1.status;
connect chip.tx = chip.wrap.u1.tx;
connect chip.q = chip.u2.q;
''',
        encoding="utf-8",
    )
    if second:
        (tmp_path / "design" / "second.cfg").write_text(
            '''ip second.u_fifo : fifo (W = 4) from "rtl/fifo.v";
connect second.u_fifo.clk = second.clk;
connect second.u_fifo.d = second.d;
connect second.q = second.u_fifo.q;
''',
            encoding="utf-8",
        )
    return tmp_path


def test_single_top_report_static_links_offline_and_artifacts(tmp_path: Path, capsys):
    proj = _project(tmp_path)
    out = tmp_path / "out"
    assert main(["build", str(proj), "-o", str(out)]) == 0
    capsys.readouterr()
    audits, raw = _audit_tree(out)
    for rel in ("report.html", "report/checks.html", "report/hierarchy.html", "report/signals.html",
                "report/signals/scope-0000.html", "report/signals/scope-0001.html",
                "report/signals/nets-0001.html"):
        assert rel in audits, rel
    assert [r for r, a in audits.items() if a.forms] == ["report/signals.html"]
    assert [r for r, a in audits.items() if a.scripts] == ["report/signals.html"]
    main_html = raw["report.html"]
    assert "report/checks.html" in main_html and "report/signals.html" in main_html
    assert "report/style.css" in main_html
    assert "module chip" not in main_html and "endmodule" not in main_html
    css = (out / "report" / "style.css").read_text(encoding="utf-8")
    assert "@media (max-width:860px)" in css and "url(http" not in css
    assert "--dir-input:#0b63c5" in css
    summary = (out / "report" / "summary.md").read_text(encoding="utf-8")
    assert "connections.tsv" in summary
    assert "How an AI" not in summary and ".autointeg/versions" not in summary
    assert "检查汇总" in raw["report/checks.html"]
    assert "diag-W_UNUSED_OUTPUT" not in raw["report/checks.html"]  # this fixture has no diagnostics
    tsv = (out / "report" / "connections.tsv").read_text(encoding="utf-8")
    assert "wrap.u1.tx" in tsv or "top.tx" in tsv
    manifest = __import__("json").loads((out / ".autointeg-manifest.json").read_text(encoding="utf-8"))
    assert manifest["top_module"] == "chip"
    for rel in manifest["files"]:
        assert (out / rel).is_file(), rel
    # wrapper outputs exist and filelist names RTL and generated wrappers
    assert (out / "chip.v").is_file() and (out / "chip__h_wrap.v").is_file()
    fl = (out / "filelist.f").read_text(encoding="utf-8")
    assert "rtl/uart.v" in fl and "rtl/fifo.v" in fl and "chip.v" in fl and "chip__h_wrap.v" in fl


def test_checks_report_summarizes_codes_and_links_to_details(tmp_path: Path, capsys):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "design").mkdir()
    (tmp_path / "rtl" / "leaf.v").write_text(
        "module leaf(input a, output y); endmodule\n", encoding="utf-8")
    (tmp_path / "rtl.f").write_text("rtl/leaf.v\n", encoding="utf-8")
    (tmp_path / "design" / "top.cfg").write_text(
        'port top.a input;\nport top.z output;\nip top.u : leaf from "rtl/leaf.v" {\n'
        '    connect a = top.a;\n}\nconnect top.z = 1\'b0;\n',
        encoding="utf-8",
    )
    out = tmp_path / "out"
    assert main(["build", str(tmp_path), "-o", str(out)]) == 0
    capsys.readouterr()
    audits, raw = _audit_tree(out)
    assert "report/checks.html" in audits
    checks = raw["report/checks.html"]
    assert 'href="#diag-W_UNUSED_OUTPUT"' in checks
    assert 'id="diag-W_UNUSED_OUTPUT"' in checks
    assert "W_UNUSED_OUTPUT" in checks
    summary = (out / "report" / "summary.md").read_text(encoding="utf-8")
    assert "W_UNUSED_OUTPUT" in summary


def test_multi_top_report_overview_and_per_top_reports(tmp_path: Path, capsys):
    proj = _project(tmp_path, second=True)
    out = tmp_path / "out"
    assert main(["build", str(proj), "-o", str(out)]) == 0
    capsys.readouterr()
    audits, raw = _audit_tree(out)
    assert "report.html" in audits and audits["report.html"].css == ["report/style.css"]
    assert "tops/chip/report.html" in audits and "tops/second/report.html" in audits
    assert "tops/chip/report/signals.html" in audits
    root_html = raw["report.html"]
    assert "tops/chip/report.html" in root_html and "tops/second/report.html" in root_html
    assert "multi-top" in root_html.lower() or "Multi-top" in root_html
    assert "email" not in root_html
    manifest = __import__("json").loads((out / ".autointeg-manifest.json").read_text(encoding="utf-8"))
    assert manifest["top_module"] == "chip, second"
    # baseline bundle schema
    base = __import__("json").loads((out / "baseline.json").read_text(encoding="utf-8"))
    assert base["schema"] == "autointeg.multitop-baseline/1"
    assert sorted(base["tops"]) == ["chip", "second"]

