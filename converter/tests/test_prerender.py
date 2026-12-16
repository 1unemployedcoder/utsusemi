# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 8's diffusion and hard light (utsusemi.ir.prerender; render.md sections 2, 7, 8.1; ADR-0013; decisions D8,
D9 of wave 4): the operator of analysis note A-4 - the seeded vector map's range and spread, the displacement at full
level, the bilinear source in eighths with every step floored and the frame's border transparent black (checked
against a per-pixel reading of A-4 section 3.4) -, what each diffusion step shows on every path, the failures (a layer
moving under a diffusion, one picture at two placements in a step, a hard-light object in a cross-fade, a mask or a
diffusion) with their seeds, the derived keys and the narrow-path blur sites."""

from __future__ import annotations

import random
from dataclasses import replace
from fractions import Fraction

import numpy as np
import pytest

from utsusemi.cli import prerender as cpr
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import preload, prerender, replay
from utsusemi.ir import timeline as tl

ONE = 1 << 16
A, B, M = (ir.AssetRef(f"src:p/{n}:{'0' * 16}") for n in ("a", "b", "m"))
CURVE = ir.CurveRef("c")


# ---- the operator ----------------------------------------------------------------------------------------------------


def test_the_vector_map_is_uniform_in_plus_minus_the_strength_and_fixed_by_its_seed() -> None:
    """A-4 section 3.1: independent integers uniform in [-A, A] (variance A(A + 1)/3); our generator, fixed per seed;
    strength 0 displaces nothing; the seed is the unit's and the strength's (ruling W4-R14)."""
    dx, dy = prerender.vector_map(7, 5, 128, 128)
    for v in (dx, dy):
        assert v.min() == -5 and v.max() == 5
        assert abs(float(v.mean())) < 0.1 and abs(float(v.var()) - 10) < 0.5
    assert np.array_equal(dx, prerender.vector_map(7, 5, 128, 128)[0])
    assert not np.array_equal(dx, prerender.vector_map(8, 5, 128, 128)[0])
    assert not prerender.vector_map(7, 0, 8, 8)[0].any()
    u = ir.Unit("main", "0123456789abcdef", ())
    assert prerender.seed(u, 24) == prerender.seed(u, 24) != prerender.seed(u, 39)
    assert prerender.seed(u, 24) != prerender.seed(ir.Unit("other", "0123456789abcdef", ()), 24)
    with pytest.raises(prerender.PrerenderError):
        prerender.vector_map(7, 257)


def test_the_displacement_at_full_level_is_half_the_map_value_floored() -> None:
    assert prerender.applied(np.array([-3, -2, -1, 0, 1, 3])).tolist() == [-2, -1, -1, 0, 0, 1]


def _reference(frame: np.ndarray, hx: np.ndarray, hy: np.ndarray) -> np.ndarray:
    """A-4 section 3.4 read pixel by pixel in Python integers (an independent path to compare with)."""
    h, w, c = frame.shape
    out = np.zeros_like(frame)

    def px(x: int, y: int) -> list[int]:
        return [int(v) for v in frame[y, x]] if 0 <= x < w and 0 <= y < h else [0] * c

    for y in range(h):
        for x in range(w):
            ax, ay = int(hx[y, x]), int(hy[y, x])
            sx, sy, fx, fy = x + ax // 8, y + ay // 8, ax % 8, ay % 8
            p00, p01, p10, p11 = px(sx, sy), px(sx + 1, sy), px(sx, sy + 1), px(sx + 1, sy + 1)
            for k in range(c):
                top = p01[k] + (p00[k] - p01[k]) * (8 - fx) // 8
                bottom = p11[k] + (p10[k] - p11[k]) * (8 - fx) // 8
                out[y, x, k] = bottom + (top - bottom) * (8 - fy) // 8
    return out


def test_a_pixel_is_sourced_bilinearly_in_eighths_with_the_border_transparent_black() -> None:
    """A-4 section 3.4 on a random frame with displacements up to three pixels past every edge; and hand values: a
    whole pixel to the right copies the neighbour and pulls black in at the edge, an eighth floors, a fraction below
    zero takes the left neighbour."""
    r = random.Random(3)
    frame = np.array([[[r.randrange(256) for _ in range(4)] for _ in range(11)] for _ in range(9)], np.uint8)
    hx, hy = (np.array([[r.randint(-24, 24) for _ in range(11)] for _ in range(9)], np.int32) for _ in range(2))
    assert np.array_equal(prerender.displace(frame, hx, hy), _reference(frame, hx, hy))
    row = np.array([[[0, 0, 0, 0], [3, 3, 3, 3], [200, 200, 200, 200]]], np.uint8)
    zero = np.zeros((1, 3), np.int32)
    assert prerender.displace(row, zero + 8, zero)[0, :, 0].tolist() == [3, 200, 0]
    assert prerender.displace(row, zero + 1, zero)[0, 0, 0] == 0  # 3 + floor(-3 x 7 / 8)
    assert prerender.displace(row, zero + 4, zero)[0, 0, 0] == 1  # 3 + floor(-3 x 4 / 8)
    assert prerender.displace(row, zero - 1, zero)[0, 0, 0] == 0  # the left neighbour is the border: 0 + floor(0)
    assert prerender.displace(row, zero - 1, zero)[0, 2, 0] == 175  # 200 + floor((3 - 200) / 8)
    assert np.array_equal(prerender.displace(row, zero, zero), row)


def test_a_variant_darkens_the_band_along_the_frames_border_only() -> None:
    """An opaque frame at strength 256 (up to 16 pixels): samples past the border pull transparent black into the
    band along each edge; deep inside the frame alpha stays full (A-4 section 3.4's edges)."""
    frame = np.full((48, 48, 4), 255, np.uint8)
    v = prerender.variant(frame, 1, 256)
    assert v[..., 3].min() < 255 and (v[17:-17, 17:-17, 3] == 255).all()
    assert np.array_equal(v, prerender.variant(frame, 1, 256))


# ---- the replay: what a diffusion shows and what fails --------------------------------------------------------------


def obj_set(n: int, asset: ir.AssetRef, x: int = 0, obj: int = 0, blend: int = 0, flags: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=asset, x=x, y=0, scale=ONE, angle=0, origin_x=0, origin_y=0, opacity=255,
        key=16, blend=blend, fade=0, flags=flags, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def tween(n: int, props: int, x: int = 0, opacity: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_TWEEN", n, obj=0, props=props, x=x, y=0, scale=ONE, angle=0, opacity=opacity, time=ir.imm(500),
        curve_move=CURVE, curve_rot=CURVE, flags=0, stop=0, stop_new=0,
    )  # fmt: skip


def shake(n: int, target: int) -> ir.Op:
    return ir.op(
        "SHAKE", n, target=target, amplitude=4, segment=ir.imm(4), tick=4, decay=0, angle=0, spread=0, count=2,
        unit=16, distance=0, seed=0, flags=0,
    )  # fmt: skip


def on(n: int, step: int = 0) -> ir.Op:
    return ir.op("DIFFUSE", n, step=step, level=256, time=0, strength=10 + step, flags=0)


OFF = ir.op("DIFFUSE_OFF", 90, time=0, lead=0, tail=0)


def run(*body: ir.Item, steps: int = 2) -> tuple[prerender.Watch, list[str], dict[str, ir.Unit]]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    units = {"main": u}
    w = prerender.Watch({"main": u.body}, {})
    replay.explore(units, ["main"], {}, w)
    return w, prerender.failures(w, units, {"main": tuple(range(10, 10 + steps))}), units


def table(w: prerender.Watch, units: dict[str, ir.Unit], steps: int = 2) -> tuple[dict[str, ir.Unit], list[str]]:
    """The units with their variant tables and the failures of `tables` and of `missing` on them."""
    strengths = {"main": tuple(range(10, 10 + steps))}
    got, bad = prerender.tables(w, units, strengths)
    with_tables = {n: replace(u, variants=got.get(n, ())) for n, u in units.items()}
    return with_tables, bad + prerender.missing(w, with_tables, strengths)


def test_each_step_records_every_picture_it_shows_and_a_transition_ends_the_diffusion() -> None:
    """The background, an object staged and applied by a COMMIT_NOW, a cross-fade's new picture: all under the step
    they show in; a full-screen transition deletes the diffusion with its batch, so what it shows after is plain."""
    staged = obj_set(3, B, flags=int(g.ObjFlags.STAGED))
    w, bad, _ = run(
        ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE),
        on(2),
        staged,
        ir.op("COMMIT_NOW", 4, flags=0, tail=0),
        on(5, 1),
        ir.op("BG_FADE", 6, asset=M, time=100, curve=CURVE),
        ir.Batch(ir.op("COMMIT_FADE", 7, time=0, curve=CURVE, clear_below=100, frees=0, lead=0)),
        obj_set(8, A, x=64),
    )
    assert bad == []
    shown = {k: {p for p, _ in v} for (_, k), v in w.shown.items()}
    assert shown == {0: {A.identity, B.identity}, 1: {A.identity, B.identity, M.identity}}
    assert len({x for v in w.xfades.values() for x in v}) == 1


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ((obj_set(1, A), on(2), tween(3, int(g.TweenProps.X), x=160)), "tween"),
        ((obj_set(1, A), shake(2, 0), on(3)), "running"),
        ((obj_set(1, A), on(2), shake(3, int(g.Target.SCENE))), "shake"),
        (
            (
                ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE),
                on(2),
                ir.op(
                    "XFORM",
                    3,
                    target=int(g.Target.BACKGROUND),
                    x=0,
                    y=0,
                    scale=2 * ONE,
                    scale_y=2 * ONE,
                    time=100,
                    curve_move=CURVE,
                    curve_scale=CURVE,
                    flags=0,
                ),
            ),
            "xform",
        ),
    ],
)
def test_a_layer_that_moves_under_a_diffusion_fails(body: tuple[ir.Item, ...], why: str) -> None:
    """Seeds of the moving check (render.md section 8.1: such a layer has no variant), each failing for its reason."""
    _, bad, _ = run(*body)
    assert f"({why} at unit" in bad[0] and "has no variant" in bad[0]  # (a moved layer also shows at two placements)
    assert all("moves on screen" not in b for b in bad[1:])


