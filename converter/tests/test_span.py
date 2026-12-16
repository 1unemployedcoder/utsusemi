# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 9's working set on a session's clock (rulings W4-R18 item 3 and W4-R19, the per-frame span): a motion's span
settled at its end, a layer pinning only the variants still ahead of its running motions (a tween's progress on its
curve, a track's keyframes from its current segment on), a rule transition's mask until the transition ends and the
plan's use of a picture the clock ended inside an item (record 352's 7:9123), with their seeded errors."""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction

from pinsets import CURVE, FRAMES, ONE, TABLE, TILES, A, B, M, obj_set, states, tween, unit, wait_fx
from utsusemi.cli import preload as cp
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import preload, residency, span
from utsusemi.ir import timeline as tl
from utsusemi.ir.clock import Factor


def timed(
    u: ir.Unit,
    ms: list[int],
    times: Mapping[str, tuple[tuple[int, ...], int | None]] | None = None,
    factor: Factor | None = None,
    tracks: Mapping[str, tuple[int, tuple[tuple[int, int, int, int], ...]]] | None = None,
    until: Mapping[int, int] | None = None,
) -> list[dict[str, int]]:
    """What the unit pins after each body item on a session's clock, item k starting at `ms[k]` (ruling W4-R18 item
    3: a motion's span settles at its end; W4-R19: a layer pins what its motion still passes); `until`: the end (ms)
    the clock gives the transition an item starts."""
    tracks = tracks or {TRACK.identity: (int(g.TweenProps.SCALE), ((0, 0, ONE, 0), (0, 0, 2 * ONE, 0)))}
    clock = span.Clock(times or {}, factor)
    p = residency.Pins({"main": u.body}, tracks, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=clock)
    s = p.start()
    out = []
    for k, t in enumerate(ms):
        assert isinstance(s, residency.State)
        end = None if until is None or k not in until else until[k] * 1000
        new, turn, union = p.advance(s, "main", k, t * 1000, end)
        got = p.pinned(new, 0, turn)
        out.append(p.pinned(s) | got if union else got)
        s = new
    return out


TRACK = ir.AssetRef("track:t")
HALF_A = f"half:1:{A.identity}"


def test_on_the_clock_a_zoom_settles_at_its_end_and_not_before() -> None:
    """Ruling W4-R18 item 3: motions run in real time, so a zoom that has ended on the minimum-reading clock has ended
    in every slower reading and the variant only its span needed is released there; the replay (no clock) holds it
    until a wait (seeds: a span settled at the motion's start, or never by time, fails here)."""
    u = unit(obj_set(1, A), tween(2, 2 * ONE), ir.op("WAIT", 3, time=10, flags=0), ir.op("WAIT", 4, time=10, flags=0))
    got = timed(u, [0, 10, 109, 110])
    assert got[1] == got[2] == {A.identity: 48, HALF_A: 12}  # the tween of 100 ms from 10 ms runs to 110 ms
    assert got[3] == {A.identity: 48}
    assert states(u)[3] == {A.identity: 48, HALF_A: 12}  # the replay: no clock, no wait on it


def test_a_later_motion_extends_the_span_and_a_scene_transform_times_every_layer() -> None:
    """A second tween of the object while the first runs: the span lasts to the later end; a scene transform's span
    is every layer's, settled at its own end."""
    back = tween(3, ONE)
    waits = (ir.op("WAIT", 4, time=10, flags=0), ir.op("WAIT", 5, time=10, flags=0))
    u = unit(obj_set(1, A), tween(2, 2 * ONE), back, *waits)
    assert timed(u, [0, 0, 50, 120, 150])[3:] == [{A.identity: 48, HALF_A: 12}, {HALF_A: 12}]
    xform = ir.op(
        "XFORM", 2, target=int(g.Target.SCENE), x=0, y=0, scale=2 * ONE, scale_y=2 * ONE, time=200, curve_move=CURVE,
        curve_scale=CURVE, flags=0,
    )  # fmt: skip
    u = unit(obj_set(1, A), xform, ir.op("WAIT", 3, time=10, flags=0), ir.op("WAIT", 4, time=10, flags=0))
    assert timed(u, [0, 0, 199, 200])[2:] == [{A.identity: 48, HALF_A: 12}, {A.identity: 48}]


def test_a_motion_of_unknown_or_endless_time_settles_only_by_a_wait() -> None:
    """A tween whose time is a variable, a looping track and a track of unknown length have no end the clock knows."""
    var = ir.op(
        "OBJ_TWEEN", 2, obj=0, props=int(g.TweenProps.SCALE), x=0, y=0, scale=2 * ONE, angle=0, opacity=0,
        time=ir.Val(g.ValKind.LWORK, 3), curve_move=CURVE, curve_rot=CURVE, flags=0, stop=0, stop_new=0,
    )  # fmt: skip
    later = [ir.op("WAIT", 3, time=10, flags=0), wait_fx(4, 0)]
    got = timed(unit(obj_set(1, A), var, *later), [0, 0, 5000, 5000])
    assert got[2:] == [{A.identity: 48, HALF_A: 12}, {A.identity: 48}]
    track = ir.op("OBJ_TRACK", 2, obj=0, track=TRACK, flags=0, stop=0, stop_new=0)
    for lengths in ({TRACK.identity: ((0, 100), 0)}, {}):  # looping, unknown
        got = timed(unit(obj_set(1, A), track, *later), [0, 0, 5000, 5000], lengths)
        assert got[2] == {A.identity: 48, HALF_A: 12} and got[3] == {A.identity: 48}
    assert timed(unit(obj_set(1, A), track, *later), [0, 0, 5000, 5000], {TRACK.identity: ((0, 100), None)})[2] == {
        A.identity: 48
    }


def linear(curve: str, c: int, total: int) -> int:
    del curve
    return c * 65536 // total


def test_on_the_clock_a_layer_pins_only_the_variants_still_ahead_of_its_motion() -> None:
    """Ruling W4-R19, the per-frame span: a zoom from canvas scale to twice it over a second draws from the half
    variant only until it passes canvas scale, so from its second vblank on only the full variant is ahead (the curve's
    progress, a vblank late, and of a linear and a reciprocal lerp the lesser); a zoom out holds both to its end. A
    seed: without the curves' progress (the motion's span until its end) the half variant stays pinned."""
    u = unit(
        obj_set(1, A),
        tween(2, 2 * ONE, time=1000),
        ir.op("WAIT", 3, time=10, flags=0),
        ir.op("WAIT", 4, time=10, flags=0),
    )
    got = timed(u, [0, 0, 10, 600], factor=linear)
    assert got[1] == got[2] == {A.identity: 48, HALF_A: 12} and got[3] == {A.identity: 48}
    assert timed(u, [0, 0, 10, 600])[3] == {A.identity: 48, HALF_A: 12}  # the seed: no progress known
    u = unit(
        obj_set(1, A, 2 * ONE),
        tween(2, ONE, time=1000),
        ir.op("WAIT", 3, time=10, flags=0),
        ir.op("WAIT", 4, time=10, flags=0),
    )
    assert timed(u, [0, 0, 600, 999], factor=linear)[2:] == [{A.identity: 48, HALF_A: 12}] * 2


def test_on_the_clock_a_track_pins_only_the_keyframes_still_ahead() -> None:
    """Ruling W4-R19: a track from twice canvas scale through canvas scale to half of it holds both variants in its
    first segment and only the half one from its second (the keyframes from the current segment's start on); a
    looping track keeps its loop's keyframes. A seed: the track's whole span until its end keeps the full variant."""
    keys = ((0, 0, 2 * ONE, 0), (0, 0, ONE, 0), (0, 0, ONE // 2, 0))
    tracks = {TRACK.identity: (int(g.TweenProps.SCALE), keys)}
    track = ir.op("OBJ_TRACK", 2, obj=0, track=TRACK, flags=0, stop=0, stop_new=0)
    u = unit(obj_set(1, A, 2 * ONE), track, ir.op("WAIT", 3, time=10, flags=0), ir.op("WAIT", 4, time=10, flags=0))
    times = {TRACK.identity: ((0, 500, 1000), None)}
    got = timed(u, [0, 0, 100, 700], times, tracks=tracks)
    assert got[2] == {A.identity: 48, HALF_A: 12} and got[3] == {HALF_A: 12}
    seed = span.Piece(0, 1_000_000, (Fraction(2), Fraction(2)), (Fraction(1, 2), Fraction(1, 2)))
    assert seed.ahead(700_000, None) == (Fraction(1, 2), Fraction(2))  # the old span: the full variant kept
    looping = {TRACK.identity: ((0, 500, 1000), 0)}
    assert timed(u, [0, 0, 100, 1700], looping, tracks=tracks)[3] == {A.identity: 48, HALF_A: 12}


def test_a_motions_progress_is_never_ahead_of_either_lerp() -> None:
    """The least progress of a linear and a reciprocal lerp bounds the scale either easing reaches, so what is ahead
    holds the real frame's scale whichever the runtime uses."""
    for a, b in ((Fraction(1), Fraction(6)), (Fraction(6), Fraction(1)), (Fraction(1, 4), Fraction(1))):
        for f in (Fraction(k, 10) for k in range(11)):
            got = span.toward(a, b, f)
            lin, rec = a + (b - a) * f, 1 / (1 / a + (1 / b - 1 / a) * f)
            assert min(lin, rec) <= got <= max(lin, rec) and abs(got - a) == min(abs(lin - a), abs(rec - a))


def rule(n: int, lead: int = 0) -> ir.Batch:
    return ir.Batch(ir.op("COMMIT_RULE", n, mask=M, time=100, curve=CURVE, soft=0, clear_below=0, frees=0, lead=lead))


def test_on_the_clock_a_rule_mask_leaves_a_vblank_after_its_transition_ends() -> None:
    """The runtime draws a rule transition's mask only while the transition runs (scene.c retires the transition at
    its time, whatever wait follows), so on a session's clock the mask leaves the pins at the first item a vblank or
    more past the transition's end the clock gives (that item's frame draws no transition); the replay, with no clock,
    holds it until a wait on the scene. Seeds: the end not followed (held until a wait), or followed without the
    vblank (item 3 runs in a frame that may still draw the transition)."""
    u = unit(obj_set(1, B), rule(2), *(ir.op("WAIT", n, time=10, flags=0) for n in (3, 4, 5)))
    got = timed(u, [0, 0, 100, 116, 117], until={1: 100})
    assert got[2] == got[3] == {B.identity: 1, M.identity: 12}, f"rule mask: dropped within a vblank, got {got[3]}"
    assert got[4] == {B.identity: 1}, f"rule mask: held past its transition's end on the clock, got {got[4]}"
    assert states(u)[4] == {B.identity: 1, M.identity: 12}  # the replay: no clock, no wait on the scene


def test_a_rule_mask_back_after_its_transition_ended_inside_a_wait_is_a_use_the_plan_preloads() -> None:
    """End to end on the clock (record 352's 7:9123, a COMMIT_RULE whose mask an earlier COMMIT_RULE of the session
    had pinned, with no wait on the scene between, got no PRELOAD and stalled): the first transition ends inside the
    wait after it, so the frames from there on draw no mask and the runtime unpins it; the second COMMIT_RULE of the
    mask is a use, and the plan keeps the mask from where it left (the second's own item: a PRELOAD before the wait
    would run while a frame of its item may still draw the transition); the check finds it loaded. Seeds: the pins
    compared item to item only, by the plan or by the check (the end inside the wait unseen), or the transition's end
    taken as its item's start."""
    wait = ir.op("WAIT", 3, time=2000, flags=0)
    u = unit(obj_set(1, B), rule(2, lead=50), wait, rule(4), ir.op("WAIT", 5, time=10, flags=0))
    pins = residency.Pins({"main": u.body}, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
    clock = tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {})
    points = cp._session({"main": u}, (clock, pins, cp._Played({}, {}, {})), "main", tl.first_offered)
    plan = preload.Plan()
    plan.session(points)
    got = [(p.index, p.kept) for p in plan.placements.values() if p.asset == M.identity]
    assert got == [(3, True)], f"rule mask: a COMMIT_RULE of a mask the clock ended gets no PRELOAD, got {got}"
    assert points[2].pins == {B.identity: 1, M.identity: 12} and points[3].before == {B.identity: 1}
    starts = {m.asset: m.blocks for m in plan.starts}
    checked = preload.Checked()
    preload.check(points, preload.at_items(plan.placements.values()), checked, starts)
    assert checked.violations == [] and checked.reads == 0
    unplanned = preload.Checked()  # without the PRELOAD the check finds the second COMMIT_RULE's mask unloaded
    preload.check(points, {}, unplanned, starts)
    got_v = [(v.rule, v.index, v.asset) for v in unplanned.violations]
    assert got_v == [("INV-IO-1", 3, M.identity)], f"rule mask: the check misses a use the clock made, got {got_v}"
