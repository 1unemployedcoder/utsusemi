# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the test font is built from rectangles; the pinned faces are OFL fonts, no game data).
"""The glyph atlases (utsusemi.psp.atlas): exactly the used glyphs, their 4-bit coverage on swizzled T4 pages of one
block, the soft shadow set, the glyph table's ids and rectangles, packing across pages, and the refusal of a glyph
whose drawn box is not the box the layout measured."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from test_target import build_font
from utsusemi.gen import formats as gf
from utsusemi.ir.target import Face, GlyphBox
from utsusemi.psp import atlas as at
from utsusemi.psp import target as tg
from utsusemi.psp import texture as tx


@pytest.fixture
def fonts(tmp_path: Path) -> dict[Face, Path]:
    path = build_font(tmp_path / "synthetic.ttf")
    return dict.fromkeys(tg.PIN_SECTIONS, path)


def _paint(atlas: at.Atlas) -> list[np.ndarray]:
    """Every rectangle's count of owners per texel, page by page."""
    owners = [np.zeros((at.PAGE_H, at.PAGE_W), np.int64) for _ in atlas.pages]
    for e in atlas.entries:
        for r in (e.glyph, e.shadow):
            owners[r.page][r.y : r.y + r.h, r.x : r.x + r.w] += 1
    return owners


def test_the_set_is_exactly_the_used_glyphs_with_ids_in_key_order(fonts: dict[Face, Path]) -> None:
    keys = at.used([("latin", "body", 0x41), ("latin", "body", 0x41), ("latin", 30, 0x54), ("cjk", "small", 0x56)])
    assert keys == [at.GlyphKey("cjk", 11, 0x56), at.GlyphKey("latin", 15, 0x41), at.GlyphKey("latin", 30, 0x54)]
    atlas = at.build(keys, fonts)
    assert [e.key for e in atlas.entries] == keys
    assert atlas.glyph_id("latin", 30, 0x54) == 2 and atlas.glyph_id("cjk", "small", 0x56) == 0
    with pytest.raises(at.AtlasError, match="not in the atlas"):
        atlas.glyph_id("latin", "body", 0x56)


def test_bitmaps_hold_the_rendered_coverage_and_the_shadow_sits_one_pixel_down_right(fonts: dict[Face, Path]) -> None:
    atlas = at.build(at.used([("latin", 40, 0x41)]), fonts)
    e = atlas.entries[0]
    page = at.levels_of(atlas.pages[0])
    glyph = page[e.glyph.y : e.glyph.y + e.glyph.h, e.glyph.x : e.glyph.x + e.glyph.w]
    box = tg.PspTarget(fonts).glyph_box("latin", 40, 0x41)  # the layout's ink box is the drawn box
    assert (e.glyph.dx * 64, e.glyph.dy * 64, (e.glyph.dx + e.glyph.w) * 64, (e.glyph.dy + e.glyph.h) * 64) == (
        box.x0,
        box.y0,
        box.x1,
        box.y1,
    )
    assert glyph.max() == at.LEVELS - 1 and glyph.min() >= 0  # a solid rectangle: full coverage inside
    shadow = e.shadow
    assert (shadow.w, shadow.h) == (e.glyph.w + 2, e.glyph.h + 2)
    assert (shadow.dx, shadow.dy) == (e.glyph.dx - 1 + at.SHADOW, e.glyph.dy - 1 + at.SHADOW)
    s = page[shadow.y : shadow.y + shadow.h, shadow.x : shadow.x + shadow.w]
    assert s[0, 0] < s[1, 1] < s[shadow.h // 2, shadow.w // 2]  # soft: it fades towards its corner


def test_t4_pages_are_one_block_low_nibble_first() -> None:
    levels = np.zeros((at.PAGE_H, at.PAGE_W), np.uint8)
    levels[0, 0], levels[0, 1], levels[7, 31] = 3, 12, 9
    page = at.t4(levels)
    assert len(page) == gf.META_BLOCK
    assert page[0] == 3 | 12 << 4  # the first swizzle block's first byte holds texels (0, 0) and (1, 0)
    assert page[7 * 16 + 15] == 9 << 4  # row 7, byte 15 of the first block: texel 31's high nibble
    assert np.array_equal(at.levels_of(page), levels)


def test_glyphs_spill_onto_further_pages_without_overlap(fonts: dict[Face, Path]) -> None:
    keys = at.used([("latin", px, cp) for px in (150, 160, 170) for cp in (0x41, 0x54, 0x56)])
    atlas = at.build(keys, fonts)
    assert len(atlas.pages) > 1
    for owners in _paint(atlas):
        assert owners.max() <= 1
    asset = atlas.page_asset(1)
    hd = gf.AssetPicture.unpack(asset.blob())
    assert (hd.format, hd.w, hd.h, hd.tiles_x, hd.tiles_y) == (tx.FORMAT_T4, at.PAGE_W, at.PAGE_H, 1, 1)
    assert asset.blob()[hd.tile_offset :] == atlas.pages[1]


def test_a_space_has_an_empty_bitmap(fonts: dict[Face, Path]) -> None:
    atlas = at.build(at.used([("latin", "body", 0x20)]), fonts)
    assert (atlas.entries[0].glyph.w, atlas.entries[0].glyph.h) == (0, 0) and atlas.pages == ()


def test_a_drawn_box_the_layout_did_not_measure_is_refused(
    fonts: dict[Face, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tg.PspTarget.glyph_box

    def shifted(self: tg.PspTarget, face: str, size: int, cp: int) -> GlyphBox:
        b = real(self, face, size, cp)  # type: ignore[arg-type]
        return GlyphBox(b.x0 + 64, b.y0, b.x1 + 64, b.y1)

    monkeypatch.setattr(tg.PspTarget, "glyph_box", shifted)
    with pytest.raises(at.AtlasError, match="is not the layout's"):
        at.build(at.used([("latin", "body", 0x41)]), fonts)


def test_a_glyph_the_face_lacks_is_refused(fonts: dict[Face, Path]) -> None:
    with pytest.raises(at.AtlasError, match="no glyph"):
        at.build(at.used([("latin", "body", 0x6F)]), fonts)  # o: touched by a contextual kerning rule


def test_the_pinned_faces_draw_the_boxes_the_layout_measures() -> None:
    try:
        fonts = tg.verified_fonts()
    except tg.FontMissingError:
        pytest.skip("the pinned faces are not installed (tools/setup.sh --install)")
    keys = at.used(
        [(face, size, cp) for face in ("latin", "latin_bold") for size in ("small", "body") for cp in range(0x21, 0x7F)]
        + [("cjk", "body", cp) for cp in (0x3042, 0x3002, 0x65E5)]
    )
    atlas = at.build(keys, fonts)  # every drawn box checked against the layout's
    assert len(atlas.entries) == len(keys) and len(atlas.pages) == 1


def test_the_glyph_table_holds_both_rectangles_in_id_order(fonts: dict[Face, Path]) -> None:
    atlas = at.build(at.used([("latin", 40, 0x41), ("latin", 30, 0x56)]), fonts)
    raw = atlas.table()
    size = gf.FontGlyph.FORMAT.size
    assert len(raw) == size * len(atlas.entries)
    for i, e in enumerate(atlas.entries):
        g = gf.FontGlyph.unpack(raw, i * size)
        assert (g.page, g.x, g.y, g.w, g.h, g.dx, g.dy) == tuple(vars(e.glyph).values())
        shadow = (g.shadow_page, g.shadow_x, g.shadow_y, g.shadow_w, g.shadow_h, g.shadow_dx, g.shadow_dy)
        assert shadow == tuple(vars(e.shadow).values())
