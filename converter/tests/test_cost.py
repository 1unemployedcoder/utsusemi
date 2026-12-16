# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 10 (decision D11 of wave 4; render.md sections 3.3, 6, 8, 9, 12): every frame of every path priced over the
op-ordered active sets (`ir.cost`), the remedies of render.md section 6, the frames over budget and the live bounds of
the lights and the rain against the runtime's caps; INV-TIME-3's converter half."""

from __future__ import annotations

import json
from collections.abc import Mapping
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from pinsets import BG, CURVE, FRAMES, ONE, TABLE, TILES, A, B, M, obj_set, unit, wait_fx
from utsusemi.gen import ops as g
from utsusemi.gen import params
from utsusemi.ir import cost, pricing, remedy, replay, residency
from utsusemi.ir import model as ir
from utsusemi.ir.target import Costs
from utsusemi.psp.target import psp_costs

COSTS = Costs(
    budget_ms=14.0, px_ns=10.0, screen_px=130560, clear_ms=0.5, rule_ms=0.9, copy_ms=1.5, composite_ms=1.3,
    filter_ms={0: 0.4, 1: 0.4, 2: 1.9, 3: 0.5}, blur_narrow_ms={3: (6.2, 6.2), 5: (6.2, 6.2), 7: (6.2, 6.2)},
    blur_wide_fit=((3.7, 0.0, 0.0), (3.7, 0.0, 0.0)), blur_narrow_to_w=7, blur_wide_from_w=9, blur_factor_den=4,
    blur_f_max=32, blur_screen=(480, 272), magnify_ms=1.4, warp_ms=2.0, window_ms={0: 0.5, 1: 1.8},
    particle_ns=(1000.0, 1000.0, 0.0),
    streak_ns=(500.0, 500.0), particles_max=16384, streaks_max=512, masked_ns=40.0, lights_drawn=1.0, glow_ms=0.0,
    box_ns=36.0, streaks_drawn=1.0,
    cell_px=16,
)  # fmt: skip
SCREEN = 130560  # A and BG at canvas scale cover the whole screen (480 x 360, cut to 480 x 272)
SMALL = 126 * 126  # B at canvas scale
WAIT = 1


def walk(u: ir.Unit, costs: Costs = COSTS, warp: frozenset[tuple[str, int]] = frozenset()) -> cost.Cost:
    sizes = residency.Sizes(FRAMES, TABLE, TILES)
    variants: Mapping[str, Mapping[tuple[str, int], str]] = {}
    pins = residency.Pins({"main": u.body}, {}, variants, [sizes], warp=warp)
    c = cost.Cost({"main": u}, pins, (FRAMES, sizes), warp, costs)
    replay.explore({"main": u}, ["main"], {}, c)
    return c


def worst(u: ir.Unit, **kw: object) -> tuple[dict[tuple[str, int], float], pricing.Result]:
    res = pricing.finish(walk(u, **kw))  # type: ignore[arg-type]
    return {site: round(p.ge, 6) for site, (p, _) in res.worst.items()}, res


def ms(px: int, *passes: float) -> float:
    return round(px * COSTS.px_ns / 1e6 + sum(passes), 6)


def bg_on(n: int, asset: ir.AssetRef = BG) -> tuple[ir.Op, ir.Op]:
    return ir.op("BG_SET", n, asset=asset), ir.op("COMMIT_NOW", n, flags=WAIT, tail=1)


def fade(n: int, clear_below: int = 0) -> ir.Batch:
    return ir.Batch(ir.op("COMMIT_FADE", n, time=300, curve=CURVE, clear_below=clear_below, frees=0, lead=0))


def xfade(n: int, asset: ir.AssetRef, obj: int = 0) -> ir.Op:
    return ir.op("OBJ_XFADE", n, obj=obj, asset=asset, origin_x=0, origin_y=0, time=300, flags=0)


def test_psp_costs_are_the_cost_models() -> None:
    """The target's cost model is the spec's: the object rate (Check 3 item 12's tile rate beside the load, ruling
    LR-191), the frame's fixed time and the load's term from the median to the p99, the budget, ruling W4-R17's caps,
    the coverage composites' rates at their medians as Check 3 item 2 measured them on the PSP (ruling W4-R23; 2B,
    ruling LR-148) and the culling grid's cell."""
    c = psp_costs()
    assert (c.px_ns, c.budget_ms, c.screen_px, c.particles_max) == (15.597, 14.0, 130560, 16384)
    assert (c.frame_ms, c.load_ms) == (0.012, 0.864), "cost: the frame's fixed time and the load's term (item 12)"
    assert c.minify_ns == 10.735, "cost: minification (Check 3 item 12)"
    assert (c.clear_ms, c.copy_ms, c.rule_ms) == (0.405, 1.421, 0.812), "cost: the passes item 12 measured"
    assert (c.masked_ns, c.box_ns, c.cell_px, c.window_ms[int(g.Window.NVL)]) == (53.994, 34.421, 16, 1.81)
    assert (c.particle_ns, c.lights_drawn, c.glow_ms) == ((493.0, 298.0, 653.4), 0.18, 3.508), (
        "cost: the lights drawn (A-18)"
    )
    assert (c.streak_ns, c.streaks_drawn) == ((145.3, 585.9), 0.37), "cost: the rain drawn (A-18, ruling LR-51)"
    assert (c.x_share_max, c.misses_max) == (0.05, 0), "cost: the owner's share and the runs' GE misses (lane COSTLOOP)"


def test_a_frame_prices_each_picture_by_its_covered_pixels_and_each_pass_it_runs() -> None:
    """INV-TIME-3's price: the background and an object at their covered pixels (a picture larger than the screen at
    the screen's), the window band by style, a clear only without a background, a hard-light object drawn twice (its
    two terms, render.md section 2)."""
    show = ir.op("WINDOW_SHOW", 3, fade=0, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)
    hard = obj_set(4, B, obj=1, blend=int(g.Blend.HARD_LIGHT))
    got, _ = worst(unit(obj_set(0, B), *bg_on(1), show, hard))
    assert got[("main", 0)] == ms(SMALL, COSTS.clear_ms), "cost: a frame without a background clears, its object priced"
    assert got[("main", 1)] == ms(SCREEN + SMALL), "cost: a layer covers at most the screen's pixels"
    assert got[("main", 3)] == ms(SCREEN + SMALL, COSTS.window_ms[0]), "cost: the window band priced by its style"
    assert got[("main", 4)] == ms(SCREEN + 3 * SMALL, COSTS.window_ms[0]), "cost: a hard-light object draws twice"


