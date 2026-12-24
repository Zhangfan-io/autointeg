# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..diagnostics import Diagnostic, Severity, Span
from ..source import LineMap


@dataclass
class Token:
    kind: str          # IDENT | NUMBER | STRING | OP | EOF
    value: str         # raw text (strings keep quotes? no: decoded for STRING value, raw in text)
    start: int
    end: int
    span: Span
    text: str = ""     # raw source text

    def __repr__(self) -> str:
        return f"Token({self.kind}, {self.value!r}@{self.start})"


class ConfigLexError(Exception):
    def __init__(self, diag: Diagnostic):
        super().__init__(diag.message)
        self.diag = diag


_PUNCT = [
    "===", "!==", "<<<", ">>>", "~^", "^~", "~&", "~|", "==", "!=", "<=", ">=", "&&", "||", "<<", ">>", "**", "+:", "-:",
    "+", "-", "*", "/", "%", "&", "|", "^", "~", "!", "<", ">", "?", ":", ";", ",", ".", "[", "]", "{", "}",
    "(", ")", "=", "@", "#",
]

_IDENT_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_IDENT_CHARS = _IDENT_START | set("0123456789$")


def tokenize(text: str, lines: LineMap) -> list[Token]:
    toks: list[Token] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n\f\v":
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i + 2)
            i = n if j < 0 else j + 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            if j < 0:
                span = lines.span(i, n)
                raise ConfigLexError(Diagnostic(Severity.ERROR, "E_CFG_SYNTAX", "unterminated block comment", span))
            i = j + 2
            continue
        # strings
        if ch == '"':
            j = i + 1
            buf: list[str] = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    esc = text[j + 1]
                    buf.append({"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}.get(esc, esc))
                    j += 2
                else:
                    if text[j] == "\n":
                        span = lines.span(i, j + 1)
                        raise ConfigLexError(Diagnostic(Severity.ERROR, "E_CFG_SYNTAX", "unterminated string literal", span))
                    buf.append(text[j])
                    j += 1
            if j >= n:
                span = lines.span(i, n)
                raise ConfigLexError(Diagnostic(Severity.ERROR, "E_CFG_SYNTAX", "unterminated string literal", span))
            j += 1
            toks.append(Token("STRING", "".join(buf), i, j, lines.span(i, j), text[i:j]))
            i = j
            continue
        # identifiers
        if ch in _IDENT_START:
            j = i + 1
            while j < n and text[j] in _IDENT_CHARS:
                j += 1
            toks.append(Token("IDENT", text[i:j], i, j, lines.span(i, j), text[i:j]))
            i = j
            continue
        # numbers / Verilog literals
        if ch.isdigit() or (ch == "'" and i + 1 < n and (text[i + 1] in "bBoOdDhH01xXzZ")):
            j = i
            if text[i].isdigit():
                while j < n and (text[j].isdigit() or text[j] == "_"):
                    j += 1
            # optional based part
            if j < n and text[j] == "'":
                k = j + 1
                if k < n and text[k] in "sS":
                    k += 1
                if k < n and text[k] in "bBoOdDhH":
                    k += 1
                    while k < n and (text[k] in "0123456789abcdefABCDEF_xXzZ?"):
                        k += 1
                    j = k
                elif k < n and text[k] in "01xXzZ":
                    j = k + 1
            tok_text = text[i:j]
            toks.append(Token("NUMBER", tok_text, i, j, lines.span(i, j), tok_text))
            i = j
            continue
        # punctuation / operators
        matched = None
        for p in _PUNCT:
            if text.startswith(p, i):
                matched = p
                break
        if matched is not None:
            j = i + len(matched)
            toks.append(Token("OP", matched, i, j, lines.span(i, j), matched))
            i = j
            continue
        span = lines.span(i, i + 1)
        raise ConfigLexError(Diagnostic(Severity.ERROR, "E_CFG_SYNTAX", f"unexpected character {ch!r}", span))
    toks.append(Token("EOF", "", n, n, lines.span(n, n), ""))
    return toks