SCENE_XFORM = ir.op(
    "XFORM", 3, target=int(g.Target.SCENE), x=0, y=0, scale=2 * ONE, scale_y=2 * ONE, time=100, curve_move=CURVE,
    curve_scale=CURVE, flags=0,
)  # fmt: skip


@pytest.mark.parametrize(
    ("move", "why"),
    [
        (ir.op("OBJ_SCROLL", 3, obj=0, speed=32, stop=0, stop_new=0), "scroll"),
        (SCENE_XFORM, "xform"),
        (ir.op("SWAY", 3, obj=0, period=8, amplitude=ONE, speed=ONE, tick=16, ramp=0, unit=16), "sway"),
    ],
)
def test_a_scroll_a_scene_transform_and_a_sway_under_a_diffusion_each_fail_as_a_move(move: ir.Op, why: str) -> None:
    """The critic's blind classes P1-P3 (record 220): a scroll of a shown picture, a scene transform over a shown scene
    and a sway with an amplitude each move a layer on screen under diffusion (render.md section 8.1)."""
    _, bad, _ = run(obj_set(1, A), on(2), move)
    assert bad and f"({why} at unit" in bad[0] and "has no variant" in bad[0], (
        f"P1-P3: a {why} under a diffusion must fail as a layer moving on screen (render.md 8.1), got {bad[:1]}"
    )


