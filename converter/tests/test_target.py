# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the fonts are built here, from rectangles).
"""The PSP target's glyph metrics (utsusemi.psp.target): advances, ink boxes, GPOS pair kerning, contextual kerning
refused glyph by glyph, line metrics, the font pins and the refusal of a font whose SHA-256 differs from its pin."""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path

import pytest
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString  # type: ignore[import-untyped]
from fontTools.fontBuilder import FontBuilder  # type: ignore[import-untyped]
from fontTools.pens.ttGlyphPen import TTGlyphPen  # type: ignore[import-untyped]

from utsusemi.common import REPO_ROOT
from utsusemi.gen import params
from utsusemi.ir.target import Face, SizeClass, TargetFacts
from utsusemi.psp import target as t

UPEM = 1000
ADVANCE = 600  # every letter's advance, font units
FEATURES = """
languagesystem DFLT dflt;
@ROUND = [o];
lookup CONTEXT { pos o' 20 T; } CONTEXT;
feature kern {
    pos A V -80;
    pos T @ROUND -50;
    pos V A -33;
    lookup CONTEXT;
} kern;
"""


def _rect(x0: int, y0: int, x1: int, y1: int) -> object:
    pen = TTGlyphPen(None)
    pen.moveTo((x0, y0))
    pen.lineTo((x0, y1))
    pen.lineTo((x1, y1))
    pen.lineTo((x1, y0))
    pen.closePath()
    return pen.glyph()


def build_font(path: Path, features: str = FEATURES) -> Path:
    """A TrueType font with the letters A, V, T, o (rectangles; A from 50 to 550 wide and 700 tall), the space,
    and a GPOS `kern` feature: glyph pairs (PairPos format 1), a class pair (format 2), a contextual rule on o."""
    names = [".notdef", "space", "A", "V", "T", "o"]
    fb = FontBuilder(UPEM, isTTF=True)
    fb.setupGlyphOrder(names)
    fb.setupCharacterMap({0x20: "space", 0x41: "A", 0x56: "V", 0x54: "T", 0x6F: "o"})
    empty = TTGlyphPen(None).glyph()
    fb.setupGlyf(
        {
            ".notdef": empty,
            "space": empty,
            "A": _rect(50, 0, 550, 700),
            "V": _rect(50, 0, 550, 700),
            "T": _rect(50, 0, 550, 700),
            "o": _rect(50, -200, 550, 500),
        }
    )
    fb.setupHorizontalMetrics({n: (0 if n == ".notdef" else ADVANCE, 50) for n in names})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "Synthetic", "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    fb.setupPost()
    addOpenTypeFeaturesFromString(fb.font, features)
    fb.save(str(path))
    return path


def _pins(path: Path, sha: str | None = None) -> dict[Face, t.FontPin]:
    digest = sha or hashlib.sha256(path.read_bytes()).hexdigest()
    return {face: t.FontPin(face, path.name, "synthetic", digest) for face in t.PIN_SECTIONS}


@pytest.fixture
def font(tmp_path: Path) -> Path:
    return build_font(tmp_path / "synthetic.ttf")


def _px64(units: int, size: SizeClass | int = "body") -> int:
    """Font units at a size class's pixel size (or an exact pixel size) in 1/64 px, rounded half up."""
    px = size if isinstance(size, int) else t.SIZE_PX[size]
    return (2 * units * px * 64 + UPEM) // (2 * UPEM)


