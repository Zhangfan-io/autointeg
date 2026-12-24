# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Static EDA-style multi-page HTML review report.

Pages:
  report.html                         overview (status + design metrics + quick links)
  report/checks.html                  errors / warnings grouped by code + code summary
  report/hierarchy.html               encapsulation hierarchy + bottom-level instances
  report/signals.html                 unified signal browser: offline typed search + hierarchy
  report/signals/scope-NNNN.html      encapsulation/top module pages (ports, local signals, leaf connections)
  report/signals/nets-NNNN.html       canonical connection groups (paginated)
  report/connections.tsv              one row per canonical net group (full connection table)
  report/summary.md                   compact Markdown summary (lookup aid)
  report/style.css                    shared stylesheet

Only report/signals.html uses local offline JavaScript (search.js + search-data.js) for
port/signal/module search; every other page has no <script>, no fetch/XHR and no external
assets. Every link is relative and works from file://. Information is rendered once from the
in-memory model.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from html import escape
import json
import math
from typing import Any, Iterable, Optional

from ..analysis.baseline import _normalize_term, _term_sort_key, render_term
from ..analysis.netlist import EndpointKey, FlatResult
from ..ir import expr as E
from ..ir.rtl_model import ModuleDecl, PortDecl
from ..theme import direction_legend_html, shared_css

NETS_PER_PAGE = 60


def _e(v: Any) -> str:
    return escape(str(v), quote=True)


def _loc(d: Any) -> str:
    sp = getattr(d, "span", None)
    if sp is None:
        return ""
    s = sp.start
    return f"{s.file}:{s.line}:{s.col}"


def _diag_dict(d: Any) -> dict[str, Any]:
    return d.to_dict() if hasattr(d, "to_dict") else dict(d)


def _ep_port_label(k: EndpointKey) -> str:
    return f"top.{k.port}" if k.kind == "top" else f"{k.path}.{k.port}"


def _ep_label(k: EndpointKey) -> str:
    return f"{_ep_port_label(k)}[{k.bit}]"


def _ranges(nums: Iterable[int]) -> str:
    vals = sorted(set(nums))
    if not vals:
        return ""
    out: list[str] = []
    a = b = vals[0]
    for v in vals[1:]:
        if v == b + 1:
            b = v
        else:
            out.append(str(a) if a == b else f"{b}:{a}")
            a = b = v
    out.append(str(a) if a == b else f"{b}:{a}")
    return ", ".join(out)


def _range_text(rng: Any, width: int) -> str:
    if rng is None:
        return "[0:0]" if width == 1 else f"[{width - 1}:0]"
    try:
        return f"[{E.render_expr(rng[0])}:{E.render_expr(rng[1])}]"
    except Exception:
        return f"[{width - 1}:0]"


def _range_bounds(rng: Any, width: int) -> tuple[int, int]:
    if rng is None:
        return width - 1, 0
    try:
        return int(E.eval_const(rng[0], {})), int(E.eval_const(rng[1], {}))
    except Exception:
        return width - 1, 0


def _width_cell(width: int, msb: int, lsb: int) -> str:
    """Professional width display: bit count, with declared range only when non-default."""
    if msb == width - 1 and lsb == 0:
        return str(width)
    return f'{width}<span class="rng">[{msb}:{lsb}]</span>'


def _width_plain(width: int, msb: int, lsb: int) -> str:
    if msb == width - 1 and lsb == 0:
        return str(width)
    return f"{width} [{msb}:{lsb}]"


@dataclass
class _Group:
    key: tuple
    gid: int = -1
    kind: str = "source"       # source | expression | const | undriven | inout
    title: str = ""
    detail: str = ""
    loads: set[EndpointKey] = field(default_factory=set)
    expr_uses: set[int] = field(default_factory=set)  # for source groups


@dataclass
class _NetIndex:
    groups: list[_Group]
    ep_to_gid: dict[EndpointKey, int]
    port_keys: dict[tuple[str, str, str], list[EndpointKey]] = field(default_factory=dict)
    primary_by_port: dict[tuple[str, str, str], int] = field(default_factory=dict)
    pages: int = 1

    def href(self, gid: int, prefix: str = "") -> str:
        page = gid // NETS_PER_PAGE + 1
        return f"{prefix}nets-{page:04d}.html#net-{gid}"

    def link_ep(self, k: Optional[EndpointKey], prefix: str, text: Optional[str] = None) -> str:
        if k is None:
            return _e(text or "")
        gid = self.ep_to_gid.get(k)
        label = _e(text if text is not None else _ep_label(k))
        if gid is None:
            return label
        return f'<a href="{self.href(gid, prefix)}">{label}</a>'

    def link_gid(self, gid: Optional[int], prefix: str, text: str) -> str:
        if gid is None:
            return _e(text)
        return f'<a href="{self.href(gid, prefix)}">{_e(text)}</a>'

    def primary_gid_for_port(self, kind: str, path: str, port: str) -> Optional[int]:
        return self.primary_by_port.get((kind, path, port))


def _build_net_index(flat: FlatResult) -> _NetIndex:
    groups_by_key: dict[tuple, _Group] = {}
    expr_sources: dict[tuple, list[tuple]] = {}

    def get(key: tuple, kind: str) -> _Group:
        g = groups_by_key.get(key)
        if g is None:
            g = _Group(key=key, kind=kind)
            groups_by_key[key] = g
        return g

    source_port_key = lambda ep: ("source", ep.kind, ep.path, ep.port)
    sink_keys = sorted(
        (k for k, m in flat.endpoints.items()
         if (k.kind == "leaf" and m.direction == "input") or (k.kind == "top" and m.direction == "output")),
        key=lambda k: k.sort_key(),
    )
    ep_to_group_key: dict[EndpointKey, tuple] = {}
    # inout groups
    for idx, grp in enumerate(sorted(flat.inout_groups, key=lambda g: tuple(x.sort_key() for x in g))):
        g = get(("inout", idx), "inout")
        g.title = "inout 并接"
        g.detail = "无方向并接：同组端点直接短接，无单一驱动源"
        for k in grp:
            g.loads.add(k)
            ep_to_group_key[k] = g.key
    # sink endpoints grouped by semantic driver
    for k in sink_keys:
        raw = flat.sink_drivers.get(k)
        term = _normalize_term(raw)
        if term is None:
            g = get(("undriven",), "undriven")
            g.loads.add(k)
            ep_to_group_key[k] = g.key
        elif term[0] == "src":
            src_ep: EndpointKey = term[1]
            key = source_port_key(src_ep)
            g = get(key, "source")
            g.loads.add(k)
            ep_to_group_key[k] = key
        elif term[0] == "const":
            key = ("const", term[1])
            g = get(key, "const")
            g.loads.add(k)
            ep_to_group_key[k] = key
        else:
            key = ("expr", term)
            g = get(key, "expression")
            g.loads.add(k)
            ep_to_group_key[k] = key
            for s in _term_sources(term):
                skey = source_port_key(s)
                get(skey, "source")
                expr_sources.setdefault(skey, []).append(key)
    # any endpoint still unmapped (e.g. undriven inout) -> inout or undriven
    for k, m in flat.endpoints.items():
        if k in ep_to_group_key:
            continue
        if m.direction == "inout":
            key = ("inout", -1000 - len(groups_by_key))
            g = get(key, "inout")
        elif (k.kind == "leaf" and m.direction == "output") or (k.kind == "top" and m.direction == "input"):
            # source with no direct/expression load => omitted from connection groups
            continue
        else:
            key = ("undriven",)
            g = get(key, "undriven")
        g.loads.add(k)
        ep_to_group_key[k] = key
    # all bits of an existing source port group map to that source group
    for k, m in sorted(flat.endpoints.items(), key=lambda kv: kv[0].sort_key()):
        if (k.kind == "leaf" and m.direction == "output") or (k.kind == "top" and m.direction == "input"):
            skey = source_port_key(k)
            if skey in groups_by_key and k not in ep_to_group_key:
                ep_to_group_key[k] = skey

    # deterministic group order and titles
    def gsort(item):
        key, g = item
        if g.kind == "undriven":
            return (9, "")
        if g.kind == "inout":
            return (8, str(key))
        if g.kind == "const":
            return (7, str(key))
        if g.kind == "source":
            return (1, f"{key[1]}:{key[2]}:{key[3]}")
        return (5, _term_sort_key(g.key[1]) if isinstance(g.key[1], tuple) else repr(g.key))
    ordered = [g for _k, g in sorted(groups_by_key.items(), key=gsort)]
    for gid, g in enumerate(ordered):
        g.gid = gid
        if g.kind == "source":
            _kind, ek, ep, eport = g.key
            if ek == "top":
                g.title = f"top.{eport}"
            else:
                g.title = f"{ep}.{eport}"
            g.detail = "直接连线源（端口）"
        elif g.kind == "const":
            g.title = "常量 " + ("1'b1" if g.key[1] else "1'b0")
            g.detail = "常量驱动"
        elif g.kind == "expression":
            g.detail = render_term(g.key[1])
            title = g.detail
            if len(title) > 90:
                title = title[:87] + "..."
            g.title = title
        elif g.kind == "undriven":
            g.title = "未驱动"
            g.detail = "未连接 / 无驱动源"
    # fill source -> expression uses (by gid)
    key_to_gid = {g.key: g.gid for g in ordered}
    for g in ordered:
        g.expr_uses = set()
    for skey, target_keys in expr_sources.items():
        sg = groups_by_key.get(skey)
        if sg is None:
            continue
        for tk in target_keys:
            tg = groups_by_key.get(tk)
            if tg is not None:
                sg.expr_uses.add(tg.gid)
    ep_to_gid = {k: key_to_gid[gk] for k, gk in ep_to_group_key.items() if gk in key_to_gid}
    port_keys: dict[tuple[str, str, str], list[EndpointKey]] = defaultdict(list)
    for k in flat.endpoints:
        port_keys[(k.kind, k.path, k.port)].append(k)
    primary: dict[tuple[str, str, str], int] = {}
    for pk, keys in port_keys.items():
        keys.sort(key=lambda k: k.bit)
        for k in keys:
            gid = ep_to_gid.get(k)
            if gid is not None:
                primary[pk] = gid
                break
    pages = max(1, math.ceil(len(ordered) / NETS_PER_PAGE))
    return _NetIndex(groups=ordered, ep_to_gid=ep_to_gid, port_keys=dict(port_keys),
                     primary_by_port=primary, pages=pages)