def test_what_does_not_move_a_layer_passes() -> None:
    """An opacity tween, a tween to the placement held, a new set-up elsewhere after a removal, the screen's quake and
    a diffusion turned off before a move."""
    _, bad, _ = run(
        obj_set(1, A),
        on(2),
        tween(3, int(g.TweenProps.OPACITY), opacity=10),
        tween(4, int(g.TweenProps.X), x=0),
        ir.op("OBJ_REMOVE", 5, obj=0, fade=0, flags=0, stop=0, stop_new=0, free=0),
        obj_set(6, B, x=96),
        OFF,
        tween(91, int(g.TweenProps.X), x=320),
    )
    assert bad == []


def test_a_rule_mask_under_an_option_a_diffusion_fails() -> None:
    """Minor 4 of the critic (record 220): no variant gives a diffused rule mask, so a background rule change, or a rule
    transition whose batch keeps the diffusion, under an option-A diffusion fails; a clearing one ends the diffusion
    with its batch and passes (render.md section 8.1)."""
    bg_rule = ir.op("BG_RULE", 3, asset=B, mask=M, time=100, curve=CURVE, soft=0)
    keep = ir.Batch(ir.op("COMMIT_RULE", 3, mask=M, time=0, curve=CURVE, soft=0, clear_below=0, frees=0, lead=0))
    clear = ir.Batch(ir.op("COMMIT_RULE", 3, mask=M, time=0, curve=CURVE, soft=0, clear_below=100, frees=0, lead=0))
    for rule in (bg_rule, keep):
        _, bad, _ = run(obj_set(1, A), on(2), rule)
        assert any("rule mask runs under the diffusion" in b for b in bad), f"minor 4: a rule under diffusion, {bad}"
    assert run(obj_set(1, A), on(2), clear)[1] == []


