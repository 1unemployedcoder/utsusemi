# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 6 (decision D6 of wave 4, ADR-0020, render.md section 10): every draw of a picture on every path of the
whole-game replay with its on-screen scale (objects, tracks, the background's and the scene's transforms, the camera,
a zoom-through's turn, a depth shake, rule masks), the stored scale min(largest, native), the variant chain, the
partner groups (one scale and one chain each), a staged change at a `COMMIT_NOW`, an object's mask, and INV-GPU-6 over
every draw with its seeded errors."""

from __future__ import annotations

from fractions import Fraction

import pytest

from utsusemi.gen import ops as g
from utsusemi.ir import draws, replay, scale
from utsusemi.ir import model as ir

ONE = 1 << 16
A, B, M = (ir.AssetRef(f"src:p/{n}:{'0' * 16}") for n in ("a", "b", "m"))
CURVE = ir.CurveRef("c")
NATIVE = Fraction(8, 3)


def obj_set(n: int, asset: ir.AssetRef, sc: int = ONE, obj: int = 0, key: int = 16, flags: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=asset, x=0, y=0, scale=sc, angle=0, origin_x=0, origin_y=0, opacity=255,
        key=key, blend=0, fade=0, flags=flags, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def tween(n: int, sc: int, obj: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_TWEEN", n, obj=obj, props=int(g.TweenProps.SCALE), x=0, y=0, scale=sc, angle=0, opacity=0,
        time=ir.imm(100), curve_move=CURVE, curve_rot=CURVE, flags=0, stop=0, stop_new=0,
    )  # fmt: skip


def xform(n: int, sx: int, sy: int, target: int = int(g.Target.BACKGROUND)) -> ir.Op:
    return ir.op(
        "XFORM", n, target=target, x=0, y=0, scale=sx, scale_y=sy, time=100, curve_move=CURVE, curve_scale=CURVE,
        flags=int(g.XformFlags.SCALE_RECIPROCAL),
    )  # fmt: skip


def camera(n: int | None, sc: int, staged: bool = False) -> ir.Op:
    flags = int(g.CameraFlags.STAGED) if staged else 0
    return ir.op("CAMERA", n, y=0, scale=sc, time=0, curve=CURVE, flags=flags)


Tracks = dict[str, tuple[int, tuple[tuple[int, int, int, int], ...]]]


def walk(*body: ir.Item, tracks: Tracks | None = None) -> draws.Draws:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 999)))
    d = draws.Draws({"main": u.body}, tracks or {})
    replay.explore({"main": u}, ["main"], {}, d)
    return d


def scales(d: draws.Draws, a: ir.AssetRef) -> set[Fraction]:
    return {max(p) for p in d.seen[a.identity]}


def test_an_object_is_seen_at_every_scale_its_ops_and_track_give() -> None:
    track = ir.AssetRef("track:4,0,2,0123456789abcdef:")
    keys = ((0, 0, ONE, 0), (0, 0, 5 * ONE, 0))  # (x, y, scale, angle) per keyframe
    d = walk(
        obj_set(1, A, ONE // 2),
        tween(2, 3 * ONE),
        ir.op("OBJ_TRACK", 3, obj=0, track=track, flags=0, stop=0, stop_new=0),
        tracks={track.identity: (int(g.TweenProps.SCALE), keys)},
    )
    assert scales(d, A) == {Fraction(1, 2), Fraction(3), Fraction(1), Fraction(5)}
    assert {x.src for x in d.beyond[A.identity]} == {2, 3}  # beyond 8/3: the tween's end and the track's last keyframe


def test_the_background_scales_by_its_transform_the_scene_and_the_camera() -> None:
    """XFORM's operands are the scales (a reciprocal only lerps them); a background change resets them; `fit`'s camera
    scales every draw; a non-uniform zoom keeps both axes."""
    fit = (272 << 16) // 360
    d = walk(
        ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE),
        xform(2, 2 * ONE, 3 * ONE),
        camera(3, fit),
        ir.op("BG_FADE", 4, asset=B, time=0, curve=CURVE),
    )
    cam = Fraction(fit, ONE)
    assert set(d.seen[A.identity]) == {(Fraction(1), Fraction(1)), (Fraction(2), Fraction(3)), (2 * cam, 3 * cam)}
    assert set(d.seen[B.identity]) == {(cam, cam)}


def test_an_object_is_drawn_at_the_scene_transforms_scale() -> None:
    """The critic's blind class S4 (record 220): the scene transform scales every object as it scales the background
    (A-1's drawn scale), so an object under a scene zoom is seen at its scale times the zoom's."""
    d = walk(obj_set(1, A), xform(2, 2 * ONE, 3 * ONE, target=int(g.Target.SCENE)))
    got = set(d.seen[A.identity])
    assert (Fraction(2), Fraction(3)) in got, f"S4: an object under a scene transform drawn at its zoom, got {got}"


def test_a_zoom_through_draws_the_new_scene_at_its_turn_and_a_staged_camera_applies_with_its_batch() -> None:
    commit = ir.op(
        "COMMIT_MOVE", 3, mode=int(g.Move.ZOOM_THROUGH), time=100, curve=CURVE, scale=4 * ONE, hold=0,
        clear_below=1, frees=0, lead=0,
    )  # fmt: skip
    d = walk(
        ir.op("BG_SET", 1, asset=A),
        obj_set(2, B, flags=int(g.ObjFlags.STAGED)),
        ir.Batch(commit, camera(None, ONE // 2, staged=True)),
    )
    assert scales(d, A) == {Fraction(1, 2), Fraction(2)}  # the camera's half, and four times that at the turn
    assert scales(d, B) == {Fraction(1, 2), Fraction(2)}


def test_a_depth_shake_draws_its_object_between_the_factors_at_its_depth_less_and_plus_the_amplitude() -> None:
    """An object at scale 1 stands at depth 0: a shake of 64 units at distance 640 draws it at 704/640 and 640/704."""
    shake = ir.op(
        "SHAKE", 2, target=0, amplitude=64, segment=ir.imm(4), tick=16, decay=0, angle=0, spread=0, count=2,
        unit=16, distance=640, seed=0, flags=int(g.ShakeFlags.DEPTH),
    )  # fmt: skip
    d = walk(obj_set(1, A), shake, ir.op("SHAKE_STOP", 3, target=0, settle=0), tween(4, 2 * ONE))
    assert scales(d, A) == {Fraction(1), Fraction(704, 640), Fraction(640, 704), Fraction(2)}


def test_rule_masks_are_drawn_at_the_camera_and_a_clear_frees_what_is_below_it() -> None:
    rule = ir.op("COMMIT_RULE", 3, mask=M, time=0, curve=CURVE, soft=0, clear_below=100, frees=0, lead=0)
    d = walk(obj_set(1, A, key=5), ir.Batch(rule), tween(4, 2 * ONE))
    assert d.masks == {M.identity}
    assert scales(d, M) == {Fraction(1)}
    assert scales(d, A) == {Fraction(1)}  # freed by the clear: its later tween draws nothing


def test_the_stored_scale_is_the_largest_draw_capped_at_native_with_halvings_down_to_the_smallest() -> None:
    site = scale.Site("main", 0)
    seen = {
        "flat": {(Fraction(1), Fraction(1)): site, (Fraction(3, 4), Fraction(3, 4)): site},
        "zoom": {(Fraction(1, 5), Fraction(1, 5)): site, (Fraction(2), Fraction(2)): site},
        "huge": {(Fraction(10), Fraction(10)): site, (Fraction(2), Fraction(2)): site},
    }
    table = scale.stored(seen)
    assert table["flat"].scale == 1 and table["flat"].chain == (Fraction(1),)
    assert table["zoom"].chain == (Fraction(2), Fraction(1), Fraction(1, 2), Fraction(1, 4))  # down to 1/4 >= 1/5
    assert table["huge"].scale == NATIVE and table["huge"].chain == (NATIVE,)  # 4/3 < 2: no draw would select it
    assert scale.check(seen, table) == []  # INV-GPU-6


def test_a_partner_group_puts_each_picture_on_its_scale_lattice_capped_at_native() -> None:
    """Ruling W4-R11: each picture of a group at the smallest halving of the group's scale (its largest stored scale,
    capped at native) at or above its own; its chain halving on by W4-R7's rule."""
    site = scale.Site("main", 0)
    seen = {
        "a": {(Fraction(1), Fraction(1)): site},
        "b": {(Fraction(3, 2), Fraction(3, 2)): site},
        "c": {(Fraction(5), Fraction(5)): site},
        "d": {(Fraction(1), Fraction(1)): site},
    }
    table = scale.stored(seen, [frozenset({"a", "b", "c"})])
    assert table["c"].scale == NATIVE and table["b"].scale == NATIVE and table["a"].scale == NATIVE / 2
    assert table["d"].scale == 1  # no partner: its own
    assert scale.check(seen, table) == []  # INV-GPU-6: a picture on the lattice is never below its largest draw


def test_inv_gpu_6_fails_on_a_chain_short_of_the_smallest_draw() -> None:
    """Seeded error (R15): the chain loses its last halving, the smallest at or above the smallest draw (ruling W4-R7),
    so that draw minifies its smallest variant below half; one halving more is a variant no draw selects."""
    site = scale.Site("main", 7)
    seen = {"p": {(Fraction(2), Fraction(2)): site, (Fraction(1, 5), Fraction(1, 5)): site}}
    good = scale.stored(seen)["p"]
    longer = scale.Stored("p", good.scale, (*good.chain, good.chain[-1] / 2), good.largest, good.smallest)
    assert scale.check(seen, {"p": longer}) == [] and scale.selected(longer, Fraction(1, 5)) == good.chain[-1]
    short = scale.Stored("p", good.scale, good.chain[:-1], good.largest, good.smallest)
    got = scale.check(seen, {"p": short})
    assert [(v.why, v.site.src) for v in got] == [("minified below half of its variant", 7)]


def test_inv_gpu_6_fails_on_a_draw_magnified_below_native() -> None:
    """Seeded error (R15): the stored scale is under a draw that is not beyond native."""
    site = scale.Site("main", 9)
    seen = {"p": {(Fraction(2), Fraction(2)): site}}
    got = scale.check(seen, {"p": scale.Stored("p", Fraction(3, 2), (Fraction(3, 2),), Fraction(2), Fraction(2))})
    assert [v.why for v in got] == ["magnified below native resolution"]
    beyond = {"p": {(Fraction(5), Fraction(5)): site}}  # beyond native is allowed (render.md section 10)
    assert scale.check(beyond, scale.stored(beyond)) == []


def test_a_picture_drawn_at_no_scale_is_refused() -> None:
    with pytest.raises(scale.ScaleError):
        scale.chain_of(Fraction(1), Fraction(1), Fraction(0))


def test_a_commit_now_applies_the_staged_changes_where_it_stands() -> None:
    """COMMIT_NOW applies the staged batch at the op (its doc), not at the next transition: a cross-faded picture and a
    staged set-up are drawn from it (red first: the pass as built in part B followed only the transitions' batches, so
    690 pictures shown only through a staged cross-fade had no stored scale)."""
    fade = ir.op("OBJ_XFADE", 3, obj=0, asset=B, origin_x=0, origin_y=0, time=100, flags=int(g.ObjFlags.STAGED))
    d = walk(
        obj_set(1, A, flags=int(g.ObjFlags.STAGED)),
        ir.op("COMMIT_NOW", 2, flags=0, tail=0),
        fade,
        ir.op("COMMIT_NOW", 4, flags=0, tail=0),
        tween(5, 2 * ONE),
    )
    assert scales(d, A) == {Fraction(1)}
    assert scales(d, B) == {Fraction(1), Fraction(2)}


def test_an_objects_mask_is_drawn_over_the_canvas_at_the_cameras_scale() -> None:
    d = walk(obj_set(1, A), ir.op("OBJ_MASK", None, obj=0, mask=M, flags=0), camera(2, ONE // 2))
    assert d.masks == {M.identity} and scales(d, M) == {Fraction(1)}


def test_partners_on_one_lattice_select_variants_of_one_scale_at_a_scale_both_are_drawn_at() -> None:
    """render.md section 9: a cross-fade draws both pictures from the variant chosen at its start; on the lattice "a",
    stored at 2, and "b", stored at 1 (its own 3/4 lifted to the halving at or above it), both draw 1 at 3/4."""
    site = scale.Site("main", 0)
    seen = {
        "a": {(Fraction(2), Fraction(2)): site, (Fraction(3, 4), Fraction(3, 4)): site},
        "b": {(Fraction(3, 4), Fraction(3, 4)): site},
    }
    alone = scale.stored(seen)
    assert scale.selected(alone["a"], Fraction(3, 4)) == 1 and scale.selected(alone["b"], Fraction(3, 4)) == Fraction(
        3, 4
    )
    table = scale.stored(seen, [frozenset({"a", "b"})])
    assert table["b"].scale == 1 and table["a"].chain == (Fraction(2), Fraction(1))
    assert scale.selected(table["a"], Fraction(3, 4)) == scale.selected(table["b"], Fraction(3, 4)) == 1
    assert scale.check(seen, table) == []  # INV-GPU-6
