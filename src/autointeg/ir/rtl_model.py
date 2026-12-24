# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from ..diagnostics import Span
from .expr import Expr


def _span_dict(span: Optional[Span]) -> Optional[dict[str, Any]]:
    return span.to_dict() if span is not None else None


@dataclass
class ParamDecl:
    name: str
    kind: str = "parameter"          # parameter | localparam
    default: Optional[Expr] = None
    span: Optional[Span] = None


@dataclass
class PortDecl:
    name: str
    direction: str = "unknown"       # input | output | inout | unknown
    net_type: str = "wire"           # wire | reg | logic | ...
    range_expr: Optional[tuple[Expr, Expr]] = None   # (msb, lsb); None => 1 bit
    type_kind: str = "vector"        # vector | interface | unsupported
    type_text: str = ""
    span: Optional[Span] = None

    def range_text(self) -> str:
        from .expr import render_expr
        if self.range_expr is None:
            return ""
        return f"[{render_expr(self.range_expr[0])}:{render_expr(self.range_expr[1])}]"


@dataclass
class WireDecl:
    name: str
    net_type: str = "wire"
    range_expr: Optional[tuple[Expr, Expr]] = None
    span: Optional[Span] = None

    def range_text(self) -> str:
        from .expr import render_expr
        if self.range_expr is None:
            return ""
        return f"[{render_expr(self.range_expr[0])}:{render_expr(self.range_expr[1])}]"


@dataclass
class AssignDecl:
    lhs: Expr
    rhs: Expr
    span: Optional[Span] = None


@dataclass
class PortConn:
    port_name: Optional[str] = None
    positional_index: Optional[int] = None
    expr: Optional[Expr] = None          # None means empty/open connection
    span: Optional[Span] = None


@dataclass
class InstanceDecl:
    module_type: str
    instance_name: str
    parameter_overrides: dict[str, Expr] = field(default_factory=dict)
    parameter_overrides_positional: list[Expr] = field(default_factory=list)
    connections: list[PortConn] = field(default_factory=list)
    is_named: bool = True
    span: Optional[Span] = None
    type_text: str = ""


@dataclass
class BehavioralFeature:
    kind: str
    span: Optional[Span] = None


@dataclass
class ModuleDecl:
    name: str
    source_file: str = ""
    span: Optional[Span] = None
    language: str = "verilog"
    is_ansi: bool = True
    params: list[ParamDecl] = field(default_factory=list)
    ports: list[PortDecl] = field(default_factory=list)
    wires: list[WireDecl] = field(default_factory=list)
    assigns: list[AssignDecl] = field(default_factory=list)
    instances: list[InstanceDecl] = field(default_factory=list)
    behavioral_features: list[BehavioralFeature] = field(default_factory=list)
    unsupported_members: list[BehavioralFeature] = field(default_factory=list)

    def port(self, name: str) -> Optional[PortDecl]:
        for p in self.ports:
            if p.name == name:
                return p
        return None

    def param(self, name: str) -> Optional[ParamDecl]:
        for p in self.params:
            if p.name == name:
                return p
        return None

    @property
    def is_leaf_module(self) -> bool:
        return not self.instances and not self.assigns

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source_file": self.source_file,
            "span": _span_dict(self.span),
            "language": self.language,
            "is_ansi": self.is_ansi,
            "params": [
                {"name": p.name, "kind": p.kind, "default": p.default.to_dict() if p.default else None,
                 "span": _span_dict(p.span)}
                for p in self.params
            ],
            "ports": [
                {"name": p.name, "direction": p.direction, "net_type": p.net_type,
                 "range": [p.range_expr[0].to_dict(), p.range_expr[1].to_dict()] if p.range_expr else None,
                 "type_kind": p.type_kind, "type_text": p.type_text,
                 "span": _span_dict(p.span)}
                for p in self.ports
            ],
            "wires": [
                {"name": w.name, "net_type": w.net_type,
                 "range": [w.range_expr[0].to_dict(), w.range_expr[1].to_dict()] if w.range_expr else None,
                 "span": _span_dict(w.span)}
                for w in self.wires
            ],
            "assigns": [
                {"lhs": a.lhs.to_dict(), "rhs": a.rhs.to_dict(), "span": _span_dict(a.span)}
                for a in self.assigns
            ],
            "instances": [
                {
                    "module_type": ins.module_type,
                    "instance_name": ins.instance_name,
                    "parameter_overrides": {k: v.to_dict() for k, v in ins.parameter_overrides.items()},
                    "parameter_overrides_positional": [x.to_dict() for x in ins.parameter_overrides_positional],
                    "connections": [
                        {"port_name": c.port_name, "positional_index": c.positional_index,
                         "expr": c.expr.to_dict() if c.expr else None, "span": _span_dict(c.span)}
                        for c in ins.connections
                    ],
                    "is_named": ins.is_named,
                    "span": _span_dict(ins.span),
                    "type_text": ins.type_text,
                }
                for ins in self.instances
            ],
            "behavioral_features": [{"kind": f.kind, "span": _span_dict(f.span)} for f in self.behavioral_features],
            "unsupported_members": [{"kind": f.kind, "span": _span_dict(f.span)} for f in self.unsupported_members],
        }


@dataclass
class RTLModel:
    modules: dict[str, ModuleDecl] = field(default_factory=dict)

    def module(self, name: str) -> Optional[ModuleDecl]:
        return self.modules.get(name)
