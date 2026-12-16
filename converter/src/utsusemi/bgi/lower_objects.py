# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bgi-coverage.toml, the judgements (SLOT_FORM), analysis notes A-1 and A-8, the game's own
# procedures as the census decompiles them (cited as program:line; game behaviour, not GPL code), observed.
"""Pass 1's object commands (see `lower`): bust-shots (set-up, reposition, move, picture change, take-off, zoom)
and sprites (draw, flipbook, remove, move, scroll, keyframes), with the D3 motion decision of `motion`."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from ..gen import ops as g
from ..ir import model as ir
from . import curves, motion, paths, slots
from .lower_emit import FULL, Emit, Lower, blend, bust_key, bust_obj, sprite_key
from .profiles.subahibi import procedures
from .resolve import PICTURE, derived
from .specialize import Array

# ---- objects: bodies, placements, motion -------------------------------------------------------------------------


def bust_body(e: Emit, pic: ir.AssetRef, ox: int, oy: int) -> motion.Body:
    w, h = e.resolver.size(pic)
    return motion.Body(w, h, w // 2 + ox, h - 1 + oy, True, True)


def bust_point(x: int, y: int, z: int) -> motion.Point:
    return motion.point(x, motion.BUST_Y + y, z)


@dataclass(frozen=True)
class Move:
    """A two-point move: start and end, path and rotation curves, the end angle (None: no rotation), the
    duration, the body moved, the op flags, the command kind (for the D3 counts)."""

    a: motion.Point
    b: motion.Point
    curve: int
    rot_curve: int
    angle: int | None
    t: int
    body: motion.Body
    flags: int
    kind: str


def _move(e: Emit, obj: int, m: Move) -> None:
    """A two-point move of an object from a known start (D3): OBJ_TWEEN when it fits, else OBJ_TRACK (the angle
    by an OBJ_TWEEN beside it)."""
    a, b, curve, rot_curve, angle, t, body, flags, kind = (
        m.a,
        m.b,
        m.curve,
        m.rot_curve,
        m.angle,
        m.t,
        m.body,
        m.flags,
        m.kind,
    )
    if t <= 0:
        pl = motion.place(b, body)
        props = g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | (g.TweenProps.ANGLE if angle is not None else 0)
        e.op(
            "OBJ_TWEEN",
            obj=obj,
            props=int(props),
            x=round(pl.x),
            y=round(pl.y),
            scale=round(pl.scale),
            angle=angle or 0,
            opacity=0,
            time=0,
            curve_move=curves.curve_ref(curve),
            curve_rot=curves.curve_ref(rot_curve),
            flags=flags,
        )
        return
    ref = motion.reference(a, b, curve, t, body)
    if motion.tween_fits(ref, curve, t, body):
        e.tweens[kind + ":tween"] += 1
        p1 = ref[-1]
        props = g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | (g.TweenProps.ANGLE if angle is not None else 0)
        e.op(
            "OBJ_TWEEN",
            obj=obj,
            props=int(props),
            x=round(p1.x),
            y=round(p1.y),
            scale=round(p1.scale),
            angle=angle or 0,
            opacity=0,
            time=t,
            curve_move=curves.curve_ref(curve),
            curve_rot=curves.curve_ref(rot_curve),
            flags=flags,
        )
        return
    tr = motion.sampled(a, b, curve, t, body)
    e.tweens[kind + (":staged-track" if flags & g.ObjFlags.STAGED else ":track")] += 1
    e.tracks[tr.identity] = tr
    e.op("OBJ_TRACK", obj=obj, track=tr.ref, flags=flags)
    if angle is not None:
        e.op(
            "OBJ_TWEEN",
            obj=obj,
            props=int(g.TweenProps.ANGLE),
            x=0,
            y=0,
            scale=0,
            angle=angle,
            opacity=0,
            time=t,
            curve_move=curves.curve_ref(curve),
            curve_rot=curves.curve_ref(rot_curve),
            flags=flags,
        )


def _form(e: Emit, same: Callable[[slots.Bust], bool]) -> str:
    """The set-up form of a 0x2c0 / 0x2c4 site from the replay (W3-R1): "xfade" when every state it meets
    shows a picture at the same placement, "xfade_shown" when the others meet the slot empty (0x2c0 only: OBJ_SET
    with xfade_shown, ruling W3-R13), else "new"."""
    kinds = set()
    for s in e.states():
        if isinstance(s, slots.Bust):
            kinds.add("same" if same(s) else "new")
        else:
            kinds.add("empty")
    if {"new", "same"} <= kinds:
        e.wait_for("OBJ_SET", "both-forms")
        return "new"
    if "same" in kinds:
        return "xfade_shown" if "empty" in kinds else "xfade"
    return "new"


def origin(e: Emit, pic: ir.AssetRef, ox: int, oy: int) -> dict[str, int]:
    """A bust-shot picture's origin operands (A-2 section 3.2: the bottom-centre plus the slot's origin offsets),
    those of OBJ_SET and of OBJ_XFADE (ruling W3-R14)."""
    body = bust_body(e, pic, ox, oy)
    return {"origin_x": motion.px(body.ox), "origin_y": motion.px(body.oy)}


def slot_offsets(e: Emit) -> tuple[int, int]:
    """The origin offsets of the slot a picture change meets (0x2c0 arguments 10 and 11 of its set-up): one pair
    on every path where the slot shows a picture, else the conversion fails (ruling W3-R14); none on a slot empty on
    every path, where the change does nothing (`only_shown`, ruling W3-R44)."""
    offs = {(s.ox, s.oy) for s in e.states() if isinstance(s, slots.Bust)}
    if not offs and all(isinstance(s, slots.Freed) for s in e.states()):
        return 0, 0
    if len(offs) != 1:
        raise e.fail(f"a picture change meets {len(offs)} slot origin offsets on the replay's paths (ruling W3-R14)")
    return next(iter(offs))


def _bust_setup(e: Emit) -> None:
    obj = bust_obj(e.i(1))
    pic = e.asset(PICTURE, 2)
    x, y, z = e.i(3), e.i(4), e.i(5)
    sx, sy, sz = (e.i(7), e.i(8), e.i(9)) if e.i(6) else (x, y, z)
    ox, oy, ang, style, prio, t = e.i(10), e.i(11), e.i(12), e.i(13), e.i(14), e.ms(15)
    body = bust_body(e, pic, ox, oy)
    staged = int(g.ObjFlags.STAGED)
    applied = e.applied()
    if "transition" in applied and "commit" in applied:
        e.wait_for("OBJ_SET", "setup-applied-both")
    elif "transition" in applied:  # created by a transition (W3-R20): at once at its end placement and target level
        end = motion.place(bust_point(x, y, z), body)
        e.op(
            "OBJ_SET",
            obj=obj,
            asset=pic,
            x=round(end.x),
            y=round(end.y),
            scale=round(end.scale),
            angle=motion.angle(ang),
            origin_x=motion.px(body.ox),
            origin_y=motion.px(body.oy),
            opacity=opacity(e.level),
            key=bust_key(e, prio),
            blend=blend(e, style),
            fade=0,
            flags=staged,
        )
        return
    form = _form(
        e, lambda s: (s.x, s.y, s.z) == (x, y, z) == (sx, sy, sz) and (s.angle, s.style, s.prio) == (ang, style, prio)
    )
    end = motion.place(bust_point(x, y, z), body)
    if form != "new" and slot_offsets(e) != (ox, oy):
        raise e.fail("a cross-fade in place whose slot origin offsets differ from the command's (ruling W3-R14)")
    if form == "xfade":
        e.op(
            "OBJ_TWEEN",
            obj=obj,
            props=int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE),
            x=round(end.x),
            y=round(end.y),
            scale=round(end.scale),
            angle=motion.angle(ang),
            opacity=0,
            time=t,
            curve_move=curves.curve_ref(1),
            curve_rot=curves.curve_ref(1),
            flags=staged,
        )
        _level_tween(e, obj, t)
        e.op("OBJ_XFADE", obj=obj, asset=pic, **origin(e, pic, ox, oy), time=t, flags=staged)
    else:
        start = motion.place(bust_point(sx, sy, sz), body)
        shown = int(g.ObjFlags.XFADE_SHOWN if form == "xfade_shown" else g.ObjFlags.FADE_OUT_SHOWN)
        e.op(
            "OBJ_SET",
            obj=obj,
            asset=pic,
            x=round(start.x),
            y=round(start.y),
            scale=round(start.scale),
            angle=motion.angle(ang),
            origin_x=motion.px(body.ox),
            origin_y=motion.px(body.oy),
            opacity=opacity(e.level),
            key=bust_key(e, prio),
            blend=blend(e, style),
            fade=t,
            flags=staged | shown,
        )
        if (sx, sy, sz) != (x, y, z):
            _move(e, obj, Move(bust_point(sx, sy, sz), bust_point(x, y, z), 5, 0, None, t, body, staged, "0x2c0"))


def _bust_reposition(e: Emit) -> None:
    slot, obj = e.i(1), bust_obj(e.i(1))
    x, y, z, ang, t = e.i(3), e.i(4), e.i(5), e.i(6), e.ms(7)
    staged = int(g.ObjFlags.STAGED)
    shown = [s for s in e.states() if isinstance(s, slots.Bust)]
    if any(isinstance(s, slots.Freed) for s in e.states()):
        raise e.fail("0x2c4 on a slot that is empty on some path (spec/bgi-coverage.toml: a conversion error)")
    name = e.name(2)
    pic = e.resolver.asset(PICTURE, name, e.where()) if name else None
    form = _form(e, lambda s: (s.x, s.y, s.z) == (x, y, z) and s.angle == ang)
    pics = {pic or e.resolver.asset(PICTURE, s.pic, e.where()) for s in shown}
    keys = {(s.style, s.prio, s.ox, s.oy) for s in shown}
    if len(pics) != 1 or len(keys) != 1:
        raise e.fail("0x2c4 keeps the slot's own picture or style, which differ between paths")
    p = next(iter(pics))
    style, prio, ox, oy = next(iter(keys))
    body = bust_body(e, p, ox, oy)
    end = motion.place(bust_point(x, y, z), body)
    if form == "xfade":
        e.op(
            "OBJ_TWEEN",
            obj=obj,
            props=int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE),
            x=round(end.x),
            y=round(end.y),
            scale=round(end.scale),
            angle=motion.angle(ang),
            opacity=0,
            time=t,
            curve_move=curves.curve_ref(1),
            curve_rot=curves.curve_ref(1),
            flags=staged,
        )
        _level_tween(e, obj, t)
        e.op("OBJ_XFADE", obj=obj, asset=p, **origin(e, p, ox, oy), time=t, flags=staged)
    else:
        if "dropped" in e.applied():
            e.wait_for("OBJ_SET", "set-dropped-by-transition")
        e.op(
            "OBJ_SET",
            obj=obj,
            asset=p,
            x=round(end.x),
            y=round(end.y),
            scale=round(end.scale),
            angle=motion.angle(ang),
            origin_x=motion.px(body.ox),
            origin_y=motion.px(body.oy),
            opacity=opacity(e.level),
            key=bust_key(e, prio),
            blend=blend(e, style),
            fade=t,
            flags=staged | int(g.ObjFlags.FADE_OUT_SHOWN),
        )
    del slot


def _bust_move(e: Emit) -> None:
    """0x2c2: OBJ_XFADE when the picture changes, the move from the committed position (A-8 section 2.2: path
    and rotation curve 1) as a tween, or a track where it does not fit (then the start must be one)."""
    obj = bust_obj(e.i(1))
    x, y, z, ang, t = e.i(3), e.i(4), e.i(5), e.i(6), e.ms(7)
    staged = int(g.ObjFlags.STAGED)
    name = e.name(2)
    if name is not None:
        pic = e.asset(PICTURE, 2)
        e.op("OBJ_XFADE", obj=obj, asset=pic, **origin(e, pic, *slot_offsets(e)), time=t, flags=_xfade_paths(e))
    elif not any(isinstance(s, slots.Bust) for s in e.states()):
        _empty_change(e, obj, t)
    _bust_path(e, obj, (x, y, z), ang, t, 1, staged, "0x2c2")
    _level_tween(e, obj, t)


def _empty_change(e: Emit, obj: int, t: int) -> None:
    """The staged change of a bust-shot command whose slot is empty on every path and that names no picture: the
    procedure stages its slot's record whatever the slot shows (sub_5cef behind argument checks only,
    20248512667d12f9:897, :999, :1041, :1078), a waiting commit waits for every staged record (:647-655, :664-670), and
    the controller it hands one to returns at once on an empty slot (sub_0096, 986a81d9438ab4d2:162-165, :257-258,
    :305-306), so the change draws nothing and its commit still waits for the record (COMMIT_NOW's doc, ruling
    W3-R44): an OBJ_TWEEN selecting no property, which changes nothing."""
    zero = curves.curve_ref(0)
    flags = int(g.ObjFlags.STAGED)
    e.op(
        "OBJ_TWEEN",
        obj=obj,
        props=0,
        x=0,
        y=0,
        scale=0,
        angle=0,
        opacity=0,
        time=t,
        curve_move=zero,
        curve_rot=zero,
        flags=flags,
    )


def _bust_path(
    e: Emit, obj: int, to: tuple[int, int, int], ang: int, t: int, curve: int, staged: int, kind: str
) -> None:
    shown = sorted({s for s in e.states() if isinstance(s, slots.Bust)}, key=repr)
    if not shown:
        return  # empty on every path: BGI does nothing (the op would only set an invisible object's properties)
    results = []
    for s in shown:
        body = bust_body(e, e.resolver.asset(PICTURE, s.pic, e.where()), s.ox, s.oy)
        ref = motion.reference(bust_point(s.x, s.y, s.z), bust_point(*to), curve, t, body)
        results.append((s, body, ref, t <= 0 or motion.tween_fits(ref, curve, t, body)))
    if all(r[3] for r in results):
        ends = {(round(r[2][-1].x), round(r[2][-1].y), round(r[2][-1].scale)) for r in results}
        if len(ends) != 1:
            raise e.fail("the move's end placement differs between paths (another picture origin on each)")
        x, y, sc = next(iter(ends))
        e.tweens[kind + ":tween"] += 1
        e.op(
            "OBJ_TWEEN",
            obj=obj,
            props=int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE),
            x=x,
            y=y,
            scale=sc,
            angle=motion.angle(ang),
            opacity=0,
            time=t,
            curve_move=curves.curve_ref(curve),
            curve_rot=curves.curve_ref(1),
            flags=staged,
        )
        return
    if len(results) > 1:
        raise e.fail("a move no tween reproduces starts from different placements on different paths")
    s, body, _, _ = results[0]
    _move(e, obj, Move(bust_point(s.x, s.y, s.z), bust_point(*to), curve, 1, motion.angle(ang), t, body, staged, kind))


def _xfade_paths(e: Emit) -> int:
    """A picture change's OBJ_XFADE flags: `only_shown` where some or all paths meet an empty slot, on which the op
    then does nothing as the procedure (kind 2 of the controller, 986a81d9438ab4d2:153 sub_0b72, returns at :162-165 on
    a slot that shows nothing; ruling W3-R20); emitted on every path, since the procedure stages the slot's record
    whatever it shows and the commit waits for it (`_empty_change`, ruling W3-R44)."""
    staged = int(g.ObjFlags.STAGED)
    return staged | int(g.ObjFlags.ONLY_SHOWN) if any(isinstance(s, slots.Freed) for s in e.states()) else staged


def _bust_picture(e: Emit) -> None:
    obj = bust_obj(e.i(1))
    flags = _xfade_paths(e)
    t = max(e.i(3), 0)  # A-8 section 3.2: a duration <= 0 sets the end state at once
    pic = e.asset(PICTURE, 2)
    e.op("OBJ_XFADE", obj=obj, asset=pic, **origin(e, pic, *slot_offsets(e)), time=t, flags=flags)
    _level_tween(e, obj, t)


def _bust_off(e: Emit) -> None:
    obj, mode, t = bust_obj(e.i(1)), e.i(2), e.ms(7)
    staged = int(g.ObjFlags.STAGED)
    if mode == 1:
        _bust_path(e, obj, (e.i(3), e.i(4), e.i(5)), e.i(6), t, 4, staged, "0x2c8")
    elif mode != 0:
        raise e.fail(f"take-off mode {mode}")
    e.op("OBJ_REMOVE", obj=obj, fade=t, flags=staged)


def zoom16(ratio: int) -> int:
    """0x2ca's ratio (per ten thousand) as the engine's zoom, 16.16 (the handler's muldiv, A-1 section 3.3)."""
    return ratio * motion.ONE // slots.ZOOM_ONE


def zoomed(scale: int, ratio: int) -> int:
    """A-1 section 3.3: the drawn scale is the factor times the zoom, floor(S * zoom / 65536)."""
    return scale * zoom16(ratio) >> 16


def _bust_zoom(e: Emit) -> None:
    """0x2ca (986a81d9438ab4d2:252 sub_138d): over the duration the procedure eases the position on curve 1 to the
    slot's own position (no motion) and sets the zoom only when that tween's wait returns, one frame after the
    tween's end (A-1 sections 2.3 and 3.3, A-8 section 3.2); with no duration it sets it at once. The scale steps,
    which no OBJ_TWEEN reproduces: a staged sampled track of the scale (ruling W3-R5 (a), ADR-0019) holding the
    old drawn scale through the tween's last vblank and the new one from the next. (The procedure also sets the
    angle delta to the zoom difference read as 16.16 degrees, at most 0.03 degree in this game, and resets it at
    the end: within the tolerance, not lowered.)"""
    obj, ratio, t = bust_obj(e.i(1)), e.i(2), e.ms(3)
    shown = [s for s in e.states() if isinstance(s, slots.Bust)]
    if not shown:
        _empty_change(e, obj, max(t, 0))  # empty on every path: the record only
        return
    steps = set()
    for s in shown:
        body = bust_body(e, e.resolver.asset(PICTURE, s.pic, e.where()), s.ox, s.oy)
        pl = motion.place(bust_point(s.x, s.y, s.z), body)
        steps.add((round(pl.x), round(pl.y), zoomed(round(pl.scale), s.zoom), zoomed(round(pl.scale), ratio)))
    if len(steps) != 1 or len(shown) != len(e.states()):
        raise e.fail("a zoom whose old or new scale differs between paths (or meets an empty slot on some)")
    x, y, old, new = steps.pop()
    staged = int(g.ObjFlags.STAGED)
    e.tweens["0x2ca:staged-track"] += 1
    _level_tween(e, obj, max(t, 0))
    if t <= 0:
        e.op(
            "OBJ_TWEEN",
            obj=obj,
            props=int(g.TweenProps.SCALE),
            x=0,
            y=0,
            scale=new,
            angle=0,
            opacity=0,
            time=0,
            curve_move=curves.curve_ref(0),
            curve_rot=curves.curve_ref(0),
            flags=staged,
        )
        return
    end = motion.instants(t)[-1]  # the tween's last vblank (its end value)
    keys = ((0, old), (math.ceil(end), old), (math.floor(end + motion.VBLANK_MS), new))
    tr = motion.Track(int(g.TweenProps.SCALE), 0, tuple(motion.Keyframe(ms, x, y, sc, 0, 0) for ms, sc in keys))
    e.tracks[tr.identity] = tr
    e.op("OBJ_TRACK", obj=obj, track=tr.ref, flags=staged)


def commit_now(e: Emit, wait: bool, tail: int = procedures.BUST_COMMIT_TAIL) -> None:
    """COMMIT_NOW with the motion manager's hand-off (`procedures` BUST_COMMIT_*, rulings W3-R16, W3-R17, W3-R25): the
    commit first waits for the running changes of the slots it changes, the batch applies in its own frame, a waiting
    script runs on two frames after the changes end (one after a change without time)."""
    flags = int(g.CommitFlags.AFTER_RUNNING) | (int(g.CommitFlags.WAIT) if wait else 0)
    e.op("COMMIT_NOW", flags=flags, tail=tail)


def _commit_now(e: Emit, n: int) -> None:
    if e.i(n):  # the zoom's controller ends without a present (`procedures.BUST_ZOOM_TAIL`)
        commit_now(e, True, procedures.BUST_ZOOM_TAIL if e.c.token == 0x2CA else procedures.BUST_COMMIT_TAIL)


def _level_tween(e: Emit, obj: int, t: int) -> None:
    """The level of a staged change other than a new placement: the procedures bring the shown sprite's level
    linearly to the change's target over its duration (986a81d9438ab4d2:228, :268; judgement 0x2f8), so an OBJ_TWEEN
    of the opacity on curve 0, staged with the change (ruling W3-R6), where some path's level differs from the
    target."""
    shown = [s for s in e.states() if isinstance(s, slots.Bust)]
    if any(s.level != e.level for s in shown):
        e.op(
            "OBJ_TWEEN",
            obj=obj,
            props=int(g.TweenProps.OPACITY),
            x=0,
            y=0,
            scale=0,
            angle=0,
            opacity=opacity(e.level),
            time=t,
            curve_move=curves.curve_ref(0),
            curve_rot=curves.curve_ref(0),
            flags=int(g.ObjFlags.STAGED),
        )


def _bust(f: Callable[[Emit], None]) -> Lower:
    """A bust-shot command: it reads and clears the slot's 0x2f8 value and takes its target level (that value,
    else the slot's level, 0 on an empty slot: 20248512667d12f9:1668 sub_5cef; a target that differs between paths
    waits for the timeline, W3-R6), checks that no slot it meets carries a zoom other than 0x2ca's own, lowers,
    then commits when its commit-now argument is set. A change a later one of the slot replaces before any commit
    on every path lowers to nothing (BGI keeps one staged record per slot); on some paths only, it waits for the
    replay (ruling W3-R20)."""

    def run(e: Emit) -> None:
        oneshot = e.slot_level.pop(e.i(1), None)
        applied = e.applied()
        if applied == {"replaced"}:  # a later change replaces it before any commit on every path: BGI applies nothing
            return
        if "replaced" in applied:
            e.wait_for("OBJ_SET", "replaced-by-path")
        states = e.states()
        met = [s for s in states if isinstance(s, slots.Bust | slots.Freed)] or [slots.Freed()]
        targets = sorted({slots.target_level(s, oneshot) for s in met})
        if len(targets) > 1 and e.c.token != 0x2C8:
            e.wait_for("OBJ_TWEEN", "level-differs")
        e.level = targets[0]
        if e.c.token != 0x2CA and any(isinstance(s, slots.Bust) and s.zoom != slots.ZOOM_ONE for s in states):
            raise e.fail("a bust-shot command on a slot zoomed by 0x2ca: the zoom is not carried into its scale")
        f(e)
        _commit_now(e, slots.COMMIT_ARG[e.c.token])

    return run


# ---- sprites ----------------------------------------------------------------------------------------------------


def _sprite_body(e: Emit, pic: ir.AssetRef, ox: int, oy: int, scaled: bool, frames: int = 1) -> motion.Body:
    w, h = e.resolver.size(pic)
    return motion.Body(w // frames, h, ox, oy, scaled, False)


def opacity(level: int) -> int:
    """The game's level of a sprite or bust-shot is a transparency, 0 opaque to 256 transparent (the handlers of
    0x300, 0x302 and 0x308 range-check it under that name, 76c05c2cc51479f7:147, :198, :438; a set-up fades a new
    sprite from 256 to its level, 76c05c2cc51479f7 sub_0114, 986a81d9438ab4d2:85-107): the op's opacity is its
    complement."""
    return FULL - level


def _sprite(e: Emit) -> int:
    s = e.i(1)
    pic = e.asset(PICTURE, 2)
    mask = e.name(3)
    asset = pic
    if mask is not None:  # baked at its placement; `ir.masks` composes it instead where it moves under its mask
        m = e.asset(PICTURE, 3)
        asset = derived("bake-mask", f"{e.i(4)},{e.i(5)}", pic, m)
        e.bakes[asset.identity] = (pic, m)
    body = _sprite_body(e, pic, e.i(7), e.i(8), e.i(10) != 0)
    pl = motion.place(motion.point(e.i(4), e.i(5), e.i(6)), body)
    e.op(
        "OBJ_SET",
        obj=s,
        asset=asset,
        x=round(pl.x),
        y=round(pl.y),
        scale=round(pl.scale),
        angle=motion.angle(e.i(9)),
        origin_x=motion.px(body.ox),
        origin_y=motion.px(body.oy),
        opacity=opacity(e.i(13)),
        key=sprite_key(e, e.i(14)),
        blend=blend(e, e.i(12)),
        fade=e.ms(15),
        flags=0,
    )
    return s


def _flipbook(e: Emit) -> int:
    """0x302, the argument layout from its procedure (76c05c2cc51479f7:178 sub_0e04, observed: the census
    decompilation of the game's own program): 1 sprite, 2 picture, 3 pattern count, 4 frame interval (ms),
    5 sequence style (0 none, 1 loop, 2 forward then back), 6 mask picture or 0, 7-9 x, y, z, 10-11 origin,
    12 angle, 13 position scaling, 14 bilinear sampling, 15 draw style, 16 transparency, 17 priority, 18 fade
    (ms), 19 wait (WAIT_FX, spec/bgi-coverage.toml). The picture is cut into equal patterns side by side
    (86d9900af0b5c98f:278 sub_1329: its width must divide by the count), the sprite set up from the first as 0x300
    does (sub_0114), and the game's animation manager shows pattern k from k intervals after the start, looping
    (1857cf18cb12396b sub_0af5, 0ca7644c6dcc02bd sub_00c3): a flipbook asset of the patterns and the interval. With its
    wait argument set the procedure waits for the fade before it starts the animation (sub_0114 then sub_311b,
    76c05c2cc51479f7:225, :242), while OBJ_SET's `start` runs right after the op applies: such a call fails (none in the
    game; ruling W3-R36)."""
    s = e.i(1)
    pic = e.asset(PICTURE, 2)
    n, interval, style = e.i(3), e.i(4), e.i(5)
    if e.i(19):
        raise e.fail("an animated sprite that waits for its fade (its animation starts after the wait; ruling W3-R36)")
    if e.name(6) is not None:
        raise e.fail("an animated sprite with a mask picture (not observed; spec/bgi-coverage.toml 0x302)")
    if style != 1 and not (style == 2 and n == 2):
        raise e.fail(f"sequence style {style} with {n} patterns (only a loop is a flipbook asset)")
    if e.resolver.size(pic)[0] % n:
        raise e.fail("a picture whose width does not divide by its pattern count (the procedure shows nothing)")
    body = _sprite_body(e, pic, e.i(10), e.i(11), e.i(13) != 0, n)
    pl = motion.place(motion.point(e.i(7), e.i(8), e.i(9)), body)
    e.op(
        "OBJ_SET",
        obj=s,
        asset=derived("flipbook", f"{n},{interval}", pic),
        x=round(pl.x),
        y=round(pl.y),
        scale=round(pl.scale),
        angle=motion.angle(e.i(12)),
        origin_x=motion.px(body.ox),
        origin_y=motion.px(body.oy),
        opacity=opacity(e.i(16)),
        key=sprite_key(e, e.i(17)),
        blend=blend(e, e.i(15)),
        fade=e.ms(18),
        flags=0,
    )
    return s


def _sprite_remove(e: Emit) -> int:
    e.op("OBJ_REMOVE", obj=e.i(1), fade=e.ms(2), flags=0)
    return e.i(1)


def _sprite_move(e: Emit) -> int:
    """0x308: on a sprite not shown the procedure does nothing (76c05c2cc51479f7:438); else the D3 decision. A
    duration the game computes from the clock (ruling W3-R6) is OBJ_TWEEN's variable time, which holds only for a
    move whose depth stays (a constant factor: the projected path is the lerp of its ends through the curve at
    every duration, A-1 sections 3.4, 3.6)."""
    s = e.i(1)
    arg = e.c.args[8]
    t = 0 if isinstance(arg, ir.Val) else e.ms(9)
    states = e.states()
    cur = sorted({x for x in states if isinstance(x, slots.Sprite)}, key=repr)
    if not cur:
        return s  # not shown on any path: nothing (the WAIT_FX of a blocking call returns at once)
    if len(cur) != len(states):
        e.wait_for("OBJ_TWEEN", "sprite-move-on-empty")
    to = (e.i(2), e.i(3), e.i(4))
    if isinstance(arg, ir.Val):
        _clock_move(e, s, cur, to, arg)
        return s
    results = []
    for x in cur:
        body = _sprite_body(e, e.resolver.asset(PICTURE, x.pic, e.where()), x.ox, x.oy, x.scaled, x.frames)
        ref = motion.reference(motion.point(x.x, x.y, x.z), motion.point(*to), e.i(7), t, body)
        results.append((x, body, ref, t <= 0 or motion.tween_fits(ref, e.i(7), t, body)))
    if len(results) > 1 and not all(r[3] for r in results):
        raise e.fail("a sprite move no tween reproduces starts from different placements on different paths")
    x, body, ref, fits = results[0]
    if fits:
        ends = {(round(r[2][-1].x), round(r[2][-1].y), round(r[2][-1].scale)) for r in results}
        if len(ends) != 1:
            raise e.fail("the sprite move's end placement differs between paths")
        e.tweens["0x308:tween"] += 1
        p1 = ref[-1]
        e.op(
            "OBJ_TWEEN",
            obj=s,
            props=int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE),
            x=round(p1.x),
            y=round(p1.y),
            scale=round(p1.scale),
            angle=motion.angle(e.i(5)),
            opacity=0,
            time=t,
            curve_move=curves.curve_ref(e.i(7)),
            curve_rot=curves.curve_ref(e.i(8)),
            flags=0,
        )
    else:
        _move(
            e,
            s,
            Move(
                motion.point(x.x, x.y, x.z),
                motion.point(*to),
                e.i(7),
                e.i(8),
                motion.angle(e.i(5)),
                t,
                body,
                0,
                "0x308",
            ),
        )
    if any(x.level != e.i(6) for x in cur):  # the level fades linearly whatever the path's curve (A-8 section 2.3)
        e.op(
            "OBJ_TWEEN",
            obj=s,
            props=int(g.TweenProps.OPACITY),
            x=0,
            y=0,
            scale=0,
            angle=0,
            opacity=opacity(e.i(6)),
            time=t,
            curve_move=curves.curve_ref(0),
            curve_rot=curves.curve_ref(0),
            flags=0,
        )
    return s


def _clock_move(e: Emit, s: int, cur: list[slots.Sprite], to: tuple[int, int, int], time: ir.Val) -> None:
    """A sprite move whose duration the run computes (W3-R6): one OBJ_TWEEN with the variable time, the level in
    an OBJ_TWEEN of its own when it changes (linear, A-8 section 2.3)."""
    if any(x.z != to[2] for x in cur):
        raise e.fail("a move with a computed duration that changes the depth (only a sampled track reproduces it)")
    ends = set()
    for x in cur:
        body = _sprite_body(e, e.resolver.asset(PICTURE, x.pic, e.where()), x.ox, x.oy, x.scaled, x.frames)
        p1 = motion.place(motion.point(*to), body)
        ends.add((round(p1.x), round(p1.y), round(p1.scale)))
    if len(ends) != 1:
        raise e.fail("the sprite move's end placement differs between paths")
    x1, y1, sc = ends.pop()
    e.tweens["0x308:tween"] += 1
    e.op(
        "OBJ_TWEEN",
        obj=s,
        props=int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE),
        x=x1,
        y=y1,
        scale=sc,
        angle=motion.angle(e.i(5)),
        opacity=0,
        time=time,
        curve_move=curves.curve_ref(e.i(7)),
        curve_rot=curves.curve_ref(e.i(8)),
        flags=0,
    )
    if any(x.level != e.i(6) for x in cur):
        e.op(
            "OBJ_TWEEN",
            obj=s,
            props=int(g.TweenProps.OPACITY),
            x=0,
            y=0,
            scale=0,
            angle=0,
            opacity=opacity(e.i(6)),
            time=time,
            curve_move=curves.curve_ref(0),
            curve_rot=curves.curve_ref(0),
            flags=0,
        )


