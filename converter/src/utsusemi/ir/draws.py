# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (the scene ops' operands, `scale`, `XFORM`, `SHAKE`'s depth and offset,
# `COMMIT_MOVE`'s zoom-through, `CAMERA`), render.md sections 1-2 and 10 (canvas, camera modes, the scene model, stored
# scale and variant chains), ADR-0020, analysis note A-1 sections 3.2-3.7 (the projection factor), rulings W4-R16 and
# W4-R18 item 2 (the crop chain).
"""Pass 6, part one: every draw of every picture (docs/design/subsystems/converter.md section 3; ADR-0020; render.md
section 10; decision D6 of wave 4), the input of `ir.scale`.

A picture's on-screen scale, relative to the picture at canvas scale (the bytecode's `scale` type), is what a draw of it
gives on the screen: an object's scale (the lowering has resolved the depth into it, A-1 section 3.3, and samples a
depth tween into a track's keyframes, section 3.6), the background layer's scales (`XFORM`; a background change resets
them to one), the scene transform's scales, at the turn of a zoom-through the new scene's scale (`COMMIT_MOVE`,
render.md section 2: the layer scale), and the camera's scale (`CAMERA`: one, or `fit`'s screen height over the
canvas's). A rule mask (`BG_RULE`, `COMMIT_RULE`) and an object's mask (`OBJ_MASK`, fixed to the canvas) are drawn
over the canvas at the camera's scale. A staged change applies at its batch: a transition's or `COMMIT_NOW`'s, where
that op stands; a full-screen transition's clear first frees the objects below it and the background (ruling LR-69).
A depth shake (`SHAKE` with its depth flag) moves its object between the projection factors at its depth less and plus
its amplitude (the op's doc: the depth `z0` recovered from the object's scale `S0`, the factor of A-1 section 3.2 in
real arithmetic); the replay has no clock, so a shake counts until an op replaces or stops it or its
object is freed (a shake that ran its course counts as running: an upper bound). Every tween and track moves a scale
monotonically between the ends the observer sees (a curve table stays in [0, 1], a track is linear between keyframes, a
reciprocal lerp stays between its ends), so the ends give every frame's scale.

What is not a draw of a picture: a moving transition's snapshot and the magnifier (copies of the frame), a page flip's
strip mesh of the new scene (the runtime's geometry: render.md section 8 gives no scale), the rain's mask (culled on the
CPU, never drawn), the particles (no picture).

`Draws` gathers every draw on every path of the whole-game replay (`replay.Observer`, on the units with their cameras,
after pass 5): per picture each on-screen scale pair (horizontal, vertical) with the least site that draws it (and
apart, the draws but those at a zoom-through's turn: ruling W4-R7's revisit of that transient, `ir.residency`), and
every site that draws it beyond native resolution. With `watched` pictures (those `ir.scale` gives a crop chain, each
with its chain and frame) it also follows the placements, the transforms' points, the camera's offset and the shakes'
offsets, and gives per watched picture and chain level the part of it the frames drawing from that level show
(`ir.crop.shown`): a draw draws from the level `ir.scale.level` selects for its larger axis; a motion (a tween, a track
segment, a transform's or the camera's tween) moves every edge of that part monotonically between its ends, so the
frames selecting a level show what lies between the views at the ends of the level's stretch of the motion - an end of
the motion or a level boundary, the frame drawn at the boundary's scale, which also bounds the frames just above it,
drawn from the level above. At a boundary the moving positions (an anchor, a transform's point, the camera's offset)
lie between their ends: the views at both are taken (a transform's point and its scales run on curves of their own, so
its ends' points are taken at either end's scales too). A shake's offset (its amplitude in units of `unit` px, added to
the drawn position after its scale) widens what a draw shows by that much; a depth shake also moves its object's anchor
with the projection, which is not followed: its draws show the whole picture, as a draw at a zoom-through's turn does
(its geometry is not followed either). A transform whose two scales do not keep their ratio through its tween gives
its levels between its ends the whole picture."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from ..gen import ops as g
from . import crop as cr
from . import model as ir
from .scale import NATIVE, ONE, Pair, ScaleError, Site, depth_of, factor, level

TRANSITIONS = ("COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE")
# the ops whose effect on a draw the observer follows (every other op leaves its state as it is)
FOLLOWED = frozenset(
    {"BG_SET", "BG_FADE", "BG_RULE", "BG_SEQ", "XFORM", "CAMERA", "SHAKE", "SHAKE_STOP"}
    | {"OBJ_SET", "OBJ_XFADE", "OBJ_TWEEN", "OBJ_TRACK", "OBJ_REMOVE", "OBJ_MASK"}
)
X, Y = int(g.TweenProps.X), int(g.TweenProps.Y)
Scales = tuple[Fraction, Fraction]


@dataclass(frozen=True)
class Obj:
    """An object as the scale pass follows it: its picture, scale (16.16), sort key and running depth shake (its
    amplitude in units and projection distance; 0: none); with watched pictures its anchor and origin (px) and its
    running shake's largest offset (px; 0: none)."""

    obj: int
    picture: str | None
    scale: int = ONE
    key: int = 0
    shake: int = 0
    distance: int = 0
    x: int = 0
    y: int = 0
    origin: tuple[int, int] = (0, 0)
    jitter: int = 0