def test_one_picture_at_two_placements_in_a_step_fails() -> None:
    """Two contents for one (picture, step) key of the unit's table (a seed of the table's check)."""
    w, bad, units = run(obj_set(1, A), on(2), obj_set(3, A, x=160, obj=1))
    assert bad == []
    _, bad = table(w, units)
    assert len(bad) == 2 and "needs 2 variants at step 0" in bad[0] and "has no variant in the unit's table" in bad[1]


def test_two_sites_of_a_unit_share_each_strengths_variants_in_one_table() -> None:
    """Ruling W4-R14: the maps are the unit's and the strength's, so two sites showing a picture at one placement and
    step need one variant; the table is sorted by (picture, step) and survives the IR's JSON dump."""
    bg = ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE)
    w, bad, units = run(bg, on(2), obj_set(3, B), on(2, 1), OFF, bg, on(5), on(5, 1), OFF)
    with_tables, bad2 = table(w, units)
    assert bad == bad2 == []
    t = with_tables["main"].variants
    assert [(v.asset.identity, v.step) for v in t] == [
        (A.identity, 0),
        (A.identity, 1),
        (B.identity, 0),
        (B.identity, 1),
    ]
    assert ir.from_json(ir.to_json(with_tables["main"])).variants == t


def test_a_shown_picture_without_its_variant_fails() -> None:
    """`missing` checks the table the IR holds: an entry dropped or pointing at another variant fails (seeds)."""
    w, _, units = run(ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE), on(2), obj_set(3, B), OFF)
    with_tables, bad = table(w, units)
    assert bad == []
    t = with_tables["main"].variants
    strengths = {"main": (10, 11)}
    dropped = {"main": replace(with_tables["main"], variants=t[1:])}
    assert len(prerender.missing(w, dropped, strengths)) == 1
    other = replace(t[0], variant=t[1].variant)
    wrong = {"main": replace(with_tables["main"], variants=(other, *t[1:]))}
    assert "has no variant in the unit's table" in prerender.missing(w, wrong, strengths)[0]


def test_the_ir_refuses_a_variant_table_out_of_order_or_with_a_key_twice() -> None:
    v = ir.Variant(A, 0, ir.AssetRef("diffuse:0,10,bg:" + A.identity))
    with pytest.raises(ir.IrError, match="variant table"):
        ir.Unit("main", "0123456789abcdef", (), (), (v, v))
    with pytest.raises(ir.IrError, match="variant table"):
        ir.Unit("main", "0123456789abcdef", (), (), (replace(v, step=1), v))


def test_a_step_without_its_strength_fails() -> None:
    _, bad, _ = run(obj_set(1, A), on(2, step=3))
    assert bad == ["prerender: step 3 of the diffusion of unit " + f"{ir.Unit('main', '0' * 16, ()).file_hash:016x}"
                   " site 0x2 has no strength from the lowering"]  # fmt: skip


