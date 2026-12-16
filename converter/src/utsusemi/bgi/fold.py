# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The folding of the scenario trace, as a reference.

The reference player's trace (the trace writer of the reference player's patch 0003; provenance.md PF-7) writes
the primitives a command's handler ran, and with --bg each other thread's primitives, folded so
that a waiting handler or an idle thread that polls the same few primitives every pass does not
fill the file. This module is the same algorithm in Python: the tests prove it on synthetic
sequences (lossless but for the clock of the repeats, nothing non-repeating dropped, polling
patterns of several primitives reduced to one entry), and `check_fold` compares what the engine
wrote with what this gives on the same run traced unfolded (BGI_TRACE_JSONL_FOLD=0).

A primitive is a dict as the trace writes one: "pc", "op", "n", "a" (the arguments; a string
argument is {"v": pointer, "s": text}), at most one of "r" (its result), "wait", "error", and
the clock "t" (ms), "f" (frames presented).

  1. runs: a primitive with the same identity and result as the one before whose arguments are
     the same, or step by the same amounts, joins it: the first stands for the run with "x"
     (the count), "da" (the step, when not zero) and the clock of the last one ("t1", "f1").
     A step needs three entries to be taken; arguments with a string, or more than OPARGS of
     them, only fold when they are the same.
  2. cycles: when the last k entries of step 1 (1 <= k <= CYCLE, the smallest k first) equal
     the k before them in everything but the clock, they begin a cycle:
     {"cyc": [the first k entries], "x": repeats, "t", "f": its start, "t1", "f1": the end of
     the last repeat}. It goes on while entries come in its order; when one does not, the
     cycle is written and the entries of its unfinished repeat start over. An entry that can
     no longer begin a cycle (2 * CYCLE entries wait) is written as it is.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import cast

from ..common import JsonObject, JsonValue, jsonout

CYCLE = 8  # JL_CYCLE
OPARGS = 24  # JL_OPARGS
CLOCK = ("t", "f", "t1", "f1")
_TAIL = ("r", "wait", "error")
_M = 1 << 32

Prim = JsonObject  # a primitive or a folded item: a JSON document, as the trace holds it


def _s32(v: int) -> int:
    v %= _M
    return v - _M if v >= 1 << 31 else v


def strip_clock(e: Prim) -> Prim:
    return {k: v for k, v in e.items() if k not in CLOCK}


def _key(e: Prim) -> str:
    """Everything but the clock, as a comparable string (the engine compares its JSON text)."""
    if "cyc" in e:
        return json.dumps(
            {"cyc": [_key(i) for i in jsonout.objs(e["cyc"])], "x": e["x"]}, sort_keys=True, ensure_ascii=False
        )
    return json.dumps(strip_clock(e), sort_keys=True, ensure_ascii=False)


class _Entry:
    """A primitive as step 1 sees it (the trace writer's entry record, provenance.md PF-7)."""

    __slots__ = ("argc", "argv", "has_str", "kind", "p")

    def __init__(self, p: Prim) -> None:
        self.p = p
        a = jsonout.items(p["a"])
        self.kind = (p["pc"], p["op"], p["n"], tuple((k, p[k]) for k in _TAIL if k in p))
        self.has_str = any(isinstance(v, dict) for v in a)
        self.argc = len(a) if len(a) <= OPARGS else -1
        self.argv = [jsonout.integer(v["v"] if isinstance(v, dict) else v) % _M for v in a[:OPARGS]]


def _continues(a: _Entry, step: list[int], k: int, b: _Entry) -> bool:
    if a.kind != b.kind:
        return False
    if a.has_str or b.has_str or a.argc < 0 or a.argc != b.argc:
        if any(step[i] for i in range(max(0, min(a.argc, OPARGS)))):
            return False
        return bool(a.p["a"] == b.p["a"])
    return all((a.argv[i] + k * step[i] - b.argv[i]) % _M == 0 for i in range(a.argc))


