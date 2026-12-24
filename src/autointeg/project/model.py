# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""ProjectDesign: path project loading, indexing and per-top compilation."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from ..analysis.config_elaborate import elaborate_config
from ..analysis.netlist import flatten_design
from ..analysis.params import ElabError, compute_param_env, port_range
from ..diagnostics import Diagnostic, DiagSink, Severity, Span
from ..ir import expr as E
from ..ir.config_model import ConfigModel, InstanceNode
from ..ir.rtl_model import RTLModel
from .cfg import ConnectStmtRaw, DesignFragment, IpStmt, parse_design_fragment
from .expr_utils import _eval_range_range
from .infer import _TopInference
from .paths import rel_posix
from .rtl_inputs import RtlInputs, load_rtl_inputs
from .types import ResolvedIp, ResolvedPort, TopPortDecl, TopWireDecl, TopUnit

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


class ProjectDesign:
    """Parsed path-based project with lazy per-IP RTL resolution in process memory."""

    def __init__(self, project_dir: str | Path) -> None:
        self.root_dir = Path(project_dir).resolve()
        self.diagnostics: list[Diagnostic] = []
        self.fragments: list[DesignFragment] = []
        self.fragment_by_rel: dict[str, DesignFragment] = {}
        self.design_files: list[Path] = []
        self.rtl_inputs: Optional[RtlInputs] = None
        self.rtl_files: list[Path] = []
        self.incdirs: list[Path] = []
        self.defines: list[tuple[str, Optional[str]]] = []
        self.tops: list[str] = []
        self.ips: list[ResolvedIp] = []
        self.top_ips: dict[str, dict[tuple[str, ...], ResolvedIp]] = {}
        self.top_ports_decl: dict[str, dict[str, TopPortDecl]] = {}
        self.top_wires_decl: dict[str, dict[str, TopWireDecl]] = {}
        self.top_connections: dict[str, list[ConnectStmtRaw]] = {}
        self.ip_module_sources: dict[str, Path] = {}
        self._file_diags_added: set[Path] = set()
        self.project_name = self.root_dir.name or "project"
        self.naming = "full"
        self._load()

    # ------------------------------------------------------------------ load
    def _diag(self, severity: Severity, code: str, msg: str, span: Optional[Span] = None) -> None:
        self.diagnostics.append(Diagnostic(severity, code, msg, span))

    def _load(self) -> None:
        sink = DiagSink()
        if not self.root_dir.is_dir():
            self._diag(Severity.ERROR, "E_FILE_NOT_FOUND", f"project folder not found: {self.root_dir}")
            return
        rtl_inputs = load_rtl_inputs(self.root_dir, sink)
        self.rtl_inputs = rtl_inputs
        if rtl_inputs is not None:
            self.rtl_files = list(rtl_inputs.files)
            self.incdirs = list(rtl_inputs.incdirs)
            self.defines = list(rtl_inputs.defines)
        design_dir = self.root_dir / "design"
        cfg_files = sorted([p for p in design_dir.rglob("*.cfg") if p.is_file()],
                           key=lambda p: p.as_posix()) if design_dir.is_dir() else []
        self.design_files = cfg_files
        if not cfg_files:
            sink.error("E_FILE_NOT_FOUND", f"no cfg files found under '{design_dir}'")
        for f in cfg_files:
            frag, diags = parse_design_fragment(f, self.root_dir)
            sink.extend(diags)
            self.fragments.append(frag)
            self.fragment_by_rel[frag.rel] = frag
        # global naming policy (must be consistent if repeated across fragments)
        namings = {frag.naming for frag in self.fragments if frag.naming != "full"}
        if len(namings) > 1:
            sink.error("E_CFG_DUP", "conflicting naming policies across cfg fragments")
        elif namings:
            self.naming = next(iter(namings))
        self.diagnostics.extend(sink.items)
        if rtl_inputs is None:
            return
        self._build_indexes()

    def _top_signature_name(self, top: str, prefix: tuple[str, ...]) -> str:
        base = f"{top}__h_{'_'.join(prefix)}"
        return re.sub(r"[^A-Za-z0-9_$]", "_", base)

    def _build_indexes(self) -> None:
        # normalize raw declarations/IP statements
        ip_stmts: list[IpStmt] = []
        for frag in self.fragments:
            ip_stmts.extend(frag.ips)
        seen_ip_paths: dict[tuple[str, ...], IpStmt] = {}
        for st in ip_stmts:
            if len(st.path) < 2:
                self._diag(Severity.ERROR, "E_CFG_SYNTAX",
                           f"ip path '{'.'.join(st.path)}' must contain top and instance segments", st.span)
                continue
            bad = [seg for seg in st.path if not _IDENT_RE.match(seg)]
            if bad:
                self._diag(Severity.ERROR, "E_CFG_SYNTAX",
                           f"invalid identifier in ip path '{'.'.join(st.path)}'", st.span)
                continue
            if not _IDENT_RE.match(st.module):
                self._diag(Severity.ERROR, "E_CFG_SYNTAX", f"invalid IP module name '{st.module}'", st.span)
                continue
            if st.path in seen_ip_paths:
                self._diag(Severity.ERROR, "E_CFG_DUP",
                           f"duplicate ip instance path '{'.'.join(st.path)}'", st.span)
                continue
            seen_ip_paths[st.path] = st
        # prefix conflicts: an IP instance path cannot contain another instance path
        all_paths = sorted(seen_ip_paths, key=lambda p: (len(p), p))
        for i, p in enumerate(all_paths):
            for q in all_paths[i + 1:]:
                if len(q) > len(p) and q[:len(p)] == p:
                    self._diag(Severity.ERROR, "E_CFG_DUP",
                               f"ip path '{'.'.join(q)}' is nested below another ip instance '{'.'.join(p)}'",
                               seen_ip_paths[q].span)
        self.tops = sorted({p[0] for p in seen_ip_paths})
        for top in self.tops:
            self.top_ips[top] = {}
            self.top_ports_decl[top] = {}
            self.top_wires_decl[top] = {}
            self.top_connections[top] = []
        # explicit port/wire declarations
        for frag in self.fragments:
            for st in frag.ports:
                if len(st.path) != 2:
                    self._diag(Severity.ERROR, "E_CFG_SYNTAX",
                               f"port declaration path '{'.'.join(st.path)}' must be top.signal", st.span)
                    continue
                top, name = st.path
                if top not in self.top_ips:
                    self._diag(Severity.ERROR, "E_CFG_SYNTAX",
                               f"port declaration references unknown top '{top}'", st.span)
                    continue
                if name in self.top_ports_decl[top] or name in self.top_wires_decl[top]:
                    self._diag(Severity.ERROR, "E_CFG_DUP",
                               f"duplicate top signal declaration '{'.'.join(st.path)}'", st.span)
                    continue
                wsink = DiagSink()
                rng, msb, lsb, width = _eval_range_range(st.range_expr, f"top port '{name}'", st.span, wsink)
                self.diagnostics.extend(wsink.items)
                self.top_ports_decl[top][name] = TopPortDecl(name, st.direction, rng, msb, lsb, width, st.span)
            for st in frag.wires:
                if len(st.path) != 2:
                    self._diag(Severity.ERROR, "E_CFG_SYNTAX",
                               f"wire declaration path '{'.'.join(st.path)}' must be top.signal", st.span)
                    continue
                top, name = st.path
                if top not in self.top_ips:
                    self._diag(Severity.ERROR, "E_CFG_SYNTAX",
                               f"wire declaration references unknown top '{top}'", st.span)
                    continue
                if name in self.top_ports_decl[top] or name in self.top_wires_decl[top]:
                    self._diag(Severity.ERROR, "E_CFG_DUP",
                               f"duplicate top signal declaration '{'.'.join(st.path)}'", st.span)
                    continue
                wsink = DiagSink()
                rng, msb, lsb, width = _eval_range_range(st.range_expr, f"wire '{name}'", st.span, wsink)
                self.diagnostics.extend(wsink.items)
                self.top_wires_decl[top][name] = TopWireDecl(name, rng, msb, lsb, width, st.span)
        # mark port/wire collisions separately (port/wire order can be mixed)
        for top in self.tops:
            for name in set(self.top_ports_decl[top]) & set(self.top_wires_decl[top]):
                self._diag(Severity.ERROR, "E_CFG_DUP",
                           f"top signal '{top}.{name}' is declared as both port and wire",
                           self.top_ports_decl[top][name].span)
        # resolve IP instances lazily (only `from` RTL files are parsed)
        rtl = self.rtl_inputs
        assert rtl is not None
        for full_path, st in seen_ip_paths.items():
            top = full_path[0]
            rel = tuple(full_path[1:])
            rip = ResolvedIp(top=top, rel_path=rel, full_path=full_path, module=st.module,
                             params=dict(st.params), rtl_file_str=st.rtl_file, rtl_file=None,
                             span=st.span, rtl_span=st.rtl_span, source=st.source)
            self.top_ips[top][rel] = rip
            self.ips.append(rip)
            fpath = Path(st.rtl_file)
            if not fpath.is_absolute():
                fpath = self.root_dir / fpath
            fpath = fpath.resolve()
            if fpath not in rtl.file_by_resolved:
                self._diag(Severity.ERROR, "E_RTL_FILE_NOT_IN_FILELIST",
                           f"RTL file '{st.rtl_file}' for ip '{'.'.join(full_path)}' is not in rtl.f",
                           st.rtl_span or st.span)
                continue
            rip.rtl_file = rtl.file_by_resolved[fpath]
            model, diags = rtl.parse_file(fpath)
            if fpath not in self._file_diags_added:
                self._file_diags_added.add(fpath)
                self.diagnostics.extend(diags)
            decl = model.modules.get(st.module)
            if decl is None:
                if not any(d.severity == Severity.ERROR for d in diags):
                    self._diag(Severity.ERROR, "E_UNKNOWN_IP_MODULE",
                               f"RTL file '{st.rtl_file}' does not define IP module '{st.module}' "
                               f"(required by ip '{'.'.join(full_path)}')", st.span)
                continue
            prev = self.ip_module_sources.get(st.module)
            if prev is not None and prev != fpath:
                self._diag(Severity.ERROR, "E_DUP_IP_MODULE",
                           f"IP module '{st.module}' is referenced from two RTL files: "
                           f"'{rel_posix(prev, self.root_dir)}' and '{st.rtl_file}'", st.span)
                continue
            self.ip_module_sources[st.module] = fpath
            rip.decl = decl
            self._resolve_ip_ports(rip)
        # assign connections to top scope
        for frag in self.fragments:
            for conn in frag.connections:
                self._assign_connection(conn)

    def _resolve_ip_ports(self, ip: ResolvedIp) -> None:
        decl = ip.decl
        if decl is None:
            return
        overrides: dict[str, int] = {}
        for pname, pexpr in ip.params.items():
            try:
                overrides[pname] = E.eval_const(pexpr, {})
            except E.ConstEvalError as exc:
                self._diag(Severity.ERROR, "E_WIDTH_UNRESOLVED",
                           f"cannot evaluate parameter override '{pname}' on ip '{'.'.join(ip.full_path)}': {exc}",
                           pexpr.span or ip.span)
        psink = DiagSink()
        env = compute_param_env(decl, overrides, psink)
        for d in psink.items:
            self.diagnostics.append(d)
        for pd in decl.ports:
            if pd.direction not in ("input", "output", "inout"):
                self._diag(Severity.ERROR, "E_UNSUPPORTED",
                           f"IP module '{decl.name}' port '{pd.name}' has unsupported direction '{pd.direction}'",
                           pd.span)
                continue
            try:
                msb, lsb, width = port_range(pd, env)
            except ElabError as exc:
                self._diag(Severity.ERROR, "E_WIDTH_UNRESOLVED",
                           f"IP module '{decl.name}' port '{pd.name}': {exc.message}",
                           exc.span or pd.span or ip.span)
                continue
            ip.ports[pd.name] = ResolvedPort(pd.name, pd.direction, width, msb, lsb, pd.span)

    def _assign_connection(self, conn: ConnectStmtRaw) -> None:
        refs = [r for r in E.collect_refs(conn.lhs) + E.collect_refs(conn.rhs) if isinstance(r, E.PathRef)]
        if not refs:
            self._diag(Severity.ERROR, "E_CFG_SYNTAX", "connect statement has no hierarchy path", conn.span)
            return
        roots: set[str] = set()
        bad = False
        for r in refs:
            if not r.parts:
                bad = True
                continue
            root = r.parts[0]
            if root not in self.top_ips:
                self._diag(Severity.ERROR, "E_UNKNOWN_TOP",
                           f"path '{'.'.join(r.parts)}' references unknown top '{root}'", r.span or conn.span)
                bad = True
                continue
            roots.add(root)
        if bad:
            return
        if len(roots) != 1:
            self._diag(Severity.ERROR, "E_CFG_SYNTAX",
                       "connect statement must reference paths of a single top", conn.span)
            return
        top = next(iter(roots))
        self.top_connections[top].append(conn)

    # ---------------------------------------------------------------- compile
    def compile_top(self, top: str) -> TopUnit:
        top_ips = self.top_ips.get(top, {})
        unit = TopUnit(name=top, cfg=None, rtl_model=RTLModel())
        sink = DiagSink()
        # RTL model for this top: only referenced IP modules
        for rel, ip in top_ips.items():
            if ip.decl is not None:
                unit.rtl_model.modules[ip.module] = ip.decl
                if ip.module not in unit.ip_modules:
                    unit.ip_modules.append(ip.module)
            if ip.rtl_file is not None and ip.rtl_file not in unit.ip_files:
                unit.ip_files.append(ip.rtl_file)
        # hierarchy tree
        root_children: list[InstanceNode] = []
        wrapper_children: dict[tuple[str, ...], list[InstanceNode]] = {}
        wrapper_names = unit.wrapper_names
        used_wrapper_names: set[str] = set()
        leaf_names = set(unit.rtl_model.modules)
        top_names = set(self.tops)

        def ensure_wrapper(prefix: tuple[str, ...]) -> InstanceNode:
            if prefix in wrapper_children:
                # find node in parent list
                parent = root_children if len(prefix) == 1 else wrapper_children[prefix[:-1]]
                for n in parent:
                    if n.instance_name == prefix[-1]:
                        return n
            base = self._top_signature_name(top, prefix)
            name = base
            k = 2
            while name in used_wrapper_names or name in leaf_names or name in top_names:
                name = f"{base}_{k}"
                k += 1
            used_wrapper_names.add(name)
            wrapper_names[prefix] = name
            node = InstanceNode(prefix[-1], name, {}, [], None)
            wrapper_children[prefix] = node.children
            if len(prefix) == 1:
                root_children.append(node)
            else:
                parent_node = ensure_wrapper(prefix[:-1])
                parent_node.children.append(node)
            return node

        for rel in sorted(top_ips, key=lambda p: (p,)):
            ip = top_ips[rel]
            leaf = InstanceNode(rel[-1], ip.module, dict(ip.params), [], ip.span)
            if len(rel) == 1:
                root_children.append(leaf)
            else:
                parent = ensure_wrapper(rel[:-1])
                parent.children.append(leaf)

        # infer top boundary signals / compile connections
        infer = _TopInference(self, top, top_ips, sink)
        conns = infer.run()
        diags = list(sink.items)
        unit.diagnostics = diags
        if any(d.severity == Severity.ERROR for d in diags):
            # still expose partial cfg? no, error project
            unit.diagnostics = diags
            return unit
        cfg = ConfigModel(
            project=self.project_name,
            top_instance=top,
            top_module=top,
            top_ports=infer.top_ports,
            hierarchy=root_children,
            net_decls=infer.net_decls,
            connections=conns,
            naming=self.naming,
            config_path="design",
            root_dir=str(self.root_dir),
        )
        unit.cfg = cfg
        return unit

    def compile_all(self, *, elaborate: bool = True, need_flat: bool = False) -> dict[str, TopUnit]:
        units: dict[str, TopUnit] = {}
        for top in self.tops:
            u = self.compile_top(top)
            units[top] = u
            if not elaborate or u.cfg is None:
                continue
            esink = DiagSink()
            elab = elaborate_config(u.cfg, u.rtl_model, sink=esink)
            u.diagnostics.extend(esink.items)
            u.elab = elab
            if not any(d.severity == Severity.ERROR for d in esink.items):
                if need_flat:
                    fsink = DiagSink()
                    top_mod = elab.wrapper_modules.get(())
                    modules = dict(u.rtl_model.modules)
                    wrapper_names: set[str] = set()
                    for mod in elab.wrapper_modules.values():
                        modules[mod.name] = mod
                        wrapper_names.add(mod.name)
                    flat = flatten_design(modules, wrapper_names, top_mod.name if top_mod is not None else top,
                                          sink=fsink) if top_mod is not None else None
                    u.diagnostics.extend([d for d in fsink.items if d.severity == Severity.ERROR])
                    u.flat = flat
                else:
                    # light validation still elaborates; flatten only when requested
                    pass
        return units

    def all_diagnostics(self, units: Optional[dict[str, TopUnit]] = None) -> list[Diagnostic]:
        diags = list(self.diagnostics)
        if units:
            for top in self.tops:
                u = units.get(top)
                if u is not None:
                    diags.extend(u.diagnostics)
        return diags
