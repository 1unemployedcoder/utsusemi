# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The gallery's definition (utsusemi.bgi.gallery; ui.md section 2 Gallery, ADR-0076): the list files evaluated
statically (their stores and 0x139, 0x13a, 0x13c), the commands that show each picture (the seen registry's bits the
runtime reads), the viewer pictures, the scene replays' units and gflags, the music room's tracks; and the lowered
game keeping what the title needs (its extra root, the lists) through the settling replay."""

from __future__ import annotations

import pytest

from test_lower import RES, TABLE, Asm
from utsusemi.bgi import gallery, lower, program
from utsusemi.bgi.profiles.subahibi import interface as pi
from utsusemi.bgi.profiles.subahibi import procedures
from utsusemi.bgi.resolve import Entry, Resolver
from utsusemi.common import name_hash
from utsusemi.ir import model as ir
from utsusemi.ir import plan

C, T, L, A = program.Const, program.Text, program.Load, program.LocalAddr


def store(at: int, slot: int, off: int, v: program.Expr) -> program.Store:
    return program.Store(at, A(slot, off), v)


def cg_list() -> program.Program:
    """Two entries on page 0 as the copy's CG list writes them: the slot word counted up, the names array refilled."""
    st: list[program.Statement] = [store(0, 1, 0, C(0)), store(4, 2, 0, C(0))]  # page word, slot word
    st += [store(8, 3, 0, T("ev01a")), store(12, 3, 4, T("ev01b"))]
    st += [program.Call(16, gallery.SEEN, (A(4, 0), C(2), A(3, 0)))]
    st += [program.Call(20, gallery.CG, (L(A(1, 0)), L(A(2, 0)), T("th01"), C(0), C(2), A(3, 0), A(4, 0)))]
    st += [store(24, 2, 0, program.Binary("add", L(A(2, 0)), C(1)))]
    st += [store(28, 3, 0, T("ev02a"))]
    st += [program.Call(32, gallery.CG, (L(A(1, 0)), L(A(2, 0)), T("th02"), C(0), C(1), A(3, 0), A(4, 0)))]
    return program.Program((*st, program.Return(36)), frozenset(), 8, ())


def test_red_the_cg_list_evaluates_to_its_entries_with_their_pictures_in_order() -> None:
    """ADR-0076: the stores followed and 0x139 evaluated (7984b8d75d0e287d:358-388): page and slot from the words, the
    array's first `count` names; 0x13c (the seen check) is the runtime's."""
    cg, replay = gallery.evaluate(cg_list(), "f")
    assert replay == []
    assert cg == [
        gallery.CgEntry(0, 0, "th01", ("ev01a", "ev01b")),
        gallery.CgEntry(0, 1, "th02", ("ev02a",)),
    ], "the entries, their slots or their pictures are not the list's"


def test_red_a_replay_entry_takes_its_global_flag_and_a_computed_one_fails() -> None:
    """0x13a (7984b8d75d0e287d:390-413): page, slot, thumbnail, the scene's file and a global flag's read as its
    validity; any other validity is not evaluated (ADR-0076: revisit if a registration depends on other state)."""
    ok = program.Program(
        (program.Call(0, gallery.REPLAY, (C(1), C(3), T("rp"), T("scene_a"), program.Read(0x0E7, 151, 0))),),
        frozenset(),
        0,
        (),
    )
    _, replay = gallery.evaluate(ok, "f")
    assert replay == [gallery.ReplayEntry(1, 3, "rp", "scene_a", 151)], "the replay's gflag is not its read's"
    bad = program.Program(
        (program.Call(0, gallery.REPLAY, (C(1), C(3), T("rp"), T("scene_a"), C(1))),), frozenset(), 0, ()
    )
    with pytest.raises(gallery.GalleryError, match="global flag"):
        gallery.evaluate(bad, "f")


def test_red_a_list_with_a_branch_or_an_entry_twice_fails() -> None:
    """A list that is not straight-line code is not evaluated, and two entries at one place are refused."""
    branchy = program.Program((program.Branch(0, C(1), 8, True),), frozenset({8}), 0, ())
    with pytest.raises(gallery.GalleryError, match="does not evaluate"):
        gallery.evaluate(branchy, "f")
    twice = [gallery.CgEntry(0, 1, "a", ()), gallery.CgEntry(0, 1, "b", ())]
    with pytest.raises(gallery.GalleryError, match="twice"):
        gallery._placed(twice, gallery.CG_SLOTS, "CG")


GROUP = "galgrp"
GAL = (
    Entry("sys.arc", "th01", (GROUP,), "ui", "", "src:sys.arc/th01:0000000000000101", 564, 140),
    Entry("sys.arc", "th02", (GROUP,), "ui", "", "src:sys.arc/th02:0000000000000102", 564, 140),
    Entry("sys.arc", "rp", (GROUP,), "ui", "", "src:sys.arc/rp:0000000000000103", 783, 195),
    Entry("cg.arc", "ev01a", (GROUP, "cggrp"), "cg", "", "src:cg.arc/ev01a:0000000000000201", 1280, 960),
    Entry("cg.arc", "ev01b", (GROUP, "cggrp"), "cg", "", "src:cg.arc/ev01b:0000000000000202", 1280, 960),
    Entry("cg.arc", "ev02a", (GROUP, "cggrp"), "cg", "", "src:cg.arc/ev02a:0000000000000203", 1280, 1400),
    Entry("bgm.arc", "m01", ("bgm",), "bgm", "", "src:bgm.arc/m01:0000000000000301"),  # the inventory's category
)


