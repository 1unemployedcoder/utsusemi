# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md sections 1-2 (the canvas, the camera and its modes, the scene transform, the
# background's transform, an object's placement and opacity), 6 (opaque-cell culling, remedy 1) and 10 (tiles with
# gutters, the opaque-tile mask, the alpha crop, variant chains and crops); spec/bytecode.toml (the object, transform,
# camera, sway, scroll and quake ops); the runtime's culling grid as built (engine/src/render, our own code: a layer
# drawn over at full level marks the cells its opaque tiles cover whole, and a lower tile every cell of which is covered
# is skipped).
"""Pass 10's opaque-cell culling (render.md section 6, remedy 1, always on in the runtime): the pixels a frame's layers
draw once the runtime skips the lower tiles that opaque tiles above cover.

The runtime's rule (render.md section 6): front to back, a layer drawn over (the normal blend) at full opacity marks
the 16-px cells of the screen its opaque tiles cover whole (a tile is opaque when every payload pixel inside the
picture is, `psp.texture`); a tile of a lower layer every cell of which is marked is not drawn. The converter does not
know the tile grid of a picture's variant before pass 11 (its phase follows the alpha crop at the stored scale), so it
takes what holds for every phase, from the source picture's alpha (`xfade.Alpha`):
- a cell is covered by a layer when every point of it, at every frame the stack stands for, lies where any tile
  containing it is opaque: the source pixels within a tile's payload, the resampler's reach, a texel of phase and the
  runtime's inset (half a texel and a pixel) all opaque and inside the picture's alpha crop, by a summed-area table of
  the picture's pixels below full alpha;
- a lower layer's tile is skipped when every cell within a tile's screen size of its pixels is covered (the grid
  eroded by the tile), so a pixel is drawn unless it lies in such a cell; its pixels are those of its alpha crop
  (widened by the reach and a texel) on the screen, at most the bound pass 10 prices without culling. A layer whose
  placement is not followed draws at most its alpha crop's area at its draw scale (likewise widened), wherever it
  lies: the runtime draws a picture's stored crop, never the transparent rest of its frame, which the bound counts.

Placements come from `ir.draws`' geometry (its placements followed: anchors, origins, scales, the background's and the
scene's transforms, the camera) and this module's `Pose` beside it: a motion moves each edge of a layer monotonically
between its ends (a tween on a curve, a transform's point and scales on curves of their own, the camera's offset and
scale), so every frame of a stack lies between the geometries at the ends of its running motions (`Pose.start`, the
draws state at a camera's, a transform's or a background's tween start): a cell is covered when it is at every
combination of ends, and a layer's pixels lie in the hull of its rectangles at them. Not followed, so neither an
occluder nor culled unless every cell is covered: a track (the replay has no clock; the session clock places it frame
by frame, `Placed`, ruling LR-51), a scroll, a sway, a rotation, a shake (its offset), a depth shake, an outgoing or
fading-out picture, a frame under a quake, any frame under diffusion (its variants are drawn).
Not an occluder: a layer below full opacity or fading, in another blend (hard light, add), masked, cross-fading, a
picture of several frames or one the loader cannot give, the background (nothing but an older background lies below
it). Objects draw by sort key; layers of one key never cull each other (their order within it is the runtime's)."""

from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

import numpy as np
import numpy.typing as npt

from ..gen import ops as g
from . import crop as cr
from . import draws as dr
from . import model as ir
from .residency import HARD_LIGHT, SOURCE_OF_CANVAS, TRANSITIONS, Frames, Sizes, State
from .scale import ONE, level
from .xfade import Alpha

FULL = 256  # the `level` type's full opacity
LOBES = cr.LOBES
SAT_CACHE_BYTES = 256 << 20  # the summed-area tables kept (memory, not a record)
Ints = npt.NDArray[np.int64]
Floats = npt.NDArray[np.float64]
Axis = tuple[float, float]  # screen px = a + b * source px
Combo = tuple[Axis, Axis, float]  # the two axes' maps and the draw scale (the larger axis, of canvas scale)


