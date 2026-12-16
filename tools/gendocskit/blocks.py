# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Generated pieces inside hand-written files: blocks `<!-- gen:<name> -->...<!-- /gen:<name> -->`, count
fragments `<!-- gen:count:<name> -->N<!-- /gen:count:<name> -->`, and `[s:<spec>:<path>=<value>]`
citations, whose value (and the number written just before them) follow the spec."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from lintkit import units
from lintkit.doc_rules import S_CITE, spec_value

BLOCK = re.compile(r"(<!-- gen:(?!count:)([\w.-]+) -->\n)(.*?)(<!-- /gen:\2 -->)", re.S)
COUNT = re.compile(r"(<!-- gen:count:([\w.-]+) -->)(.*?)(<!-- /gen:count:\2 -->)", re.S)
CITE = re.compile(r"\[" + S_CITE.pattern.replace("(?<![\\w.:-])", "") + r"\]")
MARKER = re.compile(r"<!-- /?gen:[^>]*-->")
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
_NUM_BEFORE = re.compile(r"(\d[\d ,.]*\d|\d)(\s*[^\d\[\]]{0,12})$")


def shown(v: Any) -> str:
    """A spec value as the documents write it: integers of five digits and more in groups of three."""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, int):
        s = str(abs(v))
        if len(s) >= 5:
            s = " ".join(s[max(0, i - 3) : i] for i in range(len(s), 0, -3)[::-1])
        return ("-" if v < 0 else "") + s
    if isinstance(v, list):
        return "|".join(str(x) for x in v)
    return str(v)


def _raw(v: Any) -> str:
    if isinstance(v, list):
        return "|".join(str(x) for x in v)
    return str(v).lower() if isinstance(v, bool) else str(v)


def _rewrite_number(number: str, gap: str, old: str, new: Any, dotted: str) -> str | None:
    """The number before a citation rewritten to the new value when it showed the old one: as written
    (`2 097 152`) or in its unit at its precision (`64 KiB` for 65536 becomes `128 KiB` for 131072;
    lintkit/units.py, D-FACT-1)."""
    if isinstance(new, bool) or not isinstance(new, int | float):
        return None
    if number.replace(" ", "").replace(",", "") == old.replace(" ", ""):
        return shown(new)
    unit = units.prose_unit(gap)
    if unit and units.shows(number.replace(",", ""), unit, old, dotted):
        return units.render(float(new), dotted, unit, units.decimals(number))
    return None


def rewrite_cites(text: str, value_of: Callable[[str, str], Any]) -> tuple[str, list[str]]:
    """The text with every stale `[s:]` value rewritten, with the number before it when that number
    shows the old value (as written, or in its unit); and the stale citations, as `spec:path`."""
    stale: list[str] = []
    out: list[str] = []
    last = 0
    for m in CITE.finditer(text):
        stem, dotted, old = m.group(1), m.group(2), m.group(3)
        try:
            new = value_of(stem, dotted)
        except (KeyError, IndexError, TypeError):
            continue  # lint.py cite reports a citation of nothing
        if isinstance(new, dict) or _same(new, old):
            continue
        stale.append(f"{stem}:{dotted}")
        before = text[last : m.start()]
        nb = _NUM_BEFORE.search(before)
        written = _rewrite_number(nb.group(1), nb.group(2), old, new, dotted) if nb else None
        if nb and written is not None:
            before = before[: nb.start(1)] + written + nb.group(2)
        out += [before, f"[s:{stem}:{dotted}={_raw(new)}]"]
        last = m.end()
    out.append(text[last:])
    return "".join(out), stale


def _same(found: Any, value: str) -> bool:
    if isinstance(found, list):
        return _raw(found) == value
    if isinstance(found, bool):
        return value == str(found).lower()
    if isinstance(found, int):
        try:
            return int(value, 0) == found
        except ValueError:
            return False
    if isinstance(found, float):
        try:
            return float(value) == found
        except ValueError:
            return False
    return str(found) == value


def spec_lookup(view: Any) -> Callable[[str, str], Any]:
    return lambda stem, dotted: spec_value(view, stem, dotted)


def fill_blocks(text: str, render: Callable[[str], str | None]) -> tuple[str, list[str], list[str]]:
    """The text with every block re-rendered; the stale blocks' names; the unknown ones."""
    stale: list[str] = []
    unknown: list[str] = []

    def one(m: re.Match[str]) -> str:
        body = render(m.group(2))
        if body is None:
            unknown.append(m.group(2))
            return m.group(0)
        body = body.rstrip("\n") + "\n" if body.strip() else ""
        if body != m.group(3):
            stale.append(m.group(2))
        return m.group(1) + body + m.group(4)

    return BLOCK.sub(one, text), stale, unknown


def stray_markers(text: str) -> list[tuple[int, str]]:
    """`gen:` markers outside a well-formed block or count fragment (an unclosed block, a misspelt
    closing marker): (line, marker). Markers inside code spans describe the syntax and are not markers."""
    used: set[int] = set()
    for rx in (BLOCK, COUNT):
        for m in rx.finditer(text):
            used |= {m.start(1), m.start(4)}
    prose = _CODE.sub(lambda m: " " * len(m.group(0)), text)
    return [(text.count("\n", 0, m.start()) + 1, m.group(0)) for m in MARKER.finditer(prose) if m.start() not in used]


def fill_counts(text: str, counts: dict[str, int]) -> tuple[str, list[str], list[str]]:
    stale: list[str] = []
    unknown: list[str] = []

    def one(m: re.Match[str]) -> str:
        name = m.group(2)
        if name not in counts:
            unknown.append(f"count:{name}")
            return m.group(0)
        if m.group(3).strip().replace(" ", "") != str(counts[name]):
            stale.append(f"count:{name}")
        return m.group(1) + str(counts[name]) + m.group(4)

    return COUNT.sub(one, text), stale, unknown
