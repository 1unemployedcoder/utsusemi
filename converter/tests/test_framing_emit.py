# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 5's fix round (ruling W4-R5) on synthetic IR units: a shot that shows no text in the bottom window (NVL, or the
window not typed in) uses the whole screen; a pan is the staged camera at its start and an unstaged tween to its end
after the transition (past the commit's own WAIT_FX), on the move curve; a session's first shot starts with an unstaged
camera of no time as the root's first op, but not in a root some unit calls (whose first shot then must show no
picture); a shot's stable name never changes when ops are inserted (cameras now, preloads in part D); the review's
groups (the same composition, band and pictures: one decision) in the page's order, and their counts in the facts."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

import pytest

from utsusemi.bgi import profile_schema
from utsusemi.cli import framing as cli_framing
from utsusemi.gen import ops as g
from utsusemi.ir import framing, replay, shots
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

ONE = 1 << 16
A, B = (ir.AssetRef(f"src:p/{n}:{'0' * 16}") for n in "ab")
CURVE, MOVE = ir.CurveRef("c0"), ir.CurveRef("c1")
SCREEN = (480, 272)
PACE = tl.Pacing({}, Fraction(45))
ADV, NVL = int(g.Window.ADV), int(g.Window.NVL)


def obj_set(n: int | None, asset: ir.AssetRef, y: int = 0, obj: int = 0, staged: bool = False) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=asset, x=0, y=y, scale=ONE, angle=0, origin_x=0, origin_y=0, opacity=255,
        key=16, blend=0, fade=0, flags=int(g.ObjFlags.STAGED) if staged else 0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def fade(n: int | None, clear_below: int = 1, time: int = 0) -> ir.Batch:
    return ir.Batch(ir.op("COMMIT_FADE", n, time=time, curve=CURVE, clear_below=clear_below, frees=0, lead=0))


def msg(n: int) -> ir.Op:
    return ir.op("MSG", n, reveal_end=ir.imm(3), voice=None, auto_bytes=10, flags=0, pages=1)


def style(n: int, s: int) -> ir.Op:
    return ir.op("WINDOW_STYLE", n, style=s, fade=0, lead=0, tail=0, hold=0)


def unit(*body: ir.Item, name: str = "main") -> ir.Unit:
    return ir.Unit(name, "0123456789abcdef", (*body, ir.op("END", 999)))


def observer(units: dict[str, ir.Unit], roots: list[str]) -> shots.Observer:
    obs = shots.Observer({n: u.body for n, u in units.items()}, roots, {})
    replay.explore(units, roots, {}, obs)
    return obs


def observe(units: dict[str, ir.Unit], roots: list[str]) -> dict[shots.ShotId, shots.Shot]:
    return observer(units, roots).shots


def framed_of(
    units: dict[str, ir.Unit],
    roots: list[str],
    hints: dict[str, framing.Hints] | None = None,
    decisions: dict[str, framing.Camera] | None = None,
) -> tuple[dict[shots.ShotId, shots.Shot], tuple[framing.Framed, ...]]:
    found = observe(units, roots)
    return found, framing.frame(found, hints or {}, framing.names(found, units), SCREEN, decisions)


def by_index(framed: tuple[framing.Framed, ...]) -> dict[int, framing.Framed]:
    return {f.shot.index: f for f in framed}


def test_a_shot_without_text_in_the_bottom_window_uses_the_whole_screen() -> None:
    """Ruling W4-R5 item 1: faces must fit the band above the ADV panel only where the shot shows text in that window;
    an NVL shot and a shot whose window shows no text use the whole screen. A face low on the canvas (lines 300-350)
    is a miss in the first, fits in the other two."""
    low = {A.identity: framing.Hints(1280, 960, ((0, 800, 100, 133),), ())}
    u = unit(
        fade(1), obj_set(2, A), msg(3),  # ADV text
        fade(4), obj_set(5, A), style(6, NVL), msg(7),  # NVL text
        fade(8), style(9, ADV), obj_set(10, A),  # no text in the window
    )  # fmt: skip
    _, framed = framed_of({"main": u}, ["main"], low)
    adv, nvl, none = (by_index(framed)[k] for k in (0, 3, 7))
    assert (adv.adv, adv.band, adv.reasons) == (True, 272 - framing.ADV_PANEL, ("faces_do_not_fit",))
    assert (nvl.adv, nvl.band, nvl.reasons) == (False, 272, ())
    assert (none.adv, none.band, none.reasons) == (False, 272, ())


