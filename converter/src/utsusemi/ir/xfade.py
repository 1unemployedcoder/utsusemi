# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: analysis note A-2 section 3.2 (the mixed area: the union of both pictures aligned at their
# origins), render.md section 9 (the classes, pair normalisation, chaining, branch-dependent old pictures, the box in
# swizzle blocks), spec/bytecode.toml (`OBJ_XFADE`, `OBJ_SET` with `xfade_shown`), formats.toml `[unit.pair]`,
# ADR-0030, converter.md section 4 (the stored-scale resampler).
"""Pass 8, cross-fades (docs/design/subsystems/converter.md section 3; render.md section 9; ADR-0030).

`Pairs` follows every path of the whole-game replay (`replay.Observer`) and records each cross-fade it meets as the
pair (old, new): an `OBJ_XFADE`, or an `OBJ_SET` with `xfade_shown`, applied (a staged one when its batch applies, a
transition's or `COMMIT_NOW`'s) to an object that shows a picture - the old one, whatever path brought it there, so a
site's old picture may differ by path (render.md section 9: the runtime looks the pair up by the picture it shows), and
a fade during a fade pairs the new picture with the one before (chaining: the first is forced to its end). An object
whose removal fades still shows its picture (the replay has no clock: until a wait on it). Each pair is recorded with
the two origins (px), the old picture at the object's origin, the new one at the op's; the unit whose table holds it
is the unit of its op (and of the op applying its batch, when that is another), and of every unit the fade runs into
before a wait on its object or the scene, or the object's next change, ends it (ruling LR-39: the runtime looks a pair
up in the unit it runs, else the fade draws as the approximation; `crossing` counts them).

`classify` compares the pictures' alpha (the loader gives the picture the port shows, decoded; a picture without
alpha is opaque) in the pair's common frame: the union of the two alpha crops with the pictures aligned at their
origins (A-2 section 3.2), in source pixels (an origin off the source grid fails). Identical everywhere: class G (the
GE two-pass composite); else class C with the bounding box of the differing pixels. Class X (the approximation) is
only where `ir.cost` finds a frame's class-C budget exceeded (part D): none here.

The comparison holds at the stored scale (render.md section 9: the pictures compared as the runtime draws them) once
both pictures draw from variants of one scale wherever a fade of them is drawn, which the partner groups give (ruling
W4-R11): every foreseen pair's pictures are partners (`partners`: the connected pictures), and `ir.scale.stored` puts
each partner on its group's scale lattice, the halvings of the group's largest stored scale, its chain halving on.
Two pictures with identical alpha stored off one lattice are not identical as stored, so class G is exact only on it,
which is why class-G pairs join the groups too. `entries` checks that a pair's pictures are on one lattice and takes a
class-C box at the pair scale (`pair_scale`: the larger scale both pictures have, from which the runtime halves it to
the variant a fade draws, widening it by the lobes per halving): source pixels times the scale's share of the source,
widened by the resampler's lobes (`converter.psp.params.resample_lobes`: a source pixel changes the stored pixels that
many of its own away), clipped to the pair's stored common frame, the union of the two pictures' alpha crops as the
texture encoder stores them at the pair scale, each on its lattice from its anchor (`stored_frame` through
`TargetFacts`; ruling LR-39), in swizzle blocks (`runtime.render.params.crossfade_box_w_px`, `crossfade_box_h_px`)
counted from the pair's lattice's own column 0 (formats.toml `[unit.pair]`: the runtime reads no level of a chain above
the one it draws, ruling LR-83); a box the pair table's fields cannot hold fails. The pair's lattice is N's: O's
lattice lies a whole number of stored pixels from it where the pair is drawn (each picture's anchor from the origin
it is drawn with, `on_lattice`); a pair whose lattices do not coincide so (`off_lattice`, render.md section 10: a
picture of several origins anchored at another than the pair's) takes the listed approximation, class X, and is
counted (`facts`).
`variants` checks the lattice where it acts: at a scale both pictures of a pair are drawn at, both select variants of
one scale. This assumes the texture encoder samples both pictures of a pair on one origin-anchored grid of their
common frame (render.md section 9: different crops never misalign)."""

from __future__ import annotations

import math
import struct
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

import numpy as np
import numpy.typing as npt

from ..common import ConverterError, JsonObject, JsonValue, fnv1a64
from ..gen import formats as gf
from ..gen import ops as g
from ..gen import params
from . import model as ir
from .scale import Stored, selected
from .target import TargetFacts

