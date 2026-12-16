# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 8's masks (render.md section 5, ADR-0012, analysis note A-5, ruling W4-R10): every masked sprite classified
still or moving under its canvas-fixed mask on every path of the whole-game replay; a moving one rewritten to its
picture and an `OBJ_MASK` right after its `OBJ_SET`, a still one kept baked; the rewrite checked on its result and one
placement per baked asset, with their seeded errors (R15); `OBJ_MASK` takes no time and draws nothing."""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction

import pytest

from utsusemi.gen import ops as g
from utsusemi.ir import masks, plan, replay
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

ONE = 1 << 16
CURVE = ir.CurveRef("c")
PIC, MASK, OTHER = (ir.AssetRef(f"src:p/{n}:{'0' * 16}") for n in ("pic", "mask", "other"))
BAKE = ir.AssetRef(f"bake-mask:10,20:{PIC.identity},{MASK.identity}")
BAKES = {BAKE.identity: (PIC, MASK)}
LW = g.ValKind.LWORK


def obj_set(n: int, asset: ir.AssetRef = BAKE, x: int = 0, scale: int = ONE, obj: int = 0, key: int = 20) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=asset, x=x, y=0, scale=scale, angle=0, origin_x=0, origin_y=0, opacity=256,
        key=key, blend=0, fade=0, flags=0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def tween(n: int, x: int, props: int = int(g.TweenProps.X), obj: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_TWEEN", n, obj=obj, props=props, x=x, y=0, scale=ONE, angle=0, opacity=0, time=ir.imm(500),
        curve_move=CURVE, curve_rot=CURVE, flags=0, stop=0, stop_new=0,
    )  # fmt: skip


def shake(n: int, target: int) -> ir.Op:
    return ir.op(
        "SHAKE", n, target=target, amplitude=4, segment=ir.imm(4), tick=4, decay=0, angle=0, spread=0, count=2,
        unit=16, distance=0, seed=0, flags=0,
    )  # fmt: skip


def remove(n: int, fade: int) -> ir.Op:
    return ir.op("OBJ_REMOVE", n, obj=0, fade=fade, flags=0, stop=0, stop_new=0, free=0)


def commit(n: int, name: str = "COMMIT_FADE", clear_below: int = 100) -> ir.Batch:
    if name == "COMMIT_MOVE":
        return ir.Batch(
            ir.op(
                "COMMIT_MOVE",
                n,
                mode=int(g.Move.SLIDE_H),
                time=100,
                curve=CURVE,
                scale=0,
                hold=0,
                clear_below=clear_below,
                frees=0,
                lead=0,
            )
        )
    return ir.Batch(ir.op(name, n, time=100, curve=CURVE, clear_below=clear_below, frees=0, lead=0))


def unit(*body: ir.Item) -> ir.Unit:
    return ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 999)))


Tracks = dict[str, tuple[int, Sequence[tuple[int, int, int, int]]]]


def watch(u: ir.Unit, tracks: Tracks | None = None) -> masks.Watch:
    w = masks.Watch({"main": u.body}, tracks or {})
    replay.explore({"main": u}, ["main"], {}, w)
    return w


def moving(u: ir.Unit, tracks: Tracks | None = None) -> dict[int, set[str]]:
    return {s.src: why for s, why in watch(u, tracks).moving.items()}


def test_a_still_masked_sprite_stays_baked_and_a_tween_to_its_own_place_keeps_it_still() -> None:
    """A-5 section 3.4; the tween between equal ends holds the sprite (the fifth traced site of A-5 E4)."""
    u = unit(obj_set(1), tween(2, 0), ir.op("CAMERA", 3, y=0, scale=ONE, time=500, curve=CURVE, flags=0))
    w = watch(u)
    assert [s.src for s in w.sites] == [1] and w.moving == {}
    got, moved = masks.emit({"main": u}, [], BAKES)
    assert got["main"] == u and moved == {}


def test_what_moves_a_sprite_under_its_mask_makes_its_site_moving() -> None:
    track = ir.AssetRef("track:4,0,2,0123456789abcdef:")
    keys = ((0, 0, ONE, 0), (16, 0, ONE, 0))
    sway = ir.op("SWAY", 9, obj=0, period=8, amplitude=ONE, speed=ONE, tick=16, ramp=0, unit=16)
    scroll = ir.op("OBJ_SCROLL", 11, obj=0, speed=32, stop=0, stop_new=0)
    cases: list[tuple[tuple[ir.Item, ...], set[str]]] = [
        ((tween(2, 160),), {"tween"}),
        ((ir.op("OBJ_TRACK", 2, obj=0, track=track, flags=0, stop=0, stop_new=0),), {"track"}),
        ((shake(2, int(g.Target.SCENE)),), {"shake"}),
        ((shake(2, 0),), {"shake"}),
        ((sway,), {"sway"}),
        ((scroll,), {"scroll"}),
    ]
    for after, why in cases:
        assert moving(unit(obj_set(1), *after), {track.identity: (int(g.TweenProps.X), keys)}) == {1: why}


def test_the_camera_quake_opacity_and_a_still_track_do_not_move_a_sprite_under_its_mask() -> None:
    track = ir.AssetRef("track:2,0,2,0123456789abcdef:")
    quake = ir.op(
        "QUAKE", 3, pattern=int(g.Quake.HORIZONTAL), amplitude=4096, frames=4, cycles=2, decay=0, step=16, unit=16,
        seed=0,
    )  # fmt: skip
    u = unit(
        obj_set(1),
        ir.op("CAMERA", 2, y=320, scale=ONE, time=500, curve=CURVE, flags=0),
        quake,
        tween(4, 0, props=int(g.TweenProps.OPACITY)),
        ir.op("OBJ_TRACK", 5, obj=0, track=track, flags=0, stop=0, stop_new=0),
    )
    assert moving(u, {track.identity: (int(g.TweenProps.X), ((0, 0, ONE, 0), (0, 0, ONE, 0)))}) == {}


def test_a_shake_running_when_the_masked_set_up_applies_moves_it_and_a_stopped_one_does_not() -> None:
    assert moving(unit(obj_set(1, OTHER), shake(2, 0), obj_set(3))) == {3: {"shake"}}
    stop = ir.op("SHAKE_STOP", 3, target=0, settle=0)
    assert moving(unit(obj_set(1, OTHER), shake(2, 0), stop, obj_set(4))) == {}


def test_a_removal_shows_the_sprite_until_its_fade_ends_and_a_transition_frees_it() -> None:
    """No clock: a fading removal is drawn until a wait on it; a transition's clear frees it at once."""
    scene = int(g.Target.SCENE)
    assert moving(unit(obj_set(1), remove(2, 300), shake(3, scene))) == {1: {"shake"}}
    wait = ir.op("WAIT_FX", 3, target=0, flags=0)
    assert moving(unit(obj_set(1), remove(2, 300), wait, shake(4, scene))) == {}
    assert moving(unit(obj_set(1), remove(2, 0), shake(3, scene))) == {}
    replaced = unit(obj_set(1, OTHER), shake(2, 0), remove(3, 300), obj_set(4))  # the set-up ends the removal first
    assert moving(replaced) == {}
    assert moving(unit(obj_set(1), commit(2), shake(3, scene))) == {}
    assert moving(unit(obj_set(1, key=200), commit(2), shake(3, scene))) == {1: {"shake"}}  # above the clear: kept


