# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Every Markdown table of the documentation has as many cells in each row as in its header (the
acceptor-critic's m3 of wave 1 found a reconciliation row of one cell too many): a `|` inside a code span
or escaped as `\\|` is text, any other `|` separates cells."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def cells(line: str) -> list[str]:
    """The cells of one table row."""
    out, cur, code, i = [], "", False, 0
    s = line.strip()
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            cur += s[i : i + 2]
            i += 2
            continue
        if c == "`":
            code = not code
        if c == "|" and not code:
            out.append(cur)
            cur = ""
        else:
            cur += c
        i += 1
    out.append(cur)
    return out[1:-1]


def ragged(text: str) -> list[tuple[int, int, int]]:
    """(line, cells, header cells) of every row whose width is not its table's."""
    bad, header = [], None
    for n, line in enumerate(text.split("\n"), 1):
        if line.strip().startswith("|") and line.strip().endswith("|"):
            width = len(cells(line))
            if header is None:
                header = width
            elif width != header:
                bad.append((n, width, header))
        else:
            header = None
    return bad


def test_the_cell_counter() -> None:
    assert ragged("| a | b |\n|---|---|\n| `x|y` | z \\| w |\n") == []
    assert ragged("| a | b |\n|---|---|\n| x | | y |\n") == [(3, 3, 2)]


def test_every_documentation_table_is_rectangular() -> None:
    docs = [
        *sorted((ROOT / "docs").rglob("*.md")),
        ROOT / "AGENTS.md",
        *sorted((ROOT / "converter").rglob("README.md")),
    ]
    bad = [
        f"{p.relative_to(ROOT)}:{n}: {w} cells, the header has {h}"
        for p in docs
        for n, w, h in ragged(p.read_text("utf-8"))
    ]
    assert bad == []
