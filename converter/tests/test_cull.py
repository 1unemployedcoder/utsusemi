# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 10's opaque-cell culling (`ir.cull`; render.md section 6, remedy 1): a frame over the GE budget at its bound is
priced after the lower tiles opaque tiles above cover are skipped, for every tile phase and every frame of a motion;
INV-TIME-3's converter half."""

from __future__ import annotations

import math
from collections.abc import Mapping
from fractions import Fraction

import numpy as np

from pinsets import BG, FRAMES, TABLE, TILES, A, B, unit, wait_fx
from utsusemi.gen import ops as g
from utsusemi.ir import cost, cull, draws, pricing, replay, residency
from utsusemi.ir import model as ir
from utsusemi.ir.target import Costs
from utsusemi.ir.xfade import Alpha

COSTS = Costs(
    budget_ms=1.0, px_ns=10.0, screen_px=130560, clear_ms=0.5, rule_ms=0.9, copy_ms=1.5, composite_ms=1.3,
    filter_ms={0: 0.4, 1: 0.4, 2: 1.9, 3: 0.5}, blur_narrow_ms={3: (6.2, 6.2), 5: (6.2, 6.2), 7: (6.2, 6.2)},
    blur_wide_fit=((3.7, 0.0, 0.0), (3.7, 0.0, 0.0)), blur_narrow_to_w=7, blur_wide_from_w=9, blur_factor_den=4,
    blur_f_max=32, blur_screen=(480, 272), magnify_ms=1.4, warp_ms=2.0, window_ms={0: 0.5, 1: 1.8},
    particle_ns=(1000.0, 1000.0, 0.0),
    streak_ns=(500.0, 500.0), particles_max=16384, streaks_max=512, masked_ns=40.0, lights_drawn=1.0, glow_ms=0.0,
    box_ns=36.0, streaks_drawn=1.0,
    cell_px=16,
)  # fmt: skip  # a budget every frame here is over at its bound: each is culled
SCREEN = (480, 272)
FULL_PX = 480 * 272
SUB = 16  # px per canvas pixel
OPAQUE = np.full((960, 1280), 255, np.uint8)


def alphas(holes: bool = False) -> Mapping[str, Alpha]:
    a = OPAQUE.copy()
    if holes:
        a[400:560, 560:720] = 128  # a soft patch in the middle of A
    return {A.identity: Alpha((0, 0, 1280, 960), a), BG.identity: Alpha((0, 0, 1280, 960), OPAQUE)}