TRANSITIONS = frozenset({"COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"})
OBJECT_OPS = frozenset({"OBJ_SET", "OBJ_XFADE", "OBJ_TWEEN", "OBJ_TRACK", "OBJ_REMOVE", "OBJ_MASK"})
PX_PER_SOURCE = Fraction(g.CANVAS["subpixels"] * g.CANVAS["scale_num"], g.CANVAS["scale_den"])  # px per source pixel
SOURCE_OF_CANVAS = Fraction(g.CANVAS["scale_num"], g.CANVAS["scale_den"])  # canvas scale's share of the source
LOBES = params.CONVERTER_PSP_PARAMS_RESAMPLE_LOBES
BOX_W, BOX_H = params.RUNTIME_RENDER_PARAMS_CROSSFADE_BOX_W_PX, params.RUNTIME_RENDER_PARAMS_CROSSFADE_BOX_H_PX
ALPHA_CACHE_BYTES = 256 << 20  # the alpha crops kept while classifying (memory, not a record)
G_METHOD, C_METHOD, OLD_OVER, NEW_OVER = 0, 1, 2, 3  # formats.toml [unit.pair] method

Rgba = npt.NDArray[np.uint8]
Loader = Callable[[str], Rgba | None]
Key = tuple[str, str]  # (old, new) picture
Origins = tuple[tuple[int, int], tuple[int, int]]  # the old and the new picture's origin, px


class XfadeError(ConverterError):
    """A cross-fade the pass cannot follow (an operand that is not immediate)."""


@dataclass(frozen=True)
class Obj:
    """An object as the pass follows it: its picture, origin (px), sort key and whether its removal's fade runs."""

    obj: int
    picture: str | None = None
    origin: tuple[int, int] = (0, 0)
    key: int = 0
    fading: bool = False


@dataclass(frozen=True)
class State:
    """The observer's state along a path (hashable): the objects, the staged object changes with their units and the
    cross-fades still running (object, pair) until a wait settles them or another change of the object ends them."""

    objects: tuple[Obj, ...] = ()
    staged: tuple[tuple[ir.Op, str], ...] = ()
    running: tuple[tuple[int, Key], ...] = ()

    def run(self, k: int, key: Key | None) -> State:
        """The state with object `k`'s running fade replaced by `key` (None: ended)."""
        rest = tuple(x for x in self.running if x[0] != k)
        return replace(self, running=(*rest, (k, key)) if key is not None else rest)

    def obj(self, k: int) -> Obj:
        return next((o for o in self.objects if o.obj == k), Obj(k))

    def put(self, o: Obj) -> State:
        rest = tuple(x for x in self.objects if x.obj != o.obj)
        return replace(self, objects=tuple(sorted((*rest, o), key=lambda x: x.obj)))


def _int(o: ir.Op, name: str) -> int:
    v = o[name]
    if not isinstance(v, int):
        raise XfadeError(f"{o.name} at {o.src}: operand {name} is not immediate")
    return v


def _flags(o: ir.Op) -> int:
    v = o["flags"] if "flags" in [x.name for x in o.spec.fixed] else 0
    return v if isinstance(v, int) else 0


def _identity(v: ir.Value) -> str | None:
    return v.identity if isinstance(v, ir.AssetRef) else None


