# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md sections 3.2 (the op-ordered active sets), 6 (the frame budget, opaque-cell culling)
# and 12 (`ir.cost`); spec/bytecode.toml (`OBJ_TRACK`: a track starts at its op, or with its batch after the commit's
# lead, and runs until an op drives one of its properties or the object is freed); formats.toml `[asset.track]`
# (keyframes, the loop keyframe); script.md section 5 (the session clock); rulings W4-R19 (the per-frame span) and
# LR-51 (the frames over the budget priced frame by frame on the session clock).
"""Pass 10 on the session clock (ruling LR-51): the frames the whole-game replay prices over the GE budget, priced
again frame by frame on the minimum-reading sessions that run them (pass 9's clock, ruling W4-R19).

The replay has no clock, so a track-driven object stands at the hull of its whole track: never followed by the culling,
never an occluder, at its bound (`ir.cull`). A session knows when each track started (its `OBJ_TRACK`'s virtual start,
or its batch's after the commit's lead) and when each frame of an item is drawn (every vblank from the item's virtual
start to the next item's), so at each frame a tracked object lies between the track's keyframes around its time on the
track (a vblank either way: a motion starts within a vblank of its op; a looping track past its last keyframe continues
at its loop keyframe): the culling then follows it there (`cull.Placed`) and takes it as an occluder where the track
leaves it at full level (a track that drives the opacity: at every keyframe around the frame; a rotated one is not
followed). A track ends where the session sets the object up anew, frees it, drives one of its properties by a tween,
or waits on it (the replay's culling settles it there too).

Only the stacks a session meets with the replay's own geometry are priced on the clock (`met`: the geometry of the
layers the stack draws; an object that draws nothing in it, such as one a caller freed before the session's root was
entered, changes no price); a geometry no session reaches keeps the replay's price, so the clock refines a price and
never loses a frame. `culled` gives `ir.cost`'s pricing the frames' pixels so: the clock's frames where it met the
geometry, the replay's culled pixels elsewhere."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from ..gen import ops as g
from . import cull
from . import draws as dr
from . import model as ir
from .clock import VBLANK_US
from .cost import Cost, Drawn, Frame, Site, Stack
from .residency import State

FULL = 256  # the `level` type's full opacity
X, Y, SCALE, ANGLE, OPACITY = (int(p) for p in (g.TweenProps.X, g.TweenProps.Y, g.TweenProps.SCALE,
                                                g.TweenProps.ANGLE, g.TweenProps.OPACITY))  # fmt: skip
Keyframe = tuple[int, int, int, int, int, int]  # time (ms), x, y (px), scale (16.16), opacity (level), angle


@dataclass(frozen=True)
class Track:
    """A track asset as the clock follows it: the properties it drives, its loop keyframe (None: it does not loop) and
    its keyframes."""

    props: int
    loop: int | None
    keys: tuple[Keyframe, ...]

    def around(self, lo: int, hi: int) -> list[Keyframe]:
        """The keyframes a frame between `lo` and `hi` us after the track's start lies between: before the first, the
        first; past the last, the last, or for a looping track the keyframes of its loop around the same times."""
        last = self.keys[-1][0] * 1000
        first = self.keys[self.loop][0] * 1000 if self.loop is not None else last
        if hi <= last or first >= last:
            return self._between(lo, hi)
        out: list[Keyframe] = []
        if lo < last:
            out, lo = self._between(lo, last), last
        period = last - first
        if hi - lo >= period:
            return out + self._between(first, last)
        a = first + (lo - first) % period
        b = a + hi - lo
        if b <= last:
            return out + self._between(a, b)
        return out + self._between(a, last) + self._between(first, first + b - last)  # the window wraps round the loop

    def end(self) -> int:
        """When the track has passed every keyframe it will (us after its start): its last, or its loop once more."""
        last = self.keys[-1][0] * 1000
        return last if self.loop is None else 2 * last - self.keys[self.loop][0] * 1000

    def _between(self, lo: int, hi: int) -> list[Keyframe]:
        times = [k[0] * 1000 for k in self.keys]
        i = max((j for j, t in enumerate(times) if t <= lo), default=0)
        j = min((j for j, t in enumerate(times) if t >= hi), default=len(times) - 1)
        return list(self.keys[i : max(i, j) + 1])


@dataclass(frozen=True)
class Running:
    """A track an object runs on the clock: its identity, its start (us) and the waits on the player the session had
    met before it started (`epoch`)."""

    track: str
    t0: int
    epoch: int = 0


@dataclass(frozen=True)
class Live:
    """What the clock follows beside the replay's state: the tracks running, by object, and the outgoing pictures (by
    object, None: the background's) with when their fade ends (us)."""

    tracks: Mapping[int, Running]
    gone: Mapping[tuple[int | None, str], int]


