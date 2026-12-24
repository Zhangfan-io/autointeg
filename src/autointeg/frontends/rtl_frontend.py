# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""RTL frontend: wraps pyslang (the single SystemVerilog/Verilog parser).

Everything pyslang-specific lives in this module.  The rest of autointeg only
sees the normalized dataclasses in ``autointeg.ir.rtl_model`` and ``expr``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ..diagnostics import Diagnostic, DiagSink, Severity, SourceLoc, Span
from ..source import LineMap, read_source
from ..ir import expr as E
from ..ir.rtl_model import (
    AssignDecl,
    BehavioralFeature,
    InstanceDecl,
    ModuleDecl,
    ParamDecl,
    PortConn,
    PortDecl,
    RTLModel,
    WireDecl,
)

try:  # pyslang >= 11
    from pyslang.syntax import SyntaxTree, SyntaxNode
    from pyslang import parsing
    import pyslang as _pyslang
except Exception as exc:  # pragma: no cover - import error shown to user
    SyntaxTree = None  # type: ignore
    SyntaxNode = None  # type: ignore
    parsing = None  # type: ignore
    _pyslang = None
    _PYSLANG_IMPORT_ERROR = exc
else:
    _PYSLANG_IMPORT_ERROR = None


def _kind(node: Any) -> str:
    k = getattr(node, "kind", None)
    if k is None:
        return ""
    return str(k).split(".")[-1]


def _is_node(v: Any) -> bool:
    return SyntaxNode is not None and isinstance(v, SyntaxNode)


def _is_token(v: Any) -> bool:
    return parsing is not None and isinstance(v, parsing.Token)


def _tok_text(v: Any) -> str:
    if _is_token(v):
        t = v.rawText
        return t
    return ""


def _tok_is_missing(v: Any) -> bool:
    if _is_token(v):
        try:
            return bool(v.isMissing)
        except Exception:
            pass
    return True


def _get(obj: Any, name: str, default: Any = None) -> Any:
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _node_offsets(node: Any) -> tuple[int, int]:
    r = _get(node, "sourceRange")
    if r is not None:
        try:
            return int(r.start.offset), int(r.end.offset)
        except Exception:
            pass
    r = _get(node, "range")
    if r is not None:
        try:
            return int(r.start.offset), int(r.end.offset)
        except Exception:
            pass
    loc = _get(node, "location")
    if loc is not None:
        try:
            return int(loc.offset), int(loc.offset)
        except Exception:
            pass
    return 0, 0


def _node_text(node: Any, text: str) -> str:
    a, b = _node_offsets(node)
    a = max(0, min(a, len(text)))
    b = max(a, min(b, len(text)))
    return text[a:b]


def _span_of(node: Any, lines: LineMap, text: str) -> Optional[Span]:
    if node is None:
        return None
    try:
        a, b = _node_offsets(node)
        if a == 0 and b == 0 and _is_token(node) and _tok_is_missing(node):
            return None
        return lines.span(a, b)
    except Exception:
        return None


def _nodes(seq: Any) -> list[Any]:
    """Filter a pyslang CST list down to SyntaxNodes (drop separator tokens)."""
    if not seq:
        return []
    return [x for x in seq if _is_node(x)]


def _syntax_children(node: Any) -> list[Any]:
    """Return all direct child SyntaxNodes in field order (tokens skipped)."""
    out: list[Any] = []
    base = set(dir(SyntaxNode)) | {"kind", "parent"}
    try:
        names = [a for a in dir(node) if not a.startswith("_") and a not in base]
    except Exception:
        return out
    # preserve source order by offsets
    for a in names:
        v = _get(node, a)
        if _is_node(v):
            out.append(v)
        elif isinstance(v, list):
            for x in v:
                if _is_node(x):
                    out.append(x)
    out.sort(key=lambda n: _node_offsets(n)[0])
    return out


