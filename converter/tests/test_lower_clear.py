# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The scene clear of the full-screen transitions (ruling W3-R20): the object replay frees the slots and sprites
below priority 32, a transition with a new background creates the staged set-ups and drops the other changes, one
without keeps them; the lowering passes `clear_below`, lowers a set-up that a transition creates as an OBJ_SET at its
end placement without a fade, a picture change that meets an empty slot on some path with `only_shown`; the timeline
frees the objects below the bound and drops their staged changes but OBJ_SET (synthetic token streams and IR)."""

from __future__ import annotations

from fractions import Fraction

import pytest

from test_lower import ADDR as LABEL
from test_lower import ENTRIES, EQ, JCC, Asm, _setup, parse
from utsusemi.bgi import lower, motion, slots, specialize
from utsusemi.bgi.lower_emit import sort_key
from utsusemi.bgi.profiles.subahibi import procedures
from utsusemi.bgi.resolve import PICTURE, Resolver
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

RES = Resolver.build(ENTRIES, ())


def _lower(asm: Asm, name: str = "syn") -> tuple[lower.Lowered, dict[tuple[str, int], frozenset[slots.Met]]]:
    items = specialize.specialize(parse(asm), tuple(range(200, 256)))
    met = dict(slots.replay({name: items}, [name]))
    return lower.lower_unit(name, "0123456789abcdef", items, RES, met), met


def _ops(lw: lower.Lowered, name: str) -> list[ir.Op]:
    return [o for o in lw.unit.ops() if o.name == name]


def _sprite(a: Asm, n: int, prio: int) -> Asm:
    return a.call(0x300, n, "bs01", 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0, prio, 0, 0)


def test_a_transition_frees_the_objects_below_priority_32_and_creates_the_staged_set_ups() -> None:
    """W3-R20: after 0x280 a shown slot meets an empty slot (its cross-fade form becomes a new placement), a sprite of
    priority 5 is gone (its move lowers to nothing) and one of priority 40 stays; a set-up staged before 0x280 is
    created by it: an OBJ_SET at its end placement with no fade and no move; every transition carries the engine-scale
    bound."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    _sprite(a, 1, 5)
    _sprite(a, 2, 40)
    a.call(0x280, "bg01", 1000)
    _setup(a, 0, "bs01", 0)  # the same placement as before the transition: the slot is empty now
    a.call(0x2C0, 1, "bs02", 7, 0, 0, 1, 50, 0, 0, 0, 0, 0, 0, 3, 500, 0)  # staged, with a move from x 50 to 7
    a.call(0x308, 1, 9, 9, 0, 0, 0, 0, 0, 0, 0)  # sprite 1: freed by the transition
    a.call(0x308, 2, 9, 9, 0, 0, 0, 0, 0, 0, 0)  # sprite 2: kept
    a.call(0x281, "bg01", "mk01", 0, 0, 1000)
    lw, _ = _lower(a)
    fades = [o for o in lw.unit.ops() if o.name in ("COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE")]
    assert [o["clear_below"] for o in fades] == [sort_key(procedures.CLEAR_BELOW_PRIORITY)] * 2
    sets = _ops(lw, "OBJ_SET")
    assert sets[3]["flags"] == g.ObjFlags.STAGED | g.ObjFlags.FADE_OUT_SHOWN  # met empty: a new placement
    assert not _ops(lw, "OBJ_XFADE")
    created = sets[4]
    end = motion.place(motion.point(7, motion.BUST_Y, 0), motion.Body(400, 900, 200, 899, True, True))
    assert created["fade"] == 0 and created["flags"] == g.ObjFlags.STAGED and created["x"] == round(end.x)
    assert [o["obj"] for o in _ops(lw, "OBJ_TWEEN")] == [2]
    assert not lw.awaiting


def test_a_set_up_pending_at_a_transition_to_black_waits_and_a_picture_change_on_an_empty_slot_is_only_shown() -> None:
    """W3-R20: 0x288 keeps the staged changes: a staged set-up pending there is marked and its lowering waits for
    the whole-game replay (it fails the conversion after it); a picture change met shown on one path and empty on
    another is OBJ_XFADE with only_shown, settled at once."""
    a = Asm()
    a.call(0x2C0, 0, "bs01", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 3, 500, 0)
    a.call(0x288, 500)
    a.call(0x2DC, 0)
    lw, met = _lower(a)
    assert [p.what for p in lw.awaiting] == ["setup-at-black"]
    assert any(slots.Applied("setup-pending") in v for v in met.values())
    b = Asm()
    b.line().push(5).t(0x0E7).push(0).t(EQ).t(LABEL, ("label", "skip")).t(JCC, 0)
    _setup(b, 0, "bs01", 0)
    b.label("skip")
    b.call(0x2C6, 0, "bs02", 500, 1)
    lw, _ = _lower(b)
    (xf,) = _ops(lw, "OBJ_XFADE")
    assert xf["flags"] == g.ObjFlags.STAGED | g.ObjFlags.ONLY_SHOWN and not lw.awaiting


