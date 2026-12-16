# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: analysis note A-15 (the reference's typing primitive; ruling W3-R46), script.md section 6.
"""Pass 4's typing primitive (`timeline`; script.md section 6, analysis note A-15, ruling W3-R46): when a message's
typing ends and when its auto advance returns, on the virtual clock (`clock.Grid`, integer us).

The primitive is polled once per pass of the script. A pass that presents ends at the next vblank; one that presents
nothing is followed at once (the reference's idle sleep there is the silent-pass adaptation), except a typing poll
that draws nothing, which comes the original's idle sleep later (`runtime.play.params.idle_sleep_ms`: a slow speed's
gap between one glyph's end and the next glyph's start, where the polls' step count follows the clock).

- Typing (A-15 section 2.1): glyph node i waits i x the speed's glyph interval D steps and fades in over F steps
  (F at least 1); a ruby reading of r glyphs over a word of w glyphs starting at glyph i spreads its r nodes s =
  floor(w x D / r) steps apart from i x D + floor(s / 2); a node is shown at step delay + F + 1. A step is a ms of
  the engine's clock (the virtual time rounded up to the whole ms), counted at polls only: a poll counts the ms since
  the previous poll (the call's, for the first) plus one. The first poll comes at the next vblank when the call's
  step presents, else at once; a poll that draws (a node fading or shown in its steps, not one whose fade only starts
  at its last step) presents. The typing ends at
  the poll after the one that shows the last node. Instant text (D = 0, or no glyph) shows everything at the first
  poll.
- The auto advance (A-15 section 3): after the typing's end each poll first waits for the voice's end (the game's
  start delay): the first poll at or after it (T_x; the typing's end itself when the voice ended sooner) draws the
  cursor's first picture; the advance falls due at T_x plus the auto delay, is found at the first poll at or after
  that (T_f), and the call returns at the next poll (T_r). The cursor's picture changes every
  `runtime.play.params.cursor_interval_ms` from T_x, each change a draw at the first poll at or after its time. A
  pass also presents where another source makes it present (`presents`: the session's presents rule, script.md
  section 5), and a source that falls due at a time (`after`: the rain's redraw, a flipbook's pattern, a removal's
  record) ends the at-once run of silent polls there."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .clock import Glyphs, Grid

__all__ = ["Cadence", "advance", "cadence", "delays", "engine_ms", "shown_step", "stepped", "typing_end"]

Presents = Callable[[int], bool]  # whether the pass at a virtual time (us) presents by another source
After = Callable[[int], int | None]  # the first time (us) after the one given at which another source falls due


def stepped(
    times: Sequence[int], grid: Grid, spans: Sequence[tuple[int, int]] = (), step: int = 1000
) -> tuple[Presents, After]:
    """The presents and the next due of sources that request at the given times (sorted; a running effect's level
    steps, or its runner's present after its end step, `presents`) at the first pass at or after each, or at every pass
    after another within the spans (start, end] (an effect that steps every `step`, its clock's ms: its progress or a
    16.16 path): a pass presents when one fell since the previous pass (at most a frame before it), the passes asked in
    order (`presents` steps them as the session's requesters step)."""
    prev = [-1]

    def presents(t: int) -> bool:
        lo = max(prev[0], grid.time(grid.frame(t - 1)) - 1)
        prev[0] = max(prev[0], t)
        k = bisect_right(times, lo)
        return lo < t and ((k < len(times) and times[k] <= t) or any(a < t and lo < b for a, b in spans))

    def after(t: int) -> int | None:
        k = bisect_right(times, t)
        out = [times[k]] if k < len(times) else []
        out += [max(a, t) + step for a, b in spans if max(a, t) + step <= b]
        return min(out, default=None)

    return presents, after


def _never(t: int) -> bool:
    del t
    return False


def _nothing(t: int) -> int | None:
    del t
    return None


@dataclass(frozen=True)
class Cadence:
    """The clock the polls run on: its vblank grid, how long after a typing poll that draws nothing the next comes
    (`idle`), how long after any other pass that presents nothing (`silent`: 0, at once; the reference's clock pays the
    silent pass's ms) and the clock's units per ms (`per_ms`: 1000 for the virtual clock's us)."""

    grid: Grid
    idle: int
    silent: int = 0
    per_ms: int = 1000


def engine_ms(t: int, per_ms: int = 1000) -> int:
    """The engine clock's whole ms at the virtual time `t` (us; `per_ms`: the clock's units per ms): rounded up, as
    the reference's clock reaches a vblank instant at its rounded-up ms (A-15 section 1)."""
    return -(-t // per_ms)


def delays(glyphs: Glyphs, interval: int) -> list[int]:
    """The reveal delays (steps) of a message's glyph nodes at the glyph interval `interval`, sorted: glyph i at
    i x interval, each ruby reading's nodes spread over its word (the module text)."""
    out = [k * interval for k in range(glyphs.count)]
    for at, word, reading in glyphs.rubies:
        if reading > 0:
            step = word * interval // reading
            out += [at * interval + step // 2 + j * step for j in range(reading)]
    return sorted(out)


def shown_step(glyphs: Glyphs, interval: int, fade: int) -> int:
    """The step at which the last node is shown (its delay + F + 1, F at least 1); 1 for instant text."""
    if interval <= 0 or glyphs.count <= 0:
        return 1
    return delays(glyphs, interval)[-1] + max(fade, 1) + 1


def _draws(nodes: list[int], fade: int, before: int, count: int) -> bool:
    """Whether a poll whose steps run from `before` (exclusive) to `count` draws: some node fading in them or shown
    at one of them (its steps after its delay up to its delay + F + 1). The step its delay reaches 0 starts its fade at
    level 0, which draws nothing: a poll that ends on it presents nothing (measured on the slow-speed trace's re-run
    with every pass logged, ruling W3-R60; at the traced speeds whose glyph interval is at most the fade, another node
    is fading then)."""
    k = bisect_left(nodes, count) - 1
    return k >= 0 and nodes[k] + fade + 1 > before


def typing_end(
    t0: int,
    presented: bool,
    glyphs: Glyphs,
    interval: int,
    fade: int,
    clock: Cadence,
    presents: Presents = _never,
) -> int:
    """The time a typing call made at `t0` ends its typing on `clock`: the poll after the one that shows its last node
    (`presented`: the call's step presents, so its first poll waits for the next vblank; `presents`: another source's
    presents)."""
    grid = clock.grid
    p = grid.yields(t0) if presented else t0 + clock.silent
    if interval <= 0 or glyphs.count <= 0:
        return grid.yields(p)
    nodes, f = delays(glyphs, interval), max(fade, 1)
    last, base, before, j = nodes[-1] + f + 1, engine_ms(t0, clock.per_ms), 0, 1
    while True:
        count = engine_ms(p, clock.per_ms) - base + j
        if count >= last:
            return grid.yields(p)
        drew, pres = _draws(nodes, f, before, count), presents(p)  # every poll is a pass of the other sources too
        p, before, j = grid.yields(p) if drew or pres else p + clock.idle, count, j + 1


def cadence(
    t0: int, presented: bool, glyphs: Glyphs, interval: int, fade: int, clock: Cadence, mark: int | None = None
) -> int:
    """The one cadence of a message over several pages (ruling LR-87): its typing of every page's nodes as one call
    made at `t0` (`presented`: the call's step presents) polled on the typing's own draws only (no other source's
    presents: for every speed whose glyph interval is at most its fade each such poll draws, so the polls are those of
    `typing_end` whatever else presents); the time of its first poll whose step count reaches `mark` (a node's delay:
    where that node starts), or with None its typing's end."""
    grid = clock.grid
    p = grid.yields(t0) if presented else t0 + clock.silent
    if interval <= 0 or glyphs.count <= 0:
        return p if mark is not None else grid.yields(p)
    nodes, f = delays(glyphs, interval), max(fade, 1)
    last, base, before, j = nodes[-1] + f + 1, engine_ms(t0, clock.per_ms), 0, 1
    while True:
        count = engine_ms(p, clock.per_ms) - base + j
        if mark is not None and count >= mark:
            return p
        if count >= last:
            return grid.yields(p)
        drew = _draws(nodes, f, before, count)
        p, before, j = grid.yields(p) if drew else p + clock.idle, count, j + 1


def advance(
    end: int,
    voice: int | None,
    delay: int,
    clock: Cadence,
    cursor: int,
    presents: Presents = _never,
    after: After = _nothing,
    since: int | None = None,
) -> int:
    """The time a waiting message's call returns in auto mode on `clock`: from its typing's end `end`, the voice's end
    `voice` (None: no voice) and the auto delay `delay`, by the three polls of the module text (`cursor`: the cursor's
    picture interval). `since` (at most `end`; None: `end`) is where the typing of the one cadence would have ended:
    a message over several pages (ruling LR-87) times its last page's advance from there, so where its voice ended
    before its last page's typing did, the delay and the cursor's pictures count from the later of `since` and the
    voice's end, as the one cadence's advance would count them (its first poll still draws)."""
    grid, silent = clock.grid, clock.silent
    p, x, pictures = end, None, 0
    anchor = end if since is None else since
    while True:
        drew = False
        if x is None and (voice is None or p >= voice):
            # T_x: the cursor's first picture; the one cadence's T_x where the voice ended before the typing did
            x = p if voice is not None and voice > end else max(anchor, anchor if voice is None else voice)
            pictures, drew = x + cursor, True
            while pictures <= p:
                pictures += cursor
        elif x is not None and p >= pictures:
            drew = True  # the cursor's next picture
            while pictures <= p:
                pictures += cursor
        pres = presents(p)  # every poll is a pass of the other sources too
        if x is not None and p >= x + delay:  # T_f: the call returns at the next poll
            return grid.yields(p) if drew or pres else p + silent
        if drew or pres:
            p = grid.yields(p)
            continue
        target = voice if x is None else min(x + delay, pictures)
        assert target is not None
        due = after(p)
        reach = target if due is None else min(target, due)
        p = reach if not silent else p + silent * max(1, -(-(reach - p) // silent))
