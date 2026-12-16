# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: analysis note A-4 sections 3.1-3.5 (the diffusion operator: the vector map, the displacement
# applied at full level, the bilinear source, the frame's border), render.md sections 2 (hard light), 7 (the blur's
# paths) and 8.1 (diffusion over a changing scene), ADR-0013, spec/bytecode.toml (`DIFFUSE`, `DIFFUSE_OFF`, `BLUR`,
# the scene ops, `COMMIT_*`'s clear and the effect layers it deletes).
"""Pass 8, diffusion and hard light (docs/design/subsystems/converter.md section 3; render.md sections 2, 7, 8.1;
ADR-0013; decisions D8, D9 of wave 4).

The diffusion operator, implemented from analysis note A-4 alone (style.md L-CR-1):
- `vector_map`: a displacement (dx, dy) for every pixel of the source frame (`canvas.source_width` x
  `canvas.source_height`), each component an independent integer uniform in [-A, A] for the strength A, in 1/16 source
  pixel (A-4 section 3.1). The numbers come from our own generator, not the original's (whose state the original's
  session has advanced since its boot clock seeded it, so nothing could be matched; render.md section 8.1): splitmix64
  in counter mode seeded by the unit and the strength (`seed`, ruling W4-R14: the original draws a fresh map at every
  execution, so no map belongs to a site, and the unit's sites share each strength's map), output n the mix of seed +
  (n + 1) times its golden-ratio increment; component n of the map (x then y for each pixel, pixels left to right, rows
  top to bottom) is A minus the high 32 bits of output n modulo 2A + 1 (fixed per build: converter.md section 5).
- `applied`: at full level the displacement is floor(v / 2) in 1/8 source pixel (section 3.3); a variant is the
  full-level image, exact at full level only: the level scales the displacement (section 3.2), not an image mix, so
  while the level fades or stands below full the runtime warps the scene band instead, its displacement scaled by the
  level (option B's warp; render.md section 8.1, ruling W4-R21).
- `displace`: destination pixel (x, y) takes its source at (x + floor(h_x / 8), y + floor(h_y / 8)) with the fractions
  f = h mod 8: two horizontal lerps in eighths (the pixel and its right neighbour, the pixel below and its right
  neighbour), then one vertical, every step floored, per byte (section 3.4); a neighbour outside the frame reads
  transparent black wherever the picture's own edge lies (section 3.5). A layer's variant is the operator applied to the
  layer alone on a transparent frame, premultiplied (a transparent pixel is transparent black, as the border reads):
  displacement commutes with compositing away from the layers' alpha edges (A-4 section 3.5), so the variants composed
  give the diffused frame there.

`Watch` follows every path of the whole-game replay (`replay.Observer`): a diffusion is on from its `DIFFUSE` (the site,
its step) until its `DIFFUSE_OFF` or a full-screen transition, which deletes it with its batch after its snapshot
(`COMMIT_FADE`'s doc) and clears the objects below its clear and the background (ruling LR-69); every picture the
scene band shows while it is on is recorded with where it lies on the frame (the background with its transform, an
object with its placement, the scene transform) under the site and step: the variants (per site, step, picture and
placement). A staged change applies at its batch, a transition's or a
`COMMIT_NOW`'s. A layer that moves on screen under diffusion has no variant (render.md section 8.1): an `OBJ_TWEEN` or
`OBJ_TRACK` of a shown object's position, scale or angle to another value, a scroll, a shake of a shown object, of the
background or of the scene, a sway, a shake or sway still running when the diffusion starts, an `XFORM` that changes a
shown layer's transform, a moving transition; the camera and the screen's quake move the canvas as a whole, not a layer
on it. A rule mask running under an option-A diffusion (a `BG_RULE`, or a `COMMIT_RULE` whose batch keeps the
diffusion) would need a diffused mask, which no variant gives: it fails (render.md section 8.1). `tables` gives each
unit (the one whose `DIFFUSE` is on) its variant table, one variant per picture and step (formats.toml
`[unit.variant]`); a picture that needs two at one step (two placements) fails, and `missing` checks the tables the IR
holds against the replay: a picture shown under a diffusion with no variant at that step fails.

Option A or B per site (render.md section 8.1, ruling W4-R18 item 1; the owner's rule of 2026-11-29: A, B only where A
does not fit in memory): A holds the variants of the current and the next step and reads the next step's while the
current one shows, so `fit` measures every run of a diffusion on sessions at the minimum reading time (`Event`s) and
gives option B (`Watch.warp`: a real-time warp of the drawn band, no variants) to every site of a run whose next
step's variants cannot be read under resources.md section 6's rule in the time a step lasts; such a site makes no
variant, and neither a layer moving under it nor a picture at two placements in its steps fails; `warped` sets its
`DIFFUSE` ops' `warp` flag, so the runtime warps there at the op's strength (ruling W4-R19).

Hard light (render.md section 2, decision D9): an object set up with blend `hard_light` draws two terms the converter
derives from its picture, one asset of two frames under one derived key (`hard_light_key`, ruling LR-2; its pixels
`psp.derived`'s), which `hard_lit` makes its `OBJ_SET` name (blend `hard_light` tells the runtime the asset is the
pair) and which is stored at its picture's scale and chain (`hard_light_stored`); `Watch` marks every such object's
set-up (site) and picture, and fails one that takes part in a cross-fade (an `OBJ_XFADE` of it, or an `OBJ_SET` that
cross-fades it), a mask (a baked masked picture, an `OBJ_MASK` of it) or a diffusion (shown while one is on). `blurs`
lists the `BLUR` sites whose strength takes the narrow path (render.md section 7, R-30)."""

