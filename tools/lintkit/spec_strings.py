# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""D-FACT-1 over the string values of spec/*.toml (main-loop ruling C5): a number that is a fact must
not hide inside a `doc`, `why`, `how`, `reason` or a moved table row; it becomes a field of its own or
an `[s:]`/`[r:]`/`[s1:]` citation inside the string, which gendocs renders. The uncited-number detector
of the design prose applies, with what a spec string adds to its allowlist of non-facts:
identifiers (`u8[8]`, the fixed-point name `16.16`, bit positions), code-value definitions (an
enumeration `0 ADV, 1 NVL, 2 ...`, a sentinel `0 = none`), argument positions (`arg 3`) and channel
indices (`ch 4..7`). Strings that are identifiers by their key (names, types, references, the
derivations' formulas) are not read."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterator
from typing import Any

from .core import Violation
from .doc_rules import misquoted, uncited, valueless_s1

IDENTIFIER_KEYS = {
    "name",
    "pmf_md5",  # spec/tests.toml check.T-HW-MEDIA: MD5 digests, identifiers of files
    "type",
    "of",
    "format",
    "adr",
    "token",
    "decision",
    "waits",
    "staged",
    "region",
    "kinds",
    "owner",
    "file_name",
    "expr",
    "module",
    "function",
    "registered_by",
    "word",
    "ops",
    "blocks",
    "users",
    "threads",
    "deps",
    "licence",
    "writable",
    "matching",
}
_NOT_FACTS = (
    re.compile(r"\b[ui](?:8|16|32|64)\[\d+\]"),  # a type: u8[8]
    re.compile(r"\b16\.16\b"),  # the fixed-point format's name
    re.compile(r"\bbits? \d+(?:\s*\.\.\s*\d+)?"),  # bit positions
    re.compile(r"\bargs? \d+(?:\s*(?:,|and|or)\s*\d+)*"),  # argument positions of a BGI command
    re.compile(r"\b(?:ch|group|groups|mode|modes|kind|style|gflags?|lflags?) \d+(?:\s*\.\.\s*\d+)?"),  # codes, indices
    re.compile(r"\b[a-z_]+\[\d+\]"),  # an indexed identifier: lwork[0]
    re.compile(r"(?:^|(?<=[\s(;,]))0 = [A-Za-z]|(?<=\bor )0\b|\b0 or\b"),  # the sentinel zero: 0 = none
)
# an enumeration of code values: "0 ADV, 1 NVL, 2 backlog-only, 3 choice option", "1 -> always,
# 2 -> if_seen, 0 -> never" (distinct codes that together run from 0 or 1 without a gap; "3 bust-shots,
# 4 sprites" counts things and stays a fact)
_ENUM_ITEM = re.compile(r"(?:^|(?<=[\s(;,:]))(\d{1,2})(?: = | -> | )(?:[A-Za-z]|\d{4}\b)[^,;]*")


def _enumerations(text: str) -> str:
    """The text with every enumeration of small codes that run from 0 or 1 without a gap blanked."""
    items = list(_ENUM_ITEM.finditer(text))
    runs: list[list[re.Match[str]]] = []
    for m in items:
        if (
            runs
            and int(m.group(1)) not in {int(x.group(1)) for x in runs[-1]}
            and re.fullmatch(r"[,;]\s*", text[runs[-1][-1].end() : m.start()])
        ):
            runs[-1].append(m)
        else:
            runs.append([m])
    runs = [r for r in runs if (c := sorted(int(x.group(1)) for x in r))[0] in (0, 1) and c[-1] - c[0] == len(c) - 1]
    out = list(text)
    for run in runs:
        if len(run) >= 2:
            for m in run:
                s, e = m.span(1)
                out[s:e] = " " * (e - s)
    return "".join(out)


def _strings(node: Any, key: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(node, dict):
        for k, v in node.items():
            if k not in ("derive", "inputs"):
                yield from _strings(v, str(k))
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v, key)
    elif isinstance(node, str) and key not in IDENTIFIER_KEYS:
        yield key, node


def blank_not_facts(text: str) -> str:
    text = _enumerations(text)
    for rx in _NOT_FACTS:
        text = rx.sub(lambda m: re.sub(r"\d", " ", m.group(0)), text)
    return text


def uncited_strings(path: str, text: str) -> list[Violation]:
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []  # a syntax error is the spec checks' to report
    out = []
    for key, value in _strings(doc):
        at = text.find(value[:40]) if value else -1
        line = text.count("\n", 0, at) + 1 if at >= 0 else 0
        out += [Violation(path, line, "D-FACT-1", f"in `{key}`: {why}") for _, why in misquoted(value)]
        out += [
            Violation(path, line, "D-FACT-1", f"in `{key}`: {b[:60]} covers a number but states no value")
            for _, b in valueless_s1(blank_not_facts(value))
        ]
        hits = uncited(blank_not_facts(value))
        if not hits:
            continue
        nums = ", ".join(sorted({h[1] for h in hits}))
        out.append(
            Violation(path, line, "D-FACT-1", f"uncited number {nums} in the string of `{key}`: a field or a citation")
        )
    return out
