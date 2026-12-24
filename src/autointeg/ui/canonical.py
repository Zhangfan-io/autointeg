# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Canonical path-cfg rendering and flat-owner file write-back.

The canonical form keeps one ``ip ... { ... }`` block per instance, strips the
hierarchy prefix from connect LHS, keeps top-rooted RHS expressions, adds
input/inout direction-width comments, and renders inferred output loads as
comments.  Files stay flat under ``design/`` (one cfg per IP module plus
``top.cfg``; multi-top uses ``<top>__`` prefixes).
"""
from __future__ import annotations

import copy
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ..ir import expr as E
from ..project import DesignFragment, ProjectDesign, _base_ref, rel_posix
from .transactions import atomic_write_text


@dataclass
class TopStatements:
    top: str
    naming: str = "full"
    ips: list[dict[str, Any]] = field(default_factory=list)
    # ips: {path: tuple[str,...] relative, module, params: dict[str,E.Expr],
    #       rtl_file: str, ports: {name: {direction, width, msb, lsb}}}
    ports: dict[str, dict[str, Any]] = field(default_factory=dict)
    # name -> {direction, range_expr}
    wires: dict[str, dict[str, Any]] = field(default_factory=dict)
    connections: list[tuple[E.Expr, E.Expr]] = field(default_factory=list)


def _range_text_from_expr(rng: Optional[tuple[E.Expr, E.Expr]]) -> str:
    if rng is None:
        return ""
    return f" [{E.render_expr(rng[0])}:{E.render_expr(rng[1])}]"


def _render_params(params: dict[str, E.Expr]) -> str:
    if not params:
        return ""
    return " (" + ", ".join(f"{k} = {E.render_expr(v)}" for k, v in params.items()) + ")"


def ports_payload(port_map: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(port_map, dict):
        return out
    for name, info in port_map.items():
        if isinstance(info, dict):
            out[str(name)] = {
                "direction": str(info.get("direction", "")),
                "width": int(info.get("width", 1)),
                "msb": int(info.get("msb", 0)),
                "lsb": int(info.get("lsb", 0)),
            }
        else:
            out[str(name)] = {
                "direction": str(getattr(info, "direction", "")),
                "width": int(getattr(info, "width", 1)),
                "msb": int(getattr(info, "msb", 0)),
                "lsb": int(getattr(info, "lsb", 0)),
            }
    return out


def _port_range_tag(info: Any) -> str:
    if not isinstance(info, dict):
        return ""
    msb = int(info.get("msb", 0))
    lsb = int(info.get("lsb", 0))
    width = int(info.get("width", 1))
    return f" [{msb}:{lsb}]" if width > 1 or msb != lsb else ""


def _ip_owner_rel(lhs: E.Expr, top: str, leaf_set: set[tuple[str, ...]]) -> Optional[tuple[str, ...]]:
    base = _base_ref(lhs)
    if base is None:
        return None
    parts = tuple(base.parts)
    if len(parts) >= 3 and parts[0] == top:
        rel = parts[1:-1]
        if rel in leaf_set:
            return rel
    return None


def _localize_lhs(lhs: E.Expr, ip_full: tuple[str, ...]) -> E.Expr:
    n = len(ip_full)

    def tr(node: E.Expr) -> E.Expr:
        if isinstance(node, E.PathRef):
            parts = tuple(node.parts)
            if len(parts) == n + 1 and parts[:n] == ip_full:
                return E.PathRef(parts=(parts[n],), root_abs=False, span=node.span)
        return node

    return E.transform(lhs, tr)


def _output_load_index(all_conns: list[tuple[E.Expr, E.Expr]]) -> dict[tuple[str, ...], list[str]]:
    index: dict[tuple[str, ...], list[str]] = {}
    for lhs, rhs in all_conns:
        keys: list[tuple[str, ...]] = []
        for r in E.collect_refs(rhs):
            if isinstance(r, E.PathRef):
                key = tuple(r.parts)
                if len(key) >= 3 and key not in keys:
                    keys.append(key)
        if not keys:
            continue
        lhs_text = E.render_expr(lhs)
        for key in keys:
            loads = index.setdefault(key, [])
            if lhs_text not in loads:
                loads.append(lhs_text)
    return index


def _render_ip_block_lines(top: str, ip: dict[str, Any],
                           local_conns: list[tuple[E.Expr, E.Expr]],
                           load_index: dict[tuple[str, ...], list[str]]) -> list[str]:
    full = (top,) + tuple(ip["path"])
    ports = ip.get("ports") or {}
    body: list[str] = []
    for lhs, rhs in local_conns:
        local_lhs = _localize_lhs(lhs, full)
        base = _base_ref(local_lhs)
        pname = base.parts[-1] if base is not None and base.parts else ""
        info = ports.get(pname)
        tag = ""
        if isinstance(info, dict) and info.get("direction"):
            tag = f" // {info['direction']}{_port_range_tag(info)}"
        body.append(f"    connect {E.render_expr(local_lhs)} = {E.render_expr(rhs)};{tag}")
    for pname, info in ports.items():
        if not isinstance(info, dict) or info.get("direction") != "output":
            continue
        rng = _port_range_tag(info)
        loads = load_index.get(full + (pname,), [])
        if loads:
            for load in loads:
                body.append(f"    // output {pname}{rng} -> {load}")
        else:
            body.append(f"    // output {pname}{rng}")
    header = (f"ip {'.'.join(full)} : {ip['module']}{_render_params(ip.get('params') or {})} "
              f'from "{ip["rtl_file"]}"')
    if not body:
        return [header + ";"]
    return [header + " {"] + body + ["}"]


def _render_top_connection_line(lhs: E.Expr, rhs: E.Expr,
                                ports: dict[str, dict[str, Any]],
                                wires: dict[str, dict[str, Any]]) -> str:
    tag = ""
    base = _base_ref(lhs)
    if base is not None and len(base.parts) == 2:
        sig = base.parts[1]
        if sig in ports:
            info = ports[sig] or {}
            d = str(info.get("direction") or "")
            rng = _range_text_from_expr(info.get("range_expr"))
            if d:
                tag = f" // {d}{rng}"
        elif sig in wires:
            info = wires[sig] or {}
            rng = _range_text_from_expr(info.get("range_expr"))
            tag = f" // wire{rng}"
    return f"connect {E.render_expr(lhs)} = {E.render_expr(rhs)};{tag}"


def render_top_statements(stmts: TopStatements,
                          output_connections: Optional[list[tuple[E.Expr, E.Expr]]] = None) -> str:
    top = stmts.top
    leaf_set = {tuple(ip["path"]) for ip in stmts.ips}
    load_index = _output_load_index(output_connections if output_connections is not None else stmts.connections)
    lines: list[str] = [f"// top {top}"]
    if stmts.naming != "full":
        lines.append(f"naming {stmts.naming};")
    for name, p in stmts.ports.items():
        rng = _range_text_from_expr(p.get("range_expr"))
        lines.append(f"port {top}.{name} {p['direction']}{rng};")
    for name, w in stmts.wires.items():
        rng = _range_text_from_expr(w.get("range_expr"))
        lines.append(f"wire {top}.{name}{rng};")
    if stmts.ports or stmts.wires or stmts.naming != "full":
        lines.append("")
    for ip in stmts.ips:
        rel = tuple(ip["path"])
        local = [(lhs, rhs) for lhs, rhs in stmts.connections
                 if _ip_owner_rel(lhs, top, leaf_set) == rel]
        lines.extend(_render_ip_block_lines(top, ip, local, load_index))
        lines.append("")
    for lhs, rhs in stmts.connections:
        if _ip_owner_rel(lhs, top, leaf_set) is None:
            lines.append(_render_top_connection_line(lhs, rhs, stmts.ports, stmts.wires))
    return "\n".join(lines).rstrip() + "\n"


def statements_from_project(project: ProjectDesign, top: str) -> TopStatements:
    st = TopStatements(top=top, naming=project.naming)
    for ip in project.ips:
        if ip.top != top:
            continue
        st.ips.append({
            "path": ip.rel_path, "module": ip.module, "params": dict(ip.params),
            "rtl_file": ip.rtl_file_str, "ports": ports_payload(ip.ports),
        })
    for name, p in project.top_ports_decl.get(top, {}).items():
        st.ports[name] = {"direction": p.direction, "range_expr": p.range_expr}
    for name, w in project.top_wires_decl.get(top, {}).items():
        st.wires[name] = {"range_expr": w.range_expr}
    for conn in project.top_connections.get(top, []):
        st.connections.append((copy.deepcopy(conn.lhs), copy.deepcopy(conn.rhs)))
    return st


def canonicalize_flat_expr(expr: E.Expr, top: str) -> E.Expr:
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


def statements_from_draft(project: ProjectDesign, top: str, cfg: Any,
                          draft: dict[str, Any]) -> TopStatements:
    stmts = TopStatements(top=top, naming=str(draft.get("naming") or "full"))
    for ip in project.ips:
        if ip.top != top:
            continue
        stmts.ips.append({"path": ip.rel_path, "module": ip.module,
                          "params": dict(ip.params), "rtl_file": ip.rtl_file_str,
                          "ports": ports_payload(ip.ports)})
    parsed_ports = {p.name: p for p in cfg.top_ports}
    for p in draft.get("top_ports", []):
        pp = parsed_ports.get(p["name"])
        stmts.ports[p["name"]] = {
            "direction": p["direction"],
            "range_expr": pp.range_expr if pp is not None else None,
        }
    parsed_wires = {w.name: w for w in cfg.net_decls}
    for w in draft.get("wires", []):
        pw = parsed_wires.get(w["name"])
        stmts.wires[w["name"]] = {"range_expr": pw.range_expr if pw is not None else None}
    for stmt in cfg.connections:
        lhs = canonicalize_flat_expr(stmt.lhs, top)
        rhs = canonicalize_flat_expr(stmt.rhs, top)
        stmts.connections.append((lhs, rhs))
    return stmts


def _fragment_other_top_statement(fragment: DesignFragment, item: Any, kind: str,
                                  active_top: str) -> Optional[str]:
    if kind == "ip":
        return item.path[0] if item.path else None
    if kind in ("port", "wire"):
        return item.path[0] if item.path else None
    if kind == "connect":
        for r in E.collect_refs(item.lhs) + E.collect_refs(item.rhs):
            if isinstance(r, E.PathRef) and r.parts:
                return r.parts[0]
        return None
    return None


def render_non_top_fragment(fragment: DesignFragment, active_top: str,
                            project: ProjectDesign) -> tuple[str, bool]:
    """Render non-active-top statements in a shared fragment canonically.

    Shared multi-top fragments are rare but supported.  Statements belonging to
    other tops keep the same block/local-LHS/output-comment format instead of
    degrading to flat connection lines.
    """
    other_tops: list[str] = []
    for item in fragment.ips:
        top = _fragment_other_top_statement(fragment, item, "ip", active_top)
        if top and top != active_top and top not in other_tops:
            other_tops.append(top)
    for item in fragment.ports + fragment.wires:
        top = _fragment_other_top_statement(fragment, item, "port", active_top)
        if top and top != active_top and top not in other_tops:
            other_tops.append(top)
    for item in fragment.connections:
        top = _fragment_other_top_statement(fragment, item, "connect", active_top)
        if top and top != active_top and top not in other_tops:
            other_tops.append(top)
    if not other_tops:
        return "", False

    ip_by_full = {ip.full_path: ip for ip in project.ips}
    rendered: list[str] = []
    for top in sorted(other_tops):
        st = TopStatements(top=top, naming="full")
        for item in fragment.ips:
            if not item.path or item.path[0] != top:
                continue
            full = (top,) + tuple(item.path[1:])
            ip = ip_by_full.get(full)
            if ip is None:
                st.ips.append({"path": full[1:], "module": item.module,
                               "params": dict(item.params), "rtl_file": item.rtl_file, "ports": {}})
            else:
                st.ips.append({"path": ip.rel_path, "module": ip.module,
                               "params": dict(ip.params), "rtl_file": ip.rtl_file_str,
                               "ports": ports_payload(ip.ports)})
        for item in fragment.ports:
            if item.path and item.path[0] == top and len(item.path) == 2:
                name = item.path[1]
                if name not in st.ports:
                    st.ports[name] = {"direction": item.direction, "range_expr": item.range_expr}
        for item in fragment.wires:
            if item.path and item.path[0] == top and len(item.path) == 2:
                name = item.path[1]
                if name not in st.wires:
                    st.wires[name] = {"range_expr": item.range_expr}
        for item in fragment.connections:
            if _fragment_other_top_statement(fragment, item, "connect", active_top) == top:
                st.connections.append((copy.deepcopy(item.lhs), copy.deepcopy(item.rhs)))
        full_conns = [(c.lhs, c.rhs) for c in project.top_connections.get(top, [])]
        text = render_top_statements(st, output_connections=full_conns)
        # naming directive is global and emitted by the active-top owner section
        text = text.replace(f"naming {project.naming};\n", "") if project.naming != "full" else text
        rendered.append(text.rstrip())
    return "\n\n".join(rendered) + "\n", True


def existing_owner_files(project: ProjectDesign, top: str) -> dict[str, str]:
    result: dict[str, str] = {}
    leaf_modules = {ip.rel_path: ip.module for ip in project.ips if ip.top == top}
    for frag in project.fragments:
        for st in frag.ips:
            if st.path and st.path[0] == top:
                result.setdefault(st.module, frag.rel)
        for st in frag.ports:
            if st.path and st.path[0] == top:
                result.setdefault("top", frag.rel)
        for st in frag.wires:
            if st.path and st.path[0] == top:
                result.setdefault("top", frag.rel)
        if frag.naming != "full":
            result.setdefault("top", frag.rel)
    for frag in project.fragments:
        for st in frag.connections:
            refs = [r for r in E.collect_refs(st.lhs) + E.collect_refs(st.rhs) if isinstance(r, E.PathRef)]
            roots = [r.parts[0] for r in refs if r.parts]
            if not roots or any(x != top for x in roots):
                continue
            rel = _ip_owner_rel(st.lhs, top, set(leaf_modules))
            owner = leaf_modules.get(rel, "top") if rel is not None else "top"
            result.setdefault(owner, frag.rel)
    return result


def default_owner_rel(project: ProjectDesign, top: str, key: str, used_names: set[str]) -> str:
    single = len(project.tops) <= 1
    if key == "top":
        name = "top" if single else f"{top}__top"
        return f"design/{name}.cfg"
    safe = re.sub(r"[^A-Za-z0-9_$.-]", "_", key) or "ip"
    if not single:
        safe = f"{top}__{safe}"
    base = safe
    k = 2
    name = base
    while name.casefold() in used_names:
        name = f"{base}_{k}"
        k += 1
    used_names.add(name.casefold())
    return f"design/{name}.cfg"


def _group_by_owner(stmts: TopStatements) -> dict[str, TopStatements]:
    """Group active-top statements into flat per-IP-module cfg buckets + top bucket."""
    groups: dict[str, TopStatements] = {}
    leaf_modules = {tuple(ip["path"]): str(ip["module"]) for ip in stmts.ips}
    leaf_set = set(leaf_modules)

    def group(key: str) -> TopStatements:
        g = groups.get(key)
        if g is None:
            g = TopStatements(top=stmts.top, naming=stmts.naming if key == "top" else "full")
            groups[key] = g
        return g

    if stmts.naming != "full" or stmts.ports or stmts.wires:
        g0 = group("top")
        g0.ports = dict(stmts.ports)
        g0.wires = dict(stmts.wires)
    for ip in stmts.ips:
        group(str(ip["module"])).ips.append(ip)
    for lhs, rhs in stmts.connections:
        rel = _ip_owner_rel(lhs, stmts.top, leaf_set)
        owner = leaf_modules.get(rel, "top") if rel is not None else "top"
        group(owner).connections.append((lhs, rhs))
    return groups


def _render_owner_section(top: str, key: str, g: TopStatements,
                          all_conns: list[tuple[E.Expr, E.Expr]],
                          load_index: Optional[dict[tuple[str, ...], list[str]]] = None) -> str:
    if load_index is None:
        load_index = _output_load_index(all_conns)
    if key == "top":
        lines = [f"// top {top}"]
        if g.naming != "full":
            lines.append(f"naming {g.naming};")
        for name, p in g.ports.items():
            rng = _range_text_from_expr(p.get("range_expr"))
            lines.append(f"port {top}.{name} {p['direction']}{rng};")
        for name, w in g.wires.items():
            rng = _range_text_from_expr(w.get("range_expr"))
            lines.append(f"wire {top}.{name}{rng};")
        if g.ports or g.wires or g.naming != "full":
            lines.append("")
        leaf_set = {tuple(ip["path"]) for ip in g.ips}
        for lhs, rhs in g.connections:
            if _ip_owner_rel(lhs, top, leaf_set) is None:
                lines.append(_render_top_connection_line(lhs, rhs, g.ports, g.wires))
        return "\n".join(lines).rstrip() + "\n"
    lines = [f"// IP module {key}"]
    leaf_set = {tuple(ip["path"]) for ip in g.ips}
    for ip in g.ips:
        rel = tuple(ip["path"])
        local = [(lhs, rhs) for lhs, rhs in all_conns
                 if _ip_owner_rel(lhs, top, leaf_set) == rel]
        lines.extend(_render_ip_block_lines(top, ip, local, load_index))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_active_top(project: ProjectDesign, root_dir: Path, top: str,
                     stmts: TopStatements, *, backup: bool = True) -> tuple[Optional[str], list[str]]:
    """Write active-top statements back into flat distributed cfg fragments."""
    existing = existing_owner_files(project, top)
    active_files: list[str] = []
    for frag in project.fragments:
        has_active = frag.naming != "full"
        for item in frag.ips:
            if item.path and item.path[0] == top:
                has_active = True
        for item in frag.ports:
            if item.path and item.path[0] == top:
                has_active = True
        for item in frag.wires:
            if item.path and item.path[0] == top:
                has_active = True
        for item in frag.connections:
            refs = [r for r in E.collect_refs(item.lhs) + E.collect_refs(item.rhs)
                    if isinstance(r, E.PathRef)]
            if any(r.parts and r.parts[0] == top for r in refs):
                has_active = True
        if has_active:
            active_files.append(frag.rel)
    groups = _group_by_owner(stmts)
    used_names = {Path(r).stem.casefold() for r in active_files}
    target_by_owner: dict[str, str] = {}
    for key in groups:
        rel = existing.get(key)
        if rel is None and len(active_files) == 1 and len(groups) == 1:
            rel = active_files[0]
        if rel is None and len(active_files) == 1 and len(groups) > 1:
            rel = active_files[0]
        if rel is None:
            rel = default_owner_rel(project, top, key, used_names)
        target_by_owner[key] = rel
    target_files = set(target_by_owner.values())
    if len(target_files) == 1:
        only_rel = next(iter(target_files))
        active_text_by_file = {only_rel: render_top_statements(stmts)}
    else:
        load_index = _output_load_index(stmts.connections)
        sections_by_file: dict[str, list[str]] = {}
        for key in sorted(groups, key=lambda k: (0 if k == "top" else 1, k)):
            rel = target_by_owner[key]
            sections_by_file.setdefault(rel, []).append(
                _render_owner_section(top, key, groups[key], stmts.connections, load_index))
        active_text_by_file = {rel: "\n".join(secs).rstrip() + "\n"
                               for rel, secs in sections_by_file.items()}
    candidates = sorted(set(active_files) | set(active_text_by_file))
    writes: dict[Path, str] = {}
    deletes: list[Path] = []
    for rel in candidates:
        frag = project.fragment_by_rel.get(rel)
        other_text = ""
        if frag is not None:
            other_text, _has = render_non_top_fragment(frag, top, project)
        if rel in active_text_by_file:
            combined = (other_text.rstrip() + "\n\n" if other_text else "") + active_text_by_file[rel]
            target = root_dir / rel
            if not target.is_file() or target.read_text(encoding="utf-8") != combined:
                writes[target] = combined
        else:
            if other_text:
                target = root_dir / rel
                if not target.is_file() or target.read_text(encoding="utf-8") != other_text.rstrip() + "\n":
                    writes[target] = other_text.rstrip() + "\n"
            elif (root_dir / rel).is_file():
                deletes.append(root_dir / rel)
    writes = {p: txt for p, txt in writes.items()
              if not p.is_file() or p.read_text(encoding="utf-8") != txt}
    backup_rel: Optional[str] = None
    if backup and (writes or deletes):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        bdir = root_dir / ".autointeg" / "backups"
        for p in sorted(set(writes) | set(deletes)):
            if p.is_file():
                rel = rel_posix(p, root_dir)
                bpath = bdir / f"{stamp}-{rel.replace('/', '__')}"
                bpath.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, bpath)
                if backup_rel is None:
                    backup_rel = rel_posix(bpath, root_dir)
    old_bytes: dict[Path, Optional[bytes]] = {}
    for p in list(writes) + deletes:
        old_bytes[p] = p.read_bytes() if p.is_file() else None
    try:
        for p, txt in writes.items():
            atomic_write_text(p, txt)
        for p in deletes:
            if p.is_file():
                p.unlink()
        design_dir = root_dir / "design"
        if design_dir.is_dir():
            for d in sorted([x for x in design_dir.rglob("*") if x.is_dir()],
                            key=lambda x: len(x.parts), reverse=True):
                try:
                    if not any(d.iterdir()):
                        d.rmdir()
                except OSError:
                    pass
    except OSError:
        for p, data in old_bytes.items():
            try:
                if data is None:
                    if p.is_file():
                        p.unlink()
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(data)
            except OSError:
                pass
        raise
    return backup_rel, sorted(rel_posix(p, root_dir) for p in list(writes) + deletes)
