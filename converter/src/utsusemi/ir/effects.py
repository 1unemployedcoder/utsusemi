# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (each effect op's duration operands), render.md sections 2-3 (the time
# rule, the commit protocol, effect lifetimes and conflicts), script.md section 5 (the VM clock).
"""Pass 4's effects (`timeline`): what each op starts on its target, when it ends, and the commits and waits on
them, on the virtual clock (`clock.Grid`).

Effects (render.md section 3.2): an op starts an effect on its target (an object per property: `tween_props`, the
picture, `OBJ_SET` all of them; the background, the scene, the window, the screen and each effect layer as a
whole) from its virtual start that ends at its duration (a shake: at the motion manager's pass that applies its last
tick, its ticks on the manager's grid, `shake_grid`, ruling W3-R45); a new effect on a running one's target and
property ends it at once. A staged op's effect
starts when its batch applies. An `OBJ_XFADE` with `only_shown` on an object that shows nothing does nothing; a staged
change that draws nothing (its object shows nothing) is held for its commit's wait only (ruling W3-R44).

- `COMMIT_FADE` / `COMMIT_RULE` / `COMMIT_MOVE`: the transition's time from the op's virtual start (a two-half move's
  hold at the turn added); the batch applies at the vblank after the op's step (render.md section 3.1), so the
  staged effects start there; first the objects whose sort key is below its `clear_below` are freed at once (their
  effects end, their pictures go) and their staged changes other than `OBJ_SET` dropped, and the particle and rain
  layers and the magnify or diffusion layer are deleted (after the sweep, with the batch). The original's tween
  primitive presents its end state and returns on that boundary, also without time (skip mode, the effect gate, a
  zero time): each tween of the procedure (`HALVES`: a two-half move runs one per half, each half's time half the
  op's, the hold between them) ends no sooner than the first vblank after its start (rulings W3-R33, W3-R34).
- A layer fade or a filter (`PRESENTS`: the ops whose original procedure fades its layer with the engine's layer
  fade or its filter) likewise presents its end state at the first vblank after the op's virtual start, whatever its
  time: a `WAIT_FX` on that layer ends no sooner, in skip mode too (ruling W3-R34). An op that would change nothing
  (`LAYER_ON`, `LAYER_OFF`: the particles or the rain started while they run, a layer stopped while it is not shown)
  starts no effect and presents nothing, as the original's procedure does nothing then. A layer's removal that holds
  its original procedure's fixed waits (`HELD`: the blur's, the magnify's or diffusion's, the filter's) holds its
  `lead` before its fade, waits for the fade as a `WAIT_FX` on its layer does and holds its `tail` after it, only when
  its layer is shown (the procedure tests that first): it is its own wait (ruling W3-R61). `COMMIT_NOW` with
  `after_running` first waits until the running effects of the objects its batch changes end (not a shake, a sway
  or a looping track; a yield loop: the first vblank at or after), applies the batch then (drawn there only when one
  of its changes has no time: the original's bust-shot controller presents such a change at once, while a timed one
  only starts its path or tween, whose first step requests in the pass after, analysis note A-16 sections 2.1, 2.2)
  and, with its wait flag, waits until its tail frame yields after the end of the effects the batch started (a change
  without time: after it applies; an empty batch: no wait); a batch whose changes all draw nothing, one hand-off
  yield: the original stages each slot's record whatever it shows, its controller returns at once on an empty slot
  and the motion manager clears the record in its next pass (ruling W3-R44).
- A hand-off yield (`handoff`: the original hands a change to one of its own threads, the motion, animation or music
  manager, and yields until that thread has taken it or reported back; ruling W3-R24) takes one pass of the
  original's threads, which waits for the vertical blank only when it presents: it ends at the next vblank when
  something was drawn since the vblank before it (`Session.drawn`: a change's own draw, a fade's last step) or a
  running effect requests a present (`presents`, analysis note A-16), else at once.
- `WAIT_FX`: until every effect running on its target ends (with `polled`: the first vblank at or after, at least
  one yield; a shake: the vblank after the pass that ends it, ruling W3-R45) and its layers' end states are
  presented (`PRESENTS`; skip mode ends the rest at once); an endless effect, a looping track or a shake without a
  count, does not hold it: such a wait ends by a click or skip only,
  which auto mode does not give, so the wait is listed and passed. On an object whose removal's record runs
  (`threads`) it holds hand-off yields until the record has ended, in skip mode too (ruling W3-R36); with `record`
  (a path move's wait on its motion record) skip mode does not end it either: with no time, at its first yield
  (ruling W3-R37)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import replace
from fractions import Fraction

from ..gen import ops as g
from . import model as ir
from .clock import Grid, Pacing, Ticks, us
from .placement import Placements
from .presents import TICKS, Request
from .session import (
    ALL_PROPS,
    ENDLESS,
    PICTURE,
    SHAKE,
    Session,
    as_int,
    flag_of,
    props_of,
)
from .threads import Removal, Threads

OBJECT_STOPS = frozenset({"OBJ_SET", "OBJ_TWEEN", "OBJ_REMOVE", "OBJ_TRACK", "OBJ_SCROLL"})  # the ops with `stop`
# The moves whose procedure runs its tween in two halves, each presenting its end at no time (census
# 20248512667d12f9:368-411, 0x284's modes 3-4 and 5-6: a tween call per half, :377, :386, :399, :408; the
# other modes one call, :337, :364, :416)
HALVES = frozenset({int(g.Move.ZOOM_THROUGH), int(g.Move.PAGE_FLIP)})
# The ops whose original procedure fades its layer with the engine's layer fade, which presents its end state and
# returns on that boundary whatever its time (census e015f21ba7b8b23e:90, :167, the background;
# 84ee5e219b1e0fa0:329, :355, :377, :492, the blur, magnify and diffusion; :548, the filter's removal;
# :604, :614, the particles; :761, :767, the rain), or shows its filter through the layer's record (:502-524)
PRESENTS = frozenset(
    {
        "BG_FADE",
        "BG_RULE",
        "BG_SEQ",
        "BLUR",
        "BLUR_OFF",
        "MAGNIFY",
        "MAGNIFY_OFF",
        "DIFFUSE",
        "DIFFUSE_OFF",
        "FILTER",
        "FILTER_OFF",
        "PARTICLES",
        "PARTICLES_OFF",
        "RAIN",
    }
)
# The ops that start a layer only while it does not run (the particles, :600; the rain, :750) and the ones that stop
# it only while it is shown (the blur, :352; magnify and diffusion, :489; the filter, :545; the particles, :612; the
# rain, :750); a `RAIN` is the one or the other by its `on`
LAYER_ON = frozenset({"PARTICLES"})
LAYER_OFF = frozenset({"BLUR_OFF", "MAGNIFY_OFF", "DIFFUSE_OFF", "FILTER_OFF", "PARTICLES_OFF"})
# The removals whose procedure waits its fixed time before and after its layer fade, inside its test that the layer is
# shown (:352-356, :489-493, :545-549; ruling W3-R61): their op holds the two waits and its fade, only on a shown layer
HELD = frozenset({"BLUR_OFF", "MAGNIFY_OFF", "DIFFUSE_OFF", "FILTER_OFF"})
_LAYER_OF = {
    "BG_FADE": int(g.Target.BACKGROUND),
    "BG_RULE": int(g.Target.BACKGROUND),
    "BG_SEQ": int(g.Target.BACKGROUND),
    "FILTER": int(g.Target.FILTER),
    "FILTER_OFF": int(g.Target.FILTER),
    "BLUR": int(g.Target.BLUR),
    "BLUR_OFF": int(g.Target.BLUR),
    "MAGNIFY": int(g.Target.MAGNIFY),
    "MAGNIFY_OFF": int(g.Target.MAGNIFY),
    "DIFFUSE": int(g.Target.DIFFUSION),
    "DIFFUSE_OFF": int(g.Target.DIFFUSION),
    "PARTICLES": int(g.Target.PARTICLES),
    "PARTICLES_OFF": int(g.Target.PARTICLES),
    "RAIN": int(g.Target.RAIN),
    "QUAKE": int(g.Target.SCREEN),
    "COMMIT_FADE": int(g.Target.SCENE),
    "COMMIT_RULE": int(g.Target.SCENE),
    "COMMIT_MOVE": int(g.Target.SCENE),
}


class Effects(Threads):
    """The effect side of `timeline.Timeline` (a mixin): the grid the session runs on, the pacing (the tracks'
    lengths), the waits only a click or skip would end, and the passes of the original's threads (`threads`)."""

    grid: Grid
    pacing: Pacing
    endless_waits: list[tuple[str, int]]
    skip: int  # skip mode's frames per page (0: auto mode)
    placements: Placements | None  # the placement check's observer (None: not checked)

    def gate(self, t: int) -> int:
        """A visual op's time `t` (us) through the effect gate (script.md section 5): zero when skipping."""
        return 0 if self.skip and t != ENDLESS else t

    def effects(self, s: Session, o: ir.Op) -> Iterator[tuple[int, int, int]]:
        """The (target, property, duration in us) of the effects an op starts."""
        n = o.name
        names = [x.name for x in o.spec.fixed]
        if "obj" in names and n != "WAIT_FX":
            yield from self.object_effects(s, o)
            return
        if n == "SHAKE":
            target, ms = as_int(o["target"]), self.shake_ms(s, o)
            if target >= g.LIMITS["objects"] or target in s.shown:  # an object that shows nothing is not shaken
                ticks = s.shakes[target] = self.shake_grid(s, us(as_int(o["tick"])))
                yield target, SHAKE, ENDLESS if ms is None else max(0, self.manager_end(s, ticks.last(us(ms))) - s.t)
        elif n == "SHAKE_STOP":
            target = as_int(o["target"])
            end = self.settle_end(s, target, Fraction(s.value(o["settle"])))
            if end is not None:  # nothing running: nothing to settle, no time
                yield target, SHAKE, max(0, end - s.t)
        elif n in ("XFORM", "TINT"):
            yield as_int(o["target"]), 0x80 if n == "TINT" else 0x100, us(s.value(o["time"]))
        elif n == "QUAKE":
            # the last step is the end (the op's doc): (frames x cycles - 1) steps
            yield int(g.Target.SCREEN), 0, us(max(0, as_int(o["frames"]) * as_int(o["cycles"]) - 1) * as_int(o["step"]))
        elif n in _LAYER_OF and "time" in names and not n.startswith("COMMIT"):
            if self.layer_changes(s, o, _LAYER_OF[n]):
                if n == "RAIN":
                    self.rain_layer(s, o)
                yield _LAYER_OF[n], 0, us(s.value(o["time"]))
        elif n in ("COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"):
            yield int(g.Target.SCENE), 0, us(s.value(o["time"]))

    @staticmethod
    def layer_changes(s: Session, o: ir.Op, target: int) -> bool:
        """Whether a layer op changes its layer (`LAYER_ON`, `LAYER_OFF`: not a start of one that runs or a stop of
        one not shown; every other layer op does), and the layer's state after it."""
        on = o.name not in LAYER_OFF and (o.name != "RAIN" or as_int(o["on"]) != 0)
        if (o.name in LAYER_ON or o.name in LAYER_OFF or o.name == "RAIN") and (target in s.layers) == on:
            return False
        (s.layers.add if on else s.layers.discard)(target)
        return True

    def held_lead(self, s: Session, o: ir.Op) -> int | None:
        """A `HELD` removal's fade start (us), after its `lead` (none in skip mode, which gives the original's fade no
        time and so its fixed waits none), and the original's threads' passes up to it; None when its layer is not
        shown: then it holds nothing (its doc)."""
        if o.name not in HELD or _LAYER_OF[o.name] not in s.layers:
            return None
        at = s.t = s.t + self.gate(us(as_int(o["lead"])))
        self.catch_up(s, at)
        return at

    def held_end(self, s: Session, o: ir.Op, at: int) -> int:
        """When a `HELD` removal whose fade started at `at` ends: its fade waited for as a `WAIT_FX` on its layer
        (no sooner than the vblank presenting its end state, `PRESENTS`), then its `tail` (none in skip mode)."""
        end = self._wait_fx_end(s, o, _LAYER_OF[o.name], at)
        self.take(s, end)  # it returns in the pass after its fade's end step's (`take`)
        return end + self.gate(us(as_int(o["tail"])))

    def rain_layer(self, s: Session, o: ir.Op) -> None:
        """A `RAIN` that changes the rain layer: started, it redraws from now at the multiples of its `redraw`; stopped,
        it keeps redrawing until its fade-out's end, when it is deleted (the op's doc, ruling W3-R40)."""
        if as_int(o["on"]):
            s.rain = (s.t, us(as_int(o["redraw"])), ENDLESS)
            self.rain_fit(s)  # the oracle's redraws against its own grid (ruling W3-R55 M1)
        elif s.rain is not None:
            s.rain = (s.rain[0], s.rain[1], s.t + self.gate(us(s.value(o["time"]))))

    def object_effects(self, s: Session, o: ir.Op) -> Iterator[tuple[int, int, int]]:
        """An object op's effects (render.md section 3.2: per property, the picture apart)."""
        n, obj = o.name, as_int(o["obj"])
        if n == "OBJ_SET":
            dur = us(s.value(o["fade"]))
            yield from ((obj, p, dur) for p in (*props_of(ALL_PROPS), PICTURE))
        elif n == "OBJ_TWEEN":  # an object that shows nothing takes its properties at once (render.md section 2)
            dur = us(s.value(o["time"])) if obj in s.shown else 0
            yield from ((obj, p, dur) for p in props_of(as_int(o["props"])))
        elif n == "OBJ_XFADE" and (obj in s.shown or not flag_of(o) & g.ObjFlags.ONLY_SHOWN):
            yield obj, PICTURE, us(s.value(o["time"]))
        elif n == "OBJ_REMOVE":  # nothing shown: nothing to fade
            yield obj, int(g.TweenProps.OPACITY), us(s.value(o["fade"])) if obj in s.shown else 0
        elif n == "OBJ_TRACK":
            track = o["track"]
            ms = self.pacing.tracks.get(track.identity, 0) if isinstance(track, ir.AssetRef) else 0
            dur = ENDLESS if ms is None else us(ms)
            yield from ((obj, p, dur) for p in props_of(ALL_PROPS))
        elif n == "SWAY":
            yield obj, SHAKE, ENDLESS

    def shake_ms(self, s: Session, o: ir.Op) -> Fraction | None:
        """When a SHAKE's last tick falls (None: never by itself), as its doc states: at the first tick of segment
        `count`, or of the segment whose decay leaves the amplitude's whole part zero; in ms after the grid point before
        its first tick (its ticks times `tick`)."""
        seg, count, decay = s.value(o["segment"]), as_int(o["count"]), as_int(o["decay"])
        a, j = as_int(o["amplitude"]) << 16, 0
        while not (count and j == count):
            a = a * (100 - decay) // 100
            if a >> 16 == 0:
                break
            if not count and not decay:
                return None
            j += 1
        return Fraction((j * seg + 1) * as_int(o["tick"]))

    def shake_anchor(self, s: Session, site: tuple[str, int], n: int, t: int) -> None:
        """The oracle's ticks of the shake the `n`-th run of the command at `site` starts at `t` (`Pacing.shake_ticks`):
        each so many vblanks after the one `t` falls in, at its offset into that frame; none: the session's grid."""
        given = self.pacing.shake_ticks
        got = given.get(site, {}).get(n) if given is not None else None
        k = self.grid.frame(t)
        s.given = tuple(self.grid.time(k + f) + off for f, off in got) if got else None

    def shake_grid(self, s: Session, step: int) -> Ticks:
        """A new shake's ticks (script.md section 5, ruling W3-R45): the motion manager ticks on its own grid, every
        `step` us of the session's clock from its start, and the pass of each VM step, at its vblank, applies every
        tick due since the previous step's (the first pass of a shake those due before its op too), so its first tick
        is the first after the previous vblank; the oracle's session takes the reference's own (`shake_anchor`)."""
        if s.given:
            return Ticks(s.given[0], step, s.given)
        since = self.grid.time(self.grid.frame(s.t) - 1) - s.origin
        return Ticks(s.origin + max(step, (since // step + 1) * step), step)

    def manager_end(self, s: Session, tick: int) -> int:
        """The vblank (us) whose step's pass of the motion manager applies the tick at `tick`: the first at or after it,
        not before the current step's."""
        return max(self.grid.time(self.grid.frame(s.t)), self.grid.at(tick))

    def settle_end(self, s: Session, target: int, settle: Fraction) -> int | None:
        """The vblank (us) whose pass ends a SHAKE_STOP's settling (SHAKE_STOP's doc: at the n-th tick of the running
        shake its step's pass applies on, n = floor(settle / tick), the first when n is zero; `shake_grid`); None when
        no shake runs."""
        run = s.effects.get((target, SHAKE))
        if run is None or (run != ENDLESS and run <= s.t) or target not in s.shakes:
            return None
        ticks = s.shakes[target]
        first = ticks.after(self.grid.time(self.grid.frame(s.t) - 1))
        n = max(math.floor(settle * 1000 / ticks.step), 1)
        return self.manager_end(s, ticks.at(first + n - 1))

    def start(
        self, s: Session, target: int, prop: int, at: int, dur: int, own: int | None = None, rq: Request | None = None
    ) -> None:
        """An effect from `at` for `dur` (us; `own`: the change's own duration where `dur` adds a hand-off tail), its
        present requests by `rq` (`presents.request`; none for a change without time, which its op's draw covers)."""
        key, change = (target, prop), dur if own is None else own
        s.taken.pop(key, None)
        s.began[key] = at
        s.effects[key] = ENDLESS if dur == ENDLESS else at + dur
        s.ends[key] = ENDLESS if dur == ENDLESS else at + change
        if rq is not None and change:  # a level change's time T in whole ms (its operand's)
            s.requests[key] = replace(rq, start=at, natural=s.ends[key], total=-(-change // 1000))
            if rq.kind != TICKS:  # the changes T-TRACE places on both clocks (testing.md T-TRACE, ruling W3-R59)
                s.fresh.append((target, s.requests[key]))
        else:
            s.requests.pop(key, None)
        if dur and target < g.LIMITS["objects"] and prop != SHAKE:
            s.moved[target] = at

    def stop_motion(self, s: Session, o: ir.Op) -> int:
        """When an immediate object op with `stop` meets its object running a motion (a timed change of its
        properties an earlier op started and not yet ended, a looping track, a scroll; not a shake or sway, not its
        picture), the motion ends where the original's manager ends it and the op holds its `stop` hand-off yields
        first, or its `stop_new` ones when that motion started in the op's own VM step (rulings W3-R26 E, W3-R27);
        else nothing. The time the op applies at."""
        now, obj = s.t, as_int(o["obj"]) if o.name in OBJECT_STOPS else -1
        if obj >= 0 and as_int(o["stop"]):  # a removal's record is its object's motion until it ends (W3-R34)
            now = s.t = self.stop_removal(s, obj, now, as_int(o["stop_new"]))
        if obj < 0 or not as_int(o["stop"]):
            if o.name == "OBJ_SCROLL":
                (s.scrolls.add if as_int(o["speed"]) else s.scrolls.discard)(obj)
                s.moved[obj] = now
            return now
        moving = [(obj, p) for p in props_of(ALL_PROPS) if (e := s.effects.get((obj, p))) == ENDLESS or (e or 0) > now]
        fresh = self.grid.frame(s.moved.get(obj, -1)) == self.grid.frame(now)  # started in this step
        n = as_int(o["stop_new" if fresh else "stop"])
        held = self.handoff(s, now, n) if moving or obj in s.scrolls else now
        for k in moving:  # the manager's pass ends it while the op holds
            s.effects[k] = s.ends[k] = held
        s.scrolls.discard(obj)
        if o.name == "OBJ_SCROLL" and as_int(o["speed"]):
            s.scrolls.add(obj)
            s.moved[obj] = held
        return held

    def wait_fx(self, s: Session, o: ir.Op, staged: bool = False) -> int:
        """Until every effect on the target ends (the scene: the objects, the background and the transition); on an
        object whose removal's record runs (OBJ_REMOVE's `free`), hand-off yields until the record has ended, in skip
        mode too (the original's waiting removal loops on its record with no skip check, ruling W3-R36)."""
        target, now = as_int(o["target"]), s.t
        if target in s.removals:
            while target in s.removals:
                now = self.loop_yield(s, now)
            s.hold(now, [(s.began[("removal", target)], now)])
            return now
        end = self._wait_fx_end(s, o, target, now)
        self.take(s, end)  # it returns in the pass after its effects' end steps' (`take`)
        return end

    def consumed(self, s: Session, keys: Iterable[tuple[int, int]], end: int) -> None:
        """A wait on effects that ended by its end `end` resumes the script in the pass after their end steps (the
        original's primitive returns at the pass after its end step: the primitive overrun, testing.md T-TRACE): their
        end steps request nothing more (`presents`), but a runner's present after them still comes where it falls
        after `end` (`Threads.after_end`)."""
        for key in keys:
            e, rq = s.ends.get(key), s.requests.get(key)
            if e is None or e == ENDLESS or e > end or rq is None:
                continue
            after = self.after_end(rq, e)
            if after is not None and after > end:
                s.taken[key] = max(s.taken.get(key, end), end)
            else:
                del s.requests[key]

    def _wait_fx_end(self, s: Session, o: ir.Op, target: int, now: int) -> int:
        """When a WAIT_FX on `target` from `now` ends (`wait_fx`; `held_end`: a removal's own wait, no flags): its
        effects' ends, its layers' end states' presents."""
        scene = (*range(g.LIMITS["objects"]), int(g.Target.BACKGROUND), int(g.Target.SCENE))
        # its layers' end states presented (`PRESENTS`, ruling W3-R34), in skip mode too
        shown = max(
            [now, *(t for k, t in s.presented.items() if k == target or (target == g.Target.SCENE and k in scene))]
        )
        record = bool(flag_of(o) & g.WaitFlags.RECORD)  # a record's loop without a skip check (W3-R37)
        keys = [k for k in s.effects if k[0] == target or (target == g.Target.SCENE and k[0] in scene)]
        if self.skip and not record:  # skip mode ends the rest at once
            return shown
        # a shake's wait resumes at the pass after the motion manager's that ends it: the script's loop checks its
        # record before the manager runs in each pass (ruling W3-R45)
        ends = [
            s.effects[k] if k[1] != SHAKE or s.effects[k] == ENDLESS else self.grid.yields(s.effects[k]) for k in keys
        ]
        if any(e == ENDLESS for e in ends):
            self.endless_waits.append((s.stack[-1].unit if s.stack else "", o.src or 0))
        end = max([shown, *(e for e in ends if e != ENDLESS)])
        end = self.grid.polled(now, end) if flag_of(o) & g.WaitFlags.POLLED else end
        s.hold(end, [(s.began[k], e) for k, e in zip(keys, ends, strict=True) if e != ENDLESS])
        return end

    def shown_op(self, s: Session, o: ir.Op, staged: bool) -> int:
        """Pictures: an object's (a staged one counts from its op: it must be in memory when its batch applies), the
        one it replaces while it fades out, the background's."""
        now = s.t
        if o.name == "OBJ_XFADE" and flag_of(o) & g.ObjFlags.ONLY_SHOWN and as_int(o["obj"]) not in s.shown:
            return now
        if o.name in ("OBJ_SET", "OBJ_XFADE"):
            s.show(o, now)
        elif o.name == "OBJ_REMOVE" and as_int(o["free"]) and not staged:  # freed when its record ends (W3-R34)
            obj = as_int(o["obj"])
            if obj in s.shown or obj in s.anims:
                s.removals[obj] = Removal(now + (self.gate(us(s.value(o["fade"]))) if obj in s.shown else 0))
                s.began[("removal", obj)] = now
        elif o.name == "OBJ_REMOVE":
            obj, until = as_int(o["obj"]), now + self.gate(us(s.value(o["fade"])))
            s.hide(obj, until)
            s.scrolls.discard(obj)
            for k, e in s.ends.items():  # its endless motions stop drawing with it (W3-R24's presents)
                if k[0] == obj and e == ENDLESS:
                    s.ends[k] = until
        else:
            s.background(o, now)
        return now

    def clear(self, s: Session, below: int) -> None:
        """A transition's clear (`clear_below`): every object whose sort key is below `below` is freed at once (its
        effects end, its picture goes after the snapshot's frame) and its staged changes other than `OBJ_SET` are
        dropped; its staged `OBJ_SET` then shows its picture."""
        objs = {*s.committed, *(t for t, _ in s.effects), *s.shown, *(p[0] for p in s.pending)}
        gone = {k for k in objs if k < g.LIMITS["objects"] and s.keys.get(k, 0) < below}
        for k in gone:
            s.committed.discard(k)
            s.scrolls.discard(k)
            for e in [e for e in s.effects if e[0] == k]:
                del s.effects[e]
                s.ends.pop(e, None)
            s.hide(k, self.grid.yields(s.t))
        s.pending = [p for p in s.pending if p[0] not in gone or p[2] == "OBJ_SET"]
        s.staged = [x for x in s.staged if x[0] not in gone or x[3] == "OBJ_SET"]
        s.places.clear(gone)
        for obj, _, _, _, asset in s.pending:
            if obj in gone and asset is not None:
                s.shown[obj] = asset

    def commit(self, s: Session, o: ir.Op, staged: bool) -> int:
        """A commit: the committed scene takes the batch; its waits (see the module text)."""
        now = s.t
        if o.name != "COMMIT_NOW" and as_int(o["clear_below"]):
            self.clear(s, as_int(o["clear_below"]))
            # a full-screen transition deletes the particle and rain layers after its sweep, with its batch
            # (census 20248512667d12f9:253-263; render.md section 3.1; ruling W3-R37), and the magnify
            # or diffusion effect's layer (their one effector, :80-84, :300; ruling W3-R60)
            s.layers -= {int(g.Target.PARTICLES), int(g.Target.RAIN), int(g.Target.MAGNIFY), int(g.Target.DIFFUSION)}
            s.rain = None
        for obj, shows, name, key, _ in s.pending:
            (s.committed.add if shows else s.committed.discard)(obj)
            if name == "OBJ_SET":
                s.keys[obj] = key
        s.pending.clear()
        if self.placements is not None:
            self.placements.commit(s.places)
        idle, s.idle = s.idle, set()
        if o.name == "COMMIT_NOW":
            return self.commit_now(s, o, idle)
        end = self.transition_end(s, o)
        self.consumed(s, [(int(g.Target.SCENE), 0)], end)  # it waits in the original's tween primitive
        at = self.grid.yields(now)  # the batch applies at the vblank after the op's step (render.md section 3.1)
        for target, prop, dur, _, rq in s.staged:
            self.start(s, target, prop, at, dur, rq=rq)
        s.staged.clear()
        for a in o.symbols():  # a rule mask while the transition runs
            if isinstance(a, ir.AssetRef):
                s.transient[a.identity] = end
        return end

    def sweep(self, s: Session, o: ir.Op) -> int:
        """Before a transition's clear (its doc): the motions, scrolls and shakes of the objects it clears and the
        background's shake end (the original stops each cleared slot's motion record, a scroll's too, census
        20248512667d12f9:239, sub_5a9b), then its frees of the sprite objects below `frees` but those it
        keeps go to the animation queue (`threads`, ruling W3-R34); the time the clear starts at."""
        below, now = as_int(o["clear_below"]), s.t
        cleared = {
            k
            for k in (*s.shown, *s.scrolls, *(e[0] for e in s.ends))
            if k < g.LIMITS["objects"] and s.keys.get(k, 0) < below
        }
        s.scrolls -= cleared
        background = (int(g.Target.SCENE), int(g.Target.BACKGROUND))
        for k in [k for k in s.ends if k[0] in cleared or (k[0] in background and k[1] == SHAKE)]:
            if s.ends[k] == ENDLESS or s.ends[k] > now:
                s.ends[k] = s.effects[k] = now
        keep = {k for k in s.shown if s.keys.get(k, 0) >= below}
        frees = [k for k in range(as_int(o["frees"])) if k not in keep]
        return self.free_animations(s, frees, now) if frees else now

    def transition_end(self, s: Session, o: ir.Op) -> int:
        """When a transition's wait ends: each tween of the original's procedure (a two-half move's halves, each half
        the op's time, rounded down to the ms as the procedure halves it, census 20248512667d12f9:377,
        :386, :399, :408, with the hold between them, :378, :385, :400, :407) ends at its start plus its time, and no
        sooner than the first vblank after its start, where it presents its end state (rulings W3-R33, W3-R34)."""
        ms, t, grid = s.value(o["time"]), s.t, self.grid
        if o.name != "COMMIT_MOVE" or as_int(o["mode"]) not in HALVES:
            return max(t + self.gate(us(ms)), grid.yields(t))
        t = max(t + self.gate(us(ms >> 1)), grid.yields(t)) + self.gate(us(as_int(o["hold"])))
        return max(t + self.gate(us(ms >> 1)), grid.yields(t))

    def commit_now(self, s: Session, o: ir.Op, idle: set[int]) -> int:
        """COMMIT_NOW (see the module text); `idle`: the objects whose staged change draws nothing."""
        now, grid = s.t, self.grid
        if flag_of(o) & g.CommitFlags.AFTER_RUNNING:  # the running changes of the batch's objects end first
            objs = {t for t, _, _, _, _ in s.staged if t < g.LIMITS["objects"]} | idle
            running = [k for k, e in s.effects.items() if k[0] in objs and k[1] != SHAKE and e != ENDLESS]
            last = max([now, *(s.effects[k] for k in running)])
            now = grid.polled(now, last) if last > now else now  # a yield loop on the slots' records
            self.consumed(s, running, now)
            s.hold(now, [(s.began[k], s.effects[k]) for k in running])
        at, tail = now, as_int(o["tail"])
        ends = []
        if any(dur == 0 for _, _, dur, _, _ in s.staged):  # a change without time: presented as the batch applies
            s.drawn = max(s.drawn, at)
        batch = list(s.staged)
        for target, prop, dur, _, rq in batch:  # busy `tail` frame yields past its change's end (W3-R30)
            busy = dur if dur == ENDLESS else grid.yields(at + dur, tail) - at
            # the bust-shot controller runs it and, but the zoom's, presents in the pass its path wait returns in
            # (`presents.Request`; the auto traces' controller paths that ran to their end: 1 592 of 1 596, the other
            # 4 the zoom's)
            ran = None if rq is None else replace(rq, staged=True, after=tail > 0)
            self.start(s, target, prop, at, busy, dur, ran)
            ends.append(at + busy if dur != ENDLESS else at)
        s.staged.clear()
        if not flag_of(o) & g.CommitFlags.WAIT:
            return now
        if ends:  # it waits for its changes' records
            self.consumed(s, [(target, prop) for target, prop, _, _, _ in batch], max(ends))
            return max(ends)
        # changes that draw nothing: the manager clears their records in its next pass (ruling W3-R44)
        return self.pass_yield(s, at) if idle else now