class Pairs:
    """The replay observer over the units' bodies: `found` each pair with the origins it meets, `sites` each op's
    (unit, source offset) with its pairs, `units` each unit with the pairs its table holds, `crossing` each pair met
    still running in another unit (a call or a jump during the fade: the runtime looks the pair up in the unit it
    runs, ruling LR-39) with those units, whose tables hold it too."""

    def __init__(self, bodies: Mapping[str, Sequence[ir.Item]]) -> None:
        self.bodies = bodies
        self.found: dict[Key, set[Origins]] = {}
        self.sites: dict[tuple[str, int], set[Key]] = {}
        self.units: dict[str, set[Key]] = {}
        self.crossing: dict[Key, set[str]] = {}

    def start(self) -> Hashable:
        return State()

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        assert isinstance(state, State)
        if index < 0:
            return state
        it = self.bodies[unit][index]
        for _, key in state.running:  # a fade still running where this unit's item runs: its table holds the pair
            held = self.units.setdefault(unit, set())
            if key not in held:
                held.add(key)
                self.crossing.setdefault(key, set()).add(unit)
        if isinstance(it, ir.Batch):
            return self._commit(state, it.commit, unit)
        if not isinstance(it, ir.Op):
            return state
        if it.name == "COMMIT_NOW":
            return self._commit(state, it, unit)
        if it.name in OBJECT_OPS and it.spec.staged == "flag" and _flags(it) & g.ObjFlags.STAGED:
            return replace(state, staged=(*state.staged, (it, unit)))
        if it.name == "WAIT_FX":
            t = _int(it, "target")
            if t == g.Target.SCENE:
                state = replace(state, running=())
            elif t < g.LIMITS["objects"]:
                state = state.run(t, None)
            cur = state.obj(t) if t < g.LIMITS["objects"] else None
            return state.put(replace(cur, picture=None, fading=False)) if cur is not None and cur.fading else state
        if it.name in OBJECT_OPS:
            return self._object(state, it, unit, unit)
        return state

    def _pair(self, cur: Obj, new: str | None, origin: tuple[int, int], o: ir.Op, units: tuple[str, str]) -> Key | None:
        if cur.picture is None or new is None:
            return None  # a fade-in: nothing to mix
        key = (cur.picture, new)
        self.found.setdefault(key, set()).add((cur.origin, origin))
        self.sites.setdefault((units[0], o.src if o.src is not None else -1), set()).add(key)
        for u in units:
            self.units.setdefault(u, set()).add(key)
        return key

    def _object(self, s: State, o: ir.Op, unit: str, applying: str) -> State:
        n, k = o.name, _int(o, "obj")
        cur = s.obj(k)
        if n == "OBJ_SET":  # a set-up ends a running fade of the object (render.md section 3.2)
            origin = (_int(o, "origin_x"), _int(o, "origin_y"))
            key = None
            if _flags(o) & g.ObjFlags.XFADE_SHOWN:
                key = self._pair(cur, _identity(o["asset"]), origin, o, (unit, applying))
            return s.run(k, key).put(Obj(k, _identity(o["asset"]), origin, _int(o, "key")))
        if n == "OBJ_XFADE":  # a fade during a fade forces the first to its end (chaining)
            if cur.picture is None and _flags(o) & g.ObjFlags.ONLY_SHOWN:
                return s
            origin = (_int(o, "origin_x"), _int(o, "origin_y"))
            key = self._pair(cur, _identity(o["asset"]), origin, o, (unit, applying))
            return s.run(k, key).put(replace(cur, picture=_identity(o["asset"]), origin=origin))
        if n == "OBJ_REMOVE":  # still drawn while it fades (no clock: until a wait on it)
            gone = cur.picture is None or not _int(o, "fade")
            s = s.run(k, None)
            return s.put(replace(cur, picture=None, fading=False) if gone else replace(cur, fading=True))
        return s

    def _commit(self, s: State, c: ir.Op, unit: str) -> State:
        staged = s.staged
        if c.name in TRANSITIONS and (below := _int(c, "clear_below")):
            gone = {o.obj for o in s.objects if o.picture is not None and o.key < below}
            staged = tuple(x for x in staged if x[0].name == "OBJ_SET" or _int(x[0], "obj") not in gone)
            s = replace(
                s,
                objects=tuple(replace(o, picture=None, fading=False) if o.obj in gone else o for o in s.objects),
                running=tuple(x for x in s.running if x[0] not in gone),
            )
        s = replace(s, staged=())
        for x, u in staged:
            s = self._object(s, x, u, unit)
        return s


# ---- the alpha of the pictures ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Alpha:
    """A picture's alpha crop: the bounding box of its pixels with alpha above zero (x0, y0, x1, y1 in its source
    pixels, the last two exclusive; all zero for a picture with none), the alpha there and the picture's size (width,
    height; (0, 0): the crop's corner)."""

    crop: tuple[int, int, int, int]
    plane: Rgba
    size: tuple[int, int] = (0, 0)

    def full(self) -> Rgba:
        """The picture's whole alpha (height, width)."""
        w, h = max(self.size[0], self.crop[2]), max(self.size[1], self.crop[3])
        out = np.zeros((h, w), np.uint8)
        x0, y0, x1, y1 = self.crop
        out[y0:y1, x0:x1] = self.plane
        return out


def alpha_of(rgba: Rgba) -> Alpha:
    """The alpha crop of a decoded picture (RGBA; a picture without alpha decodes opaque)."""
    a = rgba[..., 3]
    size = (int(a.shape[1]), int(a.shape[0]))
    ys, xs = np.nonzero(a)
    if not len(xs):
        return Alpha((0, 0, 0, 0), np.zeros((0, 0), np.uint8), size)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    return Alpha((x0, y0, x1, y1), np.ascontiguousarray(a[y0:y1, x0:x1]), size)