def test_every_frame_takes_its_fixed_time_and_the_loads_term_once_but_one_whose_blur_is_priced() -> None:
    """Render.md section 6 (ruling LR-191): the rates are medians beside the load, so every frame adds the list's fixed
    time and, once, what the load adds from a frame's median to its p99 (Check 3 item 12); a frame whose blur is priced
    takes no load term, the blur's price being a p99 beside the load over the median frame without it (item 1)."""
    loaded = Costs(**{**COSTS.__dict__, "frame_ms": 0.02, "load_ms": 0.8})
    show = ir.op("WINDOW_SHOW", 3, fade=0, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)
    blur = ir.op("BLUR", 4, level=4, time=0, factor_shift=0)
    got, _ = worst(unit(obj_set(0, B), *bg_on(1), show, blur), costs=loaded)
    assert got[("main", 0)] == ms(SMALL, COSTS.clear_ms, 0.02, 0.8), "cost: a frame adds its fixed time and the load"
    assert got[("main", 3)] == ms(SCREEN + SMALL, COSTS.window_ms[0], 0.02, 0.8), "cost: the load's term once a frame"
    assert got[("main", 4)] == ms(SCREEN + SMALL, COSTS.window_ms[0], 6.2, 0.02), (
        "cost: a frame whose blur is priced takes no load term (the blur's price carries it)"
    )


def test_a_picture_drawn_below_its_level_pays_the_texels_it_reads_beyond_its_pixels() -> None:
    """Render.md section 6 (Check 3 item 12's `minify` pair, ruling LR-198): a picture drawn below the scale of the
    chain level it draws from reads (level / draw scale) squared texels a pixel, each beyond the first at the
    minification rate (its tiles' binds with it); one drawn at or above its level reads no more than its pixels."""
    rated = Costs(**{**COSTS.__dict__, "minify_ns": 8.0})
    half = ONE // 2  # B (stored at canvas scale, no variants) drawn at half of it: 63 x 63 px from 126 x 126 texels
    got, _ = worst(unit(*bg_on(0), obj_set(2, B, sc=half)), costs=rated)
    assert got[("main", 2)] == round(ms(SCREEN + 63 * 63) + 63 * 63 * 3 * 8.0 / 1e6, 6), "cost: three texels more a px"
    got, _ = worst(unit(*bg_on(0), obj_set(2, B)), costs=rated)
    assert got[("main", 2)] == ms(SCREEN + SMALL), "cost: a picture at its level reads its pixels' texels"


def test_a_modelled_verdict_takes_a_remedy_only_when_its_class_error_cannot_bring_it_within() -> None:
    """Ruling LR-200: with the model's error per class of frame (its 5th and 95th percentiles against the PSP), a frame
    over the budget whose price discounted by its class's over-pricing still exceeds it is certain over and takes its
    remedies; one the discount brings within is to measure: no remedy, nothing failed, listed with its class, price and
    range; a site no frame of which can exceed the budget is certain within (the seeds)."""
    box = (0, 0, 30, 15)
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, B, obj=1), xfade(4, BG), xfade(5, A, obj=1))
    pairs = (ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW), ir.Pair(B, A, cost.G))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=pairs)
    whole = round(ms(SCREEN + 2 * SCREEN + SCREEN + SMALL) + 120 * 120 * (COSTS.box_ns + COSTS.px_ns) / 1e6, 6)
    tight = Costs(**{**COSTS.__dict__, "budget_ms": whole - 0.5})
    wide = pricing.Measured((), {"xfade": (-0.05, 0.20)})
    res = pricing.finish(walk(rich, costs=tight), measured=wide)
    assert res.moved == {} and res.failed == [], "cost: a verdict the class's error can reverse takes no remedy"
    verdict, cls, ge, lo, hi = res.bands[("main", 5)]
    assert (verdict, cls, ge) == ("measure", "xfade", round(whole, 4)) and lo < tight.budget_ms < hi, "cost: to measure"
    assert res.bands[("main", 0)][0] == "within", "cost: a site certain within"
    narrow = pricing.Measured((), {"xfade": (-0.01, 0.01)})
    res = pricing.finish(walk(rich, costs=tight), measured=narrow)
    assert res.moved and res.bands[("main", 5)][0] == "over", "cost: certain over: the remedies run"
    assert pricing.frame_class(next(iter(walk(rich).at[("main", 0)]))) == "plain"


def test_a_transition_prices_its_commit_frame_with_the_copy_and_its_frames_with_the_composite() -> None:
    """Render.md section 3.3: the commit frame draws the scene before the batch and copies it into SNAP; the
    transition's frames draw the scene after it and the composite (a rule's alpha pass too)."""
    u = unit(*bg_on(0), obj_set(2, B, obj=1), obj_set(3, A, obj=2), fade(4))
    c = walk(u)
    pr = pricing.Pricing(COSTS, {})
    got = sorted(round(pr.price(st).ge, 6) for st in c.at[("main", 4)])
    want = [ms(SCREEN + SMALL + SCREEN, COSTS.composite_ms), ms(SCREEN + SMALL + SCREEN, COSTS.copy_ms)]
    assert got == want, "cost: a transition's commit frame copies into SNAP, its frames composite it"


def test_a_zoom_through_draws_the_new_scene_magnified_from_its_turn_with_no_composite() -> None:
    """Render.md section 3.3's table (ruling LR-109): a zoom-through's first half composites SNAP; from its turn the
    new scene is drawn transformed, each picture at its draw scale times the turn's (at most the screen), with no copy
    and no composite."""
    staged = ir.op("BG_SET", 3, asset=B)
    move = ir.op("COMMIT_MOVE", 4, mode=int(g.Move.ZOOM_THROUGH), time=1000, curve=CURVE, scale=2 << 16, hold=10,
                 clear_below=0, frees=0, lead=0)  # fmt: skip
    c = walk(unit(*bg_on(0), obj_set(2, B, obj=1), staged, ir.Batch(move)))
    pr = pricing.Pricing(COSTS, {})
    got = sorted(round(pr.price(st).ge, 6) for st in c.at[("main", 4)])
    want = [ms(4 * SMALL + 4 * SMALL), ms(SCREEN + SMALL, COSTS.copy_ms), ms(SMALL + SMALL, COSTS.composite_ms)]
    assert got == sorted(want), "cost: from a zoom-through's turn the new scene is drawn magnified, not composited"


