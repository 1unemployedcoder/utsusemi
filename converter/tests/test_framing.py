# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 5 (decisions D3 and D4 of wave 4): the shots on every path of the whole-game replay (utsusemi.ir.shots) -
their boundaries per commit kind, a transition's clear, what each shows (a sprite a COMMIT_NOW shows mid-shot
included) -, the camera of each (utsusemi.ir.framing) -
the union rule, the band above the bottom window, a shot whose faces cannot share one window recorded for review,
no face, text -, the `CAMERA` op staged in its transition's batch (INV-SCR-10: it applies with the batch, and the
clock's timing is unchanged), and the owner's decisions (framing.json): their schema, the atomic write, and the build's
failure once they exist and a shot has none."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest

from utsusemi.bgi import decisions, profile_schema
from utsusemi.bgi import hints as bgi_hints
from utsusemi.cli import framing as cli_framing
from utsusemi.gen import ops as g
from utsusemi.ir import framing, replay, shots
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl
from utsusemi.ir.placement import Place

ONE = 1 << 16
A, B, C = (ir.AssetRef(f"src:p/{n}:{'0' * 16}") for n in "abc")
CURVE = ir.CurveRef("c")
PACE = tl.Pacing({}, Fraction(45))


SCREEN = (480, 272)


def obj_set(n: int, asset: ir.AssetRef, y: int = 0, obj: int = 0, key: int = 16, staged: bool = False) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=asset, x=0, y=y, scale=ONE, angle=0, origin_x=0, origin_y=0, opacity=255,
        key=key, blend=0, fade=0, flags=int(g.ObjFlags.STAGED) if staged else 0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def fade(n: int, clear_below: int) -> ir.Batch:
    return ir.Batch(ir.op("COMMIT_FADE", n, time=0, curve=CURVE, clear_below=clear_below, frees=0, lead=0))


def walk(*body: ir.Item) -> tuple[dict[shots.ShotId, shots.Shot], ir.Unit]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    obs = shots.Observer({"main": u.body}, ["main"], {})
    replay.explore({"main": u}, ["main"], {}, obs)
    return obs.shots, u


def pictures(shot: shots.Shot) -> set[str]:
    return {s.picture for s in shot.seen}


def test_a_shot_runs_between_full_screen_transitions_of_every_commit_kind() -> None:
    """COMMIT_FADE, COMMIT_RULE and COMMIT_MOVE with a clear open a shot; a commit that clears nothing and COMMIT_NOW
    (a plain op, as the lowering emits it) apply their batch inside the shot. Before the first full-screen transition
    the session's own shot."""
    rule = ir.Batch(ir.op("COMMIT_RULE", 3, mask=C, time=0, curve=CURVE, soft=0, clear_below=1, frees=0, lead=0))
    move = ir.Batch(
        ir.op("COMMIT_MOVE", 5, mode=0, time=0, curve=CURVE, scale=0, hold=0, clear_below=1, frees=0, lead=0)
    )
    now = ir.op("COMMIT_NOW", 6, flags=0, tail=0)
    found, _ = walk(obj_set(1, A), fade(2, 1), rule, fade(4, 0), move, now)
    assert sorted(found) == [shots.ShotId("main", k) for k in (-1, 1, 2, 4)]


def test_a_transition_frees_the_objects_below_its_clear_and_applies_its_staged_set_ups() -> None:
    found, _ = walk(
        obj_set(1, A, key=5), obj_set(2, B, obj=1, key=200), obj_set(3, C, obj=2, staged=True), fade(4, 100)
    )
    shot = found[shots.ShotId("main", 3)]
    assert pictures(shot) == {"src:p/b:" + "0" * 16, "src:p/c:" + "0" * 16}  # A was below the clear


