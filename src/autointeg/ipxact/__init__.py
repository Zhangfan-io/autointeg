# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""IP-XACT 2014 (IEEE 1685-2014) component export for autointeg projects.

Scope is intentionally limited to component descriptions for the generated
structural wrappers and the leaf IP modules referenced by a project.  No
design, design configuration, bus interface or address map generation is
performed here.
"""
from __future__ import annotations

from .component import collect_components
from .model import (
    IPXACT_2014_NS,
    IpxactComponent,
    IpxactFile,
    IpxactParameter,
    IpxactPort,
    ipxact_direction,
)
from .writer import render_component

__all__ = [
    "IPXACT_2014_NS",
    "IpxactComponent",
    "IpxactFile",
    "IpxactParameter",
    "IpxactPort",
    "collect_components",
    "ipxact_direction",
    "render_component",
]
