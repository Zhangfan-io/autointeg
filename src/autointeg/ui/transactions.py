# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Small file-transaction helpers used by the browser workbench."""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Optional

from ..project import rel_posix


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".autointeg-ui-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".autointeg-ui-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def source_snapshot(project_dir: Path) -> dict[str, str]:
    files: list[Path] = []
    rtl_f = project_dir / "rtl.f"
    if rtl_f.is_file():
        files.append(rtl_f)
    design = project_dir / "design"
    if design.is_dir():
        files.extend(sorted([p for p in design.rglob("*.cfg") if p.is_file()],
                            key=lambda p: p.as_posix()))
    return {rel_posix(p, project_dir): sha256_bytes(p.read_bytes()) for p in files}


def snapshot_project_files(project_dir: Path) -> dict[str, Optional[bytes]]:
    out: dict[str, Optional[bytes]] = {}
    rtl_f = project_dir / "rtl.f"
    out["rtl.f"] = rtl_f.read_bytes() if rtl_f.is_file() else None
    design = project_dir / "design"
    if design.is_dir():
        for p in sorted(design.rglob("*.cfg"), key=lambda x: x.as_posix()):
            out[rel_posix(p, project_dir)] = p.read_bytes()
    return out


def restore_project_snapshot(project_dir: Path, snap: dict[str, Optional[bytes]]) -> None:
    current = snapshot_project_files(project_dir)
    for rel in current:
        if rel not in snap:
            p = project_dir / rel
            if p.is_file():
                p.unlink()
    for rel, data in snap.items():
        p = project_dir / rel
        if data is None:
            if p.is_file():
                p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