def test_every_path_of_a_choice_adds_what_it_shows_to_the_shot() -> None:
    waits = dict.fromkeys(
        ("open_yields", "fade", "lead", "tail", "show_fade", "show_lead", "show_tail", "options_fade", "options_lead",
         "options_tail", "close_hold", "close_tail"),
        0,
    )  # fmt: skip
    choice = ir.op(
        "CHOICE", 2, count=2, dst=ir.Val(g.ValKind.LWORK, 1), options=(ir.TextRef("o1"), ir.TextRef("o2")), **waits
    )
    body = (
        fade(1, 1),
        choice,
        ir.op("JUMP_IF", 3, a=ir.Val(g.ValKind.LWORK, 1), cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("two")),
        obj_set(4, A),
        ir.op("JUMP", 5, target=ir.LabelRef("end")),
        ir.Label("two"),
        obj_set(6, B),
        ir.Label("end"),
    )
    found, _ = walk(*body)
    assert pictures(found[shots.ShotId("main", 0)]) == {A.identity, B.identity}


def span(top: int, bottom: int) -> framing.Span:
    return Fraction(top), Fraction(bottom)


def test_the_hint_centres_the_union_of_faces_and_text_in_the_band() -> None:
    """The union fits: centred in the band and clamped to the canvas (0..88); the bottom window's panel leaves a band
    of 196 lines above it."""
    assert framing.choose([span(100, 140), span(150, 200)], [], 272, 272) == (14, ())
    assert framing.choose([span(10, 40)], [], 272, 272) == (0, ())
    assert framing.choose([span(300, 350)], [], 272, 272) == (88, ())
    assert framing.choose([span(100, 140)], [span(240, 260)], 196, 272) == (82, ())
    assert framing.choose([], [], 196, 272) == (44, ())
    # low on the canvas: the band above the bottom window cannot reach it, a miss though the union is short
    assert framing.choose([span(300, 350)], [], 196, 272) == (88, ("faces_do_not_fit",))
    # a union exactly the band's height: the one offset that holds it
    assert framing.choose([span(40, 236)], [], 196, 272) == (40, ())


def test_faces_that_cannot_share_one_window_keep_the_most_and_are_recorded() -> None:
    """Three faces over 330 lines: no window holds all; the one keeping two whole wins, the miss recorded."""
    faces = [span(0, 40), span(150, 190), span(290, 330)]
    y, misses = framing.choose(faces, [], 196, 272)
    assert misses == ("faces_do_not_fit",)
    assert sum(1 for t, b in faces if t >= y and b <= y + 196) == 2
    _, misses = framing.choose([span(50, 90)], [span(0, 20), span(300, 330)], 272, 272)
    assert misses == ("text_does_not_fit",)


def test_a_face_on_an_object_and_on_the_background_is_carried_onto_the_canvas() -> None:
    """A source pixel is 3/8 canvas px; an object's anchor and origin and scale place it; the background shows its
    centre at the canvas centre (a 960-line picture: canvas lines as source lines x 3/8)."""
    h = framing.Hints(1280, 960, ((0, 160, 100, 160),), ())
    on_obj = shots.Seen("p", Place(0, 80 * 16, 2 * ONE, 0, 0, 0), shots.IDENTITY, shots.IDENTITY)
    assert framing._span(h.faces[0], on_obj, h) == (Fraction(80 + 120), Fraction(80 + 240))
    on_bg = shots.Seen("p", None, shots.IDENTITY, shots.IDENTITY)
    assert framing._span(h.faces[0], on_bg, h) == (Fraction(60), Fraction(120))
    zoomed = shots.Seen("p", None, (None, 0, ONE, 2 * ONE), shots.IDENTITY)  # its top shown at the centre, doubled
    assert framing._span(h.faces[0], zoomed, h) == (Fraction(180 + 120), Fraction(180 + 240))


def test_a_zoom_of_the_background_is_seen_at_its_scale_not_its_reciprocal() -> None:
    """XFORM's scale operands are the scales themselves; `scale_reciprocal` only lerps them as their reciprocals
    (spec/bytecode.toml `xform_flags`), so a zoom to twice shows the background at twice."""
    bg = ir.op("BG_FADE", 1, asset=A, time=0, curve=CURVE)
    zoom = ir.op(
        "XFORM", 2, target=int(g.Target.BACKGROUND), x=0, y=0, scale=2 * ONE, scale_y=2 * ONE, time=100,
        curve_move=CURVE, curve_scale=CURVE, flags=int(g.XformFlags.SCALE_RECIPROCAL),
    )  # fmt: skip
    found, _ = walk(bg, zoom)
    xforms = {s.bg_xform for s in found[shots.ShotId("main", -1)].seen}
    assert xforms == {shots.IDENTITY, (0, 0, 2 * ONE, 2 * ONE)}