def _term_sources(t: Any) -> list[EndpointKey]:
    out: list[EndpointKey] = []
    if isinstance(t, tuple):
        if t[0] == "src" and isinstance(t[1], EndpointKey):
            out.append(t[1])
        elif t[0] == "op":
            for a in t[2]:
                out.extend(_term_sources(a))
    return out


def _tsv_clean(s: str) -> str:
    return str(s).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def _render_connections_tsv(net: "_NetIndex", flat: FlatResult) -> str:
    """One TSV row per canonical connection group.

    Designed for grep/AI agents and spreadsheets:
      group, kind, driver_or_net, shape, endpoints, expr_groups, detail
    ``endpoints`` is ';'-separated ``port[bits]`` entries; source group rows list
    direct loads and ``expr_groups`` lists expression group ids that consume them.
    """
    lines = [
        "# autointeg report/connections.tsv",
        "# 网络组清单：group 对应 signals/nets-*.html#net-<group>；driver_or_net 为驱动源/表达式；"
        "endpoints 为受驱端点（分号分隔，port[bit-range]）；expr_groups 为引用该源的表达式组 id；"
        "detail 为相对 report/ 的详情页。",
        "group\tkind\tdriver_or_net\tshape\tendpoints\texpr_groups\tdetail",
    ]
    for g in net.groups:
        by_port: dict[tuple[str, str, str], list[int]] = defaultdict(list)
        dirs: dict[tuple[str, str, str], str] = {}
        for k in g.loads:
            by_port[(k.kind, k.path, k.port)].append(k.bit)
            m = flat.endpoints.get(k)
            if m is not None:
                dirs[(k.kind, k.path, k.port)] = m.direction
        endpoints: list[str] = []
        for (kind, path, port), bits in sorted(by_port.items(), key=lambda kv: kv[0]):
            base = f"top.{port}" if kind == "top" else f"{path}.{port}"
            endpoints.append(f"{base}[{_ranges(bits)}]")
        if g.kind == "source":
            driver = g.title
            _k, ek, ep, eport = g.key
            pkeys = net.port_keys.get((ek, ep, eport), [])
            shape = ""
            if pkeys:
                m0 = flat.endpoints[pkeys[0]]
                shape = f"{m0.direction} width={m0.width} range=[{m0.msb}:{m0.lsb}]"
        elif g.kind == "expression":
            driver = g.detail
            shape = ""
        elif g.kind == "inout":
            driver = "inout net"
            shape = ""
        elif g.kind == "undriven":
            driver = "undriven"
            shape = ""
        else:
            driver = g.title
            shape = ""
        refs = ";".join(str(x) for x in sorted(g.expr_uses)) if g.expr_uses else ""
        detail = "signals/" + net.href(g.gid)
        lines.append("\t".join(_tsv_clean(x) for x in (
            str(g.gid), g.kind, driver, shape, ";".join(endpoints), refs, detail,
        )))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Shared CSS
# ---------------------------------------------------------------------------

