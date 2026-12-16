# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 9's bounds on play's own slots (ruling LR-35: the headers pinned within `head_slots`, the tracks and menus
pinned and held within `small_slots`) and the stream headers the plan preloads (ruling LR-34: a voice's or a sound
effect's play on a stream reads its length from its header), each check with its seeded error (R15)."""

from __future__ import annotations

from utsusemi.cli import preload as cp
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import preload


def pt(index: int, ms: int, **pins: int) -> preload.Point:
    return preload.Point("main", index, ms * 1000, dict(pins))


# ---- play's own slots (ruling LR-35) and the stream headers' uses (ruling LR-34) -------------------------------------


def head(index: int, asset: str) -> preload.Placement:
    """A stream header's PRELOAD (one DMA granule into play's head slot)."""
    return preload.Placement("main", index, asset, 1000, 0, False, preload.HEAD_BYTES)


def test_the_headers_pinned_at_once_are_bounded_by_plays_head_slots() -> None:
    """Ruling LR-35: a header a PRELOAD pinned holds a head slot until its play reads it; one more than head_slots
    pinned at once is a violation (seeded: head_slots + 1 headers pinned before their plays)."""
    n = preload.HEAD_SLOTS
    names = [f"h{k}" for k in range(n + 1)]
    slots = dict.fromkeys(names, preload.HEAD)
    for count, want in ((n, []), (n + 1, [("head_slots", n + 1)])):
        plays = [preload.Point("main", 2 + k, (2000 + k) * 1000, {}, {a: preload.HEAD_BYTES}) for k, a in
                 enumerate(names[:count])]  # fmt: skip
        checked = preload.Checked()
        at = preload.at_items([head(1, a) for a in names[:count]])
        preload.check([pt(0, 0), pt(1, 1), *plays], at, checked, slots=slots)
        assert [(v.rule, v.blocks) for v in checked.violations] == want, "head_slots is not bounded"
        assert checked.most_heads == count


def test_the_small_slots_bound_tracks_and_menus_pinned_and_held() -> None:
    """Ruling LR-35: the tracks the objects run and a menu while it waits hold small slots, as do pinned small
    preloads; more than small_slots at once is a violation (seeded: one more running track, one more pinned)."""
    n = preload.SMALL_SLOTS
    held = frozenset(f"t{k}" for k in range(n))
    ok = [pt(0, 0), preload.Point("main", 1, 1000, {}, smalls=held)]
    checked = preload.Checked()
    preload.check(ok, {}, checked)
    assert checked.violations == [] and checked.most_smalls == n
    over = [pt(0, 0), preload.Point("main", 1, 1000, {}, smalls=held | {"menu"})]
    checked = preload.Checked()
    preload.check(over, {}, checked)
    assert [(v.rule, v.blocks) for v in checked.violations] == [("small_slots", n + 1)], "small_slots is not bounded"
    checked = preload.Checked()
    pinned = preload.Placement("main", 1, "x", 1000, 0, False, 256)
    preload.check(ok, preload.at_items([pinned]), checked, slots={"x": preload.SMALL})
    assert [(v.rule, v.blocks) for v in checked.violations] == [("small_slots", n + 1)], "a pinned small one uncounted"


def _op(name: str, **operands: ir.Value) -> ir.Op:
    return ir.op(name, 1, **operands)


def test_the_small_assets_a_session_holds_follow_the_tracks_runs_and_a_menus_wait() -> None:
    """`cli.preload._Smalls`: a track holds its slot until its end, a looping one until its object's next OBJ_SET or
    its removal's fade's end (staged OBJ_SET: not before its commit); a menu's definition only while it waits."""
    s = cp._Smalls({"T": 300, "L": None}, {"L": int(g.TweenProps.X)})  # L drives no opacity: a removal's fade runs it
    track = _op("OBJ_TRACK", obj=1, track=ir.AssetRef("T"), flags=0, stop=0, stop_new=0)
    loop = _op("OBJ_TRACK", obj=2, track=ir.AssetRef("L"), flags=0, stop=0, stop_new=0)
    assert s.at(track, 0) == {"T"} and s.at(loop, 1000) == {"T", "L"}
    assert s.at(_op("WAIT", time=1, flags=0), 300_000) == {"L"}, "a track outlives its length"
    staged = _op("OBJ_SET", **_obj(2, int(g.ObjFlags.STAGED)))
    assert s.at(staged, 400_000) == {"L"}, "a staged OBJ_SET ended a track before its commit"
    menu = _op("MENU", menu=ir.AssetRef("M"), dst=ir.Val(g.ValKind.LWORK, 0))
    assert s.at(menu, 500_000) == {"L", "M"} and s.at(_op("WAIT", time=1, flags=0), 600_000) == {"L"}
    remove = _op("OBJ_REMOVE", obj=2, fade=100, flags=0, stop=0, stop_new=0, free=0)
    assert s.at(remove, 700_000) == {"L"} and s.at(_op("WAIT", time=1, flags=0), 800_000) == frozenset()
    s.at(loop, 900_000)
    assert s.at(_op("OBJ_SET", **_obj(2, 0)), 1_000_000) == frozenset(), "OBJ_SET left its object's track running"
    # a track, a tween of one of its properties or a transition clearing its object ends it; disjoint ones run on
    x, y = int(g.TweenProps.X), int(g.TweenProps.Y)
    s = cp._Smalls({"A": None, "B": None, "C": None}, {"A": x, "B": y, "C": x})
    on = [_op("OBJ_TRACK", obj=1, track=ir.AssetRef(a), flags=0, stop=0, stop_new=0) for a in "ABC"]
    assert s.at(_op("OBJ_SET", **(_obj(1, 0) | {"key": 20})), 0) == frozenset()
    assert s.at(on[0], 1) == {"A"} and s.at(on[1], 2) == {"A", "B"}, "tracks of disjoint properties do not run together"
    assert s.at(on[2], 3) == {"B", "C"}, "a track of the same property left the earlier one running"
    tween = _op("OBJ_TWEEN", obj=1, props=y, x=0, y=0, scale=1 << 16, angle=0, opacity=256, time=ir.imm(10),
                curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=0, stop=0, stop_new=0)  # fmt: skip
    assert s.at(tween, 4) == {"C"}, "a tween of a track's property left it running"
    fade = ir.op("COMMIT_FADE", 5, time=0, curve=ir.CurveRef("c"), clear_below=21, frees=0, lead=0)
    assert s.at(ir.Batch(fade), 5) == frozenset(), "a transition that clears the object left its track running"


def _obj(k: int, flags: int) -> dict[str, ir.Value]:
    return {"obj": k, "asset": None, "x": 0, "y": 0, "scale": 1 << 16, "angle": 0, "origin_x": 0, "origin_y": 0,
            "opacity": 256, "key": 0, "blend": 0, "fade": 0, "flags": flags, "stop": 0, "stop_new": 0, "free": 0,
            "start": 0}  # fmt: skip


def test_a_streamed_sound_effects_header_is_a_use_a_music_stream_reads_none() -> None:
    """Ruling LR-34: SE_PLAY and VOICE_PLAY of a stream read its length from its header, so the plan preloads it (no
    stall on it); MUS_PLAY of a stream reads nothing at its play; a clip's play is a clip's use."""
    body = (
        _op("SE_PLAY", ch=0, asset=ir.AssetRef("s"), volume=256, pan=0, flags=0),
        _op("MUS_PLAY", ch=0, asset=ir.AssetRef("s"), volume=256, fade=0),
        _op("VOICE_PLAY", ch=0, asset=ir.AssetRef("c"), volume=256, character=0),
    )
    units = {"main": ir.Unit("main", "0123456789abcdef", body)}
    played = cp._Played({"c": 999}, {"s": preload.HEAD_BYTES}, {})
    got = [cp._played(units, ("main", k, 0, o.name), played) for k, o in enumerate(body)]
    assert got == [{"s": preload.HEAD_BYTES}, {}, {"c": 999}], "a streamed sound effect's header is not a use"


def test_a_track_a_menu_and_a_movies_header_are_uses_a_track_held_is_none() -> None:
    """Ruling LR-45 (no op stalls on a read): OBJ_TRACK reads its keyframe track, MENU its definition (play's small
    slots) and MOVIE its header (a head slot) at the op, so each is a use the plan preloads; a track the scene still
    holds is resident (its slot is kept while used), so its OBJ_TRACK reads nothing (seeded: the track held)."""
    body = (
        _op("OBJ_TRACK", obj=1, track=ir.AssetRef("t"), flags=0, stop=0, stop_new=0),
        _op("MENU", menu=ir.AssetRef("m"), dst=ir.Val(g.ValKind.LWORK, 0)),
        _op("MOVIE", asset=ir.AssetRef("v"), skip=0, lead=0, tail=0),
    )
    units = {"main": ir.Unit("main", "0123456789abcdef", body)}
    smalls = {"t": preload.SMALL_BYTES, "m": preload.SMALL_BYTES}
    played = cp._Played({}, {"v": preload.HEAD_BYTES}, {}, {}, smalls)
    got = [cp._played(units, ("main", k, 0, o.name), played) for k, o in enumerate(body)]
    assert got == [{"t": preload.SMALL_BYTES}, {"m": preload.SMALL_BYTES}, {"v": preload.HEAD_BYTES}]
    assert cp._played(units, ("main", 0, 0, "OBJ_TRACK"), played, frozenset({"t"})) == {}, "a held track read again"


def test_a_small_asset_used_with_no_preload_is_an_op_time_read_and_the_plan_serves_it() -> None:
    """Ruling LR-45: the plan puts a track's PRELOAD before its OBJ_TRACK in time for its read, so the check finds no
    use without a load; the same session without the plan's placements reports the read at the op (INV-IO-1, no
    load: the seed)."""
    use = preload.Point("main", 9, 2_000_000, {}, {"t": preload.SMALL_BYTES}, smalls=frozenset({"t"}))
    points = [pt(k, k * 200) for k in range(9)] + [use]
    plan = preload.Plan()
    plan.session(points)
    assert [(p.index, p.asset) for p in plan.placements.values()] == [(8, "t")] and not plan.starts
    slots = {"t": preload.SMALL}
    checked = preload.Checked()
    preload.check(points, preload.at_items(plan.placements.values()), checked, slots=slots)
    assert checked.violations == [] and checked.most_smalls == 1
    checked = preload.Checked()
    preload.check(points, {}, checked, slots=slots)
    assert [(v.rule, v.asset, v.late_us) for v in checked.violations] == [("INV-IO-1", "t", preload.UNLOADED)]


def test_a_clip_preload_without_room_moves_to_where_its_unit_finds_room() -> None:
    """Ruling LR-154 (room-aware clip PRELOADs; resources.md section 6): a clip PRELOAD the planning run found without
    room goes to the item of its unit where its load found room, its deadline less the planning clock's time between
    (the least reading's is no longer); with no room before its play, or no time left, it is left out (a short use)."""
    from utsusemi.cli.preload import moved_by_room

    a = preload.Placement("main", 5, "v", 9000, 0, nbytes=500_000)
    b = preload.Placement("main", 6, "w", 9000, 0, nbytes=500_000)
    c = preload.Placement("main", 7, "x", 300, 0, nbytes=500_000)
    other = preload.Placement("main", 8, "y", 100, 0, nbytes=1000)
    later, left = moved_by_room([a, b, c, other], {("main", 5, "v"): (9, 2_500_000), ("main", 6, "w"): None,
                                                   ("main", 7, "x"): (9, 400_000)})  # fmt: skip
    assert later == [preload.Placement("main", 9, "v", 6500, 0, nbytes=500_000), other], "moved where room is"
    assert left == [b, c], "no room before its play, or no time left: left out"


def test_reads_due_earlier_but_issued_later_count_queued_ahead() -> None:
    """INV-IO-1 (resources.md section 3: earliest deadline first): a read issued after a big one but due before it takes
    the loader first, so the big one's rule counts it queued ahead (ruling LR-154: at 7.74 MiB/s the real package's
    largest reads came 257 to 619 ms late behind such reads). Four 2 MiB uses, each 100 ms apart, before a 6 MiB one:
    counted only when issued by its item, the 6 MiB read got too little lead, and it and the last came late."""
    uses = {3600: ("j1", 32), 3700: ("j2", 32), 3800: ("j3", 32), 3900: ("j4", 32), 4000: ("k", 96)}
    pins: dict[str, int] = {}
    points = []
    for i, ms in enumerate(range(0, 4010, 10)):
        if ms in uses:
            pins = {**pins, uses[ms][0]: uses[ms][1]}
        points.append(preload.Point("main", i, ms * 1000, pins))
    plan = preload.Plan()
    plan.session(points)
    checked = preload.Checked()
    preload.check(points, preload.at_items(plan.placements.values()), checked)
    assert checked.violations == [], "INV-IO-1: a read due earlier but issued later counts queued ahead"
    assert min(p.index for p in plan.placements.values() if p.asset == "k") < min(
        p.index for p in plan.placements.values() if p.asset.startswith("j")
    )
