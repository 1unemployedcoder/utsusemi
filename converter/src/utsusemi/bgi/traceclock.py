# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the reference player's traces (`utsusemi trace`), read as outputs; the game's procedures as the
# census decompiles them (cited where used).
"""T-TRACE's clock and matching (`docs/design/testing.md` T-TRACE): the reference's clock adjusted by the carried shift
(`Shift`, ruling W3-R26 D) and the traced commands matched by site to the timeline's steps, in frames (the comparison:
`tracecompare`, ruling W3-R43 B1).

The reference's machinery the runtime does not have (`tracecheck.Event.costs`, a message's silent passes) is taken out
in ms where it lies and carried until a wait of the reference that ends at a boundary re-syncs the shift: a pass that
presents (it ends at the next boundary instant), and a yield loop on its own end condition, which re-syncs at that
condition rather than at the loop's own presents (the window fade's loop, ruling W3-R30), and a commit's loop on its
controllers' records, which re-syncs at the boundary it resumes at from the batch's change end counted from where the
batch applied (ruling W3-R41). A pass the reference's host ran at an instant without advancing its frame (on a skip
trace a waiting command's present, its passes at the instant of the one before; on an auto trace a plain text call's
return) is the host-pass tie adaptation: the runtime waits to the next vblank there (`host_tie`, rulings W3-R30,
W3-R52, W3-R65). The reference's decisions are read on its whole-ms clock, and every logged time the shift takes
into the clean clock is the instant it stands for (`refclock`, ruling W3-R39). A wait that ends at an absolute deadline
re-anchors the shift at the deadline's anchor (ruling W3-R23); a voiced advance's deadline is the reference's own voice
end, against which the model's is checked, and every deadline's change of the shift is booked, the reference's own end
past it bounded (ruling W3-R43 B2). A message's typing and advance follow the poll model on both clocks (`_message`,
`msgpolls`, ruling W3-R46). The reference's rain redraws (ruling W3-R40) and its motion manager's ticks (ruling W3-R45)
go to the oracle's session on the adjusted clock, anchored at the matched commands (`traceinputs`)."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import pairwise

from ..gen import params
from ..gen import tests as gt
from ..ir import textpoll
from ..ir import timeline as tl
from ..ir.clock import Glyphs, Grid
from ..ir.presents import Request
from . import msgpolls, seen, tickgrid, tracelevels, traceloops
from .profiles.subahibi import procedures
from .seen import Reads
from .tracecheck import (
    AUTO_ADVANCE,
    GRID,
    MSG,
    RICH,
    SILENT_HANDOFFS,
    SILENT_RECEIVES,
    SPEED,
    START_DELAY,
    TEXT_OUT,
    Cost,
    Event,
    choice_wait,
    crossed,
    first_boundary,
    frame_of,
    overruns,
    record_end,
    record_overrun,
    voice_wait,
)

# The commands whose procedure's first post to the animation manager is a free it yields a pass after (the sprite
# set-ups' sub_2fa8, census 76c05c2cc51479f7:104, :210, :714-740; ruling W3-R34)
HANDOFF_PASSES = frozenset({0x300, 0x302})
BACKLOG_ADD = 0x143  # a backlog-only line: it takes the voice played since the last text, as a message does
# The clean clock's grid and the runtime's typing primitive's terms (`_message`, ruling W3-R46)
ORACLE = Grid(Fraction(1_000_000, gt.CHECK_T_TRACE_REFERENCE_FPS))  # the reference's frame on the clean clock (us)
CLEAN = textpoll.Cadence(ORACLE, params.RUNTIME_PLAY_PARAMS_IDLE_SLEEP_MS * 1000)
# the clean typing on the reference's own inputs: its drawless typing polls its idle sleep apart (`msgpolls`)
OWN = textpoll.Cadence(ORACLE, msgpolls.SILENT * 1000)
CURSOR_US = params.RUNTIME_PLAY_PARAMS_CURSOR_INTERVAL_MS * 1000


def _us(ms: Fraction) -> int:
    """A clean clock's time (ms) in whole us (rounded up, as the timeline's `clock.us`)."""
    return math.ceil(ms * 1000)


Act = tuple[Fraction, int, str, Fraction, object]  # (when it completes, order there, kind, its value, its detail)
Mark = tuple[Fraction, Fraction]  # when an act completed (ms) and the shift in force after it


class Shift:
    """The carried shift of a trace's clock (ruling W3-R26 D; an accumulator fed the trace's commands in order): `s`
    (ms) is how far the reference's clock runs ahead of the clock it would keep without its machinery, and a
    command's adjusted time is its time less the `s` in force. Each machinery cost (`Event.costs`) adds its ms at its
    place; at each wait of the reference that ends at a boundary (a pass that presents ends at
    the next boundary instant, `Event.jumped`: the script's clock jumps to one) `s` becomes the frames of the
    boundaries after t - s up to t, t the wait's start (the script's last call before the jump, or the end of the
    machinery it waited through when that is later), as the reference's frame rule counts a pass at t: so a
    sub-frame shift is carried until such a wait absorbs it or pushes it over a boundary; an absolute deadline (a
    sound effect's or a voice's wait, the timer's, a voiced message's advance after its voice) ends at the later of
    its adjusted reach
    and its anchor's adjusted time plus the sound's length or the timer's target (`sounds`: per sound command's site,
    its length in ms; a message's typing and advance, `_message`). `ms`
    sums the costs per adaptation; `waits` counts the boundary waits. A yield loop on its own end condition c (the
    window fade's loop, `fade_loops`) re-syncs `s` at c, to the boundaries in [c - s, c), and not at its own presents
    (ruling W3-R30), and so does a waiting sprite command's loop on its own motion record, at its change's end
    (`Event.side_record`, ruling W3-R37); a commit's loop on its batch's controllers' records (`Event.side_paths`)
    re-syncs `s` at the boundary it resumed at after their last return, from the batch's change end on the clean clock
    counted from where the batch applied, as a deadline's anchor (`_commit`, ruling W3-R41). On a skip trace (`skip`) no
    wait ends at a deadline (skip mode ends them at once), the filter's and the window fade's own times are none
    (`Event.overrun`, `fade_loops`) unless the command runs in normal play (`normal`: the game's own read of the skip
    key in force at its start says so, the duration filter's among them, census b566d4fa0f3a2c1c:204-211;
    ruling W3-R40), and a waiting command whose present took no time and no frame (its passes at the instant of the
    one before) takes the clean clock's wait to its next boundary out of `s`, as an auto trace's plain text call that
    returned at its own ms does (`host_tie`, the host-pass tie, rulings W3-R30, W3-R52, W3-R65). The hand-offs the
    original's scenario loop makes before a command whose seen flag differs (`reads`, `bgi.seen`; ruling W3-R31) take
    the time between the previous command's end and its start: each is one frame yield, the frames beyond are the
    hand-off phase, and the last ends at a boundary (`gap`). The reference's decisions are read on its whole-ms clock
    (where its passes end, `frame_of` of a logged time), and every time the shift takes into the clean clock (a cost, a
    command's start, the start of a wait that re-syncs it, a condition, an anchor) is the instant that logged time
    stands for (`Event.instant`, `refclock`, ruling W3-R39): a wait from t re-syncs to the boundaries in
    (instant(t) - s, t]."""

    def __init__(
        self,
        sounds: Mapping[tuple[str, int], Fraction],
        skip: bool = False,
        glyphs: Mapping[tuple[str, int], Glyphs] | None = None,
        reads: Reads | None = None,
        normal: frozenset[tuple[str, int, int]] = frozenset(),
    ) -> None:
        self.s = Fraction(0)
        self.normal = normal  # a skip trace's commands in normal play, by site and start (`skipcheck.normal_starts`)
        self.reads = reads
        self.end: tuple[int, Fraction] | None = None  # the previous command's end (ms) and its instant
        self.skip = skip
        self.sounds = sounds
        self.ms: defaultdict[str, Fraction] = defaultdict(Fraction)
        self.waits = 0
        # per engine sound channel: its sound's adjusted end as the reference's game put it (its start plus the length
        # the engine returned) and the shift at its start
        self.channels: dict[int, tuple[Fraction, Fraction]] = {}
        self.sound_ends: Counter[int] = Counter()  # per sound play: the converter's length less the reference's, ms
        self.late: Counter[int] = Counter()  # per absolute deadline: the reference's own end past its own (ms, floor)
        self.voice: Fraction | None = None  # the last voice's adjusted end by the converter's length
        # where the last voice started: its logged ms, its instant and the shift in force there (its deadline's anchor)
        self.voice_at: tuple[int, Fraction, Fraction] | None = None
        # the voice no text has taken yet (`voice`, `voice_at` are its) and the one a message without wait carries on to
        # the next waiting one (its end and start, as `voice`, `voice_at`; script.md section 6, `_paced`)
        self.taken = True
        self.carried: tuple[Fraction | None, tuple[int, Fraction, Fraction] | None] | None = None
        self.voices: Counter[int] = Counter()  # per voiced advance: the model's voice end less the reference's, ms
        self.polls: Counter[str] = Counter()  # per regime of a message's advance: the ones the poll model reproduces
        self.checks: list[tuple[str, int, str, Fraction]] = []  # the voice checks that fail: site, which, ms
        self.gaps: Counter[str] = Counter()  # the seen-flag gaps: taken, not between matched commands, excess frames
        self.timer: tuple[Fraction, Fraction] | None = None  # the timer base's adjusted time and the shift there
        self.glyphs = glyphs or {}  # per message site: the glyph nodes it types (the original's text and its readings)
        self.rich: tuple[int, ...] | None = (0, 0)  # the typing speed's glyph interval and fade-in (ms), RICH
        self.form_feed: int | None = None  # the form feed's time in force (ms; `traceloops.feed_ms`)
        # the first present of the script's pass not yet ended by a boundary wait: its raw time and adjusted time
        self.pending: tuple[Fraction, Fraction] | None = None
        self.redraws: list[tuple[int, Fraction]] = []  # the reference's rain redraws: (ms, adjusted time)
        # the reference's motion-manager ticks: (their shake command's key, ms, adjusted time; ruling W3-R45)
        self.ticks: list[tuple[tickgrid.Key, int, Fraction]] = []
        # the reference's frame sequences (ruling W3-R59), which the oracle's session checks against its own (its
        # frames are its own, ruling W3-R62): per sequence its command's key, its anchor (the movie manager's first
        # present without a decode before it, ms) and its frames' decodes and presents after it (ms)
        self.sequences: list[tuple[tickgrid.Key, int, list[int], list[int]]] = []
        self.decoded = False  # the movie manager decoded a frame since its last present
        # the reference's script's last draw (`msgpolls.draws`): its logged time and its time on the adjusted clock
        self.drew: tuple[int, Fraction] = (-1, Fraction(-1))
        self.replied: int | None = None  # where an animation start's manager replied (`_message`)
        self.loaded: tuple[int, bool] | None = None  # the previous command's load to its end (`Event.load_tail`)
        self.history: list[Mark] = []  # the trace's marks so far, in order: the shift in force at each time
        # the timeline's changes and their pairing with the reference's own waits (`tracelevels`, analysis note A-16)
        self.changes = tracelevels.Changes()

    def fresh(self) -> Shift:
        """A new accumulator with the same inputs (a fresh `Reads`), for the trace's commands matched anew."""
        reads = self.reads.fresh() if self.reads is not None else None
        return Shift(self.sounds, self.skip, self.glyphs, reads, self.normal)

    def resync(self, ms: int, at: Fraction) -> None:
        """A wait of the reference from the logged time `ms` (its instant `at`) that ends at a boundary: the shift
        becomes the frames of the boundaries after `at` - s up to `ms` (the clean clock's wait ends at the first
        boundary after its own start, the reference's at the first after `ms` on its clock)."""
        self.s, self.waits = (frame_of(ms) - frame_of(at - self.s)) * GRID, self.waits + 1

    def gap(self, e: Event, way: tuple[tuple[str, int], ...] | None = None, matched: bool = False) -> None:
        """Carry the shift over the time before the command `e`: the seen-flag hand-offs the original made there
        (`reads`; `way`: the seen units the timeline's session read on its way there, `Reads.feed`), each one frame
        yield of the runtime; between two commands on the session's way (`matched`: `e` and the command before it, each
        matched or a folded command whose flag the session read on it, `seen.ways`, ruling W3-R53) the frames the
        reference took beyond them are the hand-off phase (ruling W3-R23), at most one frame per hand-off (that thread's
        order in the frame), and the last hand-off ended at a boundary, where the shift re-syncs; frames beyond that cap
        stay in the reference's clock, counted (`gaps`, ruling W3-R43 M1: the comparison sees them)."""
        n = self.reads.feed(e.file, e.off, e.token, way) if self.reads is not None else 0
        if not n or self.end is None or not crossed(self.end[0], e.t0) or not e.jumped(e.t0):
            return
        if not matched:
            self.gaps["not_between_matched"] += 1
            return
        beyond = crossed(self.end[0], e.t0) - n
        phase = min(max(beyond, 0), n)
        self.gaps["taken"] += 1
        if beyond > phase:
            self.gaps["beyond_cap"] += 1
            self.gaps["beyond_cap_frames"] += beyond - phase
            self.checks.append((e.file, e.off, "seen-gap", (beyond - phase) * GRID))
        self.s += phase * GRID
        self.ms["hand-off-phase"] += phase * GRID
        self.resync(*self.end)

    def feed(self, e: Event, levels: Sequence[Request] = ()) -> None:
        """Carry the shift over the command `e` (`levels`: the level changes the timeline's ops at its site started,
        `_pair`)."""
        self.end = (e.t1, e.instant(e.t1))
        self.taken = self.taken or e.token == BACKLOG_ADD
        self.rich = e.prim(RICH) if e.token in SPEED else e.prim(RICH) or self.rich  # None: not known
        marks = [(Fraction(e.t0), self.s)]
        self.changes.feed(levels)
        deadline = None if self.skip else self._deadline(e)
        if deadline is not None:
            self._until(e, deadline)
        else:
            for at, _, kind, value, extra in sorted(self._acts(e), key=lambda x: (x[0], x[1])):
                if kind == "cost":
                    self.s += value
                    self.ms[str(extra)] += value
                elif kind == "wait":
                    self.resync(int(value), e.instant(int(value)))
                    self.pending = None
                elif kind == "clean":
                    assert isinstance(extra, int)
                    self._clean(e, int(value), extra, int(at), marks)
                elif kind == "cond":  # the reference's loop ends at the first boundary at or after its condition
                    assert isinstance(extra, Fraction)  # on its clock; the clean one at the first at or after extra - s
                    self.s = (first_boundary(int(value)) - math.ceil((extra - self.s) / GRID)) * GRID
                    self.pending, self.waits = None, self.waits + 1
                elif kind == "present":
                    self.pending = self.pending or (value, e.instant(int(value)) - self.s)
                elif kind == "late":
                    self._late(value, e.instant(int(at)))
                elif kind == "commit":
                    assert isinstance(extra, tuple)
                    self._commit(e, at, extra, marks)
                elif kind == "tie":  # the clean clock waits to its next boundary where the reference's did not
                    clean = e.instant(int(value)) - self.s
                    wait = (frame_of(clean) + 1) * GRID - clean
                    self.s -= wait
                    self.ms["host-pass-tie"] -= wait
                else:  # a message's typing call: its typing and its advance
                    self.s, self.pending = self._message(e, marks), None
                marks.append((at, self.s))
        self.history += marks
        self._anchors(e, marks)
        self.drew = self._last_draw(e, None, marks)
        # an animation start's wait for the manager's reply (`_message`): kept until the next one, so a message whose
        # call shares the reply's pass finds it past the commands of no time logged between them
        reply = SILENT_RECEIVES.get(e.token)
        got = (a for (n, _), (a, _b) in zip(e.prims, e.prim_ms, strict=True) if reply and n.endswith(reply))
        self.replied = next(got, self.replied)
        self._inputs(e, marks)
        self._pair(e, e.t1 if not e.waits else max(w[0] for w in e.waits))
        self._place(e, marks)
        self.changes.prune(e.t0)
        self.loaded = e.load_tail

    def _inputs(self, e: Event, marks: list[Mark]) -> None:
        """The oracle session's inputs the command `e` holds, each on the adjusted clock with the shift in force at its
        time (`marks`): the reference's rain redraws (ruling W3-R40), its motion manager's ticks with the shift at the
        pass that applied each (W3-R45), and per frame sequence its anchor (its first frame, presented in its anchoring
        pass), decodes and presents, which the session checks against its own (rulings W3-R59, W3-R62)."""

        def shift_at(t: int) -> Fraction:
            return self.s if t >= e.t1 else next(s for at, s in reversed(marks) if at <= t)

        self.redraws += [(d, e.instant(d) - shift_at(d)) for d in e.rain]
        self.ticks += [(key, d, e.instant(d) - shift_at(by)) for key, d, by in e.ticks]
        for t, decode in e.movie:
            if not decode and not self.decoded:
                self.sequences.append(((e.file, e.off, e.t0), t, [], []))
            elif self.sequences:
                _, _, decodes, presents = self.sequences[-1]
                (decodes if decode else presents).append(t)
            self.decoded = decode

    def _pair(self, e: Event, upto: int) -> None:
        """Pair the timeline's changes (from the command `e` on, within `tracelevels.PAIR_COMMANDS` commands) with the
        reference's own object waits of the same time the trace shows (`Event.waits`) that started by `upto` (ms), for
        the requests of a message's advance (`_message`, `tracelevels`): a message pairs the waits that started by its
        return before it reads its own advance."""
        self.changes.pair(e.waits, upto)

    def _place(self, e: Event, marks: list[Mark]) -> None:
        """Place the paired changes not yet placed on the clean clock (`tracelevels.Changes.place`): each at its start's
        instant less the shift in force there (`marks`: a message's after its typing's re-sync), as the change runs in
        real time from its start, as a sound plays from its anchor."""
        self.changes.place(lambda t: _us(e.instant(t) - (self.s if t >= e.t1 else self._shift_at(t, e.t0, marks))))

    def _commit(
        self, e: Event, resume: Fraction, loop: tuple[tuple[tuple[int, int], ...], Fraction], marks: list[Mark]
    ) -> None:
        """A commit's loop on its batch's controllers' records that ended at the boundary `resume` (`loop`: each
        path's controller's receipt and own time, and the controllers' run past their change end, ms; ruling W3-R41):
        the batch applied where its controllers received their slots (the commit's pass), so the clean change ends each
        path's own time after its receipt's instant less the shift in force there, as a deadline counts from its
        anchor (the change runs in real time: a controller's picture load before it, a commit's without wait included,
        and the time taken out after the receipt are absorbed), and the clean loop ends `procedures.BUST_COMMIT_TAIL`
        frames after that end (the runtime's commit, COMMIT_NOW's busy tail); the reference's resumed a boundary after
        the last return (the script's loop checks in the return's pass before the motion manager clears the record):
        the shift becomes the frames between the two."""
        paths, over = loop
        end = max(e.instant(r) - self._shift_at(r, e.t0, marks) + t for r, t in paths)
        self.s = (frame_of(int(resume)) - frame_of(end) - procedures.BUST_COMMIT_TAIL) * GRID
        self.ms["primitive-overrun"] += over
        self.pending, self.waits = None, self.waits + 1

    def _clean(self, e: Event, start: int, t: int, end: int, marks: list[Mark]) -> None:
        """A call of `e` from `start` for `t` ms that presents its end state and returned at `end` past the script's own
        wait in it (`tracecheck._past`): on the clean clock (its start's instant less the shift in force there) that
        wait ends at the later of its start plus its time and the first boundary after its start, where its end state
        presents (rulings W3-R33, W3-R34) and the runtime's wait ends, and the call's return past it is the primitive
        overrun: the shift becomes the return's instant less that end, a boundary wait where the boundary is later. The
        reference's own first boundary after the call decides nothing: where its machinery taken out before the call
        (a load, an earlier overrun) left the call in its frame is not where the clean clock has it (ruling W3-R60: a
        loop of short fades whose loads and overruns kept the reference's calls a frame's fixed fraction before a
        boundary drifted a frame every few commands against the runtime's)."""
        clean = e.instant(start) - self._shift_at(start, e.t0, marks)
        edge = (frame_of(clean) + 1) * GRID
        s = e.instant(end) - max(clean + t, edge)
        self.ms["primitive-overrun"] += s - self.s
        self.s = s
        if clean + t < edge:
            self.pending, self.waits = None, self.waits + 1

    def in_force(self, t: int) -> Fraction:
        """The shift in force at the logged time `t` of a command already fed (`history`)."""
        return self._shift_at(t, t + 1, [])

    def _shift_at(self, t: int, t0: int, marks: list[Mark]) -> Fraction:
        """The shift in force at the logged time `t`: from the current command's `marks` from its start `t0` on, else
        from the trace's earlier commands' (`history`; zero before the first)."""
        if t >= t0:
            return next(s for at, s in reversed(marks) if at <= t)
        k = bisect_right(self.history, Fraction(t), key=lambda m: m[0])
        return self.history[k - 1][1] if k else Fraction(0)

    def _late(self, start: Fraction, end: Fraction) -> None:
        """A hand-off pass of the script (from `start` to the instant `end`, no boundary crossed) after its turn ran
        past the boundary its pending present's pass would have ended at (a load of the turn, ruling W3-R34 (4)): the
        reference presented late, without waiting for a boundary; the clean pass ends at that boundary, which the
        reference's pass end stands for (the load-latency accounting)."""
        if self.pending is None or math.ceil((frame_of(self.pending[0]) + 1) * GRID) > start:
            return
        s = end - (frame_of(self.pending[1]) + 1) * GRID
        if s < self.s:
            self.ms["load-latency"] += s - self.s
            self.s = s
        self.pending = None

    def skipping(self, e: Event) -> bool:
        """Whether the command `e` of a skip trace runs in skip mode: not one of `normal` (the game's own read of the
        skip key in force at its start, ruling W3-R40)."""
        return self.skip and (e.file, e.off, e.t0) not in self.normal

    def _acts(self, e: Event) -> list[Act]:
        """The command's costs, boundary waits and voiced advance, each at the time it completes."""
        skip = self.skipping(e)
        costs = list(e.costs(skip))
        loops = self._loops(e, costs)
        records = []  # the script's loop on its own record re-syncs at the change's end (W3-R37)
        for began_at, own, back in e.side_record:
            change_end = Fraction(began_at + own)  # on the reference's clock; on the clean one from its instant
            records.append((change_end, 1, "cond", change_end, record_end(e, began_at, own)))
            if over := record_overrun(e, back, began_at, own):
                costs.append(Cost(Fraction(back), over, "primitive-overrun", None, False))
        acts: list[Act] = [(c.at, 0, "cost", c.ms, c.adaptation) for c in costs if c.ms and c.clean is None]
        # a primitive that presents its end state: the script's own wait in it, decided on the clean clock (`_clean`)
        acts += [(c.at, 0, "clean", Fraction(c.clean[0]), c.clean[1]) for c in costs if c.clean is not None]
        covered = [c.span for c in costs if c.span is not None and c.own]
        out = e.prim_span(TEXT_OUT)
        if e.token == MSG and out is not None:  # its typing and its advance end at its return (`_message`)
            acts.append((Fraction(out[1]), 2, "message", Fraction(out[0]), None))
            covered.append((out[0], out[1]))
        points = [e.t0, *(x for span in e.prim_ms for x in span), e.t1]
        for u, v in pairwise(points):
            if v > u and e.jumped(v) and crossed(u, v) and not any(a <= u and v <= b for a, b in covered):
                # the wait starts at the script's last call, or after the machinery it waited through if later
                start = max([Fraction(u), *(c.at for c in costs if u < c.at < v)])
                acts.append((Fraction(v), 1, "wait", start, None))
        self.form_feed = traceloops.feed_ms(e, self.rich, self.form_feed)
        conds = traceloops.fade_loops(e, skip) + traceloops.form_feeds(e, self.form_feed, skip)
        for began, close, cond in conds:  # it re-syncs at its condition, not at its own presents (W3-R30, W3-R60)
            acts = [a for a in acts if not (a[2] == "wait" and began < a[0] <= close)]
            acts.append((Fraction(close), 1, "cond", Fraction(cond), e.instant(began) + cond - began))
        for resume, _, _, returned, _ in loops:  # its resume is the loop's re-sync, not a wait from the script's call
            acts = [a for a in acts if not (a[2] == "wait" and returned < a[0] <= resume)]
        acts += records + loops
        if (tie := traceloops.host_tie(e, skip)) is not None and (skip or not self.skip):
            acts.append((Fraction(tie), 3, "tie", Fraction(tie), None))
        return acts + self._passes(e)

    @staticmethod
    def _loops(e: Event, costs: list[Cost]) -> list[Act]:
        """A commit's loops on its batch's controllers' records (`Event.side_paths`, grouped where they run side by
        side): each that resumed at a boundary after the controllers' last return (the next jump of the reference's
        clock in the command) re-syncs the shift there (`_commit`, ruling W3-R41); one that ran on without a boundary
        (the zoom's controller returns without a present, `procedures.BUST_ZOOM_TAIL`) has the controllers' run past
        their change end added to `costs` as the primitive overrun, carried (ruling W3-R30): past the end state's
        present, the first boundary at or after the change's end, which the controller's tween presents and returns on
        whatever its time (rulings W3-R33, W3-R34) and which the runtime holds as the commit's busy tail; taking the
        run from the change's end counted that frame twice (ruling W3-R43, the zooms' +14 ms)."""
        out: list[Act] = []
        for back, ends in overruns(e.side_paths):
            over = e.instant(back) - max(e.instant(a) + t for a, t, _ in ends)
            resume = min((at for at, _ in e.rounds if back < at <= e.t1), default=None)
            if resume is None:
                present = max(first_boundary(a + t) for a, t, _ in ends) * GRID
                if e.instant(back) > present:
                    costs.append(Cost(Fraction(back), e.instant(back) - present, "primitive-overrun", None, False))
            else:
                out.append((Fraction(resume), 1, "commit", Fraction(back), (tuple((r, t) for _, t, r in ends), over)))
        return out

    @staticmethod
    def _passes(e: Event) -> list[Act]:
        """The script's presents and its hand-off passes that crossed no boundary (`HANDOFF_PASSES`: a set-up's free
        post, the hand-offs of `SILENT_HANDOFFS`, a choice's open passes), for `_late`."""
        acts: list[Act] = []
        first, passes = True, e.handoff_passes()
        for k, ((name, args), (a, b)) in enumerate(zip(e.prims, e.prim_ms, strict=True)):
            short = name.rsplit(".", 1)[-1]
            if short == "present":
                acts.append((Fraction(a), 2, "present", Fraction(a), None))
            post = e.token in HANDOFF_PASSES and short == "thread_post_n" and args[1:2] == (2,) and first
            first = first and short != "thread_post_n"
            if (post or k in passes or SILENT_HANDOFFS.get(e.token) == short) and b > a and not crossed(a, b):
                acts.append((Fraction(b), 2, "late", Fraction(a), None))
        return acts

    def _message(self, e: Event, marks: list[Mark]) -> Fraction:
        """The shift after a message's typing call (ruling W3-R46, `msgpolls`): its typing ends at a boundary on both
        clocks, the reference's at its poll model's end (`msgpolls.read`: its call's pass presented or not, as its
        draws and its return show) and the clean one's at the runtime's poll model's from the call's adjusted start,
        whose step presents where the script drew in it on the adjusted clock (a draw machinery split from the call,
        a voice's load between a message's return and the next one's call, shares its step) or where another of the
        reference's threads presented the call's pass (but the animation manager's reply to a start: its first
        pattern, which its picture load put in that pass, presents in the runtime in the start's own pass, the
        load-latency adaptation; and but a call the script's own load ran up to: the load moved it out of the pass
        the load began in, where the clean call is, so that pass's presents count, `Event.load_tail`); the shift
        re-syncs there. A waiting message's advance in auto mode then returns on
        the reference's clock where the trace shows and on the clean one by the runtime's three polls from the clean
        typing end (with a voice: the reference's own voice end on the adjusted clock, `_voice_end`, ruling W3-R43
        B2), in the regime the reference ran it in: every pass presenting (on the boundaries, as the runtime's polls
        when its steps present) or only the cursor's pictures, the rain's redraws and the running effects' level steps
        presenting (the timeline's level changes paired with the reference's own, `_pair`, each step placed on both
        clocks from its own start, ruling W3-R49), the passes between them 2 ms apart, which the runtime's polls take
        at once (the silent-pass adaptation); the shift's change at the advance is booked (`_book`: past the voice's
        anchor, the silent passes' ms or, every pass presenting, the reference's whole-ms rounding). On a skip trace a
        voiced message's advance is not modelled (skip mode plays no voice)."""
        out, adv = e.prim_span(TEXT_OUT), e.prim(AUTO_ADVANCE)
        assert out is not None
        k = next(k for k, (n, _) in enumerate(e.prims) if n.endswith(TEXT_OUT))
        interval, fade = msgpolls.speed(self.rich)
        glyphs = self.glyphs.get((e.file, e.off)) or Glyphs(e.typed or 0)
        drew = self._last_draw(e, k, marks)
        start = _us(e.instant(out[0]) - self.s)
        self._pair(e, out[1])
        steps = self.changes.reference(out, msgpolls.REF, tracelevels.lead(GRID))
        pol = msgpolls.read(e, drew[0] == out[0], glyphs, interval, fade, *steps)
        self.polls[f"{'every' if pol.every else 'cursor' if pol.every is False else 'typing'}_{pol.exact}"] += 1
        if pol.exact is False:  # the read does not reproduce the reference's return: no overshoot to book (W3-R55 B1)
            self.checks.append((e.file, e.off, "msg-unreproduced", Fraction(pol.miss)))
        # the clean call's step presents where the script drew in it on the adjusted clock, or where another of the
        # reference's threads presented its pass, but for the animation manager's reply to a start, whose first
        # pattern its picture load put in that pass (the load-latency adaptation: the runtime preloads, so the
        # pattern presents in the start's own pass, before its vblank), and but where the script's own load ran up
        # to the call: the clean call is in the pass the load began in, which presented as `Event.load_tail` reads
        moved = self.loaded is not None and self.loaded[0] == out[0] and not self.loaded[1]
        other = pol.presented and drew[0] != out[0] and self.replied != out[0] and not moved
        presented = other or _us(drew[1]) >= ORACLE.time(ORACLE.frame(start))
        # a slow speed's drawless typing polls follow the other sources on the clean clock too, in the read's regime,
        # the changes that started in its typing among them (ruling W3-R60: a commit's change its controller started in
        # the call's first pass presents every pass of it on both clocks)
        call = sorted({_us(e.instant(d) - self.s) for d in (*e.rain, *e.presents) if out[0] <= d <= out[1]})
        self.changes.place(lambda t: _us(e.instant(t) - self._shift_at(t, e.t0, marks)), pol.end)
        placed = self.changes.clean(out, start, ORACLE, tracelevels.lead(GRID))

        def typing(clock: textpoll.Cadence) -> int:
            presents, _ = msgpolls.sources(call, pol.typing_every, *placed, ORACLE, 1000)
            return textpoll.typing_end(start, presented, glyphs, interval, fade, clock, presents)

        end, mine = typing(OWN), typing(CLEAN)  # on the read's inputs; on the runtime's (its idle sleep)
        if mine != end:  # the runtime's inputs move the clean typing off the read's: a remainder (ruling W3-R59, N13)
            self.checks.append((e.file, e.off, "msg-remainder", Fraction(mine - end, 1000)))
        self.s, self.waits = msgpolls.instant(pol.end) - Fraction(end, 1000), self.waits + 1
        marks.append((Fraction(pol.end), self.s))  # the rain's redraws and the ticks after it take this shift
        voiced, paced = voice_wait(e), self._paced(e)
        if pol.every is None or adv is None or (self.skip and voiced is not None):
            return self.s
        voice, anchor = self._voice_end(e, voiced, paced, marks) if voiced is not None else (None, None)
        typed = self.s
        rain = sorted({_us(e.instant(d) - typed) for d in (*e.rain, *e.presents) if out[0] <= d <= out[1]})
        self._place(e, marks)  # its changes' clean starts, the shift re-synced at its typing's end
        due = None if voice is None else _us(voice)
        steps = self.changes.clean(out, start, ORACLE, tracelevels.lead(GRID))
        every, delay = pol.every, adv[1] * 1000

        def clean(interval_us: int) -> int:  # the clean advance with the cursor's pictures every `interval_us`
            presents, after = msgpolls.sources(rain, every, *steps, ORACLE, 1000)
            return textpoll.advance(end, due, delay, CLEAN, interval_us, presents, after)

        own, runtime = msgpolls.cursor(e), clean(CURSOR_US)  # the reference's own interval; the runtime's
        back = runtime if own is None else clean(own * 1000)  # the read's inputs: the reference's own
        if back != runtime:  # the runtime's inputs move the clean advance off the read's: a remainder (W3-R55 B1)
            self.checks.append((e.file, e.off, "msg-remainder", Fraction(runtime - back, 1000)))
        self.s = e.instant(out[1]) - Fraction(back, 1000)
        # each clock arms the advance at its typing's end or its voice's end, the later (the voice plays in real time
        # from its anchor): the shift between the two arming points is the deadline's or the typing's, the rest the
        # read's own overshoot; a voice that ends between the two typing ends arms them at other points (a slow speed's
        # typing, whose length follows its call's phase, ruling W3-R60)
        armed = None
        if voice is not None and anchor is not None:
            armed = max(msgpolls.instant(pol.end), voice + anchor) - max(Fraction(end, 1000), voice)
        self._book(e, typed, armed, "deadline-late" if pol.every else "silent-pass")
        return self.s

    def _last_draw(self, e: Event, before: int | None, marks: list[Mark]) -> tuple[int, Fraction]:
        """The script's last draw up to the command `e`'s primitive `before` (None: all of it): its logged time and its
        time on the adjusted clock (`msgpolls.draws`; the shift in force there, from `marks`)."""
        out = self.drew
        for d in msgpolls.draws(e, before):
            if d >= out[0]:
                out = (d, e.instant(d) - next((s for at, s in reversed(marks) if at <= d), self.s))
        return out

    def _paced(self, e: Event) -> tuple[Fraction | None, tuple[int, Fraction, Fraction] | None] | None:
        """The voice the message `e` paces by, as the timeline's model takes it (script.md section 6, census
        a99abe5292620a89:185-188, :271-288): the voice a message without wait carried to it, else the one
        played since the last text, which it takes; a message without wait carries its own on (or the one carried to
        it), a waiting one ends the carry. Its end and start (`voice`, `voice_at`), None: no voice."""
        own = None if self.taken else (self.voice, self.voice_at)
        self.taken = True
        pace = self.carried if self.carried is not None else own
        if pace is not None:
            self.carried = None if e.args[3:4] == (1,) else own if own is not None else self.carried
        return pace

    def _voice_end(
        self,
        e: Event,
        voiced: tuple[int, int],
        paced: tuple[Fraction | None, tuple[int, Fraction, Fraction] | None] | None,
        marks: list[Mark],
    ) -> tuple[Fraction, Fraction]:
        """A voiced message's voice end on the adjusted clock and the shift at its anchor (ruling W3-R43 B2;
        `voice_wait`: the voice end the reference heard, its typing call's start plus the start delay, logged): the
        voice plays in real time from its start, so the reference's own voice end on the adjusted clock is its voice's
        start (its instant less the shift in force there, the deadline's anchor; `paced`: the voice the message paces
        by, `_paced`) plus the length the
        reference heard, from that start to the heard end on its whole-ms clock, which runs the voice and gives the
        start delay in whole ms, the voice's fraction of a ms dropped (the heard length is the converter's rounded down
        on every voiced message of the auto traces: that fraction is the reference's clock's, added back; where the
        voice's start is not in the trace, the heard end's instant less the shift at the typing call's start). The
        model's voice end (`voice`: the converter's length from the voice's adjusted start) is checked against the
        reference's own within the voice tolerance (`voices`, `checks`)."""
        out = e.prim_span(TEXT_OUT)
        assert out is not None
        model, voice_at = paced if paced is not None else (None, None)
        if model is not None and voice_at is not None:
            began, at, anchor = voice_at
            length = model - (at - anchor)  # the converter's
            end = at - anchor + voiced[0] - began + length - math.floor(length)
            self.voices[math.floor(model - end)] += 1
            if abs(model - end) > VOICE_TOLERANCE:
                self.checks.append((e.file, e.off, "voice-end", model - end))
            return end, anchor
        anchor = self._shift_at(out[0], e.t0, marks)
        return voiced[0] - out[0] + e.instant(out[0]) - anchor, anchor

    def _book(self, e: Event, before: Fraction, anchor: Fraction | None, late: str, bound: bool = True) -> None:
        """Book the shift's change at a deadline (ruling W3-R43 B2) from `before`: the part that brings it back to the
        shift in force at the deadline's anchor (`anchor`, for a message's advance the shift between the two clocks'
        arming points, `_message`; None: the deadline did not bind) — the time taken out after
        the anchor, which the deadline absorbed (`deadline-absorbed`, negative), or the sub-frame part a re-sync after
        it dropped, which the sound playing in real time still carried (`deadline-released`) — and the rest under
        `late`: a message's advance, the read's own overshoot on the reference's inputs (`_message`), beyond a grain
        and a frame either way a finding (`bound`; `checks`, `LATE_BOUND`); a sound's or the timer's wait, its own end
        past its own deadline (`_until`, which bounds it by its mechanism)."""
        a = before if anchor is None else anchor
        if a != before:
            self.ms["deadline-absorbed" if a < before else "deadline-released"] += a - before
        rest = self.s - a
        if rest:
            self.ms[late] += rest
        if bound and abs(rest) > LATE_BOUND:
            self.checks.append((e.file, e.off, "msg-late", rest))

    def _until(self, e: Event, deadline: tuple[Fraction, Fraction]) -> None:
        """A wait that ends at an absolute deadline (`_deadline`: the reference's own on the adjusted clock, its sound's
        end as its game put it or the timer's target, and the shift in force at its anchor): it ends at the later of
        its own adjusted start and the deadline (ruling W3-R23), the shift's change booked (`_book`); the reference's
        own end past its own deadline on its own clock, the pass it saw the end in (`deadline-late`), lies within its
        mechanism, the next pass after a silent one or the next boundary after one that presented: from a ms before
        it (the rounding of the instants) to a frame and a ms after it, else it is a finding (ruling W3-R55 B2)."""
        end, anchor = deadline
        before, start = self.s, e.instant(e.t0) - self.s
        self.s, self.pending = e.instant(e.t1) - max(start, end), None
        late = e.instant(e.t1) - max(e.instant(e.t0), end + anchor)
        self.late[math.floor(late)] += 1
        if not -1 <= late <= GRID + 1:
            self.checks.append((e.file, e.off, "deadline-late", late))
        self._book(e, before, anchor if end >= start else None, "deadline-late", bound=False)

    def _deadline(self, e: Event) -> tuple[Fraction, Fraction] | None:
        """The reference's own deadline of a wait that ends at one, on the adjusted clock (its sound's end as its game
        put it, the timer's target) and the shift in force at its anchor (the sound's start, the timer base), None
        for other commands."""
        if e.token in (SE_WAIT, VOICE_WAIT) and isinstance(e.args[0], int):
            return self.channels.get((SE_CHANNEL if e.token == SE_WAIT else VOICE_CHANNEL) + e.args[0])
        if e.token == WAIT_UNTIL and self.timer is not None and isinstance(e.args[0], int):
            return self.timer[0] + e.args[0], self.timer[1]
        return None

    def _anchors(self, e: Event, marks: list[tuple[Fraction, Fraction]]) -> None:
        """Record the adjusted anchors `e` sets, each with the shift in force there: its sounds' ends by the converter's
        lengths (each starts after its load) and the timer base."""

        def shift_at(t: int) -> Fraction:
            return next(s for at, s in reversed(marks) if at <= t)

        length = self.sounds.get((e.file, e.off))
        for k, ((name, a), (start, _)) in enumerate(zip(e.prims, e.prim_ms, strict=True)):
            if name.endswith("se_play") and a:
                at, heard = shift_at(start), e.ret(k)
                end = e.instant(start) - at + length if length is not None else None
                own = e.instant(start) - at + heard if heard is not None else None
                if own is None:
                    self.channels.pop(a[0], None)
                else:
                    self.channels[a[0]] = (own, at)
                if length is not None and heard is not None:  # the converter's length against the reference's own
                    self.sound_ends[math.floor(length - heard)] += 1
                    if abs(length - heard) > VOICE_TOLERANCE:
                        self.checks.append((e.file, e.off, "sound-end", length - heard))
                if a[0] >= VOICE_CHANNEL:
                    self.voice, self.voice_at, self.taken = end, (start, e.instant(start), at), False
        if e.token == TIMER_BASE and isinstance(e.args[0], int):
            if e.args[0] == 0:
                self.timer = (e.instant(e.t0) - shift_at(e.t0), shift_at(e.t0))
            elif self.timer is not None:
                self.timer = (self.timer[0] + e.args[0], self.timer[1])


@dataclass(frozen=True)
class Match:
    """A traced command matched to the timeline's op of the same site: the site (file, offset), the token, the
    timeline's op names at the site, its frame on our clock, its start (ms) on the reference's clock and the instant
    that stands for (`Event.instant`, ruling W3-R39), whether a voice paced the interval before it, the sound and
    picture load time the reference spent before it (the load-latency adaptation, rulings W3-R15 (2), W3-R16),
    whether the state its site met is one the
    whole-game replay never reaches (W3-R17 (4)), the carried shift (ms) in force there (`Shift`, ruling W3-R26 D: the
    reference's machinery taken out of its clock), whether the player's input ends it (a waiting message the
    reference ran with its auto advance off); `step` is the matched step's index in the run."""

    file: str
    off: int
    token: int
    ops: tuple[str, ...]
    ours_frame: int
    ref_ms: int
    ref_at: Fraction
    voiced: bool
    load_ms: int = 0
    stub: bool = False
    shift: Fraction = Fraction(0)
    manual: bool = False
    step: int = 0
    # a choice's wait for the player: the frame its options are up in on our clock and the frame the reference's
    # input wait starts in on its adjusted clock, then the frames of the input on both (ruling W3-R55 M2) and how far
    # into its frame the reference's input came on its adjusted clock (us; ruling W3-R57)
    wait: tuple[int, int, int, int, int] | None = None

    @property
    def ref_frame(self) -> int:
        """The reference's frame the command runs in on its adjusted clock (its start's instant less the shift)."""
        return frame_of(self.ref_at - self.shift)


# The voice tolerance (testing.md T-TRACE: voice ends within a grain) and the bound of the reference's own end past a
# deadline (ruling W3-R43 B2: a grain and a frame), ms
VOICE_TOLERANCE = gt.CHECK_T_TRACE_VOICE_END_TOLERANCE_GRAINS * Fraction(str(params.RUNTIME_AUDIO_PARAMS_GRAIN_MS))
LATE_BOUND = Fraction(str(params.RUNTIME_AUDIO_PARAMS_GRAIN_MS)) + GRID
# The waits that end at an absolute deadline (ruling W3-R23): a sound effect's wait (0x1a3) and a voice's (0x1a7) at
# their sound's end, the timer's (0x113) at its base plus its time, a voiced message's auto advance after its voice.
SE_WAIT, VOICE_WAIT, TIMER_BASE, WAIT_UNTIL = 0x1A3, 0x1A7, 0x112, 0x113
SE_CHANNEL, VOICE_CHANNEL = 16, 24  # the engine's first channel of the sound effects and of the voices (se_play)


def match(
    evs: list[Event],
    steps: list[tl.Step],
    lookahead: int = 400,
    sounds: Mapping[tuple[str, int], Fraction] | None = None,
    shift: Shift | None = None,
) -> tuple[list[Match], int]:
    """The trace's commands matched in order to the steps of the same site (unit, source offset) within `lookahead`
    steps; the commands left unmatched (no op at the site: folded, refused, or another path) are counted. A site
    whose object op met a state the whole-game replay never reaches there (`Step.stub`) is marked. The reference's
    clock is adjusted by the carried shift (`shift`, a fresh one when None: `Shift(sounds)`)."""
    shift = Shift(sounds or {}) if shift is None else shift
    firsts: list[tuple[str, int, int, list[str], list[bool]]] = []  # (unit, src, step index, ops, stub marks)
    for k, st in enumerate(steps):
        if st.src is None:
            continue
        if firsts and firsts[-1][0] == st.unit and firsts[-1][1] == st.src and steps[k - 1].src == st.src:
            firsts[-1][3].append(st.op)
            firsts[-1][4].append(st.stub)
            continue
        firsts.append((st.unit, st.src, k, [st.op], [st.stub]))
    out: list[Match] = []
    unmatched = j = loaded = 0
    ns: list[int | None] = []  # per command: the index in `firsts` it matched
    for e in evs:
        ns.append(
            next((x for x in range(j, min(len(firsts), j + lookahead)) if firsts[x][:2] == (e.file, e.off)), None)
        )
        j = j if ns[-1] is None else ns[-1] + 1
    hits = [None if n is None else firsts[n][2] for n in ns]
    # the seen-flag hand-offs before each (W3-R31), on the session's way from the previous command on it (W3-R38: a
    # folded command's flag read on that way included, ruling W3-R53); their phase only between two commands on it
    # (W3-R43 M1)
    ways = seen.ways([(e.file, e.off) for e in evs], hits, [st.reads for st in steps])
    for e, n, hit, (way, known) in zip(evs, ns, hits, ways, strict=True):
        shift.gap(e, way, known)
        if n is not None and hit is not None:
            names, stubs = firsts[n][3], firsts[n][4]
            voiced = bool((sd := e.prim(START_DELAY)) and sd[:1] == (1,))
            manual = e.token == MSG and e.args[3:4] == (1,) and (e.prim(AUTO_ADVANCE) or (1,))[:1] == (0,)
            frame, start = steps[hit].frame, e.instant(e.t0)
            at = Match(e.file, e.off, e.token, tuple(names), frame, e.t0, start, voiced, loaded)
            out.append(replace(at, stub=any(stubs), shift=shift.s, manual=manual, step=hit))
        else:
            unmatched += 1
        loaded += e.load_ms
        levels = (
            ()
            if n is None or hit is None
            else tuple(r for st in steps[hit : hit + len(firsts[n][3])] for r in st.levels)
        )
        shift.feed(e, levels)
        own = (
            None
            if n is None or hit is None
            else next((st for st in steps[hit : hit + len(firsts[n][3])] if st.ready is not None), None)
        )
        if own is not None and own.ready is not None and (cw := choice_wait(e)) is not None:
            up, got = (e.instant(t) - shift.in_force(t) for t in cw)  # its panel reads the input at a pass (W3-R57)
            into = math.ceil((got - frame_of(got) * GRID) * 1000)
            chosen = own.end if own.chosen is None else own.chosen
            out[-1] = replace(out[-1], wait=(own.ready, frame_of(up), chosen, frame_of(got), into))
    return out, unmatched
