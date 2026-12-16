# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The whole game on the real package (tools/wholegame.py): every session the converter's pass 9 runs (its
minimum-reading sessions from every unit with the covering choosers, `ir.timeline.Covering`, then the remainder's from
the whole-game replay's entry states, `cli.preload._plan`) run by the host runtime and compared with `ir.timeline`'s
run of the same session.

`Recorder` takes pass 9's sessions as it runs them inside `convert`'s middle (`slicekit.expect.middle`): per session
its root unit, the state it is entered with, the answer its chooser gave at each choice or menu in order, whether pass 9
kept it for its plan (its covering sessions all; of the remainder's, those that planned a use no other did) and whether
it is a remainder session. `expected` runs each again on the package's units (the unit-block PRELOADs placed for its
blocks, `slicekit.expect.packaged`) with the planning pacing (the host run's auto mode, T-HOSTRUN's statement) and the
answers recorded (`replaying`; a session whose path at the planning pacing meets other choices than pass 9's - its
paths read the clock - takes the cycling chooser past them, flagged): its steps (unit hash, source offset, op, virtual
start and end) and the host run's plan (test_play.c `hostrun ... plan`: the entry state as `var` operand words, the
answers the timeline took, the frames at most).

`Compare` reads a host run's output (test_play.c `hostrun`) against those steps as it streams: the op traces as
`slicekit.hostrun.compare` pairs them (the VM's own ops stepped over; a difference of names ends the pairing), each
op's start and length difference counted where it is the op's own (its start off by more than the op before it ended
off, or its length off), the captures against capture_bytes, each page's glyphs and name plate against their areas,
the residency stalls (each wait's first frame, and each frame diag counted one in) and clip misses with their sites,
the most blocks the cache's pool held at once (what pass 9's working set bounds, INV-MEM-3), the answers, the
runtime's end, the state at each CHOICE and at the end by digest (the skip check's T-SKIP-EQ, `slicekit.skip`).
`summary` folds the sessions' results into classes with counts and first sites. Units and sites appear by the FNV-1a
64 of their file names only."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from utsusemi.gen import params
from utsusemi.ir.clock import VBLANK_US

from .expect import VM_OPS, hashed

if TYPE_CHECKING:
    from utsusemi.ir.timeline import Chooser

CAPTURE_BYTES = params.RUNTIME_PLAY_PARAMS_CAPTURE_BYTES
VAL_KIND_SHIFT = 28  # spec/bytecode.toml types val: kind (bits 28..31) | payload
FRAMES_SLACK = 60 * 60 * 60  # a planned run's frames beyond its timeline's: an hour of virtual time
FIRST_SITES = 5  # the first sites a class lists


# ---- pass 9's sessions ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Session:
    """One of pass 9's sessions: its root unit, the state it is entered with ((val kind, index), value), the answers its
    chooser gave in order, whether pass 9 kept it, whether it is a remainder session (from a replay entry state)."""

    root: str
    saved: tuple[tuple[tuple[int, int], int], ...]
    taken: tuple[int, ...]
    kept: bool
    remainder: bool


def _fingerprint(name: str, points: Sequence[Any]) -> tuple[object, ...]:
    """A session's points told apart: its root, their count and the first and last (unit, index, start)."""
    if not points:
        return (name, 0)
    a, b = points[0], points[-1]
    return (name, len(points), a.unit, a.index, a.us, b.unit, b.index, b.us)


