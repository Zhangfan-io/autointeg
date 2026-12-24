from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from autointeg.service import report_status
from autointeg.ui.__main__ import _bootstrap_folder
from autointeg.ui.server import create_server
from autointeg.ui.session import (
    DraftMismatchError,
    ProjectSession,
    SaveConflictError,
    UIError,
    UIValidationError,
)

STATIC_DIR = Path(__file__).parent.parent / "src" / "autointeg" / "ui" / "static"


def _project(tmp_path: Path, *, second_top: bool = False) -> Path:
    (tmp_path / "rtl").mkdir(parents=True, exist_ok=True)
    (tmp_path / "design").mkdir(exist_ok=True)
    (tmp_path / "rtl" / "uart.v").write_text(
        "module uart(input clk, input [7:0] rx, output tx); assign tx = rx[0]; endmodule\n", encoding="utf-8")
    (tmp_path / "rtl" / "fifo.v").write_text(
        "module fifo #(parameter W=4)(input clk, input [W-1:0] d, output [W-1:0] q); assign q=d; endmodule\n",
        encoding="utf-8")
    (tmp_path / "rtl.f").write_text("rtl/uart.v\nrtl/fifo.v\n", encoding="utf-8")
    (tmp_path / "design" / "chip.cfg").write_text(
        '''ip chip.wrap.u1 : uart from "rtl/uart.v";
ip chip.u2 : fifo (W = 4) from "rtl/fifo.v";
connect chip.wrap.u1.clk = chip.clk;
connect chip.wrap.u1.rx = chip.rx;
connect chip.u2.clk = chip.clk;
connect chip.u2.d = chip.din;
connect chip.tx = chip.wrap.u1.tx;
connect chip.q = chip.u2.q;
''',
        encoding="utf-8",
    )
    if second_top:
        (tmp_path / "design" / "second.cfg").write_text(
            '''ip second.u_fifo : fifo (W = 4) from "rtl/fifo.v";
connect second.u_fifo.clk = second.clk;
connect second.u_fifo.d = second.d;
connect second.q = second.u_fifo.q;
''',
            encoding="utf-8",
        )
    return tmp_path


def _row(draft, lhs):
    return next(c for c in draft["connections"] if c["lhs"] == lhs)


