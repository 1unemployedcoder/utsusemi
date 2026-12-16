# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 8's cross-fades (render.md section 9, ADR-0030, analysis note A-2 section 3.2): the pairs on every path of the
whole-game replay (chaining, an old picture that differs by path, a staged fade at its batch), class G or C by the
alpha in the pair's common frame (the union of both alpha crops aligned at their origins), the partner groups, the
class-C box in swizzle blocks at the stored scale widened by the resampler's lobes, the pair tables, and the checks
with their seeded errors (R15): a pair with different alpha classified G, a box that misses a differing pixel, a box the
table's fields cannot hold."""

from __future__ import annotations

import math
from dataclasses import replace
from fractions import Fraction

import numpy as np

from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import replay, xfade
from utsusemi.ir.scale import Stored
from utsusemi.psp import target as tg

ONE = 1 << 16
CURVE = ir.CurveRef("c")
A, B, C = (ir.AssetRef(f"src:p/{n}:{'0' * 16}") for n in ("a", "b", "c"))
LW = g.ValKind.LWORK
PX = 6  # px per source pixel: 16 subpixels x 3/8


def obj_set(n: int, asset: ir.AssetRef, ox: int = 0, oy: int = 0, flags: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=0, asset=asset, x=0, y=0, scale=ONE, angle=0, origin_x=ox, origin_y=oy, opacity=256,
        key=20, blend=0, fade=0, flags=flags, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def cross(n: int, asset: ir.AssetRef, ox: int = 0, oy: int = 0, flags: int = int(g.ObjFlags.STAGED)) -> ir.Op:
    return ir.op("OBJ_XFADE", n, obj=0, asset=asset, origin_x=ox, origin_y=oy, time=500, flags=flags)


def commit_now(n: int) -> ir.Op:
    return ir.op("COMMIT_NOW", n, flags=0, tail=0)


def unit(*body: ir.Item) -> ir.Unit:
    return ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 999)))


def pairs(u: ir.Unit) -> xfade.Pairs:
    w = xfade.Pairs({"main": u.body})
    replay.explore({"main": u}, ["main"], {}, w)
    return w


def picture(w: int, h: int, alpha: int = 255, hole: tuple[int, int] | None = None) -> np.ndarray:
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., 3] = alpha
    if hole is not None:
        rgba[hole[1], hole[0], 3] = 0
    return rgba


def loader(pics: dict[str, np.ndarray]) -> xfade.Alphas:
    return xfade.Alphas(pics.get)


# ---- the pairs ----------------------------------------------------------------------------------------------------


def test_a_staged_cross_fade_pairs_at_its_batch_and_a_fade_during_a_fade_pairs_with_the_one_before() -> None:
    u = unit(obj_set(1, A, 6, 12), cross(2, B, 6, 18), commit_now(3), cross(4, C, 6, 18, flags=0))
    w = pairs(u)
    assert w.found == {(A.identity, B.identity): {((6, 12), (6, 18))}, (B.identity, C.identity): {((6, 18), (6, 18))}}
    assert w.sites == {("main", 2): {(A.identity, B.identity)}, ("main", 4): {(B.identity, C.identity)}}
    assert w.units == {"main": {(A.identity, B.identity), (B.identity, C.identity)}}


def test_an_old_picture_that_differs_by_path_gives_a_site_two_pairs_and_a_fade_in_none() -> None:
    u = unit(
        ir.op("RAND", 1, dst=ir.Val(LW, 1), n=ir.imm(2)),
        ir.op("JUMP_IF", 2, a=ir.Val(LW, 1), cmp=int(g.Cmp.EQ), b=ir.imm(0), target=ir.LabelRef("L")),
        obj_set(3, A),
        ir.Label("L"),
        cross(4, B, flags=0),
        cross(5, C, flags=int(g.ObjFlags.ONLY_SHOWN)),
    )
    w = pairs(u)
    assert w.sites[("main", 4)] == {(A.identity, B.identity)}  # the path with nothing shown fades B in: no pair
    assert w.sites[("main", 5)] == {(B.identity, C.identity)}
    u2 = unit(obj_set(1, C), ir.op("RAND", 2, dst=ir.Val(LW, 1), n=ir.imm(2)),
              ir.op("JUMP_IF", 3, a=ir.Val(LW, 1), cmp=int(g.Cmp.EQ), b=ir.imm(0), target=ir.LabelRef("L")),
              obj_set(4, A), ir.Label("L"), cross(5, B, flags=0))  # fmt: skip
    assert pairs(u2).sites[("main", 5)] == {(A.identity, B.identity), (C.identity, B.identity)}


