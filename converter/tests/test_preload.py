# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 9 (decision D10 of wave 4; resources.md sections 4-6; ADR-0022): the working set (`ir.residency`: a picture's
blocks at its stored scale and variants as 8888 tiles, what a frame pins on every path of the whole-game replay) and
the preload plan (`ir.preload`: the placement rule, kept assets, start loads and short uses, the inserted `PRELOAD`s
that take no time), with INV-MEM-3 and INV-IO-1 checked at every item and their seeded errors."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from fractions import Fraction

import pytest

from pinsets import (
    BG,
    CURVE,
    FRAMES,
    ONE,
    TABLE,
    TILES,
    A,
    B,
    Frames,
    M,
    obj_set,
    pins_of,
    states,
    tween,
    unit,
    wait_fx,
)
from utsusemi.cli import preload as cp
from utsusemi.cli import preload_facts as cpf
from utsusemi.common import JsonObject
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import preload, prerender, replay, residency, span
from utsusemi.ir import timeline as tl

# ---- sizes -----------------------------------------------------------------------------------------------------------


def test_a_pictures_blocks_are_its_stored_texels_in_8888_tiles_per_variant() -> None:
    """render.md section 10: one 126-texel payload per 64 KiB block; the texels are the frame times the variant's
    scale of canvas scale times 3/8, rounded up (8888 everywhere: decision D10's upper bound)."""
    s = residency.Sizes(FRAMES, TABLE, TILES)
    assert s.blocks(A.identity, Fraction(1)) == 4 * 3  # 480 x 360
    assert s.blocks(A.identity, Fraction(2)) == 8 * 6  # 960 x 720
    assert s.blocks(B.identity, Fraction(1)) == 1  # 126 x 126: exactly one payload
    assert s.card(A.identity) == 48 + 12
    flip = residency.Sizes(Frames({"flipbook:4,100:x": residency.Frame(337, 10, 4)}), {}, TILES)
    assert flip.blocks("flipbook:4,100:x", Fraction(1)) == 4 * 2  # four patterns of 127 texels: two blocks each
    assert flip.unsized == set() and flip.chain("flipbook:4,100:x") == (Fraction(1),)
    assert flip.unsized == {"flipbook:4,100:x"}  # never drawn by the scale pass: taken at canvas scale, counted
    assert s.blocks("diffuse:1,6,0:" + A.identity, Fraction(1)) == 12  # a canvas-sized variant
    with pytest.raises(residency.ResidencyError):
        s.blocks("src:p/unknown:" + "0" * 16, Fraction(1))


def test_a_draw_selects_the_variant_at_or_above_its_scale() -> None:
    s = residency.Sizes(FRAMES, TABLE, TILES)
    assert s.drawn(A.identity, (Fraction(1), Fraction(1))) == [(f"half:1:{A.identity}", 12)]
    assert s.drawn(A.identity, (Fraction(3, 2), Fraction(3, 2))) == [(A.identity, 48)]
    assert s.drawn(A.identity, (Fraction(1), Fraction(3))) == [(A.identity, 48), (f"half:1:{A.identity}", 12)]


# ---- what a frame pins ---------------------------------------------------------------------------------------------


def test_a_zoom_across_a_variant_boundary_pins_both_variants_until_a_wait_settles_it() -> None:
    """resources.md section 4 and render.md section 10: every variant a frame draws, two during a zoom across a
    boundary; the replay has no clock, so the tween runs until a wait on its object."""
    got = states(unit(obj_set(1, A), tween(2, 2 * ONE), ir.op("WAIT", 3, time=10, flags=0), wait_fx(4, 0)))
    half = f"half:1:{A.identity}"
    assert got[0] == {half: 12}
    assert got[1] == {A.identity: 48, half: 12}
    assert got[2] == {A.identity: 48, half: 12}  # still running: no wait on it yet
    assert got[3] == {A.identity: 48}


def test_an_outgoing_layer_stays_pinned_until_a_wait_and_a_plain_set_drops_it() -> None:
    fade = int(g.ObjFlags.FADE_OUT_SHOWN)
    got = states(unit(obj_set(1, B), obj_set(2, BG, flags=fade), wait_fx(3, 0), obj_set(4, B), obj_set(5, M)))
    assert got[1] == {BG.identity: 12, B.identity: 1}
    assert got[2] == {BG.identity: 12}
    assert got[4] == {M.identity: 12}


def test_a_staged_picture_is_pinned_and_a_commit_now_applies_it_with_the_old_scene() -> None:
    """The staged batch is pinned (resources.md section 4) and applies at its batch, a transition's or a COMMIT_NOW's
    (ruling W4-R11: every replay observer applies staged changes at COMMIT_NOW too); the commit's frames draw the scene
    before the batch, then after it."""
    staged = int(g.ObjFlags.STAGED)
    got = states(unit(obj_set(1, B), obj_set(2, A, sc=2 * ONE, flags=staged), ir.op("COMMIT_NOW", 3, flags=0, tail=0)))
    assert got[1] == {B.identity: 1, A.identity: 48}
    p = pins_of(unit(obj_set(1, B, obj=1), obj_set(2, A, sc=2 * ONE, flags=staged), ir.op("COMMIT_NOW", 3, flags=0,
                                                                                            tail=0)))  # fmt: skip
    s = p.start()
    for k in range(3):
        assert isinstance(s, residency.State)
        s = p.advance(s, "main", k)[0]
    assert isinstance(s, residency.State) and s.staged == () and s.obj(0) is not None
    assert p.pinned(s) == {B.identity: 1, A.identity: 48}


