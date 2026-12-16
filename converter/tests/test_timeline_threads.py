# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 4's passes of the original's own threads (utsusemi.ir.threads, script.md section 5, ruling W3-R34): the
animation queue the set-ups, the starts, the removals and the transitions post to, one message per pass, a running
animation's free in two; a flipbook's patterns falling due and a removal freeing its object present; a removal's
record keeps its object drawn and is its motion for a stop."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

import pytest

from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl
from utsusemi.ir.session import Session
from utsusemi.ir.threads import SAVED, ThreadsError

PIC = ir.AssetRef("src:p/a:0")
PIC9 = ir.AssetRef("src:p/c:0")
FLIP = ir.AssetRef("flipbook:2,100:src:p/b:0")
PACE = tl.Pacing({}, Fraction(45), flipbooks={FLIP.identity: 100})
G = tl.PSP
HANDOFF = int(g.PauseFlags.HANDOFF)


def run(*body: ir.Item, skip: int = 0) -> list[tl.Step]:
    """The steps of `body` after object 9 is shown at time 0 at a key a transition's clear keeps (its step left
    out)."""
    shown = put(98, obj=9, asset=PIC9, free=0, key=60)
    u = ir.Unit("main", "0123456789abcdef", (shown, *body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, PACE, {}, skip=skip).run("main"))[1:]


def put(
    src: int, obj: int = 0, asset: ir.AssetRef = PIC, free: int = 1, start: int = 0, stop: int = 0, key: int = 16
) -> ir.Op:
    return ir.op(
        "OBJ_SET", src, obj=obj, asset=asset, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0, opacity=256,
        key=key, blend=0, fade=0, flags=0, stop=stop, stop_new=stop, free=free, start=start,
    )  # fmt: skip


def busy(src: int) -> ir.Op:
    """A long tween on object 9 (shown by `run`): every pass of the threads presents while it runs."""
    return ir.op(
        "OBJ_TWEEN", src, obj=9, props=int(g.TweenProps.X), x=10, y=0, scale=0, angle=0, opacity=0, time=ir.imm(5000),
        curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=0, stop=0, stop_new=0,
    )  # fmt: skip


def handoff(src: int) -> ir.Op:
    return ir.op("PAUSE", src, yields=1, time=0, flags=HANDOFF)


def fade(src: int, frees: int) -> ir.Op:
    return ir.op("COMMIT_FADE", src, time=0, curve=ir.CurveRef("c"), clear_below=48, frees=frees, lead=0)


def test_a_start_waits_for_the_queue_ahead_of_it_and_its_patterns_present() -> None:
    """OBJ_SET's `start`: the set-up's free passes in a step that drew (object 9), the start's after the set-up drew:
    two vblanks; behind a
    transition's 32 frees, while every pass presents, the start waits one pass per message ahead (and its own
    set-up's free) and resumes in the pass that takes it; a pattern falling due presents a hand-off yield in its
    frame, which passes at once in a frame where none falls due (census 1857cf18cb12396b:11-45, :258-312,
    0ca7644c6dcc02bd:4-66)."""
    flip = put(2, asset=FLIP, start=1)
    assert run(flip)[0].us_end == G.time(2)
    queued = run(busy(1), ir.Batch(fade(2, 32)), put(3, asset=FLIP, start=1))
    start = next(st for st in queued if st.src == 3)
    # 31 frees (object 9 kept), two taken in the transition's passes: the set-up's free pass, then 28 + its own ahead
    assert G.frame(start.us_end) - G.frame(start.us) == 1 + 28 + 1
    due = run(flip, ir.op("PAUSE", 3, yields=0, time=40, flags=0), handoff(4))
    assert due[2].us_end == due[2].us  # nothing due, nothing drawn since the vblank: at once
    clock = tl.Timeline({}, PACE, {})
    s = Session([], {})
    s.anims[0] = (16_680, 100_000)  # taken at vblank 1: patterns due at 16.68, 116.68, 216.68 ms ...
    assert clock.presents(s, 116_700) and not clock.presents(s, 116_760) and not clock.presents(s, 100_000)


def test_a_flipbook_whose_level_zero_is_cropped_starts_at_its_own_interval() -> None:
    """A flipbook pass 6 gave a crop chain whose level 0 is cropped (pass 9's feedback round, ruling W4-R19): its ops
    name that level's key (`crop:<region>,<halvings>:<flipbook key>`, ruling LR-27), and its start takes its
    flipbook's interval from the key it crops (ruling LR-154: the whole-game run at 7.74 MiB/s, where the feedback
    round crops more pictures, stopped at such a start)."""
    from utsusemi.ir import crop

    cropped = ir.AssetRef(crop.key(FLIP.identity, (0, 0, 64, 64), 0))
    assert run(put(2, asset=cropped, start=1))[0].us_end == run(put(2, asset=FLIP, start=1))[0].us_end


