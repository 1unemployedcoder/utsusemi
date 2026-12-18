# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the reference player's traces (`utsusemi trace`, `utsusemi playthrough`), read as outputs.
"""The reference's traces as the timeline reads them (`docs/design/testing.md` T-TRACE, script.md sections 6-7):
which traces ran in auto mode and which in skip mode, the auto delay per byte the auto traces show, and the skip
pacing of the skip traces (messages per frame, R-29).

A trace's events are the commands the scenario driver ran, each with its file, source offset, start and end time
(ms of the virtual clock) and frame, its arguments and the engine primitives its handler called; a message's
handler sets the auto advance (`text_set_auto_advance`, ms) and the start delay (`text_set_start_delay`, the line
voice's remaining ms). A trace may have its side files beside it (`sides`: `background.jsonl`, the other threads'
calls of a re-run of it, rulings W3-R25, W3-R26, and `returns.jsonl`, the motion record threads' primitive returns from
the re-run's instruction trace, ruling W3-R37), each stating the digest of the commands of the run it comes from,
which must be the trace's: a replaced standard trace needs them made anew by `utsusemi retrace`, else the digest
check fails naming that command (ruling W3-R38). T-TRACE
compares the timeline with the reference's clock adjusted by the carried shift (`Shift`, ruling W3-R26 D): the
reference's machinery the runtime does not have (loads, primitives running past their time, hand-off phases, silent
passes) is taken out in ms and carried to the next wait that ends at a boundary."""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from ..common import ConverterError, JsonObject, as_json, jsonout
from ..gen import tests as gt
from . import refclock, sides, tickgrid
from .evidence import trace_pace
from .profiles.subahibi import procedures

MSG = 0x140
SPEED = frozenset(
    {0x125, 0x145}
)  # the scene's typing-speed override (arg 1: on), the typing then takes the game's time
# the primitives that load a sound (a voice, a sound effect) or a picture (a bitmap, a frame sequence) from the archive
LOADS = frozenset({"snd.se_load_ex", "gfx0.bmp_load", "gfx2.seq_load"})
AUTO_ADVANCE = "text_set_auto_advance"
# the engine primitives that block until their own time and run past it in the reference (rulings W3-R20, W3-R22,
# W3-R23): the wait takes its end step at the first pass at or after its start plus its time and returns a pass later,
# at the next boundary where that pass presents, so it runs a pass past its end step plus its start's phase in its
# frame, from none to two frames (the auto traces' tweens and layer fades: T-TRACE's facts, `overrun_frames`, ruling
# W3-R55 m5); per command whose procedure stages its timed change as its own motion record and, with its wait
# argument, loops on that record until the motion manager's worker, blocked in the engine's tween, clears it (the
# filters', census 84ee5e219b1e0fa0:509-515 through :1152-1177 and the loop :1117-1123, :1135-1150; the
# background's pan and zoom, e015f21ba7b8b23e:246-253, :281-283 through :720-746 and the loop :685-690,
# :703-715; ruling W3-R61: the siblings of the two filters the rule first covered), the primitive it calls last before
# that record and the index of the command's time argument; and, in every command, the primitives a game procedure
# waits in (the transition tween, the layer fade, the timed wait, the snapshot's parameter set), with the index of the
# primitive's own time argument (None: it has none, its time is zero; a negative time is a frame yield, not a timed
# wait)
OVERRUN = {
    0x380: ("filter_show", 6),
    **dict.fromkeys((0x390, 0x391, 0x392, 0x393, 0x394), ("filter_show", 0)),
    0x248: ("bg_show", 9),
    0x24C: ("bgl_set_xform_delta", 8),
}
WAITING_PRIMS: dict[str, int | None] = {
    "obj_tween_full": 7,
    "obj_fade_ex": 2,
    "wait_time_key": 0,
    "obj_set_param": None,
}
# The engine's transition tween and layer fade (and the filter, `OVERRUN`) present their end state and return on that
# boundary whatever their time, a constant of the primitive (every such call without time in the traces crosses one
# boundary and returns on it, ruling W3-R33; the layer fade and the filter alike, ruling W3-R34): a call whose time
# ends before the first boundary after its start has that present as the script's own wait, which the runtime holds;
# only a return past it is overrun (`present_end`); which of the two ends the script's own wait is decided on the clean
# clock (`_past`, ruling W3-R60).
PRESENTS_END = ("obj_tween_full", "obj_fade_ex")
# The hand-offs to the PC icon panel's thread (the hand-off-phase adaptation, ruling W3-R23): the script yields until
# that thread, which runs once per frame, takes its request (census b566d4fa0f3a2c1c:226-245, sub_0790 and
# sub_07e6; the thread's loop, e3dd504bb9e48c4b:49-75); whether it sees it one frame or two later is
# that thread's order in the frame. The procedure's own count is one frame each; the frames beyond it are taken out.
# A hand-off is found by the primitives around it: the mode commands are nothing else (7984b8d75d0e287d:267-304); a
# window hide hands its change over just before it opens its input layer (a99abe5292620a89:625-626), a show just after
# it closes it (:598-600); a style change hands its layout over before it reads the cursor (:717, :727).
HANDOFF_COMMANDS = frozenset({0x120, 0x122, 0x123})
HANDOFF_LAYER = 112  # the input layer the window's hide opens and its show closes
STYLE = 0x158
# The hand-offs to the game's own threads the runtime holds as hand-off yields (script.md section 5, ruling W3-R25):
# per command, the primitive whose span is the yield (the music stop's post to its monitor, procedures
# MUSIC_STOP_HANDOFF; the animation start's switch to the animation manager, ANIMATION_START). Where the
# reference's pass presented nothing it cost the 2 ms of a silent pass, which the runtime's yield does not take.
SILENT_HANDOFFS = {0x185: "thread_post_n", 0x195: "thread_post_n", 0x19D: "thread_post_n", 0x302: "switch_thread"}
# A choice (0x168) first yields a pass of the threads before it takes the snapshot for its save (census
# 8841e50a96ff1b7a:426, :35: the span of the call before `snapshot` reaches it) and its engine encodes the
# save in another (`dcfs_encode_async`, :37, :767-775): the runtime's open yields, hand-off yields (ruling W3-R57).
CHOICE, SNAPSHOT, ENCODE = 0x168, "snapshot", "dcfs_encode_async"
# The animation start then waits for the manager's reply (sub_311b's receive loop, census
# 76c05c2cc51479f7:755-768): with messages ahead of it in the manager's queue (a transition's frees,
# ruling W3-R34) the loop runs the threads' passes until the manager takes the start, and where the command presented
# nothing but its own presents (`Event.silent`) every one of those passes was silent, whatever boundaries they
# crossed: the runtime's hand-off yields take no time there (ruling W3-R36), so the span is the silent pass's.
SILENT_RECEIVES = {0x302: "thread_recv"}
# A sprite set-up's first post to the animation manager is its slot's free (sub_2fa8, census
# 76c05c2cc51479f7:104, :714-740), and every transition first sweeps the slots' animations free (the
# transition procedure every 0x28x handler calls, sub_0dc7, 20248512667d12f9:532-592, posts each slot's
# free and yields until the manager has freed it, sub_51af -> sub_5072(-1), :253, :1369-1395): a hand-off the runtime's
# `free` and `frees` yield (ruling W3-R34). The post and the procedure's yield loop after it reach to its next call
# (`free_span`); where those passes presented nothing they are the silent pass's (rulings W3-R37, W3-R43).
FREE_POSTS = frozenset({0x300, 0x280, 0x281, 0x284, 0x288, 0x289, 0x28A, 0x290})
START_DELAY = "text_set_start_delay"