def test_a_staged_cross_fade_that_draws_nothing_pins_nothing() -> None:
    """OBJ_XFADE with only_shown does nothing on an object that shows nothing, staged too (spec/bytecode.toml: a change
    of its batch that draws nothing), so its picture is never drawn and a PRELOAD of it would never be used: its pin
    would stay until the pool is full (the whole game's US_E_MEM_POOL ends, brief 354). The staged batch pins such a
    picture only where the object shows one when the batch applies the op: shown now, or given one by an earlier op of
    the batch, and not taken by an earlier staged removal. Seed: every staged cross-fade's picture pinned."""
    staged, only = int(g.ObjFlags.STAGED), int(g.ObjFlags.STAGED | g.ObjFlags.ONLY_SHOWN)

    def xfade(n: int, obj: int, flags: int) -> ir.Op:
        return ir.op("OBJ_XFADE", n, obj=obj, asset=B, origin_x=0, origin_y=0, time=100, flags=flags)

    def remove(n: int, obj: int) -> ir.Op:
        return ir.op("OBJ_REMOVE", n, obj=obj, fade=0, flags=staged, stop=0, stop_new=0, free=0)

    commit = ir.op("COMMIT_NOW", 9, flags=0, tail=0)
    got = states(unit(obj_set(1, A, sc=2 * ONE), xfade(2, 1, only), xfade(3, 0, only), commit))
    assert got[1] == {A.identity: 48}, f"only_shown: a staged cross-fade on an empty object is pinned, got {got[1]}"
    assert got[2] == {A.identity: 48, B.identity: 1}
    got = states(unit(obj_set(1, A, sc=2 * ONE, obj=1, flags=staged), xfade(2, 1, only), commit))
    assert B.identity in got[1], "only_shown: an object the batch gives a picture first takes the cross-fade"
    got = states(unit(obj_set(1, A, sc=2 * ONE), remove(2, 0), xfade(3, 0, only), commit))
    assert B.identity not in got[2], "only_shown: an object a staged removal empties first takes no cross-fade"
    assert B.identity in states(unit(xfade(1, 0, staged), commit))[0]  # without only_shown it appears on an empty one


def keyed(n: int, asset: ir.AssetRef, obj: int, key: int) -> ir.Op:
    """An OBJ_SET at sort key `key`."""
    o = obj_set(n, asset, obj=obj)
    names = [x.name for x in o.spec.fixed]
    return ir.op("OBJ_SET", n, **dict(zip(names, o.args, strict=True)) | {"key": key})


def test_a_transition_frees_only_the_objects_below_its_clear() -> None:
    """The critic's blind class D1 (record 220): a full-screen transition frees the objects whose sort key is below its
    `clear_below`; an object at or above it stays shown and pinned."""
    clear = ir.Batch(ir.op("COMMIT_FADE", 3, time=0, curve=CURVE, clear_below=17, frees=0, lead=0))
    got = states(unit(keyed(1, B, 0, 16), keyed(2, M, 1, 40), clear, ir.op("WAIT", 4, time=10, flags=0)))
    assert got[3] == {M.identity: 12}, f"D1: an object above the clear stays pinned after the transition, got {got[3]}"


def test_an_objects_mask_and_a_running_rule_mask_are_pinned() -> None:
    """The critic's blind classes D3 and D5 (record 220): an object's mask (`OBJ_MASK`) is pinned with its object, and a
    rule transition's mask while the transition runs (until a wait on the scene)."""
    got = states(unit(obj_set(1, B), ir.op("OBJ_MASK", 2, obj=0, mask=M, flags=0)))
    assert got[1] == {B.identity: 1, M.identity: 12}, f"D3: an object's mask is pinned with it, got {got[1]}"
    rule = ir.Batch(ir.op("COMMIT_RULE", 2, mask=A, time=0, curve=CURVE, soft=0, clear_below=0, frees=0, lead=0))
    got = states(unit(obj_set(1, B), rule, ir.op("WAIT", 3, time=10, flags=0), wait_fx(4, int(g.Target.SCENE))))
    assert got[2] == {B.identity: 1, f"half:1:{A.identity}": 12}, f"D5: a running rule mask is pinned, got {got[2]}"
    assert got[3] == {B.identity: 1}


def test_a_commit_is_measured_with_the_scene_before_its_batch_and_the_one_after() -> None:
    """The critic's blind class D8 (record 220): the commit's frames draw the scene before the batch (the frame that
    copies SNAP) and then the one after it, so the working set at a commit is both: a zoom-through whose turn draws the
    new background's larger variant while the cleared object still shows before it takes 72 blocks, more than either
    scene alone (24 before, 60 after)."""
    zoom = ir.op(
        "COMMIT_MOVE", 3, mode=int(g.Move.ZOOM_THROUGH), time=0, curve=CURVE, scale=2 * ONE, hold=0, clear_below=17,
        frees=0, lead=0,
    )  # fmt: skip
    u = unit(obj_set(1, BG), ir.op("BG_SET", 2, asset=A), ir.Batch(zoom), ir.op("WAIT", 4, time=10, flags=0))
    p = pins_of(u)
    replay.explore({"main": u}, ["main"], {}, p)
    got = p.peaks[0].blocks
    assert got == 72, f"D8: a commit's working set is the scene before and after it, got {got}"


def test_a_removal_frees_its_mask_and_a_rain_pins_its_mask() -> None:
    """Minors 1 and 5 of the critic (record 220): `OBJ_REMOVE` frees the object's mask with it (its doc: the mask still
    masks the picture its fade draws, until a wait on the object ends the fade), and a rain's mask (culled on the CPU)
    is pinned while the rain runs, until a transition's clear or its stop's wait."""
    remove = ir.op("OBJ_REMOVE", 3, obj=0, fade=300, flags=0, stop=0, stop_new=0, free=0)
    got = states(unit(obj_set(1, B), ir.op("OBJ_MASK", 2, obj=0, mask=M, flags=0), remove, wait_fx(4, 0)))
    assert got[2] == {B.identity: 1, M.identity: 12} and got[3] == {}, f"minor 1: OBJ_REMOVE frees the mask, got {got}"
    rain = ir.op("RAIN", 1, on=1, mask=M, color=0, amount=10, stage=16, redraw=16, key=46, time=0, flags=0)
    stop = ir.op("RAIN", 2, on=0, mask=None, color=0, amount=0, stage=16, redraw=0, key=46, time=0, flags=0)
    got = states(unit(rain, stop, wait_fx(3, int(g.Target.RAIN))))
    assert got[0] == {M.identity: 12} and got[1] == {M.identity: 12} and got[2] == {}, (
        f"minor 5: a rain pins its mask while it runs, got {got}"
    )