def frame_one(*body: ir.Item, hints: dict[str, framing.Hints] | None = None) -> tuple[framing.Framed, ...]:
    found, u = walk(*body)
    names = framing.names(found, {"main": u})
    return framing.frame(found, hints or {}, names, SCREEN, None)


def test_shots_are_listed_for_no_face_and_for_text() -> None:
    framed = {
        f.shot.index: f
        for f in frame_one(
            fade(1, 1),
            obj_set(2, A),
            fade(3, 1),
            obj_set(4, B),
            hints={B.identity: framing.Hints(10, 10, (), ((0, 0, 4, 4),))},
        )
    }
    assert framed[0].reasons == ("no_face",)
    assert framed[2].reasons == ("text",)


def test_the_camera_is_staged_in_its_transition_batch_and_changes_no_timing() -> None:
    """INV-SCR-10: the shot's CAMERA sits in the slot of its transition's batch, staged, so it applies with the batch
    (frame k + 1 of the commit protocol); the clock runs the unit with it on exactly the frames it ran without it,
    the CAMERA on its commit's frame."""
    body = (obj_set(1, A), fade(2, 1), obj_set(3, B), ir.op("WAIT", 4, time=100, flags=0), fade(5, 1))
    found, u = walk(*body)
    framed = framing.frame(found, {}, framing.names(found, {"main": u}), SCREEN, None)
    with_cam = framing.emit({"main": u}, framed, 272, CURVE, CURVE)[0]["main"]
    batches = [it for it in with_cam.body if isinstance(it, ir.Batch)]
    assert all(b.camera is not None and b.camera["flags"] == g.CameraFlags.STAGED for b in batches)
    assert [b.camera["y"] for b in batches if b.camera is not None] == [44 * 16, 44 * 16]
    before = [(s.op, s.frame, s.end, s.us, s.us_end) for s in tl.Timeline({"main": u}, PACE, {}).run("main")]
    after = [(s.op, s.frame, s.end, s.us, s.us_end) for s in tl.Timeline({"main": with_cam}, PACE, {}).run("main")]
    assert [x for x in after if x[0] != "CAMERA"] == before
    commits = [x for x in after if x[0] == "COMMIT_FADE"]
    start, *cams = [x for x in after if x[0] == "CAMERA"]  # the first: the session start's (test_framing_emit)
    assert [c[1] for c in cams] == [c[1] for c in commits] and all(c[3] == c[4] for c in (start, *cams))


def test_once_decisions_exist_a_shot_without_one_fails_the_build() -> None:
    """Every shot the build places a camera for (each batch's, the session start's) needs the owner's camera once
    framing.json exists; a decision naming a shot the IR does not have, or whose window leaves the canvas, fails."""
    framed = frame_one(fade(1, 1), obj_set(2, A), fade(3, 1))
    assert framing.decision_failures(framed, None, 272) == []
    names = [f.name for f in framed]
    bad = framing.decision_failures(framed, {names[0]: framing.Camera("fixed", 10)}, 272)
    assert bad == [f"framing: shot {n} has no approved camera (framing.json)" for n in names[1:]]
    every = {n: framing.Camera("fixed", 0) for n in names}
    assert framing.decision_failures(framed, every, 272) == []
    stale = every | {"0123456789abcdef-ff": framing.Camera("fixed", 0)}
    assert framing.decision_failures(framed, stale, 272) == [
        "framing: framing.json decides shot 0123456789abcdef-ff, which the IR does not have"
    ]
    outside = every | {names[0]: framing.Camera("pan", 0, 89, 1000)}
    assert framing.decision_failures(framed, outside, 272) == [
        f"framing: framing.json's camera of shot {names[0]} leaves the canvas (offsets 0..88)"
    ]
    for top in (framing.Camera("fixed", 89), framing.Camera("pan", 89, 0, 1000), framing.Camera("fixed", -1)):
        got = framing.decision_failures(framed, every | {names[0]: top}, 272)
        assert got == [f"framing: framing.json's camera of shot {names[0]} leaves the canvas (offsets 0..88)"], (
            f"F1: a decision whose window top {top.y} lies off the canvas fails the build, got {got}"
        )


