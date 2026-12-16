# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: analysis note A-5 sections 3.1-3.4 (the mask fixed to the screen, what moves a sprite under it),
# spec/bytecode.toml (`OBJ_MASK`, the object ops, `SHAKE`, `SWAY`, `XFORM`, `COMMIT_*`), render.md section 5,
# ADR-0012, ruling W4-R10.
"""Pass 8, masks (docs/design/subsystems/converter.md section 3; render.md section 5; ADR-0012; ruling W4-R10).

A sprite mask (analysis note A-5) is a grey picture fixed to the canvas: mask pixel (X, Y) applies to canvas pixel
(X, Y) whatever the sprite's position, scale, angle, depth or shake, and scales the sprite's alpha by the mask value,
rounded down (A-5 section 3.3; a picture without alpha taken as opaque, the owner's decision of render.md section 5).
A still sprite under its mask is a fixed image: the lowering bakes it (the derived asset
`bake-mask:<x>,<y>:<picture key>,<mask key>` of formats.toml `[key.asset]`, its picture and mask in the lowering's
`bakes`). A sprite that moves under its mask shows another part of it every frame: the runtime composes it on the GE
(render.md section 5's coverage band), so its `OBJ_SET` shows the picture itself and an `OBJ_MASK` right after it gives
the mask; a mask (an `OBJ_MASK`'s or a rule transition's) that some op also names as a picture is named by the
derived key `mask::<key>` (its grey as I8: one asset, one format; ruling LR-26), the picture keeping its own key. A
staged one fails (none in the game): a transition's clear keeps a staged `OBJ_SET` but drops the changes after it
(`COMMIT_FADE`'s doc), so its mask would need that rule widened first.

`Watch` follows every path of the whole-game replay (`replay.Observer`) and marks a masked site moving when, while its
sprite shows the baked picture (from its `OBJ_SET` until a later `OBJ_SET` replaces it, a transition's clear frees it,
or its removal ends: at once without a fade, else at a `WAIT_FX` on it, the replay having no clock), something moves
the sprite on the canvas (A-5 section 3.4): an `OBJ_TWEEN` or `OBJ_TRACK` of its position, scale or angle to a value
other than the one it holds (a tween between equal ends holds it still), a scroll, a shake of it or of the scene, a
sway, a shake or sway still running when the masked `OBJ_SET` applies (a picture change leaves them running), or a
shake or sway running on the outgoing layer the masked picture becomes. A shake or sway counts as running until an op
stops or replaces it or the object is freed (one that ran its course too: an upper bound, so a site is never baked
wrongly). What moves the canvas as a whole does not move a sprite under its mask: the camera and the screen's quake. A
masked sprite on the canvas while a moving transition (`COMMIT_MOVE`) or a scene transform (`XFORM` of the scene)
runs fails (`unsure`): no note says whether the original's mask moves with the scene there, and the game has none.

`emit` rewrites the moving sites (`mask_keys` the masks also drawn as pictures) and `left_baked`, given a `Watch` over
the rewritten units, finds a moving one still baked; `bake_keys` checks that each baked asset has one placement (one
key, one content: ADR-0090); `facts` gives the counts for timeline.json (R-30: render.md section 5)."""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace

from ..common import ConverterError, JsonObject, fnv1a64
from ..gen import ops as g
from . import model as ir

BAKE = "bake-mask"  # the derived key's kind of a baked masked sprite (formats.toml [key.asset])
MASK = "mask"  # the derived key's kind of a picture's mask use where it is drawn as a picture too (ruling LR-26)
MOVES = int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE)
PLACE = ("x", "y", "scale", "angle")
REASONS = ("tween", "track", "scroll", "shake", "sway", "outgoing")  # what moves a sprite under its mask
TRANSITIONS = frozenset({"COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"})
STAGED_OPS = frozenset({"OBJ_SET", "OBJ_XFADE", "OBJ_TWEEN", "OBJ_TRACK", "OBJ_REMOVE", "OBJ_MASK"})


