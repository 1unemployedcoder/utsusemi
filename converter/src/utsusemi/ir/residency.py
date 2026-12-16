# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: resources.md sections 4-5 (the block pool, what a frame pins, the working set), render.md
# sections 2-3, 5, 8.1, 9-10 (the scene model, the commit protocol, masks, diffusion, cross-fades, stored scale and
# variant chains), spec/bytecode.toml (the scene ops' operands and docs), ADR-0057.
"""Pass 9, part one: the working set (docs/design/subsystems/converter.md section 3; resources.md sections 4-5; decision
D10 of wave 4): the cache blocks the pictures a frame pins take, at every op of every path.

A picture's size in blocks (`Sizes`) is its stored size as 8888 tiles (`ir.target.Tiles`: one tile per block, decision
D10: 8888 everywhere is an upper bound, the texture encoder's lossless T8 can only lower it): its frame in source pixels
(`Frame`: a frame sequence and a flipbook hold several frames of one size) times the variant's scale of canvas scale
times canvas scale's share of the source, rounded up to whole texels. Each variant of a picture's chain (`ir.scale`) is
an asset of its own (`variant_key`); a level of a crop chain stores its crop (`ir.crop.key`: its region's size in place
of the frame); a diffused variant is a canvas-sized picture at canvas scale (render.md section 8.1); a hard-light
picture's asset holds its two terms, two frames of the picture's size (render.md section 2, ruling LR-2: its `OBJ_SET`
names it, `ir.prerender.hard_lit`).

What a frame pins (resources.md section 4: an asset is pinned while it is in the scene state, the staged batch
included, SNAP's sources and every variant a frame draws): the background and every object's picture, each at the
variants its draws select (`ir.scale.level`: the smallest variant at or above the draw's larger axis; a level of a crop
chain, its crop) over the scales its running motion passes (a tween or track moves a
scale monotonically, so the ends since the target last settled bound every frame's: a wait on the target settles it,
a new picture restarts it; two variants during a zoom across a boundary, render.md section 10), a depth shake's
factors and, at a zoom-through's commit, the new scene up to its turn; the pictures still drawn while they fade out
(an outgoing layer, a cross-fade's old picture, a removal's, the old background of a background change, until a wait
on the target or its next change, which forces the earlier fade to its end: the replay has no clock);
an object's mask and a running transition's or background change's rule mask, at the camera's scale; the staged
batch's pictures (but a cross-fade with only_shown on an object that shows nothing when the batch applies it, which
draws nothing); while a diffusion is on at full level, the unit's diffused variant of every picture drawn (those still
fading out too) at its step (`ir.model` `Unit.variants`; below full the scene band is warped: no variant); and at a
commit, the scene before the batch with the scene after it (the frame that copies SNAP draws the old one). The lights'
picture (`PARTICLES`, ruling LR-40) and the rain's mask are pinned while their layer runs.

`Pins` is that state carried along every path of the whole-game replay (`replay.Observer`) and fed by a timeline's
steps (`ir.preload`); `pinned` gives its assets with their blocks, and the observer keeps the largest working set it
meets per table of sizes (the zoom-through revisit, ruling W4-R7, measures the stored scales with and without the turn
in one walk) with its site. Fed by a session's clock (`advance` with the item's start), a layer pins only the variants
still ahead of its running motions (`Piece`, ruling W4-R19's per-frame span; W4-R18 item 3: motions run in real time,
so what one has passed on the minimum-reading clock it has passed in every slower reading): a motion runs from the
layer's draw scales before its item to those after it, until a tween's, a fade's, a transform's or a camera's
immediate time, a track's length, a commit's lead and time with its staged changes' (a time that is a variable's, a
looping track and a shake: only a wait ends them); what is ahead at a time is the rest of a tween's on its curve (a
vblank late, the lesser progress of a linear and a reciprocal lerp; an unknown curve: all of it), a track's keyframes
from the start of its current segment on (from its loop keyframe too when it loops), else all of it."""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Protocol

from ..common import ConverterError
from ..gen import ops as g
from . import crop as cr
from . import model as ir
from .clock import VBLANK_US
from .scale import ONE, Region, Stored, depth_of, factor, level
from .span import Clock, Piece, Span
from .target import Tiles

TRANSITIONS = frozenset({"COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"})
CURVED = {"OBJ_TWEEN": "curve_move", "XFORM": "curve_scale", "CAMERA": "curve"}  # the curve that eases a scale
SOURCE_OF_CANVAS = Fraction(g.CANVAS["scale_num"], g.CANVAS["scale_den"])  # canvas scale's share of the source
CANVAS_FRAME = (g.CANVAS["source_width"], g.CANVAS["source_height"])  # a diffused variant's frame, source px
HALF = "half"  # a variant's derived key's kind (formats.toml [key.asset]: '<kind>:<parameters>:<source keys>')
DIFFUSE = "diffuse:"  # a diffused variant's derived key's kind (`ir.prerender`)
HARD_LIGHT = "hard-light"  # a hard-light picture's asset's derived key's kind (`ir.prerender.HARD_LIGHT`, ruling LR-2)
FOLLOWED = frozenset(
    {"BG_SET", "BG_FADE", "BG_RULE", "BG_SEQ", "XFORM", "CAMERA", "SHAKE", "SHAKE_STOP", "WAIT_FX", "RAIN"}
    | {"OBJ_SET", "OBJ_XFADE", "OBJ_TWEEN", "OBJ_TRACK", "OBJ_REMOVE", "OBJ_MASK", "DIFFUSE", "DIFFUSE_OFF"}
    | {"PARTICLES", "PARTICLES_OFF"}
)
ENDLESS = 1 << 62  # on the clock: a motion's end that only a wait settles
FULL = 256  # the `level` type's top: a diffusion's full level, the only one that draws its variants
BG = -1  # the background among the layers a motion moves
# the ops whose motion (a scale passed, a picture's fade) runs for one operand's time (ms)
TIMED = dict.fromkeys(("OBJ_TWEEN", "OBJ_XFADE", "XFORM", "CAMERA", "BG_FADE", "BG_RULE", "BG_SEQ"), "time") | {
    "OBJ_SET": "fade"
}