def test_a_pan_is_the_staged_camera_at_its_start_then_a_tween_after_its_transition() -> None:
    """Ruling W4-R5 item 2: the batch's staged CAMERA at the pan's start; an unstaged CAMERA to its end over its time
    on the move curve, the first op after the transition has ended: past the commit's own WAIT_FX (not another
    command's), or right after the commit. A fixed shot gains nothing; crop with scroll is this same pan."""
    wait_own = ir.op("WAIT_FX", 4, target=int(g.Target.SCENE), flags=0)
    wait_other = ir.op("WAIT_FX", 9, target=int(g.Target.SCENE), flags=0)
    u = unit(obj_set(1, A, staged=True), fade(4), wait_own, msg(5), fade(8), wait_other, msg(10), fade(11), msg(12))
    found, framed = framed_of({"main": u}, ["main"])
    name = {f.shot.index: f.name for f in framed}
    pans = {name[1]: framing.Camera("pan", 10, 80, 2500), name[4]: framing.Camera("pan", 80, 0, 1000)}
    decided = framing.frame(found, {}, {f.shot: f.name for f in framed}, SCREEN, pans)
    out, moved = framing.emit({"main": u}, decided, 272, CURVE, MOVE)
    body = out["main"].body
    kinds = [type(it).__name__ if not isinstance(it, ir.Op) else it.name for it in body]
    assert kinds == [
        "CAMERA", "OBJ_SET", "Batch", "WAIT_FX", "CAMERA", "MSG", "Batch", "CAMERA", "WAIT_FX", "MSG", "Batch", "MSG",
        "END",
    ]  # fmt: skip
    first, second, third = (it for it in body if isinstance(it, ir.Batch))
    assert first.camera is not None and (first.camera["y"], first.camera["time"]) == (10 * 16, 0)
    assert second.camera is not None and second.camera["y"] == 80 * 16
    assert third.camera is not None and third.camera["y"] == 44 * 16  # its hint: a fixed camera
    tween1, tween2 = body[4], body[7]
    assert isinstance(tween1, ir.Op) and isinstance(tween2, ir.Op)
    assert [(t["y"], t["time"], t["curve"], t["flags"], t["scale"]) for t in (tween1, tween2)] == [
        (80 * 16, 2500, MOVE, 0, ONE),
        (0, 1000, MOVE, 0, ONE),
    ]
    # each old item (and the end) starts where the ops inserted before it start
    assert moved["main"] == (0, 2, 3, 4, 6, 7, 9, 10, 11, 12, 13)


