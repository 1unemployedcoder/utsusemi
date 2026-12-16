# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (OBJ_SET's `free` and `start`, OBJ_REMOVE's `free`, the transitions'
# `frees`), script.md section 5 (hand-off yields and the presents rule).
"""Pass 4's passes of the original's own threads the runtime counts (`effects`, `timeline`; rulings W3-R24, W3-R25,
W3-R34): a hand-off yield of the script is one pass of those threads, which ends at the next vblank when it presents
and at once when it does not; while the script waits otherwise, the threads pass once per vblank of a step that
presents, and at once, as often as they have work, when nothing presents.

- The animation queue (the original's animation manager): `free` and `start` messages posted by the ops, taken one
  per pass in order; a free of a running animation takes two passes and ends the animation in the second; a start
  begins its flipbook in the pass that takes it.
- A flipbook's pattern falling due (its interval after the pass that started it, `Pacing.flipbooks`) is a present.
- While the particle layer is shown every pass presents (its own redraw, `PARTICLE_REDRAWS`); while the rain layer
  exists a pass presents when a multiple of its redraw interval of the session's clock fell since the vblank before
  it (the original's frame driver redraws it on its engine clock, ruling W3-R40); the oracle's session takes the
  reference's redraws instead, each anchored at a traced command (`clock.Pacing.rain_dues`).
- A removal's record (OBJ_REMOVE with `free`): taken in the first pass after its op; after its fade it posts its
  object's free, waits a pass and then while the object's animation runs, then frees the object (a present) and ends
  (the reference runs a pass at the same instant after a thread ends: the record's clear is that pass's).
- The background's frame sequence (BG_SEQ, ruling W3-R59): the original's movie manager anchors it at its first pass
  after the op wrote its record (the op's virtual start) and shows frame k at its first pass at or after the anchor
  plus floor(k x 1000 / fps) ms, a present (census 36ac01ac8e749915:19-36, :69), the cumulative
  whole-ms frame lengths the game's procedure makes from the sequence's rate (e015f21ba7b8b23e:1214-1223);
  the oracle's session runs its own sequences likewise (ruling W3-R62: the runtime's rule is what the oracle checks)
  and checks the reference's sequences against its own rate (`seq_fit`)."""

from __future__ import annotations

from bisect import bisect_left, bisect_right, insort
from collections.abc import Iterable, Iterator
from itertools import pairwise

from ..common import ConverterError
from ..gen import ops as g
from .clock import Grid, Pacing
from .presents import STEPS, TICKS, Request, end_step, linear
from .session import ENDLESS, SHAKE, Session

FREE, START = 0, 1  # the kinds of the animation queue's messages
# The particle layer redraws itself every 8 ms while it is shown (the game's particle program sets the layer's
# automatic redraw and its tick to 1000 / 125 ms, census 98c81858e96a6256:41, :43; analysis note A-14
# section 3.1), less than a frame: every pass of the threads presents then (the auto traces: one present per frame
# over every wait while it ran; ruling W3-R37). The rain redraws on its own slower schedule (`rain_redraws`).
PARTICLE_REDRAWS = int(g.Target.PARTICLES)
# A pass of the reference comes at most a frame of its grid (1000 / 60 ms, rounded up) after the one before (`seq_fit`)
REF_FRAME_MS = 17

# The threads' states a save taken in a resumable op's wait carries, counted by `Threads.saved` (`starts`: all such)
SAVED = ("starts", "removal", "queue", "flipbook", "grid", "rain", "sequence", "presented")

__all__ = ["FREE", "SAVED", "START", "Removal", "Threads"]


class Removal:
    """A removal's record (an accumulator): taken by the first pass after its op, its fade's end (us), whether it
    has posted its object's free."""

    __slots__ = ("fade_end", "posted", "taken")

    def __init__(self, fade_end: int) -> None:
        self.taken = False
        self.fade_end = fade_end
        self.posted = False