_CSS = r"""
*{box-sizing:border-box}
html{scroll-behavior:auto}
body{margin:0;background:var(--bg);color:var(--text);font-family:var(--font);font-size:var(--fs-body);line-height:1.55;-webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
a:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}
.wrap{max-width:1280px;margin:0 auto;padding:0 24px}
header.top{background:var(--card);border-bottom:1px solid var(--border);color:var(--text);padding:12px 0}
header.top .wrap{display:flex;flex-wrap:wrap;gap:10px 20px;align-items:flex-start;justify-content:space-between}
header.top .head-title{min-width:0;flex:1 1 360px}
header.top .head-right{display:flex;flex-direction:column;align-items:flex-end;gap:8px;flex-wrap:wrap;max-width:100%}
header.top h1{margin:0 0 2px;font-size:var(--fs-title);font-weight:600}
header.top .sub{color:var(--muted);font-size:var(--fs-small);overflow-wrap:anywhere}
header.top .sub b{color:var(--text);font-weight:600}
.brandline{font-size:var(--fs-heading);font-weight:600;color:var(--text);margin-bottom:2px}
.searchbox{display:flex;align-items:stretch;max-width:100%}
.searchbox input{width:238px;min-width:0;border:1px solid #cbd5e1;background:#fff;border-right:0;border-radius:6px 0 0 6px;padding:5px 9px;font-size:var(--fs-small);color:var(--text);outline:none;font-family:var(--font)}
.searchbox input::placeholder{color:#8a99a8}
.searchbox input:focus{border-color:#94a3b8;box-shadow:none}
.searchbox button{border:1px solid var(--accent);background:var(--accent);color:#fff;padding:5px 10px;border-radius:0 6px 6px 0;font-size:var(--fs-small);cursor:pointer;font-weight:600;font-family:var(--font);white-space:nowrap}
.searchbox button:hover{background:var(--accent-strong);border-color:var(--accent-strong)}
.searchbox select{border:1px solid #cbd5e1;border-left:0;background:#fff;color:var(--text-soft);font-size:var(--fs-small);padding:5px 8px;outline:none;max-width:116px;font-family:var(--font);cursor:pointer}
.searchbox select:focus{border-color:#94a3b8;box-shadow:none}
.searchbox button.btn2{border-radius:6px;margin-left:6px;background:#fff;color:var(--text-soft);border-color:#cbd5e1}
.searchbox button.btn2:hover{background:var(--surface)}
.searchpage .searchbox{max-width:640px}
.searchpage .searchbox input{flex:1;width:auto;font-size:var(--fs-body);padding:8px 11px}
.searchpage .searchbox button{font-size:var(--fs-body);padding:8px 14px}
.searchstatus{font-size:var(--fs-body);color:var(--muted);margin:15px 0 6px;min-height:20px}
table.searchtable td{padding:6px 9px;font-size:var(--fs-body);vertical-align:middle}
table.searchtable td.sname a{font-family:var(--font);font-size:var(--fs-small);overflow-wrap:anywhere}
table.searchtable td.stype{white-space:nowrap;color:var(--muted-2);font-size:var(--fs-small)}
table.searchtable td.sgo{white-space:nowrap;color:var(--muted);font-size:var(--fs-small);text-align:right}
@media (max-width:700px){.head-right{align-items:stretch;width:100%}.searchbox{width:100%}.searchbox input{width:100%}}
.badges{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.badge{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:999px;font-size:var(--fs-small);font-weight:600;line-height:1.55;white-space:nowrap}
.badge.ok{background:var(--ok-bg);color:var(--ok)}
.badge.warn{background:var(--warn-bg);color:var(--warn)}
.badge.err{background:var(--err-bg);color:var(--err)}
.badge.info{background:var(--accent-soft);color:var(--accent)}
.badge.neutral{background:#eef1f4;color:#4b5563}
nav.toc{position:sticky;top:0;z-index:5;background:#fff;border-bottom:1px solid var(--border);box-shadow:0 1px 2px rgba(16,24,40,.04)}
nav.toc .wrap{display:flex;gap:6px 20px;flex-wrap:wrap;padding-top:10px;padding-bottom:10px}
nav.toc a{font-weight:600;font-size:var(--fs-body);color:#344054}
nav.toc a:hover{color:var(--accent)}
.crumbs{font-size:var(--fs-body);color:var(--muted);padding:16px 0 0}
.crumbs a{font-weight:400}
main{padding:16px 0 48px}
section.card,div.card{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:20px 22px;margin-bottom:16px;box-shadow:0 1px 2px rgba(16,24,40,.03)}
section.card>h2{margin:0 0 14px;font-size:var(--fs-heading);font-weight:600;display:flex;align-items:center;gap:8px;flex-wrap:wrap;letter-spacing:.1px}
h3{margin:16px 0 7px;font-size:var(--fs-body);font-weight:600}
h3:first-child{margin-top:0}
h4{margin:12px 0 5px;font-size:var(--fs-body);color:var(--muted);font-weight:600}
p{margin:5px 0}
.muted{color:var(--muted)}
.small{font-size:var(--fs-small)}
.mono{font-family:var(--font);font-size:var(--fs-body);overflow-wrap:anywhere}
.rng{font-family:var(--font);font-size:var(--fs-small);font-weight:400;color:var(--muted);margin-left:4px;white-space:nowrap}
.nowrap{white-space:nowrap}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));gap:10px}
.stat{border:1px solid var(--border-soft);background:#fafbfc;border-radius:7px;padding:10px 13px}
.stat .num{font-size:var(--fs-title);font-weight:600;line-height:1.25;font-variant-numeric:tabular-nums}
.stat .lbl{color:var(--muted);font-size:var(--fs-small);margin-top:2px}
.stat.ok .num{color:var(--ok)} .stat.warn .num{color:var(--warn)} .stat.err .num{color:var(--err)}
.verdict{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap;border:1px solid var(--border-soft);border-radius:8px;padding:12px 14px;background:#fafbfc;margin:0 0 12px}
.verdict.ok{border-color:#b9e3cd;background:#f3fbf7;color:#0f5c38}
.verdict.err{border-color:#f3c1bb;background:#fdf2f0;color:#8c1d14}
.verdict.warn{border-color:#f1d293;background:#fff8e6;color:#7a4b00}
.verdict b{font-weight:600}
.verdict .vsub{font-size:var(--fs-body);opacity:.9}
.verdict a{margin-left:auto;font-weight:600;white-space:nowrap}
.tablewrap{overflow-x:auto;border:1px solid var(--border-soft);border-radius:8px;margin:8px 0}
table{border-collapse:collapse;width:100%;font-size:var(--fs-body)}
th,td{padding:6px 10px;text-align:left;vertical-align:top;border-bottom:1px solid var(--border-soft)}
th{background:#f7f9fb;color:#475467;font-weight:600;font-size:var(--fs-small);white-space:nowrap}
tr:last-child td{border-bottom:none}
tbody tr:hover td{background:#f8fbff}
td.mono,th.mono{font-family:var(--font);font-size:var(--fs-body);overflow-wrap:anywhere}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.path{overflow-wrap:anywhere}
details{border:1px solid var(--border-soft);border-radius:8px;padding:0;margin:8px 0;background:#fff}
details>summary{cursor:pointer;padding:8px 12px;font-weight:600;list-style-position:inside;background:#fafbfc;border-radius:7px;color:#344054}
details>summary:hover{background:#f3f6f9}
details[open]>summary{border-bottom:1px solid var(--border-soft);border-radius:7px 7px 0 0}
details>.inner{padding:10px 12px}
details.fold{margin:10px 0 4px;border-color:var(--border)}
details.fold>summary{padding:9px 13px;font-size:var(--fs-body);background:#f7f9fb;color:#1f2933}
details.fold>summary .cnt{font-weight:400;color:var(--muted);font-size:var(--fs-small);margin-left:4px}
details.leafcard{border-color:var(--border);margin:7px 0}
details.leafcard>summary{display:flex;align-items:baseline;gap:7px;flex-wrap:wrap;padding:9px 12px;list-style:none}
details.leafcard>summary::-webkit-details-marker{display:none}
details.leafcard>summary::before{content:"▸";color:#667085;font-size:var(--fs-small);flex:none;width:10px}
details.leafcard[open]>summary::before{content:"▾"}
details.leafcard>summary .params{font-size:var(--fs-small);color:var(--muted);font-weight:400;margin-left:auto;padding-left:10px}
details.fold>summary::marker{color:var(--muted)}
details.leafcard:target>summary,details.fold:target>summary,section.n:target{box-shadow:0 0 0 2px #f6d58e inset,0 1px 2px rgba(16,24,40,.03)}
details.leafcard:target{scroll-margin-top:64px}
.metabar{display:flex;align-items:center;gap:8px 10px;flex-wrap:wrap;font-size:var(--fs-body);color:var(--muted);margin:0 0 12px}
.metabar b{color:var(--text);font-weight:600}
.metabar .sep{color:#c0c8d2}
.btn{display:inline-flex;align-items:center;gap:4px;border:1px solid #cbd5e1;background:#fff;border-radius:6px;padding:3px 9px;font-size:var(--fs-body);font-weight:600;color:#344054}
.btn:hover{text-decoration:none;background:#f8fafc;border-color:#94a3b8}
.btn-push{margin-left:auto}
.search-intro{margin-top:10px}
th.col-go{width:64px}
.count{display:inline-block;background:#eef1f4;color:#475467;border-radius:999px;padding:0 7px;font-size:var(--fs-small);font-weight:600;vertical-align:middle}
.filegrid{list-style:none;padding:0;margin:8px 0 2px;display:grid;grid-template-columns:repeat(auto-fill,minmax(168px,1fr));gap:6px}
.filegrid li{display:flex;align-items:center;min-width:0}
.filechip{display:flex;align-items:center;gap:6px;min-width:0;border:1px solid var(--border-soft);border-radius:6px;padding:4px 8px;background:#fafbfc;font-size:var(--fs-small);color:#175ea8;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%;font-family:var(--font)}
.filechip:hover{background:#eef5fd;border-color:#b6d2f5;text-decoration:none}
.filechip .fname{font-family:var(--font);font-size:var(--fs-small);font-weight:600;color:#175ea8}
.filechip .role{font-size:var(--fs-small);color:var(--muted);font-weight:400}
.filechip .muted{font-family:var(--font);font-weight:400}
.outputbar{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 2px}
.outputbar .filechip{font-weight:600}
.corenums{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
ul.tree{list-style:none;margin:0;padding-left:0}
ul.tree ul{list-style:none;margin:0 0 0 14px;padding-left:14px;border-left:1px dashed #cfd7df}
ul.tree li{margin:4px 0}
.tnode{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap}
.tag{display:inline-block;padding:0 6px;border-radius:4px;font-size:var(--fs-small);font-weight:600;background:#eef1f4;color:#475467;line-height:1.65}
.tag.wrap{background:var(--accent-soft);color:var(--accent)}
.tag.leaf{background:var(--ok-bg);color:var(--ok)}
.tag.top{background:var(--brand);color:#fff}
.tag.wire{background:var(--warn-bg);color:var(--warn)}
.stats-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}
.modcard{border:1px solid var(--border-soft);border-radius:8px;padding:11px 13px;background:#fff}
.modcard .head{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin-bottom:4px}
.modcard .name{font-size:var(--fs-body);font-weight:600}
.modcard .meta{color:var(--muted);font-size:var(--fs-small);overflow-wrap:anywhere}
.modcard .actions{margin-top:8px;display:flex;gap:12px;flex-wrap:wrap;font-size:var(--fs-body);font-weight:600}
.section-note{color:var(--muted);font-size:var(--fs-body);margin:0 0 10px}
.diff-tag{display:inline-block;padding:1px 6px;border-radius:4px;background:#f1f3f5;font-family:var(--font);font-size:var(--fs-small)}
.filelist{list-style:none;padding:0;margin:6px 0 0;display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:4px 16px}
.filelist li{overflow-wrap:anywhere;font-size:var(--fs-body)}
.crumbline{display:flex;align-items:center;gap:8px;flex-wrap:wrap;overflow-wrap:anywhere}
.pagehead{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.pagehead h1{margin:0;font-size:var(--fs-title);font-weight:600;overflow-wrap:anywhere}
.pagehead .sub{color:var(--muted);font-size:var(--fs-body);overflow-wrap:anywhere}
.pager{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin:12px 0}
.pager a,.pager span{font-size:var(--fs-body)}
.pager a{display:inline-flex;align-items:center;border:1px solid #cbd5e1;background:#fff;border-radius:6px;padding:3px 10px;font-weight:600}
.pager a:hover{background:#f8fafc;text-decoration:none;border-color:#94a3b8}
.pager>span{color:var(--muted)}
.pager>.muted{border:1px solid var(--border-soft);border-radius:6px;padding:3px 10px;background:#fafbfc}
.net-title{font-family:var(--font);font-size:var(--fs-body);overflow-wrap:anywhere}
h3.net-head{margin:0 0 6px;font-size:var(--fs-body);font-weight:600;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
p.net-driver{background:#f7f9fb;border:1px solid var(--border-soft);border-radius:6px;padding:6px 9px;margin:5px 0;font-family:var(--font);font-size:var(--fs-body);overflow-wrap:anywhere}
p.kvline{font-size:var(--fs-small);color:var(--muted);margin:4px 0}
table.netloads{margin:5px 0 2px}
table.netloads td{padding:4px 8px;font-size:var(--fs-body)}
td.d-input,.d-input{color:var(--dir-input);font-weight:600}
td.d-output,.d-output{color:var(--dir-output);font-weight:600}
td.d-inout,.d-inout{color:var(--dir-inout);font-weight:600}
.m{font-family:var(--font);font-size:var(--fs-body);overflow-wrap:anywhere}
.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.di{color:var(--dir-input);font-weight:600;white-space:nowrap}
.do{color:var(--dir-output);font-weight:600;white-space:nowrap}
.dx{color:var(--dir-inout);font-weight:600;white-space:nowrap}
.wi{color:var(--warn);font-weight:600;white-space:nowrap}
section.n{border:1px solid var(--border-soft);border-radius:7px;padding:7px 12px 5px;margin-bottom:7px;background:#fff}
section.n h4{margin:0 0 2px;font-size:var(--fs-body);display:flex;gap:6px;flex-wrap:wrap;align-items:baseline}
section.n .k{background:var(--accent-soft);color:var(--accent);border-radius:4px;padding:0 5px;font-size:var(--fs-small);white-space:nowrap;font-weight:600}
section.n .nt{font-family:var(--font);font-size:var(--fs-body);overflow-wrap:anywhere;font-weight:600}
section.n .id{color:#98a2b3;font-size:var(--fs-small);font-family:var(--font);margin-left:auto}
section.n .nd{background:#f7f9fb;border:1px solid var(--border-soft);border-radius:5px;padding:4px 8px;margin:3px 0;font-family:var(--font);font-size:var(--fs-small);overflow-wrap:anywhere}
section.n .kv{font-size:var(--fs-small);color:var(--muted);margin:1px 0}
table.nl{margin:2px 0 0;width:auto;max-width:100%;table-layout:auto}
table.nl td{padding:2px 14px 2px 0;font-size:var(--fs-small);border-bottom:1px solid #f2f4f6}
table.nl tr:last-child td{border-bottom:none}
table.nl td:first-child,table.nl td:last-child{font-family:var(--font);font-size:var(--fs-small);overflow-wrap:anywhere}
table.nl td:nth-child(2){width:72px;white-space:nowrap}
table.nl td:nth-child(3){width:96px;text-align:right;padding-right:0;white-space:nowrap}
table.lt td{padding:6px 9px;font-size:var(--fs-body)}
table.lt td:first-child,table.lt td:nth-child(3){font-family:var(--font);font-size:var(--fs-body);overflow-wrap:anywhere}
table.lt td a{font-family:var(--font)}
table.lt tbody tr:nth-child(even) td{background:#fcfdfe}
.pglinks{display:flex;flex-wrap:wrap;gap:5px;margin:8px 0 2px}
.pglinks a{display:inline-flex;min-width:30px;justify-content:center;border:1px solid var(--border);border-radius:5px;padding:2px 6px;font-size:var(--fs-small);font-family:var(--font);background:#fff}
.pglinks a:hover{background:var(--accent-soft);border-color:#9cc2f2;text-decoration:none;color:var(--accent)}
.kv{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:var(--fs-body);color:var(--muted);margin:2px 0 8px}
.kv b{color:var(--text);font-weight:600}
.target{background:#fff9e8 !important}
backline,.backline{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 26px;font-size:var(--fs-body)}
:target{scroll-margin-top:68px}
footer{padding:16px 0 30px;color:var(--muted);font-size:var(--fs-small)}
.empty{padding:16px;text-align:center;color:var(--muted);border:1px dashed var(--border);border-radius:7px}
code{font-family:var(--font);font-size:var(--fs-body);background:#f1f3f5;padding:1px 4px;border-radius:3px;overflow-wrap:anywhere}
.app{display:grid;grid-template-columns:var(--sidebar-width,252px) minmax(0,1fr);min-height:100vh;background:var(--bg)}
.sidebar{background:var(--card);border-right:1px solid var(--border);color:var(--text);padding:16px 12px 14px;position:sticky;top:0;height:100vh;display:flex;flex-direction:column;gap:12px}
.brand{font-size:var(--fs-heading);font-weight:600;color:var(--text);padding:0 8px;letter-spacing:.1px}
.brand small{display:block;font-weight:400;font-size:var(--fs-small);color:var(--muted);margin-top:2px;overflow-wrap:anywhere;line-height:1.45}
.side-nav{display:flex;flex-direction:column;gap:2px}
.side-nav a{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 9px;border-radius:6px;color:var(--text-soft);font-size:var(--fs-body);font-weight:600}
.side-nav a:hover{background:var(--hover);text-decoration:none;color:var(--text)}
.side-nav a.active{background:var(--accent-soft);color:var(--accent)}
.side-nav .n{font-size:var(--fs-small);font-weight:600;background:#eef1f4;padding:0 6px;border-radius:99px;color:var(--muted-2);white-space:nowrap}
.side-nav a.active .n{background:#d6e6fa;color:var(--accent)}
.side-nav .n.err{background:var(--err-bg);color:var(--err)}
.side-nav .n.warn{background:var(--warn-bg);color:var(--warn)}
.sidebar .side-foot{margin-top:auto;border-top:1px solid var(--border-soft);padding:9px 8px 0;font-size:var(--fs-small);color:var(--muted);overflow-wrap:anywhere;line-height:1.6}
.sidebar .side-foot b{color:var(--text);font-weight:600}
.workspace{min-width:0;display:flex;flex-direction:column}
.topbar{background:var(--card);border-bottom:1px solid var(--border);padding:12px 26px;display:flex;flex-wrap:wrap;gap:10px 20px;align-items:flex-start;justify-content:space-between;position:sticky;top:0;z-index:10}
.topbar h1{margin:0 0 2px;font-size:var(--fs-title);font-weight:600;overflow-wrap:anywhere}
.topbar .sub{font-size:var(--fs-small);color:var(--muted);overflow-wrap:anywhere}
.topbar .sub b{color:var(--text);font-weight:600}
.topbar .badges{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.content{padding:18px 26px 42px;max-width:1380px;width:100%;margin:0 auto}
.content>section.card:last-child{margin-bottom:0}
.foot{padding:2px 26px 26px;color:var(--muted);font-size:var(--fs-small)}
.dir-legend-line{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:var(--fs-small);color:var(--muted);margin:0 0 8px}
@media (max-width:860px){
  .app{display:block}
  .sidebar{position:static;height:auto;padding:10px 12px;gap:8px;border-right:0;border-bottom:1px solid var(--border)}
  .brand small{display:none}
  .side-nav{flex-direction:row;flex-wrap:wrap;gap:4px}
  .side-nav a{width:auto;padding:5px 8px}
  .sidebar .side-foot{display:none}
  .topbar{position:static;padding:11px 14px}
  .content{padding:14px 14px 30px}
  .foot{padding:0 14px 20px}
}
@media (max-width:700px){
  body{font-size:var(--fs-body)}
  .wrap{padding:0 14px}
  section.card,div.card{padding:14px}
  header.top{padding:14px 0}
  header.top h1{font-size:var(--fs-title)}
  table{font-size:var(--fs-body)}
  th,td{padding:6px 8px}
  nav.toc{position:static}
  nav.toc .wrap{gap:4px 14px}
  .stats{grid-template-columns:repeat(2,minmax(0,1fr))}
  .stat .num{font-size:var(--fs-title)}
  .stats-grid{grid-template-columns:1fr}
  .filegrid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .outputbar{gap:5px}
  .modcard .actions{gap:8px}
  details.leafcard>summary .params{margin-left:0;padding-left:0;flex-basis:100%}
  .verdict{flex-direction:column;align-items:flex-start;width:100%}
  .verdict>div{min-width:0;max-width:100%;overflow-wrap:anywhere}
  .verdict a{margin-left:0}
  .topbar .badges{max-width:100%}
  .searchpage .searchbox{flex-wrap:wrap;max-width:100%}
  .searchpage .searchbox input{flex:1 1 100%;width:100%;border-right:1px solid #cbd5e1;border-radius:6px}
  .searchpage .searchbox select{flex:1 1 100px;max-width:none;margin-top:6px;border-left:1px solid #cbd5e1;border-radius:6px}
  .searchpage .searchbox button{flex:1 1 auto;margin-top:6px;margin-left:0;border-radius:6px}
  .searchpage .searchbox button.btn2{margin-left:0}
}
@media print{
  nav.toc{position:static}
  body{background:#fff}
  .app{display:block}
  .sidebar{display:none}
  .topbar{position:static}
  section.card,div.card{break-inside:avoid;border-color:#bbb}
  a{color:inherit}
}
"""