@dataclass(frozen=True)
class Pose:
    """What the culling follows beside `ir.draws`' geometry (hashable): per object its draws state at the start of its
    running tween (`start`), the objects whose placement is not followed until a wait on them (`lost`: a rotation's
    tween; `tracked`: a track, which the session clock follows frame by frame, `ir.clocked`) or until their next set-up
    (`wobble`: a scroll, a sway), the rotated ones (`turned`), those not drawn over at full level (`dim`: below full
    opacity or another blend; `fading`: an opacity change until a wait; a track, whose opacity only the clock knows),
    the draws state at the start of a running camera or scene tween (`view`) and of a background tween (`bg`), and a
    running quake."""

    start: tuple[tuple[int, dr.Obj], ...] = ()
    lost: frozenset[int] = frozenset()
    tracked: frozenset[int] = frozenset()
    wobble: frozenset[int] = frozenset()
    turned: frozenset[int] = frozenset()
    dim: frozenset[int] = frozenset()
    fading: frozenset[int] = frozenset()
    view: dr.State | None = None
    bg: dr.State | None = None
    quake: bool = False

    def started(self, k: int) -> dr.Obj | None:
        return next((o for j, o in self.start if j == k), None)


def _int(o: ir.Op, name: str) -> int | None:
    """An operand's immediate value (None: a variable's, which the culling takes at its worst)."""
    v = o[name]
    if isinstance(v, ir.Val) and v.kind == g.ValKind.IMM:
        return v.payload
    return v if isinstance(v, int) else None


def _flags(o: ir.Op) -> int:
    return (_int(o, "flags") or 0) if "flags" in [x.name for x in o.spec.fixed] else 0


def _staged(o: ir.Op) -> bool:
    return o.spec.staged == "always" or (o.spec.staged == "flag" and bool(_flags(o) & g.ObjFlags.STAGED))


def _drop(p: Pose, ks: set[int]) -> Pose:
    """`p` without anything it follows of the objects `ks` (freed, or set up anew)."""
    return replace(
        p,
        start=tuple((k, o) for k, o in p.start if k not in ks),
        lost=p.lost - ks,
        tracked=p.tracked - ks,
        wobble=p.wobble - ks,
        turned=p.turned - ks,
        dim=p.dim - ks,
        fading=p.fading - ks,
    )


Tracks = Mapping[str, tuple[int, Sequence[tuple[int, int, int, int]]]]  # `draws.Draws`' tracks: props, keyframes


def follow(p: Pose, before: dr.State, it: ir.Item, tracks: Tracks | None = None) -> Pose:
    """The pose after a body item (`before` the draws state before it, `tracks` the track assets by identity: a track
    that leaves its object rotated turns it; see the module text)."""
    if isinstance(it, ir.Batch) or (isinstance(it, ir.Op) and it.name == "COMMIT_NOW"):
        b = it if isinstance(it, ir.Batch) else ir.Batch(it)
        c = b.commit
        below = (_int(c, "clear_below") or 0) if c.name in TRANSITIONS else 0
        if below:
            p = _drop(p, {o.obj for o in before.objects if o.key < below})
        if c.name in TRANSITIONS:
            p = replace(p, quake=False)
        if b.camera is not None and (_int(b.camera, "time") or 0) != 0:
            p = replace(p, view=p.view or before)
        for x in before.staged:
            p = _op(p, before, x, tracks, staged=True)
        return p
    return _op(p, before, it, tracks) if isinstance(it, ir.Op) else p


def _op(p: Pose, s: dr.State, o: ir.Op, tracks: Tracks | None, staged: bool = False) -> Pose:
    n = o.name
    if not staged and _staged(o):
        return p
    if n.startswith("OBJ_"):
        return _object(p, s, o, tracks)
    if n in ("XFORM", "CAMERA"):
        return _tween(p, s, o)
    if n in ("BG_SET", "BG_FADE", "BG_RULE", "BG_SEQ"):
        return replace(p, bg=None)
    if n == "SWAY":
        k = _int(o, "obj")
        return replace(p, wobble=p.wobble | {k}) if k is not None and k < g.LIMITS["objects"] else p
    if n == "QUAKE":
        return replace(p, quake=True)
    return _settle(p, _int(o, "target")) if n == "WAIT_FX" else p


