# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Workspace session for one folder-driven path project.

The UI draft is a flat-style presentation projection of the active top.  A
draft is compiled directly into an in-memory ConfigModel for validation and
rendered back into canonical path-cfg blocks on save; no flat cfg text format
is read or written by the workbench.
"""
from __future__ import annotations

import copy
import csv
import difflib
import hashlib
import io
import json
import re
import threading
import webbrowser
from html import escape as _html_escape
from pathlib import Path
from typing import Any, Optional

from .. import service
from ..analysis.baseline import Snapshot, compare_snapshots, snapshot_from_flat
from ..analysis.config_elaborate import elaborate_config
from ..analysis.netlist import flatten_design
from ..analysis.params import compute_param_env
from ..diagnostics import Diagnostic, DiagSink, Severity
from ..ir import expr as E
from ..ir.config_model import ConfigModel
from ..ir.rtl_model import RTLModel
from ..project import (
    ProjectDesign,
    parse_expr_string,
    rel_posix,
    resolve_decl_ports,
)
from . import canonical
from . import payload as payload_mod
from . import transactions
from .draft import build_flat_config_from_draft, draft_changes, extract_draft, sanitize_draft


class UIError(Exception):
    pass


class SaveConflictError(UIError):
    pass


class UIValidationError(UIError):
    def __init__(self, validation: dict[str, Any]):
        super().__init__("配置草稿未通过结构校验")
        self.validation = validation


DIFF_KIND_LABELS = {
    "changed_driver": "驱动变化",
    "driver_added": "新增驱动",
    "driver_removed": "驱动移除",
    "missing_endpoint": "删除端点",
    "extra_endpoint": "新增端点",
    "changed_inout_net": "inout 并接变化",
    "top_only_in_a": "仅 A 有该顶层",
    "top_only_in_b": "仅 B 有该顶层",
}


class DraftMismatchError(UIError):
    def __init__(self, validation: dict[str, Any]):
        super().__init__("草稿在确认保存前发生了变化，请重新查看改动并确认")
        self.validation = validation


def _default_open_file(path: Path) -> bool:
    try:
        return bool(webbrowser.open(path.resolve().as_uri()))
    except Exception:
        return False


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sorted_diags(diags: list[Diagnostic]) -> list[Diagnostic]:
    rank = {"error": 0, "warning": 1, "info": 2, "note": 3}

    def key(d: Diagnostic):
        loc = (d.span.start.file, d.span.start.line, d.span.start.col) if d.span is not None else ("", 0, 0)
        return (rank.get(d.severity.value, 9), d.code, loc, d.message)

    return sorted(diags, key=key)


def _format_diag_text(d: Diagnostic) -> str:
    if d.span is not None:
        s = d.span.start
        return f"{s.file}:{s.line}:{s.col}: {d.severity.value}: [{d.code}] {d.message}"
    return f"{d.severity.value}: [{d.code}] {d.message}"


def _make_diff(old: str, new: str, cfg_name: str, max_lines: int = 2000) -> str:
    if old == new:
        return ""
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(),
                                      fromfile=cfg_name, tofile=f"{cfg_name} (draft)", lineterm=""))
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"...（差异过长，仅显示前 {max_lines} 行；保存仍写入完整配置）"]
    return "\n".join(lines)


class ProjectSession:

    def __init__(self, project_dir: str | Path, active_top: Optional[str] = None):
        self.project_dir = Path(project_dir).resolve()
        if not self.project_dir.is_dir():
            raise UIError(f"项目文件夹不存在: {project_dir}")
        self.root_dir = self.project_dir
        self._lock = threading.RLock()
        self._active_top = active_top
        self._out_dir = (self.project_dir / "out").resolve()
        self._load_initial()

    def _load_design_checked(self) -> tuple[ProjectDesign, dict[str, Any]]:
        project = ProjectDesign(self.project_dir)
        errs = [d for d in project.diagnostics if d.severity == Severity.ERROR]
        if errs:
            raise UIError("项目配置无法加载:\n" + "\n".join(_format_diag_text(d) for d in errs[:12]))
        units = project.compile_all(elaborate=True, need_flat=False)
        for top in project.tops:
            u = units[top]
            uerrs = [d for d in u.diagnostics if d.severity == Severity.ERROR]
            if u.cfg is None or u.elab is None or uerrs:
                raise UIError(f"顶层 '{top}' 结构校验失败:\n" +
                              "\n".join(_format_diag_text(d) for d in uerrs[:12]))
        return project, units

    def _load_initial(self) -> None:
        self.project, self.units = self._load_design_checked()
        if not self.project.tops:
            raise UIError("项目没有包含任何 ip 声明")
        top = self._active_top if self._active_top in self.project.tops else self.project.tops[0]
        self._set_active_top(top, project=self.project, units=self.units)

    def _set_active_top(self, top: str, *, project: Optional[ProjectDesign] = None,
                        units: Optional[dict[str, Any]] = None) -> None:
        if project is not None:
            self.project = project
        if units is not None:
            self.units = units
        self._active_top = top
        unit = self.units[top]
        self.base_cfg: ConfigModel = unit.cfg
        self.base_elab = unit.elab
        self.rtl_model: RTLModel = unit.rtl_model
        self.cfg_rel = f"design/{top}.cfg"
        # primary cfg file containing this top's first ip statement
        primary = None
        for frag in self.project.fragments:
            for st in frag.ips:
                if st.path and st.path[0] == top:
                    primary = frag.rel
                    break
            if primary:
                break
        if primary:
            self.cfg_rel = primary
        self.cfg_path = self.root_dir / self.cfg_rel
        self.base_cfg.config_path = self.cfg_rel
        self.base_cfg.root_dir = str(self.root_dir)
        self.initial_draft = extract_draft(self.base_cfg)
        self._saved_plain = sanitize_draft(copy.deepcopy(self.initial_draft))
        self.original_text = canonical.render_top_statements(canonical.statements_from_project(self.project, top))
        self.source_hashes = transactions.source_snapshot(self.project_dir)
        self._initial_payload: Optional[dict[str, Any]] = None
        self._base_snapshot_cache: Optional[Snapshot] = None

    def _reload(self, active_top: Optional[str] = None) -> None:
        project, units = self._load_design_checked()
        top = active_top if active_top in project.tops else (
            self._active_top if self._active_top in project.tops else project.tops[0])
        self._set_active_top(top, project=project, units=units)

    def disk_changed(self) -> bool:
        return transactions.source_snapshot(self.project_dir) != self.source_hashes

    def report_status(self) -> dict[str, Any]:
        with self._lock:
            return service.report_status(self.project_dir, self._out_dir)

    def endpoints_payload(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._initial_payload is None:
                self.project_payload()
            return self._initial_payload["validation"].get("endpoints") or []

    def _compile(self, raw_draft: Any, *, need_flat: bool = False,
                 include_diff: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
        draft = sanitize_draft(raw_draft)
        draft_same = json.dumps(draft, ensure_ascii=False, sort_keys=True) == \
            json.dumps(self._saved_plain, ensure_ascii=False, sort_keys=True)

        cfg, cdiags, mapped, line_map = build_flat_config_from_draft(
            self.base_cfg, draft, file_label=self.cfg_rel, root_dir=self.root_dir)

        if draft_same:
            canonical_text = self.original_text
        else:
            stmts = canonical.statements_from_draft(self.project, self._active_top, cfg, draft)
            canonical_text = canonical.render_top_statements(stmts)
        digest = _sha256_text(canonical_text)
        changed = not draft_same
        diff = (_make_diff(self.original_text, canonical_text, self.cfg_rel)
                if (changed and include_diff and canonical_text != self.original_text) else "")

        ok = not any(d.severity == Severity.ERROR for d in cdiags)
        diags: list[Diagnostic] = [d for d in self.project.diagnostics if d.severity != Severity.ERROR]
        diags.extend(cdiags)
        elab = None
        flat = None
        if ok:
            elab_sink = DiagSink()
            elab = elaborate_config(cfg, self.rtl_model, sink=elab_sink)
            diags.extend(elab_sink.items)
            if any(d.severity == Severity.ERROR for d in elab_sink.items):
                ok = False
        if ok and need_flat:
            flat, fdiags = self._flatten_elab(elab)
            flat_errors = [d for d in fdiags if d.severity == Severity.ERROR]
            diags.extend(flat_errors)
            if flat is None or flat_errors:
                ok = False

        def diag_payload(d: Diagnostic) -> dict[str, Any]:
            target = None
            file = line = col = None
            if d.span is not None:
                s = d.span.start
                file, line, col = s.file, s.line, s.col
                if s.file == self.cfg_rel:
                    target = line_map.get(s.line)
            return {"severity": d.severity.value, "code": d.code, "message": d.message,
                    "file": file, "line": line, "col": col, "target": target}

        sorted_diags = _sorted_diags(diags)
        diag_payloads = [diag_payload(d) for d in sorted_diags]
        errors = sum(1 for d in sorted_diags if d.severity == Severity.ERROR)
        warnings = sum(1 for d in sorted_diags if d.severity == Severity.WARNING)
        if ok:
            endpoints = payload_mod.build_endpoints(cfg, elab)
            row_meta = payload_mod.build_row_meta(draft, mapped, endpoints)
            source_loads = payload_mod.build_source_loads(draft, mapped, cfg)
            leaf_count = sum(1 for p, n in elab.nodes_by_path.items() if p != () and n.is_leaf)
            summary = {
                "wrapper_modules": len(elab.wrapper_modules),
                "leaf_instances": leaf_count,
                "top_ports": len(cfg.top_ports),
                "wires": len(cfg.net_decls),
                "connections": len(cfg.connections),
                "endpoints": len(endpoints),
                "port_bits": len(flat.endpoints) if flat is not None else payload_mod.port_bits(endpoints),
                "errors": errors, "warnings": warnings,
            }
        else:
            endpoints = payload_mod.build_endpoints(self.base_cfg, self.base_elab)
            row_meta = {}
            source_loads = {}
            summary = {
                "wrapper_modules": len(self.base_elab.wrapper_modules),
                "leaf_instances": sum(1 for p, n in self.base_elab.nodes_by_path.items()
                                      if p != () and n.is_leaf),
                "top_ports": len(draft["top_ports"]), "wires": len(draft["wires"]),
                "connections": len(draft["connections"]), "endpoints": len(endpoints),
                "port_bits": payload_mod.port_bits(endpoints), "errors": errors, "warnings": warnings,
            }
        public = {
            "ok": bool(ok and errors == 0), "errors": errors, "warnings": warnings,
            "diagnostics": diag_payloads, "cfg_text": canonical_text, "changed": changed,
            "diff": diff, "draft_digest": digest, "disk_changed": self.disk_changed(),
            "changes": draft_changes(self._saved_plain, draft) if changed else
                       {"rows": [], "naming": False, "count": 0},
            "summary": summary, "row_meta": row_meta, "source_loads": source_loads,
            "endpoints": endpoints,
        }
        ctx = {"cfg": cfg, "elab": elab, "flat": flat, "draft": draft, "mapped": mapped,
               "changed": changed, "text": canonical_text, "diff": diff, "line_map": line_map}
        return public, ctx


    def _canonicalize_flat_expr(self, expr: E.Expr, top: str) -> E.Expr:
        def tr(node: E.Expr) -> E.Expr:
            if isinstance(node, E.PathRef):
                parts = node.parts
                if len(parts) == 2 and parts[0] == "top":
                    return E.PathRef(parts=(top, parts[1]), root_abs=False, span=node.span)
                if len(parts) == 1:
                    return E.PathRef(parts=(top, parts[0]), root_abs=False, span=node.span)
                return E.PathRef(parts=(top,) + tuple(parts), root_abs=False, span=node.span)
            return node
        return E.transform(expr, tr)

    def _flatten_elab(self, elab: Any) -> tuple[Any, list[Diagnostic]]:
        top_mod = elab.wrapper_modules.get(())
        if top_mod is None:
            return None, []
        modules = dict(self.rtl_model.modules)
        wrapper_names: set[str] = set()
        for mod in elab.wrapper_modules.values():
            modules[mod.name] = mod
            wrapper_names.add(mod.name)
        fsink = DiagSink()
        flat = flatten_design(modules, wrapper_names, top_mod.name, sink=fsink)
        return flat, list(fsink.items)

    def _base_snapshot(self) -> Snapshot:
        if self._base_snapshot_cache is None:
            flat, diags = self._flatten_elab(self.base_elab)
            errs = [d for d in diags if d.severity == Severity.ERROR]
            if flat is None or errs:
                detail = "; ".join(_format_diag_text(d) for d in errs[:3])
                raise UIError("无法生成源目录连接关系快照" + (f": {detail}" if detail else ""))
            self._base_snapshot_cache = snapshot_from_flat(flat, self.base_cfg.top_module)
        return self._base_snapshot_cache

    @staticmethod
    def _diff_value_text(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (list, tuple)):
            return ", ".join(str(x) for x in value)
        return str(value)

    @staticmethod
    def _diag_brief(d: dict[str, Any]) -> str:
        loc = ""
        if d.get("file"):
            loc = f"{d.get('file')}:{d.get('line', 0)}:{d.get('col', 0)}: "
        return f"{loc}[{d.get('code', '')}] {d.get('message', '')}"

    def draft_connection_diff(self, raw_draft: Any, *, limit: Optional[int] = 5000) -> dict[str, Any]:
        """Compare connection relations of the in-memory draft against the saved project.

        Uses the same semantic snapshot/comparison as ``autointeg compare``: only
        sink endpoint drivers and inout groups are compared; cfg formatting,
        wrapper naming and hierarchy grouping are ignored.
        """
        with self._lock:
            if self.disk_changed():
                raise SaveConflictError("项目文件已在磁盘上被修改；请重新加载工作台后再比较连接关系")
            public, ctx = self._compile(raw_draft, need_flat=True, include_diff=False)
            if not public.get("ok") or ctx.get("flat") is None:
                return {
                    "ok": False,
                    "status": "invalid",
                    "top": self._active_top,
                    "changed": bool(public.get("changed")),
                    "message": "当前草稿结构校验未通过，修复错误后才能比较连接关系",
                    "errors": int(public.get("errors") or 0),
                    "diagnostics": [
                        self._diag_brief(d)
                        for d in (public.get("diagnostics") or [])
                        if d.get("severity") == "error"
                    ][:20],
                }
            base_snap = self._base_snapshot()
            draft_snap = snapshot_from_flat(ctx["flat"], self.base_cfg.top_module)
            rep = compare_snapshots(base_snap, draft_snap)
            counts: dict[str, int] = {}
            for diff in rep.differences:
                counts[diff.kind] = counts.get(diff.kind, 0) + 1
            total = len(rep.differences)
            diffs = rep.differences[:limit] if limit is not None else rep.differences
            changes = [{
                "top": self._active_top,
                "kind": d.kind,
                "endpoint": d.endpoint or "",
                "message": d.message,
                "old": self._diff_value_text(d.old),
                "new": self._diff_value_text(d.new),
            } for d in diffs]
            if not public.get("changed"):
                status = "unchanged"
                message = "草稿与源目录一致，没有需要比较的改动"
            elif rep.equivalent:
                status = "equivalent"
                message = "连接关系与源目录一致（cfg 文本可能有改动）"
            else:
                status = "different"
                message = f"与源目录相比有 {total} 处连接关系变化"
            return {
                "ok": True,
                "status": status,
                "top": self._active_top,
                "tops": [{
                    "top": self._active_top, "status": status,
                    "difference_count": total, "compared_points": rep.compared_points,
                }],
                "equivalent": bool(rep.equivalent),
                "changed": bool(public.get("changed")),
                "message": message,
                "summary": {
                    "compared_points": rep.compared_points,
                    "compared_instances": rep.compared_instances,
                    "difference_count": total,
                    "counts": counts,
                },
                "changes": changes,
                "truncated": limit is not None and total > limit,
                "limit": limit,
            }

    def _compare_dir_path(self, value: Any, *, default_root: bool = False) -> Path:
        raw = str(value or "").strip().strip('"')
        if not raw:
            if default_root:
                return self.root_dir
            raise UIError("请输入要比较的工程目录 B")
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = self.root_dir / p
        return p.resolve()

    def compare_external_dirs(self, dir_a: Any = None, dir_b: Any = None, *,
                              limit: Optional[int] = 5000) -> dict[str, Any]:
        """Compare connection relations between two project directories.

        ``dir_a`` defaults to the current project source directory; relative
        paths are resolved against it. Read-only: no temporary files or project
        state are written.
        """
        with self._lock:
            pa = self._compare_dir_path(dir_a, default_root=True)
            pb = self._compare_dir_path(dir_b, default_root=False)
            res = service.compare_projects(pa, pb)
            if not res["ok"]:
                def _fmt(side: str) -> list[str]:
                    return [d.format() for d in res["diagnostics"][side][:30]]
                return {
                    "ok": False, "status": "invalid",
                    "message": "工程校验未通过，无法比较连接关系",
                    "diagnostics": {"a": _fmt("a"), "b": _fmt("b")},
                }
            changes: list[dict[str, Any]] = []
            top_rows: list[dict[str, Any]] = []
            counts: dict[str, int] = {}
            total = 0
            for top, comp in sorted(res["comparisons"].items()):
                status = comp["status"]
                if status == "equivalent":
                    top_rows.append({"top": top, "status": "equivalent", "difference_count": 0,
                                     "compared_points": comp["compared_points"]})
                    continue
                if status == "different":
                    diffs = comp["differences"]
                    total += len(diffs)
                    for d in diffs:
                        counts[d.kind] = counts.get(d.kind, 0) + 1
                        if limit is not None and len(changes) >= limit:
                            continue
                        changes.append({
                            "top": top, "kind": d.kind, "endpoint": d.endpoint or "",
                            "message": d.message,
                            "old": self._diff_value_text(d.old),
                            "new": self._diff_value_text(d.new),
                        })
                    top_rows.append({"top": top, "status": "different", "difference_count": len(diffs),
                                     "compared_points": comp["compared_points"]})
                    continue
                only_a = status == "only_in_a"
                kind = "top_only_in_a" if only_a else "top_only_in_b"
                total += 1
                counts[kind] = counts.get(kind, 0) + 1
                if limit is None or len(changes) < limit:
                    changes.append({
                        "top": top, "kind": kind,
                        "endpoint": "", "message": f"顶层 {top} 仅存在于 {'A' if only_a else 'B'}",
                        "old": top if only_a else "", "new": "" if only_a else top,
                    })
                top_rows.append({"top": top, "status": status, "difference_count": 1,
                                 "compared_points": 0})
            equivalent = bool(res["equivalent"])
            message = ("两个目录连接关系一致" if equivalent
                       else f"两个目录有 {total} 处连接关系变化")
            return {
                "ok": True,
                "status": "equivalent" if equivalent else "different",
                "equivalent": equivalent,
                "message": message,
                "summary": {
                    "compared_points": res["compared_points"],
                    "compared_instances": res["compared_instances"],
                    "difference_count": total,
                    "counts": counts,
                },
                "tops": top_rows,
                "changes": changes,
                "truncated": limit is not None and total > len(changes),
                "limit": limit,
                "dir_a": str(pa),
                "dir_b": str(pb),
            }

    @staticmethod
    def _render_diff_csv(result: dict[str, Any]) -> str:
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\r\n")
        writer.writerow(["顶层", "变化类型", "端点", "旧值(A/源目录)", "新值(B/当前草稿)", "说明"])
        for c in result.get("changes", []):
            writer.writerow([
                c.get("top", ""),
                DIFF_KIND_LABELS.get(c.get("kind", ""), c.get("kind", "")),
                c.get("endpoint", ""),
                c.get("old", ""),
                c.get("new", ""),
                c.get("message", ""),
            ])
        if not result.get("changes"):
            writer.writerow(["", "", "", "", "", "连接关系一致（0 处变化）"])
        return "\ufeff" + out.getvalue()

    @staticmethod
    def _render_diff_html(result: dict[str, Any], *, title_a: str, title_b: str,
                          a_label: str, b_label: str) -> str:
        esc = _html_escape
        s = result.get("summary") or {}
        total = s.get("difference_count", len(result.get("changes", [])))
        eq = bool(result.get("equivalent"))
        status_text = "连接关系一致" if eq else f"{total} 处连接关系变化"
        status_cls = "ok" if eq else "warn"
        counts = s.get("counts") or {}
        counts_html = ""
        if counts:
            parts = [f'<span class="kind">{esc(DIFF_KIND_LABELS.get(k, k))} {v}</span>'
                     for k, v in sorted(counts.items())]
            counts_html = '<div class="counts">' + " ".join(parts) + "</div>"
        rows = []
        for c in result.get("changes", []):
            old_v = c.get("old", "") or "—"
            new_v = c.get("new", "") or "—"
            rows.append(
                "<tr>"
                f'<td><span class="kind">{esc(DIFF_KIND_LABELS.get(c.get("kind", ""), c.get("kind", "")))}</span></td>'
                f'<td><code>{esc(c.get("top", "") or "—")}</code></td>'
                f'<td><code>{esc(c.get("endpoint", "") or "—")}</code></td>'
                f'<td><code class="old">{esc(old_v)}</code></td>'
                f'<td><code class="new">{esc(new_v)}</code></td>'
                f'<td class="msg">{esc(c.get("message", ""))}</td>'
                "</tr>"
            )
        if not rows:
            rows.append('<tr><td colspan="6" class="empty">连接关系一致，没有驱动或连接端点变化。</td></tr>')
        trunc_note = ""
        if result.get("truncated"):
            trunc_note = f'<p class="note">仅显示前 {len(result.get("changes", []))} 条，共 {total} 条。</p>'
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>连接关系比较</title>
<style>
body{{margin:0;background:#f4f6f8;color:#1f2933;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei UI","PingFang SC",sans-serif;font-size:13px;line-height:1.55}}
main{{max-width:1440px;margin:24px auto;padding:22px 24px;background:#fff;border:1px solid #d8dee4;border-radius:10px}}
h1{{font-size:20px;margin:0 0 8px;font-weight:600}}
.meta{{margin:0 0 4px;color:#344054;overflow-wrap:anywhere}}
.pill{{display:inline-block;padding:2px 10px;border-radius:99px;font-weight:600;font-size:12px;margin-right:8px}}
.ok{{background:#e6f6ee;color:#16794a}} .warn{{background:#fff4d8;color:#946000}}
.counts{{margin:8px 0 0;display:flex;gap:6px;flex-wrap:wrap}} .counts .kind{{background:#eef1f4;border-radius:99px;padding:1px 8px;color:#475467}}
h2{{font-size:15px;margin:20px 0 8px;font-weight:600}}
table{{border-collapse:collapse;width:100%;font-size:12.5px}} th,td{{border-bottom:1px solid #e9edf1;padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}} th{{background:#f7f9fb;color:#475467;white-space:nowrap}}
code{{font-family:inherit;white-space:pre-wrap;word-break:break-word}} .old{{color:#b42318}} .new{{color:#16794a}} .msg{{color:#344054}}
.kind{{display:inline-block;background:#fff4d8;color:#946000;border-radius:99px;padding:1px 8px;font-weight:600;white-space:nowrap}}
.note{{color:#5f6b7a;font-size:12px}} .empty{{text-align:center;color:#5f6b7a;padding:18px}}
</style>
</head>
<body>
<main>
<h1>连接关系比较</h1>
<p class="meta">{esc(a_label)}：<code>{esc(title_a)}</code></p>
<p class="meta">{esc(b_label)}：<code>{esc(title_b)}</code></p>
<p><span class="pill {status_cls}">{esc(status_text)}</span><span class="note">已比较 {s.get("compared_points", 0)} 个端点 bit；{s.get("compared_instances", 0)} 个 IP 实例</span></p>
<p class="note">{esc(result.get("message", ""))}</p>
{counts_html}
{trunc_note}
<h2>连接变化明细</h2>
<table>
<thead><tr><th>类型</th><th>顶层</th><th>端点</th><th>旧值（A / 源目录）</th><th>新值（B / 当前草稿）</th><th>说明</th></tr></thead>
<tbody>
{''.join(rows)}
</tbody>
</table>
<p class="note">仅比较展开后的连接关系（端点驱动与 inout 并接组），不等同于功能仿真或形式验证。</p>
</main>
</body>
</html>
"""

    def export_connection_diff(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Export a folder-vs-folder or draft-vs-source connection comparison."""
        scope = str(spec.get("scope") or "")
        fmt = str(spec.get("format") or "").lower()
        if fmt not in ("csv", "html"):
            raise UIError("导出格式只支持 csv 或 html")
        if scope == "folder":
            result = self.compare_external_dirs(spec.get("dir_a"), spec.get("dir_b"), limit=None)
            if not result.get("ok"):
                raise UIError(result.get("message") or "工程校验未通过，无法导出比较结果")
            title_a = str(result.get("dir_a") or self.root_dir)
            title_b = str(result.get("dir_b") or "")
            a_label, b_label = "目录 A（旧版本 / 源工程）", "目录 B（新版本 / 目标工程）"
            base = "connection-diff"
        elif scope == "draft":
            result = self.draft_connection_diff(spec.get("draft"), limit=None)
            if not result.get("ok"):
                raise UIError(result.get("message") or "当前草稿未通过结构校验，无法导出比较结果")
            title_a = str(self.root_dir)
            title_b = f"{self.root_dir}（当前草稿）"
            a_label, b_label = "磁盘源目录（旧）", "当前草稿（新）"
            base = "draft-connection-diff"
        else:
            raise UIError("未知的比较导出范围")
        if fmt == "csv":
            content = self._render_diff_csv(result)
            mime = "text/csv;charset=utf-8"
            filename = base + ".csv"
        else:
            content = self._render_diff_html(result, title_a=title_a, title_b=title_b,
                                             a_label=a_label, b_label=b_label)
            mime = "text/html;charset=utf-8"
            filename = base + ".html"
        return {
            "ok": True,
            "filename": filename,
            "mime": mime,
            "content": content,
            "exported": len(result.get("changes", [])),
            "total": int((result.get("summary") or {}).get("difference_count", 0)),
        }

    def validate(self, raw_draft: Any, *, need_flat: bool = False, include_diff: bool = True) -> dict[str, Any]:
        with self._lock:
            public, _ctx = self._compile(raw_draft, need_flat=need_flat, include_diff=include_diff)
            return public

    def project_payload(self) -> dict[str, Any]:
        with self._lock:
            if self._initial_payload is None:
                public, _ctx = self._compile(self.initial_draft, need_flat=False, include_diff=False)
                public["changed"] = False
                public["diff"] = ""
                public["draft_digest"] = _sha256_text(self.original_text)
                public["changes"] = {"rows": [], "naming": False, "count": 0}
                validation = public
                hierarchy = payload_mod.hierarchy_payload(self.base_cfg, self.base_elab)
                project = {
                    "name": self.project.project_name, "top_instance": self._active_top,
                    "top_module": self._active_top, "cfg_file": self.cfg_rel,
                    "mode": "path", "can_add_instances": True, "is_project_root": True,
                    "active_top": self._active_top, "tops": list(self.project.tops),
                    "config_dir": "design",
                }
                self._initial_payload = {
                    "project": project, "hierarchy": hierarchy,
                    "draft": self.initial_draft, "validation": validation,
                }
            payload = dict(self._initial_payload)
            project = dict(payload["project"])
            project["report_status"] = self.report_status()
            payload["project"] = project
            validation = dict(payload["validation"])
            validation["disk_changed"] = self.disk_changed()
            payload["validation"] = validation
            return payload

    def _write_active_top(self, stmts: "canonical.TopStatements", *, backup: bool = True
                          ) -> tuple[Optional[str], list[str]]:
        return canonical.write_active_top(self.project, self.root_dir, self._active_top,
                                          stmts, backup=backup)


    def _reload_or_rollback(self, old_files: dict[str, Optional[bytes]],
                            active_top: Optional[str] = None) -> None:
        try:
            self._reload(active_top)
        except UIError:
            for rel, data in old_files.items():
                p = self.root_dir / rel
                if data is None:
                    if p.is_file():
                        p.unlink()
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(data)
            raise

    def _snapshot_project_files(self) -> dict[str, Optional[bytes]]:
        return transactions.snapshot_project_files(self.root_dir)


    def _restore_snapshot(self, snap: dict[str, Optional[bytes]]) -> None:
        transactions.restore_project_snapshot(self.root_dir, snap)


    def save(self, raw_draft: Any, expected_digest: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            public, ctx = self._compile(raw_draft, need_flat=True, include_diff=False)
            digest = str(public.get("draft_digest") or "")
            if expected_digest is not None and str(expected_digest) != digest:
                raise DraftMismatchError(public)
            if not public["ok"]:
                raise UIValidationError(public)
            if self.disk_changed():
                raise SaveConflictError("项目文件已在磁盘上被修改；请重新加载工作台后再保存")
            if not ctx["changed"]:
                return {"saved": False, "noop": True, "backup": None,
                        "message": "配置与已保存内容一致，无需写入", "validation": public,
                        "report_status": self.report_status()}
            stmts = canonical.TopStatements(top=self._active_top, naming=str(ctx["draft"].get("naming") or "full"))
            for ip in self.project.ips:
                if ip.top != self._active_top:
                    continue
                stmts.ips.append({"path": ip.rel_path, "module": ip.module,
                                  "params": dict(ip.params), "rtl_file": ip.rtl_file_str,
                                  "ports": canonical.ports_payload(ip.ports)})
            parsed_ports = {p.name: p for p in ctx["cfg"].top_ports}
            for p in ctx["draft"].get("top_ports", []):
                pp = parsed_ports.get(p["name"])
                stmts.ports[p["name"]] = {"direction": p["direction"],
                                          "range_expr": pp.range_expr if pp else None}
            parsed_wires = {w.name: w for w in ctx["cfg"].net_decls}
            for w in ctx["draft"].get("wires", []):
                pw = parsed_wires.get(w["name"])
                stmts.wires[w["name"]] = {"range_expr": pw.range_expr if pw else None}
            for stmt in ctx["cfg"].connections:
                stmts.connections.append((self._canonicalize_flat_expr(stmt.lhs, self._active_top),
                                          self._canonicalize_flat_expr(stmt.rhs, self._active_top)))
            old_snap = self._snapshot_project_files()
            try:
                backup_rel, changed_files = self._write_active_top(stmts, backup=True)
            except OSError as exc:
                raise UIError(f"保存配置失败: {exc}") from exc
            try:
                self._reload_or_rollback(old_snap, self._active_top)
            except UIError as exc:
                raise UIValidationError(public) if public["ok"] else UIError(str(exc))
            public = dict(public)
            public.update({"changed": False, "diff": "", "disk_changed": False,
                           "changes": {"rows": [], "naming": False, "count": 0}})
            return {"saved": True, "noop": False, "backup": backup_rel,
                    "changed_files": changed_files, "validation": public,
                    "report_status": self.report_status(),
                    "message": f"已保存 {self.cfg_rel}（原内容已备份）"}

    def build_output(self, out_dir: Optional[Path] = None) -> dict[str, Any]:
        with self._lock:
            if self.disk_changed():
                raise SaveConflictError("项目文件已在磁盘上被修改；请重新加载工作台后再生成 RTL 与报告")
            target = Path(out_dir).resolve() if out_dir is not None else self._out_dir
            result = dict(service.build_project(self.project_dir, target))
            self._initial_payload = None
            if not result.get("ok"):
                result["error"] = result.get("error") or "build 未通过校验，未写入 RTL；请先修复错误"
            result["report_status"] = service.report_status(self.project_dir, target)
            return result

    def open_report(self, opener: Any = None) -> dict[str, Any]:
        with self._lock:
            path = (self._out_dir / "report.html").resolve()
            if path.parent != self._out_dir or not path.is_file():
                raise UIError("报告尚未生成：未找到 out/report.html，请先生成 RTL 与报告")
            fn = opener or _default_open_file
            try:
                opened = bool(fn(path))
            except Exception:
                opened = False
            msg = "已调用默认浏览器打开报告" if opened else "未检测到可用浏览器；请手动打开以下报告路径"
            return {"ok": True, "opened": opened, "path": str(path), "message": msg}

    def available_modules(self) -> dict[str, Any]:
        with self._lock:
            files = []
            if self.project.rtl_inputs is not None:
                files = [rel_posix(f, self.root_dir) for f in self.project.rtl_inputs.files]
            return {"rtl_files": files, "tops": list(self.project.tops), "active_top": self._active_top}

    def select_top(self, top: str) -> dict[str, Any]:
        with self._lock:
            if top not in self.project.tops:
                raise UIError(f"顶层不存在: {top}")
            if self.disk_changed():
                raise SaveConflictError("项目文件已在磁盘上被修改；请先重新加载")
            self._reload(top)
            return {"ok": True, "top": top, "hash": "#m="}

    def open_module(self, cfg_value: Any) -> dict[str, Any]:
        # UI endpoint used by old/current top switcher: accept top name or top cfg stem
        with self._lock:
            if not isinstance(cfg_value, str) or not cfg_value.strip():
                raise UIError("缺少顶层名称")
            val = cfg_value.strip()
            if val.startswith("design/") and val.endswith(".cfg"):
                val = Path(val).stem
            return self.select_top(val)

    def _parse_rel_path(self, value: Any, *, allow_empty: bool = True) -> tuple[str, ...]:
        if value is None:
            if allow_empty:
                return ()
            raise UIError("缺少层级路径")
        s = str(value).strip()
        if s in ("", ".", "/"):
            if allow_empty:
                return ()
            raise UIError("缺少层级路径")
        if s.startswith(self._active_top + "."):
            s = s[len(self._active_top) + 1:]
        elif s == self._active_top:
            s = ""
        parts = tuple(s.split(".")) if s else ()
        for p in parts:
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", p):
                raise UIError(f"非法路径段: {p}")
        return parts

    def _all_rel_paths(self) -> list[tuple[str, ...]]:
        return [ip.rel_path for ip in self.project.ips if ip.top == self._active_top]

    def _parent_is_valid(self, parent: tuple[str, ...]) -> bool:
        if not parent:
            return True
        rels = self._all_rel_paths()
        # parent must be a strict prefix of at least one IP path (a hierarchy wrapper)
        return any(len(r) > len(parent) and r[:len(parent)] == parent for r in rels)

    def _validate_path_set(self, rels: list[tuple[str, ...]]) -> None:
        seen: set[tuple[str, ...]] = set()
        for p in rels:
            if not p:
                raise UIError("IP 实例路径不能为空")
            if p in seen:
                raise UIError(f"IP 实例路径重复: {'.'.join(p)}")
            seen.add(p)
        for p in sorted(seen, key=lambda x: (len(x), x)):
            for q in seen:
                if len(q) > len(p) and q[:len(p)] == p:
                    raise UIError(f"IP 实例路径 '{'.'.join(q)}' 与父路径 '{'.'.join(p)}' 冲突")

    def _apply_statements(self, stmts: TopStatements, *, active_top_after: Optional[str] = None) -> tuple[Optional[str], list[str]]:
        old_snap = self._snapshot_project_files()
        try:
            backup_rel, changed = self._write_active_top(stmts, backup=True)
        except OSError as exc:
            raise UIError(f"写入项目配置失败: {exc}") from exc
        try:
            self._reload_or_rollback(old_snap, active_top_after)
        except UIError as exc:
            raise UIError(str(exc)) from exc
        return backup_rel, changed

    def add_instance(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.disk_changed():
                raise SaveConflictError("项目文件已在磁盘上被修改；请先重新加载")
            name = str(data.get("name") or "").strip()
            module = str(data.get("module") or "").strip()
            file_raw = str(data.get("file") or data.get("rtl_file") or "").strip()
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", name):
                raise UIError("实例名必须是合法标识符")
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", module):
                raise UIError("IP 模块名必须是合法标识符")
            if not file_raw:
                raise UIError("必须选择 RTL 文件（rtl.f 中的相对路径）")
            parent = self._parse_rel_path(data.get("parent"), allow_empty=True)
            if not self._parent_is_valid(parent):
                raise UIError("父层级路径不存在或不是 Hierarchy 节点")
            rels = self._all_rel_paths()
            full_rel = parent + (name,)
            if full_rel in rels or any(len(r) > len(full_rel) and r[:len(full_rel)] == full_rel for r in rels) \
                    or any(len(r) < len(full_rel) and full_rel[:len(r)] == r for r in rels):
                raise UIError(f"实例路径冲突: {'.'.join(full_rel)}")
            fp = Path(file_raw)
            if not fp.is_absolute():
                fp = self.root_dir / fp
            fp = fp.resolve()
            if self.project.rtl_inputs is None or fp not in self.project.rtl_inputs.file_by_resolved:
                raise UIError(f"RTL 文件不在 rtl.f 列表中: {file_raw}")
            model, diags = self.project.rtl_inputs.parse_file(fp)
            if any(d.severity == Severity.ERROR for d in diags):
                raise UIError("RTL 文件解析失败:\n" + "\n".join(_format_diag_text(d) for d in diags if d.severity == Severity.ERROR))
            decl = model.modules.get(module)
            if decl is None:
                raise UIError(f"RTL 文件 '{file_raw}' 中没有定义 IP 模块 '{module}'")
            file_rel = rel_posix(fp, self.root_dir)
            params_in = data.get("params") or {}
            params: dict[str, E.Expr] = {}
            if isinstance(params_in, str):
                # allow "W=8, DEPTH=16"
                s = params_in.strip().strip("()")
                if s:
                    for chunk in s.split(","):
                        if "=" not in chunk:
                            raise UIError(f"参数格式错误: {chunk!r}")
                        k, v = chunk.split("=", 1)
                        k = k.strip()
                        if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", k):
                            raise UIError(f"参数名非法: {k!r}")
                        expr, err = parse_expr_string(v.strip(), f"design/{self._active_top}.cfg")
                        if err is not None or expr is None:
                            raise UIError(err.message if err is not None else "参数表达式无效")
                        params[k] = expr
            elif isinstance(params_in, dict):
                for k, v in params_in.items():
                    if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", str(k)):
                        raise UIError(f"参数名非法: {k!r}")
                    if isinstance(v, str):
                        expr, err = parse_expr_string(v.strip(), f"design/{self._active_top}.cfg")
                        if err is not None or expr is None:
                            raise UIError(err.message if err is not None else "参数表达式无效")
                        params[str(k)] = expr
                    else:
                        raise UIError("参数值必须是表达式字符串")
            elif params_in:
                raise UIError("params 必须是对象或字符串")
            # validate parameter overrides against the IP module
            ovs: dict[str, int] = {}
            for k, pe in params.items():
                try:
                    ovs[k] = E.eval_const(pe, {})
                except E.ConstEvalError as exc:
                    raise UIError(f"参数 {k} 无法求值: {exc}") from exc
            psink = DiagSink()
            compute_param_env(decl, ovs, psink)
            if any(d.severity == Severity.ERROR for d in psink.items):
                raise UIError("; ".join(d.message for d in psink.items))
            port_map = resolve_decl_ports(decl, ovs)
            stmts = canonical.statements_from_project(self.project, self._active_top)
            stmts.ips.append({"path": full_rel, "module": module, "params": params,
                              "rtl_file": file_rel, "ports": canonical.ports_payload(port_map)})
            backup, changed = self._apply_statements(stmts)
            path_hash = "#m=" + ".".join(full_rel)
            return {"ok": True, "instance": {"name": name, "module": module, "file": file_rel,
                                              "path": f"{self._active_top}.{'.'.join(full_rel)}"},
                    "hash": path_hash, "backup": backup, "changed_files": changed,
                    "message": f"已添加 IP 实例 {name}"}

    def _rewrite_expr_prefix(self, expr: E.Expr, fn) -> E.Expr:
        def tr(node: E.Expr) -> E.Expr:
            if isinstance(node, E.PathRef):
                new_parts = fn(node.parts)
                if new_parts is not None and tuple(new_parts) != tuple(node.parts):
                    return E.PathRef(parts=tuple(new_parts), root_abs=False, span=node.span)
            return node
        return E.transform(expr, tr)

    def encapsulate(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.disk_changed():
                raise SaveConflictError("项目文件已在磁盘上被修改；请先重新加载")
            top = self._active_top
            parent = self._parse_rel_path(data.get("parent"), allow_empty=True)
            name = str(data.get("name") or "").strip()
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", name):
                raise UIError("新层级名称必须是合法标识符")
            children = data.get("children")
            if isinstance(children, str):
                children = [c.strip() for c in children.split(",") if c.strip()]
            if not isinstance(children, list) or not children:
                raise UIError("请选择要封装进新层级的子实例/子层级")
            if not self._parent_is_valid(parent):
                raise UIError("父层级路径不存在")
            stmts = canonical.statements_from_project(self.project, top)
            rels = [tuple(ip["path"]) for ip in stmts.ips]
            parent_parts = tuple(parent)
            direct_children: set[str] = set()
            for r in rels:
                if len(r) > len(parent_parts) and r[:len(parent_parts)] == parent_parts:
                    direct_children.add(r[len(parent_parts)])
            selected = []
            for c in children:
                cs = str(c)
                if cs not in direct_children:
                    raise UIError(f"子节点不存在于父层级下: {cs}")
                if cs in selected:
                    continue
                selected.append(cs)
            if name in direct_children:
                raise UIError(f"父层级下已存在同名节点: {name}")
            # insert name after parent for moved IP paths
            new_ips = []
            for ip in stmts.ips:
                r = tuple(ip["path"])
                if len(r) > len(parent_parts) and r[:len(parent_parts)] == parent_parts \
                        and r[len(parent_parts)] in selected:
                    nr = parent_parts + (name,) + r[len(parent_parts):]
                    nip = dict(ip)
                    nip["path"] = nr
                    new_ips.append(nip)
                else:
                    new_ips.append(ip)
            self._validate_path_set([tuple(ip["path"]) for ip in new_ips])

            pfull_len = 1 + len(parent_parts)
            def rewrite_parts(parts):
                p = tuple(parts)
                if len(p) > pfull_len and p[0] == top:
                    # starts with top + parent + selected child + something
                    prefix_parent = p[:pfull_len]
                    if prefix_parent == (top,) + parent_parts:
                        child = p[pfull_len]
                        if child in selected:
                            return p[:pfull_len] + (name,) + p[pfull_len:]
                return None

            new_conns = []
            for lhs, rhs in stmts.connections:
                new_conns.append((self._rewrite_expr_prefix(lhs, rewrite_parts),
                                  self._rewrite_expr_prefix(rhs, rewrite_parts)))
            stmts.ips = new_ips
            stmts.connections = new_conns
            backup, changed = self._apply_statements(stmts)
            return {"ok": True, "layer": f"{top}.{'.'.join(parent_parts + (name,))}",
                    "backup": backup, "changed_files": changed,
                    "message": f"已封装为新层级 {name}"}

    def unwrap(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.disk_changed():
                raise SaveConflictError("项目文件已在磁盘上被修改；请先重新加载")
            top = self._active_top
            path = self._parse_rel_path(data.get("path"), allow_empty=False)
            stmts = canonical.statements_from_project(self.project, top)
            rels = [tuple(ip["path"]) for ip in stmts.ips]
            if any(r == path for r in rels):
                raise UIError("该节点是 IP 实例，不是可展开的 Hierarchy 层级")
            targets = [r for r in rels if len(r) > len(path) and r[:len(path)] == path]
            if not targets:
                raise UIError(f"层级不存在或没有子节点: {'.'.join(path)}")
            idx = len(path) - 1
            new_ips = []
            for ip in stmts.ips:
                r = tuple(ip["path"])
                if len(r) > len(path) and r[:len(path)] == path:
                    nr = r[:idx] + r[idx + 1:]
                    nip = dict(ip)
                    nip["path"] = nr
                    new_ips.append(nip)
                else:
                    new_ips.append(ip)
            self._validate_path_set([tuple(ip["path"]) for ip in new_ips])
            remove_index = len(path)  # index in canonical full path parts (top included)
            prefix = (top,) + path
            def rewrite_parts(parts):
                p = tuple(parts)
                if len(p) > len(prefix) and p[:len(prefix)] == prefix:
                    return p[:remove_index] + p[remove_index + 1:]
                return None
            new_conns = []
            for lhs, rhs in stmts.connections:
                new_conns.append((self._rewrite_expr_prefix(lhs, rewrite_parts),
                                  self._rewrite_expr_prefix(rhs, rewrite_parts)))
            stmts.ips = new_ips
            stmts.connections = new_conns
            backup, changed = self._apply_statements(stmts)
            return {"ok": True, "unwrapped": f"{top}.{'.'.join(path)}",
                    "backup": backup, "changed_files": changed,
                    "message": f"已展开层级 {'.'.join(path)}"}

    def delete_instances(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.disk_changed():
                raise SaveConflictError("项目文件已在磁盘上被修改；请先重新加载")
            top = self._active_top
            raw_paths = data.get("paths")
            if raw_paths is None and data.get("path"):
                raw_paths = [data.get("path")]
            if not isinstance(raw_paths, list) or not raw_paths:
                raise UIError("请选择要删除的实例/子树")
            paths = [self._parse_rel_path(p, allow_empty=False) for p in raw_paths]
            stmts = canonical.statements_from_project(self.project, top)
            rels = [tuple(ip["path"]) for ip in stmts.ips]
            def matches(r):
                return any(len(r) >= len(p) and r[:len(p)] == p for p in paths)
            removed = [r for r in rels if matches(r)]
            if not removed:
                raise UIError("找不到要删除的实例路径")
            new_ips = [ip for ip in stmts.ips if not matches(tuple(ip["path"]))]
            def in_removed_ref(parts):
                p = tuple(parts)
                if len(p) >= 3 and p[0] == top:
                    rel = p[1:-1]
                    return matches(rel)
                return False
            new_conns = []
            for lhs, rhs in stmts.connections:
                refs = [r for r in E.collect_refs(lhs) + E.collect_refs(rhs) if isinstance(r, E.PathRef)]
                if any(in_removed_ref(r.parts) for r in refs):
                    continue
                new_conns.append((lhs, rhs))
            stmts.ips = new_ips
            stmts.connections = new_conns
            if not new_ips:
                # deleting the whole top: remove all its statements too
                stmts.ports = {}
                stmts.wires = {}
                still_other_tops = [t for t in self.project.tops if t != top]
                if not still_other_tops:
                    raise UIError("不能删除项目中的最后一个顶层")
                next_top = still_other_tops[0]
            else:
                next_top = top
            backup, changed = self._apply_statements(stmts, active_top_after=next_top)
            return {"ok": True, "deleted": [f"{top}.{'.'.join(p)}" for p in paths],
                    "active_top": self._active_top, "backup": backup, "changed_files": changed,
                    "message": "已删除所选实例/子树"}

    def hierarchy_op(self, data: dict[str, Any]) -> dict[str, Any]:
        op = str(data.get("op") or "").strip()
        if op == "encapsulate":
            return self.encapsulate(data)
        if op == "unwrap":
            return self.unwrap(data)
        if op in ("delete", "delete-instances", "delete_subtree"):
            return self.delete_instances(data)
        raise UIError(f"未知层级操作: {op}")


def make_session(path: str | Path) -> ProjectSession:
    return ProjectSession(path)
