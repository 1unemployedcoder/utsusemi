# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (the scene ops' operands, `clear_below`, `staged`), render.md sections 1-3
# (canvas, the scene model, the commit protocol and a transition's clear).
"""Pass 5, part one: the shots (docs/design/subsystems/converter.md section 3, decision D4 of wave 4). A shot runs from
a full-screen transition (a `COMMIT_FADE`, `COMMIT_RULE` or `COMMIT_MOVE` whose `clear_below` is not zero, the op's doc)
to the next; in one run it is identified by that transition's batch (the unit and its body index: the batch whose
camera slot the framing fills) or, before a session's first full-screen transition, by the session's root (no batch:
the camera a session starts with, which the root's first op sets at every entry, so a root another unit calls also
starts its shot where it is called: a cut the observer records when a picture shows then, `Observer.cuts`); its
stable name, which no inserted op changes, is `framing.names`'.

What a shot shows is gathered on every path the whole-game replay walks (`replay.Observer`): the background and every
object, each picture at each placement it takes (an op's start and end, a track's keyframes, the placements a shot
inherits when it opens), with the scene transform; whether the bottom (ADV) message window shows text in it; and its
key frame, the scene at the shot's first message on the first path that meets it (no message: at its last op).
The state the replay carries is the scene: the shot, the background and its transform, the scene transform, the
objects (picture, placement, opacity, sort key), the staged changes and the window style. A staged change applies
when its batch commits, a transition's or a `COMMIT_NOW`'s, where that op stands (so the bust-shots a scene shows
mid-shot are its shot's; ruling W4-R11); a full-screen transition first frees the objects below its `clear_below`
and the background (a `BG_SET` in its batch then sets the new one; ruling LR-69) and drops their staged changes other
than `OBJ_SET` (render.md section 2), and a background change resets the background's transform. The observer never
changes a path: it only watches."""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace

from ..common import ConverterError
from ..gen import ops as g
from . import model as ir
from .placement import NEVER_SET, Place

TRANSITIONS = ("COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE")
ONE = 1 << 16
FULL = 256  # the `level` type's full opacity
X, Y, SCALE, ANGLE, OPACITY = (int(p) for p in g.TweenProps)
Xform = tuple[int | None, int | None, int, int]  # the point shown at the canvas centre (px; None: the centre), scales
IDENTITY: Xform = (None, None, ONE, ONE)


class ShotsError(ConverterError):
    """A scene op the shots cannot follow."""


@dataclass(frozen=True, order=True)
class ShotId:
    """A shot: the unit and body index of the full-screen transition's batch that opens it, or (index -1) the root
    unit of a session before its first full-screen transition."""

    unit: str
    index: int


@dataclass(frozen=True)
class Obj:
    obj: int
    picture: str | None
    place: Place
    opacity: int
    key: int


@dataclass(frozen=True)
class Scene:
    """The observer's state (hashable): see the module text."""

    shot: ShotId
    bg: str | None = None
    bg_xform: Xform = IDENTITY
    scene_xform: Xform = IDENTITY
    objects: tuple[Obj, ...] = ()
    staged: tuple[ir.Op, ...] = ()
    style: int = int(g.Window.ADV)

    def obj(self, k: int) -> Obj | None:
        return next((o for o in self.objects if o.obj == k), None)

    def with_obj(self, o: Obj | None, k: int) -> Scene:
        rest = tuple(x for x in self.objects if x.obj != k)
        return replace(self, objects=tuple(sorted((*rest, o) if o is not None else rest, key=lambda x: x.obj)))


@dataclass(frozen=True)
class Seen:
    """A picture at a placement in a shot: on the background (`place` None, with the background's transform) or on
    an object; and the scene transform then."""

    picture: str
    place: Place | None
    bg_xform: Xform
    scene_xform: Xform


class Shot:
    """What a shot shows over every path (an accumulator, not a record): the pictures at their placements, whether
    the bottom window shows text, its key frame (the scene then) and the scene after its last op seen."""

    __slots__ = ("adv_text", "key_frame", "last", "seen")

    def __init__(self) -> None:
        self.seen: set[Seen] = set()
        self.adv_text = False
        self.key_frame: Scene | None = None
        self.last: Scene | None = None


def _int(v: ir.Value) -> int | None:
    return v if isinstance(v, int) else None


def opens(c: ir.Op) -> bool:
    """Whether a batch's commit opens a shot: a full-screen transition whose `clear_below` is not zero."""
    return c.name in TRANSITIONS and bool(_int(c["clear_below"]))


