# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Serialization helpers for workbench payloads (hierarchy, endpoints, row metadata)."""
from __future__ import annotations

from typing import Any, Optional

from ..ir import expr as E
from ..ir.config_model import ConfigModel

def _unwrap(e: E.Expr) -> E.Expr:
    while isinstance(e, E.Paren):
        e = e.expr
    return e

def _base_path_text(e: E.Expr) -> Optional[str]:
    e = _unwrap(e)
    while isinstance(e, (E.Index, E.Slice, E.PartSelect)):
        e = _unwrap(e.expr)
    if isinstance(e, E.PathRef):
        return ".".join(e.parts)
    return None

def _lhs_suffix_text(e: E.Expr) -> str:
    parts: list[str] = []
    cur = _unwrap(e)
    while isinstance(cur, (E.Index, E.Slice, E.PartSelect)):
        if isinstance(cur, E.Index):
            parts.append(f"[{E.render_expr(cur.index)}]")
        elif isinstance(cur, E.Slice):
            parts.append(f"[{E.render_expr(cur.msb)}:{E.render_expr(cur.lsb)}]")
        else:
            parts.append(f"[{E.render_expr(cur.base)} {cur.op} {E.render_expr(cur.width_expr)}]")
        cur = _unwrap(cur.expr)
    parts.reverse()
    return "".join(parts)

def _target_width(e: E.Expr, ref_widths: dict[str, int]) -> Optional[int]:
    e = _unwrap(e)
    if isinstance(e, E.PathRef):
        return ref_widths.get(".".join(e.parts))
    if isinstance(e, E.Index):
        return 1 if _target_width(e.expr, ref_widths) is not None else None
    if isinstance(e, E.Slice):
        if _target_width(e.expr, ref_widths) is None:
            return None
        try:
            hi = E.eval_const(e.msb, {})
            lo = E.eval_const(e.lsb, {})
        except E.ConstEvalError:
            return None
        return hi - lo + 1 if hi >= lo else None
    if isinstance(e, E.PartSelect):
        if _target_width(e.expr, ref_widths) is None:
            return None
        try:
            w = E.eval_const(e.width_expr, {})
        except E.ConstEvalError:
            return None
        return w if w > 0 else None
    return None

def port_bits(endpoints: list[dict[str, Any]]) -> int:
    return sum(int(e["width"]) for e in endpoints if e.get("kind") != "wire")

def hierarchy_payload(cfg: ConfigModel, elab: Any) -> dict[str, Any]:
    def child_nodes(items: Any, parent_path: tuple[str, ...]) -> list[dict[str, Any]]:
        out = []
        for item in items:
            path = parent_path + (item.instance_name,)
            full = ".".join(path)
            is_leaf = not item.children
            node = elab.nodes_by_path.get(path) if elab is not None else None
            params = []
            for k, v in item.params.items():
                evaluated = None
                if node is not None and k in node.params_override:
                    evaluated = node.params_override[k]
                params.append({"name": k, "expr": E.render_expr(v), "value": evaluated})
            out.append({
                "path": full, "name": item.instance_name, "module": item.module_name,
                "is_leaf": is_leaf, "params": params, "children": child_nodes(item.children, path),
            })
        return out

    return {
        "path": "", "name": cfg.top_instance or "top", "module": cfg.top_module or "top",
        "is_leaf": False, "params": [], "children": child_nodes(cfg.hierarchy, ()),
    }

