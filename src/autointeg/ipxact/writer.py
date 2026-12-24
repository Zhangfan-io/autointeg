# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Deterministic IP-XACT 2014 component XML writer (stdlib only).

Output follows the IEEE 1685-2014 component schema:
``vendor, library, name, version, model?, fileSets?, parameters?``.

Vectors are emitted in the 2014 form::

    <ipxact:wire>
      <ipxact:direction>inout</ipxact:direction>
      <ipxact:vectors>
        <ipxact:vector>
          <ipxact:left>7</ipxact:left>
          <ipxact:right>0</ipxact:right>
        </ipxact:vector>
      </ipxact:vectors>
    </ipxact:wire>

(1685-2009 had a direct ``vector`` child; 1685-2014 wraps it in ``vectors``.)
Scalar ports (width 1) carry only the direction.
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from .model import (
    IPXACT_2014_NS,
    IPXACT_2022_NS,
    IpxactComponent,
    IpxactDesign,
    IpxactPortReference,
)

_XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>'
_INDENT = "  "


def _t(value: object) -> str:
    return escape(str(value))


def _attr(value: object) -> str:
    return escape(str(value), {'"': "&quot;"})


def _line(depth: int, text: str) -> str:
    return _INDENT * depth + text


def render_component(component: IpxactComponent) -> str:
    """Render one component as deterministic UTF-8 XML text (LF, trailing newline)."""
    out: list[str] = [_XML_DECL]
    namespace = component.namespace or IPXACT_2014_NS
    out.append(f'<ipxact:component xmlns:ipxact="{_attr(namespace)}">')
    out.append(_line(1, f"<ipxact:vendor>{_t(component.vendor)}</ipxact:vendor>"))
    out.append(_line(1, f"<ipxact:library>{_t(component.library)}</ipxact:library>"))
    out.append(_line(1, f"<ipxact:name>{_t(component.name)}</ipxact:name>"))
    out.append(_line(1, f"<ipxact:version>{_t(component.version)}</ipxact:version>"))

    if component.ports:
        out.append(_line(1, "<ipxact:model>"))
        out.append(_line(2, "<ipxact:ports>"))
        for port in component.ports:
            out.append(_line(3, "<ipxact:port>"))
            out.append(_line(4, f"<ipxact:name>{_t(port.name)}</ipxact:name>"))
            out.append(_line(4, "<ipxact:wire>"))
            out.append(_line(5, f"<ipxact:direction>{_t(port.direction)}</ipxact:direction>"))
            if port.width > 1:
                out.append(_line(5, "<ipxact:vectors>"))
                out.append(_line(6, "<ipxact:vector>"))
                out.append(_line(7, f"<ipxact:left>{port.left}</ipxact:left>"))
                out.append(_line(7, f"<ipxact:right>{port.right}</ipxact:right>"))
                out.append(_line(6, "</ipxact:vector>"))
                out.append(_line(5, "</ipxact:vectors>"))
            out.append(_line(4, "</ipxact:wire>"))
            out.append(_line(3, "</ipxact:port>"))
        out.append(_line(2, "</ipxact:ports>"))
        out.append(_line(1, "</ipxact:model>"))

    if component.files:
        out.append(_line(1, "<ipxact:fileSets>"))
        out.append(_line(2, "<ipxact:fileSet>"))
        out.append(_line(3, "<ipxact:name>rtl</ipxact:name>"))
        for f in component.files:
            out.append(_line(3, "<ipxact:file>"))
            out.append(_line(4, f"<ipxact:name>{_t(f.name)}</ipxact:name>"))
            out.append(_line(4, f"<ipxact:fileType>{_t(f.file_type)}</ipxact:fileType>"))
            out.append(_line(3, "</ipxact:file>"))
        out.append(_line(2, "</ipxact:fileSet>"))
        out.append(_line(1, "</ipxact:fileSets>"))

    if component.parameters:
        out.append(_line(1, "<ipxact:parameters>"))
        for param in component.parameters:
            out.append(_line(2, "<ipxact:parameter>"))
            out.append(_line(3, f"<ipxact:name>{_t(param.name)}</ipxact:name>"))
            out.append(_line(3, f"<ipxact:value>{_t(param.value)}</ipxact:value>"))
            out.append(_line(2, "</ipxact:parameter>"))
        out.append(_line(1, "</ipxact:parameters>"))

    out.append("</ipxact:component>")
    return "\n".join(out) + "\n"