def _staged(o: ir.Op) -> bool:
    """An op that waits for its batch: `BG_SET` always, an op with a `staged` flag that has it set (the camera's own
    is the framing's, never the IR's input)."""
    if o.spec.staged == "always":
        return True
    if o.spec.staged != "flag" or o.name == "CAMERA" or "flags" not in [x.name for x in o.spec.fixed]:
        return False
    return bool((_int(o["flags"]) or 0) & g.ObjFlags.STAGED)


class Observer:
    """The replay observer (`replay.Observer`) over the laid-out units (`bodies`): `tracks` maps a track asset to the
    properties it drives and its keyframes (x, y, scale, angle). `shots` collects every shot's content."""

    def __init__(
        self,
        bodies: Mapping[str, Sequence[ir.Item]],
        roots: Sequence[str],
        tracks: Mapping[str, tuple[int, Sequence[tuple[int, int, int, int]]]],
    ) -> None:
        self.bodies = bodies
        self.roots = frozenset(roots)
        self.tracks = tracks
        self.shots: dict[ShotId, Shot] = {}
        self.cuts: set[tuple[str, ShotId]] = set()  # a root called while a picture shows: (root, the caller's shot)

    def start(self) -> Hashable:
        return None  # the root is known at its entry (`after` with index -1)

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        if state is None:  # a session's start: its root's own shot
            s = Scene(ShotId(unit, -1))
            self.shots.setdefault(s.shot, Shot())
            return s
        assert isinstance(state, Scene)
        if index < 0:
            return self._entered(state, unit)
        it = self.bodies[unit][index]
        s = state
        if isinstance(it, ir.Batch):
            s = self._commit(s, unit, index, it.commit)
        elif isinstance(it, ir.Op) and it.name == "COMMIT_NOW":  # applies the staged batch where it stands (its doc)
            s = self._commit(s, unit, index, it)
        elif isinstance(it, ir.Op):
            s = self._op(s, it)
        self.shots[s.shot].last = s
        return s

    def _entered(self, s: Scene, unit: str) -> Scene:
        """A unit entered by a `CALL`: a session root's first op is its starting camera (`framing`), which runs at
        every entry, so a root entered by a call cuts into the root's own first shot there; the cut is unseen only
        while no picture shows (else it is recorded in `cuts`)."""
        if unit not in self.roots:
            return s
        if s.bg is not None or any(o.picture is not None for o in s.objects):
            self.cuts.add((unit, s.shot))
        s = replace(s, shot=ShotId(unit, -1))
        self.shots.setdefault(s.shot, Shot())
        self._see_all(s)
        return s

    # ---- what is seen --------------------------------------------------------------------------------------------

    def _see_obj(self, s: Scene, o: Obj) -> None:
        if o.picture is not None:
            self.shots[s.shot].seen.add(Seen(o.picture, o.place, s.bg_xform, s.scene_xform))

    def _see_bg(self, s: Scene) -> None:
        if s.bg is not None:
            self.shots[s.shot].seen.add(Seen(s.bg, None, s.bg_xform, s.scene_xform))

    def _see_all(self, s: Scene) -> None:
        self._see_bg(s)
        for o in s.objects:
            self._see_obj(s, o)

    # ---- ops -----------------------------------------------------------------------------------------------------

    def _op(self, s: Scene, o: ir.Op) -> Scene:
        n = o.name
        if _staged(o):
            return replace(s, staged=(*s.staged, o))
        if n == "MSG":
            shot = self.shots[s.shot]
            shot.adv_text = shot.adv_text or s.style == g.Window.ADV
            if shot.key_frame is None:
                shot.key_frame = s
            return s
        if n == "WINDOW_STYLE":
            style = _int(o["style"])
            return replace(s, style=style) if style is not None else s
        if n in ("BG_FADE", "BG_RULE", "BG_SEQ"):
            a = o["asset"]
            s = replace(s, bg=a.identity if isinstance(a, ir.AssetRef) else None, bg_xform=IDENTITY)
            self._see_bg(s)
            return s
        if n == "XFORM":
            return self._xform(s, o)
        if n.startswith("OBJ_"):
            return self._object(s, o)
        return s

    def _xform(self, s: Scene, o: ir.Op) -> Scene:
        vals = [_int(o[k]) for k in ("x", "y", "scale", "scale_y")]
        if any(v is None for v in vals):
            raise ShotsError(f"XFORM at {o.src}: a transform that is not immediate")
        x, y, sx, sy = (int(v) for v in vals if v is not None)  # the scales themselves (a reciprocal only lerps)
        xf: Xform = (x, y, sx, sy)
        target = _int(o["target"])
        s = replace(s, bg_xform=xf) if target == g.Target.BACKGROUND else replace(s, scene_xform=xf)
        self._see_all(s)
        return s

    def _object(self, s: Scene, o: ir.Op) -> Scene:
        k = _int(o["obj"])
        if k is None:
            raise ShotsError(f"{o.name} at {o.src}: an object that is not immediate")
        cur = s.obj(k)
        n = o.name
        if n == "OBJ_REMOVE":
            return s.with_obj(None, k)
        if n == "OBJ_SET":
            a = o["asset"]
            vals = [_int(o[f]) for f in ("x", "y", "scale", "angle", "origin_x", "origin_y", "opacity", "key")]
            if any(v is None for v in vals):
                raise ShotsError(f"OBJ_SET at {o.src}: a placement that is not immediate")
            x, y, sc, an, ox, oy, op, key = (int(v) for v in vals if v is not None)
            new = Obj(k, a.identity if isinstance(a, ir.AssetRef) else None, Place(x, y, sc, an, ox, oy), op, key)
        elif n == "OBJ_XFADE":
            a = o["asset"]
            if cur is None and (_int(o["flags"]) or 0) & g.ObjFlags.ONLY_SHOWN:
                return s
            base = cur or Obj(k, None, NEVER_SET, FULL, 0)
            ox, oy = _int(o["origin_x"]) or 0, _int(o["origin_y"]) or 0
            new = replace(
                base,
                picture=a.identity if isinstance(a, ir.AssetRef) else None,
                place=replace(base.place, origin_x=ox, origin_y=oy),
            )
        elif n == "OBJ_TWEEN":
            new = self._tween(cur or Obj(k, None, NEVER_SET, FULL, 0), o)
        elif n == "OBJ_TRACK":
            new = cur or Obj(k, None, NEVER_SET, FULL, 0)
            track = o["track"]
            props, keys = self.tracks.get(track.identity, (0, ())) if isinstance(track, ir.AssetRef) else (0, ())
            for kx, ky, ks, ka in keys:
                got = {"x": kx, "y": ky, "scale": ks, "angle": ka}
                bits = (("x", X), ("y", Y), ("scale", SCALE), ("angle", ANGLE))
                new = replace(new, place=replace(new.place, **{f: got[f] for f, b in bits if props & b}))
                self._see_obj(s, new)
        else:  # OBJ_SCROLL and the like: no new placement
            return s
        s = s.with_obj(new, k)
        self._see_obj(s, new)
        return s

    def _tween(self, cur: Obj, o: ir.Op) -> Obj:
        props = _int(o["props"]) or 0
        bits = (("x", X), ("y", Y), ("scale", SCALE), ("angle", ANGLE))
        moved = {f: v for f, b in bits if props & b and (v := _int(o[f])) is not None}
        op = _int(o["opacity"]) if props & OPACITY else None
        return replace(cur, place=replace(cur.place, **moved), opacity=cur.opacity if op is None else op)

    # ---- commits -------------------------------------------------------------------------------------------------

    def _commit(self, s: Scene, unit: str, index: int, c: ir.Op) -> Scene:
        below = _int(c["clear_below"]) or 0 if opens(c) else 0
        staged = s.staged
        if below:
            gone = {o.obj for o in s.objects if o.key < below}
            staged = tuple(
                o for o in staged if not o.name.startswith("OBJ_") or o.name == "OBJ_SET" or _int(o["obj"]) not in gone
            )  # their other staged changes dropped
            s = replace(  # and the background, which a staged BG_SET then sets (ruling LR-69)
                s,
                shot=ShotId(unit, index),
                objects=tuple(o for o in s.objects if o.obj not in gone),
                bg=None,
                bg_xform=IDENTITY,
            )
            self.shots.setdefault(s.shot, Shot())
        s = replace(s, staged=())
        for o in staged:
            if o.name == "BG_SET":
                a = o["asset"]
                s = replace(s, bg=a.identity if isinstance(a, ir.AssetRef) else None, bg_xform=IDENTITY)
            elif o.name.startswith("OBJ_"):
                s = self._object(s, o)  # a staged particle or rain change shows no picture
        self._see_all(s)
        return s