class TraceCheckError(ConverterError):
    """A trace the timeline cannot read, or traces that disagree on a constant they should share."""


@dataclass(frozen=True)
class Event:
    """One command of a trace: file (lower case), source offset, token, start and end (ms, frames), its integer
    arguments (None where an argument is a string), the byte count of a string first argument (CP932) and the
    integer arguments of the primitives it called, by primitive name (the last call of each)."""

    file: str
    off: int
    token: int
    t0: int
    t1: int
    f0: int
    f1: int
    args: tuple[int | None, ...]
    text_bytes: int | None
    prims: tuple[tuple[str, tuple[int, ...]], ...]
    prim_ms: tuple[tuple[int, int], ...] = ()  # per primitive: its start and end (its own end, else the next's start)
    typed: int | None = None  # the glyphs of the string its typing call types, when the trace gives the string
    # the spans of its batch's controllers' picture loads it waited through (`background`)
    side_loads: tuple[tuple[int, int], ...] = ()
    # its batch's controllers' changes it waited through: each path primitive's start, return, own time and its
    # controller's receipt, where the batch applied (ms; ruling W3-R41)
    side_paths: tuple[tuple[int, int, int, int], ...] = ()
    # a waiting removal's record fade it waited through: its tween's start, own time and its thread's next call (ms)
    side_fade: tuple[tuple[int, int, int], ...] = ()
    # a waiting sprite command's own motion record: its primitive's start, own time and return (ms; `RETURNS`)
    side_record: tuple[tuple[int, int, int], ...] = ()
    # the reference clock's jumps to a boundary in force over the times it refers to (`refclock.Clock.window`)
    rounds: tuple[tuple[int, Fraction], ...] = ()
    # the reference's rain redraws from its start up to the next command's (ms; `rain_redraws`, ruling W3-R40)
    rain: tuple[int, ...] = ()
    # the game's own reads of the skip key in it (`SKIP_READ`: time, return; 0 normal play), in order (ruling W3-R40)
    skip_reads: tuple[tuple[int, int], ...] = ()
    # the reference's motion-manager ticks its passes from its start up to the next command's applied, each with its
    # shake command's key (file, offset, start), the tick and the pass (ms; `tickgrid.by_line`, ruling W3-R45)
    ticks: tuple[tuple[tickgrid.Key, int, int], ...] = ()
    # the other threads' object waits with a time started from its start up to the next command's: their start, own
    # time (ms), whether a bust-shot controller waits in it and the reference's own end of it (ms: its end step, or
    # where its worker was stopped; `sides.WAIT_PRIMS`, `sides.ended`, analysis note A-16, ruling W3-R59)
    waits: tuple[tuple[int, int, bool, int], ...] = ()
    # the passes the reference ran during it (`sides.PASS_CALL`; None: not in the background lines)
    passes: int | None = None
    # per primitive: its integer return where the trace logs one (a sound play's: the length the engine returned, ms)
    rets: tuple[int | None, ...] = ()
    # the other threads' present calls from its start up to the next command's (ms; the background lines: the game's
    # own threads asking for a present, a removal's delete, the background movie's frames; ruling W3-R57)
    presents: tuple[int, ...] = ()
    # the background movie manager's frame decodes and presents from its start up to the next command's (ms, whether
    # a decode; `sides.Background.movie`, ruling W3-R59)
    movie: tuple[tuple[int, bool], ...] = ()
    # the passes the reference's host ran while the script was in it and the other threads' present requests in them,
    # as the trace's own line counts the background calls during it (`host_counts`; the host-pass tie, ruling W3-R65)
    host: tuple[int, int] = (0, 0)

    def instant(self, ms: int) -> Fraction:
        """The instant a logged time of the command stands for (`refclock`, ruling W3-R39)."""
        return refclock.instant(self.rounds, ms)

    def jumped(self, ms: int) -> bool:
        """Whether the reference's clock jumped to the logged time `ms` of the command: a pass that presented ended
        there, at a boundary (`refclock`; a time a run of silent passes reaches is not one, whatever its value)."""
        return any(at == ms for at, _ in self.rounds)

    def prim(self, name: str) -> tuple[int, ...] | None:
        for n, a in self.prims:
            if n.endswith(name):
                return a
        return None

    def ret(self, k: int) -> int | None:
        """The integer return of primitive `k` (None: none logged)."""
        return self.rets[k] if k < len(self.rets) else None

    def prim_span(self, name: str) -> tuple[int, int] | None:
        """The start and end (ms) of the first primitive named `name`."""
        for (n, _), span in zip(self.prims, self.prim_ms, strict=True):
            if n.endswith(name):
                return span
        return None

    @property
    def silent(self) -> bool:
        """Whether the reference presented nothing in the command but its own presents (its present counter moved
        by its own `present` calls): the other passes of the threads it waited through were silent."""
        return self.f1 - self.f0 == sum(1 for n, _ in self.prims if n.endswith(".present"))

    def silent_pass(self, name: str, start: int, end: int, free: bool) -> bool:
        """Whether a primitive's span (ms) is a hand-off's pass that presented nothing: a set-up's free post or a
        choice's open pass (`free`, `handoff_passes`) or a `SILENT_HANDOFFS` hand-off that crossed no boundary, or a
        `SILENT_RECEIVES` receive where the command presented nothing but its own presents (`silent`)."""
        short = name.rsplit(".", 1)[-1]
        if (free or SILENT_HANDOFFS.get(self.token) == short) and _silent(start, end):
            return True
        return SILENT_RECEIVES.get(self.token) == short and end > start and self.silent

    def handoff_passes(self) -> frozenset[int]:
        """The indices of the primitives whose spans are a choice's open passes (`CHOICE`): the call before its snapshot
        and its save's encode."""
        if self.token != CHOICE:
            return frozenset()
        names = [n.rsplit(".", 1)[-1] for n, _ in self.prims]
        out = {k for k, n in enumerate(names) if n == ENCODE}
        return frozenset(out | {k - 1 for k, n in enumerate(names) if n == SNAPSHOT and k > 0})

    def free_span(self, k: int) -> int:
        """Where the free post at primitive `k` and the yield loop after it end: at the procedure's next call, or the
        command's end (`FREE_POSTS`)."""
        return self.prim_ms[k + 1][0] if k + 1 < len(self.prim_ms) else self.t1

    @property
    def load_ms(self) -> int:
        """The time the handler spent loading sounds and pictures and waiting for its batch's controllers' picture
        loads (the reference's load latency, rulings W3-R15 (2), W3-R16, W3-R25)."""
        side = sum(b - a for a, b in self.side_loads)
        return side + sum(b - a for (n, _), (a, b) in zip(self.prims, self.prim_ms, strict=True) if n in LOADS)

    @property
    def load_tail(self) -> tuple[int, bool] | None:
        """Where the command's own load ends when it runs to the command's end (the next command starts as it ends,
        a pass later than the one the script began it in; the load-latency adaptation takes it out of the clock) and
        whether that first pass presented: the command ran one pass, which presented, or presented in every pass
        (`passes`); None without such a load."""
        loads = [(a, b) for (n, _), (a, b) in zip(self.prims, self.prim_ms, strict=True) if n in LOADS]
        if not loads or loads[-1][1] != self.t1 or loads[-1][1] <= loads[-1][0]:
            return None
        p, presents = self.passes, self.f1 - self.f0
        return self.t1, p is not None and ((p == 1 and presents > 0) or (p >= 2 and presents >= p))

    def overrun(self, skip: bool = False) -> tuple[int, int, int] | None:
        """The reference's effect primitive and the command's time (`OVERRUN`; in a skip trace no time, which the
        procedure's duration filter gives in skip mode, census b566d4fa0f3a2c1c:204-211): the primitive's
        start, that time and its end (ms); what it ran past `present_end` is the primitive-overrun adaptation's
        (rulings W3-R20, W3-R34)."""
        prim, k = OVERRUN.get(self.token, ("", -1))
        span = self.prim_span(prim) if prim else None
        t = 0 if skip else self.args[k] if 0 <= k < len(self.args) else None
        if span is None or not isinstance(t, int):
            return None
        return span[0], max(t, 0), span[1]

    def costs(self, skip: bool = False) -> tuple[Cost, ...]:
        """The reference's machinery in the command, which the runtime does not have, each a `Cost` (rulings W3-R15
        (2), W3-R20, W3-R22, W3-R23, W3-R25, W3-R26 D, W3-R30): its own sound and picture loads and its batch's
        controllers' picture loads it waited through (`load_ms`), the time its engine primitives ran past their own
        (each `WAITING_PRIMS` call's from its start plus its own time argument to its end, the filter's and a
        `PRESENTS_END` call's past the script's own wait in it, its end state's present or its time, decided on the
        clean clock, `_past`, rulings W3-R33, W3-R34, W3-R60, a waiting removal's record thread's run past its tween's
        natural pass, `side_fade`, ruling W3-R36; a waiting sprite command's own record's return, `side_record`, and its
        batch's controllers' path primitives' last return past their last change end, `side_paths`, are the shift's,
        rulings W3-R37, W3-R41), the frames beyond the first its hand-offs to the icon panel's thread took
        (`HANDOFF_*`), and the silent pass a hand-off to one of the game's threads took where the runtime's hand-off
        yield takes no time (`SILENT_HANDOFFS`, `SILENT_RECEIVES`, `FREE_POSTS`, a choice's open passes,
        `handoff_passes`)."""
        at = self.instant  # every time the costs take into the clean clock is an instant (ruling W3-R39)
        out = [Cost(Fraction(b), at(b) - at(a), "load-latency", (a, b), False) for a, b in self.side_loads]
        if (over := self.overrun(skip)) is not None:
            out += _past(self, *over)
        out += _fade_overrun(self, self.side_fade)
        if self.token in HANDOFF_COMMANDS:
            out.append(Cost(Fraction(self.t1), _beyond(crossed(self.t0, self.t1) - 1), "hand-off-phase"))
        before, posted = self.t0, False  # the previous primitive's start (the command's before the first); a post seen
        passes = self.handoff_passes()
        for k, ((name, a), (start, own)) in enumerate(zip(self.prims, self.prim_ms, strict=True)):
            t = own_time(name, a)
            free = self.token in FREE_POSTS and name.endswith("thread_post_n") and a[1:2] == (2,) and not posted
            posted = posted or name.endswith("thread_post_n")
            end = self.free_span(k) if free else own
            if name in LOADS:
                out.append(Cost(Fraction(end), at(end) - at(start), "load-latency", (start, end)))
            elif t is not None and t >= 0 and name.endswith(PRESENTS_END):
                out += _past(self, start, t, end)  # its end state's present, or its time: the script's wait
            elif t is not None and 0 <= t <= end - start:
                out.append(Cost(Fraction(end), at(end) - at(start) - t, "primitive-overrun", (start, end)))
            elif self.silent_pass(name, start, end, free or k in passes):
                out.append(Cost(Fraction(end), at(end) - at(start), "silent-pass", (start, end)))
            if name.endswith("input_layer_push") and a[:1] == (HANDOFF_LAYER,):  # a hide's, before it
                out.append(Cost(Fraction(start), _beyond(crossed(before, start) - 1), "hand-off-phase"))
            elif name.endswith("input_layer_pop") and a[:1] == (HANDOFF_LAYER,):  # a show's, after it
                out.append(Cost(Fraction(end), _beyond(crossed(start, end) - 1), "hand-off-phase"))
            elif self.token == STYLE and name.endswith("window_get_cursor"):  # the style's layout, before it
                out.append(Cost(Fraction(start), _beyond(crossed(before, start) - 1), "hand-off-phase"))
            before = start
        return tuple(c for c in out if c.ms > 0 or c.span is not None)  # a timed span is the script's even at 0 ms