def test_a_session_start_takes_an_unstaged_camera_and_a_call_of_its_root_cuts_there() -> None:
    """Ruling W4-R5 item 4: a session's first shot (no batch) starts with an unstaged CAMERA of no time, the first op
    of its root, before the session's first present. A root another unit also calls runs it at the call too, so its
    first shot starts there: unseen while no picture shows (what follows belongs to the root's first shot); a call while
    one shows links the caller's shot and the root's first shot to one camera - one hint from what both show, one
    review group, and the build fails when their cameras differ."""
    face_low = {B.identity: framing.Hints(1280, 960, ((0, 800, 100, 133),), ())}  # canvas lines 300-350
    call = ir.op("CALL", 1, unit=ir.UnitRef("sub"), mode=0)
    again = ir.op("CALL", 7, unit=ir.UnitRef("sub"), mode=0)
    main = unit(call, obj_set(2, A), fade(4), style(5, ADV), msg(6), again)  # ADV text in its batch shot
    sub = unit(obj_set(1, B, obj=1), style(2, NVL), msg(3), ir.op("RET", 4), name="sub")  # NVL text
    units = {"main": main, "sub": sub}
    obs = observer(units, ["main", "sub"])
    names = framing.names(obs.shots, units)
    linked = framing.links(obs.cuts)
    called_in, start = shots.ShotId("main", 2), shots.ShotId("sub", -1)
    assert linked == [(start, called_in)]  # the second call, in main's batch shot while A and B show
    framed = framing.frame(obs.shots, face_low, names, SCREEN, None, linked)
    out, moved = framing.emit(units, framed, 272, CURVE, MOVE)
    by = {f.shot: f for f in framed}
    for root in ("main", "sub"):
        head = out[root].body[0]
        assert isinstance(head, ir.Op) and head.name == "CAMERA" and moved[root][0] == 0
        assert (head["flags"], head["time"], head["y"]) == (0, 0, by[shots.ShotId(root, -1)].camera.y * 16)
    # the first call comes before anything shows: what main's path shows next is sub's first shot's
    assert not by[shots.ShotId("main", -1)].pictures
    assert {x.picture for x in obs.shots[start].seen} == {A.identity, B.identity}
    # linked: one hint from both (the band of the one that shows ADV text, the face low on the canvas a miss there)
    assert by[start].hint == by[called_in].hint and by[start].band == by[called_in].band == 272 - framing.ADV_PANEL
    assert by[called_in].reasons == by[start].reasons == ("faces_do_not_fit",)
    assert framing.link_failures(framed, linked) == []
    grouped = framing.groups(framed, obs.shots, {}, linked)
    assert any(set(x.members) == {by[start].name, by[called_in].name} for x in grouped)
    assert framing.facts(framed, None, grouped, len(linked))["linked_by_a_root_call"] == 1
    apart = {by[called_in].name: framing.Camera("fixed", 0)} | {f.name: f.hint for f in framed if f.shot != called_in}
    redone = framing.frame(obs.shots, face_low, names, SCREEN, apart, linked)
    assert framing.link_failures(redone, linked) == [
        f"framing: shots {by[start].name} and {by[called_in].name} must share one camera (a session root called in the "
        "second while a picture shows starts the first there; framing.json)"
    ]


Step = tuple[str, int | None, int, int, int, int]


def clock(u: ir.Unit, skip: int) -> list[Step]:
    """The unit's steps but the cameras: (op, source offset, frame, its wait's frame, us, its wait's us)."""
    run = tl.Timeline({"main": u}, PACE, {}, skip=skip).run("main")
    return [(s.op, s.src, s.frame, s.end, s.us, s.us_end) for s in run if s.op != "CAMERA"]


def all_pans(u: ir.Unit) -> ir.Unit:
    """The unit with every shot's camera a pan (the session start's included): a tween after every transition."""
    found, framed = framed_of({"main": u}, ["main"])
    pans = {f.name: framing.Camera("pan", 0, 88, 2000) for f in framed}
    decided = framing.frame(found, {}, {f.shot: f.name for f in framed}, SCREEN, pans)
    return framing.emit({"main": u}, decided, 272, CURVE, MOVE)[0]["main"]


def test_the_inserted_cameras_take_no_time() -> None:
    """The emitted cameras (the session start's and the batch's, each with its pan's tween) take no time and leave
    every other step where it was, in normal play and in skip mode (a clickable WAIT's hand-off yield after the pan,
    which crosses a vblank only when the step presents: the camera is no draw of the original's, ruling W4-R6)."""
    clickable = int(g.WaitFlags.CLICKABLE)
    u = unit(
        obj_set(1, A, staged=True), fade(2, time=500),
        ir.op("PAUSE", 2, yields=0, time=5, flags=int(g.PauseFlags.GATED)),
        ir.op("WAIT", 3, time=500, flags=clickable), msg(4),
    )  # fmt: skip
    out = all_pans(u)
    for skip in (0, 1):
        cams = [s for s in tl.Timeline({"main": out}, PACE, {}, skip=skip).run("main") if s.op == "CAMERA"]
        assert len(cams) == 4 and all(c.us == c.us_end and c.frame == c.end for c in cams)  # each with its tween
        assert clock(out, skip) == clock(u, skip)


