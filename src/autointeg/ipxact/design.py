# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""IP-XACT 2014 design export (hierarchy-preserving, lossless subnetlist).

For every project top a design is derived from the *generated top wrapper*
(``TopUnit.elab.wrapper_modules[()]``) so the IP-XACT instance tree always
matches the emitted Verilog wrapper:

* ``componentInstances`` are the direct children of the top wrapper: either
  leaf IP component instances or intermediate hierarchy wrapper component
  instances (each reference uses the exported component VLNV).
* ``adHocConnections`` are computed bit-accurately from the top wrapper
  netlist (ports, internal wires, ``assign`` statements and instance port
  connections).  Connected port bits are grouped into nets; partial port
  usage is expressed with IP-XACT ``partSelect/range``; 1-bit constant ties
  become ``tiedValue`` connections.

The only cfg connection expressions accepted are lossless ones: ``PathRef``
(optionally with constant bit-select/slice/part-select) and 1-bit constants
``1'b0``/``1'b1``.  Any other expression (concat, replication, unary/bitwise/
reduction, ternary, dynamic select, non-constant part-select, multi-bit
constant) yields ``E_IPXACT_UNSUPPORTED_EXPR``; by default nothing is written.
With ``allow_partial`` such connections are skipped and reported.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Optional

from ..diagnostics import DiagSink, Span
from ..ir import expr as E
from ..ir.rtl_model import ModuleDecl, PortDecl
from ..project.model import ProjectDesign
from ..project.types import TopUnit
from .model import (
    IpxactComponentInstance,
    IpxactConnection,
    IpxactDesign,
    IpxactPortReference,
    ipxact_namespace,
)


# ---------------------------------------------------------------------------
# Port metadata helpers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _PortMeta:
    width: int
    msb: int
    lsb: int
    direction: str = ""


def _range_meta(range_expr: Optional[tuple[E.Expr, E.Expr]], direction: str) -> Optional[_PortMeta]:
    if range_expr is None:
        return _PortMeta(1, 0, 0, direction)
    try:
        msb = E.eval_const(range_expr[0], {})
        lsb = E.eval_const(range_expr[1], {})
    except E.ConstEvalError:
        return None
    if msb < lsb or lsb < 0:
        return None
    return _PortMeta(msb - lsb + 1, msb, lsb, direction)


def _portdecl_meta(pd: PortDecl) -> Optional[_PortMeta]:
    return _range_meta(pd.range_expr, pd.direction)


def _unwrap_paren(e: E.Expr) -> E.Expr:
    while isinstance(e, E.Paren):
        e = e.expr
    return e


def _is_const_expr(e: Optional[E.Expr]) -> bool:
    if e is None:
        return False
    try:
        E.eval_const(e, {})
        return True
    except E.ConstEvalError:
        return False


# ---------------------------------------------------------------------------
# Step 1: cfg connection expression classification
# ---------------------------------------------------------------------------

def _classify_cfg_expr(e: E.Expr) -> tuple[str, Optional[str]]:
    """Classify a cfg connection expression as path / const / unsupported."""
    node = _unwrap_paren(e)
    if isinstance(node, E.PathRef):
        return "path", None
    if isinstance(node, E.Index):
        base = _unwrap_paren(node.expr)
        if isinstance(base, E.PathRef) and _is_const_expr(node.index):
            return "path", None
        return "unsupported", "non-constant or nested bit select is not allowed"
    if isinstance(node, E.Slice):
        base = _unwrap_paren(node.expr)
        if (isinstance(base, E.PathRef) and _is_const_expr(node.msb)
                and _is_const_expr(node.lsb)):
            return "path", None
        return "unsupported", "non-constant or nested slice is not allowed"
    if isinstance(node, E.PartSelect):
        base = _unwrap_paren(node.expr)
        if (isinstance(base, E.PathRef) and _is_const_expr(node.base)
                and _is_const_expr(node.width_expr)):
            return "path", None
        return "unsupported", "non-constant or nested part-select is not allowed"
    if isinstance(node, E.IntLit):
        if node.width == 1 and node.value in (0, 1):
            return "const", None
        return "unsupported", "only 1-bit constants (1'b0 / 1'b1) are supported"
    return ("unsupported",
            f"expression '{type(node).__name__}' cannot be represented losslessly "
            f"in IP-XACT adHocConnections")