def test_a_set_up_frees_its_objects_running_animation_in_two_passes() -> None:
    """OBJ_SET's `free`: one pass, then passes while its object's animation runs; the queue frees a running
    animation in two passes (the manager yields once for its stepper, census 1857cf18cb12396b:72-90, 76c05c2cc51479f7:
    714-740), so with every pass presenting a set-up over an animated object holds two frames, over a still one
    one."""
    still = run(busy(1), put(2, obj=1), put(3, obj=1))
    animated = run(busy(1), put(2, asset=FLIP, start=1), put(3))
    assert G.frame(still[2].us_end) - G.frame(still[2].us) == 1
    assert G.frame(animated[2].us_end) - G.frame(animated[2].us) == 2


def test_a_removal_keeps_its_object_until_its_record_ends_and_a_stop_meets_the_record() -> None:
    """OBJ_REMOVE's `free`: the object stays drawn after the op (no present of the op's own: a hand-off yield after it
    passes at once); the record, taken by the next pass, frees the object when its free has passed the queue; a set-up
    in the removal's step ends the untaken record in its `stop_new` yields and the object is not freed; a later one
    waits for the record's end (census 7126e674f52615f3:4-38, e8937c67f29cb361:31-53)."""
    remove = ir.op("OBJ_REMOVE", 2, obj=0, fade=0, flags=0, stop=1, stop_new=1, free=1)
    look = ir.op("WAIT_FX", 7, target=5, flags=0)  # an op that takes the assets in use
    steps = run(put(1, free=0), ir.op("PAUSE", 5, yields=1, time=0, flags=0), remove, handoff(3), handoff(4), look)
    assert PIC.identity in steps[2].assets.pictures  # still drawn after the op
    assert steps[3].us_end == steps[3].us  # the op presented nothing: its pass is silent (the record taken)
    assert steps[4].us_end == G.time(2)  # the queue takes its free, the record frees the object: a present
    assert PIC.identity not in steps[5].assets.pictures
    same = run(busy(1), put(2, free=0), remove, put(4, stop=1))
    later = run(busy(1), put(2, free=0), remove, ir.op("PAUSE", 3, yields=1, time=0, flags=0), put(4, stop=1))
    assert G.frame(same[3].us_end) - G.frame(same[3].us) == 1 + 1  # the stop's untaken record, the free's pass
    assert PIC.identity in same[3].assets.pictures
    assert G.frame(later[4].us_end) - G.frame(later[4].us) == 1 + 1  # the record's end, the free's pass


def test_a_transition_frees_the_sprites_animations_after_its_stops() -> None:
    """COMMIT_FADE's `frees`: the transition hands the queue a free of each sprite object below `frees` but those its
    clear keeps and waits while their animations run; the background's shake ends before it, so its pass presents
    only by what was drawn (census 20248512667d12f9:224-253, :1369-1399)."""
    shake = ir.op(
        "SHAKE", 1, target=int(g.Target.BACKGROUND), amplitude=4, segment=ir.imm(4), tick=4, decay=0, angle=0,
        spread=0, count=0, unit=1, seed=0, flags=0, distance=0,
    )  # fmt: skip
    plain = run(shake, ir.op("PAUSE", 5, yields=1, time=0, flags=0), ir.Batch(fade(2, 32)), skip=1)
    assert plain[2].us == G.time(1) and plain[2].us_end == G.time(2)  # the sweep's pass silent, then the end state
    animated = run(put(1, asset=FLIP, start=1), busy(2), ir.Batch(fade(3, 32)))
    sweep = next(st for st in animated if st.op == "COMMIT_FADE")
    assert G.frame(sweep.us_end) - G.frame(sweep.us) == 3  # its pass (the running free's first), its second, the end
    # a cleared object's scroll is a motion record the transition stops first (20248512667d12f9:239): no present
    scroll = ir.op("OBJ_SCROLL", 2, obj=1, speed=60, stop=0, stop_new=0)
    gap = ir.op("PAUSE", 5, yields=1, time=0, flags=0)
    scrolled = run(put(1, obj=1, free=0), scroll, gap, ir.Batch(fade(3, 32)), skip=1)
    assert scrolled[3].us == G.time(1) and scrolled[3].us_end == G.time(2)