def test_advances_kerning_and_boxes(font: Path) -> None:
    facts: TargetFacts = t.psp_target(font.parent, _pins(font))
    sizes: tuple[SizeClass, ...] = ("small", "body", "plate", "large", "title")
    for size in sizes:
        assert facts.glyph_advance("latin", size, ord("A")) == _px64(ADVANCE, size)
    assert facts.glyph_advance("latin_bold", 19, ord("A")) == _px64(ADVANCE, 19)  # an exact size, a bold face
    assert facts.kerning("latin", "body", ord("A"), ord("V")) == _px64(-80)  # format 1
    assert facts.kerning("latin", "body", ord("V"), ord("A")) == _px64(-33)
    assert facts.kerning("latin", "body", ord("A"), ord("T")) == 0  # no pair
    assert facts.kerning("latin", "body", ord("T"), ord("A")) == 0
    box = facts.glyph_box("latin", "body", ord("A"))
    px = t.SIZE_PX["body"]
    # the ink box is the scaled rectangle within a pixel: horizontally only widened to whole pixels (light hinting
    # leaves x alone), vertically snapped to the pixel grid
    assert box.x0 <= 50 * px * 64 // UPEM < box.x0 + 64
    assert box.x1 - 64 < -(-550 * px * 64 // UPEM) <= box.x1
    assert abs(box.y1) <= 64 and abs(box.y0 + 700 * px * 64 // UPEM) <= 64
    assert box.x0 % 64 == box.x1 % 64 == box.y0 % 64 == box.y1 % 64 == 0
    line = facts.line_metrics("latin", "body")
    assert (line.ascent, line.descent) == (-(-800 * px * 64 // UPEM // 64) * 64, 200 * px * 64 // UPEM // 64 * 64)


def test_class_pairs_and_contextual_glyphs(font: Path) -> None:
    facts = t.psp_target(font.parent, _pins(font))
    # o is in a contextual kerning rule: the pair model cannot measure it, so it is not held
    assert not facts.has_glyph("latin", ord("o"))
    assert facts.has_glyph("latin", ord("A")) and not facts.has_glyph("latin", ord("B"))
    with pytest.raises(t.TargetError, match="U\\+006F"):
        facts.glyph_advance("latin", "body", ord("o"))
    # without the contextual rule, the class pair (format 2) applies
    plain = build_font(font.parent / "plain.ttf", FEATURES.replace("    lookup CONTEXT;\n", ""))
    facts2 = t.psp_target(
        plain.parent, {f: t.FontPin(f, plain.name, "s", _pins(plain)[f].sha256) for f in _pins(plain)}
    )
    assert facts2.has_glyph("latin", ord("o"))
    assert facts2.kerning("latin", "body", ord("T"), ord("o")) == _px64(-50)


def test_pair_values_beyond_x_advance_refuse_the_face(tmp_path: Path) -> None:
    font = build_font(tmp_path / "y.ttf", "languagesystem DFLT dflt;\nfeature kern { pos A V <0 10 -80 0>; } kern;\n")
    with pytest.raises(t.TargetError, match="more than the first glyph's x advance"):
        t.psp_target(font.parent, _pins(font))


def test_a_font_whose_hash_differs_is_refused(font: Path) -> None:
    with pytest.raises(t.TargetError, match="refused"):
        t.verified_fonts(font.parent, _pins(font, "0" * 64))
    with pytest.raises(t.FontMissingError, match="missing"):
        t.verified_fonts(font.parent / "elsewhere", _pins(font))


def test_pins_and_sizes_come_from_the_specs() -> None:
    pins = t.font_pins()
    doc = tomllib.loads((REPO_ROOT / "tools" / "versions.toml").read_text(encoding="utf-8"))
    for face, section in t.PIN_SECTIONS.items():
        assert pins[face].file == doc[section]["file"] and len(pins[face].sha256) == 64
    assert t.SIZE_PX["body"] == params.RUNTIME_TEXT_PARAMS_ESTIMATE_FONT_PX  # D2: body from the estimate
    assert t.SIZE_PX["small"] < t.SIZE_PX["body"] < t.SIZE_PX["plate"] < t.SIZE_PX["large"] < t.SIZE_PX["title"]
    # the owner's name size (LR-207 1.3, "larger than the text, as in the original"): the original's name face against
    # its text's, 38 to 32 px (profiles/subahibi/interface.py), at the body size
    assert t.SIZE_PX["plate"] == round(t.SIZE_PX["body"] * 38 / 32), "the plate size class is not 38/32 of the body"
    assert t.SUBPX == 64  # FreeType's 26.6 unit is the layout's sub-pixel unit