def test_a_sprite_moved_on_one_path_only_is_moving() -> None:
    u = unit(
        obj_set(1),
        ir.op("RAND", 2, dst=ir.Val(LW, 1), n=ir.imm(2)),
        ir.op("JUMP_IF", 3, a=ir.Val(LW, 1), cmp=int(g.Cmp.EQ), b=ir.imm(0), target=ir.LabelRef("L")),
        tween(4, 160),
        ir.Label("L"),
    )
    assert moving(u) == {1: {"tween"}}


def test_a_masked_sprite_during_a_moving_transition_is_refused() -> None:
    """No note says whether the original's mask moves with the scene in a moving transition (none in the game)."""
    w = watch(unit(obj_set(1, key=200), commit(2, "COMMIT_MOVE")))
    assert {s.src: why for s, why in w.unsure.items()} == {1: {"a moving transition"}}


def test_a_moving_site_shows_its_picture_with_an_obj_mask_right_after_and_its_items_move() -> None:
    u = unit(obj_set(1), ir.Label("L"), tween(2, 160))
    w = watch(u)
    got, moved = masks.emit({"main": u}, sorted(w.moving), BAKES)
    body = got["main"].body
    assert isinstance(body[0], ir.Op) and body[0]["asset"] == PIC and body[0].src == 1
    assert isinstance(body[1], ir.Op) and body[1].name == "OBJ_MASK" and body[1]["mask"] == MASK
    assert body[1].src is None and body[1]["obj"] == 0 and body[1]["flags"] == 0
    assert body[2] == ir.Label("L")  # a jump to the label still skips the mask: only the set-up's path runs it
    assert moved == {"main": (0, 1, 3, 4, 5)}  # the label's old position (1) is where the inserted op starts
    assert masks.left_baked(watch(got["main"])) == []