class Alphas:
    """Alpha crops by picture, decoded through `load` and kept up to a byte budget (memory, not a record)."""

    def __init__(self, load: Loader, budget: int = ALPHA_CACHE_BYTES) -> None:
        self.load, self.budget, self.used = load, budget, 0
        self.cache: OrderedDict[str, Alpha | None] = OrderedDict()

    def __call__(self, picture: str) -> Alpha | None:
        if picture in self.cache:
            self.cache.move_to_end(picture)
            return self.cache[picture]
        rgba = self.load(picture)
        got = alpha_of(rgba) if rgba is not None else None
        self.cache[picture] = got
        self.used += got.plane.nbytes if got is not None else 0
        while self.used > self.budget and len(self.cache) > 1:
            _, old = self.cache.popitem(last=False)
            self.used -= old.plane.nbytes if old is not None else 0
        return got


# ---- classes ----------------------------------------------------------------------------------------------------

Rect = tuple[int, int, int, int]  # left, top, right, bottom (the last two exclusive), source px about the origin


@dataclass(frozen=True)
class Klass:
    """A pair's class: G or C, its common frame and, for C, the differing pixels' bounding box (both in source pixels
    about the common origin); and the coverage each picture has beyond the other, the sums of a_N * (1 - a_O) and of
    a_O * (1 - a_N) over the frame (alpha bytes, so in 255 * 255 per source pixel): class X's error area with the old
    picture over the new one at 1 - t and with the new one over the old at t (render.md section 9)."""

    method: int
    frame: Rect
    box: Rect | None = None
    beyond_new: int = 0
    beyond_old: int = 0

    @property
    def x_method(self) -> int:
        """The approximation's order with the smaller error area: the new picture over the old one only where the old
        one covers less beyond the new one than the new one does beyond it (a tie keeps the old over the new)."""
        return NEW_OVER if self.beyond_old < self.beyond_new else OLD_OVER


def _source(origin: tuple[int, int]) -> tuple[int, int] | None:
    """An origin (px) in source pixels, None when it is off the source grid."""
    x, y = Fraction(origin[0]) / PX_PER_SOURCE, Fraction(origin[1]) / PX_PER_SOURCE
    return (int(x), int(y)) if x.denominator == 1 and y.denominator == 1 else None


def _about(a: Alpha, o: tuple[int, int]) -> Rect | None:
    x0, y0, x1, y1 = a.crop
    return None if x1 == x0 else (x0 - o[0], y0 - o[1], x1 - o[0], y1 - o[1])


def compare(old: Alpha, new: Alpha, origins: tuple[tuple[int, int], tuple[int, int]]) -> Klass:
    """The class of a pair whose pictures' alpha crops are `old` and `new`, at the origins (source px) given."""
    ro, rn = _about(old, origins[0]), _about(new, origins[1])
    rects = [r for r in (ro, rn) if r is not None]
    if not rects:
        return Klass(G_METHOD, (0, 0, 0, 0))
    left, top = min(r[0] for r in rects), min(r[1] for r in rects)
    right, bottom = max(r[2] for r in rects), max(r[3] for r in rects)
    frame = (left, top, right, bottom)
    planes = []
    for a, r in ((old, ro), (new, rn)):
        p = np.zeros((bottom - top, right - left), np.uint8)
        if r is not None:
            p[r[1] - top : r[3] - top, r[0] - left : r[2] - left] = a.plane
        planes.append(p)
    differ = planes[0] != planes[1]
    ao, an = planes[0].astype(np.int64), planes[1].astype(np.int64)
    beyond = (int((an * (255 - ao)).sum()), int((ao * (255 - an)).sum()))
    if not differ.any():
        return Klass(G_METHOD, frame, None, *beyond)
    ys, xs = np.nonzero(differ)
    box = (int(xs.min()) + left, int(ys.min()) + top, int(xs.max()) + 1 + left, int(ys.max()) + 1 + top)
    return Klass(C_METHOD, frame, box, *beyond)