class _ExprConverter:
    WRAPPER_KINDS = {"SimplePropertyExpr", "SimpleSequenceExpr", "PropertyExpr", "SequenceExpr"}

    def __init__(self, text: str, lines: LineMap, sink: DiagSink) -> None:
        self.text = text
        self.lines = lines
        self.sink = sink

    def span(self, node: Any) -> Optional[Span]:
        return _span_of(node, self.lines, self.text)

    def unsupported(self, node: Any, reason: str) -> E.UnsupportedExpr:
        raw = _node_text(node, self.text).strip()
        sp = self.span(node)
        self.sink.error("E_UNSUPPORTED_EXPR", f"unsupported expression ({reason}): {raw!r}", sp)
        return E.UnsupportedExpr(raw=raw, reason=reason, span=sp)

    def convert(self, node: Any) -> E.Expr:
        if node is None:
            return E.UnsupportedExpr(raw="", reason="empty expression")
        kind = _kind(node)
        if kind in self.WRAPPER_KINDS:
            inner = _get(node, "expr")
            if inner is not None:
                return self.convert(inner)
            return self.unsupported(node, kind)
        # literals ---------------------------------------------------------
        if kind == "IntegerLiteralExpression":
            lit = _get(node, "literal")
            raw = _tok_text(lit) or _node_text(node, self.text)
            try:
                e = E.parse_verilog_literal(raw)
            except ValueError:
                return self.unsupported(node, f"integer literal {raw!r}")
            e.span = self.span(node)
            return e
        if kind in ("IntegerVectorExpression", "UnbasedUnsizedLiteralExpression", "BasedValueLiteral"):
            raw = _node_text(node, self.text).strip()
            try:
                e = E.parse_verilog_literal(raw)
            except ValueError:
                return self.unsupported(node, f"literal {raw!r}")
            e.span = self.span(node)
            return e
        # identifiers/selects ---------------------------------------------
        if kind == "IdentifierName":
            tok = _get(node, "identifier")
            name = _tok_text(tok) or _node_text(node, self.text).strip()
            return E.Ident(name=name, span=self.span(node))
        if kind == "IdentifierSelectName":
            tok = _get(node, "identifier")
            name = _tok_text(tok) or ""
            base: E.Expr = E.Ident(name=name, span=self.span(node))
            for sel in (_get(node, "selectors") or []):
                base = self._apply_selector(base, sel, node)
            return base
        if kind == "ScopedName":
            return self.unsupported(node, "scoped/package identifier")
        if kind == "EmptyIdentifierName":
            return self.unsupported(node, "empty identifier")
        # concatenation / replication ------------------------------------
        if kind == "ConcatenationExpression":
            items = [self.convert(x) for x in _nodes(_get(node, "expressions"))]
            return E.Concat(items=items, span=self.span(node))
        if kind in ("MultipleConcatenationExpression", "ReplicationExpression"):
            # pyslang may name the fields .size / .count and .concatenation / .expression
            count_node = _get(node, "size") or _get(node, "count") or _get(node, "repeat")
            inner = _get(node, "concatenation") or _get(node, "expression") or _get(node, "expr")
            if count_node is None:
                # sometimes first child is count, second is concatenation
                children = _syntax_children(node)
                if len(children) >= 2:
                    count_node, inner = children[0], children[1]
            if inner is not None and _kind(inner) == "ConcatenationExpression":
                items = [self.convert(x) for x in _nodes(_get(inner, "expressions"))]
            elif inner is not None:
                items = [self.convert(inner)]
            else:
                items = []
            cnt = self.convert(count_node) if count_node is not None else E.UnsupportedExpr(raw="", reason="replication count")
            return E.Replicate(count=cnt, items=items, span=self.span(node))
        # unary ------------------------------------------------------------
        if kind.startswith("PrefixUnary") or _get(node, "operatorToken") is not None and _get(node, "operand") is not None and _get(node, "left") is None:
            op = _tok_text(_get(node, "operatorToken"))
            operand = _get(node, "operand")
            if op in ("+", "-", "!", "~", "&", "|", "^", "~&", "~|", "~^", "^~"):
                return E.Unary(op=op, operand=self.convert(operand), span=self.span(node))
            return self.unsupported(node, f"unary operator {op!r}")
        # binary -----------------------------------------------------------
        if _get(node, "left") is not None and _get(node, "operatorToken") is not None and _get(node, "right") is not None:
            op = _tok_text(_get(node, "operatorToken"))
            if op in E.BINARY_PREC:
                return E.Binary(op=op, left=self.convert(_get(node, "left")), right=self.convert(_get(node, "right")), span=self.span(node))
            if op in ("=",):
                return self.unsupported(node, "assignment expression inside value")
            return self.unsupported(node, f"binary operator {op!r}")
        # conditional --------------------------------------------------------
        if kind in ("ConditionalExpression", "ConditionalPredicateExpression") or (_get(node, "predicate") is not None and _get(node, "left") is not None and _get(node, "right") is not None):
            cond = _get(node, "predicate") or _get(node, "condition")
            then_n = _get(node, "left")
            else_n = _get(node, "right")
            return E.Ternary(cond=self.convert(cond), then_expr=self.convert(then_n), else_expr=self.convert(else_n), span=self.span(node))
        # parentheses --------------------------------------------------------
        if kind in ("ParenthesizedExpression", "ParenthesizedExpressionSyntax"):
            inner = _get(node, "expression") or _get(node, "expr")
            if inner is None:
                ch = [c for c in _syntax_children(node)]
                inner = ch[0] if ch else None
            return E.Paren(expr=self.convert(inner), span=self.span(node))
        return self.unsupported(node, kind or "unknown expression kind")

    def _apply_selector(self, base: E.Expr, sel_node: Any, parent: Any) -> E.Expr:
        # ElementSelectSyntax -> .selector ; or direct BitSelect/RangeSelect
        selector = _get(sel_node, "selector") if _kind(sel_node) == "ElementSelect" else sel_node
        if selector is None:
            return self.unsupported(sel_node, "empty element select")
        sk = _kind(selector)
        if sk in ("BitSelect", "ElementSelect"):
            idx = _get(selector, "expr") or _get(selector, "selector")
            if sk == "ElementSelect" and idx is not None and _kind(idx) == "ElementSelect":
                return self._apply_selector(base, idx, parent)
            return E.Index(expr=base, index=self.convert(idx), span=self.span(parent))
        if sk in ("SimpleRangeSelect", "RangeSelect"):
            left = _get(selector, "left")
            right = _get(selector, "right")
            return E.Slice(expr=base, msb=self.convert(left), lsb=self.convert(right), span=self.span(parent))
        if sk in ("AscendingRangeSelect", "DescendingRangeSelect"):
            left = _get(selector, "left")
            right = _get(selector, "right")
            op = "+:" if sk == "AscendingRangeSelect" else "-:"
            return E.PartSelect(expr=base, base=self.convert(left), width_expr=self.convert(right), op=op, span=self.span(parent))
        if sk in ("PartSelect", "IndexedPartSelect"):
            return self.unsupported(parent, f"part select ({sk})")
        if sk in ("MemberAccess",):
            return self.unsupported(parent, "member access")
        return self.unsupported(parent, f"select ({sk})")