@dataclass(frozen=True)
class State:
    """The observer's state along a path (hashable): the camera's scale, the background and its scales, the scene
    transform's scales, the objects and the staged changes waiting for their batch; with watched pictures the camera's
    y offset, the background's and the scene transform's points (px; None: the centre) and the background's running
    shake's largest offset (px)."""

    camera: int = ONE
    bg: str | None = None
    bg_scale: tuple[int, int] = (ONE, ONE)
    scene_scale: tuple[int, int] = (ONE, ONE)
    objects: tuple[Obj, ...] = ()
    staged: tuple[ir.Op, ...] = ()
    camera_y: int = 0
    bg_point: cr.Point = (None, None)
    scene_point: cr.Point = (None, None)
    bg_jitter: int = 0

    def obj(self, k: int) -> Obj | None:
        return next((o for o in self.objects if o.obj == k), None)

    def with_obj(self, o: Obj) -> State:
        rest = tuple(x for x in self.objects if x.obj != o.obj)
        return replace(self, objects=tuple(sorted((*rest, o), key=lambda x: x.obj)))


@dataclass(frozen=True)
class View:
    """A frame's geometry as a watched draw needs it: the camera's scale and y offset, the scene transform's point and
    scales."""

    camera: Fraction
    camera_y: int
    scene_point: cr.Point
    scene: Scales

    @staticmethod
    def of(s: State) -> View:
        return View(Fraction(s.camera, ONE), s.camera_y, s.scene_point, _fr(s.scene_scale))


def _fr(pair: tuple[int, int]) -> Scales:
    return Fraction(pair[0], ONE), Fraction(pair[1], ONE)


def _int(o: ir.Op, name: str) -> int:
    v = o[name]
    if not isinstance(v, int):
        raise ScaleError(f"{o.name} at {o.src}: operand {name} is not immediate")
    return v


def _flags(o: ir.Op) -> int:
    v = o["flags"] if "flags" in [x.name for x in o.spec.fixed] else 0
    return v if isinstance(v, int) else 0


def _staged(o: ir.Op) -> bool:
    """An op that waits for its batch: `BG_SET` always, an op whose `staged` flag is set."""
    if o.spec.staged == "always":
        return True
    return o.spec.staged == "flag" and bool(_flags(o) & g.ObjFlags.STAGED)