class Recorder:
    """Pass 9's sessions as `cli.preload._plan` runs them (`module`: `utsusemi.cli.preload`): while active it wraps the
    module's `_session` (each session's root, state and the answers its chooser gave) and `_plan` (which of them the
    plan kept, its sessions being a subsequence of those run, in order); a `_plan` run anew (pass 9's feedback round)
    replaces the sessions of the one before."""

    def __init__(self, module: Any) -> None:
        self.m = module
        self.sessions: list[Session] = []
        self._calls: list[tuple[Session, tuple[object, ...]]] = []

    def __enter__(self) -> Recorder:
        self._session, self._plan = self.m._session, self.m._plan
        self.m._session, self.m._plan = self.session, self.plan
        return self

    def __exit__(self, *exc: object) -> None:
        self.m._session, self.m._plan = self._session, self._plan

    def session(self, units: Any, run: Any, name: str, chooser: Chooser, saved: Any = None) -> Any:
        taken: list[int] = []

        def choose(unit: str, o: Any, offered: list[int]) -> int:
            got = chooser(unit, o, offered)
            taken.append(got)
            return got

        points = self._session(units, run, name, choose, saved)
        state = tuple(sorted(((int(x[0]), int(x[1])), int(v)) for x, v in (saved or {}).items()))
        s = Session(name, state, tuple(taken), False, saved is not None)
        self._calls.append((s, _fingerprint(name, points)))
        return points

    def plan(self, *args: Any, **kw: Any) -> Any:
        self._calls = []
        got = self._plan(*args, **kw)
        kept = [_fingerprint("", pts) for pts in got[1]]
        self.sessions = match(self._calls, kept)
        return got


def match(calls: Sequence[tuple[Session, tuple[object, ...]]], kept: Sequence[tuple[object, ...]]) -> list[Session]:
    """The sessions run, each marked kept where the plan's sessions (`kept`, their fingerprints: a subsequence of the
    runs' in order) take it; every kept one must be found."""
    out: list[Session] = []
    j = 0
    for s, fp in calls:
        hit = j < len(kept) and kept[j][1:] == fp[1:]
        j += hit
        out.append(Session(s.root, s.saved, s.taken, hit, s.remainder))
    if j != len(kept):
        raise RuntimeError(f"pass 9 kept {len(kept)} sessions, {j} of them found among those it ran")
    return out


def unique(sessions: Iterable[Session]) -> list[Session]:
    """The sessions with one of each (root, state, answers), kept if any of its copies was."""
    out: dict[tuple[object, ...], Session] = {}
    for s in sessions:
        key = (s.root, s.saved, s.taken)
        old = out.get(key)
        out[key] = s if old is None else Session(s.root, s.saved, s.taken, old.kept or s.kept, old.remainder)
    return list(out.values())


# ---- the timeline of each session -------------------------------------------------------------------------------


def replaying(taken: Sequence[int]) -> tuple[Chooser, list[int]]:
    """A chooser that gives `taken`'s answers in order while each is offered (past them, or at one not offered, the
    cycling chooser's), and the answers it gave."""
    from utsusemi.ir.clock import cycling

    used: list[int] = []
    other = cycling()

    def choose(unit: str, o: Any, offered: list[int]) -> int:
        k = len(used)
        got = taken[k] if k < len(taken) and taken[k] in offered else other(unit, o, offered)
        used.append(got)
        return got

    return choose, used


def var_word(var: tuple[int, int]) -> int:
    """A variable's `var` operand word (spec/bytecode.toml types var)."""
    return var[0] << VAL_KIND_SHIFT | var[1]


def plan_text(s: Session, answers: Sequence[int], end_us: int) -> str:
    """The host run's plan (test_play.c `hostrun ... plan`): the state, the answers, the frames at most."""
    lines = [f"var {var_word(x)} {v}" for x, v in s.saved]
    lines += [f"answer {a}" for a in answers]
    lines.append(f"frames {end_us // VBLANK_US * 5 // 4 + FRAMES_SLACK}")
    return "\n".join(lines) + "\n"


def step_line(unit: str, src: int | None, op: str, us: int, end: int) -> str:
    return f"{hashed(unit)} {'-' if src is None else src} {op} {us} {end}\n"


def read_steps(path: Path) -> Iterator[tuple[str, int | None, str, int, int]]:
    """A session's steps file (`step_line`): (unit hash, source offset or None, op, start, end)."""
    with path.open(encoding="utf-8") as f:
        for line in f:
            u, src, op, us, end = line.split()
            yield u, None if src == "-" else int(src), op, int(us), int(end)


