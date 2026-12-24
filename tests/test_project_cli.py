from __future__ import annotations

from pathlib import Path

from autointeg.cli import main as cli_main, build_arg_parser
from autointeg.service import build_project, check_project, project_fingerprint, report_status
from autointeg.diagnostics import DiagSink
from autointeg.project import initialize_project, project_content_sha256


def _simple_rtl(root: Path) -> None:
    rtl = root / "rtl"
    rtl.mkdir(exist_ok=True)
    (rtl / "uart.v").write_text(
        "module uart(input clk, input [7:0] rx, output tx); assign tx = rx[0]; endmodule\n",
        encoding="utf-8",
    )
    (rtl / "fifo.v").write_text(
        "module fifo #(parameter W=4)(input clk, input [W-1:0] d, output [W-1:0] q); assign q = d; endmodule\n",
        encoding="utf-8",
    )
    (root / "rtl.f").write_text("rtl/uart.v\nrtl/fifo.v\n", encoding="utf-8")


def _write_chip_project(tmp_path: Path, *, add_second_top: bool = False) -> Path:
    (tmp_path / "rtl").mkdir(parents=True, exist_ok=True)
    (tmp_path / "design").mkdir(exist_ok=True)
    _simple_rtl(tmp_path)
    (tmp_path / "design" / "chip.cfg").write_text(
        '''ip chip.wrap.u1 : uart from "rtl/uart.v";
ip chip.u2 : fifo (W = 8) from "rtl/fifo.v";
connect chip.wrap.u1.clk = chip.clk;
connect chip.wrap.u1.rx = chip.rx;
connect chip.u2.clk = chip.clk;
connect chip.u2.d = chip.rx;
connect chip.tx = chip.wrap.u1.tx;
connect chip.q = chip.u2.q;
''',
        encoding="utf-8",
    )
    if add_second_top:
        (tmp_path / "design" / "second.cfg").write_text(
            '''ip second.u_fifo : fifo (W = 4) from "rtl/fifo.v";
connect second.u_fifo.clk = second.clk;
connect second.u_fifo.d = second.d;
connect second.q = second.u_fifo.q;
''',
            encoding="utf-8",
        )
    return tmp_path


def test_cli_surface_is_six_commands_and_option_names():
    ap = build_arg_parser()
    sub_action = next(a for a in ap._actions if a.dest == "command")
    commands = sorted(sub_action.choices.keys())
    assert commands == ["build", "check", "compare", "export-ipxact", "lift", "verify-ipxact"]
    option_strings = set()
    for action in ap._actions:
        option_strings.update(action.option_strings)
    for name, p in sub_action.choices.items():
        if name == "export-ipxact":
            # export-ipxact adds --vendor/--library/--ip-version/--design/--allow-partial only
            for action in p._actions:
                assert all(o in {"-h", "--help", "-o", "--vendor", "--library", "--ip-version",
                                 "--ipxact-version", "--design", "--allow-partial"}
                           for o in action.option_strings)
            continue
        if name == "verify-ipxact":
            # verify-ipxact adds --strict only
            for action in p._actions:
                assert all(o in {"-h", "--help", "--strict"} for o in action.option_strings)
            continue
        for action in p._actions:
            option_strings.update(action.option_strings)
    bare_long_opts = {o for o in option_strings if o.startswith("--") and o != "--help"}
    short_opts = {o for o in option_strings if o.startswith("-") and not o.startswith("--")}
    assert bare_long_opts == {"--baseline", "--version"}
    assert short_opts == {"-h", "-o"}


