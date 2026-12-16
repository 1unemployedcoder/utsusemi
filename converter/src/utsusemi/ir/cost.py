# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md sections 2 (hard light's two passes), 3.2-3.3 (the op-ordered active sets, the pass
# order), 5 (the moving masked sprite's coverage composite), 6 (the frame budget, opaque-cell culling and the remedies),
# 7 (the blur's width and factor), 8 (the effects' costs), 8.1 (diffusion's options), 9 (the cross-fade classes) and 12;
# spec/bytecode.toml (the effect ops' operands and docs); spec/cost-model.toml; analysis note A-14 section 3.6 (the
# lights' and the rain's live counts); rulings W4-R16, W4-R17, W4-R21, W4-R22 and W4-R23.
"""Pass 10, the cost (docs/design/subsystems/converter.md section 3; render.md sections 6 and 12; decision D11 of wave
4): the GE's work of every frame of every path a player can take, priced from the target's cost model
(`ir.target.Costs`: Check 3's rates at their medians and the load's term, ruling LR-191), after opaque-cell culling
(`ir.cull`), with render.md section 6's remedies, the most expensive frames and the stacks Check 3 item 3 replays.

The frames are the op-ordered active sets (render.md sections 3.2, 12): an effect runs from its start op to a wait on
its target, its end op or a forced end, whatever the click timing. So the whole-game replay (`replay.Observer`, no
clock) meets every frame a player can see as the state during some body item: an op that waits (a layer's end op, a
window's hide, a transition) draws during its wait what fades out in it; a commit draws two kinds of frame, the commit
frame (the scene before its batch and the copy into SNAP) and the transition's (the scene after it, the composite of
SNAP, a rule's alpha pass), and a zoom-through a third from its turn: the new scene drawn transformed from its stored
levels (render.md section 3.3's table, ruling LR-109), each picture at its draw scale times the turn's, with no copy and
no composite, priced at its bound (the culling's geometry has no zoom); every other item draws the state after it until
the next.

What a frame draws: the scene of the working set's model (`residency.Pins`: the background and the pictures a background
change still draws, the objects at the draw scales their running motions pass and the pictures they still draw while
they fade, held until a wait) and the effects this pass follows (`Fx`): the window and its style, the colour filter, the
blur's half-width range and the op that set it, the magnifier, diffusion, the lights and the rain with their live
bounds, a running `BG_RULE`'s mask, the objects whose fade is a cross-fade, the staged layer ends (applied with their
batch); and its geometry (`ir.draws` with its placements followed, `ir.cull.Pose`), which the culling reads.

Prices (`Stack`, `Pricing`): a layer's covered pixels — its bound, its frame at canvas scale times the larger draw scale
its motion passes, at most the screen, and where that bound puts the frame over the budget, the pixels it draws after
culling at every geometry its site meets it with (`ir.cull`: the hull of its alpha crop's rectangles at its motions'
ends, less the cells opaque layers above cover whole) — at the object rate, twice in hard light, a picture's diffused
variant as the picture; a moving masked sprite's coverage composite per pixel of its footprint (render.md section 5); a
clear without a background; a running `BG_RULE`'s or `COMMIT_RULE`'s alpha pass; the filter's pass by kind; the blur at
the costliest width its half-width range passes (a fade passes every width between its ends, the narrow path's included;
a width of one draws nothing), each width at its own price (Check 3 item 1's fifth run, ruling LR-179: a narrow width's
measured cost, a wide width the line through the measured wide widths over the pixels fx_blur's passes draw plus the
most a measured width lies above it; with a rule transition in the frame, its composite or a rule's pass, the figures
measured with one), at twice its width's factor where its `BLUR` carries one; the magnifier; diffusion's warp where it
draws option B: at the sites pass 8 gives it, and at an option-A site while its level fades or stands below full, where
A's variants would not be exact (ruling W4-R21); the window band by style; the lights the GE draws (the share of the
live ones a frame shows, analysis note A-18; ruling LR-30) with the glow's band passes (ruling LR-40) and the streaks it
draws (likewise, ruling LR-51), each at its rate; the CPU's update of every live light and streak and the draw it builds
of the drawn lights (the fx smoke's measurement, ruling LR-51). A cross-fading object by its pair's class: G two draws
of the larger picture (its first pass cuts the frame by the old picture's alpha and adds its colour: lane HITCHGE), C
those and its difference box's screen pixels at the coverage rate and a draw's (Check 3 item 2 measured the box against
class G's three passes, whose first left the box out), X two draws (render.md section 9). Every rate is a median beside
the load: a frame adds the list's fixed time and, once, the load's term from its median to its p99, but a frame whose
blur is priced (Check 3 item 1's p99 beside the load carries it; ruling LR-191).

Remedies (render.md sections 6, 9; ruling W4-R23), for a frame over the GE budget, in order: the blur factor (the `BLUR`
op whose effect the frame draws gets the smallest factor above the width's own when that alone brings the frame under,
the default otherwise; every frame of that blur then takes the price of its new path); its class-C pairs moved to class
X, the largest saving first (the unit's pair table: the pair's every fade then takes the approximation; a class-G pair
draws what class X draws, so it keeps its exact mix); the factor with those moves; a frame still over fails with its
site and what tips it (the masked composites, the lights and the rain, the blur, or its pictures). Live bounds (A-14
section 3.6): a `PARTICLES` site's lights are the births within the longest slot time at its interval, at most the
game's group maximum; a `RAIN` site's streaks its amount times the stages a drop lives; each against the runtime's
cap."""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from ..common import ConverterError
from ..gen import ops as g
from ..gen import params
from . import cull
from . import draws as dr
from . import model as ir
from .residency import SOURCE_OF_CANVAS, TRANSITIONS, Frames, Pins, Sizes, State
from .scale import level
from .target import Costs

