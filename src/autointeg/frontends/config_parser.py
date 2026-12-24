# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from ..diagnostics import Diagnostic, DiagSink, Severity, Span
from ..source import LineMap, read_source
from .filelist import parse_filelist
from ..ir import expr as E
from ..ir.config_model import (
    ConfigModel,
    ConnectionStmt,
    InstanceNode,
    NetDecl,
    TopPort,
)
from .config_lexer import ConfigLexError, Token, tokenize

BINARY_PREC = E.BINARY_PREC
TERNARY_PREC = E.TERNARY_PREC


class ConfigParseError(Exception):
    def __init__(self, diag: Diagnostic):
        super().__init__(diag.message)
        self.diag = diag


class ConfigParser:
    def __init__(
        self,
        text: str,
        lines: LineMap,
        file_path: Path,
        model: ConfigModel,
        root_dir: Path,
        sink: DiagSink,
        is_main: bool,
        include_stack: tuple[Path, ...] = (),
    ) -> None:
        self.tokens = tokenize(text, lines)
        self.lines = lines
        self.i = 0
        self.file_dir = Path(file_path).resolve().parent
        self.file_path = Path(file_path).resolve()
        self.model = model
        self.root_dir = Path(root_dir).resolve()
        self.sink = sink
        self.is_main = is_main
        self.scope: list[str] = []
        self.include_stack = include_stack
        self.text = text

    # ---- token helpers -------------------------------------------------
    @property
    def cur(self) -> Token:
        return self.tokens[self.i]

    def peek(self, k: int = 1) -> Token:
        j = min(self.i + k, len(self.tokens) - 1)
        return self.tokens[j]

    def advance(self) -> Token:
        t = self.cur
        if self.i < len(self.tokens) - 1:
            self.i += 1
        return t

    def at(self, value: str) -> bool:
        return self.cur.kind in ("IDENT", "OP", "NUMBER") and self.cur.value == value

    def at_kind(self, kind: str) -> bool:
        return self.cur.kind == kind

    def accept(self, value: str) -> Optional[Token]:
        if self.at(value):
            return self.advance()
        return None

    def expect(self, value: str, code: str = "E_CFG_SYNTAX") -> Token:
        if self.at(value):
            return self.advance()
        self.err(code, f"expected {value!r}, got {self.describe(self.cur)}", self.cur)
        raise AssertionError  # unreachable

    def expect_kind(self, kind: str, code: str = "E_CFG_SYNTAX") -> Token:
        if self.cur.kind == kind:
            return self.advance()
        self.err(code, f"expected {kind}, got {self.describe(self.cur)}", self.cur)
        raise AssertionError

    @staticmethod
    def describe(t: Token) -> str:
        if t.kind == "EOF":
            return "end of file"
        return f"{t.kind} {t.value!r}"

    def err(self, code: str, message: str, tok: Optional[Token] = None) -> None:
        tok = tok or self.cur
        raise ConfigParseError(Diagnostic(Severity.ERROR, code, message, tok.span))

    def _span(self, start: Token, end: Token) -> Span:
        return Span(start.span.start, end.span.end)

    def _rel_to_root(self, path_str: str, base: Optional[Path] = None) -> str:
        base = base or self.file_dir
        p = Path(path_str)
        if not p.is_absolute():
            p = base / p
        p = p.resolve()
        try:
            rel = os.path.relpath(p, self.root_dir)
        except ValueError:
            return p.as_posix()
        return Path(rel).as_posix()

    def _abs_path(self, rel_or_abs: str) -> Path:
        p = Path(rel_or_abs)
        if p.is_absolute():
            return p
        return (self.root_dir / p).resolve()

    # ---- top-level -----------------------------------------------------
    def parse(self) -> None:
        seen = {"project": 0, "rtl": 0, "top": 0}
        naming_seen = 0
        while not self.at_kind("EOF"):
            if self.accept(";"):
                continue
            tok = self.cur
            if tok.kind != "IDENT":
                self.err("E_CFG_SYNTAX", f"unexpected {self.describe(tok)} at top level", tok)
            kw = tok.value
            if kw == "project":
                if not self.is_main:
                    self.err("E_CFG_SYNTAX", "'project' is only allowed in the main config file", tok)
                seen["project"] += 1
                self.advance()
                name = self.expect_kind("IDENT")
                self.accept(";")
                self.model.project = name.value
            elif kw == "naming":
                if not self.is_main:
                    self.err("E_CFG_SYNTAX", "'naming' is only allowed in the main config file", tok)
                naming_seen += 1
                self.advance()
                val = self.expect_kind("IDENT")
                if val.value not in ("full", "shortest"):
                    self.err("E_CFG_SYNTAX", f"invalid naming policy {val.value!r} (expected 'full' or 'shortest')", val)
                elif self.is_main:
                    self.model.naming = val.value
                self.accept(";")
            elif kw == "rtl":
                if not self.is_main:
                    self.err("E_CFG_SYNTAX", "'rtl' is only allowed in the main config file", tok)
                seen["rtl"] += 1
                self.parse_rtl_block()
            elif kw == "top":
                if not self.is_main:
                    self.err("E_CFG_SYNTAX", "'top' is only allowed in the main config file", tok)
                seen["top"] += 1
                self.parse_top_block()
            elif kw == "hierarchy":
                self.parse_hierarchy_block()
            elif kw == "connections":
                self.parse_connections_block()
            elif kw == "include":
                self.parse_include()
            else:
                self.err("E_CFG_SYNTAX", f"unknown top-level keyword {kw!r}", tok)
            for k in ("project", "rtl", "top"):
                if seen[k] > 1:
                    self.err("E_CFG_DUP", f"duplicate '{k}' block", tok)
            if naming_seen > 1:
                self.err("E_CFG_DUP", "duplicate 'naming' directive", tok)
        if self.is_main:
            for k in ("project", "rtl", "top"):
                if seen[k] == 0:
                    self.err("E_CFG_SYNTAX", f"missing required '{k}' section", self.tokens[0])

    def parse_include(self) -> None:
        kw = self.expect("include")
        s = self.expect_kind("STRING")
        self.accept(";")
        inc_path = Path(s.value)
        if not inc_path.is_absolute():
            inc_path = self.file_dir / inc_path
        inc_path = inc_path.resolve()
        if inc_path in self.include_stack or inc_path == self.file_path:
            self.err("E_CFG_DUP", f"recursive include of {s.value!r}", s)
        if inc_path not in [Path(p).resolve() for p in self.include_stack]:
            # parse included file into same model (if not already included; duplicate include of same file is an error)
            key = inc_path.as_posix()
            if key in self.model.included_files:
                self.err("E_CFG_DUP", f"file {s.value!r} included more than once", s)
            try:
                text, lines = read_source(inc_path, self.root_dir)
            except OSError as e:
                self.err("E_FILE_NOT_FOUND", str(e), s)
            self.model.included_files.append(key)
            sub = ConfigParser(
                text, lines, inc_path, self.model, self.root_dir, self.sink,
                is_main=False, include_stack=self.include_stack + (self.file_path,),
            )
            sub.parse()

    def parse_rtl_block(self) -> None:
        self.expect("rtl")
        self.expect("{")
        while not self.at("}"):
            if self.at_kind("EOF"):
                self.err("E_CFG_SYNTAX", "unterminated rtl block")
            if self.accept(";"):
                continue
            wtok = self.expect_kind("IDENT")
            w = wtok.value
            if w in ("filelist", "file", "dir", "incdir"):
                st = self.expect_kind("STRING")
                self.accept(";")
                if w == "filelist":
                    fl_abs = Path(st.value)
                    if not fl_abs.is_absolute():
                        fl_abs = self.file_dir / fl_abs
                    fl_abs = fl_abs.resolve()
                    rel = self._rel_to_root(str(fl_abs))
                    if rel not in self.model.rtl_filelists:
                        self.model.rtl_filelists.append(rel)
                    fl_res = parse_filelist(fl_abs, self.sink)
                    for rf in fl_res.files:
                        rel_f = self._rel_to_root(str(rf))
                        if rel_f not in self.model.rtl_files:
                            self.model.rtl_files.append(rel_f)
                    for inc in fl_res.incdirs:
                        rel_i = self._rel_to_root(str(inc))
                        if rel_i not in self.model.incdirs:
                            self.model.incdirs.append(rel_i)
                    for df in fl_res.defines:
                        if df not in self.model.defines:
                            self.model.defines.append(df)
                elif w == "file":
                    rel = self._rel_to_root(st.value)
                    if rel not in self.model.rtl_files:
                        self.model.rtl_files.append(rel)
                    if rel not in self.model.rtl_explicit_files:
                        self.model.rtl_explicit_files.append(rel)
                elif w == "dir":
                    rel = self._rel_to_root(st.value)
                    if rel not in self.model.rtl_dirs:
                        self.model.rtl_dirs.append(rel)
                else:
                    rel = self._rel_to_root(st.value)
                    if rel not in self.model.incdirs:
                        self.model.incdirs.append(rel)
            elif w == "define":
                name = self.expect_kind("IDENT")
                val: Optional[str] = None
                line0 = name.span.start.line
                if self.accept("="):
                    # Collect the macro value tokens until ';', a closing '}' of the rtl block,
                    # or (when not inside brackets) the end of the physical line. Semicolon is optional.
                    parts: list[str] = []
                    depth = 0
                    while not self.at_kind("EOF"):
                        if self.at(";") and depth == 0:
                            break
                        if self.at("}") and depth == 0:
                            break
                        if depth == 0 and self.cur.span.start.line != line0:
                            break
                        if self.at("{") or self.at("("):
                            depth += 1
                        elif self.at("}") or self.at(")"):
                            depth -= 1
                        parts.append(self.advance().text)
                    val = "".join(parts).strip()
                self.accept(";")
                self.model.defines.append((name.value, val))
            else:
                self.err("E_CFG_SYNTAX", f"unknown rtl item {w!r}", wtok)
        self.expect("}")
        self.accept(";")

    def parse_top_block(self) -> None:
        self.expect("top")
        inst = self.expect_kind("IDENT")
        self.expect(":")
        mod = self.expect_kind("IDENT")
        self.model.top_instance = inst.value
        self.model.top_module = mod.value
        self.expect("{")
        while not self.at("}"):
            if self.at_kind("EOF"):
                self.err("E_CFG_SYNTAX", "unterminated top block")
            if self.accept(";"):
                continue
            dtok = self.expect_kind("IDENT")
            if dtok.value not in ("input", "output", "inout"):
                self.err("E_CFG_SYNTAX", f"expected port direction, got {dtok.value!r}", dtok)
            net_type = "wire"
            if self.at("wire") or self.at("reg") or self.at("logic"):
                nt = self.advance()
                net_type = nt.value
                if net_type == "reg":
                    self.err("E_CFG_UNSUPPORTED", "top port 'reg' is not supported; use wire or omit", nt)
            rng = None
            if self.at("["):
                rng = self.parse_range()
            name = self.expect_kind("IDENT")
            self.accept(";")
            self.model.top_ports.append(TopPort(name.value, dtok.value, rng, net_type, self._span(dtok, name)))
        self.expect("}")
        self.accept(";")

    def parse_range(self) -> tuple[E.Expr, E.Expr]:
        lb = self.expect("[")
        msb = self.parse_expr(0)
        self.expect(":")
        lsb = self.parse_expr(0)
        rb = self.expect("]")
        msb.span = msb.span or self._span(lb, rb)
        lsb.span = lsb.span or self._span(lb, rb)
        return msb, lsb

    def parse_hierarchy_block(self) -> None:
        self.expect("hierarchy")
        self.expect("{")
        self.parse_instance_list(self.model.hierarchy)
        self.expect("}")
        self.accept(";")

    def parse_instance_list(self, out: list[InstanceNode]) -> None:
        while not self.at("}") and not self.at_kind("EOF"):
            if self.accept(";"):
                continue
            n_tok = self.expect_kind("IDENT")
            self.expect(":")
            m_tok = self.expect_kind("IDENT")
            params: dict[str, E.Expr] = {}
            if self.at("("):
                self.advance()
                if not self.at(")"):
                    while True:
                        pn = self.expect_kind("IDENT")
                        self.expect("=")
                        pv = self.parse_expr(0)
                        if pn.value in params:
                            self.err("E_CFG_DUP", f"duplicate parameter override {pn.value!r}", pn)
                        params[pn.value] = pv
                        if not self.accept(","):
                            break
                self.expect(")")
            children: list[InstanceNode] = []
            end_tok = m_tok
            if self.at("{"):
                self.advance()
                self.parse_instance_list(children)
                end_tok = self.expect("}")
                self.accept(";")
            else:
                end_tok = self.accept(";") or m_tok
                if not children and end_tok is m_tok and not self.at("}") and not self.at_kind("EOF") and not self.at(","):
                    # bare next declaration without semicolon: allow if next ident ':'? keep strict-ish
                    pass
            out.append(InstanceNode(n_tok.value, m_tok.value, params, children, self._span(n_tok, end_tok)))

    def parse_connections_block(self) -> None:
        self.expect("connections")
        self.expect("{")
        self.parse_conn_items()
        self.expect("}")
        self.accept(";")

    def parse_conn_items(self) -> None:
        while not self.at("}") and not self.at_kind("EOF"):
            if self.accept(";"):
                continue
            if self.at("wire"):
                if self.scope:
                    self.err("E_CFG_UNSUPPORTED", "'wire' declarations are only allowed at top-level connections", self.cur)
                self.advance()
                rng = None
                if self.at("["):
                    rng = self.parse_range()
                name = self.expect_kind("IDENT")
                self.expect(";")
                self.model.net_decls.append(NetDecl(name.value, rng, "wire", self._span(name, name)))
                continue
            if self.at("scope"):
                self.advance()
                start = self.cur
                root_abs = bool(self.accept("/"))
                parts = [self.expect_kind("IDENT").value]
                while self.accept("."):
                    parts.append(self.expect_kind("IDENT").value)
                if not root_abs and self.scope:
                    full_scope = self.scope + parts
                else:
                    full_scope = parts
                self.expect("{")
                old_scope = self.scope
                self.scope = full_scope
                try:
                    self.parse_conn_items()
                finally:
                    self.scope = old_scope
                self.expect("}")
                self.accept(";")
                continue
            # connection statement
            start_tok = self.cur
            lhs = self.parse_expr(0)
            self.expect("=")
            rhs = self.parse_expr(0)
            semi = self.expect(";")
            if not self._is_lvalue_shape(lhs):
                self.err("E_CFG_SYNTAX", "left-hand side of a connection must be an endpoint path with optional constant select", start_tok)
            raw_l = self.text[start_tok.span.start.offset:semi.span.start.offset]
            self.model.connections.append(
                ConnectionStmt(lhs=lhs, rhs=rhs, lhs_raw=raw_l.strip(), rhs_raw=E.render_expr(rhs),
                               scope=tuple(self.scope), span=self._span(start_tok, semi))
            )

    @staticmethod
    def _is_lvalue_shape(e: E.Expr) -> bool:
        if isinstance(e, E.PathRef):
            return True
        if isinstance(e, (E.Index, E.Slice, E.PartSelect)):
            return ConfigParser._is_lvalue_shape(e.expr)
        if isinstance(e, E.Paren):
            return ConfigParser._is_lvalue_shape(e.expr)
        return False

    # ---- expression parser (Pratt) ------------------------------------
    def parse_expr(self, min_prec: int) -> E.Expr:
        left = self.parse_unary()
        while True:
            tok = self.cur
            if tok.kind == "OP" and tok.value == "?" and TERNARY_PREC >= min_prec:
                self.advance()
                then_e = self.parse_expr(0)
                self.expect(":")
                else_e = self.parse_expr(TERNARY_PREC)
                end_tok = self.tokens[self.i - 1]
                left = E.Ternary(cond=left, then_expr=then_e, else_expr=else_e, span=self._span_from_expr(left, end_tok))
                continue
            if tok.kind == "OP" and tok.value in BINARY_PREC:
                prec = BINARY_PREC[tok.value]
                if prec >= min_prec:
                    self.advance()
                    next_min = prec if tok.value == "**" else prec + 1
                    right = self.parse_expr(next_min)
                    left = E.Binary(op=tok.value, left=left, right=right, span=self._expr_span(left, right))
                    continue
            break
        return left

    def parse_unary(self) -> E.Expr:
        tok = self.cur
        if tok.kind == "OP" and tok.value in (
            "+", "-", "!", "~", "&", "|", "^", "~&", "~|", "~^", "^~"
        ):
            self.advance()
            operand = self.parse_unary()
            return E.Unary(op=tok.value, operand=operand, span=Span(tok.span.start, operand.span.end if operand.span else tok.span.end))
        return self.parse_postfix()

    def parse_postfix(self) -> E.Expr:
        e = self.parse_primary()
        while self.at("["):
            lb = self.advance()
            first = self.parse_expr(0)
            if self.at("+:") or self.at("-:"):
                op_tok = self.advance()
                width_e = self.parse_expr(0)
                rb = self.expect("]")
                e = E.PartSelect(expr=e, base=first, width_expr=width_e, op=op_tok.value,
                                 span=Span(e.span.start if e.span else lb.span.start, rb.span.end))
            elif self.accept(":"):
                second = self.parse_expr(0)
                rb = self.expect("]")
                e = E.Slice(expr=e, msb=first, lsb=second, span=Span(e.span.start if e.span else lb.span.start, rb.span.end))
            else:
                rb = self.expect("]")
                e = E.Index(expr=e, index=first, span=Span(e.span.start if e.span else lb.span.start, rb.span.end))
        return e

    def _expr_span(self, a: E.Expr, b: E.Expr) -> Optional[Span]:
        if a.span is not None and b.span is not None:
            return Span(a.span.start, b.span.end)
        return a.span or b.span

    def _span_from_expr(self, a: E.Expr, end_tok: Token) -> Optional[Span]:
        if a.span is not None:
            return Span(a.span.start, end_tok.span.end)
        return end_tok.span

    def parse_primary(self) -> E.Expr:
        tok = self.cur
        if tok.kind == "NUMBER":
            self.advance()
            try:
                lit = E.parse_verilog_literal(tok.value)
            except ValueError as ex:
                self.err("E_CFG_SYNTAX", str(ex), tok)
            lit.span = tok.span
            return lit
        if tok.kind == "OP" and tok.value == "(":
            lp = self.advance()
            inner = self.parse_expr(0)
            rp = self.expect(")")
            inner.span = Span(lp.span.start, rp.span.end)
            return E.Paren(expr=inner, span=inner.span)
        if tok.kind == "OP" and tok.value == "{":
            return self.parse_concat()
        if tok.kind == "OP" and tok.value == "/":
            # root-absolute path reference inside a scope
            self.advance()
            return self.parse_path_ref(True)
        if tok.kind == "IDENT":
            return self.parse_path_ref(False)
        self.err("E_CFG_SYNTAX", f"unexpected {self.describe(tok)} in expression", tok)
        raise AssertionError

    def parse_path_ref(self, root_abs: bool) -> E.PathRef:
        first = self.expect_kind("IDENT")
        parts = [first.value]
        last = first
        while self.at("."):
            self.advance()
            nxt = self.expect_kind("IDENT")
            parts.append(nxt.value)
            last = nxt
        span = self._span(first, last)
        if parts[0] == "top":
            return E.PathRef(parts=tuple(parts), root_abs=False, span=span)
        if root_abs:
            return E.PathRef(parts=tuple(parts), root_abs=True, span=span)
        if self.scope and len(parts) > 1:
            # relative path inside a scope block
            return E.PathRef(parts=tuple(self.scope) + tuple(parts), root_abs=False, span=span)
        return E.PathRef(parts=tuple(parts), root_abs=False, span=span)

    def parse_concat(self) -> E.Expr:
        lb = self.expect("{")
        if self.at("}"):
            self.err("E_CFG_SYNTAX", "empty concatenation '{}' is not allowed", self.cur)
        first = self.parse_expr(0)
        if self.at("{"):
            # replication { count { items } }
            self.advance()
            items: list[E.Expr] = []
            if self.at("}"):
                self.err("E_CFG_SYNTAX", "empty replication body", self.cur)
            while True:
                items.append(self.parse_expr(0))
                if not self.accept(","):
                    break
            self.expect("}")
            rb = self.expect("}")
            return E.Replicate(count=first, items=items, span=Span(lb.span.start, rb.span.end))
        items = [first]
        while self.accept(","):
            items.append(self.parse_expr(0))
        rb = self.expect("}")
        return E.Concat(items=items, span=Span(lb.span.start, rb.span.end))


