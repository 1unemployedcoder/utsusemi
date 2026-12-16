# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: analysis note A-16 (the reference's present requests; ruling W3-R49), analysis note A-8 section
# 3.5 (the quantised pipeline), script.md section 5 (the presents rule).
"""Pass 4's present requests of the running effects (`threads`, `effects`; script.md section 5, analysis note A-16,
ruling W3-R49). A pass of the original's threads presents if, and only if, something requested a present in it, and
there is no general change test: each running effect is its own requester, stepped at every pass after its start (its
first step comes in the pass after the one that started it), by the rule of the original's own code that runs it:

- `STEPS`, a change the original computes as an integer level (a sprite's fade in or out, a background's or a
  transition's level, a filter's or an effector's strength; A-16 section 2.1): it requests at its first step and then
  at each pass whose level differs from the one its previous step applied, the level a + floor((b - a) F / 65536) of
  the engine ms elapsed since its start (F: the curve's eased factor, A-8 section 3.5; `Factor`), b exactly from its
  time on, so its end step requests only where that changes the level;
- `EVERY`, a change the original drives through its 16.16 progress or a 16.16 path, or by one of its own managers'
  4 ms ticks (a move, rotation or scaling, a bust-shot change, a keyframe track, a background transform, a sway, a
  scroll; A-16 sections 2.1, 2.2): every pass from its first step through its end step, a step at least 1 ms after
  the one before;
- `TICKS`, a shake: every pass in which one of its motion manager's 4 ms ticks fell (A-16 section 2.2), which is
  every pass after another while it runs (after a pass that presents the next comes a frame later; after a silent
  one, where the runtime's passes come at once, at its next tick), until the pass that applies its last tick.

The level is the original's: an object's or the background's is its transparency (256 less the op's opacity: the
original creates a fading sprite at 256 and fades it to its level, census 76c05c2cc51479f7:31, :73-78;
a background fades its layer to 0, e015f21ba7b8b23e:90), a filter's or an effector's its strength
(84ee5e219b1e0fa0:329, :377, :512-515); only b - a decides when it changes. The per-op table is
`request`, each row with the original's code it follows."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ..gen import ops as g
from . import model as ir
from .clock import Factor, Ticks
from .textpoll import engine_ms

STEPS, EVERY, TICKS = "steps", "every", "ticks"
ENDLESS = -1  # an effect that runs until an op ends it (`session.ENDLESS`)
FULL = 256  # the top of the level range (the bytecode's `level` type)
F_ONE = 1 << 16  # the eased factor's unit (A-8 section 3.5: F in 1/65536)
OPACITY = int(g.TweenProps.OPACITY)
# The object properties a change tweens, by their operands (the bytecode's `tween_props`)
PROP_NAMES = {int(g.TweenProps.X): "x", int(g.TweenProps.Y): "y", int(g.TweenProps.SCALE): "scale",
              int(g.TweenProps.ANGLE): "angle", OPACITY: "opacity"}  # fmt: skip
ALL = sum(PROP_NAMES)
Values = Mapping[tuple[int, int], int]  # per (target, property; 0 for a layer): its value in the op's units
STAGED = int(g.ObjFlags.STAGED)
# The moves whose procedure tweens the background layer's progress (the zoom-through) or its position (the slide)
# rather than its level (census 20248512667d12f9:364, :377-408); the page flip fades its level (:416)
MOVES_EVERY = frozenset({int(g.Move.SLIDE_H), int(g.Move.ZOOM_THROUGH)})


def linear(curve: str, c: int, total: int) -> int:
    """The linear curve's factor, F = floor(c x 65536 / T) (A-8 section 3.5, curve 0), whatever `curve` names."""
    del curve
    return (min(max(c, 0), total) << 16) // max(total, 1)


