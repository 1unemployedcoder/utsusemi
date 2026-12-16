# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: analysis note A-15 (the reference's typing primitive; ruling W3-R46); the reference player's
# traces, read as outputs.
"""The reference's typing primitive on its own clock (analysis note A-15, ruling W3-R46), for T-TRACE (`traceclock`)
and its facts: the poll model of `ir.textpoll` run on the reference's whole-ms clock, where a pass that presents ends
at the next boundary (the boundary rounded up to the ms) and one that presents nothing costs the silent pass's 2 ms.

A message's typing call starts in a pass that presented (a draw in it before the call: a `present` call, a typing
call's return; `draws`) or not; its typing ends at the poll after the one that shows its last node (`typing_end`).
A waiting message's advance in auto mode (`advance`) runs in one of two regimes: only the message's own cursor, the
rain's redraws and the running effects' level steps present (`every` False: the passes between come 2 ms apart;
ruling W3-R49), or every pass presents (another thread's presents, a running path,
the particles: every pass ends at a boundary). `read` takes, per traced message, the call's state and the regime that
reproduce what the trace shows (the return of a message without wait; a waiting message's return); `check` counts them
over the auto traces, the facts of the model (no constant is fitted)."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..common import JsonObject
from ..ir import textpoll
from ..ir.clock import Glyphs, Grid
from . import refclock
from .tracecheck import AUTO_ADVANCE, GRID, MSG, RICH, START_DELAY, TEXT_OUT, Event, events

SILENT = refclock.SILENT_PASS_MS  # what a pass that presents nothing costs the reference's clock
REF = Grid(GRID)  # the reference's boundaries on its whole-ms clock (k x 1000 / fps, rounded up)
CLOCK = textpoll.Cadence(REF, SILENT, SILENT, 1)  # its polls: a silent pass costs 2 ms, the clock counts whole ms
# The message procedure's call that sets the cursor's picture interval (ms) before each typing call: the reference's
# own interval, which its read takes (analysis note A-15 section 3.1; ruling W3-R55: the reference side never takes
# the runtime's parameter)
CURSOR_SET = "text_set_cursor_interval"
PLAIN_TEXT = "text_out"  # the plain text primitive (a page break's or a line end's form feed): its return draws
# A message whose passes exceed its presents by at most this many presented every pass (analysis note A-15 section
# 3.3: its first poll, its typing's end and its return may fall in passes that present nothing)
EVERY_SLACK = 3

__all__ = [
    "Polls",
    "advance",
    "check",
    "controller_spans",
    "cursor",
    "draws",
    "instant",
    "read",
    "sources",
    "typing_end",
]


def draws(e: Event, before: int | None = None) -> list[int]:
    """The logged times at which the command `e` drew (a `present` call; a typing call's return, styled or plain:
    each presents its pass), up to its primitive `before` (exclusive; None: all)."""
    out = []
    for k, ((name, _), (start, end)) in enumerate(zip(e.prims, e.prim_ms, strict=True)):
        if before is not None and k >= before:
            break
        short = name.rsplit(".", 1)[-1]
        if short == "present":
            out.append(start)
        elif short in (TEXT_OUT, PLAIN_TEXT):
            out.append(end)
    return out


def cursor(e: Event) -> int | None:
    """The reference's cursor picture interval (ms) for the message `e`: its own setting call's (None: not logged)."""
    got = e.prim(CURSOR_SET)
    return got[0] if got else None


def instant(boundary: int) -> Fraction:
    """The instant (ms) a boundary of the reference's whole-ms clock stands for (a time the poll model puts on its
    grid: the boundary rounded up to the ms, `REF`)."""
    return REF.frame(boundary) * GRID


def typing_end(t0: int, presented: bool, glyphs: Glyphs, interval: int, fade: int) -> int:
    """The reference's typing end (logged ms) for a typing call at `t0` (A-15 section 2.1)."""
    return textpoll.typing_end(t0, presented, glyphs, interval, fade, CLOCK)


