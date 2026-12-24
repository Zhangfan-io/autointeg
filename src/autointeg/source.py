# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .diagnostics import SourceLoc, Span


def decode_bytes(data: bytes) -> str:
    """Decode source text trying common encodings used in legacy Windows projects."""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


class LineMap:
    """Maps 0-based character offsets in a text to 1-based line/column."""

    def __init__(self, text: str, file: str) -> None:
        self.text = text
        self.file = file
        self._line_starts = [0]
        for i, ch in enumerate(text):
            if ch == "\n":
                self._line_starts.append(i + 1)

    def loc(self, offset: int) -> SourceLoc:
        offset = max(0, min(offset, len(self.text)))
        lo, hi = 0, len(self._line_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._line_starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        line = lo + 1
        col = offset - self._line_starts[lo] + 1
        return SourceLoc(self.file, line, col, offset)

    def span(self, start: int, end: int) -> Span:
        return Span(self.loc(start), self.loc(max(start, end)))

    def line_text(self, line: int) -> str:
        if line < 1 or line > len(self._line_starts):
            return ""
        start = self._line_starts[line - 1]
        end = self.text.find("\n", start)
        if end < 0:
            end = len(self.text)
        return self.text[start:end].rstrip("\r")


def _rel_posix(path: Path, root: Optional[Path]) -> str:
    try:
        if root is not None:
            return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        pass
    return path.as_posix()


def read_source(
    path: Path,
    root: Optional[Path] = None,
) -> tuple[str, LineMap]:
    """Read a text source file. Returned LineMap.file is relative to root (POSIX)."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        raise OSError(f"cannot read '{p}': {e}") from e
    text = decode_bytes(data)
    rel = _rel_posix(p, root)
    return text, LineMap(text, rel)