G, C, X, X_NEW = 0, 1, 2, 3  # a pair's methods (formats.toml `[unit.pair]`, `ir.model.Pair`): class X in two orders
FULL = 256  # the `level` type's top: full
BOX = (params.RUNTIME_RENDER_PARAMS_CROSSFADE_BOX_W_PX, params.RUNTIME_RENDER_PARAMS_CROSSFADE_BOX_H_PX)
SHIFT = 1  # the blur factor's shift a site over the budget gets: twice its width's own, the wide path at a narrow width
OFF_OPS = frozenset({"FILTER_OFF", "BLUR_OFF", "MAGNIFY_OFF", "DIFFUSE_OFF"})  # a layer's end op: it fades in its wait
FOLLOWED = OFF_OPS | {"FILTER", "BLUR", "MAGNIFY", "DIFFUSE", "PARTICLES", "PARTICLES_OFF", "RAIN", "WAIT_FX"}
FOLLOWED |= {"WINDOW_SHOW", "WINDOW_HIDE", "WINDOW_STYLE", "BG_RULE", "BG_FADE", "BG_SEQ", "OBJ_SET", "OBJ_XFADE"}
FOLLOWED |= {"OBJ_REMOVE"}


class CostError(ConverterError):
    """An effect op whose operand the cost needs is not immediate."""


Site = tuple[str, int]  # (unit, source offset of the command the item comes from; -1: none before it)
At = tuple[str, int]  # (unit, body index) of an op


@dataclass(frozen=True)
class Fx:
    """The effects a frame draws besides the scene (hashable): the window (shown, style), the filter's kind, the blur's
    half-width range its frames pass and its target (source px) with the `BLUR` op that set it, the magnifier,
    diffusion (option B there, its level, its level fading), the live lights and the rain's streaks with whether each
    fades out, a running `BG_RULE`'s mask, the objects cross-fading (object, unit of the fade op) and the staged layer
    ends; `zoom` the factor a zoom-through's turn magnifies the scene band by (1: none)."""

    window: tuple[bool, int] = (False, int(g.Window.ADV))
    filter: int | None = None
    blur: tuple[int, int, int] | None = None
    blur_at: At | None = None
    magnify: bool = False
    diffuse: tuple[bool, int, bool] | None = None
    lights: tuple[int, bool] | None = None
    rain: tuple[int, bool] | None = None
    bg_rule: str | None = None
    xfades: tuple[tuple[int, str], ...] = ()
    staged: tuple[ir.Op, ...] = ()
    zoom: Fraction = Fraction(1)


Key = tuple[State, Fx, str, tuple[tuple[str, float], ...]]  # a frame's stack: the scene, the effects, unit, passes
Frame = tuple[Site, Key, tuple[dr.State | None, cull.Pose | None]]  # a frame an item draws, with its geometry