def _scroll(e: Emit) -> None:
    e.op("OBJ_SCROLL", obj=e.i(1), speed=motion.px(e.i(2)))


KEYFRAME_ELEMENT = 280  # A-11 section 3.1: bytes per element of the array
KEYFRAME_POINTS = 24  # the first point's offset in an element, four words per point


def _keyframes(e: Emit) -> None:
    """0x30e (analysis note A-11, ruling W3-R11): the array's elements (point count, angle, transparency, move and
    rotation curves, duration, then the points; a cell the unit never stored reads 0, as BGI's frame starts
    zeroed) played in a loop from the sprite's state: a looping track of the first pass and one steady period
    (`paths`). Only what the game does is lowered: a looping array on a shown sprite (BGI's object numbering,
    sprites first, is the IR's)."""
    obj, n, arr, style = e.i(1), e.i(2), e.c.args[2], e.i(4)
    if not isinstance(arr, Array) or not 1 <= n <= 16 or style != 1 or obj >= g.LIMITS["sprites"]:
        raise e.fail("a keyframed motion other than a looping array on a sprite (not observed)")
    cells = dict(arr.cells)

    def cell(off: int) -> int:
        v = cells.get(off, 0)
        if not isinstance(v, int):
            raise e.fail(f"array cell {off} is not a number")
        return v

    elements = []
    for j in range(n):
        at = j * KEYFRAME_ELEMENT
        k = cell(at)
        if not 1 <= k <= 16:
            raise e.fail(f"keyframe element {j}: {k} points")
        pts = tuple(motion.point(*(cell(at + KEYFRAME_POINTS + 16 * q + 4 * c) for c in range(3))) for q in range(k))
        elements.append(paths.Element(pts, cell(at + 4), cell(at + 8), cell(at + 12), cell(at + 16), cell(at + 20)))
    states = e.states()
    cur = sorted({x for x in states if isinstance(x, slots.Sprite)}, key=repr)
    if len(cur) != 1:
        raise e.fail("a keyframed motion from no or from different sprite states on different paths")
    if len(states) != 1:
        e.wait_for("OBJ_TRACK", "sprite-move-on-empty")
    x = cur[0]
    body = _sprite_body(e, e.resolver.asset(PICTURE, x.pic, e.where()), x.ox, x.oy, x.scaled, x.frames)
    tr = paths.keyframed(paths.State(motion.point(x.x, x.y, x.z), x.angle << 16, x.level), elements, body)
    e.tweens["0x30e:loop"] += 1
    e.tracks[tr.identity] = tr
    e.op("OBJ_TRACK", obj=obj, track=tr.ref, flags=0)


def _wait_obj(sprite: bool) -> Lower:
    def f(e: Emit) -> None:
        o = e.i(1) if sprite else bust_obj(e.i(1))
        e.op("WAIT_FX", target=o, flags=int(g.WaitFlags.CLICKABLE) if e.i(2) else 0)

    return f
