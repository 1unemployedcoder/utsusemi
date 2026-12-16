# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The crop chain (ADR-0020, resources.md section 5, rulings W4-R16 and W4-R18 item 2): a picture whose variants do not
fit beside a frame's working set stores each level of its chain as the region the frames drawing from that level show;
the geometry of a draw (the camera's window through the scene transform into a layer's picture) cross-checked with the
frame-review compositor's own mapping (`ir.compose`) at every frame of a motion, across a level boundary too; a shake's
offset; INV-GPU-6 over a crop chain with its seeded error (a crop that misses what a frame shows), and the working
set's blocks of a cropped level (INV-MEM-3's input)."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from utsusemi.gen import ops as g
from utsusemi.ir import compose, crop, draws, replay, residency, scale
from utsusemi.ir import model as ir
from utsusemi.ir.placement import Place
from utsusemi.ir.target import Tiles

ONE = 1 << 16
SUB = 16
BIG = ir.AssetRef(f"src:p/big:{'0' * 16}")
FRAME = (1920, 1440)  # source px: 720 x 540 at canvas scale
TILES = Tiles(65536, 126)
LIMIT = 100  # the pool of these tests: the 5/2 variant (165 blocks) does not fit
SCREEN = (480, 272)
CURVE = ir.CurveRef("c")
ORIGIN = (360 * SUB, 270 * SUB)


def blocks(scale_: Fraction) -> int:
    k = Fraction(3, 8) * scale_
    return TILES.blocks(-(-FRAME[0] * k.numerator // k.denominator), -(-FRAME[1] * k.numerator // k.denominator))


def fits(picture: str, scale_: Fraction) -> bool:
    assert picture == BIG.identity
    return blocks(scale_) <= LIMIT


def obj_set(n: int, sc: int, x: int, y: int) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=0, asset=BIG, x=x, y=y, scale=sc, angle=0, origin_x=ORIGIN[0], origin_y=ORIGIN[1],
        opacity=256, key=16, blend=0, fade=0, flags=0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def tween(n: int, sc: int, x: int, y: int) -> ir.Op:
    props = int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE)
    return ir.op(
        "OBJ_TWEEN", n, obj=0, props=props, x=x, y=y, scale=sc, angle=0, opacity=0, time=ir.imm(500),
        curve_move=CURVE, curve_rot=CURVE, flags=0, stop=0, stop_new=0,
    )  # fmt: skip


def camera(n: int, y: int, sc: int = ONE) -> ir.Op:
    return ir.op("CAMERA", n, y=y * SUB, scale=sc, time=0, curve=CURVE, flags=0)


def wait(n: int) -> ir.Op:
    return ir.op("WAIT", n, time=10, flags=0)


def shake(n: int, amplitude: int, unit: int) -> ir.Op:
    return ir.op(
        "SHAKE", n, target=0, amplitude=amplitude, segment=ir.imm(2), tick=16, decay=0, angle=0, spread=0, count=4,
        unit=unit, distance=0, seed=1, flags=0,
    )  # fmt: skip


SCENE_OPS = (
    camera(1, 44),
    obj_set(2, ONE, 240 * SUB, 180 * SUB),  # at canvas scale, centred: level 1 (5/4)
    wait(3),
    obj_set(4, 5 * ONE // 2, 100 * SUB, 400 * SUB),  # magnified: 5/2, off-centre: level 0
    wait(5),
    tween(6, 2 * ONE, 300 * SUB, 250 * SUB),  # 5/2 to 2, moving: level 0 throughout
    wait(7),
)


def walk(
    body: tuple[ir.Item, ...], watched: dict[str, tuple[tuple[Fraction, ...], tuple[int, int]]] | None
) -> draws.Draws:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 999)))
    d = draws.Draws({"main": u.body}, {}, watched, SCREEN)
    replay.explore({"main": u}, ["main"], {}, d)
    return d


