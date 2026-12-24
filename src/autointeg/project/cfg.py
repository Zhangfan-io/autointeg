# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Path-based cfg fragment parser.

Statements inside ``design/**/*.cfg``:
  ip <full.path> : <module> [(params)] from "<rtl_file>" { connect ...; }
  connect <full.top.path> = <expr>;
  port <top.signal> input|output|inout [msb:lsb];
  wire <top.signal> [msb:lsb];

An ``ip`` block's local ``connect`` statements are expanded to full paths while
parsing. Comments (direction, width and inferred output loads) are ignored.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..diagnostics import Diagnostic, DiagSink, Severity, Span
from ..frontends.config_lexer import ConfigLexError, tokenize
from ..frontends.config_parser import ConfigParseError, ConfigParser
from ..ir import expr as E
from ..ir.config_model import ConfigModel
from ..source import LineMap, read_source
from .expr_utils import _base_ref, _prefix_lvalue
from .paths import rel_posix


@dataclass
class IpStmt:
    path: tuple[str, ...]
    module: str
    params: dict[str, E.Expr]
    rtl_file: str
    span: Optional[Span]
    rtl_span: Optional[Span]
    source: str

@dataclass
class ConnectStmtRaw:
    lhs: E.Expr
    rhs: E.Expr
    span: Optional[Span]
    source: str

@dataclass
class PortStmt:
    path: tuple[str, ...]
    direction: str
    range_expr: Optional[tuple[E.Expr, E.Expr]]
    span: Optional[Span]
    source: str

@dataclass
class WireStmt:
    path: tuple[str, ...]
    range_expr: Optional[tuple[E.Expr, E.Expr]]
    span: Optional[Span]
    source: str

@dataclass
class DesignFragment:
    rel: str
    path: Path
    text: str
    ips: list[IpStmt] = field(default_factory=list)
    connections: list[ConnectStmtRaw] = field(default_factory=list)
    ports: list[PortStmt] = field(default_factory=list)
    wires: list[WireStmt] = field(default_factory=list)
    naming: str = "full"

class DesignFragmentParser(ConfigParser):
    def __init__(self, text: str, lines: LineMap, file_path: Path, root_dir: Path, sink: DiagSink) -> None:
        super().__init__(text, lines, file_path, ConfigModel(), root_dir, sink, is_main=True)
        self.ips: list[IpStmt] = []
        self.connections: list[ConnectStmtRaw] = []
        self.ports: list[PortStmt] = []
        self.wires: list[WireStmt] = []
        self.naming = "full"
        self._naming_seen = False
        self.rel = rel_posix(file_path, root_dir)

    def _parse_design_path(self) -> tuple[tuple[str, ...], Span]:
        p = self.parse_path_ref(False)
        if p.root_abs or not p.parts:
            self.err("E_CFG_SYNTAX", "expected a relative dotted hierarchy path", self.cur)
        return tuple(p.parts), p.span

    def parse(self) -> None:
        while not self.at_kind("EOF"):
            if self.accept(";"):
                continue
            tok = self.cur
            if tok.kind != "IDENT":
                self.err("E_CFG_SYNTAX", f"expected ip/connect/port/wire statement, got {self.describe(tok)}", tok)
            kw = tok.value
            if kw == "ip":
                start = self.advance()
                parts, pspan = self._parse_design_path()
                self.expect(":")
                mod_tok = self.expect_kind("IDENT")
                params: dict[str, E.Expr] = {}
                if self.accept("("):
                    if not self.at(")"):
                        while True:
                            pn = self.expect_kind("IDENT")
                            self.expect("=")
                            pe = self.parse_expr(0)
                            if pn.value in params:
                                self.err("E_CFG_DUP", f"duplicate parameter override {pn.value!r}", pn)
                            params[pn.value] = pe
                            if not self.accept(","):
                                break
                    self.expect(")")
                self.expect("from")
                file_tok = self.expect_kind("STRING")
                if self.accept("{"):
                    # Per-instance block: connect LHS is a local port name (no
                    # hierarchy prefix); RHS stays an explicit top-rooted expression.
                    while not self.at("}"):
                        if self.at_kind("EOF"):
                            self.err("E_CFG_SYNTAX", "unterminated ip block (expected '}')", self.cur)
                        if self.accept(";"):
                            continue
                        btok = self.cur
                        if btok.kind != "IDENT" or btok.value != "connect":
                            self.err("E_CFG_SYNTAX",
                                     f"expected connect statement inside ip block, got {self.describe(btok)}", btok)
                        cstart = self.advance()
                        lhs_local = self.parse_expr(0)
                        self.expect("=")
                        rhs = self.parse_expr(0)
                        semi = self.expect(";")
                        if not self._is_lvalue_shape(lhs_local):
                            self.err("E_CFG_SYNTAX", "left-hand side of connect must be a path target", cstart)
                        base = _base_ref(lhs_local)
                        if base is None or len(base.parts) != 1:
                            self.err("E_CFG_SYNTAX",
                                     "connect inside an ip block must use a local port name on the left "
                                     "(omit the hierarchy prefix)", cstart)
                        lhs = _prefix_lvalue(lhs_local, parts)
                        self.connections.append(ConnectStmtRaw(lhs, rhs, self._span(cstart, semi), self.rel))
                    close_tok = self.expect("}")
                    self.accept(";")
                    end_tok = close_tok
                else:
                    end_tok = self.expect(";")
                self.ips.append(IpStmt(
                    path=parts, module=mod_tok.value, params=params,
                    rtl_file=file_tok.value, span=self._span(start, end_tok),
                    rtl_span=file_tok.span, source=self.rel,
                ))
            elif kw == "connect":
                start = self.advance()
                lhs = self.parse_expr(0)
                self.expect("=")
                rhs = self.parse_expr(0)
                semi = self.expect(";")
                if not self._is_lvalue_shape(lhs):
                    self.err("E_CFG_SYNTAX", "left-hand side of connect must be a path target", start)
                self.connections.append(ConnectStmtRaw(lhs, rhs, self._span(start, semi), self.rel))
            elif kw == "port":
                start = self.advance()
                parts, _ = self._parse_design_path()
                dtok = self.expect_kind("IDENT")
                if dtok.value not in ("input", "output", "inout"):
                    self.err("E_CFG_SYNTAX", f"expected input/output/inout, got {dtok.value!r}", dtok)
                rng = self.parse_range() if self.at("[") else None
                semi = self.expect(";")
                self.ports.append(PortStmt(parts, dtok.value, rng, self._span(start, semi), self.rel))
            elif kw == "wire":
                start = self.advance()
                parts, _ = self._parse_design_path()
                rng = self.parse_range() if self.at("[") else None
                semi = self.expect(";")
                self.wires.append(WireStmt(parts, rng, self._span(start, semi), self.rel))
            elif kw == "naming":
                start = self.advance()
                if self._naming_seen:
                    self.err("E_CFG_DUP", "duplicate 'naming' directive", tok)
                self._naming_seen = True
                val = self.expect_kind("IDENT")
                if val.value not in ("full", "shortest"):
                    self.err("E_CFG_SYNTAX", f"invalid naming policy {val.value!r} (expected 'full' or 'shortest')", val)
                self.naming = val.value
                self.expect(";")
            else:
                self.err("E_CFG_SYNTAX",
                         f"unknown statement {kw!r} (expected ip, connect, port, wire)", tok)

