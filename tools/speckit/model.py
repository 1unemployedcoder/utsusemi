# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The specs as one object: every spec/*.toml parsed, with its text for line numbers, and the value
at a dotted path (`runtime.audio.params.grain_ms`, `canvas.space[1].size`)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lintkit.core import Violation

ROOT = Path(__file__).resolve().parents[2]
SPEC_DIR = "spec"
STEMS = ("modules", "bytecode", "formats", "errors", "vram", "cost-model", "tests", "bgi-coverage")
_PART = re.compile(r"[^.\[\]]+|\[\d+\]")


class SpecError(ValueError):
    """A spec that cannot be read at all (missing file, TOML syntax): exit 2, not a violation."""


RULE = "T-SPEC"
# Every check T-SPEC reports, by the name its messages carry (`[name] ...`): the registry every
# violation is made through and the list the fixture-completeness test reads (tools/tests/test_specs.py).
CHECKS = (
    "format",
    "required",
    "name",
    "unique-code",
    "unique-name",
    "enum-range",
    "operand-type",
    "operand-list",
    "struct-type",
    "struct-size",
    "struct-align",
    "vram-total",
    "vram-region",
    "vram-disjoint",
    "vram-inside",
    "vram-alloc-inside",
    "vram-alloc-disjoint",
    "budget",
    "derived",
    "bound",
    "deps",
    "thread-entry",
)


def violation(path: str, line: int, check: str, msg: str) -> Violation:
    """A T-SPEC violation of a registered check."""
    if check not in CHECKS:
        raise SpecError(f"T-SPEC check {check!r} is not in speckit.model.CHECKS")
    return Violation(path, line, RULE, f"[{check}] {msg}")


@dataclass(frozen=True)
class Spec:
    stem: str
    path: str  # repository-relative
    text: str
    doc: dict[str, Any]

    def line(self, needle: str) -> int:
        """The first line holding `needle` (0 when none does)."""
        i = self.text.find(needle)
        return self.text.count("\n", 0, i) + 1 if i >= 0 else 0


def parts(dotted: str) -> list[str | int]:
    return [int(p[1:-1]) if p.startswith("[") else p for p in _PART.findall(dotted)]


def lookup(doc: Any, dotted: str) -> Any:
    """The value at a dotted path; KeyError, IndexError or TypeError when it is absent."""
    node = doc
    for p in parts(dotted):
        node = node[p]
    return node


class Specs:
    """Every spec of the repository (or of `overrides`, path -> text, for the T-SPEC fixtures)."""

    def __init__(self, root: Path = ROOT, overrides: dict[str, str] | None = None) -> None:
        self.root = root
        self._specs: dict[str, Spec] = {}
        overrides = overrides or {}
        for stem in STEMS:
            rel = f"{SPEC_DIR}/{stem}.toml"
            if rel in overrides:
                text = overrides[rel]
            else:
                p = root / rel
                if not p.is_file():
                    raise SpecError(f"{rel} is missing")
                text = p.read_text(encoding="utf-8")
            try:
                doc = tomllib.loads(text)
            except tomllib.TOMLDecodeError as exc:
                raise SpecError(f"{rel}: {exc}") from exc
            self._specs[stem] = Spec(stem, rel, text, doc)

    def __getitem__(self, stem: str) -> Spec:
        return self._specs[stem]

    def all(self) -> list[Spec]:
        return [self._specs[s] for s in STEMS]

    def value(self, stem: str, dotted: str) -> Any:
        return lookup(self._specs[stem].doc, dotted)


S_REF = re.compile(r"\s*\[s:[a-z0-9-]+:(?:[^\[\]]|\[\d+\])+\]")


def render(text: str) -> str:
    """A spec string as generated output shows it: the `[s:]` citations dropped (the number they cite
    stands before them, and the generator keeps both current); `[r:]` and `[s1:]` sources stay."""
    return S_REF.sub("", text)