Held = tuple[Frame, Live, int, int | None, int]  # a frame, what runs, its start, a fixed end, the epoch


class Clocked:
    """The failing frames of the replay (`failing`: (site, stack)) priced on sessions' clocks (see the module text):
    `cost` the replay's observer (its `step` and its culling), `tracks` the tracks by identity."""

    def __init__(self, cost: Cost, failing: Iterable[tuple[Site, Stack]], tracks: Mapping[str, Track]) -> None:
        self.cost = cost
        self.failing = set(failing)
        self.tracks = tracks
        self.met: dict[tuple[Site, Stack], set[tuple[State, cull.Geo]]] = {}
        self.drawn: dict[tuple[Site, Stack], set[Drawn]] = {}
        self.frames = 0
        self.sessions = 0
        self._memo: dict[
            tuple[Site, Stack, State, cull.Geo, tuple[tuple[int, cull.Placed], ...], frozenset[int], frozenset[int]],
            Drawn,
        ] = {}

    def session(self, items: Iterable[tuple[str, int, int]]) -> None:
        """One session's body items in order, each (unit, body index, virtual start in us). An item's frames last until
        the next item that draws frames of its own (an item that changes nothing draws on what was drawn; a wait on a
        target draws what it waits for until its end, as in the replay). The minimum-reading clock is the earliest a
        reading reaches each item (rulings W4-R18 item 3, W4-R19): a wait on the player or on what the reading paces (an
        op that waits on neither time nor nothing) may end later, so a frame held over one lasts until every track it
        draws has passed its keyframes, and a track started before such a wait may stand anywhere ahead of where the
        clock puts it (its keyframes from there on)."""
        self.sessions += 1
        state = Cost.start(self.cost)  # the cost's own state: an observer that extends it wraps its own around it
        live = Live({}, {})
        held: list[Held] = []
        close = False
        epoch = 0
        for unit, index, us in items:
            assert isinstance(state, tuple)
            s0 = state[0]
            assert isinstance(s0, State)
            it = self.cost.units[unit].body[index]
            if close:
                self._close(held, us, epoch)
                held, close = [], False
            before = live
            live = self._follow(live, s0, it, us, epoch)
            new, frames = self.cost.step(state, unit, index)
            if frames:
                self._close(held, us, epoch)
                commit = isinstance(it, ir.Batch) or (isinstance(it, ir.Op) and it.name == "COMMIT_NOW")
                # a commit's first frame draws the scene before its batch, the rest after it from the next vblank
                later = us + (VBLANK_US if commit else 0)
                held = [
                    (f, before, us, us + VBLANK_US, epoch) if commit and k == 0 else (f, live, later, None, epoch)
                    for k, f in enumerate(frames)
                ]
            elif new is not state:  # a wait on a target: what it waits for is drawn until it ends
                close = True
            if any(o.spec.waits not in ("time", "none") for o in _ops(it)):
                epoch += 1
            state = new
        self._close(held, None, epoch)

    def _close(self, held: list[Held], end: int | None, epoch: int) -> None:
        """Prices the held frames up to `end` (None: the session's end, their first frame only), over every frame their
        tracks still draw where a wait on the player or the reading came between (see `session`)."""
        for frame, live, start, fixed, at in held:
            stop = fixed if fixed is not None else start if end is None else end
            if fixed is None and epoch > at:
                runs = [r for r in live.tracks.values() if r.epoch == at]
                stop = max([stop, *(r.t0 + self.tracks[r.track].end() + 2 * VBLANK_US for r in runs)])
            self._price(frame, live, (start, stop), at)

    def _follow(self, live: Live, s: State, it: ir.Item, us: int, epoch: int) -> Live:
        """What runs after a body item that starts at `us` (`s` the scene before it)."""
        tracks, gone = dict(live.tracks), dict(live.gone)
        if isinstance(it, ir.Batch) or (isinstance(it, ir.Op) and it.name == "COMMIT_NOW"):
            c = it.commit if isinstance(it, ir.Batch) else it
            names = [x.name for x in c.spec.fixed]
            below = _imm(c, "clear_below") if "clear_below" in names else 0
            if below:
                for o in s.objects:
                    if o.key < below:
                        tracks.pop(o.obj, None)
            lead = (_imm(c, "lead") if "lead" in names else 0) * 1000
            for x in s.staged:
                self._op(tracks, gone, x, (s, us + lead, epoch))
        elif isinstance(it, ir.Op) and not _staged(it):
            self._op(tracks, gone, it, (s, us, epoch))
        else:
            return live
        return Live(tracks, gone)

    def _op(
        self, tracks: dict[int, Running], gone: dict[tuple[int | None, str], int], o: ir.Op, at: tuple[State, int, int]
    ) -> None:
        """An op's change to the tracks and the outgoing pictures (`at`: the scene before it, its start, the epoch): a
        picture an op fades out (an object set up anew over it, removed or cross-faded, a background changed) ends its
        fade at the op's start plus its time (bytecode `OBJ_SET`, `OBJ_REMOVE`, `OBJ_XFADE`, `BG_FADE`, `BG_RULE`,
        `BG_SEQ`)."""
        s, us, epoch = at
        n = o.name
        if n == "WAIT_FX":
            t = _imm(o, "target")
            if t in (int(g.Target.SCENE), int(g.Target.SCREEN)):
                tracks.clear()
            tracks.pop(t, None)
            return
        if n in ("BG_FADE", "BG_RULE", "BG_SEQ"):
            if s.bg is not None:
                gone[(None, s.bg)] = us + _imm(o, "time") * 1000
            return
        if not n.startswith("OBJ_"):
            return
        k = _imm(o, "obj")
        cur = s.obj(k)
        shown = cur.picture if cur is not None else None
        if n == "OBJ_TRACK":
            track = o["track"]
            if isinstance(track, ir.AssetRef) and track.identity in self.tracks:
                tracks[k] = Running(track.identity, us, epoch)
            else:
                tracks.pop(k, None)
        elif n in ("OBJ_SET", "OBJ_REMOVE"):
            tracks.pop(k, None)
            if shown is not None:
                gone[(k, shown)] = us + _imm(o, "fade") * 1000
        elif n == "OBJ_XFADE" and shown is not None:
            gone[(k, shown)] = us + _imm(o, "time") * 1000
        elif n == "OBJ_TWEEN" and k in tracks and _imm(o, "props") & self.tracks[tracks[k].track].props:
            tracks.pop(k)

    def _price(self, frame: Frame, live: Live, span: tuple[int, int], epoch: int) -> None:
        """The frame's pixels at each vblank of `span` (from its start until its end, at least one), where its stack
        fails; `epoch` the waits on the player met before the frame. An outgoing picture whose fade ended a vblank
        before a frame draws nothing in it, and a cross-fade whose own time ended so draws its new picture once (ruling
        LR-193; the minimum-reading clock is the earliest a reading draws the frame)."""
        site, key, (g1, p1) = frame
        st = self.cost.stack_of(key)
        if (site, st) not in self.failing or g1 is None or p1 is None or self.cost.culling is None:
            return
        geo = cull.Geo(g1, p1, key[1].diffuse is not None)
        self.met.setdefault((site, st), set()).add(drawn_by(st, key[0], geo))
        got = self.drawn.setdefault((site, st), set())
        outgoing = [(i, live.gone.get((x.obj, x.picture))) for i, x in enumerate(st.layers) if not x.followed]
        crossing = [(i, live.gone.get((f.obj, f.old))) for i, f in enumerate(st.fades)]
        t, end = span
        while True:
            placed = self._placed(g1, p1, live.tracks, t, epoch)
            ended = frozenset(i for i, e in outgoing if e is not None and e + VBLANK_US <= t)
            crossed = frozenset(i for i, e in crossing if e is not None and e + VBLANK_US <= t)
            memo = (site, st, key[0], geo, tuple(sorted(placed.items(), key=lambda kv: kv[0])), ended, crossed)
            d = self._memo.get(memo)
            if d is None:
                d = self.cost.drawn_at(st, key[0], geo, placed)
                layers = tuple(0 if i in ended else n for i, n in enumerate(d.layers))
                d = self._memo[memo] = replace(d, layers=layers, ended=crossed)
            got.add(d)
            self.frames += 1
            t += VBLANK_US
            if t >= end:
                return

    def _placed(
        self, g1: dr.State, p1: cull.Pose, running: Mapping[int, Running], t: int, epoch: int
    ) -> dict[int, cull.Placed]:
        """The tracked objects' placements at a frame drawn at `t` (see the module text): a track started before a wait
        on the player the frame comes after, anywhere ahead of where the clock puts it."""
        out: dict[int, cull.Placed] = {}
        for k in p1.tracked:
            r = running.get(k)
            base = g1.obj(k)
            if r is None or base is None:
                continue
            tr = self.tracks[r.track]
            ahead = r.epoch < epoch
            keys = tr.around(t - r.t0 - VBLANK_US, tr.end() + VBLANK_US if ahead else t - r.t0 + VBLANK_US)
            if tr.props & ANGLE and any(kf[5] for kf in keys):
                continue  # a rotated draw is not followed
            ends = tuple(
                replace(
                    base,
                    x=kf[1] if tr.props & X else base.x,
                    y=kf[2] if tr.props & Y else base.y,
                    scale=kf[3] if tr.props & SCALE else base.scale,
                )
                for kf in keys
            )
            opaque = not tr.props & OPACITY or all(kf[4] >= FULL for kf in keys)
            out[k] = cull.Placed(tuple(dict.fromkeys(ends)), opaque)
        return out

    def culled(self, st: Stack, site: Site) -> list[Drawn]:
        """A failing frame's pixels for `ir.cost`'s pricing: the clock's frames where a session met its geometry, the
        replay's culled pixels at every other (see the module text)."""
        key = (site, st)
        if key not in self.met:
            return self.cost.culled(st, site)
        geos = self.cost.geos.get(key, set())
        met = frozenset(x for x in geos if drawn_by(st, *x) in self.met[key])
        rest = self.cost.culled(st, site, met) if geos - met else []
        return sorted(self.drawn[key], key=repr) + rest


