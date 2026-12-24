# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Shared core build/check service for folder-driven path projects.

The authoritative source format is a project folder with ``rtl.f`` and
``design/**/*.cfg`` (see :mod:`autointeg.project`).  This module owns the single
build pipeline used by CLI and browser workspace: project loading/elaboration,
per-top flattening, deterministic wrapper generation, baseline/report output,
manifest safety and build-state/report freshness tracking.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .analysis.baseline import (
    BaselineError,
    Snapshot,
    compare_snapshots,
    decode_baseline,
    encode_baseline,
    load_baseline,
    snapshot_from_flat,
)
from .codegen.verilog import render_module
from .diagnostics import Diagnostic, DiagSink, Severity
from .frontends.filelist import render_filelist
from .ipxact.component import collect_components as _collect_ipxact_components
from .ipxact.design import collect_designs as _collect_ipxact_designs
from .ipxact.model import ipxact_namespace as _ipxact_namespace
from .ipxact.writer import render_component as _render_ipxact_component
from .ipxact.writer import render_design as _render_ipxact_design
from .ipxact.verify import verify_ipxact_components as _verify_ipxact_components
from .report.html import build_report_files
from .project import (
    ProjectDesign,
    TopUnit,
    initialize_project,
    project_content_sha256,
    project_fingerprint,
    rel_posix,
)

MANIFEST_NAME = ".autointeg-manifest.json"
DEFAULT_OUT = "out"
MANIFEST_SCHEMA = "autointeg.manifest/1"
BUILD_STATE_SCHEMA = "autointeg.build-state/1"
BUILD_STATE_REL = Path(".autointeg") / "build-state.json"
MULTI_BASELINE_SCHEMA = "autointeg.multitop-baseline/1"


# ---------------------------------------------------------------------------
# Diagnostic helpers
# ---------------------------------------------------------------------------

def counts(diags: list[Diagnostic]) -> dict[str, int]:
    c = {"error": 0, "warning": 0, "info": 0, "note": 0}
    for d in diags:
        c[d.severity.value] = c.get(d.severity.value, 0) + 1
    return c


def sorted_diags(diags: list[Diagnostic]) -> list[Diagnostic]:
    rank = {"error": 0, "warning": 1, "info": 2, "note": 3}

    def key(d: Diagnostic):
        loc = (d.span.start.file, d.span.start.line, d.span.start.col) if d.span is not None else ("", 0, 0)
        return (rank.get(d.severity.value, 9), d.code, loc, d.message)

    return sorted(diags, key=key)


def has_errors(diags: list[Diagnostic]) -> bool:
    return any(d.severity == Severity.ERROR for d in diags)


def diag_lines(diags: list[Diagnostic], *, error_limit: int = 30, warning_limit: int = 3) -> list[str]:
    lines: list[str] = []
    groups: dict[tuple[str, str], list[Diagnostic]] = defaultdict(list)
    for d in sorted_diags(diags):
        groups[(d.severity.value, d.code)].append(d)
    for (sev, code), items in sorted(groups.items(), key=lambda kv: (0 if kv[0][0] == "error" else 1, kv[0][1])):
        lines.append(f"{sev}: {code} ({len(items)})")
        limit = error_limit if sev == "error" else warning_limit
        for d in items[:limit]:
            lines.append("  " + d.format())
        if len(items) > limit:
            lines.append(f"  ... ({len(items) - limit} more; see report for full details)")
    return lines


def sorted_diags_payload(diags: list[Diagnostic]) -> list[dict[str, Any]]:
    out = []
    for d in sorted_diags(diags):
        s = d.span.start if d.span is not None else None
        out.append({
            "severity": d.severity.value, "code": d.code, "message": d.message,
            "file": s.file if s else None, "line": s.line if s else None, "col": s.col if s else None,
        })
    return out


# ---------------------------------------------------------------------------
# Deterministic writes / manifest / build-state / report freshness
# ---------------------------------------------------------------------------

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write(path: Path, text: str) -> None:
    data = text.encode("utf-8")
    try:
        if path.is_file() and path.read_bytes() == data:
            return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".autointeg-tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def safe_manifest_files(data: Any) -> dict[str, str]:
    if not isinstance(data, dict) or data.get("schema") != MANIFEST_SCHEMA:
        raise ValueError("unsupported manifest schema")
    files = data.get("files")
    if not isinstance(files, dict):
        raise ValueError("manifest files must be an object")
    out: dict[str, str] = {}
    for rel, digest in files.items():
        if not isinstance(rel, str) or not rel or rel.startswith("/") or rel.startswith("\\"):
            raise ValueError(f"unsafe manifest path: {rel!r}")
        p = Path(rel)
        if p.is_absolute() or any(part in ("", ".", "..") for part in p.parts) or "\\" in rel:
            raise ValueError(f"unsafe manifest path: {rel!r}")
        out[rel] = str(digest)
    return out