def test_the_lights_picture_is_pinned_while_the_particle_layer_runs() -> None:
    """Ruling LR-40: `PARTICLES` names the lights' picture, pinned like any picture (no longer a system picture the
    runtime keeps) until its stop's fade ends (a wait on the layer) or a full-screen transition deletes the layer."""
    on = ir.op("PARTICLES", 1, kind=int(g.Particles.LIGHTS), interval=4, speed=0, key=7, time=0, picture=M)
    off = ir.op("PARTICLES_OFF", 2, time=100, flags=0)
    got = states(unit(on, off, wait_fx(3, int(g.Target.PARTICLES))))
    assert got[0] == {M.identity: 12} and got[1] == {M.identity: 12}, f"the lights' picture is not pinned, got {got}"
    assert got[2] == {}, f"the lights' picture outlives its layer's stop, got {got}"
    clear = ir.Batch(ir.op("COMMIT_FADE", 3, time=0, curve=CURVE, clear_below=0, frees=0, lead=0))
    got = states(unit(on, clear, ir.op("WAIT", 4, time=10, flags=0)))
    assert got[0] == {M.identity: 12} and got[2] == {}, f"a transition leaves the lights' picture pinned, got {got}"


def test_a_hard_light_picture_pins_its_one_asset_of_two_terms() -> None:
    """Ruling LR-2: the OBJ_SET names the hard-light asset (`ir.prerender.hard_lit`), which holds both terms: two
    frames of the picture at its stored scale (`ir.prerender.hard_light_stored`); it is pinned as one asset."""
    hard = ir.AssetRef(prerender.hard_light_key(B.identity))
    frames = Frames({**FRAMES.table, hard.identity: residency.Frame(336, 336, 2)})
    table = prerender.hard_light_stored(TABLE, {"main": unit(obj_set(1, hard, blend=int(g.Blend.HARD_LIGHT)))})
    assert table[hard.identity] == replace(TABLE[B.identity], picture=hard.identity)
    u = unit(obj_set(1, hard, blend=int(g.Blend.HARD_LIGHT)))
    p = residency.Pins({"main": u.body}, {}, {}, [residency.Sizes(frames, table, TILES)])
    s0 = p.start()
    assert isinstance(s0, residency.State)
    s = p.advance(s0, "main", 0)[0]
    assert isinstance(s, residency.State) and p.pinned(s) == {hard.identity: 2}


def test_a_diffusion_pins_the_units_variant_of_each_shown_picture_at_its_step() -> None:
    v = "diffuse:7,6,0:" + B.identity
    table = {"main": {(B.identity, 0): v}}
    on = ir.op("DIFFUSE", 2, step=0, level=256, time=0, strength=64, flags=0)
    got = states(unit(obj_set(1, B), on, ir.op("DIFFUSE_OFF", 3, time=0, lead=0, tail=0), wait_fx(4, 0x113)), table)
    assert got[1] == {B.identity: 1, v: 12}
    assert got[2] == {B.identity: 1, v: 12}  # its fade-out still draws it
    assert got[3] == {B.identity: 1}


def test_a_diffusion_below_full_level_pins_no_variant() -> None:
    """Render.md section 8.1 (ruling W4-R21): a variant is drawn at full level only; below it the scene band is warped,
    so a `DIFFUSE` to a level below full pins no variant, and one that brings the level to full pins them (the leaked
    pins of record 359, traced: a diffusion to level 1 of 256 whose variants were preloaded and never drawn)."""
    v = "diffuse:7,6,0:" + B.identity
    table = {"main": {(B.identity, 0): v}}
    low = ir.op("DIFFUSE", 2, step=0, level=1, time=1500, strength=256, flags=0)
    full = ir.op("DIFFUSE", 3, step=0, level=256, time=500, strength=256, flags=0)
    got = states(unit(obj_set(1, B), low, full), table)
    assert got[1] == {B.identity: 1}, "preload: a diffusion below full level draws no variant"
    assert got[2] == {B.identity: 1, v: 12}


def test_a_diffusion_pins_the_variant_of_a_picture_still_fading_out() -> None:
    """Render.md section 8.1: at full level every picture the scene band draws is drawn as its diffused variant, a
    cross-fade's old picture and an old background still fading out too (render_plan.c `varied`); so they are pinned
    while they draw (the counted stall the whole game met at the full-level diffusion once its level was lowered right:
    the outgoing picture's variant was preloaded only for a later use)."""
    va, vb = ("diffuse:7,6,0:" + p.identity for p in (A, B))
    table = {"main": {(A.identity, 0): va, (B.identity, 0): vb}}
    fade = ir.op("OBJ_XFADE", 2, obj=0, asset=A, origin_x=0, origin_y=0, time=2000, flags=0)
    on = ir.op("DIFFUSE", 3, step=0, level=256, time=0, strength=64, flags=0)
    got = states(unit(obj_set(1, B), fade, on), table)
    assert vb in got[2] and va in got[2], "preload: a fading picture's diffused variant is pinned while it draws"


def test_the_replay_keeps_the_largest_working_set_and_flags_inv_mem_3_above_the_pool() -> None:
    """INV-MEM-3 on every path of the whole-game replay: a frame whose pins exceed the pool fails with its site (a seed:
    the pool lowered under a real scene)."""
    u = unit(obj_set(1, A, sc=2 * ONE), obj_set(2, BG, obj=1), ir.op("WAIT", 3, time=10, flags=0))
    p = pins_of(u)
    replay.explore({"main": u}, ["main"], {}, p)
    assert (p.peaks[0].blocks, p.peaks[0].site) == (60, ("main", 2)) and p.over == {}
    seeded = residency.Pins({"main": u.body}, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], limit=59)
    replay.explore({"main": u}, ["main"], {}, seeded)
    assert seeded.over == {("main", 2): 60}


def test_a_diffusion_site_that_takes_option_b_pins_no_variant() -> None:
    """Ruling W4-R18 item 1: option B warps the drawn scene band, so its site pins no variant even where its unit's
    table holds one for the picture and step (another site of the unit that keeps option A)."""
    v = "diffuse:7,6,0:" + B.identity
    u = unit(obj_set(1, B), ir.op("DIFFUSE", 2, step=0, level=255, time=0, strength=64, flags=0))
    p = residency.Pins({"main": u.body}, {}, {"main": {(B.identity, 0): v}}, [residency.Sizes(FRAMES, TABLE, TILES)],
                       warp=frozenset({("main", 2)}))  # fmt: skip
    s = p.advance(p.advance(residency.State(), "main", 0)[0], "main", 1)[0]
    assert p.pinned(s) == {B.identity: 1}