class MasksError(ConverterError):
    """A masked sprite the pass cannot classify (an operand that is not immediate, a baked asset whose picture and mask
    the lowering did not record), or a rewrite that does not find its site."""


@dataclass(frozen=True, order=True)
class Site:
    """A masked sprite's set-up: the unit, the body index of its `OBJ_SET` and its source offset."""

    unit: str
    index: int
    src: int


@dataclass(frozen=True)
class Obj:
    """An object as the pass follows it: the masked site whose baked picture it shows (None: none), whether it shows a
    picture, its placement (x, y, scale, angle), sort key, whether its removal's fade runs, and its running shake,
    sway and scroll."""

    obj: int
    site: Site | None = None
    shown: bool = False
    place: tuple[int, int, int, int] = (0, 0, 1 << 16, 0)
    key: int = 0
    fading: bool = False
    shake: bool = False
    sway: bool = False
    scroll: bool = False

    def freed(self) -> Obj:
        return replace(self, site=None, shown=False, fading=False, shake=False, sway=False, scroll=False)


@dataclass(frozen=True)
class State:
    """The observer's state along a path (hashable): the objects and the staged object changes waiting for a batch."""

    objects: tuple[Obj, ...] = ()
    staged: tuple[tuple[ir.Op, str, int], ...] = ()  # each with its unit and body index

    def obj(self, k: int) -> Obj:
        return next((o for o in self.objects if o.obj == k), Obj(k))

    def put(self, o: Obj) -> State:
        rest = tuple(x for x in self.objects if x.obj != o.obj)
        return replace(self, objects=tuple(sorted((*rest, o), key=lambda x: x.obj)))


def _int(o: ir.Op, name: str) -> int:
    v = o[name]
    if not isinstance(v, int):
        raise MasksError(f"{o.name} at {o.src}: operand {name} is not immediate")
    return v


def _flags(o: ir.Op) -> int:
    v = o["flags"] if "flags" in [x.name for x in o.spec.fixed] else 0
    return v if isinstance(v, int) else 0


def baked(o: ir.Op) -> str | None:
    """The baked asset an `OBJ_SET` shows (None: not a masked sprite)."""
    a = o["asset"] if o.name == "OBJ_SET" else None
    return a.identity if isinstance(a, ir.AssetRef) and a.identity.startswith(BAKE + ":") else None