def test_a_blur_fade_passes_the_narrow_path_and_its_end_fades_through_every_smaller_width() -> None:
    """Render.md section 7 (ruling W4-R1): the blur fades by its width, so a fade to a wide box passes the narrow
    path (during the wait on it too), a settled wide box is the wide path, and the end op's frames pass every width
    down to none."""
    on = ir.op("BLUR", 2, level=100, time=500, factor_shift=0)
    off = ir.op("BLUR_OFF", 5, time=500, lead=0, tail=0)
    u = unit(*bg_on(0), on, ir.op("WAIT_FX", 3, target=int(g.Target.BLUR), flags=0), obj_set(4, B), off)
    got, _ = worst(u)
    assert got[("main", 2)] == ms(SCREEN, 6.2), "cost: a blur fade's narrow path"
    assert ("main", 3) not in got  # the wait's frames are the fade's, priced where it began
    assert got[("main", 4)] == ms(SCREEN + SMALL, 3.7), "cost: a settled wide blur"
    assert got[("main", 5)] == ms(SCREEN + SMALL, 6.2), "cost: a blur's end fades through the narrow path"
    assert cost.width(1) == 1 and cost.width(2) == 3 and cost.width(10) == 9


def test_a_cross_fade_draws_each_of_its_pictures_at_its_own_pixels() -> None:
    """Render.md section 9 (lane HITCHGE's two draws; ruling LR-200): a cross-fade draws its old picture once and its
    new picture once, each over its own pixels, not the larger one's twice (a small picture fading into a full-screen
    one costs the screen and the small picture)."""
    u = unit(*bg_on(0), obj_set(2, B), xfade(3, A))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=(ir.Pair(B, A, cost.G),))
    got, _ = worst(rich)
    assert got[("main", 3)] == ms(SCREEN + SCREEN + SMALL), "cost: each picture of a cross-fade at its own pixels"


def test_a_g_cross_fade_draws_twice_and_a_frame_over_budget_keeps_it_exact() -> None:
    """INV-TIME-3, render.md sections 6 and 9 (lane HITCHGE): a class-G pair draws its pictures twice while it fades,
    its first pass cutting the frame by the old picture's alpha and adding its colour, as class X draws them; so the GE
    remedy never moves a G pair to class X (it would save nothing and lose the exact mix), and a frame such a fade puts
    over the budget fails with its site."""
    u = unit(*bg_on(0), obj_set(2, A), xfade(3, BG))
    pairs = (ir.Pair(A, BG, cost.G),)
    rich = ir.Unit(u.name, u.revision, u.body, pairs=pairs)
    _, res = worst(rich)
    priced, _ = res.worst[("main", 3)]
    assert round(priced.ge, 6) == ms(SCREEN + 2 * SCREEN) and res.failed == [] and res.moved == {}, (
        "cost: a class-G cross-fade draws its pictures twice"
    )
    tight = Costs(**{**COSTS.__dict__, "budget_ms": ms(SCREEN + 2 * SCREEN) - 0.001})
    _, res = worst(rich, costs=tight)
    assert res.moved == {} and [site for site, _ in res.failed] == [("main", 3)], (
        "cost: a frame over the GE budget keeps its G pairs exact and fails (render.md 6)"
    )
    assert res.causes == {("main", 3): "layers"}, "cost: a frame its pictures tip over is told apart"


def test_a_narrow_blur_frame_over_budget_takes_the_factor_and_one_beyond_it_fails_with_its_site() -> None:
    """Render.md sections 6-7 (W4-R22 remedy 2): a frame the narrow path tips over gives its BLUR the least factor above
    the width's own (the wide path), which its op then carries; a frame over the budget even so fails with its site
    (INV-TIME-3), told apart by what tips it."""
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, A, obj=1), ir.op("BLUR", 4, level=4, time=0, factor_shift=0))
    tight = Costs(**{**COSTS.__dict__, "budget_ms": ms(3 * SCREEN, 6.2) - 0.001})
    got, res = worst(u, costs=tight)
    assert res.failed == [] and res.factors == {("main", 4)}, "cost: a narrow blur over budget takes the factor"
    assert got[("main", 4)] == ms(3 * SCREEN, 3.7), "cost: a factored blur is priced as the wide path"
    (blur,) = [o for o in remedy.with_factors({"main": u}, res.factors)["main"].ops() if o.name == "BLUR"]
    assert blur["factor_shift"] == cost.SHIFT, "cost: the factor goes into the BLUR op"
    tighter = Costs(**{**COSTS.__dict__, "budget_ms": ms(3 * SCREEN, 3.7) - 0.001})
    _, res = worst(u, costs=tighter)
    assert [site for site, _ in res.failed] == [("main", 4)], "INV-TIME-3: a frame over budget with no remedy fails"
    assert "INV-TIME-3" in res.failed[0][1] and res.factors == set(), "cost: no factor where it does not fit"
    assert res.causes == {("main", 4): "blur"}, "cost: a frame its blur tips over is told apart"
    assert "its blur at width 5" in res.failed[0][1], "cost: the failure names the blur's width"


def test_class_c_is_priced_on_the_ge_per_box_pixel_and_moves_to_class_x_only_over_the_ge_budget() -> None:
    """Render.md section 9 (ruling W4-R23, lane HITCHGE): a class-C fade draws its pictures twice as class G does and
    its difference box's screen pixels at the coverage rate and a draw's (Check 3 item 2 measured the box against class
    G's three passes, of which the first left the box out: one draw of the old picture there more than the two passes of
    class G now); it moves to class X only when its frame is over the GE budget, the order its pair table gives it."""
    box = (0, 0, 30, 15)  # 120 x 120 texels at the pair's stored scale (A's chain: 2, 1; BG's: 1), drawn at scale 1
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, B, obj=1), xfade(4, BG), xfade(5, A, obj=1))
    pairs = (ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW), ir.Pair(B, A, cost.G))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=pairs)
    c = walk(rich)
    (f,) = next(iter(c.at[("main", 4)])).fades
    assert f.box == 120 * 120, "cost: class C's box in screen pixels"
    got, res = worst(rich)
    whole = round(ms(SCREEN + 2 * SCREEN + SCREEN + SMALL) + 120 * 120 * (COSTS.box_ns + COSTS.px_ns) / 1e6, 6)
    assert got[("main", 5)] == whole and res.moved == {}, "cost: class C priced on the GE at the box's coverage rate"
    tight = Costs(**{**COSTS.__dict__, "budget_ms": whole - 0.001})
    got, res = worst(rich, costs=tight)
    assert res.moved == {"a frame over the GE budget": {("main", A.identity, BG.identity)}} and res.failed == [], (
        "cost: a frame over the GE budget moves its class-C pair to class X (W4-R23)"
    )
    assert got[("main", 5)] == ms(SCREEN + 2 * SCREEN + SCREEN + SMALL)
    moved = remedy.moved_to_x({"main": rich}, res.moved)["main"].pairs
    assert moved[0] == ir.Pair(A, BG, cost.X_NEW, x_method=cost.X_NEW), "the GE remedy draws the pair's own order"


