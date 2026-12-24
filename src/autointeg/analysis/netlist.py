# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from ..diagnostics import DiagSink, Severity, Span
from ..ir import expr as E
from ..ir.rtl_model import ModuleDecl, PortDecl
from . import bit_terms as BT
from .params import ElabError, compute_param_env, eval_range, port_range


# ---------------------------------------------------------------------------
# Public result types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EndpointKey:
    kind: str          # "leaf" | "top"
    path: str          # leaf instance path below top ("" for top ports)
    port: str
    bit: int           # normalized LSB-first bit index (0 = declared lsb)

    def sort_key(self):
        return (self.kind, self.path, self.port, self.bit)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "path": self.path, "port": self.port, "bit": self.bit}


@dataclass
class EndpointMeta:
    key: EndpointKey
    direction: str
    width: int
    lsb: int
    msb: int
    module_type: str = ""


@dataclass
class LeafInfo:
    path: str
    module_type: str
    instance_name: str
    params: dict[str, int] = field(default_factory=dict)
    ports: dict[str, dict[str, Any]] = field(default_factory=dict)  # name -> {direction,width,lsb,msb}


@dataclass
class TopPortInfo:
    name: str
    direction: str
    width: int
    lsb: int
    msb: int


@dataclass
class InstanceNodeInfo:
    path: tuple[str, ...]
    parent_path: tuple[str, ...]
    instance_name: str
    module_type: str
    is_leaf: bool
    params: dict[str, int] = field(default_factory=dict)
    order: int = 0
    span: Optional[Span] = None