def parse_design_fragment(path: Path, root: Path) -> tuple[DesignFragment, list[Diagnostic]]:
    sink = DiagSink()
    rel = rel_posix(path, root)
    try:
        text, lines = read_source(path, root)
    except OSError as exc:
        sink.error("E_FILE_NOT_FOUND", str(exc))
        return DesignFragment(rel, path, ""), sink.items
    frag = DesignFragment(rel, path, text.replace("\r\n", "\n").replace("\r", "\n"))
    try:
        parser = DesignFragmentParser(frag.text, lines, path, root, sink)
        parser.parse()
        frag.ips = parser.ips
        frag.connections = parser.connections
        frag.ports = parser.ports
        frag.wires = parser.wires
        frag.naming = parser.naming
    except ConfigLexError as exc:
        sink.items.append(exc.diag)
    except ConfigParseError as exc:
        sink.items.append(exc.diag)
    except AssertionError:
        # unexpected parser fallthrough already recorded diagnostic through err()
        pass
    return frag, sink.items

def parse_expr_string(text: str, file_label: str = "<expression>") -> tuple[Optional[E.Expr], Optional[Diagnostic]]:
    """Parse a standalone expression string (parameter overrides, UI helper calls)."""
    sink = DiagSink()
    lines = LineMap(text, file_label)
    try:
        tokens = tokenize(text, lines)
        parser = ConfigParser(text, lines, Path(file_label), ConfigModel(), Path("."), sink, is_main=True)
        parser.tokens = tokens
        parser.i = 0
        if not tokens:
            return None, Diagnostic(Severity.ERROR, "E_CFG_SYNTAX", "empty expression", lines.span(0, 0))
        expr = parser.parse_expr(0)
        if parser.cur.kind != "EOF":
            return None, Diagnostic(Severity.ERROR, "E_CFG_SYNTAX",
                                    f"unexpected token {parser.describe(parser.cur)} in expression",
                                    parser.cur.span)
        return expr, None
    except (ConfigLexError, ConfigParseError) as exc:
        return None, exc.diag
    except AssertionError:
        return None, sink.items[0] if sink.items else Diagnostic(Severity.ERROR, "E_CFG_SYNTAX",
                                                                 "invalid expression", lines.span(0, max(0, len(text))))