# Every shot a pan, the session's first included: each place the inserted cameras sit before a wait that a draw
# moves - a session that opens on a clickable WAIT (skip mode: its hand-off yield), a transition followed by its
# command's fixed wait and a clickable WAIT, two transitions back to back, a message after a pan.
PANNED = (
    ir.op("WAIT", 1, time=300, flags=int(g.WaitFlags.CLICKABLE)), obj_set(2, A, staged=True), fade(3, time=500),
    ir.op("PAUSE", 3, yields=0, time=5, flags=int(g.PauseFlags.GATED)),
    ir.op("WAIT", 4, time=500, flags=int(g.WaitFlags.CLICKABLE)), msg(5),
    obj_set(6, B, staged=True), fade(7, time=0), fade(8, time=300),
    ir.op("WAIT", 9, time=100, flags=int(g.WaitFlags.CLICKABLE)), msg(10),
)  # fmt: skip


def test_every_shot_a_pan_moves_no_step_of_the_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling W4-R6: the port camera is no draw of the original's, so a unit whose every shot pans runs every other
    step on the frames and times it runs without cameras, in normal play and in skip mode (the whole game measured
    0 of 128 units moved). Seeded: the camera counted as a draw (`draws = "op"`, the spec before W4-R6) moves it."""
    u = unit(*PANNED)
    panned = all_pans(u)
    assert sum(1 for o in panned.ops() if o.name == "CAMERA") == 8  # the start's and three batches', each tweened
    for skip in (0, 1):
        assert clock(panned, skip) == clock(u, skip), f"a camera moved the clock (skip {skip})"
    monkeypatch.setattr(tl, "DRAWS", tl.DRAWS | {"CAMERA"})
    assert clock(panned, 1) != clock(u, 1)  # the seed: counted as a draw, a camera moves a wait


def test_inserted_ops_never_rename_a_shot() -> None:
    """Ruling W4-R5 item 3: a shot opened by a source command's transition is named by its offset (`-2` for that
    command's second); one no source command made, by the last source-command op before it and its ordinal among the
    shot openings after that op (`head` before the unit's first); the session's start `start`. Converter ops inserted
    anywhere - cameras, preloads - and the emitted cameras themselves change no name."""
    body: tuple[ir.Item, ...] = (
        fade(None), obj_set(1, A), msg(2),  # head.1
        ir.op("WAIT", 0x10, time=10, flags=0),
        fade(0x20), msg(0x21), fade(None), msg(0x22), fade(None), msg(0x23),  # 20, 21.1, 22.1
        fade(None), fade(None),  # 23.1, 23.2
        fade(0x40), fade(0x40),  # 40, 40-2
        ir.Batch(ir.op("COMMIT_NOW", None, flags=0, tail=0)),  # opens no shot, names nothing
        fade(None), msg(0x50),  # 40.1
    )  # fmt: skip
    u = unit(*body)
    found = observe({"main": u}, ["main"])
    names = framing.names(found, {"main": u})
    h = f"{u.file_hash:016x}-"
    order = [names[s] for s in sorted(found)]
    assert order == [h + t for t in ("start", "head.1", "20", "21.1", "22.1", "23.1", "23.2", "40", "40-2", "40.1")]
    assert all(profile_schema.SHOT.match(n) for n in order)

    def inserted(at: int) -> ir.Unit:
        extra = (
            ir.op("CAMERA", None, y=0, scale=ONE, time=500, curve=MOVE, flags=0),
            ir.op("PRELOAD", None, asset=B, deadline=0, flags=0),
        )
        return unit(*body[:at], *extra, *body[at:])

    for at in range(len(body) + 1):
        v = inserted(at)
        got = observe({"main": v}, ["main"])
        assert [framing.names(got, {"main": v})[s] for s in sorted(got)] == order, at
    framed = framing.frame(found, {}, names, SCREEN, {n: framing.Camera("pan", 0, 88, 500) for n in order})
    emitted = framing.emit({"main": u}, framed, 272, CURVE, MOVE)[0]
    got = observe(emitted, ["main"])
    assert [framing.names(got, emitted)[s] for s in sorted(got)] == order


def test_the_review_groups_shots_that_show_the_same_composition_in_the_pages_order() -> None:
    """Ruling W4-R5 item 5: shots whose key frames show the same composition, which show the same pictures at the same
    placements and use the same band, form one group (one decision); groups come by category (faces that do not fit,
    text, no face, fitting), the no-face ones event and special CGs first (`ranks`), then the larger; the facts carry
    the counts."""
    face = {B.identity: framing.Hints(100, 100, ((0, 0, 10, 10),), ())}
    u = unit(
        fade(1), obj_set(2, A), msg(3),  # no face (A), ADV
        fade(4), obj_set(5, A), msg(6),  # the same: one group with the first
        fade(7), obj_set(8, A), style(9, NVL), msg(10),  # the same picture, another band: its own group
        fade(11), obj_set(12, A, y=160), style(13, ADV), msg(14),  # another placement: its own group
        fade(15), obj_set(16, B), msg(17),  # a face that fits
    )  # fmt: skip
    found, framed = framed_of({"main": u}, ["main"], face)
    idx = by_index(framed)
    ranks = dict.fromkeys(found, 2) | {idx[10].shot: 0}  # the moved picture's shot shows a CG
    grouped = framing.groups(framed, found, ranks)
    members = [tuple(sorted(idx[k].name for k in ks)) for ks in ((10,), (0, 3), (6,), (14,), (-1,))]
    assert [(x.category, x.rank, x.members) for x in grouped] == [
        ("no_face", 0, members[0]),
        ("no_face", 2, members[1]),  # the larger group first
        ("no_face", 2, members[2]),
        ("fitting", 0, members[3]),
        ("fitting", 0, members[4]),  # the session start: nothing shown yet
    ]
    assert len({x.id for x in grouped}) == 5
    facts = framing.facts(framed, None, grouped)
    assert facts["groups"] == {"total": 5, "faces_do_not_fit": 0, "text": 0, "no_face": 3, "fitting": 2}
    assert facts["grouped_shots"] == {"faces_do_not_fit": 0, "text": 0, "no_face": 4, "fitting": 2}


def test_two_compositions_never_share_a_group_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """A group's id is a hash of what its shots show; two different compositions that hash alike fail the pass rather
    than merge two groups' decisions (seeded: every hash equal)."""
    u = unit(fade(1), obj_set(2, A), msg(3), fade(4), obj_set(5, B), msg(6))
    found, framed = framed_of({"main": u}, ["main"])
    assert len(framing.groups(framed, found, {})) == 3
    monkeypatch.setattr(framing, "fnv1a64", lambda data: 7)
    with pytest.raises(framing.FramingError, match="share the group id"):
        framing.groups(framed, found, {})


@dataclass(frozen=True)
class _Entry:
    category: str


@dataclass(frozen=True)
class _Resolver:
    by_key: dict[str, _Entry]


def test_the_no_face_rank_puts_event_and_special_cgs_before_backgrounds() -> None:
    """`cli.framing.ranks`: a shot showing an event or special CG (itself or as a source of a derived asset) ranks 0,
    one showing only backgrounds 2, any other 1 (a sprite, a shot showing nothing)."""
    cg, bg, sprite = (ir.AssetRef(f"src:p/{n}:{'0' * 16}") for n in ("cg", "bg", "sp"))
    derived = ir.AssetRef(f"flipbook:2,100:{cg.identity}")
    cats = {cg.identity: "event_cg", bg.identity: "background", sprite.identity: "sprite"}
    resolver = _Resolver({k: _Entry(c) for k, c in cats.items()})

    def shot(*pictures: ir.AssetRef) -> shots.Shot:
        sh = shots.Shot()
        sh.seen = {shots.Seen(p.identity, None, shots.IDENTITY, shots.IDENTITY) for p in pictures}
        return sh

    content = {shots.ShotId("u", k): shot(*ps) for k, ps in enumerate(((derived, bg), (bg,), (sprite, bg), ()))}
    got = cli_framing.ranks(content, resolver)  # type: ignore[arg-type]
    assert [got[shots.ShotId("u", k)] for k in range(4)] == [0, 2, 1, 1]