def _scan_cfg_connections(top: str, unit: TopUnit) -> list[dict[str, Any]]:
    """Return one entry per cfg connection that is not losslessly expressible."""
    entries: list[dict[str, Any]] = []
    cfg = unit.cfg
    if cfg is None:
        return entries
    for stmt in cfg.connections:
        lhs_kind, lhs_reason = _classify_cfg_expr(stmt.lhs)
        rhs_kind, rhs_reason = _classify_cfg_expr(stmt.rhs)
        reason: Optional[str] = None
        if lhs_kind == "const":
            reason = "constant is not valid on the left-hand side"
        elif lhs_kind == "unsupported":
            reason = f"left-hand side: {lhs_reason}"
        elif rhs_kind == "unsupported":
            reason = f"right-hand side: {rhs_reason}"
        if reason is None:
            continue
        # The cfg connection statement span can start at the previous token
        # (e.g. the closing brace of the ip header); prefer the span of the
        # offending expression node so the diagnostic points at the cfg line.
        if lhs_kind in ("const", "unsupported"):
            node_span = getattr(stmt.lhs, "span", None)
        else:
            node_span = getattr(stmt.rhs, "span", None)
        span: Optional[Span] = node_span or stmt.span
        endpoint = stmt.lhs_raw or E.render_expr(stmt.lhs)
        expression = stmt.rhs_raw or E.render_expr(stmt.rhs)
        entries.append({
            "top": top,
            "file": span.start.file if span is not None else None,
            "line": span.start.line if span is not None else None,
            "column": span.start.col if span is not None else None,
            "endpoint": endpoint,
            "expression": expression,
            "reason": reason,
            "message": (f"top '{top}': cfg connection '{endpoint} = {expression}' is not "
                        f"losslessly representable in IP-XACT 2014: {reason}"),
            "span": span,
        })
    return entries


def _public_skipped(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in e.items() if k != "span"} for e in entries]


# ---------------------------------------------------------------------------
# Step 2: top wrapper netlist -> design instances + adHocConnections
# ---------------------------------------------------------------------------

class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[tuple, tuple] = {}

    def add(self, x: tuple) -> tuple:
        if x not in self.parent:
            self.parent[x] = x
        return x

    def find(self, x: tuple) -> tuple:
        self.add(x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: tuple, b: tuple) -> tuple:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        if repr(ra) <= repr(rb):
            self.parent[rb] = ra
            return ra
        self.parent[ra] = rb
        return rb