def _eval_range_from_dims(dims: Any, conv: _ExprConverter, node: Any) -> tuple[Optional[tuple[E.Expr, E.Expr]], bool, str]:
    """Return (range_expr, supported, reason) for a list of dimensions (packed)."""
    if not dims:
        return None, True, ""
    dim_list = list(dims)
    if len(dim_list) > 1:
        return None, False, "multi-dimensional packed array"
    d = dim_list[0]
    spec = _get(d, "specifier")
    if spec is None:
        return None, False, "unsupported dimension"
    sk = _kind(spec)
    if sk == "RangeDimensionSpecifier":
        selector = _get(spec, "selector")
        if _kind(selector) in ("SimpleRangeSelect", "RangeSelect"):
            left = _get(selector, "left")
            right = _get(selector, "right")
            if left is None or right is None:
                return None, False, "open/unbounded range"
            return (conv.convert(left), conv.convert(right)), True, ""
        return None, False, f"unsupported range selector ({_kind(selector)})"
    if sk in ("BitSelectDimensionSpecifier", "ArrayDimensionSpecifier"):
        return None, False, f"unsupported dimension specifier ({sk})"
    return None, False, f"unsupported dimension specifier ({sk})"


_INT_ATOM_WIDTHS = {
    "ByteType": 8, "ShortIntType": 16, "IntType": 32, "LongIntType": 64, "IntegerAtomType": 32,
}
_VECTOR_KEYWORDS = {"LogicType", "RegType", "BitType", "IntegerType", "IntegerVectorType", "ImplicitType"}


def _parse_type_node(data_type: Any, header_node: Any, conv: _ExprConverter, text: str) -> dict[str, Any]:
    """Parse a pyslang data type node into range/type metadata."""
    dt_kind = _kind(data_type) if data_type is not None else ""
    type_kind = "vector"
    type_text = _node_text(data_type, text).strip() if data_type is not None else ""
    range_expr: Optional[tuple[E.Expr, E.Expr]] = None
    reason = ""
    net_hint = ""
    dims_source = _get(data_type, "dimensions") if data_type is not None else None
    if dt_kind in ("InterfacePortHeader", "VirtualInterfaceType"):
        type_kind = "unsupported"; reason = f"interface port ({dt_kind})"
    elif dt_kind in ("NamedType", "ScopedType", "StructType", "UnionType", "EnumType"):
        type_kind = "unsupported"; reason = f"non-vector type ({dt_kind})"
    elif dt_kind in ("LogicType", "RegType", "BitType", "IntegerType", "IntegerVectorType", "ImplicitType", ""):
        kw = _tok_text(_get(data_type, "keyword")).strip() if data_type is not None else ""
        if kw and kw not in ("wire", "tri", "var"):
            net_hint = kw
        rng, ok, why = _eval_range_from_dims(dims_source, conv, header_node)
        if not ok:
            type_kind = "unsupported"; reason = why
        else:
            range_expr = rng
    elif dt_kind in _INT_ATOM_WIDTHS:
        kw = _tok_text(_get(data_type, "keyword")).strip()
        if kw and kw not in ("wire", "tri", "var"):
            net_hint = kw
        # int/shortint/... fixed width; explicit packed dims are rare and rejected if present
        if dims_source:
            rng, ok, why = _eval_range_from_dims(dims_source, conv, header_node)
            if ok:
                range_expr = rng
            else:
                type_kind = "unsupported"; reason = why
        else:
            w = _INT_ATOM_WIDTHS[dt_kind]
            range_expr = (E.IntLit(value=w - 1, width=None, base="d", raw=str(w - 1)), E.IntLit(value=0, width=None, base="d", raw="0"))
    else:
        type_kind = "unsupported"; reason = f"unsupported data type ({dt_kind or 'unknown'})"
    return {
        "range_expr": range_expr,
        "type_kind": type_kind,
        "type_text": type_text,
        "reason": reason,
        "net_hint": net_hint,
        "data_type_kind": dt_kind,
        "data_type_present": data_type is not None and (dt_kind not in ("ImplicitType",) or bool(_get(data_type, "dimensions"))),
    }


def _extract_type_info(header_node: Any, conv: _ExprConverter, text: str) -> dict[str, Any]:
    """Inspect a VariablePortHeaderSyntax / NetPortHeaderSyntax."""
    data_type = _get(header_node, "dataType")
    direction_tok = _get(header_node, "direction")
    direction = _tok_text(direction_tok).strip()
    net_type_tok = _get(header_node, "netType")
    net_type = _tok_text(net_type_tok).strip()
    var_tok = _get(header_node, "varKeyword")
    var_kw = _tok_text(var_tok).strip()
    info = _parse_type_node(data_type, header_node, conv, text)
    if info["type_kind"] == "unsupported":
        info["reason"] = info["reason"]
    if info["net_hint"] and not net_type:
        net_type = info["net_hint"]
    if var_kw and not net_type:
        net_type = "var"
    if not net_type:
        net_type = "wire"
    info.update({"direction": direction, "net_type": net_type})
    return info


def _declarator_name(decl: Any) -> tuple[str, bool, Span | None]:
    name_tok = _get(decl, "name")
    name = _tok_text(name_tok)
    dims = _get(decl, "dimensions")
    has_unpacked = bool(dims)
    return name, has_unpacked, None