def classify(
    found: Mapping[Key, set[Origins]], alphas: Callable[[str], Alpha | None]
) -> tuple[dict[Key, Klass], list[str]]:
    """Every foreseen pair's class (see the module text) and the failures: a pair met at two alignments (one table
    entry cannot serve both frames), an origin off the source grid, a picture without pixels."""
    out: dict[Key, Klass] = {}
    bad: list[str] = []
    for key in sorted(found):
        old, new = key
        tag = f"pair {_h(old)} -> {_h(new)}"
        if len(found[key]) > 1:  # the frame is placed by the origins themselves, not only by their difference
            bad.append(f"xfade: {tag} is met at {len(found[key])} alignments of its origins (render.md section 9)")
            continue
        o_px, n_px = min(found[key])
        origins = (_source(o_px), _source(n_px))
        if origins[0] is None or origins[1] is None:
            bad.append(f"xfade: {tag}: an origin off the source pixel grid (A-2 section 3.2 aligns whole pixels)")
            continue
        ao, an = alphas(old), alphas(new)
        if ao is None or an is None:
            bad.append(f"xfade: {tag}: a picture the loader does not give (its alpha cannot be compared)")
            continue
        out[key] = compare(ao, an, (origins[0], origins[1]))
    return out, bad


def partners(found: Iterable[Key]) -> tuple[frozenset[str], ...]:
    """The partner groups: the connected pictures of every foreseen pair (see the module text)."""
    parent: dict[str, str] = {}

    def root(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in found:
        parent[root(a)] = root(b)
    groups: dict[str, set[str]] = {}
    for x in parent:
        groups.setdefault(root(x), set()).add(x)
    return tuple(sorted((frozenset(v) for v in groups.values()), key=sorted))


# ---- the pair tables --------------------------------------------------------------------------------------------


Frame = tuple[int, int, int, int]  # a pair's stored common frame: N's lattice's columns and rows, x1, y1 out
Offset = tuple[Fraction, Fraction]  # where N's anchor lies from the origin it is drawn with, source px


@dataclass(frozen=True)
class OnLattice:
    """A pair's lattice (see the module text): N's, its column 0 at `at` from the common origin (source px), O's
    columns `old` of N's (whole stored pixels at the pair scale)."""

    at: Offset
    old: tuple[int, int]


def on_lattice(
    key: Key, origins: Origins, anchors: Mapping[str, tuple[int, int]], stored: Mapping[str, Stored]
) -> OnLattice | None:
    """The pair's lattice: each picture's anchor from the origin it is drawn with (source pixels), O's lattice a whole
    number of stored pixels from N's at the pair scale and at every smaller level of N's chain (their lattices
    coincide wherever the pair is drawn); None when they do not (`off_lattice`)."""
    d = [
        tuple(Fraction(anchors.get(p, (0, 0))[i] - o[i]) / PX_PER_SOURCE for i in (0, 1))
        for p, o in zip(key, origins, strict=True)
    ]
    scale = pair_scale(stored[key[0]], stored[key[1]])
    shift = [(d[0][i] - d[1][i]) * SOURCE_OF_CANVAS for i in (0, 1)]  # canvas-scale stored pixels
    if any((s * v).denominator != 1 for s in shift for v in stored[key[1]].chain if v <= scale):
        return None
    m = [s * scale for s in shift]
    return OnLattice((d[1][0], d[1][1]), (int(m[0]), int(m[1])))


def off_lattice(
    found: Mapping[Key, set[Origins]], anchors: Mapping[str, tuple[int, int]], stored: Mapping[str, Stored]
) -> list[Key]:
    """The pairs whose pictures' lattices do not coincide (see the module text): each takes the approximation's entry
    (class X)."""
    return [k for k in sorted(found) if on_lattice(k, min(found[k]), anchors, stored) is None]


def approximated(keys: Iterable[Key], klasses: Mapping[Key, Klass]) -> dict[Key, ir.Pair]:
    """The pairs off one lattice (`off_lattice`) as class X, each in the order with the smaller error area its pictures
    give (`Klass.x_method`, as a pair the GE remedy moves takes it: render.md sections 9 and 10); old over new for one
    `compare` did not classify."""
    out: dict[Key, ir.Pair] = {}
    for k in keys:
        order = klasses[k].x_method if k in klasses else OLD_OVER
        out[k] = ir.Pair(ir.AssetRef(k[0]), ir.AssetRef(k[1]), order, x_method=order)
    return out


def stored_frame(
    key: Key,
    origins: Origins,
    alphas: Callable[[str], Alpha | None],
    anchors: Mapping[str, tuple[int, int]],
    stored: Mapping[str, Stored],
    target: TargetFacts,
) -> Frame | None:
    """A pair's common frame at its pair scale as the runtime takes it (ruling LR-39): the union of the two pictures'
    alpha crops as the texture encoder stores them (each resampled on the lattice of its anchor, within its crop-chain
    level's region), in N's lattice's columns (each crop plus its frame's first column from its anchor, O's moved by
    its columns of N's, `on_lattice`); None when the loader does not give a picture or the lattices do not coincide."""
    scale = pair_scale(stored[key[0]], stored[key[1]])
    lat = on_lattice(key, origins, anchors, stored)
    if lat is None:
        return None
    rects: list[Frame] = []
    for picture, move in zip(key, (lat.old, (0, 0)), strict=True):
        a = alphas(picture)
        if a is None:
            return None
        st = stored[picture]
        region = st.region(st.chain.index(scale)) if scale in st.chain else None
        anchor = anchors.get(picture, (0, 0))
        x0, y0, x1, y1 = target.stored_crop(a.full(), scale, anchor, region)
        if x1 > x0:
            cx = target.frame_col(anchor[0], scale) + move[0]
            cy = target.frame_col(anchor[1], scale) + move[1]
            rects.append((x0 + cx, y0 + cy, x1 + cx, y1 + cy))
    if not rects:
        return (0, 0, 0, 0)
    return min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)