@dataclass(frozen=True)
class Cost:
    """A piece of the reference's machinery the runtime does not have (ruling W3-R26 D): where it is complete (ms of
    the reference's clock), its ms, the adaptation that accounts for it, the script's span it fills (None: it fills
    none, its time is added to a wait) and whether that span is the script's own (a controller's load is another
    thread's: the script's boundary waits meanwhile still count)."""

    at: Fraction
    ms: Fraction
    adaptation: str
    span: tuple[int, int] | None = None
    own: bool = True
    # a call that presents its end state (`PRESENTS_END`, the filter): its start and own time; the shift decides on the
    # clean clock where the script's own wait in it ends (`traceclock.Shift`, rulings W3-R33, W3-R34, W3-R60)
    clean: tuple[int, int] | None = None


def _past(e: Event, start: int, t: int, end: int) -> list[Cost]:
    """The run past its own wait of a primitive of `e` that presents its end state (`PRESENTS_END`, the filter), called
    at `start` for `t` ms and returned at `end`, as a primitive-overrun `Cost` over the whole call (none when it
    returned before its time, or at its end state's present, `present_end`, when its time ends before that on the
    reference's clock: the script's boundary wait then): the script's own wait in it ends at the later of its start
    plus its time and its end state's present, the first boundary after its start (rulings W3-R33, W3-R34), which the
    shift decides on the clean clock, from the call's start less the shift in force there, where the runtime's wait
    ends (`clean`, `traceclock.Shift`, ruling W3-R60): the reference's own boundary after the call's start lies where
    its machinery taken out before it (loads, earlier overruns) put it, not the clean clock's. Its `ms` is the run past
    the wait on the reference's clock."""
    if end < start + t or start + t < present_end(start, t) >= end:
        return []
    done = max(e.instant(start) + t, (frame_of(start) + 1) * GRID)
    return [Cost(Fraction(end), e.instant(end) - done, "primitive-overrun", (start, end), clean=(start, t))]