def chained(body: tuple[ir.Item, ...] = SCENE_OPS) -> tuple[draws.Draws, dict[str, scale.Stored], draws.Draws]:
    """The table with BIG's crop chain (its variant at its stored scale does not fit: `cli.scale`'s trigger)."""
    d = walk(body, None)
    table = scale.stored(d.seen)
    assert not fits(BIG.identity, table[BIG.identity].scale)
    shown = walk(body, {BIG.identity: (table[BIG.identity].chain, FRAME)})
    return d, scale.with_crops(table, shown.regions, {BIG.identity: FRAME}), shown


def visible(place: Place, cam_y: int, scene: compose.Xform = (None, None, ONE, ONE)) -> crop.Box:
    """What the compositor's own mapping (`ir.compose`, every canvas pixel's centre back to the picture's pixels)
    shows of the picture in the camera's window (rows cam_y .. cam_y + 272): its box in source pixels."""
    img = np.empty((FRAME[1], FRAME[0], 4), dtype=np.uint8)
    xs, ys = compose._layer_coords(compose.Layer(BIG.identity, place, (None, None, ONE, ONE)), img, scene)
    rows = slice(cam_y, cam_y + SCREEN[1])
    xs, ys = xs[rows], ys[rows]
    inside = (xs >= 0) & (ys >= 0) & (xs < FRAME[0]) & (ys < FRAME[1])
    return (
        Fraction(float(xs[inside].min())),
        Fraction(float(ys[inside].min())),
        Fraction(float(xs[inside].max())),
        Fraction(float(ys[inside].max())),
    )


def region_of(t: scale.Stored, k: int) -> tuple[int, int, int, int]:
    reg = t.region(k)
    return (0, 0, *FRAME) if reg is None else reg


def frames_inside(t: scale.Stored, start: Place, end: Place, steps: int = 32) -> list[Fraction]:
    """The progresses of a motion's frames (anchor and scale lerped by one progress) whose view lies outside the crop
    of the level its scale selects."""
    out = []
    for f in (Fraction(k, steps) for k in range(steps + 1)):
        p = Place(
            round(start.x + (end.x - start.x) * f), round(start.y + (end.y - start.y) * f),
            round(start.scale + (end.scale - start.scale) * f), 0, *ORIGIN,
        )  # fmt: skip
        k = scale.level(t.chain, Fraction(p.scale, ONE))
        if not crop.inside(visible(p, 44), region_of(t, k)):
            out.append(f)
    return out


def test_a_picture_whose_variant_does_not_fit_stores_each_level_as_what_its_frames_show() -> None:
    """ADR-0020 (ruling W4-R18 item 2): the usual chain (5/2, 5/4), each level cropped to its frames: the magnified
    draws' level 0 and the canvas-scale draw's level 1 (the camera shows 480 x 272 of its 720 x 540)."""
    d, table, _ = chained()
    t = table[BIG.identity]
    assert (t.scale, t.chain, t.largest) == (Fraction(5, 2), (Fraction(5, 2), Fraction(5, 4)), Fraction(5, 2))
    r0, r1 = t.regions
    assert r0 is not None and r1 is not None and r0[2] < FRAME[0] and r1[2] < FRAME[0]
    assert scale.check(d.seen, table) != []  # without what the frames show, no crop can be proven to hold them
    assert scale.stored(d.seen)[BIG.identity].regions == ()  # no crop chain without the trigger


def test_inv_gpu_6_holds_for_a_crop_chain_and_fails_on_a_crop_that_misses_what_a_frame_shows() -> None:
    """INV-GPU-6: each level holds what the frames drawing from it show; a seed (R15): level 0's region moved by a few
    pixels misses part of a frame."""
    d, table, shown = chained()
    assert scale.check(d.seen, table, shown.regions, shown.sites) == []
    t = table[BIG.identity]
    x, y, w, h = region_of(t, 0)
    moved = {BIG.identity: scale.Stored(t.picture, t.scale, t.chain, t.largest, t.smallest,
                                        ((x + 8, y, w, h), t.regions[1]))}  # fmt: skip
    got = scale.check(d.seen, moved, shown.regions, shown.sites)
    assert [v.why for v in got] == ["shows a part outside its level's crop"] and got[0].site == scale.Site("main", 4)