_SEARCH_JS = r"""/* Local offline search for autointeg report. No network, no external libraries. */
(function () {
  "use strict";
  var input = document.getElementById("searchInput");
  var typeSel = document.getElementById("searchType");
  var form = document.getElementById("searchForm");
  var statusEl = document.getElementById("searchStatus");
  var resultsEl = document.getElementById("searchResults");
  var clearBtn = document.getElementById("clearSearch");
  if (!input || !statusEl || !resultsEl) { return; }
  var data = window.autointegSearchIndex || { types: [], entries: [] };
  var entries = Array.isArray(data.entries) ? data.entries : [];
  var types = Array.isArray(data.types) ? data.types : [];
  var MAX = 200;
  var GROUP_NONE = "";

  function groupOf(typeId) {
    if (typeId === 1 || typeId === 2) { return "port"; }
    if (typeId === 3) { return "signal"; }
    if (typeId === 0) { return "module"; }
    return GROUP_NONE;
  }
  function groupLabel(group) {
    if (group === "port") { return "端口"; }
    if (group === "signal") { return "信号"; }
    if (group === "module") { return "模块"; }
    return "全部";
  }
  function clearNode(el) {
    while (el.firstChild) { el.removeChild(el.firstChild); }
  }
  function countFor(group) {
    var n = 0;
    for (var i = 0; i < entries.length; i++) {
      if (group === "all" || groupOf(entries[i][1]) === group) { n++; }
    }
    return n;
  }

  function render(query) {
    var raw = String(query || "").trim();
    var selected = typeSel ? String(typeSel.value || "all") : "all";
    if (selected !== "all" && selected !== "port" && selected !== "signal" && selected !== "module") {
      selected = "all";
    }
    var terms = raw.toLowerCase().split(/\s+/).filter(function (t) { return t.length > 0; });
    clearNode(resultsEl);
    if (!terms.length) {
      var total = countFor(selected);
      if (selected === "all") {
        statusEl.textContent = "共 " + entries.length + " 个可搜索对象。请输入关键字；可用右侧下拉框筛选端口 / 信号 / 模块。";
      } else {
        statusEl.textContent = "当前类别“" + groupLabel(selected) + "”共 " + total + " 个可搜索对象。请输入关键字。";
      }
      return;
    }
    var matched = [];
    for (var i = 0; i < entries.length; i++) {
      var e = entries[i];
      if (selected !== "all" && groupOf(e[1]) !== selected) { continue; }
      var name = String(e[0] || "");
      var type = String(types[e[1]] || "");
      var hay = (name + " " + type).toLowerCase();
      var ok = true;
      for (var k = 0; k < terms.length; k++) {
        if (hay.indexOf(terms[k]) < 0) { ok = false; break; }
      }
      if (ok) { matched.push(e); }
    }
    if (!matched.length) {
      statusEl.textContent = "没有匹配“" + raw + "”的" + groupLabel(selected) + "对象。";
      return;
    }
    var shown = Math.min(matched.length, MAX);
    statusEl.textContent = "找到 " + matched.length + " 条结果" + (matched.length > shown ? "，显示前 " + shown + " 条，请补充关键字缩小范围" : "");
    var frag = document.createDocumentFragment();
    for (var j = 0; j < shown; j++) {
      var entry = matched[j];
      var tr = document.createElement("tr");
      var td1 = document.createElement("td");
      td1.className = "sname";
      var a = document.createElement("a");
      a.href = String(entry[2] || "#");
      a.textContent = String(entry[0] || "");
      td1.appendChild(a);
      tr.appendChild(td1);
      var td2 = document.createElement("td");
      td2.className = "stype";
      td2.textContent = String(types[entry[1]] || "");
      tr.appendChild(td2);
      var td3 = document.createElement("td");
      td3.className = "sgo";
      td3.textContent = "打开 →";
      tr.appendChild(td3);
      frag.appendChild(tr);
    }
    resultsEl.appendChild(frag);
  }

  input.addEventListener("input", function () { render(input.value); });
  if (typeSel) {
    typeSel.addEventListener("change", function () { render(input.value); });
  }
  if (form) {
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      render(input.value);
    });
  }
  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      input.value = "";
      if (typeSel) { typeSel.value = "all"; }
      render("");
      input.focus();
    });
  }
  var initialQ = "";
  var initialType = "all";
  try {
    var params = new URLSearchParams(window.location.search || "");
    initialQ = params.get("q") || "";
    var t = params.get("type") || "all";
    if (t === "all" || t === "port" || t === "signal" || t === "module") { initialType = t; }
  } catch (err) {
    initialQ = "";
    initialType = "all";
  }
  if (typeSel) { typeSel.value = initialType; }
  if (initialQ) { input.value = initialQ; }
  render(initialQ || "");
})();
"""


