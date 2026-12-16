# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The display-list bytes of a page's text draw (`psp.textlist`, rulings LR-24, LR-29, LR-39, LR-54): the bytes per
GE call from the spec (`psp.listbytes`), the model against the runtime's own room test's bound, runs by palette, empty
bitmaps, the glyphs fading at once, and the pages measured per unit and style, each with its seeded error (R15)."""

from __future__ import annotations

import pytest

from utsusemi.gen import params, tests
from utsusemi.psp import atlas
from utsusemi.psp import bytecode as bc
from utsusemi.psp import listbytes as lb
from utsusemi.psp import textlist as tl

PAGES = 23  # the atlas pages text's room test spreads a page over (engine/tests/test_text_draw.c test_room)


def test_the_bytes_per_call_are_the_specs() -> None:
    """One source (ruling LR-54): the sizes are runtime.gpu.params.port_bytes, and the calls that grow with their
    argument are gpu_port.h's formulas over them."""
    assert lb.SPRITE == params.RUNTIME_GPU_PARAMS_PORT_BYTES_SPRITE == 20
    assert lb.batch(10) == lb.JUMP + 10 * lb.SPRITE
    assert lb.list_memory(128) == lb.JUMP + 128 + 64
    assert lb.fan(8) == lb.JUMP + lb.DRAW + 8 * lb.SPRITE_FINE // 2


def flood(records: int, fading: int) -> int:
    """text's room test's page: every record with a glyph and a shadow, neighbours on different atlas pages."""
    ink = [tl.Ink(0, k % PAGES) for k in range(records)]
    return tl.page_bytes([[tl.Ink(tl.SHADOW, x.page) for x in ink], ink], fading)


def test_a_flood_page_takes_the_bound_texts_room_test_asserts() -> None:
    """The runtime's test_room bounds a fully typed page of 4096 records over 23 atlas pages by its sprites' vertices,
    the palettes, the blend and base state, and per pass a palette load, a batch's jump and per page a bind, a
    modulation and a draw, and the window's panel under it (its fill, ruling LR-126): 167 496 bytes (record 236's
    167 444 and the panel's 52). The model gives exactly that; typing at A-15's 150 glyphs fading
    at once adds a bind, a modulation and a draw per fading glyph in each pass, still inside the room (seeded: the
    fading glyphs not counted)."""
    assert flood(4096, 0) == 167_496
    assert flood(4096, 150) == 167_496 + 2 * 150 * tl.page_call()
    assert flood(4096, 150) <= lb.LIST - tests.CHECK_T_RENDER_REC_OTHER_PASSES_BYTES == 262_144 - 65_536
    assert flood(0, 150) == 0  # no sprite: nothing at all


def test_runs_split_by_palette_and_an_empty_bitmap_takes_no_slot() -> None:
    """A run is a stretch of one palette (each its palette load, batch and page draws); a record whose bitmap is empty
    takes no slot and does not start a run (seeded: runs counted per pass, not per palette stretch)."""
    one = tl.page_bytes([[tl.Ink(0, 0), tl.Ink(0, 0)]], 0)
    assert one == tl.fixed() + lb.CLUT + lb.batch(2) + tl.page_call()
    three = tl.page_bytes([[tl.Ink(0, 0), tl.Ink(1, 0), tl.Ink(1, 1), tl.Ink(0, 0)]], 0)
    assert three == tl.fixed() + 3 * (lb.CLUT + lb.JUMP) + 4 * lb.SPRITE + 4 * tl.page_call()
    assert tl.page_bytes([[tl.Ink(0, None), tl.Ink(0, 0)]], 0) == one - lb.SPRITE


def _atlas(n: int) -> atlas.Atlas:
    keys = [atlas.GlyphKey("latin", 15, 0x41 + k) for k in range(n)]
    rect = [atlas.Rect(k % PAGES, 0, 0, 8, 10, 0, -10) for k in range(n)]
    return atlas.Atlas(tuple(atlas.Entry(key, r, r) for key, r in zip(keys, rect, strict=True)), ())


def test_the_pages_are_measured_per_unit_and_style() -> None:
    """`measure`: each page's records through the atlas (its plate first), the most bytes per unit and page style and
    the interface texts' apart (seeded: every page under one key)."""
    a = _atlas(46)
    glyphs = tuple(bc.Glyph("latin", 15, 0x41 + k, 7 * k, 0) for k in range(46))
    small = bc.Page("p0", "adv", "en", glyphs[:10], glyphs[10:12])
    big = bc.Page("p1", "nvl", "en", glyphs * 89)  # 4094 records
    choice = bc.Page("p2", "choice", "en", glyphs[:3])
    size = tl.page_bytes(tl.inks(big, lambda g: a.entries[g.cp - 0x41]), 30)
    got = tl.measure([("u", small), ("u", big), ("v", choice), (None, small)], a, 30)
    assert got.most == size and got.units["u"]["nvl"] == size
    assert got.units["u"]["adv"] == got.interface < size, "a unit's pages are not apart by style"
    assert set(got.units["v"]) == {"choice"}
    with pytest.raises(tl.TextListError):
        tl.measure([("w", bc.Page("p3", "adv", "en", (bc.Glyph("latin", 15, 0x7E, 0, 0),)))], a, 0)


def test_the_speed_tables_glyphs_fading_at_once() -> None:
    """A speed's fade over its glyph interval, rounded up; an instant speed (no fade) fades none."""
    assert tl.fading([(30_000, 150_000, 0), (5_000, 149_000, 0), (0, 0, 0)]) == 30
    assert tl.fading([(0, 0, 0)]) == 0