def _selection_bits(
    expr: Optional[E.Expr],
    signals: dict[str, _PortMeta],
) -> tuple[Optional[tuple[str, list]], Optional[str]]:
    """Resolve a wrapper netlist expression to signal bits or a 1-bit constant.

    Returns ``(("sig", [(signal_name, abs_index), ...]), None)`` or
    ``(("const", [value]), None)`` or ``(None, reason)``.  Bit lists are
    LSB-first; indices are in the signal's declared coordinate space.
    """
    if expr is None:
        return None, "empty connection expression"
    node = _unwrap_paren(expr)
    if isinstance(node, E.Ident):
        meta = signals.get(node.name)
        if meta is None:
            return None, f"unknown signal '{node.name}'"
        return ("sig", [(node.name, meta.lsb + i) for i in range(meta.width)]), None
    if isinstance(node, E.Index):
        base = _unwrap_paren(node.expr)
        if not isinstance(base, E.Ident) or base.name not in signals:
            return None, "bit select is not applied to a net"
        meta = signals[base.name]
        try:
            idx = E.eval_const(node.index, {})
        except E.ConstEvalError:
            return None, "bit select index is not constant"
        if not (meta.lsb <= idx <= meta.msb):
            return None, f"bit index {idx} is out of range for '{base.name}'"
        return ("sig", [(base.name, idx)]), None
    if isinstance(node, E.Slice):
        base = _unwrap_paren(node.expr)
        if not isinstance(base, E.Ident) or base.name not in signals:
            return None, "slice is not applied to a net"
        meta = signals[base.name]
        try:
            hi = E.eval_const(node.msb, {})
            lo = E.eval_const(node.lsb, {})
        except E.ConstEvalError:
            return None, "slice bounds are not constant"
        if lo > hi or lo < meta.lsb or hi > meta.msb:
            return None, f"slice [{hi}:{lo}] is out of range for '{base.name}'"
        return ("sig", [(base.name, i) for i in range(lo, hi + 1)]), None
    if isinstance(node, E.PartSelect):
        base = _unwrap_paren(node.expr)
        if not isinstance(base, E.Ident) or base.name not in signals:
            return None, "part-select is not applied to a net"
        meta = signals[base.name]
        try:
            idx = E.eval_const(node.base, {})
            width = E.eval_const(node.width_expr, {})
        except E.ConstEvalError:
            return None, "part-select base/width is not constant"
        if width <= 0:
            return None, "part-select width must be positive"
        lo = idx if node.op == "+:" else idx - width + 1
        hi = lo + width - 1
        if lo < meta.lsb or hi > meta.msb:
            return None, f"part-select [{idx} {node.op} {width}] is out of range for '{base.name}'"
        return ("sig", [(base.name, i) for i in range(lo, hi + 1)]), None
    if isinstance(node, E.IntLit):
        if node.width == 1 and node.value in (0, 1):
            return ("const", [node.value]), None
        return None, "only 1-bit constants (1'b0 / 1'b1) are supported"
    return (None,
            f"expression '{type(node).__name__}' cannot be represented losslessly "
            f"in IP-XACT adHocConnections")


def _signal_metas(top: str, wrapper: ModuleDecl, sink: DiagSink) -> Optional[dict[str, _PortMeta]]:
    signals: dict[str, _PortMeta] = {}
    for pd in wrapper.ports:
        meta = _portdecl_meta(pd)
        if meta is None:
            sink.error("E_IPXACT_DESIGN",
                       f"top '{top}': cannot resolve range of wrapper port '{pd.name}'")
            return None
        signals[pd.name] = meta
    for wd in wrapper.wires:
        meta = _range_meta(wd.range_expr, "wire")
        if meta is None:
            sink.error("E_IPXACT_DESIGN",
                       f"top '{top}': cannot resolve range of wrapper wire '{wd.name}'")
            return None
        if wd.name in signals:
            sink.error("E_IPXACT_DESIGN",
                       f"top '{top}': wrapper wire '{wd.name}' collides with a port name")
            return None
        signals[wd.name] = meta
    return signals


def _child_port_metas(
    top: str,
    elab: Any,
    inst_name: str,
    module_name: str,
    sink: DiagSink,
) -> Optional[dict[str, _PortMeta]]:
    node = elab.nodes_by_path.get((inst_name,))
    raw_ports = getattr(node, "ports", None) if node is not None else None
    if raw_ports:
        metas: dict[str, _PortMeta] = {}
        for pname, info in raw_ports.items():
            metas[pname] = _PortMeta(
                int(info["width"]), int(info["msb"]), int(info["lsb"]),
                str(info.get("direction", "")),
            )
        return metas
    wm = elab.wrapper_modules.get((inst_name,))
    if wm is not None:
        metas = {}
        for pd in wm.ports:
            meta = _portdecl_meta(pd)
            if meta is None:
                sink.error("E_IPXACT_DESIGN",
                           f"top '{top}': cannot resolve port '{pd.name}' of instance '{inst_name}'")
                return None
            metas[pd.name] = meta
        return metas
    sink.error("E_IPXACT_DESIGN",
               f"top '{top}': cannot determine port metadata for instance '{inst_name}' "
               f"(component '{module_name}')")
    return None