def test_a_site_the_psp_measured_within_the_budget_takes_no_remedy_and_keeps_its_reason() -> None:
    """Ruling LR-193: where a hardware run measured a site, its p99 rules over the model for the budget: a frame the
    model puts over it at a site measured within it moves no pair to class X and fails nothing, the measured time the
    reason; a site measured over it, or one whose run drew a pair of the frame in class X (its class C unmeasured),
    takes the model's remedies (the seeds)."""
    box = (0, 0, 30, 15)
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, B, obj=1), xfade(4, BG), xfade(5, A, obj=1))
    pairs = (ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW), ir.Pair(B, A, cost.G))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=pairs)
    whole = round(ms(SCREEN + 2 * SCREEN + SCREEN + SMALL) + 120 * 120 * (COSTS.box_ns + COSTS.px_ns) / 1e6, 6)
    tight = Costs(**{**COSTS.__dict__, "budget_ms": whole - 0.001})
    within = pricing.Measured((pricing.Run({("main", 4): 4.5, ("main", 5): 4.6}, frozenset(), frozenset()),))
    res = pricing.finish(walk(rich, costs=tight), measured=within)
    assert res.moved == {} and res.failed == [], "cost: a site the PSP ran within the budget takes no remedy"
    assert res.measured == {("main", 5): 4.6}, "cost: the measured time is the reason, per site it ruled"
    over = pricing.Measured(
        (pricing.Run({("main", 5): whole + 1.0}, frozenset(), frozenset(), ge_p99={("main", 5): whole + 1.0}),
         *within.runs)
    )  # fmt: skip
    res = pricing.finish(walk(rich, costs=tight), measured=over)
    assert res.moved == {"a frame over the GE budget": {("main", A.identity, BG.identity)}}, "a run measured it over"
    # lane COSTLOOP: a bound over the budget by the CPU's time (the GE's own p99 within it, no GE miss) decides nothing:
    # neither over (no GE remedy for the engine's time) nor within (the model's band stands); the seed: its GE's p99
    bound = pricing.Run({("main", 5): whole + 1.0}, frozenset(), frozenset(), ge_p99={("main", 5): 4.0})
    cpu = pricing.Measured((bound,))
    res = pricing.finish(walk(rich, costs=tight), measured=cpu)
    assert res.bands[("main", 5)][0] not in ("measured over", "measured within") and res.measured == {}
    drawn_x = pricing.Measured((pricing.Run({("main", 4): 4.5, ("main", 5): 4.6},
                                            frozenset({("main", A.identity, BG.identity)}), frozenset()),))  # fmt: skip
    res = pricing.finish(walk(rich, costs=tight), measured=drawn_x)
    assert res.moved and res.measured == {}, "cost: a run that drew the pair in class X measured not its class C"


def test_red_a_measured_file_of_an_earlier_format_is_refused_naming_the_current_one(tmp_path: Path) -> None:
    """Ruling LR-276: the converter reads only the measured format whose frames the run judge's own attribution put to
    sites and which carries the misses; a file of an earlier format (/3: another attribution, no misses) is refused by
    the converter's own reader, the message naming the current file of the same runs (the seed: a reader that takes /3
    reads it as runs of the current format)."""
    from utsusemi.cli import cost as cli_cost
    from utsusemi.common import ConverterError

    old = tmp_path / "measured.json"
    old.write_text(json.dumps({"format": "utsusemi-measured/3", "runs": []}), encoding="utf-8")
    with pytest.raises(ConverterError) as refused:
        cli_cost._measured(old, walk(unit(*bg_on(0))))
    assert "utsusemi-measured/3" in str(refused.value) and str(cli_cost.MEASURED_CURRENT) in str(refused.value)


def test_red_a_site_whose_run_missed_its_vblank_on_the_ge_is_measured_over_whatever_its_p99(tmp_path: Path) -> None:
    """Record 470 (1): a site's p99 over every frame the run drew there hides the few costliest frames that missed their
    vblank on the GE (a cross-fade's among the reading frames after it); a site whose GE misses over the budget are more
    than the tolerance (spec/cost-model.toml) is measured over the budget: no measured time rules its frame within, the
    remedies run (the seed: the same p99 without the misses rules it within)."""
    from utsusemi.cli import cost as cli_cost

    box = (0, 0, 30, 15)
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, B, obj=1), xfade(4, BG), xfade(5, A, obj=1))
    pairs = (ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW), ir.Pair(B, A, cost.G))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=pairs)
    whole = round(ms(SCREEN + 2 * SCREEN + SCREEN + SMALL) + 120 * 120 * (COSTS.box_ns + COSTS.px_ns) / 1e6, 6)
    tight = Costs(**{**COSTS.__dict__, "budget_ms": whole - 0.001})
    h = cli_cost._h

    def measured(ge_missed: int) -> pricing.Measured:
        row = {"file_hash": h("main"), "src": 5, "p99_ms": 4.6, "frames": 1600, "ge_p99_ms": 4.6, "ge_frames": 1600,
               "missed": ge_missed, "ge_missed": ge_missed, "ge_missed_ms": 17.0 if ge_missed else None}  # fmt: skip
        doc = {"format": cli_cost.MEASURED_FORMAT, "runs": [{"run": "r", "sites": [row], "moved": [], "factors": []}]}
        path = tmp_path / f"measured{ge_missed}.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return cli_cost._measured(path, walk(rich, costs=tight))

    res = pricing.finish(walk(rich, costs=tight), measured=measured(0))
    assert res.measured == {("main", 5): 4.6} and res.moved == {}, "cost: no miss: the p99 rules the site within"
    res = pricing.finish(walk(rich, costs=tight), measured=measured(15))
    assert res.measured == {}, "cost: a site whose run missed its vblank on the GE is not measured within"
    assert res.moved == {"a frame over the GE budget": {("main", A.identity, BG.identity)}}, "cost: its remedies run"
    assert res.bands[("main", 5)][0] == "measured over", "cost: measured over the budget"


