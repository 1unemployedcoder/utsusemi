# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The arithmetic of a derived value (`[[derive]]` entries of spec/*.toml): a Python expression
restricted to numbers, the entry's named inputs, + - * / // % **, unary minus, and the functions
round(x, digits) (half away from zero, decimal), ceil(x), floor(x), pow2floor(x) (the largest power
of two not above x), min(...), max(...)."""

from __future__ import annotations

import ast
import math
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal

Number = int | float


class ExprError(ValueError):
    """An expression outside the allowed grammar, or an unknown name."""


def round_half_up(x: Number, digits: int = 0) -> Number:
    """Round as the design documents do (2.85 -> 2.9): decimal, half away from zero."""
    q = Decimal(str(x)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return int(q) if digits <= 0 else float(q)


def _ceil(x: Number) -> int:
    return math.ceil(x)


def _floor(x: Number) -> int:
    return math.floor(x)


def _pow2floor(x: Number) -> int:
    """The largest power of two not above x (x >= 1)."""
    return 1 << (math.floor(x).bit_length() - 1)


FUNCS = {"round": round_half_up, "ceil": _ceil, "floor": _floor, "min": min, "max": max, "pow2floor": _pow2floor}
_BINOPS: dict[type[ast.operator], Callable[[Number, Number], Number]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a**b,
}


def names(expr: str) -> set[str]:
    """The input names an expression uses."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"not an expression: {expr!r}") from exc
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in FUNCS}


def evaluate(expr: str, env: dict[str, Number]) -> Number:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"not an expression: {expr!r}") from exc
    return _eval(tree.body, env)


def _eval(node: ast.expr, env: dict[str, Number]) -> Number:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise ExprError(f"unknown name {node.id!r}")
        return env[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand, env)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        result: Number = _BINOPS[type(node.op)](_eval(node.left, env), _eval(node.right, env))
        return result
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS and not node.keywords:
        args = [_eval(a, env) for a in node.args]
        if node.func.id == "round":
            if len(args) not in (1, 2) or (len(args) == 2 and not isinstance(args[1], int)):
                raise ExprError("round(x) or round(x, digits)")
            return round_half_up(args[0], int(args[1]) if len(args) == 2 else 0)
        if node.func.id in ("ceil", "floor", "pow2floor"):
            if len(args) != 1 or (node.func.id == "pow2floor" and args[0] < 1):
                raise ExprError(f"{node.func.id}(x)")
            return {"ceil": _ceil, "floor": _floor, "pow2floor": _pow2floor}[node.func.id](args[0])
        if not args:
            raise ExprError(f"{node.func.id}() needs arguments")
        return min(args) if node.func.id == "min" else max(args)
    raise ExprError(f"not allowed in a derivation: {ast.unparse(node)!r}")