def _ref_sort_key(r: IpxactPortReference) -> tuple:
    # IP-XACT portReferences choice requires internal references before external ones.
    return (
        0 if r.kind == "internal" else 1,
        r.component_ref or "",
        r.port_name,
        -1 if r.left is None else r.left,
        -1 if r.right is None else r.right,
    )


def _refs_for_root(
    entries: list[tuple[str, Optional[str], str, _PortMeta, int]],
) -> list[IpxactPortReference]:
    """Compress endpoint bits into port references with optional partSelects."""
    groups: dict[tuple, list[int]] = defaultdict(list)
    for kind, comp, port, meta, offset in entries:
        key = (kind, comp or "", port, meta.width, meta.lsb)
        groups[key].append(offset)
    refs: list[IpxactPortReference] = []
    for kind, comp, port, width, lsb in sorted(groups):
        offsets = sorted(set(groups[(kind, comp, port, width, lsb)]))
        runs: list[tuple[int, int]] = []
        start = prev = offsets[0]
        for off in offsets[1:]:
            if off == prev + 1:
                prev = off
                continue
            runs.append((start, prev))
            start = prev = off
        runs.append((start, prev))
        for a, b in runs:
            if a == 0 and b == width - 1:
                left = right = None
            else:
                left, right = lsb + b, lsb + a
            refs.append(IpxactPortReference(
                kind=kind,
                port_name=port,
                component_ref=(comp or None) if kind == "internal" else None,
                left=left,
                right=right,
            ))
    refs.sort(key=_ref_sort_key)
    return refs