def _extract_params(param_decls: Any, conv: _ExprConverter, lines: LineMap, text: str, sink: DiagSink) -> list[ParamDecl]:
    out: list[ParamDecl] = []
    for pd in _nodes(param_decls):
        if _kind(pd) == "TypeParameterDeclaration":
            for decl in _nodes(_get(pd, "declarators")):
                name_tok = _get(decl, "name")
                name = _tok_text(name_tok)
                if name:
                    out.append(ParamDecl(name=name, kind="type_parameter", default=None, span=_span_of(decl, lines, text)))
            continue
        kind_tok = _get(pd, "keyword")
        kw = _tok_text(kind_tok).strip()
        pkind = "localparam" if kw == "localparam" else "parameter"
        ptype = _get(pd, "type")
        # parameter type T = int (type parameter) is unsupported for width evaluation
        type_kw = _tok_text(_get(ptype, "keyword")).strip() if ptype is not None else ""
        for decl in _nodes(_get(pd, "declarators")):
            name_tok = _get(decl, "name")
            name = _tok_text(name_tok)
            if not name:
                continue
            init = _get(decl, "initializer")
            expr_node = _get(init, "expr") if init is not None else None
            default: Optional[E.Expr] = None
            if expr_node is not None:
                default = conv.convert(expr_node)
            if type_kw == "type" or _kind(ptype) == "TypeType":
                # Type parameters have no integer default; port types using them are resolved
                # through pyslang's semantic model when available.
                out.append(ParamDecl(name=name, kind="type_parameter", default=None, span=_span_of(decl, lines, text)))
                continue
            if default is None:
                sink.error("E_RTL_PARAM", f"parameter '{name}' has no default value", _span_of(decl, lines, text))
            out.append(ParamDecl(name=name, kind=pkind, default=default, span=_span_of(decl, lines, text)))
    return out


def _extract_ports_ansi(header_ports: Any, conv: _ExprConverter, lines: LineMap, text: str, sink: DiagSink,
                        semantic_widths: Optional[dict[str, int]] = None) -> list[PortDecl]:
    ports: list[PortDecl] = []
    prev: Optional[dict[str, Any]] = None
    for pnode in (_get(header_ports, "ports") or []):
        if not _is_node(pnode):
            continue
        pk = _kind(pnode)
        if not pk.endswith("AnsiPort"):
            continue
        header = _get(pnode, "header")
        decl = _get(pnode, "declarator")
        if pk == "ExplicitAnsiPort" or _get(pnode, "header") is None:
            # explicit ports like .name(expr) are not supported in integration
            sink.error("E_UNSUPPORTED_SV_PORT", f"explicit/concatenated port form ({pk}) is not supported", _span_of(pnode, lines, text))
            continue
        if header is None:
            info = {"direction": "", "net_type": "wire", "range_expr": None, "type_kind": "unsupported", "type_text": "", "reason": "no port header", "data_type_kind": "", "data_type_present": False}
        else:
            hk = _kind(header)
            if hk == "InterfacePortHeader":
                sink.error("E_UNSUPPORTED_SV_PORT", "SystemVerilog interface ports are not supported by autointeg wrapper generation", _span_of(pnode, lines, text))
                info = {"direction": "inout", "net_type": "wire", "range_expr": None, "type_kind": "unsupported", "type_text": _node_text(header, text).strip(), "reason": "interface port", "data_type_kind": "InterfacePortHeader", "data_type_present": True}
            else:
                info = _extract_type_info(header, conv, text)
        raw_direction = info["direction"]
        has_type = info["data_type_present"] or info["range_expr"] is not None or info["type_kind"] == "unsupported"
        if prev is not None and not raw_direction and not has_type:
            # full inherit (e.g. "input wire [7:0] a, b")
            info = dict(prev)
            direction = info["direction"]
        else:
            direction = raw_direction or (prev["direction"] if prev is not None else "")
        if not direction:
            direction = "unknown"
            sink.error("E_RTL_PORT", "port direction could not be determined", _span_of(pnode, lines, text))
        name_tok = _get(decl, "name") if decl is not None else None
        name = _tok_text(name_tok)
        dspan = _get(decl, "dimensions") if decl is not None else None
        type_kind = info["type_kind"]
        range_expr = info["range_expr"]
        if dspan:
            type_kind = "unsupported"
            if info["type_kind"] == "vector":
                sink.error("E_UNSUPPORTED_SV_PORT", f"unpacked array port '{name}' is not supported", _span_of(decl, lines, text))
        # pyslang semantic fallback: named typedef/struct/enum/parameter-type ports are plain
        # bit vectors once their resolved bit width is known.
        if type_kind == "unsupported" and semantic_widths and name in semantic_widths and info.get("data_type_kind") != "InterfacePortHeader" and not dspan:
            w = int(semantic_widths[name])
            if w > 0:
                type_kind = "vector"
                range_expr = (E.IntLit(value=w - 1, width=None, base="d", raw=str(w - 1)), E.IntLit(value=0, width=None, base="d", raw="0"))
        if type_kind == "unsupported":
            # avoid duplicate diagnostic for interface port
            if info.get("data_type_kind") != "InterfacePortHeader":
                sink.error("E_UNSUPPORTED_SV_PORT", f"port '{name}': {info.get('reason') or 'unsupported port type'}", _span_of(pnode, lines, text))
        port = PortDecl(
            name=name,
            direction=direction,
            net_type=info["net_type"],
            range_expr=range_expr,
            type_kind=type_kind,
            type_text=info["type_text"],
            span=_span_of(pnode, lines, text),
        )
        ports.append(port)
        prev = info
    return ports