def test_lift_initializes_pure_v_folder_and_lazy_rtl_parsing(tmp_path: Path, capsys):
    src = tmp_path / "only_v"
    (src / "rtl").mkdir(parents=True)
    _simple_rtl(src)
    (src / "rtl.f").unlink()
    assert cli_main(["lift", str(src)]) == 0
    out_text = capsys.readouterr().out
    assert "rtl.f" in out_text and "uart_top" in out_text and "fifo_top" in out_text
    assert (src / "rtl.f").is_file()
    assert (src / "design" / "uart_top.cfg").is_file()
    assert (src / "design" / "fifo_top.cfg").is_file()
    uart_text = (src / "design" / "uart_top.cfg").read_text(encoding="utf-8")
    assert 'ip uart_top.u_uart : uart from "rtl/uart.v" {' in uart_text
    assert "connect clk = uart_top.clk; // input" in uart_text
    assert "connect rx = uart_top.rx; // input [7:0]" in uart_text
    assert "// output tx -> uart_top.tx" in uart_text
    assert "connect uart_top.tx = uart_top.u_uart.tx;" in uart_text
    assert cli_main(["check", str(src)]) == 0
    out = tmp_path / "out"
    assert cli_main(["build", str(src), "-o", str(out)]) == 0
    assert (out / "uart_top.v").is_file() and (out / "fifo_top.v").is_file()
    # rerunning lift refuses to overwrite initialized project
    assert cli_main(["lift", str(src)]) == 1
    capsys.readouterr()
    # adding an unreferenced broken RTL file to rtl.f does not parse it
    (src / "rtl" / "broken.v").write_text("module broken(input x\n", encoding="utf-8")
    (src / "rtl.f").write_text((src / "rtl.f").read_text(encoding="utf-8") + "rtl/broken.v\n", encoding="utf-8")
    assert cli_main(["check", str(src)]) == 0
    capsys.readouterr()
    # referencing it from cfg makes lazy parsing surface the RTL syntax error
    cfg = src / "design" / "uart_top.cfg"
    cfg.write_text(cfg.read_text(encoding="utf-8") + 'ip uart_top.bad : broken from "rtl/broken.v";\n', encoding="utf-8")
    assert cli_main(["check", str(src)]) == 1
    assert "broken.v" in capsys.readouterr().out
    # no persistent cache/module-index files are created
    assert not (src / ".autointeg" / "cache").exists()


def test_lift_to_separate_project_dir_and_failure_no_writes(tmp_path: Path, capsys):
    src = tmp_path / "rtl_src"
    (src / "rtl").mkdir(parents=True)
    _simple_rtl(src)
    proj = tmp_path / "proj"
    assert cli_main(["lift", str(src), "-o", str(proj)]) == 0
    assert "uart_top" in capsys.readouterr().out
    text = (proj / "rtl.f").read_text(encoding="utf-8")
    assert "../rtl_src/rtl/uart.v" in text.replace("\\", "/")
    assert cli_main(["check", str(proj)]) == 0
    capsys.readouterr()
    bad = tmp_path / "bad_src"
    bad.mkdir()
    (bad / "bad.v").write_text("module bad(input a\n", encoding="utf-8")
    bad_proj = tmp_path / "bad_proj"
    assert cli_main(["lift", str(bad), "-o", str(bad_proj)]) == 1
    assert "RTL parse failed" in capsys.readouterr().err
    assert not (bad_proj / "rtl.f").exists() and not (bad_proj / "design").exists()
    # empty folder fails too
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cli_main(["lift", str(empty)]) == 1


def test_missing_rtl_f_is_hard_error_without_scanning(tmp_path: Path):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "uart.v").write_text("module uart(input a, output y); assign y=a; endmodule\n", encoding="utf-8")
    (tmp_path / "design").mkdir()
    (tmp_path / "design" / "top.cfg").write_text(
        'ip top.u1 : uart from "rtl/uart.v";\nconnect top.u1.a = top.a;\nconnect top.y = top.u1.y;\n',
        encoding="utf-8",
    )
    sink = DiagSink()
    design, units = __import__("autointeg.service", fromlist=["load_project"]).load_project(tmp_path, sink)
    assert design is not None and not units
    assert any(d.code == "E_FILE_NOT_FOUND" and "rtl.f" in d.message for d in sink.items)
    res = build_project(tmp_path, tmp_path / "out")
    assert res["ok"] is False and res["exit_code"] == 1 and "rtl.f" in res["stderr"]
    assert not (tmp_path / "out").exists()