def test_a_moving_masked_sprite_left_baked_fails() -> None:
    """Seeded error (R15): the rewrite skips the moving site, so the check on its result finds it still baked."""
    u = unit(obj_set(1), tween(2, 160))
    got, _ = masks.emit({"main": u}, [], BAKES)
    bad = masks.left_baked(watch(got["main"]))
    assert len(bad) == 1 and "site 0x1: a masked sprite that moves under its mask (tween) is still baked" in bad[0]


def test_one_baked_asset_set_up_at_two_placements_fails() -> None:
    """Seeded error (R15): one key, one content (ADR-0090): the bake's pixels depend on the placement."""
    assert masks.bake_keys({"main": unit(obj_set(1), obj_set(2))}) == []
    bad = masks.bake_keys({"main": unit(obj_set(1), obj_set(2, scale=2 * ONE))})
    assert len(bad) == 1 and "is set up at 2 placements" in bad[0]


def test_the_rewrite_refuses_a_staged_moving_set_up_and_a_bake_the_lowering_did_not_record() -> None:
    staged = ir.op(
        "OBJ_SET", 1, obj=0, asset=BAKE, x=0, y=0, scale=ONE, angle=0, origin_x=0, origin_y=0, opacity=256, key=20,
        blend=0, fade=0, flags=int(g.ObjFlags.STAGED), stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip
    u = unit(staged, ir.op("COMMIT_NOW", 2, flags=0, tail=0), tween(3, 160))
    w = watch(u)
    assert {s.src for s in w.moving} == {1}
    with pytest.raises(masks.MasksError, match="a staged masked sprite that moves"):
        masks.emit({"main": u}, sorted(w.moving), BAKES)
    plain = unit(obj_set(1), tween(2, 160))
    with pytest.raises(masks.MasksError, match="did not record"):
        masks.emit({"main": plain}, sorted(watch(plain).moving), {})


def test_the_facts_count_still_and_moving_sites_and_the_pictures_without_alpha() -> None:
    u = unit(obj_set(1), obj_set(2, obj=1), tween(3, 160, obj=1))
    w = watch(u)
    got, _ = masks.emit({"main": u}, sorted(w.moving), BAKES)
    doc = masks.facts(w, got, BAKES, frozenset({PIC.identity}))
    assert doc == {
        "sites": 2, "still": 1, "moving": 1, "moving_by_reason": {"tween": 1}, "baked_assets": 1, "obj_mask_ops": 1,
        "sites_without_alpha": 2, "unsure": 0,
    }  # fmt: skip


def test_obj_mask_takes_no_time_and_moves_no_step_of_the_clock() -> None:
    """Ruling W4-R10: OBJ_MASK waits for nothing and is no draw of the original's (the OBJ_SET before it carries the
    command's draw, in the same step), so the rewritten unit runs every other step on the frames and times the baked one
    runs, in normal play and in skip mode."""
    msg = ir.op("MSG", 5, reveal_end=ir.imm(3), voice=None, auto_bytes=10, flags=int(g.MsgFlags.WAIT), pages=1)
    faded = ir.op(
        "OBJ_SET", 1, obj=0, asset=BAKE, x=0, y=0, scale=ONE, angle=0, origin_x=0, origin_y=0, opacity=256, key=20,
        blend=0, fade=300, flags=0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip
    u = unit(
        faded,
        ir.op("WAIT_FX", 2, target=0, flags=int(g.WaitFlags.POLLED)),
        ir.op("WAIT", 3, time=200, flags=int(g.WaitFlags.CLICKABLE)),
        tween(4, 160),
        msg,
    )
    got, _ = masks.emit({"main": u}, sorted(watch(u).moving), BAKES)
    assert sum(1 for o in got["main"].ops() if o.name == "OBJ_MASK") == 1
    pace = tl.Pacing({}, Fraction(45))

    def clock(x: ir.Unit, skip: int) -> list[tuple[str, int | None, int, int, int, int]]:
        run = tl.Timeline({"main": x}, pace, {}, skip=skip).run("main")
        return [(s.op, s.src, s.frame, s.end, s.us, s.us_end) for s in run if s.op != "OBJ_MASK"]

    for skip in (0, 1):
        assert clock(got["main"], skip) == clock(u, skip)


def test_a_mask_some_op_also_draws_as_a_picture_is_named_by_its_mask_key() -> None:
    """Ruling LR-26: a picture asset and a mask asset differ in format, so a mask that an op also names as a picture
    (here an OBJ_SET of another object) is named `mask::<key>` by its OBJ_MASK; one drawn only as a mask keeps its
    key."""
    other = obj_set(3, MASK, obj=1)
    u = unit(obj_set(1), ir.Label("L"), tween(2, 160), other)
    got, _ = masks.emit({"main": u}, sorted(watch(u).moving), BAKES)
    (m,) = [o for o in got["main"].ops() if o.name == "OBJ_MASK"]
    assert m["mask"] == ir.AssetRef(f"mask::{MASK.identity}"), "masks: a mask drawn as a picture takes its mask key"
    names = plan.named(got.values())
    assert names[MASK.identity] == {"picture"} and names[f"mask::{MASK.identity}"] == {"mask"}, (
        "masks: the picture and its mask use are two assets (one format each)"
    )
    plain = unit(obj_set(1), ir.Label("L"), tween(2, 160))
    got, _ = masks.emit({"main": plain}, sorted(watch(plain).moving), BAKES)
    (m,) = [o for o in got["main"].ops() if o.name == "OBJ_MASK"]
    assert m["mask"] == MASK, "masks: a mask drawn only as a mask keeps its own key"


def test_a_rule_mask_some_op_also_draws_as_a_picture_is_named_by_its_mask_key() -> None:
    """Ruling LR-26 for rule masks (the lowering hands a rule transition its mask picture's own key, ruling LR-67): a
    `COMMIT_RULE` or `BG_RULE` whose mask an op also draws as a picture names `mask::<key>`; one drawn only as a mask
    keeps its key."""
    rule = ir.Batch(
        ir.op("COMMIT_RULE", 4, mask=OTHER, time=100, curve=CURVE, soft=0, clear_below=100, frees=0, lead=0)
    )
    bg = ir.op("BG_RULE", 5, asset=PIC, mask=OTHER, time=100, curve=CURVE, soft=0)
    cases = (
        (obj_set(3, OTHER, obj=1), ir.AssetRef(f"mask::{OTHER.identity}"), "a rule mask drawn as a picture too"),
        (None, OTHER, "a rule mask drawn only as a mask"),
    )
    for drawn, key, what in cases:
        u = unit(*(x for x in (drawn, rule, bg) if x is not None))
        got, _ = masks.emit({"main": u}, [], BAKES)
        named = [o["mask"] for o in got["main"].ops() if o.name in ("COMMIT_RULE", "BG_RULE")]
        assert named == [key, key], f"masks: {what} is not named by the key LR-26 gives it"
        both = [k for k, groups in plan.named([got["main"]]).items() if {"picture", "mask"} <= groups]
        assert both == [], "masks: one key drawn as a picture and as a mask (one asset, one format)"