def _short(s: str, limit: int = 72) -> str:
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _badge_dir(direction: str) -> str:
    cls = {"input": "dir-input", "output": "dir-output", "inout": "dir-inout"}.get(direction, "dir-wire")
    return f'<span class="dir-text {cls}">{_e(direction)}</span>'


def _eda_shell(
    *,
    doc_title: str,
    project: str,
    top_name: str,
    top_inst: str,
    prefix: str,
    home_href: str,
    active: str,
    page_title: str,
    subtitle_html: str,
    badges_html: str,
    content_html: str,
    scripts_html: str = "",
    diag_badge: str = "",
    diag_badge_cls: str = "",
    css_href: str = "style.css",
) -> str:
    # prefix: relative path from this page's directory to out/report/ (sibling pages live there)
    # home_href: relative link to the overview page out/report.html
    nav_items = [
        ("overview", "概览", home_href),
        ("checks", "检查", prefix + "checks.html"),
        ("hierarchy", "层级与模块", prefix + "hierarchy.html"),
        ("signals", "信号与连接", prefix + "signals.html"),
    ]
    nav_html = []
    for key, label, href in nav_items:
        cls = ' class="active"' if key == active else ""
        badge = ""
        if key == "checks" and diag_badge:
            bcls = f"n {diag_badge_cls}".strip()
            badge = f'<span class="{bcls}">{_e(diag_badge)}</span>'
        nav_html.append(f'<a href="{href}"{cls}><span>{label}</span>{badge}</a>')
    body = (
        '<div class="app">'
        '<aside class="sidebar">'
        f'<div class="brand">AutoInteg<small>{_e(project)}</small></div>'
        f'<nav class="side-nav">{"".join(nav_html)}</nav>'
        f'<div class="side-foot">顶层模块<br><b>{_e(top_name)}</b><br>顶层实例<br><b>{_e(top_inst)}</b></div>'
        '</aside>'
        '<div class="workspace">'
        '<header class="topbar">'
        f'<div><h1>{page_title}</h1><div class="sub">{subtitle_html}</div></div>'
        f'<div class="badges">{badges_html}</div>'
        '</header>'
        f'<main class="content">{content_html}</main>'
        '<div class="foot">AutoInteg · 结构封装集成报告 · 仅监听本地文件</div>'
        '</div></div>'
        f'{scripts_html}'
    )
    return _page_shell(doc_title, body, css_href)


def _fold_box(summary_html: str, inner_html: str, opened: bool = False, cls: str = "fold") -> str:
    return f'<details class="{cls}"{" open" if opened else ""}><summary>{summary_html}</summary><div class="inner">{inner_html}</div></details>'


def _page_shell(title: str, body: str, css_href: str, top_extra: str = "") -> str:
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{_e(title)}</title>\n<link rel=\"stylesheet\" href=\"{css_href}\">\n</head>\n<body>\n"
        f"{body}\n</body>\n</html>\n"
    )


def _hierarchy_tree(nodes: list[Any], scope_links: dict[tuple[str, ...], str],
                    leaf_links: dict[str, str], prefix: str) -> str:
    if not nodes:
        return '<div class="empty">无子实例</div>'

    def rec(items: list[Any]) -> str:
        out = ["<ul class=\"tree\">"]
        for c in items:
            path = c.path
            if c.is_leaf:
                href = leaf_links.get(".".join(path), "")
                out.append(
                    f'<li><span class="tnode"><span class="tag leaf">RTL 模块</span>'
                    f'<a class="mono" href="{prefix}{href}">{_e(".".join(path))}</a>'
                    f'<span class="muted">: {_e(c.module_name)}</span></span></li>'
                )
            else:
                href = scope_links.get(path, "")
                out.append(
                    f'<li><span class="tnode"><span class="tag wrap">封装模块</span>'
                    f'<a class="mono" href="{prefix}{href}">{_e(".".join(path))}</a>'
                    f'<span class="muted">: {_e(c.wrapper_module_name or c.module_name)}</span></span>'
                )
                if c.children:
                    out.append(rec(c.children))
                out.append("</li>")
        out.append("</ul>")
        return "".join(out)
    return rec(nodes)


# ---------------------------------------------------------------------------
# Model builder
# ---------------------------------------------------------------------------