@pytest.mark.parametrize(
    ("body", "what"),
    [
        ((obj_set(1, A, blend=int(g.Blend.HARD_LIGHT)), on(2)), "diffusion"),
        (
            (
                obj_set(1, A, blend=int(g.Blend.HARD_LIGHT)),
                ir.op("OBJ_XFADE", 2, obj=0, asset=B, origin_x=0, origin_y=0, time=100, flags=0),
            ),
            "cross-fade",
        ),
        (
            (obj_set(1, A, blend=int(g.Blend.HARD_LIGHT)), obj_set(2, B, flags=int(g.ObjFlags.XFADE_SHOWN))),
            "cross-fade",
        ),
        ((obj_set(1, A, blend=int(g.Blend.HARD_LIGHT)), ir.op("OBJ_MASK", 2, obj=0, mask=M, flags=0)), "mask"),
        ((obj_set(1, ir.AssetRef(f"bake-mask:0,0:{A.identity},{M.identity}"), blend=int(g.Blend.HARD_LIGHT)),), "mask"),
    ],
)
def test_a_hard_light_object_in_a_cross_fade_a_mask_or_a_diffusion_fails(body: tuple[ir.Item, ...], what: str) -> None:
    """render.md section 2: the two-pass terms are drawn over the frame, so none of these can hold (seeds of each)."""
    w, bad, _ = run(*body)
    assert len(w.hard) == 1 and len(bad) == 1 and f"takes part in a {what} at" in bad[0]


def test_a_hard_light_object_alone_passes_and_its_set_up_names_one_asset_of_its_terms() -> None:
    """Ruling LR-2: a hard-light picture is one derived asset holding both terms, which its OBJ_SET names (the blend
    says it is the pair); an OBJ_SET of another blend keeps its picture (seeds: no rewrite, or a rewrite of every
    OBJ_SET, fails here)."""
    w, bad, units = run(obj_set(1, A, blend=int(g.Blend.HARD_LIGHT)), on(2, 0), OFF)
    assert w.hard and "diffusion" in bad[0]  # shown under the diffusion
    w, bad, units = run(obj_set(1, A, blend=int(g.Blend.HARD_LIGHT)), obj_set(2, B, obj=1))
    assert bad == [] and prerender.hard_light_key(A.identity) == f"hard-light::{A.identity}"
    facts = prerender.facts(w, units, {}, [])
    assert facts["hard_light"] == {"set_ups": 1, "pictures": 1, "terms": 2}
    lit = prerender.hard_lit(units)
    assert [o["asset"] for o in lit["main"].ops() if o.name == "OBJ_SET"] == [
        ir.AssetRef(f"hard-light::{A.identity}"),
        B,
    ]
    assert prerender.hard_lit(lit) == lit  # once named, it stays


def test_a_variants_key_names_what_decides_its_pixels() -> None:
    """One key, one content (ADR-0090): the seed, the strength and where the picture lies are in the key."""
    k = prerender.variant_key(A.identity, ("obj", 0, 0, ONE, 0, 0, 0), 5, 24)
    assert k == f"diffuse:0000000000000005,24,obj.0.0.65536.0.0.0:{A.identity}"
    assert k != prerender.variant_key(A.identity, ("obj", 16, 0, ONE, 0, 0, 0), 5, 24)
    assert k != prerender.variant_key(A.identity, ("obj", 0, 0, ONE, 0, 0, 0), 6, 24)
    assert k != prerender.variant_key(A.identity, ("obj", 0, 0, ONE, 0, 0, 0), 5, 39)


def test_a_backgrounds_transform_and_the_scenes_name_different_variants() -> None:
    """Ruling LR-2: a background under its own transform and one under the scene's transform of the same values are
    different contents, so their keys differ (seed: the scene's transform recorded without its marker fails here)."""
    xf = (16, 32, ONE, ONE)
    bg = ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE)
    own = ir.op("XFORM", 3, target=int(g.Target.BACKGROUND), x=xf[0], y=xf[1], scale=ONE, scale_y=ONE, time=0,
                curve_move=CURVE, curve_scale=CURVE, flags=0)  # fmt: skip
    scene = replace(own, args=(int(g.Target.SCENE), *own.args[1:]))
    w1, _, _ = run(bg, own, on(4), OFF)
    w2, _, _ = run(bg, scene, on(4), OFF)
    (got1,) = (w for p, w in w1.shown[(prerender.Site("main", 4), 0)] if p == A.identity)
    (got2,) = (w for p, w in w2.shown[(prerender.Site("main", 4), 0)] if p == A.identity)
    assert got1 == ("bg", *xf) and got2 == ("bg", "scene", *xf)
    assert prerender.variant_key(A.identity, got1, 5, 24) != prerender.variant_key(A.identity, got2, 5, 24)


