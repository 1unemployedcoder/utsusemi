# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 4's end-state presents (utsusemi.ir.timeline, ruling W3-R34): the original's transition tween, layer fade and
filter present their end state at the first vblank after their start and return on that boundary whatever their time,
so the waits on them end no sooner (in skip mode too); a layer op that changes nothing presents nothing; a window
fade without time passes its one tick by the presents rule; a quake through the effect gate draws nothing."""

from __future__ import annotations

from fractions import Fraction

from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

PIC = ir.AssetRef("src:p/a:0")
PACE = tl.Pacing({}, Fraction(45))
G = tl.PSP
FILTER = int(g.Target.FILTER)
CLICKABLE = int(g.WaitFlags.CLICKABLE)


def run(*body: ir.Item, skip: int = 0) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, PACE, {}, skip=skip).run("main"))


def _filter(src: int, time: int) -> ir.Op:
    return ir.op("FILTER", src, kind=0, color=0, strength=256, time=time, curve=ir.CurveRef("c"))


def _wait(src: int, target: int = FILTER) -> ir.Op:
    return ir.op("WAIT_FX", src, target=target, flags=0)


def _pause(src: int, ms: int) -> ir.Op:
    return ir.op("PAUSE", src, yields=0, time=ms, flags=0)


def _move(src: int, mode: int, time: int, hold: int = 0) -> ir.Op:
    return ir.op(
        "COMMIT_MOVE",
        src,
        mode=mode,
        time=time,
        curve=ir.CurveRef("c"),
        scale=0,
        hold=hold,
        clear_below=0,
        frees=0,
        lead=0,
    )


def test_a_wait_on_a_layer_fade_or_filter_ends_no_sooner_than_its_end_states_present() -> None:
    """W3-R34: a WAIT_FX on a layer whose fade or filter an op started ends at the effect's end and no sooner than the
    first vblank after that op's virtual start, whatever its time: without time, or with a time that ends before that
    vblank, at the vblank; a longer fade at its own end; in skip mode (no time) at the vblank too, the rest ended at
    once. The particles' and the rain's starts and stops alike (census 84ee5e219b1e0fa0:604, :614, :761,
    :767)."""
    off = ir.op("FILTER_OFF", 3, time=0, lead=0, tail=0)  # its own wait (ruling W3-R61)
    steps = run(_pause(1, 5), _filter(2, 0), _wait(3), off)
    assert [st.us_end for st in steps[1:4]] == [5_000, G.time(1), G.time(2)]
    short = run(_pause(1, 5), _filter(2, 5), _wait(3))  # 10 ms < the next vblank
    assert short[2].us_end == G.time(1)
    long = run(_pause(1, 5), _filter(2, 300), _wait(3))
    assert long[2].us_end == 305_000
    skipped = run(_pause(1, 5), _filter(2, 300), _wait(3), skip=1)  # the pause is not gated: it holds its 5 ms
    assert skipped[2].us_end == G.time(1)
    parts = ir.op("PARTICLES", 1, kind=int(g.Particles.LIGHTS), interval=4, speed=0, key=7, time=0, picture=None)
    gone = ir.op("PARTICLES_OFF", 3, time=0, flags=0)
    target = int(g.Target.PARTICLES)
    steps = run(parts, _wait(2, target), gone, _wait(4, target))
    assert [st.us_end for st in steps[:4]] == [0, G.time(1), G.time(1), G.time(2)]


def test_a_layer_op_that_changes_nothing_presents_nothing() -> None:
    """The original's procedures act only on a change (census 84ee5e219b1e0fa0:545, :352, :489, :600, :612,
    :750): a layer stopped while it is not shown, the particles started while they run, a rain `on` that matches
    whether it runs start no effect and draw nothing, so the WAIT_FX after them ends at once and a clickable WAIT
    in skip mode passes at once (nothing presents)."""
    off = ir.op("FILTER_OFF", 1, time=0, lead=0, tail=0)
    steps = run(off, _wait(2), ir.op("WAIT", 3, time=500, flags=CLICKABLE), skip=1)
    assert [st.us_end for st in steps[:3]] == [0, 0, 0]

    def rain(src: int, on: int) -> ir.Op:
        return ir.op("RAIN", src, on=on, mask=None, color=0, amount=1, stage=16, redraw=50, key=46, time=0, flags=0)

    target = int(g.Target.RAIN)
    steps = run(rain(1, 1), _wait(2, target), rain(3, 1), _wait(4, target), rain(5, 0), _wait(6, target))
    assert [st.us_end for st in steps[:6]] == [0, G.time(1), G.time(1), G.time(1), G.time(1), G.time(2)]
    again = ir.op("PARTICLES", 3, kind=int(g.Particles.LIGHTS), interval=4, speed=0, key=7, time=0, picture=None)
    steps = run(again, _wait(2, int(g.Target.PARTICLES)), again, _wait(4, int(g.Target.PARTICLES)))
    assert [st.us_end for st in steps[:4]] == [0, G.time(1), G.time(1), G.time(1)]


def test_a_transition_ends_no_sooner_than_its_end_states_present() -> None:
    """W3-R33, W3-R34: a COMMIT_FADE/RULE/MOVE ends at its start plus its time and no sooner than the first vblank
    after its start, whatever its time; a two-half move (zoom_through, page_flip) per half, each half the time halved
    and rounded down to the ms as the original's procedure halves it (census 20248512667d12f9:386,
    :408), the hold between them."""
    fade = ir.op("COMMIT_FADE", 1, time=5, curve=ir.CurveRef("c"), clear_below=0, frees=0, lead=0)
    assert run(fade)[0].us_end == G.time(1)  # 5 ms: its end state presented at the next vblank
    flip = _move(1, int(g.Move.PAGE_FLIP), 21, 10)  # halves of 10 ms, the hold 10 ms
    half = max(10_000, G.time(1)) + 10_000
    assert run(flip)[0].us_end == max(half + 10_000, G.yields(half))
    zoom = _move(1, int(g.Move.ZOOM_THROUGH), 1000, 10)
    assert run(zoom)[0].us_end == 1_010_000
    assert run(_move(1, int(g.Move.SLIDE_H), 1000, 0))[0].us_end == 1_000_000


def test_a_window_fade_without_time_passes_its_tick_by_the_presents_rule() -> None:
    """W3-R28 S1, W3-R34 (builder 21's variant): in skip mode a window fade's one tick crosses a vblank only when the
    step presents: a show after a picture drawn in its step crosses one, a show in a step that drew nothing passes at
    once, and a show at the vblank a zero-time filter presented its end state at (its WAIT_FX's end) passes at once
    (the present is that vblank's; nothing is drawn since)."""

    def show(src: int) -> ir.Op:
        return ir.op("WINDOW_SHOW", src, fade=148, lead=0, tail=0, unfade=150, unfade_lead=5, unfade_tail=5)

    obj = ir.op(
        "OBJ_SET", 1, obj=0, asset=PIC, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0, opacity=256,
        key=16, blend=0, fade=0, flags=0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip
    assert run(obj, show(2), skip=1)[1].us_end == G.time(1)
    assert run(show(1), skip=1)[0].us_end == 0
    steps = run(_filter(1, 0), _wait(2), show(3), skip=1)
    assert [st.us_end for st in steps[1:3]] == [G.time(1), G.time(1)]


def test_a_quake_through_the_effect_gate_draws_nothing() -> None:
    """QUAKE's doc, W3-R34: in skip mode the original's quake procedure returns before its wait and its quake (its
    count through the duration filter is zero, census 84ee5e219b1e0fa0:867-869), so the step does not
    present: a clickable WAIT after it passes at once."""
    quake = ir.op(
        "QUAKE", 1, pattern=0, amplitude=4096, frames=4, cycles=2, decay=0, step=16, unit=2, seed=0,
    )  # fmt: skip
    steps = run(quake, ir.op("WAIT", 2, time=500, flags=CLICKABLE), skip=1)
    assert [st.us_end for st in steps[:2]] == [0, 0]


def test_the_draw_of_every_op_is_its_spec_attribute() -> None:
    """Ruling W3-R43 M3: when an op counts as drawn for the presents rule is spec data (spec/bytecode.toml `draws`):
    the timeline books it for every op whose attribute is not `never`, by the attribute alone or in the handler that
    applies the change (`SELF_DRAWN`), and for no other op; PAGE does not draw at the op (the original draws the new
    page with its typing primitive, ruling W3-R48). A hand-off yield after a `never` op (a sound) passes at once, after
    an `op` op (a darkness change without time) at the next vblank."""
    draws = {c.SPEC.name: c.SPEC.draws for c in g.OPS.values()}
    assert {n for n, d in draws.items() if d != "never"} == tl.DRAWS | tl.SELF_DRAWN
    assert not tl.DRAWS & tl.SELF_DRAWN
    assert draws["PAGE"] == "change" and draws["OBJ_REMOVE"] == "deferred" and draws["MOVIE"] == "end"
    handoff = ir.op("PAUSE", 3, yields=1, time=0, flags=int(g.PauseFlags.HANDOFF))
    se = ir.op("SE_PLAY", 2, ch=0, asset=PIC, volume=256, pan=0, flags=0)
    tint = ir.op("TINT", 2, target=int(g.Target.BACKGROUND), level=0, time=0, curve=ir.CurveRef("c"))
    assert run(_pause(1, 5), se, handoff)[2].us_end == 5_000
    assert run(_pause(1, 5), tint, handoff)[2].us_end == G.time(1)


def test_a_full_screen_transition_deletes_the_diffusion_layer_so_its_later_off_does_nothing() -> None:
    """Ruling W3-R60 (trace 10 at (2269f56de7c8d3fc, 0x475d4)): the original's full-screen transition deletes the one
    effector the magnify and the diffusion share with its batch (census 20248512667d12f9:80-84, :300), so
    a DIFFUSE_OFF after it finds no layer shown and does nothing (its procedure's test of the effector,
    84ee5e219b1e0fa0:489): its WAIT_FX ends at once; without the transition it fades the layer out over its time."""
    on = ir.op("DIFFUSE", 1, step=0, level=128, time=0, strength=64, flags=0)
    commit = ir.Batch(ir.op("COMMIT_FADE", 2, time=100, curve=ir.CurveRef("c"), clear_below=48, frees=0, lead=0))
    off = ir.op("DIFFUSE_OFF", 3, time=1000, lead=0, tail=0)  # its own wait (ruling W3-R61)
    after = run(on, commit, off)
    assert after[-2].op == "DIFFUSE_OFF" and after[-2].us_end == after[-2].us
    kept = run(on, off)
    assert kept[-2].us_end - kept[-2].us == 1_000_000


def test_a_layers_removal_holds_its_fixed_waits_only_on_a_shown_layer() -> None:
    """Ruling W3-R61 (trace 10's +1 segment from (2269f56de7c8d3fc, 0x475d4), a DIFFUSE_OFF after the transition that
    deleted its layer): the original's removal of the filter, the blur or the magnify or diffusion effector waits its
    fixed 5 ms before and after its layer fade only inside its test that the layer exists (census
    84ee5e219b1e0fa0:545-549, :352-356, :489-493), and blocks in the fade. Shown: the op holds its lead,
    fades from there (its end state's present the first vblank after the fade's start) and holds its tail after the
    fade's end; never shown, or deleted by a transition: nothing, no time (two PAUSEs around it took 10 ms on every
    path); skip mode: neither fixed wait, the fade's end state's present still."""
    shown = (_filter(1, 0), _wait(2))
    off = ir.op("FILTER_OFF", 3, time=100, lead=5, tail=5)
    steps = run(*shown, off)
    assert steps[2].us == G.time(1) and steps[2].us_end == G.time(1) + 110_000
    short = run(*shown, ir.op("FILTER_OFF", 3, time=4, lead=5, tail=5))  # 5 + 4 ms: the present at the next vblank
    assert short[2].us_end == G.yields(G.time(1) + 5_000) + 5_000
    assert run(off)[0].us_end == 0  # no filter shown
    skipped = run(*shown, off, skip=1)
    assert skipped[2].us_end == G.time(2)
    commit = ir.Batch(ir.op("COMMIT_FADE", 2, time=100, curve=ir.CurveRef("c"), clear_below=48, frees=0, lead=0))
    diffuse = (ir.op("DIFFUSE", 1, step=0, level=128, time=0, strength=64, flags=0), commit)
    gone = run(*diffuse, ir.op("DIFFUSE_OFF", 3, time=1000, lead=5, tail=5))
    assert gone[-2].op == "DIFFUSE_OFF" and gone[-2].us_end == gone[-2].us
    blur = ir.op("BLUR", 1, level=11, time=0, factor_shift=0)
    kept = run(
        blur, ir.op("WAIT_FX", 2, target=int(g.Target.BLUR), flags=0), ir.op("BLUR_OFF", 3, time=300, lead=5, tail=5)
    )
    assert kept[-2].op == "BLUR_OFF" and kept[-2].us_end - kept[-2].us == 310_000
