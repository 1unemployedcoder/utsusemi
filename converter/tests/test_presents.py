# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 4's present requests of the running effects (utsusemi.ir.presents, threads; analysis note A-16, ruling
W3-R49): each effect requests by its own rule, a level change only on the passes its integer level changes (its first
step always, its end step only on a change), a change through the progress or a 16.16 path on every pass, a shake at
its motion manager's ticks; a commit's change also in the pass after its end step, where its bust-shot controller
presents (ruling W3-R52); a screen quake holds every present to its end; a wait on an effect takes its end step. The
level steps are checked against A-16's numbers (sections 3.2 and 3.4)."""

from __future__ import annotations

from fractions import Fraction

from utsusemi.bgi import curves
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import presents
from utsusemi.ir import timeline as tl
from utsusemi.ir.clock import Factor
from utsusemi.ir.textpoll import stepped

PIC = ir.AssetRef("src:p/a:0")
G = tl.PSP
HANDOFF = int(g.PauseFlags.HANDOFF)
OPACITY = int(g.TweenProps.OPACITY)


def _steps(r: presents.Request, factor: Factor = presents.linear) -> list[int]:
    """The engine ms after the start at which `r`, run to its natural end, has a pass request."""
    return [-(-t // 1000) - r.start // 1000 for t in presents.changes(r, r.start, r.natural, factor)]


def _level(delta: int, ms: int, curve: str = "") -> presents.Request:
    return presents.Request(presents.STEPS, 0, ms * 1000, delta, curve, ms)


def test_a_level_change_requests_on_its_level_steps_only() -> None:
    """A-16 sections 3.2, 3.4: a level falling 256 -> 0 on curve 0 changes at ceil((256(k - 1) + 1) T / 65536), k = 1
    ... 256 (run A: 60 000 ms; 256 of 256 passes presented), the end step changing nothing; rising 0 -> 256 at ceil(k T
    / 256) after the first step, the last change at T; on curve 1 over 40 000 ms (run B's filter) 1 593, 2 254, 2 763,
    3 192, ..., 37 747, 38 408, 40 000 after the first step (257 of 257)."""
    run_a = _steps(_level(-256, 60_000))
    assert len(run_a) == 256
    assert run_a[:5] == [1, 236, 470, 705, 939] and run_a[-2:] == [59_533, 59_767]
    falling = _steps(_level(-256, 40_000))
    assert falling[:4] == [1, 157, 314, 470] and falling[-2:] == [39_689, 39_845]
    rising = _steps(_level(256, 40_000))
    assert rising[:5] == [1, 157, 313, 469, 625] and rising[-1] == 40_000 and len(rising) == 257
    filt = _steps(_level(256, 40_000, curves.identity(1)), curves.factor)
    assert len(filt) == 257
    assert filt[:5] == [1, 1_593, 2_254, 2_763, 3_192] and filt[-3:] == [37_747, 38_408, 40_000]


def test_a_pass_requests_when_a_step_fell_since_the_previous_one() -> None:
    """A pass requests when the level differs from the one its previous pass applied (a step at least 1 ms after the
    previous one), the first step always: between level steps the passes are silent."""
    r = _level(-256, 60_000)
    end = r.natural
    assert r.requested(0, 1_000, end, presents.linear)  # the first step
    assert not r.requested(1_000, 235_000, end, presents.linear)  # level 255 from c 1 to c 235
    assert r.requested(235_000, 236_000, end, presents.linear)  # c 236: level 254
    assert not r.requested(236_000, 236_000, end, presents.linear)  # no ms since: no step
    assert r.next_at(236_000, end, presents.linear) == 469_001  # c 470 begins after 469 000 us
    assert not r.requested(59_767_000, 61_000_000, end, presents.linear)  # the end step changes nothing
    every = presents.Request(presents.EVERY, 0, 50_000)
    assert every.requested(1_000, 2_000, every.natural, presents.linear)
    assert every.requested(49_000, 60_000, every.natural, presents.linear)  # its end step
    assert not every.requested(50_000, 60_000, every.natural, presents.linear)
    cut = 20_000  # an op ended it sooner: no step from then on
    assert every.requested(1_000, 19_000, cut, presents.linear)
    assert not every.requested(18_000, cut, cut, presents.linear)
    assert every.next_at(19_000, cut, presents.linear) == 19_001  # ms 20 ends before the cut
    assert every.next_at(19_001, cut, presents.linear) is None


def _run(*body: ir.Item) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {}).run("main"))


