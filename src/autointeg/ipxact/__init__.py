# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""IP-XACT 2014 (IEEE 1685-2014) component and design export for autointeg.

Scope is intentionally limited to component descriptions for the generated
structural wrappers and the leaf IP modules referenced by a project, plus one
top-level design per project top (component instances + lossless ad-hoc
connections).  No bus interfaces, address maps, design configurations or
import are performed here.
"""
from __future__ import annotations

from .component import collect_components
from .design import collect_designs
from .model import (
    IPXACT_2014_NS,
    IpxactComponent,
    IpxactComponentInstance,
    IpxactConnection,
    IpxactDesign,
    IpxactFile,
    IpxactParameter,
    IpxactPort,
    IpxactPortReference,
    ipxact_direction,
)
from .writer import render_component, render_design

__all__ = [
    "IPXACT_2014_NS",
    "IpxactComponent",
    "IpxactComponentInstance",
    "IpxactConnection",
    "IpxactDesign",
    "IpxactFile",
    "IpxactParameter",
    "IpxactPort",
    "IpxactPortReference",
    "collect_components",
    "collect_designs",
    "ipxact_direction",
    "render_component",
    "render_design",
]