def test_the_crop_holds_what_the_compositor_shows_at_every_frame_of_a_magnified_motion() -> None:
    """The geometry against `ir.compose`'s own mapping: frames along the tween (its anchor and scale lerped by one
    progress) all inside level 0's region, widened by the lobes only."""
    _, table, _ = chained()
    t = table[BIG.identity]
    start = Place(100 * SUB, 400 * SUB, 5 * ONE // 2, 0, *ORIGIN)
    end = Place(300 * SUB, 250 * SUB, 2 * ONE, 0, *ORIGIN)
    assert frames_inside(t, start, end, 8) == []
    region = region_of(t, 0)
    u = visible(start, 44)
    for b in (visible(Place(round(start.x + (end.x - start.x) * f), round(start.y + (end.y - start.y) * f),
                            round(start.scale + (end.scale - start.scale) * f), 0, *ORIGIN), 44)
              for f in (Fraction(k, 8) for k in range(1, 9))):  # fmt: skip
        u = crop.hull(u, b)
    margin = 4 + 1  # the lobes at 5/2 (3 texels: 3.2 source px, rounded up) and the pixel-centre slack
    assert u[0] - margin <= region[0] <= u[0] - 4 and u[2] + 4 <= region[0] + region[2] <= u[2] + margin + 1
    assert u[1] - margin <= region[1] <= u[1] - 4 and u[3] + 4 <= region[1] + region[3] <= u[3] + margin + 1


def test_a_zoom_across_a_level_boundary_draws_each_frame_from_the_crop_of_its_level() -> None:
    """Ruling W4-R18 item 2: a tween from canvas scale to 5/2 that moves its anchor crosses the boundary at 5/4; the
    frames up to it draw from level 1, the ones beyond from level 0, each inside its level's crop (the compositor's
    mapping at 33 progresses). A seed (R15): without the frames at the boundary, level 0's crop holds only the
    tween's far end and the frames just beyond the boundary fall outside it."""
    body = (camera(1, 44), obj_set(2, ONE, 240 * SUB, 180 * SUB), wait(3), tween(4, 5 * ONE // 2, 100 * SUB, 300 * SUB))
    _, table, _ = chained(body)
    t = table[BIG.identity]
    start, end = Place(240 * SUB, 180 * SUB, ONE, 0, *ORIGIN), Place(100 * SUB, 300 * SUB, 5 * ONE // 2, 0, *ORIGIN)
    assert frames_inside(t, start, end) == []
    saved = draws.Draws._between
    try:
        draws.Draws._between = lambda *_a, **_k: None  # type: ignore[method-assign]
        _, seeded, _ = chained(body)
    finally:
        draws.Draws._between = saved  # type: ignore[method-assign]
    missed = frames_inside(seeded[BIG.identity], start, end)
    assert missed and all(scale.level(t.chain, 1 + Fraction(3, 2) * f) == 0 for f in missed)  # beyond the boundary


def test_a_level_whose_frames_show_the_whole_picture_stays_whole() -> None:
    """A draw at half canvas scale shows the whole picture: its level (5/8) stays whole, as does the level no frame
    draws from (5/4), the magnified draw's level 0 is cropped; a picture all of whose levels are whole keeps no crop
    chain."""
    body = (
        camera(1, 44),
        obj_set(2, ONE // 2, 240 * SUB, 180 * SUB),
        wait(3),
        obj_set(4, 5 * ONE // 2, 100 * SUB, 400 * SUB),
    )
    d = walk(body, None)
    table = scale.stored(d.seen)
    shown = walk(body, {BIG.identity: (table[BIG.identity].chain, FRAME)})
    t = scale.with_crops(table, shown.regions, {BIG.identity: FRAME})[BIG.identity]
    assert t.chain == (Fraction(5, 2), Fraction(5, 4), Fraction(5, 8)) and sorted(shown.regions[BIG.identity]) == [0, 2]
    assert t.regions[0] is not None and t.regions[1:] == (None, None)
    whole = {BIG.identity: {k: crop.whole(FRAME) for k in range(len(t.chain))}}
    assert scale.with_crops(table, whole, {BIG.identity: FRAME})[BIG.identity].regions == ()


def test_a_shake_widens_what_its_frames_show_by_its_offset() -> None:
    """SHAKE's offset (amplitude units of `unit` px, after the layer's scale) widens the view at 5/2 by
    3 * 32 px / (5/2 * 6 px per source pixel) = 6.4 source px each way; a depth shake gives the whole picture."""
    plain = (camera(1, 44), obj_set(2, 5 * ONE // 2, 100 * SUB, 400 * SUB), wait(3))
    shaken = (*plain[:2], shake(3, 3, 32), wait(4))
    a = walk(plain, {BIG.identity: ((Fraction(5, 2),), FRAME)}).regions[BIG.identity][0]
    b = walk(shaken, {BIG.identity: ((Fraction(5, 2),), FRAME)}).regions[BIG.identity][0]
    d = Fraction(3 * 32) / (Fraction(5, 2) * 6)
    assert b == (a[0] - d, a[1] - d, a[2] + d, a[3] + d) or b == crop.clipped(
        (a[0] - d, a[1] - d, a[2] + d, a[3] + d), FRAME
    )
    depth = ir.op(
        "SHAKE", 3, target=0, amplitude=3, segment=ir.imm(2), tick=16, decay=0, angle=0, spread=0, count=4, unit=32,
        distance=640, seed=1, flags=int(g.ShakeFlags.DEPTH),
    )  # fmt: skip
    got = walk((*plain[:2], depth, wait(4)), {BIG.identity: ((Fraction(5, 2),), FRAME)}).regions[BIG.identity]
    assert got[0] == crop.whole(FRAME)


def test_a_background_shake_widens_what_its_frames_show() -> None:
    """The critic's blind class E3 (record 220): a shake of the background widens the part of a cropped background its
    frames show by its offset, as an object's does (a magnified background at the canvas centre; an offset of 200 units
    of 32 px reaches past what its first draw at canvas scale shows)."""
    xf = ir.op(
        "XFORM", 2, target=int(g.Target.BACKGROUND), x=240 * SUB, y=180 * SUB, scale=5 * ONE // 2,
        scale_y=5 * ONE // 2, time=0, curve_move=CURVE, curve_scale=CURVE, flags=0,
    )  # fmt: skip
    plain = (ir.op("BG_FADE", 1, asset=BIG, time=0, curve=CURVE), xf, wait(3))
    bg_shake = ir.op(
        "SHAKE", 3, target=int(g.Target.BACKGROUND), amplitude=200, segment=ir.imm(2), tick=16, decay=0, angle=0,
        spread=0, count=4, unit=32, distance=0, seed=1, flags=0,
    )  # fmt: skip
    watched: dict[str, tuple[tuple[Fraction, ...], tuple[int, int]]] = {BIG.identity: ((Fraction(5, 2),), FRAME)}
    a = walk(plain, watched).regions[BIG.identity][0]
    b = walk((*plain[:2], bg_shake, wait(4)), watched).regions[BIG.identity][0]
    assert a is not None and b is not None
    assert b != a and b[0] <= a[0] and b[1] <= a[1] and b[2] >= a[2] and b[3] >= a[3], (
        f"E3: a background shake must widen what its frames show, got {b} for {a}"
    )


def test_the_window_follows_the_camera_and_fit_shows_the_whole_canvas() -> None:
    want = tuple(Fraction(v) for v in (0, 44 * SUB, 480 * SUB, (44 + 272) * SUB))
    assert crop.window(44 * SUB, Fraction(1), SCREEN) == want
    fit = Fraction((272 << 16) // 360, ONE)
    x0, y0, x1, y1 = crop.window(0, fit, SCREEN)
    assert (x0, y0, x1, y1) == (Fraction(0), Fraction(0), Fraction(480 * SUB), Fraction(360 * SUB))


def test_a_background_and_a_scene_transform_map_as_the_compositor_maps_them() -> None:
    """The background's point at the canvas centre, scaled about it, under a scene transform: `ir.crop.shown` equals
    the compositor's mapping of the window's edges (its pixel centres lie half a pixel inside)."""
    scene: compose.Xform = (200 * SUB, 150 * SUB, 3 * ONE // 2, 3 * ONE // 2)
    layer = crop.Layer(False, 500 * SUB, 300 * SUB, (0, 0), (Fraction(2), Fraction(2)), FRAME)
    view = crop.window(0, Fraction(1), SCREEN)
    got = crop.shown(view, ((scene[0], scene[1]), (Fraction(3, 2), Fraction(3, 2))), layer)
    img = np.empty((FRAME[1], FRAME[0], 4), dtype=np.uint8)
    xs, ys = compose._layer_coords(compose.Layer(BIG.identity, None, (500 * SUB, 300 * SUB, 2 * ONE, 2 * ONE)), img,
                                   scene)  # fmt: skip
    xs, ys = xs[: SCREEN[1]], ys[: SCREEN[1]]
    half = Fraction(1, 2) / (Fraction(3, 2) * 2) * Fraction(8, 3)  # half a canvas pixel in source px
    for edge, want in zip(got, (xs.min(), ys.min(), xs.max(), ys.max()), strict=True):
        assert abs(float(edge) - float(want)) == pytest.approx(float(half))


def test_the_working_set_counts_a_cropped_levels_blocks_where_a_draw_selects_it() -> None:
    """INV-MEM-3's input: a draw at 5/2 pins level 0's crop (its region at 5/2, as 8888 tiles), a draw at canvas scale
    level 1's; the card holds both crops."""
    _, table, _ = chained()
    t = table[BIG.identity]

    class Frames:
        def get(self, identity: str) -> residency.Frame | None:
            return residency.Frame(*FRAME) if identity == BIG.identity else None

    sizes = residency.Sizes(Frames(), table, TILES)
    want = []
    for k, v in enumerate(t.chain):
        r = region_of(t, k)
        q = Fraction(3, 8) * v
        want.append(TILES.blocks(-(-r[2] * q.numerator // q.denominator), -(-r[3] * q.numerator // q.denominator)))
    keys = [crop.key(BIG.identity, region_of(t, k), k) for k in range(2)]
    assert sizes.drawn(BIG.identity, (Fraction(5, 2), Fraction(5, 2))) == [(keys[0], want[0])]
    assert sizes.drawn(BIG.identity, (Fraction(1), Fraction(1))) == [(keys[1], want[1])]
    assert sizes.drawn(BIG.identity, (Fraction(1), Fraction(2))) == [(keys[0], want[0]), (keys[1], want[1])]
    assert want[0] < blocks(Fraction(5, 2)) and sizes.card(BIG.identity) == sum(want)
    r = region_of(t, 1)
    assert keys[1] == f"crop:{r[0]},{r[1]},{r[2]},{r[3]},1:{BIG.identity}"


def test_a_cropped_level_needs_a_frame_and_a_region_inside_its_picture() -> None:
    with pytest.raises(crop.CropError):
        crop.region([], FRAME, Fraction(1))
    outside = crop.clipped((Fraction(FRAME[0] + 50), Fraction(0), Fraction(FRAME[0] + 90), Fraction(10)), FRAME)
    with pytest.raises(crop.CropError):
        crop.region([outside], FRAME, Fraction(1))
    some = (Fraction(100), Fraction(100), Fraction(200), Fraction(150))
    reg = crop.region([outside, some], FRAME, Fraction(1))  # a frame that shows nothing of it adds nothing
    assert reg == (92, 92, 116, 66) and crop.inside(outside, reg) and crop.inside(some, reg)


def test_a_transforms_tween_shows_its_frames_between_either_ends_point_and_scales() -> None:
    """XFORM runs its point and its scales on curves of their own (`curve_move`, `curve_scale`): a frame may show the
    new point at the old scale, so each level holds the views of either end's point with either end's scales and, at
    a level boundary, either end's point (checked against the compositor's mapping at independent progresses)."""
    bg = (
        ir.op("BG_FADE", 1, asset=BIG, time=0, curve=CURVE),
        ir.op("XFORM", 2, target=int(g.Target.BACKGROUND), x=200 * SUB, y=150 * SUB, scale=ONE, scale_y=ONE,
              time=0, curve_move=CURVE, curve_scale=CURVE, flags=0),
        ir.op("XFORM", 3, target=int(g.Target.BACKGROUND), x=520 * SUB, y=390 * SUB, scale=5 * ONE // 2,
              scale_y=5 * ONE // 2, time=500, curve_move=CURVE, curve_scale=CURVE, flags=0),
    )  # fmt: skip
    d, table, shown = chained(bg)
    assert scale.check(d.seen, table, shown.regions, shown.sites) == []
    t = table[BIG.identity]
    assert t.chain == (Fraction(5, 2), Fraction(5, 4)) and t.regions[0] is not None
    img = np.empty((FRAME[1], FRAME[0], 4), dtype=np.uint8)
    for c1 in (Fraction(k, 6) for k in range(7)):
        for c2 in (Fraction(k, 12) for k in range(13)):
            x, y = round((200 + 320 * c1) * SUB), round((150 + 240 * c1) * SUB)
            sc = 1 + Fraction(3, 2) * c2
            xs, ys = compose._layer_coords(
                compose.Layer(BIG.identity, None, (x, y, round(sc * ONE), round(sc * ONE))), img, (None, None, ONE, ONE)
            )
            xs, ys = xs[: SCREEN[1]], ys[: SCREEN[1]]  # the camera at 0
            box = (
                Fraction(float(xs.min())),
                Fraction(float(ys.min())),
                Fraction(float(xs.max())),
                Fraction(float(ys.max())),
            )
            k = scale.level(t.chain, sc)
            assert crop.inside(crop.clipped(box, FRAME), region_of(t, k)), (c1, c2)


def test_a_crop_chain_feedback_that_does_not_settle_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The critic's blind class E5 (record 220): pass 9 feeds the pictures pinned where INV-MEM-3 fails back to pass 6
    once (ruling W4-R19); a second round that names a picture the first did not fails the build, one that names none
    new does not (the passes stubbed: only the feedback loop of `cli.timeline.memory_passes` runs)."""
    from types import SimpleNamespace

    from utsusemi.cli import cost as cli_cost
    from utsusemi.cli import preload as cli_preload
    from utsusemi.cli import prerender as cli_prerender
    from utsusemi.cli import route as cli_route
    from utsusemi.cli import scale as cli_scale
    from utsusemi.cli import timeline as cli_timeline
    from utsusemi.cli import xfade as cli_xfade

    rounds: list[frozenset[str]] = []

    def crowd(names: list[frozenset[str]]) -> None:
        def run(
            game: object, layouts: object, *_: object
        ) -> tuple[object, dict[str, int], list[str], frozenset[str], None]:
            rounds.append(names[len(rounds)])
            return layouts, {}, [], names[len(rounds) - 1], None

        monkeypatch.setattr(cli_preload, "run", run)

    monkeypatch.setattr(cli_preload, "sizing", lambda *_: None)
    monkeypatch.setattr(cli_preload, "min_reading", lambda *_: None)
    monkeypatch.setattr(cli_timeline, "planning_pacing", lambda *_: None)
    monkeypatch.setattr(cli_scale, "run", lambda *_: ({}, [], {}, {}, {}))
    monkeypatch.setattr(cli_xfade, "finish", lambda layouts, *_: (layouts, {}, []))
    monkeypatch.setattr(cli_prerender, "run", lambda game, layouts, *_: (layouts, {}, [], frozenset()))
    monkeypatch.setattr(cli_route, "prepare", lambda *_: (None, []))
    monkeypatch.setattr(cli_cost, "run", lambda game, layouts, *_: (layouts, {}, [], {}))
    game, resolvers, inputs = (
        SimpleNamespace(),
        (None, None),
        (None, SimpleNamespace(groups={}, alphas=None, klasses={}), None),
    )
    crowd([frozenset({"a"}), frozenset({"a"})])
    _, _, bad, _ = cli_timeline.memory_passes(game, {}, resolvers, tmp_path, inputs)  # type: ignore[arg-type]
    assert bad == [] and len(rounds) == 2
    rounds.clear()
    crowd([frozenset({"a"}), frozenset({"a", "b"})])
    _, _, bad, _ = cli_timeline.memory_passes(game, {}, resolvers, tmp_path, inputs)  # type: ignore[arg-type]
    assert any("did not settle" in b for b in bad), f"E5: an unsettled crop chain fails the build, got {bad}"