def test_red_a_site_measured_over_that_the_model_prices_within_is_remedied_or_accepted(tmp_path: Path) -> None:
    """Ruling LR-273 (the owner's decision 2.1; the hardware is the authority): a site a run measured over the budget is
    over whatever the model prices it at. Its remedy targets the measured overshoot (its price scaled by the budget over
    the measured time) and moves the pairs within the owner's error share, the largest saving first; where none brings
    it there it is accepted at 30 frames a second with its reason. The seeds: the model's price within the budget took
    no remedy and listed nothing (record 470's 59 sites)."""
    from utsusemi.cli import cost as cli_cost

    box = (0, 0, 30, 15)
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, B, obj=1), xfade(4, BG), xfade(5, A, obj=1))
    pairs = (ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW), ir.Pair(B, A, cost.G))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=pairs)
    whole = round(ms(SCREEN + 2 * SCREEN + SCREEN + SMALL) + 120 * 120 * (COSTS.box_ns + COSTS.px_ns) / 1e6, 6)
    reason = "measured over, no remedy within the error bound"
    owner = Costs(**{**COSTS.__dict__, "x_share_max": 0.05, "accept": frozenset({"kept original", reason})})
    assert whole < owner.budget_ms, "the model prices the frame within the budget"
    key = ("main", A.identity, BG.identity)
    h = cli_cost._h

    def measured(over_ms: float) -> pricing.Measured:
        row = {"file_hash": h("main"), "src": 5, "p99_ms": 4.6, "frames": 1600, "ge_p99_ms": 4.6, "ge_frames": 1600,
               "missed": 3, "ge_missed": 3, "ge_missed_ms": over_ms}  # fmt: skip
        doc = {"format": cli_cost.MEASURED_FORMAT, "runs": [{"run": "r", "sites": [row], "moved": [], "factors": []}]}
        path = tmp_path / f"measured{over_ms}.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return cli_cost._measured(path, walk(rich, costs=owner))

    # the pair's move saves its box: enough where the PSP took 15 ms (the target 14 / 15 of the price), not at 17 ms
    res = pricing.finish(walk(rich, costs=owner), measured=measured(15.0), shares={key: 0.03})
    assert res.moved == {"a frame over the GE budget": {key}} and not res.accepted, "cost: measured over: remedied"
    res = pricing.finish(walk(rich, costs=owner), measured=measured(17.0), shares={key: 0.03})
    assert res.accepted.get(("main", 5), ("",))[0] == reason, "cost: no remedy reaches the target: accepted"
    res = pricing.finish(walk(rich, costs=owner), measured=measured(15.0), shares={key: 0.08})
    assert res.moved == {} and res.accepted.get(("main", 5), ("",))[0] == reason, "cost: above the share: accepted"
    assert reason == pricing.MEASURED_OVER and reason in psp_costs().accept, "the owner's decision 2.1 (LR-273)"
    # every site measured over ends listed with its outcome, its measured time, its price and its target
    outcome, t, before, target = res.over_sites[("main", 5)]
    assert (outcome, t, before) == ("accepted", 15.0, round(whole, 3)) and target == round(whole * 14.0 / 15.0, 3)
    assert pricing.unlisted(res) == [], "cost: no measured-over site unlisted"
    res.over_sites.clear()  # the seed: a measured-over site with no outcome fails the pass
    assert pricing.unlisted(res) == [("main", 5)]


def test_a_measured_over_site_takes_one_target_from_its_costliest_frame() -> None:
    """Ruling LR-273: the time a run measured a site over at is its costliest frames' (the misses' median, the GE's
    p99), so the site's frames share one target: its costliest measured frame's price scaled by the budget over that
    time (a cheaper frame of the site scaled by it on its own would be held to a target its work never set)."""
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, B, obj=1), xfade(4, BG), xfade(5, A, obj=1))
    c = walk(u)
    assert len(c.at[("main", 0)]) == 2, "the site draws two frames (the commit's and the reading's)"
    site = ("main", 0)
    run = pricing.Run({site: 5.0}, frozenset(), frozenset(), misses={site: 2}, over_ms={site: 16.0})
    owner = Costs(**{**COSTS.__dict__, "accept": frozenset({pricing.MEASURED_OVER})})
    res = pricing.finish(walk(u, costs=owner), measured=pricing.Measured((run,)))
    outcome, t, price, target = res.over_sites[("main", 0)]
    costliest = max(pricing.Pricing(owner, {}, c.culled).price(st, ("main", 0)).ge for st in c.at[("main", 0)])
    assert (t, price, target) == (16.0, round(costliest, 3), round(costliest * owner.budget_ms / 16.0, 3))
    assert outcome == "accepted" and res.accepted[("main", 0)][0] == pricing.MEASURED_OVER, "no pair there: accepted"


def test_misses_not_the_ges_take_no_ge_remedy_and_are_listed_for_the_engine(tmp_path: Path) -> None:
    """Ruling LR-273: a site whose run missed vblanks that were not the GE's over the budget (its CPU's, or a list
    handed over late) is neither remedied nor accepted: cost.json lists it per run for the engine's lane (the seed: the
    same misses on the GE take the remedy)."""
    from utsusemi.cli import cost as cli_cost

    box = (0, 0, 30, 15)
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, B, obj=1), xfade(4, BG), xfade(5, A, obj=1))
    pairs = (ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW), ir.Pair(B, A, cost.G))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=pairs)
    owner = Costs(**{**COSTS.__dict__, "x_share_max": 0.05, "accept": frozenset({pricing.MEASURED_OVER})})
    key = ("main", A.identity, BG.identity)

    def run(ge_missed: int) -> tuple[pricing.Result, list[Any]]:
        row = {"file_hash": cli_cost._h("main"), "src": 5, "p99_ms": 4.6, "frames": 1600, "ge_p99_ms": 4.6,
               "ge_frames": 1600, "missed": 5, "ge_missed": ge_missed,
               "ge_missed_ms": 15.0 if ge_missed else None}  # fmt: skip
        doc = {"format": cli_cost.MEASURED_FORMAT, "runs": [{"run": "r1", "sites": [row], "moved": [], "factors": []}]}
        path = tmp_path / f"m{ge_missed}.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        m = cli_cost._measured(path, walk(rich, costs=owner))
        res = pricing.finish(walk(rich, costs=owner), measured=m, shares={key: 0.03})
        return res, cli_cost._engine(m, res)

    res, engine = run(0)
    assert res.moved == {} and not res.accepted and not res.over_sites, "cost: the CPU's misses: no GE remedy"
    assert [(r["src"], r["runs"]) for r in engine] == [("0x5", [["r1", 1600, 5]])], "cost: listed for the engine"
    res, engine = run(5)
    assert res.moved and res.over_sites[("main", 5)][0] == "remedied" and engine == [], "cost: the GE's: remedied"


