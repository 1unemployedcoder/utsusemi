# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md sections 6, 7 and 9 (the GE remedies: a pair's approximation in its unit's pair table,
# a blur's factor in its `BLUR` op); spec/bytecode.toml (`BLUR` factor_shift); formats.toml `[unit.pair]`.
"""Pass 10's remedies written into the units (docs/design/subsystems/converter.md section 3; render.md section 6): the
pairs `ir.pricing.finish` moved to class X go into their units' pair tables, each in the order pass 8 chose for it, and
the `BLUR` ops it gave a factor carry it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from . import model as ir
from .cost import SHIFT, At


def moved_to_x(units: Mapping[str, ir.Unit], moved: Mapping[str, set[tuple[str, str, str]]]) -> dict[str, ir.Unit]:
    """The units with the pairs the remedies moved given class X in their pair tables, each in the order pass 8 chose
    for it (`ir.model.Pair.x_method`; render.md section 9)."""
    by_unit: dict[str, set[tuple[str, str]]] = {}
    for keys in moved.values():
        for name, old, new in keys:
            by_unit.setdefault(name, set()).add((old, new))
    out = dict(units)
    for name, pairs in by_unit.items():
        u = units[name]
        table = tuple(
            ir.Pair(p.old, p.new, p.x_method, x_method=p.x_method) if (p.old.identity, p.new.identity) in pairs else p
            for p in u.pairs
        )
        out[name] = replace(u, pairs=table)
    return out


def with_factors(units: Mapping[str, ir.Unit], factors: set[At]) -> dict[str, ir.Unit]:
    """The units with the `BLUR` ops the remedies gave a factor carrying it (render.md sections 6 and 7)."""
    out = dict(units)
    for name in sorted({n for n, _ in factors}):
        body = list(out[name].body)
        for n, i in sorted(factors):
            if n != name:
                continue
            o = body[i]
            assert isinstance(o, ir.Op) and o.name == "BLUR"
            names = [x.name for x in o.spec.fixed]
            body[i] = replace(
                o, args=tuple(SHIFT if x == "factor_shift" else v for x, v in zip(names, o.args, strict=True))
            )
        out[name] = replace(out[name], body=tuple(body))
    return out