class ResidencyError(ConverterError):
    """A picture the working set cannot size (no frame), or a scene op whose operand is not immediate."""


@dataclass(frozen=True)
class Frame:
    """A picture asset's frame in source pixels and the frames it holds (a frame sequence's, a flipbook's patterns)."""

    width: int
    height: int
    count: int = 1


class Frames(Protocol):
    """Each picture asset's frame (None: one the converter cannot size)."""

    def get(self, identity: str) -> Frame | None: ...


def variant_key(picture: str, halvings: int) -> str:
    """The key of a picture's variant `halvings` halvings below its stored scale (the stored one: the picture's own)."""
    return picture if halvings == 0 else f"{HALF}:{halvings}:{picture}"


def picture_of(key: str, pictures: Mapping[str, object]) -> str | None:
    """The picture of `pictures` a pinned asset's key draws (a variant's, a cropped level's, a hard-light asset's: its
    picture's; None: another asset, a diffused variant)."""
    if key.startswith(f"{HARD_LIGHT}::"):
        return picture_of(key[len(HARD_LIGHT) + 2 :], pictures)
    if key in pictures:
        return key
    if key.startswith((f"{HALF}:", f"{cr.KIND}:")):
        return picture_of(key.split(":", 2)[2], pictures)
    return None


class Sizes:
    """The blocks of every picture's variants: `frames` per picture asset, `stored` per picture its stored scale and
    chain (`ir.scale.stored`), `tiles` the target's tile geometry. A picture the scale pass never saw drawn (a staged
    picture a transition dropped) is taken at canvas scale (`unsized`)."""

    def __init__(self, frames: Frames, stored: Mapping[str, Stored], tiles: Tiles) -> None:
        self.frames = frames
        self.stored = stored
        self.tiles = tiles
        self.unsized: set[str] = set()
        self._memo: dict[tuple[str, Fraction, Region | None], int] = {}

    def chain(self, picture: str) -> tuple[Fraction, ...]:
        """The picture's variant scales, largest first (a diffused variant: canvas scale)."""
        if picture.startswith(DIFFUSE):
            return (Fraction(1),)
        got = self.stored.get(picture)
        if got is None:
            self.unsized.add(picture)
            return (Fraction(1),)
        return got.chain

    def blocks(self, picture: str, scale: Fraction, region: Region | None = None) -> int:
        """The blocks of the picture's variant at `scale` (of canvas scale), or of its crop of `region`."""
        key = (picture, scale, region)
        got = self._memo.get(key)
        if got is None:
            if picture.startswith(DIFFUSE):
                f = Frame(*CANVAS_FRAME)
            else:
                f0 = self.frames.get(picture)
                if f0 is None:
                    raise ResidencyError(f"picture {picture!r} has no frame to size")
                f = f0 if region is None else Frame(region[2], region[3], f0.count)
            k = SOURCE_OF_CANVAS * scale
            w, h = -(-f.width * k.numerator // k.denominator), -(-f.height * k.numerator // k.denominator)
            got = f.count * self.tiles.blocks(w, h)
            self._memo[key] = got
        return got

    def variant(self, picture: str, k: int) -> tuple[str, int]:
        """Level `k` of the picture's chain as (key, blocks): its crop's where it has one."""
        v = self.chain(picture)[k]
        got = self.stored.get(picture)
        region = got.region(k) if got is not None else None
        if region is None:
            return variant_key(picture, k), self.blocks(picture, v)
        return cr.key(picture, region, k), self.blocks(picture, v, region)

    def drawn(self, picture: str, span: Span) -> list[tuple[str, int]]:
        """The variants draws of the picture at scales in `span` select (`ir.scale.level`), as (key, blocks): a level
        of a crop chain its crop's."""
        chain = self.chain(picture)
        return [self.variant(picture, k) for k in range(level(chain, span[1]), level(chain, span[0]) + 1)]

    def card(self, picture: str) -> int:
        """The blocks of all the picture's variants (its share of the card, as 8888), crops as stored."""
        return sum(self.variant(picture, k)[1] for k in range(len(self.chain(picture))))


@dataclass(frozen=True)
class Obj:
    """An object as the working set follows it: its picture, scale (16.16), sort key, running depth shake (amplitude,
    distance), the draw scales its running motion passed (None: settled), the pictures it still draws with their draw
    scales, its mask, whether it draws in hard light and, on the clock, its running motions (`Piece`)."""

    obj: int
    picture: str | None = None
    scale: int = ONE
    key: int = 0
    shake: int = 0
    distance: int = 0
    span: Span | None = None
    old: tuple[tuple[str, Fraction], ...] = ()
    mask: str | None = None
    hard: bool = False
    pieces: tuple[Piece, ...] = ()  # on the clock: the running motions its span is what is still ahead of


@dataclass(frozen=True)
class State:
    """The working set's scene along a path (hashable): the camera's scale, the background with its scales and span,
    the scene transform's scales, the pictures a background change still draws, the objects, the staged changes, a
    running transition's rule mask, the diffusion (its unit, step and whether it is still on) and, on the clock, the
    background's running motions (`Piece`) and when the rule mask's transition ends."""

    camera: int = ONE
    bg: str | None = None
    bg_scale: tuple[int, int] = (ONE, ONE)
    scene_scale: tuple[int, int] = (ONE, ONE)
    bg_span: Span | None = None
    bg_old: tuple[tuple[str, Fraction], ...] = ()
    objects: tuple[Obj, ...] = ()
    staged: tuple[ir.Op, ...] = ()
    rule: str | None = None
    rule_until: int | None = None  # on the clock: the rule mask's transition's end (us; None: a wait ends it)
    diffuse: tuple[str, int, bool] | None = None
    bg_pieces: tuple[Piece, ...] = ()  # on the clock: the background's running motions
    rain: tuple[str, bool] | None = None  # a running rain's mask (culled on the CPU) and whether the rain fades out
    lights: tuple[str, bool] | None = None  # the running particle layer's picture and whether the layer fades out

    def obj(self, k: int) -> Obj | None:
        return next((o for o in self.objects if o.obj == k), None)

    def with_obj(self, o: Obj) -> State:
        rest = tuple(x for x in self.objects if x.obj != o.obj)
        return replace(self, objects=tuple(sorted((*rest, o), key=lambda x: x.obj)))


class Peak:
    """The largest working set met (an accumulator): its blocks, where (unit, source offset; -1: an op no source
    command made) and the assets it pinned."""

    def __init__(self) -> None:
        self.blocks = 0
        self.site: tuple[str, int] = ("", -1)
        self.assets = 0


def _int(o: ir.Op, name: str) -> int:
    v = o[name]
    if not isinstance(v, int):
        raise ResidencyError(f"{o.name} at {o.src}: operand {name} is not immediate")
    return v


def _flags(o: ir.Op) -> int:
    v = o["flags"] if "flags" in [x.name for x in o.spec.fixed] else 0
    return v if isinstance(v, int) else 0


def _staged(o: ir.Op) -> bool:
    if o.spec.staged == "always":
        return True
    return o.spec.staged == "flag" and bool(_flags(o) & g.ObjFlags.STAGED)


def _asset(v: ir.Value) -> str | None:
    return v.identity if isinstance(v, ir.AssetRef) else None


def _ms(v: ir.Value) -> int | None:
    """A time operand's ms when it is an immediate (None: a variable's, known only to the session)."""
    if isinstance(v, int):
        return v
    return v.payload if isinstance(v, ir.Val) and v.kind == g.ValKind.IMM else None


def _rain(s: State, o: ir.Op) -> State:
    """A rain's mask (culled on the CPU) is pinned until its stop's fade ends (a wait on the rain) or a clear."""
    on, m = _int(o, "on"), _asset(o["mask"])
    return replace(s, rain=(m, False) if on and m else None if on or s.rain is None else (s.rain[0], True))


def _lights(s: State, o: ir.Op) -> State:
    """The lights' picture, pinned from `PARTICLES` until its stop's fade ends or a transition (ruling LR-40)."""
    on = (p, False) if o.name == "PARTICLES" and (p := _asset(o["picture"])) else None
    return replace(s, lights=on if o.name == "PARTICLES" else s.lights and (s.lights[0], True))


def _hull(a: Span | None, b: Span) -> Span:
    return b if a is None else (min(a[0], b[0]), max(a[1], b[1]))


class Pins:
    """The replay observer (`replay.Observer`, an accumulator) over the units' bodies (`bodies`, by name): see the
    module text. `tracks` maps a track asset to the properties it drives and its keyframes (x, y, scale, angle);
    `variants` per unit its diffusion variant table ((picture, step) -> variant key); `sizes` one table of sizes per
    measurement (the first is the build's); `limit` the pool, above which a site is recorded in `over` with its most
    blocks; `warp` the diffusion sites (unit, source offset) that take option B (`ir.prerender.fit`: no variants);
    with `uses` a set, each use met is added to it: (unit, body index, asset) where the build's pins gain the asset;
    `clock` what a session's clock follows a motion by (`advance`).
    `peaks` holds the largest working set per table."""

    def __init__(
        self,
        bodies: Mapping[str, Sequence[ir.Item]],
        tracks: Mapping[str, tuple[int, Sequence[tuple[int, int, int, int]]]],
        variants: Mapping[str, Mapping[tuple[str, int], str]],
        sizes: Sequence[Sizes],
        limit: int | None = None,
        warp: frozenset[tuple[str, int]] = frozenset(),
        uses: set[tuple[str, int, str]] | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.bodies = bodies
        self.tracks = tracks
        self.variants = variants
        self.sizes = sizes
        self.limit = limit
        self.warp = warp
        self.uses = uses
        self.track_times = clock.track_times if clock is not None else {}
        self.factor = clock.factor if clock is not None else None
        self.peaks = [Peak() for _ in sizes]
        self.over: dict[tuple[str, int], int] = {}
        self._at: tuple[str, int] = ("", -1)
        self._measured: set[Hashable] = set()
        self._keys: dict[tuple[State, Fraction], frozenset[str]] = {}

    def start(self) -> Hashable:
        return State()

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        assert isinstance(state, State)
        if index < 0:
            return state
        new, turn, union = self.advance(state, unit, index)
        if new is not state or union:
            self._measure(state if union else None, new, turn)
            if self.uses is not None:
                self.uses.update((unit, index, a) for a in self._pinned_keys(new, turn) - self._pinned_keys(state))
        return new

    def _pinned_keys(self, s: State, turn: Fraction = Fraction(1)) -> frozenset[str]:
        got = self._keys.get((s, turn))
        if got is None:
            got = self._keys[(s, turn)] = frozenset(self.pinned(s, 0, turn))
        return got

    def advance(
        self, s: State, unit: str, index: int, now: int | None = None, until: int | None = None
    ) -> tuple[State, Fraction, bool]:
        """The state once body item `index` of `unit` has run, the zoom-through's turn factor its frames reach (1:
        none) and whether it is a commit (its frames draw the scene before the batch, then after it). `now`: the
        item's start (us) on a session's clock, where a layer pins only what its running motions still pass (`_ahead`,
        ruling W4-R19: motions run in real time, so what one has passed on the minimum-reading clock it has passed in
        every slower reading; W4-R18 item 3: one that has ended is settled) and a `COMMIT_RULE`'s mask only until
        `until`, the end the clock gives its transition (render draws the mask only while the transition runs, and
        the runtime ends it at its time whatever wait follows); None (the replay, which has no clock): only a wait
        settles it."""
        if now is not None:
            s = self._ahead(s, now)
        it = self.bodies[unit][index]
        if isinstance(it, ir.Batch):
            self._at = (unit, -1 if it.commit.src is None else it.commit.src)
            new, turn = self._commit(s, it)
            if now is not None and until is not None and new.rule is not None:
                new = replace(new, rule_until=until)
            return self._clocked(s, self._widen(s, new), it, now), turn, True
        if isinstance(it, ir.Op) and it.name == "COMMIT_NOW":
            self._at = (unit, -1 if it.src is None else it.src)
            new, turn = self._commit(s, ir.Batch(it))
            return self._clocked(s, self._widen(s, new), ir.Batch(it), now), turn, True
        if isinstance(it, ir.Op) and it.name in FOLLOWED:
            self._at = (unit, -1 if it.src is None else it.src)
            new = self._op(s, it, unit)
            settled = new is s or it.name == "WAIT_FX"  # a wait ends the motion: nothing to widen
            return (new if settled else self._clocked(s, self._widen(s, new), it, now)), Fraction(1), False
        return s, Fraction(1), False

    # ---- on the clock: a layer pins what its running motions still pass ----------------------------------------------

    def at(self, s: State, now: int) -> State:
        """The state at `now` on a session's clock, before the body item starting then runs: what ended by then dropped
        (`_ahead`); `s` itself when nothing did."""
        return self._ahead(s, now)

    def _ahead(self, s: State, now: int) -> State:
        """The state at `now` with each layer's span what its running motions still pass, those ended dropped (the
        span settled when none is left), and a rule mask whose transition ended a vblank or more before `now` dropped
        (the frame whose step runs the item starting at `now` starts after that end, so it draws no transition)."""
        if s.rule_until is not None and now >= s.rule_until + VBLANK_US:
            s = replace(s, rule=None, rule_until=None)
        objs = tuple(self._obj_ahead(o, now) if o.pieces else o for o in s.objects)
        bg_pieces = tuple(p for p in s.bg_pieces if p.t1 > now)
        bg_span = self._hull_ahead(bg_pieces, now) if s.bg_pieces else s.bg_span
        if (
            bg_span == s.bg_span
            and bg_pieces == s.bg_pieces
            and all(a is b for a, b in zip(objs, s.objects, strict=True))
        ):
            return s
        return replace(s, objects=objs, bg_span=bg_span, bg_pieces=bg_pieces)

    def _obj_ahead(self, o: Obj, now: int) -> Obj:
        pieces = tuple(p for p in o.pieces if p.t1 > now)
        span = self._hull_ahead(pieces, now)
        return o if span == o.span and pieces == o.pieces else replace(o, span=span, pieces=pieces)

    def _hull_ahead(self, pieces: Sequence[Piece], now: int) -> Span | None:
        spans = [p.ahead(now, self.factor) for p in pieces]
        return (min(x[0] for x in spans), max(x[1] for x in spans)) if spans else None

    def _clocked(self, before: State, after: State, it: ir.Item, now: int | None) -> State:
        """`after` with the motions the item starts at `now` (`Piece`s: from each moved layer's draw scales before it
        to those after it, eased by the op's curve where the op is the item; a track through its keyframes, a staged
        one from its batch) added to the layers' running ones, and each layer's span what they still pass."""
        if now is None:
            return after
        end, _ = self._motion_end(it, now, before.staged)
        curve = self._curve(it)
        tracks = self._tracks(before, it, now)
        objs = []
        for o in after.objects:
            prev = before.obj(o.obj)
            pieces = o.pieces if o.span is not None else ()
            if o.picture is not None and prev is not None and prev.picture is not None and o.span is not None:
                was = self._eff(before, prev.scale, prev.shake, prev.distance)
                eff = self._eff(after, o.scale, o.shake, o.distance)
                if o.obj in tracks:
                    t0, t1, keys, loop = tracks[o.obj]
                    k0 = self._eff(after, ONE)[1]
                    spans = [(Fraction(sc, ONE) * k0, Fraction(sc, ONE) * k0) for _, sc in keys]
                    spans[0] = (min(spans[0][0], was[0]), max(spans[0][1], was[1]))
                    timed = tuple((ms * 1000, x) for (ms, _), x in zip(keys, spans, strict=True))
                    pieces = (*pieces, Piece(t0, t1, was, eff, keys=timed, loop=loop))
                elif eff != was:
                    pieces = (*pieces, Piece(now, end, was, eff, *(curve or (None, 0))))
            span = self._hull_ahead([p for p in pieces if p.t1 > now], now) if pieces else None
            objs.append(o if (span, pieces) == (o.span, o.pieces) else replace(o, span=span, pieces=pieces))
        bg_pieces = after.bg_pieces if after.bg_span is not None else ()
        if after.bg_span is not None and before.bg is not None and before.bg == after.bg:
            was, eff = self._eff_bg(before), self._eff_bg(after)
            if eff != was:
                bg_pieces = (*bg_pieces, Piece(now, end, was, eff, *(curve or (None, 0))))
        bg_span = self._hull_ahead([p for p in bg_pieces if p.t1 > now], now) if bg_pieces else None
        return replace(after, objects=tuple(objs), bg_pieces=bg_pieces, bg_span=bg_span)

    @staticmethod
    def _curve(it: ir.Item) -> tuple[str, int] | None:
        """The curve and time (ms) that ease the scale an op that is the item moves (None: none known)."""
        if not isinstance(it, ir.Op) or it.name not in CURVED:
            return None
        c, ms = it[CURVED[it.name]], _ms(it["time"])
        return (c.identity, ms) if isinstance(c, ir.CurveRef) and ms else None

    def _tracks(
        self, before: State, it: ir.Item, now: int
    ) -> dict[int, tuple[int, int, tuple[tuple[int, int], ...], int | None]]:
        """The tracks the item starts, by object: their start and end (us), keyframes (ms, scale) and loop keyframe;
        a staged one starts when its batch applies, after the commit's lead, within a vblank."""
        if isinstance(it, ir.Batch):
            names = [x.name for x in it.commit.spec.fixed]
            lead = _ms(it.commit["lead"]) if "lead" in names else 0
            t0 = now + (lead or 0) * 1000 + VBLANK_US
            ops: Sequence[ir.Op] = before.staged
        elif isinstance(it, ir.Op) and it.name == "OBJ_TRACK" and not _staged(it):
            t0, ops = now, (it,)
        else:
            return {}
        out: dict[int, tuple[int, int, tuple[tuple[int, int], ...], int | None]] = {}
        for o in ops:
            track = o["track"] if o.name == "OBJ_TRACK" else None
            if not isinstance(track, ir.AssetRef):
                continue
            props, keys = self.tracks.get(track.identity, (0, ()))
            times, loop = self.track_times.get(track.identity, ((), None))
            if not props & g.TweenProps.SCALE or not keys or len(times) != len(keys):
                continue
            d = self._duration(o)
            out[_int(o, "obj")] = (
                t0,
                ENDLESS if d is None else t0 + d * 1000,
                tuple(zip(times, (k[2] for k in keys), strict=True)),
                loop,
            )
        return out

    def _motion_end(self, it: ir.Item, now: int, staged: Sequence[ir.Op]) -> tuple[int, frozenset[int] | None]:
        """When the motion a body item starts at `now` ends (us; `ENDLESS` where its time is not an immediate, a
        looping or unknown track, a shake) and the layers it moves (objects, `BG`; None: every layer). A commit's
        changes (`staged`, its camera) start when its batch applies, after its lead, within a vblank, and its own
        transition runs its time: the sum bounds them."""
        if isinstance(it, ir.Batch):
            c = it.commit
            names = [x.name for x in c.spec.fixed]
            ms = [_ms(c[k]) for k in ("lead", "time") if k in names]
            moved = [self._duration(x) for x in (*staged, *(() if it.camera is None else (it.camera,)))]
            ms.append(None if None in moved else max((x or 0 for x in moved), default=0))
            got = None if None in ms else sum(x or 0 for x in ms)
            return (ENDLESS if got is None else now + got * 1000 + VBLANK_US), None
        assert isinstance(it, ir.Op)
        d = self._duration(it)
        end = ENDLESS if d is None else now + d * 1000
        n = it.name
        if n.startswith("OBJ_"):
            return end, frozenset({_int(it, "obj")})
        if n.startswith("BG_") or (n == "XFORM" and _int(it, "target") == g.Target.BACKGROUND):
            return end, frozenset({BG})
        if n in ("SHAKE", "SHAKE_STOP") and (t := _int(it, "target")) < g.LIMITS["objects"]:
            return end, frozenset({t})
        return end, None

    def _duration(self, o: ir.Op) -> int | None:
        """An op's motion time (ms; None: not known as an immediate, a looping or unknown track, a shake)."""
        if o.name == "OBJ_TRACK":
            track = o["track"]
            got = self.track_times.get(track.identity) if isinstance(track, ir.AssetRef) else None
            return None if got is None or got[1] is not None else (got[0][-1] if got[0] else 0)
        if o.name in ("SHAKE", "SHAKE_STOP"):
            return None
        return _ms(o[TIMED[o.name]]) if o.name in TIMED else 0

    # ---- what a state pins -------------------------------------------------------------------------------------------

    def _eff(self, s: State, scale: int, shake: int = 0, distance: int = 0) -> Span:
        """An object's draw scales (the larger axis), from its scale, a depth shake's factors, the scene and camera."""
        base = Fraction(scale, ONE)
        vs = [base]
        if shake and distance:
            z0 = depth_of(base, distance)
            vs += [factor(z0 - shake, distance), factor(z0 + shake, distance)]
        k = max(Fraction(s.scene_scale[0], ONE), Fraction(s.scene_scale[1], ONE)) * Fraction(s.camera, ONE)
        return (min(vs) * k, max(vs) * k)

    def _eff_bg(self, s: State) -> Span:
        sx, sy = (Fraction(a, ONE) * Fraction(b, ONE) for a, b in zip(s.bg_scale, s.scene_scale, strict=True))
        v = max(sx, sy) * Fraction(s.camera, ONE)
        return (v, v)

    def span(self, s: State, o: Obj | None = None) -> Span:
        """The draw scales (the larger axis) the background (`o` None) or an object passes: its running motion's with
        its own now (`ir.cost` prices a layer's pixels at the larger)."""
        if o is None:
            return _hull(s.bg_span, self._eff_bg(s))
        return _hull(o.span, self._eff(s, o.scale, o.shake, o.distance))

    def layers(self, s: State) -> list[tuple[str, Span, bool]]:
        """What the state draws or holds: each picture with the draw scales it passes and whether it is drawn in hard
        light (see the module text)."""
        cam = Fraction(s.camera, ONE)
        out: list[tuple[str, Span, bool]] = []
        if s.bg is not None:
            out.append((s.bg, self.span(s), False))
        out += [(p, (v, v), False) for p, v in s.bg_old]
        if s.rule is not None:
            out.append((s.rule, (cam, cam), False))
        if s.rain is not None:
            out.append((s.rain[0], (cam, cam), False))
        if s.lights is not None:  # drawn as copies up to its canvas-scale size (render.md section 8)
            out.append((s.lights[0], (Fraction(1), Fraction(1)), False))
        for o in s.objects:
            if o.picture is not None:
                out.append((o.picture, self.span(s, o), o.hard))
            out += [(p, (v, v), False) for p, v in o.old]
            if o.mask is not None:
                out.append((o.mask, (cam, cam), False))
        out += self._staged_layers(s, cam)
        if s.diffuse is not None:  # every picture drawn, those still fading out too (render_plan.c `varied`)
            table_of = self.variants.get(s.diffuse[0], {})
            drawn = [s.bg, *(p for p, _ in s.bg_old)]
            for o in s.objects:
                drawn += [o.picture, *(p for p, _ in o.old)]
            for p in drawn:
                variant = table_of.get((p, s.diffuse[1])) if p is not None else None
                if variant is not None:
                    out.append((variant, (Fraction(1), Fraction(1)), False))
        return out

    def _staged_layers(self, s: State, cam: Fraction) -> list[tuple[str, Span, bool]]:
        """The staged batch's pictures with their draw scales: each that the batch draws as it applies its ops in
        order (a cross-fade with only_shown on an object that shows nothing then draws nothing, `_object`)."""
        out: list[tuple[str, Span, bool]] = []
        shown = {o.obj for o in s.objects if o.picture is not None}  # showing a picture as the batch applies its ops
        for x in s.staged:
            p = _asset(x["asset"]) if x.name in ("BG_SET", "OBJ_SET", "OBJ_XFADE") else None
            if x.name == "OBJ_XFADE" and _flags(x) & g.ObjFlags.ONLY_SHOWN and _int(x, "obj") not in shown:
                continue  # it draws nothing: an empty object stays empty (`_object`)
            if x.name in ("OBJ_SET", "OBJ_XFADE"):
                shown.add(_int(x, "obj"))
            elif x.name == "OBJ_REMOVE":
                shown.discard(_int(x, "obj"))
            if p is None:
                continue
            if x.name == "BG_SET":
                v = max(Fraction(s.scene_scale[0], ONE), Fraction(s.scene_scale[1], ONE)) * cam
                out.append((p, (v, v), False))
            else:
                cur = s.obj(_int(x, "obj"))
                scale = _int(x, "scale") if x.name == "OBJ_SET" else (cur.scale if cur is not None else ONE)
                out.append((p, self._eff(s, scale), False))
        return out

    def pinned(self, s: State, table: int = 0, turn: Fraction = Fraction(1)) -> dict[str, int]:
        """The assets the state pins with their blocks; `turn` the zoom-through's turn factor its frames reach."""
        sizes = self.sizes[table]
        out: dict[str, int] = {}
        for picture, span, _ in self.layers(s):
            reach = span if turn == 1 else (span[0], max(span[1], span[1] * turn))
            out |= dict(sizes.drawn(picture, reach))
        return out

    def _measure(self, before: State | None, s: State, turn: Fraction) -> None:
        key = (before, s, turn)
        if key in self._measured:
            return
        self._measured.add(key)
        for k, peak in enumerate(self.peaks):
            got = self.pinned(s, k, turn)
            if before is not None:
                got = self.pinned(before, k) | got
            total = sum(got.values())
            if total > peak.blocks:
                peak.blocks, peak.site, peak.assets = total, self._at, len(got)
            if k == 0 and self.limit is not None and total > self.limit:
                self.over[self._at] = max(self.over.get(self._at, 0), total)

    # ---- spans: the scales a running motion passes ------------------------------------------------------------------

    def _widen(self, s: State, new: State) -> State:
        """`new` with each layer's span widened by the scale it had before (the same picture on the same target)."""
        objs = []
        changed = False
        for o in new.objects:
            prev = s.obj(o.obj)
            x = o
            if prev is not None and prev.picture is not None and prev.picture == o.picture:
                eff = self._eff(new, o.scale, o.shake, o.distance)
                before = _hull(prev.span, self._eff(s, prev.scale, prev.shake, prev.distance))
                span = _hull(_hull(o.span, before), eff)
                if span != eff and span != o.span:
                    x = replace(o, span=span)
                    changed = True
            objs.append(x)
        if changed:
            new = replace(new, objects=tuple(objs))
        if s.bg is not None and s.bg == new.bg:
            eff = self._eff_bg(new)
            span = _hull(_hull(new.bg_span, _hull(s.bg_span, self._eff_bg(s))), eff)
            if span != eff and span != new.bg_span:
                new = replace(new, bg_span=span)
        return new

    def _settle(self, s: State, o: ir.Op) -> State:
        """A wait on a target: its motion, the pictures it still draws and a background change's old picture end."""
        target = _int(o, "target")
        if target < g.LIMITS["objects"]:
            cur = s.obj(target)
            mask = None if cur is None or cur.picture is None else cur.mask  # a removal frees it with the object
            return s if cur is None else s.with_obj(replace(cur, span=None, old=(), pieces=(), mask=mask))
        if target == g.Target.BACKGROUND:
            return replace(s, bg_span=None, bg_old=(), bg_pieces=())
        if target == g.Target.SCENE:
            objs = tuple(
                replace(x, span=None, pieces=(), mask=x.mask if x.picture or x.old else None) for x in s.objects
            )
            return replace(s, bg_span=None, bg_old=(), rule=None, rule_until=None, objects=objs, bg_pieces=())
        if target == g.Target.DIFFUSION and s.diffuse is not None and not s.diffuse[2]:
            return replace(s, diffuse=None)
        if target == g.Target.RAIN and s.rain is not None and s.rain[1]:
            return replace(s, rain=None)
        return replace(s, lights=None) if target == g.Target.PARTICLES and s.lights and s.lights[1] else s

    # ---- ops -------------------------------------------------------------------------------------------------------

    def _op(self, s: State, o: ir.Op, unit: str) -> State:
        n = o.name
        if _staged(o):
            return replace(s, staged=(*s.staged, o)) if n in ("BG_SET", "RAIN") or n.startswith("OBJ_") else s
        if n == "DIFFUSE":  # option B draws no variant, nor a level below full: the warp (render.md section 8.1)
            level = o["level"]  # a variable's may be full
            level = level.payload if isinstance(level, ir.Val) and level.kind == g.ValKind.IMM else level
            on = (unit, -1 if o.src is None else o.src) not in self.warp and (
                not isinstance(level, int) or level >= FULL
            )
            return replace(s, diffuse=(unit, _int(o, "step"), True) if on else None)
        if n.startswith("OBJ_"):
            return self._object(s, o)
        return self._scene_op(s, o)

    def _scene_op(self, s: State, o: ir.Op) -> State:
        n = o.name
        if n == "WAIT_FX":
            return self._settle(s, o)
        if n == "CAMERA":
            return replace(s, camera=_int(o, "scale"))
        if n == "DIFFUSE_OFF":
            return s if s.diffuse is None else replace(s, diffuse=(*s.diffuse[:2], False))
        if n in ("BG_FADE", "BG_RULE", "BG_SEQ"):  # a change during a change forces the first to its end (section 3.2)
            old: tuple[tuple[str, Fraction], ...] = ()
            if s.bg is not None:
                old = ((s.bg, self._eff_bg(s)[1]),)
            if n == "BG_RULE" and (m := _asset(o["mask"])) is not None:
                old = (*old, (m, Fraction(s.camera, ONE)))
            return replace(s, bg=_asset(o["asset"]), bg_scale=(ONE, ONE), bg_span=None, bg_old=old)
        if n == "XFORM":
            scales = (_int(o, "scale"), _int(o, "scale_y"))
            if _int(o, "target") == g.Target.BACKGROUND:
                return replace(s, bg_scale=scales)
            return replace(s, scene_scale=scales)
        if n in ("SHAKE", "SHAKE_STOP"):
            return self._shake(s, o)
        return _lights(s, o) if n in ("PARTICLES", "PARTICLES_OFF") else _rain(s, o) if n == "RAIN" else s

    def _shake(self, s: State, o: ir.Op) -> State:
        target = _int(o, "target")
        depth = o.name == "SHAKE" and bool(_flags(o) & g.ShakeFlags.DEPTH)
        if target < g.LIMITS["objects"]:
            cur = s.obj(target)
            if cur is None:
                return s
            amp, dist = (_int(o, "amplitude"), _int(o, "distance")) if depth and cur.picture is not None else (0, 0)
            return s.with_obj(replace(cur, shake=amp if dist else 0, distance=dist if amp else 0))
        if target == g.Target.SCENE:
            return replace(s, objects=tuple(replace(x, shake=0, distance=0) for x in s.objects))
        return s

    def _object(self, s: State, o: ir.Op) -> State:
        n = o.name
        k = _int(o, "obj")
        cur = s.obj(k) or Obj(k)
        here = self._eff(s, cur.scale, cur.shake, cur.distance)[1]
        shown = ((cur.picture, here),) if cur.picture is not None else ()
        if n == "OBJ_MASK":
            return s.with_obj(replace(cur, mask=_asset(o["mask"])))
        if n == "OBJ_REMOVE":  # its fade still draws the picture
            return s.with_obj(replace(cur, picture=None, shake=0, distance=0, span=None, old=(*cur.old, *shown)))
        if n == "OBJ_SET":
            keep = bool(_flags(o) & (g.ObjFlags.FADE_OUT_SHOWN | g.ObjFlags.XFADE_SHOWN))
            hard = _int(o, "blend") == g.Blend.HARD_LIGHT
            new = Obj(k, _asset(o["asset"]), _int(o, "scale"), _int(o, "key"), old=shown if keep else (), hard=hard)
            return s.with_obj(new)
        if n == "OBJ_XFADE":
            if not shown and _flags(o) & g.ObjFlags.ONLY_SHOWN:
                return s
            # a fade during a fade forces the first to its end (render.md section 9, chaining): only the shown one
            return s.with_obj(replace(cur, picture=_asset(o["asset"]), old=shown))
        return self._motion(s, o, cur)

    def _motion(self, s: State, o: ir.Op, cur: Obj) -> State:
        """A tween's or track's new scale (a track's keyframes bound the scales it passes)."""
        if o.name == "OBJ_TWEEN" and _int(o, "props") & g.TweenProps.SCALE:
            return s.with_obj(replace(cur, scale=_int(o, "scale")))
        if o.name != "OBJ_TRACK":
            return s
        track = o["track"]
        props, keys = self.tracks.get(track.identity, (0, ())) if isinstance(track, ir.AssetRef) else (0, ())
        if not props & g.TweenProps.SCALE or not keys:
            return s
        scales = [Fraction(x[2], ONE) for x in keys]
        k0 = self._eff(s, ONE)[1]
        span = _hull(cur.span, (min(scales) * k0, max(scales) * k0))
        return s.with_obj(replace(cur, scale=keys[-1][2], span=span))

    # ---- commits ---------------------------------------------------------------------------------------------------

    def _commit(self, s: State, b: ir.Batch) -> tuple[State, Fraction]:
        c = b.commit
        below = _int(c, "clear_below") if c.name in TRANSITIONS else 0
        staged = s.staged
        if below:
            gone = {o.obj for o in s.objects if o.key < below}
            staged = tuple(
                x for x in staged if not x.name.startswith("OBJ_") or x.name == "OBJ_SET" or _int(x, "obj") not in gone
            )
            s = replace(s, objects=tuple(Obj(o.obj, key=o.key) if o.obj in gone else o for o in s.objects))
        s = replace(s, staged=())
        if c.name in TRANSITIONS:  # the batch deletes the diffusion and the lights (section 3.1); the rule mask runs
            mask = _asset(c["mask"]) if c.name == "COMMIT_RULE" else None
            s = replace(s, diffuse=None, lights=None, rule=mask, rule_until=None)
        if below:  # and a clear the rain (`ir.effects`) and the background, which a staged BG_SET then sets (LR-69)
            s = replace(s, rain=None, bg=None, bg_scale=(ONE, ONE), bg_span=None, bg_old=(), bg_pieces=())
        if b.camera is not None:
            s = replace(s, camera=_int(b.camera, "scale"))
        for x in staged:
            if x.name == "BG_SET":
                s = replace(s, bg=_asset(x["asset"]), bg_scale=(ONE, ONE), bg_span=None, bg_old=())
            elif x.name == "RAIN":
                s = _rain(s, x)
            else:
                s = self._object(s, x)
        turn = Fraction(1)
        if c.name == "COMMIT_MOVE" and _int(c, "mode") == g.Move.ZOOM_THROUGH and _int(c, "scale"):
            turn = Fraction(_int(c, "scale"), ONE)
        return s, turn