def _extract_ports_nonansi(header_ports: Any, members: list[Any], conv: _ExprConverter, lines: LineMap, text: str, sink: DiagSink,
                            semantic_widths: Optional[dict[str, int]] = None) -> list[PortDecl]:
    order: list[str] = []
    for pnode in (_get(header_ports, "ports") or []):
        if not _is_node(pnode):
            continue
        # ImplicitNonAnsiPortSyntax etc: get name token
        name = ""
        for attr in ("name", "identifier", "port"):
            v = _get(pnode, attr)
            if _is_token(v) and _tok_text(v).strip():
                name = _tok_text(v).strip()
                break
        if not name:
            # pyslang wraps non-ANSI port names as expr=PortReferenceSyntax(name=Token)
            expr_node = _get(pnode, "expr")
            if expr_node is not None:
                for attr in ("name", "identifier"):
                    v = _get(expr_node, attr)
                    if _is_token(v) and _tok_text(v).strip():
                        name = _tok_text(v).strip()
                        break
        if not name:
            name = _node_text(pnode, text).strip().strip(",").strip()
        if name:
            order.append(name)
    decls: dict[str, PortDecl] = {}
    for mem in members:
        if _kind(mem) != "PortDeclaration":
            continue
        h = _get(mem, "header")
        info = _extract_type_info(h, conv, text) if h is not None else {"direction": "", "net_type": "wire", "range_expr": None, "type_kind": "unsupported", "type_text": "", "reason": "no header"}
        direction = info["direction"] or "unknown"
        for decl in (_get(mem, "declarators") or []):
            name_tok = _get(decl, "name")
            name = _tok_text(name_tok)
            if not name:
                continue
            rng = info["range_expr"]
            tk = info["type_kind"]
            if _get(decl, "dimensions"):
                tk = "unsupported"
                sink.error("E_UNSUPPORTED_SV_PORT", f"unpacked array port '{name}' is not supported", _span_of(decl, lines, text))
            if tk == "unsupported" and semantic_widths and name in semantic_widths and not _get(decl, "dimensions"):
                w = int(semantic_widths[name])
                if w > 0:
                    tk = "vector"
                    rng = (E.IntLit(value=w - 1, width=None, base="d", raw=str(w - 1)), E.IntLit(value=0, width=None, base="d", raw="0"))
            if tk == "unsupported":
                sink.error("E_UNSUPPORTED_SV_PORT", f"port '{name}': {info.get('reason') or 'unsupported port type'}", _span_of(decl, lines, text))
            decls[name] = PortDecl(name=name, direction=direction, net_type=info["net_type"], range_expr=rng, type_kind=tk, type_text=info["type_text"], span=_span_of(decl, lines, text))
    ports: list[PortDecl] = []
    for name in order:
        if name in decls:
            ports.append(decls.pop(name))
        else:
            sink.error("E_RTL_PORT", f"port '{name}' has no direction declaration", _span_of(header_ports, lines, text))
    # any leftover PortDeclaration names not in header are not ports of module; ignore
    return ports


def _extract_wire_decls(mem: Any, conv: _ExprConverter, lines: LineMap, text: str) -> list[WireDecl]:
    out: list[WireDecl] = []
    mk = _kind(mem)
    net_type = "wire"
    if mk == "NetDeclaration":
        net_type = _tok_text(_get(mem, "netType")).strip() or "wire"
        type_node = _get(mem, "type")
    else:  # DataDeclaration (logic/reg/bit ...)
        type_node = _get(mem, "type")
        net_type = _tok_text(_get(type_node, "keyword")).strip() or "logic"
    info = _parse_type_node(type_node, mem, conv, text) if type_node is not None else {"range_expr": None, "type_kind": "vector", "reason": ""}
    if info["type_kind"] == "unsupported":
        return out
    rng = info["range_expr"]
    for decl in _nodes(_get(mem, "declarators")):
        name = _tok_text(_get(decl, "name"))
        if not name:
            continue
        if not name:
            continue
        drng = rng
        if _get(decl, "dimensions"):
            # dimensions on declarator: packed dimensions (e.g. logic w [3:0] is unpacked; unsupported as wire)
            # Keep as unsupported by skipping; caller records unknown member text
            continue
        out.append(WireDecl(name=name, net_type=net_type, range_expr=drng, span=_span_of(decl, lines, text)))
    return out