def _render_port_reference(ref: IpxactPortReference, depth: int, out: list[str],
                           namespace: str) -> None:
    if ref.kind == "internal":
        ref_attr = "componentInstanceRef" if namespace == IPXACT_2022_NS else "componentRef"
        attrs = (f'{ref_attr}="{_attr(ref.component_ref or "")}" '
                 f'portRef="{_attr(ref.port_name)}"')
        tag = "internalPortReference"
    else:
        attrs = f'portRef="{_attr(ref.port_name)}"'
        tag = "externalPortReference"
    has_part_select = ref.left is not None and ref.right is not None
    if not has_part_select:
        out.append(_line(depth, f"<ipxact:{tag} {attrs}/>"))
        return
    out.append(_line(depth, f"<ipxact:{tag} {attrs}>"))
    out.append(_line(depth + 1, "<ipxact:partSelect>"))
    out.append(_line(depth + 2, "<ipxact:range>"))
    out.append(_line(depth + 3, f"<ipxact:left>{int(ref.left)}</ipxact:left>"))
    out.append(_line(depth + 3, f"<ipxact:right>{int(ref.right)}</ipxact:right>"))
    out.append(_line(depth + 2, "</ipxact:range>"))
    out.append(_line(depth + 1, "</ipxact:partSelect>"))
    out.append(_line(depth, f"</ipxact:{tag}>"))


def render_design(design: IpxactDesign) -> str:
    """Render one IP-XACT 2014 design (deterministic UTF-8 XML, LF, 2-space indent).

    Section order follows the IEEE 1685-2014 ``design`` sequence:
    ``vendor, library, name, version, componentInstances?, adHocConnections?``.
    """
    out: list[str] = [_XML_DECL]
    namespace = design.namespace or IPXACT_2014_NS
    out.append(f'<ipxact:design xmlns:ipxact="{_attr(namespace)}">')
    out.append(_line(1, f"<ipxact:vendor>{_t(design.vendor)}</ipxact:vendor>"))
    out.append(_line(1, f"<ipxact:library>{_t(design.library)}</ipxact:library>"))
    out.append(_line(1, f"<ipxact:name>{_t(design.name)}</ipxact:name>"))
    out.append(_line(1, f"<ipxact:version>{_t(design.version)}</ipxact:version>"))
    if design.instances:
        out.append(_line(1, "<ipxact:componentInstances>"))
        for inst in design.instances:
            out.append(_line(2, "<ipxact:componentInstance>"))
            out.append(_line(3, f"<ipxact:instanceName>{_t(inst.instance_name)}</ipxact:instanceName>"))
            out.append(_line(3, f'<ipxact:componentRef vendor="{_attr(design.vendor)}" '
                                f'library="{_attr(design.library)}" '
                                f'name="{_attr(inst.component_name)}" '
                                f'version="{_attr(design.version)}"/>'))
            out.append(_line(2, "</ipxact:componentInstance>"))
        out.append(_line(1, "</ipxact:componentInstances>"))
    if design.connections:
        out.append(_line(1, "<ipxact:adHocConnections>"))
        for conn in design.connections:
            out.append(_line(2, "<ipxact:adHocConnection>"))
            out.append(_line(3, f"<ipxact:name>{_t(conn.name)}</ipxact:name>"))
            if conn.tied_value is not None:
                out.append(_line(3, f"<ipxact:tiedValue>{int(conn.tied_value)}</ipxact:tiedValue>"))
            out.append(_line(3, "<ipxact:portReferences>"))
            for ref in conn.ports:
                _render_port_reference(ref, 4, out, namespace)
            out.append(_line(3, "</ipxact:portReferences>"))
            out.append(_line(2, "</ipxact:adHocConnection>"))
        out.append(_line(1, "</ipxact:adHocConnections>"))
    out.append("</ipxact:design>")
    return "\n".join(out) + "\n"