def test_site_prices_carry_each_sites_class_price_and_class_c_pairs_for_the_bands(tmp_path: Path) -> None:
    """Ruling LR-201: `site_prices.json`, what tools/bands.py fits against the runs: per site its costliest frame
    before any remedy, its class, its price and the class-C pairs it draws (by hash)."""
    from utsusemi.cli import cost as cli_cost

    box = (0, 0, 30, 15)
    u = unit(*bg_on(0), obj_set(2, A), xfade(3, BG))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=(ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW),))
    c = walk(rich)
    cli_cost._site_prices(tmp_path, c, c.culled)
    doc = json.loads((tmp_path / "site_prices.json").read_text(encoding="utf-8"))
    rows = {r["src"]: r for r in doc["sites"]}
    assert doc["format"] == cli_cost.SITE_PRICES_FORMAT and rows["0x3"]["class"] == "xfade"
    h = cli_cost._h
    assert rows["0x3"]["pairs"] == [[h("main"), h(A.identity), h(BG.identity)]] and rows["0x0"]["class"] == "plain"
    assert rows["0x3"]["model_ms"] == round(worst(rich)[0][("main", 3)], 3), "cost: the price before any remedy"


def test_a_pair_moves_to_class_x_only_within_the_owners_error_share_else_its_frame_is_accepted() -> None:
    """Ruling LR-207 (the owner, 2026-12-11): the GE remedy moves a class-C pair only where its approximation's error
    area is at most the threshold's share of its frame; above it the pair keeps its exact mix and its frame over the
    budget is accepted as listed, not failed; a cause the owner did not accept still fails (the seed)."""
    box = (0, 0, 30, 15)
    u = unit(*bg_on(0), obj_set(2, A), obj_set(3, B, obj=1), xfade(4, BG), xfade(5, A, obj=1))
    pairs = (ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW), ir.Pair(B, A, cost.G))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=pairs)
    whole = round(ms(SCREEN + 2 * SCREEN + SCREEN + SMALL) + 120 * 120 * (COSTS.box_ns + COSTS.px_ns) / 1e6, 6)
    owner = Costs(**{**COSTS.__dict__, "budget_ms": whole - 0.001, "x_share_max": 0.05,
                     "accept": frozenset({"kept original"})})  # fmt: skip
    key = ("main", A.identity, BG.identity)
    res = pricing.finish(walk(rich, costs=owner), shares={key: 0.08})
    assert res.moved == {} and res.kept == {key}, "cost: above the share the pair stays class C"
    assert res.failed == [] and res.accepted[("main", 5)][0] == "kept original", "cost: its frame accepted as listed"
    res = pricing.finish(walk(rich, costs=owner), shares={key: 0.03})
    assert res.moved and not res.accepted, "cost: within the share the pair moves"
    strict = Costs(**{**owner.__dict__, "accept": frozenset()})
    res = pricing.finish(walk(rich, costs=strict), shares={key: 0.08})
    assert [site for site, _ in res.failed] == [("main", 5)], "cost: a cause not accepted fails"