class _Entry:
    category = "sprite"


class _Resolver:
    def __init__(self) -> None:
        self.by_key = {A.identity: _Entry()}


class _Screen:
    def screen(self) -> tuple[int, int]:
        return SCREEN


def test_pass_5_fails_where_the_profiles_hints_table_does_not_cover_the_shown_pictures(tmp_path: Path) -> None:
    """The critic's blind class F2 (record 220): pass 5 checks the profile's hints table against the pictures the IR
    shows, so a profile without one (or one of another IR) fails the build before any camera is placed from it."""
    from utsusemi.bgi import lower
    from utsusemi.ir.layout import UnitLayout

    u = ir.Unit("main", "0123456789abcdef", (fade(1, 1), obj_set(2, A), ir.op("END", 99)))
    game = lower.Game({"main": lower.Lowered(u, (), (), {}, (), (), {}, {})}, (), (), roots=("main",))
    (tmp_path / "profile").mkdir()
    _, _, bad = cli_framing.run(
        game,
        {"main": UnitLayout(u, (), (), {})},
        _Resolver(),  # type: ignore[arg-type]
        _Screen(),  # type: ignore[arg-type]
        tmp_path,
        tmp_path / "profile",
    )
    assert any("no hints table" in b for b in bad), f"F2: pass 5 must check the hints table's coverage, got {bad}"


