# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Standard RTL filelist (.f) resolution and deterministic filelist generation.

Supported syntax:
  - one source path per line (relative to the filelist containing the line)
  - ``+incdir+dir[+dir...]``
  - ``+define+NAME[=VALUE][+NAME2...]``
  - ``-f nested.f`` (recursive, relative to the current filelist)
  - ``$VAR`` / ``${VAR}`` expansion in path tokens
  - ``//`` and leading ``#`` comments; double-quoted path tokens

Unsupported directives are errors, never silently ignored.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..diagnostics import Diagnostic, DiagSink, Severity, SourceLoc, Span

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")


@dataclass
class FilelistResult:
    files: list[Path] = field(default_factory=list)
    incdirs: list[Path] = field(default_factory=list)
    defines: list[tuple[str, Optional[str]]] = field(default_factory=list)
    filelist_paths: list[Path] = field(default_factory=list)


def _span(path: Path, line: int, col: int = 1) -> Span:
    loc = SourceLoc(str(path), line, col, 0)
    return Span(loc, loc)


def _tokenize(text: str) -> list[str]:
    """Whitespace tokenization with simple double-quote support."""
    toks: list[str] = []
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        buf: list[str] = []
        while i < n and not text[i].isspace():
            if text[i] == '"':
                i += 1
                while i < n and text[i] != '"':
                    if text[i] == "\\" and i + 1 < n and text[i + 1] in ('"', "\\"):
                        i += 1
                    buf.append(text[i])
                    i += 1
                if i >= n:
                    # keep an unterminated quote marker so caller can report an error
                    return ["".join(buf) + '"']
                i += 1
            else:
                buf.append(text[i])
                i += 1
        toks.append("".join(buf))
    return toks


def _expand_env(token: str, sink: DiagSink, path: Path, line: int) -> Optional[str]:
    bad = False

    def repl(m: re.Match) -> str:
        nonlocal bad
        name = m.group(1) or m.group(2)
        if name not in os.environ:
            sink.error("E_FILELIST_ENV", f"environment variable '{name}' is not defined", _span(path, line))
            bad = True
            return ""
        return os.environ[name]

    out = _ENV_RE.sub(repl, token)
    return None if bad else out


def _parse_define_segments(segments: list[str], sink: DiagSink, path: Path, line: int) -> list[tuple[str, Optional[str]]]:
    out: list[tuple[str, Optional[str]]] = []
    for seg in segments:
        if not seg:
            continue
        if "=" in seg:
            name, val = seg.split("=", 1)
        else:
            name, val = seg, None
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", name):
            sink.error("E_FILELIST_SYNTAX", f"invalid macro name in +define+: {seg!r}", _span(path, line))
            continue
        out.append((name, val))
    return out