def reach(box: Rect, scale: Fraction, frame: Frame, at: Offset) -> Rect:
    """The stored pixels a box of source pixels about the common origin changes at `scale`: its own lattice columns
    and rows (the lattice's column 0 at `at` from the origin) widened by the resampler's lobes, within the stored common
    frame, x1 and y1 exclusive."""
    f = scale * SOURCE_OF_CANVAS  # stored pixels per source pixel
    fl, ft, fr, fb = frame
    return (
        max(math.floor((box[0] - at[0]) * f) - LOBES, fl),
        max(math.floor((box[1] - at[1]) * f) - LOBES, ft),
        min(math.ceil((box[2] - at[0]) * f) + LOBES, fr),
        min(math.ceil((box[3] - at[1]) * f) + LOBES, fb),
    )


def blocks(
    k: Klass, scale: Fraction, frame: Frame, at: Offset = (Fraction(0), Fraction(0))
) -> tuple[int, int, int, int]:
    """A class-C box in swizzle blocks of the pair's lattice at the stored `scale` (of canvas scale), counted from its
    column 0, within the stored common frame (`stored_frame`; see the module text)."""
    assert k.box is not None
    x0, y0, x1, y1 = reach(k.box, scale, frame, at)
    return x0 // BOX_W, y0 // BOX_H, -(-x1 // BOX_W), -(-y1 // BOX_H)


def fits(box: tuple[int, int, int, int]) -> bool:
    """Whether the pair table's fields hold a box (formats.toml `[unit.pair]`)."""
    try:
        gf.UnitPair(from_=0, to=0, method=C_METHOD, box_x0=box[0], box_y0=box[1], box_x1=box[2], box_y1=box[3]).pack()
    except struct.error:
        return False
    return True


def entries(
    klasses: Mapping[Key, Klass],
    stored: Mapping[str, Stored],
    frame_of: Callable[[Key], Frame | None],
    offset_of: Callable[[Key], Offset | None] = lambda _: (Fraction(0), Fraction(0)),
) -> tuple[dict[Key, ir.Pair], list[str]]:
    """Each classified pair's table entry at its pair scale (`pair_scale`), a class-C box on its lattice (`offset_of`:
    its column 0 from the common origin) within its stored common frame (`frame_of`), and the failures: two pictures
    stored off one scale lattice (the partner groups were not applied), a pair whose stored frame cannot be taken (or
    whose pictures' lattices do not coincide: `off_lattice` names them), a box the table's fields cannot hold."""
    out: dict[Key, ir.Pair] = {}
    bad: list[str] = []
    for key, k in sorted(klasses.items()):
        old, new = key
        so, sn = stored.get(old), stored.get(new)
        tag = f"pair {_h(old)} -> {_h(new)}"
        if so is None or sn is None or not one_lattice(so, sn):
            bad.append(f"xfade: {tag}: its pictures are not stored on one scale lattice (render.md section 9)")
            continue
        if k.method == G_METHOD:
            out[key] = ir.Pair(ir.AssetRef(old), ir.AssetRef(new), G_METHOD, x_method=k.x_method)
            continue
        frame, at = frame_of(key), offset_of(key)
        if frame is None or at is None:
            bad.append(f"xfade: {tag}: a picture the loader does not give, or off the pair's lattice (no stored frame)")
            continue
        box = blocks(k, pair_scale(so, sn), frame, at)
        if not fits(box):
            size = f"{box[2] - box[0]} x {box[3] - box[1]} blocks at {float(pair_scale(so, sn)):.3f} of canvas scale"
            bad.append(
                f"xfade: {tag}: its difference box of {size} does not fit the pair table's fields (formats.toml)"
            )
            continue
        out[key] = ir.Pair(ir.AssetRef(old), ir.AssetRef(new), C_METHOD, box, k.x_method)
    return out, bad