def _tween(p: Pose, s: dr.State, o: ir.Op) -> Pose:
    """A camera's or a transform's tween: the draws state at its start (the first since the last wait)."""
    if _int(o, "time") == 0:
        return p
    if o.name == "XFORM" and _int(o, "target") == g.Target.BACKGROUND:
        return replace(p, bg=p.bg or s)
    return replace(p, view=p.view or s)


def _object(p: Pose, s: dr.State, o: ir.Op, tracks: Tracks | None) -> Pose:
    n = o.name
    k = _int(o, "obj")
    if k is None:
        return p
    if n == "OBJ_SET":
        p = replace(_drop(p, {k}), wobble=p.wobble)  # a set-up ends the motions; a scroll or sway is kept (bound)
        see_through = (_int(o, "opacity") or 0) < FULL or _int(o, "blend") != g.Blend.ALPHA
        return replace(
            p,
            turned=p.turned | {k} if _int(o, "angle") != 0 else p.turned,
            dim=p.dim | {k} if see_through else p.dim,
            fading=p.fading | {k} if _int(o, "fade") != 0 else p.fading,
        )
    if n == "OBJ_REMOVE":
        return _drop(p, {k})
    if n == "OBJ_XFADE":
        return replace(p, fading=p.fading | {k})
    if n == "OBJ_TRACK":
        track = o["track"]
        props, keys = (tracks or {}).get(track.identity, (0, ())) if isinstance(track, ir.AssetRef) else (0, ())
        if tracks is None or (props & g.TweenProps.ANGLE and keys and keys[-1][3] != 0):
            p = replace(p, turned=p.turned | {k})  # it ends rotated (or its track is not known)
        elif props & g.TweenProps.ANGLE:
            p = replace(p, turned=p.turned - {k})
        if tracks is None or props & g.TweenProps.OPACITY:
            p = replace(p, dim=p.dim | {k})  # its opacity at the end is not followed: no occluder after it
        return replace(p, tracked=p.tracked | {k})
    if n == "OBJ_SCROLL":
        return replace(p, wobble=p.wobble | {k}) if _int(o, "speed") != 0 else p
    if n != "OBJ_TWEEN":
        return p
    props = _int(o, "props") or 0
    timed = _int(o, "time") != 0
    if timed and p.started(k) is None and (cur := s.obj(k)) is not None:
        p = replace(p, start=(*p.start, (k, cur)))
    if props & g.TweenProps.ANGLE:
        # a tween to the angle the object stands at, 0, turns nothing (the lowering's angle tween beside a track)
        turns = _int(o, "angle") != 0 or k in p.turned
        turned = p.turned | {k} if _int(o, "angle") != 0 else p.turned - {k}
        p = replace(p, turned=turned, lost=p.lost | {k} if timed and turns else p.lost)
    if props & g.TweenProps.OPACITY:
        dim = p.dim | {k} if (_int(o, "opacity") or 0) < FULL else p.dim - {k}
        p = replace(p, dim=dim, fading=p.fading | {k} if timed else p.fading)
    return p


def _settle(p: Pose, target: int | None) -> Pose:
    if target is None:
        return p
    if target < g.LIMITS["objects"]:
        return replace(
            p,
            start=tuple((k, o) for k, o in p.start if k != target),
            lost=p.lost - {target},
            tracked=p.tracked - {target},
            fading=p.fading - {target},
        )
    if target == g.Target.BACKGROUND:
        return replace(p, bg=None)
    if target in (g.Target.SCENE, g.Target.SCREEN):
        return replace(
            p, start=(), lost=frozenset(), tracked=frozenset(), fading=frozenset(), view=None, bg=None, quake=False
        )
    return p


# ---- geometry --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Geo:
    """A frame's geometry for the culling: the draws state, the pose, whether a diffusion is on."""

    draws: dr.State
    pose: Pose
    diffused: bool = False