def advance(
    end: int,
    voice: int | None,
    delay: int,
    every: bool,
    rain: Sequence[int] = (),
    levels: Sequence[int] = (),
    spans: Sequence[tuple[int, int]] = (),
    *,
    interval: int,
) -> int:
    """The reference's return (logged ms) of a waiting message's call in auto mode from its typing's end (A-15 section
    3): every pass presenting (`every`), or only the cursor's pictures (every `interval` ms, the reference's own,
    `cursor`), the rain's redraws (`rain`, logged ms) and the running effects' requests (analysis note A-16: `levels`,
    logged ms, level steps, each presenting the first pass at or after it; `spans`, (start, end] in logged ms, changes
    that present every pass)."""
    presents, after = sources(rain, every, levels, spans, REF, 1)
    return textpoll.advance(end, voice, delay, CLOCK, interval, presents, after)


def sources(
    dues: Sequence[int], every: bool, levels: Sequence[int], spans: Sequence[tuple[int, int]], grid: Grid, step: int
) -> tuple[textpoll.Presents, textpoll.After]:
    """The presents and the next due of a message's advance on a clock (its vblank `grid`, `step` its units per ms;
    the reference's whole-ms clock here, the clean one in `traceclock`): every pass (`every`), or a pass that one of
    the rain's redraws `dues` fell due before since the vblank before it, or one the running effects request in
    (`levels`, `spans`: `textpoll.stepped`, as the session's requesters step)."""
    stepped, next_level = textpoll.stepped(levels, grid, spans, step)

    def presents(t: int) -> bool:
        k, by_step = bisect_left(dues, grid.time(grid.frame(t))), stepped(t)
        return every or by_step or (k < len(dues) and dues[k] <= t)

    def after(t: int) -> int | None:
        k = bisect_right(dues, t)
        nxt = next_level(t)
        return min(([dues[k]] if k < len(dues) else []) + ([] if nxt is None else [nxt]), default=None)

    return presents, after


@dataclass(frozen=True)
class Polls:
    """A traced message as the poll model reads it: whether its typing call's pass presented, its typing's end
    (logged ms), the regime of its advance (`every`; None without one) and whether the model reproduces the trace
    (None: the trace does not show it, a waiting message without its auto advance)."""

    presented: bool
    end: int
    every: bool | None
    exact: bool | None
    miss: int = 0  # not reproduced: the trace's return less the model's in the state and regime tried first (ms)
    typing_every: bool = False  # the regime its typing was read in (a slow speed's drawless polls follow it)


def read(
    e: Event,
    drew: bool,
    glyphs: Glyphs,
    interval: int,
    fade: int,
    levels: Sequence[int] = (),
    spans: Sequence[tuple[int, int]] = (),
) -> Polls:
    """The poll model's reading of the message `e` (`drew`: a draw in its call's pass before the call, the state
    tried first; `interval`, `fade`: the speed's, 0 for instant text; `levels`, `spans`: the running effects' requests
    on its clock, `advance`): the call's state and the advance's regime that reproduce its return, the drawn state and
    the cursor's regime when none does (a waiting message whose cursor interval the trace does not give: none does).
    Every input is the reference's own (its cursor interval, its delays, its voice's end, its rain, its waits and its
    other threads' own present calls, `Event.presents`, which present the passes they fall in as the rain's redraws do:
    a removal's delete, the background movie manager's frames, ruling W3-R57)."""
    out, adv, sd, every_ms = e.prim_span(TEXT_OUT), e.prim(AUTO_ADVANCE), e.prim(START_DELAY), cursor(e)
    assert out is not None
    rain = sorted({d for d in (*e.rain, *e.presents) if out[0] <= d <= out[1]})  # the other threads' presents too
    # the regime the trace shows first: every pass presented when the command's passes and its presents (nearly)
    # agree (analysis note A-15 section 3.3), else the cursor's; every pass presenting ends on a boundary
    regimes = (True, False) if e.passes is not None and e.passes - (e.f1 - e.f0) <= EVERY_SLACK else (False, True)

    def typed(st: bool, every: bool) -> int:  # its typing's end: a slow speed's drawless polls follow the sources
        presents, _ = sources(rain, every, levels, spans, REF, 1)
        return textpoll.typing_end(out[0], st, glyphs, interval, fade, CLOCK, presents)

    if e.args[3:4] != (1,):  # without wait the call returns at the typing's end
        hit = next(((st, ev) for st in (drew, not drew) for ev in regimes if typed(st, ev) == out[1]), None)
        st, ev = hit if hit is not None else (drew, regimes[0])
        return Polls(st, typed(st, ev), None, hit is not None, typing_every=ev)
    if not adv or adv[0] != 1 or len(adv) < 2:  # the player's wait: not the model's
        return Polls(drew, typed(drew, regimes[0]), None, None, typing_every=regimes[0])
    voice = out[0] + sd[1] if sd and sd[0] == 1 and len(sd) >= 2 else None
    if every_ms is None:  # its cursor's pictures are not known: no regime reproduces it
        return Polls(drew, typed(drew, False), False, False)
    first: int | None = None
    for st in (drew, not drew):
        for every in regimes:
            end = typed(st, every)
            got = advance(end, voice, adv[1], every, rain, levels, spans, interval=every_ms)
            first = got if first is None else first
            if (not every or e.jumped(out[1])) and got == out[1]:
                return Polls(st, end, every, True, typing_every=every)
    return Polls(drew, typed(drew, False), False, False, out[1] - (first or out[1]))


