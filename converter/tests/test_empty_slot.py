# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""A bust-shot change on an empty slot (ruling W3-R44): the original's procedure stages the slot's record whatever the
slot shows and a waiting commit waits for every staged record, while the controller returns at once on an empty slot;
so the lowering emits the staged change on every path (OBJ_XFADE with `only_shown`; with no picture an OBJ_TWEEN
selecting no property) and the timeline's waiting COMMIT_NOW holds, for a batch whose changes all draw nothing, one
hand-off yield (the manager's clearing pass, by the presents rule), not the busy tail's frame yield."""

from __future__ import annotations

from fractions import Fraction

from test_lower import Asm
from test_lower_clear import _lower, _ops
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

NEW = ir.AssetRef("src:p/b:0")
PIC = ir.AssetRef("src:p/a:0")
G = tl.PSP
STAGED = int(g.ObjFlags.STAGED)
WAIT = int(g.CommitFlags.WAIT | g.CommitFlags.AFTER_RUNNING)


def run(*body: ir.Item) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {}).run("main"))


def _commit(src: int) -> ir.Op:
    return ir.op("COMMIT_NOW", src, flags=WAIT, tail=1)


def _pause(src: int, ms: int) -> ir.Op:
    return ir.op("PAUSE", src, yields=0, time=ms, flags=0)


def _xfade(src: int, obj: int, flags: int) -> ir.Op:
    return ir.op("OBJ_XFADE", src, obj=obj, asset=NEW, origin_x=0, origin_y=0, time=300, flags=flags)


def _remove(src: int, obj: int) -> ir.Op:
    return ir.op("OBJ_REMOVE", src, obj=obj, fade=300, flags=STAGED, stop=0, stop_new=0, free=0)


def _show(src: int, obj: int) -> ir.Op:
    return ir.op(
        "OBJ_SET", src, obj=obj, asset=PIC, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0, opacity=256,
        key=40, blend=0, fade=0, flags=0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def test_a_picture_change_or_a_move_on_a_slot_empty_on_every_path_is_still_lowered() -> None:
    """W3-R44: 0x2c6 on a slot no set-up has shown is OBJ_XFADE with only_shown (it was lowered to nothing), with no
    site waiting for the replay; 0x2c2 with no picture there is an OBJ_TWEEN selecting no property; each staged, and
    the commit-now argument gives the waiting COMMIT_NOW."""
    a = Asm()
    a.call(0x2C6, 0, "bs02", 500, 1)
    lw, _ = _lower(a)
    (xf,) = _ops(lw, "OBJ_XFADE")
    assert xf["flags"] == STAGED | g.ObjFlags.ONLY_SHOWN and not lw.awaiting
    assert [c["flags"] for c in _ops(lw, "COMMIT_NOW")] == [WAIT]
    b = Asm()
    b.call(0x2C2, 0, 0, 300, 0, -3200, 10, 1000, 1)
    lw, _ = _lower(b)
    (tw,) = _ops(lw, "OBJ_TWEEN")
    assert tw["props"] == 0 and tw["flags"] == STAGED and not _ops(lw, "OBJ_XFADE")


def test_a_waiting_commit_whose_changes_draw_nothing_holds_one_hand_off_yield() -> None:
    """W3-R44: a waiting COMMIT_NOW whose batch only stages a cross-fade with only_shown of an object that shows
    nothing (before: an empty batch, no wait) ends at once when nothing presents (the reference's 2 ms silent pass)
    and at the next vblank when something was drawn in the step (the reference's frame); a removal of an object that
    shows nothing likewise, where the busy tail's frame yield used to hold it to the vblank after the next."""
    only = STAGED | int(g.ObjFlags.ONLY_SHOWN)
    quiet = run(_pause(1, 20), _xfade(2, 3, only), _commit(3))
    assert quiet[2].us == quiet[2].us_end == 20_000
    drawn = run(_pause(1, 20), _show(2, 9), _xfade(3, 3, only), _commit(4))
    assert drawn[3].us_end == G.time(2)
    removal = run(_pause(1, 20), _remove(2, 3), _commit(3))
    assert removal[2].us_end == 20_000
    drawn_removal = run(_pause(1, 20), _show(2, 9), _remove(3, 3), _commit(4))
    assert drawn_removal[3].us_end == G.time(2)


def test_a_change_that_draws_keeps_the_busy_tail_and_a_commit_without_wait_holds_nothing() -> None:
    """W3-R44 leaves the drawing changes alone: a removal of a shown object holds its fade and the tail's frame yield;
    a batch of changes that draw nothing does not wait without the wait flag."""
    shown = run(_show(1, 3), _pause(2, 20), _remove(3, 3), _commit(4))
    assert shown[3].us_end == G.yields(20_000 + 300_000, 1)
    only = STAGED | int(g.ObjFlags.ONLY_SHOWN)
    nowait = run(_pause(1, 20), _show(2, 9), _xfade(3, 3, only), ir.op("COMMIT_NOW", 4, flags=0, tail=1))
    assert nowait[3].us_end == 20_000