class Watch:
    """The replay observer over the units' bodies; `tracks` maps a track asset to the properties it drives and its
    keyframes (x, y, scale, angle). `sites` holds every masked set-up met with its baked asset, `moving` the sites
    something moves under their mask with the reasons, `unsure` the sites shown during a moving transition or a scene
    transform."""

    def __init__(
        self,
        bodies: Mapping[str, Sequence[ir.Item]],
        tracks: Mapping[str, tuple[int, Sequence[tuple[int, int, int, int]]]],
    ) -> None:
        self.bodies = bodies
        self.tracks = tracks
        self.sites: dict[Site, str] = {}
        self.moving: dict[Site, set[str]] = {}
        self.unsure: dict[Site, set[str]] = {}

    def start(self) -> Hashable:
        return State()

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        assert isinstance(state, State)
        if index < 0:
            return state
        it = self.bodies[unit][index]
        if isinstance(it, ir.Batch):
            return self._commit(state, it.commit)
        if isinstance(it, ir.Op):
            if it.name == "COMMIT_NOW":
                return self._commit(state, it)
            return self._op(state, it, unit, index)
        return state

    # ---- marks -------------------------------------------------------------------------------------------------

    def _mark(self, o: Obj, why: str) -> None:
        if o.site is not None and o.shown:
            self.moving.setdefault(o.site, set()).add(why)

    def _unsure(self, s: State, why: str) -> None:
        for o in s.objects:
            if o.site is not None and o.shown:
                self.unsure.setdefault(o.site, set()).add(why)

    # ---- ops ---------------------------------------------------------------------------------------------------

    def _op(self, s: State, o: ir.Op, unit: str, index: int) -> State:
        n = o.name
        if n in STAGED_OPS and o.spec.staged == "flag" and _flags(o) & g.ObjFlags.STAGED:
            return replace(s, staged=(*s.staged, (o, unit, index)))
        if n == "WAIT_FX":
            t = _int(o, "target")
            cur = s.obj(t) if t < g.LIMITS["objects"] else None
            return s.put(cur.freed()) if cur is not None and cur.fading else s  # the removal has ended
        if n in ("SHAKE", "SHAKE_STOP"):
            return self._shake(s, o)
        if n == "XFORM" and _int(o, "target") == g.Target.SCENE:
            self._unsure(s, "a scene transform")
            return s
        if n.startswith("OBJ_") or n == "SWAY":
            return self._object(s, o, (unit, index))
        return s

    def _shake(self, s: State, o: ir.Op) -> State:
        t = _int(o, "target")
        if o.name == "SHAKE_STOP":
            if t == g.Target.SCENE:
                return replace(s, objects=tuple(replace(x, shake=False) for x in s.objects))
            return s.put(replace(s.obj(t), shake=False)) if t < g.LIMITS["objects"] else s
        amp = _int(o, "amplitude")
        targets = [x for x in s.objects if x.shown] if t == g.Target.SCENE else []
        if t < g.LIMITS["objects"] and s.obj(t).shown:
            targets = [s.obj(t)]
        for x in targets:  # each shown object a shake of its own (SHAKE's doc); a zero amplitude ends at once
            if amp:
                self._mark(x, "shake")
            s = s.put(replace(x, shake=bool(amp)))
        return s

    def _object(self, s: State, o: ir.Op, at: tuple[str, int]) -> State:
        n, k = o.name, _int(o, "obj")
        cur = s.obj(k)
        if n == "OBJ_SET":
            return self._set(s, o, cur, at)
        if n == "OBJ_REMOVE":  # drawn until its fade ends (no clock: until a wait on it)
            return s.put(replace(cur, fading=True) if cur.shown and _int(o, "fade") else cur.freed())
        if n == "OBJ_TWEEN":
            props = _int(o, "props")
            place = tuple(_int(o, f) if props & b else v for f, b, v in zip(PLACE, _BITS, cur.place, strict=True))
            if place != cur.place:
                self._mark(cur, "tween")
            return s.put(replace(cur, place=(place[0], place[1], place[2], place[3])))
        if n == "OBJ_TRACK":
            track = o["track"]
            props, keys = self.tracks.get(track.identity, (0, ())) if isinstance(track, ir.AssetRef) else (0, ())
            place = cur.place
            for kf in keys:
                nxt = tuple(v if props & b else p for v, b, p in zip(kf, _BITS, place, strict=True))
                if nxt != cur.place:
                    self._mark(cur, "track")
                place = (nxt[0], nxt[1], nxt[2], nxt[3])
            return s.put(replace(cur, place=place))
        if n == "OBJ_SCROLL":
            if _int(o, "speed"):
                self._mark(cur, "scroll")
            return s.put(replace(cur, scroll=bool(_int(o, "speed"))))
        if n == "SWAY":
            amp = _int(o, "amplitude")
            if amp and cur.shown:
                self._mark(cur, "sway")
            return s.put(replace(cur, sway=bool(amp) and cur.shown))
        if n == "OBJ_XFADE" and (cur.shown or not _flags(o) & g.ObjFlags.ONLY_SHOWN):
            return s.put(replace(cur, site=None, shown=True, fading=False))  # another picture: not the bake
        return s  # OBJ_MASK (the pass's own), an OBJ_XFADE on nothing: no move

    def _set(self, s: State, o: ir.Op, cur: Obj, at: tuple[str, int]) -> State:
        if cur.fading:  # it drives the opacity too: the removal is forced to its end, which frees the object first
            cur = cur.freed()
        if cur.shown and _flags(o) & g.ObjFlags.FADE_OUT_SHOWN and (cur.shake or cur.sway):
            self._mark(cur, "outgoing")  # the outgoing layer keeps the shake and sway it had
            cur = replace(cur, shake=False, sway=False)
        key = baked(o)
        site = None
        if key is not None:
            site = Site(at[0], at[1], o.src if o.src is not None else -1)
            self.sites[site] = key
        new = replace(
            cur,
            site=site,
            shown=o["asset"] is not None,
            place=(_int(o, "x"), _int(o, "y"), _int(o, "scale"), _int(o, "angle")),
            key=_int(o, "key"),
            fading=False,
        )
        if site is not None and (new.shake or new.sway or new.scroll):  # still running on the new picture
            self._mark(new, "shake" if new.shake else "sway" if new.sway else "scroll")
        return s.put(new)

    # ---- commits -----------------------------------------------------------------------------------------------

    def _commit(self, s: State, c: ir.Op) -> State:
        staged = s.staged
        if c.name in TRANSITIONS and (below := _int(c, "clear_below")):
            gone = {o.obj for o in s.objects if o.shown and o.key < below}
            staged = tuple(x for x in staged if x[0].name == "OBJ_SET" or _int(x[0], "obj") not in gone)
            s = replace(s, objects=tuple(o.freed() if o.obj in gone else o for o in s.objects))
        s = replace(s, staged=())
        for x, unit, index in staged:
            s = self._object(s, x, (unit, index))
        if c.name == "COMMIT_MOVE":
            self._unsure(s, "a moving transition")
        return s