def test_the_working_set_is_measured_on_the_sessions_and_the_replay_fails_only_where_none_runs() -> None:
    """Ruling W4-R18 item 3: the replay holds a span until a wait, a session's clock settles it, so the largest working
    set, the sites above the pool and INV-MEM-3 come from the sessions; a replay site above the pool fails only where
    no session runs it (seeds: a measure that ignores the sessions' sites, or one that takes the first item's pins)."""
    u = unit(obj_set(1, A), obj_set(2, B, obj=1), ir.op("WAIT", 3, time=10, flags=0))
    big = {f"p{k}": 100 for k in range(6)}  # 600 blocks: above the pool
    sessions = [
        [preload.Point("main", 0, 0, {"a": 12}), preload.Point("main", 1, 10, big)],
        [preload.Point("main", 2, 0, {})],
    ]
    got = cpf.working_set(sessions, {"main": u})
    assert (got.blocks, got.assets, got.site) == (600, 6, ("main", 2))
    assert got.over == {("main", 2)} and got.ran == {("main", 1), ("main", 2), ("main", 3)}


# ---- the plan's sessions (ruling W4-R18 item 5) ----------------------------------------------------------------------


def choice(n: int, count: int, dst: int) -> ir.Op:
    waits = dict.fromkeys(
        ("open_yields", "fade", "lead", "tail", "show_fade", "show_lead", "show_tail", "options_fade", "options_lead",
         "options_tail", "close_hold", "close_tail"),
        0,
    )  # fmt: skip
    texts = tuple(ir.TextRef(f"o{n}.{k}") for k in range(count))
    return ir.op("CHOICE", n, count=count, dst=ir.Val(g.ValKind.LWORK, dst), options=texts, **waits)


def test_the_plans_sessions_take_every_option_of_every_choice_and_count_the_rest() -> None:
    """Each session takes at every choice the first option no session has taken there, else cycles: the first choice's
    two options and the second's three are all taken, the second met only under the first's option 0, in four
    sessions; the cycling chooser alone (one session) leaves three untaken. A choice met in no session is no option
    the sessions could take: a flag decides it, counted as the remainder."""
    lw1 = ir.Val(g.ValKind.LWORK, 1)
    u = unit(
        choice(1, 2, 1),
        ir.op("JUMP_IF", 2, a=lw1, cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("b")),
        choice(3, 3, 2),
        obj_set(4, A),
        ir.op("JUMP", 5, target=ir.LabelRef("end")),
        ir.Label("b"),
        obj_set(6, B),
        ir.Label("end"),
    )
    clock = tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {})
    cover = tl.Covering()
    taken = []
    for chooser in cover.choosers():
        run = [st for st in clock.run("main", chooser) if st.op in ("OBJ_SET", "CHOICE")]
        taken.append([st.src for st in run])
    assert cover.sessions == 4 and taken == [[1, 3, 4], [1, 6], [1, 3, 4], [1, 3, 4]]
    assert cover.offered == cover.taken == {("main", 1): {0, 1}, ("main", 3): {0, 1, 2}}
    assert cover.uncovered() == []
    once = tl.Covering()
    chooser = next(once.choosers())
    list(clock.run("main", chooser))
    assert once.uncovered() == [(("main", 1), 1), (("main", 3), 1), (("main", 3), 2)]