class _Client:
    def __init__(self, base: str, token: str):
        self.base = base.rstrip("/")
        self.token = token

    def request(self, method: str, path: str, body=None, *, token=True, headers=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        hdrs = {"x-autointeg-token": self.token} if token else {}
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()


def _start(project_dir: Path):
    server = create_server(project_dir, port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, thread


def _stop(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def test_session_payload_validate_save_digest_backup_conflict_and_build(tmp_path: Path):
    proj = _project(tmp_path, second_top=True)
    sess = ProjectSession(proj)
    p = sess.project_payload()
    assert p["project"]["name"] == proj.name and p["project"]["active_top"] == "chip"
    assert p["project"]["tops"] == ["chip", "second"]
    assert p["project"]["mode"] == "path" and p["project"]["can_add_instances"] is True
    assert p["validation"]["ok"] is True and p["validation"]["errors"] == 0
    assert p["project"]["report_status"]["state"] == "missing"
    root = p["hierarchy"]
    assert root["name"] == "chip" and root["is_leaf"] is False
    wrap = next(c for c in root["children"] if c["path"] == "wrap")
    assert wrap["is_leaf"] is False
    assert wrap["children"][0]["path"] == "wrap.u1" and wrap["children"][0]["module"] == "uart"
    assert {e["ref"] for e in p["validation"]["endpoints"]} >= {"top.clk", "top.rx", "top.tx", "wrap.u1.clk"}
    base = p["draft"]
    # edit connection and validate diff/digest
    d = json.loads(json.dumps(base))
    _row(d, "top.tx")["rhs"] = "~wrap.u1.tx"
    v = sess.validate(d, include_diff=True)
    assert v["ok"] is True and v["changed"] is True and v["diff"]
    assert "connect chip.tx = ~chip.wrap.u1.tx;" in v["cfg_text"]
    assert v["changes"]["count"] == 1
    # invalid connection targeted to the row
    bad = json.loads(json.dumps(base))
    rid = _row(bad, "top.tx")["id"]
    _row(bad, "top.tx")["rhs"] = "wrap.u1.nope"
    vb = sess.validate(bad)
    assert vb["ok"] is False and any(x["target"] == {"kind": "connection", "id": rid} for x in vb["diagnostics"])
    before = {f.name: f.read_bytes() for f in (proj / "design").glob("*.cfg")}
    with pytest.raises(DraftMismatchError):
        sess.save(d, expected_digest="0" * 64)
    with pytest.raises(UIValidationError):
        sess.save(bad, expected_digest=vb["draft_digest"])
    assert {f.name: f.read_bytes() for f in (proj / "design").glob("*.cfg")} == before
    # valid save: backup, canonical path cfg, only active top cfg rewritten
    second_before = (proj / "design" / "second.cfg").read_bytes()
    saved = sess.save(d, expected_digest=v["draft_digest"])
    assert saved["saved"] is True and saved["backup"].startswith(".autointeg/backups/")
    assert (proj / saved["backup"]).is_file()
    assert saved["changed_files"] == ["design/chip.cfg"]
    assert (proj / "design" / "second.cfg").read_bytes() == second_before
    text = (proj / "design" / "chip.cfg").read_text(encoding="utf-8")
    assert "connect chip.tx = ~chip.wrap.u1.tx;" in text
    assert "port chip.tx output;" in text  # inferred top ports made explicit on canonical rewrite
    assert not list(proj.rglob("*.work")) and not (proj / ".autointeg" / "cache").exists()
    # saving identical draft is noop
    p2 = sess.project_payload()
    v2 = sess.validate(p2["draft"])
    res2 = sess.save(p2["draft"], expected_digest=v2["draft_digest"])
    assert res2["saved"] is False and res2["noop"] is True
    # build updates report state; subsequent save makes stale
    built = sess.build_output()
    assert built["ok"] is True and built["report_status"]["state"] == "current"
    assert (proj / "out" / "chip.v").is_file() and (proj / "out" / "second.v").is_file()
    p3 = sess.project_payload()
    d3 = json.loads(json.dumps(p3["draft"]))
    _row(d3, "top.tx")["rhs"] = "wrap.u1.tx"
    v3 = sess.validate(d3)
    res3 = sess.save(d3, expected_digest=v3["draft_digest"])
    assert res3["report_status"]["state"] == "stale"
    # external modification conflict
    chip = proj / "design" / "chip.cfg"
    chip.write_text(chip.read_text(encoding="utf-8") + "\n// external\n", encoding="utf-8")
    p4 = sess.project_payload()
    assert p4["validation"]["disk_changed"] is True
    d4 = json.loads(json.dumps(p4["draft"]))
    _row(d4, "top.tx")["rhs"] = "~wrap.u1.tx"
    v4 = sess.validate(d4)
    assert v4["disk_changed"] is True
    with pytest.raises(SaveConflictError):
        sess.save(d4, expected_digest=v4["draft_digest"])
    with pytest.raises(SaveConflictError):
        sess.build_output()


def test_session_add_instance_and_hierarchy_ops(tmp_path: Path):
    proj = _project(tmp_path, second_top=True)
    sess = ProjectSession(proj)
    # add an IP instance under a wrapper parent with params
    res = sess.add_instance({"parent": "wrap", "name": "f2", "module": "fifo",
                             "file": "rtl/fifo.v", "params": "W=8"})
    assert res["ok"] and res["instance"]["path"] == "chip.wrap.f2"
    chip_text = (proj / "design" / "chip.cfg").read_text(encoding="utf-8")
    assert 'ip chip.wrap.f2 : fifo (W = 8) from "rtl/fifo.v" {' in chip_text
    assert "// output q [7:0]" in chip_text
    assert any(i.rel_path == ("wrap", "f2") for i in sess.project.ips)
    # errors: not in rtl.f, unknown module, duplicate path, bad parent, bad identifier
    with pytest.raises(UIError):
        sess.add_instance({"parent": "", "name": "x", "module": "uart", "file": "rtl/missing.v"})
    with pytest.raises(UIError):
        sess.add_instance({"parent": "", "name": "x", "module": "uart", "file": "rtl/uart.v", "params": "NOPE=1"})
    with pytest.raises(UIError):
        sess.add_instance({"parent": "", "name": "u2", "module": "fifo", "file": "rtl/fifo.v"})
    with pytest.raises(UIError):
        sess.add_instance({"parent": "no_such_parent", "name": "x", "module": "uart", "file": "rtl/uart.v"})
    with pytest.raises(UIError):
        sess.add_instance({"parent": "", "name": "1bad", "module": "uart", "file": "rtl/uart.v"})
    # encapsulate direct children wrap and u2 under new hierarchy layer grp
    res = sess.encapsulate({"parent": "", "name": "grp", "children": ["wrap", "u2"]})
    assert res["ok"]
    text = (proj / "design" / "chip.cfg").read_text(encoding="utf-8")
    assert "ip chip.grp.wrap.u1 : uart from \"rtl/uart.v\" {" in text
    assert "ip chip.grp.u2 : fifo (W = 4)" in text and "ip chip.grp.wrap.f2 : fifo (W = 8)" in text
    assert "connect clk = chip.clk; // input" in text
    assert "connect chip.tx = chip.grp.wrap.u1.tx;" in text
    assert sess.build_output()["ok"] is True
    # unwrap grp returns paths; connections remain valid
    res = sess.unwrap({"path": "grp"})
    assert res["ok"]
    text = (proj / "design" / "chip.cfg").read_text(encoding="utf-8")
    assert "ip chip.wrap.u1" in text and "ip chip.u2" in text and "chip.grp" not in text
    assert sess.build_output()["ok"] is True
    # unwrap on IP leaf rejected
    with pytest.raises(UIError):
        sess.unwrap({"path": "wrap.u1"})
    # delete subtree wrap.u1 and u2
    res = sess.delete_instances({"paths": ["wrap.u1"]})
    assert res["ok"] and not any(i.rel_path == ("wrap", "u1") for i in sess.project.ips)
    # delete whole active top chip by deleting all its IPs (second top remains) -> switches active top & deletes file
    chip_cfg = proj / "design" / "chip.cfg"
    chip_paths = [".".join(ip.rel_path) for ip in sess.project.ips if ip.top == "chip"]
    res = sess.delete_instances({"paths": chip_paths})
    assert res["ok"] and res["active_top"] == "second"
    assert not chip_cfg.exists()
    assert sess.project.tops == ["second"]
    assert sess.project_payload()["project"]["active_top"] == "second"
    # deleting the last remaining top is rejected
    with pytest.raises(UIError):
        sess.delete_instances({"paths": [".".join(ip.rel_path) for ip in sess.project.ips if ip.top == "second"]})

    # select top via open_module endpoint helper
    proj2 = _project(tmp_path / "second_case", second_top=True)
    s2 = ProjectSession(proj2)
    assert s2.open_module("second")["top"] == "second"
    assert s2.project_payload()["project"]["active_top"] == "second"
    with pytest.raises(UIError):
        s2.open_module("missing")


def test_session_draft_connection_diff_invalid_naming_and_conflict(tmp_path: Path):
    proj = _project(tmp_path)
    sess = ProjectSession(proj)
    base = sess.project_payload()["draft"]
    assert sess.draft_connection_diff(base)["status"] == "unchanged"

    d = json.loads(json.dumps(base))
    _row(d, "top.tx")["rhs"] = "~wrap.u1.tx"
    diff = sess.draft_connection_diff(d)
    assert diff["ok"] is True and diff["status"] == "different" and diff["equivalent"] is False
    assert diff["summary"]["difference_count"] == len(diff["changes"]) >= 1
    assert diff["summary"]["compared_points"] > 0
    assert any(c["kind"] == "changed_driver" and c["endpoint"] == "top.tx[0]"
               and "wrap.u1.tx" in c["old"] and "~" in c["new"] and c["new"] != c["old"]
               for c in diff["changes"])

    # cfg formatting/naming changes that do not alter connection relations compare EQUIVALENT
    dn = json.loads(json.dumps(base))
    dn["naming"] = "shortest"
    eq = sess.draft_connection_diff(dn)
    assert eq["ok"] is True and eq["status"] == "equivalent" and eq["equivalent"] is True
    assert eq["changes"] == [] and eq["summary"]["difference_count"] == 0

    bad = json.loads(json.dumps(base))
    _row(bad, "top.tx")["rhs"] = "wrap.u1.nope"
    inv = sess.draft_connection_diff(bad)
    assert inv["ok"] is False and inv["status"] == "invalid" and inv["errors"] >= 1
    assert inv["diagnostics"] and isinstance(inv["diagnostics"][0], str)

    cfg = proj / "design" / "chip.cfg"
    cfg.write_text(cfg.read_text(encoding="utf-8") + "\n// external\n", encoding="utf-8")
    with pytest.raises(SaveConflictError):
        sess.draft_connection_diff(d)
    # restore disk content for draft export/conflict checks
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("\n// external\n", ""), encoding="utf-8")

    sess2 = ProjectSession(proj)
    base2 = sess2.project_payload()["draft"]
    d2 = json.loads(json.dumps(base2))
    _row(d2, "top.tx")["rhs"] = "~wrap.u1.tx"
    exp = sess2.export_connection_diff({"scope": "draft", "format": "csv", "draft": d2})
    assert exp["ok"] and exp["filename"] == "draft-connection-diff.csv"
    assert "驱动变化" in exp["content"] and "~(" in exp["content"]
    exp_html = sess2.export_connection_diff({"scope": "draft", "format": "html", "draft": d2})
    assert exp_html["ok"] and exp_html["filename"] == "draft-connection-diff.html"
    assert "当前草稿" in exp_html["content"]


def test_session_compare_external_directories(tmp_path: Path):
    import shutil
    proj = _project(tmp_path / "current")
    old = tmp_path / "old_version"
    shutil.copytree(proj, old)
    sess = ProjectSession(proj)
    # identical folders comparing source against old directory
    eq = sess.compare_external_dirs("", str(old))
    assert eq["ok"] is True and eq["status"] == "equivalent" and eq["equivalent"] is True
    assert eq["summary"]["difference_count"] == 0 and eq["changes"] == []
    assert eq["tops"] == [{"top": "chip", "status": "equivalent", "difference_count": 0,
                           "compared_points": eq["summary"]["compared_points"]}]
    # change connection in old directory -> DIRECTION A=current source, B=old dir
    cfg = old / "design" / "chip.cfg"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(
        "connect chip.tx = chip.wrap.u1.tx;", "connect chip.tx = ~chip.wrap.u1.tx;"), encoding="utf-8")
    diff = sess.compare_external_dirs(None, str(old))
    assert diff["ok"] is True and diff["status"] == "different" and diff["equivalent"] is False
    assert diff["summary"]["difference_count"] == 1
    c = diff["changes"][0]
    assert c["top"] == "chip" and c["kind"] == "changed_driver" and "~" in c["new"]
    # relative path resolved against current project directory
    rel = sess.compare_external_dirs("", "../old_version")
    assert rel["ok"] is True and rel["status"] == "different"
    # invalid target directory / missing B
    bad = sess.compare_external_dirs("", str(tmp_path / "missing"))
    assert bad["ok"] is False and bad["status"] == "invalid"
    assert bad["diagnostics"]["b"]
    with pytest.raises(UIError):
        sess.compare_external_dirs("", "")
    # export folder comparison as CSV / standalone HTML
    csv = sess.export_connection_diff({"scope": "folder", "format": "csv", "dir_a": "", "dir_b": str(old)})
    assert csv["ok"] and csv["filename"] == "connection-diff.csv"
    assert csv["content"].startswith("\ufeff顶层,变化类型,端点,旧值(A/源目录),新值(B/当前草稿),说明")
    assert "驱动变化" in csv["content"] and "~(" in csv["content"]
    html = sess.export_connection_diff({"scope": "folder", "format": "html", "dir_a": "", "dir_b": str(old)})
    assert html["ok"] and html["filename"] == "connection-diff.html"
    assert "<!DOCTYPE html>" in html["content"] and "连接关系比较" in html["content"]
    assert "驱动变化" in html["content"] and "http://" not in html["content"] and "https://" not in html["content"]
    with pytest.raises(UIError):
        sess.export_connection_diff({"scope": "folder", "format": "pdf", "dir_b": str(old)})


def test_http_api_security_and_project_endpoints(tmp_path: Path, monkeypatch):
    proj = _project(tmp_path, second_top=True)
    opened = []
    monkeypatch.setattr("autointeg.ui.session._default_open_file", lambda p: opened.append(Path(p)) or True)
    server, thread = _start(proj)
    client = _Client(server.url, server.token)
    try:
        assert server.server_address[0] == "127.0.0.1"
        st, hd, body = client.request("GET", "/", token=False)
        assert st == 200 and f'content="{server.token}"' in body.decode("utf-8")
        assert "default-src 'self'" in hd.get("Content-Security-Policy", "")
        assert hd.get("X-Frame-Options") == "DENY"
        st, hd, js = client.request("GET", "/static/app.js", token=False)
        assert st == 200 and b"/api/hierarchy-op" in js
        st, _, _ = client.request("GET", "/static/server.py", token=False)
        assert st == 404
        st, _, _ = client.request("GET", "/api/project", token=False)
        assert st == 403
        st, _, _ = client.request("GET", "/api/project", token=True, headers={"Host": "evil.example:80"})
        assert st == 403
        st, _, raw = client.request("GET", "/api/project")
        assert st == 200
        payload = json.loads(raw)
        assert payload["project"]["active_top"] == "chip" and payload["project"]["tops"] == ["chip", "second"]
        assert "endpoints" not in payload["validation"] and "cfg_text" not in payload["validation"]
        draft = payload["draft"]
        st, _, raw = client.request("GET", "/api/endpoints")
        eps = json.loads(raw)["endpoints"]
        assert st == 200 and eps["columns"][0] == "kind" and len(eps["rows"]) >= 8
        st, _, raw = client.request("GET", "/api/modules")
        mods = json.loads(raw)
        assert mods["rtl_files"] == ["rtl/uart.v", "rtl/fifo.v"] and mods["tops"] == ["chip", "second"]
        # validate / save gating
        d = json.loads(json.dumps(draft))
        row = _row(d, "top.tx")
        row["rhs"] = "~wrap.u1.tx"
        st, _, raw = client.request("POST", "/api/validate", {"draft": d, "include_diff": True, "include_endpoints": True})
        assert st == 200
        v = json.loads(raw)
        assert v["ok"] and v["changed"] and v["diff"] and "endpoints" in v and "cfg_text" not in v
        st, _, raw = client.request("POST", "/api/compare-draft", {"draft": d})
        assert st == 200
        cd = json.loads(raw)
        assert cd["ok"] and cd["status"] == "different" and cd["summary"]["difference_count"] >= 1
        assert any(c["kind"] == "changed_driver" for c in cd["changes"])
        st, _, _ = client.request("POST", "/api/compare-draft", {})
        assert st == 400
        st, _, _ = client.request("POST", "/api/compare-draft", {"draft": d}, token=False)
        assert st == 403
        st, _, raw = client.request("POST", "/api/compare-folder", {"dir_a": "", "dir_b": str(proj)})
        assert st == 200
        cf = json.loads(raw)
        assert cf["ok"] and cf["status"] == "equivalent" and cf["summary"]["compared_points"] > 0
        st, _, _ = client.request("POST", "/api/compare-folder", {"dir_a": "", "dir_b": ""})
        assert st == 400
        st, _, raw = client.request("POST", "/api/compare-folder", {"dir_a": "", "dir_b": str(proj)}, token=False)
        assert st == 403
        st, _, raw = client.request("POST", "/api/compare-export", {"scope": "folder", "format": "csv",
                                                                    "dir_a": "", "dir_b": str(proj)})
        assert st == 200
        ex = json.loads(raw)
        assert ex["ok"] and ex["filename"] == "connection-diff.csv" and "变化类型" in ex["content"]
        st, _, raw = client.request("POST", "/api/compare-export", {"scope": "folder", "format": "html",
                                                                    "dir_a": "", "dir_b": str(proj)})
        assert st == 200 and "<!DOCTYPE html>" in json.loads(raw)["content"]
        st, _, _ = client.request("POST", "/api/compare-export", {"scope": "folder", "format": "pdf",
                                                                  "dir_a": "", "dir_b": str(proj)})
        assert st == 400
        st, _, _ = client.request("POST", "/api/compare-export", {"scope": "folder", "format": "csv"}, token=False)
        assert st == 403
        st, _, raw = client.request("POST", "/api/save", {"draft": d})
        assert st == 400
        st, _, raw = client.request("POST", "/api/save", {"draft": d, "draft_digest": "0" * 64})
        assert st == 409 and json.loads(raw).get("stale") is True
        st, _, raw = client.request("POST", "/api/save", {"draft": d, "draft_digest": v["draft_digest"]})
        assert st == 200 and json.loads(raw)["saved"] is True
        # add-instance and hierarchy-op endpoints
        st, _, raw = client.request("POST", "/api/add-instance", {
            "parent": "", "name": "u3", "module": "uart", "file": "rtl/uart.v"})
        assert st == 200 and json.loads(raw)["instance"]["path"] == "chip.u3"
        st, _, raw = client.request("POST", "/api/hierarchy-op", {
            "op": "encapsulate", "parent": "", "name": "top_grp", "children": ["wrap", "u2", "u3"]})
        assert st == 200 and "chip.top_grp" in (proj / "design" / "chip.cfg").read_text(encoding="utf-8")
        st, _, raw = client.request("POST", "/api/hierarchy-op", {
            "op": "unwrap", "path": "top_grp"})
        assert st == 200 and "top_grp" not in (proj / "design" / "chip.cfg").read_text(encoding="utf-8")
        st, _, raw = client.request("POST", "/api/hierarchy-op", {
            "op": "delete", "paths": ["u3"]})
        assert st == 200
        # top switch
        st, _, raw = client.request("POST", "/api/open-module", {"cfg": "second"}, token=False)
        assert st == 403
        st, _, raw = client.request("POST", "/api/open-module", {"cfg": "second"})
        assert st == 200 and json.loads(raw)["top"] == "second"
        st, _, raw = client.request("GET", "/api/project")
        assert json.loads(raw)["project"]["active_top"] == "second"
        # build + report open fixed path
        st, _, raw = client.request("POST", "/api/build", {})
        assert st == 200
        built = json.loads(raw)
        assert built["ok"] and built["report_status"]["state"] == "current"
        assert (proj / "out" / "chip.v").is_file() and (proj / "out" / "second.v").is_file()
        st, _, raw = client.request("POST", "/api/open-report", {"path": str(proj / "x.cfg")})
        assert st == 400
        st, _, raw = client.request("POST", "/api/open-report", {})
        assert st == 200 and Path(json.loads(raw)["path"]) == (proj / "out" / "report.html").resolve()
        assert opened == [(proj / "out" / "report.html").resolve()]
        # removed legacy endpoint
        st, _, _ = client.request("POST", "/api/baseline", {"draft": draft})
        assert st == 404
        st, _, _ = client.request("POST", "/api/unknown", {})
        assert st == 404
    finally:
        _stop(server, thread)


def test_bootstrap_folder_and_ui_static_assets(tmp_path: Path):
    pure = tmp_path / "only_v"
    (pure / "rtl").mkdir(parents=True)
    (pure / "rtl" / "uart.v").write_text("module uart(input clk, output tx); assign tx=clk; endmodule\n", encoding="utf-8")
    _bootstrap_folder(pure)
    assert (pure / "rtl.f").is_file() and (pure / "design" / "uart_top.cfg").is_file()
    assert ProjectSession(pure).project.tops == ["uart_top"]
    # partially initialized folder must not fall back to scanning
    bad = tmp_path / "partial"
    (bad / "design").mkdir(parents=True)
    (bad / "rtl").mkdir()
    (bad / "rtl" / "u.v").write_text("module u(input a, output y); assign y=a; endmodule\n", encoding="utf-8")
    with pytest.raises(UIError):
        _bootstrap_folder(bad)

    index = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "__AUTOINTEG_TOKEN__" in index and '<script src="/static/app.js"></script>' in index
    assert "http://" not in index and "https://" not in index and "style=" not in index
    assert "innerHTML" not in js and "eval(" not in js and "http://" not in js and "https://" not in js
    for marker in ("模块工作台", "连接总表", "项目与检查", "连接比较", "层级结构", "+ 添加层级", "+ 添加实例",
                   "addLayerDialog", "addLayerParent", "addLayerChildren", "btnAddLayer",
                   "btnUnwrapNode", "btnDeleteNode", "topSelect", "RTL 文件", "IP 模块名",
                   "双击", "信号", "relationDialog", "signalBar", "expr-view",
                   "compareDirA", "compareDirB", "compareTableHost", "compareFilter", "compareKind",
                   "compareTop", "btnCompareDirs", "btnCompareExportCsv", "btnCompareExportHtml",
                   "compareBadge", "compareSummary", "comparePageInfo",
                   "diffTabConn", "diffConnTableHost", "diffConnFilter", "diffConnKind",
                   "btnDiffConnExportCsv", "btnDiffConnExportHtml"):
        assert marker in index or marker in js or marker in css, marker
    for marker in ("openAddInstanceDialog", "openAddLayerDialog", "submitAddLayer", "doUnwrapNode",
                   "doDeleteNode", "changeTop", "/api/hierarchy-op", "/api/add-instance",
                   "/api/open-module", "encapsulate", "unwrap",
                   "/api/compare-draft", "/api/compare-folder", "/api/compare-export",
                   "loadDraftDiff", "renderDraftDiff", "runDirCompare", "renderDirCompare",
                   "buildDiffTable", "exportConnectionDiff"):
        assert marker in js, marker
    for obsolete in ("addInstKind", "addInstTarget", "addInstFlatNotice", "editBar", "editExpr",
                     "renderAddInstanceTargets", "updateAddInstanceNote", "sourceList", "targetList",
                     "compareDialog", "btnCompareDraft", "openCompareDialog"):
        assert obsolete not in js and obsolete not in index, obsolete
    assert index.count('class="nav-link') == 4
    assert "@media (max-width:860px)" in css and "@media (max-width:700px)" in css
    import shutil, subprocess
    node = shutil.which("node")
    if node is not None:
        p = subprocess.run([node, "--check", str(STATIC_DIR / "app.js")], capture_output=True, text=True,
                           encoding="utf-8")
        assert p.returncode == 0, p.stderr

def test_save_preserves_distributed_scope_cfg_files(tmp_path: Path):
    proj = tmp_path
    (proj / "rtl").mkdir(); (proj / "design" / "wrap").mkdir(parents=True)
    (proj / "rtl" / "u.v").write_text("module u(input a, output y); assign y=a; endmodule\n", encoding="utf-8")
    (proj / "rtl.f").write_text("rtl/u.v\n", encoding="utf-8")
    (proj / "design" / "top.cfg").write_text(
        'port top.a input;\nport top.y output;\nconnect top.wrap.u1.a = top.a;\nconnect top.y = top.wrap.u1.y;\n',
        encoding="utf-8")
    (proj / "design" / "wrap.cfg").write_text(
        'ip top.wrap.u1 : u from "rtl/u.v";\n', encoding="utf-8")
    (proj / "design" / "wrap" / "u1.cfg").write_text(
        'connect top.wrap.u1.a = top.a;\n', encoding="utf-8")  # duplicate connectivity? no remove
    # keep a valid distributed layout: top.cfg + wrap.cfg
    (proj / "design" / "wrap" / "u1.cfg").unlink()
    sess = ProjectSession(proj)
    p = sess.project_payload()
    d = json.loads(json.dumps(p["draft"]))
    _row(d, "top.y")["rhs"] = "~wrap.u1.y"
    v = sess.validate(d)
    assert v["ok"], v["diagnostics"]
    res = sess.save(d, expected_digest=v["draft_digest"])
    assert res["saved"] is True
    assert (proj / "design" / "top.cfg").is_file()
    assert (proj / "design" / "wrap.cfg").is_file()
    wrap_text = (proj / "design" / "wrap.cfg").read_text(encoding="utf-8")
    assert "ip top.wrap.u1 : u from \"rtl/u.v\" {" in wrap_text
    assert "connect a = top.a; // input" in wrap_text
    assert "// output y -> top.y" in wrap_text
    assert "connect a = " not in (proj / "design" / "top.cfg").read_text(encoding="utf-8")
    assert "~top.wrap.u1.y" in (proj / "design" / "top.cfg").read_text(encoding="utf-8")
    # top.cfg must not swallow the ip declaration / scope connections from wrap.cfg
    assert "ip top.wrap.u1" not in (proj / "design" / "top.cfg").read_text(encoding="utf-8")


def test_save_preserves_canonical_block_format_for_other_top_in_shared_cfg(tmp_path: Path):
    proj = tmp_path
    (proj / "rtl").mkdir(); (proj / "design").mkdir()
    (proj / "rtl" / "u.v").write_text("module u(input a, output y); assign y=a; endmodule\n", encoding="utf-8")
    (proj / "rtl.f").write_text("rtl/u.v\n", encoding="utf-8")
    shared = proj / "design" / "shared.cfg"
    shared.write_text(
        'ip top_a.u1 : u from "rtl/u.v" {\n'
        '    connect a = top_a.din; // input\n'
        '    // output y -> top_a.dout\n'
        '}\n'
        'connect top_a.dout = top_a.u1.y; // output\n'
        'ip top_b.u1 : u from "rtl/u.v" {\n'
        '    connect a = top_b.din; // input\n'
        '    // output y -> top_b.dout\n'
        '}\n'
        'connect top_b.dout = top_b.u1.y; // output\n',
        encoding="utf-8",
    )
    sess = ProjectSession(proj)
    assert sess.project.tops == ["top_a", "top_b"]
    draft = json.loads(json.dumps(sess.project_payload()["draft"]))
    _row(draft, "top.dout")["rhs"] = "~u1.y"
    v = sess.validate(draft)
    assert v["ok"], v["diagnostics"]
    res = sess.save(draft, expected_digest=v["draft_digest"])
    assert res["saved"] is True
    text = shared.read_text(encoding="utf-8")
    # other top keeps block/local-LHS/output-comment canonical format
    assert 'ip top_b.u1 : u from "rtl/u.v" {' in text
    assert "connect a = top_b.din; // input" in text
    assert "// output y -> top_b.dout" in text
    assert "connect top_b.u1.a =" not in text
    # active top was rewritten canonically
    assert 'ip top_a.u1 : u from "rtl/u.v" {' in text
    assert "connect top_a.dout = ~top_a.u1.y;" in text
    # reload still parses both tops cleanly
    s2 = ProjectSession(proj)
    assert s2.project.tops == ["top_a", "top_b"]


def test_direct_draft_validation_reports_invalid_row_targets(tmp_path: Path):
    proj = _project(tmp_path)
    sess = ProjectSession(proj)
    draft = json.loads(json.dumps(sess.project_payload()["draft"]))
    draft["top_ports"].append({"id": "badp", "name": "x", "direction": "input",
                               "range": "7:", "net_type": "wire"})
    v = sess.validate(draft)
    assert v["ok"] is False
    assert any(d["severity"] == "error" and d["target"] == {"kind": "top_port", "id": "badp"}
               for d in v["diagnostics"]), v["diagnostics"]
    # malformed expression in a connection row maps to that row, not a synthetic flat file
    draft2 = json.loads(json.dumps(sess.project_payload()["draft"]))
    row = _row(draft2, "wrap.u1.clk")
    row["rhs"] = "chip.clk +"
    v2 = sess.validate(draft2)
    assert v2["ok"] is False
    assert any(d["target"] == {"kind": "connection", "id": row["id"]} for d in v2["diagnostics"])