def speed(rich: tuple[int, ...] | None) -> tuple[int, int]:
    """The glyph interval and fade of a message typed with the rich parameters in force (`rich`: the last the trace
    logged, a scene's override or the player's speed the game applied when one ended, census
    a99abe5292620a89:441-455; 0, 0 for instant text: the player's speed the game applied at boot, the
    first-boot default, before any is logged)."""
    if not rich or not rich[0]:
        return 0, 0
    return rich[0], rich[1] if len(rich) > 1 else 0


def controller_spans(e: Event) -> list[tuple[int, int]]:
    """The bust-shot controllers' path waits that start in the command `e` (`Event.waits`), as spans (start, end + 1]
    of the reference's clock: a commit's change requests a present in every pass from its first step through its end
    step and in the pass after it, where the controller presents as its wait returns (analysis note A-16 section 2.1,
    ruling W3-R52); the guard's present sources besides the other threads' own present calls (a slow speed's typing
    passes that draw nothing present by them, ruling W3-R60)."""
    return [(start, end + 1) for start, _, controller, end in e.waits if controller]


def check(paths: list[Path], glyphs: Mapping[tuple[str, int], Glyphs]) -> tuple[JsonObject, list[str]]:
    """The poll model against the auto traces (the facts, ruling W3-R46): per class of message (without wait,
    waiting with a voice or without, typed at a glyph interval or instantly) how many it reproduces, the waiting ones
    by regime; failures: a message typed at a glyph interval whose typing end the trace shows (without wait, or
    waiting without a voice) that it does not reproduce (the model's own guard). Its present sources are the
    reference's own: the other threads' present calls, the rain's redraws and the bust-shot controllers' changes
    (`controller_spans`)."""
    got: Counter[str] = Counter()
    for p in paths:
        last = -1
        rich: tuple[int, ...] = (0, 0)
        spans: list[tuple[int, int]] = []
        for e in events(p):
            rich = e.prim(RICH) or rich
            out = e.prim_span(TEXT_OUT)
            spans = [sp for sp in spans if sp[1] > e.t0] + controller_spans(e)
            if e.token == MSG and out is not None:
                k = next(k for k, (n, _) in enumerate(e.prims) if n.endswith(TEXT_OUT))
                drew = max([last, *draws(e, k)]) == out[0]
                interval, fade = speed(rich)
                typed = glyphs.get((e.file, e.off)) or Glyphs(e.typed or 0)
                pol = read(e, drew, typed, interval, fade, spans=[sp for sp in spans if sp[0] < out[1]])
                voiced = (e.prim(START_DELAY) or ())[:1] == (1,)
                kind = "nowait" if e.args[3:4] != (1,) else "voiced" if voiced else "waiting"
                kind += "_speed" if interval else ""
                regime = "" if pol.every is None else "_every" if pol.every else "_cursor"
                got[f"{kind}{regime}_{'exact' if pol.exact else 'not' if pol.exact is False else 'manual'}"] += 1
            last = max([last, *draws(e)])
    bad = [
        f"T-TRACE: the poll model does not reproduce {got[k]} {k.split('_speed')[0]} messages typed at a speed"
        for k in sorted(got)
        if "_speed" in k and k.endswith("_not") and not k.startswith("voiced")
    ]
    return {"poll_model": dict(sorted(got.items()))}, bad
