# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Derived values (main-loop ruling C1): a value of a spec that is computed, not chosen, carries a
`[[derive]]` entry in the same spec, and T-SPEC recomputes it from its declared inputs:

    [[derive]]
    path = "sas_contention.min_pct"                 # the derived value (a numeric field of this spec)
    expr = "round((sas / nosas - 1) * 100, 1)"      # speckit/expr.py grammar
    inputs = { sas = "r:bench:b5.333.sas.ge_us.p99", nosas = "r:bench:b5.333.nosas.ge_us.p99" }

An input is a Stage 0 result key (`r:<file>:<key>`, through tools/results.py), a value of a spec
(`s:<spec>:<dotted.path>`, a derived one included: each link of a chain is checked on its own), or a
Stage 1 output (`s1:<path>#<field>`, checked only with --data, by data-check). A stored value that
differs from its computation is a T-SPEC violation; a design parameter carries no entry.

An entry may bound its value: `min` and `max`, each a number or an input reference as above (main-loop
ruling F5: the rest of a total that the design chose is derived and must not go below zero; an index
arena's capacity must reach the real asset count). A stored value outside its bounds is a T-SPEC
violation ([bound]); a bound read from a Stage 1 output is checked only with --data."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import results
from lintkit.core import Violation
from lintkit.doc_rules import _json_field, _s1_resolve

from .expr import ExprError, Number, evaluate, names
from .model import Spec, Specs, lookup, violation


@dataclass(frozen=True)
class Input:
    name: str
    ref: str
    value: Number | None  # None: a Stage 1 input without --data
    source: str  # where the value was read, for the generated table


@dataclass(frozen=True)
class Derived:
    stem: str
    path: str
    expr: str
    inputs: tuple[Input, ...]
    stored: Number
    computed: Number | None
    bounds: tuple[tuple[str, str], ...] = ()  # ("min" | "max", the bound as written)


KEYS = {"path", "expr", "inputs"}
BOUNDS = ("min", "max")


class _UnresolvedError(Exception):
    pass


def _number(raw: Any, what: str) -> Number:
    if isinstance(raw, bool):
        raise _UnresolvedError(f"{what} is not a number")
    if isinstance(raw, int | float):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw, 0)
        except ValueError:
            try:
                return float(raw)
            except ValueError:
                raise _UnresolvedError(f"{what} is {raw!r}, not a number") from None
    raise _UnresolvedError(f"{what} is not a number")


class Resolver:
    def __init__(self, specs: Specs, data_out: Path | None) -> None:
        self.specs = specs
        self.data_out = data_out
        self._results: dict[str, results.ResultFile] | None = None

    def results(self) -> dict[str, results.ResultFile]:
        if self._results is None:
            self._results = results.load_all(self.specs.root / "bench" / "results")
        return self._results

    def resolve(self, ref: str) -> tuple[Number | None, str]:
        kind, _, rest = ref.partition(":")
        if kind == "r":
            stem, _, key = rest.partition(":")
            res = self.results()
            if stem not in res:
                raise _UnresolvedError(f"no result file {stem!r}")
            try:
                return _number(res[stem].get(key), ref), f"{res[stem].path.name}:{res[stem].line_of(key)}"
            except results.ResultsError as exc:
                raise _UnresolvedError(str(exc).split(": ", 1)[-1]) from exc
        if kind == "s":
            stem, _, dotted = rest.partition(":")
            try:
                return _number(self.specs.value(stem, dotted), ref), f"spec/{stem}.toml {dotted}"
            except (KeyError, IndexError, TypeError) as exc:
                raise _UnresolvedError(f"spec/{stem}.toml has no {dotted}") from exc
        if kind == "s1":
            if self.data_out is None:
                return None, rest
            path, _, field = rest.partition("#")
            file = _s1_resolve(self.data_out, path)
            if not file.is_file():
                raise _UnresolvedError(f"{path} does not exist")
            try:
                return _number(_json_field(json.loads(file.read_text(encoding="utf-8")), field), ref), rest
            except (KeyError, IndexError, StopIteration, ValueError, TypeError) as exc:
                raise _UnresolvedError(f"no field {field} in {path}") from exc
        raise _UnresolvedError(f"input {ref!r} is not r:<file>:<key>, s:<spec>:<path> or s1:<path>#<field>")