def test_a_decision_replaces_the_hint_and_fit_scales_the_canvas_to_the_screen() -> None:
    framed = frame_one(fade(1, 1), obj_set(2, A))
    decided = framing.frame(*_again(framed), {framed[0].name: framing.Camera("fit", 0)})
    cam = framing.camera_op(decided[0].camera, 272, CURVE)
    assert (cam["y"], cam["scale"]) == (0, (272 << 16) // 360)
    with pytest.raises(framing.FramingError, match="pan"):
        framing.pan_op(framing.Camera("pan", 0, 88, 0), 272, CURVE)  # no time: a jump, not a pan


def _again(
    framed: tuple[framing.Framed, ...],
) -> tuple[dict[shots.ShotId, shots.Shot], dict[str, framing.Hints], dict[shots.ShotId, str], tuple[int, int]]:
    found, u = walk(fade(1, 1), obj_set(2, A))
    return found, {}, framing.names(found, {"main": u}), SCREEN


def test_the_decisions_table_is_ids_and_numbers_written_whole(tmp_path: Path) -> None:
    ds = {
        "0123456789abcdef-1a": framing.Camera("fixed", 40),
        "0123456789abcdef-1a.2": framing.Camera("fixed", 20),
        "0123456789abcdef-head.1": framing.Camera("fit", 0),
        "0123456789abcdef-start": framing.Camera("pan", 0, 88, 2500),
    }
    decisions.write(ds, tmp_path, {"0123456789abcdef-1a.2"})
    assert decisions.read(tmp_path) == ds
    assert decisions.read_full(tmp_path) == (ds, frozenset({"0123456789abcdef-1a.2"}))
    assert not (tmp_path / "framing.json.part").exists()
    doc = decisions.document(ds)
    assert profile_schema.validate("framing.json", doc) == []
    for row in (
        ["0123456789abcdef-1a", "fit", 40, None, None, False],  # a fit's top is 0
        ["0123456789abcdef-1a", "pan", 0, 88, None, False],  # a pan without its time
        ["0123456789abcdef-1a", "pan", 0, 88, 0, False],  # a pan of no time: a jump
        ["my scene", "fixed", 0, None, None, False],  # not a shot's name
        ["0123456789abcdef-1a.", "fixed", 0, None, None, False],  # an ordinal without its number
        ["0123456789abcdef-1a", "fixed", 400, None, None, False],  # below the canvas
        ["0123456789abcdef-1a", "fixed", 0, None, None, 1],  # `override` is a boolean
        ["0123456789abcdef-1a", "fixed", 0, None, None],  # the override column missing
    ):
        assert profile_schema.validate("framing.json", {**doc, "rows": [row]}) != []
    with pytest.raises(decisions.DecisionsError):
        decisions.write({"0123456789abcdef-1a": framing.Camera("fit", 3)}, tmp_path)
    assert decisions.read(tmp_path) == ds  # a refused write leaves the table as it was


def test_a_sprite_a_commit_now_shows_mid_shot_brings_its_face_to_its_own_shot() -> None:
    """COMMIT_NOW applies the staged batch where it stands (its doc), so a bust-shot staged and committed mid-shot is
    seen in that shot - its face reaches the shot's hint, its key frame and its review group - and a later
    transition that clears it does not carry it into the next shot (red first: the observer as part A built it
    followed only the transitions' batches, ruling W4-R11)."""
    h = {A.identity: framing.Hints(1280, 960, ((0, 160, 100, 160),), ())}
    msg = ir.op("MSG", 5, reveal_end=ir.imm(3), voice=None, auto_bytes=10, flags=0, pages=1)
    body = (
        fade(1, 1),
        obj_set(2, A, staged=True),  # key 16
        ir.op("COMMIT_NOW", 3, flags=int(g.CommitFlags.WAIT), tail=0),  # a plain op, as the lowering emits it
        ir.op("WAIT", 4, time=100, flags=0),
        msg,
        fade(6, 100),  # frees the sprite (key 16 < 100)
    )
    found, u = walk(*body)
    first, second = found[shots.ShotId("main", 0)], found[shots.ShotId("main", 5)]
    assert pictures(first) == {A.identity} and pictures(second) == set()
    assert first.key_frame is not None and [o.picture for o in first.key_frame.objects] == [A.identity]
    framed = {f.shot.index: f for f in framing.frame(found, h, framing.names(found, {"main": u}), SCREEN, None)}
    assert framed[0].faces == ((Fraction(60), Fraction(120)),) and framed[0].reasons == ()
    assert framed[5].faces == () and not framed[5].pictures


def test_a_converter_made_picture_takes_its_sources_boxes_through_its_kinds_geometry() -> None:
    """Ruling W4-R13: a baked masked sprite keeps its picture's frame (the same boxes); a flipbook of 4 patterns 100
    wide shows each in a frame one pattern wide, so a box across patterns 0 and 1 and one inside pattern 3 become their
    parts in each pattern's frame; a frame sequence and a source picture without a row (outside the still classes)
    keep no hint and are named in the facts by kind, with their key hashes."""
    pic, mask, other = (f"src:p/{n}:{'0' * 16}" for n in ("pic", "mask", "seq"))
    table = {bgi_hints.key_hash(pic): framing.Hints(400, 300, ((80, 10, 40, 50), (310, 20, 20, 20)), ((0, 0, 400, 8),))}
    bake, book, seq = f"bake-mask:5,6:{pic},{mask}", f"flipbook:4,100:{pic}", f"frames::{pic}"
    assert bgi_hints.shown_hints(bake, table) == table[bgi_hints.key_hash(pic)]
    flip = bgi_hints.shown_hints(book, table)
    assert flip == framing.Hints(100, 300, ((0, 10, 20, 50), (10, 20, 20, 20), (80, 10, 20, 50)), ((0, 0, 100, 8),))
    assert bgi_hints.shown_hints(seq, table) == "frames" and bgi_hints.shown_hints(other, table) == "other_class"
    got, facts = cli_framing.picture_hints({pic, bake, book, seq, other}, table)
    assert set(got) == {pic, bake, book}
    assert facts == {
        "derived_hinted": {"bake-mask": 1, "flipbook": 1},
        "unhinted": {
            "frames": {"pictures": 1, "assets": [bgi_hints.key_hash(seq)]},
            "other_class": {"pictures": 1, "assets": [bgi_hints.key_hash(other)]},
        },
    }


def test_a_staged_particle_removal_in_a_transition_shows_no_picture() -> None:
    """A staged change that is not an object's (the particle layer's removal) waits for its batch like the others
    and adds no picture to the shot."""
    off = ir.op("PARTICLES_OFF", 2, time=0, flags=int(g.ObjFlags.STAGED))
    found, _ = walk(obj_set(1, A, key=200), off, fade(3, 100))
    assert pictures(found[shots.ShotId("main", 2)]) == {A.identity}
