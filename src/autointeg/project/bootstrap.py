# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Explicit one-time initialization from a pure RTL folder."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

from ..analysis.params import ElabError, compute_param_env, port_range
from ..diagnostics import DiagSink, Severity
from ..frontends.rtl_frontend import parse_rtl_files
from .paths import rel_posix


def discover_rtl_sources(folder: Path, exclude_dirs: Optional[set[Path]] = None) -> list[Path]:
    folder = folder.resolve()
    ex: set[Path] = {p.resolve() for p in (exclude_dirs or set())}
    out: list[Path] = []
    for base, dirs, files in os.walk(folder):
        bp = Path(base).resolve()
        dirs[:] = sorted([d for d in dirs if d not in ("out", ".autointeg", ".git", "__pycache__", "design")
                          and not d.startswith(".") and (bp / d).resolve() not in ex],
                         key=lambda s: s)
        for fn in sorted(files):
            if Path(fn).suffix.lower() in (".v", ".sv"):
                out.append((bp / fn).resolve())
    return out

def _quote_filelist_token(rel: str) -> str:
    if any(ch.isspace() for ch in rel) or rel.startswith('"'):
        return '"' + rel.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return rel

def _write_if_new(path: Path, text: str) -> None:
    if path.exists():
        raise FileExistsError(str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")

def initialize_project(rtl_folder: str | Path, project_dir: Optional[str | Path] = None) -> dict[str, Any]:
    """Explicit one-time initialization: scan a pure RTL folder, write rtl.f + example design cfgs."""
    source_folder = Path(rtl_folder).resolve()
    if not source_folder.is_dir():
        raise FileNotFoundError(f"RTL folder not found: {rtl_folder}")
    target = Path(project_dir).resolve() if project_dir is not None else source_folder
    if (target / "rtl.f").exists() or (target / "design").exists():
        raise FileExistsError(f"project is already initialized in '{target}' (rtl.f or design exists)")
    files = discover_rtl_sources(source_folder, exclude_dirs={target})
    if not files:
        raise ValueError(f"no RTL .v/.sv files found in '{source_folder}'")
    # Parse RTL once during explicit initialization only (no persistent index/cache is written).
    sink = DiagSink()
    model, diags = parse_rtl_files([(f, True) for f in files], target, sink=sink)
    errors = [d for d in diags if d.severity == Severity.ERROR]
    if errors:
        raise ValueError("\n".join(["RTL parse failed:"] + [d.format() for d in errors[:10]]))
    modules = model.modules
    if not modules:
        raise ValueError("no RTL modules found")
    # RTL roots: modules not instantiated by another RTL module in the parsed set
    instantiated: set[str] = set()
    for mod in modules.values():
        for inst in mod.instances:
            instantiated.add(inst.module_type)
    roots = sorted([name for name in modules if name not in instantiated]) or sorted(modules)
    rtl_lines = [f"// autointeg RTL inputs generated from folder scan"]
    for f in files:
        rtl_lines.append(_quote_filelist_token(rel_posix(f, target)))
    rtl_text = "\n".join(rtl_lines) + "\n"
    design_files: dict[Path, str] = {}
    used_tops: set[str] = set(modules)
    top_names: list[str] = []
    for root in roots:
        decl = modules[root]
        env_sink = DiagSink()
        env = compute_param_env(decl, {}, env_sink)
        top = f"{root}_top"
        k = 2
        while top in used_tops:
            top = f"{root}_top_{k}"
            k += 1
        used_tops.add(top)
        src_path = Path(decl.source_file)
        if not src_path.is_absolute():
            src_path = target / src_path
        src_path = src_path.resolve()
        from_rel = rel_posix(src_path, target)
        inst_name = "u_" + re.sub(r"[^A-Za-z0-9_$]", "_", root)
        lines = [
            f"// Example autointeg hierarchy for IP module {root}",
            f'ip {top}.{inst_name} : {root} from "{from_rel}" {{',
        ]
        output_comments: list[str] = []
        top_connects: list[str] = []
        for pd in decl.ports:
            if pd.direction not in ("input", "output", "inout"):
                continue
            try:
                msb, lsb, width = port_range(pd, env)
            except ElabError as exc:
                raise ValueError(f"Cannot resolve ports of {root}: {exc.message}") from exc
            leaf_ref = f"{top}.{inst_name}.{pd.name}"
            top_ref = f"{top}.{pd.name}"
            rng = f" [{msb}:{lsb}]" if width > 1 else ""
            if pd.direction == "output":
                # Instance outputs are not written as real connections: their
                # loads are derived from consumers/top outputs and shown as comments.
                output_comments.append(f"    // output {pd.name}{rng} -> {top_ref}")
                top_connects.append(f"connect {top_ref} = {leaf_ref}; // output{rng}")
            else:
                lines.append(f"    connect {pd.name} = {top_ref}; // {pd.direction}{rng}")
        lines.extend(output_comments)
        lines.append("}")
        if top_connects:
            lines.append("")
            lines.extend(top_connects)
        design_files[target / "design" / f"{top}.cfg"] = "\n".join(lines) + "\n"
        top_names.append(top)
    # Commit only after all content is prepared
    target.mkdir(parents=True, exist_ok=True)
    _write_if_new(target / "rtl.f", rtl_text)
    for path, text in design_files.items():
        _write_if_new(path, text)
    return {
        "project_dir": str(target), "rtl_f": str(target / "rtl.f"),
        "tops": top_names,
        "design_files": [str(p) for p in design_files],
        "rtl_files": [str(f) for f in files],
    }