def _extract_module(ms: Any, text: str, lines: LineMap, sink: DiagSink, parse_body: bool,
                    semantic_widths: Optional[dict[str, int]] = None) -> Optional[ModuleDecl]:
    kind = _kind(ms)
    if kind not in ("ModuleDeclaration",):
        return None
    header = _get(ms, "header")
    name_tok = _get(header, "name")
    name = _tok_text(name_tok)
    if not name:
        return None
    port_semantic_widths = (semantic_widths or {}).get(name) if semantic_widths else None
    conv = _ExprConverter(text, lines, sink)
    language = "systemverilog" if kind == "ModuleDeclaration" else "verilog"
    mod = ModuleDecl(name=name, source_file=lines.file, span=_span_of(ms, lines, text), language=language)
    # parameters
    params_node = _get(header, "parameters")
    if params_node is not None:
        mod.params.extend(_extract_params(_get(params_node, "declarations"), conv, lines, text, sink))
    # ports
    ports_node = _get(header, "ports")
    # Non-ANSI port directions live in module body port declarations, so those
    # declarations must be inspected even when only the header is requested.
    members = list(_get(ms, "members") or [])
    if ports_node is not None:
        pk = _kind(ports_node)
        if pk == "AnsiPortList":
            mod.is_ansi = True
            mod.ports = _extract_ports_ansi(ports_node, conv, lines, text, sink, semantic_widths=port_semantic_widths)
        elif pk == "NonAnsiPortList":
            mod.is_ansi = False
            mod.ports = _extract_ports_nonansi(ports_node, members, conv, lines, text, sink, semantic_widths=port_semantic_widths)
        else:
            mod.ports = []
    # Header-only parsing (leaf black boxes) still needs body-level parameter/localparam
    # declarations because non-ANSI headers may reference them in port widths.
    if not parse_body:
        # Body parameters are scanned only to resolve non-ANSI port widths. Unsupported
        # body-local expressions that never reach a port width must not fail the leaf;
        # if such a parameter is actually needed, port width evaluation reports it.
        quiet_conv = _ExprConverter(text, lines, DiagSink())
        for mem in _nodes(_get(ms, "members")):
            mk = _kind(mem)
            if mk == "ParameterDeclarationStatement":
                pd = _get(mem, "parameter")
                if _is_node(pd):
                    mod.params.extend(_extract_params([pd], quiet_conv, lines, text, DiagSink()))
            elif mk in ("ParameterDeclaration", "LocalParameterDeclaration"):
                mod.params.extend(_extract_params([mem], quiet_conv, lines, text, DiagSink()))
    # body declarations (parameters, ports for non-ANSI, wires, assigns, instances)
    if parse_body:
        for mem in _get(ms, "members") or []:
            mk = _kind(mem)
            if mk == "ParameterDeclarationStatement":
                pd = _get(mem, "parameter")
                if _is_node(pd):
                    mod.params.extend(_extract_params([pd], conv, lines, text, sink))
            elif mk in ("ParameterDeclaration", "LocalParameterDeclaration"):
                kw = _get(mem, "keyword")
                if kw is None:
                    kw = _get(mem, "localparam") or _get(mem, "parameter")
                mod.params.extend(_extract_params([mem], conv, lines, text, sink))
            elif mk == "PortDeclaration":
                continue
            elif mk in ("NetDeclaration", "DataDeclaration"):
                wires = _extract_wire_decls(mem, conv, lines, text)
                if wires:
                    mod.wires.extend(wires)
                else:
                    # could be typedef/data for typedef etc - is it a plain wire?
                    type_node = _get(mem, "type")
                    tk = _kind(type_node)
                    if tk not in ("ImplicitType",) and not any(_tok_text(_get(d, "name")) for d in (_get(mem, "declarators") or [])):
                        mod.unsupported_members.append(BehavioralFeature(kind=mk, span=_span_of(mem, lines, text)))
                    elif tk in ("NamedType", "StructType", "UntypedType"):
                        mod.unsupported_members.append(BehavioralFeature(kind=mk, span=_span_of(mem, lines, text)))
                    # logic/reg/wire with unpacked dims: just not supported as wire -> record
                    elif _get(mem, "declarators") is not None and not mk == "TypedefDeclaration":
                        # plain declarators maybe with unpacked dims: record unsupported
                        decs = _get(mem, "declarators") or []
                        if decs and any(_get(d, "dimensions") for d in decs):
                            mod.unsupported_members.append(BehavioralFeature(kind=mk, span=_span_of(mem, lines, text)))
            elif mk == "TypedefDeclaration":
                # typedefs inside module are allowed for leaf; for wrapper they make it non-structural/unsupported
                mod.unsupported_members.append(BehavioralFeature(kind=mk, span=_span_of(mem, lines, text)))
            elif mk == "ContinuousAssign":
                for a in (_get(mem, "assignments") or []):
                    left = _get(a, "left")
                    right = _get(a, "right")
                    if left is None or right is None:
                        sink.error("E_UNSUPPORTED_EXPR", "unsupported continuous assign form", _span_of(mem, lines, text))
                        continue
                    mod.assigns.append(AssignDecl(lhs=conv.convert(left), rhs=conv.convert(right), span=_span_of(a, lines, text)))
            elif mk == "HierarchyInstantiation":
                type_tok = _get(mem, "type")
                module_type = _tok_text(type_tok).strip()
                if not module_type:
                    # scoped interface instances or special types are unsupported
                    mod.unsupported_members.append(BehavioralFeature(kind="HierarchyInstantiation:" + _node_text(mem, text).strip()[:40], span=_span_of(mem, lines, text)))
                    continue
                named_over: dict[str, E.Expr] = {}
                pos_over: list[E.Expr] = []
                params_assignment = _get(mem, "parameters")
                if params_assignment is not None:
                    for pa in _nodes(_get(params_assignment, "parameters")):
                        pk = _kind(pa)
                        expr_node = _get(pa, "expr")
                        if expr_node is None:
                            children = [c for c in _syntax_children(pa) if _kind(c) not in ("NamedParamAssignment",)]
                            expr_node = _get(pa, "expression")
                        if expr_node is None:
                            # maybe named assignment contains inner?
                            sub = [c for c in _syntax_children(pa)]
                            if len(sub) == 1:
                                expr_node = sub[0]
                        if expr_node is None:
                            sink.error("E_UNSUPPORTED_EXPR", f"cannot parse parameter override in {module_type} instance", _span_of(pa, lines, text))
                            continue
                        ex = conv.convert(expr_node)
                        if pk == "NamedParamAssignment":
                            pn = _tok_text(_get(pa, "name"))
                            named_over[pn] = ex
                        else:
                            pos_over.append(ex)
                for inst in _nodes(_get(mem, "instances")):
                    decl = _get(inst, "decl")
                    name_tok = _get(decl, "name") if decl is not None else _get(inst, "name")
                    inst_name = _tok_text(name_tok)
                    if decl is not None and _get(decl, "dimensions"):
                        sink.error("E_UNSUPPORTED_SV_PORT", f"instance array '{inst_name}' is not supported", _span_of(inst, lines, text))
                    conns: list[PortConn] = []
                    any_named = False
                    any_ordered = False
                    for ci, c in enumerate(_nodes(_get(inst, "connections"))):
                        ck = _kind(c)
                        if ck == "NamedPortConnection":
                            any_named = True
                            pname = _tok_text(_get(c, "name"))
                            expr_node = _get(c, "expr")
                            expr = conv.convert(expr_node) if expr_node is not None else None
                            conns.append(PortConn(port_name=pname, expr=expr, span=_span_of(c, lines, text)))
                        elif ck == "OrderedPortConnection":
                            any_ordered = True
                            expr_node = _get(c, "expr") or _get(c, "expression")
                            if expr_node is None:
                                ch = _syntax_children(c)
                                expr_node = ch[0] if ch else None
                            expr = conv.convert(expr_node) if expr_node is not None else None
                            conns.append(PortConn(positional_index=len(conns), expr=expr, span=_span_of(c, lines, text)))
                        elif ck == "EmptyPortConnection":
                            any_ordered = True
                            conns.append(PortConn(positional_index=len(conns), expr=None, span=_span_of(c, lines, text)))
                        elif ck == "WildcardPortConnection":
                            sink.error("E_UNSUPPORTED_EXPR", "wildcard port connection '.*' is not supported", _span_of(c, lines, text))
                        else:
                            sink.error("E_UNSUPPORTED_EXPR", f"unsupported port connection ({ck})", _span_of(c, lines, text))
                    mod.instances.append(
                        InstanceDecl(
                            module_type=module_type,
                            instance_name=inst_name,
                            parameter_overrides=named_over,
                            parameter_overrides_positional=pos_over,
                            connections=conns,
                            is_named=not any_ordered,
                            span=_span_of(inst, lines, text),
                            type_text=module_type,
                        )
                    )
            elif mk in ("ModuleDeclaration",):
                continue
            else:
                # behavioral or unknown structural member: record
                feat = BehavioralFeature(kind=mk, span=_span_of(mem, lines, text))
                if mk.startswith(("Always", "Initial", "Final", "Generate", "Function", "Task", "Specify", "Assert", "Property", "Sequence", "Clocking", "Covergroup", "Class", "Import", "Export", "Defparam", "Bind")):
                    mod.behavioral_features.append(feat)
                else:
                    mod.unsupported_members.append(feat)
    return mod