def test_a_transition_drops_a_staged_cross_fade_of_what_it_clears_and_xfade_shown_pairs() -> None:
    clear = ir.Batch(ir.op("COMMIT_FADE", 3, time=0, curve=CURVE, clear_below=100, frees=0, lead=0))
    assert pairs(unit(obj_set(1, A), cross(2, B), clear)).found == {}
    shown = obj_set(2, B, flags=int(g.ObjFlags.XFADE_SHOWN))
    assert set(pairs(unit(obj_set(1, A), shown)).found) == {(A.identity, B.identity)}


def test_a_fading_removal_still_shows_its_picture_until_a_wait_on_it() -> None:
    rm = ir.op("OBJ_REMOVE", 2, obj=0, fade=300, flags=0, stop=0, stop_new=0, free=0)
    assert set(pairs(unit(obj_set(1, A), rm, cross(3, B, flags=0))).found) == {(A.identity, B.identity)}
    wait = ir.op("WAIT_FX", 3, target=0, flags=0)
    assert pairs(unit(obj_set(1, A), rm, wait, cross(4, B, flags=0))).found == {}


# ---- the classes ----------------------------------------------------------------------------------------------------


def test_identical_alpha_aligned_at_the_origins_is_class_g_even_with_other_sizes() -> None:
    """A-2 section 3.2: the frame is the union of the alpha crops with the origins coincident; a wider picture whose
    extra columns are transparent has the same alpha there."""
    a = picture(4, 4)
    b = np.zeros((4, 6, 4), np.uint8)
    b[:, 1:5, 3] = 255  # the same 4 x 4 opaque square, one column of margin each side
    found = {(A.identity, B.identity): {((2 * PX, 3 * PX), (3 * PX, 3 * PX))}}  # origins: bottom-centres
    got, bad = xfade.classify(found, loader({A.identity: a, B.identity: b}))
    assert bad == [] and got[(A.identity, B.identity)] == xfade.Klass(xfade.G_METHOD, (-2, -3, 2, 1))


def test_differing_alpha_is_class_c_with_the_differing_pixels_box_and_no_alpha_is_opaque() -> None:
    a, b = picture(8, 8), picture(8, 8, hole=(5, 2))
    found = {(A.identity, B.identity): {((0, 0), (0, 0))}}
    got, _ = xfade.classify(found, loader({A.identity: a, B.identity: b}))
    assert got[(A.identity, B.identity)] == xfade.Klass(xfade.C_METHOD, (0, 0, 8, 8), (5, 2, 6, 3), 0, 255 * 255)
    opaque = {A.identity: picture(8, 8), B.identity: picture(6, 8)}  # pictures without alpha decode opaque
    got, _ = xfade.classify(found, loader(opaque))
    assert got[(A.identity, B.identity)].box == (6, 0, 8, 8)