from __future__ import annotations

import struct
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import numpy as np

from ..common import ConverterError, JsonObject, JsonValue, fnv1a64
from ..gen import cost
from ..gen import ops as g
from . import model as ir

if TYPE_CHECKING:
    from .scale import Stored

W, H = g.CANVAS["source_width"], g.CANVAS["source_height"]
CANVAS_SIZE = (g.CANVAS["width"], g.CANVAS["height"])  # a diffused variant's texels: the frame at canvas scale
MASK64 = (1 << 64) - 1
GOLDEN = 0x9E3779B97F4A7C15  # splitmix64's increment
MOVES = int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE)
TRANSITIONS = frozenset({"COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"})
STAGED_OPS = frozenset({"OBJ_SET", "OBJ_XFADE", "OBJ_TWEEN", "OBJ_TRACK", "OBJ_REMOVE", "OBJ_MASK", "BG_SET"})
HARD_LIGHT = "hard-light"  # a hard-light picture's derived key's kind: one asset of its two terms (render.md 2, LR-2)
DIFFUSE = "diffuse"  # a diffused variant's derived key's kind (formats.toml [key.asset])
BAKE = "bake-mask"


class PrerenderError(ConverterError):
    """A diffusion or hard-light site the pass cannot follow (an operand that is not immediate)."""


# ---- the operator (A-4) ----------------------------------------------------------------------------------------------


def _mix(z: np.ndarray) -> np.ndarray:
    """splitmix64's output function on uint64 (wrapping arithmetic)."""
    z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return np.asarray(z ^ (z >> np.uint64(31)), np.uint64)


def vector_map(seed: int, strength: int, w: int = W, h: int = H) -> tuple[np.ndarray, np.ndarray]:
    """The map (dx, dy), int32 arrays of shape (h, w) in 1/16 source pixel, of a strength (see the module text)."""
    if not 0 <= strength <= 256:
        raise PrerenderError(f"a diffusion strength {strength} outside 0..256")
    n = np.arange(2 * w * h, dtype=np.uint64) + np.uint64(1)
    with np.errstate(over="ignore"):
        z = _mix(np.uint64(seed & MASK64) + n * np.uint64(GOLDEN))
    v = strength - ((z >> np.uint64(32)) % np.uint64(2 * strength + 1)).astype(np.int64)
    both = v.astype(np.int32).reshape(h, w, 2)
    return both[..., 0], both[..., 1]


def applied(v: np.ndarray) -> np.ndarray:
    """The displacement at full level, 1/8 source pixel: floor(v / 2) (A-4 section 3.3)."""
    return np.asarray(np.floor_divide(v, 2), np.int32)


