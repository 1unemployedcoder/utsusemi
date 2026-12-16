# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the reference player's background lines (`sides.BACKGROUND`), read as outputs; the game's motion
# manager as the census decompiles it (e8937c67f29cb361, game behaviour, not GPL code).
"""The reference's motion-manager ticks, a trace input of T-TRACE's oracle (`docs/design/testing.md` T-TRACE, ruling
W3-R45).

The game's motion manager is a thread of its own that ticks every shake on a global grid of its clock: due every
`procedures.SHAKE_TICK_MS` from its start (census e8937c67f29cb361:18-19), each of its passes applies
every tick due since its previous pass (:20-28), to each shake record it holds then (:84-140), the record a shake
command made in the same pass included: a shake's first pass applies the ticks due since the manager's previous pass,
which may be due before the command ran. Each tick offsets the record's object (`OFFSETS`, one call per tick), and a
pass that offset something presents (:226-228). The background lines log those calls: their count per pass and the
pass times give the grid's phase (one value mod the tick on the reference's clock: the manager starts with the boot)
and each shake's first tick (the c-th grid point back from the first pass after its command that offsets, c the calls
of a record running through that pass). The phase is read from every pass of a running record whose previous and
next passes are the same record's (no shake command from the one to the other, within a frame of it each, outside the
engine's quake, whose own step timer runs the clock while the script waits in it, analysis note A-9 section 3.2):
exactly one phase must explain every such pass's count.

A shake's ticks, from its first through the last pass of the records its command started (a record that keeps
offsetting its object from pass to pass, no gap beyond a frame), each with the pass that applied it, are the oracle's
input (`traceinputs.shake_ticks`: on the adjusted clock with the shift in force at that pass, where the session must
apply it): the session counts its own shake's end from them as the runtime counts it from its grid (script.md
section 5)."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise

from ..common import ConverterError, JsonObject, jsonout
from .profiles.subahibi import procedures
from .refclock import GRID

MANAGER = "e8937c67f29cb361"  # the motion manager's program, by the hash of its file name (ruling LR-77)
# a shake tick's offset of its record's object (e8937c67f29cb361:125, :130, :134-137)
OFFSETS = frozenset({"gfx0.obj_set_offset", "gfx1.obj_set_fixed_offset"})
PRESENT = "gfx0.present"
# the manager's camera move (e8937c67f29cb361:182-217) offsets objects once per pass, not per tick: not modelled here
CAMERA = frozenset({"gfx0.obj_set_offset2", "gfx1.obj_set_fixed_offset2", "gfx1.obj_get_param"})
TICK = procedures.SHAKE_TICK_MS
SHAKES = frozenset({0x230, 0x232, 0x236, 0x238})  # the shake commands (each makes a record per shaken object)
QUAKES = frozenset({0x3F0, 0x3F1})  # the engine's quake: its step timer runs the clock (A-9 section 3.2)
RUN_GAP_MS = math.ceil(GRID) + 1  # a record offsets its object in every pass (at least one tick per frame)

Key = tuple[str, int, int]  # a shake command: its file (lower case), source offset and start (ms)


class TickGridError(ConverterError):
    """Background lines the motion manager's grid does not explain: no phase or several, or its camera move."""


@dataclass(frozen=True)
class Pass:
    """One pass of the motion manager that offset something: its time (ms) and per object the offsets (ticks) it
    applied."""

    time: int
    offsets: tuple[tuple[int, int], ...]


def _calls(o: JsonObject) -> list[JsonObject]:
    """A logged call's or folded cycle's calls in order, each repeated as its fold (`x`) says."""
    one = [c for x in jsonout.objs(o.get("ops", [])) for c in _calls(x)] if "n" not in o else [o]
    return one * jsonout.integer(o.get("x", 1))


def _next_boundary(t: int) -> int:
    """The reference's clock at its first boundary after `t` (a pass that presented ends there, `refclock`)."""
    return math.ceil((math.floor(t / GRID) + 1) * GRID)


def passes(lines: Iterable[JsonObject], label: str) -> list[Pass]:
    """The manager's passes that offset something, from its background lines (each with its time, `t` to `t1` over a
    fold): a pass ends at its present; a fold's passes after its first are at the next boundaries, its last at `t1`
    (where those boundaries do not fit before `t1`, the passes between are not timed and left out)."""
    out: list[list[object]] = []  # [time | None, Counter of offsets per object, presented]
    for e in lines:
        calls = _calls(e)
        if any(jsonout.text(o["n"]) in CAMERA for o in calls):
            raise TickGridError(f"the trace {label}: the motion manager's camera moved (its offsets are not ticks)")
        t, t1 = jsonout.integer(e["t"]), jsonout.integer(e.get("t1", e["t"]))
        n = sum(1 for o in calls[:-1] if jsonout.text(o["n"]) == PRESENT)  # the passes after the line's first
        times: list[int | None] = [t]
        for _ in range(n - 1):
            times.append(_next_boundary(times[-1] or t))
        if n > 1 and (times[-1] or t) >= t1:
            times[1:] = [None] * (n - 1)
        times.append(t1)
        if not out or out[-1][0] != t or out[-1][2]:
            out.append([t, Counter[int](), False])
        k = 0
        for o in calls:
            if out[-1][2]:
                k += 1
                out.append([times[k] if k < n else t1, Counter[int](), False])
            name = jsonout.text(o["n"])
            if name in OFFSETS:
                count = out[-1][1]
                assert isinstance(count, Counter)
                count[jsonout.integer(jsonout.items(o["a"])[0])] += 1
            out[-1][2] = name == PRESENT
        if out[-1][0] != t1 and any(jsonout.text(o["n"]) in OFFSETS for o in calls):
            raise TickGridError(f"the trace {label}: a fold of the motion manager's offsets ends off its last pass")
    done = []
    for time, count, _ in out:
        assert isinstance(count, Counter)
        if isinstance(time, int) and count:
            done.append(Pass(time, tuple(sorted(count.items()))))
    return done