def test_class_x_puts_on_top_the_picture_whose_coverage_reaches_beyond_the_other() -> None:
    """Render.md section 9, analysis note A-19 section 3.7: class X errs where the picture beneath covers what the one
    on top does not, (1 - t) * a_N * (1 - a_O) old over new and t * a_O * (1 - a_N) new over old, so a pair takes the
    order whose error area is the smaller: the new picture on top where it covers the old one's area and more, the old
    one on top where it does, and old over new for identical alpha; the entry carries the order and the GE remedy
    draws it."""
    small, large = picture(8, 8), picture(16, 8)
    found = {(A.identity, B.identity): {((0, 0), (0, 0))}, (B.identity, A.identity): {((0, 0), (0, 0))}}
    got, _ = xfade.classify(found, loader({A.identity: small, B.identity: large}))
    grows, shrinks = got[(A.identity, B.identity)], got[(B.identity, A.identity)]
    assert (grows.beyond_new, grows.beyond_old) == (64 * 255 * 255, 0), "the new picture's 64 extra pixels"
    assert grows.x_method == xfade.NEW_OVER, "class X: the new picture over the old where it covers more"
    assert shrinks.x_method == xfade.OLD_OVER, "class X: the old picture over the new where it covers more"
    same = xfade.classify(
        {(A.identity, C.identity): {((0, 0), (0, 0))}}, loader({A.identity: small, C.identity: small})
    )
    assert same[0][(A.identity, C.identity)].x_method == xfade.OLD_OVER, "a tie keeps the old picture over the new"
    one = {"a": stored(Fraction(1)), "b": stored(Fraction(1))}
    made, _ = xfade.entries({("a", "b"): replace(grows, method=xfade.C_METHOD)}, one, lambda _: FRAME)
    assert made[("a", "b")].x_method == xfade.NEW_OVER, "the table entry carries the order"


def test_a_pair_met_at_two_alignments_an_origin_off_the_grid_or_a_picture_without_pixels_fails() -> None:
    pics = {A.identity: picture(4, 4), B.identity: picture(4, 4)}
    two = {(A.identity, B.identity): {((0, 0), (0, 0)), ((0, 0), (PX, 0))}}
    assert "alignments" in xfade.classify(two, loader(pics))[1][0]
    shifted = {(A.identity, B.identity): {((0, 0), (0, 0)), ((PX, 0), (PX, 0))}}  # one difference, two frames
    assert "alignments" in xfade.classify(shifted, loader(pics))[1][0]
    off = {(A.identity, B.identity): {((1, 0), (0, 0))}}
    assert "off the source pixel grid" in xfade.classify(off, loader(pics))[1][0]
    missing = {(A.identity, C.identity): {((0, 0), (0, 0))}}
    assert "does not give" in xfade.classify(missing, loader(pics))[1][0]


def test_partner_groups_join_every_picture_a_pair_connects() -> None:
    groups = xfade.partners([("a", "b"), ("b", "c"), ("d", "e"), ("f", "f")])
    assert sorted(sorted(x) for x in groups) == [["a", "b", "c"], ["d", "e"], ["f"]]


# ---- the boxes and tables -------------------------------------------------------------------------------------------