def test_a_waiting_removal_holds_until_its_record_ends_in_skip_mode_too() -> None:
    """A WAIT_FX on an object whose removal's record runs (OBJ_REMOVE's `free`) holds hand-off yields until the record
    has ended: at no time, the record's pass and then the free's pass that frees the object, a present; with a fade,
    until the first pass at or after the fade's end and then the free's; in skip mode too, where its fade has no time
    (the original's waiting removal loops on its record with no skip check, census 76c05c2cc51479f7:
    827-828, :770-776; ruling W3-R36)."""

    def remove(ms: int) -> ir.Op:
        return ir.op("OBJ_REMOVE", 2, obj=0, fade=ms, flags=0, stop=1, stop_new=1, free=1)

    wait = ir.op("WAIT_FX", 3, target=0, flags=0)
    gap = ir.op("PAUSE", 5, yields=1, time=0, flags=0)
    for skip in (0, 1):
        steps = run(put(1, free=0), gap, remove(0), wait, skip=skip)
        assert steps[3].us == G.time(1) and steps[3].us_end == G.time(2)
    faded = run(put(1, free=0), gap, remove(100), wait)
    assert faded[3].us_end == G.yields(G.at(G.time(1) + 100_000))
    assert run(put(1, free=0), gap, remove(100), wait, skip=1)[3].us_end == G.time(2)


def test_the_particle_layer_makes_every_pass_present_until_a_transition_deletes_it() -> None:
    """While the particle layer is shown every pass of the threads presents (the game's particle program redraws it
    every 8 ms, census 98c81858e96a6256:41, :43): a hand-off yield holds a frame; a full-screen
    transition deletes the particle and rain layers after its sweep, with its batch (20248512667d12f9:253-263), so the
    sweep's pass still presents, a later hand-off passes at once and a later PARTICLES starts the layer anew (ruling
    W3-R37)."""
    on = ir.op("PARTICLES", 1, kind=0, interval=8, speed=0, key=7, time=0, picture=None)
    gap = ir.op("PAUSE", 2, yields=1, time=0, flags=0)
    shown = run(on, gap, handoff(3))
    assert shown[2].us == G.time(1) and shown[2].us_end == G.time(2)
    assert run(gap, handoff(3))[1].us_end == G.time(1)  # without the layer: at once
    after = run(on, gap, ir.Batch(fade(4, 1)), gap, handoff(5), on, gap, handoff(7))
    sweep = next(st for st in after if st.op == "COMMIT_FADE")
    assert G.frame(sweep.us_end) - G.frame(sweep.us) == 2  # the sweep's pass presents, then the end state's present
    assert after[4].us_end == after[4].us  # the layer is gone
    assert G.frame(after[7].us_end) - G.frame(after[7].us) == 1  # started anew: its passes present again


def test_the_rain_presents_at_the_multiples_of_its_redraw_interval_on_the_sessions_clock() -> None:
    """While the rain layer exists it redraws at every multiple of RAIN's `redraw` of the session's clock, not counted
    from its start (the original's frame driver redraws on its engine clock, OpenBGI docs/dev/particle_rain.md, the
    traces 422 of 422; ruling W3-R40): a hand-off yield in whose frame one falls holds the vblank, elsewhere it passes
    at once; after a stop's fade-out the redraws end. The oracle's session takes the reference's redraws instead, each
    so many frames after the one its anchoring command's run starts in, at its offset into that frame
    (`Pacing.rain_dues`); given none, the rain shown presents nothing."""

    def rain(src: int, on: int) -> ir.Op:
        return ir.op("RAIN", src, on=on, mask=None, color=0, amount=1, stage=16, redraw=50, key=46, time=0, flags=0)

    def wait(src: int, ms: int) -> ir.Op:
        return ir.op("WAIT", src, time=ms, flags=0)

    late = run(wait(1, 30), rain(2, 1), wait(3, 170), handoff(4))  # 200 ms falls in the yield's frame (183.48 ms)
    assert late[3].us == 200_000 and late[3].us_end == G.time(G.frame(200_000) + 1)
    early = run(wait(1, 30), rain(2, 1), wait(3, 160), handoff(4))  # at 190 ms: 150 ms (from its start: 180) is older
    assert early[3].us_end == early[3].us
    stopped = run(rain(1, 1), wait(2, 100), rain(3, 0), wait(4, 100), handoff(5))
    assert stopped[4].us == 200_000 and stopped[4].us_end == stopped[4].us

    def oracle(dues: dict[tuple[str, int], dict[int, tuple[tuple[int, int, int], ...]]]) -> list[tl.Step]:
        u = ir.Unit("main", "0123456789abcdef", (rain(1, 1), wait(2, 100), handoff(3), ir.op("END", 99)))
        return list(tl.Timeline({"main": u}, replace(PACE, rain_dues=dues), {}).run("main"))

    # anchored at the RAIN's first run (frame 0): 10 ms into frame 5 (93.4 ms), before the yield at 100 ms
    assert oracle({("main", 1): {1: ((5, 10_000, 100),)}})[2].us_end == G.time(6)
    assert oracle({("main", 1): {1: ((6, 0, 100),)}})[2].us_end == 100_000  # at 100.08 ms: after it
    assert oracle({})[2].us_end == 100_000