PIC, NEW = ir.AssetRef("src:p/a:0"), ir.AssetRef("src:p/b:0")


def _set(obj: int, key: int, asset: ir.AssetRef, flags: int = 0, src: int = 1) -> ir.Op:
    return ir.op(
        "OBJ_SET",
        src,
        obj=obj,
        asset=asset,
        x=0,
        y=0,
        scale=0x10000,
        angle=0,
        origin_x=0,
        origin_y=0,
        opacity=256,
        key=key,
        blend=0,
        fade=300,
        flags=flags,
        stop=0,
        stop_new=0,
        free=0,
        start=0,
    )


def test_the_timeline_frees_the_objects_below_the_bound_and_keeps_their_staged_obj_set() -> None:
    """W3-R20: a transition with clear_below frees object 0 (key 16) at once, its staged cross-fade dropped, while
    object 1 (key 200) keeps its picture; object 2's staged OBJ_SET still shows its picture; OBJ_XFADE with
    only_shown on an object that shows nothing does nothing."""
    staged = int(g.ObjFlags.STAGED)
    xf = ir.op("OBJ_XFADE", 3, obj=0, asset=NEW, origin_x=0, origin_y=0, time=900, flags=staged)
    fade = ir.op("COMMIT_FADE", 5, time=100, curve=ir.CurveRef("c"), clear_below=48, frees=0, lead=0)
    only = ir.op("OBJ_XFADE", 7, obj=3, asset=NEW, origin_x=0, origin_y=0, time=900, flags=int(g.ObjFlags.ONLY_SHOWN))
    body = (_set(0, 16, PIC), _set(1, 200, PIC, src=2), _set(2, 16, NEW, staged, 4), xf, ir.Batch(fade))
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("WAIT_FX", 6, target=0, flags=0), only, ir.op("END", 99)))
    clock = tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {})
    steps = list(clock.run("main"))
    wait = next(st for st in steps if st.op == "WAIT_FX")
    assert wait.end == wait.frame  # nothing runs on the freed object
    after = steps[-2]
    assert after.op == "OBJ_XFADE" and after.end == after.frame
    assert after.assets.pictures == {PIC.identity, NEW.identity}  # object 1's and object 2's


def test_a_staged_change_a_later_one_replaces_before_any_commit_lowers_to_nothing() -> None:
    """W3-R20: a slot keeps one staged record (20248512667d12f9:1643 sub_5cef), so a picture change staged and replaced
    by a later one before any commit never applies: it lowers to nothing; replaced on one path only, it waits for the
    whole-game replay (and fails the conversion after it)."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    a.call(0x2C6, 0, "bs02", 500, 0)
    a.call(0x2C6, 0, "bs01", 500, 1)
    lw, _ = _lower(a)
    (xf,) = _ops(lw, "OBJ_XFADE")
    assert xf["asset"] == RES.asset(PICTURE, "bs01", "test") and not lw.awaiting
    b = Asm()
    _setup(b, 0, "bs01", 0)
    b.call(0x2C6, 0, "bs02", 500, 0)
    b.line().push(5).t(0x0E7).push(0).t(EQ).t(LABEL, ("label", "skip")).t(JCC, 0)
    b.call(0x2C6, 0, "bs01", 500, 0)
    b.label("skip")
    b.call(0x2DC, 0)
    lw, _ = _lower(b)
    assert [p.what for p in lw.awaiting] == ["replaced-by-path"]


def test_a_transitions_first_fixed_wait_is_its_commits_lead() -> None:
    """A full-screen transition's procedure holds its first fixed wait after its snapshot and after its frees'
    hand-off yields (census 20248512667d12f9:218-252, then :335): the lowering gives it to the commit's
    `lead` (`procedures.BRACKET_WAIT_MS` where the time is positive), not to a PAUSE before the commit, whose wait
    the frees' yield absorbed; the gated PAUSE after the commit stays; with no time neither."""
    gated, ms = int(g.PauseFlags.GATED), procedures.BRACKET_WAIT_MS
    for token, args, name in ((0x280, ("bg01", 1000), "COMMIT_FADE"), (0x288, (500,), "COMMIT_FADE"),
                              (0x289, ("mk01", 0, 4, 800), "COMMIT_RULE")):  # fmt: skip
        lw, _ = _lower(Asm().call(token, *args))
        ops = [(o.name, _lead(o)) for o in lw.unit.ops() if o.name not in ("WINDOW_HIDE", "BG_SET", "RET")]
        assert ops == [(name, ms), ("PAUSE", None)], token
        assert [(o["time"], o["flags"]) for o in _ops(lw, "PAUSE")] == [(ms, gated)]
    lw, _ = _lower(Asm().call(0x288, 0))
    assert [(o.name, _lead(o)) for o in lw.unit.ops() if o.name not in ("WINDOW_HIDE", "RET")] == [("COMMIT_FADE", 0)]


