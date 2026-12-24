# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from ..diagnostics import Span
from .expr import Expr, PathRef, render_expr


@dataclass
class TopPort:
    name: str
    direction: str
    range_expr: Optional[tuple[Expr, Expr]] = None
    net_type: str = "wire"
    span: Optional[Span] = None

    def width_expr_text(self) -> str:
        if self.range_expr is None:
            return ""
        return f"[{render_expr(self.range_expr[0])}:{render_expr(self.range_expr[1])}]"


@dataclass
class InstanceNode:
    instance_name: str
    module_name: str
    params: dict[str, Expr] = field(default_factory=dict)
    children: list["InstanceNode"] = field(default_factory=list)
    span: Optional[Span] = None

    @property
    def is_leaf(self) -> bool:
        return not self.children


@dataclass
class NetDecl:
    name: str
    range_expr: Optional[tuple[Expr, Expr]] = None
    kind: str = "wire"
    span: Optional[Span] = None


@dataclass
class ConnectionStmt:
    lhs: Expr                       # PathRef / Index / Slice of PathRef
    rhs: Expr
    lhs_raw: str = ""
    rhs_raw: str = ""
    scope: tuple[str, ...] = ()     # enclosing scope path parts (instance path under top)
    span: Optional[Span] = None


@dataclass
class ConfigModel:
    project: str = ""
    naming: str = "full"             # full | shortest (encapsulation local-name policy)
    config_path: str = ""
    root_dir: str = ""
    # rtl file sources (POSIX paths relative to root_dir)
    rtl_files: list[str] = field(default_factory=list)           # expanded list (filelist entries + explicit)
    rtl_explicit_files: list[str] = field(default_factory=list)  # `file "..."` entries only
    rtl_filelists: list[str] = field(default_factory=list)
    rtl_dirs: list[str] = field(default_factory=list)
    incdirs: list[str] = field(default_factory=list)
    defines: list[tuple[str, Optional[str]]] = field(default_factory=list)
    top_instance: str = ""
    top_module: str = ""
    top_ports: list[TopPort] = field(default_factory=list)
    hierarchy: list[InstanceNode] = field(default_factory=list)
    net_decls: list[NetDecl] = field(default_factory=list)
    connections: list[ConnectionStmt] = field(default_factory=list)
    included_files: list[str] = field(default_factory=list)

    def top_port(self, name: str) -> Optional[TopPort]:
        for p in self.top_ports:
            if p.name == name:
                return p
        return None

    def net_decl(self, name: str) -> Optional[NetDecl]:
        for n in self.net_decls:
            if n.name == name:
                return n
        return None