def _fade_overrun(e: Event, fades: tuple[tuple[int, int, int], ...]) -> list[Cost]:
    """A removal record's thread that ran on (`back`) a boundary or more after its tween's natural pass (`natural`),
    as primitive overrun, another thread's (ruling W3-R36), to its run-on's instant (ruling W3-R39)."""
    out = []
    for start, own, back in fades:
        natural = first_boundary(start + own) * GRID
        if frame_of(back) > frame_of(natural):
            out.append(Cost(Fraction(back), e.instant(back) - natural, "primitive-overrun", None, False))
    return out


def record_end(e: Event, start: int, own: int) -> Fraction:
    """A motion record's change end: its primitive's start plus its own time, from the instant its start stands for
    (rulings W3-R37, W3-R39)."""
    return e.instant(start) + own


def record_overrun(e: Event, back: int, start: int, own: int) -> Fraction:
    """A waiting sprite command's own record's return past the first boundary at or after its change's end (on the
    reference's clock, where its primitive returns, `first_boundary`): the primitive overrun, another thread's, to the
    return's instant (rulings W3-R37, W3-R39)."""
    return max(Fraction(0), e.instant(back) - first_boundary(start + own) * GRID)


def first_boundary(ms: int) -> int:
    """The first boundary of the reference's grid at or after the whole ms `ms` of its clock, which rounds each
    boundary up (a boundary instant is its boundary): where a pass of its clock that checks a time `ms` ends."""
    k = math.ceil(Fraction(ms) / GRID)
    return k - 1 if math.ceil((k - 1) * GRID) == ms else k