def drawn_by(st: Stack, s: State, geo: cull.Geo) -> tuple[State, cull.Geo]:
    """A frame's scene and geometry as far as its stack draws them: the objects of its layers, cross-fades and masked
    sprites, and of the views' and the background's tween starts only the camera, the scene and the background."""
    keep = {x.obj for x in st.layers} | {f.obj for f in st.fades} | {m[1] for m in st.masked}
    p = geo.pose
    pose = replace(
        p,
        start=tuple((k, o) for k, o in p.start if k in keep),
        lost=p.lost & keep,
        tracked=p.tracked & keep,
        wobble=p.wobble & keep,
        turned=p.turned & keep,
        dim=p.dim & keep,
        fading=p.fading & keep,
        view=None if p.view is None else replace(p.view, objects=(), staged=()),
        bg=None if p.bg is None else replace(p.bg, objects=(), staged=()),
    )
    draws = replace(geo.draws, objects=tuple(o for o in geo.draws.objects if o.obj in keep), staged=())
    return replace(s, objects=tuple(o for o in s.objects if o.obj in keep)), replace(geo, draws=draws, pose=pose)


def _ops(it: ir.Item) -> list[ir.Op]:
    return list(it.ops()) if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else []


def _staged(o: ir.Op) -> bool:
    flags = _imm(o, "flags") if "flags" in [x.name for x in o.spec.fixed] else 0
    return o.spec.staged == "always" or (o.spec.staged == "flag" and bool(flags & g.ObjFlags.STAGED))


def _imm(o: ir.Op, name: str) -> int:
    v = o[name]
    if isinstance(v, ir.Val) and v.kind == g.ValKind.IMM:
        return v.payload
    return v if isinstance(v, int) else 0