def record_build_state(project_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    pdir = Path(project_dir).resolve()
    out_abs = Path(out_dir).resolve()
    manifest = out_abs / MANIFEST_NAME
    report = out_abs / "report.html"
    manifest_sha = sha256_bytes(manifest.read_bytes()) if manifest.is_file() else None
    report_sha = sha256_bytes(report.read_bytes()) if report.is_file() else None
    record: dict[str, Any] = {
        "schema": BUILD_STATE_SCHEMA,
        "cfg_sha256": project_content_sha256(pdir),
        "out_dir": rel_posix(out_abs, pdir),
        "manifest_sha256": manifest_sha,
        "report_sha256": report_sha,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    path = pdir / BUILD_STATE_REL
    atomic_write(path, json.dumps(record, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
    return record


def report_status(project_dir: str | Path, out_dir: Optional[str | Path] = None) -> dict[str, Any]:
    pdir = Path(project_dir).resolve()
    target = Path(out_dir).resolve() if out_dir is not None else (pdir / DEFAULT_OUT).resolve()
    report = target / "report.html"

    def result(state: str, label: str, reason: str) -> dict[str, Any]:
        return {
            "state": state, "label": label, "report_exists": report.is_file(),
            "report_path": str(report), "out_dir": str(target), "reason": reason,
        }

    if not report.is_file():
        return result("missing", "未生成报告", "out/report.html 不存在")
    state_path = pdir / BUILD_STATE_REL
    try:
        record = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return result("stale", "报告可能已过期", "缺少构建记录，无法确认报告与当前项目一致")
    if not isinstance(record, dict) or record.get("schema") != BUILD_STATE_SCHEMA:
        return result("stale", "报告可能已过期", "构建记录无法识别")
    try:
        cfg_sha = project_content_sha256(pdir)
    except OSError:
        return result("stale", "报告可能已过期", "无法读取项目配置")
    if record.get("cfg_sha256") != cfg_sha:
        return result("stale", "报告可能已过期", "项目配置(rtl.f/design cfg)在上次生成 RTL 后已修改")
    if record.get("out_dir") != rel_posix(target, pdir):
        return result("stale", "报告可能已过期", "输出目录与最近一次生成记录不一致")
    manifest = target / MANIFEST_NAME
    if not manifest.is_file() or record.get("manifest_sha256") != sha256_bytes(manifest.read_bytes()):
        return result("stale", "报告可能已过期", "生成清单与最近一次构建记录不一致")
    if not record.get("report_sha256") or record.get("report_sha256") != sha256_bytes(report.read_bytes()):
        return result("stale", "报告可能已过期", "报告文件与最近一次构建记录不一致")
    return result("current", "报告最新", "报告与当前已保存项目一致")


# ---------------------------------------------------------------------------
# Project loading / check / baseline helpers
# ---------------------------------------------------------------------------

def load_project(project_dir: str | Path, sink: DiagSink, *, elaborate: bool = True,
                 need_flat: bool = False) -> tuple[Optional[ProjectDesign], dict[str, TopUnit]]:
    p = Path(project_dir).resolve()
    if not p.is_dir():
        sink.error("E_FILE_NOT_FOUND", f"project folder not found: {project_dir}")
        return None, {}
    design = ProjectDesign(p)
    sink.extend(design.diagnostics)
    if has_errors(sink.items):
        return design, {}
    units = design.compile_all(elaborate=elaborate, need_flat=need_flat)
    for top in design.tops:
        u = units.get(top)
        if u is not None:
            sink.extend(u.diagnostics)
    return design, units


def snapshot_bundle(units: dict[str, TopUnit]) -> dict[str, Snapshot]:
    snaps: dict[str, Snapshot] = {}
    for top in sorted(units):
        u = units[top]
        if u.flat is None:
            continue
        snaps[top] = snapshot_from_flat(u.flat, top)
    return snaps


def encode_project_baseline(units: dict[str, TopUnit]) -> str:
    snaps = snapshot_bundle(units)
    if len(snaps) == 1:
        snap = snaps[next(iter(snaps))]
        return encode_baseline(snap)
    payload = {
        "schema": MULTI_BASELINE_SCHEMA,
        "tops": {top: json.loads(encode_baseline(snaps[top])) for top in sorted(snaps)},
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"


def decode_project_baseline_text(text: str) -> dict[str, Snapshot]:
    try:
        data = json.loads(text)
    except Exception as exc:
        raise BaselineError(f"invalid baseline JSON: {exc}") from exc
    if isinstance(data, dict) and data.get("schema") == MULTI_BASELINE_SCHEMA:
        tops = data.get("tops")
        if not isinstance(tops, dict) or not tops:
            raise BaselineError("multi-top baseline has no tops")
        out: dict[str, Snapshot] = {}
        for top, obj in tops.items():
            out[str(top)] = decode_baseline(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        return out
    return {"": decode_baseline(text)}


def load_baseline_bundle(path: str | Path) -> dict[str, Snapshot]:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    return decode_project_baseline_text(text)


def resolve_baseline_snapshots(project_dir: str | Path, ref: str, tops: list[str]) -> dict[str, Snapshot]:
    """Load a baseline JSON file into per-top snapshots."""
    pdir = Path(project_dir).resolve()
    candidate = Path(ref)
    if not candidate.is_file() and not candidate.is_absolute():
        if (pdir / candidate).is_file():
            candidate = pdir / candidate
    if not candidate.is_file():
        raise BaselineError(f"baseline file not found: {ref}")
    bundle = load_baseline_bundle(candidate)
    if "" in bundle:
        if len(tops) != 1:
            raise BaselineError("single-top baseline cannot gate a multi-top project; regenerate baseline.json")
        return {tops[0]: bundle[""]}
    return bundle


def check_project(project_dir: str | Path, sink: DiagSink, *,
                  baseline_ref: Optional[str] = None,
                  need_flat: bool = True) -> tuple[Optional[ProjectDesign], dict[str, TopUnit],
                                                   dict[str, dict[str, Any]]]:
    """Load/validate project and optionally compare connection relations against a baseline file.

    Returns (design, units, comparisons) where comparisons maps top -> {equivalent, differences...}.
    """
    design, units = load_project(project_dir, sink, elaborate=True, need_flat=need_flat)
    if design is None or has_errors(sink.items):
        return design, units, {}
    comparisons: dict[str, dict[str, Any]] = {}
    if baseline_ref is not None:
        try:
            expected = resolve_baseline_snapshots(project_dir, baseline_ref, design.tops)
        except (BaselineError, OSError) as exc:
            sink.error("E_BASELINE", str(exc))
            return design, units, {}
        current = snapshot_bundle(units)
        if set(expected) != set(current) and not (set(expected) == {""} and len(current) == 1):
            sink.error("E_BASELINE",
                       f"baseline tops {sorted(expected)} do not match project tops {sorted(current)}")
            return design, units, {}
        for top in design.tops:
            old = expected.get(top) or expected.get("")
            if old is None:
                sink.error("E_BASELINE", f"baseline has no snapshot for top '{top}'")
                continue
            rep = compare_snapshots(old, current[top])
            comparisons[top] = {
                "equivalent": bool(rep.equivalent),
                "differences": rep.differences,
                "compared_points": rep.compared_points,
                "compared_instances": rep.compared_instances,
                "report": rep,
            }
    return design, units, comparisons


def compare_projects(project_a: str | Path, project_b: str | Path) -> dict[str, Any]:
    """Compare resolved connection relationships between two project folders.

    Only connection relations are compared: each sink endpoint's driver
    expression and inout groups. Cfg text, wrapper names, module hierarchy
    grouping and RTL fingerprints are intentionally ignored. A hierarchy path
    change shows up naturally as connection endpoints under the new path.
    """
    sink_a, sink_b = DiagSink(), DiagSink()
    design_a, units_a = load_project(project_a, sink_a, elaborate=True, need_flat=True)
    design_b, units_b = load_project(project_b, sink_b, elaborate=True, need_flat=True)
    diags_a = sorted_diags(sink_a.items)
    diags_b = sorted_diags(sink_b.items)
    ok_a = design_a is not None and not has_errors(diags_a) and bool(units_a)
    ok_b = design_b is not None and not has_errors(diags_b) and bool(units_b)
    result: dict[str, Any] = {
        "ok": bool(ok_a and ok_b),
        "equivalent": False,
        "tops_a": sorted(design_a.tops) if design_a is not None else [],
        "tops_b": sorted(design_b.tops) if design_b is not None else [],
        "top_module": sorted(design_a.tops) if design_a is not None else [],
        "comparisons": {},
        "diagnostics": {"a": diags_a, "b": diags_b},
        "counts": {"a": counts(diags_a), "b": counts(diags_b)},
        "compared_points": 0,
        "compared_instances": 0,
    }
    if not result["ok"]:
        return result
    snaps_a = snapshot_bundle(units_a)
    snaps_b = snapshot_bundle(units_b)
    any_diff = False
    for top in sorted(set(snaps_a) | set(snaps_b)):
        if top not in snaps_a:
            any_diff = True
            result["comparisons"][top] = {
                "status": "only_in_b", "equivalent": False,
                "differences": [], "compared_points": 0, "compared_instances": 0,
            }
            continue
        if top not in snaps_b:
            any_diff = True
            result["comparisons"][top] = {
                "status": "only_in_a", "equivalent": False,
                "differences": [], "compared_points": 0, "compared_instances": 0,
            }
            continue
        rep = compare_snapshots(snaps_a[top], snaps_b[top])
        if not rep.equivalent:
            any_diff = True
        result["comparisons"][top] = {
            "status": "equivalent" if rep.equivalent else "different",
            "equivalent": bool(rep.equivalent),
            "differences": rep.differences,
            "compared_points": rep.compared_points,
            "compared_instances": rep.compared_instances,
            "report": rep,
        }
        result["compared_points"] += rep.compared_points
        result["compared_instances"] += rep.compared_instances
    result["equivalent"] = bool(result["comparisons"]) and not any_diff
    return result


# ---------------------------------------------------------------------------
# Build pipeline
# ---------------------------------------------------------------------------

def _build_result(*, ok: bool, exit_code: int, out_dir: Optional[Path], project_dir: Path,
                  stdout_lines: list[str], stderr_lines: list[str],
                  diags: list[Diagnostic], error: Optional[str] = None,
                  generated: Optional[list[str]] = None,
                  file_stats: Optional[dict[str, int]] = None) -> dict[str, Any]:
    c = counts(sorted_diags(diags))
    out = str(out_dir) if out_dir is not None else None
    log = "\n".join([line for line in (stdout_lines + stderr_lines) if line != ""])
    return {
        "ok": bool(ok), "exit_code": int(exit_code), "out_dir": out,
        "report": str(out_dir / "report.html") if out_dir is not None else None,
        "filelist": str(out_dir / "filelist.f") if out_dir is not None else None,
        "baseline": str(out_dir / "baseline.json") if out_dir is not None else None,
        "manifest": str(out_dir / MANIFEST_NAME) if out_dir is not None else None,
        "diagnostics": c,
        "generated": generated or [], "stdout": "\n".join(stdout_lines) + ("\n" if stdout_lines else ""),
        "stderr": "\n".join(stderr_lines) + ("\n" if stderr_lines else ""),
        "log": log, "error": error,
        "files": file_stats or {"generated": 0, "changed": 0, "unchanged": 0, "removed": 0},
    }


def _multi_report_files(units: dict[str, TopUnit], diags: list[Diagnostic], project: str,
                        generated_wrapper_files: list[str]) -> dict[str, str]:
    """Build per-top static reports plus a simple zero-script multi-top overview."""
    from html import escape
    out: dict[str, str] = {}
    tops = sorted(units)
    first_report_refs: dict[str, str] | None = None
    for top in tops:
        u = units[top]
        if u.elab is None or u.flat is None:
            continue
        top_diags = list(diags) + list(u.diagnostics)
        files = build_report_files(
            elab=u.elab, flat=u.flat, diagnostics=top_diags, equivalence=None,
            project=project, cfg_path="design",
            wrapper_file_names=sorted(generated_wrapper_files),
            filelist_name="filelist.f", baseline_name="baseline.json",
        )
        prefix = f"tops/{top}/"
        import re as _re
        for rel, text in files.items():
            # per-top reports live one directory deeper than single-top reports;
            # generated wrapper files stay at out/<wrapper>.v
            text = _re.sub(r'href="\.\./\.\./([^"/]+\.v)"', r'href="../../../../\1"', text)
            out[prefix + rel] = text
        if first_report_refs is None:
            first_report_refs = {rel: prefix + rel for rel in files}
    css_href = "report/style.css"
    css_text = None
    if first_report_refs and "report/style.css" in first_report_refs:
        src = first_report_refs["report/style.css"]
        css_href = "report/style.css"
        # place shared stylesheet at root report/
        # retrieve from first top's generated text
    # write root stylesheet from first top report css
    for top in tops:
        key = f"tops/{top}/report/style.css"
        if key in out:
            out[css_href] = out[key]
            break
    rows = []
    for top in tops:
        u = units[top]
        ports = len(u.cfg.top_ports) if u.cfg is not None else 0
        leaves = len(u.flat.leaf_instances) if u.flat is not None else 0
        conns = len(u.cfg.connections) if u.cfg is not None else 0
        rows.append(
            f'<tr><td><a href="tops/{escape(top)}/report.html">{escape(top)}</a></td>'
            f'<td class="num">{ports}</td><td class="num">{leaves}</td><td class="num">{conns}</td>'
            f'<td><a href="tops/{escape(top)}/report/signals.html">signals</a></td>'
            f'<td><a href="tops/{escape(top)}/report/checks.html">checks</a></td></tr>'
        )
    errs = sum(1 for d in diags if d.severity == Severity.ERROR)
    warns = sum(1 for d in diags if d.severity == Severity.WARNING)
    html = f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>AutoInteg Report - {escape(project)}</title>
<link rel="stylesheet" href="{css_href}"></head>
<body><header class="top"><div class="in"><b>AutoInteg</b><span>{escape(project)} · multiple tops</span></div></header>
<main><h1>Multi-top report</h1>
<p class="muted">This project defines {len(tops)} top modules generated together. Open a top below for its detailed report.</p>
<p><span class="pill">{errs} errors</span> <span class="pill">{warns} warnings</span></p>
<table><thead><tr><th>Top module</th><th>Top ports</th><th>IP instances</th><th>Connections</th><th>Report</th><th>Checks</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></main></body></html>
'''
    out["report.html"] = html
    return out


def build_project(config_path: str | Path, output: Optional[str | Path] = None) -> dict[str, Any]:
    """Validate a project folder and write deterministic outputs.

    Accepts a project directory only (rtl.f + design/**/*.cfg). All content is
    rendered and checked in memory before any file is written.
    """
    project_dir = Path(config_path).resolve()
    if not project_dir.is_dir():
        d = Diagnostic(Severity.ERROR, "E_FILE_NOT_FOUND", f"project folder not found: {config_path}")
        err = ["autointeg build failed: 1 error(s), 0 warning(s); no files written", "  " + d.format()]
        return _build_result(ok=False, exit_code=1, out_dir=None, project_dir=project_dir,
                             stdout_lines=[], stderr_lines=err, diags=[d],
                             error="build failed; no files written")
    sink = DiagSink()
    design, units = load_project(project_dir, sink, elaborate=True, need_flat=True)
    diags = list(sink.items)
    if has_errors(diags) or design is None or not units or any(u.cfg is None or u.elab is None or u.flat is None
                                                              for u in units.values()):
        if not has_errors(diags):
            sink.error("E_CFG_SYNTAX", "project could not be fully elaborated")
            diags = list(sink.items)
        err = ["autointeg build failed: no files written"] + diag_lines(diags)
        return _build_result(ok=False, exit_code=1, out_dir=None, project_dir=project_dir,
                             stdout_lines=[], stderr_lines=err, diags=diags,
                             error="build failed; no files written")
    out_dir = Path(output).resolve() if output is not None else (project_dir / DEFAULT_OUT).resolve()

    # Render wrapper modules for every top. Wrapper names are deterministic and globally unique.
    generated: dict[str, str] = {}
    wrapper_files_by_top: dict[str, list[str]] = {}
    for top in sorted(units):
        u = units[top]
        top_wrappers: list[str] = []
        for path, mod in u.elab.wrapper_modules.items():
            if mod.name in generated:
                sink.error("E_DUP_MODULE", f"generated wrapper module name collision: '{mod.name}'")
                continue
            text = render_module(mod)
            generated[mod.name] = text
            top_wrappers.append(f"{mod.name}.v")
        wrapper_files_by_top[top] = sorted(top_wrappers)
    if has_errors(sink.items):
        diags = list(sink.items)
        err = ["autointeg build failed: no files written"] + diag_lines(diags)
        return _build_result(ok=False, exit_code=1, out_dir=out_dir, project_dir=project_dir,
                             stdout_lines=[], stderr_lines=err, diags=diags,
                             error="generated wrapper name collision; no files written")
    wrapper_files = sorted(name + ".v" for name in generated)
    filelist_text = render_filelist(
        ", ".join(sorted(units)) if len(units) > 1 else sorted(units)[0],
        design.rtl_files, wrapper_files, design.incdirs, design.defines, out_dir,
    )
    planned: dict[str, str] = {}
    for name, text in generated.items():
        planned[f"{name}.v"] = text
    planned["filelist.f"] = filelist_text
    planned["baseline.json"] = encode_project_baseline(units)

    # Reports
    all_diags = sorted_diags(diags)
    if len(units) == 1:
        top = sorted(units)[0]
        u = units[top]
        report_files = build_report_files(
            elab=u.elab, flat=u.flat, diagnostics=all_diags, equivalence=None,
            project=design.project_name, cfg_path="design",
            wrapper_file_names=wrapper_files_by_top[top],
            filelist_name="filelist.f", baseline_name="baseline.json",
        )
        planned.update(report_files)
    else:
        planned.update(_multi_report_files(units, all_diags, design.project_name, wrapper_files))

    # case-insensitive collision check
    folded: dict[str, str] = {}
    for rel in planned:
        key = rel.casefold()
        if key in folded:
            sink.error("E_OUTPUT_COLLISION", f"generated output paths collide case-insensitively: {folded[key]!r} and {rel!r}")
        folded[key] = rel
    if has_errors(sink.items):
        diags = list(sink.items)
        err = diag_lines(diags) + ["autointeg build failed: no files written"]
        return _build_result(ok=False, exit_code=1, out_dir=out_dir, project_dir=project_dir,
                             stdout_lines=[], stderr_lines=err, diags=diags,
                             error="output path collision; no files written")
    manifest = {
        "schema": MANIFEST_SCHEMA, "project": design.project_name,
        "top_module": sorted(units)[0] if len(units) == 1 else ", ".join(sorted(units)),
        "files": {rel: sha256_text(text) for rel, text in sorted(planned.items())},
    }
    manifest_text = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"

    # output safety checks
    manifest_path = out_dir / MANIFEST_NAME
    old_tracked: dict[str, str] = {}
    if manifest_path.exists():
        if not manifest_path.is_file():
            sink.error("E_OUTPUT_COLLISION", f"manifest path is not a regular file: {manifest_path}")
        else:
            try:
                old_tracked = safe_manifest_files(json.loads(manifest_path.read_text(encoding="utf-8")))
            except Exception as exc:
                sink.error("E_IO", f"cannot use existing manifest '{manifest_path}': {exc}")
    if has_errors(sink.items):
        diags = list(sink.items)
        err = diag_lines(diags) + ["autointeg build failed: no files written"]
        return _build_result(ok=False, exit_code=1, out_dir=out_dir, project_dir=project_dir,
                             stdout_lines=[], stderr_lines=err, diags=diags,
                             error="invalid existing output manifest; no files written")
    for rel in sorted(planned):
        target = out_dir / rel
        if target.exists() and target.is_dir():
            sink.error("E_OUTPUT_COLLISION", f"target path is a directory: {rel}")
        elif target.exists() and rel not in old_tracked:
            sink.error("E_OUTPUT_COLLISION", f"refusing to overwrite untracked existing file: {rel}")
        cur = out_dir
        for part in Path(rel).parts[:-1]:
            cur = cur / part
            if cur.exists() and cur.is_file():
                sink.error("E_OUTPUT_COLLISION", f"target parent is an existing file: {cur}")
                break
    if has_errors(sink.items):
        diags = list(sink.items)
        err = diag_lines(diags) + ["autointeg build failed: no files written"]
        return _build_result(ok=False, exit_code=1, out_dir=out_dir, project_dir=project_dir,
                             stdout_lines=[], stderr_lines=err, diags=diags,
                             error="output safety check failed; no files written")

    # commit
    changed_files: list[str] = []
    unchanged_files: list[str] = []
    for rel in sorted(planned):
        target = out_dir / rel
        try:
            if target.is_file() and target.read_bytes() == planned[rel].encode("utf-8"):
                unchanged_files.append(rel)
            else:
                changed_files.append(rel)
        except OSError:
            changed_files.append(rel)
    removed_files = sorted(rel for rel in set(old_tracked) - set(planned) if (out_dir / rel).is_file())
    file_stats = {
        "generated": len(planned), "changed": len(changed_files),
        "unchanged": len(unchanged_files), "removed": len(removed_files),
    }
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        for rel in sorted(planned):
            atomic_write(out_dir / rel, planned[rel])
        for rel in removed_files:
            p = out_dir / rel
            if p.is_file():
                p.unlink()
        atomic_write(manifest_path, manifest_text)
    except OSError as exc:
        sink.error("E_IO", f"failed to write output: {exc}")
        diags = list(sink.items)
        err = diag_lines(diags) + ["autointeg build failed: no files written"]
        return _build_result(ok=False, exit_code=1, out_dir=out_dir, project_dir=project_dir,
                             stdout_lines=[], stderr_lines=err, diags=diags,
                             error="failed to write output")

    stderr_lines: list[str] = []
    counts_now = counts(sorted_diags(diags))
    stdout_lines = [
        f"autointeg build ok -> {out_dir}",
        f"  project: {design.project_name}",
        f"  cfg files: {len(design.design_files)}; rtl.f files: {len(design.rtl_files)}",
        f"  top(s): {', '.join(sorted(units))}",
        f"  generated {len(generated)} wrapper module(s): {', '.join(sorted(generated))}",
        f"  files: {len(planned)} generated, {len(changed_files)} changed, {len(unchanged_files)} unchanged, {len(removed_files)} removed",
        f"  diagnostics: {counts_now['error']} error(s), {counts_now['warning']} warning(s)",
    ]
    stdout_lines.extend(diag_lines(diags))
    stdout_lines += [
        f"  filelist: {out_dir / 'filelist.f'}",
        f"  report: {out_dir / 'report.html'}",
        f"  baseline: {out_dir / 'baseline.json'}",
    ]
    try:
        record_build_state(project_dir, out_dir)
    except OSError as exc:
        stderr_lines.append(f"note: build state not recorded: {exc}")
    return _build_result(ok=True, exit_code=0, out_dir=out_dir, project_dir=project_dir,
                         stdout_lines=stdout_lines, stderr_lines=stderr_lines, diags=diags,
                         generated=sorted(generated), file_stats=file_stats)


# ---------------------------------------------------------------------------
# IP-XACT 2014/2022 component / design export
# ---------------------------------------------------------------------------

def export_ipxact(project_dir: str | Path, out_dir: Optional[str | Path] = None, *,
                  vendor: str = "zhangfan.io", library: str = "autointeg",
                  ip_version: str = "1.0", include_design: bool = False,
                  allow_partial: bool = False,
                  ipxact_version: str = "2014") -> dict[str, Any]:
    """Export IP-XACT 2014/2022 component (and optional design) XML for a project.

    ``ipxact_version`` selects the target schema: ``"2014"`` (default,
    IEEE 1685-2014 namespace) or ``"2022"`` (IEEE 1685-2022 namespace; both
    components and designs are emitted in the 2022 structure).

    Reuses :func:`load_project` with elaboration (no flattening): one component
    per generated wrapper (including the top wrapper) plus one per unique leaf
    IP module.  With ``include_design=True`` one ``<top>.design.xml`` per top
    is emitted as well, mirroring the generated top wrapper hierarchy
    (component instances + lossless ad-hoc connections).  Unsupported cfg
    connection expressions raise ``E_IPXACT_UNSUPPORTED_EXPR`` and abort the
    whole export with zero writes unless ``allow_partial`` is set, in which
    case those connections are skipped and returned in ``skipped``.

    Everything is validated and rendered in memory first; on any error nothing
    is written and the output directory is not created.  Output defaults to
    ``<project>/out/ipxact/<component>.xml`` (and ``<top>.design.xml``) or is
    written directly into ``out_dir`` when given.
    """
    project = Path(project_dir).resolve()
    sink = DiagSink()

    def fail(diags: list[Diagnostic],
             skipped: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
        ordered = sorted_diags(diags)
        result: dict[str, Any] = {
            "ok": False,
            "exit_code": 1,
            "out_dir": None,
            "components": [],
            "diagnostics": ordered,
            "counts": counts(ordered),
            "error": "IP-XACT export failed; no files written",
        }
        if include_design:
            result.update({
                "designs": [],
                "design_files": [],
                "component_refs": 0,
                "connections": 0,
                "skipped": list(skipped or []),
            })
        return result

    try:
        _ipxact_namespace(ipxact_version)
    except ValueError as exc:
        return fail([Diagnostic(Severity.ERROR, "E_IPXACT_VERSION", str(exc))])

    design, units = load_project(project, sink, elaborate=True, need_flat=False)
    diags = list(sink.items)
    if has_errors(diags) or design is None or not units:
        if design is not None and not has_errors(diags):
            sink.error("E_IPXACT_EMPTY", "project has no compilable top modules to export")
            diags = list(sink.items)
        return fail(diags)
    if any(u.elab is None for u in units.values()):
        if not has_errors(diags):
            sink.error("E_CFG_SYNTAX", "project could not be fully elaborated")
            diags = list(sink.items)
        return fail(diags)

    components = _collect_ipxact_components(
        design, units, sink, vendor=vendor, library=library, ip_version=ip_version,
        ipxact_version=ipxact_version)
    diags = list(sink.items)
    if not has_errors(diags) and not components:
        sink.error("E_IPXACT_EMPTY", "no IP-XACT components were generated")
        diags = list(sink.items)
    if has_errors(diags):
        return fail(diags)

    designs: list[Any] = []
    skipped: list[dict[str, Any]] = []
    if include_design:
        component_params = {
            component.name: {param.name: param.value for param in component.parameters}
            for component in components
        }
        designs, skipped = _collect_ipxact_designs(
            design, units, {component.name for component in components}, sink,
            vendor=vendor, library=library, ip_version=ip_version,
            allow_partial=allow_partial, component_params=component_params,
            ipxact_version=ipxact_version,
        )
        diags = list(sink.items)
        if has_errors(diags):
            return fail(diags, skipped)

    rendered: dict[str, str] = {
        f"{component.name}.xml": _render_ipxact_component(component)
        for component in components
    }
    if include_design:
        for design_model in designs:
            rendered[f"{design_model.name}.design.xml"] = _render_ipxact_design(design_model)
    folded: dict[str, str] = {}
    for filename in sorted(rendered):
        key = filename.casefold()
        if key in folded:
            sink.error("E_OUTPUT_COLLISION",
                       f"generated IP-XACT file names collide case-insensitively: "
                       f"{folded[key]!r} and {filename!r}")
        folded[key] = filename
    if has_errors(sink.items):
        return fail(list(sink.items), skipped)

    target = (Path(out_dir).resolve() if out_dir is not None
              else (project / DEFAULT_OUT / "ipxact").resolve())
    try:
        for filename in sorted(rendered):
            atomic_write(target / filename, rendered[filename])
    except OSError as exc:
        sink.error("E_IO", f"failed to write IP-XACT output: {exc}")
        failed = fail(list(sink.items), skipped)
        failed["error"] = "failed to write IP-XACT output"
        return failed

    ordered = sorted_diags(diags)
    result: dict[str, Any] = {
        "ok": True,
        "exit_code": 0,
        "out_dir": str(target),
        "components": [component.name for component in components],
        "files": [f"{component.name}.xml" for component in components],
        "diagnostics": ordered,
        "counts": counts(ordered),
    }
    if include_design:
        result.update({
            "designs": [design_model.name for design_model in designs],
            "design_files": [f"{design_model.name}.design.xml" for design_model in designs],
            "component_refs": sum(len(design_model.instances) for design_model in designs),
            "connections": sum(len(design_model.connections) for design_model in designs),
            "skipped": skipped,
        })
    return result


# ---------------------------------------------------------------------------
# IP-XACT 2014/2022 component verification (read-only)
# ---------------------------------------------------------------------------

def verify_ipxact(project_dir: str | Path, ipxact_dir: str | Path, *,
                  strict: bool = False) -> dict[str, Any]:
    """Verify IP-XACT 2014/2022 component XML against RTL-derived components.

    Reuses :func:`load_project` (elaborate, no flattening) and the wrapper/leaf
    component collection used by :func:`export_ipxact`.  ``ipxact_dir`` may be
    a single XML file or a directory recursively scanned for ``*.xml``; design
    XML files are skipped with an info diagnostic.  Components are matched by
    component name; ports by name (order is ignored); parameters compare
    literal values only (non-literal IP-XACT values are skipped).  Both
    1685-2014 and 1685-2022 namespaces are accepted (also mixed in one
    directory); symbolic vector bounds are resolved from literal component
    parameters.

    ``strict=True`` promotes ``W_IPXACT_MISSING_COMPONENT`` and
    ``W_IPXACT_PARAM_MISMATCH`` diagnostics to error severity (codes unchanged).
    ``mismatch_count`` counts error-severity diagnostics, ``warning_count``
    counts warning-severity diagnostics.  This function never writes files.
    """
    project = Path(project_dir).resolve()
    sink = DiagSink()

    def build_result(diags: list[Diagnostic], *, checked: int = 0,
                     details: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
        ordered = sorted_diags(diags)
        errors = sum(1 for d in ordered if d.severity == Severity.ERROR)
        warnings = sum(1 for d in ordered if d.severity == Severity.WARNING)
        ok = errors == 0
        return {
            "ok": ok,
            "exit_code": 0 if ok else 1,
            "checked": checked,
            "mismatch_count": errors,
            "warning_count": warnings,
            "diagnostics": ordered,
            "details": list(details or []),
        }

    design, units = load_project(project, sink, elaborate=True, need_flat=False)
    diags = list(sink.items)
    if has_errors(diags) or design is None or not units:
        if design is not None and not has_errors(diags):
            sink.error("E_IPXACT_EMPTY", "project has no compilable top modules to verify")
            diags = list(sink.items)
        return build_result(diags)
    if any(u.elab is None for u in units.values()):
        if not has_errors(diags):
            sink.error("E_CFG_SYNTAX", "project could not be fully elaborated")
            diags = list(sink.items)
        return build_result(diags)

    components = _collect_ipxact_components(design, units, sink)
    diags = list(sink.items)
    if has_errors(diags):
        return build_result(diags)

    result = _verify_ipxact_components(components, ipxact_dir, strict=strict)
    return build_result(list(diags) + list(result["diagnostics"]),
                        checked=int(result["checked"]),
                        details=list(result["details"]))