class Folder:
    """One list folded as the engine folds it: feed primitives with add(), then flush(); the
    output (entries and cycles, in order) is in `out`."""

    def __init__(self, on: bool = True) -> None:
        self.on = on
        self.out: list[Prim] = []
        # step 1
        self.run: _Entry | None = None
        self.cand: _Entry | None = None
        self.step = [0] * OPARGS
        self.repeat = 0
        self.run_t1: JsonValue = 0  # clock values as the trace's JSON holds them
        self.run_f1: JsonValue = 0
        # step 2
        self.win: list[Prim] = []
        self.body: list[Prim] = []
        self.count = 0
        self.cyc_t1: JsonValue = 0
        self.cyc_f1: JsonValue = 0
        self.part: list[Prim] = []

    # -- step 2 --
    def _out_cycle(self) -> None:
        self.out.append(
            {
                "cyc": list[JsonValue](self.body),
                "x": self.count,
                "t": self.body[0]["t"],
                "f": self.body[0]["f"],
                "t1": self.cyc_t1,
                "f1": self.cyc_f1,
            }
        )
        self.body, self.count = [], 0

    def _push2(self, it: Prim) -> None:
        self.win.append(it)
        n = len(self.win)
        for k in range(1, CYCLE + 1):
            if 2 * k > n:
                break
            if all(_key(self.win[n - 2 * k + i]) == _key(self.win[n - k + i]) for i in range(k)):
                self.out.extend(self.win[: n - 2 * k])
                self.body = self.win[n - 2 * k : n - k]
                self.cyc_t1, self.cyc_f1 = (
                    self.win[-1].get("t1", self.win[-1]["t"]),
                    self.win[-1].get("f1", self.win[-1]["f"]),
                )
                self.count, self.part, self.win = 2, [], []
                return
        if n == 2 * CYCLE:
            self.out.append(self.win.pop(0))

    def _break2(self) -> None:
        part, self.part = self.part, []
        self._out_cycle()
        for it in part:
            self._add2(it)

    def _add2(self, it: Prim) -> None:
        if self.body:
            if _key(it) == _key(self.body[len(self.part)]):
                self.part.append(it)
                if len(self.part) == len(self.body):
                    self.count += 1
                    self.cyc_t1, self.cyc_f1 = it.get("t1", it["t"]), it.get("f1", it["f"])
                    self.part = []
                return
            self._break2()
            self._add2(it)
            return
        self._push2(it)

    # -- step 1 --
    def _item1(self, e: _Entry, step: list[int] | None, repeat: int, t1: JsonValue = 0, f1: JsonValue = 0) -> None:
        it: Prim = {k: v for k, v in e.p.items() if k not in CLOCK}
        if repeat > 1:
            it["x"] = repeat
            if step and any(step[i] for i in range(max(0, min(e.argc, OPARGS)))):
                it["da"] = list[JsonValue](_s32(step[i]) for i in range(e.argc))
        it["t"], it["f"] = e.p["t"], e.p["f"]
        if repeat > 1:
            it["t1"], it["f1"] = t1, f1
        if self.on:
            self._add2(it)
        else:
            self.out.append(it)

    def _flush1(self) -> None:
        if self.run:
            self._item1(self.run, self.step, self.repeat, self.run_t1, self.run_f1)
        if self.cand:
            self._item1(self.cand, None, 1)
        self.run = self.cand = None
        self.repeat = 0

    def add(self, p: Prim) -> None:
        e = _Entry(p)
        if not self.on:
            self._item1(e, None, 1)
            return
        if self.cand:
            assert self.run is not None  # a candidate exists only behind a run
            step = [0] * OPARGS
            for i in range(min(self.run.argc, OPARGS)):
                step[i] = (self.cand.argv[i] - self.run.argv[i]) % _M
            if _continues(self.run, step, 2, e):
                self.step, self.repeat = step, 3
                self.run_t1, self.run_f1 = p["t"], p["f"]
                self.cand = None
                return
            self._item1(self.run, None, 1)
            self.run, self.cand, self.repeat = self.cand, None, 1
            self.step = [0] * OPARGS
        if self.run and self.repeat >= 2 and _continues(self.run, self.step, self.repeat, e):
            self.repeat += 1
            self.run_t1, self.run_f1 = p["t"], p["f"]
            return
        if self.run and self.repeat == 1 and self.run.kind == e.kind:
            self.step = [0] * OPARGS
            if _continues(self.run, self.step, 1, e):
                self.repeat = 2
                self.run_t1, self.run_f1 = p["t"], p["f"]
                return
            if not self.run.has_str and not e.has_str and self.run.argc >= 0 and self.run.argc == e.argc:
                self.cand = e
                return
        self._flush1()
        self.run, self.repeat = e, 1
        self.step = [0] * OPARGS

    def flush(self) -> list[Prim]:
        self._flush1()
        while self.body:
            self._break2()
        self.out.extend(self.win)
        self.win = []
        return self.out


def fold(prims: Iterable[Prim], on: bool = True) -> list[Prim]:
    f = Folder(on)
    for p in prims:
        f.add(p)
    return f.flush()


def expand(items: Iterable[Prim]) -> list[Prim]:
    """The primitives folded items stand for, without the clock (a run's arguments stepped by
    "da"); fold(x) expands to x without its clock."""
    out: list[Prim] = []
    for it in items:
        if "cyc" in it:
            body = expand(jsonout.objs(it["cyc"]))
            for _ in range(jsonout.integer(it["x"])):
                out.extend(dict(p) for p in body)
            continue
        base = {k: v for k, v in it.items() if k not in CLOCK and k not in ("x", "da")}
        for j in range(jsonout.integer(it.get("x", 1))):
            p = dict(base)
            if "da" in it and j:
                p["a"] = [
                    _s32(v + j * jsonout.integer(d)) if isinstance(v, int) else v
                    for v, d in zip(jsonout.items(base["a"]), jsonout.items(it["da"]), strict=False)
                ]
            out.append(p)
    return out