def _views(geo: Geo) -> list[dr.State]:
    """The ends of the camera's and the scene's running motion (the state's own when none runs)."""
    return [geo.draws] if geo.pose.view is None else [geo.pose.view, geo.draws]


def _screen_axes(v: dr.State, screen: tuple[int, int]) -> tuple[Axis, Axis]:
    """Canvas px to screen px under the camera and the scene transform of `v` (render.md section 1; `ir.crop.window`):
    per axis (a, b) with screen = a + b * canvas px."""
    k = v.camera / ONE
    sub, mid = cr.SUB, (cr.W * cr.SUB / 2, cr.H * cr.SUB / 2)
    h = min(cr.H * sub, screen[1] * sub / k)
    y0 = min(v.camera_y, cr.H * sub - h)
    out: list[Axis] = []
    for a in (0, 1):
        s = v.scene_scale[a] / ONE
        p0 = v.scene_point[a]
        p = mid[a] if p0 is None else p0
        # edge = mid + (v - p) * s; screen = off + edge * k / sub
        off = (screen[0] - cr.W * k) / 2 if a == 0 else -y0 * k / sub
        out.append((off + (mid[a] - p * s) * k / sub, s * k / sub))
    return out[0], out[1]


def object_combos(o: dr.Obj, geo: Geo, screen: tuple[int, int]) -> list[Combo]:
    """An object's maps from source px to screen px at every combination of its motions' ends."""
    first = geo.pose.started(o.obj)
    return combos_at((o,) if first is None else (first, o), geo, screen)


def combos_at(ends: Sequence[dr.Obj], geo: Geo, screen: tuple[int, int]) -> list[Combo]:
    """An object's maps from source px to screen px at each of the placements `ends` and the views' ends."""
    out: list[Combo] = []
    for e in ends:
        sc = e.scale / ONE
        for v in _views(geo):
            ax = _screen_axes(v, screen)
            maps = []
            for a, (c0, c1) in enumerate(ax):
                anchor = e.x if a == 0 else e.y
                # canvas px = anchor - origin * S + u * PER * S
                maps.append((c0 + c1 * (anchor - e.origin[a] * sc), c1 * float(cr.PER) * sc))
            drawn = sc * max(v.scene_scale) / ONE * v.camera / ONE
            out.append((maps[0], maps[1], drawn))
    return out


def background_combos(geo: Geo, frame: tuple[int, int], screen: tuple[int, int]) -> list[Combo]:
    """The background's maps at every combination of its and the scene's motions' ends."""
    out: list[Combo] = []
    cur = geo.draws
    first = geo.pose.bg if geo.pose.bg is not None and geo.pose.bg.bg == cur.bg else None
    for e in (cur,) if first is None else (first, cur):
        for v in _views(geo):
            ax = _screen_axes(v, screen)
            maps = []
            for a, (c0, c1) in enumerate(ax):
                s = e.bg_scale[a] / ONE
                pt = e.bg_point[a]
                c = frame[a] * float(cr.PER) / 2 if pt is None else pt
                # canvas px = mid + (u * PER - c) * s
                mid = (cr.W if a == 0 else cr.H) * cr.SUB / 2
                maps.append((c0 + c1 * (mid - c * s), c1 * float(cr.PER) * s))
            drawn = max(e.bg_scale[0] * v.scene_scale[0], e.bg_scale[1] * v.scene_scale[1]) / ONE / ONE * v.camera / ONE
            out.append((maps[0], maps[1], drawn))
    return out


def object_known(o: dr.Obj, geo: Geo, placed: bool = False) -> bool:
    """Whether the culling follows an object's placement (see the module text); `placed`: its track's placement at
    the frame is given (`ir.clocked`)."""
    p = geo.pose
    k = o.obj
    lost = k in p.lost or (k in p.tracked and not placed)
    return not (geo.diffused or p.quake or lost or k in p.wobble or k in p.turned or o.jitter or o.shake)


def background_known(geo: Geo) -> bool:
    return not (geo.diffused or geo.pose.quake or geo.draws.bg_jitter)


