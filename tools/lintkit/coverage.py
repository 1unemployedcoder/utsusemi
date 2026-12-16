# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The coverage map's checks (spec/bgi-coverage.toml header; testing.md T-SPEC, T-DATA-CENSUS):
every op it names exists, every op of the bytecode is produced or justified, every folded, data or
refused command gives its reason, every census token of the profile's judgements appears once, and
with the Stage 1 outputs every census token of commands.json appears once."""

from __future__ import annotations

import importlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from .core import ROOT, View, Violation, load_toml

COVERAGE = "spec/bgi-coverage.toml"
DECISIONS = {"op", "folded", "data", "refused"}
FIXTURE_TOKENS = "lint-census-tokens.txt"  # a fixture tree's stand-in for the profile's tokens


def profile_tokens(view: View) -> set[str]:
    """The census tokens the repository's game profile judges (its judgements' command keys)."""
    stand_in = view.ctx_text(FIXTURE_TOKENS)
    if stand_in is not None:
        return set(stand_in.split())
    src = str(ROOT / "converter" / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    mod = importlib.import_module("utsusemi.bgi.profiles.subahibi.judgements")
    return set(mod.C)


def _entries(cov: dict[str, Any], ops: dict[str, Any]) -> tuple[list[str], set[str], Counter[str]]:
    """(problems, ops produced or justified, tokens counted) of the coverage map's entries."""
    bad: list[str] = []
    used: set[str] = set()
    tokens = Counter(c.get("token", "?") for c in cov.get("command", []))
    for c in cov.get("command", []):
        tok, dec = c.get("token", "?"), c.get("decision")
        if dec not in DECISIONS:
            bad.append(f"{tok}: decision {dec!r} is not one of {sorted(DECISIONS)}")
        if dec == "op" and not c.get("ops"):
            bad.append(f"{tok}: decision op without ops")
        if dec in ("folded", "data", "refused") and not c.get("reason"):
            bad.append(f"{tok}: {dec} without a reason")
        used |= set(c.get("ops", []))
    for group in ("base", "emitted"):
        for b in cov.get(group, []):
            used |= set(b.get("ops", []))
            if group == "emitted" and not b.get("reason"):
                bad.append(f"emitted ops {b.get('ops')} without a reason")
    bad += [f"op {op} is not in spec/bytecode.toml" for op in sorted(used - set(ops))]
    bad += [
        f"op {op} is produced by no entry and not justified (use_min = 0 with the reason in its doc)"
        for op in sorted(set(ops) - used)
        if ops[op].get("use_min") != 0
    ]
    bad += [f"{tok} appears {k} times" for tok, k in sorted(tokens.items()) if k > 1]
    return bad, used, tokens


def _census(data_out: Path, tokens: set[str]) -> list[str]:
    census = data_out / "jp" / "census" / "commands.json"
    if not census.is_file():
        return [f"{census} is missing"]
    got = {r["token"] for r in json.loads(census.read_text(encoding="utf-8"))["commands"]}
    return [f"census token {t} of commands.json is not in the coverage map" for t in sorted(got - tokens)] + [
        f"{t} is in the coverage map but not in the census" for t in sorted(tokens - got)
    ]


def check_coverage(view: View, data_out: Path | None = None) -> list[Violation]:
    if view.is_fixture() and not any(f in (COVERAGE, "spec/bytecode.toml") for f in view.files()):
        return []
    cov = load_toml(view, COVERAGE)
    ops = {o["name"]: o for o in load_toml(view, "spec/bytecode.toml").get("op", [])}
    bad, _, tokens = _entries(cov, ops)
    want = profile_tokens(view)
    bad += [f"census token {t} (judged in the profile) is not in the coverage map" for t in sorted(want - set(tokens))]
    bad += [f"{t} is in the coverage map but not judged in the profile" for t in sorted(set(tokens) - want)]
    out = [Violation(COVERAGE, 0, "T-SPEC", msg) for msg in bad]
    if data_out is not None:
        out += [Violation(COVERAGE, 0, "T-DATA-CENSUS", msg) for msg in _census(data_out, set(tokens))]
    return out