_BITS = (int(g.TweenProps.X), int(g.TweenProps.Y), int(g.TweenProps.SCALE), int(g.TweenProps.ANGLE))


def emit(
    units: Mapping[str, ir.Unit],
    moving: Sequence[Site],
    bakes: Mapping[str, tuple[ir.AssetRef, ir.AssetRef]],
) -> tuple[dict[str, ir.Unit], dict[str, tuple[int, ...]]]:
    """The units with each moving site rewritten: its `OBJ_SET` shows the picture and an `OBJ_MASK` with the mask
    follows it (a staged one fails: see the module text), and per unit that gained ops where each item of its
    old body (and its end) now starts (the ops inserted before it first, as `framing.emit` gives them)."""
    by_unit: dict[str, list[Site]] = {}
    for site in moving:
        by_unit.setdefault(site.unit, []).append(site)
    out = dict(units)
    moved: dict[str, tuple[int, ...]] = {}
    for name, sites in sorted(by_unit.items()):
        u = units[name]
        body: list[ir.Item] = list(u.body)
        inserts: dict[int, list[ir.Op]] = {}
        for site in sites:
            o = body[site.index]
            key = baked(o) if isinstance(o, ir.Op) else None
            if not isinstance(o, ir.Op) or key is None or o.src != (site.src if site.src >= 0 else None):
                raise MasksError(f"unit {u.file_hash:016x} body item {site.index} is not the masked set-up it was")
            got = bakes.get(key)
            if got is None:
                raise MasksError(f"unit {u.file_hash:016x} site {o.src}: a baked asset the lowering did not record")
            if _flags(o) & g.ObjFlags.STAGED:  # a transition's clear keeps a staged OBJ_SET, not the change after it
                raise MasksError(f"unit {u.file_hash:016x} site {o.src}: a staged masked sprite that moves")
            picture, mask = got
            names = [x.name for x in o.spec.fixed]
            body[site.index] = ir.op("OBJ_SET", o.src, **dict(zip(names, o.args, strict=True)) | {"asset": picture})
            inserts.setdefault(site.index + 1, []).append(
                ir.op("OBJ_MASK", None, obj=_int(o, "obj"), mask=mask, flags=0)
            )
        new: list[ir.Item] = []
        where: list[int] = []
        for k in range(len(body) + 1):
            where.append(len(new))
            new.extend(inserts.get(k, ()))
            if k < len(body):
                new.append(body[k])
        out[name] = replace(u, body=tuple(new))
        moved[name] = tuple(where)
    return mask_keys(out), moved


