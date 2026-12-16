# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-TRACE-INV (docs/design/testing.md; brief D1): every invariant of docs/design/invariants.md whose
owner module exists in the repository is named by at least one test, and every INV ID a test names
exists. Owner -> path: a runtime module `m` -> engine/src/m/; a converter package `x` or `x.y` ->
converter/src/utsusemi/x/ or .../x/y(.py|/), or .../x/y.c for the C extension module `x.y` (`bgi._native` is
built when converter/src/utsusemi/bgi/_native.c exists); `tools.lint` -> tools/lint.py; any other owner is an
error.
The table of docs/generated/invariants.md shows per invariant its owner, the tests found and the status
(`tested` / `owner not built` / `UNTESTED`)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from lintkit.core import Violation

INV = re.compile(r"\bINV-[A-Z]+-\d+\b")
TEST_DIRS = ("converter/tests/", "tools/tests/", "engine/tests/")
RULE = "T-TRACE-INV"
INVARIANTS = "docs/design/invariants.md"


@dataclass(frozen=True)
class Row:
    inv: str
    owner: str
    path: str  # the owner's path, "" when it maps to no rule
    built: bool
    tests: tuple[str, ...]

    @property
    def status(self) -> str:
        if self.tests:
            return "tested"
        return "UNTESTED" if self.built else "owner not built"


def owners(text: str) -> list[tuple[str, str, int]]:
    """(ID, owner, line) of every invariant row: the owner is the first code span of its Owner cell."""
    out = []
    for n, line in enumerate(text.split("\n"), 1):
        m = re.match(r"^\| (INV-[A-Z]+-\d+) \|[^|]*\| ([^|]*) \|", line)
        if m:
            span = re.search(r"`([^`]+)`", m.group(2))
            out.append((m.group(1), span.group(1) if span else m.group(2).strip(), n))
    return out


def owner_path(owner: str, runtime: set[str], converter: set[str]) -> str:
    if owner == "tools.lint":
        return "tools/lint.py"
    head, _, rest = owner.partition(".")
    if not rest and head in runtime:
        return f"engine/src/{head}/"
    if head in converter:
        return f"converter/src/utsusemi/{head}/" + (f"{rest.replace('.', '/')}" if rest else "")
    return ""


def trace(
    inv_text: str,
    tests: dict[str, str],
    exists: Callable[[str], bool],
    runtime: set[str],
    converter: set[str],
) -> tuple[list[Row], list[Violation]]:
    named: dict[str, list[str]] = {}
    bad: list[Violation] = []
    rows = []
    ids = {i for i, _, _ in owners(inv_text)}
    for path, text in sorted(tests.items()):
        for n, line in enumerate(text.split("\n"), 1):
            for m in INV.finditer(line):
                named.setdefault(m.group(0), []).append(path)
                if m.group(0) not in ids:
                    bad.append(Violation(path, n, RULE, f"{m.group(0)} is no invariant of {INVARIANTS}"))
    for inv, owner, n in owners(inv_text):
        path = owner_path(owner, runtime, converter)
        if not path:
            bad.append(Violation(INVARIANTS, n, RULE, f"{inv}: owner {owner!r} maps to no module path"))
        built = bool(path) and any(exists(p) for p in (path, path + ".py", path.rstrip("/") + ".py", path + ".c"))
        found = tuple(sorted(set(named.get(inv, []))))
        row = Row(inv, owner, path, built, found)
        if row.status == "UNTESTED":
            bad.append(Violation(INVARIANTS, n, RULE, f"{inv}: its owner {owner} exists ({path}) and no test names it"))
        rows.append(row)
    return rows, bad
