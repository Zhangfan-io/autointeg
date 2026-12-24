# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"
    NOTE = "note"

    @property
    def rank(self) -> int:
        return {"error": 0, "warning": 1, "info": 2, "note": 3}[self.value]


@dataclass(frozen=True)
class SourceLoc:
    file: str
    line: int
    col: int
    offset: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"file": self.file, "line": self.line, "col": self.col, "offset": self.offset}


@dataclass(frozen=True)
class Span:
    start: SourceLoc
    end: SourceLoc

    def to_dict(self) -> dict[str, Any]:
        return {"start": self.start.to_dict(), "end": self.end.to_dict()}


@dataclass
class Diagnostic:
    severity: Severity
    code: str
    message: str
    span: Optional[Span] = None
    related: list[tuple[str, Optional[Span]]] = field(default_factory=list)

    def format(self) -> str:
        if self.span is not None:
            loc = f"{self.span.start.file}:{self.span.start.line}:{self.span.start.col}: "
        else:
            loc = ""
        return f"{loc}{self.severity.value}: [{self.code}] {self.message}"

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "severity": self.severity.value,
            "code": self.code,
            "message": self.message,
        }
        if self.span is not None:
            d["span"] = self.span.to_dict()
        if self.related:
            d["related"] = [
                {"message": m, **({"span": s.to_dict()} if s is not None else {})}
                for m, s in self.related
            ]
        return d


class DiagSink:
    """Collects diagnostics. Never raises for user-facing errors."""

    def __init__(self) -> None:
        self.items: list[Diagnostic] = []

    def add(
        self,
        severity: Severity,
        code: str,
        message: str,
        span: Optional[Span] = None,
        related: Optional[list[tuple[str, Optional[Span]]]] = None,
    ) -> Diagnostic:
        d = Diagnostic(severity, code, message, span, list(related or []))
        self.items.append(d)
        return d

    def error(self, code: str, message: str, span: Optional[Span] = None, related=None) -> Diagnostic:
        return self.add(Severity.ERROR, code, message, span, related)

    def warning(self, code: str, message: str, span: Optional[Span] = None, related=None) -> Diagnostic:
        return self.add(Severity.WARNING, code, message, span, related)

    def info(self, code: str, message: str, span: Optional[Span] = None, related=None) -> Diagnostic:
        return self.add(Severity.INFO, code, message, span, related)

    def extend(self, other: list[Diagnostic]) -> None:
        self.items.extend(other)

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.items if d.severity == Severity.ERROR]

    @property
    def warnings(self) -> list[Diagnostic]:
        return [d for d in self.items if d.severity == Severity.WARNING]

    def has_errors(self) -> bool:
        return any(d.severity == Severity.ERROR for d in self.items)

    def sorted(self) -> list[Diagnostic]:
        def key(d: Diagnostic):
            if d.span is not None:
                s = d.span.start
                return (0, s.file, s.line, s.col, d.severity.rank, d.code, d.message)
            return (1, "", 0, 0, d.severity.rank, d.code, d.message)

        return sorted(self.items, key=key)