# ---- opacity ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sat:
    """A picture's alpha crop (source px, the last two exclusive) and the summed-area table of its pixels below full
    alpha there (one row and column of zeros first)."""

    crop: tuple[int, int, int, int]
    table: Ints


class Opacity:
    """Per picture its alpha crop and the summed-area table of its pixels below full alpha (`Sat`), from `alphas`
    (None: a picture the loader cannot give; a hard-light asset, `hard-light::<picture>`, its picture's: its two terms
    are stored at that picture's alpha crop, ruling LR-2), kept up to a byte budget (memory, not a record)."""

    def __init__(self, alphas: Callable[[str], Alpha | None], budget: int = SAT_CACHE_BYTES) -> None:
        self.alphas, self.budget, self.used = alphas, budget, 0
        self.cache: OrderedDict[str, Sat | None] = OrderedDict()

    def __call__(self, picture: str) -> Sat | None:
        if picture in self.cache:
            self.cache.move_to_end(picture)
            return self.cache[picture]
        hard = f"{HARD_LIGHT}::"
        a = self.alphas(picture[len(hard) :] if picture.startswith(hard) else picture)
        got = None
        if a is not None:
            below = (a.plane < 255).astype(np.int64)
            t = np.zeros((below.shape[0] + 1, below.shape[1] + 1), np.int64)
            t[1:, 1:] = below.cumsum(0).cumsum(1)
            got = Sat(a.crop, t)
        self.cache[picture] = got
        self.used += got.table.nbytes if got is not None else 0
        while self.used > self.budget and len(self.cache) > 1:
            _, old = self.cache.popitem(last=False)
            self.used -= old.table.nbytes if old is not None else 0
        return got


# ---- the culler ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Draw:
    """A layer as the culling sees it: its picture, its sort key (None: the background's, below every object), its maps
    at the ends of its motions (None: a placement not followed), whether it can occlude, the bound of its pixels pass
    10 prices without culling and the draw scale that bound is taken at (of canvas scale)."""

    picture: str
    key: int | None
    combos: tuple[Combo, ...] | None
    opaque: bool
    bound: int
    scale: Fraction = Fraction(1)