def build_report_files(
    *,
    elab: Any,
    flat: FlatResult,
    diagnostics: list[Any],
    equivalence: Any = None,
    project: str,
    cfg_path: str,
    wrapper_file_names: list[str],
    filelist_name: str = "filelist.f",
    baseline_name: str = "baseline.json",
) -> dict[str, str]:
    """Build every static report file. Returns relative-path -> text."""
    net = _build_net_index(flat)
    diags = [_diag_dict(d) for d in diagnostics]
    errs = [d for d in diags if d.get("severity") == "error"]
    warns = [d for d in diags if d.get("severity") == "warning"]
    if errs:
        nav_badge, nav_badge_cls = str(len(errs)), "err"
    elif warns:
        nav_badge, nav_badge_cls = str(len(warns)), "warn"
    else:
        nav_badge, nav_badge_cls = "✓", ""
    top_mod = elab.wrapper_modules.get(())
    top_name = top_mod.name if top_mod is not None else ""
    top_inst = elab.root_node.instance_name if elab.root_node is not None else "top"

    # scope ids
    wrapper_paths = sorted(elab.wrapper_modules.keys(), key=lambda p: (len(p), p))
    scope_id = {p: i for i, p in enumerate(wrapper_paths)}
    def scope_href(p: tuple[str, ...], prefix: str = "") -> str:
        return f"{prefix}scope-{scope_id[p]:04d}.html"
    scope_links = {p: scope_href(p) for p in wrapper_paths}

    # leaf links (parent scope + instance anchor)
    leaf_anchor: dict[str, str] = {}
    leaf_parent: dict[str, str] = {}
    for path, node in sorted(elab.nodes_by_path.items()):
        if node.is_leaf:
            ps = ".".join(path[:-1])
            leaf_parent[ps] = ".".join(path)
    # anchors assigned while building scope pages -> deterministic by sorted child leaf names under each scope
    for path in wrapper_paths:
        node = elab.nodes_by_path.get(path)
        if node is None:
            continue
        kids = sorted((c for c in node.children if c.is_leaf), key=lambda c: c.instance_name)
        for i, c in enumerate(kids):
            lp = ".".join(c.path)
            leaf_anchor[lp] = "inst-" + str(i + 1)
    leaf_links: dict[str, str] = {}
    for lp, anc in leaf_anchor.items():
        parent_path = tuple(lp.split(".")[:-1])
        if parent_path in scope_id:
            leaf_links[lp] = f"{scope_href(parent_path)}#{anc}"

    outputs: dict[str, str] = {}
    # ---------------- net pages ----------------
    for page_idx in range(net.pages):
        start = page_idx * NETS_PER_PAGE
        chunk = net.groups[start:start + NETS_PER_PAGE]
        prev_link = f'<a href="nets-{page_idx:04d}.html">← 上一页</a>' if page_idx > 0 else '<span class="muted">← 上一页</span>'
        next_link = f'<a href="nets-{page_idx + 2:04d}.html">下一页 →</a>' if page_idx + 1 < net.pages else '<span class="muted">下一页 →</span>'
        pager = (f'<div class="pager">{prev_link}<span>网络组 第 {page_idx + 1} / {net.pages} 页'
                 f'（共 {len(net.groups)} 组）</span>{next_link}</div>')
        secs: list[str] = []
        for g in chunk:
            title = _e(g.title)
            kind_label = {"source": "源端口", "expression": "表达式驱动", "const": "常量驱动",
                          "undriven": "未驱动", "inout": "inout 并接组"}.get(g.kind, g.kind)
            parts = [f'<section class="n" id="net-{g.gid}">',
                     f'<h4><span class="k">{kind_label}</span><span class="nt">{title}</span><span class="id">#{g.gid}</span></h4>']
            if g.kind == "expression":
                parts.append(f'<p class="nd">{_e(g.detail)}</p>')
            elif g.kind == "inout":
                parts.append('<p class="kv">无方向并接 · 同组端点直接短接</p>')
            elif g.kind == "undriven":
                parts.append('<p class="kv">未连接 / 无驱动源</p>')
            if g.kind == "source":
                _k, ek, ep, eport = g.key
                pkeys = net.port_keys.get((ek, ep, eport), [])
                if pkeys:
                    m0 = flat.endpoints[pkeys[0]]
                    rng = "" if (m0.msb == m0.width - 1 and m0.lsb == 0) else f" · 位选 [{m0.msb}:{m0.lsb}]"
                    parts.append(f'<p class="kv">{_e(m0.direction)} · 位宽 {m0.width}{rng}</p>')
            if g.expr_uses:
                uses = sorted(g.expr_uses)
                links = " ".join(f'<a href="nets-{u // NETS_PER_PAGE + 1:04d}.html#net-{u}">#{u}</a>' for u in uses)
                parts.append(f'<p class="kv">参与表达式驱动：{links}</p>')
            by_port: dict[tuple[str, str, str], list[int]] = defaultdict(list)
            dirs: dict[tuple[str, str, str], str] = {}
            for k in g.loads:
                by_port[(k.kind, k.path, k.port)].append(k.bit)
                m = flat.endpoints.get(k)
                if m is not None:
                    dirs[(k.kind, k.path, k.port)] = m.direction
            if by_port:
                rows = []
                for (kind, path, port), bits in sorted(by_port.items(), key=lambda kv: kv[0]):
                    label = f"top.{port}" if kind == "top" else f"{path}.{port}"
                    d = dirs.get((kind, path, port), "")
                    dcls = {"input": "di", "output": "do", "inout": "dx"}.get(d, "wi")
                    rows.append(f'<tr><td>{_e(label)}<td class="{dcls}">{_e(d)}<td>{_e(_ranges(bits))}')
                parts.append('<table class="nl"><tbody>' + "".join(rows) + '</tbody></table>')
            else:
                parts.append('<p class="kv">无负载（未使用）</p>')
            parts.append('</section>')
            secs.append("".join(parts))
        content = (
            f'{pager}'
            f'<p class="section-note">每行：端点 · 方向 · 位段（规范 LSB 起）。同一规范网络只在此展开一次；'
            f'<a href="../signals.html">返回信号浏览器</a>。</p>'
            + "".join(secs) + pager
        )
        outputs[f"report/signals/nets-{page_idx + 1:04d}.html"] = _eda_shell(
            doc_title=f"网络组 {page_idx + 1} - {project}",
            project=project, top_name=top_name, top_inst=top_inst,
            prefix="../", home_href="../../report.html", active="signals",
            page_title="网络组详情",
            subtitle_html=f'top <b>{_e(top_name)}</b> · 共 {len(net.groups)} 个规范网络组',
            badges_html=f'<span class="badge info">第 {page_idx + 1} / {net.pages} 页</span>',
            content_html=content, css_href="../style.css",
            diag_badge=nav_badge, diag_badge_cls=nav_badge_cls,
        )
    outputs["report/connections.tsv"] = _render_connections_tsv(net, flat)

    # ---------------- scope pages ----------------
    # compute a representative net-group anchor for every generated wrapper root once
    root_gid: dict[int, int] = {}
    for rid, root in elab.roots.items():
        for e in sorted(root.endpoints, key=lambda s: (0 if s.kind == "leaf" else 1, ".".join(s.path), s.port, s.id)):
            if e.kind == "leaf":
                gid = net.primary_gid_for_port("leaf", ".".join(e.path), e.port)
            elif e.kind == "top":
                gid = net.primary_gid_for_port("top", "", e.port)
            else:
                gid = None
            if gid is not None:
                root_gid[rid] = gid
                break

    local_sig_anchor: dict[tuple[tuple[str, ...], str], str] = {}
    for path in wrapper_paths:
        mod = elab.wrapper_modules[path]
        for idx, name in enumerate([p.name for p in mod.ports] + [w.name for w in mod.wires], 1):
            local_sig_anchor[(path, name)] = f"sig-{idx}"

    def _module_signal_rows(mod: ModuleDecl, path: tuple[str, ...]) -> str:
        rows = []
        roots = elab.scope_signal_roots.get(path, {})
        def name_cell(name: str) -> str:
            rid = roots.get(name)
            gid = root_gid.get(rid) if rid is not None else None
            if gid is not None:
                return f'<a href="{net.href(gid)}">{_e(name)}</a>'
            return _e(name)
        for p in mod.ports:
            width = _port_width(p)
            msb, lsb = _range_bounds(p.range_expr, width)
            dcls = {"input": "di", "output": "do", "inout": "dx"}.get(p.direction, "wi")
            row_id = local_sig_anchor.get((path, p.name), "")
            rows.append(f'<tr id="{row_id}"><td>{name_cell(p.name)}<td class="{dcls}">{_e(p.direction)}<td class="num">{_width_cell(width, msb, lsb)}')
        for w in mod.wires:
            width = _wire_width(w)
            msb, lsb = _range_bounds(w.range_expr, width)
            row_id = local_sig_anchor.get((path, w.name), "")
            rows.append(f'<tr id="{row_id}"><td>{name_cell(w.name)}<td class="wi">wire<td class="num">{_width_cell(width, msb, lsb)}')
        if not rows:
            return '<p class="muted small">本作用域没有生成端口或 wire。</p>'
        return ('<div class="tablewrap"><table class="lt"><thead><tr><th>本地信号</th><th>种类/方向</th>'
                '<th class="num">位宽</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table></div>')

    for path in wrapper_paths:
        mod = elab.wrapper_modules[path]
        node = elab.nodes_by_path.get(path)
        label_path = ".".join(path) if path else "(top)"
        wrappers = sorted((c for c in (node.children if node else []) if not c.is_leaf), key=lambda c: c.instance_name)
        leaves = sorted((c for c in (node.children if node else []) if c.is_leaf), key=lambda c: c.instance_name)
        sig_count = len(mod.ports) + len(mod.wires)
        sig_open = " open" if sig_count <= 24 else ""
        leaf_ports_total = sum(len(c.ports) for c in leaves)
        leaf_open = " open" if leaf_ports_total <= 24 else ""
        parts = [
            f'<section class="card"><div class="metabar">'
            f'<span><b>{len(mod.ports)}</b> 端口</span><span class="sep">·</span>'
            f'<span><b>{len(mod.wires)}</b> wire</span><span class="sep">·</span>'
            f'<span><b>{len(wrappers)}</b> 子封装模块</span><span class="sep">·</span>'
            f'<span><b>{len(leaves)}</b> 底层模块实例</span>'
            f'<a class="btn btn-push" href="../../{_e(mod.name)}.v">查看 {_e(mod.name)}.v</a></div>',
            f'<details class="fold"{sig_open}><summary>封装模块端口与内部信号（本模块本地命名）'
            f'<span class="cnt">{len(mod.ports)} 端口 · {len(mod.wires)} wire</span></summary>'
            f'<div class="inner">{_module_signal_rows(mod, path)}</div></details>',
        ]
        parts.insert(1, f'<div class="dir-legend-line">方向图例：{direction_legend_html()}</div>')
        if wrappers:
            rows = []
            for c in wrappers:
                rows.append(f'<tr><td><a href="{scope_href(c.path)}">{_e(c.instance_name)}</a><td>{_e(c.wrapper_module_name)}'
                            f'<td><a href="{scope_href(c.path)}">打开作用域 →</a>')
            parts.append(f'<h3>子封装模块实例 <span class="count">{len(wrappers)}</span></h3>'
                         '<div class="tablewrap"><table class="lt"><thead><tr><th>实例</th><th>模块</th><th>作用域</th>'
                         '</tr></thead><tbody>' + "".join(rows) + '</tbody></table></div>')
        if leaves:
            parts.append(f'<h3>底层模块实例连接 <span class="count">{len(leaves)}</span></h3>'
                         '<p class="section-note">点击实例行展开端口连接；点击端口名查看驱动源、全部负载与位映射。'
                         '默认折叠较大的实例表以保持页面清晰。</p>')
        for c in leaves:
            lp = ".".join(c.path)
            anc = leaf_anchor.get(lp, "")
            params = ", ".join(f"{k}={v}" for k, v in sorted(c.params_override.items())) if c.params_override else "默认参数"
            rows = []
            lm = c.leaf_module
            if lm is not None:
                for p in lm.ports:
                    pinfo = c.ports.get(p.name)
                    if pinfo is None:
                        continue
                    width, msb, lsb = pinfo["width"], pinfo["msb"], pinfo["lsb"]
                    gid = net.primary_gid_for_port("leaf", lp, p.name)
                    dcls = {"input": "di", "output": "do", "inout": "dx"}.get(p.direction, "wi")
                    name_html = (f'<a href="{net.href(gid)}">{_e(p.name)}</a>' if gid is not None else _e(p.name))
                    rows.append(f'<tr><td>{name_html}<td class="{dcls}">{_e(p.direction)}<td class="num">{_width_cell(width, msb, lsb)}')
            parts.append(
                f'<details class="leafcard"{leaf_open} id="{anc}"><summary><span class="m">{_e(lp)}</span>'
                f'<span class="tag leaf">RTL 模块</span><span class="muted">: {_e(c.module_name)}</span>'
                f'<span class="params">{len(c.ports)} 端口 · {_e(params)}</span></summary><div class="inner">'
                '<div class="tablewrap"><table class="lt"><thead><tr><th>端口</th><th>方向</th><th class="num">位宽</th>'
                '</tr></thead><tbody>'
                + "".join(rows) + '</tbody></table></div></div></details>'
            )
        if not leaves:
            parts.append('<h3>底层模块实例连接</h3><div class="empty">本作用域没有直接底层模块实例</div>')
        parts.append('</section>')
        content = "".join(parts) + (
            '<p class="backline"><a class="btn" href="../hierarchy.html">← 返回层级与模块</a> '
            '<a class="btn" href="../signals.html">打开信号浏览器</a></p>'
        )
        outputs[f"report/signals/scope-{scope_id[path]:04d}.html"] = _eda_shell(
            doc_title=f"{mod.name} ({label_path}) - {project}",
            project=project, top_name=top_name, top_inst=top_inst,
            prefix="../", home_href="../../report.html", active="hierarchy",
            page_title=_e(mod.name),
            subtitle_html=f'<b>{_e(label_path)}</b> · 模块类型 {_e(mod.name)}'
                          + (' · 顶层封装模块' if path == () else ''),
            badges_html='<span class="badge info">封装模块</span>',
            content_html=content, css_href="../style.css",
            diag_badge=nav_badge, diag_badge_cls=nav_badge_cls,
        )

    # ---------------- hierarchy + unified signals browser (search + tree) ----------------
    children_nodes = elab.root_node.children if elab.root_node else []

    def _count_tree(nodes: list[Any]) -> int:
        return sum(1 + _count_tree(c.children) for c in nodes)

    tree_count = _count_tree(children_nodes)
    tree_raw = _hierarchy_tree(children_nodes, scope_links, leaf_links, "signals/")
    tree_browser = (
        _fold_box(f'层级树 <span class="cnt">{tree_count} 个节点</span>', tree_raw, opened=tree_count <= 30)
        if tree_count > 30 else tree_raw
    )
    top_scope_href = scope_href(())
    leaf_rows_browser = []
    for lp in sorted(flat.leaf_instances):
        li = flat.leaf_instances[lp]
        params = ", ".join(f"{k}={v}" for k, v in sorted(li.params.items())) if li.params else "默认"
        href = "signals/" + leaf_links.get(lp, "")
        leaf_rows_browser.append(
            f'<tr><td class="mono"><a href="{_e(href)}">{_e(lp)}</a></td><td class="mono">{_e(li.module_type)}</td>'
            f'<td class="mono">{_e(params)}</td></tr>'
        )
    leaf_table_browser = (
        '<div class="tablewrap"><table><thead><tr><th>实例路径</th><th>模块类型</th><th>参数覆盖</th></tr></thead><tbody>'
        + ("".join(leaf_rows_browser) or '<tr><td colspan="3" class="muted">无底层模块实例</td></tr>')
        + '</tbody></table></div>'
    )
    leaf_table_box = _fold_box(
        f'底层模块实例表 <span class="cnt">{len(flat.leaf_instances)} 个</span>',
        leaf_table_browser, opened=len(flat.leaf_instances) <= 20,
    )
    hierarchy_content = (
        '<section class="card"><h2>层级结构</h2>'
        '<p class="section-note">封装模块构成结构封装层；RTL 模块为底层模块实例。'
        '点击封装模块进入模块页，查看端口、内部信号、子模块与底层模块端口连接；顶层端口在顶层模块页。</p>'
        f'<p><a class="btn" href="signals/{top_scope_href}">顶层模块 {_e(top_name)} (top) → 查看顶层端口</a></p>'
        + tree_browser +
        '</section>'
        '<section class="card"><h2>底层模块实例</h2>' + leaf_table_box + '</section>'
    )
    outputs["report/hierarchy.html"] = _eda_shell(
        doc_title=f"层级与模块 - {project}",
        project=project, top_name=top_name, top_inst=top_inst,
        prefix="", home_href="../report.html", active="hierarchy",
        page_title="层级与模块",
        subtitle_html=f'<b>{len(elab.wrapper_modules)}</b> 个封装模块 · <b>{len(flat.leaf_instances)}</b> 个底层模块实例',
        badges_html='<span class="badge info">Hierarchy</span>',
        content_html=hierarchy_content, css_href="style.css",
        diag_badge=nav_badge, diag_badge_cls=nav_badge_cls,
    )

    # search index: scopes, top ports, bottom-level RTL ports, encapsulation local signals
    search_entries: list[list[Any]] = []
    for path in wrapper_paths:
        mod = elab.wrapper_modules[path]
        if path == ():
            name = f"{top_name} (top)"
        else:
            name = f"{'.'.join(path)} · {mod.name}"
        search_entries.append([name, 0, "signals/" + scope_href(path)])
    for p in (top_mod.ports if top_mod else []):
        gid = net.primary_gid_for_port("top", "", p.name)
        href = ("signals/" + net.href(gid)) if gid is not None else ("signals/" + scope_href(()))
        search_entries.append([f"top.{p.name}", 1, href])
    for lp in sorted(flat.leaf_instances):
        li = flat.leaf_instances[lp]
        parent_path = tuple(lp.split(".")[:-1])
        fallback = "signals/" + scope_href(parent_path) + ("#" + leaf_anchor.get(lp, "") if leaf_anchor.get(lp) else "")
        for pn in sorted(li.ports):
            gid = net.primary_gid_for_port("leaf", lp, pn)
            href = ("signals/" + net.href(gid)) if gid is not None else fallback
            search_entries.append([f"{lp}.{pn}", 2, href])
    for path in wrapper_paths:
        mod = elab.wrapper_modules[path]
        scope_label = ".".join(path) if path else top_name
        if path != ():
            for p in mod.ports:
                anchor = local_sig_anchor.get((path, p.name), "")
                search_entries.append([f"{scope_label}.{p.name}", 3,
                                       "signals/" + scope_href(path) + ("#" + anchor if anchor else "")])
        for w in mod.wires:
            anchor = local_sig_anchor.get((path, w.name), "")
            search_entries.append([f"{scope_label}.{w.name}", 3,
                                   "signals/" + scope_href(path) + ("#" + anchor if anchor else "")])
    search_entries.sort(key=lambda e: (e[0].casefold(), e[0], e[1]))
    search_data = {
        "types": ["封装模块", "顶层端口", "底层模块端口", "封装模块信号"],
        "entries": search_entries,
    }
    signals_content = (
        '<section class="card searchpage"><h2>搜索端口、信号与模块</h2>'
        '<form class="searchbox" id="searchForm" action="signals.html" method="get" role="search">'
        '<input id="searchInput" type="search" name="q" autocomplete="off" '
        'placeholder="输入名称 / 层级路径关键字" aria-label="搜索端口、信号或模块" autofocus>'
        '<select id="searchType" name="type" aria-label="搜索类型">'
        '<option value="all">全部</option><option value="port">端口</option>'
        '<option value="signal">信号</option><option value="module">模块</option></select>'
        '<button type="submit">搜索</button><button type="button" class="btn2" id="clearSearch">清空</button></form>'
        '<p class="section-note search-intro">按类型筛选并输入关键字（不区分大小写，多关键字空格 AND，最多显示前 200 条）：'
        '<b>端口</b> = 顶层端口 + 底层 RTL 模块实例端口（设计级连接点）；'
        '<b>信号</b> = 封装模块内部生成的本地端口/线网（实现级连线名，按“作用域.本地名”索引）；'
        '<b>模块</b> = 封装模块名与作用域路径。</p>'
        '<p id="searchStatus" class="searchstatus" role="status">正在加载搜索索引…</p>'
        '<noscript><div class="empty">搜索需要启用浏览器本地 JavaScript（不联网、无外部库）。'
        '仍可按下方层级树浏览，或打开 <a href="signals/scope-0000.html">顶层模块</a>。</div></noscript>'
        '<div class="tablewrap"><table class="searchtable"><thead><tr><th>名称 / 层级路径</th><th>类型</th>'
        '<th class="col-go"></th></tr></thead><tbody id="searchResults"></tbody></table></div>'
        '</section>'
        '<section class="card"><h2>按层级浏览</h2>'
        f'<p><a class="btn" href="signals/{top_scope_href}">顶层模块 {_e(top_name)} (top) →</a></p>'
        + tree_browser + '</section>'
    )
    outputs["report/signals.html"] = _eda_shell(
        doc_title=f"信号与连接 - {project}",
        project=project, top_name=top_name, top_inst=top_inst,
        prefix="", home_href="../report.html", active="signals",
        page_title="信号与连接",
        subtitle_html=f'<b>{len(search_entries)}</b> 个可搜索对象 · 端口 / 信号 / 模块统一浏览',
        badges_html='<span class="badge info">Signals</span>',
        content_html=signals_content,
        scripts_html='\n<script src="search-data.js"></script>\n<script src="search.js"></script>',
        css_href="style.css",
        diag_badge=nav_badge, diag_badge_cls=nav_badge_cls,
    )
    outputs["report/search-data.js"] = (
        "window.autointegSearchIndex=" + json.dumps(search_data, ensure_ascii=False, separators=(",", ":")) + ";\n"
    )
    outputs["report/search.js"] = _SEARCH_JS

    # ---------------- overview + checks pages ----------------
    status_badges = [
        '<span class="badge ok">✓ 0 errors</span>' if not errs else f'<span class="badge err">✕ {len(errs)} errors</span>',
        f'<span class="badge warn">⚠ {len(warns)} warnings</span>' if warns else '<span class="badge ok">✓ 0 warnings</span>',
    ]
    stats = (
        '<div class="stats">'
        f'<div class="stat"><div class="num">{len(elab.wrapper_modules)}</div><div class="lbl">封装模块</div></div>'
        f'<div class="stat"><div class="num">{len(flat.leaf_instances)}</div><div class="lbl">底层模块实例</div></div>'
        f'<div class="stat"><div class="num">{len(top_mod.ports) if top_mod else 0}</div><div class="lbl">顶层端口</div></div>'
        f'<div class="stat"><div class="num">{len(flat.endpoints)}</div><div class="lbl">端口位总数 (bit)</div></div>'
        f'<div class="stat"><div class="num">{len(net.groups)}</div><div class="lbl">规范网络组</div></div>'
        f'<div class="stat"><div class="num">{len(elab.config.connections) if hasattr(elab, "config") else ""}</div><div class="lbl">配置连接语句</div></div>'
        '</div>'
    )
    if errs:
        vcls, vhead, vsub = "err", f"结构检查失败：{len(errs)} errors，{len(warns)} warnings", "请先修复错误；检查结果按 code 分组列在检查页。"
    elif warns:
        vcls, vhead, vsub = "warn", f"结构检查通过：0 errors，{len(warns)} warnings", "警告属于集成完整性提示，不阻塞构建；可在检查页按 code 查看。"
    else:
        vcls, vhead, vsub = "ok", "结构检查通过：0 errors，0 warnings", "结构契约与连接完整性检查全部通过。"
    verdict_html = (
        f'<div class="verdict {vcls}"><div><b>{_e(vhead)}</b><div class="vsub">{_e(vsub)}</div></div>'
        '<a class="btn" href="report/checks.html">查看检查明细 →</a></div>'
    )
    checks_link = (
        f'<p class="section-note">错误 <b>{len(errs)}</b> 条，warning <b>{len(warns)}</b> 条。</p>'
        '<p class="section-note"><a class="btn" href="report/checks.html">检查明细（按 code 分组）→</a></p>'
    )
    overview_content = (
        '<section class="card"><h2>设计概览</h2>' + stats + '</section>'
        '<section class="card"><h2>检查结论</h2>' + verdict_html + '</section>'
        '<section class="card"><h2>连接关系与检查</h2>'
        + checks_link +
        f'<p class="section-note">规范网络组 <b>{len(net.groups)}</b> 组，'
        f'连接语句 <b>{len(elab.config.connections) if hasattr(elab, "config") else 0}</b> 条。</p>'
        '<p class="section-note"><a class="btn" href="report/signals.html">浏览连接关系与信号</a> '
        '<a class="btn" href="report/connections.tsv">完整连接表 connections.tsv</a> '
        '<a class="btn" href="report/hierarchy.html">层级与模块</a></p>'
        '</section>'
    )
    outputs["report.html"] = _eda_shell(
        doc_title=f"AutoInteg 报告 - {project}",
        project=project, top_name=top_name, top_inst=top_inst,
        prefix="report/", home_href="report.html", active="overview",
        page_title=f"设计概览 · {_e(project)}",
        subtitle_html=f'顶层模块 <b>{_e(top_name)}</b> · 顶层实例 <b>{_e(top_inst)}</b> · 配置 <span class="mono">{_e(cfg_path)}</span>',
        badges_html="".join(status_badges),
        content_html=overview_content, css_href="report/style.css",
        diag_badge=nav_badge, diag_badge_cls=nav_badge_cls,
    )

    dgroups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for d in diags:
        dgroups[(str(d.get("severity", "info")), str(d.get("code", "")))].append(d)

    def _diag_section(severity_key: str, heading: str, empty_text: str) -> str:
        items = sorted(
            ((code, ds) for (sev, code), ds in dgroups.items() if sev == severity_key),
            key=lambda kv: kv[0],
        )
        cls = "err" if severity_key == "error" else "warn"
        parts = [f'<section class="card" id="{severity_key}s"><h2>{heading} <span class="count">{sum(len(ds) for _c, ds in items)}</span></h2>']
        if not items:
            parts.append(f'<div class="empty">✓ {empty_text}</div></section>')
            return "".join(parts)
        for code, ds in items:
            rows = []
            for d in ds:
                loc = ""
                sp = d.get("span")
                if isinstance(sp, dict) and isinstance(sp.get("start"), dict):
                    st = sp["start"]
                    loc = f"{st.get('file', '')}:{st.get('line', '')}:{st.get('col', '')}"
                rows.append(f'<tr><td class="mono">{_e(loc)}</td><td>{_e(d.get("message", ""))}</td></tr>')
            parts.append(
                f'<details id="diag-{_e(code)}"><summary><span class="badge {cls}">{_e(severity_key)}</span> '
                f'<span class="mono">{_e(code)}</span> <span class="muted">· {len(ds)} 条</span></summary>'
                '<div class="inner"><div class="tablewrap"><table><thead><tr><th>位置</th><th>消息</th></tr></thead><tbody>'
                + "".join(rows) + '</tbody></table></div></div></details>'
            )
        parts.append('</section>')
        return "".join(parts)

    summary_rows = []
    for (sev, code), ds in sorted(dgroups.items(),
                                  key=lambda kv: (0 if kv[0][0] == "error" else 1, kv[0][1])):
        cls = "err" if sev == "error" else "warn"
        summary_rows.append(
            f'<tr><td><span class="badge {cls}">{_e(sev)}</span></td>'
            f'<td class="mono"><a href="#diag-{_e(code)}">{_e(code)}</a></td>'
            f'<td class="num">{len(ds)}</td><td>{_e(ds[0].get("message", ""))}</td></tr>'
        )
    summary_html = (
        '<section class="card"><h2>检查汇总 <span class="count">'
        + str(len(errs) + len(warns)) + '</span></h2>'
        '<p class="section-note">按级别和 code 汇总；点击 code 跳到下方明细。位置格式为文件:行:列。</p>'
        + ('<div class="tablewrap"><table><thead><tr><th>级别</th><th>code</th><th class="num">数量</th><th>示例消息</th></tr></thead><tbody>'
           + "".join(summary_rows) + '</tbody></table></div>' if summary_rows else '<div class="empty">无诊断</div>')
        + '</section>'
    )
    checks_content = (
        summary_html
        + _diag_section("error", "Errors", "无错误")
        + _diag_section("warning", "Warnings", "无警告")
    )
    outputs["report/checks.html"] = _eda_shell(
        doc_title=f"检查 - {project}",
        project=project, top_name=top_name, top_inst=top_inst,
        prefix="", home_href="../report.html", active="checks",
        page_title="检查",
        subtitle_html=f'<b>{len(errs)}</b> errors · <b>{len(warns)}</b> warnings · 按 code 分组',
        badges_html=(
            (f'<span class="badge err">✕ {len(errs)} errors</span>' if errs else '<span class="badge ok">✓ 0 errors</span>')
            + (f'<span class="badge warn">⚠ {len(warns)} warnings</span>' if warns else '<span class="badge ok">✓ 0 warnings</span>')
        ),
        content_html=checks_content, css_href="style.css",
        diag_badge=nav_badge, diag_badge_cls=nav_badge_cls,
    )

    outputs["report/style.css"] = shared_css() + _CSS
    outputs["report/summary.md"] = _render_summary_md(
        project=project, top_name=top_name, top_inst=top_inst, cfg_path=cfg_path,
        top_mod=top_mod, elab=elab, flat=flat, net=net, diags=diags,
        wrapper_file_names=wrapper_file_names, filelist_name=filelist_name, baseline_name=baseline_name,
    )
    return outputs