def overruns(paths: tuple[tuple[int, int, int, int], ...]) -> list[tuple[int, list[tuple[int, int, int]]]]:
    """The controllers' path primitives (start, return, own time, receipt) grouped where they run side by side (a
    batch's): per group whose last return is at or after its last change end, that return and each change's start,
    time and its controller's receipt (a return exactly at its change's end, a boundary instant, still leaves the
    commit's loop to resume at the next boundary: ruling W3-R43, the take-offs' ties)."""
    groups: list[list[tuple[int, int, int, int]]] = []
    for path in sorted(paths):
        if groups and path[0] <= max(p[1] for p in groups[-1]):
            groups[-1].append(path)
        else:
            groups.append([path])
    out = [(max(p[1] for p in g), max(p[0] + p[2] for p in g), [(a, t, r) for a, _, t, r in g]) for g in groups]
    return [(back, ends) for back, end, ends in out if back >= end]


def present_end(start: int, t: int) -> int:
    """Where a `PRESENTS_END` primitive (or the filter) called at `start` (ms) for `t` ms is done on the runtime's
    terms: its start plus its time, and no sooner than its end state's present, the first boundary instant after its
    start (rulings W3-R33, W3-R34)."""
    return max(start + t, math.ceil((frame_of(start) + 1) * GRID))


def overrun_frames(evs: Sequence[Event]) -> Counter[tuple[str, int]]:
    """Per `PRESENTS_END` primitive, its calls by the frames (rounded up) they ran past their end state's present
    (`present_end`, on the instants; -1: returned before it) over the commands `evs` (T-TRACE's facts, ruling W3-R55
    m5)."""
    out: Counter[tuple[str, int]] = Counter()
    for e in evs:
        for (name, args), (start, end) in zip(e.prims, e.prim_ms, strict=True):
            short, t = name.rsplit(".", 1)[-1], own_time(name, args)
            if short in PRESENTS_END and t is not None and t >= 0:
                over = e.instant(end) - max(e.instant(start) + t, (frame_of(start) + 1) * GRID)
                out[(short, -1 if over < 0 else math.ceil(over / GRID))] += 1
    return out


def own_time(name: str, args: tuple[int, ...]) -> int | None:
    """A `WAITING_PRIMS` call's own time (ms; zero for one that has none), None for any other call."""
    hit = next((p for p in WAITING_PRIMS if name.endswith(p)), None)
    if hit is None:
        return None
    k = WAITING_PRIMS[hit]
    return 0 if k is None else args[k] if k < len(args) else None