def _convert_design(
    top: str,
    elab: Any,
    wrapper: ModuleDecl,
    component_names: set[str],
    component_params: dict[str, dict[str, str]],
    *,
    vendor: str,
    library: str,
    ip_version: str,
    namespace: str,
    allow_partial: bool,
    sink: DiagSink,
    converter_skipped: list[dict[str, Any]],
) -> Optional[IpxactDesign]:
    signals = _signal_metas(top, wrapper, sink)
    if signals is None:
        return None

    # Direct child instances and their port metadata.
    instance_meta: dict[str, tuple[str, dict[str, _PortMeta]]] = {}
    for inst in wrapper.instances:
        if inst.module_type not in component_names:
            sink.error("E_IPXACT_DESIGN",
                       f"top '{top}': instance '{inst.instance_name}' references unknown "
                       f"component '{inst.module_type}'")
            return None
        overrides = getattr(inst, "parameter_overrides", None) or {}
        bad_overrides: list[str] = []
        for pname, pexpr in sorted(overrides.items()):
            try:
                value = str(E.eval_const(pexpr, {}))
            except E.ConstEvalError:
                value = None
            default = component_params.get(inst.module_type, {}).get(pname)
            if value is None or default is None or value != default:
                bad_overrides.append(f"{pname}={E.render_expr(pexpr)} (component default {default})")
        if bad_overrides:
            sink.error("E_IPXACT_UNSUPPORTED_PARAM",
                       f"top '{top}': instance '{inst.instance_name}' overrides parameter(s) "
                       f"{', '.join(bad_overrides)}; IP-XACT configurableElementValues export "
                       f"is not supported")
            return None
        metas = _child_port_metas(top, elab, inst.instance_name, inst.module_type, sink)
        if metas is None:
            return None
        if inst.instance_name in instance_meta:
            sink.error("E_IPXACT_DESIGN",
                       f"top '{top}': duplicate instance name '{inst.instance_name}'")
            return None
        instance_meta[inst.instance_name] = (inst.module_type, metas)

    uf = _UnionFind()
    const_nodes: dict[tuple, set[int]] = defaultdict(set)
    # endpoint node -> (kind, component_ref or None, port_name, meta, offset)
    endpoint_info: dict[tuple, tuple[str, Optional[str], str, _PortMeta, int]] = {}
    ok = True

    def problem(desc: str, reason: str, endpoint: Optional[str] = None,
                expression: Optional[str] = None) -> None:
        nonlocal ok
        if allow_partial:
            converter_skipped.append({
                "top": top, "file": None, "line": None, "column": None,
                "endpoint": endpoint or desc, "expression": expression or "",
                "reason": reason,
            })
        else:
            ok = False
            sink.error("E_IPXACT_UNSUPPORTED_EXPR",
                       f"top '{top}': wrapper netlist construct '{desc}' is not losslessly "
                       f"representable in IP-XACT 2014: {reason}")

    def sig_node(name: str, abs_index: int) -> tuple:
        meta = signals[name]
        return ("sig", name, abs_index - meta.lsb)

    # External endpoints: every top wrapper port bit is bound to its port signal bit.
    for pd in wrapper.ports:
        meta = signals[pd.name]
        for off in range(meta.width):
            node = ("ext", pd.name, off)
            uf.union(node, ("sig", pd.name, off))
            endpoint_info[node] = ("external", None, pd.name, meta, off)

    # Assign statements in the top wrapper (slices / identities / 1-bit ties).
    for assign in wrapper.assigns:
        lhs_desc = E.render_expr(assign.lhs)
        rhs_desc = E.render_expr(assign.rhs)
        desc = f"assign {lhs_desc} = {rhs_desc}"
        lhs_res, lhs_reason = _selection_bits(assign.lhs, signals)
        if lhs_res is None or lhs_res[0] != "sig":
            problem(desc, f"left-hand side: {lhs_reason or 'not a signal selection'}",
                    endpoint=lhs_desc, expression=rhs_desc)
            continue
        rhs_res, rhs_reason = _selection_bits(assign.rhs, signals)
        if rhs_res is None:
            problem(desc, f"right-hand side: {rhs_reason}",
                    endpoint=lhs_desc, expression=rhs_desc)
            continue
        lhs_bits = lhs_res[1]
        if rhs_res[0] == "const":
            if len(lhs_bits) != 1:
                problem(desc, "constant RHS must drive a 1-bit target",
                        endpoint=lhs_desc, expression=rhs_desc)
                continue
            node = sig_node(*lhs_bits[0])
            uf.add(node)
            const_nodes[node].add(rhs_res[1][0])
            continue
        rhs_bits = rhs_res[1]
        if len(lhs_bits) != len(rhs_bits):
            problem(desc, f"width mismatch ({len(lhs_bits)} vs {len(rhs_bits)} bits)",
                    endpoint=lhs_desc, expression=rhs_desc)
            continue
        for (ln, li), (rn, ri) in zip(lhs_bits, rhs_bits):
            uf.union(sig_node(ln, li), sig_node(rn, ri))

    # Instance port connections in the top wrapper.
    for inst in wrapper.instances:
        name = inst.instance_name
        _comp_name, port_metas = instance_meta[name]
        for pc in inst.connections:
            port = pc.port_name or ""
            pmeta = port_metas.get(port)
            desc = f"{name}.{port} ({E.render_expr(pc.expr) if pc.expr is not None else ''})"
            if pmeta is None:
                problem(desc, f"unknown port '{port}' on component '{_comp_name}'",
                        endpoint=f"{name}.{port}",
                        expression=E.render_expr(pc.expr) if pc.expr is not None else "")
                continue
            if pc.expr is None:
                continue
            res, reason = _selection_bits(pc.expr, signals)
            if res is None:
                problem(desc, reason or "unsupported expression",
                        endpoint=f"{name}.{port}", expression=E.render_expr(pc.expr))
                continue
            if res[0] == "const":
                if pmeta.width != 1:
                    problem(desc, "constant must connect to a 1-bit port",
                            endpoint=f"{name}.{port}", expression=E.render_expr(pc.expr))
                    continue
                node = ("int", name, port, 0)
                uf.add(node)
                const_nodes[node].add(res[1][0])
                endpoint_info[node] = ("internal", name, port, pmeta, 0)
                continue
            sel_bits = res[1]
            if len(sel_bits) != pmeta.width:
                problem(desc, f"width mismatch ({pmeta.width} vs {len(sel_bits)} bits)",
                        endpoint=f"{name}.{port}", expression=E.render_expr(pc.expr))
                continue
            for off, (sn, sidx) in enumerate(sel_bits):
                node = ("int", name, port, off)
                uf.union(node, sig_node(sn, sidx))
                endpoint_info[node] = ("internal", name, port, pmeta, off)

    # Group connected endpoint bits by union-find root.
    root_consts: dict[tuple, set[int]] = defaultdict(set)
    for node, values in const_nodes.items():
        root_consts[uf.find(node)].update(values)
    root_endpoints: dict[tuple, list[tuple[str, Optional[str], str, _PortMeta, int]]] = defaultdict(list)
    for node, info in endpoint_info.items():
        root_endpoints[uf.find(node)].append(info)

    raw_connections: list[tuple[Optional[int], list[IpxactPortReference]]] = []
    # Untied bit-level nets that can be merged into vector port connections:
    # (signature, {port_key: offset}, {port_key: meta})
    mergeable: list[tuple[tuple, dict[tuple, int], dict[tuple, _PortMeta]]] = []
    for root in sorted(root_endpoints, key=repr):
        entries = root_endpoints[root]
        consts = root_consts.get(root, set())
        if len(consts) > 1:
            desc = f"net with conflicting tie values {sorted(consts)}"
            problem(desc, "conflicting constant drivers on the same net")
            continue
        if consts:
            value = next(iter(consts))
            allowed = True
            for kind, _comp, port, meta, _off in entries:
                # A tied net may only feed sinks: internal inputs / boundary outputs.
                if kind == "internal" and meta.direction != "input":
                    allowed = False
                elif kind == "external" and meta.direction != "output":
                    allowed = False
                if not allowed:
                    problem(f"tie-off of '{port}' to 1'b{value}",
                            f"constant connection targets a non-sink port (direction "
                            f"'{meta.direction}')")
                    break
            if not allowed:
                continue
            refs = _refs_for_root(entries)
            if not refs:
                continue
            raw_connections.append((value, refs))
            continue
        if len(entries) < 2:
            # Single dangling endpoint: nothing to connect.
            continue
        keys = [(kind, comp or "", port) for kind, comp, port, _meta, _off in entries]
        if len(set(keys)) == len(keys):
            mapping = {keys[i]: entries[i][4] for i in range(len(entries))}
            metas = {keys[i]: entries[i][3] for i in range(len(entries))}
            mergeable.append((tuple(sorted(keys)), mapping, metas))
        else:
            refs = _refs_for_root(entries)
            if refs:
                raw_connections.append((None, refs))

    # Merge adjacent bit nets with identical port signatures into vector
    # connections.  A merge is only allowed when every port advances by
    # exactly one bit in the same direction, so crossed/misaligned bit
    # mappings are never combined into a positional IP-XACT partSelect.
    mergeable.sort(key=lambda item: (item[0], tuple(item[1][k] for k in item[0])))
    idx = 0
    while idx < len(mergeable):
        sig, mapping, metas = mergeable[idx]
        start = dict(mapping)
        last = dict(mapping)
        idx += 1
        while idx < len(mergeable) and mergeable[idx][0] == sig:
            nxt = mergeable[idx][1]
            if not all(nxt[k] == last[k] + 1 for k in sig):
                break
            last = dict(nxt)
            idx += 1
        refs: list[IpxactPortReference] = []
        for kind, comp, port in sig:
            meta = metas[(kind, comp, port)]
            lo, hi = start[(kind, comp, port)], last[(kind, comp, port)]
            if lo == 0 and hi == meta.width - 1:
                left = right = None
            else:
                left, right = meta.lsb + hi, meta.lsb + lo
            refs.append(IpxactPortReference(
                kind=kind,
                port_name=port,
                component_ref=(comp or None) if kind == "internal" else None,
                left=left,
                right=right,
            ))
        refs.sort(key=_ref_sort_key)
        if refs:
            raw_connections.append((None, refs))

    if not ok:
        return None

    def conn_sort_key(item: tuple[Optional[int], list[IpxactPortReference]]) -> tuple:
        tied, refs = item
        return (
            0 if tied is None else 1,
            -1 if tied is None else tied,
            tuple(_ref_sort_key(r) for r in refs),
        )

    raw_connections.sort(key=conn_sort_key)
    connections = tuple(
        IpxactConnection(name=f"conn_{i}", ports=tuple(refs), tied_value=tied)
        for i, (tied, refs) in enumerate(raw_connections, start=1)
    )

    instances = tuple(
        IpxactComponentInstance(instance_name=name, component_name=instance_meta[name][0])
        for name in sorted(instance_meta)
    )
    return IpxactDesign(
        vendor=vendor,
        library=library,
        name=top,
        version=ip_version,
        instances=instances,
        connections=connections,
        namespace=namespace,
    )


