# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Content hashes and input fingerprints for report freshness and tooling."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Optional

from ..diagnostics import DiagSink
from .paths import rel_posix
from .rtl_inputs import load_rtl_inputs


def project_content_sha256(project_dir: str | Path) -> str:
    root = Path(project_dir).resolve()
    h = hashlib.sha256()
    rtl_f = root / "rtl.f"
    if rtl_f.is_file():
        h.update(b"rtl.f\\0")
        h.update(rtl_f.read_bytes().replace(b"\\r\\n", b"\\n").replace(b"\\r", b"\\n") + b"\\0")
    design_dir = root / "design"
    if design_dir.is_dir():
        for f in sorted(design_dir.rglob("*.cfg"), key=lambda p: p.as_posix()):
            if not f.is_file():
                continue
            rel = rel_posix(f, root).encode("utf-8")
            data = f.read_bytes().replace(b"\\r\\n", b"\\n").replace(b"\\r", b"\\n")
            h.update(rel + b"\\0" + data + b"\\0")
    return h.hexdigest()

def project_fingerprint(project_dir: str | Path) -> dict[str, Any]:
    """Content fingerprint of configs + rtl.f + RTL inputs (diagnostic/tooling aid)."""
    root = Path(project_dir).resolve()
    result: dict[str, Any] = {"cfg": {}, "files": {}, "filelists": {}, "defines": [], "incdirs": []}
    rtl_f = root / "rtl.f"
    rtl_inputs = load_rtl_inputs(root, DiagSink())
    def norm_hash(p: Path) -> Optional[str]:
        try:
            text = p.read_text(encoding="utf-8-sig")
        except OSError:
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return None
        return hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()

    for f in [rtl_f] + sorted((root / "design").rglob("*.cfg"), key=lambda p: p.as_posix()) if (root / "design").is_dir() else [rtl_f]:
        if f.is_file():
            d = norm_hash(f)
            if d is not None:
                result["cfg"][rel_posix(f, root)] = d
    if rtl_inputs is not None:
        for f in rtl_inputs.files:
            d = norm_hash(f)
            if d is not None:
                result["files"][rel_posix(f, root)] = d
        for fl in rtl_inputs.filelist_paths:
            d = norm_hash(fl)
            if d is not None:
                result["filelists"][rel_posix(fl, root)] = d
        result["defines"] = [[n, v] for n, v in sorted(rtl_inputs.defines, key=lambda x: (x[0], "" if x[1] is None else x[1]))]
        result["incdirs"] = sorted({rel_posix(p, root) for p in rtl_inputs.incdirs})
    return result
