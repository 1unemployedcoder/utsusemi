# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The per-frame display-list check (`psp.framelist`, rulings LR-39, LR-54): every frame the cost pass meets priced in
the bytes the runtime's frame writes, per unit its costliest with the message window shown and of any, the text a frame
may draw added, against one display list and gpu's list-memory spans; each check with its seeded error (R15)."""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction

from pinsets import BG, FRAMES, TABLE, TILES, A, B, obj_set, unit
from test_cost import COSTS, bg_on
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import pricing, replay, residency
from utsusemi.psp import framelist as fl
from utsusemi.psp import listbytes as lb
from utsusemi.psp import textlist as tl
from utsusemi.psp import uitext

SHOW = ir.op("WINDOW_SHOW", 3, fade=0, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)


def listed(u: ir.Unit) -> fl.Listed:
    sizes = residency.Sizes(FRAMES, TABLE, TILES)
    variants: Mapping[str, Mapping[tuple[str, int], str]] = {}
    pins = residency.Pins({"main": u.body}, {}, variants, [sizes])
    c = fl.Listed({"main": u}, pins, (FRAMES, sizes), frozenset(), COSTS)
    replay.explore({"main": u}, ["main"], {}, c)
    return c


def test_a_background_frame_takes_the_frames_start_and_its_tiles_strips() -> None:
    """A background at canvas scale (480 x 360, cut to 480 x 272) over 126-texel tiles: 4 x 3 tiles in view, each a bind
    and one piece of its strips (57 of 32 px: 15 across each of three tile rows and one per tile edge), the layer's
    modulation, blend and palette, the frame's start, clear and finish (seeded: the strips counted per tile alone)."""
    got = listed(unit(*bg_on(1)))
    tiles = 12 * (fl.BIND + lb.JUMP + lb.DRAW) + 57 * lb.SPRITE_FINE
    assert fl.FRAME == 204 and tiles == 3000
    assert got.lists["main"].any[:2] == (fl.FRAME + fl.LAYER + fl.PALETTE + tiles, 1)
    assert got.lists["main"].window == (0, 0, -1), "a frame without the window counted as one with it"