def _silent(start: int, end: int) -> bool:
    """Whether a hand-off's span (ms) is a pass that presented nothing: it took time and crossed no boundary."""
    return end > start and not crossed(start, end)


def _beyond(n: int) -> Fraction:
    """The ms of the `n` frames a wait took beyond the ones the runtime counts."""
    return max(n, 0) * GRID


GRID = Fraction(1000, gt.CHECK_T_TRACE_REFERENCE_FPS)  # the reference's frame (ms)


def frame_of(ms: int | Fraction) -> int:
    """The reference's frame an event at `ms` runs in (its 1000 / fps grid; ruling W3-R18 (i))."""
    return math.floor(Fraction(ms) / GRID)


def crossed(a: int | Fraction, b: int | Fraction) -> int:
    """The frame boundaries of the reference's grid a span from `a` to `b` (ms) crosses."""
    return max(0, frame_of(b) - frame_of(a))


def _bytes(text: str) -> int | None:
    try:
        return len(text.encode("cp932"))
    except UnicodeEncodeError:
        return None


def _calls(e: JsonObject, nested: list[tuple[int, list[JsonObject]]]) -> list[JsonObject]:
    """A command's primitive calls with those of the commands its procedure called (`nested`: their start and
    calls, logged before it) put in at their start: after its own calls up to that time."""
    calls = [o for o in jsonout.objs(e.get("ops", [])) if "n" in o]
    for t0, inner in nested:
        k = sum(1 for o in calls if jsonout.integer(o["t"]) <= t0)
        calls[k:k] = inner
    return calls


def events(path: Path, counts: Counter[str] | None = None) -> Iterator[Event]:
    """The command events of a trace file (commands the driver ran from a scenario file: with a file and offset); a
    command a procedure called (no file: logged before the command whose procedure called it) lends its primitive
    calls to that command. The trace's side files must be beside it (`sides.require`; ruling W3-R43 m2): from the
    background file (`background`), a bust-shot command carries the spans of its controllers' picture loads and path
    primitives it waited through (a controller belongs to the last command that started at or before it); each file
    must come from a run whose commands are the trace's (`TraceCheckError` else). `counts` gets the trace's clock's
    jumps, its ambiguous ones and its unresolved spans (`refclock.Clock`, ruling W3-R43 M4)."""
    nested: list[tuple[int, list[JsonObject]]] = []
    with path.open(encoding="utf-8") as f:
        lines = [jsonout.obj(as_json(json.loads(x))) for x in f if '"ev":"cmd"' in x.replace(" ", "")]
    sides.require(path, lines)
    bg = sides.background(path)
    controllers, fades, want = list(bg.controllers), list(bg.fades), bg.digest
    clock = refclock.infer([p for e in lines for p in sides.times(e)] + list(bg.points))
    if counts is not None:
        counts.update(clock_jumps=len(clock.jumps), clock_ambiguous=clock.ambiguous, clock_unresolved=clock.unresolved)
    driven = [k for k, e in enumerate(lines) if e.get("file") is not None and e.get("off") is not None]
    side: dict[
        int, list[sides.Controller]
    ] = {}  # per line: the controllers that started while it ran (its own or later)
    starts = [jsonout.integer(lines[k]["t0"]) for k in driven]
    for c in controllers:
        if (at := bisect_right(starts, c.received) - 1) >= 0:
            side.setdefault(driven[at], []).append(c)
    if want is not None and sides.command_digest(lines) != want:
        bad = f"{sides.label(path.parent)}/{sides.BACKGROUND}"
        raise TraceCheckError(f"{bad} comes from a run whose commands differ from the trace's: {sides.REGENERATE}")
    records = sides.returns(path, lines)
    rain = rain_redraws(lines, driven)
    waits = by_line(bg.waits, lines, driven)
    asked = by_line(bg.presents, lines, driven)
    movie = by_line(bg.movie, lines, driven)
    shakes = tickgrid.by_line(lines, driven, bg.manager, sides.label(path.parent))
    for n, e in enumerate(lines):
        if e.get("file") is None or e.get("off") is None:
            nested.append((jsonout.integer(e["t0"]), [o for o in jsonout.objs(e.get("ops", [])) if "n" in o]))
            continue
        raw = jsonout.items(e["args"])
        first = raw[0] if raw else None
        text = jsonout.text(jsonout.obj(first)["s"]) if isinstance(first, dict) else None
        prims, spans, rets = [], [], []
        calls, nested = _calls(e, nested), []
        typed = None
        reads = tuple((jsonout.integer(o["t"]), jsonout.integer(o["r"])) for o in calls if _skip_read(o))
        for k, o in enumerate(calls):
            arg = jsonout.items(o.get("a", []))[1:2]
            if jsonout.text(o["n"]).endswith(TEXT_OUT) and arg and isinstance(arg[0], dict) and "s" in arg[0]:
                typed = sum(ch >= " " for ch in jsonout.text(arg[0]["s"]))
            prims.append((jsonout.text(o["n"]), tuple(x for x in jsonout.items(o.get("a", [])) if isinstance(x, int))))
            r = o.get("r")
            rets.append(r if isinstance(r, int) and not isinstance(r, bool) else None)
            start = jsonout.integer(o["t"])
            after = jsonout.integer(calls[k + 1]["t"]) if k + 1 < len(calls) else jsonout.integer(e["t1"])
            spans.append((start, jsonout.integer(o["t1"]) if "t1" in o else after))
        loads, paths = sides.side_of(e, side.get(n, []), controllers)
        fade, record = sides.fade_of(e, fades), sides.record_of(e, records)
        t0, t1 = jsonout.integer(e["t0"]), jsonout.integer(e["t1"])
        earliest = min([t0, *(x[0] for x in (*loads, *paths, *fade, *record)), *(p[3] for p in paths)])
        shook = [d for _, d, _ in shakes.get(n, ())]
        yield Event(
            jsonout.text(e["file"]).lower(),
            int(jsonout.text(e["off"]), 16),
            int(jsonout.text(e["token"]), 16),
            jsonout.integer(e["t0"]),
            jsonout.integer(e["t1"]),
            jsonout.integer(e["f0"]),
            jsonout.integer(e["f1"]),
            tuple(a if isinstance(a, int) else None for a in raw),
            _bytes(text) if text is not None else None,
            tuple(prims),
            tuple(spans),
            typed,
            loads,
            paths,
            fade,
            record,
            clock.window(min([earliest, *shook]), max([t1, *rain.get(n, ()), *shook])),
            rain.get(n, ()),
            reads,
            shakes.get(n, ()),
            waits.get(n, ()),
            bg.passes.get(jsonout.integer(e["seq"])) if "seq" in e else None,
            tuple(rets),
            asked.get(n, ()),
            movie.get(n, ()),
            host_counts(e),
        )