def _semantic_port_width_map(trees: list[Any]) -> dict[str, dict[str, int]]:
    """Use pyslang's elaborated semantic model to resolve port bit widths for named
    SystemVerilog types (typedef/struct packed/enum/parameter type).

    Returns {module_name: {port_name: bit_width}}. Failures are non-fatal: syntax-level
    extraction still handles all ordinary vector ports.
    """
    result: dict[str, dict[str, int]] = {}
    if not trees:
        return result
    try:
        from pyslang.ast import Compilation  # type: ignore
    except Exception:
        return result
    try:
        comp = Compilation()
        for t in trees:
            comp.addSyntaxTree(t)
        root = comp.getRoot()
        for inst in root.topInstances:
            try:
                mname = inst.name
                body = inst.body
                ports = list(body.portList)
            except Exception:
                continue
            widths: dict[str, int] = {}
            for p in ports:
                try:
                    pname = p.name
                    typ = getattr(p, "type", None)
                    if typ is None:      # interface ports etc.
                        continue
                    bw = int(typ.bitWidth)
                except Exception:
                    continue
                if bw > 0:
                    widths[pname] = bw
            if widths:
                result[mname] = widths
    except Exception:
        return result
    return result


def _parse_tree(
    tree: Any,
    text: str,
    lines: LineMap,
    sink: DiagSink,
    parse_body: bool,
    semantic_widths: dict[str, dict[str, int]],
) -> tuple[RTLModel, list[Diagnostic]]:
    model = RTLModel()
    # map syntax/preprocessor diagnostics
    engine = None
    try:
        engine = _pyslang.DiagnosticEngine(tree.sourceManager)
    except Exception:
        engine = None
    for d in tree.diagnostics:
        try:
            code_obj = getattr(d, "code", None)
            code_name = str(code_obj).replace("DiagCode(", "").replace(")", "") if code_obj is not None else "SyntaxError"
            msg = ""
            if engine is not None:
                try:
                    msg = engine.formatMessage(d)
                except Exception:
                    msg = ""
            if not msg:
                msg = f"syntax diagnostic: {code_name}"
            # pyslang emits cosmetic warnings (e.g. missing newline at EOF) when parsing
            # real source paths; they are not RTL integration diagnostics.
            if "no newline at end of file" in msg.lower():
                continue
            loc = getattr(d, "location", None)
            sp = None
            if loc is not None:
                try:
                    out = int(loc.offset)
                    # try get a range from d.ranges if available
                    end = out
                    try:
                        rs = list(getattr(d, "ranges", []) or [])
                        if rs:
                            r0 = rs[0]
                            a, b = int(r0.start.offset), int(r0.end.offset)
                            out, end = a, max(b, a)
                    except Exception:
                        pass
                    sp = lines.span(out, end)
                except Exception:
                    sp = None
            is_err = True
            try:
                is_err = bool(d.isError())
            except Exception:
                pass
            sink.add(Severity.ERROR if is_err else Severity.WARNING, f"E_RTL_SYNTAX" if is_err else f"W_RTL_DIAG", msg, sp)
        except Exception as exc:  # pragma: no cover
            sink.error("E_RTL_SYNTAX", f"pyslang diagnostic: {d!r} ({exc})")
    # pyslang SyntaxTree.fromText may wrap source in CompilationUnitSyntax root.
    root = tree.root
    definitions: list[Any] = []
    rk = _kind(root)
    if rk in ("CompilationUnit",):
        definitions = list(_get(root, "members") or [])
    else:
        definitions = [root]
    for d in definitions:
        mk = _kind(d)
        if mk == "ModuleDeclaration":
            try:
                mod = _extract_module(d, text, lines, sink, parse_body=parse_body, semantic_widths=semantic_widths)
            except Exception as exc:  # defensive: malformed AST shapes
                sink.error("E_RTL_PARSE", f"internal error while extracting module: {exc}", _span_of(d, lines, text))
                mod = None
            if mod is not None:
                if mod.name in model.modules:
                    # duplicate inside same file
                    sink.error("E_DUP_MODULE", f"duplicate module definition '{mod.name}'", mod.span)
                model.modules[mod.name] = mod
    return model, sink.items


