# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""IP-XACT 2014/2022 component verification against RTL-derived components.

Reads one IP-XACT 2014/2022 ``<ipxact:component>`` XML file, or recursively
scans a directory of ``*.xml`` files, and compares each component (matched by
component name) with the components derived from the project RTL (generated
wrappers + unique leaf IP modules via
:func:`autointeg.ipxact.component.collect_components`).

Checks:
  * missing RTL component in IP-XACT -> ``W_IPXACT_MISSING_COMPONENT`` (warning,
    or error with ``strict=True``)
  * missing / extra ports, direction mismatch, width/left/right mismatch ->
    ``E_IPXACT_MISMATCH`` (error)
  * missing parameter, non-matching literal parameter value ->
    ``W_IPXACT_PARAM_MISMATCH`` (warning, or error with ``strict=True``);
    non-literal IP-XACT values (e.g. ``WIDTH*2``) are skipped
  * malformed XML / malformed component -> ``E_IPXACT_PARSE``

Both IEEE 1685-2014 and 1685-2022 namespaces are recognised (regardless of the
prefix used in the document); XML ``design`` documents are ignored with an info
diagnostic ``I_IPXACT_SKIPPED_DESIGN``.  Vector ``left``/``right`` bounds may be
integer literals or literal component parameter references (e.g. ``DW``/``AW``
as emitted by regtools), resolved from the component's ``<parameters>`` before
comparison.  All XML parsing uses the standard library only.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..diagnostics import Diagnostic, DiagSink, Severity, SourceLoc, Span
from .component import IpxactComponent
from .model import IPXACT_2014_NS, IPXACT_2022_NS

SUPPORTED_NAMESPACES = (IPXACT_2014_NS, IPXACT_2022_NS)


def _q(ns: str, local: str) -> str:
    return f"{{{ns}}}{local}"


def _file_span(file: str, line: int = 1, col: int = 1) -> Span:
    loc = SourceLoc(file=file, line=max(1, int(line)), col=max(1, int(col)), offset=0)
    return Span(start=loc, end=loc)


@dataclass(frozen=True)
class IpxactPortSpec:
    name: str
    direction: str
    width: int
    left: int
    right: int


@dataclass(frozen=True)
class IpxactComponentSpec:
    vendor: str
    library: str
    name: str
    version: str
    ports: dict[str, IpxactPortSpec] = field(default_factory=dict)
    parameters: dict[str, str] = field(default_factory=dict)
    file: str = ""
    namespace: str = IPXACT_2014_NS


# ---------------------------------------------------------------------------
# Literal parsing
# ---------------------------------------------------------------------------

_DEC_RE = re.compile(r"^[+-]?\d(?:_?\d)*$")
_PREFIXED_RE = re.compile(r"^[+-]?0([xXoObB])([0-9a-fA-F_]+)$")
_VERILOG_RE = re.compile(r"^(?:\d+)?\s*'\s*[sS]?([bBoOdDhH])\s*([0-9a-fA-F_]+)$")


