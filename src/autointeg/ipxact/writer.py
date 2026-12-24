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

from .model import IPXACT_2014_NS, IpxactComponent

_XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>'
_INDENT = "  "


def _t(value: object) -> str:
    return escape(str(value))


def _line(depth: int, text: str) -> str:
    return _INDENT * depth + text


def render_component(component: IpxactComponent) -> str:
    """Render one component as deterministic UTF-8 XML text (LF, trailing newline)."""
    out: list[str] = [_XML_DECL]
    out.append(f'<ipxact:component xmlns:ipxact="{IPXACT_2014_NS}">')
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