def host_counts(e: JsonObject) -> tuple[int, int]:
    """A command line's own counts of the background calls during it (its `bg`: per call name, the calls the other
    threads made while the script was in the command): the passes the host ran, by the system thread's one call per
    pass (`sides.PASS_CALL`), and the present requests (`sides.PRESENT`)."""
    bg = jsonout.obj(e["bg"]) if isinstance(e.get("bg"), dict) else {}
    passes, asked = (jsonout.integer(bg.get(k, 0)) for k in (sides.PASS_CALL[1], sides.PRESENT))
    return passes, asked


# The game's own read of the skip key (the engine's `check_skip`, which the procedures call, e.g. the duration filter,
# census b566d4fa0f3a2c1c:204-211), logged with its return in a skip trace (1: skipping)
SKIP_READ = "sys.check_skip"


def _skip_read(o: JsonObject) -> bool:
    return jsonout.text(o["n"]) == SKIP_READ and "r" in o


# The engine's rain screen calls (analysis note A-14 section 3.3): the rain exists from its creation to its deletion
RAIN_CREATE, RAIN_DELETE = "rain_create", "rain_delete"


def by_line[T: (int, tuple[int, int], tuple[int, bool], tuple[int, int, bool, int])](
    times: Sequence[T], lines: list[JsonObject], driven: list[int]
) -> dict[int, tuple[T, ...]]:
    """Per command line the driver ran from a scenario file (`driven`: their indices), the `times` (ms; or pairs
    whose first is the time) from its start up to the next such line's (the last: to its end); the times before the
    first are dropped."""
    if not driven:
        return {}
    starts = [jsonout.integer(lines[k]["t0"]) for k in driven] + [jsonout.integer(lines[driven[-1]]["t1"]) + 1]
    out: dict[int, tuple[T, ...]] = {}
    for k, (a, b) in zip(driven, pairwise(starts), strict=True):
        got = tuple(t for t in times if a <= (t if isinstance(t, int) else t[0]) < b)
        if got:
            out[k] = got
    return out


