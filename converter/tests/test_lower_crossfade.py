# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 1's cross-fades in place (rulings W3-R13, W3-R14; analysis note A-2 section 3.2): the new picture's origin
on OBJ_XFADE, and OBJ_SET with xfade_shown for a set-up met shown at the same placement on one path and empty on
another, on synthetic token streams (no game data)."""

from __future__ import annotations

import pytest

from test_lower import ADDR, ENTRIES, EQ, JCC, Asm, _setup, parse
from utsusemi.bgi import lower, motion, slots, specialize
from utsusemi.bgi.lower_emit import LowerError
from utsusemi.bgi.resolve import Entry, Resolver
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir

# a bust-shot picture of another size than the synthetic bs01 / bs02 (400 x 900 source pixels)
SMALL = Entry(
    "data02010.arc", "bs03", ("data02xxx.arc",), "sprite", "", "src:data02010.arc/bs03:00000000000000b3", 360, 880
)
RES = Resolver.build((*ENTRIES, SMALL), ())


def lower_one(asm: Asm, name: str = "syn") -> lower.Lowered:
    items = specialize.specialize(parse(asm), tuple(range(200, 256)))
    met = slots.replay({name: items}, [name])
    return lower.lower_unit(name, "0123456789abcdef", items, RES, met)


def _ops(lw: lower.Lowered, name: str) -> list[ir.Op]:
    return [o for o in lw.unit.ops() if o.name == name]


def test_a_cross_fade_names_the_new_pictures_origin() -> None:
    """W3-R14, A-2 section 3.2: OBJ_XFADE carries the new picture's own origin (the bottom-centre plus the slot's
    origin offsets), whether it comes from a picture change (0x2c6), a move with a picture (0x2c2) or a set-up at
    the same placement (0x2c0); a picture of the same size gets the origin the object already has."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    a.call(0x2C6, 0, "bs03", 500, 1)
    a.call(0x2C2, 0, "bs01", 0, 0, 0, 0, 500, 1)
    _setup(a, 0, "bs03", 0)
    lw = lower_one(a)
    (put,) = _ops(lw, "OBJ_SET")
    xf = _ops(lw, "OBJ_XFADE")
    small = (motion.px(360 // 2), motion.px(880 - 1))
    large = (motion.px(400 // 2), motion.px(900 - 1))
    assert (put["origin_x"], put["origin_y"]) == large
    assert [(o["origin_x"], o["origin_y"]) for o in xf] == [small, large, small]
    assert small != large and not lw.awaiting


def test_a_set_up_met_shown_and_empty_is_obj_set_with_xfade_shown() -> None:
    """W3-R13: a 0x2c0 site met at the same placement on one path and with the slot empty on another is one OBJ_SET
    with xfade_shown (a cross-fade in place where a picture is shown, a fade-in with the op's own properties where
    none is): its origin is the new picture's, no kept property is checked, nothing waits for the timeline."""
    a = Asm()
    a.line().push(5).t(0x0E7).push(0).t(EQ).t(ADDR, ("label", "skip")).t(JCC, 0)
    _setup(a, 0, "bs01", 0)
    a.label("skip")
    _setup(a, 0, "bs03", 0)
    lw = lower_one(a)
    first, second = _ops(lw, "OBJ_SET")
    assert first["flags"] == g.ObjFlags.STAGED | g.ObjFlags.FADE_OUT_SHOWN
    assert second["flags"] == g.ObjFlags.STAGED | g.ObjFlags.XFADE_SHOWN
    assert (second["origin_x"], second["origin_y"]) == (motion.px(360 // 2), motion.px(880 - 1))
    assert (second["x"], second["y"], second["scale"]) == (first["x"], first["y"], first["scale"])
    assert not _ops(lw, "OBJ_XFADE") and not lw.awaiting


def test_a_cross_fade_in_place_with_other_origin_offsets_fails() -> None:
    """W3-R14: a set-up at the same placement whose origin offsets differ from the slot's has no single origin
    rule; the conversion fails with the site."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    a.call(0x2C0, 0, "bs02", 0, 0, 0, 0, 0, 0, 0, 5, 0, 0, 0, 3, 500, 1)
    with pytest.raises(LowerError, match="origin offsets"):
        lower_one(a)