def collect_designs(
    design: ProjectDesign,
    units: dict[str, TopUnit],
    component_names: set[str],
    sink: DiagSink,
    *,
    vendor: str = "zhangfan.io",
    library: str = "autointeg",
    ip_version: str = "1.0",
    allow_partial: bool = False,
    component_params: Optional[dict[str, dict[str, str]]] = None,
    ipxact_version: str = "2014",
) -> tuple[list[IpxactDesign], list[dict[str, Any]]]:
    """Build one IP-XACT design per top, sorted by top name.

    ``ipxact_version`` selects the target schema namespace (``"2014"`` or
    ``"2022"``).  Returns ``(designs, skipped)``.  Errors (including
    ``E_IPXACT_UNSUPPORTED_EXPR``) are reported through ``sink``; when any
    error is emitted the returned ``designs`` list is empty.
    """
    del design  # reserved for future cross-checks; unit cfgs hold connections
    namespace = ipxact_namespace(ipxact_version)
    skipped: list[dict[str, Any]] = []
    cfg_entries: dict[str, list[dict[str, Any]]] = {}
    had_cfg_error = False

    for top in sorted(units):
        entries = _scan_cfg_connections(top, units[top])
        cfg_entries[top] = entries
        if entries and not allow_partial:
            for entry in entries:
                sink.error("E_IPXACT_UNSUPPORTED_EXPR", entry["message"], entry.get("span"))
            had_cfg_error = True
        elif allow_partial:
            skipped.extend(_public_skipped(entries))
    if had_cfg_error:
        return [], skipped

    designs: list[IpxactDesign] = []
    had_error = False
    for top in sorted(units):
        unit = units[top]
        elab = unit.elab
        if elab is None:
            sink.error("E_IPXACT_DESIGN", f"top '{top}': project was not fully elaborated")
            had_error = True
            continue
        wrapper = elab.wrapper_modules.get(())
        if wrapper is None:
            sink.error("E_IPXACT_DESIGN", f"top '{top}': generated top wrapper module not found")
            had_error = True
            continue
        converter_skipped: list[dict[str, Any]] = []
        result = _convert_design(
            top, elab, wrapper, component_names, component_params or {},
            vendor=vendor, library=library, ip_version=ip_version,
            namespace=namespace,
            allow_partial=allow_partial, sink=sink,
            converter_skipped=converter_skipped,
        )
        if result is None:
            had_error = True
            continue
        # Report converter skips only when the cfg-level scan did not already
        # list the same unsupported connection.
        if allow_partial and converter_skipped and not cfg_entries.get(top):
            skipped.extend(converter_skipped)
        designs.append(result)

    if had_error:
        return [], skipped
    return designs, skipped