@dataclass(frozen=True)
class Request:
    """A running effect's requester (see the module text): its kind, its start and its natural end (us; ENDLESS:
    none), and for `STEPS` the change of its level b - a in the original's units, its curve's identity ("" linear)
    and its time T (ms); whether it is a commit's change, which the original's bust-shot controller runs (`staged`:
    T-TRACE pairs it with that controller's own path wait), and whether its runner presents once more in the pass after
    its end step when it runs to its end (`after`: the controller presents its end state in the pass its path wait
    returns in, census 986a81d9438ab4d2:125, :245, :335, :422, :489, :513, but the zoom's, :252-272;
    COMMIT_NOW's `tail`; `end_step`)."""

    kind: str
    start: int = 0
    natural: int = ENDLESS
    delta: int = 0
    curve: str = ""
    total: int = 0
    staged: bool = False
    after: bool = False

    def elapsed(self, t: int) -> int:
        """The engine ms elapsed at the virtual time `t` (us) since the start (the engine's whole-ms clock rounds the
        virtual time up, `textpoll.engine_ms`)."""
        return engine_ms(t) - engine_ms(self.start)

    def level(self, c: int, factor: Factor) -> int:
        """The level a `STEPS` requester's step at `c` engine ms after its start applies, less a: floor((b - a) F /
        65536) before its time, b - a from its time on."""
        if c >= self.total:
            return self.delta
        f = factor(self.curve, c, self.total) if self.curve else linear("", c, self.total)
        return (self.delta * f) // F_ONE

    def stop(self, end: int) -> int | None:
        """The engine ms after its start of the requester's last step (None: endless), its effect ending at `end` (us;
        ENDLESS): at its natural end the end step, at an end an op made sooner (a stop, a clear) the last step before
        it; a level change's time T at the latest."""
        stop = None if end == ENDLESS else self.elapsed(end if end == self.natural else end - 1)
        if self.kind == STEPS:
            return self.total if stop is None else min(stop, self.total)
        return stop

    def over(self, t: int, end: int) -> bool:
        """Whether a pass at `t` has taken the requester's last step (it requests no more after it)."""
        if self.kind == TICKS:
            return end != ENDLESS and t >= end
        stop = self.stop(end)
        return stop is not None and self.elapsed(t) >= stop

    def requested(self, lo: int, t: int, end: int, factor: Factor) -> bool:
        """Whether a pass at `t` whose previous pass was at `lo` (us) has the requester request: a step since `lo` (a
        step at least 1 ms after the previous one) that requests by its kind; `end`: its effect's end (us; ENDLESS)."""
        if self.kind == TICKS:  # its manager's 4 ms tick is due at every pass after another (A-16 section 2.2)
            return lo < t and (end == ENDLESS or t < end)
        if end not in (ENDLESS, self.natural) and t >= end:  # an op ended it: no step from then on
            return False
        c0, c1, stop = self.elapsed(lo), self.elapsed(t), self.stop(end)
        c1 = c1 if stop is None else min(c1, stop)
        if c1 < 1 or c1 <= c0:
            return False
        if self.kind == EVERY or c0 < 1:  # every step requests, and a first step always
            return True
        return self.level(c1, factor) != self.level(c0, factor)

    def next_at(self, t: int, end: int, factor: Factor, ticks: Ticks | None = None) -> int | None:
        """The first virtual time (us) after `t` at which a pass would have the requester request, given a pass at
        `t`; None when it requests no more."""
        if self.kind == TICKS:
            nxt = None if ticks is None else ticks.at(ticks.after(t))
            return nxt if nxt is not None and (end == ENDLESS or nxt < end) else None
        c, stop = self.elapsed(t), self.stop(end)
        if stop is not None and c >= stop:
            return None
        nxt = self._next_step(c, stop, factor)
        return None if nxt is None or (end not in (ENDLESS, self.natural) and nxt >= end) else nxt

    def _next_step(self, c: int, stop: int | None, factor: Factor) -> int | None:
        """The virtual time (us) of the first step after `c` engine ms that requests (`next_at`), up to `stop`."""
        if c < 1 or self.kind == EVERY:
            return _at_ms(engine_ms(self.start) + max(c, 0) + 1)
        assert stop is not None
        now, lo, hi = self.level(c, factor), c + 1, stop  # the levels are monotone in c: the first that differs
        if self.level(hi, factor) == now:
            return None
        while lo < hi:
            mid = (lo + hi) // 2
            lo, hi = (mid + 1, hi) if self.level(mid, factor) == now else (lo, mid)
        return _at_ms(engine_ms(self.start) + lo)