def audit(
    found: Mapping[Key, set[Origins]],
    made: Mapping[Key, ir.Pair],
    alphas: Callable[[str], Alpha | None],
    tables: tuple[Mapping[str, Stored], Callable[[Key], Frame | None], Callable[[Key], Offset | None]],
) -> list[str]:
    """Each table entry checked against the pictures' pixels again: a class-G entry whose pictures' alpha differs
    anywhere in the common frame fails, and so does a class-C box that leaves out a stored pixel some differing source
    pixel reaches (its own stored pixels widened by the resampler's lobes, within the pair's stored common frame);
    `tables` the stored scales, each pair's stored common frame and its lattice's offset."""
    stored, frame_of, offset_of = tables
    bad: list[str] = []
    for key, p in sorted(made.items()):
        old, new = key
        o_px, n_px = min(found[key])
        oo, on, ao, an = _source(o_px), _source(n_px), alphas(old), alphas(new)
        if oo is None or on is None or ao is None or an is None:
            bad.append(f"xfade: pair {_h(old)} -> {_h(new)}: its entry cannot be checked against its pixels")
            continue
        ro, rn = _about(ao, oo), _about(an, on)
        rects = [r for r in (ro, rn) if r is not None]
        if not rects:
            continue
        left, top = min(r[0] for r in rects), min(r[1] for r in rects)
        right, bottom = max(r[2] for r in rects), max(r[3] for r in rects)
        a = np.zeros((2, bottom - top, right - left), np.uint8)
        for i, (al, r) in enumerate(((ao, ro), (an, rn))):
            if r is not None:
                a[i, r[1] - top : r[3] - top, r[0] - left : r[2] - left] = al.plane
        ys, xs = np.nonzero(a[0] != a[1])
        tag = f"pair {_h(old)} -> {_h(new)}"
        if p.method in (OLD_OVER, NEW_OVER):  # the approximation draws no composite: nothing to check
            continue
        if p.method == G_METHOD:
            if len(xs):
                bad.append(f"xfade: {tag} is class G but its alpha differs at {len(xs)} pixels")
            continue
        frame, at = frame_of(key), offset_of(key)
        if frame is None or at is None:
            bad.append(f"xfade: {tag}: its stored frame cannot be taken")
            continue
        changed = (int(xs.min()) + left, int(ys.min()) + top, int(xs.max()) + 1 + left, int(ys.max()) + 1 + top)
        r = reach(changed, pair_scale(stored[old], stored[new]), frame, at)  # on the pair's lattice
        x0, y0, x1, y1 = p.box
        if not (x0 * BOX_W <= r[0] and y0 * BOX_H <= r[1] and r[2] <= x1 * BOX_W and r[3] <= y1 * BOX_H):
            bad.append(f"xfade: {tag}: its difference box {p.box} leaves out stored pixels {r} its pixels change")
    return bad


def one_lattice(a: Stored, b: Stored) -> bool:
    """Whether two pictures are stored on one scale lattice: their stored scales differ by a power of two (each chain
    halves its own, so all their variants lie on it)."""
    r = a.scale / b.scale
    while r > 1 and r.numerator % 2 == 0:
        r /= 2
    while r < 1 and r.denominator % 2 == 0:
        r *= 2
    return r == 1


def pair_scale(a: Stored, b: Stored) -> Fraction:
    """The scale a pair's box is taken at: the larger scale both pictures have (the smaller stored scale), from which
    the runtime halves it to the variant a fade draws (ruling W4-R11)."""
    return min(a.scale, b.scale)


def variants(
    found: Iterable[Key], stored: Mapping[str, Stored], seen: Mapping[str, Mapping[tuple[Fraction, Fraction], object]]
) -> list[str]:
    """The failures of the lattice where it acts: a pair whose two pictures, at a scale both are drawn at (where a fade
    of them is drawn), select variants of different scales (the runtime draws from the smallest variant at or above the
    drawn scale, `ir.scale.selected`)."""
    bad: list[str] = []
    for old, new in sorted(found):
        so, sn = stored.get(old), stored.get(new)
        if so is None or sn is None:
            continue
        common = {max(d) for d in seen.get(old, {})} & {max(d) for d in seen.get(new, {})}
        differ = sorted(d for d in common if selected(so, d) != selected(sn, d))
        if differ:
            bad.append(
                f"xfade: pair {_h(old)} -> {_h(new)}: at {float(differ[0]):.3f} of canvas scale its pictures select "
                "variants of different scales (render.md section 9)"
            )
    return bad