def expected(
    sessions: Sequence[Session], clock: Any, roots: Mapping[str, int], out: Path, log: Callable[[str], None]
) -> list[dict[str, Any]]:
    """Each session run by `clock` (an `ir.timeline.Timeline` over the package's units at the planning pacing) with its
    state and answers (`replaying`): its steps into `out`/steps/<k>.txt and its plan into `out`/plans/<k>.txt; per
    session a row (its number, root unit's hash and index, kept, remainder, the state's variables, the answers pass 9
    gave and those the timeline took, whether they agree, its steps and ops, its virtual end, the timeline's error)."""
    from utsusemi.ir.timeline import TimelineError

    (out / "steps").mkdir(parents=True, exist_ok=True)
    (out / "plans").mkdir(parents=True, exist_ok=True)
    rows = []
    for k, s in enumerate(sessions):
        choose, used = replaying(s.taken)
        n = ops = end = 0
        error = ""
        with (out / "steps" / f"{k}.txt").open("w", encoding="utf-8") as f:
            try:
                for st in clock.run(s.root, choose, saved=dict(s.saved)):
                    f.write(step_line(st.unit, st.src, st.op, st.us, st.us_end))
                    n += 1
                    ops += st.op not in VM_OPS
                    end = max(end, st.us_end)
            except TimelineError as e:
                error = type(e).__name__ + ": " + str(e)
        (out / "plans" / f"{k}.txt").write_text(plan_text(s, used, end), encoding="utf-8")
        rows.append(
            {
                "k": k,
                "root": hashed(s.root),
                "root_index": roots[s.root],
                "kept": s.kept,
                "remainder": s.remainder,
                "vars": len(s.saved),
                "answers_pass9": len(s.taken),
                "answers": len(used),
                "answers_agree": list(used[: len(s.taken)]) == list(s.taken),
                "steps": n,
                "ops": ops,
                "end_us": end,
                "timeline_error": error,
            }
        )
        log(f"session {k}/{len(sessions)}: {ops} ops, {end // 1_000_000} s{' (error)' if error else ''}")
    return rows


# ---- one host run against its steps ------------------------------------------------------------------------------


@dataclass
class Class:
    """A class of difference: its occurrences, distinct sites, the largest value, the first sites (session, site,
    value)."""

    n: int = 0
    worst: int = 0
    sites: set[str] = field(default_factory=set)
    first: list[tuple[int, str, int]] = field(default_factory=list)

    def add(self, session: int, site: str, value: int) -> None:
        self.n += 1
        self.worst = max(self.worst, abs(value))
        if site not in self.sites and len(self.first) < FIRST_SITES:
            self.first.append((session, site, value))
        self.sites.add(site)

    def doc(self) -> dict[str, Any]:
        return {
            "occurrences": self.n,
            "sites": len(self.sites),
            "worst": self.worst,
            "first": [{"session": k, "site": s, "value": v} for k, s, v in self.first],
        }

    def merge(self, other: dict[str, Any]) -> None:
        """Adds a session's class (`doc` form, its sites listed in `site_list`)."""
        self.n += int(other["occurrences"])
        self.worst = max(self.worst, int(other["worst"]))
        for f in other["first"]:
            if f["site"] not in self.sites and len(self.first) < FIRST_SITES:
                self.first.append((int(f["session"]), str(f["site"]), int(f["value"])))
        self.sites.update(other.get("site_list", ()))


def _site(u: str, src: int | None) -> str:
    return f"{u}:{src:#x}" if src is not None else f"{u}:-"


