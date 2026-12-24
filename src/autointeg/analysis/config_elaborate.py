# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from ..diagnostics import Diagnostic, DiagSink, Severity, Span
from ..ir import expr as E
from ..ir.config_model import ConfigModel, ConnectionStmt, InstanceNode
from ..ir.rtl_model import InstanceDecl, ModuleDecl, ParamDecl, PortConn, PortDecl, RTLModel, WireDecl
from . import bit_terms as BT
from .bit_expr import SourceBitInfo, terms_to_vector_expr, _slice_or_ident
from .params import ElabError, compute_param_env, eval_range, port_range

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_VERILOG_KEYWORDS = {
    "module", "endmodule", "input", "output", "inout", "wire", "reg", "logic", "assign", "always", "initial",
    "if", "else", "for", "begin", "end", "case", "endcase", "function", "endfunction", "task", "endtask",
    "parameter", "localparam", "integer", "genvar", "generate", "endgenerate", "signed", "unsigned",
    "and", "or", "not", "xor", "nand", "nor", "xnor", "buf", "supply0", "supply1", "tri", "wand", "wor",
    "default", "defparam", "specify", "endspecify", "primitive", "endprimitive", "macromodule", "edge",
}


def _is_valid_ident(name: str) -> bool:
    return bool(_IDENT_RE.match(name)) and name not in _VERILOG_KEYWORDS


def _sanitize_ident(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_$]", "_", name)
    if not s or s[0].isdigit():
        s = "n_" + s
    if s in _VERILOG_KEYWORDS:
        s = s + "_n"
    return s


class _CfgError(Exception):
    def __init__(self, code: str, message: str, span: Optional[Span] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.span = span


@dataclass
class SignalNet:
    id: int
    kind: str                  # leaf | top | wire
    path: tuple[str, ...]      # leaf instance path below top; () for top/wire
    port: str                  # port name / wire name
    direction: str             # input/output/inout for ports; wire for wire
    width: int
    msb: int
    lsb: int
    span: Optional[Span] = None
    module_type: str = ""


@dataclass
class CNode:
    instance_name: str
    module_name: str
    path: tuple[str, ...]
    is_leaf: bool
    parent: Optional["CNode"] = None
    children: list["CNode"] = field(default_factory=list)
    config_node: Optional[InstanceNode] = None
    leaf_module: Optional[ModuleDecl] = None
    env: dict[str, int] = field(default_factory=dict)
    params_override: dict[str, int] = field(default_factory=dict)
    port_sigs: dict[str, int] = field(default_factory=dict)   # port name -> SignalNet id
    ports: dict[str, dict[str, Any]] = field(default_factory=dict)  # port name -> {direction,width,msb,lsb,span}
    span: Optional[Span] = None
    wrapper_module_name: str = ""

    def ancestors(self) -> list["CNode"]:
        out = []
        p = self.parent
        while p is not None:
            out.append(p)
            p = p.parent
        return out


@dataclass
class RootNet:
    id: int
    width: int
    endpoints: list[SignalNet] = field(default_factory=list)
    drivers: list["Driver"] = field(default_factory=list)
    ref_scopes: list[tuple[str, ...]] = field(default_factory=list)  # scopes of drivers that read this root
    has_inout: bool = False
    name: str = ""
    covered: list[bool] = field(default_factory=list)


@dataclass
class Driver:
    id: int
    target_root: int
    lo: int
    hi: int
    terms: list[tuple]
    scope: tuple[str, ...]
    source_roots: set[int]
    span: Optional[Span] = None
    stmt_index: int = 0


@dataclass
class ElabResult:
    config: ConfigModel
    rtl: RTLModel
    root_node: Optional[CNode] = None
    nodes_by_path: dict[tuple[str, ...], CNode] = field(default_factory=dict)
    wrapper_nodes: list[CNode] = field(default_factory=list)
    wrapper_modules: dict[tuple[str, ...], ModuleDecl] = field(default_factory=dict)  # path -> generated module
    scope_signal_roots: dict[tuple[str, ...], dict[str, int]] = field(default_factory=dict)  # scope -> local name -> root id
    roots: dict[int, RootNet] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)

    def module_for_node(self, node: CNode) -> str:
        return node.wrapper_module_name if not node.is_leaf else node.module_name


@dataclass
class _RefTarget:
    sig: SignalNet
    root_id: int      # only valid when unions done; in pass A use sig.id then resolved
    lsb: int
    msb: int
    width: int


