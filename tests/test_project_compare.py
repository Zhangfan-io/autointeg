from __future__ import annotations

import shutil
from pathlib import Path

from autointeg.cli import main as cli_main


LEAF_V = """module leaf(input [3:0] a, input [3:0] b, output [3:0] y);
  assign y = a ^ b;
endmodule
"""


def _write_project(root: Path) -> Path:
    (root / "rtl").mkdir(parents=True, exist_ok=True)
    (root / "design").mkdir(exist_ok=True)
    (root / "rtl" / "leaf.v").write_text(LEAF_V, encoding="utf-8")
    (root / "rtl.f").write_text("rtl/leaf.v\n", encoding="utf-8")
    (root / "design" / "top.cfg").write_text(
        '''port top.i input [3:0];
port top.j input [3:0];
port top.y output [3:0];
ip top.u : leaf from "rtl/leaf.v" {
    connect a = {top.i[1:0], top.i[3:2]};
    connect b = top.j;
}
connect top.y = top.u.y;
''',
        encoding="utf-8",
    )
    return root


def _update_cfg(root: Path, text: str) -> None:
    (root / "design" / "top.cfg").write_text(text, encoding="utf-8")


def _base_cfg() -> str:
    return '''port top.i input [3:0];
port top.j input [3:0];
port top.y output [3:0];
ip top.u : leaf from "rtl/leaf.v" {
    connect a = {top.i[1:0], top.i[3:2]};
    connect b = top.j;
}
connect top.y = top.u.y;
'''


def test_compare_folders_ignores_cfg_formatting_and_reports_changes(tmp_path: Path, capsys):
    a = _write_project(tmp_path / "a")
    b = _write_project(tmp_path / "b")

    # identical connection relations despite comments/whitespace/order changes
    _update_cfg(b, '''// only formatting/comments and declaration order changed
port top.y output [3:0];
port top.j input [3:0];
port top.i input [3:0];

ip top.u : leaf from "rtl/leaf.v" {
    connect b = top.j; // same relation
    connect a = {top.i[1:0], top.i[3:2]};
}
connect top.y = top.u.y;
''')
    assert cli_main(["compare", str(a), str(b)]) == 0
    out = capsys.readouterr().out
    assert "connection relations EQUIVALENT" in out
    assert "connections[top]: EQUIVALENT" in out

    # change one driver expression
    _update_cfg(b, _base_cfg().replace("connect b = top.j;", "connect b = ~top.j;"))
    assert cli_main(["compare", str(a), str(b)]) == 1
    out = capsys.readouterr().out
    assert "connection relations DIFFERENT" in out
    assert "changed_driver" in out
    assert "u.b[" in out and "old=" in out and "new=" in out

    # adding hierarchy changes leaf paths; it is reflected directly as connection endpoint changes
    _update_cfg(b, '''port top.i input [3:0];
port top.j input [3:0];
port top.y output [3:0];
ip top.grp.u : leaf from "rtl/leaf.v" {
    connect a = {top.i[1:0], top.i[3:2]};
    connect b = top.j;
}
connect top.y = top.grp.u.y;
''')
    assert cli_main(["compare", str(a), str(b)]) == 1
    out = capsys.readouterr().out
    assert "connection relations DIFFERENT" in out
    assert "u.a[" in out and "grp.u.a[" in out


def test_compare_rejects_invalid_projects(tmp_path: Path, capsys):
    a = _write_project(tmp_path / "a")
    b = _write_project(tmp_path / "b")
    _update_cfg(b, "ip top.u : missing from \"rtl/leaf.v\";\n")
    assert cli_main(["compare", str(a), str(b)]) == 1
    out = capsys.readouterr().out
    assert "result: INVALID" in out
    assert "B diagnostics:" in out
    missing = tmp_path / "missing"
    assert cli_main(["compare", str(a), str(missing)]) == 1
    out = capsys.readouterr().out
    assert "E_FILE_NOT_FOUND" in out


def test_build_does_not_create_version_history(tmp_path: Path, capsys):
    a = _write_project(tmp_path / "a")
    out_dir = tmp_path / "out"
    assert cli_main(["build", str(a), "-o", str(out_dir)]) == 0
    out = capsys.readouterr().out
    assert not (a / ".autointeg" / "versions").exists()
    assert "cfg files:" in out and "rtl.f files:" in out
    assert "files:" in out and "diagnostics:" in out
    # second identical build reports files unchanged
    assert cli_main(["build", str(a), "-o", str(out_dir)]) == 0
    out2 = capsys.readouterr().out
    assert "0 changed" in out2 and "unchanged" in out2


def test_baseline_gate_is_connection_relation_only(tmp_path: Path, capsys):
    a = _write_project(tmp_path / "a")
    out_a = tmp_path / "out_a"
    assert cli_main(["build", str(a), "-o", str(out_a)]) == 0
    capsys.readouterr()
    b = tmp_path / "b"
    shutil.copytree(a, b)
    # same connections, wrapper naming changed: still equivalent for baseline
    cfg_b = b / "design" / "top.cfg"
    cfg_b.write_text("naming shortest;\n" + cfg_b.read_text(encoding="utf-8"), encoding="utf-8")
    assert cli_main(["check", str(b), "--baseline", str(out_a / "baseline.json")]) == 0
    assert "baseline[top]: EQUIVALENT" in capsys.readouterr().out
    # driver change is detected
    cfg_b.write_text(cfg_b.read_text(encoding="utf-8").replace("connect b = top.j;", "connect b = {top.j[2], top.j[3], top.j[0], top.j[1]};"), encoding="utf-8")
    assert cli_main(["check", str(b), "--baseline", str(out_a / "baseline.json")]) == 1
    assert "DIFFERENT" in capsys.readouterr().out