def build_endpoints(cfg: ConfigModel, elab: Any) -> list[dict[str, Any]]:
    endpoints: list[dict[str, Any]] = []
    top_node = elab.root_node if elab is not None else None
    top_ports_info = top_node.ports if top_node is not None else {}
    for p in cfg.top_ports:
        info = top_ports_info.get(p.name)
        if info:
            direction = info.get("direction", p.direction)
            width, msb, lsb = int(info.get("width", 1)), int(info.get("msb", 0)), int(info.get("lsb", 0))
        else:
            direction, width, msb, lsb = p.direction, 1, 0, 0
            if p.range_expr is not None:
                try:
                    hi = E.eval_const(p.range_expr[0], {})
                    lo = E.eval_const(p.range_expr[1], {})
                    msb, lsb, width = hi, lo, abs(hi - lo) + 1
                except Exception:
                    pass
        endpoints.append({
            "kind": "top", "ref": f"top.{p.name}", "path": "", "port": p.name, "module": "",
            "name": p.name, "direction": direction, "width": width, "msb": msb, "lsb": lsb,
            "source_ok": direction in ("input", "inout"), "sink_ok": direction in ("output", "inout"),
            "group": "顶层端口",
        })
    if elab is not None:
        for path, node in sorted(elab.nodes_by_path.items(), key=lambda kv: (kv[0])):
            if path == () or not node.is_leaf:
                continue
            path_s = ".".join(path)
            for pname, info in node.ports.items():
                direction = str(info.get("direction", "unknown"))
                endpoints.append({
                    "kind": "leaf", "ref": f"{path_s}.{pname}", "path": path_s, "port": pname,
                    "module": node.module_name, "name": pname, "direction": direction,
                    "width": int(info.get("width", 1)), "msb": int(info.get("msb", 0)),
                    "lsb": int(info.get("lsb", 0)),
                    "source_ok": direction in ("output", "inout"), "sink_ok": direction in ("input", "inout"),
                    "group": "IP 模块端口",
                })
    for w in cfg.net_decls:
        width, msb, lsb = 1, 0, 0
        if w.range_expr is not None:
            try:
                hi = E.eval_const(w.range_expr[0], {})
                lo = E.eval_const(w.range_expr[1], {})
                msb, lsb, width = hi, lo, abs(hi - lo) + 1
            except Exception:
                pass
        endpoints.append({
            "kind": "wire", "ref": w.name, "path": "", "port": w.name, "module": "",
            "name": w.name, "direction": "wire", "width": width, "msb": msb, "lsb": lsb,
            "source_ok": True, "sink_ok": True, "group": "线网",
        })
    return endpoints

def build_row_meta(draft: dict[str, Any], mapped: dict[str, Any],
                    endpoints: list[dict[str, Any]]) -> dict[str, Any]:
    ref_widths = {ep["ref"]: int(ep["width"]) for ep in endpoints}
    meta: dict[str, Any] = {}
    for row in draft["connections"]:
        stmt = mapped.get(row["id"])
        if stmt is None:
            continue
        rhs_refs: list[str] = []
        for r in E.collect_refs(stmt.rhs):
            if isinstance(r, E.PathRef):
                txt = ".".join(r.parts)
                if txt not in rhs_refs:
                    rhs_refs.append(txt)
        meta[row["id"]] = {
            "kind": "connection", "lhs_ref": _base_path_text(stmt.lhs),
            "lhs_suffix": _lhs_suffix_text(stmt.lhs),
            "lhs_width": _target_width(stmt.lhs, ref_widths), "rhs_refs": rhs_refs,
        }
    return meta

def build_source_loads(draft: dict[str, Any], mapped: dict[str, Any], cfg: ConfigModel) -> dict[str, list[list[str]]]:
    order_index = {row["id"]: i for i, row in enumerate(draft["connections"])}
    wire_names = {w.name for w in cfg.net_decls}
    direct: dict[str, list[tuple[int, str, str, str]]] = {}
    for row in draft["connections"]:
        stmt = mapped.get(row["id"])
        if stmt is None:
            continue
        lhs_base = _base_path_text(stmt.lhs)
        if not lhs_base:
            continue
        lhs_suffix = _lhs_suffix_text(stmt.lhs)
        src_refs: list[str] = []
        for r in E.collect_refs(stmt.rhs):
            if isinstance(r, E.PathRef):
                ref = ".".join(r.parts)
                if ref not in src_refs:
                    src_refs.append(ref)
        entry = (order_index.get(row["id"], 0), row["id"], lhs_base, lhs_suffix)
        for sref in src_refs:
            direct.setdefault(sref, []).append(entry)

    def resolve(src_ref: str) -> list[list[str]]:
        out: list[list[str]] = []
        seen: set[tuple[str, str, str]] = set()
        visited: set[str] = set()

        def walk(ref: str) -> None:
            if ref in visited:
                return
            visited.add(ref)
            for _idx, rid, target, suffix in sorted(direct.get(ref, []), key=lambda x: x[0]):
                if target in wire_names and direct.get(target):
                    walk(target)
                else:
                    key = (rid, target, suffix)
                    if key not in seen:
                        seen.add(key)
                        out.append([rid, target, suffix])

        walk(src_ref)
        return out

    return {sref: resolve(sref) for sref in sorted(direct)}