def _set(src: int, fade: int, staged: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_SET", src, obj=0, asset=PIC, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0, opacity=256,
        key=16, blend=0, fade=fade, flags=staged, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def _handoff(src: int) -> ir.Op:
    return ir.op("PAUSE", src, yields=1, time=0, flags=HANDOFF)


def _wait(src: int, ms: int) -> ir.Op:
    return ir.op("WAIT", src, time=ms, flags=0)


def test_a_sprites_slow_fade_presents_only_on_its_level_steps() -> None:
    """A sprite set-up's fade (its level from 256 to the target, census 76c05c2cc51479f7:31, :73-78):
    a hand-off yield between two level steps passes at once, one in the step a level step fell in waits for the
    vblank (before W3-R49 every pass presented while the fade ran)."""
    quiet = _run(_set(1, 60_000), _wait(2, 300), _handoff(3))  # c 300: no step since the vblank before (c 236, 470)
    assert quiet[2].us_end == quiet[2].us == 300_000
    step = _run(_set(1, 60_000), _wait(2, 470), _handoff(3))  # c 470: a level step this step
    assert step[2].us_end == G.yields(470_000)


def test_a_move_presents_on_every_pass_and_a_commits_change_too() -> None:
    """A move (a 16.16 path or the progress) requests at every pass while it runs; a commit's change is the bust-shot
    controller's, with progress: every pass too."""
    move = ir.op(
        "OBJ_TWEEN", 1, obj=0, props=int(g.TweenProps.X), x=10, y=0, scale=0, angle=0, opacity=0, time=ir.imm(5000),
        curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=0, stop=0, stop_new=0,
    )  # fmt: skip
    steps = _run(_set(0, 0), move, _wait(2, 300), _handoff(3))
    assert steps[3].us_end == G.yields(300_000)
    staged = _run(_set(0, 0), _set(1, 60_000, int(g.ObjFlags.STAGED)), ir.op("COMMIT_NOW", 2, flags=0, tail=0),
                  _wait(3, 300), _handoff(4))  # fmt: skip
    assert staged[4].us_end == G.yields(300_000)


def test_a_commits_timed_change_presents_from_its_first_step_one_without_time_at_once() -> None:
    """COMMIT_NOW's doc (analysis note A-16 sections 2.1, 2.2): its batch counts as drawn as it applies only when one of
    its changes has no time; a timed change only starts there (the bust-shot controller's path or tween), its first
    step requesting in the pass after. A message typed in the commit's own step polls at once after a timed change, so
    its instant typing ends at the next vblank, and at the vblank after a change without time, a vblank later."""
    msg = ir.op("MSG", 4, reveal_end=ir.imm(1), voice=None, auto_bytes=10, flags=0, pages=1)
    commit = ir.op("COMMIT_NOW", 3, flags=0, tail=0)

    def typed(fade: int) -> tl.Step:
        steps = _run(_set(0, 0), _wait(1, 300), _set(2, fade, int(g.ObjFlags.STAGED)), commit, msg)
        return next(st for st in steps if st.op == "MSG")

    timed, at_once = typed(1000), typed(0)
    assert timed.us == at_once.us == 300_000
    assert timed.us_end == G.yields(300_000)
    assert at_once.us_end == G.yields(G.yields(300_000))


def test_a_commits_controller_presents_in_the_pass_after_its_change_ends() -> None:
    """`presents.Request.after` (ruling W3-R52; the auto traces' bust-shot controllers present in the pass their path
    wait returns in, census 986a81d9438ab4d2:245, but the zoom's, :252-272): a commit's change of 300 ms
    from 0 takes its end step at the first vblank at or after 299.001 ms (300.24 ms on the PSP's grid) and its
    controller presents in the pass after, at the vblank 316.92 ms, so a hand-off in that frame waits for the next
    vblank, one in the frame before or after it passes at once; with COMMIT_NOW's `tail` 0 (the zoom's) nothing
    presents after the end step."""

    def handoff_at(ms: int, tail: int = 1) -> tl.Step:
        staged = _set(1, 300, int(g.ObjFlags.STAGED))
        steps = _run(_set(0, 0), staged, ir.op("COMMIT_NOW", 2, flags=0, tail=tail), _wait(3, ms), _handoff(4))
        return steps[-1]

    assert G.at(299_001) == 300_240 and G.yields(300_240) == 316_920
    assert handoff_at(320).us_end == G.yields(320_000)
    assert handoff_at(320, tail=0).us_end == 320_000
    assert handoff_at(310).us_end == 310_000
    assert handoff_at(340).us_end == 340_000


def test_a_wait_on_an_effect_takes_its_end_step_and_a_quake_holds_presents() -> None:
    """A WAIT_FX on a level change resumes the script in the pass after its end step (the original's primitive returns
    at the pass after it: the primitive overrun, testing.md T-TRACE): a hand-off after it passes at once. A screen
    quake holds every present from its start to its end; a level step meanwhile presents in the first step after it
    (analysis note A-16 section 2.5)."""
    rising = ir.op(
        "FILTER",
        1,
        kind=0,
        color=0,
        strength=256,
        time=1000,
        curve=ir.CurveRef(""),
    )
    waited = _run(rising, ir.op("WAIT_FX", 2, target=int(g.Target.FILTER), flags=0), _handoff(3))
    assert waited[2].us_end == waited[2].us == 1_000_000
    quake = ir.op(
        "QUAKE", 3, pattern=0, amplitude=4096, frames=4, cycles=10, decay=0, step=16, unit=2, seed=0,
    )  # fmt: skip
    held = _run(_set(1, 60_000), _wait(2, 400), quake, _wait(4, 50), _handoff(5))
    assert held[4].us_end == held[4].us  # c 450 within the quake (639 ms): held, the pass silent
    after = _run(_set(1, 60_000), _wait(2, 400), quake, ir.op("WAIT_FX", 4, target=int(g.Target.SCREEN), flags=0),
                 _handoff(5))  # fmt: skip
    assert after[4].us_end == G.yields(after[4].us)  # the step at c 470 held: presented in the first step after


def test_an_immediate_removal_of_an_object_that_shows_nothing_draws_nothing() -> None:
    """OBJ_REMOVE's doc (ruling W3-R50): on an object that shows nothing an immediate removal draws nothing, so a
    hand-off after it passes at once."""
    remove = ir.op("OBJ_REMOVE", 1, obj=3, fade=0, flags=0, stop=0, stop_new=0, free=0)
    steps = _run(_wait(0, 20), remove, _handoff(2))
    assert steps[2].us_end == steps[2].us == 20_000


def test_the_stepped_dues_present_since_the_previous_pass() -> None:
    """`textpoll.stepped`: a pass presents when a due fell since the previous pass (at most a frame before), and the
    next due is where a run of silent passes ends."""
    pres, after = stepped([5_000, 40_000], G)
    assert not pres(1_000) and pres(6_000) and not pres(6_000)
    assert after(6_000) == 40_000 and not pres(G.time(2)) and pres(41_000) and after(41_000) is None


def test_an_ops_spec_draws_is_when_the_planning_run_counts_it_drawn() -> None:
    """Ruling W3-R55 m2 (record 128): an op's `draws` in the bytecode spec is when the planning run counts it as drawn
    for the presents rule. The layer ops (`effects.PRESENTS`) draw only when they change their layer, and the window ops
    and PAGE book their own draw where they change the window or clear a shown page (`timeline.SELF_DRAWN`): exactly
    the spec's `change` ops; every op the timeline books by the attribute alone (`timeline.DRAWS`) is `op`, `end` or
    `deferred`. A filter's removal of a layer not shown changes nothing and draws nothing (a hand-off after it passes at
    once); a filter's fade in changes it and draws (a hand-off after it waits for the next vblank)."""
    from utsusemi.ir import effects

    spec = {c.SPEC.name: c.SPEC.draws for c in g.OPS.values()}
    window = {"PAGE", "WINDOW_STYLE", "WINDOW_SHOW", "WINDOW_HIDE", "WINDOW_BAR"}
    assert {n for n, d in spec.items() if d == "change"} == {n for n in effects.PRESENTS if spec[n] != "never"} | window
    assert {spec[n] for n in tl.DRAWS - effects.PRESENTS} <= {"op", "end", "deferred"}
    off = ir.op("FILTER_OFF", 1, time=100, lead=5, tail=5)
    steps = _run(_wait(0, 20), off, _handoff(2))
    assert steps[2].us_end == steps[2].us == 20_000
    on = ir.op("FILTER", 1, kind=0, color=0, strength=256, time=100, curve=curves.curve_ref(0))
    steps = _run(_wait(0, 20), on, _handoff(2))
    assert steps[2].us == 20_000 and steps[2].us_end == G.yields(20_000)