def test_filelist_nested_incdir_define_duplicate_and_from_membership(tmp_path: Path, monkeypatch):
    inc = tmp_path / "inc"
    inc.mkdir()
    (inc / "defs.vh").write_text("`ifdef WIDE\n`define W 8\n`else\n`define W 4\n`endif\n", encoding="utf-8")
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "m.v").write_text(
        '`include "defs.vh"\nmodule m (input [`W-1:0] a, output [`W-1:0] y); assign y = a; endmodule\n',
        encoding="utf-8",
    )
    (tmp_path / "rtl" / "other.v").write_text("module other(input a, output y); assign y=a; endmodule\n", encoding="utf-8")
    (tmp_path / "rtl.f").write_text(
        '// project RTL\n+incdir+inc\n+define+WIDE=1\n-f sub.f\nrtl/other.v\n',
        encoding="utf-8",
    )
    (tmp_path / "sub.f").write_text("rtl/m.v\nrtl/m.v\n", encoding="utf-8")
    (tmp_path / "design").mkdir()
    (tmp_path / "design" / "top.cfg").write_text(
        'ip top.u1 : m from "rtl/m.v";\nip top.u2 : other from "rtl/other.v";\n'
        'connect top.u1.a = top.a;\nconnect top.y = top.u1.y;\n'
        'connect top.u2.a = top.s;\nconnect top.t = top.u2.y;\n',
        encoding="utf-8",
    )
    sink = DiagSink()
    design, units = check_project(tmp_path, sink, need_flat=True)[:2]
    assert not any(d.severity.value == "error" for d in sink.items), [d.format() for d in sink.items]
    u = units["top"]
    ports = {p.name: p for p in u.cfg.top_ports}
    assert ports["a"].width_expr_text() == "[7:0]" and ports["y"].width_expr_text() == "[7:0]"
    # from file must be listed in rtl.f
    (tmp_path / "design" / "bad.cfg").write_text(
        'ip bad.u1 : other from "rtl/not_listed.v";\n', encoding="utf-8"
    )
    sink2 = DiagSink()
    check_project(tmp_path, sink2)
    assert any(d.code == "E_RTL_FILE_NOT_IN_FILELIST" for d in sink2.items)


def test_baseline_gate_report_freshness_and_failed_build_zero_write(tmp_path: Path, capsys):
    proj = _write_chip_project(tmp_path)
    out = tmp_path / "out"
    assert cli_main(["build", str(proj), "-o", str(out)]) == 0
    assert report_status(proj, out)["state"] == "current"
    assert cli_main(["check", str(proj), "--baseline", str(out / "baseline.json")]) == 0
    assert "baseline[chip]: EQUIVALENT" in capsys.readouterr().out
    # semantic change makes baseline gate fail; cfg hash makes report stale
    cfg = proj / "design" / "chip.cfg"
    orig = cfg.read_text(encoding="utf-8")
    cfg.write_text(orig.replace("connect chip.tx = chip.wrap.u1.tx;", "connect chip.tx = ~chip.wrap.u1.tx;"), encoding="utf-8")
    assert project_content_sha256(proj) != __import__("hashlib").sha256(b"").hexdigest()
    assert report_status(proj, out)["state"] == "stale"
    assert cli_main(["check", str(proj), "--baseline", str(out / "baseline.json")]) == 1
    assert "DIFFERENT" in capsys.readouterr().out
    # failed save/build leaves existing out and build-state untouched
    state_before = (proj / ".autointeg" / "build-state.json").read_bytes()
    out_before = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    cfg.write_text(orig + '\nip chip.bad : uart from "rtl/uart.v";\nconnect chip.bad.nope = chip.clk;\n', encoding="utf-8")
    res = build_project(proj, out)
    assert res["ok"] is False and res["exit_code"] == 1
    assert (proj / ".autointeg" / "build-state.json").read_bytes() == state_before
    assert {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()} == out_before
    # restore + rebuild returns current
    cfg.write_text(orig, encoding="utf-8")
    assert cli_main(["build", str(proj), "-o", str(out)]) == 0
    assert report_status(proj, out)["state"] == "current"


