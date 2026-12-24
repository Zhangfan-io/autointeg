# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Editable UI draft extraction, sanitization and direct ConfigModel build.

The workbench exposes a compact flat-style projection of the active top:
top-level ports, top-level wires and connection rows (``top.sig`` /
instance-relative paths).  Drafts are sanitized and compiled directly into the
internal in-memory ``ConfigModel`` used by the existing elaborator - never via
a separate on-disk cfg grammar.  Authoritative source remains path-based
``design/*.cfg`` fragments.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from ..diagnostics import Diagnostic, DiagSink, SourceLoc, Span
from ..frontends.config_lexer import ConfigLexError, tokenize
from ..frontends.config_parser import ConfigParseError, ConfigParser
from ..ir import expr as E
from ..ir.config_model import ConfigModel, ConnectionStmt, NetDecl, TopPort
from ..source import LineMap

DRAFT_TOP_PORT_DEFAULTS = {"direction": "input", "range": "", "net_type": "wire"}
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_VALID_DIRECTIONS = ("input", "output", "inout")
_VALID_NET_TYPES = ("wire", "logic")


def _clean_scalar(v: Any) -> str:
    """Single-line scalar text for cfg fields (no CR/LF/tab/semicolon injection)."""
    if v is None:
        return ""
    s = str(v).replace("\r", " ").replace("\n", " ").replace("\t", " ").replace(";", " ")
    return s.strip()


def _clean_expr_text(v: Any) -> str:
    # Preserve internal spacing (readable expressions) but keep the row on one
    # line and prevent statement-separator injection.
    if v is None:
        return ""
    s = str(v).replace("\r", " ").replace("\n", " ").replace("\t", " ").replace(";", " ")
    return s.strip()


def _render_expr_clean(e: E.Expr) -> str:
    """Render an expression with scope-relative root markers cleared."""
    def clear_root(node: E.Expr) -> E.Expr:
        if isinstance(node, E.PathRef) and node.root_abs:
            return E.PathRef(parts=node.parts, root_abs=False, span=node.span)
        return node
    return E.render_expr(E.transform(e, clear_root))


def _range_str(rng: Optional[tuple[E.Expr, E.Expr]]) -> str:
    if rng is None:
        return ""
    return f"{E.render_expr(rng[0])}:{E.render_expr(rng[1])}"


def extract_draft(cfg: ConfigModel) -> dict[str, Any]:
    """Build the initial editable draft from a parsed ConfigModel."""
    top_ports = [
        {
            "id": f"t{i}",
            "name": p.name,
            "direction": p.direction,
            "range": _range_str(p.range_expr),
            "net_type": p.net_type or "wire",
        }
        for i, p in enumerate(cfg.top_ports)
    ]
    wires = [
        {"id": f"w{i}", "name": w.name, "range": _range_str(w.range_expr)}
        for i, w in enumerate(cfg.net_decls)
    ]
    connections = [
        {"id": f"c{i}", "lhs": _render_expr_clean(st.lhs), "rhs": _render_expr_clean(st.rhs)}
        for i, st in enumerate(cfg.connections)
    ]
    return {
        "naming": getattr(cfg, "naming", "full") or "full",
        "top_ports": top_ports,
        "wires": wires,
        "connections": connections,
    }


def _assign_ids(items: Any, prefix: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not isinstance(items, list):
        return out
    for i, raw in enumerate(items):
        item = dict(raw) if isinstance(raw, dict) else {}
        rid = _clean_scalar(item.get("id"))
        if not rid or rid in seen:
            rid = f"{prefix}{i}"
            while rid in seen:
                rid += "_"
        seen.add(rid)
        item["id"] = rid
        out.append(item)
    return out


def sanitize_draft(raw: Any) -> dict[str, Any]:
    """Normalize incoming JSON draft to the editable schema with unique row ids."""
    raw = raw if isinstance(raw, dict) else {}
    naming = _clean_scalar(raw.get("naming")) or "full"
    top_ports: list[dict[str, Any]] = []
    for item in _assign_ids(raw.get("top_ports"), "t"):
        top_ports.append({
            "id": item["id"],
            "name": _clean_scalar(item.get("name")),
            "direction": _clean_scalar(item.get("direction")) or DRAFT_TOP_PORT_DEFAULTS["direction"],
            "range": _clean_scalar(item.get("range")),
            "net_type": _clean_scalar(item.get("net_type")) or "wire",
        })
    wires: list[dict[str, Any]] = []
    for item in _assign_ids(raw.get("wires"), "w"):
        wires.append({
            "id": item["id"],
            "name": _clean_scalar(item.get("name")),
            "range": _clean_scalar(item.get("range")),
        })
    connections: list[dict[str, Any]] = []
    for item in _assign_ids(raw.get("connections"), "c"):
        connections.append({
            "id": item["id"],
            "lhs": _clean_expr_text(item.get("lhs")),
            "rhs": _clean_expr_text(item.get("rhs")),
        })
    return {"naming": naming, "top_ports": top_ports, "wires": wires, "connections": connections}


def draft_changes(base: dict[str, Any], cur: dict[str, Any]) -> dict[str, Any]:
    rows: list[str] = []
    count = 0
    naming_changed = str(base.get("naming") or "full") != str(cur.get("naming") or "full")
    if naming_changed:
        count += 1

    def collection(saved_rows: list[dict[str, Any]], current_rows: list[dict[str, Any]],
                   fields: tuple[str, ...]) -> None:
        nonlocal count
        saved = {str(r.get("id")): r for r in saved_rows}
        seen: set[str] = set()
        for row in current_rows:
            rid = str(row.get("id"))
            seen.add(rid)
            old = saved.get(rid)
            if old is None or any(str(old.get(f) or "") != str(row.get(f) or "") for f in fields):
                rows.append(rid)
                count += 1
        for rid in saved:
            if rid not in seen:
                count += 1

    collection(base.get("connections") or [], cur.get("connections") or [], ("lhs", "rhs"))
    collection(base.get("top_ports") or [], cur.get("top_ports") or [],
               ("name", "direction", "range", "net_type"))
    collection(base.get("wires") or [], cur.get("wires") or [], ("name", "range"))
    return {"rows": rows, "naming": naming_changed, "count": count}


# ---------------------------------------------------------------------------
# Direct draft -> in-memory ConfigModel compilation
# ---------------------------------------------------------------------------

def _row_span(file_label: str, line: int) -> Span:
    loc = SourceLoc(file_label, line, 1)
    return Span(loc, loc)


def _respan_expr(expr: E.Expr, span: Span) -> E.Expr:
    for node in E.walk(expr):
        node.span = span
    return expr


def _respan_diag(diag: Diagnostic, span: Span) -> Diagnostic:
    if diag.span is None:
        return diag
    col = max(1, diag.span.start.col)
    start = SourceLoc(span.start.file, span.start.line, col)
    return Diagnostic(diag.severity, diag.code, diag.message, Span(start, start), list(diag.related))


def _make_expr_parser(text: str, lines: LineMap, base_cfg: ConfigModel,
                      root_dir: Path, sink: DiagSink) -> ConfigParser:
    """Create an expression-only parser without repeated path resolution."""
    parser = object.__new__(ConfigParser)
    parser.tokens = tokenize(text, lines)
    parser.lines = lines
    parser.i = 0
    parser.file_dir = root_dir
    parser.file_path = root_dir / "draft.cfg"
    parser.model = base_cfg
    parser.root_dir = root_dir
    parser.sink = sink
    parser.is_main = True
    parser.scope = []
    parser.include_stack = ()
    parser.text = text
    return parser


def _parse_expr_field(text: str, *, file_label: str, root_dir: Path, base_cfg: ConfigModel,
                      span: Span, sink: DiagSink) -> Optional[E.Expr]:
    if not text.strip():
        sink.error("E_CFG_SYNTAX", "expected expression, got end of file", span)
        return None
    psink = DiagSink()
    lines = LineMap(text, file_label)
    try:
        parser = _make_expr_parser(text, lines, base_cfg, root_dir, psink)
        if not parser.tokens or len(parser.tokens) == 1:
            sink.error("E_CFG_SYNTAX", "empty expression", span)
            return None
        expr = parser.parse_expr(0)
        if parser.cur.kind != "EOF":
            sink.error("E_CFG_SYNTAX",
                       f"unexpected token {parser.describe(parser.cur)} in expression", span)
            return None
        return _respan_expr(expr, span)
    except ConfigParseError as exc:
        sink.items.append(_respan_diag(exc.diag, span))
        return None
    except ConfigLexError as exc:
        sink.items.append(_respan_diag(exc.diag, span))
        return None
    except AssertionError:
        if not psink.items:
            sink.error("E_CFG_SYNTAX", "invalid expression", span)
        else:
            sink.items.extend(_respan_diag(d, span) for d in psink.items)
        return None


def _parse_range_field(text: str, *, file_label: str, root_dir: Path, base_cfg: ConfigModel,
                       span: Span, sink: DiagSink) -> Optional[tuple[E.Expr, E.Expr]]:
    if not text.strip():
        return None
    wrapped = f"[{text}]"
    lines = LineMap(wrapped, file_label)
    psink = DiagSink()
    try:
        parser = _make_expr_parser(wrapped, lines, base_cfg, root_dir, psink)
        if not parser.tokens or len(parser.tokens) == 1:
            return None
        parser.expect("[")
        msb = parser.parse_expr(0)
        parser.expect(":")
        lsb = parser.parse_expr(0)
        parser.expect("]")
        if parser.cur.kind != "EOF":
            sink.error("E_CFG_SYNTAX",
                       f"unexpected token {parser.describe(parser.cur)} in range", span)
            return None
        return _respan_expr(msb, span), _respan_expr(lsb, span)
    except (ConfigLexError, ConfigParseError) as exc:
        sink.items.append(_respan_diag(exc.diag, span))
        return None
    except AssertionError:
        if psink.items:
            sink.items.extend(_respan_diag(d, span) for d in psink.items)
        else:
            sink.error("E_CFG_SYNTAX", "invalid range", span)
        return None


def build_flat_config_from_draft(base_cfg: ConfigModel, draft: dict[str, Any], *,
                                 file_label: str, root_dir: Path) -> tuple[ConfigModel, list[Diagnostic],
                                                                          dict[str, ConnectionStmt],
                                                                          dict[int, dict[str, str]]]:
    """Compile a sanitized UI draft directly into an in-memory ConfigModel.

    Returns (cfg, diagnostics, mapped connection rows, line->row-target map).
    Every row gets a unique synthetic line in ``file_label`` so parser/elaborator
    diagnostics map back to exact UI rows without serializing/reparsing text.
    """
    cfg = ConfigModel(
        project=base_cfg.project,
        naming=str(draft.get("naming") or "full"),
        config_path=file_label,
        root_dir=str(root_dir),
        top_instance=base_cfg.top_instance,
        top_module=base_cfg.top_module,
        hierarchy=base_cfg.hierarchy,
    )
    sink = DiagSink()
    line_map: dict[int, dict[str, str]] = {}
    mapped: dict[str, ConnectionStmt] = {}
    line_no = 0

    # naming policy
    if cfg.naming not in ("full", "shortest"):
        line_no += 1
        span = _row_span(file_label, line_no)
        line_map[line_no] = {"kind": "naming", "id": "naming"}
        sink.error("E_CFG_SYNTAX",
                   f"invalid naming policy {cfg.naming!r} (expected 'full' or 'shortest')", span)
        cfg.naming = "full"

    for row in draft.get("top_ports", []):
        line_no += 1
        span = _row_span(file_label, line_no)
        line_map[line_no] = {"kind": "top_port", "id": row["id"]}
        name = row["name"]
        direction = row["direction"]
        net_type = row.get("net_type") or "wire"
        if not _IDENT_RE.match(name):
            sink.error("E_CFG_SYNTAX", f"expected IDENT, got {name!r}", span)
            continue
        if direction not in _VALID_DIRECTIONS:
            sink.error("E_CFG_SYNTAX", f"expected port direction, got {direction!r}", span)
            continue
        if net_type == "reg":
            sink.error("E_CFG_UNSUPPORTED", "top port 'reg' is not supported; use wire or omit", span)
            continue
        if net_type not in _VALID_NET_TYPES:
            sink.error("E_CFG_SYNTAX", f"invalid top port net type {net_type!r}", span)
            continue
        rng = _parse_range_field(row.get("range") or "", file_label=file_label, root_dir=root_dir,
                                 base_cfg=base_cfg, span=span, sink=sink)
        cfg.top_ports.append(TopPort(name, direction, rng, net_type, span))

    for row in draft.get("wires", []):
        line_no += 1
        span = _row_span(file_label, line_no)
        line_map[line_no] = {"kind": "wire", "id": row["id"]}
        name = row["name"]
        if not _IDENT_RE.match(name):
            sink.error("E_CFG_SYNTAX", f"expected IDENT, got {name!r}", span)
            continue
        rng = _parse_range_field(row.get("range") or "", file_label=file_label, root_dir=root_dir,
                                 base_cfg=base_cfg, span=span, sink=sink)
        cfg.net_decls.append(NetDecl(name, rng, "wire", span))

    for row in draft.get("connections", []):
        line_no += 1
        span = _row_span(file_label, line_no)
        line_map[line_no] = {"kind": "connection", "id": row["id"]}
        lhs = _parse_expr_field(row.get("lhs") or "", file_label=file_label, root_dir=root_dir,
                                base_cfg=base_cfg, span=span, sink=sink)
        if lhs is None:
            continue
        if not ConfigParser._is_lvalue_shape(lhs):
            sink.error("E_CFG_SYNTAX",
                       "left-hand side of a connection must be an endpoint path with optional constant select",
                       span)
            continue
        rhs = _parse_expr_field(row.get("rhs") or "", file_label=file_label, root_dir=root_dir,
                                base_cfg=base_cfg, span=span, sink=sink)
        if rhs is None:
            continue
        stmt = ConnectionStmt(lhs=lhs, rhs=rhs, lhs_raw=E.render_expr(lhs).strip(),
                              rhs_raw=E.render_expr(rhs), scope=(), span=span)
        cfg.connections.append(stmt)
        mapped[row["id"]] = stmt

    return cfg, list(sink.items), mapped, line_map