class ConfigElaborator:
    def __init__(self, cfg: ConfigModel, rtl: RTLModel, sink: Optional[DiagSink] = None) -> None:
        self.cfg = cfg
        self.rtl = rtl
        self.sink = sink or DiagSink()
        self.nodes_by_path: dict[tuple[str, ...], CNode] = {}
        self.leaf_nodes: dict[str, CNode] = {}
        self.wrapper_nodes: list[CNode] = []
        self.signals: list[SignalNet] = []
        self.leaf_sig_by_key: dict[tuple[str, str], int] = {}
        self.top_sig_by_port: dict[str, int] = {}
        self.wire_sig_by_name: dict[str, int] = {}
        self.uf_parent: list[int] = []
        self.raw_drivers: list[dict[str, Any]] = []
        self.processed_drivers: list[Driver] = []
        self.roots: dict[int, RootNet] = {}
        self.wrapper_names_set: set[str] = set()
        self.leaf_module_names: set[str] = set()
        self.driver_counter = 0
        self._top_root_lsb: dict[int, int] = {}

    # ---- union-find helpers ----------------------------------------------
    def _new_signal(self, kind: str, path: tuple[str, ...], port: str, direction: str,
                    width: int, msb: int, lsb: int, span: Optional[Span] = None, module_type: str = "") -> SignalNet:
        sid = len(self.signals)
        sig = SignalNet(sid, kind, path, port, direction, width, msb, lsb, span, module_type)
        self.signals.append(sig)
        self.uf_parent.append(sid)
        return sig

    def _find(self, x: int) -> int:
        while self.uf_parent[x] != x:
            self.uf_parent[x] = self.uf_parent[self.uf_parent[x]]
            x = self.uf_parent[x]
        return x

    def _union(self, a: int, b: int) -> int:
        ra, rb = self._find(a), self._find(b)
        if ra == rb:
            return ra
        if ra > rb:
            ra, rb = rb, ra
        self.uf_parent[rb] = ra
        return ra

    # ---- diagnostics -----------------------------------------------------
    def _err(self, code: str, msg: str, span: Optional[Span] = None) -> None:
        self.sink.error(code, msg, span)

    def _warn(self, code: str, msg: str, span: Optional[Span] = None) -> None:
        self.sink.warning(code, msg, span)

    def _fail(self, code: str, msg: str, span: Optional[Span] = None):
        raise _CfgError(code, msg, span)

    # ---- tree construction -------------------------------------------------
    def _build_tree(self) -> Optional[CNode]:
        cfg = self.cfg
        top = CNode(cfg.top_instance or "top", cfg.top_module or "top", (), False, parent=None,
                    wrapper_module_name=cfg.top_module or "top")
        if not _is_valid_ident(cfg.top_module or ""):
            self._err("E_CFG_SYNTAX", f"top module name '{cfg.top_module}' is not a valid Verilog identifier")
        self.nodes_by_path[()] = top
        self.leaf_nodes = {}
        self.wrapper_nodes = [top]

        # collect generated wrapper module names + leaf module names
        leaf_names = set(self.rtl.modules.keys())
        self.leaf_module_names = leaf_names
        wrapper_names = {cfg.top_module}
        self.wrapper_names_set = wrapper_names

        def build_children(parent: CNode, items: list[InstanceNode]) -> None:
            seen: dict[str, Optional[Span]] = {}
            for item in items:
                if item.instance_name in seen:
                    self._err("E_DUP_INSTANCE", f"duplicate instance name '{item.instance_name}' under '{'.'.join(parent.path) or cfg.top_instance}'", item.span)
                    continue
                if not _is_valid_ident(item.instance_name):
                    self._err("E_CFG_SYNTAX", f"instance name '{item.instance_name}' is not a valid Verilog identifier", item.span)
                    continue
                seen[item.instance_name] = item.span
                path = parent.path + (item.instance_name,)
                is_leaf = not item.children
                node = CNode(item.instance_name, item.module_name, path, is_leaf, parent=parent,
                             config_node=item, span=item.span)
                parent.children.append(node)
                self.nodes_by_path[path] = node
                if is_leaf:
                    self.leaf_nodes[".".join(path)] = node
                    lm = self.rtl.modules.get(item.module_name)
                    if lm is None:
                        self._err("E_UNKNOWN_MODULE", f"leaf module '{item.module_name}' (instance '{'.'.join(path)}') not found in RTL sources", item.span)
                    node.leaf_module = lm
                else:
                    node.wrapper_module_name = item.module_name
                    if not _is_valid_ident(item.module_name):
                        self._err("E_CFG_SYNTAX", f"wrapper module name '{item.module_name}' is not a valid Verilog identifier", item.span)
                    if item.params:
                        self._err("E_UNSUPPORTED", f"parameter overrides on wrapper instance '{'.'.join(path)}' are not supported", item.span)
                    if item.module_name in wrapper_names:
                        self._err("E_DUP", f"wrapper module name '{item.module_name}' is used by more than one hierarchy node", item.span)
                    else:
                        wrapper_names.add(item.module_name)
                        self.wrapper_names_set.add(item.module_name)
                    if item.module_name in leaf_names:
                        self._err("E_DUP_MODULE", f"wrapper module name '{item.module_name}' collides with an RTL leaf module", item.span)
                    self.wrapper_nodes.append(node)
                    build_children(node, item.children)

        build_children(top, cfg.hierarchy)
        # top module name collisions
        if cfg.top_module in leaf_names:
            self._err("E_DUP_MODULE", f"top wrapper module name '{cfg.top_module}' collides with an RTL leaf module")
        self.root_node = top
        return top

    def _compute_node_env(self, node: CNode) -> None:
        if not node.is_leaf:
            node.env = {}
            self._setup_top_ports(node) if node.parent is None else None
            return
        lm = node.leaf_module
        overrides: dict[str, int] = {}
        if node.config_node is not None:
            for pname, pexpr in node.config_node.params.items():
                try:
                    val = E.eval_const(pexpr, {})
                except E.ConstEvalError as exc:
                    self._err("E_WIDTH_UNRESOLVED", f"cannot evaluate parameter override '{pname}' on '{'.'.join(node.path)}': {exc}", pexpr.span or node.span)
                    continue
                overrides[pname] = val
        node.params_override = overrides
        if lm is None:
            node.env = {}
            return
        node.env = compute_param_env(lm, overrides, self.sink)
        # validate overrides are parameter names
        params = {p.name for p in lm.params if p.kind == "parameter"}
        for name in overrides:
            if name not in params:
                self._err("E_UNKNOWN_PARAM", f"unknown parameter '{name}' for module '{lm.name}' on instance '{'.'.join(node.path)}'", node.span)
        for port in lm.ports:
            try:
                msb, lsb, width = port_range(port, node.env)
            except ElabError as exc:
                code = "E_UNSUPPORTED_SV_PORT" if port.type_kind != "vector" else "E_WIDTH_UNRESOLVED"
                self._err(code, f"{lm.name}.{port.name}: {exc.message}", exc.span or port.span or node.span)
                msb, lsb, width = 0, 0, 1
            if port.direction not in ("input", "output", "inout"):
                self._err("E_UNSUPPORTED", f"port '{lm.name}.{port.name}' has unsupported direction '{port.direction}'", port.span)
            node.ports[port.name] = {"direction": port.direction, "width": width, "msb": msb, "lsb": lsb, "span": port.span}
            sig = self._new_signal("leaf", node.path, port.name, port.direction, width, msb, lsb, port.span or node.span, lm.name)
            node.port_sigs[port.name] = sig.id
            self.leaf_sig_by_key[(".".join(node.path), port.name)] = sig.id

    def _setup_top_ports(self, top: CNode) -> None:
        seen: set[str] = set()
        for p in self.cfg.top_ports:
            if p.name in seen:
                self._err("E_CFG_DUP", f"duplicate top port '{p.name}'", p.span)
                continue
            seen.add(p.name)
            if not _is_valid_ident(p.name):
                self._err("E_CFG_SYNTAX", f"top port name '{p.name}' is not a valid Verilog identifier", p.span)
            if p.direction not in ("input", "output", "inout"):
                self._err("E_CFG_SYNTAX", f"invalid top port direction '{p.direction}'", p.span)
            try:
                msb, lsb, width = eval_range(p.range_expr, {}, f"top port '{p.name}'", p.span)
            except ElabError as exc:
                self._err("E_WIDTH_UNRESOLVED", exc.message, exc.span or p.span)
                msb, lsb, width = 0, 0, 1
            sig = self._new_signal("top", (), p.name, p.direction, width, msb, lsb, p.span)
            top.port_sigs[p.name] = sig.id
            top.ports[p.name] = {"direction": p.direction, "width": width, "msb": msb, "lsb": lsb, "span": p.span}
            self.top_sig_by_port[p.name] = sig.id

    def _create_wire_signals(self) -> None:
        seen: set[str] = set()
        for w in self.cfg.net_decls:
            if w.name in seen:
                self._err("E_CFG_DUP", f"duplicate wire declaration '{w.name}'", w.span)
                continue
            seen.add(w.name)
            if not _is_valid_ident(w.name):
                self._err("E_CFG_SYNTAX", f"invalid wire name '{w.name}'", w.span)
            if w.name in self.top_sig_by_port:
                self._err("E_CFG_DUP", f"wire '{w.name}' has the same name as a top port", w.span)
                continue
            try:
                msb, lsb, width = eval_range(w.range_expr, {}, f"wire '{w.name}'", w.span)
            except ElabError as exc:
                self._err("E_WIDTH_UNRESOLVED", exc.message, exc.span or w.span)
                msb, lsb, width = 0, 0, 1
            sig = self._new_signal("wire", (), w.name, "wire", width, msb, lsb, w.span)
            self.wire_sig_by_name[w.name] = sig.id

    # ---- reference/path resolution ------------------------------------------
    def _split_ref(self, e: E.Expr) -> tuple[E.PathRef, list[tuple[str, Any, Any, Optional[Span]]]]:
        """Return (base PathRef, selectors chain). Selector entries: ('index', expr, None, span) | ('slice', msb, lsb, span)."""
        e = _unwrap_paren(e)
        chain: list[tuple[str, Any, Any, Optional[Span], Any]] = []
        while isinstance(e, (E.Index, E.Slice, E.PartSelect)):
            if isinstance(e, E.Index):
                chain.append(("index", e.index, None, e.span, None))
                e = _unwrap_paren(e.expr)
            elif isinstance(e, E.Slice):
                chain.append(("slice", e.msb, e.lsb, e.span, None))
                e = _unwrap_paren(e.expr)
            else:
                chain.append(("partselect", e.base, e.width_expr, e.span, e.op))
                e = _unwrap_paren(e.expr)
        chain.reverse()
        if not isinstance(e, E.PathRef):
            raise _CfgError("E_CFG_SYNTAX", "expected a hierarchical path reference", getattr(e, "span", None))
        return e, chain

    def _resolve_path(self, path: E.PathRef) -> SignalNet:
        parts = path.parts
        if not parts:
            self._fail("E_CFG_SYNTAX", "empty path", path.span)
        if parts[0] == "top":
            if len(parts) != 2:
                self._fail("E_UNKNOWN_PORT", f"invalid top port reference '{'.'.join(parts)}' (use top.<port>)", path.span)
            sid = self.top_sig_by_port.get(parts[1])
            if sid is None:
                self._fail("E_UNKNOWN_PORT", f"unknown top port '{parts[1]}'", path.span)
            return self.signals[sid]
        if len(parts) == 1:
            sid = self.wire_sig_by_name.get(parts[0])
            if sid is None:
                self._fail("E_UNKNOWN_INSTANCE", f"unknown wire/signal '{parts[0]}' (use top.<port> for top ports)", path.span)
            return self.signals[sid]
        inst_path = ".".join(parts[:-1])
        port = parts[-1]
        node = self.leaf_nodes.get(inst_path)
        if node is None:
            self._fail("E_UNKNOWN_INSTANCE", f"unknown leaf instance path '{inst_path}' in reference '{'.'.join(parts)}'", path.span)
        sid = node.port_sigs.get(port)
        if sid is None:
            self._fail("E_UNKNOWN_PORT", f"instance '{inst_path}' (module '{node.module_name}') has no port '{port}'", path.span)
        return self.signals[sid]

    def _selector_range(self, sig: SignalNet, chain: list[tuple[str, Any, Any, Optional[Span], Any]]) -> tuple[int, int, int, int]:
        """Return (norm_lo, norm_hi, new_lsb, new_msb) after applying selectors (norm indices relative sig)."""
        width = sig.width
        lsb = sig.lsb
        msb = sig.msb
        off = 0
        cur_w = width
        for kind, a, b, sp, extra in chain:
            try:
                if kind == "index":
                    idx = E.eval_const(a, {})
                    rel = idx - lsb
                    if rel < 0 or rel >= cur_w:
                        self._fail("E_CFG_SYNTAX", f"bit index {idx} out of range for signal '{self._sig_label(sig)}' (lsb {lsb}, width {cur_w})", sp or sig.span)
                    off += rel
                    lsb = idx; msb = idx; cur_w = 1
                elif kind == "slice":
                    hi = E.eval_const(a, {})
                    lo = E.eval_const(b, {})
                    if hi < lo:
                        self._fail("E_CFG_SYNTAX", f"invalid slice [{hi}:{lo}] on '{self._sig_label(sig)}'", sp or sig.span)
                    nlo = lo - lsb
                    nhi = hi - lsb
                    if nlo < 0 or nhi >= cur_w:
                        self._fail("E_CFG_SYNTAX", f"slice [{hi}:{lo}] out of range for signal '{self._sig_label(sig)}' (lsb {lsb}, width {cur_w})", sp or sig.span)
                    off += nlo
                    lsb = lo; msb = hi; cur_w = hi - lo + 1
                else:  # partselect
                    idx = E.eval_const(a, {})
                    w = E.eval_const(b, {})
                    if w <= 0:
                        self._fail("E_CFG_SYNTAX", f"invalid part-select width {w} on '{self._sig_label(sig)}'", sp or sig.span)
                    lo = idx if extra == "+:" else idx - w + 1
                    hi = lo + w - 1
                    nlo = lo - lsb
                    nhi = hi - lsb
                    if nlo < 0 or nhi >= cur_w:
                        self._fail("E_CFG_SYNTAX", f"part-select [{idx} {extra} {w}] out of range for signal '{self._sig_label(sig)}' (lsb {lsb}, width {cur_w})", sp or sig.span)
                    off += nlo
                    lsb = lo; msb = hi; cur_w = w
            except E.ConstEvalError as exc:
                self._fail("E_WIDTH_UNRESOLVED", f"cannot evaluate selector on '{self._sig_label(sig)}': {exc}", sp or sig.span)
        return off, off + cur_w - 1, lsb, msb

    def _sig_label(self, sig: SignalNet) -> str:
        if sig.kind == "leaf":
            return ".".join(sig.path) + "." + sig.port
        if sig.kind == "top":
            return "top." + sig.port
        return sig.port

    def _resolve_ref_expr(self, e: E.Expr) -> tuple[SignalNet, int, int, list[tuple[str, Any, Any, Optional[Span]]]]:
        path, chain = self._split_ref(e)
        sig = self._resolve_path(path)
        lo, hi, lsb, msb = self._selector_range(sig, chain)
        return sig, lo, hi, chain

    # ---- direction helpers ------------------------------------------------
    @staticmethod
    def _lhs_sink_ok(sig: SignalNet) -> bool:
        if sig.kind == "wire":
            return True
        if sig.kind == "leaf":
            return sig.direction in ("input", "inout")
        if sig.kind == "top":
            return sig.direction in ("output", "inout")
        return False

    @staticmethod
    def _rhs_source_ok(sig: SignalNet) -> bool:
        if sig.kind == "wire":
            return True
        if sig.kind == "leaf":
            return sig.direction in ("output", "inout")
        if sig.kind == "top":
            return sig.direction in ("input", "inout")
        return False

    # ---- connectivity pass A/B --------------------------------------------
    def _process_connections(self) -> None:
        for idx, stmt in enumerate(self.cfg.connections):
            try:
                self._process_one_stmt(idx, stmt)
            except _CfgError as exc:
                self.sink.error(exc.code, exc.message, exc.span or stmt.span)
        self._finish_drivers()

    def _process_one_stmt(self, idx: int, stmt: ConnectionStmt) -> None:
        lhs = stmt.lhs
        rhs = stmt.rhs
        lhs_sig, lhs_lo, lhs_hi, lhs_chain = self._resolve_ref_expr(lhs)
        lhs_w = lhs_hi - lhs_lo + 1
        if not self._lhs_sink_ok(lhs_sig):
            if self._rhs_source_ok(lhs_sig) and lhs_sig.kind == "leaf" and lhs_sig.direction == "output":
                self._fail("E_DIRECTION", f"cannot drive leaf output '{self._sig_label(lhs_sig)}' from configuration", stmt.span)
            self._fail("E_DIRECTION", f"left-hand side '{self._sig_label(lhs_sig)}' is not writable (direction {lhs_sig.direction})", stmt.span)

        # references in rhs (unwrapped)
        refs = E.collect_refs(rhs)
        rhs_targets: list[SignalNet] = []
        for r in refs:
            if isinstance(r, E.PathRef):
                rsig = self._resolve_path(r)
                rhs_targets.append(rsig)

        # direct whole-vector alias?
        lhs_simple = isinstance(_unwrap_paren(lhs), E.PathRef)
        rhs_simple = isinstance(_unwrap_paren(rhs), E.PathRef)
        if lhs_simple and rhs_simple:
            rhs_sig = self._resolve_path(_unwrap_paren(rhs))
            if not self._rhs_source_ok(rhs_sig):
                self._fail("E_DIRECTION", f"right-hand side '{self._sig_label(rhs_sig)}' cannot be used as a source (direction {rhs_sig.direction})", stmt.span)
            if rhs_sig.kind == "top" and lhs_sig.kind == "top":
                # keep as an assignment driver instead of merging two top ports
                self._queue_driver(idx, stmt, lhs_sig, lhs_lo, lhs_hi, rhs, rhs_targets)
                return
            if lhs_sig.width != rhs_sig.width:
                self._fail("E_WIDTH_MISMATCH", f"width mismatch in connection: '{self._sig_label(lhs_sig)}' is {lhs_sig.width} bits, '{self._sig_label(rhs_sig)}' is {rhs_sig.width} bits", stmt.span)
            self._union(lhs_sig.id, rhs_sig.id)
            return
        # otherwise: expression driver
        self._queue_driver(idx, stmt, lhs_sig, lhs_lo, lhs_hi, rhs, rhs_targets)

    def _queue_driver(self, idx: int, stmt: ConnectionStmt, lhs_sig: SignalNet, lhs_lo: int, lhs_hi: int,
                      rhs: E.Expr, rhs_targets: list[SignalNet]) -> None:
        # RHS reference direction checks
        for r in E.collect_refs(rhs):
            if not isinstance(r, E.PathRef):
                continue
            rsig = self._resolve_path(r)
            if rsig.direction == "inout":
                self._fail("E_INOUT_EXPR", f"inout endpoint '{self._sig_label(rsig)}' cannot be used inside an expression (only in a direct net connection)", r.span or stmt.span)
            if rsig.kind == "leaf" and rsig.direction == "input":
                self._fail("E_DIRECTION", f"leaf input '{self._sig_label(rsig)}' cannot be used as a source", r.span or stmt.span)
            if rsig.kind == "top" and rsig.direction == "output":
                self._fail("E_DIRECTION", f"top output '{self._sig_label(rsig)}' cannot be used as a source", r.span or stmt.span)
        self.raw_drivers.append({
            "stmt_index": idx, "stmt": stmt, "lhs_sig": lhs_sig, "lhs_lo": lhs_lo, "lhs_hi": lhs_hi,
            "rhs": rhs, "rhs_targets": rhs_targets,
        })

    def _lca_scope(self, lhs_sig: SignalNet, rhs_targets: list[SignalNet]) -> tuple[str, ...]:
        leaf_paths: list[tuple[str, ...]] = []
        all_paths: list[tuple[str, ...]] = []
        if lhs_sig.kind == "leaf":
            leaf_paths.append(lhs_sig.path)
            all_paths.append(lhs_sig.path)
        else:
            all_paths.append(())
        for s in rhs_targets:
            if s.kind == "leaf":
                leaf_paths.append(s.path)
                all_paths.append(s.path)
            else:
                all_paths.append(())
        # longest common prefix of all_paths
        if not all_paths:
            lcp: tuple[str, ...] = ()
        else:
            lcp = all_paths[0]
            for p in all_paths[1:]:
                k = 0
                while k < len(lcp) and k < len(p) and lcp[k] == p[k]:
                    k += 1
                lcp = lcp[:k]
        if leaf_paths:
            max_len = min(len(p) - 1 for p in leaf_paths)
            if max_len < 0:
                max_len = 0
            if len(lcp) > max_len:
                lcp = lcp[:max_len]
        else:
            lcp = ()
        return lcp

    def _eval_cfg_expr(self, e: E.Expr) -> tuple[list[tuple], int, int]:
        """Evaluate config expression to (LSB-first bit terms, lsb, msb). Terms reference roots ('net', root, idx)."""
        if isinstance(e, E.Paren):
            return self._eval_cfg_expr(e.expr)
        if isinstance(e, E.IntLit):
            w = e.width if e.width is not None and e.width > 0 else 32
            val = e.value
            return ([("const", (val >> i) & 1) for i in range(w)], 0, w - 1)
        if isinstance(e, E.PathRef):
            sig = self._resolve_path(e)
            root = self._find(sig.id)
            terms = [("net", root, i) for i in range(sig.width)]
            return terms, sig.lsb, sig.msb
        if isinstance(e, E.Index):
            terms, lsb, msb = self._eval_cfg_expr(e.expr)
            try:
                idx = E.eval_const(e.index, {})
            except E.ConstEvalError as exc:
                self._fail("E_WIDTH_UNRESOLVED", f"cannot evaluate bit index: {exc}", e.span)
            norm = idx - lsb
            if norm < 0 or norm >= len(terms):
                self._fail("E_CFG_SYNTAX", f"bit index {idx} out of range", e.span)
            return [terms[norm]], 0, 0
        if isinstance(e, E.Slice):
            terms, lsb, msb = self._eval_cfg_expr(e.expr)
            try:
                hi = E.eval_const(e.msb, {})
                lo = E.eval_const(e.lsb, {})
            except E.ConstEvalError as exc:
                self._fail("E_WIDTH_UNRESOLVED", f"cannot evaluate slice: {exc}", e.span)
            if hi < lo:
                self._fail("E_CFG_SYNTAX", f"invalid slice [{hi}:{lo}]", e.span)
            nlo, nhi = lo - lsb, hi - lsb
            if nlo < 0 or nhi >= len(terms):
                self._fail("E_CFG_SYNTAX", f"slice [{hi}:{lo}] out of range", e.span)
            return terms[nlo:nhi + 1], lo, hi
        if isinstance(e, E.PartSelect):
            terms, lsb, msb = self._eval_cfg_expr(e.expr)
            try:
                idx = E.eval_const(e.base, {})
                w = E.eval_const(e.width_expr, {})
            except E.ConstEvalError as exc:
                self._fail("E_WIDTH_UNRESOLVED", f"dynamic part-select is not supported in config expression: {exc}", e.span)
            if w <= 0:
                self._fail("E_CFG_SYNTAX", f"invalid part-select width {w}", e.span)
            lo = idx if e.op == "+:" else idx - w + 1
            hi = lo + w - 1
            nlo, nhi = lo - lsb, hi - lsb
            if nlo < 0 or nhi >= len(terms):
                self._fail("E_CFG_SYNTAX", f"part-select [{idx} {e.op} {w}] out of range", e.span)
            return terms[nlo:nhi + 1], lo, hi
        if isinstance(e, E.Concat):
            out: list[tuple] = []
            for it in reversed(e.items):
                t, _, _ = self._eval_cfg_expr(it)
                out.extend(t)
            return out, 0, len(out) - 1
        if isinstance(e, E.Replicate):
            try:
                cnt = E.eval_const(e.count, {})
            except E.ConstEvalError as exc:
                self._fail("E_WIDTH_UNRESOLVED", f"cannot evaluate replication count: {exc}", e.span)
            if cnt < 0:
                self._fail("E_CFG_SYNTAX", f"invalid replication count {cnt}", e.span)
            inner: list[tuple] = []
            for it in reversed(e.items):
                t, _, _ = self._eval_cfg_expr(it)
                inner.extend(t)
            res = inner * cnt
            return res, 0, len(res) - 1
        if isinstance(e, E.Unary):
            t, lsb, msb = self._eval_cfg_expr(e.operand)
            op = e.op
            if op == "~":
                return BT.not_terms(t), lsb, msb
            if op == "!" or E.is_unary_reduction(op):
                return [BT.fold_unary_reduction(op, t)], 0, 0
            if op in ("+", "-") and all(x[0] == "const" for x in t):
                try:
                    val = E.eval_const(e, {})
                except E.ConstEvalError as exc:
                    self._fail("E_WIDTH_UNRESOLVED", str(exc), e.span)
                w = max(len(t), 1)
                return [("const", (val >> i) & 1) for i in range(w)], 0, w - 1
            self._fail("E_UNSUPPORTED_EXPR", f"unsupported unary operator '{op}' in config expression", e.span)
        if isinstance(e, E.Binary):
            op = e.op
            lt, ll, lm = self._eval_cfg_expr(e.left)
            rt, rl, rm = self._eval_cfg_expr(e.right)
            if op in E.BITWISE_BINARY_OPS:
                w = max(len(lt), len(rt))
                l2 = BT.pad_terms(lt, w)
                r2 = BT.pad_terms(rt, w)
                if op in ("~^", "^~"):
                    res = [BT.fold_bin("^", a, b) for a, b in zip(l2, r2)]
                    return BT.not_terms(res), 0, w - 1
                return [BT.fold_bin(op, a, b) for a, b in zip(l2, r2)], 0, w - 1
            if all(x[0] == "const" for x in lt) and all(x[0] == "const" for x in rt):
                try:
                    val = E.eval_const(e, {})
                except E.ConstEvalError as exc:
                    self._fail("E_WIDTH_UNRESOLVED", f"cannot evaluate constant expression: {exc}", e.span)
                if op in ("<", "<=", ">", ">=", "==", "!=", "===", "!==", "&&", "||"):
                    return [("const", val & 1)], 0, 0
                if op in ("<<", ">>", "<<<", ">>>"):
                    w = len(lt)
                else:
                    w = max(len(lt), len(rt))
                return [("const", (val >> i) & 1) for i in range(w)], 0, w - 1
            if op in ("<<", ">>", "<<<", ">>>") and all(x[0] == "const" for x in rt):
                amt = 0
                for i, x in enumerate(rt):
                    amt |= x[1] << i
                w = len(lt)
                if amt > w:
                    amt = w
                if op in ("<<", "<<<"):
                    res = [("const", 0)] * amt + lt[:w - amt]
                else:
                    res = lt[amt:] + [("const", 0)] * amt
                return res[:w], 0, w - 1
            self._fail("E_UNSUPPORTED_EXPR", f"unsupported dynamic operator '{op}' in config expression", e.span)
        if isinstance(e, E.Ternary):
            ct, _, _ = self._eval_cfg_expr(e.cond)
            if all(x[0] == "const" for x in ct):
                val = 0
                for i, x in enumerate(ct):
                    val |= x[1] << i
                return self._eval_cfg_expr(e.then_expr if val else e.else_expr)
            if len(ct) != 1:
                self._fail("E_UNSUPPORTED_EXPR", "dynamic ternary condition must be 1 bit wide", e.span)
            tt, _, _ = self._eval_cfg_expr(e.then_expr)
            et, _, _ = self._eval_cfg_expr(e.else_expr)
            w = max(len(tt), len(et))
            t2, e2 = BT.pad_terms(tt, w), BT.pad_terms(et, w)
            res = []
            for a, b in zip(t2, e2):
                res.append(a if a == b else ("op", "?:", (ct[0], a, b)))
            return res, 0, w - 1
        if isinstance(e, E.UnsupportedExpr):
            self._fail("E_UNSUPPORTED_EXPR", f"unsupported expression: {e.reason or e.raw}", e.span)
        self._fail("E_UNSUPPORTED_EXPR", f"unsupported expression node {type(e).__name__}", getattr(e, "span", None))

    def _finish_drivers(self) -> None:
        # create roots for all signals
        for sig in self.signals:
            r = self._find(sig.id)
            if r not in self.roots:
                self.roots[r] = RootNet(id=r, width=sig.width)
            root = self.roots[r]
            root.endpoints.append(sig)
            if root.width != sig.width:
                self._err("E_WIDTH_MISMATCH", f"internal union width mismatch for net containing '{self._sig_label(sig)}'", sig.span)
            if sig.direction == "inout":
                root.has_inout = True
        # process raw drivers
        for rd in self.raw_drivers:
            stmt: ConnectionStmt = rd["stmt"]
            try:
                lhs_sig: SignalNet = rd["lhs_sig"]
                lhs_root_id = self._find(lhs_sig.id)
                lhs_root = self.roots[lhs_root_id]
                terms, _, _ = self._eval_cfg_expr(rd["rhs"])
                lo, hi = rd["lhs_lo"], rd["lhs_hi"]
                exp_w = hi - lo + 1
                if len(terms) != exp_w:
                    self._fail("E_WIDTH_MISMATCH", f"width mismatch in connection: target '{self._sig_label(lhs_sig)}' slice is {exp_w} bits, expression is {len(terms)} bits", stmt.span)
                scope = self._lca_scope(lhs_sig, rd["rhs_targets"])
                # verify scope is a known wrapper ancestor path
                source_roots: set[int] = set()
                self._collect_term_roots(terms, source_roots)
                drv = Driver(self.driver_counter, lhs_root_id, lo, hi, terms, scope, source_roots, stmt.span, rd["stmt_index"])
                self.driver_counter += 1
                lhs_root.drivers.append(drv)
                self.processed_drivers.append(drv)
                for sr in source_roots:
                    if sr in self.roots:
                        self.roots[sr].ref_scopes.append(scope)
            except _CfgError as exc:
                self.sink.error(exc.code, exc.message, exc.span or stmt.span)
        # validate root drivers / coverage
        self._validate_roots()
        self._assign_root_names()

    def _collect_term_roots(self, terms: list[tuple], out: set[int]) -> None:
        for t in terms:
            if t[0] == "net":
                out.add(t[1])
            elif t[0] == "op":
                self._collect_term_roots(list(t[2]), out)

    def _validate_roots(self) -> None:
        for r in sorted(self.roots, key=lambda x: x):
            root = self.roots[r]
            W = root.width
            src_count = [0] * W
            drv_cover = [False] * W
            covered = [False] * W
            sources: list[str] = []
            for sig in root.endpoints:
                if sig.kind == "leaf" and sig.direction == "output":
                    for i in range(W):
                        src_count[i] += 1; covered[i] = True
                elif sig.kind == "top" and sig.direction == "input":
                    for i in range(W):
                        src_count[i] += 1; covered[i] = True
                elif sig.direction == "inout":
                    for i in range(W):
                        covered[i] = True
            for d in root.drivers:
                for i in range(d.lo, d.hi + 1):
                    if 0 <= i < W:
                        drv_cover[i] = True; covered[i] = True
            root.covered = covered
            multi_reported = False
            for i in range(W):
                total = src_count[i] + (1 if drv_cover[i] else 0)
                # Count multiple drivers attached to the same bit from multiple Driver objects
                bit_drv_objs = sum(1 for d in root.drivers if d.lo <= i <= d.hi)
                if bit_drv_objs > 1 and drv_cover[i]:
                    total = max(total, bit_drv_objs)
                if total > 1:
                    if root.has_inout:
                        # inout/tri-state electrical behavior is outside integration validation
                        pass
                    else:
                        if not multi_reported:
                            self._err("E_MULTI_DRIVER", f"net '{self._root_label(root)}' has multiple drivers", root.drivers[0].span if root.drivers else None)
                            multi_reported = True
            # If two Driver objects drive same root but disjoint bits, fine. If src_count>1 from direct union two outputs, total>1 error.
        # undriven / unused warnings per leaf port / top output
        for node in self.nodes_by_path.values():
            if node.is_leaf:
                for pname, pinfo in node.ports.items():
                    sid = node.port_sigs[pname]
                    root = self.roots[self._find(sid)]
                    if pinfo["direction"] == "input":
                        bad = [i for i in range(root.width) if not root.covered[i]]
                        if bad:
                            extra = "" if len(bad) == root.width else f" ({len(bad)}/{root.width} bits)"
                            self._warn("W_UNDRIVEN_INPUT", f"input port '{'.'.join(node.path)}.{pname}' is undriven{extra}", pinfo.get("span"))
        for top in ([self.root_node] if self.root_node else []):
            pass
        if self.root_node is not None:
            for pname, pinfo in self.root_node.ports.items():
                if pinfo["direction"] == "output":
                    sid = self.root_node.port_sigs[pname]
                    root = self.roots[self._find(sid)]
                    if any(not root.covered[i] for i in range(root.width)):
                        self._warn("W_UNDRIVEN_OUTPUT", f"top output port '{pname}' is undriven", pinfo.get("span"))
        # completely unused top input/inout ports
        root_has_sink: dict[int, bool] = {r: False for r in self.roots}
        for sig in self.signals:
            if (sig.kind == "leaf" and sig.direction == "input") or (sig.kind == "top" and sig.direction == "output"):
                root_has_sink[self._find(sig.id)] = True
        root_used_as_src: set[int] = set()
        for d in self.processed_drivers:
            root_used_as_src.update(d.source_roots)
        for top in ([self.root_node] if self.root_node else []):
            for pname, pinfo in top.ports.items():
                if pinfo["direction"] in ("input", "inout") and pname in top.port_sigs:
                    sid = top.port_sigs[pname]
                    root = self.roots[self._find(sid)]
                    used = (root_has_sink.get(root.id, False) or root.id in root_used_as_src
                            or (root.has_inout and len(root.endpoints) > 1))
                    if not used:
                        self._warn("W_UNUSED_TOP_PORT", f"top port '{pname}' is not used", pinfo.get("span"))
        # unused leaf outputs
        root_sink_used: dict[int, bool] = {r: bool(self.roots[r].ref_scopes) for r in self.roots}
        for sig in self.signals:
            r = self._find(sig.id)
            root = self.roots[r]
            if sig.kind == "leaf" and sig.direction == "input":
                root_sink_used[r] = True
            if sig.kind == "top" and sig.direction == "output":
                root_sink_used[r] = True
            if sig.direction == "inout":
                root_sink_used[r] = True
        for node in self.nodes_by_path.values():
            if node.is_leaf:
                for pname, pinfo in node.ports.items():
                    if pinfo["direction"] == "output":
                        sid = node.port_sigs[pname]
                        root = self.roots[self._find(sid)]
                        if not root_sink_used.get(root.id, False):
                            self._warn("W_UNUSED_OUTPUT", f"output port '{'.'.join(node.path)}.{pname}' is not used", pinfo.get("span"))

    def _root_label(self, root: RootNet) -> str:
        if root.name:
            return root.name
        eps = sorted(root.endpoints, key=lambda s: (0 if s.kind == "leaf" else 1, ".".join(s.path), s.port))
        if eps:
            s = eps[0]
            if s.kind == "leaf":
                return ".".join(s.path) + "." + s.port
            if s.kind == "top":
                return "top." + s.port
            return s.port
        return f"net_{root.id}"

    def _assign_root_names(self) -> None:
        used: set[str] = set()
        root_list = sorted(self.roots.values(), key=lambda r: (min((e.kind != "top", ".".join(e.path), e.port, e.id) for e in r.endpoints), r.id))
        # top ports first: root gets top port name
        top_root_names: dict[int, str] = {}
        for pname, sid in self.top_sig_by_port.items():
            r = self._find(sid)
            if r in top_root_names and top_root_names[r] != pname:
                self._err("E_UNSUPPORTED", f"top ports '{top_root_names[r]}' and '{pname}' resolve to the same net; aliasing multiple top ports is not supported", self.signals[sid].span)
                continue
            top_root_names[r] = pname
            used.add(pname)
            self.roots[r].name = pname
        for root in root_list:
            if root.id in top_root_names:
                continue
            # prefer a config wire name if present and unique, else flattened endpoint path
            wire_ep = [e for e in root.endpoints if e.kind == "wire"]
            leaf_ep = sorted([e for e in root.endpoints if e.kind == "leaf"], key=lambda s: (".".join(s.path), s.port, s.id))
            base = None
            # prefer an explicit top-scope `wire` name chosen by the user for readability
            if wire_ep:
                base = wire_ep[0].port
            elif leaf_ep:
                e = leaf_ep[0]
                base = "_".join(list(e.path) + [e.port])
            else:
                base = f"net_{root.id}"
            name = _sanitize_ident(base)
            if not name or name in used:
                i = 2
                while f"{name}_{i}" in used:
                    i += 1
                name = f"{name}_{i}"
            used.add(name)
            root.name = name

    # ---- wrapper port derivation ------------------------------------------
    def _child_root_summary(self) -> None:
        # populate root endpoint metadata helper attributes used by codegen
        for sig in self.signals:
            root = self.roots[self._find(sig.id)]
            if not hasattr(root, "_eps"):
                root._eps = []
            root._eps.append(sig)

    @staticmethod
    def _path_inside(P: tuple[str, ...], W: tuple[str, ...]) -> bool:
        if len(W) == 0:
            return True
        return len(P) >= len(W) and P[:len(W)] == W

    def _root_occurrences(self, root: RootNet) -> dict[str, Any]:
        src_paths: list[tuple[str, ...]] = []
        sink_paths: list[tuple[str, ...]] = []
        inout_paths: list[tuple[str, ...]] = []
        for sig in root.endpoints:
            if sig.direction == "inout":
                inout_paths.append(sig.path if sig.kind == "leaf" else ())
            elif sig.kind == "leaf" and sig.direction == "output":
                src_paths.append(sig.path)
            elif sig.kind == "top" and sig.direction == "input":
                src_paths.append(())
            elif sig.kind == "leaf" and sig.direction == "input":
                sink_paths.append(sig.path)
            elif sig.kind == "top" and sig.direction == "output":
                sink_paths.append(())
        for d in root.drivers:
            src_paths.append(d.scope)
        for sc in root.ref_scopes:
            sink_paths.append(sc)
        return {"src": src_paths, "sink": sink_paths, "inout": inout_paths}

    def _derived_ports_for(self, path: tuple[str, ...]) -> dict[int, str]:
        """Return root_id -> direction for wrapper module at instance path (non-top)."""
        out: dict[int, str] = {}
        for r, root in self.roots.items():
            occ = self._root_occurrences(root)
            def inside(lst):
                return any(self._path_inside(p, path) for p in lst)
            def outside(lst):
                return any(not self._path_inside(p, path) for p in lst)
            ins_src, out_src = inside(occ["src"]), outside(occ["src"])
            ins_sink, out_sink = inside(occ["sink"]), outside(occ["sink"])
            ins_io, out_io = inside(occ["inout"]), outside(occ["inout"])
            ins_any = ins_src or ins_sink or ins_io
            out_any = out_src or out_sink or out_io
            if not (ins_any and out_any):
                continue
            if root.has_inout:
                direction = "inout"
            elif ins_src and out_sink:
                direction = "output"
            elif out_src and ins_sink:
                direction = "input"
            else:
                # ambiguous crossing (usually conflicting drivers already reported)
                direction = "inout"
                self._warn("W_PORT_DIRECTION", f"cannot determine unambiguous direction for net '{root.name}' on wrapper '{'.'.join(path)}'; using inout", None)
            out[r] = direction
        return out

    # ---- main entry -------------------------------------------------------
    def elaborate(self) -> ElabResult:
        top = self._build_tree()
        res = ElabResult(self.cfg, self.rtl, top, self.nodes_by_path, self.wrapper_nodes)
        if top is None:
            res.diagnostics = list(self.sink.items)
            return res
        self._compute_node_env(top)
        for node in self.wrapper_nodes:
            if node is not top:
                self._compute_node_env(node)
        for node in list(self.nodes_by_path.values()):
            if node.is_leaf:
                self._compute_node_env(node)
        self._create_wire_signals()
        self._process_connections()
        self._child_root_summary()
        # derive ports for non-top wrappers
        derived: dict[tuple[str, ...], dict[int, str]] = {}
        for node in self.wrapper_nodes:
            if node.path != ():
                derived[node.path] = self._derived_ports_for(node.path)
        self._derived_ports = derived
        # codegen modules if there are no structural errors so far (still generate best effort otherwise? skip when errors)
        if not self.sink.has_errors():
            self._generate_wrapper_modules(res)
        res.roots = self.roots
        res.diagnostics = list(self.sink.items)
        return res

    # ---- codegen from netlist ---------------------------------------------
    def _base_local_name(self, r: int, W: tuple[str, ...]) -> str:
        root = self.roots[r]
        # top-level explicit cfg wires keep their names when they actually carry a net
        if W == ():
            wire_eps = sorted([e for e in root.endpoints if e.kind == "wire"], key=lambda s: s.port)
            if wire_eps:
                return _sanitize_ident(wire_eps[0].port)
        # prefer leaf endpoints inside this scope, named relative to this module only
        inside: list[tuple[tuple[str, ...], str, int]] = []
        for e in root.endpoints:
            if e.kind == "leaf" and self._path_inside(e.path, W):
                rel = e.path[len(W):]
                base = "_".join(list(rel) + [e.port])
                inside.append((rel, e.port, e.id, base))  # type: ignore[arg-type]
        if inside:
            inside.sort(key=lambda x: ("_".join(list(x[0]) + [x[1]]), x[2]))
            return _sanitize_ident(inside[0][3])
        if W == ():
            top_eps = sorted([e for e in root.endpoints if e.kind == "top"], key=lambda s: s.port)
            if top_eps:
                return _sanitize_ident(top_eps[0].port)
        leaf_eps = sorted([e for e in root.endpoints if e.kind == "leaf"],
                          key=lambda s: (".".join(s.path), s.port, s.id))
        if leaf_eps:
            rel = leaf_eps[0].path[len(W):] if self._path_inside(leaf_eps[0].path, W) else leaf_eps[0].path
            return _sanitize_ident("_".join(list(rel) + [leaf_eps[0].port]))
        return f"net_{r}"

    def _dedup_name(self, base: str, used: set[str]) -> str:
        name = _sanitize_ident(base) or "n"
        if name not in used:
            used.add(name)
            return name
        i = 2
        while f"{name}_{i}" in used:
            i += 1
        name = f"{name}_{i}"
        used.add(name)
        return name

    def _shortest_candidates(self, r: int, W: tuple[str, ...]) -> list[str]:
        """Shortest-to-longest local-name candidates for naming=shortest.

        Representative endpoint is the first leaf endpoint inside this scope (sorted
        deterministically).  Its port name is tried first, then progressively longer
        suffixes of the relative instance path are prepended: ``port`` ->
        ``nearest_inst_port`` -> ... -> ``full_rel_path_port``.
        """
        root = self.roots[r]
        inside: list[tuple[tuple[str, ...], str, int]] = []
        for e in root.endpoints:
            if e.kind == "leaf" and self._path_inside(e.path, W):
                rel = e.path[len(W):]
                inside.append((rel, e.port, e.id))
        if inside:
            inside.sort(key=lambda x: ("_".join(list(x[0]) + [x[1]]), x[2]))
            rel, port, _eid = inside[0]
            candidates: list[str] = []
            for k in range(0, len(rel) + 1):
                prefix = list(rel[len(rel) - k:]) if k else []
                candidate = _sanitize_ident("_".join(prefix + [port]))
                if candidate and candidate not in candidates:
                    candidates.append(candidate)
            if candidates:
                return candidates
        return [self._base_local_name(r, W)]

    def _pick_local_name(self, r: int, W: tuple[str, ...], used: set[str], shortest: bool,
                         candidates: Optional[list[str]] = None) -> str:
        if shortest:
            for candidate in (candidates if candidates is not None else self._shortest_candidates(r, W)):
                if candidate not in used:
                    used.add(candidate)
                    return candidate
        return self._dedup_name(self._base_local_name(r, W), used)

    def _assign_local_names(self, ports_by_path, port_roots_by_path):
        """Compute per-module local names for ports and internal wires before codegen."""
        # roots needed in each scope: ports, drivers placed there, active leaf ports, child wrapper ports
        needs: dict[tuple[str, ...], set[int]] = {node.path: set() for node in self.wrapper_nodes}
        for W, roots in port_roots_by_path.items():
            needs.setdefault(W, set()).update(roots)
        for d in self.processed_drivers:
            if d.scope in needs:
                needs[d.scope].add(d.target_root)
                needs[d.scope].update(d.source_roots)
        for node in self.wrapper_nodes:
            W = node.path
            for child in node.children:
                if child.is_leaf and child.leaf_module is not None:
                    for port in child.leaf_module.ports:
                        sid = child.port_sigs.get(port.name)
                        if sid is None:
                            continue
                        r = self._find(sid)
                        if r in port_roots_by_path.get(W, set()) or self._active_root(r):
                            needs[W].add(r)
                else:
                    needs[W].update(port_roots_by_path.get(child.path, set()))
        shortest = str(getattr(self.cfg, "naming", "full") or "full") == "shortest"
        port_names: dict[tuple[str, ...], dict[int, str]] = {}
        wire_names: dict[tuple[str, ...], dict[int, str]] = {}
        for node in self.wrapper_nodes:
            W = node.path
            port_roots = set(port_roots_by_path.get(W, set()))
            used: set[str] = set()
            pmap: dict[int, str] = {}
            cand_cache: dict[int, list[str]] = {}

            def candidates(r: int) -> list[str]:
                c = cand_cache.get(r)
                if c is None:
                    c = self._shortest_candidates(r, W)
                    cand_cache[r] = c
                return c

            if W == ():
                for r, pname, _direction in ports_by_path.get(W, []):
                    if r in pmap:
                        continue
                    pmap[r] = pname
                    used.add(pname)
                # explicit cfg wire names are reserved even if that root is a port or dead
                cfg_wire_names = {w.name for w in self.cfg.net_decls}
                used |= cfg_wire_names
            else:
                if shortest:
                    seeds = sorted(port_roots, key=lambda r: (candidates(r)[0], r))
                    for r in seeds:
                        pmap[r] = self._pick_local_name(r, W, used, True, candidates(r))
                else:
                    seeds = sorted(((self._base_local_name(r, W), r) for r in port_roots), key=lambda x: (x[0], x[1]))
                    for base, r in seeds:
                        pmap[r] = self._dedup_name(base, used)
            wmap: dict[int, str] = {}
            # cfg wire root names fixed at top when free
            cfg_wire_root: dict[int, str] = {}
            if W == ():
                for w in self.cfg.net_decls:
                    sid = self.wire_sig_by_name.get(w.name)
                    if sid is not None:
                        cfg_wire_root.setdefault(self._find(sid), w.name)
            if shortest:
                wire_roots = sorted(needs.get(W, set()) - port_roots,
                                    key=lambda r: (candidates(r)[0], r))
            else:
                wire_roots = sorted(needs.get(W, set()) - port_roots,
                                    key=lambda r: (self._base_local_name(r, W), r))
            for r in wire_roots:
                if W == () and r in cfg_wire_root:
                    # explicit cfg wire names win for the net they actually carry
                    name = cfg_wire_root[r]
                    used.add(name)
                    wmap[r] = name
                else:
                    wmap[r] = self._pick_local_name(
                        r, W, used, shortest, candidates(r) if shortest else None)
            port_names[W] = pmap
            wire_names[W] = wmap
        return port_names, wire_names, needs

    def _generate_wrapper_modules(self, res: ElabResult) -> None:
        # precompute ports per wrapper node
        ports_by_path: dict[tuple[str, ...], list[tuple[int, str, str]]] = {}  # path -> [(root_id, port_name, direction)]
        port_roots_by_path: dict[tuple[str, ...], set[int]] = {}
        if self.root_node is not None:
            top_ports_list: list[tuple[int, str, str]] = []
            top_roots: set[int] = set()
            for p in self.cfg.top_ports:
                sid = self.top_sig_by_port[p.name]
                r = self._find(sid)
                if r in top_roots:
                    continue
                top_ports_list.append((r, p.name, p.direction))
                top_roots.add(r)
            ports_by_path[()] = top_ports_list
            port_roots_by_path[()] = top_roots
        for node in self.wrapper_nodes:
            if node.path == ():
                continue
            d = getattr(self, "_derived_ports", {}).get(node.path, {})
            lst = [(r, self.roots[r].name, d[r]) for r in sorted(d, key=lambda x: self.roots[x].name)]
            ports_by_path[node.path] = lst
            port_roots_by_path[node.path] = set(d.keys())
        self._wrapper_ports = ports_by_path
        self._scope_port_names, self._scope_wire_names, self._scope_needs = self._assign_local_names(
            ports_by_path, port_roots_by_path
        )
        self._top_root_lsb = {}
        if self.root_node is not None:
            for p in self.cfg.top_ports:
                sid = self.top_sig_by_port.get(p.name)
                if sid is None:
                    continue
                r = self._find(sid)
                pinfo = self.root_node.ports.get(p.name)
                if pinfo is not None:
                    self._top_root_lsb[r] = int(pinfo.get("lsb", 0))
        for node in self.wrapper_nodes:
            mod = self._build_wrapper_module(node, ports_by_path, port_roots_by_path)
            res.wrapper_modules[node.path] = mod
            names: dict[str, int] = {}
            for r, n in self._scope_port_names.get(node.path, {}).items():
                names[n] = r
            for r, n in self._scope_wire_names.get(node.path, {}).items():
                names[n] = r
            res.scope_signal_roots[node.path] = names

    def _active_root(self, r: int) -> bool:
        root = self.roots[r]
        eps = [e for e in root.endpoints]
        if root.drivers or root.ref_scopes:
            return True
        if len(eps) > 1:
            return True
        if len(eps) == 1:
            e = eps[0]
            if e.kind in ("top", "wire"):
                return True
            return False
        return False

    def _build_wrapper_module(self, node: CNode, ports_by_path, port_roots_by_path) -> ModuleDecl:
        W = node.path
        port_roots = set(port_roots_by_path.get(W, set()))
        pmap = self._scope_port_names.get(W, {})
        wmap = self._scope_wire_names.get(W, {})
        name_map: dict[int, str] = {}
        name_map.update(wmap)
        name_map.update(pmap)
        ports: list[PortDecl] = []
        if W == ():
            for r, pname, direction in ports_by_path.get(W, []):
                root = self.roots[r]
                tp = self.cfg.top_port(pname)
                rng = None
                if tp is not None and tp.range_expr is not None:
                    rng = tp.range_expr
                elif root.width > 1:
                    rng = (E.IntLit(value=root.width - 1, base="d", raw=str(root.width - 1)),
                           E.IntLit(value=0, base="d", raw="0"))
                ports.append(PortDecl(name=pname, direction=direction, net_type="wire", range_expr=rng, type_kind="vector"))
        else:
            entries = sorted(((pmap[r], r, direction) for r, _pname, direction in ports_by_path.get(W, [])),
                             key=lambda x: (x[0], x[1]))
            for pname, r, direction in entries:
                root = self.roots[r]
                rng = None
                if root.width > 1:
                    rng = (E.IntLit(value=root.width - 1, base="d", raw=str(root.width - 1)),
                           E.IntLit(value=0, base="d", raw="0"))
                ports.append(PortDecl(name=pname, direction=direction, net_type="wire", range_expr=rng, type_kind="vector"))

        wires: list[WireDecl] = []
        for name, r in sorted(((name, r) for r, name in wmap.items()), key=lambda x: x[0]):
            root = self.roots[r]
            rng = None
            if root.width > 1:
                rng = (E.IntLit(value=root.width - 1, base="d", raw=str(root.width - 1)),
                       E.IntLit(value=0, base="d", raw="0"))
            wires.append(WireDecl(name=name, net_type="wire", range_expr=rng))

        instances: list[InstanceDecl] = []
        for child in node.children:
            if child.is_leaf:
                conns: list[PortConn] = []
                lm = child.leaf_module
                if lm is not None:
                    for port in lm.ports:
                        sid = child.port_sigs.get(port.name)
                        if sid is None:
                            continue
                        r = self._find(sid)
                        if r not in name_map:
                            continue
                        if not (r in port_roots or self._active_root(r)):
                            continue
                        conns.append(PortConn(port_name=port.name, expr=E.Ident(name=name_map[r])))
                    overrides: dict[str, E.Expr] = {}
                    for p in lm.params:
                        if p.kind == "parameter" and p.name in child.params_override:
                            val = child.params_override[p.name]
                            overrides[p.name] = E.IntLit(value=val, width=None, base="d", raw=str(val))
                    instances.append(InstanceDecl(module_type=lm.name, instance_name=child.instance_name,
                                                  parameter_overrides=overrides, connections=conns,
                                                  is_named=True, span=child.span, type_text=lm.name))
            else:
                child_pmap = self._scope_port_names.get(child.path, {})
                child_entries = []
                for r, _pname, direction in ports_by_path.get(child.path, []):
                    cpname = child_pmap.get(r)
                    if cpname is not None and r in name_map:
                        child_entries.append((cpname, r))
                child_entries.sort(key=lambda x: (x[0], x[1]))
                conns = [PortConn(port_name=cpname, expr=E.Ident(name=name_map[r])) for cpname, r in child_entries]
                instances.append(InstanceDecl(module_type=child.wrapper_module_name or child.module_name,
                                              instance_name=child.instance_name, connections=conns,
                                              is_named=True, span=child.span, type_text=child.wrapper_module_name))

        assigns: list[tuple[str, int, int, AssignDecl]] = []
        for d in sorted(self.processed_drivers, key=lambda x: (x.stmt_index, x.id)):
            if d.scope != W:
                continue
            if d.target_root not in name_map:
                continue
            tgt = self.roots[d.target_root]
            is_full = (d.lo == 0 and d.hi == tgt.width - 1)
            tgt_off = self._top_root_lsb.get(tgt.id, 0) if W == () else 0
            lhs = _slice_or_ident(E.Ident(name=name_map[d.target_root]), d.hi + tgt_off, d.lo + tgt_off, full=is_full)
            rhs = self._terms_to_expr(d.terms, W, name_map)
            from ..ir.rtl_model import AssignDecl
            assigns.append((name_map[d.target_root], d.lo, d.id, AssignDecl(lhs=lhs, rhs=rhs)))
        from ..ir.rtl_model import AssignDecl  # noqa: F401
        mod = ModuleDecl(name=node.wrapper_module_name if W != () else (self.cfg.top_module or node.module_name),
                         source_file=self.cfg.config_path, span=node.span,
                         params=[], ports=ports, wires=wires,
                         assigns=[a for _n, _lo, _id, a in sorted(assigns, key=lambda x: (x[0], x[1], x[2]))],
                         instances=instances)
        return mod

    def _terms_to_expr(self, terms: list[tuple], scope_path: tuple[str, ...] = (),
                       name_map: Optional[dict[int, str]] = None) -> E.Expr:
        def classify(t: tuple) -> Optional[SourceBitInfo]:
            if t[0] == "net":
                return SourceBitInfo(t[1], t[2])
            return None

        def make_src(root_id: Any, lo: int, hi: int, run_len: int) -> E.Expr:
            root = self.roots.get(root_id)
            w = root.width if root is not None else (hi + 1)
            if name_map is not None and root_id in name_map:
                name = name_map[root_id]
            else:
                name = root.name if root is not None else f"net_{root_id}"
            full = (lo == 0 and hi == w - 1 and run_len == w)
            off = self._top_root_lsb.get(root_id, 0) if scope_path == () else 0
            return _slice_or_ident(E.Ident(name=name), hi + off, lo + off, full=full)

        return terms_to_vector_expr(terms, classify, make_src)


def elaborate_config(cfg: ConfigModel, rtl: RTLModel, sink: Optional[DiagSink] = None) -> ElabResult:
    return ConfigElaborator(cfg, rtl, sink).elaborate()


def _unwrap_paren(e: E.Expr) -> E.Expr:
    while isinstance(e, E.Paren):
        e = e.expr
    return e