def rain_redraws(lines: list[JsonObject], driven: list[int]) -> dict[int, tuple[int, ...]]:
    """The reference's rain redraws in a trace's command lines (`driven`: the indices of those the driver ran from a
    scenario file), per such line those from its start up to the next one's: while the rain exists, the multiples of
    the engine frame driver's interval of the reference's clock (`procedures.RAIN_REDRAW_MS`, ruling W3-R40)."""
    spans: list[list[int]] = []
    for e in lines:
        for o in jsonout.objs(e.get("ops", [])):
            name = jsonout.text(o.get("n", "")).rsplit(".", 1)[-1]
            if name == RAIN_CREATE:
                spans.append([jsonout.integer(o["t"]), -1])
            elif name == RAIN_DELETE and spans and spans[-1][1] < 0:
                spans[-1][1] = jsonout.integer(o["t"])
    if not spans:
        return {}
    every = procedures.RAIN_REDRAW_MS
    starts = [jsonout.integer(lines[k]["t0"]) for k in driven] + [jsonout.integer(lines[driven[-1]]["t1"]) + 1]
    out: dict[int, tuple[int, ...]] = {}
    for k, (a, b) in zip(driven, pairwise(starts), strict=True):
        dues = [d for d in range(-(-a // every) * every, b, every) for c, x in spans if c < d and (x < 0 or d < x)]
        if dues:
            out[k] = tuple(dues)
    return out


def trace_files(data_jp: Path, pace: str) -> list[Path]:
    """The scene traces under the copy's output folder run at `pace` ("auto" or "skip"); the playthroughs (whole
    runs from the title, skip-paced, in `playthrough/`) are not scene traces."""
    return [p for p in sorted(data_jp.rglob("trace.jsonl")) if trace_pace(p) == pace and "playthrough" not in p.parts]


DELAY_SHARE_MIN = Fraction(9, 10)  # the share of the messages the delay per byte must explain


def delay_per_byte(paths: list[Path]) -> tuple[Fraction, int, int]:
    """The auto delay per byte the auto traces show (a waiting message's auto advance over its text's CP932 bytes:
    the k(w) of script.md section 6 at the traces' setting), the messages it explains and the messages measured
    (the rest count their bytes otherwise: T-TRACE compares them); under nine in ten explained fails."""
    ratios: Counter[Fraction] = Counter()
    for p in paths:
        for e in events(p):
            adv = e.prim(AUTO_ADVANCE)
            if e.token == MSG and adv and len(adv) >= 2 and e.text_bytes and adv[0] == 1:
                ratios[Fraction(adv[1], e.text_bytes)] += 1
    total = sum(ratios.values())
    if not total:
        raise TraceCheckError("no auto trace shows a message's auto advance")
    k, n = ratios.most_common(1)[0]
    if n < DELAY_SHARE_MIN * total:
        raise TraceCheckError(f"the commonest delay per byte explains {n} of {total} messages")
    return k, n, total


def trace_delay(evs: list[Event]) -> Fraction | None:
    """One trace's own auto delay per byte (its commonest waiting message's auto advance over its CP932 bytes: the
    trace's auto setting), None when no message shows one."""
    ratios: Counter[Fraction] = Counter()
    for e in evs:
        adv = e.prim(AUTO_ADVANCE)
        if e.token == MSG and adv and len(adv) >= 2 and e.text_bytes and adv[0] == 1:
            ratios[Fraction(adv[1], e.text_bytes)] += 1
    return ratios.most_common(1)[0][0] if ratios else None


def skip_pacing(paths: list[Path]) -> JsonObject:
    """The skip traces' pacing of waiting messages (R-29): the frames between a waiting message and the next message,
    how many messages ran over how many frames, and `skip_frames_per_page`, the gap most of them keep - None when no
    gap was measured (no skip trace: an empty set has no pacing, not 0 frames a page; ruling LR-378)."""
    gaps: Counter[int] = Counter()
    msgs = frames = 0
    for p in paths:
        prev: Event | None = None
        first = last = None
        for e in events(p):
            if e.token != MSG:
                continue
            msgs += 1
            first = e.f0 if first is None else first
            last = e.f0
            if prev is not None and prev.args[3:4] == (1,):
                gaps[e.f0 - prev.f0] += 1
            prev = e
        if first is not None and last is not None:
            frames += last - first
    mode = max(gaps, key=lambda k: (gaps[k], -k)) if gaps else None
    return {
        "traces": len(paths),
        "msgs": msgs,
        "frames": frames,
        "msgs_per_frame": round(msgs / frames, 3) if frames else 0,
        "gaps_after_a_waiting_msg": {str(k): n for k, n in sorted(gaps.items()) if k <= 8},
        "same_frame": gaps.get(0, 0),
        "skip_frames_per_page": mode,
    }


# ---- T-TRACE, the converter's side ----------------------------------------------------------------------------------

TEXT_OUT = "text_out_styled"  # the message handler's typing call: it returns when the auto advance has run out
FADE = "obj_set_fade"  # a step of the window's fade (a message shows a hidden window before its typing call)


RICH = "set_rich_params"  # the typing speed's glyph interval and fade-in (ms), set by the text-display procedure


# The choice procedure's options panel: its start waits for the player's input (the reference's input-wait start), and
# the options are taken down after the input (census 8841e50a96ff1b7a; ruling W3-R55 M2)
CHOICE_PANEL, CHOICE_TAKEN = "spr_panel_start", "sub_obj_delete"


def choice_wait(e: Event) -> tuple[int, int] | None:
    """A choice command's wait for the player (ms): where its options panel starts waiting for the input and where the
    input came (the options taken down), None when the trace does not show both."""
    names = [n.rsplit(".", 1)[-1] for n, _ in e.prims]
    if CHOICE_PANEL not in names:
        return None
    k = names.index(CHOICE_PANEL)
    taken = next((j for j in range(k + 1, len(names)) if names[j] == CHOICE_TAKEN), None)
    return None if taken is None else (e.prim_ms[k][0], e.prim_ms[taken][0])


def voice_wait(e: Event) -> tuple[int, int] | None:
    """A voiced waiting message's voice end and the start of its auto advance (ms), None for any other event."""
    out, adv, sd = e.prim_span(TEXT_OUT), e.prim(AUTO_ADVANCE), e.prim(START_DELAY)
    if e.token != MSG or out is None or e.args[3:4] != (1,) or not adv or adv[0] != 1 or len(adv) < 2:
        return None
    if not sd or sd[0] != 1 or len(sd) < 2:
        return None
    return out[0] + sd[1], out[1] - adv[1]