def mask_keys(units: Mapping[str, ir.Unit]) -> dict[str, ir.Unit]:
    """The units with each mask operand (an `OBJ_MASK`'s, a rule transition's) whose mask some op names as a picture
    naming `mask::<key>` instead (ruling LR-26: a picture asset and a mask asset differ in format, so one key cannot be
    both; the op order and count unchanged)."""
    pictures = {
        v.identity
        for u in units.values()
        for o in u.ops()
        for x, v in zip(o.spec.fixed, o.args, strict=False)
        if x.type == "asset" and x.ref == "picture" and x.name != "mask" and isinstance(v, ir.AssetRef)
    }
    out = dict(units)
    for name, u in units.items():
        body = list(u.body)
        changed = False
        for i, it in enumerate(body):
            o = it.commit if isinstance(it, ir.Batch) else it
            new = _mask_key(o, pictures) if isinstance(o, ir.Op) else None
            if new is not None:
                body[i] = replace(it, commit=new) if isinstance(it, ir.Batch) else new
                changed = True
        if changed:
            out[name] = replace(u, body=tuple(body))
    return out


def _mask_key(o: ir.Op, pictures: set[str]) -> ir.Op | None:
    """The op naming its mask by `mask::<key>` where some op draws that mask as a picture (`mask_keys`), else None."""
    names = [x.name for x in o.spec.fixed]
    m = o["mask"] if "mask" in names else None
    if not isinstance(m, ir.AssetRef) or m.identity not in pictures:
        return None
    return ir.op(
        o.name, o.src, **dict(zip(names, o.args, strict=True)) | {"mask": ir.AssetRef(f"{MASK}::{m.identity}")}
    )


def left_baked(watch: Watch) -> list[str]:
    """The failures of the rewrite, from a `Watch` over the rewritten units: a baked masked sprite that something
    still moves under its mask."""
    return [
        f"masks: unit {fnv1a64(site.unit.encode()):016x} site {site.src:#x}: a masked sprite that moves under its mask "
        f"({', '.join(sorted(why))}) is still baked"
        for site, why in sorted(watch.moving.items())
    ]


def bake_keys(units: Mapping[str, ir.Unit]) -> list[str]:
    """The failures of one key, one content (ADR-0090): a baked asset whose set-ups place it differently (its pixels
    depend on the placement, which its key's parameters do not hold whole)."""
    placed: dict[str, set[tuple[int, ...]]] = {}
    for u in units.values():
        for o in u.ops():
            key = baked(o)
            if key is not None:
                placed.setdefault(key, set()).add(
                    tuple(_int(o, f) for f in ("x", "y", "scale", "angle", "origin_x", "origin_y"))
                )
    return [
        f"masks: baked asset {fnv1a64(k.encode('ascii')):016x} is set up at {len(v)} placements (one key, one content: "
        "ADR-0090)"
        for k, v in sorted(placed.items())
        if len(v) > 1
    ]


def facts(
    watch: Watch,
    units: Mapping[str, ir.Unit],
    bakes: Mapping[str, tuple[ir.AssetRef, ir.AssetRef]],
    opaque: frozenset[str],
) -> JsonObject:
    """The pass's counts (R-30: render.md section 5): the masked set-ups, still and moving (by reason), the baked assets
    the still ones keep, the `OBJ_MASK` ops emitted, the set-ups whose picture has no alpha (`opaque`, by picture key:
    masked as opaque, the owner's decision) and the unsure ones."""
    moving = set(watch.moving)
    still = [s for s in watch.sites if s not in moving]
    reasons = {r: sum(1 for v in watch.moving.values() if r in v) for r in REASONS}
    pictures = {k: v[0].identity for k, v in bakes.items()}
    return {
        "sites": len(watch.sites),
        "still": len(still),
        "moving": len(moving),
        "moving_by_reason": {k: v for k, v in reasons.items() if v},
        "baked_assets": len({watch.sites[s] for s in still}),
        "obj_mask_ops": sum(1 for u in units.values() for o in u.ops() if o.name == "OBJ_MASK"),
        "sites_without_alpha": sum(1 for k in watch.sites.values() if pictures.get(k) in opaque),
        "unsure": len(watch.unsure),
    }
