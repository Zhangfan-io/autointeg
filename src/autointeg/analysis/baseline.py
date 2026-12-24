# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
"""Compact, deterministic semantic baseline (machine-readable version snapshot).

The baseline stores only integration semantics:
  - top module + top port signatures
  - leaf instances (path, module, evaluated params, port signatures)
  - every leaf input / top output bit driver as an interned expression DAG
  - inout bit equivalence classes

Wrapper module names, wire names, port ordering, source text and spans are not stored.
JSON is written compactly with shared string/path tables and run-length encoded sinks.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .netlist import EndpointKey, FlatResult

SCHEMA = "autointeg.baseline/1"


class BaselineError(Exception):
    pass


@dataclass
class DiffItem:
    kind: str
    message: str
    old: Any = None
    new: Any = None
    endpoint: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "message": self.message}
        if self.old is not None:
            out["old"] = self.old
        if self.new is not None:
            out["new"] = self.new
        if self.endpoint is not None:
            out["endpoint"] = self.endpoint
        return out


@dataclass
class EquivalenceReport:
    differences: list[DiffItem] = field(default_factory=list)
    compared_points: int = 0
    compared_instances: int = 0

    @property
    def equivalent(self) -> bool:
        return not self.differences

    def add(self, kind: str, message: str, *, old: Any = None, new: Any = None,
            endpoint: Optional[str] = None) -> None:
        self.differences.append(DiffItem(kind, message, old, new, endpoint))


@dataclass
class InstanceSnap:
    module: str
    params: tuple[tuple[str, int], ...]
    ports: tuple[tuple[str, str, int, int, int], ...]  # name, direction, width, lsb, msb


@dataclass
class Snapshot:
    top_module: str
    top_ports: tuple[tuple[str, str, int, int, int], ...]
    instances: dict[str, InstanceSnap] = field(default_factory=dict)
    drivers: dict[EndpointKey, Optional[tuple]] = field(default_factory=dict)
    inout_groups: tuple[tuple[EndpointKey, ...], ...] = ()


# ---------------------------------------------------------------------------
# Building a snapshot from a flattened structural netlist
# ---------------------------------------------------------------------------

def _normalize_term(t: Any) -> Optional[tuple]:
    if t is None:
        return None
    if not isinstance(t, tuple) or not t:
        return None
    tag = t[0]
    if tag == "src":
        key = t[1]
        if not isinstance(key, EndpointKey):
            return None
        return ("src", key)
    if tag == "const":
        return ("const", 1 if t[1] else 0)
    if tag == "op":
        op = str(t[1])
        args = [_normalize_term(a) for a in t[2]]
        if any(a is None for a in args):
            return None
        if op in ("&", "|", "^", "~^", "^~"):
            args.sort(key=_term_sort_key)
        return ("op", op, tuple(args))
    return None


def _term_sort_key(t: tuple) -> str:
    if t[0] == "const":
        return f"0:{t[1]}"
    if t[0] == "src":
        k: EndpointKey = t[1]
        return f"1:{k.kind}:{k.path}:{k.port}:{k.bit}"
    if t[0] == "op":
        return f"2:{t[1]}(" + ",".join(_term_sort_key(a) for a in t[2]) + ")"
    return "9"


def snapshot_from_flat(flat: FlatResult, top_module: str) -> Snapshot:
    top_ports = tuple(sorted(
        (p.name, p.direction, p.width, p.lsb, p.msb) for p in flat.top_ports
    ))
    instances: dict[str, InstanceSnap] = {}
    for path in sorted(flat.leaf_instances):
        li = flat.leaf_instances[path]
        ports = tuple(sorted(
            (pn, str(pi.get("direction", "unknown")), int(pi.get("width", 1)),
             int(pi.get("lsb", 0)), int(pi.get("msb", 0)))
            for pn, pi in li.ports.items()
        ))
        instances[path] = InstanceSnap(
            module=li.module_type,
            params=tuple(sorted((k, int(v)) for k, v in li.params.items())),
            ports=ports,
        )
    drivers: dict[EndpointKey, Optional[tuple]] = {}
    for key, meta in flat.endpoints.items():
        is_sink = (key.kind == "leaf" and meta.direction == "input") or (key.kind == "top" and meta.direction == "output")
        if not is_sink:
            continue
        drivers[key] = _normalize_term(flat.sink_drivers.get(key))
    inout_sorted = sorted(
        (tuple(sorted(g, key=lambda k: k.sort_key())) for g in flat.inout_groups),
        key=lambda g: tuple(k.sort_key() for k in g),
    )
    return Snapshot(top_module=top_module, top_ports=top_ports, instances=instances,
                    drivers=drivers, inout_groups=tuple(inout_sorted))


# ---------------------------------------------------------------------------
# Compact JSON encoding
# ---------------------------------------------------------------------------

def encode_baseline(snap: Snapshot) -> str:
    names_set: set[str] = set()
    paths_set: set[str] = set()

    def add_ep(e: EndpointKey) -> None:
        names_set.add(e.port)
        if e.kind == "leaf":
            paths_set.add(e.path)

    for name, direction, _w, _l, _m in snap.top_ports:
        names_set.add(name)
        names_set.add(direction)
    for path, inst in snap.instances.items():
        paths_set.add(path)
        names_set.add(inst.module)
        for pn, direction, _w, _l, _m in inst.ports:
            names_set.add(pn)
            names_set.add(direction)
        for pn, _v in inst.params:
            names_set.add(pn)
    for key in snap.drivers:
        add_ep(key)
    for g in snap.inout_groups:
        for k in g:
            add_ep(k)
    # include all endpoints referenced by driver terms
    def visit(t: Optional[tuple]) -> None:
        if t is None:
            return
        if t[0] == "src":
            add_ep(t[1])
        elif t[0] == "op":
            names_set.add(t[1])
            for a in t[2]:
                visit(a)
    for t in snap.drivers.values():
        visit(t)
    names_set.add(snap.top_module)
    names = sorted(names_set)
    name_id = {n: i for i, n in enumerate(names)}
    # path 0 is reserved for top; leaf paths are 1..N
    leaf_paths = sorted(p for p in paths_set if p)
    all_paths = [""] + leaf_paths
    path_id = {p: i for i, p in enumerate(all_paths)}

    # endpoint table: all endpoints known from instances/top/sinks/inout/terms
    ep_keys: set[EndpointKey] = set()
    for key in snap.drivers:
        ep_keys.add(key)
    for g in snap.inout_groups:
        ep_keys.update(g)
    def collect_terms(t: Optional[tuple]) -> None:
        if t is None:
            return
        if t[0] == "src":
            ep_keys.add(t[1])
        elif t[0] == "op":
            for a in t[2]:
                collect_terms(a)
    for t in snap.drivers.values():
        collect_terms(t)
    # also cover unused source endpoints so inout/lookup identity is complete
    for path, inst in snap.instances.items():
        for pn, direction, width, _l, _m in inst.ports:
            if direction == "output":
                for bit in range(width):
                    ep_keys.add(EndpointKey("leaf", path, pn, bit))
    for name, direction, width, _l, _m in snap.top_ports:
        if direction == "input":
            for bit in range(width):
                ep_keys.add(EndpointKey("top", "", name, bit))
    eps_sorted = sorted(ep_keys, key=lambda k: k.sort_key())
    ep_index = {k: i for i, k in enumerate(eps_sorted)}
    eps_json: list[list[int]] = []
    for k in eps_sorted:
        eps_json.append([0 if k.kind == "leaf" else 1,
                         path_id.get(k.path, 0) if k.kind == "leaf" else 0,
                         name_id[k.port], k.bit])

    nodes: list[list[Any]] = []
    node_memo: dict[tuple, int] = {}

    def intern(t: Optional[tuple]) -> int:
        if t is None:
            return -1
        # structural key independent of JSON representation
        if t[0] == "src":
            k = ("s", ep_index[t[1]])
        elif t[0] == "const":
            k = ("c", t[1])
        else:
            args = tuple(intern(a) for a in t[2])
            k = ("o", t[1], args)
        if k in node_memo:
            return node_memo[k]
        nid = len(nodes)
        node_memo[k] = nid
        if t[0] == "src":
            nodes.append([0, ep_index[t[1]]])
        elif t[0] == "const":
            nodes.append([1, t[1]])
        else:
            nodes.append([2, name_id[t[1]], *args])
        return nid

    # sinks grouped by port with LSB-first run-length encoding
    groups: dict[tuple[int, int, int], list[EndpointKey]] = {}
    for key in snap.drivers:
        if key.kind == "leaf":
            gk = (0, path_id.get(key.path, 0), name_id[key.port])
        else:
            gk = (1, 0, name_id[key.port])
        groups.setdefault(gk, []).append(key)
    sinks_json: list[list[Any]] = []
    for (kind, pid, nid), keys in sorted(groups.items()):
        keys.sort(key=lambda k: k.bit)
        # bits may start at non-zero normalized index? normalized bits always start 0;
        # preserve explicit ranges by start bit.
        runs: list[list[int]] = []
        for key in keys:
            node = intern(snap.drivers[key])
            bit = key.bit
            if runs and runs[-1][2] == node and runs[-1][0] + runs[-1][1] == bit:
                runs[-1][1] += 1
            else:
                runs.append([bit, 1, node])
        sinks_json.append([kind, pid, nid, runs])

    inout_json = [[ep_index[k] for k in g] for g in snap.inout_groups]

    def port_sig_json(p: tuple[str, str, int, int, int]) -> list[Any]:
        name, direction, width, lsb, msb = p
        return [name_id[name], name_id[direction], width, lsb, msb]

    instances_json: list[list[Any]] = []
    for path in sorted(snap.instances):
        inst = snap.instances[path]
        instances_json.append([
            path_id[path],
            name_id[inst.module],
            [[name_id[k], v] for k, v in inst.params],
            [port_sig_json(p) for p in inst.ports],
        ])

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "top": name_id[snap.top_module],
        "names": names,
        "paths": all_paths,
        "top_ports": [port_sig_json(p) for p in snap.top_ports],
        "instances": instances_json,
        "eps": eps_json,
        "nodes": nodes,
        "sinks": sinks_json,
        "inout": inout_json,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"


def decode_baseline(text: str) -> Snapshot:
    try:
        d = json.loads(text)
    except Exception as exc:
        raise BaselineError(f"invalid JSON: {exc}") from exc
    if not isinstance(d, dict) or d.get("schema") != SCHEMA:
        raise BaselineError(f"unsupported baseline schema: {d.get('schema') if isinstance(d, dict) else None!r}")
    try:
        names = [str(x) for x in d["names"]]
        paths = [str(x) for x in d["paths"]]
        top_module = names[int(d["top"])]

        def port_sig(p: list[Any]) -> tuple[str, str, int, int, int]:
            return (names[int(p[0])], names[int(p[1])], int(p[2]), int(p[3]), int(p[4]))

        top_ports = tuple(sorted(port_sig(p) for p in d["top_ports"]))
        instances: dict[str, InstanceSnap] = {}
        for rec in d["instances"]:
            path = paths[int(rec[0])]
            module = names[int(rec[1])]
            params = tuple(sorted((names[int(k)], int(v)) for k, v in rec[2]))
            ports = tuple(sorted(port_sig(p) for p in rec[3]))
            instances[path] = InstanceSnap(module, params, ports)

        eps = []
        for rec in d["eps"]:
            kind = "leaf" if int(rec[0]) == 0 else "top"
            pid = int(rec[1])
            pname = names[int(rec[2])]
            bit = int(rec[3])
            if kind == "top":
                eps.append(EndpointKey("top", "", pname, bit))
            else:
                eps.append(EndpointKey("leaf", paths[pid], pname, bit))

        nodes_raw = d["nodes"]

        def dec_node(nid: int, visiting: Optional[set[int]] = None) -> Optional[tuple]:
            if nid < 0:
                return None
            visiting = visiting or set()
            if nid in visiting or nid < 0 or nid >= len(nodes_raw):
                return None
            visiting.add(nid)
            rec = nodes_raw[nid]
            tag = int(rec[0])
            if tag == 0:
                out = ("src", eps[int(rec[1])])
            elif tag == 1:
                out = ("const", 1 if int(rec[1]) else 0)
            elif tag == 2:
                op = names[int(rec[1])]
                args = tuple(dec_node(int(a), visiting) for a in rec[2:])
                if any(a is None for a in args):
                    out = None
                else:
                    out = ("op", op, args)
            else:
                out = None
            visiting.discard(nid)
            return out

        drivers: dict[EndpointKey, Optional[tuple]] = {}
        top_dir = {p[0]: p[2] for p in top_ports}
        for rec in d["sinks"]:
            kind = "leaf" if int(rec[0]) == 0 else "top"
            pid = int(rec[1])
            pname = names[int(rec[2])]
            path = paths[pid] if kind == "leaf" else ""
            for run in rec[3]:
                start, count, nid = int(run[0]), int(run[1]), int(run[2])
                for bit in range(start, start + count):
                    term = dec_node(nid)
                    drivers[EndpointKey(kind, path, pname, bit)] = term
        inout = tuple(
            tuple(sorted((eps[int(i)] for i in g), key=lambda k: k.sort_key()))
            for g in d["inout"]
        )
        inout = tuple(sorted(inout, key=lambda g: tuple(k.sort_key() for k in g)))
        return Snapshot(top_module=top_module, top_ports=top_ports, instances=instances,
                        drivers=drivers, inout_groups=inout)
    except BaselineError:
        raise
    except Exception as exc:
        raise BaselineError(f"malformed baseline: {exc}") from exc


def load_baseline(path: str | Path) -> Snapshot:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise BaselineError(f"cannot read baseline '{p}': {exc}") from exc
    return decode_baseline(text)


# ---------------------------------------------------------------------------
# Comparing snapshots
# ---------------------------------------------------------------------------

def _ep_name(k: EndpointKey) -> str:
    if k.kind == "top":
        return f"top.{k.port}"
    return f"{k.path}.{k.port}"


def render_term(t: Optional[tuple]) -> str:
    if t is None:
        return "undriven"
    tag = t[0]
    if tag == "src":
        k: EndpointKey = t[1]
        return f"{_ep_name(k)}[{k.bit}]"
    if tag == "const":
        return "1'b1" if t[1] else "1'b0"
    if tag == "op":
        op = t[1]
        args = [render_term(a) for a in t[2]]
        if op == "~" and len(args) == 1:
            return f"~({args[0]})"
        if op == "?:" and len(args) == 3:
            return f"({args[0]} ? {args[1]} : {args[2]})"
        return "(" + f" {op} ".join(args) + ")"
    return "?"


def compare_snapshots(old: Snapshot, new: Snapshot, rep: Optional[EquivalenceReport] = None) -> EquivalenceReport:
    """Compare old and new connection relationships.

    Only resolved connections are compared: every leaf input / top output bit
    and its driver expression, plus inout groups. Module names, hierarchy
    grouping, cfg formatting and wrapper structure are not connection
    relationships and are intentionally ignored.
    """
    if rep is None:
        rep = EquivalenceReport()
    rep.compared_instances = len(set(old.instances) | set(new.instances))
    common = sorted(set(old.drivers) & set(new.drivers), key=lambda k: k.sort_key())
    for key in common:
        rep.compared_points += 1
        od, nd = old.drivers.get(key), new.drivers.get(key)
        if od != nd:
            ep = f"{_ep_name(key)}[{key.bit}]"
            if od is None:
                rep.add("driver_added", f"new driver on {ep}", endpoint=ep, old="undriven", new=render_term(nd))
            elif nd is None:
                rep.add("driver_removed", f"driver removed on {ep}", endpoint=ep, old=render_term(od), new="undriven")
            else:
                rep.add("changed_driver", f"driver changed on {ep}", endpoint=ep, old=render_term(od), new=render_term(nd))
    for key in sorted(set(old.drivers) ^ set(new.drivers), key=lambda k: k.sort_key()):
        ep = f"{_ep_name(key)}[{key.bit}]"
        if key in old.drivers:
            rep.add("missing_endpoint", f"connection endpoint {ep} removed", endpoint=ep)
        else:
            rep.add("extra_endpoint", f"connection endpoint {ep} added", endpoint=ep)
    if old.inout_groups != new.inout_groups:
        oset = set(old.inout_groups)
        nset = set(new.inout_groups)
        def gkey(g):
            return [k.sort_key() for k in g]
        for g in sorted(oset - nset, key=gkey):
            rep.add("changed_inout_net", f"inout net class changed/removed: {[_ep_name(k) for k in g]}",
                    old=[_ep_name(k) for k in g], new=None)
        for g in sorted(nset - oset, key=gkey):
            rep.add("changed_inout_net", f"inout net class changed/added: {[_ep_name(k) for k in g]}",
                    old=None, new=[_ep_name(k) for k in g])
    return rep