class Culler:
    """The pixels each layer of a frame draws after culling (see the module text): `frames` each picture's frame,
    `sizes` its stored chain and crops, `opacity` its alpha crop's table, `screen` and `cell` the screen's size and the
    culling grid's cell (px), `payload` a tile's payload side (texels)."""

    def __init__(
        self,
        frames: Frames,
        sizes: Sizes,
        opacity: Opacity,
        screen: tuple[int, int],
        cell: int,
        payload: int,
    ) -> None:
        self.frames, self.sizes, self.opacity = frames, sizes, opacity
        self.screen, self.cell, self.payload = screen, cell, payload
        self.rows, self.cols = screen[1] // cell, screen[0] // cell
        e = np.arange(0, max(self.rows, self.cols) + 1, dtype=np.float64) * cell
        self.edges = (e[: self.cols + 1], e[: self.rows + 1])

    def drawn(self, layers: Sequence[Draw]) -> list[int]:
        """Each layer's pixels after culling (the layers in any order; see the module text)."""
        out = [d.bound for d in layers]
        grid = np.zeros((self.rows, self.cols), bool)
        keys = sorted({d.key for d in layers if d.key is not None}, reverse=True)
        for key in [*keys, None]:
            group = [i for i, d in enumerate(layers) if d.key == key]
            full = bool(grid.all())
            for i in group:
                out[i] = 0 if full else self._pixels(layers[i], grid)
            for i in group:
                d = layers[i]
                if d.opaque and d.combos is not None:
                    grid |= self._covers(d)
        return out

    def frame(self, picture: str) -> tuple[int, int] | None:
        f = self.frames.get(picture)
        return None if f is None else (f.width, f.height)

    def _texels(self, picture: str, drawn: float) -> tuple[float, tuple[int, int, int, int] | None]:
        """The stored texels per source px of the variant a draw at `drawn` draws from and that level's crop region."""
        chain = self.sizes.chain(picture)
        k = level(chain, Fraction(drawn).limit_denominator(1 << 20))
        stored = self.sizes.stored.get(picture)
        region = stored.region(k) if stored is not None else None
        return float(chain[k] * SOURCE_OF_CANVAS), region

    def footprint(self, d: Draw) -> int:
        """A layer's pixels on the screen with nothing above it (a moving masked sprite's composite: its footprint)."""
        return self._pixels(d, np.zeros((self.rows, self.cols), bool))

    def _pixels(self, d: Draw, grid: npt.NDArray[np.bool_]) -> int:
        """A layer's pixels under the grid of the layers above it (see the module text)."""
        frame = self.frame(d.picture)
        if frame is None:
            return d.bound
        sat = self.opacity(d.picture)
        x0, y0, x1, y1 = sat.crop if sat is not None else (0, 0, frame[0], frame[1])
        if x1 <= x0 or y1 <= y0:
            return 0
        if d.combos is None:  # not followed: its alpha crop's area at its draw scale, wherever it lies
            f, _ = self._texels(d.picture, float(d.scale))
            m, k = (LOBES + 1) / f, float(SOURCE_OF_CANVAS * d.scale)
            return min(d.bound, math.ceil((x1 - x0 + 2 * m) * k) * math.ceil((y1 - y0 + 2 * m) * k))
        lo = [math.inf, math.inf]
        hi = [-math.inf, -math.inf]
        tile = 0.0
        for ax, ay, drawn in d.combos:
            f, _ = self._texels(d.picture, drawn)
            m = (LOBES + 1) / f
            for a, (c, b) in enumerate((ax, ay)):
                e0, e1 = (x0, x1) if a == 0 else (y0, y1)
                u0, u1 = max(0.0, e0 - m), min(float(frame[a]), e1 + m)
                lo[a], hi[a] = min(lo[a], c + b * u0), max(hi[a], c + b * u1)
                tile = max(tile, (self.payload + 1) * b / f)
        rx = (max(0.0, lo[0]), min(float(self.screen[0]), hi[0]))
        ry = (max(0.0, lo[1]), min(float(self.screen[1]), hi[1]))
        if rx[1] <= rx[0] or ry[1] <= ry[0]:
            return 0
        area = (rx[1] - rx[0]) * (ry[1] - ry[0])
        if grid.any():
            deep = _eroded(grid, math.ceil(tile / self.cell))
            wx = np.clip(np.minimum(self.edges[0][1:], rx[1]) - np.maximum(self.edges[0][:-1], rx[0]), 0, None)
            wy = np.clip(np.minimum(self.edges[1][1:], ry[1]) - np.maximum(self.edges[1][:-1], ry[0]), 0, None)
            area -= float((wy[:, None] * wx[None, :] * deep).sum())
        return max(0, min(d.bound, math.ceil(area)))

    def _covers(self, d: Draw) -> npt.NDArray[np.bool_]:
        """The cells an occluder covers at every combination of its motions' ends (see the module text)."""
        none = np.zeros((self.rows, self.cols), bool)
        frame = self.frame(d.picture)
        sat = self.opacity(d.picture)
        if frame is None or sat is None or d.combos is None:
            return none
        lo = [np.full(self.cols, np.inf), np.full(self.rows, np.inf)]
        hi = [np.full(self.cols, -np.inf), np.full(self.rows, -np.inf)]
        bound = [(0.0, float(frame[0])), (0.0, float(frame[1]))]
        r = 0.0
        for ax, ay, drawn in d.combos:
            f, region = self._texels(d.picture, drawn)
            if region is not None:
                rx, ry, rw, rh = region
                bound = [
                    (max(bound[0][0], rx), min(bound[0][1], rx + rw)),
                    (max(bound[1][0], ry), min(bound[1][1], ry + rh)),
                ]
            for a, (c, b) in enumerate((ax, ay)):
                e = self.edges[a]
                lo[a] = np.minimum(lo[a], (e[:-1] - c) / b)
                hi[a] = np.maximum(hi[a], (e[1:] - c) / b)
                r = max(r, (self.payload + LOBES + 1.5) / f + 1 / b)
        x0, y0, x1, y1 = sat.crop
        ok = []
        boxes = []
        for a, (c0, c1) in enumerate(((x0, x1), (y0, y1))):
            inside = (lo[a] >= bound[a][0]) & (hi[a] <= bound[a][1])
            e0 = np.maximum(np.floor(lo[a] - r), bound[a][0])
            e1 = np.minimum(np.ceil(hi[a] + r), bound[a][1])
            inside &= (e0 >= c0) & (e1 <= c1) & (e1 > e0)
            ok.append(inside)
            boxes.append((np.clip(e0 - c0, 0, c1 - c0).astype(np.int64), np.clip(e1 - c0, 0, c1 - c0).astype(np.int64)))
        t = sat.table
        (bx0, bx1), (by0, by1) = boxes
        below = t[by1][:, bx1] - t[by0][:, bx1] - t[by1][:, bx0] + t[by0][:, bx0]
        return np.asarray(ok[1][:, None] & ok[0][None, :] & (below == 0), dtype=bool)