def test_the_lights_and_the_rain_are_priced_at_their_live_bounds_and_checked_against_the_caps() -> None:
    """A-14 section 3.6 (ruling W4-R17): a PARTICLES site's lights are the births within the longest slot time at its
    interval, at most the group maximum; a RAIN site's streaks its amount times the stages a drop lives; each priced
    at its rate, and a bound above the runtime's cap fails."""
    lights = ir.op("PARTICLES", 2, kind=int(g.Particles.LIGHTS), interval=4, speed=0, key=7, time=0, picture=None)
    rain = ir.op("RAIN", 3, on=1, mask=None, color=0, amount=10, stage=16, redraw=16, key=46, time=0, flags=0)
    got, res = worst(unit(*bg_on(0), lights, rain))
    n = -(-params.CONVERTER_IR_PARAMS_PARTICLE_SLOT_MS_MAX // 4)
    s = 10 * params.CONVERTER_IR_PARAMS_RAIN_STAGES_ALIVE_MAX
    assert res.bounds == {"lights": {("main", 2): n}, "streaks": {("main", 3): s}}, "cost: A-14's live bounds"
    assert got[("main", 3)] == ms(SCREEN, (n * 1000 + s * 500) / 1e6) and res.over_cap == [], "cost: priced at bounds"
    every = ir.op("PARTICLES", 2, kind=int(g.Particles.LIGHTS), interval=1, speed=0, key=7, time=0, picture=None)
    capped = Costs(**{**COSTS.__dict__, "particles_max": 16383, "streaks_max": 459})
    _, res = worst(unit(*bg_on(0), every, rain), costs=capped)
    assert res.bounds["lights"] == {("main", 2): params.CONVERTER_IR_PARAMS_PARTICLE_GROUP_MAX}, "cost: group max"
    assert [site for site, _ in res.over_cap] == [("main", 2), ("main", 3)], "cost: a bound above a runtime cap fails"
    _, res = worst(unit(*bg_on(0), every))  # 16384 lights at the estimate: over the GE budget, they alone
    assert res.causes == {("main", 2): "lights and rain"}, "cost: a frame the lights tip over is told apart"
    # rulings LR-30 and LR-51: the lights and the streaks a frame shows; the CPU builds the drawn lights' draw
    drawn = Costs(**{**COSTS.__dict__, "lights_drawn": 0.25, "glow_ms": 3.5, "streaks_drawn": 0.5})
    drawn = Costs(**{**drawn.__dict__, "particle_ns": (1000.0, 1000.0, 2000.0)})
    got, res = worst(unit(*bg_on(0), lights, rain), costs=drawn)
    assert got[("main", 3)] == ms(SCREEN, (n * 0.25 * 1000 + s * 0.5 * 500) / 1e6, 3.5), (
        "cost: the GE prices the lights and the streaks drawn"
    )
    assert res.worst[("main", 3)][0].effects_cpu == (n * (1000 + 0.25 * 2000) + s * 500) / 1e6, (
        "cost: the CPU updates every live one and builds the drawn lights' draw"
    )


def test_red_a_lights_site_measured_over_waits_on_the_owner_listed_not_failed() -> None:
    """Ruling LR-297: the lights' look is the owner's open decision (PLAN.md:254); until he answers, a site the PSP
    measured over whose frame the lights tip over is accepted provisionally under his decision 3.1 and listed apart
    (`owner_pending`, its reason naming the decision), so the pass neither fails nor hides it; a frame the lights tip
    over that no run measured still fails (the seeds: it failed measured over too)."""
    every = ir.op("PARTICLES", 2, kind=int(g.Particles.LIGHTS), interval=1, speed=0, key=7, time=0, picture=None)
    u = unit(*bg_on(0), every)  # 16384 lights at the estimate: over the GE budget, they alone (the model's cause)
    site = ("main", 2)
    run = pricing.Run({site: 5.0}, frozenset(), frozenset(), misses={site: 3}, over_ms={site: 17.0})
    res = pricing.finish(walk(u), measured=pricing.Measured((run,)))
    assert res.failed == [], "cost: a measured-over lights site does not fail the pass"
    assert res.over_sites[site][0] == "owner pending", "cost: listed with its outcome"
    assert res.pending[site][0] == pricing.OWNER_PENDING == "owner pending: PLAN.md:254" and not res.accepted
    _, unmeasured = worst(u)
    assert [s for s, _ in unmeasured.failed] == [site], "cost: unmeasured, the lights' frame over the budget fails"


def test_diffusion_draws_the_warp_at_option_b_sites_and_during_a_level_fade() -> None:
    """Render.md section 8.1 (ruling W4-R21): option A's variants are exact only at full level, so an option-A site
    draws option B's warp while its level fades (until a wait on the layer) and at its end op; an option-B site warps
    throughout; at full level option A draws its variants as the pictures (no other pass)."""
    on = ir.op("DIFFUSE", 2, step=0, level=256, time=500, strength=128, flags=0)
    settle = wait_fx(3, int(g.Target.DIFFUSION))
    off = ir.op("DIFFUSE_OFF", 5, time=500, lead=0, tail=0)
    got, _ = worst(unit(*bg_on(0), on, settle, obj_set(4, B), off))
    assert [got[("main", k)] for k in (2, 4, 5)] == [
        ms(SCREEN, COSTS.warp_ms),
        ms(SCREEN + SMALL),
        ms(SCREEN + SMALL, COSTS.warp_ms),
    ], "cost: an option-A site warps while its level fades (ruling W4-R21), draws variants at full level"
    got, _ = worst(unit(*bg_on(0), on, settle, obj_set(4, B)), warp=frozenset({("main", 2)}))
    assert got[("main", 4)] == ms(SCREEN + SMALL, COSTS.warp_ms)
    half = ir.op("DIFFUSE", 2, step=0, level=128, time=0, strength=128, flags=0)
    got, _ = worst(unit(*bg_on(0), half))
    assert got[("main", 2)] == ms(SCREEN, COSTS.warp_ms)


def test_a_commit_now_applies_the_staged_cross_fade_with_its_batch() -> None:
    """The observer's COMMIT_NOW path (the class rulings W4-R11 and W4-R13 found three observers without): a staged
    cross-fade starts where its batch applies, so the frames after a COMMIT_NOW draw the pair."""
    staged = ir.op("OBJ_XFADE", 3, obj=0, asset=BG, origin_x=0, origin_y=0, time=300, flags=int(g.ObjFlags.STAGED))
    u = unit(*bg_on(0), obj_set(2, A), staged, ir.op("COMMIT_NOW", 4, flags=WAIT, tail=1))
    rich = ir.Unit(u.name, u.revision, u.body, pairs=(ir.Pair(A, BG, cost.G),))
    got, _ = worst(rich)
    assert got[("main", 4)] == ms(SCREEN + 2 * SCREEN), "cost: a COMMIT_NOW applies its staged cross-fade"
    assert [len(st.fades) for st in walk(rich).at[("main", 4)]] in ([0, 1], [1, 0])


def test_a_full_screen_transition_deletes_the_lights_and_the_magnifier_with_its_batch() -> None:
    """Render.md section 3.1: a transition that clears deletes the lights, the rain, the magnifier and diffusion with
    its batch: its commit frame still draws them, its frames and the frames after it do not."""
    lights = ir.op("PARTICLES", 2, kind=int(g.Particles.LIGHTS), interval=64, speed=0, key=7, time=0, picture=None)
    mag = ir.op("MAGNIFY", 3, x=0, y=0, w=10, h=10, level=256, time=0)
    u = unit(*bg_on(0), lights, mag, fade(4, clear_below=1), ir.op("WAIT", 5, time=10, flags=0))
    c = walk(u)
    commit = sorted((st.lights, "magnify" in dict(st.passes)) for st in c.at[("main", 4)])
    assert commit == [(0, False), (313, True)], "cost: a clearing transition deletes the lights and the magnifier"


@pytest.mark.parametrize("width_of", [(0, 1), (2, 3), (8, 7), (11, 9), (12, 11), (28, 23), (255, 193)])
def test_the_blur_width_at_canvas_scale(width_of: tuple[int, int]) -> None:
    """Render.md section 7: W = 2 round(L x 3/8) + 1, half up as the runtime rounds it (render.c): 12 x 3/8 = 4.5 is a
    box of 11, not 9."""
    assert cost.width(width_of[0]) == width_of[1]


def test_a_moving_masked_sprite_is_composed_on_the_ge_per_pixel_of_its_footprint() -> None:
    """Render.md section 5 (rulings W4-R10, W4-R23): a moving masked sprite draws as usual and its coverage composite
    adds its footprint's pixels at the masked rate; a frame that composite tips over the GE budget fails, told apart."""
    u = unit(*bg_on(0), obj_set(2, B), ir.op("OBJ_MASK", 3, obj=0, mask=M, flags=0))
    c = walk(u)
    (st,) = c.at[("main", 3)]
    assert st.masked == ((B.identity, 0, SMALL, Fraction(1)),), "cost: a moving masked sprite's footprint"
    got, _ = worst(u)
    want = round(ms(SCREEN + SMALL) + SMALL * COSTS.masked_ns / 1e6, 6)
    assert got[("main", 3)] == want, "cost: a moving masked sprite composed on the GE at the masked rate (W4-R23)"
    tight = Costs(**{**COSTS.__dict__, "budget_ms": want - 0.001})
    _, res = worst(u, costs=tight)
    assert [site for site, _ in res.failed] == [("main", 3)], "cost: a frame the composite tips over fails"
    assert res.causes == {("main", 3): "masked composite"}, "cost: a frame the masked composite tips over is told apart"


def test_each_pair_moved_to_class_x_is_listed_with_its_site_and_its_error() -> None:
    """Render.md section 9 (Check 3 item 2's 2B: more pairs take class X, each listed): the frame that moves a pair is
    recorded, and cost.json lists the pair with its class before, the order it takes and its error area (the source
    pixels where the picture beneath shows at the wrong weight in that order, `ir.xfade.Klass`)."""
    from utsusemi.cli import cost as cost_cli
    from utsusemi.ir.xfade import Klass

    u = unit(*bg_on(0), obj_set(2, A), xfade(3, BG))
    box = (0, 0, 30, 15)
    rich = ir.Unit(u.name, u.revision, u.body, pairs=(ir.Pair(A, BG, cost.C, box, x_method=cost.X_NEW),))
    tight = Costs(**{**COSTS.__dict__, "budget_ms": ms(SCREEN + 2 * SCREEN) - 0.001})
    c = walk(rich, costs=tight)
    res = pricing.finish(c)
    key = ("main", A.identity, BG.identity)
    assert res.moved_at == {key: ("main", 3)}, "cost: the site of the frame that moved the pair is recorded"
    klass = Klass(cost.C, (0, 0, 100, 50), box, beyond_new=65025 * 40, beyond_old=65025 * 7)
    (row,) = cost_cli._moved(res, c, {(A.identity, BG.identity): klass})
    assert (row["class"], row["order"], row["error_px"], row["frame_px"]) == ("C", "new over old", 7, 5000), (
        "cost.json: a moved pair with its class before, its order and the error area of that order"
    )
    assert row["src"] == "0x3" and row["old"] == cost_cli._h(A.identity)


# ---- the blur's price at each width (render.md section 7, Check 3 item 1's fifth run, ruling LR-179) ---------------

PSP = psp_costs()


def blur_pass(st: cost.Stack) -> tuple[str, float]:
    (got,) = [(name, ms) for name, ms in st.passes if name.startswith("blur")]
    return got


def wide_ms(px: int, transition: bool = False) -> float:
    """The wide path's price from its pixels: the line through the measured widths plus its margin (cost-model)."""
    from utsusemi.gen import cost as gc

    if transition:
        return gc.BLUR_WIDE_T1_FIXED_MS + gc.BLUR_WIDE_T1_NS_PX * px / 1e6 + gc.BLUR_WIDE_T1_MARGIN_MS
    return gc.BLUR_WIDE_T0_FIXED_MS + gc.BLUR_WIDE_T0_NS_PX * px / 1e6 + gc.BLUR_WIDE_T0_MARGIN_MS


def settled(level: int, *after: ir.Item) -> ir.Unit:
    return unit(*bg_on(0), obj_set(2, B), ir.op("BLUR", 3, level=level, time=0, factor_shift=0), *after)


@pytest.mark.parametrize(
    ("level", "width", "path", "price"),
    [
        (5, 5, "blur narrow", 6.155),  # a narrow width: Check 3's measurement (W 5, no transition)
        (18, 15, "blur wide", wide_ms(790976)),  # a measured wide width: the line at its pixels plus the margin
        (26, 21, "blur wide", wide_ms(462944)),  # between measured widths (f = 4, none measured): the same line
        (255, 193, "blur wide", wide_ms(291584)),
    ],
)
def test_a_blur_frame_is_priced_at_its_own_width(level: int, width: int, path: str, price: float) -> None:
    """INV-TIME-3 (render.md section 7, ruling LR-179): a settled blur's frame takes its own width's price from Check 3
    item 1's fifth run: a narrow width its measured cost, a wide width the line through the measured wide widths over
    the pixels its passes draw (fx_blur.c) plus the most a measured width lies above it; not one figure per path."""
    assert cost.width(level) == width
    c = walk(settled(level), costs=PSP)
    (st,) = c.at[("main", 3)]
    name, ms_ = blur_pass(st)
    assert name == path and round(ms_, 6) == round(price, 6), f"cost: W {width} priced {ms_} ms, want {price}"


def test_a_blur_under_a_transition_takes_the_measured_cost_with_a_transition() -> None:
    """Render.md section 7: Check 3 item 1 measured the blur's own cost with a rule transition in the frame apart; a
    transition's frames (its composite) take that figure, the commit frame (its copy) the one without."""
    c = walk(settled(18, fade(4)), costs=PSP)
    by = {any(n == "composite" for n, _ in st.passes): blur_pass(st)[1] for st in c.at[("main", 4)]}
    assert round(by[True], 6) == round(wide_ms(790976, transition=True), 6), "cost: W 15 with a transition"
    assert round(by[False], 6) == round(wide_ms(790976), 6), "cost: the commit frame's W 15 without one"
    narrow = walk(settled(5, fade(4)), costs=PSP)
    got = {any(n == "composite" for n, _ in st.passes): blur_pass(st)[1] for st in narrow.at[("main", 4)]}
    assert got == {True: 6.235, False: 6.155}, "cost: W 5's two measured costs"


def test_a_blur_fade_is_priced_at_the_costliest_width_it_passes() -> None:
    """Render.md section 7: a fade passes every width between its ends; its frames are priced at the costliest of them
    (W 15 on the way to W 17: the widest box of factor 2 costs more than the narrow widths and W 17 at factor 4)."""
    u = unit(*bg_on(0), obj_set(2, B), ir.op("BLUR", 3, level=20, time=500, factor_shift=0))
    (st,) = walk(u, costs=PSP).at[("main", 3)]
    assert blur_pass(st) == ("blur wide", wide_ms(790976)), "cost: a fade to W 17 is priced at W 15"


def test_a_wide_blur_over_budget_takes_the_factor_and_the_price_of_its_new_path() -> None:
    """Render.md sections 6-7 (W4-R22, ruling LR-179): a frame a wide blur tips over the budget gives its BLUR the
    factor when that alone brings it under, priced as the wide path draws at twice the width's own factor (W 15 at
    f = 4); a remedied site takes its new path's price, and a frame over even so fails with its site, told apart as the
    blur's."""
    u = settled(18)
    base = pricing.finish(walk(u, costs=PSP)).worst[("main", 3)][0].ge
    own, shifted = wide_ms(790976), wide_ms(396032)
    tight = Costs(**{**PSP.__dict__, "budget_ms": round(base - own + shifted, 6) + 0.001})
    res = pricing.finish(walk(u, costs=tight))
    assert res.failed == [] and res.factors == {("main", 3)}, "cost: a wide blur over budget takes the factor"
    assert round(res.worst[("main", 3)][0].ge, 6) == round(base - own + shifted, 6), "cost: priced at f = 4"
    site, before, after, w = res.factor_frames[("main", 3)]
    assert (site, round(before, 6), round(after, 6), w) == (
        ("main", 3),
        round(base, 6),
        round(base - own + shifted, 6),
        15,
    ), "cost: each factor listed with the frame that took it, its price at its own factor and with it, its width"
    tighter = Costs(**{**PSP.__dict__, "budget_ms": round(base - own + shifted, 6) - 0.001, "accept": frozenset()})
    res = pricing.finish(walk(u, costs=tighter))
    assert [site for site, _ in res.failed] == [("main", 3)] and res.factors == set(), "INV-TIME-3: no remedy left"
    owner = Costs(**{**tighter.__dict__, "accept": PSP.accept})  # the owner accepts a blur no remedy brings within
    assert pricing.finish(walk(u, costs=owner)).accepted[("main", 3)][0] == "blur", "cost: accepted as listed (LR-207)"
    assert res.causes == {("main", 3): "blur"}, "cost: a frame its blur tips over is told apart"
    assert "width 15" in res.failed[0][1], "cost: the failure names the blur's width"