def _units() -> dict[str, ir.Unit]:
    a, b, c = (ir.AssetRef(k.key) for k in GAL[3:6])
    main = ir.Unit(
        "main",
        "0123456789abcdef",
        (
            ir.op("PRELOAD", 4, asset=b, deadline=0, flags=0),  # names ev01b ahead: shows nothing
            ir.op("BG_SET", 16, asset=a),
            ir.op("BG_SET", 40, asset=a),
            ir.op("END", 99),
        ),
    )
    lib = ir.Unit("scene_a", "0123456789abcdef", (ir.op("BG_SET", 8, asset=c), ir.op("END", 12)))
    return {"main": main, "scene_a": lib}


def test_red_each_picture_is_seen_by_the_commands_that_show_it_and_a_preload_shows_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The original's seen names are filled by the scene commands' picture loads (20248512667d12f9:284, :832): a picture
    is unlocked by any original command whose op shows it (its seen bit, ADR-0075), never by a preload naming it; the
    viewer picture is the gallery group's entry at canvas scale (`gallery::<key>`); a scene replay names its unit."""
    monkeypatch.setattr(pi, "GALLERY_GROUP", name_hash(GROUP))
    monkeypatch.setattr(pi, "MUSIC_GROUP", name_hash("bgm"))
    monkeypatch.setattr(pi, "MUSIC_TRACKS", (name_hash("m01"),))
    res = Resolver.build(GAL, ())
    found = gallery.Lists(
        (gallery.CgEntry(0, 0, "th01", ("ev01a", "ev01b", "ev99")), gallery.CgEntry(0, 1, "th02", ("EV02A",))),
        (gallery.ReplayEntry(0, 0, "rp", "Scene_A", 150),),
    )
    g = gallery.definition(found, _units(), res)
    assert g is not None
    first, second = g.entries
    assert first.thumb == GAL[0].key and second.thumb == GAL[1].key
    assert len(first.contents) == 2, "a picture the gallery's group lacks is left out (the viewer cannot load it)"
    assert [c.sites for c in first.contents] == [(("main", 16), ("main", 40)), ()], "a picture's showing commands"
    assert second.contents[0].sites == (("scene_a", 8),), "a picture shown by a library unit's command"
    assert first.contents[0].picture == f"gallery::{GAL[3].key}", "the viewer picture is not the source at canvas scale"
    assert g.replays == (plan.GalleryReplay(0, 0, GAL[2].key, "scene_a", 150),)
    assert g.tracks == (GAL[6].key,) and g.open_flag == pi.GALLERY_FLAG and g.music_flags == pi.MUSIC_FLAGS
    assert gallery.facts(g)["pictures_never_shown"] == 1


def test_red_a_replay_of_no_unit_and_a_missing_track_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pi, "GALLERY_GROUP", name_hash(GROUP))
    monkeypatch.setattr(pi, "MUSIC_GROUP", name_hash("bgm"))
    monkeypatch.setattr(pi, "MUSIC_TRACKS", (name_hash("m01"),))
    res = Resolver.build(GAL, ())
    with pytest.raises(gallery.GalleryError, match="no unit"):
        gallery.definition(gallery.Lists((), (gallery.ReplayEntry(0, 0, "rp", "nowhere", 150),)), _units(), res)
    monkeypatch.setattr(pi, "MUSIC_TRACKS", (name_hash("m02"),))
    with pytest.raises(gallery.GalleryError, match="music room"):
        gallery.definition(gallery.Lists((gallery.CgEntry(0, 0, "th01", ()),)), _units(), res)


def _main() -> bytes:
    return Asm().call(0x0F4).build()


def _replays() -> bytes:
    """0x13a(0, 2, "rp", "extra_1", gflag(7)): the arguments pushed right to left."""
    a = Asm()
    a.line().push(7).t(0x0E7).s("extra_1").s("rp").push(2).push(0).t(0x13A)
    return a.build()


def test_the_thumbnails_are_named_by_the_lists_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """The labels of what the gallery draws, read from the copy's list files without lowering it (the picture-review
    page: no choice of a picture changes a thumbnail); a file that is no list is not read."""
    monkeypatch.setattr(pi, "REPLAY_LIST", name_hash("replays"))
    table = {**TABLE, 0x13A: program.Signature(5, 0)}
    got = gallery.thumbnails([("main", b"not a scenario"), ("replays", _replays())], table)
    assert got == {(pi.GALLERY_GROUP, name_hash("rp"))}


def test_red_the_settled_game_keeps_the_gallerys_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    """ADR-0076: the whole-game replay's second lowering builds the game again; the gallery's lists must survive it
    (the title's extra root's own test: test_lower_clear's settled-game test)."""
    monkeypatch.setattr(procedures, "TITLE_EXTRA_FILE", name_hash("extra_1"))
    monkeypatch.setattr(pi, "REPLAY_LIST", name_hash("replays"))
    files = [("main", _main()), ("extra_1", _main()), ("replays", _replays())]
    table = {**TABLE, 0x13A: program.Signature(5, 0)}
    revs = {n: "0123456789abcdef" for n, _ in files}
    game = lower.lower_game(files, table, RES, revs)
    assert [(r.page, r.slot, r.scene) for r in game.gallery.replay] == [(0, 2, "extra_1")], "the lists were lost"