def parse_config_text(
    text: str,
    path: str | Path,
    root: Optional[str | Path] = None,
    sink: Optional[DiagSink] = None,
) -> tuple[ConfigModel, list[Diagnostic]]:
    """Parse config text as if it were read from ``path`` (used for in-memory verification)."""
    sink = sink or DiagSink()
    p = Path(path).resolve()
    root_dir = Path(root).resolve() if root is not None else p.parent
    try:
        rel_cfg = p.relative_to(root_dir).as_posix()
    except ValueError:
        rel_cfg = p.as_posix()
    model = ConfigModel(config_path=rel_cfg, root_dir=str(root_dir))
    lines = LineMap(text, rel_cfg)
    try:
        parser = ConfigParser(text, lines, p, model, root_dir, sink, is_main=True)
        parser.parse()
    except ConfigLexError as e:
        sink.items.append(e.diag)
    except ConfigParseError as e:
        sink.items.append(e.diag)
    model.config_path = rel_cfg
    model.root_dir = str(root_dir)
    return model, sink.items


def parse_config_file(
    path: str | Path,
    root: Optional[str | Path] = None,
    sink: Optional[DiagSink] = None,
) -> tuple[ConfigModel, list[Diagnostic]]:
    """Parse a .cfg file (recursively expanding includes). Never raises for user errors."""
    sink = sink or DiagSink()
    p = Path(path).resolve()
    root_dir = Path(root).resolve() if root is not None else p.parent
    try:
        rel_cfg = p.relative_to(root_dir).as_posix()
    except ValueError:
        rel_cfg = p.as_posix()
    model = ConfigModel(config_path=rel_cfg, root_dir=str(root_dir))
    try:
        text, lines = read_source(p, root_dir)
    except OSError as e:
        sink.error("E_FILE_NOT_FOUND", str(e))
        return model, sink.items
    try:
        parser = ConfigParser(text, lines, p, model, root_dir, sink, is_main=True)
        parser.parse()
    except ConfigLexError as e:
        sink.items.append(e.diag)
    except ConfigParseError as e:
        sink.items.append(e.diag)
    model.config_path = rel_cfg
    model.root_dir = str(root_dir)
    return model, sink.items