def displace(frame: np.ndarray, hx: np.ndarray, hy: np.ndarray) -> np.ndarray:
    """The frame (h, w, 4) uint8 displaced by (hx, hy) in 1/8 pixel, bilinear in eighths (see the module text)."""
    h, w = frame.shape[:2]
    pad = np.zeros((h + 2, w + 2, frame.shape[2]), np.int32)  # a ring of transparent black around the frame
    pad[1:-1, 1:-1] = frame
    ys, xs = np.indices((h, w))
    sx, sy = xs + np.floor_divide(hx, 8), ys + np.floor_divide(hy, 8)
    fx, fy = (np.mod(hx, 8)[..., None], np.mod(hy, 8)[..., None])

    def at(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        inside = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        got = pad[np.clip(y, -1, h) + 1, np.clip(x, -1, w) + 1]
        return np.where(inside[..., None], got, 0)

    p00, p01, p10, p11 = at(sx, sy), at(sx + 1, sy), at(sx, sy + 1), at(sx + 1, sy + 1)
    top = p01 + np.floor_divide((p00 - p01) * (8 - fx), 8)
    bottom = p11 + np.floor_divide((p10 - p11) * (8 - fx), 8)
    return np.asarray(bottom + np.floor_divide((top - bottom) * (8 - fy), 8), np.uint8)


def variant(frame: np.ndarray, seed: int, strength: int) -> np.ndarray:
    """A layer's diffused variant: the layer on its transparent frame (premultiplied, (H, W, 4) uint8) displaced by
    the map of `seed` and `strength` at full level."""
    dx, dy = vector_map(seed, strength, frame.shape[1], frame.shape[0])
    return displace(frame, applied(dx), applied(dy))


# ---- what a diffusion shows, what moves under it, hard light ---------------------------------------------------------

# where a layer lies on the frame: ("bg"[, the background's transform]) or ("obj", its placement), each followed, under
# a scene transform, by `SCENE` and the scene's: the marker says which transform a background's four values are
# (ruling LR-2: one key, one content)
Where = tuple[JsonValue, ...]
SCENE = "scene"


@dataclass(frozen=True, order=True)
class Site:
    """A `DIFFUSE` or hard-light set-up: the unit and the op's source offset (-1: none)."""

    unit: str
    src: int


@dataclass(frozen=True)
class Obj:
    obj: int
    picture: str | None
    place: tuple[int, ...] = ()  # x, y, scale, angle, origin_x, origin_y
    key: int = 0  # sort key
    hard: Site | None = None  # its hard-light set-up
    moving: bool = False  # a shake or sway runs on it


@dataclass(frozen=True)
class State:
    """The observer's state along a path (hashable): the diffusion (site, step) or None, the background, its and the
    scene's transform, the objects, the staged changes (with their units) and whether a scene shake runs."""

    diffusion: tuple[Site, int] | None = None
    bg: str | None = None
    bg_xform: tuple[int, ...] = ()
    scene_xform: tuple[int, ...] = ()
    objects: tuple[Obj, ...] = ()
    staged: tuple[tuple[ir.Op, str], ...] = ()  # with the unit each was staged in
    scene_moving: bool = False

    def obj(self, k: int) -> Obj | None:
        return next((o for o in self.objects if o.obj == k), None)

    def put(self, o: Obj) -> State:
        rest = tuple(x for x in self.objects if x.obj != o.obj)
        return replace(self, objects=tuple(sorted((*rest, o) if o.picture else rest, key=lambda x: x.obj)))


def _int(o: ir.Op, name: str) -> int:
    v = o[name]
    if not isinstance(v, int):
        raise PrerenderError(f"{o.name} at {o.src}: operand {name} is not immediate")
    return v


def _flags(o: ir.Op) -> int:
    v = o["flags"] if "flags" in [x.name for x in o.spec.fixed] else 0
    return v if isinstance(v, int) else 0


def _identity(v: ir.Value) -> str | None:
    return v.identity if isinstance(v, ir.AssetRef) else None


class Watch:
    """The replay observer over the units (`bodies`; `tracks` maps a track asset to the properties it drives and its
    keyframes). `shown` holds per (site, step) the pictures shown with where they lie; `moving` the sites a layer moves
    under (with the reason and the op's site); `hard` the hard-light set-ups with their pictures; `hard_failures` what a
    hard-light object takes part in that it must not."""

    def __init__(
        self,
        bodies: Mapping[str, Sequence[ir.Item]],
        tracks: Mapping[str, tuple[int, Sequence[tuple[int, int, int, int]]]],
    ) -> None:
        self.bodies = bodies
        self.tracks = tracks
        self.shown: dict[tuple[Site, int], set[tuple[str, Where]]] = {}
        self.moving: set[tuple[Site, str, Site]] = set()
        self.hard: dict[Site, set[str]] = {}
        self.hard_failures: set[tuple[Site, str, Site]] = set()
        self.rules: set[tuple[Site, Site]] = set()  # (diffusion site, rule site): a rule mask running under it
        self.xfades: dict[Site, set[Site]] = {}  # per diffusion site, the cross-fades' sites (background, object)
        self.warp: frozenset[Site] = frozenset()  # the sites that take option B (`fit`): no variants, nothing moves
        self._at = Site("", -1)

    def start(self) -> Hashable:
        return State()

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        assert isinstance(state, State)
        if index < 0:
            return state
        it = self.bodies[unit][index]
        if isinstance(it, ir.Batch):
            self._at = Site(unit, it.commit.src if it.commit.src is not None else -1)
            return self._record(self._commit(state, it.commit))
        if not isinstance(it, ir.Op):
            return state
        self._at = Site(unit, it.src if it.src is not None else -1)
        if it.name == "COMMIT_NOW":  # applies the staged batch where it stands (its doc)
            return self._record(self._commit(state, it))
        return self._record(self._op(state, it, unit))

    # ---- recording ------------------------------------------------------------------------------------------------

    def _record(self, s: State) -> State:
        if s.diffusion is None:
            return s
        got = self.shown.setdefault(s.diffusion, set())
        scene: Where = (SCENE, *s.scene_xform) if s.scene_xform else ()
        if s.bg is not None:
            got.add((s.bg, ("bg", *s.bg_xform, *scene)))
        for o in s.objects:
            if o.picture is not None:
                got.add((o.picture, ("obj", *o.place, *scene)))
                if o.hard is not None:
                    self.hard_failures.add((o.hard, "diffusion", s.diffusion[0]))
        return s

    def _moves(self, s: State, why: str) -> None:
        if s.diffusion is not None:
            self.moving.add((s.diffusion[0], why, self._at))

    # ---- ops ------------------------------------------------------------------------------------------------------

    def _op(self, s: State, o: ir.Op, unit: str) -> State:
        n = o.name
        staged = o.spec.staged == "always" or (o.spec.staged == "flag" and _flags(o) & g.ObjFlags.STAGED)
        if n in STAGED_OPS and staged:
            return replace(s, staged=(*s.staged, (o, unit)))
        if n == "DIFFUSE":
            s = replace(s, diffusion=(Site(unit, o.src if o.src is not None else -1), _int(o, "step")))
            if s.scene_moving or any(x.moving for x in s.objects if x.picture):
                self._moves(s, "running")
        elif n == "DIFFUSE_OFF":
            s = replace(s, diffusion=None)
        elif n in ("BG_FADE", "BG_RULE", "BG_SEQ", "BG_SET"):
            if n == "BG_RULE" and s.diffusion is not None:
                self.rules.add((s.diffusion[0], self._at))
            if s.bg is not None and n != "BG_SET":
                self._xfade(s)
            s = replace(s, bg=_identity(o["asset"]), bg_xform=())
        elif n == "XFORM":
            s = self._xform(s, o)
        elif n in ("SHAKE", "SHAKE_STOP", "SWAY"):
            s = self._shake(s, o)
        elif n.startswith("OBJ_"):
            s = self._object(s, o, unit)
        return s

    def _xform(self, s: State, o: ir.Op) -> State:
        xf = tuple(_int(o, k) for k in ("x", "y", "scale", "scale_y"))
        if _int(o, "target") == g.Target.BACKGROUND:
            if s.bg is not None and xf != s.bg_xform:
                self._moves(s, "xform")
            return replace(s, bg_xform=xf)
        if xf != s.scene_xform and (s.bg is not None or s.objects):
            self._moves(s, "xform")
        return replace(s, scene_xform=xf)

    def _shake(self, s: State, o: ir.Op) -> State:
        t = _int(o, "obj" if o.name == "SWAY" else "target")
        on = o.name == "SHAKE" or (o.name == "SWAY" and _int(o, "amplitude") != 0)
        if t < g.LIMITS["objects"]:
            cur = s.obj(t)
            if cur is None or cur.picture is None:
                return s
            if on:
                self._moves(s, o.name.lower())
            return s.put(replace(cur, moving=on))
        if t in (g.Target.SCENE, g.Target.BACKGROUND):
            if on:
                self._moves(s, "shake")
            return replace(s, scene_moving=on)
        return s

    def _object(self, s: State, o: ir.Op, unit: str) -> State:
        k = _int(o, "obj")
        cur = s.obj(k) or Obj(k, None)
        handler = {
            "OBJ_REMOVE": lambda: s.put(replace(cur, picture=None)),
            "OBJ_MASK": lambda: self._mask(s, cur),
            "OBJ_SET": lambda: self._set(s, cur, o, Site(unit, o.src if o.src is not None else -1)),
            "OBJ_XFADE": lambda: self._xfade_op(s, cur, o),
            "OBJ_TWEEN": lambda: self._tween(s, cur, o),
            "OBJ_TRACK": lambda: self._track(s, cur, o),
            "OBJ_SCROLL": lambda: self._scroll(s, cur, o),
        }.get(o.name)
        return handler() if handler is not None else s

    def _mask(self, s: State, cur: Obj) -> State:
        if cur.hard is not None:
            self.hard_failures.add((cur.hard, "mask", self._at))
        return s

    def _set(self, s: State, cur: Obj, o: ir.Op, own: Site) -> State:
        pic = _identity(o["asset"])
        place = tuple(_int(o, f) for f in ("x", "y", "scale", "angle", "origin_x", "origin_y"))
        hard = own if _int(o, "blend") == g.Blend.HARD_LIGHT else None
        if hard is not None and pic is not None:
            self.hard.setdefault(hard, set()).add(pic)
            if pic.startswith(BAKE + ":"):
                self.hard_failures.add((hard, "mask", hard))
        if cur.picture is not None and _flags(o) & g.ObjFlags.XFADE_SHOWN:
            for h in (hard, cur.hard):
                if h is not None:
                    self.hard_failures.add((h, "cross-fade", self._at))
            self._xfade(s)
        moving = cur.moving and cur.picture is not None and not _flags(o) & g.ObjFlags.FADE_OUT_SHOWN
        return s.put(Obj(cur.obj, pic, place, _int(o, "key"), hard, moving))

    def _xfade_op(self, s: State, cur: Obj, o: ir.Op) -> State:
        if cur.picture is None and _flags(o) & g.ObjFlags.ONLY_SHOWN:
            return s
        if cur.hard is not None:
            self.hard_failures.add((cur.hard, "cross-fade", self._at))
        if cur.picture is not None:
            self._xfade(s)
        ox, oy = _int(o, "origin_x"), _int(o, "origin_y")
        place = (*cur.place[:4], ox, oy) if cur.place else (0, 0, 1 << 16, 0, ox, oy)
        return s.put(replace(cur, picture=_identity(o["asset"]), place=place))

    def _tween(self, s: State, cur: Obj, o: ir.Op) -> State:
        props = _int(o, "props")
        bits = (g.TweenProps.X, g.TweenProps.Y, g.TweenProps.SCALE, g.TweenProps.ANGLE)
        new = list(cur.place) if cur.place else [0, 0, 1 << 16, 0, 0, 0]
        for i, (f, b) in enumerate(zip(("x", "y", "scale", "angle"), bits, strict=True)):
            if props & b:
                new[i] = _int(o, f)
        if cur.picture is not None and tuple(new) != cur.place:
            self._moves(s, "tween")
        return s.put(replace(cur, place=tuple(new)))

    def _track(self, s: State, cur: Obj, o: ir.Op) -> State:
        track = o["track"]
        props, keys = self.tracks.get(track.identity, (0, ())) if isinstance(track, ir.AssetRef) else (0, ())
        if cur.picture is not None and props & MOVES and keys:
            self._moves(s, "track")
        return s

    def _scroll(self, s: State, cur: Obj, o: ir.Op) -> State:
        if cur.picture is not None and _int(o, "speed"):
            self._moves(s, "scroll")
        return s

    def _xfade(self, s: State) -> None:
        if s.diffusion is not None:
            self.xfades.setdefault(s.diffusion[0], set()).add(self._at)

    # ---- commits --------------------------------------------------------------------------------------------------

    def _commit(self, s: State, c: ir.Op) -> State:
        staged = s.staged
        if c.name == "COMMIT_MOVE" and (s.bg is not None or s.objects):
            self._moves(s, "moving transition")
        full = c.name in TRANSITIONS and bool(below := _int(c, "clear_below"))
        if c.name == "COMMIT_RULE" and not full and s.diffusion is not None:  # its batch keeps the diffusion
            self.rules.add((s.diffusion[0], self._at))
        if full:
            self._record(s)  # the snapshot shows the diffused scene; the diffusion goes with the batch
            gone = {o.obj for o in s.objects if o.key < below}
            staged = tuple(
                x
                for x in staged
                if not x[0].name.startswith("OBJ_") or x[0].name == "OBJ_SET" or _int(x[0], "obj") not in gone
            )
            objects = tuple(o for o in s.objects if o.obj not in gone)  # and the background goes (ruling LR-69)
            s = replace(s, diffusion=None, objects=objects, scene_moving=False, bg=None, bg_xform=())
        s = replace(s, staged=())
        for x, unit in staged:
            s = replace(s, bg=_identity(x["asset"]), bg_xform=()) if x.name == "BG_SET" else self._object(s, x, unit)
        return s


# ---- keys, checks, facts ---------------------------------------------------------------------------------------------


def seed(unit: ir.Unit, strength: int) -> int:
    """A diffusion map's seed: the FNV-1a 64 of the unit (its file hash and revision, as formats.toml `[key.site]`
    packs them) and the strength (ruling W4-R14)."""
    return fnv1a64(struct.pack("<Q8sI", unit.file_hash, bytes.fromhex(unit.revision), strength))


def variant_key(picture: str, where: Where, map_seed: int, strength: int) -> str:
    """A diffused variant's derived key (formats.toml `[key.asset]`: kind, parameters, source key): what decides its
    pixels - the map's seed and strength and where the picture lies on the frame - so one key has one content
    (ADR-0090)."""
    return f"{DIFFUSE}:{map_seed:016x},{strength},{'.'.join(str(x) for x in where)}:{picture}"


def warped(units: Mapping[str, ir.Unit], warp: Iterable[Site]) -> dict[str, ir.Unit]:
    """The units with `warp` set on the `DIFFUSE` ops of the sites that take option B (ruling W4-R19: the runtime
    learns at the op that the site has no variants and warps the scene band at the op's strength); the rest as given."""
    sites: dict[str, set[int]] = {}
    for s in warp:
        sites.setdefault(s.unit, set()).add(s.src)
    out = dict(units)
    for name, srcs in sorted(sites.items()):
        out[name] = replace(
            units[name],
            body=tuple(
                _warp(it) if isinstance(it, ir.Op) and it.name == "DIFFUSE" and _src(it) in srcs else it
                for it in units[name].body
            ),
        )
    return out


def _src(o: ir.Op) -> int:
    return -1 if o.src is None else o.src


def _warp(o: ir.Op) -> ir.Op:
    names = [x.name for x in o.spec.fixed]
    k = names.index("flags")
    return replace(o, args=(*o.args[:k], int(_flags(o) | g.DiffuseFlags.WARP), *o.args[k + 1 :]))


def hard_light_key(picture: str) -> str:
    """The derived key of a hard-light picture's asset: its two terms, the multiply term then the screen term
    (render.md section 2, formats.toml `[asset.picture]` frames; ruling LR-2)."""
    return f"{HARD_LIGHT}::{picture}"


def hard_lit(units: Mapping[str, ir.Unit]) -> dict[str, ir.Unit]:
    """The units with every `OBJ_SET` of blend `hard_light` naming its picture's hard-light asset (ruling LR-2: one
    derived key the op references; the blend tells the runtime it is the pair); the rest as given."""
    out = dict(units)
    for name, u in sorted(units.items()):
        body = tuple(_lit(it) if isinstance(it, ir.Op) else it for it in u.body)
        if body != u.body:
            out[name] = replace(u, body=body)
    return out


def _lit(o: ir.Op) -> ir.Op:
    pic = _identity(o["asset"]) if o.name == "OBJ_SET" else None
    if pic is None or _int(o, "blend") != g.Blend.HARD_LIGHT or pic.startswith(HARD_LIGHT + ":"):
        return o
    k = [x.name for x in o.spec.fixed].index("asset")
    return replace(o, args=(*o.args[:k], ir.AssetRef(hard_light_key(pic)), *o.args[k + 1 :]))


def hard_light_stored(table: Mapping[str, Stored], units: Mapping[str, ir.Unit]) -> dict[str, Stored]:
    """The stored scales with each hard-light asset the units name at its picture's scale and chain (render.md section
    2: the pair is derived at the picture's stored scale and variants)."""
    out = dict(table)
    for u in units.values():
        for o in u.ops():
            key = _identity(o["asset"]) if o.name == "OBJ_SET" else None
            if key is not None and key.startswith(HARD_LIGHT + ":") and key not in out:
                pic = key.split(":", 2)[2]
                if pic in table:
                    out[key] = replace(table[pic], picture=key)
    return out


def blur_width(level: int) -> int:
    """The box width at canvas scale of a blur strength: 2 x round(L x canvas scale) + 1, half up (render.md 7)."""
    return 2 * ((2 * level * g.CANVAS["scale_num"] + g.CANVAS["scale_den"]) // (2 * g.CANVAS["scale_den"])) + 1


def blurs(units: Mapping[str, ir.Unit]) -> list[tuple[str, int, int]]:
    """Every `BLUR` site (unit, source offset, strength) whose box takes the narrow path (render.md section 7),
    sorted."""
    out = set()
    for name, u in units.items():
        for o in u.ops():
            if o.name == "BLUR" and isinstance(lv := o["level"], int) and blur_width(lv) <= cost.BLUR_NARROW_TO_W:
                out.add((name, o.src if o.src is not None else -1, lv))
    return sorted(out)


Event = tuple[int, Site | None, int]  # a session's diffusion event on the clock: (us, a DIFFUSE's site, its step), or
# (us, None, 0) where the diffusion ends (a DIFFUSE_OFF, a full-screen transition)


@dataclass(frozen=True)
class Fit:
    """Whether option A fits each diffusion site (render.md section 8.1, ruling W4-R18 item 1), measured on sessions at
    the minimum reading time: `warp` the sites that take option B; `changes` every step change met (a DIFFUSE whose
    strength differs from the one before it while the diffusion is on) with its site, how long the step before it lasted
    and how long the next step's variants take to read under the plan's rule (us); `unmet` the sites whose strength
    steps that no session runs."""

    warp: frozenset[Site] = frozenset()
    changes: tuple[tuple[Site, int, int], ...] = ()
    unmet: tuple[Site, ...] = ()


def fit(watch: Watch, sessions: Iterable[Sequence[Event]], variant_bytes: int) -> Fit:
    """Option A holds the variants of the current and the next step and reads the next step's while the current one
    shows (render.md section 8.1): it fits a run of a diffusion (its DIFFUSEs until it ends) where at every step change
    the next step's variants not already held (`variant_bytes` each, the replay's pictures of that site and step) can
    be read under resources.md section 6's rule (`ir.preload.needed_us`, nothing queued ahead) within the time the step
    before lasted; every site of a run where one cannot takes option B (the owner's rule of 2026-11-29: B only where A
    does not fit; one technique per run of the effect). A site whose strength steps that no session runs is `unmet`."""
    from .preload import needed_us

    warp: set[Site] = set()
    changes: list[tuple[Site, int, int]] = []
    met: set[Site] = set()
    for events in sessions:
        run: set[Site] = set()
        short = False
        prev: tuple[int, Site, int] | None = None
        for t, site, step in (*events, (1 << 62, None, 0)):
            if site is None:
                if short:
                    warp |= run
                run, short, prev = set(), False, None
                continue
            run.add(site)
            met.add(site)
            if prev is not None and (prev[1].unit, prev[2]) != (site.unit, step):
                n = len(watch.shown.get((site, step), ()))
                need = needed_us(n * variant_bytes)
                changes.append((site, t - prev[0], need))
                short = short or t - prev[0] < need
            prev = (t, site, step)
    flicker = {d for d, _ in watch.shown if len({k for x, k in watch.shown if x == d}) > 1}
    return Fit(frozenset(warp), tuple(changes), tuple(sorted(flicker - met)))


def _h(units: Mapping[str, ir.Unit], s: Site) -> str:
    return f"unit {units[s.unit].file_hash:016x} site {s.src:#x}"


def failures(watch: Watch, units: Mapping[str, ir.Unit], strengths: Mapping[str, Sequence[int]]) -> list[str]:
    """The build's failures from the replay (see the module text): a layer moving under a diffusion, a step whose
    strength the lowering did not give, a hard-light object in a cross-fade, a mask or a diffusion."""
    bad = [
        f"prerender: a layer moves on screen under the diffusion of {_h(units, d)} ({why} at {_h(units, at)}): it "
        "has no variant (render.md section 8.1)"
        for d, why, at in sorted(watch.moving)
        if d not in watch.warp  # option B warps the drawn scene band: a layer may move under it
    ]
    bad += [
        f"prerender: step {step} of the diffusion of {_h(units, d)} has no strength from the lowering"
        for d, step in sorted(watch.shown)
        if step >= len(strengths.get(d.unit, ()))
    ]
    bad += [
        f"prerender: a rule mask runs under the diffusion of {_h(units, d)} (at {_h(units, at)}): no variant gives "
        "a diffused mask (render.md section 8.1)"
        for d, at in sorted(watch.rules)
        if d not in watch.warp  # option B warps the drawn scene band, the rule's pass with it
    ]
    return bad + [
        f"prerender: the hard-light object set up at {_h(units, h)} takes part in a {what} at {_h(units, at)} "
        "(render.md section 2)"
        for h, what, at in sorted(watch.hard_failures)
    ]


def _wanted(
    watch: Watch, units: Mapping[str, ir.Unit], strengths: Mapping[str, Sequence[int]]
) -> dict[str, dict[tuple[str, int], set[str]]]:
    """Per unit (the one whose `DIFFUSE` is on), per (picture, step), the variants the replay shows it needs."""
    out: dict[str, dict[tuple[str, int], set[str]]] = {}
    for (d, step), got in sorted(watch.shown.items()):
        steps = strengths.get(d.unit, ())
        if step < len(steps) and d not in watch.warp:  # option B has no variants
            sd = seed(units[d.unit], steps[step])
            per = out.setdefault(d.unit, {})
            for p, w in got:
                per.setdefault((p, step), set()).add(variant_key(p, w, sd, steps[step]))
    return out


def tables(
    watch: Watch, units: Mapping[str, ir.Unit], strengths: Mapping[str, Sequence[int]]
) -> tuple[dict[str, tuple[ir.Variant, ...]], list[str]]:
    """Each unit's variant table (formats.toml `[unit.variant]`: per picture and step its variant, sorted) and the
    failures: a picture that needs two variants at one step - two contents for one key of the table, as a picture
    shown at two placements gives - has none (render.md section 8.1)."""
    out: dict[str, tuple[ir.Variant, ...]] = {}
    bad: list[str] = []
    for unit, per in sorted(_wanted(watch, units, strengths).items()):
        rows = []
        for (p, step), keys in sorted(per.items()):
            if len(keys) > 1:
                bad.append(
                    f"prerender: picture {fnv1a64(p.encode('ascii')):016x} needs {len(keys)} variants at step {step} "
                    f"of unit {units[unit].file_hash:016x}: its variant table holds one per picture and step "
                    "(render.md section 8.1)"
                )
                continue
            rows.append(ir.Variant(ir.AssetRef(p), step, ir.AssetRef(next(iter(keys)))))
        out[unit] = tuple(sorted(rows))
    return out, bad


def missing(watch: Watch, units: Mapping[str, ir.Unit], strengths: Mapping[str, Sequence[int]]) -> list[str]:
    """The units' variant tables (as the IR holds them) against what the replay shows: a picture shown under a
    diffusion whose unit's table has no variant for it at that step, or another one, fails."""
    bad = []
    for unit, per in sorted(_wanted(watch, units, strengths).items()):
        have = {(v.asset.identity, v.step): v.variant.identity for v in units[unit].variants}
        bad += [
            f"prerender: picture {fnv1a64(p.encode('ascii')):016x} shown at step {step} of unit "
            f"{units[unit].file_hash:016x} has no variant in the unit's table (render.md section 8.1)"
            for (p, step), keys in sorted(per.items())
            if have.get((p, step)) not in keys
        ]
    return bad


def facts(
    watch: Watch,
    units: Mapping[str, ir.Unit],
    strengths: Mapping[str, Sequence[int]],
    narrow: Iterable[tuple[str, int, int]],
    fitted: Fit = Fit(),
    variant_blocks: int = 0,
) -> JsonObject:
    """The pass's counts for timeline.json (R-30, render.md sections 7 and 8.1): the diffusion sites, their steps, the
    pictures, the variants of the units' tables, the cross-fades under them, the flicker sites' (those with more than
    one step) variants per step with their RAM (the current and the next step's, 8888 at canvas scale) and IO per step
    under option A, the variants one flicker site would need with their blocks (`variant_blocks` each), the sites that
    take option B with the shortest step met at them and the longest read their next step's variants need (`fitted`);
    the hard-light set-ups, pictures and terms; the narrow-path blur sites and strengths."""
    sites = sorted({d for d, _ in watch.shown})
    each = g.CANVAS["width"] * g.CANVAS["height"] * 4  # a variant: the frame at canvas scale, 8888 (render.md 8.1)
    flicker = [d for d in sites if len({k for x, k in watch.shown if x == d}) > 1]
    per_step = [len(v) for (d, _), v in watch.shown.items() if d in flicker]
    per_site = [sum(len(v) for (x, _), v in watch.shown.items() if x == d) for d in flicker]
    at_warp = [(t, need) for d, t, need in fitted.changes if d in fitted.warp]
    narrow = list(narrow)
    pictures = sorted({p for got in watch.shown.values() for p, _ in got})
    hard = {p for v in watch.hard.values() for p in v}
    return {
        "diffusion": {
            "sites": len(sites),
            "steps": len(watch.shown),
            "strengths": list[JsonValue](sorted({a for d in sites for a in strengths.get(d.unit, ())})),
            "pictures": len(pictures),
            "variants": sum(len(u.variants) for u in units.values()),
            "units_with_table": sum(1 for u in units.values() if u.variants),
            "cross_fades": len({x for v in watch.xfades.values() for x in v}),
            "flicker_sites": len(flicker),
            "flicker_steps": max((len({k for x, k in watch.shown if x == d}) for d in flicker), default=0),
            "flicker_variants_per_step": max(per_step, default=0),
            "variant_bytes": each,
            "flicker_ram_bytes": 2 * max(per_step, default=0) * each,
            "flicker_io_bytes_per_step": max(per_step, default=0) * each,
            "flicker_site_variants": max(per_site, default=0),
            "flicker_site_blocks": max(per_site, default=0) * variant_blocks,
            "warp_sites": len(fitted.warp),
            "warp_step_min_ms": min((t for t, _ in at_warp), default=0) // 1000,
            "warp_step_read_ms": max((need for _, need in at_warp), default=0) // 1000,
        },
        "hard_light": {"set_ups": len(watch.hard), "pictures": len(hard), "terms": 2 * len(hard)},
        "blur": {
            "narrow_sites": len({(u, s) for u, s, _ in narrow}),
            "narrow_strengths": list[JsonValue](sorted({lv for _, _, lv in narrow})),
        },
    }