def _make_preprocess_bag(include_paths: Optional[list[str]] = None,
                         defines: Optional[list[tuple[str, Optional[str]]]] = None) -> Any:
    if not include_paths and not defines:
        return None
    try:
        bag = _pyslang.Bag()
        po = _pyslang.parsing.PreprocessorOptions()
        if include_paths:
            po.additionalIncludePaths = [str(Path(p).resolve()) for p in include_paths]
        if defines:
            vals = []
            for name, val in defines:
                if val is None or val == "":
                    vals.append(str(name))
                else:
                    vals.append(f"{name}={val}")
            po.predefines = vals
        bag.preprocessorOptions = po
        return bag
    except Exception:
        return None


def parse_rtl_text(
    text: str,
    lines: LineMap,
    sink: Optional[DiagSink] = None,
    parse_body: bool = True,
    semantic_knowledge: Optional[dict[str, dict[str, int]]] = None,
    include_paths: Optional[list[str]] = None,
    defines: Optional[list[tuple[str, Optional[str]]]] = None,
    source_path: Optional[str] = None,
) -> tuple[RTLModel, list[Diagnostic]]:
    sink = sink or DiagSink()
    if SyntaxTree is None:
        sink.error("E_ENV_PYSLANG", f"pyslang is not available: {_PYSLANG_IMPORT_ERROR}")
        return RTLModel(), sink.items
    incs = list(include_paths or [])
    if source_path:
        parent = str(Path(source_path).resolve().parent)
        if parent not in [str(Path(x).resolve()) for x in incs]:
            incs.append(parent)
    bag = _make_preprocess_bag(incs, defines)
    try:
        if bag is not None or source_path is not None:
            sm = _pyslang.SourceManager()
            name = Path(source_path).name if source_path else lines.file
            tree = SyntaxTree.fromText(text, sm, name=name, path=source_path or lines.file, options=bag) if bag is not None else SyntaxTree.fromText(text, sm, name=name, path=source_path or lines.file)
        else:
            tree = SyntaxTree.fromText(text)
    except Exception as exc:
        sink.error("E_RTL_SYNTAX", f"pyslang failed to parse '{lines.file}': {exc}")
        return RTLModel(), sink.items
    sem = semantic_knowledge if semantic_knowledge is not None else _semantic_port_width_map([tree])
    return _parse_tree(tree, text, lines, sink, parse_body, sem)


def parse_rtl_file(
    path: str | Path,
    root: Optional[str | Path] = None,
    sink: Optional[DiagSink] = None,
    parse_body: bool = True,
    include_paths: Optional[list[str]] = None,
    defines: Optional[list[tuple[str, Optional[str]]]] = None,
) -> tuple[RTLModel, list[Diagnostic]]:
    sink = sink or DiagSink()
    p = Path(path)
    try:
        text, lines = read_source(p, Path(root).resolve() if root is not None else None)
    except OSError as e:
        sink.error("E_FILE_NOT_FOUND", str(e))
        return RTLModel(), sink.items
    return parse_rtl_text(text, lines, sink, parse_body=parse_body,
                          include_paths=include_paths, defines=defines,
                          source_path=str(p.resolve()))


def parse_rtl_files(
    specs: list[tuple[Path, bool]],
    root: Path,
    sink: Optional[DiagSink] = None,
    include_paths: Optional[list[str]] = None,
    defines: Optional[list[tuple[str, Optional[str]]]] = None,
) -> tuple[RTLModel, list[Diagnostic]]:
    """Parse multiple files. specs = [(path, parse_body), ...]. Later duplicates are errors."""
    sink = sink or DiagSink()
    model = RTLModel()
    if SyntaxTree is None:
        sink.error("E_ENV_PYSLANG", f"pyslang is not available: {_PYSLANG_IMPORT_ERROR}")
        return model, sink.items
    # Read all sources and build syntax trees first so pyslang can resolve cross-file
    # packages/typedefs for SV port width semantics. A shared SourceManager avoids
    # duplicate-buffer conflicts and lets include directives resolve from source paths.
    loaded: list[tuple[Path, bool, str, LineMap, Any]] = []
    sm = _pyslang.SourceManager()
    incs = list(include_paths or [])
    inc_set = {str(Path(x).resolve()) for x in incs}
    for path, _pb in specs:
        parent = str(Path(path).resolve().parent)
        if parent not in inc_set:
            inc_set.add(parent)
            incs.append(parent)
    bag = _make_preprocess_bag(incs, defines)
    for path, parse_body in specs:
        p = Path(path)
        try:
            text, lines = read_source(p, Path(root).resolve())
        except OSError as e:
            sink.error("E_FILE_NOT_FOUND", str(e))
            continue
        try:
            if bag is not None:
                tree = SyntaxTree.fromText(text, sm, name=p.name, path=str(p.resolve()), options=bag)
            else:
                tree = SyntaxTree.fromText(text, sm, name=p.name, path=str(p.resolve()))
        except Exception as exc:
            sink.error("E_RTL_SYNTAX", f"pyslang failed to parse '{p.name}': {exc}")
            continue
        loaded.append((p, parse_body, text, lines, tree))
    sem = _semantic_port_width_map([x[4] for x in loaded])
    for path, parse_body, text, lines, tree in loaded:
        m, diags = _parse_tree(tree, text, lines, DiagSink(), parse_body, sem)
        sink.extend(diags)
        for name, mod in m.modules.items():
            if name in model.modules:
                sink.error(
                    "E_DUP_MODULE",
                    f"module '{name}' is defined more than once (also in {model.modules[name].source_file})",
                    mod.span,
                )
                continue
            model.modules[name] = mod
    return model, sink.items