class Draws:
    """The replay observer (`replay.Observer`) over the units with their cameras (`bodies`); `tracks` maps a track
    asset to the properties it drives and its keyframes (x, y, scale, angle). `seen` holds per picture each on-screen
    scale pair with the least site drawing it, `beyond` per picture the sites drawing it beyond native, `masks` the
    rule masks. `watched` maps a picture to its chain (largest first) and frame (source pixels); `regions` then holds
    per watched picture and chain level the part of it the frames drawing from that level show (see the module text),
    on the screen of `screen` pixels, and `sites` the least site of each."""

    def __init__(
        self,
        bodies: Mapping[str, Sequence[ir.Item]],
        tracks: Mapping[str, tuple[int, Sequence[tuple[int, int, int, int]]]],
        watched: Mapping[str, tuple[tuple[Fraction, ...], tuple[int, int]]] | None = None,
        screen: tuple[int, int] = (cr.W, cr.H),
    ) -> None:
        self.bodies = bodies
        self.tracks = tracks
        self.watched = watched
        self.screen = screen
        self.seen: dict[str, dict[Pair, Site]] = {}
        self.plain: dict[str, dict[Pair, Site]] = {}  # the draws but those at a zoom-through's turn (W4-R7's revisit)
        self.beyond: dict[str, set[Site]] = {}
        self.masks: set[str] = set()
        self.largest: dict[str, Fraction] = {}  # the largest scale drawn per kind of draw (`KINDS`)
        self.regions: dict[str, dict[int, cr.Box]] = {}
        self.sites: dict[str, dict[int, Site]] = {}
        self._at: tuple[str, int | None] = ("", None)  # the unit and source offset of the item being followed

    def start(self) -> Hashable:
        return State()

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        assert isinstance(state, State)
        if index < 0:
            return state
        it = self.bodies[unit][index]
        if isinstance(it, ir.Batch):
            self._at = (unit, it.commit.src)
            return self._commit(state, it)
        if isinstance(it, ir.Op) and it.name == "COMMIT_NOW":  # applies the staged batch where it stands (its doc)
            self._at = (unit, it.src)
            return self._commit(state, ir.Batch(it))
        if isinstance(it, ir.Op) and it.name in FOLLOWED:
            self._at = (unit, it.src)
            return self._op(state, it)
        return state

    def _site(self) -> Site:
        return Site(self._at[0], -1 if self._at[1] is None else self._at[1])

    # ---- what is drawn ---------------------------------------------------------------------------------------------

    def _see(self, picture: str, sx: Fraction, sy: Fraction, kind: str) -> None:
        self.largest[kind] = max(self.largest.get(kind, Fraction(0)), sx, sy)
        site = self._site()
        for table in (self.seen, self.plain) if kind != "zoom_through" else (self.seen,):
            got = table.setdefault(picture, {})
            old = got.get((sx, sy))
            if old is None or site < old:
                got[(sx, sy)] = site
        if max(sx, sy) > NATIVE:
            self.beyond.setdefault(picture, set()).add(site)

    @staticmethod
    def _scales(o: Obj) -> list[Fraction]:
        """An object's scales: its own and, under a depth shake, the factors at its depth less and plus the shake."""
        base = Fraction(o.scale, ONE)
        if not o.shake:
            return [base]
        z0 = depth_of(base, o.distance)
        return [base, factor(z0 - o.shake, o.distance), factor(z0 + o.shake, o.distance)]

    def _see_obj(self, s: State, o: Obj, k: Fraction = Fraction(1)) -> None:
        if o.picture is None:
            return
        cam = Fraction(s.camera, ONE) * k
        kind = "object" if k == 1 else "zoom_through"
        for v in self._scales(o):
            sx, sy = v * Fraction(s.scene_scale[0], ONE) * cam, v * Fraction(s.scene_scale[1], ONE) * cam
            self._see(o.picture, sx, sy, kind)
            if self.watched is not None and o.picture in self.watched:
                whole = k != 1 or bool(o.shake)
                self._show(o.picture, max(sx, sy), None if whole else self._view_obj(View.of(s), o, v))

    def _see_bg(self, s: State, k: Fraction = Fraction(1)) -> None:
        if s.bg is None:
            return
        cam = Fraction(s.camera, ONE) * k
        sx, sy = (Fraction(a, ONE) * Fraction(b, ONE) * cam for a, b in zip(s.bg_scale, s.scene_scale, strict=True))
        self._see(s.bg, sx, sy, "background" if k == 1 else "zoom_through")
        if self.watched is not None and s.bg in self.watched:
            self._show(s.bg, max(sx, sy), None if k != 1 else self._view_bg(View.of(s), s, _fr(s.bg_scale)))

    def _see_all(self, s: State, k: Fraction = Fraction(1)) -> None:
        self._see_bg(s, k)
        for o in s.objects:
            self._see_obj(s, o, k)

    def _see_mask(self, mask: ir.Value, camera: int) -> None:
        if isinstance(mask, ir.AssetRef):
            self.masks.add(mask.identity)
            cam = Fraction(camera, ONE)
            self._see(mask.identity, cam, cam, "mask")

    # ---- what a draw of a watched picture shows (`ir.crop`) --------------------------------------------------------

    def _view_obj(self, v: View, o: Obj, own: Fraction) -> cr.Box:
        """The part of an object's picture a frame of geometry `v` shows at its own scale `own`, widened by its
        shake's offset (source px)."""
        assert self.watched is not None and o.picture is not None
        frame = self.watched[o.picture][1]
        layer = cr.Layer(True, o.x, o.y, o.origin, (own, own), frame)
        box = cr.shown(cr.window(v.camera_y, v.camera, self.screen), (v.scene_point, v.scene), layer)
        return cr.widened(box, o.jitter, (own, own))

    def _view_bg(self, v: View, s: State, scales: Scales, point: cr.Point | None = None) -> cr.Box:
        """The part of the background a frame of geometry `v` shows at its scales `scales` and its point (None: the
        state's), widened by its shake's offset (source px)."""
        assert self.watched is not None and s.bg is not None
        p = s.bg_point if point is None else point
        layer = cr.Layer(False, p[0], p[1], (0, 0), scales, self.watched[s.bg][1])
        box = cr.shown(cr.window(v.camera_y, v.camera, self.screen), (v.scene_point, v.scene), layer)
        return cr.widened(box, s.bg_jitter, scales)

    def _show(self, picture: str, hi: Fraction, box: cr.Box | None, levels: Iterable[int] | None = None) -> None:
        """A frame of a watched picture drawn at `hi` (its larger axis) that shows `box` (None: the whole picture),
        given to the level it draws from (or to `levels`)."""
        assert self.watched is not None
        chain, frame = self.watched[picture]
        box = cr.whole(frame) if box is None else cr.clipped(box, frame)
        got, sites = self.regions.setdefault(picture, {}), self.sites.setdefault(picture, {})
        site = self._site()
        for k in (level(chain, hi),) if levels is None else levels:
            old = got.get(k)
            if not cr.empty(box):
                got[k] = box if old is None or cr.empty(old) else cr.hull(old, box)
            elif old is None:
                got[k] = box
            if k not in sites or site < sites[k]:
                sites[k] = site

    def _between(
        self, picture: str, h0: Fraction, h1: Fraction, views: Callable[[Fraction], list[cr.Box | None]]
    ) -> None:
        """A motion that moves a watched picture's draw scale (its larger axis) from `h0` to `h1`: at each boundary of
        its chain strictly between, the frame drawn at the boundary's scale shows `views(scale)` (a box each, None: the
        whole picture), given to the boundary's level and to the level above it (see the module text)."""
        assert self.watched is not None
        chain = self.watched[picture][0]
        lo, hi = min(h0, h1), max(h0, h1)
        for k in range(1, len(chain)):
            if lo < chain[k] < hi:
                for box in views(chain[k]):
                    self._show(picture, chain[k], box, (k - 1, k))

    def _moved_obj(self, s: State, a: Obj, b: Obj) -> None:
        """An object's motion from `a` to `b` (its anchor and scale, the frame's geometry `s`'s): its level
        boundaries (`_between`), at either end's anchor."""
        if self.watched is None or b.picture is None or a.picture != b.picture or b.picture not in self.watched:
            return
        v = View.of(s)
        k = max(v.scene) * v.camera
        whole = bool(a.shake or b.shake)

        def views(h: Fraction) -> list[cr.Box | None]:
            return [None] if whole else [self._view_obj(v, replace(b, x=e.x, y=e.y), h / k) for e in (a, b)]

        self._between(b.picture, Fraction(a.scale, ONE) * k, Fraction(b.scale, ONE) * k, views)

    def _moved_scene(self, old: State, new: State, what: str) -> None:
        """A tween of the camera (`what` "camera": its offset and scale on one curve), the background's transform
        ("background") or the scene's ("scene": its point and scales each on a curve of their own): every frame lies
        between its ends, so the views at either end's point with either end's scales (the mixed ends), and at each
        level boundary of every watched layer it moves (`_between`), at either end's point (offset)."""
        if self.watched is None:
            return
        if what != "camera":
            for sc, pt in ((old, new), (new, old)):
                self._show_all(replace(sc, bg_point=pt.bg_point, scene_point=pt.scene_point))
        a, b = (old.bg_scale, new.bg_scale) if what == "background" else (old.scene_scale, new.scene_scale)
        uniform = what == "camera" or a[0] * b[1] == a[1] * b[0]  # else: the whole picture between the ends
        if old.bg is not None and old.bg == new.bg and old.bg in self.watched:
            h0, h1 = self._drawn_bg(old), self._drawn_bg(new)

            def bg_views(h: Fraction, h0: Fraction = h0) -> list[cr.Box | None]:
                if not uniform:
                    return [None]
                out: list[cr.Box | None] = []
                for e in (old, new):
                    v, scales, point = self._frame(old, what, h / h0, e)
                    out.append(self._view_bg(v, old, scales, point))
                return out

            self._between(old.bg, h0, h1, bg_views)
        if what == "background":
            return
        for o in new.objects:
            p = old.obj(o.obj)
            if o.picture is None or o.picture not in self.watched or p is None or p.picture != o.picture:
                continue
            h0, h1 = self._drawn(old, o), self._drawn(new, o)

            def obj_views(h: Fraction, h0: Fraction = h0, o: Obj = o) -> list[cr.Box | None]:
                if not uniform or o.shake:
                    return [None]
                return [
                    self._view_obj(self._frame(old, what, h / h0, e)[0], o, Fraction(o.scale, ONE)) for e in (old, new)
                ]

            self._between(o.picture, h0, h1, obj_views)

    @staticmethod
    def _frame(s: State, what: str, r: Fraction, at: State) -> tuple[View, Scales, cr.Point]:
        """A frame of a tween of `what` from `s`: the moving scale (the camera's, or the transform's two) times `r`,
        the moving point (the camera's offset, or the transform's point) `at`'s: its geometry, the background's
        scales and point."""
        cam, scene, bg = Fraction(s.camera, ONE), _fr(s.scene_scale), _fr(s.bg_scale)
        if what == "camera":
            return View(cam * r, at.camera_y, s.scene_point, scene), bg, s.bg_point
        if what == "background":
            return View(cam, s.camera_y, s.scene_point, scene), (bg[0] * r, bg[1] * r), at.bg_point
        return View(cam, s.camera_y, at.scene_point, (scene[0] * r, scene[1] * r)), bg, s.bg_point

    def _show_all(self, s: State) -> None:
        """What every watched layer of `s` shows (its draws are seen at the ends)."""
        assert self.watched is not None
        v = View.of(s)
        if s.bg is not None and s.bg in self.watched:
            self._show(s.bg, self._drawn_bg(s), self._view_bg(v, s, _fr(s.bg_scale)))
        for o in s.objects:
            if o.picture is not None and o.picture in self.watched:
                for x in self._scales(o):
                    h = x * max(v.scene) * v.camera
                    self._show(o.picture, h, None if o.shake else self._view_obj(v, o, x))

    @staticmethod
    def _drawn_bg(s: State) -> Fraction:
        """The background's draw scale (the larger axis) in state `s`."""
        k = max(Fraction(a, ONE) * Fraction(b, ONE) for a, b in zip(s.bg_scale, s.scene_scale, strict=True))
        return k * Fraction(s.camera, ONE)

    @staticmethod
    def _drawn(s: State, o: Obj) -> Fraction:
        """An object's draw scale (the larger axis) in state `s`."""
        return Fraction(o.scale, ONE) * max(_fr(s.scene_scale)) * Fraction(s.camera, ONE)

    # ---- ops -------------------------------------------------------------------------------------------------------

    def _op(self, s: State, o: ir.Op) -> State:
        n = o.name
        if _staged(o):
            return replace(s, staged=(*s.staged, o)) if n == "BG_SET" or n.startswith("OBJ_") else s
        if n == "CAMERA":
            old = s
            s = replace(s, camera=_int(o, "scale"))
            if self.watched is not None:
                s = replace(s, camera_y=_int(o, "y"))
            self._see_all(s)
            if _int(o, "time"):  # a pan: its frames between its ends
                self._moved_scene(old, s, "camera")
            return s
        if n in ("BG_FADE", "BG_RULE", "BG_SEQ"):
            if n == "BG_RULE":
                self._see_mask(o["mask"], s.camera)
            s = self._background(s, o)
            self._see_bg(s)
            return s
        if n == "XFORM":
            old = s
            scales = (_int(o, "scale"), _int(o, "scale_y"))  # the operands are the scales (a reciprocal only lerps)
            target = _int(o, "target")
            bg = target == g.Target.BACKGROUND
            s = replace(s, bg_scale=scales) if bg else replace(s, scene_scale=scales)
            if self.watched is not None:
                point = (_int(o, "x"), _int(o, "y"))
                s = replace(s, bg_point=point) if bg else replace(s, scene_point=point)
            self._see_all(s)
            if _int(o, "time"):  # a tween: its frames between its ends
                self._moved_scene(old, s, "background" if bg else "scene")
            return s
        if n in ("SHAKE", "SHAKE_STOP"):
            return self._shake(s, o)
        if n.startswith("OBJ_"):
            return self._object(s, o)
        return s

    @staticmethod
    def _background(s: State, o: ir.Op) -> State:
        a = o["asset"]
        return replace(
            s, bg=a.identity if isinstance(a, ir.AssetRef) else None, bg_scale=(ONE, ONE), bg_point=(None, None)
        )

    def _shake(self, s: State, o: ir.Op) -> State:
        """A shake (or its stop): a depth shake's factors; with watched pictures every shake's largest offset (its
        amplitude in units of `unit` px) on the object, the background, or each object and the background (the scene
        target)."""
        target = _int(o, "target")
        on = o.name == "SHAKE"
        depth = on and bool(_flags(o) & g.ShakeFlags.DEPTH)
        jitter = _int(o, "amplitude") * _int(o, "unit") if on and self.watched is not None else 0
        if target < g.LIMITS["objects"]:
            cur = s.obj(target)
            if cur is None:
                return s
            amp, dist = (_int(o, "amplitude"), _int(o, "distance")) if depth and cur.picture is not None else (0, 0)
            new = replace(cur, shake=amp if dist else 0, distance=dist if amp else 0)
            new = replace(new, jitter=jitter if new.picture is not None else 0)
            s = s.with_obj(new)
            self._see_obj(s, new)
            return s
        if target == g.Target.BACKGROUND:
            s = replace(s, bg_jitter=jitter)
            if s.bg is not None:  # its frames show what the offset reaches (critic E3, record 220)
                self._see_bg(s)
            return s
        if target == g.Target.SCENE:  # each shown object and the background get a shake of their own (no depth)
            for x in s.objects:
                if x.picture is not None:
                    s = s.with_obj(replace(x, shake=0, distance=0, jitter=jitter))
            s = replace(s, bg_jitter=jitter)
            self._see_all(s)
            return s
        return s

    def _object(self, s: State, o: ir.Op) -> State:
        if o.name == "OBJ_MASK":  # a grey picture fixed to the canvas: drawn as the camera draws it, as a rule mask
            self._see_mask(o["mask"], s.camera)
            return s
        k = _int(o, "obj")
        cur = s.obj(k) or Obj(k, None)
        n = o.name
        geo = self.watched is not None
        if n == "OBJ_REMOVE":
            return s.with_obj(replace(cur, picture=None, shake=0, distance=0, jitter=0))
        if n == "OBJ_SET":
            a = o["asset"]
            new = replace(
                cur, picture=a.identity if isinstance(a, ir.AssetRef) else None, scale=_int(o, "scale"),
                key=_int(o, "key"),
            )  # fmt: skip
            if geo:
                new = replace(new, x=_int(o, "x"), y=_int(o, "y"), origin=(_int(o, "origin_x"), _int(o, "origin_y")))
            if cur.picture is not None and _flags(o) & g.ObjFlags.FADE_OUT_SHOWN:
                new = replace(new, shake=0, distance=0, jitter=0)  # the shake stays on the outgoing layer
        elif n == "OBJ_XFADE":
            a = o["asset"]
            if cur.picture is None and _flags(o) & g.ObjFlags.ONLY_SHOWN:
                return s
            new = replace(cur, picture=a.identity if isinstance(a, ir.AssetRef) else None)
            if geo:
                new = replace(new, origin=(_int(o, "origin_x"), _int(o, "origin_y")))
        elif n == "OBJ_TWEEN":
            props = _int(o, "props")
            new = replace(cur, scale=_int(o, "scale")) if props & g.TweenProps.SCALE else cur
            if geo:
                new = replace(new, x=_int(o, "x") if props & X else new.x, y=_int(o, "y") if props & Y else new.y)
            self._moved_obj(s, cur, new)
        elif n == "OBJ_TRACK":
            track = o["track"]
            props, keys = self.tracks.get(track.identity, (0, ())) if isinstance(track, ir.AssetRef) else (0, ())
            new = cur
            if props & (g.TweenProps.SCALE | (X | Y if geo else 0)):
                for kx, ky, scale, _ in keys:  # linear between keyframes: each segment's frames between its ends
                    last = new
                    new = replace(new, scale=scale) if props & g.TweenProps.SCALE else new
                    if geo:
                        new = replace(new, x=kx if props & X else new.x, y=ky if props & Y else new.y)
                    self._see_obj(s, new)
                    self._moved_obj(s, last, new)
        else:  # OBJ_SCROLL: no new scale
            return s
        s = s.with_obj(new)
        self._see_obj(s, new)
        return s

    # ---- commits ---------------------------------------------------------------------------------------------------

    def _commit(self, s: State, b: ir.Batch) -> State:
        c = b.commit
        before = s.camera
        below = _int(c, "clear_below") if c.name in TRANSITIONS else 0
        staged = s.staged
        if below:  # the objects below the clear are freed, their staged changes but OBJ_SET dropped
            gone = {o.obj for o in s.objects if o.key < below}
            staged = tuple(
                x for x in staged if not x.name.startswith("OBJ_") or x.name == "OBJ_SET" or _int(x, "obj") not in gone
            )
            s = replace(
                s,
                objects=tuple(
                    replace(o, picture=None, shake=0, distance=0, jitter=0) if o.obj in gone else o for o in s.objects
                ),
                bg=None,  # and the background, which a staged BG_SET then sets (ruling LR-69)
                bg_scale=(ONE, ONE),
                bg_point=(None, None),
                bg_jitter=0,
            )
        s = replace(s, staged=())
        if b.camera is not None:
            s = replace(s, camera=_int(b.camera, "scale"))
            if self.watched is not None:
                s = replace(s, camera_y=_int(b.camera, "y"))
        for x in staged:
            s = self._background(s, x) if x.name == "BG_SET" else self._object(s, x)
        if c.name == "COMMIT_RULE":
            self._see_mask(c["mask"], before)
            self._see_mask(c["mask"], s.camera)
        self._see_all(s)
        if c.name == "COMMIT_MOVE" and _int(c, "mode") == g.Move.ZOOM_THROUGH and _int(c, "scale"):
            self._see_all(s, Fraction(_int(c, "scale"), ONE))  # the new scene at the turn (render.md section 2)
        return s
