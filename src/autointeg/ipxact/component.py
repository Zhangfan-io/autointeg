# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Collect IP-XACT 2014 component models from an elaborated project.

Component sources:

* one component per generated wrapper in ``TopUnit.elab.wrapper_modules``
  (including the top-level wrapper stored under the empty prefix ``()``);
* one component per unique leaf IP module referenced by ``ProjectDesign.ips``
  (deduplicated by module name, in first-seen order).

The collection is pure: diagnostics are reported through the ``DiagSink`` and
no files are written here.
"""
from __future__ import annotations

from typing import Optional

from ..diagnostics import DiagSink, Span
from ..ir import expr as E
from ..ir.rtl_model import ModuleDecl
from ..project.model import ProjectDesign
from ..project.types import ResolvedIp, TopUnit
from .model import (
    IpxactComponent,
    IpxactFile,
    IpxactParameter,
    IpxactPort,
    ipxact_direction,
    ipxact_namespace,
)


def _eval_dim(expr: E.Expr, what: str, span: Optional[Span], sink: DiagSink) -> Optional[int]:
    try:
        return E.eval_const(expr, {})
    except E.ConstEvalError as exc:
        sink.error("E_IPXACT_WIDTH_UNRESOLVED",
                   f"cannot resolve IP-XACT port width for {what}: {exc}", span)
        return None


def _wrapper_ports(mod: ModuleDecl, sink: DiagSink) -> list[IpxactPort]:
    ports: list[IpxactPort] = []
    for pd in mod.ports:
        direction = ipxact_direction(pd.direction)
        if direction is None:
            sink.error("E_IPXACT_PORT_DIRECTION",
                       f"wrapper module '{mod.name}' port '{pd.name}' has unsupported direction "
                       f"'{pd.direction}'", pd.span)
            continue
        if pd.range_expr is None:
            ports.append(IpxactPort(pd.name, direction, 1, 0, 0))
            continue
        what = f"wrapper module '{mod.name}' port '{pd.name}'"
        left = _eval_dim(pd.range_expr[0], what, pd.span, sink)
        right = _eval_dim(pd.range_expr[1], what, pd.span, sink)
        if left is None or right is None:
            continue
        if left < right or right < 0:
            sink.error("E_IPXACT_WIDTH_UNRESOLVED",
                       f"unsupported range [{left}:{right}] for {what}", pd.span)
            continue
        ports.append(IpxactPort(pd.name, direction, left - right + 1, left, right))
    return ports


def _resolved_ports(ip: ResolvedIp, sink: DiagSink) -> list[IpxactPort]:
    ports: list[IpxactPort] = []
    for rp in ip.ports.values():
        direction = ipxact_direction(rp.direction)
        if direction is None:
            sink.error("E_IPXACT_PORT_DIRECTION",
                       f"IP module '{ip.module}' port '{rp.name}' has unsupported direction "
                       f"'{rp.direction}'", rp.span)
            continue
        if rp.width <= 0 or rp.msb < rp.lsb or rp.lsb < 0:
            sink.error("E_IPXACT_WIDTH_UNRESOLVED",
                       f"IP module '{ip.module}' port '{rp.name}' has invalid width/range "
                       f"[{rp.msb}:{rp.lsb}]", rp.span)
            continue
        ports.append(IpxactPort(rp.name, direction, rp.width, rp.msb, rp.lsb))
    return ports


def _leaf_parameters(ip: ResolvedIp, sink: DiagSink) -> list[IpxactParameter]:
    """Default-evaluable parameters of a leaf IP (non-constants are skipped)."""
    params: list[IpxactParameter] = []
    decl = ip.decl
    if decl is None:
        return params
    for pd in decl.params:
        if pd.default is None:
            continue
        try:
            value = E.eval_const(pd.default, {})
        except E.ConstEvalError:
            # Non-constant defaults (e.g. localparams built from other params
            # or SV-only expressions) are skipped instead of failing export.
            continue
        params.append(IpxactParameter(pd.name, str(value)))
    return params


def _wrapper_component(mod: ModuleDecl, *, is_top: bool, vendor: str, library: str,
                       version: str, namespace: str, sink: DiagSink) -> IpxactComponent:
    files = [IpxactFile(f"{mod.name}.v", "verilogSource")]
    if is_top:
        files.append(IpxactFile("filelist.f", "user"))
    return IpxactComponent(
        vendor=vendor,
        library=library,
        name=mod.name,
        version=version,
        ports=tuple(_wrapper_ports(mod, sink)),
        parameters=(),
        files=tuple(files),
        namespace=namespace,
    )


def _leaf_component(ip: ResolvedIp, *, vendor: str, library: str, version: str,
                    namespace: str, sink: DiagSink) -> IpxactComponent:
    return IpxactComponent(
        vendor=vendor,
        library=library,
        name=ip.module,
        version=version,
        ports=tuple(_resolved_ports(ip, sink)),
        parameters=tuple(_leaf_parameters(ip, sink)),
        files=(IpxactFile(ip.rtl_file_str, "verilogSource"),),
        namespace=namespace,
    )


def collect_components(
    design: ProjectDesign,
    units: dict[str, TopUnit],
    sink: DiagSink,
    *,
    vendor: str = "zhangfan.io",
    library: str = "autointeg",
    ip_version: str = "1.0",
    ipxact_version: str = "2014",
) -> list[IpxactComponent]:
    """Build deterministic IP-XACT components sorted by component (module) name."""
    namespace = ipxact_namespace(ipxact_version)
    components: dict[str, IpxactComponent] = {}

    def add(component: IpxactComponent, origin: str) -> None:
        if component.name in components:
            sink.error("E_IPXACT_COMPONENT_COLLISION",
                       f"duplicate IP-XACT component name '{component.name}' ({origin})")
            return
        components[component.name] = component

    # 1. generated wrappers (top wrapper has prefix (), intermediate wrappers
    #    have non-empty path prefixes).
    for top in sorted(units):
        unit = units[top]
        elab = unit.elab
        if elab is None:
            continue
        for prefix, mod in elab.wrapper_modules.items():
            is_top = prefix == ()
            comp = _wrapper_component(
                mod, is_top=is_top, vendor=vendor, library=library,
                version=ip_version, namespace=namespace, sink=sink,
            )
            add(comp, f"wrapper of top '{top}'")

    # 2. unique leaf IP modules referenced by the project.
    seen_modules: set[str] = set()
    for ip in design.ips:
        if ip.module in seen_modules:
            continue
        seen_modules.add(ip.module)
        comp = _leaf_component(
            ip, vendor=vendor, library=library, version=ip_version,
            namespace=namespace, sink=sink,
        )
        add(comp, f"leaf IP '{'.'.join(ip.full_path)}'")

    return [components[name] for name in sorted(components)]