class Compare:
    """A host run's output lines (`line`) against session `k`'s steps (see the module text); `units` the package's
    unit index -> file name hash."""

    def __init__(self, k: int, steps: Iterator[tuple[str, int | None, str, int, int]], units: Mapping[int, str]):
        self.k, self.steps, self.units = k, steps, units
        self.paired = 0
        self.runtime_ops = 0
        self.divergence: dict[str, Any] | None = None
        self.vm_before: Counter[str] = Counter()  # the timeline's RAND and CLOCK before the op paired next
        self.carry = 0  # the last paired op's end difference
        self.differing = 0
        self.classes: dict[str, Class] = {}
        self.where: dict[tuple[int, int], str] = {}  # the run's (unit, word) -> its op's site
        self.last = "?"
        self.captures: list[tuple[int, str, bool, str]] = []  # bytes, site, ok, error
        self.pages: dict[tuple[int, int], list[int]] = {}
        self.stalls: list[tuple[int, int, str, str]] = []
        self.misses: list[tuple[int, int, str]] = []
        self.counted: list[tuple[int, int, str]] = []
        self.pool = (0, 0)  # the most blocks the pool held at once, of its blocks
        self.need_failed = 0
        self.answer_none = 0
        self.answers: tuple[int, int] | None = None
        self.counters: tuple[int, int] | None = None
        self.end = ""
        self.panic = ""
        self.states: list[str] = []  # each `state` line's digest (T-SKIP-EQ: `slicekit.skip`)
        self.at = (-1, -1)  # the last op's (unit, word), paired or not
        self.done = False  # the steps ran out or the pairing ended

    def _next_step(self) -> tuple[str, int | None, str, int, int] | None:
        for st in self.steps:
            if st[2] not in VM_OPS:
                return st
            if st[2] in ("RAND", "CLOCK"):
                self.vm_before[st[2]] += 1
        return None

    def _op(self, unit: int, word: int, name: str, start: int, end: int) -> None:
        self.runtime_ops += 1
        self.at = (unit, word)
        if self.done:
            return
        w = self._next_step()
        if w is None:
            self.done = True
            self.divergence = {"index": self.paired, "runtime": name, "timeline": "(end)", "site": self.last}
            return
        site = _site(w[0], w[1])
        if w[2] != name:
            self.done = True
            self.divergence = {
                "index": self.paired,
                "runtime": name,
                "timeline": w[2],
                "site": site,
                "rand_before": self.vm_before["RAND"],
                "clock_before": self.vm_before["CLOCK"],
            }
            return
        self.paired += 1
        self.last = site
        self.where[(unit, word)] = site
        ds, de = start - w[3], end - w[4]
        if ds or de:
            self.differing += 1
        if ds != self.carry:
            self.classes.setdefault(f"{name} start", Class()).add(self.k, site, ds - self.carry)
        if de != ds:
            self.classes.setdefault(f"{name} length", Class()).add(self.k, site, de - ds)
        self.carry = de

    def line(self, text: str) -> None:
        x = text.split()
        if not x:
            return
        head = x[0]
        if head == "op" and len(x) == 6:
            name = x[3]
            if name in VM_OPS:
                return
            self._op(int(x[1]), int(x[2]), name, int(x[4]), int(x[5]))
        elif head == "capture" and len(x) == 6:
            self.captures.append((int(x[2]) + int(x[3]) + int(x[4]), self.last, x[1] == "1", x[5]))
        elif head == "page" and len(x) == 9:
            key = (int(x[1]), int(x[2]))
            got = [int(x[5]), int(x[6]), int(x[7]), int(x[8])]
            old = self.pages.get(key, [0, 0, 0, 0])
            self.pages[key] = [max(a, b) for a, b in zip(old, got, strict=True)]
        elif head in ("stall", "miss", "counted", "pool"):
            self._residency(x)
        elif head == "need":
            self.need_failed += 1
        elif head == "answer" and x[1:] == ["none"]:
            self.answer_none += 1
        elif head == "answers" and len(x) == 3:
            self.answers = (int(x[1]), int(x[2]))
        elif head == "counters" and len(x) == 3:
            self.counters = (int(x[1]), int(x[2]))
        elif head == "hostrun:" and len(x) == 2:
            self.end = x[1]
        elif head == "panic":
            self.panic = " ".join(x[1:])
        elif head == "state":
            self.states.append(hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:16])

    def _residency(self, x: list[str]) -> None:
        """A stall's first frame, a frame diag counted a clip miss or a stall in, the pool's peak as it grows."""
        if x[0] == "stall" and len(x) == 5:
            self.stalls.append((int(x[1]), int(x[2]), x[3], x[4]))
        elif x[0] == "miss" and len(x) == 4:
            self.misses.append((int(x[1]), int(x[2]), x[3]))
        elif x[0] == "counted" and len(x) == 4:
            self.counted.append((int(x[1]), int(x[2]), x[3]))
        elif x[0] == "pool" and len(x) == 3:
            self.pool = max(self.pool, (int(x[1]), int(x[2])))

    def _at(self, unit: int, word: int) -> str:
        return self.where.get((unit, word), f"{self.units.get(unit, '?')}:w{word}")

    def result(self, exit_code: int) -> dict[str, Any]:
        """The session's result (see the module text)."""
        if not self.done and self._next_step() is not None:
            self.divergence = {"index": self.paired, "runtime": "(end)", "timeline": "?", "site": self.last}
        stall_classes: dict[str, Class] = {}
        for u, w, op, what in self.stalls:
            stall_classes.setdefault(f"{op} {what}", Class()).add(self.k, self._at(u, w), 1)
        miss_classes: dict[str, Class] = {}
        for u, w, op in self.misses:
            miss_classes.setdefault(op, Class()).add(self.k, self._at(u, w), 1)
        counted_classes: dict[str, Class] = {}
        for u, w, op in self.counted:
            counted_classes.setdefault(op, Class()).add(self.k, self._at(u, w), 1)
        over = [c for c in self.captures if c[0] > CAPTURE_BYTES]
        outside = {k: v for k, v in self.pages.items() if v[0] > 0}
        plates = {k: v for k, v in self.pages.items() if v[2] > 0}

        def classes(cs: Mapping[str, Class]) -> dict[str, Any]:
            return {n: {**c.doc(), "site_list": sorted(c.sites)} for n, c in sorted(cs.items())}

        return {
            "k": self.k,
            "exit": exit_code,
            "end": self.end,
            "panic": self.panic,
            "runtime_ops": self.runtime_ops,
            "paired": self.paired,
            "equal": self.divergence is None and not self.classes and self.end == "US_OK",
            "divergence": self.divergence,
            "last_site": self.last,
            "last_op": self._at(*self.at) if self.at[0] >= 0 else "-",
            "states": self.states,
            "ops_differing": self.differing,
            "time": classes(self.classes),
            "captures": {
                "taken": len(self.captures),
                "refused": dict(Counter(e for _, _, ok, e in self.captures if not ok)),
                "largest": max((c[0] for c in self.captures), default=0),
                "largest_site": max(self.captures, default=(0, "-", True, ""))[1],
                "over": len(over),
                "over_sites": sorted({c[1] for c in over})[:FIRST_SITES],
            },
            "pages": {
                "pages": len(self.pages),
                "outside": len(outside),
                "outside_px": max((v[1] for v in outside.values()), default=0),
                "outside_list": [f"{self.units.get(u, '?')}:{p}" for u, p in sorted(outside)],
                "plates_outside": len(plates),
                "plate_px": max((v[3] for v in plates.values()), default=0),
                "plate_list": [f"{self.units.get(u, '?')}:{p}" for u, p in sorted(plates)],
            },
            "stalls": classes(stall_classes),
            "clip_misses": classes(miss_classes),
            "counted_stalls": classes(counted_classes),
            "pool_peak": list(self.pool),
            "counters": list(self.counters) if self.counters else None,
            "need_failed": self.need_failed,
            "answer_none": self.answer_none,
            "answers": list(self.answers) if self.answers else None,
        }


