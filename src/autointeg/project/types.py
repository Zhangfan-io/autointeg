# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Core data types for path-based integration projects."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..diagnostics import Span
from ..ir import expr as E
from ..ir.config_model import ConfigModel
from ..ir.rtl_model import ModuleDecl, RTLModel


@dataclass
class ResolvedPort:
    name: str
    direction: str
    width: int
    msb: int
    lsb: int
    span: Optional[Span] = None

@dataclass
class ResolvedIp:
    top: str
    rel_path: tuple[str, ...]
    full_path: tuple[str, ...]
    module: str
    params: dict[str, E.Expr]
    rtl_file_str: str
    rtl_file: Optional[Path]
    span: Optional[Span]
    rtl_span: Optional[Span]
    source: str
    decl: Optional[ModuleDecl] = None
    ports: dict[str, ResolvedPort] = field(default_factory=dict)

@dataclass
class TopPortDecl:
    name: str
    direction: str
    range_expr: Optional[tuple[E.Expr, E.Expr]]
    msb: int
    lsb: int
    width: int
    span: Optional[Span]

@dataclass
class TopWireDecl:
    name: str
    range_expr: Optional[tuple[E.Expr, E.Expr]]
    msb: int
    lsb: int
    width: int
    span: Optional[Span]

@dataclass
class TopUnit:
    name: str
    cfg: Optional[ConfigModel]
    rtl_model: RTLModel
    diagnostics: list[Diagnostic] = field(default_factory=list)
    ip_files: list[Path] = field(default_factory=list)
    ip_modules: list[str] = field(default_factory=list)
    wrapper_names: dict[tuple[str, ...], str] = field(default_factory=dict)
    elab: Any = None
    flat: Any = None
