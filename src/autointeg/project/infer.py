# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Top-boundary inference and lowering to the internal flat ConfigModel."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from ..diagnostics import DiagSink, Span
from ..ir import expr as E
from ..ir.config_model import ConnectionStmt, NetDecl, TopPort
from .expr_utils import _base_ref, _expr_width, _selected_width, _unwrap_paren, literal_range
from .types import ResolvedIp

if TYPE_CHECKING:
    from .model import ProjectDesign


@dataclass
class _SigUse:
    roles: set[str] = field(default_factory=set)
    widths: list[tuple[Optional[int], Optional[Span]]] = field(default_factory=list)
    spans: list[Optional[Span]] = field(default_factory=list)

class _TopInference:
    def __init__(self, project: ProjectDesign, top: str, top_ips: dict[tuple[str, ...], ResolvedIp],
                 sink: DiagSink) -> None:
        self.p = project
        self.top = top
        self.top_ips = top_ips
        self.sink = sink
        self.explicit_ports = project.top_ports_decl.get(top, {})
        self.explicit_wires = project.top_wires_decl.get(top, {})
        self.uses: "OrderedDict[str, _SigUse]" = OrderedDict()
        self.top_ports: list[TopPort] = []
        self.net_decls: list[NetDecl] = []
        self._ip_child_names = {rel[0] for rel in top_ips if len(rel) >= 1}
        self._signals: dict[str, tuple[str, int]] = {}  # name -> (kind port|wire, width)

    # ---- path classification ----
    def _classify(self, pr: E.PathRef) -> Optional[tuple]:
        parts = pr.parts
        if not parts or parts[0] != self.top:
            self.sink.error("E_UNKNOWN_PATH", f"reference '{'.'.join(parts)}' is outside top '{self.top}'",
                            pr.span)
            return None
        if len(parts) == 2:
            return ("top", parts[1])
        rel = tuple(parts[1:-1])
        ip = self.top_ips.get(rel)
        if ip is None:
            self.sink.error("E_UNKNOWN_INSTANCE",
                            f"unknown IP instance path '{'.'.join(parts[:-1])}' in reference '{'.'.join(parts)}'",
                            pr.span)
            return None
        port_name = parts[-1]
        rp = ip.ports.get(port_name)
        if rp is None:
            self.sink.error("E_UNKNOWN_PORT",
                            f"IP module '{ip.module}' instance '{'.'.join(rel)}' has no port '{port_name}'",
                            pr.span)
            return None
        return ("leaf", rel, port_name, rp)

    def _collect_ref_info(self, e: E.Expr, conn: ConnectStmtRaw) -> Optional[list[tuple[E.PathRef, tuple]]]:
        out: list[tuple[E.PathRef, tuple]] = []
        ok = True
        for r in E.collect_refs(e):
            if not isinstance(r, E.PathRef):
                continue
            info = self._classify(r)
            if info is None:
                ok = False
            else:
                out.append((r, info))
        return out if ok else None

    def _use(self, name: str, role: str, width: Optional[int], span: Optional[Span]) -> None:
        u = self.uses.get(name)
        if u is None:
            u = _SigUse()
            self.uses[name] = u
        u.roles.add(role)
        if width is not None:
            u.widths.append((width, span))
        u.spans.append(span)

    def _known_width(self, name: str) -> Optional[int]:
        ep = self.explicit_ports.get(name)
        if ep is not None:
            return ep.width
        ew = self.explicit_wires.get(name)
        if ew is not None:
            return ew.width
        for w, _ in self.uses.get(name, _SigUse()).widths:
            if w is not None:
                return w
        return None

    def _raw_resolver(self, top_names: dict[str, int], leaf_infos: dict[str, tuple]):
        def resolve(pr: E.PathRef) -> Optional[int]:
            info = self._classify_quiet(pr)
            if info is None:
                return None
            if info[0] == "top":
                name = info[1]
                if name in top_names:
                    return top_names[name]
                return self._known_width(name)
            if info[0] == "leaf":
                _kind, rel, port_name, rp = info
                return rp.width
            return None
        return resolve

    def _classify_quiet(self, pr: E.PathRef) -> Optional[tuple]:
        parts = pr.parts
        if len(parts) == 2 and parts[0] == self.top:
            return ("top", parts[1])
        if len(parts) >= 3 and parts[0] == self.top:
            ip = self.top_ips.get(tuple(parts[1:-1]))
            if ip is not None and parts[-1] in ip.ports:
                return ("leaf", tuple(parts[1:-1]), parts[-1], ip.ports[parts[-1]])
        return None

    def _expr_width(self, e: E.Expr) -> Optional[int]:
        # use currently known widths; implicit signals without constraints return None
        return _expr_width(e, lambda pr: self._known_width(pr.parts[1]) if len(pr.parts) == 2 else (
            self.top_ips[tuple(pr.parts[1:-1])].ports[pr.parts[-1]].width
            if len(pr.parts) >= 3 and tuple(pr.parts[1:-1]) in self.top_ips
            and pr.parts[-1] in self.top_ips[tuple(pr.parts[1:-1])].ports else None))

    def _infer_expr_top_widths(self, e: E.Expr, ctx_width: Optional[int], span: Optional[Span]) -> None:
        """Apply Verilog assignment-context width to implicit top signals in simple expressions."""
        if ctx_width is None:
            return
        e = _unwrap_paren(e)
        if isinstance(e, E.PathRef):
            info = self._classify_quiet(e)
            if info is not None and info[0] == "top":
                name = info[1]
                if name not in self.explicit_ports and name not in self.explicit_wires:
                    self._use(name, "source", ctx_width, e.span or span)
            return
        if isinstance(e, E.Paren):
            self._infer_expr_top_widths(e.expr, ctx_width, span)
        elif isinstance(e, E.Unary):
            if e.op in ("~", "+", "-"):
                self._infer_expr_top_widths(e.operand, ctx_width, span)
        elif isinstance(e, E.Binary):
            if e.op not in ("<", "<=", ">", ">=", "==", "!=", "===", "!==", "&&", "||",
                            "<<", ">>", "<<<", ">>>"):
                self._infer_expr_top_widths(e.left, ctx_width, span)
                self._infer_expr_top_widths(e.right, ctx_width, span)
            elif e.op in ("<<", ">>", "<<<", ">>>"):
                self._infer_expr_top_widths(e.left, ctx_width, span)
        elif isinstance(e, E.Ternary):
            self._infer_expr_top_widths(e.then_expr, ctx_width, span)
            self._infer_expr_top_widths(e.else_expr, ctx_width, span)
        elif isinstance(e, E.Concat):
            unknown: list[str] = []
            fixed = 0
            for item in e.items:
                it = _unwrap_paren(item)
                info = self._classify_quiet(it) if isinstance(it, E.PathRef) else None
                if info is not None and info[0] == "top" and info[1] not in self.explicit_ports \
                        and info[1] not in self.explicit_wires and self._known_width(info[1]) is None:
                    unknown.append(info[1])
                    continue
                w = _expr_width(it, lambda pr: self._known_width(pr.parts[1]) if len(pr.parts) == 2 else None)
                if w is None:
                    return
                fixed += w
            if len(unknown) == 1 and ctx_width > fixed:
                self._use(unknown[0], "source", ctx_width - fixed, e.span or span)
        elif isinstance(e, E.Replicate):
            try:
                n = E.eval_const(e.count, {})
            except E.ConstEvalError:
                return
            if n > 0 and ctx_width % n == 0:
                inner_ctx = ctx_width // n
                if len(e.items) == 1:
                    self._infer_expr_top_widths(e.items[0], inner_ctx, span)
                else:
                    self._infer_expr_top_widths(E.Concat(items=list(e.items)), inner_ctx, span)

    def run(self) -> list[ConnectionStmt]:
        conns_raw = self.p.top_connections.get(self.top, [])
        # First pass: classify all refs and collect direct constraints
        normalized: list[tuple[ConnectStmtRaw, E.Expr, E.Expr]] = []
        for conn in conns_raw:
            lhs, rhs = conn.lhs, conn.rhs
            # validate every path in lhs/rhs
            lhs_refs = self._collect_ref_info(lhs, conn)
            rhs_refs = self._collect_ref_info(rhs, conn)
            if lhs_refs is None or rhs_refs is None:
                continue
            lhs_u = _unwrap_paren(lhs)
            rhs_u = _unwrap_paren(rhs)
            lhs_direct = lhs_u if isinstance(lhs_u, E.PathRef) else None
            rhs_direct = rhs_u if isinstance(rhs_u, E.PathRef) else None
            lhs_info = self._classify_quiet(lhs_direct) if lhs_direct is not None else (
                self._classify_quiet(_base_ref(lhs)) if _base_ref(lhs) is not None else None)
            rhs_info = self._classify_quiet(rhs_direct) if rhs_direct is not None else None

            # direct inout aliases (either orientation is accepted in cfg; canonical leaf = top)
            if lhs_direct is not None and rhs_direct is not None and lhs_info and rhs_info:
                if lhs_info[0] == "leaf" and lhs_info[3].direction == "inout" and rhs_info[0] == "top":
                    self._use(rhs_info[1], "inout", lhs_info[3].width, conn.span)
                    normalized.append((conn, lhs, rhs))
                    continue
                if lhs_info[0] == "top" and rhs_info[0] == "leaf" and rhs_info[3].direction == "inout":
                    self._use(lhs_info[1], "inout", rhs_info[3].width, conn.span)
                    normalized.append((conn, rhs, lhs))  # canonical: leaf inout on LHS
                    continue

            if lhs_info is None:
                # already reported unknown/invalid path
                continue
            # ---- LHS usage ----
            if lhs_info[0] == "leaf":
                _kind, rel, pname, rp = lhs_info
                if rp.direction == "output":
                    self.sink.error("E_DIRECTION",
                                    f"cannot drive IP output '{(pname)}' on '{'.'.join(rel)}' from configuration",
                                    conn.span)
                elif rhs_direct is not None and rhs_info is not None and rhs_info[0] == "top":
                    lw = _selected_width(lhs, rp.width)
                    if lw is None:
                        self._use(rhs_info[1], "source", None, conn.span)
                        self.sink.error("E_TOP_SIGNAL_AMBIGUOUS",
                                        f"cannot infer top signal '{rhs_info[1]}' width through selected target; "
                                        f"declare it with 'port' or 'wire'", conn.span)
                    else:
                        self._use(rhs_info[1], "source", lw, conn.span)
                else:
                    # RHS expression: top signals used as sources; infer context width when simple
                    lw = _selected_width(lhs, rp.width)
                    self._infer_expr_top_widths(rhs, lw, conn.span)
                    for r, info in rhs_refs:
                        if info[0] == "top":
                            self._use(info[1], "source", None, r.span or conn.span)
            elif lhs_info[0] == "top":
                name = lhs_info[1]
                # top signal on LHS is driven -> sink
                if lhs_direct is not None:
                    if rhs_direct is not None and rhs_info is not None:
                        if rhs_info[0] == "leaf":
                            _k, rel, pname, rp = rhs_info
                            if rp.direction == "input":
                                self.sink.error("E_DIRECTION",
                                                f"IP input '{'.'.join(rel)}.{pname}' cannot be used as a source",
                                                rhs_direct.span or conn.span)
                            else:
                                rw = _selected_width(rhs, rp.width)
                                self._use(name, "sink", rw, conn.span)
                        elif rhs_info[0] == "top":
                            rw = self._known_width(rhs_info[1])
                            self._use(name, "sink", rw, conn.span)
                            self._use(rhs_info[1], "source", self._known_width(name), conn.span)
                        else:
                            w = self._expr_width(rhs)
                            if w is None:
                                self._use(name, "sink", None, conn.span)
                                self.sink.error("E_TOP_SIGNAL_AMBIGUOUS",
                                                f"cannot infer width of top signal '{name}'; "
                                                f"declare it with 'port' or 'wire'", conn.span)
                            else:
                                self._use(name, "sink", w, conn.span)
                    else:
                        w = self._expr_width(rhs)
                        if w is None:
                            w = self._known_width(name)
                        if w is not None:
                            self._infer_expr_top_widths(rhs, w, conn.span)
                        self._use(name, "sink", w, conn.span)
                        if w is None:
                            self.sink.error("E_TOP_SIGNAL_AMBIGUOUS",
                                            f"cannot infer width of top signal '{name}'; "
                                            f"declare it with 'port' or 'wire'", conn.span)
                    # additional top refs inside expression RHS (non-direct)
                    if rhs_direct is None:
                        for r, info in rhs_refs:
                            if info[0] == "top":
                                self._use(info[1], "source", None, r.span or conn.span)
                else:
                    # selected top signal on LHS
                    self._use(name, "sink", None, conn.span)
                    self.sink.error("E_TOP_SIGNAL_AMBIGUOUS",
                                    f"assignment to selected top signal '{name}' requires an explicit "
                                    f"'port' or 'wire' declaration", conn.span)
            normalized.append((conn, lhs, rhs))

            # ensure every top signal appearing in RHS has a role
            handled_rhs_top = None
            if rhs_direct is not None and rhs_info is not None and rhs_info[0] == "top":
                handled_rhs_top = rhs_info[1]
            if lhs_info[0] == "top" and lhs_direct is None and rhs_direct is not None and rhs_info and rhs_info[0] == "top":
                handled_rhs_top = rhs_info[1]
            for r, info in rhs_refs:
                if info[0] == "top":
                    if info[1] == handled_rhs_top:
                        # direct top RHS already added role; ensure source role exists
                        u = self.uses.get(info[1])
                        if u is None or "source" not in u.roles:
                            # e.g. leaf output? top as source usually input
                            self._use(info[1], "source", self._known_width(info[1]), r.span or conn.span)
                    else:
                        self._use(info[1], "source", None, r.span or conn.span)

        # Finalize boundary declarations
        sig_order: list[str] = []
        for name in self.explicit_ports:
            sig_order.append(name)
        for name in self.uses:
            if name not in self.explicit_ports and name not in self.explicit_wires and name not in sig_order:
                sig_order.append(name)
        for name in self.explicit_wires:
            if name not in sig_order:
                sig_order.append(name)
        for name in sig_order:
            if name in self._ip_child_names:
                span = None
                if name in self.uses and self.uses[name].spans:
                    span = self.uses[name].spans[0]
                self.sink.error("E_CFG_DUP",
                                f"top boundary signal '{self.top}.{name}' conflicts with direct child instance name",
                                span)
                continue
            ep = self.explicit_ports.get(name)
            ew = self.explicit_wires.get(name)
            if ep is not None:
                self._signals[name] = ("port", ep.width)
                rng = ep.range_expr if ep.range_expr is not None else literal_range(ep.width - 1, 0)
                self.top_ports.append(TopPort(name, ep.direction, rng, "wire", ep.span))
                continue
            if ew is not None:
                self._signals[name] = ("wire", ew.width)
                rng = ew.range_expr if ew.range_expr is not None else literal_range(ew.width - 1, 0)
                self.net_decls.append(NetDecl(name, rng, "wire", ew.span))
                continue
            u = self.uses.get(name)
            if u is None:
                continue
            roles = set(u.roles)
            if "inout" in roles:
                if roles != {"inout"}:
                    self.sink.error("E_TOP_SIGNAL_AMBIGUOUS",
                                    f"top signal '{self.top}.{name}' has mixed inout and logic usage; "
                                    f"declare it explicitly", u.spans[0] if u.spans else None)
                    continue
                direction = "inout"
            elif roles == {"source"}:
                direction = "input"
            elif roles == {"sink"}:
                direction = "output"
            else:
                self.sink.error("E_TOP_SIGNAL_AMBIGUOUS",
                                f"top signal '{self.top}.{name}' is used as both source and sink; "
                                f"declare it as 'wire' (internal) or an explicit 'port' direction",
                                u.spans[0] if u.spans else None)
                continue
            widths = sorted({w for w, _ in u.widths if w is not None})
            if not widths:
                self.sink.error("E_TOP_SIGNAL_AMBIGUOUS",
                                f"cannot infer width of top signal '{self.top}.{name}'; "
                                f"declare it with 'port' or 'wire'", u.spans[0] if u.spans else None)
                continue
            if len(widths) > 1:
                self.sink.error("E_WIDTH_MISMATCH",
                                f"top signal '{self.top}.{name}' width conflicts: {widths}",
                                u.spans[0] if u.spans else None)
                continue
            width = widths[0]
            self._signals[name] = ("port", width)
            self.top_ports.append(TopPort(name, direction, literal_range(width - 1, 0), "wire",
                                          u.spans[0] if u.spans else None))

        # Transform and emit a second pass? First pass might miss width resolution if roles depend on later
        # direct constraints; rerun normalization with final signal map if no errors.
        return self._emit_connections(conns_raw)

    def _flat_parts(self, pr: E.PathRef) -> Optional[tuple[str, ...]]:
        parts = pr.parts
        if len(parts) == 2 and parts[0] == self.top:
            name = parts[1]
            st = self._signals.get(name)
            if st is None:
                return None
            kind, _w = st
            return ("top", name) if kind == "port" else (name,)
        if len(parts) >= 3 and parts[0] == self.top:
            rel = tuple(parts[1:-1])
            if rel in self.top_ips and parts[-1] in self.top_ips[rel].ports:
                return rel + (parts[-1],)
        return None

    def _emit_connections(self, conns_raw: list[ConnectStmtRaw]) -> list[ConnectionStmt]:
        out: list[ConnectionStmt] = []
        for conn in conns_raw:
            lhs, rhs = conn.lhs, conn.rhs
            lhs_u = _unwrap_paren(lhs)
            rhs_u = _unwrap_paren(rhs)
            # canonicalize reversed direct inout alias
            if isinstance(lhs_u, E.PathRef) and isinstance(rhs_u, E.PathRef):
                li = self._classify_quiet(lhs_u)
                ri = self._classify_quiet(rhs_u)
                if li and ri and li[0] == "top" and ri[0] == "leaf" and ri[3].direction == "inout":
                    lhs, rhs = rhs, lhs

            def tr(node: E.Expr) -> E.Expr:
                if isinstance(node, E.PathRef):
                    fp = self._flat_parts(node)
                    if fp is not None:
                        return E.PathRef(parts=fp, root_abs=False, span=node.span)
                return node

            lhs_flat = E.transform(lhs, tr)
            rhs_flat = E.transform(rhs, tr)
            out.append(ConnectionStmt(
                lhs=lhs_flat, rhs=rhs_flat,
                lhs_raw=E.render_expr(lhs_flat), rhs_raw=E.render_expr(rhs_flat),
                scope=(), span=conn.span,
            ))
        return out
