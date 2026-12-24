# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Shared design tokens for the static HTML report, compare bundle and local workspace.

The report and the local workspace stay runtime-independent (the report is plain
offline HTML/CSS, the workspace is served by the loopback server), but both consume
this single source of truth so colours, typography, radius and direction semantics
never drift apart again.
"""
from __future__ import annotations

FONT_STACK = (
    '-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei UI","PingFang SC",'
    '"Noto Sans SC","Noto Sans CJK SC","DejaVu Sans",sans-serif'
)

TOKENS_CSS = (
    ":root{\n"
    f"  --font:{FONT_STACK};\n"
    "  --mono:var(--font);\n"
    "  --fs-title:18px; --fs-heading:15px; --fs-body:13px; --fs-small:12px;\n"
    "  --sidebar-width:252px;\n"
    "  --bg:#f4f6f8; --card:#ffffff; --border:#d8dee4; --border-soft:#e9edf1;\n"
    "  --surface:#fafbfc; --hover:#f2f5f8;\n"
    "  --text:#1f2933; --text-soft:#344054; --muted:#5f6b7a; --muted-2:#475467;\n"
    "  --accent:#0b63c5; --accent-soft:#e8f1fc; --accent-strong:#0955aa;\n"
    "  --brand:#163b65; --brand-soft:#eaf2fb;\n"
    "  --ok:#16794a; --ok-bg:#e6f6ee; --warn:#946000; --warn-bg:#fff4d8;\n"
    "  --err:#b42318; --err-bg:#fdecea;\n"
    "  --dir-input:#0b63c5; --dir-output:#16794a; --dir-inout:#6b3fa0;\n"
    "}\n"
)

DIRECTION_CSS = (
    ".dir-text{font-size:var(--fs-small);font-weight:600;white-space:nowrap}\n"
    ".dir-text.dir-input{color:var(--dir-input)}\n"
    ".dir-text.dir-output{color:var(--dir-output)}\n"
    ".dir-text.dir-inout{color:var(--dir-inout)}\n"
    ".dir-text.dir-wire{color:var(--warn)}\n"
    ".dir-legend{display:inline-flex;align-items:center;gap:4px 10px;flex-wrap:wrap;"
    "font-size:var(--fs-small);color:var(--muted);font-weight:400}\n"
    ".dir-legend .lg{display:inline-flex;align-items:center;gap:4px}\n"
)


def shared_css() -> str:
    return TOKENS_CSS + DIRECTION_CSS


def compose_ui_css(app_css: str) -> str:
    """Return the workspace stylesheet with shared tokens prepended."""
    return shared_css() + app_css


def direction_legend_html() -> str:
    return (
        '<span class="dir-legend" aria-label="方向图例">'
        '<span class="lg"><span class="dir-text dir-input">input</span> 输入</span>'
        '<span class="lg"><span class="dir-text dir-output">output</span> 输出</span>'
        '<span class="lg"><span class="dir-text dir-inout">inout</span> 双向</span>'
        '</span>'
    )
