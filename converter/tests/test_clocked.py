# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 10 on the session clock (`ir.clocked`, ruling LR-51): a frame the whole-game replay prices over the GE budget
is priced again frame by frame on a session, a track-driven object at its track's placement at each frame (followed by
the culling, an occluder where the track leaves it at full level) instead of its whole track's bound; a geometry no
session meets keeps the replay's price; INV-TIME-3's converter half."""

from __future__ import annotations

from dataclasses import replace

from pinsets import FRAMES, TABLE, TILES, A, B, unit
from test_cull import COSTS, FULL_PX, SCREEN, SUB, alphas, bg_on, put
from utsusemi.gen import ops as g
from utsusemi.ir import clocked, cost, cull, draws, pricing, replay, residency
from utsusemi.ir import model as ir
from utsusemi.ir.clock import VBLANK_US
from utsusemi.psp import framelist

TRACK = ir.AssetRef("track:in")
ONE = 1 << 16
X = int(g.TweenProps.X)
OPACITY = int(g.TweenProps.OPACITY)
BUDGET = replace(COSTS, budget_ms=2.0)  # the screen twice is over it, once (with a tile's band) within it
SITE = ("main", 3)  # the track: its frames last through the wait


def body(track_flags: int = 0) -> ir.Unit:
    """A full-screen opaque picture slid in from off the screen's left by a track over 1 s, then a 2 s wait."""
    return unit(
        *bg_on(0),
        put(2, A, 0, 16, x=-480 * SUB),
        ir.op("OBJ_TRACK", 3, obj=0, track=TRACK, flags=track_flags, stop=0, stop_new=0),
        ir.op("WAIT", 4, time=2000, flags=0),
        ir.op("FILTER", 5, kind=0, color=0, strength=128, time=0, curve=ir.CurveRef("c")),
    )


def walk(
    u: ir.Unit, keys: tuple[clocked.Keyframe, ...], props: int = X, observer: type[cost.Cost] = cost.Cost
) -> cost.Cost:
    tracks = {TRACK.identity: (props, tuple((k[1], k[2], k[3], k[5]) for k in keys))}
    sizes = residency.Sizes(FRAMES, TABLE, TILES)
    pins = residency.Pins({"main": u.body}, tracks, {}, [sizes])
    culler = cull.Culler(FRAMES, sizes, cull.Opacity(alphas().get), SCREEN, BUDGET.cell_px, TILES.payload_px)
    geometry = draws.Draws({"main": u.body}, tracks, {}, SCREEN)
    c = observer({"main": u}, pins, (FRAMES, sizes), frozenset(), BUDGET, (geometry, culler))
    replay.explore({"main": u}, ["main"], {}, c)
    return c