def test_resumable_ops_count_the_threads_states_a_save_carries() -> None:
    """Rulings W3-R43 M2, W3-R47: a save taken in a resumable op's wait carries, as of the op's start, each removal's
    record, the animation queue, each running flipbook's anchor, the motion manager's tick grid while a shake runs and
    the rain's redraws (formats.toml save `scene` and `position`); the timeline counts the resumable ops that start
    with each (`Timeline.resumable`, the facts' `clock.resumable_state`): a WAIT inside a removal's fade starts with
    its record, one after a flipbook's start with its anchor, one in a shake with the grid; a WAIT with nothing running
    needs none of them; one whose step presents at its start carries the save's step-present bit (ruling W3-R55 M6)."""
    wait = ir.op("WAIT", 5, time=10, flags=0)
    remove = ir.op("OBJ_REMOVE", 2, obj=0, fade=500, flags=0, stop=1, stop_new=1, free=1)
    shake = ir.op(
        "SHAKE", 3, target=9, amplitude=4, segment=ir.imm(2), tick=4, decay=0, angle=0, spread=0, count=0, unit=16,
        distance=0, seed=1, flags=0,
    )  # fmt: skip

    def counts(*body: ir.Item) -> dict[str, int]:
        u = ir.Unit("main", "0123456789abcdef", (put(98, obj=9, asset=PIC9, free=0, key=60), *body, ir.op("END", 99)))
        clock = tl.Timeline({"main": u}, PACE, {})
        list(clock.run("main"))
        return {k: clock.resumable[k] for k in SAVED if clock.resumable[k]}

    assert counts(put(1, free=0), remove, wait) == {"starts": 1, "removal": 1, "presented": 1}  # its fade's first step
    assert counts(put(1, asset=FLIP, start=1), wait) == {"starts": 1, "flipbook": 1}  # its start's pass passed
    assert counts(shake, wait) == {"starts": 1, "grid": 1, "presented": 1}  # the shake requests in its first pass
    # ruling W3-R55 M6: the step-present bit, where the op's step presents at its start (something drawn since the
    # vblank before it: the set-up at 0 ms in the same frame; nothing after a 20 ms wait)
    assert counts(wait) == {"starts": 1, "presented": 1}
    assert counts(ir.op("WAIT", 4, time=20, flags=0), wait) == {"starts": 2, "presented": 1}