def _md_cell(v: Any) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _render_summary_md(*, project: str, top_name: str, top_inst: str, cfg_path: str, top_mod: Any,
                       elab: Any, flat: FlatResult, net: _NetIndex, diags: list[dict],
                       wrapper_file_names: list[str], filelist_name: str,
                       baseline_name: str) -> str:
    errs = [d for d in diags if d.get("severity") == "error"]
    warns = [d for d in diags if d.get("severity") == "warning"]
    lines: list[str] = [
        f"# autointeg report summary · {project}",
        "",
        f"- top module: `{top_name}` (instance `{top_inst}`)",
        f"- config: `{cfg_path}`",
        f"- status: {len(errs)} errors, {len(warns)} warnings",
        f"- counts: {len(elab.wrapper_modules)} encapsulation modules, {len(flat.leaf_instances)} bottom-level RTL instances, "
        f"{len(flat.endpoints)} port bits, {len(net.groups)} canonical net groups, "
        f"{len(elab.config.connections)} configuration connection statements",
    ]
    lines += [
        "",
        "## 报告与产物",
        "- 概览: `report.html`；检查明细: `report/checks.html`；连接浏览与搜索: `report/signals.html`；层级: `report/hierarchy.html`",
        "- 完整连接表: `report/connections.tsv`（每行一个规范网络组）",
        f"- 编译清单: `{filelist_name}`；语义基线: `{baseline_name}`",
        "- 生成的 wrapper: " + ", ".join(f"`{w}`" for w in wrapper_file_names),
        "- 两目录连接关系比较: `autointeg compare <目录A> <目录B>`（只看展开后的连接关系，不比较 cfg 文本或 wrapper 文本）",
        "",
        "## Top-level ports",
        "",
    ]
    if top_mod is not None and top_mod.ports:
        lines += ["| port | dir | width | connection summary |", "|---|---|---|---|"]
        for p in top_mod.ports:
            w = _port_width(p)
            msb, lsb = _range_bounds(p.range_expr, w)
            gid = net.primary_gid_for_port("top", "", p.name)
            summary = _short(net.groups[gid].title, 96) if gid is not None else "—"
            lines.append(f"| `{_md_cell(p.name)}` | {p.direction} | {_md_cell(_width_plain(w, msb, lsb))} | `{_md_cell(summary)}` |")
    else:
        lines.append("(no explicit top ports)")
    lines += ["", "## Bottom-level RTL module instances", ""]
    if flat.leaf_instances:
        lines += ["| instance path | module type | parameter overrides |", "|---|---|---|"]
        for path in sorted(flat.leaf_instances):
            li = flat.leaf_instances[path]
            params = ", ".join(f"{k}={v}" for k, v in sorted(li.params.items())) if li.params else "default"
            lines.append(f"| `{_md_cell(path)}` | `{_md_cell(li.module_type)}` | `{_md_cell(params)}` |")
    else:
        lines.append("(no bottom-level RTL instances)")
    lines += ["", "## Diagnostics by code", ""]
    dg: dict[tuple[str, str], int] = defaultdict(int)
    for d in diags:
        dg[(str(d.get("severity", "info")), str(d.get("code", "")))] += 1
    if dg:
        lines += ["| severity | code | count |", "|---|---|---|"]
        for (sev, code), cnt in sorted(dg.items(), key=lambda kv: (0 if kv[0][0] == "error" else 1, kv[0][1])):
            lines.append(f"| {sev} | `{_md_cell(code)}` | {cnt} |")
    else:
        lines.append("(none)")
    lines += [
        "",
        "## 说明",
        "",
        "- 检查结果只覆盖 cfg 语法、层级/端口、方向/位宽、多驱动与连接完整性，不等同于功能仿真或形式验证。",
        "- `baseline.json` 可用于 `autointeg check <项目目录> --baseline <baseline.json>`；比较的是连接关系。",
        "",
    ]
    return "\n".join(lines)


def _port_width(p: PortDecl) -> int:
    if p.range_expr is None:
        return 1
    try:
        return abs(E.eval_const(p.range_expr[0], {}) - E.eval_const(p.range_expr[1], {})) + 1
    except Exception:
        return 1


def _wire_width(w: Any) -> int:
    if w.range_expr is None:
        return 1
    try:
        return abs(E.eval_const(w.range_expr[0], {}) - E.eval_const(w.range_expr[1], {})) + 1
    except Exception:
        return 1