def _entry(spec: Spec, i: int, raw: Any, res: Resolver) -> tuple[Derived | None, list[Violation]]:
    where = spec.line(f'path = "{raw.get("path", "")}"') if isinstance(raw, dict) else 0
    if not isinstance(raw, dict) or not set(raw) >= KEYS or set(raw) - KEYS - set(BOUNDS):
        return None, [violation(spec.path, where, "derived", f"entry {i} has path, expr, inputs (and min, max)")]
    path, expr, inputs = raw["path"], raw["expr"], raw["inputs"]
    try:
        stored = _number(spec_value(spec, path), f"{path}")
        used = names(expr)
        if not isinstance(inputs, dict) or set(inputs) != used:
            raise _UnresolvedError(
                f"inputs {sorted(inputs) if isinstance(inputs, dict) else inputs} != names {sorted(used)}"
            )
        ins = []
        for name in sorted(inputs):
            value, source = res.resolve(str(inputs[name]))
            ins.append(Input(name, str(inputs[name]), value, source))
        env = {i.name: i.value for i in ins if i.value is not None}
        computed = evaluate(expr, env) if len(env) == len(ins) else None
    except (_UnresolvedError, ExprError) as exc:
        return None, [violation(spec.path, where, "derived", f"{path}: {exc}")]
    except (KeyError, IndexError, TypeError):
        return None, [violation(spec.path, where, "derived", f"{path}: no such field in {spec.path}")]
    bounds = tuple((k, str(raw[k])) for k in BOUNDS if k in raw)
    d = Derived(spec.stem, path, expr, tuple(ins), stored, computed, bounds)
    if computed is not None and not _equal(stored, computed):
        return d, [violation(spec.path, where, "derived", f"{path} is stored as {stored}, its inputs give {computed}")]
    return d, _bounds(spec, where, path, stored, raw, res)


def _bounds(spec: Spec, where: int, path: str, stored: Number, raw: dict[str, Any], res: Resolver) -> list[Violation]:
    """The [bound] violations of a derived value: below its `min` or above its `max`."""
    out = []
    for key in BOUNDS:
        if key not in raw:
            continue
        try:
            limit, source = (raw[key], "") if isinstance(raw[key], int | float) else res.resolve(str(raw[key]))
        except _UnresolvedError as exc:
            out.append(violation(spec.path, where, "bound", f"{path}: {key} {raw[key]!r}: {exc}"))
            continue
        if isinstance(limit, bool) or limit is None:
            continue  # a Stage 1 bound without --data
        if (key == "min" and stored < limit) or (key == "max" and stored > limit):
            side = "below its minimum" if key == "min" else "above its maximum"
            of = f" ({raw[key]})" if source else ""
            out.append(violation(spec.path, where, "bound", f"{path} = {stored} is {side} {limit}{of}"))
    return out


def spec_value(spec: Spec, dotted: str) -> Any:
    return lookup(spec.doc, dotted)


def _equal(stored: Number, computed: Number) -> bool:
    if isinstance(stored, int) and not float(computed).is_integer():
        return False
    return float(stored) == float(computed)


def derived(specs: Specs, data_out: Path | None = None) -> tuple[list[Derived], list[Violation]]:
    """Every derived value with its computation, and the violations (T-SPEC)."""
    res = Resolver(specs, data_out)
    out: list[Derived] = []
    bad: list[Violation] = []
    seen: dict[tuple[str, str], int] = {}
    for spec in specs.all():
        for i, raw in enumerate(spec.doc.get("derive", [])):
            d, why = _entry(spec, i, raw, res)
            bad += why
            if d is None:
                continue
            key = (d.stem, d.path)
            if key in seen:
                bad.append(
                    violation(spec.path, spec.line(f'path = "{d.path}"'), "derived", f"{d.path} is derived twice")
                )
            seen[key] = i
            out.append(d)
    return out, bad
