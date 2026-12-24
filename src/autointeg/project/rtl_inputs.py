# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""rtl.f loading and lazy per-file pyslang parsing."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..analysis.params import ElabError, compute_param_env, port_range
from ..diagnostics import Diagnostic, DiagSink
from ..frontends.filelist import parse_filelist
from ..frontends.rtl_frontend import parse_rtl_file
from ..ir.rtl_model import ModuleDecl, RTLModel
from .types import ResolvedPort


@dataclass
class RtlInputs:
    project_root: Path
    filelist_path: Path
    files: list[Path]
    incdirs: list[Path]
    defines: list[tuple[str, Optional[str]]]
    filelist_paths: list[Path]
    file_by_resolved: dict[Path, Path] = field(default_factory=dict)
    _parsed: dict[Path, tuple[RTLModel, list[Diagnostic]]] = field(default_factory=dict)

    def parse_file(self, rtl_file: Path) -> tuple[RTLModel, list[Diagnostic]]:
        rp = rtl_file.resolve()
        if rp in self._parsed:
            model, diags = self._parsed[rp]
            return model, list(diags)
        sink = DiagSink()
        model, diags = parse_rtl_file(
            rp, root=self.project_root, sink=sink, parse_body=False,
            include_paths=[str(x) for x in self.incdirs], defines=self.defines,
        )
        self._parsed[rp] = (model, list(diags))
        return model, list(diags)

def load_rtl_inputs(project_root: Path, sink: DiagSink) -> Optional[RtlInputs]:
    root = project_root.resolve()
    fl = root / "rtl.f"
    if not fl.is_file():
        sink.error("E_FILE_NOT_FOUND", f"rtl.f not found in project folder '{root}'")
        return None
    res = parse_filelist(fl, sink)
    files = [Path(f).resolve() for f in res.files]
    if not files and not sink.has_errors():
        sink.error("E_FILE_NOT_FOUND", "rtl.f does not reference any RTL files")
    file_by_resolved = {f.resolve(): f.resolve() for f in files}
    return RtlInputs(
        project_root=root, filelist_path=fl.resolve(), files=files,
        incdirs=[Path(p).resolve() for p in res.incdirs],
        defines=list(res.defines), filelist_paths=list(res.filelist_paths),
        file_by_resolved=file_by_resolved,
    )

def resolve_decl_ports(decl: ModuleDecl, overrides: dict[str, int]) -> dict[str, ResolvedPort]:
    """Resolve an IP module's ports with the given integer parameter overrides."""
    env = compute_param_env(decl, overrides, DiagSink())
    out: dict[str, ResolvedPort] = {}
    for pd in decl.ports:
        if pd.direction not in ("input", "output", "inout"):
            continue
        try:
            msb, lsb, width = port_range(pd, env)
        except ElabError:
            continue
        out[pd.name] = ResolvedPort(pd.name, pd.direction, width, msb, lsb, pd.span)
    return out