def test_multi_top_build_baseline_compare_determinism_and_connections(tmp_path: Path, capsys):
    import json
    import shutil
    proj = _write_chip_project(tmp_path, add_second_top=True)
    proj_ref = tmp_path / "proj_ref"
    shutil.copytree(proj, proj_ref)
    out1, out2 = tmp_path / "out1", tmp_path / "out2"
    assert cli_main(["build", str(proj), "-o", str(out1)]) == 0
    text1 = capsys.readouterr().out
    assert "top(s): chip, second" in text1
    assert (out1 / "chip.v").is_file() and (out1 / "second.v").is_file()
    assert (out1 / "chip__h_wrap.v").is_file()
    fl = (out1 / "filelist.f").read_text(encoding="utf-8")
    assert "rtl/uart.v" in fl or "../rtl/uart.v" in fl
    assert "chip.v" in fl and "second.v" in fl and "chip__h_wrap.v" in fl
    assert (out1 / "report.html").is_file()
    assert (out1 / "tops" / "chip" / "report.html").is_file()
    assert (out1 / "tops" / "second" / "report.html").is_file()
    assert report_status(proj, out1)["state"] == "current"
    # multi-top baseline gate
    assert cli_main(["check", str(proj), "--baseline", str(out1 / "baseline.json")]) == 0
    outchk = capsys.readouterr().out
    assert "baseline[chip]: EQUIVALENT" in outchk and "baseline[second]: EQUIVALENT" in outchk
    # deterministic byte-identical build into second dir
    assert cli_main(["build", str(proj), "-o", str(out2)]) == 0
    capsys.readouterr()
    for p in sorted(out1.rglob("*")):
        if p.is_file():
            rel = p.relative_to(out1)
            assert (out2 / rel).read_bytes() == p.read_bytes(), rel
    # no built-in version history is written anymore
    assert not (proj / ".autointeg" / "versions").exists()
    # compare two folders: identical connection relations
    assert cli_main(["compare", str(proj), str(proj_ref)]) == 0
    same_out = capsys.readouterr().out
    assert "connection relations EQUIVALENT" in same_out
    assert "connections[chip]: EQUIVALENT" in same_out and "connections[second]: EQUIVALENT" in same_out
    # change second top only; connection comparison flags only second top
    cfg2 = proj / "design" / "second.cfg"
    cfg2.write_text(cfg2.read_text(encoding="utf-8").replace("connect second.q = second.u_fifo.q;", "connect second.q = ~second.u_fifo.q;"), encoding="utf-8")
    assert cli_main(["check", str(proj), "--baseline", str(out1 / "baseline.json")]) == 1
    gate_out = capsys.readouterr().out
    assert "baseline[chip]: EQUIVALENT" in gate_out and "baseline[second]: DIFFERENT" in gate_out
    assert "changed_driver" in gate_out
    assert cli_main(["compare", str(proj), str(proj_ref)]) == 1
    cmp_out = capsys.readouterr().out
    assert "connection relations DIFFERENT" in cmp_out
    assert "connections[chip]: EQUIVALENT" in cmp_out and "connections[second]: DIFFERENT" in cmp_out
    assert "changed_driver" in cmp_out
    assert project_fingerprint(proj)["cfg"]
    # JSON import kept for symmetry with build manifest below
    assert json.loads((out1 / "baseline.json").read_text(encoding="utf-8"))["schema"] == "autointeg.multitop-baseline/1"


def test_naming_shortest_in_path_project_preserves_baseline_equivalence(tmp_path: Path, capsys):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "design").mkdir()
    (tmp_path / "rtl" / "u.v").write_text(
        "module u(input clk, input [3:0] a, output [3:0] y); assign y=a; endmodule\n", encoding="utf-8")
    (tmp_path / "rtl.f").write_text("rtl/u.v\n", encoding="utf-8")
    cfg = tmp_path / "design" / "top.cfg"
    base = '''ip top.w.o.u1 : u from "rtl/u.v";
connect top.w.o.u1.clk = top.clk;
connect top.w.o.u1.a = top.a;
connect top.y = top.w.o.u1.y;
'''
    cfg.write_text(base, encoding="utf-8")
    out_full, out_short = tmp_path / "out_full", tmp_path / "out_short"
    assert cli_main(["build", str(tmp_path), "-o", str(out_full)]) == 0
    capsys.readouterr()
    cfg.write_text("naming shortest;\n" + base, encoding="utf-8")
    assert cli_main(["check", str(tmp_path), "--baseline", str(out_full / "baseline.json")]) == 0
    assert "EQUIVALENT" in capsys.readouterr().out
    assert cli_main(["build", str(tmp_path), "-o", str(out_short)]) == 0
    capsys.readouterr()
    assert (out_full / "baseline.json").read_bytes() == (out_short / "baseline.json").read_bytes()
    assert (out_full / "top.v").read_text(encoding="utf-8") != (out_short / "top.v").read_text(encoding="utf-8")
