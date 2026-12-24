# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Pure data model for IP-XACT 2014 component descriptions."""
from __future__ import annotations

from dataclasses import dataclass

IPXACT_2014_NS = "http://www.accellera.org/XMLSchema/IPXACT/1685-2014"

# autointeg port direction -> IP-XACT componentPortDirectionType
_DIRECTION_TO_IPXACT = {
    "input": "in",
    "output": "out",
    "inout": "inout",
}


def ipxact_direction(direction: str) -> str | None:
    """Map an RTL port direction to its IP-XACT wire direction, or None."""
    return _DIRECTION_TO_IPXACT.get(direction)


@dataclass(frozen=True)
class IpxactPort:
    """A wire port in ``IP-XACT 2014``: direction plus optional vector range.

    ``left``/``right`` correspond to the RTL ``msb``/``lsb``.  For a scalar
    port ``width == 1`` and no ``<ipxact:vectors>`` element is emitted.
    """

    name: str
    direction: str  # "in" | "out" | "inout"
    width: int
    left: int
    right: int


@dataclass(frozen=True)
class IpxactParameter:
    name: str
    value: str


@dataclass(frozen=True)
class IpxactFile:
    name: str
    file_type: str = "verilogSource"


@dataclass(frozen=True)
class IpxactComponent:
    vendor: str
    library: str
    name: str
    version: str
    ports: tuple[IpxactPort, ...] = ()
    parameters: tuple[IpxactParameter, ...] = ()
    files: tuple[IpxactFile, ...] = ()


@dataclass(frozen=True)
class IpxactPortReference:
    """Reference to a port of an instance or of the design boundary.

    ``left``/``right`` are ``None`` when the whole port participates in the
    connection; otherwise they form the IP-XACT ``partSelect/range``.
    """

    kind: str                       # "internal" | "external"
    port_name: str
    component_ref: str | None = None  # instanceName for internal references
    left: int | None = None
    right: int | None = None


@dataclass(frozen=True)
class IpxactConnection:
    name: str
    ports: tuple[IpxactPortReference, ...]
    tied_value: int | None = None    # 0 | 1 for tie-off connections


@dataclass(frozen=True)
class IpxactComponentInstance:
    instance_name: str
    component_name: str


@dataclass(frozen=True)
class IpxactDesign:
    vendor: str
    library: str
    name: str
    version: str
    instances: tuple[IpxactComponentInstance, ...] = ()
    connections: tuple[IpxactConnection, ...] = ()