@dataclass(frozen=True)
class Layer:
    """A picture a frame draws: what it is (`background`, `object`, `fading`), its asset, the bound of its covered
    pixels, its draws, its object (None: the background), whether it sits at its object's placement (False: an
    outgoing, fading-out or older picture) and the draw scale its bound is taken at (of canvas scale)."""

    kind: str
    picture: str
    px: int
    draws: int = 1
    obj: int | None = None
    followed: bool = True
    scale: Fraction = Fraction(1)
    minified: float = 0.0  # the texels a drawn pixel reads beyond one (`Cost.minified`)


@dataclass(frozen=True)
class Fade:
    """An object's cross-fade a frame draws: its pair (the unit whose table holds it, old, new), the bound of the larger
    of the two pictures' covered pixels, the screen pixels of its difference box (class C's), its object and the larger
    of the two pictures' draw scales."""

    unit: str
    old: str
    new: str
    px: int
    box: int
    obj: int = 0
    scale: Fraction = Fraction(1)
    px_new: int = 0  # the bounds of each picture's own covered pixels (each drawn once: ruling LR-200)
    px_old: int = 0
    k_new: float = 0.0  # the texels a drawn pixel of each reads beyond one (`Cost.minified`)
    k_old: float = 0.0


@dataclass(frozen=True)
class Stack:
    """One frame's work: its pictures, its cross-fades, its other passes with their cost (ms), its moving masked sprites
    (picture, object, the bound of their footprint, its draw scale), its live lights and streaks, the `BLUR` op its blur
    comes from, the blur's price with that op's factor (ms) and the width its price is taken at (0: no blur)."""

    layers: tuple[Layer, ...]
    fades: tuple[Fade, ...]
    passes: tuple[tuple[str, float], ...]
    masked: tuple[tuple[str, int, int, Fraction], ...] = ()
    lights: int = 0
    streaks: int = 0
    blur_at: At | None = None
    blur_factor_ms: float = 0.0
    blur_w: int = 0


@dataclass(frozen=True)
class Drawn:
    """A frame's pixels as priced: per layer, per cross-fade (its larger picture) and per moving masked sprite; per
    cross-fade its new and its old picture's (each drawn once, ruling LR-200), and the cross-fades whose own time has
    ended on the session clock (`ir.clocked`, ruling LR-193: such an object draws its new picture only)."""

    layers: tuple[int, ...]
    fades: tuple[int, ...]
    masked: tuple[int, ...]
    fades_new: tuple[int, ...] = ()
    ended: frozenset[int] = frozenset()
    fades_old: tuple[int, ...] = ()


def _int(o: ir.Op, name: str) -> int:
    v = o[name]
    if isinstance(v, ir.Val) and v.kind == g.ValKind.IMM:
        return v.payload
    if not isinstance(v, int):
        raise CostError(f"{o.name} at {o.src}: operand {name} is not immediate")
    return v


def _flags(o: ir.Op) -> int:
    return _int(o, "flags") if "flags" in [x.name for x in o.spec.fixed] else 0


def _staged(o: ir.Op) -> bool:
    return o.spec.staged == "always" or (o.spec.staged == "flag" and bool(_flags(o) & g.ObjFlags.STAGED))


def _asset(v: ir.Value) -> str | None:
    return v.identity if isinstance(v, ir.AssetRef) else None


