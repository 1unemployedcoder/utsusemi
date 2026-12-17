# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The schema nodes of the game profile's tables (utsusemi.bgi.profile_schema, INV-DATA-4): each node checks a value
and appends `<path>: <what is wrong>` for each fault, so a table's schema is a tree of them and `run` lists every
fault of a document; a count is bounded and a number has bounded decimals, so no field holds more than its kind."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping

# a game file's, archive's, lookup group's, voice's or picture's name, a name prefix or a source asset key, as the
# tables keep it: its FNV-1a 64 (utsusemi.common.name_hash, key_hash; ruling LR-77: names are game data)
NAME = re.compile(r"^[0-9a-f]{16}$")
COUNT_MAX = 2**32 - 1  # a count of the game's things; a wider number could carry a secret

Check = Callable[[object, str, list[str]], None]  # a schema node: appends `<path>: <what is wrong>`


def is_count(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= COUNT_MAX


def count(v: object, at: str, bad: list[str]) -> None:
    if not is_count(v):
        bad.append(f"{at}: not a count")


def boolean(v: object, at: str, bad: list[str]) -> None:
    if not isinstance(v, bool):
        bad.append(f"{at}: not a boolean")


def decimal(places: int) -> Check:
    """A number of at most `places` decimals, |v| <= 10**6 (a measured ratio, a model parameter)."""

    def check(v: object, at: str, bad: list[str]) -> None:
        x = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan
        if not (math.isfinite(x) and abs(x) <= 10**6 and round(x, places) == x):
            bad.append(f"{at}: not a number of at most {places} decimals")

    return check


def pattern(rx: re.Pattern[str]) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if not (isinstance(v, str) and rx.match(v)):
            bad.append(f"{at}: {v!r:.60} is not {rx.pattern}")

    return check


def enum(*values: object) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if not any(v == x and type(v) is type(x) for x in values):
            bad.append(f"{at}: {v!r:.60} is not one of {list(values)}")

    return check


def nullable(c: Check) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if v is not None:
            c(v, at, bad)

    return check


def array(item: Check) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if not isinstance(v, list):
            bad.append(f"{at}: not an array")
            return
        for i, x in enumerate(v):
            item(x, f"{at}[{i}]", bad)

    return check


def mapping(name: Check, value: Check) -> Check:
    """An object whose every key passes `name` and every value `value`."""

    def check(v: object, at: str, bad: list[str]) -> None:
        if not isinstance(v, dict):
            bad.append(f"{at}: not an object")
            return
        for k, x in v.items():
            name(k, f"{at} key", bad)
            value(x, f"{at}.{k}", bad)

    return check


def obj(required: Mapping[str, Check], optional: Mapping[str, Check] | None = None, rest: Check | None = None) -> Check:
    """An object with exactly the `required` keys, any of the `optional` ones and, with `rest`, further
    keys that are the hashes of scenario files' names whose values pass `rest`."""
    opt = dict(optional or {})

    def check(v: object, at: str, bad: list[str]) -> None:
        if not isinstance(v, dict):
            bad.append(f"{at}: not an object")
            return
        bad += [f"{at}: missing {k}" for k in required if k not in v]
        for k, x in v.items():
            c = required.get(k) or opt.get(k)
            if c is None and rest is not None and isinstance(k, str) and NAME.match(k):
                c = rest
            if c is None:
                bad.append(f"{at}: unexpected {k!r:.60}")
            else:
                c(x, f"{at}.{k}", bad)

    return check


def fixed(*items: Check) -> Check:
    """An array of exactly these items, in order."""

    def check(v: object, at: str, bad: list[str]) -> None:
        if not isinstance(v, list) or len(v) != len(items):
            bad.append(f"{at}: not an array of {len(items)}")
            return
        for i, (c, x) in enumerate(zip(items, v, strict=True)):
            c(x, f"{at}[{i}]", bad)

    return check


def run(schema: Check, doc: object) -> list[str]:
    bad: list[str] = []
    schema(doc, "$", bad)
    return bad