def test_a_swaying_object_takes_a_piece_per_sway_row() -> None:
    """SWAY (render_draw.c): a swaying picture's tile draws a sprite per run of screen rows its skew moves alike, at
    most one per sway row on the screen plus one, gathered sixteen a draw (us_gpu_sprites_fine, ruling LR-67); every
    tile column in range (seeded: the sway not followed; each run a draw of its own 32-px strips)."""
    plain = unit(*bg_on(1), obj_set(2, A), SHOW)
    sway = ir.op("SWAY", 4, obj=0, period=60, amplitude=1 << 16, speed=1 << 16, tick=16, ramp=0, unit=6)
    swaying = unit(*bg_on(1), obj_set(2, A), sway, SHOW)  # the window's frame draws the sway
    before, after = listed(plain).lists["main"].window[0], listed(swaying).lists["main"].window[0]
    b = fl.Box(480, 272, Fraction(126), 4, 3)
    runs = 126 // 6 + 1  # a tile's 126 rows over sway rows of 6 px
    assert after - before == fl.tiles(b, Fraction(6))[0] - fl.tiles(b)[0], "a sway's pieces not counted"
    assert fl.tiles(b, Fraction(6))[1] == 4 * 3 * runs
    batched = fl.BIND + -(-runs // fl.SWAY_RUN) * (lb.JUMP + lb.DRAW) + runs * lb.SPRITE_FINE
    assert fl.tiles(b, Fraction(6))[0] == 4 * 3 * batched, "a sway's row strips not gathered into draws of sixteen"


def test_the_check_adds_the_text_and_fails_a_frame_over_the_list_or_the_spans() -> None:
    """`check`: with the window shown a unit's largest window page, its largest choice's lines, a notice and the mode
    mark are added to render's bytes; a frame over one display list, or over gpu's 64 list-memory spans, fails with its
    unit's hash and site (seeded: a frame one byte over, a frame of 64 spans with its text)."""
    pages = tl.Pages({"main": {"adv": 30_000, "choice": 2_000}}, 1_000, 0)
    lists = {"main": (3, 0)}
    words, spans = fl.text("main", pages, lists)
    assert words == 30_000 + 3 * (2_000 + fl.TEXT_RUN) + 2 * (1_000 + fl.TEXT_RUN) and spans == 1 + 3 + 2
    fits = fl.check({"main": ((lb.LIST - words, 10, 0x40), (0, 0, -1))}, pages, lists)
    assert fits.most == lb.LIST, "the window's text not added to render's bytes"
    assert fits.over == () and fl.failures(fits) == []
    over = fl.check({"main": ((lb.LIST - words + 1, 10, 0x40), (0, 0, -1))}, pages, lists)
    assert [(u, src) for u, src, _, _ in over.over] == [("main", 0x40)], "a frame over the list passes"
    assert len(fl.failures(over)) == 1 and "display list" in fl.failures(over)[0] and "main" not in fl.failures(over)[0]
    many = fl.check({"main": ((0, fl.SPANS - spans + 1, 0x41), (0, 0, -1))}, pages, lists)
    assert [src for _, src, _, _ in many.over] == [0x41], "a frame over gpu's spans passes"


def test_a_ui_list_draws_the_rows_it_shows() -> None:
    """A ui list shows as many buttons as fit the screen within its margins and scrolls the rest (ui_list.c
    us_ui_list_rows: 9 with runtime.ui.params.choice's geometry), so a CHOICE of 60 options draws 9 option lines, and
    MENU's screen draws its buttons shown, each an interface text, over any frame (render's worst frame included),
    with a notice and the mode mark; seeded: every option charged; MENU's buttons not charged (the 60-option choice of
    record 318's unit, priced as 60 lines, took 469 444 bytes and 68 spans)."""
    rows = uitext.list_rows()
    assert rows == (272 - 2 * 12 + 4) // (18 + 2 * 3 + 4) == 9
    dst = ir.Val(g.ValKind.LWORK, 0)
    names = ("open_yields", "fade", "lead", "tail", "show_fade", "show_lead", "show_tail", "options_fade",
             "options_lead", "options_tail", "close_hold", "close_tail")  # fmt: skip
    waits: dict[str, ir.Value] = dict.fromkeys(names, 0)
    many = ir.op("CHOICE", 1, dst=dst, **waits, count=60, options=tuple(ir.TextRef(f"o{i}") for i in range(60)))
    two = ir.op("CHOICE", 2, dst=dst, **waits, count=2, options=(ir.TextRef("a"), ir.TextRef("b")))
    menu = ir.op("MENU", 3, menu=ir.AssetRef("M"), dst=dst)
    units = [ir.Unit("long", "0" * 16, (many, two)), ir.Unit("menu", "1" * 16, (menu,)), ir.Unit("none", "2" * 16, ())]
    lists = fl.list_lines(units)
    assert lists["long"] == (rows, 0), "a choice charged for options its list does not show"
    assert lists["menu"] == (0, rows), "MENU's screen not charged"
    assert "none" not in lists
    pages = tl.Pages({"long": {"adv": 30_000, "choice": 5_000}, "menu": {"adv": 30_000}}, 1_000, 0)
    words, spans = fl.text("long", pages, lists)
    # a notice and the mode mark: an interface text each (ui_sys.c, ui.c)
    assert words == 30_000 + rows * (5_000 + fl.TEXT_RUN) + 2 * (1_000 + fl.TEXT_RUN) and spans == 1 + rows + 2
    menu_words, menu_spans = fl.ui_text("menu", pages, lists)
    assert menu_words == (rows + 2) * (1_000 + fl.TEXT_RUN) and menu_spans == rows + 2
    worst = fl.check({"menu": ((0, 0, -1), (lb.LIST - menu_words + 1, 1, 0x50))}, pages, lists)
    assert [src for _, src, _, _ in worst.over] == [0x50], "MENU's screen not added to render's worst frame"


def test_cost_json_rows_carry_placements_and_pass_parameters() -> None:
    """Ruling LR-50 (Check 3 item 3's replay): a frame's row carries per picture its draw scale and screen rectangle
    at its placement, and the passes' parameters (the filter's kind, the window's style, the blur's width and factor
    shift; none where the frame runs no such pass); seeded: an object moved 40 px reported at the origin."""
    from test_cull import alphas, put
    from utsusemi.cli import cost as cli_cost
    from utsusemi.ir import cull, draws

    show = ir.op("WINDOW_SHOW", 5, fade=0, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)
    filt = ir.op("FILTER", 4, kind=2, color=0, strength=256, time=0, curve=ir.CurveRef("c"))
    u = unit(*bg_on(1), put(2, A, 0, 16, x=40 * 16), filt, show)  # x in sixteenths of a canvas px
    sizes = residency.Sizes(FRAMES, TABLE, TILES)
    pins = residency.Pins({"main": u.body}, {}, {}, [sizes])
    culler = cull.Culler(FRAMES, sizes, cull.Opacity(alphas().get), (480, 272), COSTS.cell_px, TILES.payload_px)
    geo = (draws.Draws({"main": u.body}, {}, {}, (480, 272)), culler)
    c = fl.Listed({"main": u}, pins, (FRAMES, sizes), frozenset(), COSTS, geo)
    replay.explore({"main": u}, ["main"], {}, c)
    res = pricing.finish(c)
    _, st = res.worst[("main", 5)]
    row = cli_cost._placed(c, st, res)
    assert row["pass_parameters"] == {
        "blur": None, "filter_kind": 2, "window_style": 0, "rule_mask": None, "lights_interval_ms": None,
    }  # fmt: skip
    placed = row["placements"]
    assert isinstance(placed, list) and len(placed) == 2
    assert placed[0] == {"scale": 1.0, "rects": [[0, 0, 480, 360]]}  # the background at canvas scale
    obj = placed[1]
    assert isinstance(obj, dict) and obj["scale"] == 1.0
    assert obj["rects"] == [[40, 0, 520, 360]], "an object's placement not reported at its position"


def test_an_object_draws_at_most_one_outgoing_picture() -> None:
    """The scene holds per object its picture and one outgoing layer (scene.h, ADR-0043), and the background the
    picture a change fades from: of the pictures the cost pass's working set keeps until a wait, a frame is priced with
    the costliest outgoing one per object and one previous background (seeded: every one)."""
    from utsusemi.ir import cost

    c = listed(unit(*bg_on(1), obj_set(2, A), SHOW))
    key = next(iter(c.seen.values())).key
    px = 480 * 272

    def priced(*layers: cost.Layer) -> int:
        return c.render(key, cost.Stack(tuple(layers), (), ()), {}, frozenset())[0]

    obj, out_a, out_b = (cost.Layer("object", A.identity, px, obj=0), cost.Layer("fading", A.identity, px, obj=0,
                         followed=False), cost.Layer("fading", B.identity, px, obj=0, followed=False))  # fmt: skip
    assert priced(obj, out_b, out_a) == priced(obj, out_a), "a second outgoing picture of one object priced"
    bg, old_a, old_b = (cost.Layer("background", BG.identity, px), cost.Layer("background", A.identity, px,
                        followed=False), cost.Layer("background", B.identity, px, followed=False))  # fmt: skip
    assert priced(bg, old_a, old_b) == priced(bg, old_a) > priced(bg), "a second previous background priced"


def test_a_rotated_picture_draws_the_tiles_that_can_meet_the_screen() -> None:
    """A rotated picture (render_draw.c) binds and fans each tile whose rotated square meets the screen: of a large
    variant, at most the lattice points of the screen grown by half a tile's diagonal (area, half the perimeter and
    one); seeded: every tile of the variant priced."""
    big = fl.Box(480, 272, Fraction(126), 40, 30)
    n = fl.turned_tiles(Fraction(126))
    assert n == 28  # 4 x 3 tiles cover the screen unrotated; a turn of 126 px tiles meets at most 28
    assert fl.tiles(big, turned=True) == (n * (fl.BIND + fl.FAN), n), "every tile of a rotated variant priced"
    small = fl.Box(100, 100, Fraction(126), 1, 1)
    assert fl.tiles(small, turned=True) == (fl.BIND + fl.FAN, 1)


def test_a_swaying_cross_fade_is_priced_as_class_x() -> None:
    """A swaying picture's cross-fade draws as class X whatever its pair (render_plan.c composite_pair: identical
    alpha no longer holds), so its frame is priced as two swaying pictures, not class C's passes (seeded: the pair's
    class)."""
    from utsusemi.ir import cost

    c = listed(unit(*bg_on(1), obj_set(2, A), SHOW))
    key = next(iter(c.seen.values())).key
    pair = ir.Pair(ir.AssetRef(B.identity), ir.AssetRef(A.identity), cost.C, (0, 0, 4, 4))
    c.pairs["main"] = {(B.identity, A.identity): pair}
    st = cost.Stack((), (cost.Fade("main", B.identity, A.identity, 480 * 272, 1000, 0),), ())
    swaying = c.render(key, st, {0: 6}, frozenset())[0]
    plain = c.render(key, st, {}, frozenset())[0]
    old, new = c.box(B.identity, Fraction(1)), c.box(A.identity, Fraction(1))
    x = fl.FRAME + 2 * (fl.LAYER + fl.PALETTE) + fl.tiles(old, Fraction(6))[0] + fl.tiles(new, Fraction(6))[0]
    assert swaying == x, "a swaying cross-fade priced by its pair's class"
    assert plain > fl.FRAME + 2 * (fl.LAYER + fl.PALETTE) + fl.tiles(old)[0] + fl.tiles(new)[0]  # class C's passes