def test_the_flicker_facts_count_one_step_of_variants_for_io_and_two_for_ram() -> None:
    w, _, units = run(ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE), on(2, 0), obj_set(3, B), on(2, 1), OFF)
    with_tables, _ = table(w, units)
    d = prerender.facts(w, with_tables, {"main": (10, 11)}, [])["diffusion"]
    assert isinstance(d, dict)
    each = 480 * 360 * 4
    assert (d["sites"], d["steps"], d["pictures"], d["variants"], d["flicker_variants_per_step"]) == (1, 2, 2, 4, 2)
    assert (d["flicker_io_bytes_per_step"], d["flicker_ram_bytes"]) == (2 * each, 4 * each)


EACH = 12 * 65536  # a canvas-sized variant in the pool: 480 x 360 texels in 12 blocks


def test_a_run_whose_step_cannot_read_its_variants_takes_option_b_at_every_site() -> None:
    """Ruling W4-R18 item 1 (render.md section 8.1): option A reads the next step's variants while the current one
    shows. A run of the diffusion (its DIFFUSEs until it ends) where a step lasts less than the plan's rule needs for
    the next step's variants (resources.md section 6) takes option B at each of its sites; where every step gives the
    read its time, A; a run ended between two DIFFUSEs changes no step (seeds: a rule that ignores the variants' bytes,
    marks only the late site, or carries a run across its end fails here)."""
    bg = ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE)
    w, _, _ = run(bg, on(2), obj_set(3, B), on(4, 1), OFF)
    s2, s4 = prerender.Site("main", 2), prerender.Site("main", 4)
    need = preload.needed_us(2 * EACH)  # step 1 shows two pictures: two variants to read
    assert need > preload.needed_us(0) + 250_000  # the bytes count: two variants' read at the plan's rate
    fits = prerender.fit(w, [[(0, s2, 0), (need, s4, 1), (need + 1, None, 0)]], EACH)
    assert fits.warp == frozenset() and fits.changes == ((s4, need, need),) and fits.unmet == ()
    late = prerender.fit(w, [[(0, s2, 0), (need - 1, s4, 1), (need + 1, None, 0)]], EACH)
    assert late.warp == {s2, s4}
    ended = prerender.fit(w, [[(0, s2, 0), (1, None, 0), (2, s4, 1)]], EACH)
    assert ended.warp == frozenset() and ended.changes == ()
    assert prerender.fit(w, [], EACH).unmet == ()  # each site has one step: none steps its strength


def test_an_option_b_site_has_no_variants_nothing_to_fail_and_is_counted() -> None:
    """At a site that takes option B the unit's table holds no variant (render.md section 8.1: none is needed), a layer
    may move under it (the warp is of the drawn band) and the facts count it with the step and read that decided it;
    an unmet stepping site is listed (seeds: a table or the moving check that ignores option B fails here)."""
    bg = ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE)
    w, _, units = run(bg, obj_set(2, B), on(3), on(3, 1), tween(4, int(g.TweenProps.X), x=160), OFF)
    site = prerender.Site("main", 3)
    assert prerender.fit(w, [], EACH).unmet == (site,)
    fitted = prerender.fit(w, [[(0, site, 0), (300_000, site, 1), (600_000, None, 0)]], EACH)
    assert fitted.warp == {site}  # step 1's three variants (the object at two placements) need 400 ms
    strengths = {"main": (10, 11)}
    assert prerender.failures(w, units, strengths) != []  # A: the moved background has no variant
    w.warp = fitted.warp
    assert prerender.failures(w, units, strengths) == []
    with_tables, bad = table(w, units)
    assert with_tables["main"].variants == () and bad == []
    d = prerender.facts(w, with_tables, strengths, [], fitted, 12)["diffusion"]
    assert isinstance(d, dict)
    read = preload.needed_us(3 * EACH) // 1000
    assert (d["warp_sites"], d["warp_step_min_ms"], d["warp_step_read_ms"]) == (1, 300, read)
    assert (d["flicker_site_variants"], d["flicker_site_blocks"], d["variants"]) == (5, 60, 0)