class ThreadsError(ConverterError):
    """An input of the oracle's session that the session's own rule does not fit (the reference's rain redraws off
    its rain's grid, ruling W3-R55 M1)."""


class Threads:
    """The threads' side of `effects.Effects` (a mixin): the grid and the pacing (the flipbooks' intervals)."""

    grid: Grid
    pacing: Pacing

    def presents(self, s: Session, t: int, dry: bool = False) -> bool:
        """Whether the original's pass of its threads at the virtual time `t` presents (script.md section 5): something
        drawn since the vblank before `t`, a running effect's request since the threads' previous pass (`requested`,
        analysis note A-16, ruling W3-R49), a scroll, the particle layer shown (`PARTICLE_REDRAWS`), the rain layer's
        redraw since that vblank (`rain_redraws`) or a flipbook's pattern falling due since it (ruling W3-R34); while
        a screen quake runs no pass presents and a request then presents at the first pass after it (`held`). `dry`:
        only the answer, the requesters and the quake's hold left as they are (a save's step-present bit, `saved`)."""
        since, q = self.grid.time(self.grid.frame(t)), s.quake
        if q is not None and t >= q[1]:  # the first pass after a quake: what it held
            since = min(since, q[0])
        asked = self.requested(s, t, since, dry)  # it steps the requesters: always, but for a dry answer
        out = asked or s.drawn >= since or bool(s.scrolls) or PARTICLE_REDRAWS in s.layers
        out = out or self.rain_redraws(s, since, t) or self.flipped(s, since, t) or self.seq_frames(s, since, t)
        if dry:
            return out if q is None or t < q[0] else False if t < q[1] else out or s.held
        return self.held(s, t, out)

    @staticmethod
    def flipped(s: Session, since: int, t: int) -> bool:
        """Whether a flipbook's pattern fell due since the vblank `since` up to `t` (ruling W3-R34)."""
        return any(t >= t0 and t0 + ((t - t0) // iv * iv if iv > 0 else 0) >= since for t0, iv in s.anims.values())

    @staticmethod
    def seq_frames(s: Session, since: int, t: int) -> bool:
        """Whether a frame of a running frame sequence fell due since the vblank `since` up to `t` (`seq_due`)."""
        return any((due := seq_due(q, t)) is not None and due >= since for q in s.seqs)

    def requested(self, s: Session, t: int, held: int | None = None, dry: bool = False) -> bool:
        """Whether a running effect requests a present in the threads' pass at `t` (`presents.Request`: each by its own
        rule, stepped since the previous pass, at most a frame before `t`, or since `held` where a quake held them);
        the requesters step here, and those that will request no more are dropped (`dry`: neither)."""
        lo = max(s.stepped, self.grid.time(self.grid.frame(t - 1)) - 1)
        lo = lo if held is None else min(lo, max(s.stepped, held - 1))
        s.stepped = s.stepped if dry else max(s.stepped, t)
        factor, out, done = self.pacing.factor or linear, False, []
        for key, r in s.requests.items():
            end = s.ends.get(key)
            after = None if end is None else self.after_end(r, end)
            if end is None or (r.over(lo, end) and (after is None or lo >= after)):
                done.append(key)  # its effect was cleared, or it has taken its last step (and its runner's present)
            elif not out and lo < t:
                out = r.requested(max(lo, s.taken.get(key, lo)), t, end, factor) or (
                    after is not None and lo < after <= t
                )
        for key in () if dry else done:
            del s.requests[key]
            s.taken.pop(key, None)
        return out

    def after_end(self, r: Request, end: int) -> int | None:
        """Where the runner of a change that ran to its end presents once more (`Request.after`: the bust-shot
        controller in the pass its path wait returns in, the pass after its end step's): its path steps its progress,
        so its end step presented and the next pass is the next vblank, after the first at or after the end step
        (`presents.end_step`); a pass of that step presents. None for any other change."""
        step = end_step(r, end) if r.after and end == r.natural else None
        return None if step is None else self.grid.yields(self.grid.at(step))

    def take(self, s: Session, t: int) -> None:
        """A wait of the original's that ends at `t` in a primitive's end step (a WAIT_FX, a removal's record running
        on past its fade) returns in the pass after that step's, which presented and took the running effects' steps
        up to `t`: the level changes request nothing for them any more, and an effect that ended by then nothing at
        all; one still running steps on at the next pass (the primitive overrun, testing.md T-TRACE, takes the pass
        out of the reference's clock; analysis note A-16 section 2.1). A quake holds them for the first pass after
        it."""
        if s.quake is not None:
            return
        for key, rq in list(s.requests.items()):
            end = s.ends.get(key)
            ended = end is not None and end != ENDLESS and end <= t
            after = self.after_end(rq, end) if ended and end is not None else None
            if rq.kind == STEPS or (after is not None and after > t):  # a runner's present after it still comes
                s.taken[key] = max(s.taken.get(key, t), t)
            elif ended:
                del s.requests[key]

    @staticmethod
    def held(s: Session, t: int, out: bool) -> bool:
        """A screen quake holds every present from its start to its end; a request meanwhile presents at the first
        pass after it (analysis note A-16 section 2.5)."""
        q = s.quake
        if q is None or t < q[0]:
            return out
        if t < q[1]:
            s.held = s.held or out
            return False
        out, s.held, s.quake = out or s.held, False, None
        return out

    def rain_redraws(self, s: Session, since: int, t: int) -> bool:
        """Whether the rain layer redrew since the vblank `since` up to `t` (ruling W3-R40): at the latest multiple of
        its redraw interval at or before `t`, while it exists; in the oracle's session, at one of the reference's
        redraws given on this session's clock (`Pacing.rain_dues`)."""
        if self.pacing.rain_dues is not None:
            k = bisect_left(s.rain_dues, since)
            return k < len(s.rain_dues) and s.rain_dues[k] <= t
        if s.rain is None or s.rain[1] <= 0:
            return False
        start, interval, until = s.rain
        due = t // interval * interval
        return due >= max(since, start) and (until == ENDLESS or due < until)

    def next_present(self, s: Session, t: int) -> int | None:
        """The first time after `t` at which a source falls due that makes a pass of the threads present (a running
        effect's next request, the rain's redraw, a flipbook's pattern; while a screen quake runs, its end) or a
        removal's record has work (its fade's end), None when none: where a run of silent passes ends (`textpoll`)."""
        out = [r.fade_end for r in s.removals.values() if r.fade_end > t]
        factor = self.pacing.factor or linear
        for key, rq in s.requests.items():
            end = s.ends.get(key)
            nxt = (
                None if end is None else rq.next_at(t, end, factor, s.shakes.get(key[0]) if rq.kind == TICKS else None)
            )
            after = None if end is None else self.after_end(rq, end)
            out += ([] if nxt is None else [nxt]) + ([after] if after is not None and after > t else [])
        if self.pacing.rain_dues is not None:
            k = bisect_right(s.rain_dues, t)
            out += s.rain_dues[k : k + 1]
        elif s.rain is not None and s.rain[1] > 0:
            start, interval, until = s.rain
            due = max(start, (t // interval + 1) * interval)
            due = -(-due // interval) * interval
            out += [due] if until == ENDLESS or due < until else []
        out += [t0 if t < t0 else t0 + ((t - t0) // iv + 1) * iv for t0, iv in s.anims.values() if iv > 0]
        out += [d for d in (seq_next(sq, t) for sq in s.seqs) if d is not None]
        q = s.quake
        if q is not None and q[0] <= t < q[1]:  # held to its end
            out = [max(x, q[1]) for x in out] + ([q[1]] if s.held else [])
        return min(out, default=None)

    def dues_anchor(self, s: Session, site: tuple[str, int], n: int, t: int) -> None:
        """The oracle's rain redraws anchored at the `n`-th run of the command at `site`, starting at `t`: each so many
        vblanks after the one `t` falls in, at its offset into that frame (`Pacing.rain_dues`); each is checked
        against this session's own rain (`rain_fit`), and redraws an earlier command anchored that this session's
        rain never met fail (`ThreadsError`)."""
        dues = self.pacing.rain_dues
        got = dues.get(site, {}).get(n, ()) if dues is not None else ()
        for frames, offset, _ in got:
            insort(s.rain_dues, self.grid.time(self.grid.frame(t) + frames) + offset)
        if got:
            if s.rain_pending:
                raise ThreadsError(
                    f"the reference's rain redraws at {s.rain_pending[0]} ms of its clock, this session's rain is off"
                )
            s.rain_pending = tuple(sorted(ms for _, _, ms in got))
            self.rain_fit(s)

    def rain_fit(self, s: Session) -> None:
        """The reference's redraws anchored last (`Session.rain_pending`, ms of its engine clock) against this
        session's own rain once it runs (ruling W3-R55 M1: the runtime redraws at the multiples of its RAIN's `redraw`
        on the engine clock): each at a multiple of that interval and each after the first one interval after the one
        before (the redraws of one command, between which the reference's rain ran on), else `ThreadsError`."""
        if s.rain is None or not s.rain_pending:
            return
        interval, ms = s.rain[1], s.rain_pending
        if (
            interval <= 0
            or any(d * 1000 % interval for d in ms)
            or any((b - a) * 1000 != interval for a, b in pairwise(ms))
        ):
            raise ThreadsError(
                f"the reference's rain redraws at {ms[0]} ms of its clock and {len(ms)} times in a command, off this "
                f"session's rain grid of {interval} us (its RAIN's redraw)"
            )
        s.rain_pending = ()

    def thread_pass(self, s: Session, t: int) -> tuple[bool, bool]:
        """One pass of the original's threads at `t`, after the script's turn: the animation queue's message, the
        removal records and their threads; whether it presents and whether it changed anything."""
        changed = False
        if s.queue:
            kind, obj, interval = s.queue[0]
            changed = True
            if kind == FREE and obj in s.anims and not s.freeing:
                s.freeing = True  # the first of a running animation's two passes
            else:
                s.queue.pop(0)
                s.freeing = False
                if kind == FREE:
                    s.anims.pop(obj, None)
                else:
                    s.anims[obj] = (t, interval)
                    s.started.add(obj)
        for obj, r in list(s.removals.items()):
            if not r.taken:
                r.taken = changed = True
            if r.fade_end > t:
                continue
            if not r.posted:  # its thread runs on past its fade, in the pass after the fade's end step's (`take`)
                s.queue.append((FREE, obj, 0))
                self.take(s, t)
                r.posted = changed = True
            elif obj not in s.anims:
                self.deleted(s, obj, t)
                del s.removals[obj]
                changed = True
        return self.presents(s, t), changed

    @staticmethod
    def deleted(s: Session, obj: int, t: int) -> None:
        """A removal frees its object at `t` (a present): its picture goes, its endless motions with it."""
        s.hide(obj, t)
        s.scrolls.discard(obj)
        for k, e in s.ends.items():
            if k[0] == obj and e == ENDLESS:
                s.ends[k] = s.effects[k] = t
        s.drawn = max(s.drawn, t)

    def pass_yield(self, s: Session, t: int) -> int:
        """One hand-off yield of the script at `t`: its pass of the threads, then the next vblank when that pass
        presents, else `t`."""
        pres, _ = self.thread_pass(s, t)
        t = self.grid.yields(t) if pres else t
        s.threads_at = t
        return t

    def loop_yield(self, s: Session, t: int) -> int:
        """One hand-off yield of a loop of the script on its threads' state (a record, the animation queue): its pass,
        then the next vblank when that pass presents; at once when the pass changed something, else at the next time a
        source falls due (`next_present`: until then the threads' passes change nothing; none: the next vblank)."""
        pres, changed = self.thread_pass(s, t)
        if pres:
            t = self.grid.yields(t)
        elif not changed:
            nxt = self.next_present(s, t)
            t = self.grid.yields(t) if nxt is None else nxt
        s.threads_at = t
        return t

    def catch_up(self, s: Session, t: int) -> None:
        """The passes of the threads before `t` while the script waited (from `Session.threads_at`): one per vblank
        while a pass presents, at once while they have work and nothing presents, the next at a removal's fade end
        when that is all they wait for."""
        x = s.threads_at
        while x < t and (s.queue or s.removals):
            pres, changed = self.thread_pass(s, x)
            if pres:
                x = self.grid.yields(x)
            elif not changed:
                x = min([t, *(r.fade_end for r in s.removals.values() if r.fade_end > x)])
        s.threads_at = t

    def stop_removal(self, s: Session, obj: int, t: int, untaken: int) -> int:
        """A stop of `obj`'s motion meeting its removal's record: an untaken one ends in `untaken` hand-off yields and
        the object is not freed; a taken one holds the stop until the record has ended (OBJ_SET's doc)."""
        r = s.removals.get(obj)
        if r is None:
            return t
        if not r.taken:
            del s.removals[obj]
            return self.handoff(s, t, untaken)
        while obj in s.removals:
            t = self.loop_yield(s, t)
        s.hold(t, [(s.began[("removal", obj)], t)])  # a wait on an earlier op's removal (the preload plan's bound)
        return t

    def free_animations(self, s: Session, objs: Iterable[int], t: int) -> int:
        """Frees of `objs`' animations posted to the queue: one hand-off yield, then hand-off yields while any of
        them runs (OBJ_SET's `free`, the transitions' `frees`)."""
        objs = list(objs)
        s.queue.extend((FREE, k, 0) for k in objs)
        t = self.pass_yield(s, t)
        while any(k in s.anims for k in objs):
            t = self.loop_yield(s, t)
        return t

    def start_animation(self, s: Session, obj: int, interval: int, t: int) -> int:
        """A flipbook's start posted to the queue (OBJ_SET's `start`): hand-off yields until the queue has taken it,
        resuming in the pass that takes it when messages were ahead of it."""
        s.queue.append((START, obj, interval))
        t = self.pass_yield(s, t)
        while obj not in s.started:
            if s.queue[0] == (START, obj, interval) and not s.freeing:
                self.thread_pass(s, t)
                s.threads_at = t
                break
            t = self.loop_yield(s, t)
        s.started.discard(obj)
        return t

    def saved(self, s: Session, t: int) -> Iterator[str]:
        """The states of the original's own threads a save taken in the wait of a resumable op starting at `t` must
        carry as of that start (formats.toml save `scene` and `position`; rulings W3-R43 M2, W3-R47): `starts` for
        every such op, `removal` (a removal's record), `queue` (the animation queue's messages), `flipbook` (a running
        flipbook's anchor), `grid` (a running shake or sway: the motion manager's tick grid's phase) and `rain` (the
        rain layer's redraws), `sequence` (a running frame sequence's anchor), each on the session's clock, and
        `presented` where the op's step presents at its start
        (the save's step-present bit, ruling W3-R55 M6: a MSG's first typing poll waits for the next vblank then)."""
        yield "starts"
        yield from ("presented",) if self.presents(s, t, dry=True) else ()
        yield from ("removal",) if s.removals else ()
        yield from ("queue",) if s.queue else ()
        yield from ("flipbook",) if s.anims else ()
        if any(k[1] == SHAKE and (e == ENDLESS or e > t) for k, e in s.effects.items()):
            yield "grid"
        if s.rain is not None and (s.rain[2] == ENDLESS or s.rain[2] > t):
            yield "rain"
        if any(until == ENDLESS or until > t for _, _, until in s.seqs):
            yield "sequence"

    def handoff(self, s: Session, t: int, n: int) -> int:
        """The end of `n` hand-off yields from `t` (each a pass of the threads, `pass_yield`)."""
        for _ in range(n):
            t = self.pass_yield(s, t)
        return t

    def seq_anchor(self, s: Session, site: tuple[str, int], n: int) -> None:
        """The reference's frame sequence the `n`-th run of the command at `site` starts, which the oracle's session
        checks at its BG_SEQ (`Pacing.seq_anchors`)."""
        anchors = self.pacing.seq_anchors
        s.seq_given = anchors.get(site, {}).get(n) if anchors is not None else None

    def seq_start(self, s: Session, fps: int, t: int) -> None:
        """A BG_SEQ's frame sequence from its op's virtual start `t` at `fps` frames per second; in the oracle's
        session the reference's sequence its command started, which must fit that rate (`seq_fit`)."""
        given, s.seq_given = s.seq_given, None
        if given is not None:
            seq_fit(fps, *given)
        s.seqs.append((t, fps, ENDLESS))

    @staticmethod
    def seq_end(s: Session, t: int) -> None:
        """The running frame sequences end at `t` (us: a transition's start, or the end of the fade of the background
        change that replaced them; census 20248512667d12f9:218-224, e015f21ba7b8b23e:50-54,
        :93, :160-172)."""
        s.seqs = [(a, f, t if until == ENDLESS or until > t else until) for a, f, until in s.seqs]


def seq_due(q: tuple[int, int, int], t: int) -> int | None:
    """The time (us) of the latest frame of the frame sequence `q` (anchor us, frames per second, until us) due at or
    before `t`, frame k at the anchor plus floor(k x 1000 / fps) ms, k from 1, before its end; None: none."""
    anchor, fps, until = q
    if t < anchor or fps <= 0:
        return None
    ms = (t - anchor) // 1000
    k = -(-fps * (ms + 1) // 1000) - 1  # the largest k whose floor(k x 1000 / fps) is at most ms
    due = anchor + 1000 * k // fps * 1000
    return due if k >= 1 and (until == ENDLESS or due < until) else None


def seq_next(q: tuple[int, int, int], t: int) -> int | None:
    """The time (us) of the first frame of the frame sequence `q` due after `t` (`seq_due`); None: none."""
    anchor, fps, until = q
    if fps <= 0:
        return None
    ms = max(t - anchor, 0) // 1000
    k = max(1, -(-fps * (ms + 1) // 1000))
    due = anchor + 1000 * k // fps * 1000
    while due <= t:
        k += 1
        due = anchor + 1000 * k // fps * 1000
    return due if until == ENDLESS or due < until else None


def seq_fit(fps: int, anchor: int, decodes: tuple[int, ...], presents: tuple[int, ...]) -> None:
    """The reference's frame sequence (its anchor and its frames' decodes and presents after it, ms of its engine clock)
    against the rate `fps` (ruling W3-R59): its movie manager decodes frame k in its first pass at or after its due, the
    anchor plus floor(k x 1000 / fps) ms, and presents it in its next pass, so each decode lies from its due to a frame
    of the reference's grid after it and each present after its decode by at most a frame, else `ThreadsError`; the
    dues are the session's own (`seq_next` from the reference's anchor: the runtime's rule is what is checked, ruling
    W3-R62)."""
    q, at = (anchor * 1000, fps, ENDLESS), anchor * 1000
    for k, d in enumerate(decodes, 1):
        nxt = seq_next(q, at)
        if nxt is None:
            raise ThreadsError(f"the reference's frame sequence has a frame {k}, this session's at {fps} none")
        at, due = nxt, nxt // 1000
        shown = presents[k - 1] if k <= len(presents) else d + 1
        if not (due <= d < due + REF_FRAME_MS and d < shown <= d + REF_FRAME_MS):
            raise ThreadsError(
                f"the reference's frame sequence decodes frame {k} at {d - anchor} ms after its anchor and presents it "
                f"{shown - d} ms later, off its rate's due at {due - anchor} ms ({fps} frames per second)"
            )