# sampled at every vblank, as the converter samples a track (`OBJ_TRACK`'s doc): 1 s from off the screen to its place
SLIDE = tuple((k * 1668 // 100, (k - 60) * 8 * SUB, 0, ONE, 256, 0) for k in range(61))


def on_the_clock(
    u: ir.Unit, keys: tuple[clocked.Keyframe, ...] = SLIDE, props: int = X, run: bool = True
) -> tuple[pricing.Result, pricing.Result, clocked.Clocked]:
    c = walk(u, keys, props)
    before = pricing.finish(c)
    failing = before.stacks_over
    ck = clocked.Clocked(c, failing, {TRACK.identity: clocked.Track(props, None, keys)})
    if run:  # every item at once, the wait 2 s, then the filter
        ck.session([("main", k, 0) for k in range(5)] + [("main", 5, 2_000_000), ("main", 6, 2_000_000)])
    return before, pricing.finish(c, ck.culled), ck


def test_a_tracked_object_is_priced_at_its_placement_frame_by_frame() -> None:
    """The replay prices the sliding picture at its bound over the whole track and never takes it as an occluder, so
    the wait's frames draw the screen twice, over the budget; on the clock each frame draws it where the track puts it,
    covering the background it hides, and the site fits. Seeds (R15): without the session, or with the track's
    placement not followed (no track for the clock), the site still fails for the reason the replay gives."""
    before, after, ck = on_the_clock(body())
    assert SITE in dict(before.failed), "clocked: the replay's bound puts the wait over the budget"
    assert SITE not in dict(after.failed) and after.worst[SITE][0].ge <= BUDGET.budget_ms, (
        "clocked: each frame on the clock draws the tracked picture where it is"
    )
    assert ck.frames >= 2_000_000 // VBLANK_US and ck.met, "clocked: every vblank of the wait is priced"
    _, unrun, _ = on_the_clock(body(), run=False)
    assert SITE in dict(unrun.failed), "clocked: a frame no session meets keeps the replay's price"
    c = walk(body(), SLIDE)
    first = pricing.finish(c)
    blind = clocked.Clocked(c, first.stacks_over, {})
    blind.session([("main", k, 0) for k in range(5)] + [("main", 5, 2_000_000), ("main", 6, 2_000_000)])
    assert SITE in dict(pricing.finish(c, blind.culled).failed), "clocked: a track the clock does not follow is a bound"


def test_the_pass_prices_on_the_clock_with_its_own_observer() -> None:
    """Pass 10 walks the replay with `framelist.Listed`, which carries its display lists' state around the cost's
    (`cli.cost`); the clock steps the cost alone, so it starts from the cost's own state and prices the sliding picture
    exactly as over the plain cost observer (seed: the observer's start, whose first part is no scene, fails the
    session)."""
    c = walk(body(), SLIDE, observer=framelist.Listed)
    first = pricing.finish(c)
    ck = clocked.Clocked(c, first.stacks_over, {TRACK.identity: clocked.Track(X, None, SLIDE)})
    ck.session([("main", k, 0) for k in range(5)] + [("main", 5, 2_000_000), ("main", 6, 2_000_000)])
    listed = pricing.finish(c, ck.culled)
    assert SITE not in dict(listed.failed), "clocked: the pass's observer prices on the clock"
    _, plain, _ = on_the_clock(body())
    assert listed.worst[SITE] == plain.worst[SITE], "clocked: the same prices as over the plain cost observer"


def test_a_track_that_fades_its_object_leaves_it_no_occluder() -> None:
    """A track that drives the opacity below full at the frame's keyframes draws its picture, but covers nothing."""
    half = tuple((k[0], k[1], k[2], k[3], 128, k[5]) for k in SLIDE)
    _, after, _ = on_the_clock(body(), half, X | OPACITY)
    assert SITE in dict(after.failed), "clocked: a translucent tracked object occludes nothing"


def test_a_frame_lies_between_the_keyframes_around_its_time_and_a_loop_continues_at_its_loop_keyframe() -> None:
    """A vblank either way of the frame's time on the track; past the last keyframe the last, or the loop's."""
    keys = ((0, 0, 0, ONE, 256, 0), (100, 10, 0, ONE, 256, 0), (200, 20, 0, ONE, 256, 0), (300, 30, 0, ONE, 256, 0))
    plain = clocked.Track(X, None, keys)
    assert [k[1] for k in plain.around(120_000, 150_000)] == [10, 20]
    assert [k[1] for k in plain.around(-16_680, 16_680)] == [0, 10]
    assert [k[1] for k in plain.around(500_000, 530_000)] == [30]
    looping = clocked.Track(X, 1, keys)  # 300 ms -> 100 ms: a period of 200 ms
    assert [k[1] for k in looping.around(420_000, 450_000)] == [20, 30], "clocked: a loop runs its keyframes again"
    assert [k[1] for k in looping.around(490_000, 520_000)] == [20, 30, 10, 20], "clocked: a window round the loop"


def test_a_wait_on_the_player_lets_the_held_frames_run_to_the_tracks_end() -> None:
    """The minimum-reading clock is the earliest a reading reaches an item: a click a player gives later holds the
    track's frame while the track runs on, so those frames are priced until the track has passed its keyframes (seed:
    a clock that ends them at the next item's start prices the first frame alone)."""
    u = unit(
        *bg_on(0),
        put(2, A, 0, 16, x=-480 * SUB),
        ir.op("OBJ_TRACK", 3, obj=0, track=TRACK, flags=0, stop=0, stop_new=0),
        ir.op("WAIT_CLICK", 4),
        ir.op("FILTER", 5, kind=0, color=0, strength=128, time=0, curve=ir.CurveRef("c")),
    )
    c = walk(u, SLIDE)
    first = pricing.finish(c)
    ck = clocked.Clocked(c, first.stacks_over, {TRACK.identity: clocked.Track(X, None, SLIDE)})
    ck.session([("main", k, 0) for k in range(7)])  # the click at once: the earliest reading
    held = ck.drawn[next(k for k in ck.drawn if k[0] == SITE)]
    assert ck.frames >= 1_000_000 // VBLANK_US, "clocked: a frame held over a click runs to its tracks' end"
    assert any(d.layers == (0, 130560) for d in held), "clocked: the picture in place covers the background"


def test_an_outgoing_picture_draws_nothing_once_its_fade_has_ended() -> None:
    """The replay holds a picture that fades out until a wait on its object (it has no clock); on the clock a frame
    drawn a vblank after the fade's end no longer draws it (seed: a clock that keeps it fails the window's site)."""
    show = ir.op("WINDOW_SHOW", 5, fade=0, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)
    u = unit(
        *bg_on(0),
        put(2, A, 0, 16),
        ir.op("OBJ_REMOVE", 3, obj=0, fade=300, flags=0, stop=0, stop_new=0, free=1),
        ir.op("WAIT", 4, time=2000, flags=0),
        show,
        ir.op("FILTER", 6, kind=0, color=0, strength=128, time=0, curve=ir.CurveRef("c")),
    )
    c = walk(u, SLIDE)
    first = pricing.finish(c)
    assert ("main", 5) in dict(first.failed), "clocked: the replay draws the faded picture under the window"
    ck = clocked.Clocked(c, first.stacks_over, {})
    ck.session([("main", k, 0) for k in range(5)] + [("main", k, 2_000_000) for k in (5, 6, 7)])
    assert ("main", 5) not in dict(pricing.finish(c, ck.culled).failed), "clocked: a fade that has ended draws nothing"


def test_a_cross_fade_draws_its_new_picture_once_its_fade_has_ended() -> None:
    """Ruling LR-193 (render.md section 3.2): the replay holds an object's cross-fade until a wait on it (no clock); on
    the clock a frame drawn a vblank after the fade's own end draws the object's new picture once, with no second draw
    and no class-C box (seed: a clock that keeps the fade fails the window's site)."""
    show = ir.op("WINDOW_SHOW", 4, fade=0, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)
    xfade = ir.op("OBJ_XFADE", 2, obj=0, asset=B, origin_x=0, origin_y=0, time=300, flags=0)
    u = unit(
        put(0, A, 0, 16),
        ir.op("COMMIT_NOW", 1, flags=1, tail=1),
        xfade,
        ir.op("WAIT", 3, time=2000, flags=0),
        show,
        ir.op("FILTER", 5, kind=0, color=0, strength=128, time=0, curve=ir.CurveRef("c")),
    )
    c = walk(u, SLIDE)
    first = pricing.finish(c)
    assert ("main", 4) in dict(first.failed), "clocked: the replay holds the cross-fade under the window"
    ck = clocked.Clocked(c, first.stacks_over, {})
    ck.session([("main", k, 0) for k in range(4)] + [("main", k, 2_000_000) for k in (4, 5, 6)])
    after = pricing.finish(c, ck.culled)
    assert ("main", 4) not in dict(after.failed), "clocked: a cross-fade that has ended draws its new picture once"
    both = round((FULL_PX + 126 * 126) * BUDGET.px_ns / 1e6 + BUDGET.clear_ms, 6)
    assert round(after.worst[("main", 2)][0].ge, 6) == both, "clocked: the fade's own frames draw both pictures"


def test_an_object_the_stack_does_not_draw_leaves_the_geometry_met() -> None:
    """A replay path that entered with objects a caller freed meets the frame the session met: an object that draws
    nothing in the stack changes no price (`drawn_by`); one it draws does (seed: its placement moved)."""
    c = walk(body(), SLIDE)
    (s, geo), st = next((x, st) for (site, st), xs in c.geos.items() if site == SITE for x in xs)
    freed = residency.Obj(40, key=16)
    other = replace(s, objects=(*s.objects, freed))
    moved = replace(geo, draws=replace(geo.draws, objects=(*geo.draws.objects, draws.Obj(40, None))))
    assert clocked.drawn_by(st, other, moved) == clocked.drawn_by(st, s, geo), "clocked: a freed object changes nothing"
    shifted = replace(geo.draws, objects=tuple(replace(o, x=o.x + 16) for o in geo.draws.objects))
    assert clocked.drawn_by(st, s, replace(geo, draws=shifted)) != clocked.drawn_by(st, s, geo)


def test_a_track_that_ends_its_object_rotated_leaves_it_no_occluder() -> None:
    """A track that drives the angle and ends away from 0 leaves its object turned after a wait on it: the culling
    does not take it as an occluder (seed: followed as unrotated, it would hide the background)."""
    spun = ((0, 0, 0, ONE, 256, 0), (100, 0, 0, ONE, 256, 4096))
    u = unit(
        *bg_on(0),
        put(2, A, 0, 16),
        ir.op("OBJ_TRACK", 3, obj=0, track=TRACK, flags=0, stop=0, stop_new=0),
        ir.op("WAIT_FX", 4, target=0, flags=0),
        ir.op("FILTER", 5, kind=0, color=0, strength=128, time=0, curve=ir.CurveRef("c")),
    )
    res = pricing.finish(walk(u, spun, X | int(g.TweenProps.ANGLE)))
    assert res.worst[("main", 5)][0].drawn.layers[0] == 130560, "cull: a turned picture covers nothing"


def test_a_track_that_drives_the_opacity_leaves_its_object_no_occluder() -> None:
    """The opacity a track ends at is not followed, so its object covers nothing after a wait on it (seed: taken at
    full level, a picture faded out would hide the background)."""
    out = ((0, 0, 0, ONE, 256, 0), (100, 0, 0, ONE, 0, 0))
    u = unit(
        *bg_on(0),
        put(2, A, 0, 16),
        ir.op("OBJ_TRACK", 3, obj=0, track=TRACK, flags=0, stop=0, stop_new=0),
        ir.op("WAIT_FX", 4, target=0, flags=0),
        ir.op("FILTER", 5, kind=0, color=0, strength=128, time=0, curve=ir.CurveRef("c")),
    )
    res = pricing.finish(walk(u, out, X | OPACITY))
    assert res.worst[("main", 5)][0].drawn.layers[0] == 130560, "cull: a track's end opacity is not followed"