def primitives(items: Iterable[Prim]) -> int:
    """How many primitives folded items stand for."""
    n = 0
    for it in items:
        n += (
            jsonout.integer(it["x"]) * primitives(jsonout.objs(it["cyc"]))
            if "cyc" in it
            else jsonout.integer(it.get("x", 1))
        )
    return n


# ---- the engine's output against this, on the same run traced unfolded ---------------------------


def _bg_items(lines: list[Prim]) -> list[Prim]:
    """A thread's op/cyc lines as the entries of a list."""
    out = []
    for e in lines:
        if e["ev"] == "cyc":
            out.append({"cyc": e["ops"], "x": e["x"], "t": e["t"], "f": e["f"], "t1": e["t1"], "f1": e["f1"]})
        else:
            out.append({k: v for k, v in e.items() if k not in ("ev", "tid", "during")})
    return out


def _unfolded(
    raw: Iterable[Prim],
) -> tuple[dict[int, tuple[str | None, list[Prim], list[Prim]]], list[int], dict[int, list[Prim]], int]:
    """From the unfolded trace: per command seq (name, its list folded here, its list without the
    clock), the command order, per thread its lines folded here, and the thread line count."""
    want_cmd: dict[int, tuple[str | None, list[Prim], list[Prim]]] = {}
    order: list[int] = []
    want_bg: dict[int, list[Prim]] = {}
    folders: dict[int, tuple[object, Folder]] = {}
    n_raw_lines = 0
    for e in raw:
        ev = e.get("ev")
        if ev == "cmd":
            seq, ops, name = jsonout.integer(e["seq"]), jsonout.objs(e["ops"]), e.get("name")
            order.append(seq)
            want_cmd[seq] = (name if isinstance(name, str) else None, fold(ops), [strip_clock(p) for p in ops])
        elif ev == "op":
            n_raw_lines += 1
            tid, d = jsonout.integer(e["tid"]), e["during"]
            cur = folders.get(tid)
            if cur is None or cur[0] != d:
                if cur is not None:
                    want_bg.setdefault(tid, []).extend(cur[1].flush())
                cur = folders[tid] = (d, Folder())
            cur[1].add(_bg_items([e])[0])
    for tid, (_, f) in folders.items():
        want_bg.setdefault(tid, []).extend(f.flush())
    return want_cmd, order, want_bg, n_raw_lines


def check_fold(raw: Iterable[Prim], folded: Iterable[Prim], limit: int = 5) -> Prim:
    """Two traces of one run, the first unfolded (BGI_TRACE_JSONL_FOLD=0): each command's list
    and each thread's lines (in pieces of one "during") folded here must equal what the engine
    wrote. Streams both (one pass each; it holds only the folded result of the first): the counts
    and the first differences."""
    want_cmd, order, want_bg, n_raw_lines = _unfolded(raw)
    bad: list[str] = []
    seen: list[int] = []
    have_bg: dict[int, list[Prim]] = {}
    n_folded_lines = 0
    for e in folded:
        ev = e.get("ev")
        if ev == "cmd":
            seq = jsonout.integer(e["seq"])
            seen.append(seq)
            w = want_cmd.get(seq)
            if w is None:
                bad.append(f"command seq {e['seq']}: not in the unfolded trace")
                continue
            if w[1] != e["ops"]:
                bad.append(f"command seq {e['seq']} ({w[0]}): the folded list differs")
            if expand(jsonout.objs(e["ops"])) != w[2]:
                bad.append(f"command seq {e['seq']} ({w[0]}): the folded list does not expand to the unfolded one")
        elif ev in ("op", "cyc"):
            n_folded_lines += 1
            have_bg.setdefault(jsonout.integer(e["tid"]), []).extend(_bg_items([e]))
    if seen != order:
        bad.append(f"commands: {len(order)} unfolded, {len(seen)} folded, or in another order")
    for tid in sorted(set(want_bg) | set(have_bg)):
        if want_bg.get(tid, []) != have_bg.get(tid, []):
            bad.append(f"thread {tid}: the folded lines differ")
    return {
        "equal": not bad,
        "commands": len(seen),
        "other_thread_lines": {"unfolded": n_raw_lines, "folded": n_folded_lines},
        "differences": list[JsonValue](bad[:limit]),
        "more_differences": max(0, len(bad) - limit),
    }


def read_events(path: str | os.PathLike[str]) -> Iterator[Prim]:
    """A trace file's lines as events, one at a time."""
    with Path(path).open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield cast(Prim, json.loads(line))