def test_the_remainder_runs_from_the_states_the_replay_enters_with_and_keeps_the_sessions_that_plan_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling W4-R19: a use a flag decides (the replay meets it, the sessions from the empty state never run it) gets
    its preload from a session started in the state the replay enters the unit with; a state that reaches no
    uncovered use runs and is not kept (a seed: without the replay's entry states the use stays uncovered)."""
    import types

    monkeypatch.setattr("utsusemi.cli.timeline.seen_reads", lambda game, layouts: {})
    flag = ir.Val(g.ValKind.GFLAG, 5)
    u = unit(
        ir.op("JUMP_IF", 1, a=flag, cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("b")),
        obj_set(2, A),
        ir.op("JUMP", 3, target=ir.LabelRef("end")),
        ir.Label("b"),
        obj_set(4, B),
        ir.Label("end"),
    )
    units = {"main": u}
    used = frozenset({("main", 4, B.identity)})
    pacing = tl.Pacing({}, Fraction(45))

    def plan(
        entries: Mapping[str, frozenset[tuple[tuple[tuple[int, int], int], ...]]],
        used: frozenset[tuple[str, int, str]] = used,
    ) -> tuple[preload.Plan, JsonObject]:
        game = types.SimpleNamespace(menus={}, reach=types.SimpleNamespace(entries=entries, reached={}))
        pins = residency.Pins({"main": u.body}, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
        got, sessions, _, doc = cp._plan(units, (game, {}), pins, pacing, (cp._Played({}, {}, {}), used))  # type: ignore[arg-type]
        kept = doc["remainder_sessions_kept"]
        assert isinstance(kept, int) and len(sessions) == 1 + kept
        return got, doc

    other = ((int(g.ValKind.GFLAG), 4), 1)  # runs first (sorted), reaches nothing uncovered
    got, doc = plan({"main": frozenset({(((int(g.ValKind.GFLAG), 5), 1),), (other,), ()})})
    assert doc["remainder_sessions_run"] == 2 and doc["remainder_sessions_kept"] == 1 and got.uses == 2
    assert any(k[2] == B.identity and k[1] == 0 for k in got.placements) or any(
        m.asset == B.identity for m in got.starts
    )
    got, doc = plan({"main": frozenset({()})})  # the seed: no entry state but the empty one
    assert doc["remainder_sessions_kept"] == 0 and got.uses == 1
    # a use at an item a session runs lacks a scene no entry state gives: no candidate (W4-R19's "reach")
    _, doc = plan({"main": frozenset({(other,)})}, frozenset({("main", 1, "src:p/z:0000000000000000")}))
    assert doc["remainder_units"] == 0 and doc["remainder_sessions_run"] == 0


def test_a_use_after_a_flag_path_gets_its_load_on_that_path_from_a_remainder_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INV-IO-1 on every path the sessions run (ruling LR-109, the clip miss at a unit's choice record 359 traced): a
    use reached through a path only a flag opens, with no use of its own, needs its load on that path; the load the
    empty state's session placed on its own path does not serve it. The remainder runs the unit holding the path no
    session runs and keeps the session whose path the plan leaves without the load (seed: a keep that asks only for
    uses at items no session runs, as before)."""
    import types

    monkeypatch.setattr("utsusemi.cli.timeline.seen_reads", lambda game, layouts: {})
    flag = ir.Val(g.ValKind.GFLAG, 5)
    u = unit(
        ir.op("JUMP_IF", 1, a=flag, cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("b")),
        ir.op("WAIT", 2, time=2000, flags=0),
        ir.op("JUMP", 3, target=ir.LabelRef("end")),
        ir.Label("b"),
        ir.op("WAIT", 4, time=2000, flags=0),
        ir.Label("end"),
        obj_set(5, A),
        ir.op("WAIT", 6, time=10, flags=0),
    )
    pacing = tl.Pacing({}, Fraction(45))
    entries = {"main": frozenset({(((int(g.ValKind.GFLAG), 5), 1),), ()})}
    reached = {"main": frozenset(range(len(u.body)))}
    game = types.SimpleNamespace(menus={}, reach=types.SimpleNamespace(entries=entries, reached=reached))
    pins = residency.Pins({"main": u.body}, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
    used = frozenset({("main", 6, A.identity)})
    got, sessions, _, doc = cp._plan({"main": u}, (game, {}), pins, pacing, (cp._Played({}, {}, {}), used))  # type: ignore[arg-type]
    assert doc["remainder_units"] == 1 and doc["remainder_sessions_kept"] == 1 and len(sessions) == 2
    on_path = {k[1] for k in got.placements if k[2] == residency.variant_key(A.identity, 1)}  # drawn at its half
    assert on_path == {1, 4}, "preload: the use's load on each path that reaches it (the flag's too)"


def test_a_choice_asked_again_until_another_answer_takes_every_option_in_one_session() -> None:
    """A loop that asks again until its last option is taken: the first session takes each option at a visit of its
    own, so no second session runs (the cycling chooser offset by each option index would run three)."""
    lw1 = ir.Val(g.ValKind.LWORK, 1)
    u = unit(
        ir.Label("ask"),
        choice(1, 3, 1),
        ir.op("JUMP_IF", 2, a=lw1, cmp=int(g.Cmp.NE), b=ir.imm(2), target=ir.LabelRef("ask")),
        obj_set(3, A),
    )
    clock = tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {})
    cover = tl.Covering()
    runs = [[st.src for st in clock.run("main", c) if st.op == "CHOICE"] for c in cover.choosers()]
    assert runs == [[1, 1, 1]] and cover.uncovered() == []


def test_a_callers_sessions_do_not_repeat_the_options_its_callees_sessions_took() -> None:
    """Callees run first (`callees_first`): the callee's three sessions take its choice's three options, so the
    caller, which reaches that choice through its CALL, runs one session (a seed: one record per unit would run three
    sessions of the caller too)."""
    sub = ir.Unit("sub", "0123456789abcdee", (choice(1, 3, 1), obj_set(2, A), ir.op("RET", 3)))
    main = ir.Unit(
        "main", "0123456789abcdef", (obj_set(1, B), ir.op("CALL", 2, unit=ir.UnitRef("sub"), mode=0), ir.op("END", 3))
    )
    units = {"main": main, "sub": sub}
    assert tl.callees_first(units) == ["sub", "main"]
    clock = tl.Timeline(units, tl.Pacing({}, Fraction(45)), {})
    cover = tl.Covering()
    per = {}
    for name in tl.callees_first(units):
        before = cover.sessions
        for chooser in cover.choosers():
            list(clock.run(name, chooser))
        per[name] = cover.sessions - before
    assert per == {"sub": 3, "main": 1} and cover.uncovered() == []


# ---- the preload plan ----------------------------------------------------------------------------------------------


def pt(index: int, ms: int, **pins: int) -> preload.Point:
    return preload.Point("main", index, ms * 1000, dict(pins))


def pl(index: int, asset: str, deadline_ms: int, blocks: int, kept: bool = False) -> preload.Placement:
    """A picture's PRELOAD (its bytes: its blocks)."""
    return preload.Placement("main", index, asset, deadline_ms, blocks, kept, blocks * preload.BLOCK)


def test_a_preload_goes_to_the_latest_item_whose_deadline_fits_the_rule() -> None:
    """resources.md section 6: deadline >= 2 x (queued + bytes) / the planning throughput + 0.1 s (INV-IO-1). 16 blocks
    (1 MiB) need twice their read time and 100 ms (358.4 ms at Check 3 item 8's planning figure, 7.74 MiB/s): the item
    10 ms earlier than that before the use fits, the one 40 ms later does not."""
    need = preload.needed_us(16 * preload.BLOCK)
    assert need == -(-2 * (1 << 20) // preload.RATE) + 100_000
    assert Fraction("7.74") * (1 << 20) / 1_000_000 == preload.RATE  # spec/modules.toml preload_mib_s (8B)
    lead = -(-need // 1000)
    points = [pt(0, 0), pt(1, 1000 - lead - 200), pt(2, 1000 - lead - 10), pt(3, 1000 - lead + 40), pt(4, 1000, x=16)]
    plan = preload.Plan()
    plan.session(points)
    assert list(plan.placements.values()) == [pl(2, "x", lead + 10, 16)]
    assert plan.uses == 1 and plan.short == [] and plan.starts == []
    checked = preload.Checked()
    preload.check(points, preload.at_items(plan.placements.values()), checked)
    assert checked.violations == [] and checked.reads == 1 and checked.most == 16


def test_the_bytes_queued_ahead_move_a_preload_earlier() -> None:
    """y alone would fit where x's PRELOAD goes, but its read waits behind x's (due first): the 2 MiB queued by y's use
    need more, so y's PRELOAD goes to an earlier item."""
    one, two = -(-preload.needed_us(16 * preload.BLOCK) // 1000), -(-preload.needed_us(32 * preload.BLOCK) // 1000)
    points = [pt(0, 0), pt(1, 1050 - two - 10), pt(2, 1000 - one - 10), pt(3, 1000, x=16), pt(4, 1050, x=16, y=16)]
    plan = preload.Plan()
    plan.session(points)
    got = {p.asset: p.index for p in plan.placements.values()}
    assert 1050 - (1000 - one - 10) >= one and got == {"x": 2, "y": 1}


def test_an_asset_back_soon_after_it_left_is_kept_and_an_early_use_is_a_start_load() -> None:
    """Ruling W4-R16 S4: every session start loads, before its first present, each asset whose use from the start
    comes sooner than its read allows (y at 200 ms needs 275.4 ms: no longer short, a start load)."""
    points = [pt(0, 0, x=16), pt(1, 10), pt(2, 100, x=16), pt(3, 200, x=16, y=16)]
    plan = preload.Plan()
    plan.session(points)
    assert [m.asset for m in plan.starts] == ["x", "y"]
    kept = plan.placements[("main", 1, "x")]
    assert kept.kept and kept.deadline_ms == 90
    assert plan.short == [] and ("main", 0, "y") not in plan.placements
    assert plan.starts[0].nbytes == 16 * preload.BLOCK and plan.starts[0].blocks == 16
    assert plan.starts[1].short_us == preload.needed_us(16 * preload.BLOCK) - 200000
    checked = preload.Checked()
    preload.check(points, preload.at_items(plan.placements.values()), checked, {m.asset: m.blocks for m in plan.starts})
    assert checked.violations == [] and checked.reads == 0 and checked.most == 32  # y resident from the start


def test_inv_mem_3_counts_the_pinned_and_the_preloading_blocks_at_every_item() -> None:
    """INV-MEM-3: at every frame the pinned pictures plus the planned in-flight preloads fit the pool; a seed: a scene
    one block short of the pool and a preload of two blocks issued under it."""
    full = preload.POOL - 1
    points = [pt(0, 0, s=full), pt(1, 100, s=full), pt(2, 5000, x=2)]
    plan = preload.Plan()
    plan.session(points)
    assert plan.placements[("main", 1, "x")].blocks == 2
    checked = preload.Checked()
    preload.check(points, preload.at_items(plan.placements.values()), checked, {"s": full})
    assert [(v.rule, v.index, v.blocks) for v in checked.violations] == [("INV-MEM-3", 1, preload.POOL + 1)]
    assert checked.crowded == {"s", "x"}  # pinned and preloading there: pass 9's feedback to pass 6 (W4-R19)


def test_the_feedback_names_the_pictures_a_crowded_frames_assets_draw() -> None:
    """Ruling W4-R19: the assets pinned where INV-MEM-3 fails map back to their pictures (a variant, a cropped level,
    a hard-light asset, ruling LR-2) for pass 6's crop chain; a diffused variant and a clip name none."""
    pics = {A.identity: 1, B.identity: 1}
    for key, want in (
        (A.identity, A.identity),
        (f"half:1:{A.identity}", A.identity),
        (f"crop:1,2,3,4,1:{B.identity}", B.identity),
        (f"half:2:hard-light::{B.identity}", B.identity),
        (f"diffuse:7,6,0:{A.identity}", None),
        ("src:s/clip:0000000000000000", None),
    ):
        assert residency.picture_of(key, pics) == want, key


def test_inv_io_1_simulates_the_loader_and_flags_a_read_late_for_its_deadline() -> None:
    """INV-IO-1: every PRELOAD's load completes before its deadline under the planning throughput, earliest deadline
    first; a seed: a deadline shortened below the read's own time."""
    points = [pt(0, 0), pt(1, 1000), pt(2, 3000, x=64)]
    ok = pl(1, "x", 2000, 64)
    checked = preload.Checked()
    preload.check(points, preload.at_items([ok]), checked)
    assert checked.violations == []
    checked = preload.Checked()
    preload.check(points, preload.at_items([pl(1, "x", 300, 64)]), checked)
    assert [(v.rule, v.asset) for v in checked.violations] == [("INV-IO-1", "x")]
    assert checked.violations[0].late_us == 64 * -(-preload.CHUNK // preload.RATE) - 300000  # 64 chunks of 64 KiB


def test_a_preload_the_session_never_uses_stays_pinned_to_its_end() -> None:
    points = [pt(0, 0), pt(1, 100), pt(2, 200)]
    checked = preload.Checked()
    preload.check(points, preload.at_items([pl(1, "x", 5000, 3)]), checked)
    assert checked.unused == 1 and checked.most == 3


def test_inserted_preloads_take_no_time_and_move_no_step_of_the_clock() -> None:
    """PRELOAD waits for nothing and draws never (its spec): the rewritten unit runs every other step on the frames
    and times the original runs, in normal play and in skip mode (T-TRACE and the skip check unchanged)."""
    msg = ir.op("MSG", 5, reveal_end=ir.imm(3), voice=None, auto_bytes=10, flags=int(g.MsgFlags.WAIT), pages=1)
    u = unit(obj_set(1, B), ir.op("WAIT", 2, time=200, flags=int(g.WaitFlags.CLICKABLE)), tween(3, 2 * ONE), msg)
    at = preload.at_items([pl(1, B.identity, 10, 1), pl(3, "x", 5, 2)])
    got, moved = preload.insert({"main": u}, at)
    assert moved["main"] == (0, 1, 3, 4, 6, 7)  # where each old item now starts: its inserted ops first
    names = [o.name for o in got["main"].ops()]
    assert names[:6] == ["OBJ_SET", "PRELOAD", "WAIT", "OBJ_TWEEN", "PRELOAD", "MSG"]
    o = got["main"].body[1]
    assert isinstance(o, ir.Op) and o.src is None and o["flags"] == int(g.PreloadFlags.PIN_UNTIL_USED)
    pace = tl.Pacing({}, Fraction(45))

    def clock(x: ir.Unit, skip: int) -> list[tuple[str, int | None, int, int, int, int]]:
        run = tl.Timeline({"main": x}, pace, {}, skip=skip).run("main")
        return [(s.op, s.src, s.frame, s.end, s.us, s.us_end) for s in run if s.op != "PRELOAD"]

    for skip in (0, 1):
        assert clock(got["main"], skip) == clock(u, skip)
    with pytest.raises(preload.PreloadError):
        preload.insert({"main": u}, preload.at_items([pl(99, "x", 5, 2)]))


def test_the_loader_serves_the_earliest_deadline_first() -> None:
    """resources.md section 3: earliest deadline first within the preload class. Two reads issued at one item: the
    one due sooner is read first, so both arrive in time (served in the order issued, the urgent one would be late)."""
    read = -(-64 * preload.BLOCK // preload.RATE) // 1000 + 1  # ms: 4 MiB at the planning throughput
    points = [pt(0, 0), pt(1, 1000), pt(2, 1000 + read + 50, b=64), pt(3, 1000 + 2 * read + 100, a=64, b=64)]
    at = preload.at_items([pl(1, "a", 2 * read + 100, 64), pl(1, "b", read + 50, 64)])
    checked = preload.Checked()
    preload.check(points, at, checked)
    assert checked.violations == [] and checked.reads == 2


def test_a_clip_is_preloaded_for_every_play_and_counts_in_the_loaders_queue_not_the_pool() -> None:
    """resources.md section 6: clips too (their buffers are the audio arena's): a play is a use; a clip played again
    too soon after its play is kept (its PRELOAD right after the play keeps the buffer, so it reads nothing)."""
    one = 4 * preload.BLOCK  # 256 KiB: twice its read time and 100 ms, under 500 ms at the planning throughput
    points = [
        pt(0, 0),
        pt(1, 500),
        preload.Point("main", 2, 1000 * 1000, {}, {"v": one}),
        pt(3, 1050),
        preload.Point("main", 4, 1100 * 1000, {}, {"v": one}),
    ]
    plan = preload.Plan()
    plan.session(points)
    assert plan.clip_uses == 2 and plan.uses == 0
    assert plan.placements[("main", 1, "v")] == preload.Placement("main", 1, "v", 500, 0, False, one)
    assert plan.placements[("main", 3, "v")] == preload.Placement("main", 3, "v", 50, 0, True, one)
    checked = preload.Checked()
    preload.check(points, preload.at_items(plan.placements.values()), checked)
    assert checked.violations == [] and checked.reads == 1 and checked.most == 0 and checked.unused == 0


def test_a_preload_never_parts_two_ops_of_one_command() -> None:
    """T-TRACE groups a command's steps by their source offset: a PRELOAD placed before a command's second op moves to
    its first (keeping its deadline); one before a command's first op stays."""
    u = unit(
        obj_set(1, B),
        ir.op("WAIT", 2, time=10, flags=0),
        ir.op("WAIT_FX", 2, target=0, flags=0),
        ir.op("WAIT", 3, time=10, flags=0),
    )
    got = preload.at_command_starts([pl(2, "x", 50, 1), pl(1, "x", 80, 1), pl(3, "y", 9, 1)], {"main": u})
    assert sorted(got) == [pl(1, "x", 50, 1), pl(3, "y", 9, 1)]


def xfade(n: int, asset: ir.AssetRef) -> ir.Op:
    return ir.op("OBJ_XFADE", n, obj=0, asset=asset, origin_x=0, origin_y=0, time=300, flags=0)


def test_a_cross_fade_during_a_cross_fade_forces_the_first_to_its_end() -> None:
    """render.md section 9 (chaining): only the picture shown when the new fade starts is still drawn; the earlier
    old pictures are not pinned (a seed: a rule that keeps every old picture until a wait pins all three)."""
    got = states(unit(obj_set(1, B), xfade(2, M), xfade(3, BG), xfade(4, B)))
    assert got[1] == {M.identity: 12, B.identity: 1}
    assert got[2] == {BG.identity: 12, M.identity: 12}
    assert got[3] == {B.identity: 1, BG.identity: 12}


def test_a_background_change_during_a_change_forces_the_first_to_its_end() -> None:
    fade = [ir.op("BG_FADE", n, asset=a, time=300, curve=CURVE) for n, a in ((1, BG), (2, M), (3, A))]
    got = states(unit(*fade))
    assert got[2] == {f"half:1:{A.identity}": 12, M.identity: 12}


def test_the_loader_re_picks_its_queue_between_chunks() -> None:
    """resources.md section 3: reads go in chunks of 64 KiB and the loader re-picks the queue head between two, so an
    urgent read issued while a long one runs waits one chunk, not the long read (served whole, it would be late)."""
    points = [pt(0, 0), pt(1, 100), pt(2, 120), pt(3, 400, s=1), pt(4, 3000, big=64, s=1)]
    at = preload.at_items([pl(1, "big", 2900, 64), pl(2, "s", 280, 1)])
    checked = preload.Checked()
    preload.check(points, at, checked)
    assert checked.violations == [] and checked.reads == 2


# ---- releases, call frames, the start load (ruling W4-R16 S2, S4) ---------------------------------------------------


def branchy() -> ir.Unit:
    """0 OBJ_SET b; 1 WAIT; 2 JUMP_IF -> "other"; 3 WAIT; 4 OBJ_SET a (the use); 5 JUMP -> "end"; 6 label "other";
    7 WAIT; 8 WAIT (one command with 7); 9 label "end"; 10 END."""
    lw1 = ir.Val(g.ValKind.LWORK, 1)
    return ir.Unit(
        "main",
        "0123456789abcdef",
        (
            obj_set(1, B),
            ir.op("WAIT", 2, time=10, flags=0),
            ir.op("JUMP_IF", 3, a=lw1, cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("other")),
            ir.op("WAIT", 4, time=10, flags=0),
            obj_set(5, A),
            ir.op("JUMP", 6, target=ir.LabelRef("end")),
            ir.Label("other"),
            ir.op("WAIT", 7, time=10, flags=0),
            ir.op("WAIT_FX", 7, target=0, flags=0),
            ir.Label("end"),
            ir.op("END", 999),
        ),
    )


def test_a_pin_is_released_where_its_use_is_no_longer_reachable() -> None:
    """Ruling W4-R16 S2: `PRELOAD asset, 0, release` at the first op of every path from which the pinned use is no
    longer reachable: the other branch's first command (past its label), not the path to the use, and nothing after
    the use (the pin is spent there)."""
    u = branchy()
    pin = preload.Placement("main", 1, A.identity, 500, 48, False, 48 * preload.BLOCK, False, frozenset({4}))
    got = preload.releases([pin], {"main": u})
    assert got == [preload.Placement("main", 7, A.identity, 0, 0, False, 0, True)]
    units, _ = preload.insert({"main": u}, preload.at_items([pin, *got]))
    ops = [(o.name, o["deadline"], o["flags"]) for o in units["main"].ops() if o.name == "PRELOAD"]
    assert ops == [("PRELOAD", 500, preload.PIN), ("PRELOAD", 0, preload.RELEASE)]


def test_a_release_on_the_path_to_the_use_fails_the_check() -> None:
    """Seeded error (R15): a release placed where the use is still reachable leaves the use unloaded (INV-IO-1: a
    residency stall); the release where the rule puts it frees the unused pin on the other path."""
    to_use = [pt(0, 0, b=1), pt(1, 100, b=1), pt(2, 200, b=1), pt(3, 300, b=1), pt(4, 5000, b=1, a=48)]
    other = [pt(0, 0, b=1), pt(1, 100, b=1), pt(2, 200, b=1), pt(7, 300, b=1), pt(8, 400, b=1)]
    pin = preload.Placement("main", 1, "a", 4900, 48, False, 48 * preload.BLOCK, False, frozenset({4}))
    good = preload.releases([pin], {"main": branchy()})
    for points in (to_use, other):
        checked = preload.Checked()
        preload.check(points, preload.at_items([pin, *good]), checked, {"b": 1})
        assert checked.violations == [] and checked.unused == 0
    wrong = preload.Placement("main", 3, "a", 0, 0, False, 0, True)  # on the path to the use
    checked = preload.Checked()
    preload.check(to_use, preload.at_items([pin, wrong]), checked, {"b": 1})
    assert [(v.rule, v.asset, v.late_us) for v in checked.violations] == [("INV-IO-1", "a", preload.UNLOADED)]


def test_a_use_inside_a_callee_releases_after_the_call_returns() -> None:
    """A use inside the callee its `CALL` entered: the `CALL` is the pin's target in the caller (passed, not a use), so
    the pin is released after the call returns, where a callee that did not use it leaves it."""
    body = (
        ir.op("WAIT", 1, time=10, flags=0),
        ir.op("CALL", 2, unit=ir.UnitRef("sub"), mode=0),
        ir.op("WAIT", 3, time=10, flags=0),
        ir.op("END", 999),
    )
    u = ir.Unit("main", "0123456789abcdef", body)
    pin = preload.Placement("main", 0, A.identity, 500, 48, False, 48 * preload.BLOCK, False, frozenset({1}))
    assert preload.releases([pin], {"main": u}) == [preload.Placement("main", 2, A.identity, 0, 0, False, 0, True)]


def test_a_preload_goes_only_where_its_units_run_is_on_the_call_stack_at_the_use() -> None:
    """A use after a callee returned: the callee's items are skipped (a PRELOAD there would run for its other callers
    too, and no release in it could know), the caller's item before the `CALL` serves it through itself."""
    root, callee = (0,), (0, 1)
    points = [
        preload.Point("main", 0, 0, {}, stack=root),
        preload.Point("main", 1, 100_000, {}, stack=root),  # the CALL
        preload.Point("sub", 0, 200_000, {}, stack=callee, calls=(1,)),
        preload.Point("sub", 1, 9_000_000, {}, stack=callee, calls=(1,)),  # the callee's RET: long after
        preload.Point("main", 2, 9_100_000, {"a": 16}, stack=root),
    ]
    assert preload.target(points[2], points[4]) is None and preload.target(points[1], points[4]) == 2
    assert preload.target(points[1], points[3]) == 1  # a use in the callee: through the CALL
    plan = preload.Plan()
    plan.session(points)
    assert list(plan.placements) == [("main", 1, "a")] and plan.placements[("main", 1, "a")].targets == {2}


def test_a_late_read_after_the_load_phase_still_fails() -> None:
    """Ruling W4-R16 S4: the start load covers only what cannot be read in time from the start; a later read that ends
    after its deadline is INV-IO-1's failure as before (a seed: a deadline cut below the read's time)."""
    points = [pt(0, 0), pt(1, 100, x=16), pt(2, 1000, x=16), pt(3, 3000, x=16, y=64)]
    plan = preload.Plan()
    plan.session(points)
    assert [m.asset for m in plan.starts] == ["x"] and plan.placements[("main", 2, "y")].deadline_ms == 2000
    starts = {m.asset: m.blocks for m in plan.starts}
    checked = preload.Checked()
    preload.check(points, preload.at_items(plan.placements.values()), checked, starts)
    assert checked.violations == []
    cut = preload.Placement("main", 2, "y", 300, 64, False, 64 * preload.BLOCK)
    checked = preload.Checked()
    preload.check(points, preload.at_items([cut]), checked, starts)
    assert [(v.rule, v.asset) for v in checked.violations] == [("INV-IO-1", "y")] and checked.violations[0].late_us > 0


def test_a_preload_of_an_asset_the_scene_shows_across_its_item_is_used_there() -> None:
    """A `PRELOAD` run where its asset is in the scene before and after its item (another session's placement on this
    path) is used by the frame that shows it: nothing stays pinned; a kept one (the asset leaves at that item) stays
    pinned until its use."""
    points = [pt(0, 0, x=16), pt(1, 100, x=16), pt(2, 200), pt(3, 300)]
    checked = preload.Checked()
    preload.check(points, preload.at_items([pl(1, "x", 50, 16)]), checked, {"x": 16})
    assert checked.violations == [] and checked.unused == 0 and checked.most == 16
    leaving = [pt(0, 0, x=16), pt(1, 100), pt(2, 200), pt(3, 300, x=16)]
    checked = preload.Checked()
    preload.check(leaving, preload.at_items([pl(1, "x", 200, 16, kept=True)]), checked, {"x": 16})
    assert checked.violations == [] and checked.unused == 0 and checked.reads == 0


def test_a_preload_where_its_asset_leaves_is_kept_even_moved_to_its_commands_start() -> None:
    """A `PRELOAD` at the item an asset leaves the scene at reads nothing and pins it until its use (kept); moved to
    the start of that item's command (T-TRACE), where the scene still shows the asset, no frame shows it before it
    leaves (frames come between commands), so its pin holds (a seed: a frame inside the command spends it and the
    later use finds no load)."""
    remove = ir.op("OBJ_REMOVE", 2, obj=0, fade=0, flags=0, stop=0, stop_new=0, free=0)
    u = unit(
        obj_set(1, B), ir.op("WAIT", 2, time=10, flags=0), remove, ir.op("WAIT", 3, time=10, flags=0), obj_set(4, B)
    )
    points = [pt(0, 0, b=1), pt(1, 100, b=1), replace(pt(2, 100), frame=False), pt(3, 2450), pt(4, 2500, b=1)]
    plan = preload.Plan()
    plan.session(points)
    placed = preload.at_command_starts(plan.placements.values(), {"main": u})
    assert [(p.index, p.kept) for p in placed] == [(1, True)]  # left at item 2, moved to its command's item 1
    checked = preload.Checked()
    preload.check(points, preload.at_items(placed), checked, {"b": 1})
    assert checked.violations == [] and checked.reads == 0
    framed = [replace(p, frame=True) for p in points]  # a frame between the command's ops: its pin is spent
    checked = preload.Checked()
    preload.check(framed, preload.at_items(placed), checked, {"b": 1})
    assert [(v.rule, v.late_us) for v in checked.violations] == [("INV-IO-1", preload.UNLOADED)]
