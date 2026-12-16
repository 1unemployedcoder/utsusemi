# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The whole game's skip check (tools/wholegame.py `run --mode` and `ppsspp --mode`; the crash of 2026-12-12: New
game, skip pressed after the session's start, the animation queue overrun): every session run with the skip key of a
mode (engine/tests/us_test_skip.h: `held` from the first frame, `first` pressed at the session's first message,
`onoff` held and released by turns; skip unread on; pressed anew whenever skip mode stops) on the host, and in
PPSSPPHeadless against the host run (`slicekit.ppsspp`).

`verdict` judges a host run (`slicekit.whole.Compare.result` over no steps: a skip run has no timeline to pair with):
a finding is a panic, an end other than US_OK (a session that does not reach its end within its plan's frames
included), or a state at a CHOICE or at the end (test_play.c's `state` lines, by digest) other than the same session's
in auto mode (T-SKIP-EQ, INV-SCR-2; RUN/results.jsonl of `run --mode auto`). `summary` folds the sessions into classes
with counts and first sites (`slicekit.whole.Class`). Units and sites appear by the FNV-1a 64 of their file names
only."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .whole import Class

MODES = ("held", "first", "onoff")  # us_test_skip.h's


def verdict(host: Mapping[str, Any], auto: Mapping[str, Any] | None) -> dict[str, Any]:
    """A session's skip run `host` (its `Compare.result`) against its auto run `auto` (None: not run): the findings
    by class name (a panic, the end, the first state that differs or the count of states when they differ in number),
    `ok` when there are none."""
    found: list[str] = []
    if host["panic"]:
        found.append(f"panic {host['panic']}")
    if host["end"] != "US_OK":
        found.append(f"end {host['end'] or '(none)'}")
    states = list(host.get("states", ()))
    if auto is None:
        found.append("no auto run")
    else:
        want = list(auto.get("states", ()))
        first = next((i for i, (a, b) in enumerate(zip(states, want, strict=False)) if a != b), None)
        if first is not None:
            found.append("state differs at a choice" if first < len(want) - 1 else "state differs at the end")
        elif len(states) != len(want):
            found.append(f"states {len(states)} of {len(want)}")
    return {"k": host["k"], "ok": not found, "findings": found, "states": len(states)}


def summary(rows: Sequence[Mapping[str, Any]], sessions: int) -> dict[str, Any]:
    """The skip runs `rows` (each a `Compare.result` with its `verdict` under `skip`) folded: the sessions run and
    those without a finding, each finding's class with its sessions and their last sites, the ops run, the captures
    taken and refused."""
    classes: dict[str, Class] = {}
    refused: dict[str, int] = {}
    for r in rows:
        for name in r["skip"]["findings"]:
            classes.setdefault(name, Class()).add(int(r["k"]), str(r["last_op"]), 0)
        for err, n in r["captures"]["refused"].items():
            refused[err] = refused.get(err, 0) + int(n)
    ok = sum(1 for r in rows if r["skip"]["ok"])
    return {
        "sessions": sessions,
        "run": len(rows),
        "ok": ok,
        "findings": {n: c.doc() for n, c in sorted(classes.items(), key=lambda kv: -kv[1].n)},
        "ops": sum(int(r["runtime_ops"]) for r in rows),
        "states": sum(int(r["skip"]["states"]) for r in rows),
        "captures": {"taken": sum(int(r["captures"]["taken"]) for r in rows), "refused": refused},
    }