def test_a_frame_sequence_presents_its_frames_at_their_dues_until_a_transition_or_its_replacements_fade() -> None:
    """Ruling W3-R59: a BG_SEQ's frames fall due at its virtual start plus floor(k x 1000 / fps) ms (the original's
    cumulative whole-ms frame lengths, 333, 333, 334 at 3 frames per second, census
    e015f21ba7b8b23e:1214-1223; its movie manager shows each at its first pass at or after its due,
    36ac01ac8e749915:19-36, :69): a hand-off yield in whose frame one falls holds the vblank, elsewhere
    it passes at once; a transition ends the sequence at its start (its snapshot frees it), a background change after
    its own fade; a save taken while it runs carries its anchor. The oracle's session runs its own frames too (ruling
    W3-R62: the runtime's rule is what the oracle checks) and checks the reference's sequence against its own rate
    (`Pacing.seq_anchors`)."""
    seq = ir.AssetRef("frames::src:p/s:0")
    pace = replace(PACE, sequences={seq.identity: 3})

    def bg_seq(src: int, time: int = 0, lead: int = 0) -> ir.Op:
        return ir.op("BG_SEQ", src, asset=seq, time=time, lead=lead)

    def wait(src: int, ms: int) -> ir.Op:
        return ir.op("WAIT", src, time=ms, flags=0)

    def steps(*body: ir.Item, pacing: tl.Pacing = pace) -> list[tl.Step]:
        u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
        return list(tl.Timeline({"main": u}, pacing, {}).run("main"))

    due = steps(bg_seq(1), wait(2, 333), handoff(3))  # frame 1 at 333 ms, in the yield's frame
    assert due[2].us == 333_000 and due[2].us_end == G.time(G.frame(333_000) + 1)
    assert steps(bg_seq(1), wait(2, 332), handoff(3))[2].us_end == 332_000  # not yet due
    assert steps(bg_seq(1), wait(2, 1000), handoff(3))[2].us_end == G.time(G.frame(1_000_000) + 1)  # 333 + 333 + 334
    assert steps(bg_seq(1), wait(2, 999), handoff(3))[2].us_end == 999_000
    gone = steps(bg_seq(1), fade(2, 0), wait(3, 333), handoff(4))  # the transition at 0 ms ended it
    assert gone[3].us_end == gone[3].us
    other = ir.op("BG_FADE", 2, asset=PIC, time=400, curve=ir.CurveRef("c"))
    through = steps(bg_seq(1), other, wait(3, 333), handoff(4))  # the replaced sequence runs on through the fade
    assert through[3].us_end == G.time(G.frame(333_000) + 1)
    after = steps(bg_seq(1), other, wait(3, 666), handoff(4))  # and ends with it (400 ms)
    assert after[3].us_end == 666_000

    # ruling W3-R60: the original starts the sequence before its procedure's fixed wait (`lead`, 5 ms), and a
    # transition's snapshot ends it at the transition op's start, before its own fixed wait (the commit's `lead`): a
    # frame due within that lead presents nothing; a plain fixed wait ends nothing
    led = steps(bg_seq(1, 0, 5), wait(2, 328), handoff(3))  # frame 1 due at 333 - 5 = 328 ms
    assert led[2].us_end == G.time(G.frame(328_000) + 1)
    assert steps(bg_seq(1, 0, 5), wait(2, 327), handoff(3))[2].us_end == 327_000
    snap = ir.op("COMMIT_FADE", 3, time=0, curve=ir.CurveRef("c"), clear_below=0, frees=0, lead=20)
    assert steps(bg_seq(1), wait(2, 328), ir.Batch(snap), handoff(4))[2].us_end == G.yields(348_000)  # due at 333
    plain = ir.op("PAUSE", 3, yields=0, time=5, flags=int(g.PauseFlags.GATED))
    assert steps(bg_seq(1), wait(2, 328), plain, handoff(4))[3].us_end == G.time(G.frame(333_000) + 1)

    u = ir.Unit("main", "0123456789abcdef", (bg_seq(1), wait(2, 10), ir.op("END", 99)))
    clock = tl.Timeline({"main": u}, pace, {})
    list(clock.run("main"))
    assert clock.resumable["sequence"] == 1

    # the oracle: the reference's sequence its BG_SEQ's first run started (anchor 100 ms, decodes at 433 and 766 ms,
    # presents 2 ms after) fits 3 frames per second; the session's frames stay its own (frame 1 at 333 ms)
    anchors = {("main", 1): {1: (100, (433, 766), (435, 768))}}
    given = replace(pace, seq_anchors=anchors)
    assert steps(bg_seq(1), wait(2, 333), handoff(3), pacing=given)[2].us_end == G.time(G.frame(333_000) + 1)
    assert steps(bg_seq(1), wait(2, 332), handoff(3), pacing=given)[2].us_end == 332_000
    with pytest.raises(ThreadsError):
        steps(bg_seq(1), pacing=replace(pace, sequences={seq.identity: 4}, seq_anchors=anchors))


@pytest.mark.parametrize(
    ("extra", "cls"),
    [
        (ir.op("PRELOAD", None, asset=PIC, deadline=100, flags=int(g.PreloadFlags.PIN_UNTIL_USED)), "B1: PRELOAD"),
        (ir.op("OBJ_MASK", 3, obj=9, mask=PIC, flags=0), "B2: OBJ_MASK"),
    ],
)
def test_the_ops_the_converter_adds_draw_nothing_so_a_hand_off_after_them_passes(extra: ir.Op, cls: str) -> None:
    """The critic's blind classes B1 and B2 (record 220): PRELOAD and OBJ_MASK draw never (their spec), so a hand-off
    yield after one, in a frame where nothing else drew, passes at once as it does without it (T-TRACE and the skip
    check would see a draw as a present the original never made)."""
    wait = ir.op("WAIT", 1, time=50, flags=0)
    base = next(st for st in run(wait, handoff(4)) if st.src == 4)
    got = next(st for st in run(wait, extra, handoff(4)) if st.src == 4)
    assert (got.us, got.us_end) == (base.us, base.us_end) and base.us_end == base.us, (
        f"{cls} counted as a draw holds the hand-off after it: {(got.us, got.us_end)} for {(base.us, base.us_end)}"
    )
