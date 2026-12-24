# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zhangfan
from __future__ import annotations

from typing import Optional

from ..diagnostics import DiagSink, Span
from ..ir import expr as E
from ..ir.rtl_model import ModuleDecl, PortDecl, WireDecl


class ElabError(Exception):
    def __init__(self, message: str, span: Optional[Span] = None):
        super().__init__(message)
        self.message = message
        self.span = span


def compute_param_env(
    module: ModuleDecl,
    overrides: Optional[dict[str, int]] = None,
    sink: Optional[DiagSink] = None,
) -> dict[str, int]:
    """Evaluate parameter/localparam defaults with optional overrides (ints)."""
    overrides = overrides or {}
    env: dict[str, int] = {}
    used_overrides: set[str] = set()
    param_names = {p.name for p in module.params if p.kind == "parameter"}
    for p in module.params:
        if p.kind == "type_parameter":
            continue
        if p.kind == "parameter" and p.name in overrides:
            env[p.name] = overrides[p.name]
            used_overrides.add(p.name)
            continue
        if p.default is None:
            if sink is not None:
                sink.error("E_RTL_PARAM", f"parameter '{p.name}' in module '{module.name}' has no default value", p.span)
            env[p.name] = 0
            continue
        try:
            env[p.name] = E.eval_const(p.default, env)
        except E.ConstEvalError:
            # Defer unsupported/unresolvable parameter defaults until a port width or
            # another used expression actually references them; body localparams in real
            # RTL often use SystemVerilog constructs outside structural wrapper scope.
            env.pop(p.name, None)
    for name in overrides:
        if name not in param_names and sink is not None:
            sink.error("E_UNKNOWN_PARAM", f"unknown parameter override '{name}' for module '{module.name}'")
    return env


def eval_range(
    range_expr: Optional[tuple[E.Expr, E.Expr]],
    env: dict[str, int],
    what: str = "port",
    span: Optional[Span] = None,
    sink: Optional[DiagSink] = None,
) -> tuple[int, int, int]:
    """Return (msb, lsb, width). Raises ElabError on invalid/unresolvable range."""
    if range_expr is None:
        return 0, 0, 1
    try:
        msb = E.eval_const(range_expr[0], env)
        lsb = E.eval_const(range_expr[1], env)
    except E.ConstEvalError as exc:
        raise ElabError(f"cannot evaluate {what} range: {exc}", span)
    if msb < lsb:
        raise ElabError(f"ascending {what} range [{msb}:{lsb}] is not supported", span)
    if lsb < 0:
        raise ElabError(f"negative index in {what} range [{msb}:{lsb}] is not supported", span)
    return msb, lsb, msb - lsb + 1


def port_range(
    port: PortDecl,
    env: dict[str, int],
) -> tuple[int, int, int]:
    if port.type_kind != "vector":
        raise ElabError(f"port '{port.name}' has unsupported type ({port.type_kind or 'non-vector'})", port.span)
    return eval_range(port.range_expr, env, f"port '{port.name}'", port.span)


def wire_range(wire: WireDecl, env: dict[str, int]) -> tuple[int, int, int]:
    return eval_range(wire.range_expr, env, f"wire '{wire.name}'", wire.span)
