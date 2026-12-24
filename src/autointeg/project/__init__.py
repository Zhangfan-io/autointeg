# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Folder-driven path-based autointeg project model (public facade)."""
from __future__ import annotations

from .bootstrap import discover_rtl_sources, initialize_project
from .cfg import (
    ConnectStmtRaw,
    DesignFragment,
    DesignFragmentParser,
    IpStmt,
    PortStmt,
    WireStmt,
    parse_design_fragment,
    parse_expr_string,
)
from .expr_utils import (
    _base_ref,
    _eval_range_range,
    _expr_width,
    _prefix_lvalue,
    _selected_width,
    _unwrap_paren,
    literal_range,
)
from .fingerprint import project_content_sha256, project_fingerprint
from .model import ProjectDesign
from .paths import rel_posix
from .rtl_inputs import RtlInputs, load_rtl_inputs, resolve_decl_ports
from .types import ResolvedIp, ResolvedPort, TopPortDecl, TopUnit, TopWireDecl

__all__ = [
    "ConnectStmtRaw",
    "DesignFragment",
    "DesignFragmentParser",
    "IpStmt",
    "PortStmt",
    "ProjectDesign",
    "ResolvedIp",
    "ResolvedPort",
    "RtlInputs",
    "TopPortDecl",
    "TopUnit",
    "TopWireDecl",
    "WireStmt",
    "discover_rtl_sources",
    "initialize_project",
    "load_rtl_inputs",
    "parse_design_fragment",
    "parse_expr_string",
    "project_content_sha256",
    "project_fingerprint",
    "rel_posix",
    "resolve_decl_ports",
]