def parse_filelist(path: str | Path, sink: Optional[DiagSink] = None,
                   _stack: Optional[tuple[Path, ...]] = None) -> FilelistResult:
    """Resolve a filelist recursively. Never raises for user input errors."""
    sink = sink or DiagSink()
    result = FilelistResult()
    root = Path(path).resolve()
    stack = _stack or ()

    def add_unique(lst: list, item) -> None:
        if item not in lst:
            lst.append(item)

    if root in stack:
        sink.error("E_FILELIST_CYCLE", f"recursive filelist include: {root.name}", _span(root, 1))
        return result
    if not root.is_file():
        sink.error("E_FILE_NOT_FOUND", f"filelist not found: {path}", _span(root, 1))
        return result
    result.filelist_paths.append(root)
    try:
        text = root.read_text(encoding="utf-8-sig")
    except OSError as exc:
        sink.error("E_FILE_NOT_FOUND", f"cannot read filelist '{root}': {exc}", _span(root, 1))
        return result

    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        # trailing // comment; preserve paths without // (normally not present)
        pos = line.find("//")
        if pos >= 0:
            line = line[:pos].strip()
        if not line:
            continue
        toks = _tokenize(line)
        if not toks:
            continue
        i = 0
        while i < len(toks):
            tok = toks[i]
            if tok == "" or (tok.startswith('"') and tok.endswith('"') and len(tok) == 1):
                sink.error("E_FILELIST_SYNTAX", "unterminated quoted token", _span(root, lineno))
                i += 1
                continue
            if tok.startswith('"'):
                sink.error("E_FILELIST_SYNTAX", f"unterminated quoted token in filelist line: {raw.strip()!r}", _span(root, lineno))
                i += 1
                continue
            if tok.startswith("+incdir+"):
                for seg in tok[len("+incdir+"):].split("+"):
                    if not seg:
                        continue
                    exp = _expand_env(seg, sink, root, lineno)
                    if exp is None:
                        continue
                    p = Path(exp)
                    if not p.is_absolute():
                        p = root.parent / p
                    p = p.resolve()
                    if not p.is_dir():
                        sink.error("E_FILE_NOT_FOUND", f"include directory not found: {seg}", _span(root, lineno))
                        continue
                    add_unique(result.incdirs, p)
            elif tok.startswith("+define+"):
                parts = tok[len("+define+"):].split("+")
                for name, val in _parse_define_segments(parts, sink, root, lineno):
                    add_unique(result.defines, (name, val))
            elif tok == "-f" or tok == "-F":
                if i + 1 >= len(toks):
                    sink.error("E_FILELIST_SYNTAX", f"missing path after {tok}", _span(root, lineno))
                    break
                i += 1
                nxt = toks[i]
                exp = _expand_env(nxt, sink, root, lineno)
                if exp is None:
                    i += 1
                    continue
                np = Path(exp)
                if not np.is_absolute():
                    np = root.parent / np
                sub = parse_filelist(np, sink, stack + (root,))
                for f in sub.files:
                    add_unique(result.files, f)
                for d in sub.incdirs:
                    add_unique(result.incdirs, d)
                for d in sub.defines:
                    add_unique(result.defines, d)
                for fl in sub.filelist_paths:
                    add_unique(result.filelist_paths, fl)
            elif tok.startswith("+") or (tok.startswith("-") and tok not in ("-",)):
                sink.error("E_FILELIST_UNSUPPORTED", f"unsupported filelist directive {tok!r}", _span(root, lineno))
            else:
                exp = _expand_env(tok, sink, root, lineno)
                if exp is None:
                    i += 1
                    continue
                fp = Path(exp)
                if not fp.is_absolute():
                    fp = root.parent / fp
                fp = fp.resolve()
                if not fp.is_file():
                    sink.error("E_FILE_NOT_FOUND", f"RTL source not found: {tok}", _span(root, lineno))
                else:
                    add_unique(result.files, fp)
            i += 1
    return result


def _rel_posix(target: Path, base: Path) -> str:
    try:
        return Path(os.path.relpath(target.resolve(), base.resolve())).as_posix()
    except ValueError:
        # different Windows drive: fall back to an absolute POSIX-style path
        return target.resolve().as_posix()


def _fmt_token(s: str) -> str:
    if any(ch.isspace() for ch in s) or s.startswith('"'):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def render_filelist(
    top_name: str,
    files: list[Path],
    wrapper_files: list[str],
    incdirs: list[Path],
    defines: list[tuple[str, Optional[str]]],
    out_dir: Path,
) -> str:
    """Render out/filelist.f with paths relative to out_dir (POSIX separators)."""
    lines: list[str] = [f"// Generated by autointeg. Top module: {top_name}"]
    seen_inc: set[str] = set()
    for inc in incdirs:
        r = _rel_posix(inc, out_dir)
        if r not in seen_inc:
            seen_inc.add(r)
            lines.append(f"+incdir+{_fmt_token(r)}")
    seen_def: set[tuple[str, Optional[str]]] = set()
    for name, val in defines:
        key = (name, val)
        if key not in seen_def:
            seen_def.add(key)
            lines.append(f"+define+{name}" + (f"={val}" if val is not None else ""))
    seen_files: set[str] = set()
    for f in files:
        r = _rel_posix(Path(f), out_dir)
        if r not in seen_files:
            seen_files.add(r)
            lines.append(_fmt_token(r))
    for wf in wrapper_files:
        r = Path(wf).as_posix()
        if r not in seen_files:
            seen_files.add(r)
            lines.append(_fmt_token(r))
    return "\n".join(lines) + "\n"