def parse_literal(text: Optional[str]) -> Optional[int]:
    """Parse an integer literal (decimal, 0x/0b/0o or Verilog sized literal).

    Returns ``None`` for non-literal values such as ``WIDTH*2``, identifiers
    or expressions; callers skip comparison for those.
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    try:
        if _DEC_RE.match(s):
            return int(s.replace("_", ""), 10)
        m = _PREFIXED_RE.match(s)
        if m:
            base = {"x": 16, "o": 8, "b": 2}[m.group(1).lower()]
            return int(s.replace("_", ""), base)
        m = _VERILOG_RE.match(s)
        if m:
            base = {"b": 2, "o": 8, "d": 10, "h": 16}[m.group(1).lower()]
            return int(m.group(2).replace("_", ""), base)
    except ValueError:
        return None
    return None


# ---------------------------------------------------------------------------
# Parsing IP-XACT 2014/2022 components
# ---------------------------------------------------------------------------

def _text(parent: ET.Element, local: str, ns: str) -> Optional[str]:
    el = parent.find(_q(ns, local))
    if el is None or el.text is None:
        return None
    value = el.text.strip()
    return value if value else None


_PARAM_REF_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _resolve_vector_bound(text: str, parameters: Optional[dict[str, str]] = None) -> Optional[int]:
    """Resolve a vector bound: integer literal, Verilog literal or parameter name.

    Regtools emits parameter names (``DW``/``AW``) in ``<left>/<right>`` when
    the RTL port range uses module parameters; substitute the component's
    literal parameter value so the range can be compared with RTL-resolved
    port bounds.
    """
    value = parse_literal(text)
    if value is not None:
        return value
    name = (text or "").strip()
    if parameters and _PARAM_REF_RE.match(name) and name in parameters:
        return parse_literal(parameters[name])
    return None


def _parse_port(port: ET.Element, file: str, ns: str, sink: DiagSink,
                parameters: Optional[dict[str, str]] = None) -> Optional[IpxactPortSpec]:
    name = _text(port, "name", ns)
    if not name:
        sink.error("E_IPXACT_PARSE", f"{file}: port is missing <ipxact:name>", _file_span(file))
        return None
    wire = port.find(_q(ns, "wire"))
    if wire is None:
        sink.error("E_IPXACT_PARSE",
                   f"{file}: port '{name}' has no <ipxact:wire> element (only wire ports are supported)",
                   _file_span(file))
        return None
    direction = _text(wire, "direction", ns)
    if not direction:
        sink.error("E_IPXACT_PARSE",
                   f"{file}: port '{name}' is missing <ipxact:direction>", _file_span(file))
        return None
    vectors = wire.findall(f"{_q(ns, 'vectors')}/{_q(ns, 'vector')}")
    if not vectors:
        width, left, right = 1, 0, 0
    elif len(vectors) > 1:
        sink.error("E_IPXACT_PARSE",
                   f"{file}: port '{name}' has {len(vectors)} vectors; multi-dimensional "
                   f"vectors are not supported", _file_span(file))
        return None
    else:
        vec = vectors[0]
        left_txt = (vec.findtext(_q(ns, "left")) or "").strip()
        right_txt = (vec.findtext(_q(ns, "right")) or "").strip()
        left = _resolve_vector_bound(left_txt, parameters)
        right = _resolve_vector_bound(right_txt, parameters)
        if left is None or right is None:
            sink.error("E_IPXACT_PARSE",
                       f"{file}: port '{name}' has non-integer vector range "
                       f"left='{left_txt}' right='{right_txt}' (not an integer literal "
                       f"or literal component parameter)", _file_span(file))
            return None
        if left < 0 or right < 0:
            sink.error("E_IPXACT_PARSE",
                       f"{file}: port '{name}' has negative vector range [{left}:{right}]",
                       _file_span(file))
            return None
        width = abs(left - right) + 1
    return IpxactPortSpec(name=name, direction=direction, width=width, left=left, right=right)


def _parse_parameters(root: ET.Element, file: str, ns: str, component_name: str,
                      sink: DiagSink) -> Optional[dict[str, str]]:
    params: dict[str, str] = {}
    bad = False
    for param_el in root.findall(f"{_q(ns, 'parameters')}/{_q(ns, 'parameter')}"):
        pname_el = param_el.find(_q(ns, "name"))
        pvalue_el = param_el.find(_q(ns, "value"))
        pname = (pname_el.text or "").strip() if pname_el is not None else ""
        if not pname:
            sink.error("E_IPXACT_PARSE",
                       f"{file}: component '{component_name}' has a parameter without a name",
                       _file_span(file))
            bad = True
            continue
        if pvalue_el is None:
            sink.error("E_IPXACT_PARSE",
                       f"{file}: component '{component_name}' parameter '{pname}' has no <ipxact:value>",
                       _file_span(file))
            bad = True
            continue
        if pname in params:
            sink.error("E_IPXACT_PARSE",
                       f"{file}: component '{component_name}' has duplicate parameter name '{pname}'",
                       _file_span(file))
            bad = True
            continue
        params[pname] = (pvalue_el.text or "").strip()
    if bad:
        return None
    return params


def _parse_component(root: ET.Element, file: str, ns: str,
                     sink: DiagSink) -> Optional[IpxactComponentSpec]:
    vlnv: dict[str, str] = {}
    missing: list[str] = []
    for key in ("vendor", "library", "name", "version"):
        value = _text(root, key, ns)
        if not value:
            missing.append(key)
        else:
            vlnv[key] = value
    if missing:
        sink.error("E_IPXACT_PARSE",
                   f"{file}: IP-XACT component is missing required VLNV element(s): "
                   f"{', '.join(missing)}", _file_span(file))
        return None

    params = _parse_parameters(root, file, ns, vlnv["name"], sink)
    if params is None:
        return None

    ports: dict[str, IpxactPortSpec] = {}
    bad = False
    for port_el in root.findall(f"{_q(ns, 'model')}/{_q(ns, 'ports')}/{_q(ns, 'port')}"):
        port = _parse_port(port_el, file, ns, sink, params)
        if port is None:
            bad = True
            continue
        if port.name in ports:
            sink.error("E_IPXACT_PARSE",
                       f"{file}: component '{vlnv['name']}' has duplicate port name "
                       f"'{port.name}'", _file_span(file))
            bad = True
            continue
        ports[port.name] = port
    if bad:
        return None

    return IpxactComponentSpec(
        vendor=vlnv["vendor"], library=vlnv["library"], name=vlnv["name"],
        version=vlnv["version"], ports=ports, parameters=params, file=file,
        namespace=ns,
    )


def _display_path(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.name


def load_ipxact_components(target: str | Path, sink: DiagSink) -> list[IpxactComponentSpec]:
    """Load IP-XACT 2014/2022 components from a single XML file or a directory tree.

    Directory scans recurse over ``*.xml`` (sorted by path) and may mix 2014
    and 2022 component documents.  XML parse and structure errors are reported
    as ``E_IPXACT_PARSE`` diagnostics; design documents are skipped with
    ``I_IPXACT_SKIPPED_DESIGN``.  Duplicate component names across files are
    reported as ``E_IPXACT_PARSE`` (first definition wins).
    """
    target_path = Path(target)
    if not target_path.exists():
        sink.error("E_FILE_NOT_FOUND", f"IP-XACT path not found: {target}")
        return []
    if target_path.is_file():
        files = [target_path]
        base = target_path.parent
    elif target_path.is_dir():
        files = sorted(
            (p for p in target_path.rglob("*") if p.is_file() and p.suffix.lower() == ".xml"),
            key=lambda p: p.relative_to(target_path).as_posix(),
        )
        base = target_path
    else:
        sink.error("E_IPXACT_PARSE", f"IP-XACT path is neither a file nor a directory: {target}")
        return []

    components: list[IpxactComponentSpec] = []
    by_name: dict[str, IpxactComponentSpec] = {}
    for path in files:
        display = _display_path(path, base)
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            pos = getattr(exc, "position", None) or (1, 1)
            sink.error("E_IPXACT_PARSE", f"{display}: invalid XML: {exc}",
                       _file_span(display, pos[0], pos[1]))
            continue
        except OSError as exc:
            sink.error("E_IPXACT_PARSE", f"{display}: cannot read XML file: {exc}", _file_span(display))
            continue

        tag = root.tag if isinstance(root.tag, str) else ""
        if not tag.startswith("{"):
            sink.error("E_IPXACT_PARSE",
                       f"{display}: root element <{tag}> is not in the IP-XACT 2014 namespace",
                       _file_span(display))
            continue
        ns, _, local = tag[1:].partition("}")
        if ns not in SUPPORTED_NAMESPACES:
            sink.error("E_IPXACT_PARSE",
                       f"{display}: unexpected namespace '{ns}' (expected one of: "
                       f"{', '.join(SUPPORTED_NAMESPACES)})",
                       _file_span(display))
            continue
        if local == "design":
            sink.add(Severity.INFO, "I_IPXACT_SKIPPED_DESIGN",
                     f"{display}: skipped IP-XACT design document (component verification only)",
                     _file_span(display))
            continue
        if local != "component":
            sink.error("E_IPXACT_PARSE",
                       f"{display}: root element <{local}> is not an IP-XACT 2014 component",
                       _file_span(display))
            continue

        spec = _parse_component(root, display, ns, sink)
        if spec is None:
            continue
        prev = by_name.get(spec.name)
        if prev is not None:
            sink.error("E_IPXACT_PARSE",
                       f"{display}: duplicate IP-XACT component '{spec.name}' "
                       f"(already defined in {prev.file})", _file_span(display))
            continue
        by_name[spec.name] = spec
        components.append(spec)
    return components


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

def _port_desc(p: IpxactPortSpec) -> str:
    return f"{p.direction} [{p.left}:{p.right}] ({p.width} bit)"


def _port_from_model(p: Any) -> IpxactPortSpec:
    return IpxactPortSpec(name=p.name, direction=p.direction, width=p.width,
                          left=p.left, right=p.right)


def verify_components(
    rtl_components: list[IpxactComponent],
    ipxact_components: list[IpxactComponentSpec],
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Compare RTL-derived components against parsed IP-XACT components by name."""
    by_name = {c.name: c for c in ipxact_components}
    details: list[dict[str, Any]] = []
    diagnostics: list[Diagnostic] = []

    def add_detail_diag(detail: dict[str, Any], severity: Severity, code: str, message: str,
                        file: Optional[str]) -> None:
        span = _file_span(file) if file else None
        diag = Diagnostic(severity, code, message, span)
        diagnostics.append(diag)
        issue = {"severity": severity.value, "code": code, "message": message}
        if file:
            issue["file"] = file
        detail["issues"].append(issue)

    missing_severity = Severity.ERROR if strict else Severity.WARNING
    param_severity = Severity.ERROR if strict else Severity.WARNING

    for rtl in rtl_components:
        detail: dict[str, Any] = {
            "name": rtl.name,
            "status": "ok",
            "file": None,
            "vendor": None,
            "library": None,
            "version": None,
            "issues": [],
        }
        details.append(detail)
        spec = by_name.get(rtl.name)
        if spec is None:
            add_detail_diag(
                detail, missing_severity, "W_IPXACT_MISSING_COMPONENT",
                f"component '{rtl.name}' is missing in IP-XACT input "
                f"(RTL component was not found)", None,
            )
            detail["status"] = "missing"
            continue

        detail.update({
            "file": spec.file, "vendor": spec.vendor,
            "library": spec.library, "version": spec.version,
        })
        expected_ports = {p.name: _port_from_model(p) for p in rtl.ports}
        actual_ports = spec.ports

        for name, exp in expected_ports.items():
            act = actual_ports.get(name)
            if act is None:
                add_detail_diag(
                    detail, Severity.ERROR, "E_IPXACT_MISMATCH",
                    f"component '{rtl.name}' port '{name}': expected {_port_desc(exp)}, "
                    f"actual missing", spec.file,
                )
                continue
            if act.direction != exp.direction:
                add_detail_diag(
                    detail, Severity.ERROR, "E_IPXACT_MISMATCH",
                    f"component '{rtl.name}' port '{name}': expected direction "
                    f"'{exp.direction}', actual '{act.direction}'", spec.file,
                )
            if (act.width, act.left, act.right) != (exp.width, exp.left, exp.right):
                add_detail_diag(
                    detail, Severity.ERROR, "E_IPXACT_MISMATCH",
                    f"component '{rtl.name}' port '{name}': expected range "
                    f"[{exp.left}:{exp.right}] ({exp.width} bit), actual range "
                    f"[{act.left}:{act.right}] ({act.width} bit)", spec.file,
                )
        for name, act in actual_ports.items():
            if name not in expected_ports:
                add_detail_diag(
                    detail, Severity.ERROR, "E_IPXACT_MISMATCH",
                    f"component '{rtl.name}' port '{name}': expected absent, "
                    f"actual {_port_desc(act)}", spec.file,
                )

        # Parameters: RTL-derived components only list default-evaluable
        # parameters; IP-XACT non-literal values are skipped.
        for exp_param in rtl.parameters:
            pname = exp_param.name
            if pname not in spec.parameters:
                add_detail_diag(
                    detail, param_severity, "W_IPXACT_PARAM_MISMATCH",
                    f"component '{rtl.name}' parameter '{pname}': expected "
                    f"'{exp_param.value}', actual missing", spec.file,
                )
                continue
            actual_raw = spec.parameters[pname]
            act_int = parse_literal(actual_raw)
            if act_int is None:
                # Non-literal IP-XACT value (expression/identifier): do not guess.
                continue
            exp_int = parse_literal(exp_param.value)
            mismatch = (act_int != exp_int) if exp_int is not None else (actual_raw != exp_param.value)
            if mismatch:
                add_detail_diag(
                    detail, param_severity, "W_IPXACT_PARAM_MISMATCH",
                    f"component '{rtl.name}' parameter '{pname}': expected "
                    f"'{exp_param.value}', actual '{actual_raw}'", spec.file,
                )

        if any(i["severity"] == Severity.ERROR.value for i in detail["issues"]):
            detail["status"] = "mismatch"

    return {"checked": len(rtl_components), "details": details, "diagnostics": diagnostics}


def verify_ipxact_components(
    rtl_components: list[IpxactComponent],
    target: str | Path,
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Load IP-XACT components from ``target`` (file or directory) and verify them."""
    sink = DiagSink()
    target_path = Path(target)
    if not target_path.exists():
        # Missing IP-XACT path is a fatal lookup error; do not also report every
        # RTL component as missing.
        load_ipxact_components(target, sink)
        return {
            "checked": len(rtl_components),
            "details": [],
            "diagnostics": list(sink.items),
        }
    parsed = load_ipxact_components(target, sink)
    parse_diags = list(sink.items)
    result = verify_components(rtl_components, parsed, strict=strict)
    diagnostics = parse_diags + list(result["diagnostics"])
    return {
        "checked": result["checked"],
        "details": result["details"],
        "diagnostics": diagnostics,
    }