def put(n: int, asset: ir.AssetRef, obj: int, key: int, x: int = 0, opacity: int = 256, flags: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=asset, x=x, y=0, scale=1 << 16, angle=0, origin_x=0, origin_y=0, opacity=opacity,
        key=key, blend=0, fade=0, flags=flags, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def move(n: int, x: int, obj: int = 0, scale: int = 1 << 16) -> ir.Op:
    return ir.op(
        "OBJ_TWEEN", n, obj=obj, props=int(g.TweenProps.X | g.TweenProps.SCALE), x=x, y=0, scale=scale, angle=0,
        opacity=0, time=ir.imm(300), curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=0, stop=0,
        stop_new=0,
    )  # fmt: skip


def bg_on(n: int) -> tuple[ir.Op, ir.Op]:
    return ir.op("BG_SET", n, asset=BG), ir.op("COMMIT_NOW", n, flags=1, tail=1)


def priced(u: ir.Unit, holes: bool = False, culling: bool = True) -> tuple[dict[tuple[str, int], pricing.Priced], int]:
    """Each site's costliest frame and the frames priced after culling."""
    sizes = residency.Sizes(FRAMES, TABLE, TILES)
    pins = residency.Pins({"main": u.body}, {}, {}, [sizes])
    table = alphas(holes)
    culler = cull.Culler(FRAMES, sizes, cull.Opacity(table.get), SCREEN, COSTS.cell_px, TILES.payload_px)
    geo = (draws.Draws({"main": u.body}, {}, {}, SCREEN), culler) if culling else None
    c = cost.Cost({"main": u}, pins, (FRAMES, sizes), frozenset(), COSTS, geo)
    replay.explore({"main": u}, ["main"], {}, c)
    res = pricing.finish(c)
    return {site: p for site, (p, _) in res.worst.items()}, res.culled


def bg_px(p: pricing.Priced) -> int:
    return p.drawn.layers[0]


def test_an_opaque_object_over_the_background_culls_every_tile_it_covers() -> None:
    """Render.md section 6 remedy 1: an opaque object covering the screen at full opacity covers every cell, so the
    background beneath draws nothing; a frame within the budget at its bound is not culled."""
    got, culled = priced(unit(*bg_on(0), put(2, A, 0, 16)))
    assert bg_px(got[("main", 2)]) == 0 and culled > 0, "cull: an opaque layer above hides the tiles it covers"
    assert got[("main", 2)].drawn.layers[1] == FULL_PX
    _, culled = priced(unit(*bg_on(0), put(2, A, 0, 16)), culling=False)
    assert culled == 0


def test_a_layer_below_full_opacity_covers_nothing() -> None:
    """Only a layer drawn over at full opacity marks cells (the runtime's grid)."""
    got, _ = priced(unit(*bg_on(0), put(2, A, 0, 16, opacity=200)))
    assert bg_px(got[("main", 2)]) == FULL_PX, "cull: a translucent layer occludes nothing"


def test_a_lower_tile_is_skipped_only_where_every_cell_a_tile_reaches_is_covered() -> None:
    """The lower layer's tile grid is not known before pass 11: a pixel is saved only in a cell whose every neighbour
    within a tile's screen size is covered. An object covering the right half leaves the left half drawn and a band a
    tile wide beside it."""
    got, _ = priced(unit(*bg_on(0), put(2, A, 0, 16, x=240 * SUB)))
    px = bg_px(got[("main", 2)])
    band = 8 * 16 * 272  # a tile of 126 texels plus a texel at canvas scale: eight 16-px cells
    assert px >= 240 * 272 + band, "cull: a lower tile near an uncovered cell is drawn whatever its phase"
    assert px < FULL_PX, "cull: the cells deep under the object are saved"


def test_a_soft_patch_leaves_its_cells_and_a_tile_around_them_uncovered() -> None:
    """A tile is opaque only when every payload pixel is: the source pixels within a tile, the resampler's reach and
    the inset around a cell must all be at full alpha, so the cells within a tile of a soft patch stay uncovered."""
    sizes = residency.Sizes(FRAMES, TABLE, TILES)
    culler = cull.Culler(FRAMES, sizes, cull.Opacity(alphas(holes=True).get), SCREEN, COSTS.cell_px, TILES.payload_px)
    geo = cull.Geo(draws.State(), cull.Pose())
    combos = tuple(cull.object_combos(draws.Obj(0, A.identity), geo, SCREEN))
    covered = culler.drawn(
        [cull.Draw(A.identity, 16, combos, True, FULL_PX), cull.Draw(BG.identity, None, None, False, 1)]
    )
    assert covered[1] == 1  # the background's placement is not followed here: only full coverage would hide it
    cells = int((~culler._covers(cull.Draw(A.identity, 16, combos, True, FULL_PX))).sum())
    # the patch spans canvas px 210-270 x 150-210; a tile (126 texels at canvas scale) around it reaches 84-396 x 24-272
    assert cells >= (312 // 16) * (248 // 16), "cull: a soft patch uncovers the cells of every tile that could hold it"


def test_a_moving_occluder_covers_only_what_it_covers_at_both_ends() -> None:
    """Every frame of a motion lies between its ends: an object moving in from off the screen covers no cell over its
    frames, so the background draws whole until the motion settles (each frame here its own stack: the window shown,
    the tween's scales, then a filter)."""
    show = ir.op("WINDOW_SHOW", 3, fade=0, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)
    tint = ir.op("FILTER", 6, kind=0, color=0, strength=128, time=0, curve=ir.CurveRef("c"))
    u = unit(*bg_on(0), put(2, A, 0, 16, x=-480 * SUB), show, move(4, 0, scale=5 << 14), wait_fx(5, 0), tint)
    got, _ = priced(u)
    assert bg_px(got[("main", 4)]) == FULL_PX, "cull: a moving occluder covers only what both ends of its motion cover"
    assert bg_px(got[("main", 6)]) == 0, "cull: settled, it covers the screen"


def test_full_coverage_hides_a_picture_whose_placement_is_not_followed() -> None:
    """An outgoing picture's placement is not followed, so it is culled only when every cell is covered: under an
    opaque object of a higher key covering the screen it draws nothing."""
    out = put(3, B, 1, 10, flags=int(g.ObjFlags.FADE_OUT_SHOWN))
    u = unit(*bg_on(0), put(2, B, 1, 10), out, put(4, A, 0, 16))
    got, _ = priced(u)
    p = got[("main", 4)]
    assert p.drawn.layers == (0, FULL_PX, 0, 0) or sorted(p.drawn.layers) == [0, 0, 0, FULL_PX], (
        "cull: a fully covered screen hides every layer below, followed or not"
    )


def test_a_same_key_layer_is_never_culled_by_its_neighbour() -> None:
    """Layers of one sort key draw in the runtime's order within it, so neither culls the other."""
    got, _ = priced(unit(*bg_on(0), put(2, A, 0, 16), put(3, A, 1, 16)))
    layers = got[("main", 3)].drawn.layers
    assert layers[1:] == (FULL_PX, FULL_PX) and layers[0] == 0, "cull: layers of one key do not cull each other"


def test_a_tween_to_the_angle_an_object_stands_at_turns_nothing() -> None:
    """An angle tween from 0 to 0 (the lowering's beside a track) rotates nothing: the object stays followed and covers
    the background; a tween to another angle turns it, and a turned picture covers nothing."""
    show = ir.op("WINDOW_SHOW", 4, fade=0, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)

    def spin(angle: int) -> ir.Op:
        return ir.op(
            "OBJ_TWEEN", 3, obj=0, props=int(g.TweenProps.ANGLE), x=0, y=0, scale=0, angle=angle, opacity=0,
            time=ir.imm(3000), curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=0, stop=0, stop_new=0,
        )  # fmt: skip

    got, _ = priced(unit(*bg_on(0), put(2, A, 0, 16), spin(0), show))
    assert bg_px(got[("main", 4)]) == 0, "cull: a tween to the angle it stands at leaves the object an occluder"
    got, _ = priced(unit(*bg_on(0), put(2, A, 0, 16), spin(4096), show))
    assert bg_px(got[("main", 4)]) == FULL_PX, "cull: a turning object is not followed"


def test_a_layer_not_followed_draws_at_most_its_alpha_crop_at_its_scale() -> None:
    """A layer whose placement the replay does not follow (an outgoing or fading-out picture, a track, a rotation)
    draws, wherever it lies, at most its alpha crop at its draw scale widened by the resampler's reach and a texel:
    the runtime draws a picture's stored crop, never the transparent rest of its frame (Check 3 item 3's real frames:
    hard-light pictures of a full-screen frame and a crop of a few pixels were priced at the screen)."""
    small = np.zeros((960, 1280), np.uint8)
    small[400:432, 600:632] = 255  # a 32-px square of source pixels in a full frame
    table = {A.identity: Alpha((600, 400, 632, 432), small[400:432, 600:632])}
    sizes = residency.Sizes(FRAMES, TABLE, TILES)
    culler = cull.Culler(FRAMES, sizes, cull.Opacity(table.get), SCREEN, COSTS.cell_px, TILES.payload_px)
    f, _ = culler._texels(A.identity, 1.0)
    side = math.ceil((32 + 2 * (cull.LOBES + 1) / f) * 3 / 8)  # canvas px of the widened crop at scale one
    got = culler.drawn([cull.Draw(A.identity, 16, None, False, FULL_PX)])
    assert got == [side * side], "cull: a layer not followed is priced at its alpha crop, not its frame's bound"
    twice = culler.drawn([cull.Draw(A.identity, 16, None, False, FULL_PX, Fraction(2))])
    assert (32 * 3 // 4) ** 2 <= twice[0] < FULL_PX, "cull: the crop scales with the layer's draw scale"
    assert culler.drawn([cull.Draw(A.identity, 16, None, False, 100)]) == [100], "cull: never above its bound"


def test_a_hard_light_picture_takes_its_source_pictures_alpha_crop() -> None:
    """A hard-light object draws its picture's hard-light asset (`hard-light::<picture>`, its two terms, ruling LR-2),
    stored at its source picture's alpha crop: the culling reads that picture's alpha for it (Check 3 item 3's real
    frames: four hard-light pictures of a full-screen frame and a crop of a few dozen texels priced at the screen)."""
    small = np.zeros((960, 1280), np.uint8)
    small[400:432, 600:632] = 255
    table = {A.identity: Alpha((600, 400, 632, 432), small[400:432, 600:632])}
    hard = f"hard-light::{A.identity}"
    frames = type("F", (), {"get": staticmethod(lambda k: FRAMES.get(A.identity if k == hard else k))})()
    sizes = residency.Sizes(frames, {**TABLE, hard: TABLE[A.identity]}, TILES)
    culler = cull.Culler(frames, sizes, cull.Opacity(table.get), SCREEN, COSTS.cell_px, TILES.payload_px)
    assert culler.drawn([cull.Draw(hard, 16, None, False, FULL_PX)])[0] < 32 * 32, (
        "cull: a hard-light asset is priced at its source picture's alpha crop"
    )