def tables(units: Mapping[str, set[Key]], made: Mapping[Key, ir.Pair]) -> dict[str, tuple[ir.Pair, ...]]:
    """Each unit's pair table: its foreseen pairs' entries, sorted by (old, new)."""
    return {u: tuple(made[k] for k in sorted(keys) if k in made) for u, keys in sorted(units.items())}


def _h(identity: str) -> str:
    return f"{fnv1a64(identity.encode('ascii')):016x}"


def facts(
    watch: Pairs, klasses: Mapping[Key, Klass], made: Mapping[Key, ir.Pair], groups: Sequence[frozenset[str]]
) -> JsonObject:
    """The pass's counts for timeline.json: the pairs foreseen, by class (X: those off their lattice, `off_lattice`),
    those without a table entry (a failure),
    the sites and how many meet more than one old picture, the pairs of a picture with itself, the units with a table
    and their entries, the pairs a fade carries into another unit and the entries that adds (ruling LR-39), the
    partner groups, the class-C boxes (the differing pixels' box the whole frame, the largest entry in blocks), and
    the class-C pairs' approximation orders with their error areas in source pixels (`uncovered_px`)."""
    x = {k for k, p in made.items() if p.method in (OLD_OVER, NEW_OVER)}
    c = [k for k, v in klasses.items() if v.method == C_METHOD and k not in x]
    boxes = [made[k].box for k in c if k in made]
    return {
        "pairs": len(watch.found),
        "by_class": {
            "G": sum(1 for k, v in klasses.items() if v.method == G_METHOD and k not in x),
            "C": len(c),
            "X": len(x),
        },
        "without_entry": len(watch.found) - len(made),
        "sites": len(watch.sites),
        "sites_with_old_by_path": sum(1 for v in watch.sites.values() if len({k[0] for k in v}) > 1),
        "self_pairs": sum(1 for a, b in watch.found if a == b),
        "units_with_table": sum(1 for v in watch.units.values() if v),
        "cross_unit_pairs": len(watch.crossing),
        "cross_unit_entries": sum(len(v) for v in watch.crossing.values()),
        "table_entries": sum(1 for v in watch.units.values() for k in v if k in made),
        "partner_groups": len(groups),
        "largest_group": max((len(x) for x in groups), default=0),
        "pictures_in_groups": sum(len(x) for x in groups),
        "boxes_whole_frame": sum(1 for k in c if klasses[k].box == klasses[k].frame),
        "largest_box_blocks": [
            max((b[2] - b[0] for b in boxes), default=0),
            max((b[3] - b[1] for b in boxes), default=0),
        ],
        "x_order": {
            "old_over_new": sum(1 for k in c if klasses[k].x_method == OLD_OVER),
            "new_over_old": sum(1 for k in c if klasses[k].x_method == NEW_OVER),
        },
        "uncovered_px": uncovered(klasses[k] for k in c),
    }


def uncovered(ks: Iterable[Klass]) -> JsonObject:
    """Class X's error areas over pairs in source pixels: every pair drawn old over new, and each in its own order."""
    old_over, chosen = 0, 0
    for k in ks:
        old_over += k.beyond_new
        chosen += min(k.beyond_new, k.beyond_old)
    return {"old_over_new": round(old_over / 65025), "chosen": round(chosen / 65025)}


def table_json(watch: Pairs, made: Mapping[Key, ir.Pair]) -> JsonObject:
    """xfade.json's body (outside the repository): per unit's file hash its pair table (the old and new picture's key
    hashes, the method, the box, the approximation's order) and per site the pairs foreseen on the replay's paths."""
    units: dict[str, JsonValue] = {}
    for u, keys in sorted(watch.units.items()):
        units[_h(u)] = [
            [_h(p.old.identity), _h(p.new.identity), p.method, list(p.box), p.x_method]
            for k in sorted(keys)
            if (p := made.get(k))
        ]
    sites: dict[str, JsonValue] = {}
    for (u, src), keys in sorted(watch.sites.items()):
        sites[f"{_h(u)}:{src:#x}"] = [[_h(a), _h(b)] for a, b in sorted(keys)]
    return {"units": units, "sites": sites}