def _eroded(grid: npt.NDArray[np.bool_], k: int) -> npt.NDArray[np.bool_]:
    """The cells whose every neighbour within `k` cells (on the screen) is covered."""
    if k <= 0:
        return grid.copy()
    rows, cols = grid.shape
    t = np.zeros((rows + 1, cols + 1), np.int64)
    t[1:, 1:] = (~grid).astype(np.int64).cumsum(0).cumsum(1)
    r = np.arange(rows)
    c = np.arange(cols)
    r0, r1 = np.clip(r - k, 0, rows), np.clip(r + k + 1, 0, rows)
    c0, c1 = np.clip(c - k, 0, cols), np.clip(c + k + 1, 0, cols)
    holes = t[r1][:, c1] - t[r0][:, c1] - t[r1][:, c0] + t[r0][:, c0]
    return np.asarray(holes == 0, dtype=bool)


@dataclass(frozen=True)
class Placed:
    """A tracked object's placement at one frame on the session clock (`ir.clocked`): its placements at the track's
    keyframes the frame lies between (the draws state's object at each) and whether the track leaves it drawn over at
    full level there."""

    ends: tuple[dr.Obj, ...]
    opaque: bool


def draws_of(
    s: State,
    geo: Geo,
    xfading: Mapping[int, str],
    bounds: Sequence[tuple[str, int | None, bool, int, Fraction]],
    culler: Culler,
    placed: Mapping[int, Placed] | None = None,
) -> list[Draw]:
    """A frame's layers as the culling sees them, in the order of `bounds` (per layer its picture, its object (None:
    the background), whether its placement is the object's (False: an outgoing, fading-out or older picture), its
    bound and the draw scale of that bound), from the working set's scene `s` and the frame's geometry; `placed` the
    tracked objects' placements at the frame (none: a track is not followed)."""
    out: list[Draw] = []
    objs = {o.obj: o for o in s.objects}
    p = geo.pose
    for picture, k, followed, bound, scale in bounds:
        if k is None:
            size = culler.frame(picture)
            known = followed and size is not None and background_known(geo)
            combos = tuple(background_combos(geo, size, culler.screen)) if known and size is not None else None
            out.append(Draw(picture, None, combos, False, bound, scale))
            continue
        o = objs.get(k)
        key = o.key if o is not None else 0
        g_o = geo.draws.obj(k)
        at = placed.get(k) if placed is not None and k in p.tracked else None
        known = followed and o is not None and g_o is not None and g_o.picture == picture
        known = known and g_o is not None and object_known(g_o, geo, at is not None)
        combos = None
        if known and g_o is not None:
            ends = object_combos(g_o, geo, culler.screen) if at is None else combos_at(at.ends, geo, culler.screen)
            combos = tuple(ends)
        frame = culler.frames.get(picture)
        opaque = (
            combos is not None
            and o is not None
            and k not in p.dim
            and k not in p.fading
            and (k not in p.tracked or (at is not None and at.opaque))
            and k not in xfading
            and o.mask is None
            and not o.hard
            and frame is not None
            and frame.count == 1
        )
        out.append(Draw(picture, key, combos, opaque, bound, scale))
    return out