def test_an_option_b_site_carries_the_warp_flag_and_its_strength() -> None:
    """Ruling W4-R19: the runtime learns at the op that a site takes option B, with the strength its warp draws with;
    an option-A site keeps its flags, another unit stays as it was (seeds: the flag set on every site, or on none, or
    the strength dropped fails here)."""
    a, b = prerender.Site("main", 3), prerender.Site("main", 5)
    u = ir.Unit("main", "0123456789abcdef", (on(3), on(5, 1), OFF, ir.op("END", 99)))
    other = ir.Unit("other", "0123456789abcdef", (on(3), ir.op("END", 99)))
    got = prerender.warped({"main": u, "other": other}, [a])
    ops = [o for o in got["main"].ops() if o.name == "DIFFUSE"]
    assert [(o["flags"], o["strength"], o["step"]) for o in ops] == [(int(g.DiffuseFlags.WARP), 10, 0), (0, 11, 1)]
    assert got["other"] is other and prerender.warped({"main": u}, [])["main"] is u
    assert [o["flags"] for o in prerender.warped({"main": u}, [a, b])["main"].ops() if o.name == "DIFFUSE"] == [1, 1]


def test_a_site_a_flag_decides_is_measured_from_the_state_the_replay_enters_its_unit_with() -> None:
    """The fit's sessions start from each state the whole-game replay enters the unit with (`Reach.entries`): a site
    only a flag another session sets reaches is met there, so it is measured, not left unmet (a seed: sessions from
    the empty state alone leave it unmet)."""
    flag = ir.Val(g.ValKind.GFLAG, 1)
    main = ir.Unit(
        "main",
        "0123456789abcdef",
        (
            ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE),
            ir.op("JUMP_IF", 2, a=flag, cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("two")),
            on(4), ir.op("WAIT", 3, time=200, flags=0), on(4, 1), OFF,
            ir.op("JUMP", 5, target=ir.LabelRef("end")),
            ir.Label("two"),
            on(6), ir.op("WAIT", 7, time=200, flags=0), on(6, 1), OFF,
            ir.Label("end"),
            ir.op("END", 99),
        ),
    )  # fmt: skip
    setter = ir.Unit("setter", "0123456789abcdee", (ir.op("SET", 1, dst=flag, src=ir.imm(1)), ir.op("END", 2)))
    units = {"main": main, "setter": setter}
    w = prerender.Watch({n: u.body for n, u in units.items()}, {})
    reach = replay.explore(units, ["setter", "main"], {}, w)
    assert len(reach.entries["main"]) == 2  # with the flag unset and set
    clock = tl.Timeline(units, tl.Pacing({}, Fraction(45)), {})
    events = cpr._events(units, clock, ["main"], reach.entries)
    assert sorted({e[1].src for ev in events for e in ev if e[1] is not None}) == [4, 6]
    fitted = prerender.fit(w, events, EACH)
    assert fitted.unmet == () and fitted.warp == {prerender.Site("main", 4), prerender.Site("main", 6)}
    alone = prerender.fit(w, cpr._events(units, clock, ["main"], {}), EACH)
    assert alone.unmet == (prerender.Site("main", 6),)


def test_the_fit_runs_every_unit_from_which_a_stepping_diffusion_is_run() -> None:
    """The state a caller brings may decide which path reaches a site: the stepping unit's callers, direct and through
    others, run their sessions too (a seed: the stepping unit alone)."""

    def call(n: int, u: str) -> ir.Op:
        return ir.op("CALL", n, unit=ir.UnitRef(u), mode=0)

    units = {
        "top": ir.Unit("top", "0123456789abcdea", (call(1, "mid"), ir.op("END", 2))),
        "mid": ir.Unit("mid", "0123456789abcdeb", (call(1, "sub"), ir.op("RET", 2))),
        "sub": ir.Unit("sub", "0123456789abcdec", (on(1), ir.op("RET", 2))),
        "other": ir.Unit("other", "0123456789abcded", (ir.op("END", 1),)),
    }
    assert cpr._callers(units, {"sub"}) == ["mid", "sub", "top"]


def test_the_narrow_path_blur_sites_are_listed() -> None:
    """render.md section 7: W = 2 x round(L x 3/8) + 1, half up; W at most 7 takes the narrow path (L up to 9)."""
    assert [prerender.blur_width(lv) for lv in (2, 4, 9, 10, 255)] == [3, 5, 7, 9, 193]
    u = ir.Unit(
        "main",
        "0123456789abcdef",
        tuple(ir.op("BLUR", n, level=lv, time=0, factor_shift=0) for n, lv in ((1, 9), (2, 10))),
    )
    assert prerender.blurs({"main": u}) == [("main", 1, 9)]