def test_a_box_is_widened_by_the_lobes_clipped_to_the_frame_and_counted_in_swizzle_blocks() -> None:
    """At canvas scale a source pixel is 3/8 of a stored one; the lobes widen the box on each side (Lanczos-3); the
    blocks count from the pair's lattice's column 0, not the frame's corner (ruling LR-83: the runtime needs no level
    above the one it draws to place them)."""
    k = xfade.Klass(xfade.C_METHOD, (-40, -80, 40, 0), (0, -40, 8, -32))
    # x: floor(0 * 3/8) - 3 = -3 .. ceil(8 * 3/8) + 3 = 6; y: floor(-40 * 3/8) - 3 = -18 .. ceil(-32 * 3/8) + 3 = -9
    assert xfade.blocks(k, Fraction(1), (-15, -30, 15, 0)) == (-3 // 4, -18 // 8, -(-6 // 4), -(9 // 8))
    edge = xfade.Klass(xfade.C_METHOD, (0, 0, 8, 8), (0, 0, 8, 8))
    assert xfade.blocks(edge, Fraction(1), (0, 0, 3, 3)) == (0, 0, 1, 1)  # clipped to the frame's 3 x 3 stored pixels
    # the lattice's column 0 eight source pixels (three stored) right of the origin: the box three stored columns left
    shifted = xfade.blocks(k, Fraction(1), (-15, -30, 15, 0), (Fraction(8), Fraction(0)))
    assert shifted == (-6 // 4, -18 // 8, -(-3 // 4), -(9 // 8))


def test_a_pair_anchored_differently_from_its_origins_is_off_its_lattice() -> None:
    """Ruling LR-84 (render.md section 10): each picture of a pair must lie the same way from the origin it is drawn
    with, or their lattices do not coincide on the screen (the pair then takes class X); the seed: one anchor moved."""
    key = (A.identity, B.identity)
    origins = ((48, 96), (48, 96))
    one = {A.identity: stored(Fraction(1)), B.identity: stored(Fraction(1), Fraction(1, 2))}
    got = xfade.on_lattice(key, origins, {}, one)  # both at their corners: 8, 16 source px from the origin
    assert got is not None and got.at == (Fraction(-8), Fraction(-16)) and got.old == (0, 0)
    assert xfade.off_lattice({key: {origins}}, {A.identity: (48, 96), B.identity: (48, 96)}, one) == []
    # O anchored 16 source px (6 canvas px: whole stored pixels at 1 and at 1/2) from N: O's columns 6 of N's
    moved = xfade.on_lattice(key, origins, {A.identity: (48 + 96, 96), B.identity: (48, 96)}, one)
    assert moved is not None and moved.old == (6, 0)
    # the seed: 8 source px (3 canvas px), whole at scale 1 but half a stored pixel at N's half
    assert xfade.off_lattice({key: {origins}}, {A.identity: (48 + 48, 96), B.identity: (48, 96)}, one) == [key]


def test_a_pair_off_its_lattice_takes_the_approximations_order_with_the_smaller_error() -> None:
    """Rulings LR-96, LR-103 (render.md sections 9 and 10): a pair whose pictures lie off one lattice is class X in the
    order pass 8 chose from its pictures, as a pair the GE remedy moves (the seed: every off-lattice pair old over
    new)."""
    covers_more = xfade.Klass(xfade.C_METHOD, FRAME, beyond_new=9, beyond_old=4)  # N covers more beyond O
    tie = xfade.Klass(xfade.G_METHOD, FRAME, beyond_new=4, beyond_old=4)
    new_first, tied, unseen = (A.identity, B.identity), (B.identity, A.identity), ("picture:c", "picture:d")
    got = xfade.approximated([new_first, tied, unseen], {new_first: covers_more, tied: tie})
    assert (got[new_first].method, got[new_first].x_method) == (xfade.NEW_OVER, xfade.NEW_OVER), "xfade: N over O"
    assert got[tied].method == got[unseen].method == xfade.OLD_OVER, "xfade: a tie or no class keeps O over N"


def test_the_common_frame_is_the_union_of_the_stored_alpha_crops() -> None:
    """Ruling LR-39: the runtime takes a class-C box in the union of the two pictures' alpha crops as the texture
    encoder stores them, which the resampler's spill widens beyond the source crops at the stored scale."""
    pics = {A.identity: picture(64, 64, alpha=0), B.identity: picture(64, 64, alpha=0)}
    pics[A.identity][20:36, 20:36, 3] = 255
    pics[B.identity][20:36, 20:36, 3] = 255
    pics[B.identity][28, 28, 3] = 0
    alphas = loader(pics)
    key = (A.identity, B.identity)
    s1 = stored(Fraction(1))
    frame = xfade.stored_frame(key, ((0, 0), (0, 0)), alphas, {}, {A.identity: s1, B.identity: s1}, tg.PspTarget({}))
    assert frame is not None and frame[0] < 20 * 3 // 8, "xfade: the frame is the stored crops' union, spill included"
    k = xfade.compare(alphas(A.identity), alphas(B.identity), ((0, 0), (0, 0)))  # type: ignore[arg-type]
    assert xfade.blocks(k, Fraction(1), frame)[0] == (math.floor(28 * 3 / 8) - xfade.LOBES) // 4


FRAME = (0, 0, 24, 24)  # a 64 x 64 frame at canvas scale
WIDE = (0, 0, 300_000, 24)


def stored(scale: Fraction, *chain: Fraction) -> Stored:
    return Stored("x", scale, (scale, *chain), scale, chain[-1] if chain else scale)


def test_entries_need_one_scale_lattice_and_a_box_the_table_holds() -> None:
    """Seeded errors (R15): a partner stored off its pair's lattice; a frame wider than the pair table's u16 blocks hold
    (ruling W4-R11). A pair on one lattice takes its box at the smaller stored scale (the larger both pictures have)."""
    k = xfade.Klass(xfade.C_METHOD, (0, 0, 64, 64), (8, 8, 16, 16))
    made, bad = xfade.entries(
        {("a", "b"): k}, {"a": stored(Fraction(1)), "b": stored(Fraction(2), Fraction(1))}, lambda _: FRAME
    )
    assert bad == [] and made[("a", "b")].method == 1 and made[("a", "b")].box == xfade.blocks(k, Fraction(1), FRAME)
    off = xfade.entries({("a", "b"): k}, {"a": stored(Fraction(1)), "b": stored(Fraction(3, 2))}, lambda _: FRAME)[1]
    assert len(off) == 1 and "not stored on one scale lattice" in off[0]
    wide = xfade.Klass(xfade.C_METHOD, (0, 0, 800_000, 64), (0, 0, 800_000, 8))  # 300 000 stored px: 75 000 blocks
    one = {"a": stored(Fraction(1)), "b": stored(Fraction(1))}
    assert "does not fit the pair table's fields" in xfade.entries({("a", "b"): wide}, one, lambda _: WIDE)[1][0]
    fits = xfade.Klass(xfade.C_METHOD, (0, 0, 4000, 64), (0, 0, 4000, 8))  # 375 blocks: beyond u8, within u16
    assert xfade.entries({("a", "b"): fits}, one, lambda _: WIDE)[1] == []


def test_a_pair_whose_pictures_select_variants_of_different_scales_where_both_are_drawn_fails() -> None:
    """Seeded error (R15): "b" stored off the lattice of "a" draws its 3/4 where "a" draws its 1."""
    site = object()
    seen = {"a": {(Fraction(3, 4), Fraction(3, 4)): site}, "b": {(Fraction(3, 4), Fraction(3, 4)): site}}
    on = {"a": stored(Fraction(2), Fraction(1)), "b": stored(Fraction(1))}
    assert xfade.variants([("a", "b")], on, seen) == []
    off = {"a": stored(Fraction(2), Fraction(1)), "b": stored(Fraction(3, 4))}
    bad = xfade.variants([("a", "b")], off, seen)
    assert len(bad) == 1 and "at 0.750 of canvas scale its pictures select variants of different scales" in bad[0]


def test_the_audit_fails_a_g_entry_whose_alpha_differs_and_a_box_that_misses_a_pixel() -> None:
    """Seeded errors (R15): a pair with different alpha classified G; a box one block short of a differing pixel."""
    pics = {A.identity: picture(64, 64), B.identity: picture(64, 64, hole=(60, 3))}
    found = {(A.identity, B.identity): {((0, 0), (0, 0))}}
    s1 = stored(Fraction(1))
    table = {A.identity: s1, B.identity: s1}
    klasses, _ = xfade.classify(found, loader(pics))
    target = tg.PspTarget({})
    alphas = loader(pics)

    def frame_of(key: tuple[str, str]) -> xfade.Frame | None:
        return xfade.stored_frame(key, ((0, 0), (0, 0)), alphas, {}, table, target)

    def at(key: tuple[str, str]) -> xfade.Offset | None:
        lat = xfade.on_lattice(key, ((0, 0), (0, 0)), {}, table)
        return None if lat is None else lat.at

    made, bad = xfade.entries(klasses, table, frame_of, at)
    assert bad == [] and xfade.audit(found, made, loader(pics), (table, frame_of, at)) == []
    key = (A.identity, B.identity)
    as_g = {key: ir.Pair(A, B, xfade.G_METHOD)}
    assert (
        "is class G but its alpha differs at 1 pixels"
        in xfade.audit(found, as_g, loader(pics), (table, frame_of, at))[0]
    )
    x0, y0, x1, y1 = made[key].box
    short = {key: ir.Pair(A, B, xfade.C_METHOD, (x0, y0, x1 - 1, y1))}
    assert "leaves out stored pixels" in xfade.audit(found, short, loader(pics), (table, frame_of, at))[0]


def test_each_unit_holds_its_pairs_sorted_and_the_table_survives_a_dump() -> None:
    made = {(B.identity, A.identity): ir.Pair(B, A, 0), (A.identity, B.identity): ir.Pair(A, B, 1, (0, 0, 2, 3))}
    tables = xfade.tables({"main": {(B.identity, A.identity), (A.identity, B.identity)}}, made)
    u = ir.Unit("main", "0123456789abcdef", (ir.op("END", 1),), tables["main"])
    assert [p.old for p in u.pairs] == [A, B]
    assert ir.from_json(ir.to_json(u)) == u


def test_the_facts_count_the_pairs_by_class_and_the_entries_a_failure_leaves_out() -> None:
    u = unit(obj_set(1, A), cross(2, B, flags=0), cross(3, C, flags=0))
    w = pairs(u)
    pics = {A.identity: picture(8, 8), B.identity: picture(8, 8), C.identity: picture(8, 8, hole=(1, 1))}
    klasses, _ = xfade.classify(w.found, loader(pics))
    s1 = Stored("x", Fraction(1), (Fraction(1),), Fraction(1), Fraction(1))
    made, bad = xfade.entries(klasses, {A.identity: s1, B.identity: s1, C.identity: s1}, lambda _: (0, 0, 3, 3))
    doc = xfade.facts(w, klasses, made, xfade.partners(w.found))
    assert bad == [] and doc["by_class"] == {"G": 1, "C": 1, "X": 0} and doc["without_entry"] == 0
    assert doc["sites"] == 2 and doc["units_with_table"] == 1 and doc["table_entries"] == 2
    assert doc["partner_groups"] == 1 and doc["pictures_in_groups"] == 3 and doc["boxes_whole_frame"] == 0
    del made[(B.identity, C.identity)]
    assert xfade.facts(w, klasses, made, xfade.partners(w.found))["without_entry"] == 1


def test_a_fade_running_into_another_unit_lists_its_pair_there_until_a_wait_ends_it() -> None:
    """Ruling LR-39: the runtime looks a pair up in the unit it runs, so a fade still running when a call enters
    another unit lists its pair in that unit's table too (counted); a fade a wait settled first does not."""
    sub = ir.Unit("sub", "0123456789abcdef", (ir.op("WAIT", 1, time=10, flags=0), ir.op("END", 2)))
    call = ir.op("CALL", 4, unit=ir.UnitRef("sub"), mode=0)
    main = unit(obj_set(1, A), cross(2, B, flags=0), call)
    w = xfade.Pairs({"main": main.body, "sub": sub.body})
    replay.explore({"main": main, "sub": sub}, ["main"], {}, w)
    assert w.units.get("sub") == {(A.identity, B.identity)}, "xfade: a fade running into a called unit is listed there"
    assert w.crossing == {(A.identity, B.identity): {"sub"}}, "xfade: the fades that cross a unit change are counted"
    settled = unit(obj_set(1, A), cross(2, B, flags=0), ir.op("WAIT_FX", 3, target=0, flags=0), call)
    w = xfade.Pairs({"main": settled.body, "sub": sub.body})
    replay.explore({"main": settled, "sub": sub}, ["main"], {}, w)
    assert not w.units.get("sub") and w.crossing == {}, "xfade: a fade a wait settled does not cross"