def width(half: int) -> int:
    """The blur's box width at canvas scale for a half-width in source px (render.md section 7): 2 round(L x canvas
    scale) + 1, half up, as the runtime takes it (render.c)."""
    num, den = g.CANVAS["scale_num"], g.CANVAS["scale_den"]
    return 2 * ((2 * half * num + den) // (2 * den)) + 1


class Cost:
    """The replay observer (`replay.Observer`, an accumulator) over the units (by name): see the module text. `pins` the
    working set's scene model over the same bodies (its `advance` alone is used), `frames` each picture's frame, `sizes`
    the stored scales and chains (the variant a fade draws), `warp` the diffusion sites that take option B (pass 8),
    `costs` the target's cost model; `culling` the geometry (`ir.draws` over the same bodies, its placements followed)
    and the culler (None: every frame at its bound)."""

    def __init__(
        self,
        units: Mapping[str, ir.Unit],
        pins: Pins,
        sized: tuple[Frames, Sizes],
        warp: frozenset[tuple[str, int]],
        costs: Costs,
        culling: tuple[dr.Draws, cull.Culler] | None = None,
    ) -> None:
        self.units = units
        self.pins = pins
        self.frames, self.sizes = sized
        self.warp = warp
        self.costs = costs
        self.culling = culling
        self.pairs = {n: {(p.old.identity, p.new.identity): p for p in u.pairs} for n, u in units.items()}
        self.sites = {n: _sites(u.body) for n, u in units.items()}
        self.at: dict[Site, set[Stack]] = {}
        self.geos: dict[tuple[Site, Stack], set[tuple[State, cull.Geo]]] = {}
        self.bounds: dict[str, dict[Site, int]] = {"lights": {}, "streaks": {}}
        self.unsized: set[str] = set()
        self._stacks: dict[Key, Stack] = {}
        self._px: dict[tuple[str, Fraction], int] = {}
        from .pricing import Pricing  # the prices are pricing's, which reads this module's stacks

        self.initial = Pricing(costs, {(u, o, n): p.method for u, t in self.pairs.items() for (o, n), p in t.items()})

    def start(self) -> Hashable:
        return (State(), Fx(), dr.State(), cull.Pose())

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        new, frames = self.step(state, unit, index)
        for site, key, geo in frames:
            self._frame(site, key, geo)
        return new

    def step(self, state: Hashable, unit: str, index: int) -> tuple[Hashable, list[Frame]]:
        """The state after a body item and the frames it draws (each its site, stack key and geometry), recording
        nothing: the replay's step (`after`) and a session's on the clock (`ir.clocked`)."""
        assert isinstance(state, tuple)
        s, fx, g0, p0 = state
        assert isinstance(s, State) and isinstance(fx, Fx)
        if index < 0:
            return state, []
        it = self.units[unit].body[index]
        site = (unit, self.sites[unit][index])
        new, turn, _ = self.pins.advance(s, unit, index)
        g1, p1 = g0, p0
        if self.culling is not None:
            g1, p1 = self.culling[0].after(g0, unit, index), cull.follow(p0, g0, it, self.culling[0].tracks)
        moved = new is not s or g1 is not g0 or p1 is not p0
        if isinstance(it, ir.Batch) or (isinstance(it, ir.Op) and it.name == "COMMIT_NOW"):
            batch = it if isinstance(it, ir.Batch) else ir.Batch(it)
            post = self._commit(fx, s, new, batch, site)
            c = batch.commit
            if c.name in TRANSITIONS:
                extra = [("composite", self.costs.composite_ms)]
                if c.name == "COMMIT_RULE":
                    extra.append(("rule", self.costs.rule_ms))
                frames = [
                    (site, (s, fx, unit, (("copy", self.costs.copy_ms),)), (g0, p0)),
                    (site, (new, post, unit, tuple(extra)), (g1, p1)),
                ]
                if turn != 1:  # a zoom-through's turn and second half: the new scene drawn magnified (module text)
                    frames.append((site, (new, replace(post, zoom=turn), unit, ()), (None, None)))
            else:
                frames = [(site, (s, fx, unit, ()), (g0, p0)), (site, (new, post, unit, ()), (g1, p1))]
            return (new, post, g1, p1), frames
        if not isinstance(it, ir.Op):
            return ((new, fx, g1, p1) if moved else state), []
        if it.name in FOLLOWED:
            during, post = self._op(fx, s, it, (unit, index), site)
        else:
            during = post = fx
        # a wait's frames draw what it waits for, the state before it (priced where that began); it only settles
        frames = []
        if it.name != "WAIT_FX" and (moved or during is not fx or post is not fx):
            frames.append((site, (new, during, unit, ()), (g1, p1)))
        return ((new, post, g1, p1) if (moved or post is not fx) else state), frames

    # ---- the effects ------------------------------------------------------------------------------------------------

    def _op(self, fx: Fx, s: State, o: ir.Op, at: At, site: Site) -> tuple[Fx, Fx]:
        """The effects during the op's frames and after it."""
        n = o.name
        if _staged(o) and n in ("PARTICLES_OFF", "RAIN"):
            return fx, replace(fx, staged=(*fx.staged, o))
        if n in OFF_OPS:
            return self._fading(fx, n), self._off(fx, n)
        if n == "WINDOW_SHOW":
            return replace(fx, window=(True, fx.window[1])), replace(fx, window=(True, fx.window[1]))
        if n == "WINDOW_HIDE":
            return fx, replace(fx, window=(False, fx.window[1]))
        if n == "WINDOW_STYLE":
            style = _int(o, "style")
            return fx, (fx if style == fx.window[1] else replace(fx, window=(False, style)))
        if n == "WAIT_FX":
            return fx, self._settle(fx, _int(o, "target"))
        if n.startswith(("OBJ_", "BG_")):
            post = self._object(fx, s, o, at[0])
            return post, post
        post = self._layer(fx, o, at, site)
        return post, post

    def _layer(self, fx: Fx, o: ir.Op, at: At, site: Site) -> Fx:
        n = o.name
        if n == "FILTER":
            return replace(fx, filter=_int(o, "kind"))
        if n == "BLUR":
            new = _int(o, "level")
            if not _int(o, "time"):
                return replace(fx, blur=(new, new, new), blur_at=at)
            cur = fx.blur[2] if fx.blur is not None else 0  # a re-issue tweens from the strength on (render.md 7)
            return replace(fx, blur=(min(cur, new), max(cur, new), new), blur_at=at)
        if n == "MAGNIFY":
            return replace(fx, magnify=True)
        if n == "DIFFUSE":
            lv = _int(o, "level")
            was = fx.diffuse[1] if fx.diffuse is not None else 0
            fading = bool(_int(o, "time")) and lv != was
            return replace(fx, diffuse=((at[0], -1 if o.src is None else o.src) in self.warp, lv, fading))
        return self._emitter(fx, o, site)

    def _emitter(self, fx: Fx, o: ir.Op, site: Site) -> Fx:
        """The lights and the rain: on with their live bound, or fading out until a wait on their layer."""
        n = o.name
        if n == "PARTICLES":
            return replace(fx, lights=(self._lights(o, site), False))
        if n == "PARTICLES_OFF":
            return fx if fx.lights is None else replace(fx, lights=(fx.lights[0], True))
        if n == "RAIN":
            if _int(o, "on"):
                return replace(fx, rain=(self._streaks(o, site), False))
            return fx if fx.rain is None else replace(fx, rain=(fx.rain[0], True))
        return fx

    def _fading(self, fx: Fx, n: str) -> Fx:
        """A layer's end op: during its wait the layer fades out (the blur through every smaller width)."""
        if n == "BLUR_OFF" and fx.blur is not None:
            return replace(fx, blur=(0, max(fx.blur[1], fx.blur[2]), 0))
        if n == "DIFFUSE_OFF" and fx.diffuse is not None:
            return replace(fx, diffuse=(fx.diffuse[0], fx.diffuse[1], True))
        return fx

    @staticmethod
    def _off(fx: Fx, n: str) -> Fx:
        if n == "FILTER_OFF":
            return replace(fx, filter=None)
        if n == "BLUR_OFF":
            return replace(fx, blur=None, blur_at=None)
        if n == "MAGNIFY_OFF":
            return replace(fx, magnify=False)
        return replace(fx, diffuse=None)

    @staticmethod
    def _settle(fx: Fx, target: int) -> Fx:
        """A wait on a target: its running change ends (a tween at its end, a fade-out gone)."""
        if target < g.LIMITS["objects"]:
            return replace(fx, xfades=tuple(x for x in fx.xfades if x[0] != target))
        if target == g.Target.SCENE:
            return replace(fx, xfades=(), bg_rule=None)
        if target == g.Target.BACKGROUND:
            return replace(fx, bg_rule=None)
        if target == g.Target.BLUR and fx.blur is not None:
            return replace(fx, blur=(fx.blur[2], fx.blur[2], fx.blur[2]))
        if target == g.Target.DIFFUSION and fx.diffuse is not None:
            return replace(fx, diffuse=(fx.diffuse[0], fx.diffuse[1], False))
        if target == g.Target.PARTICLES and fx.lights is not None and fx.lights[1]:
            return replace(fx, lights=None)
        if target == g.Target.RAIN and fx.rain is not None and fx.rain[1]:
            return replace(fx, rain=None)
        return fx

    def _object(self, fx: Fx, s: State, o: ir.Op, unit: str) -> Fx:
        """The background's rule and the objects' cross-fades (a staged op's at its batch)."""
        n = o.name
        if n.startswith("BG_"):
            if _staged(o):
                return fx
            return replace(fx, bg_rule=_asset(o["mask"]) if n == "BG_RULE" else None)
        return fx if _staged(o) else self._xfade(fx, s, o, unit)

    @staticmethod
    def _xfade(fx: Fx, s: State, o: ir.Op, unit: str) -> Fx:
        """An object op's cross-fade (`OBJ_XFADE` or `OBJ_SET` with `xfade_shown` on a shown object), or its end."""
        n = o.name
        k = _int(o, "obj")
        rest = tuple(x for x in fx.xfades if x[0] != k)
        cur = s.obj(k)
        shown = cur is not None and cur.picture is not None
        if n == "OBJ_XFADE" and not (not shown and _flags(o) & g.ObjFlags.ONLY_SHOWN):
            return replace(fx, xfades=(*rest, (k, unit)) if shown else rest)
        if n == "OBJ_SET" and shown and _flags(o) & g.ObjFlags.XFADE_SHOWN:
            return replace(fx, xfades=(*rest, (k, unit)))
        if n in ("OBJ_SET", "OBJ_REMOVE"):
            return replace(fx, xfades=rest) if rest != fx.xfades else fx
        return fx

    def _commit(self, fx: Fx, before: State, after: State, b: ir.Batch, site: Site) -> Fx:
        """The effects after a commit: a full-screen transition's clear deletes the lights, the rain, the magnifier and
        diffusion with its batch (render.md section 3.1) and ends the cleared objects' fades; the staged changes
        apply (an object's cross-fade where the object then has both pictures)."""
        c = b.commit
        out = replace(fx, staged=())
        if c.name in TRANSITIONS and _int(c, "clear_below"):
            out = replace(out, lights=None, rain=None, magnify=False, diffuse=None)
        for x in fx.staged:
            if x.name == "PARTICLES_OFF" and out.lights is not None:
                out = replace(out, lights=(out.lights[0], True))
            elif x.name == "RAIN" and _int(x, "on"):
                out = replace(out, rain=(self._streaks(x, site), False))
            elif x.name == "RAIN" and out.rain is not None:
                out = replace(out, rain=(out.rain[0], True))
        for x in before.staged:
            if x.name.startswith("OBJ_"):
                out = self._xfade(out, before, x, site[0])
        alive = {o.obj for o in after.objects if o.picture is not None and o.old}
        return replace(out, xfades=tuple(x for x in out.xfades if x[0] in alive))

    def _lights(self, o: ir.Op, site: Site) -> int:
        interval = _int(o, "interval")
        n = 0
        if interval:
            births = -(-params.CONVERTER_IR_PARAMS_PARTICLE_SLOT_MS_MAX // interval)
            n = min(params.CONVERTER_IR_PARAMS_PARTICLE_GROUP_MAX, births)
        self.bounds["lights"][site] = max(self.bounds["lights"].get(site, 0), n)
        return n

    def _streaks(self, o: ir.Op, site: Site) -> int:
        n = _int(o, "amount") * params.CONVERTER_IR_PARAMS_RAIN_STAGES_ALIVE_MAX
        self.bounds["streaks"][site] = max(self.bounds["streaks"].get(site, 0), n)
        return n

    # ---- frames -----------------------------------------------------------------------------------------------------

    def stack_of(self, key: Key) -> Stack:
        """The stack of a frame's key (each priced once)."""
        st = self._stacks.get(key)
        if st is None:
            st = self._stacks[key] = self.stack(*key)
        return st

    def _frame(self, site: Site, key: Key, geo: tuple[dr.State | None, cull.Pose | None]) -> None:
        st = self.stack_of(key)
        self.at.setdefault(site, set()).add(st)
        g1, p1 = geo
        # a frame within the budget at its bound is within it culled: its geometry is not kept
        if self.culling and g1 is not None and p1 is not None and self.initial.price(st).ge > self.costs.budget_ms:
            self.geos.setdefault((site, st), set()).add((key[0], cull.Geo(g1, p1, key[1].diffuse is not None)))

    def px(self, picture: str, scale: Fraction) -> int:
        """The screen pixels a picture covers at a draw scale (of canvas scale), at most the screen's."""
        key = (picture, scale)
        got = self._px.get(key)
        if got is None:
            f = self.frames.get(picture)
            if f is None:
                self.unsized.add(picture)
                got = self.costs.screen_px
            else:
                k = SOURCE_OF_CANVAS * scale
                w, h = -(-f.width * k.numerator // k.denominator), -(-f.height * k.numerator // k.denominator)
                got = min(w * h, self.costs.screen_px)
            self._px[key] = got
        return got

    def minified(self, picture: str, scale: Fraction) -> float:
        """The texels a pixel of a picture drawn at a draw scale reads beyond one: (its chain level's scale / the draw
        scale) squared, less one, where it draws below the level it draws from (`ir.scale.level`), else none."""
        chain = self.sizes.chain(picture)
        v = chain[level(chain, scale)] if scale > 0 else chain[0]
        return float((v / scale) ** 2 - 1) if scale > 0 and v > scale else 0.0

    def stack(self, s: State, fx: Fx, unit: str, extra: tuple[tuple[str, float], ...]) -> Stack:
        """A frame's work (see the module text)."""
        layers: list[Layer] = []
        fades: list[Fade] = []
        masked: list[tuple[str, int, int, Fraction]] = []
        z = fx.zoom

        def cover(picture: str, scale: Fraction) -> int:
            return self.px(picture, scale * z)

        mk = self.minified
        if s.bg is not None:
            span = self.pins.span(s)[1]
            layers.append(Layer("background", s.bg, cover(s.bg, span), scale=span * z, minified=mk(s.bg, span * z)))
        layers += [
            Layer("background", p, cover(p, v), followed=False, scale=v * z, minified=mk(p, v * z))
            for p, v in s.bg_old
            if p != fx.bg_rule
        ]
        xfading = dict(fx.xfades)
        for o in s.objects:
            k = o.obj

            def fading(olds: Sequence[tuple[str, Fraction]], k: int = k) -> list[Layer]:
                return [Layer("fading", p, cover(p, w), obj=k, followed=False, scale=w * z, minified=mk(p, w * z))
                        for p, w in olds]  # fmt: skip

            if o.picture is None:
                layers += fading(o.old)
                continue
            hi = self.pins.span(s, o)[1] * z
            px = self.px(o.picture, hi)
            pair_unit = xfading.get(k)
            if pair_unit is not None and o.old:
                old, v = o.old[-1]
                n_old = cover(old, v)
                f = self._fade(pair_unit, (old, o.picture), max(px, n_old), (hi, max(hi, v * z)), k)
                fades.append(replace(f, px_new=px, px_old=n_old, k_new=mk(o.picture, hi), k_old=mk(old, v * z)))
                layers += fading(o.old[:-1])
            else:
                layers.append(Layer("object", o.picture, px, 2 if o.hard else 1, obj=k, scale=hi,
                                    minified=mk(o.picture, hi)))  # fmt: skip
                layers += fading(o.old)
            if o.mask is not None:
                masked.append((o.picture, k, px, hi))
        passes = list(extra)
        if s.bg is None and not s.bg_old:
            passes.append(("clear", self.costs.clear_ms))
        if fx.bg_rule is not None:
            passes.append(("rule", self.costs.rule_ms))
        if fx.filter is not None:
            passes.append(("filter", self.costs.filter_ms[fx.filter]))
        blur_pass, blur = self._blur(fx, any(name in ("composite", "rule") for name, _ in passes))
        passes += blur_pass
        if fx.magnify:
            passes.append(("magnify", self.costs.magnify_ms))
        if fx.diffuse is not None and (fx.diffuse[0] or fx.diffuse[2] or fx.diffuse[1] != FULL):
            passes.append(("warp", self.costs.warp_ms))
        if fx.window[0]:
            passes.append(("window", self.costs.window_ms[fx.window[1]]))
        lights = fx.lights[0] if fx.lights is not None else 0
        streaks = fx.rain[0] if fx.rain is not None else 0
        return Stack(tuple(layers), tuple(fades), tuple(passes), tuple(masked), lights, streaks, *blur)

    def _blur(self, fx: Fx, transition: bool) -> tuple[list[tuple[str, float]], tuple[At | None, float, int]]:
        """The blur's pass at the costliest width its half-width range passes (named by that width's path), and the
        stack's `BLUR` op, price there with that op's factor and width (none: no blur, or every width it passes one, a
        copy)."""
        c = self.costs
        if fx.blur is None or width(fx.blur[1]) < 3:
            return [], (None, 0.0, 0)
        widths = range(max(width(fx.blur[0]), 3), width(fx.blur[1]) + 1, 2)
        ms, w = max((c.blur_ms(x, 0, transition), x) for x in widths)
        factored = max(c.blur_ms(x, SHIFT, transition) for x in widths)
        return [("blur narrow" if w <= c.blur_narrow_to_w else "blur wide", ms)], (fx.blur_at, factored, w)

    def _fade(self, unit: str, pair: tuple[str, str], px: int, scales: tuple[Fraction, Fraction], obj: int) -> Fade:
        """An object's cross-fade: class C's box in screen pixels (its blocks of the pair's common frame at the larger
        scale both pictures have, drawn at the object's larger draw scale), at most the fade's pixels; `scales` the
        object's larger draw scale and the larger of both pictures'."""
        old, new = pair
        hi, top = scales
        p = self.pairs.get(unit, {}).get((old, new))
        if p is None or p.method != C:
            return Fade(unit, old, new, px, 0, obj, top)
        x0, y0, x1, y1 = p.box
        stored = [t.scale for t in (self.sizes.stored.get(old), self.sizes.stored.get(new)) if t is not None]
        at = min(stored) if stored else Fraction(1)
        r = hi / at
        box = (x1 - x0) * BOX[0] * (y1 - y0) * BOX[1]
        return Fade(unit, old, new, px, min(-(-box * r.numerator**2 // r.denominator**2), px), obj, top)

    # ---- culling ----------------------------------------------------------------------------------------------------

    def culled(self, st: Stack, site: Site, met: frozenset[tuple[State, cull.Geo]] = frozenset()) -> list[Drawn]:
        """The frame's pixels after culling at every geometry the site meets it with but those in `met` (the session
        clock priced them frame by frame, `ir.clocked`); none recorded: its bound (see the module text)."""
        if self.culling is None or (site, st) not in self.geos:
            return [bound(st)]
        return [self.drawn_at(st, s, geo) for s, geo in sorted(self.geos[(site, st)] - met, key=repr)]

    def drawn_at(self, st: Stack, s: State, geo: cull.Geo, placed: Mapping[int, cull.Placed] | None = None) -> Drawn:
        """The frame's pixels after culling at one geometry (`placed`: the tracked objects' placements there)."""
        assert self.culling is not None
        culler = self.culling[1]
        xfading = {f.obj: f.unit for f in st.fades}
        rows = [(x.picture, x.obj, x.followed, x.px, x.scale) for x in st.layers]
        for f in st.fades:
            rows += [(f.new, f.obj, True, f.px, f.scale), (f.old, f.obj, False, f.px, f.scale)]
        n = len(st.layers)
        got = culler.drawn(cull.draws_of(s, geo, xfading, rows, culler, placed))
        masked = [(p, k, True, b, sc) for p, k, b, sc in st.masked]
        masks = cull.draws_of(s, geo, xfading, masked, culler, placed)
        fades = tuple(max(got[n + 2 * i], got[n + 2 * i + 1]) for i in range(len(st.fades)))
        new = tuple(got[n + 2 * i] for i in range(len(st.fades)))
        old = tuple(got[n + 2 * i + 1] for i in range(len(st.fades)))
        return Drawn(tuple(got[:n]), fades, tuple(culler.footprint(d) for d in masks), new, fades_old=old)


def bound(st: Stack) -> Drawn:
    """A frame's pixels at their bounds (no culling)."""
    return Drawn(
        tuple(x.px for x in st.layers),
        tuple(f.px for f in st.fades),
        tuple(m[2] for m in st.masked),
        tuple(f.px_new or f.px for f in st.fades),
        fades_old=tuple(f.px_old or f.px for f in st.fades),
    )


def _sites(body: Sequence[ir.Item]) -> list[int]:
    """Per body item the source offset of the command it comes from (an inserted op: the last before it; -1: none)."""
    out: list[int] = []
    last = -1
    for it in body:
        src = it.commit.src if isinstance(it, ir.Batch) else it.src if isinstance(it, ir.Op) else None
        if src is not None:
            last = src
        out.append(last)
    return out
