# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the reference player's traces (`utsusemi trace`), read as outputs; the game's procedures as the
# census decompiles them (cited where used); analysis note A-15 (the plain text primitive).
"""The reference's own yield loops on an end condition and its host's pass ties, which T-TRACE's carried shift
(`traceclock.Shift`) re-syncs at (ruling W3-R30): the message window's fade loop (`fade_loops`), the form feed's
plain text call (`form_feeds`, ruling W3-R60) and the host-pass tie (`host_tie`, rulings W3-R30, W3-R52, W3-R65)."""

from __future__ import annotations

import math

from . import msgpolls
from .profiles.subahibi import procedures
from .tracecheck import GRID, RICH, Event, first_boundary

# The window's fade loop (census a99abe5292620a89:1290-1318, sub_420c): with the input layer 113 open
# (:1291) it reads the clock (:1299; the trace's first `count_keys` call, :1293, starts at that time) and steps the
# fade once per pass until its first check at or after that time plus the fade's whole 4 ms ticks (at least one,
# :1295-1297, :1307-1314), then closes with a one frame wait (`wait_time_key`, :1316). The fade's time: a 0x152
# show's or a 0x153 hide's argument, else the 150 ms of the message procedure's show and of the hide every other
# command calls (procedures.WINDOW_FADE_MS); none in skip mode (the duration filter), which leaves one tick.
FADE_LAYER = 113
FADE_TIME_ARG = frozenset({0x152, 0x153})
# The plain text primitive's fade of the page (a line end's or a page break's form feed, analysis note A-15 section
# 4): its steps and their length (ms), which the game sets with the typing speed (`gfx0.text_set_fade`, census
# 1e8e670b4402f093:22-32), a draw at every step its poll runs
FEED_SET = "text_set_fade"


def fade_loops(e: Event, skip: bool) -> list[tuple[int, int, int]]:
    """The window fade loops of a command (`FADE_LAYER`): each loop's start (its clock read), the start of its closing
    wait and its end condition on the reference's clock, the start plus the fade's whole ticks
    (`procedures.window_fade_ms`)."""
    names = [n.rsplit(".", 1)[-1] for n, _ in e.prims]
    out = []
    for k, name in enumerate(names[:-1]):
        if name != "input_layer_push" or e.prims[k][1][:1] != (FADE_LAYER,) or names[k + 1] != "count_keys":
            continue
        close = next((j for j in range(k + 2, len(names)) if names[j] == "wait_time_key"), None)
        if close is None:
            continue
        arg = e.args[0] if e.token in FADE_TIME_ARG and e.args else procedures.WINDOW_FADE_MS
        ms = 0 if skip or not isinstance(arg, int) else arg
        start = e.prim_ms[k + 1][0]
        out.append((start, e.prim_ms[close][0], start + procedures.window_fade_ms(ms)))
    return out


def feed_ms(e: Event, rich: tuple[int, ...] | None, feed: int | None) -> int | None:
    """The form feed's time (ms) in force in the command `e`: the game's own setting where `e` logs one (`FEED_SET`:
    steps times their length), else, where `e` sets the typing speed (its glyph interval and fade, `rich`, in force
    after it) or nothing set one before (`feed` None), the script header's speed table's for that speed
    (`procedures.speed_table`: the pair names one speed), else `feed`, the one in force before; None: not known."""
    own = [a[0] * a[1] for n, a in e.prims if n.endswith(FEED_SET) and len(a) >= 2]
    if own:
        return own[-1]
    if (feed is not None and e.prim(RICH) is None) or not rich or len(rich) < 2:
        return feed
    return next((ff for d, f, ff in procedures.speed_table().values() if (d, f) == tuple(rich[:2])), None)


def form_feeds(e: Event, feed: int | None, skip: bool) -> list[tuple[int, int, int]]:
    """The form feeds of the command `e` that ended at their own end condition: each plain text call (a line end's or
    a page break's form feed, `msgpolls.PLAIN_TEXT`) that ran a time and returned at the first boundary at or after its
    start plus the form feed's time `feed` (ms; a yield loop drawing at every poll, ruling W3-R59): its start, its end
    and that condition on the reference's clock, at which the shift re-syncs, as at the window's fade loop, not at the
    loop's own presents (ruling W3-R60: from the boundary after its start, as one presenting pass, the clean loop took
    the reference's frames, its phase not the clean clock's, a frame either way at a slow speed's form feeds). None
    in skip mode (not typed) or without a time."""
    if skip or not feed:
        return []
    out = []
    for (name, _), (start, end) in zip(e.prims, e.prim_ms, strict=True):
        cond = start + feed
        if name.endswith("." + msgpolls.PLAIN_TEXT) and end > start and end == math.ceil(first_boundary(cond) * GRID):
            out.append((start, end, cond))
    return out


def host_tie(e: Event, skip: bool) -> int | None:
    """Where the reference's host ran the script on without the pass the runtime waits to the next vblank for (the
    host-pass tie, its frame pacing, rulings W3-R30, W3-R52, W3-R65): in skip mode (`skip`) a command in which the
    script waited, its host running passes (`Event.host`), and a present was requested (its own present call or
    another thread's), every pass at the instant of the one before: it ended at the ms and present counter it started
    at, so its host made no frame for that present, where the runtime's wait ends at the next vblank (its end; one tie
    per command, the frame the runtime's wait takes; a message, a skip WAIT and a zero-time path move's record wait
    alike); otherwise a plain text call (`msgpolls.PLAIN_TEXT`, a line end's or a page break's form feed) that
    returned at the ms it was called: no pass of the host came between, as its clock moves at every pass (analysis
    note A-15 section 1), so no frame either (its return). None: no tie."""
    if skip:
        passes, asked = e.host
        flat = e.t0 == e.t1 and e.f0 == e.f1
        return e.t1 if flat and passes > 0 and (asked > 0 or e.prim("present") is not None) else None
    plain = (b for (n, _), (a, b) in zip(e.prims, e.prim_ms, strict=True) if n.endswith(msgpolls.PLAIN_TEXT) and a == b)
    return next(plain, None)