# ---- the sessions' results folded --------------------------------------------------------------------------------


def summary(rows: Sequence[Mapping[str, Any]], sessions: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    """The results of every session run (`rows`, `Compare.result`s; `sessions`: `expected`'s rows by number) folded:
    the sessions equal, those whose traces diverge by class (timeline op -> runtime op) and their first sites, the
    runtime's ends other than US_OK and its panics, each class of own time difference, of stall and of clip miss over
    every session (occurrences, distinct sites, the largest, the first sites), the captures, the pages, the pool's peak
    (the session that held most)."""
    diverge: dict[str, Class] = {}
    ends: dict[str, Class] = {}
    time: dict[str, Class] = {}
    stalls: dict[str, Class] = {}
    misses: dict[str, Class] = {}
    counted: dict[str, Class] = {}
    taken = over = largest = outside_px = plate_px = 0
    pool = {"blocks": 0, "of": 0, "session": -1}
    largest_site = "-"
    over_sites: set[str] = set()
    outside: set[str] = set()
    plates: set[str] = set()
    for r in rows:
        k = int(r["k"])
        d = r["divergence"]
        if d is not None:
            key = f"{d['timeline']} -> {d['runtime']}"
            if d.get("rand_before"):
                key += " (after RAND)"
            diverge.setdefault(key, Class()).add(k, str(d["site"]), int(d["index"]))
        if r["end"] != "US_OK" or r["panic"]:
            ends.setdefault(f"{r['end'] or '(none)'} {r['panic']}".strip(), Class()).add(k, str(r["last_site"]), 0)
        for target, got in (
            (time, r["time"]),
            (stalls, r["stalls"]),
            (misses, r["clip_misses"]),
            (counted, r["counted_stalls"]),
        ):
            for name, c in got.items():
                target.setdefault(name, Class()).merge(c)
        peak = r["pool_peak"]
        if int(peak[0]) > pool["blocks"]:
            pool = {"blocks": int(peak[0]), "of": int(peak[1]), "session": k}
        c = r["captures"]
        taken += int(c["taken"])
        over += int(c["over"])
        over_sites.update(c["over_sites"])
        if int(c["largest"]) > largest:
            largest, largest_site = int(c["largest"]), str(c["largest_site"])
        p = r["pages"]
        outside.update(p["outside_list"])
        plates.update(p["plate_list"])
        outside_px = max(outside_px, int(p["outside_px"]))
        plate_px = max(plate_px, int(p["plate_px"]))

    def docs(cs: Mapping[str, Class]) -> dict[str, Any]:
        return {n: c.doc() for n, c in sorted(cs.items(), key=lambda kv: -kv[1].n)}

    return {
        "sessions": len(sessions),
        "run": len(rows),
        "equal": sum(1 for r in rows if r["equal"]),
        "timeline_errors": sum(1 for s in sessions.values() if s.get("timeline_error")),
        "ops_paired": sum(int(r["paired"]) for r in rows),
        "ops_differing": sum(int(r["ops_differing"]) for r in rows),
        "divergences": docs(diverge),
        "ends": docs(ends),
        "time": docs(time),
        "stalls": docs(stalls),
        "clip_misses": docs(misses),
        "counted_stalls": docs(counted),
        "captures": {
            "capture_bytes": CAPTURE_BYTES,
            "taken": taken,
            "largest": largest,
            "largest_site": largest_site,
            "over": over,
            "over_sites": sorted(over_sites)[:FIRST_SITES],
        },
        "pages": {
            "outside": len(outside),
            "outside_first": sorted(outside)[:FIRST_SITES],
            "outside_px": outside_px,
            "plates_outside": len(plates),
            "plates_first": sorted(plates)[:FIRST_SITES],
            "plate_px": plate_px,
        },
        "pool_peak": pool,
        "answer_none": sum(int(r["answer_none"]) for r in rows),
        "need_failed": sum(int(r["need_failed"]) for r in rows),
    }