def end_step(r: Request, end: int) -> int | None:
    """The first virtual time (us) at which a pass takes the requester's end step (its engine ms reach its last step,
    `Request.stop`), its effect ending at `end` (us); None: endless."""
    stop = r.stop(end)
    return None if stop is None else _at_ms(engine_ms(r.start) + stop)


def changes(r: Request, lo: int, hi: int, factor: Factor) -> list[int]:
    """The virtual times (us) in (`lo`, `hi`] at which the requester `r`, running to its natural end, would have a pass
    request, a pass at each (its first step, then each change; T-TRACE places the original's own on its clock)."""
    out: list[int] = []
    t: int | None = lo
    while t is not None and (t := r.next_at(t, r.natural, factor)) is not None and t <= hi:
        out.append(t)
    return out


def _at_ms(m: int) -> int:
    """The first virtual time (us) at which the engine's whole-ms clock reads `m`."""
    return (m - 1) * 1000 + 1


def request(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """The requester of the effect the op `o` starts on `target`'s property `prop` (start 0: the effect's start is
    set where it starts), None when the original's code requests nothing for it beyond the op's own draw (a
    stationary set-up's position, a picture set at once, a value the op leaves as it is); `values`: each target's
    current values (the op's units, `track`). By op, each with the original's code it follows (`_KINDS`)."""
    kind = _KINDS.get(o.name)
    return None if kind is None else kind(o, prop, values, target)


def _ticks(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """A shake, a settling one too: the motion manager's ticks (census e8937c67f29cb361:18-28, :226)."""
    return Request(TICKS)


def _every(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """A sway's ticks (census e8937c67f29cb361:18-28); the background's transform and darkness, through a
    slot with progress 0 to 256 (e015f21ba7b8b23e:282); a keyframe track's segments, a path with progress
    (a77502525a0a6625:50); a cross-fade, a bust-shot change."""
    return Request(EVERY)


def _object(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """An object's change. Staged, a commit's: the bust-shot controller's paths, with progress or a moving point
    (census 986a81d9438ab4d2:107-109, :228, :268, :322-324; analysis note A-16 section 2.1), but its fade
    of a slot's level alone, a level (:357, :368). Immediate: a sprite set-up is a one-point
    path to the sprite's own position, its level from 256 to the target (76c05c2cc51479f7:31, :73-78),
    its level only; a move, rotation or scaling a 16.16 path or the progress, a level a level; a removal's record
    tweens the level to 256 (7126e674f52615f3:12-13)."""
    if _flag(o) & STAGED and not (o.name == "OBJ_TWEEN" and _int(o["props"]) == OPACITY):
        return Request(EVERY)
    if o.name == "OBJ_SET":
        return Request(STEPS, delta=-_int(o["opacity"])) if prop == OPACITY else None
    opacity = values.get((target, OPACITY), FULL)
    if o.name == "OBJ_REMOVE":
        return Request(STEPS, delta=opacity)
    if prop != OPACITY:  # the sprite's path runs its progress (census 76c05c2cc51479f7:442-450)
        return Request(EVERY)
    return Request(STEPS, delta=opacity - _int(o["opacity"]), curve=_curve(o, "curve_move"))


def _background(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """A background's fade: its layer's level to 0 (census e015f21ba7b8b23e:90)."""
    return Request(STEPS, delta=-FULL, curve=_curve(o, "curve"))


def _transition(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """A transition: its level from 256 to 0 on its curve (census 20248512667d12f9:337, :416); a slide
    moves the layer, a zoom-through runs its progress (:364, :377-408)."""
    if o.name == "COMMIT_MOVE" and _int(o["mode"]) in MOVES_EVERY:
        return Request(EVERY)
    return Request(STEPS, delta=-FULL, curve=_curve(o, "curve"))


def _strength(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """A filter's level from its current one to the strength (census 84ee5e219b1e0fa0:502-515); magnify
    and diffusion fade their effector to 256 (:377), the blur its effector to the blur's level (:329)."""
    return Request(STEPS, delta=_target_level(o) - values.get((target, 0), 0), curve=_curve(o, "curve"))


def _off(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """A filter's or an effector's removal: its level to 0 (census 84ee5e219b1e0fa0:355, :492, :548)."""
    return Request(STEPS, delta=-values.get((target, 0), 0))


def _layer(o: ir.Op, prop: int, values: Values, target: int) -> Request | None:
    """The particles' or the rain's layer faded in or out (census 84ee5e219b1e0fa0:604, :614, :761,
    :767)."""
    out = o.name == "PARTICLES_OFF" or (o.name == "RAIN" and not _int(o["on"]))
    return Request(STEPS, delta=FULL if out else -FULL)


_Kind = Callable[[ir.Op, int, Values, int], "Request | None"]
_KINDS: dict[str, _Kind] = {
    **dict.fromkeys(("SHAKE", "SHAKE_STOP"), _ticks),
    **dict.fromkeys(("SWAY", "XFORM", "TINT", "OBJ_TRACK", "OBJ_XFADE"), _every),
    **dict.fromkeys(("OBJ_SET", "OBJ_TWEEN", "OBJ_REMOVE"), _object),
    **dict.fromkeys(("BG_FADE", "BG_RULE", "BG_SEQ"), _background),
    **dict.fromkeys(("COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"), _transition),
    **dict.fromkeys(("FILTER", "MAGNIFY", "DIFFUSE", "BLUR"), _strength),
    **dict.fromkeys(("FILTER_OFF", "MAGNIFY_OFF", "DIFFUSE_OFF", "BLUR_OFF"), _off),
    **dict.fromkeys(("PARTICLES", "PARTICLES_OFF", "RAIN"), _layer),
}


def track(o: ir.Op, values: dict[tuple[int, int], int], target: int) -> None:
    """The values the op leaves on `target`: an object's position, scale, angle and opacity, a filter's or an
    effector's strength (the start of the next change, `request`)."""
    n = o.name
    if n in ("OBJ_SET", "OBJ_TWEEN"):
        props = ALL if n == "OBJ_SET" else _int(o["props"])
        values.update({(target, p): _int(o[name]) for p, name in PROP_NAMES.items() if props & p})
    elif n == "OBJ_REMOVE":
        for p in PROP_NAMES:
            values.pop((target, p), None)
    elif n in ("FILTER", "MAGNIFY", "DIFFUSE", "BLUR"):
        values[(target, 0)] = _target_level(o)
    elif n in ("FILTER_OFF", "MAGNIFY_OFF", "DIFFUSE_OFF", "BLUR_OFF"):
        values[(target, 0)] = 0


def _target_level(o: ir.Op) -> int:
    """A filter's or effector's target strength: the filter's own; magnify's and diffusion's 256 (census
    84ee5e219b1e0fa0:377); the blur's own level (its op carries the game's strength)."""
    if o.name == "FILTER":
        return _int(o["strength"])
    if o.name == "BLUR":
        return _int(o["level"])
    return FULL


def _curve(o: ir.Op, name: str) -> str:
    names = [x.name for x in o.spec.fixed]
    v = o[name] if name in names else None
    return v.identity if isinstance(v, ir.CurveRef) else ""


def _flag(o: ir.Op) -> int:
    v = o["flags"] if "flags" in [x.name for x in o.spec.fixed] else 0
    return v if isinstance(v, int) else 0


def _int(v: ir.Value) -> int:
    assert isinstance(v, int), v
    return v