def _lead(o: ir.Op) -> int | None:
    """A transition commit's `lead` (None: another op, or a spec without one)."""
    if not o.name.startswith("COMMIT_") or "lead" not in [x.name for x in o.spec.fixed]:
        return None
    lead = o["lead"]
    assert isinstance(lead, int)
    return lead


def test_a_transitions_lead_holds_after_its_frees_hand_off_on_the_timeline() -> None:
    """The commit's `lead` holds after its frees' hand-off yield (the original's free post and its pass, then its fixed
    wait, :226-252, :335): where that pass presents (a running tween), the transition starts `lead` ms after the
    vblank the pass ends at, and ends its time later; skip mode ends the lead at once (the tween takes no time there,
    so the pass presents nothing and the transition's end state presents at the next vblank)."""
    shown = ir.op("OBJ_SET", 1, obj=9, asset=ir.AssetRef("src:p/a:0"), x=0, y=0, scale=0x10000, angle=0,
                  origin_x=0, origin_y=0, opacity=256, key=60, blend=0, fade=0, flags=0, stop=0, stop_new=0, free=0,
                  start=0)  # fmt: skip
    busy = ir.op("OBJ_TWEEN", 2, obj=9, props=int(g.TweenProps.X), x=10, y=0, scale=0, angle=0, opacity=0,
                 time=ir.imm(5000), curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=0, stop=0,
                 stop_new=0)  # fmt: skip
    gap = ir.op("PAUSE", 3, yields=1, time=0, flags=0)
    fade = ir.op("COMMIT_FADE", 4, time=100, curve=ir.CurveRef("c"), clear_below=48, frees=1, lead=20)
    u = ir.Unit("main", "0123456789abcdef", (shown, busy, gap, ir.Batch(fade), ir.op("END", 99)))
    for skip, end in ((0, tl.PSP.time(2) + 20_000 + 100_000), (1, tl.PSP.time(2))):
        steps = list(tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {}, skip=skip).run("main"))
        commit = next(st for st in steps if st.op == "COMMIT_FADE")
        assert commit.us == tl.PSP.time(1) and commit.us_end == end, skip  # the frees' pass's vblank, then the lead


def test_red_the_settled_game_carries_the_titles_extra_root_into_the_script_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling LR-210 through the real settle path: `lower_game` with the whole-game replay (settle, the default)
    lowers the game a second time and rebuilds it; the rebuilt game keeps the extra root, so the plan's header names
    it with the profile's flag (`cli.plan.title_extra`). The settled game had dropped it: no real package offered the
    title's extra chapter."""
    from test_lower import RES, TABLE
    from utsusemi.cli import plan as cplan
    from utsusemi.common import name_hash

    monkeypatch.setattr(procedures, "TITLE_EXTRA_FILE", name_hash("extra_1"))
    main = Asm().call(0x0F4).build()
    files = [("main", main), ("extra_1", main)]
    game = lower.lower_game(files, TABLE, RES, {n: "0123456789abcdef" for n, _ in files}, settle=True)
    assert game.reach is not None, "the game was not settled"
    assert cplan.title_extra(game) == ("extra_1", procedures.TITLE_EXTRA_FLAG), "the settled game lost the extra root"


def test_the_titles_extra_root_is_the_unit_of_the_profiles_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling LR-210: the title's extra chapter starts at the unit of the scenario file the profile names by its name's
    hash; a copy without that file names none (synthetic names)."""
    from utsusemi.bgi import lower as lw
    from utsusemi.bgi.profiles.subahibi import procedures
    from utsusemi.common import name_hash

    monkeypatch.setattr(procedures, "TITLE_EXTRA_FILE", name_hash("extra_1"))
    assert lw.extra_root(["main", "extra_1", "scene_2"]) == "extra_1", "the profile's file is not the extra root"
    assert lw.extra_root(["main", "scene_2"]) == "", "a copy without the file names an extra root"