@dataclass
class FlatResult:
    leaf_instances: dict[str, LeafInfo] = field(default_factory=dict)
    instance_nodes: list[InstanceNodeInfo] = field(default_factory=list)
    top_ports: list[TopPortInfo] = field(default_factory=list)
    endpoints: dict[EndpointKey, EndpointMeta] = field(default_factory=dict)
    sink_drivers: dict[EndpointKey, Optional[tuple]] = field(default_factory=dict)
    net_classes: list[list[EndpointKey]] = field(default_factory=list)
    # inout endpoints grouped by UF root (only groups with >=1 inout endpoint)
    inout_groups: list[list[EndpointKey]] = field(default_factory=list)
    diagnostics: list = field(default_factory=list)
    path_to_endpoint_str: dict[EndpointKey, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _pad_bits(terms: list[tuple], width: int, fill: int = 0) -> list[tuple]:
    return BT.pad_terms(terms, width, fill)


def _const_bits(value: int, width: int) -> list[tuple]:
    return [("const", (value >> i) & 1) for i in range(width)]


_not_bit = BT.not_bit
_fold_bin = BT.fold_bin


def _bin_bits(op: str, a: list[tuple], b: list[tuple]) -> list[tuple]:
    w = max(len(a), len(b))
    a2, b2 = _pad_bits(a, w), _pad_bits(b, w)
    return [_fold_bin(op, x, y) for x, y in zip(a2, b2)]


@dataclass
class _Sig:
    name: str
    bits: list[int]
    msb: int
    lsb: int
    implicit: bool = False

    @property
    def width(self) -> int:
        return len(self.bits)


@dataclass
class _Val:
    terms: list[tuple]
    lsb: int = 0
    msb: Optional[int] = None

    @property
    def width(self) -> int:
        return len(self.terms)
    @property
    def low(self) -> int:
        return self.lsb


@dataclass
class _EndpointTag:
    key: EndpointKey
    direction: str
    width: int
    lsb: int
    msb: int
    module_type: str = ""


@dataclass
class _ConnInfo:
    port_name: Optional[str] = None
    positional_index: Optional[int] = None
    expr: Optional[E.Expr] = None
    span: Optional[Span] = None


class _UndefinedNet(Exception):
    def __init__(self, name: str, span: Optional[Span]):
        super().__init__(name)
        self.name = name
        self.span = span


class _Scope:
    def __init__(self, mod: ModuleDecl, path: tuple[str, ...], env: dict[str, int], sigs: dict[str, _Sig], depth: int):
        self.mod = mod
        self.path = path
        self.env = env
        self.sigs = sigs
        self.depth = depth
        self.implicit_warned: set[str] = set()


class _UF:
    def __init__(self) -> None:
        self.parent: dict[int, int] = {}
        self.next_id = 0

    def new(self) -> int:
        i = self.next_id
        self.next_id += 1
        self.parent[i] = i
        return i

    def find(self, x: int) -> int:
        p = self.parent
        root = x
        while p[root] != root:
            root = p[root]
        while p[x] != root:
            nxt = p[x]
            p[x] = root
            x = nxt
        return root

    def union(self, a: int, b: int) -> int:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        # deterministic: smaller id becomes root
        if ra > rb:
            ra, rb = rb, ra
        self.parent[rb] = ra
        return ra


def _is_pure_net(e: E.Expr) -> bool:
    if isinstance(e, E.Paren):
        return _is_pure_net(e.expr)
    if isinstance(e, E.Ident):
        return True
    if isinstance(e, (E.Index, E.Slice, E.PartSelect)):
        return _is_pure_net(e.expr)
    if isinstance(e, E.Concat):
        return all(_is_pure_net(x) for x in e.items)
    return False


# ---------------------------------------------------------------------------
# Flattener
# ---------------------------------------------------------------------------

class _Flattener:
    def __init__(self, modules: dict[str, ModuleDecl], wrapper_names: set[str], top_module: str, sink: DiagSink) -> None:
        self.modules = modules
        self.wrapper_names = set(wrapper_names)
        self.top_module = top_module
        self.sink = sink
        self.uf = _UF()
        self.node_drivers: dict[int, list[tuple]] = {}
        self.node_tags: dict[int, list[_EndpointTag]] = {}
        self.endpoints: dict[EndpointKey, EndpointMeta] = {}
        self.leaf_instances: dict[str, LeafInfo] = {}
        self.top_ports: list[TopPortInfo] = []
        self.path_to_endpoint_str: dict[EndpointKey, str] = {}
        self.instance_nodes: list[InstanceNodeInfo] = []
        self._inst_order = 0

    # ---- node helpers ---------------------------------------------------
    def _new_sig(self, width: int, lsb: int = 0, msb: Optional[int] = None) -> list[int]:
        bits = [self.uf.new() for _ in range(width)]
        return bits

    def _emit(self, severity: Severity, code: str, msg: str, span: Optional[Span] = None, related=None) -> None:
        self.sink.add(severity, code, msg, span, related)

    def _err(self, code: str, msg: str, span: Optional[Span] = None) -> None:
        self._emit(Severity.ERROR, code, msg, span)

    def _warn(self, code: str, msg: str, span: Optional[Span] = None) -> None:
        self._emit(Severity.WARNING, code, msg, span)

    def _add_driver(self, nid: int, term: tuple) -> None:
        self.node_drivers.setdefault(nid, []).append(term)

    def _attach_tag(self, nid: int, tag: _EndpointTag) -> None:
        self.node_tags.setdefault(nid, []).append(tag)
        self.endpoints.setdefault(tag.key, EndpointMeta(tag.key, tag.direction, tag.width, tag.lsb, tag.msb, tag.module_type))

    # ---- signal lookup with implicit net handling -----------------------
    def _ensure_implicit(self, scope: _Scope, name: str, width: int, span: Optional[Span]) -> _Sig:
        sig = _Sig(name=name, bits=self._new_sig(width), msb=width - 1, lsb=0, implicit=True)
        scope.sigs[name] = sig
        if name not in scope.implicit_warned:
            scope.implicit_warned.add(name)
            self._warn("W_UNDECLARED_WIRE", f"implicit wire '{name}' (width {width}) in module '{scope.mod.name}'", span)
        return sig

    # ---- constant/selector evaluation -----------------------------------
    def _const(self, e: E.Expr, scope: _Scope, what: str = "expression") -> int:
        try:
            return E.eval_const(e, scope.env)
        except E.ConstEvalError as exc:
            raise ElabError(f"cannot evaluate {what}: {exc}", e.span)

    # ---- expression evaluation ------------------------------------------
    def _eval(self, e: E.Expr, scope: _Scope) -> _Val:
        if isinstance(e, E.Paren):
            return self._eval(e.expr, scope)
        if isinstance(e, E.IntLit):
            w = e.width if e.width is not None and e.width > 0 else 32
            if e.width == 0:
                raise ElabError("zero-width literal is not allowed", e.span)
            return _Val(_const_bits(e.value, w), lsb=0)
        if isinstance(e, E.Ident):
            sig = scope.sigs.get(e.name)
            if sig is None:
                raise _UndefinedNet(e.name, e.span)
            return _Val([("node", nid) for nid in sig.bits], lsb=sig.lsb)
        if isinstance(e, E.Index):
            base = self._eval(e.expr, scope)
            idx = self._const(e.index, scope, "index")
            norm = idx - base.lsb
            if norm < 0 or norm >= base.width:
                raise ElabError(f"bit index {idx} out of range for signal with lsb {base.lsb} and width {base.width}", e.span)
            return _Val([base.terms[norm]], lsb=0)
        if isinstance(e, E.Slice):
            base = self._eval(e.expr, scope)
            hi = self._const(e.msb, scope, "slice msb")
            lo = self._const(e.lsb, scope, "slice lsb")
            if hi < lo:
                raise ElabError(f"invalid slice [{hi}:{lo}]", e.span)
            nlo = lo - base.lsb
            nhi = hi - base.lsb
            if nlo < 0 or nhi >= base.width:
                raise ElabError(f"slice [{hi}:{lo}] out of range for signal with lsb {base.lsb} and width {base.width}", e.span)
            return _Val(base.terms[nlo:nhi + 1], lsb=lo)
        if isinstance(e, E.PartSelect):
            base = self._eval(e.expr, scope)
            idx = self._const(e.base, scope, "part-select base")
            w = self._const(e.width_expr, scope, "part-select width")
            if w <= 0:
                raise ElabError(f"invalid part-select width {w}", e.span)
            lo = idx if e.op == "+:" else idx - w + 1
            hi = lo + w - 1
            nlo = lo - base.lsb
            nhi = hi - base.lsb
            if nlo < 0 or nhi >= base.width:
                raise ElabError(f"part-select [{idx} {e.op} {w}] out of range for signal with lsb {base.lsb} and width {base.width}", e.span)
            return _Val(base.terms[nlo:nhi + 1], lsb=lo)
        if isinstance(e, E.Concat):
            out: list[tuple] = []
            for it in reversed(e.items):
                v = self._eval(it, scope)
                out.extend(v.terms)
            return _Val(out, lsb=0)
        if isinstance(e, E.Replicate):
            cnt = self._const(e.count, scope, "replication count")
            if cnt < 0:
                raise ElabError(f"invalid replication count {cnt}", e.span)
            inner: list[tuple] = []
            for it in reversed(e.items):
                inner.extend(self._eval(it, scope).terms)
            return _Val(inner * cnt, lsb=0)
        if isinstance(e, E.Unary):
            v = self._eval(e.operand, scope)
            op = e.op
            if op == "~":
                return _Val([_not_bit(t) for t in v.terms], lsb=v.lsb)
            if op == "!" or E.is_unary_reduction(op):
                return _Val([BT.fold_unary_reduction(op, v.terms)])
            if all(t[0] == "const" for t in v.terms):
                try:
                    val = E.eval_const(e, scope.env)
                except E.ConstEvalError as exc:
                    raise ElabError(str(exc), e.span)
                return _Val(_const_bits(val, v.width), lsb=0)
            raise ElabError(f"unsupported dynamic unary operator '{op}' in structural expression", e.span)
        if isinstance(e, E.Binary):
            lv = self._eval(e.left, scope)
            rv = self._eval(e.right, scope)
            op = e.op
            if op in E.BITWISE_BINARY_OPS:
                if op in ("~^", "^~"):
                    res = _bin_bits("^", lv.terms, rv.terms)
                    return _Val([_not_bit(t) for t in res])
                return _Val(_bin_bits(op, lv.terms, rv.terms))
            if op in ("<<", ">>", "<<<", ">>>"):
                if not all(t[0] == "const" for t in rv.terms):
                    raise ElabError("dynamic shift amount is not supported in structural expression", e.span)
                amt = 0
                for i, t in enumerate(rv.terms):
                    amt |= t[1] << i
                w = lv.width
                if amt > w:
                    amt = w
                if op in ("<<", "<<<"):
                    res = [("const", 0)] * amt + lv.terms[:w - amt]
                else:
                    res = lv.terms[amt:] + [("const", 0)] * amt
                return _Val(res[:w], lsb=0)
            if all(t[0] == "const" for t in lv.terms) and all(t[0] == "const" for t in rv.terms):
                try:
                    val = E.eval_const(e, scope.env)
                except E.ConstEvalError as exc:
                    raise ElabError(str(exc), e.span)
                if op in ("<", "<=", ">", ">=", "==", "!=", "===", "!==", "&&", "||"):
                    return _Val(_const_bits(val, 1))
                w = max(lv.width, rv.width)
                return _Val(_const_bits(val, w), lsb=0)
            raise ElabError(f"unsupported dynamic operator '{op}' in structural expression", e.span)
        if isinstance(e, E.Ternary):
            cv = self._eval(e.cond, scope)
            if all(t[0] == "const" for t in cv.terms):
                val = 0
                for i, t in enumerate(cv.terms):
                    val |= t[1] << i
                return self._eval(e.then_expr if val else e.else_expr, scope)
            if cv.width != 1:
                raise ElabError("dynamic ternary condition must be 1 bit wide in structural expression", e.span)
            tv = self._eval(e.then_expr, scope)
            ev = self._eval(e.else_expr, scope)
            w = max(tv.width, ev.width)
            t2, e2 = _pad_bits(tv.terms, w), _pad_bits(ev.terms, w)
            ct = cv.terms[0]
            res = []
            for a, b in zip(t2, e2):
                if a == b:
                    res.append(a)
                else:
                    res.append(("op", "?:", (ct, a, b)))
            return _Val(res)
        if isinstance(e, E.UnsupportedExpr):
            raise ElabError(f"unsupported expression: {e.reason or e.raw}", e.span)
        raise ElabError(f"unsupported expression node {type(e).__name__}", e.span)

    # ---- assign driver ---------------------------------------------------
    def _drive_nodes(self, out_sig: _Sig, lo_norm: int, terms: list[tuple], span: Optional[Span], what: str) -> None:
        if len(terms) != out_sig.width:
            raise ElabError(f"assignment width mismatch: {what} expects {out_sig.width} bits but expression has {len(terms)}", span)
        for i, t in enumerate(terms):
            self._add_driver(out_sig.bits[i], t)

    def _apply_connection(self, child_port_name: str, direction: str, target_bits: list[int], expr: Optional[E.Expr],
                          parent: _Scope, span: Optional[Span], child_path: tuple[str, ...]) -> None:
        target_width = len(target_bits)
        if expr is None:
            return
        what = f"port '{child_port_name}'"
        if direction == "input":
            # implicit net support: ".in(undeclared_name)"
            if isinstance(expr, E.Paren):
                inner = expr
            else:
                inner = expr
            while isinstance(inner, E.Paren):
                inner = inner.expr
            if isinstance(inner, E.Ident) and inner.name not in parent.sigs:
                self._ensure_implicit(parent, inner.name, target_width, expr.span)
            val = self._eval(expr, parent)
            terms = val.terms
            if len(terms) != target_width:
                self._warn("W_WIDTH_MISMATCH", f"connection width mismatch on {what}: port has {target_width} bits, expression has {len(terms)} bits (sized to port)", span or expr.span)
                terms = _pad_bits(terms, target_width)
            if _is_pure_net(expr):
                for i in range(target_width):
                    t = terms[i]
                    if t[0] == "node":
                        self.uf.union(target_bits[i], t[1])
                    else:
                        self._add_driver(target_bits[i], t)
            else:
                for i in range(target_width):
                    self._add_driver(target_bits[i], terms[i])
            return
        if direction == "output":
            # parent connection must be a net lvalue (ident/slice/concat)
            if while_paren := _is_pure_net(expr):
                inner = expr
                while isinstance(inner, E.Paren):
                    inner = inner.expr
                if isinstance(inner, E.Ident) and inner.name not in parent.sigs:
                    self._ensure_implicit(parent, inner.name, target_width, expr.span)
                val = self._eval(expr, parent)
                terms = val.terms
                if len(terms) != target_width:
                    self._warn("W_WIDTH_MISMATCH", f"connection width mismatch on output {what}: port has {target_width} bits, net has {len(terms)} bits (sized to port)", span or expr.span)
                    terms = _pad_bits(terms, target_width)
                for i in range(target_width):
                    t = terms[i]
                    if t[0] == "node":
                        self.uf.union(target_bits[i], t[1])
                    else:
                        self._err("E_UNSUPPORTED_EXPR", f"output {what} connected to a non-net expression", span or expr.span)
                        break
                return
            self._err("E_UNSUPPORTED_EXPR", f"output {what} must be connected to a net lvalue", span or expr.span)
            return
        if direction == "inout":
            if _is_pure_net(expr):
                inner = expr
                while isinstance(inner, E.Paren):
                    inner = inner.expr
                if isinstance(inner, E.Ident) and inner.name not in parent.sigs:
                    self._ensure_implicit(parent, inner.name, target_width, expr.span)
                val = self._eval(expr, parent)
                terms = val.terms
                if len(terms) != target_width:
                    self._warn("W_WIDTH_MISMATCH", f"inout connection width mismatch on {what}: port has {target_width} bits, net has {len(terms)} bits", span or expr.span)
                    terms = _pad_bits(terms, target_width)
                for i in range(target_width):
                    t = terms[i]
                    if t[0] == "node":
                        self.uf.union(target_bits[i], t[1])
                    else:
                        self._err("E_UNSUPPORTED_EXPR", f"inout {what} must connect to a net", span or expr.span)
                        break
                return
            self._err("E_INOUT_EXPR", f"inout {what} can only be connected to a net (no operators/constants)", span or expr.span)
            return
        self._err("E_DIRECTION", f"cannot connect port '{child_port_name}' with direction '{direction}'", span)

    # ---- parameter resolution --------------------------------------------
    def _eval_overrides(self, child: ModuleDecl, ins, parent: _Scope) -> dict[str, int]:
        out: dict[str, int] = {}
        for name, expr in (ins.parameter_overrides or {}).items():
            try:
                out[name] = E.eval_const(expr, parent.env)
            except E.ConstEvalError as exc:
                self._err("E_WIDTH_UNRESOLVED", f"cannot evaluate parameter override '{name}' for instance '{ins.instance_name}': {exc}", ins.span)
        if ins.parameter_overrides_positional:
            param_decls = [p for p in child.params if p.kind == "parameter"]
            for idx, expr in enumerate(ins.parameter_overrides_positional):
                if idx >= len(param_decls):
                    self._err("E_UNKNOWN_PARAM", f"too many positional parameter overrides for module '{child.name}'", ins.span)
                    break
                try:
                    out[param_decls[idx].name] = E.eval_const(expr, parent.env)
                except E.ConstEvalError as exc:
                    self._err("E_WIDTH_UNRESOLVED", f"cannot evaluate positional parameter override {idx + 1} of '{ins.instance_name}': {exc}", ins.span)
        return out

    # ---- wrapper elaboration ---------------------------------------------
    def elaborate_top(self) -> FlatResult:
        top = self.modules.get(self.top_module)
        if top is None:
            self._err("E_NO_TOP", f"top wrapper module '{self.top_module}' is not defined")
            return self._finalize()
        top_env = compute_param_env(top, {}, self.sink)
        # create top port nodes + tags
        top_sigs: dict[str, _Sig] = {}
        for port in top.ports:
            try:
                msb, lsb, width = port_range(port, top_env)
            except ElabError as exc:
                self._err("E_UNSUPPORTED_SV_PORT" if port.type_kind != "vector" else "E_WIDTH_UNRESOLVED", exc.message, exc.span or port.span)
                msb, lsb, width = 0, 0, 1
            bits = self._new_sig(width)
            sig = _Sig(port.name, bits, msb, lsb)
            top_sigs[port.name] = sig
            tag = _EndpointTag(EndpointKey("top", "", port.name, 0), port.direction, width, lsb, msb, self.top_module)
            for i, nid in enumerate(bits):
                self._attach_tag(nid, _EndpointTag(EndpointKey("top", "", port.name, i), port.direction, width, lsb, msb, self.top_module))
                self.path_to_endpoint_str[EndpointKey("top", "", port.name, i)] = f"top.{port.name}"
            self.top_ports.append(TopPortInfo(port.name, port.direction, width, lsb, msb))
        scope = _Scope(top, (), top_env, top_sigs, depth=0)
        self._elaborate_wrapper(top, (), top_sigs, top_env, stack=(top.name,), depth=0)
        return self._finalize()

    def _elaborate_wrapper(self, mod: ModuleDecl, path: tuple[str, ...], port_sigs: dict[str, _Sig],
                           env: dict[str, int], stack: tuple[str, ...], depth: int) -> None:
        if depth > 128:
            self._err("E_RECURSIVE_INSTANCE", f"hierarchy too deep at {'/'.join(path)}", mod.span)
            return
        scope = _Scope(mod, path, env, dict(port_sigs), depth)
        # local wire declarations
        for w in mod.wires:
            try:
                msb, lsb, width = eval_range(w.range_expr, env, f"wire '{w.name}'", w.span)
            except ElabError as exc:
                self._err("E_WIDTH_UNRESOLVED", exc.message, exc.span or w.span)
                msb, lsb, width = 0, 0, 1
            if w.name in scope.sigs:
                # redeclaration of a port net is harmless in Verilog
                continue
            bits = self._new_sig(width)
            scope.sigs[w.name] = _Sig(w.name, bits, msb, lsb)
        # continuous assigns
        for a in mod.assigns:
            try:
                lhs = self._eval(a.lhs, scope)
            except _UndefinedNet as exc:
                exc_span = exc.span or a.span
                self._err("E_UNDEFINED_NET", f"undeclared net '{exc.name}' on left side of assign", exc_span)
                continue
            except ElabError as exc:
                self._err("E_UNSUPPORTED_EXPR", exc.message, exc.span or a.span)
                continue
            try:
                rhs = self._eval(a.rhs, scope)
            except _UndefinedNet as exc:
                self._err("E_UNDEFINED_NET", f"undeclared net '{exc.name}' in assign", exc.span or a.span)
                continue
            except ElabError as exc:
                self._err("E_UNSUPPORTED_EXPR", exc.message, exc.span or a.span)
                continue
            terms = rhs.terms
            if len(terms) != lhs.width:
                self._warn("W_WIDTH_MISMATCH", f"assign width mismatch: lhs is {lhs.width} bits, rhs is {len(terms)} bits (sized to lhs)", a.span)
                terms = _pad_bits(terms, lhs.width)
            for t, n in zip(terms, lhs.terms):
                if n[0] != "node":
                    self._err("E_UNSUPPORTED_EXPR", "assign lhs must be a net lvalue", a.span)
                    break
                self._add_driver(n[1], t)
        # instances
        seen_inst_names: dict[str, Span | None] = {}
        for ins in mod.instances:
            if ins.instance_name in seen_inst_names:
                self._err("E_DUP_INSTANCE", f"duplicate instance name '{ins.instance_name}' in module '{mod.name}'", ins.span)
            seen_inst_names[ins.instance_name] = ins.span
            child = self.modules.get(ins.module_type)
            if child is None:
                self._err("E_UNKNOWN_MODULE", f"unknown module '{ins.module_type}' (instance '{ins.instance_name}')", ins.span)
                continue
            overrides = self._eval_overrides(child, ins, scope)
            child_env = compute_param_env(child, overrides, self.sink)
            child_path = path + (ins.instance_name,)
            path_str = ".".join(child_path)
            is_wrapper = ins.module_type in self.wrapper_names
            if is_wrapper and ins.module_type in stack:
                self._err("E_RECURSIVE_INSTANCE", f"recursive instantiation of module '{ins.module_type}' at '{path_str}'", ins.span)
                continue
            self.instance_nodes.append(InstanceNodeInfo(
                path=child_path, parent_path=path, instance_name=ins.instance_name,
                module_type=ins.module_type, is_leaf=not is_wrapper,
                params=dict(overrides), order=self._inst_order, span=ins.span,
            ))
            self._inst_order += 1
            # create child port nodes
            child_sigs: dict[str, _Sig] = {}
            child_pwidths: dict[str, int] = {}
            leaf_info = None
            if not is_wrapper:
                leaf_info = LeafInfo(path_str, ins.module_type, ins.instance_name)
                try:
                    pinfo = compute_param_env(child, overrides, self.sink)
                    leaf_info.params = {p.name: pinfo.get(p.name, 0) for p in child.params if p.kind == "parameter"}
                except Exception:
                    pass
                self.leaf_instances[path_str] = leaf_info
            for port in child.ports:
                try:
                    msb, lsb, width = port_range(port, child_env)
                except ElabError as exc:
                    self._err("E_UNSUPPORTED_SV_PORT" if port.type_kind != "vector" else "E_WIDTH_UNRESOLVED",
                              f"{child.name}.{port.name}: {exc.message}", exc.span or port.span or ins.span)
                    msb, lsb, width = 0, 0, 1
                bits = self._new_sig(width)
                child_sigs[port.name] = _Sig(port.name, bits, msb, lsb)
                child_pwidths[port.name] = width
                if not is_wrapper:
                    for i, nid in enumerate(bits):
                        key = EndpointKey("leaf", path_str, port.name, i)
                        tag = _EndpointTag(key, port.direction, width, lsb, msb, child.name)
                        self._attach_tag(nid, tag)
                        self.path_to_endpoint_str[key] = f"{path_str}.{port.name}" if path_str else port.name
                    leaf_info.ports[port.name] = {"direction": port.direction, "width": width, "lsb": lsb, "msb": msb}
            # map connections to ports
            conn_map: dict[str, Any] = {}
            if ins.is_named or all(c.port_name is not None for c in ins.connections):
                for c in ins.connections:
                    pname = c.port_name or ""
                    if pname not in child_sigs:
                        self._err("E_UNKNOWN_PORT", f"unknown port '{pname}' on instance '{ins.instance_name}' of module '{child.name}'", c.span or ins.span)
                        continue
                    if pname in conn_map:
                        self._warn("W_DUP_PORT_CONNECTION", f"port '{pname}' of instance '{ins.instance_name}' connected more than once; first connection ignored", c.span or ins.span)
                    conn_map[pname] = c
            else:
                for ci, c in enumerate(ins.connections):
                    idx = c.positional_index if c.positional_index is not None else ci
                    if idx >= len(child.ports):
                        self._err("E_UNKNOWN_PORT", f"too many positional port connections on instance '{ins.instance_name}' of module '{child.name}'", c.span or ins.span)
                        continue
                    conn_map[child.ports[idx].name] = c
            for port in child.ports:
                c = conn_map.get(port.name)
                target_bits = child_sigs[port.name].bits
                if c is None:
                    continue
                try:
                    self._apply_connection(port.name, port.direction, target_bits, c.expr, scope, c.span or ins.span, child_path)
                except ElabError as exc:
                    self._err("E_UNSUPPORTED_EXPR", exc.message, exc.span or c.span or ins.span)
            if is_wrapper:
                self._elaborate_wrapper(child, child_path, child_sigs, child_env, stack + (child.name,), depth + 1)

    # ---- finalize --------------------------------------------------------
    def _finalize(self) -> FlatResult:
        # group node tags and drivers by UF root
        root_tags: dict[int, list[_EndpointTag]] = {}
        root_drivers: dict[int, list[tuple]] = {}
        root_of_nid: dict[int, int] = {}
        for nid in range(self.uf.next_id):
            r = self.uf.find(nid)
            root_of_nid[nid] = r
        for nid, tags in self.node_tags.items():
            r = root_of_nid[nid]
            root_tags.setdefault(r, []).extend(tags)
        for nid, drvs in self.node_drivers.items():
            r = root_of_nid[nid]
            root_drivers.setdefault(r, []).extend(drvs)
        # root driver map for resolve: list of driver terms per root
        # NOTE: drivers attached to different nodes in same root are aggregated; multi-driver handled below.
        memo: dict[int, Optional[tuple]] = {}
        visiting: set[int] = set()

        def root_has_inout(r: int) -> bool:
            return any(t.direction == "inout" for t in root_tags.get(r, []))

        def resolve_root(r: int) -> Optional[tuple]:
            if r in memo:
                return memo[r]
            if r in visiting:
                self._err("E_COMB_LOOP", "combinational loop / cyclic net dependency detected")
                return None
            visiting.add(r)
            drvs = root_drivers.get(r, [])
            tags = root_tags.get(r, [])
            src_tags = [t for t in tags if (t.key.kind == "leaf" and t.direction in ("output", "inout")) or (t.key.kind == "top" and t.direction in ("input", "inout"))]
            if drvs:
                resolved = [resolve_term(t) for t in drvs]
                if len(resolved) == 1:
                    out = resolved[0]
                else:
                    # multiple drivers: keep a deterministic canonical tuple if inout, else error at reporting stage
                    uniq = sorted(set(x for x in resolved if x is not None), key=repr)
                    out = uniq[0] if uniq else None
                visiting.discard(r)
                memo[r] = out
                return out
            if src_tags:
                # deterministic source pick; multiple real sources are reported separately
                src = sorted(src_tags, key=lambda t: t.key.sort_key())
                out = ("src", src[0].key)
                visiting.discard(r)
                memo[r] = out
                return out
            visiting.discard(r)
            memo[r] = None
            return None

        def resolve_term(t: tuple) -> Optional[tuple]:
            k = t[0]
            if k == "node":
                return resolve_root(root_of_nid[t[1]])
            if k == "const":
                return ("const", t[1])
            if k == "op":
                op = t[1]
                args = [resolve_term(a) for a in t[2]]
                if any(a is None for a in args):
                    return None
                # simplify constants
                if op == "~":
                    a = args[0]
                    return ("const", 1 - a[1]) if a[0] == "const" else ("op", "~", (a,))
                if op in ("&", "|", "^", "~^", "^~") and all(a[0] == "const" for a in args):
                    x = args[0][1]
                    if op == "&": y = args[1][1]; return ("const", x & y)
                    if op == "|": y = args[1][1]; return ("const", x | y)
                    if op == "^": y = args[1][1]; return ("const", x ^ y)
                    y = args[1][1]; return ("const", 1 - (x ^ y))
                if op in ("&", "|", "^", "~^", "^~"):
                    # commutative: sort operands for normalization
                    args = sorted(args, key=repr)
                return ("op", op, tuple(args))
            return None

        # First pass: resolve each root once
        for r in range(self.uf.next_id):
            if root_of_nid.get(r) == r:
                resolve_root(r)

        # reporting multi-driver / undriven / classes
        result = FlatResult()
        result.leaf_instances = self.leaf_instances
        result.instance_nodes = self.instance_nodes
        result.top_ports = self.top_ports
        result.endpoints = self.endpoints
        result.path_to_endpoint_str = self.path_to_endpoint_str

        sink_classes: dict[int, list[EndpointKey]] = {}
        inout_classes: dict[int, list[EndpointKey]] = {}
        for nid, tags in self.node_tags.items():
            r = root_of_nid[nid]
            # note: each root may contain multiple bits from same port/tag set; group unique keys
        # build classes from endpoints metadata keys via root lookup
        key_to_nid: dict[EndpointKey, int] = {}
        for nid, tags in self.node_tags.items():
            for t in tags:
                key_to_nid.setdefault(t.key, nid)
        key_root: dict[EndpointKey, int] = {k: root_of_nid[nid] for k, nid in key_to_nid.items()}
        for key, meta in self.endpoints.items():
            r = key_root[key]
            sink_classes.setdefault(r, []).append(key)
            if meta.direction == "inout":
                inout_classes.setdefault(r, []).append(key)
        result.net_classes = [sorted(v, key=lambda k: k.sort_key()) for _, v in sorted(sink_classes.items())]
        result.inout_groups = [sorted(v, key=lambda k: k.sort_key()) for _, v in sorted(inout_classes.items())]

        # multi-driver checks per root/bit
        # count drivers per root: evaluate each node's drivers count; source endpoint bits count as drivers too
        driver_count_by_root: dict[int, int] = {}
        for nid, drvs in self.node_drivers.items():
            r = root_of_nid[nid]
            driver_count_by_root[r] = driver_count_by_root.get(r, 0) + len(drvs)
        source_count_by_root: dict[int, int] = {}
        for key, meta in self.endpoints.items():
            r = key_root[key]
            if (meta.key.kind == "leaf" and meta.direction == "output") or (meta.key.kind == "top" and meta.direction == "input"):
                source_count_by_root[r] = source_count_by_root.get(r, 0) + 1
        for r, info in sorted(sink_classes.items()):
            if r not in root_tags:
                continue
            tags = root_tags[r]
            has_inout = any(t.direction == "inout" for t in tags)
            ndrv = driver_count_by_root.get(r, 0) + source_count_by_root.get(r, 0)
            if ndrv > 1:
                if has_inout:
                    # inout/tri-state driver semantics are outside integration validation
                    pass
                else:
                    self._err("E_MULTI_DRIVER", f"net has {ndrv} drivers (multiple-driver conflict)", self._first_span(r))
        # inout vs driver conflicts: an inout port connected to another driven net is allowed (tri-state), only warn

        # sink drivers for leaf input / top output / inout? fill all endpoint keys with resolved driver if root has driver; for sink endpoints
        for key, meta in self.endpoints.items():
            r = key_root[key]
            if meta.key.kind == "leaf" and meta.direction == "input":
                result.sink_drivers[key] = resolve_root(r)
            elif meta.key.kind == "top" and meta.direction == "output":
                result.sink_drivers[key] = resolve_root(r)
            elif meta.direction == "inout":
                result.sink_drivers[key] = None
            else:
                # sources: their own identity
                result.sink_drivers[key] = ("src", key)
        # undriven warnings (port-level aggregation)
        self._report_undriven(result, key_root)
        result.diagnostics = list(self.sink.items)
        return result

    def _first_span(self, root: int) -> Optional[Span]:
        return None

    def _report_undriven(self, result: FlatResult, key_root: dict[EndpointKey, int]) -> None:
        # Aggregate per-port undriven/used state across all bits.
        port_bits: dict[tuple[str, str, str], list[EndpointKey]] = {}
        for key, meta in self.endpoints.items():
            if meta.direction in ("output", "input"):
                port_bits.setdefault((meta.key.kind, meta.key.path, meta.key.port), []).append(key)
        for (kind, path, port), keys in sorted(port_bits.items()):
            keys_sorted = sorted(keys, key=lambda k: k.bit)
            if kind == "leaf":
                meta_dir = self.endpoints[keys_sorted[0]].direction
                if meta_dir == "input" and any(result.sink_drivers.get(k) is None for k in keys_sorted):
                    n_none = sum(1 for k in keys_sorted if result.sink_drivers.get(k) is None)
                    extra = "" if n_none == len(keys_sorted) else f" ({n_none}/{len(keys_sorted)} bits)"
                    self._warn("W_UNDRIVEN_INPUT", f"input port '{path}.{port}' is undriven{extra}")
            elif kind == "top" and self.endpoints[keys_sorted[0]].direction == "output":
                if any(result.sink_drivers.get(k) is None for k in keys_sorted):
                    self._warn("W_UNDRIVEN_OUTPUT", f"top output port '{port}' is undriven")
        root_has_sink: set[int] = set()
        for key, meta in self.endpoints.items():
            if (meta.key.kind == "leaf" and meta.direction == "input") or (meta.key.kind == "top" and meta.direction == "output") or meta.direction == "inout":
                root_has_sink.add(key_root[key])
        used_src: set[EndpointKey] = set()

        def walk_term(t) -> None:
            if t is None:
                return
            if t[0] == "src":
                used_src.add(t[1])
            elif t[0] == "op":
                for a in t[2]:
                    walk_term(a)

        for key, drv in result.sink_drivers.items():
            meta = self.endpoints.get(key)
            if meta and ((meta.key.kind == "leaf" and meta.direction == "input") or (meta.key.kind == "top" and meta.direction == "output")):
                walk_term(drv)
        # per-port: used if any bit is referenced by a driver or shares a root with sinks
        out_ports: dict[tuple[str, str], list[EndpointKey]] = {}
        for key, meta in self.endpoints.items():
            if meta.key.kind == "leaf" and meta.direction == "output":
                out_ports.setdefault((key.path, key.port), []).append(key)
        for (path, port), keys in sorted(out_ports.items()):
            used = any((k in used_src) or (key_root[k] in root_has_sink) for k in keys)
            if not used:
                self._warn("W_UNUSED_OUTPUT", f"output port '{path}.{port}' is not used")


def flatten_design(
    modules: dict[str, ModuleDecl],
    wrapper_names: set[str],
    top_module: str,
    sink: Optional[DiagSink] = None,
) -> FlatResult:
    sink = sink or DiagSink()
    fl = _Flattener(modules, wrapper_names, top_module, sink)
    res = fl.elaborate_top()
    res.diagnostics = list(sink.items)
    return res