def _due(a: int, b: int, phase: int) -> int:
    """The grid points of `phase` in (a, b] (ms)."""
    return (b - phase) // TICK - (a - phase) // TICK


def runs(ps: Sequence[Pass]) -> dict[int, list[tuple[int, int]]]:
    """Per object, its passes in order: (time, offsets)."""
    out: dict[int, list[tuple[int, int]]] = {}
    for p in ps:
        for obj, n in p.offsets:
            out.setdefault(obj, []).append((p.time, n))
    return out


def phase(ps: Sequence[Pass], starts: Sequence[int], quakes: Sequence[tuple[int, int]], label: str) -> int | None:
    """The grid's phase (ms mod the tick on the reference's clock) every pass of a running record explains (see the
    module text); None when no pass qualifies (no shake ran long enough)."""
    fits: Counter[int] = Counter()
    n = 0
    for seq in runs(ps).values():
        for (ta, _), (tb, count), (tn, _) in zip(seq, seq[1:], seq[2:], strict=False):
            if tb - ta > RUN_GAP_MS or tn - tb > RUN_GAP_MS or any(ta < s <= tn for s in starts):
                continue
            if any(a <= tb and ta <= b for a, b in quakes):
                continue
            n += 1
            fits.update(p for p in range(TICK) if _due(ta, tb, p) == count)
    if not n:
        return None
    good = [p for p in range(TICK) if fits[p] == n]
    if len(good) != 1:
        raise TickGridError(f"the trace {label}: {len(good)} phases of the motion manager's grid explain its passes")
    return good[0]


def shake_ticks(ps: Sequence[Pass], grid_phase: int, t0: int) -> tuple[tuple[int, int], ...]:
    """The ticks of the shake records a command starting at `t0` made, each with the pass that applied it (ms): from
    its first, the c-th grid point back from the first pass at or after `t0` that offsets (c the most offsets an object
    took in it: a record running through it), through the last pass of the records that started there (of every object
    offset there when none started: a record replaced), each running on while its object is offset from pass to pass;
    () without such a pass within a frame of `t0` (the command made no record)."""
    times = [p.time for p in ps]
    k = bisect_left(times, t0)
    if k == len(ps) or ps[k].time - t0 > RUN_GAP_MS:
        return ()
    first = ps[k]
    c = max(n for _, n in first.offsets)
    begin = first.time - (first.time - grid_phase) % TICK - TICK * (c - 1)
    before = {obj for p in ps[:k] if p.time >= t0 - RUN_GAP_MS for obj, _ in p.offsets}
    objs = [obj for obj, _ in first.offsets if obj not in before] or [obj for obj, _ in first.offsets]
    end = first.time
    per = runs(ps[k:])
    for obj in objs:
        seq = per[obj]
        j = 0
        while j + 1 < len(seq) and seq[j + 1][0] - seq[j][0] <= RUN_GAP_MS:
            j += 1
        end = max(end, seq[j][0])
    return tuple((d, times[bisect_left(times, d)]) for d in range(begin, end - (end - grid_phase) % TICK + 1, TICK))


def by_line(
    lines: Sequence[JsonObject], driven: Sequence[int], manager: Sequence[JsonObject], label: str
) -> dict[int, tuple[tuple[Key, int, int], ...]]:
    """Per command line the driver ran (`driven`: indices into `lines`), the ticks of the trace's shakes the manager
    applied from its start up to the next one's (the last: up to its end), each with its shake command's key and the
    pass that applied it (ms)."""
    if not manager:
        return {}
    ps = passes(manager, label)
    cmds = [(jsonout.integer(lines[k]["t0"]), int(jsonout.text(lines[k]["token"]), 16), k) for k in driven]
    starts = [t for t, token, _ in cmds if token in SHAKES]
    quakes = [(t, jsonout.integer(lines[k]["t1"])) for t, token, k in cmds if token in QUAKES]
    got = phase(ps, starts, quakes, label) if starts else None
    if got is None:
        return {}
    ticks: list[tuple[int, int, Key]] = []  # (the pass that applied it, the tick, its shake)
    for t, token, k in cmds:
        if token in SHAKES:
            key = (jsonout.text(lines[k]["file"]).lower(), int(jsonout.text(lines[k]["off"]), 16), t)
            ticks += [(at, d, key) for d, at in shake_ticks(ps, got, t)]
    ticks.sort()
    at = [x[0] for x in ticks]
    bounds = [t for t, _, _ in cmds] + [jsonout.integer(lines[driven[-1]]["t1"]) + 1]
    out: dict[int, tuple[tuple[Key, int, int], ...]] = {}
    for (_, _, k), (a, b) in zip(cmds, pairwise(bounds), strict=True):
        mine = tuple((key, d, x) for x, d, key in ticks[bisect_left(at, a) : bisect_left(at, b)])
        if mine:
            out[k] = mine
    return out
