# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Format facts: the OpenType specification (GPOS pair adjustment, the `kern` feature), FreeType's and
# fontTools' documented interfaces.
"""The PSP's target facts (docs/design/subsystems/converter.md section 4, `target`): the one object the middle
sees (`ir.target.TargetFacts`, A-DEP-2). Now the glyph metrics of the pinned faces (decision D2 of wave 3) and the
screen's size (the VRAM map's `meta.screen`, for the framing) and the tile geometry (`spec/formats.toml` `meta.block`
and `meta.tile_8888`, for the working set) and the cost model (`spec/cost-model.toml` with the class-C budgets and the
runtime's caps on lights and streaks, for the cost pass); the rest of the VRAM map joins with the pass that consumes it.

- Faces: `tools/versions.toml` `[font_latin]` (the English text) and `[font_cjk]` (the Japanese fallback lines,
  ADR-0032), with their bold weights `[font_latin_bold]` and `[font_cjk_bold]` (0x14c's weight; ruling W3-R7),
  each file in `.tools/fonts/` (`tools/setup.sh --install`). A file whose SHA-256 differs from its pin
  is refused (ADR-0048, provenance.md fonts row): the layout and the atlas must measure the same bytes. The faces
  are provisional: the owner chooses at the Stage 3 slice, which replaces the pins and re-runs the conversion.
- Sizes: the pixel size of each size class, `converter.psp.params` `font_px_*` (provisional, D2), or an exact
  pixel size the layout asks for (the text-flood's instances).
- Advances: FreeType (the pinned freetype-py wheel) loads each glyph with LOAD_FLAGS, the flags the atlas
  (`psp.atlas`, wave 5) renders with. Light hinting snaps outlines only vertically, so the horizontal advance
  is the unhinted one, which FreeType reports as the glyph's linear advance (16.16 px); it is rounded to the
  layout's sub-pixel unit (`runtime.text.params.advance_subpixels`, the 26.6 unit of FreeType), in which the
  layout accumulates the pen before it rounds each glyph to a whole pixel (text.md section 3).
- Ink boxes: the loaded glyph's bitmap box (bearing and size, as the atlas will draw it), for the layout's
  overflow and overlap check (INV-CONV-3).
- Kerning: these faces carry their kerning only in the GPOS table (their `kern` feature); FreeType reads only the
  legacy `kern` table, which they lack, so fontTools reads GPOS. The pairs are those of the `kern` feature of
  the default script's default language system: pair adjustment lookups (type 2, or an extension of one), the
  x advance of the first glyph; the lookups add up, and in each lookup the first subtable that matches the pair
  applies (the OpenType rule). A `kern` lookup of another type (contextual) changes the advance of the glyphs
  its rules apply to, which a pair cannot express: those glyphs are reported as not held, so a text that uses
  them fails the layout instead of being measured wrongly. A pair value with more than the first glyph's x
  advance refuses the face.
- Line metrics: FreeType's size metrics at the class's pixel size.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, cast

import freetype  # type: ignore[import-untyped]
import numpy as np
from fontTools.ttLib import TTFont  # type: ignore[import-untyped]

from ..common import REPO_ROOT, ConverterError, MissingInputError, sha256_file
from ..gen import cost as gc
from ..gen import formats as gf
from ..gen import ops as g
from ..gen import params
from ..gen import tests as gt
from ..gen.vram import SCREEN
from ..ir.pricing import MEASURED_OVER
from ..ir.target import Costs, Face, GlyphBox, LineMetrics, Size, SizeClass, Tiles

VERSIONS = REPO_ROOT / "tools" / "versions.toml"
FONTS_DIR = REPO_ROOT / ".tools" / "fonts"
PIN_SECTIONS: Mapping[Face, str] = {
    "latin": "font_latin",
    "cjk": "font_cjk",
    "latin_bold": "font_latin_bold",
    "cjk_bold": "font_cjk_bold",
}
# the flags the atlas renders with (wave 5 imports them from here, so the two cannot disagree)
LOAD_FLAGS = freetype.FT_LOAD_TARGET_LIGHT | freetype.FT_LOAD_NO_BITMAP
SIZE_PX: Mapping[SizeClass, int] = {
    "small": params.CONVERTER_PSP_PARAMS_FONT_PX_SMALL,
    "body": params.CONVERTER_PSP_PARAMS_FONT_PX_BODY,
    "plate": params.CONVERTER_PSP_PARAMS_FONT_PX_PLATE,
    "large": params.CONVERTER_PSP_PARAMS_FONT_PX_LARGE,
    "title": params.CONVERTER_PSP_PARAMS_FONT_PX_TITLE,
}
SUBPX = params.RUNTIME_TEXT_PARAMS_ADVANCE_SUBPIXELS
_FT_LINEAR = 1 << 16  # FreeType's linear advances are 16.16 px
_PAIR_ADJUSTMENT, _EXTENSION = 2, 9  # GPOS lookup types
_X_ADVANCE = 0x0004  # GPOS ValueFormat bit of the x advance


class TargetError(ConverterError):
    """A font that is missing its pin, differs from it, or holds something the metrics cannot express."""


class FontMissingError(MissingInputError):
    """A pinned font file is not in the font folder (exit 3: tools/setup.sh --install fetches it)."""


@dataclass(frozen=True)
class FontPin:
    """A pinned face: its file name in the font folder, the release and the SHA-256 the file must have."""

    face: Face
    file: str
    release: str
    sha256: str


def _px(size: Size) -> int:
    """The pixel size of a size class, or an exact pixel size."""
    return size if isinstance(size, int) else SIZE_PX[size]


def font_pins(versions: Path = VERSIONS) -> dict[Face, FontPin]:
    """The pinned faces of tools/versions.toml."""
    doc = tomllib.loads(versions.read_text(encoding="utf-8"))
    out: dict[Face, FontPin] = {}
    for face, section in PIN_SECTIONS.items():
        pin = doc.get(section)
        if not isinstance(pin, dict) or not all(isinstance(pin.get(k), str) for k in ("file", "release", "sha256")):
            raise TargetError(f"{versions}: [{section}] does not pin a font (file, release, sha256)")
        out[face] = FontPin(face, pin["file"], pin["release"], pin["sha256"])
    return out


def _round_div(a: int, b: int) -> int:
    """a / b rounded to the nearest integer, halves up (b > 0; exact integer arithmetic, G-DET-1)."""
    return (2 * a + b) // (2 * b)


class _Kerning:
    """The `kern` feature's pair adjustments of one face, in font units (see the module text)."""

    def __init__(self, font: Any, where: str) -> None:
        self.where = where
        self.glyph_of: Mapping[int, str] = cast(dict[int, str], font.getBestCmap() or {})
        self.subtables: list[list[Any]] = []
        self.contextual: set[str] = set()
        if "GPOS" not in font:
            return
        gpos = font["GPOS"].table
        lookups = gpos.LookupList.Lookup if gpos.LookupList else []
        for index in self._kern_lookups(gpos):
            subs = []
            for kind, st in self._subtables(lookups[index]):
                if kind == _PAIR_ADJUSTMENT:
                    if st.ValueFormat1 & ~_X_ADVANCE or st.ValueFormat2:
                        raise TargetError(f"{where}: a kerning pair adjusts more than the first glyph's x advance")
                    subs.append(st)
                else:
                    self.contextual |= set(_covered(st))
            self.subtables.append(subs)

    @staticmethod
    def _kern_lookups(gpos: Any) -> list[int]:
        records = gpos.ScriptList.ScriptRecord if gpos.ScriptList else []
        by_tag = {r.ScriptTag: r.Script for r in records}
        script = by_tag.get("DFLT") or by_tag.get("latn")
        if script is None or script.DefaultLangSys is None:
            return []
        features = gpos.FeatureList.FeatureRecord
        found = {
            i
            for f in script.DefaultLangSys.FeatureIndex
            if features[f].FeatureTag == "kern"
            for i in features[f].Feature.LookupListIndex
        }
        return sorted(found)

    @staticmethod
    def _subtables(lookup: Any) -> Iterator[tuple[int, Any]]:
        for st in lookup.SubTable:
            if lookup.LookupType == _EXTENSION:
                yield st.ExtensionLookupType, st.ExtSubTable
            else:
                yield lookup.LookupType, st

    def units(self, left: int, right: int) -> int:
        """The kerning of the pair in font units (0 when no lookup adjusts it)."""
        a, b = self.glyph_of.get(left), self.glyph_of.get(right)
        if a is None or b is None:
            return 0
        total = 0
        for subs in self.subtables:
            for st in subs:
                hit = _pair_value(st, a, b)
                if hit is not None:
                    total += hit
                    break
        return total


def _covered(st: Any) -> Iterator[str]:
    """The glyphs a contextual lookup's rules can start from or apply to (every coverage table it holds)."""
    for name in ("Coverage", "InputCoverage"):
        cov = getattr(st, name, None)
        for c in cov if isinstance(cov, list) else [cov] if cov is not None else []:
            yield from c.glyphs


def _pair_value(st: Any, a: str, b: str) -> int | None:
    """The first glyph's x advance a pair subtable gives (a, b), or None when it does not match the pair."""
    if a not in st.Coverage.glyphs:
        return None
    if st.Format == 1:
        pset = st.PairSet[st.Coverage.glyphs.index(a)]
        for rec in pset.PairValueRecord:
            if rec.SecondGlyph == b:
                return int(getattr(rec.Value1, "XAdvance", 0) or 0)
        return None
    c1 = st.ClassDef1.classDefs.get(a, 0) if st.ClassDef1 else 0
    c2 = st.ClassDef2.classDefs.get(b, 0) if st.ClassDef2 else 0
    value = st.Class1Record[c1].Class2Record[c2].Value1
    return int(getattr(value, "XAdvance", 0) or 0)


class _FaceMetrics:
    """One face: its FreeType face (advances, ink boxes, line metrics) and its kerning, memoised per size."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.ft = freetype.Face(str(path))
        self.upem = int(self.ft.units_per_EM)
        self.kern = _Kerning(TTFont(str(path), lazy=True), path.name)
        self._size = 0
        self._glyphs: dict[tuple[int, int], tuple[int, GlyphBox]] = {}
        self._pairs: dict[tuple[int, int], int] = {}

    def holds(self, code_point: int) -> bool:
        name = self.kern.glyph_of.get(code_point)
        return name is not None and name not in self.kern.contextual and self.ft.get_char_index(code_point) != 0

    def _set_size(self, px: int) -> None:
        if px != self._size:
            self.ft.set_pixel_sizes(0, px)
            self._size = px

    def glyph(self, px: int, code_point: int) -> tuple[int, GlyphBox]:
        """(advance in 1/64 px, ink box) of the glyph at the pixel size, loaded with LOAD_FLAGS."""
        key = (px, code_point)
        got = self._glyphs.get(key)
        if got is None:
            if not self.holds(code_point):
                raise TargetError(f"{self.path.name}: no glyph the layout can measure for U+{code_point:04X}")
            self._set_size(px)
            self.ft.load_char(code_point, LOAD_FLAGS)
            g = self.ft.glyph
            m = g.metrics
            advance = _round_div(int(g.linearHoriAdvance) * SUBPX, _FT_LINEAR)
            x0, top = int(m.horiBearingX), int(m.horiBearingY)
            box = GlyphBox(x0, -top, x0 + int(m.width), int(m.height) - top)
            got = (advance, box)
            self._glyphs[key] = got
        return got

    def kerning(self, px: int, left: int, right: int) -> int:
        key = (left, right)
        units = self._pairs.get(key)
        if units is None:
            units = self.kern.units(left, right)
            self._pairs[key] = units
        return _round_div(units * px * SUBPX, self.upem) if units else 0

    def line(self, px: int) -> LineMetrics:
        self._set_size(px)
        m = self.ft.size
        return LineMetrics(int(m.ascender), -int(m.descender), int(m.height))


class PspTarget:
    """`ir.target.TargetFacts` for the PSP over the pinned faces (see the module text)."""

    def __init__(self, fonts: Mapping[Face, Path]) -> None:
        self._faces = {face: _FaceMetrics(path) for face, path in fonts.items()}

    def _face(self, face: Face) -> _FaceMetrics:
        f = self._faces.get(face)
        if f is None:
            raise TargetError(f"no {face} face was loaded")
        return f

    def has_glyph(self, face: Face, code_point: int) -> bool:
        return self._face(face).holds(code_point)

    def glyph_advance(self, face: Face, size: Size, code_point: int) -> int:
        return self._face(face).glyph(_px(size), code_point)[0]

    def glyph_box(self, face: Face, size: Size, code_point: int) -> GlyphBox:
        return self._face(face).glyph(_px(size), code_point)[1]

    def kerning(self, face: Face, size: Size, left: int, right: int) -> int:
        return self._face(face).kerning(_px(size), left, right)

    def line_metrics(self, face: Face, size: Size) -> LineMetrics:
        return self._face(face).line(_px(size))

    def screen(self) -> tuple[int, int]:
        """`spec/vram.toml` `meta.screen`: the frame buffer's visible size."""
        return SCREEN[0], SCREEN[1]

    def tiles(self) -> Tiles:
        """`spec/formats.toml` `meta.block` and `meta.tile_8888.payload_px`: one 8888 tile per cache block."""
        return Tiles(gf.META_BLOCK, gf.META_TILE_8888_PAYLOAD_PX)

    def costs(self) -> Costs:
        return psp_costs()

    def stored_crop(
        self, alpha: Any, scale: Fraction, anchor: tuple[int, int], region: tuple[int, int, int, int] | None
    ) -> tuple[int, int, int, int]:
        from . import texture

        placed = texture.place([alpha], scale, anchor, mask=True, region=region)  # the alpha channel resamples alone
        ys, xs = np.nonzero(placed.frames[0][..., 0] > 0)
        if not len(xs):
            return 0, 0, 0, 0
        fx, fy = placed.first
        return fx + int(xs.min()), fy + int(ys.min()), fx + int(xs.max()) + 1, fy + int(ys.max()) + 1

    def frame_col(self, origin_px: int, scale: Fraction) -> int:
        from . import resample

        return -resample.frame_start(origin_px, resample.scale16(scale))


def _blur_narrow() -> dict[int, tuple[float, float]]:
    """Every narrow width's measured blur cost without and with a rule transition (ms): Check 3 item 1's widths
    (spec/tests.toml check3.item1.widths) with the cost model's costs in their order, every odd narrow width among them
    (render.md section 7: the narrow path is priced as measured)."""
    widths = gt.CHECK3_ITEM1_WIDTHS
    assert len(widths) == len(gc.BLUR_COST_T0_US) == len(gc.BLUR_COST_T1_US), "a blur cost per measured width"
    out = {
        w: (t0 / 1000, t1 / 1000)
        for w, t0, t1 in zip(widths, gc.BLUR_COST_T0_US, gc.BLUR_COST_T1_US, strict=True)
        if w <= gc.BLUR_NARROW_TO_W
    }
    assert sorted(out) == list(range(3, gc.BLUR_NARROW_TO_W + 1, 2)), "every narrow width measured"
    return out


def psp_costs() -> Costs:
    """`spec/cost-model.toml` (Check 3's rates where it measured them, Stage 0's keys elsewhere; the rates and the
    coverage composites at their medians, the load's term apart: ruling LR-191), the culling grid's cell
    (`runtime.render.params`) and the runtime's caps on lights and streaks (`runtime.fx.params`)."""
    return Costs(
        budget_ms=gc.BUDGET_GE_FRAME_P99_MS,
        px_ns=gc.LAYER_OBJECT_NS_PX,
        screen_px=SCREEN[0] * SCREEN[1],
        clear_ms=gc.PASS_CLEAR_MS,
        rule_ms=gc.PASS_RULE_ALPHA_MS,
        copy_ms=gc.PASS_COPY_MS,
        composite_ms=gc.PASS_COMPOSITE_MS,
        filter_ms={
            int(g.Filter.BLEND): gc.PASS_QUAD_MS,
            int(g.Filter.ADD): gc.PASS_QUAD_MS,
            int(g.Filter.LUMA): gc.PASS_FILTER_A_MS,
            int(g.Filter.NEGATIVE): gc.PASS_NEGATIVE_MS,
        },
        blur_narrow_ms=_blur_narrow(),
        blur_wide_fit=(
            (gc.BLUR_WIDE_T0_FIXED_MS, gc.BLUR_WIDE_T0_NS_PX, gc.BLUR_WIDE_T0_MARGIN_MS),
            (gc.BLUR_WIDE_T1_FIXED_MS, gc.BLUR_WIDE_T1_NS_PX, gc.BLUR_WIDE_T1_MARGIN_MS),
        ),
        blur_narrow_to_w=gc.BLUR_NARROW_TO_W,
        blur_wide_from_w=gc.BLUR_WIDE_FROM_W,
        blur_factor_den=gc.BLUR_WIDE_FACTOR_DEN,
        blur_f_max=gc.BLUR_F_MAX,
        blur_screen=(SCREEN[0], SCREEN[1]),
        magnify_ms=gc.PASS_MAGNIFY_MS,
        warp_ms=float(gc.DIFFUSION_WARP_ESTIMATE_MS),
        window_ms={int(g.Window.ADV): gc.WINDOW_PASS_ADV_MS, int(g.Window.NVL): gc.WINDOW_PASS_NVL_MS},
        particle_ns=(gc.PARTICLES_GE_NS_DRAWN, gc.PARTICLES_CPU_NS_PARTICLE, gc.PARTICLES_CPU_NS_DRAWN),
        lights_drawn=gc.PARTICLES_DRAWN_PCT / 100,
        glow_ms=gc.PARTICLES_GLOW_BANDS_MS,
        streak_ns=(gc.PARTICLES_GE_NS_STREAK, gc.PARTICLES_CPU_NS_STREAK),
        streaks_drawn=gc.PARTICLES_STREAKS_DRAWN_PCT / 100,
        particles_max=params.RUNTIME_FX_PARAMS_PARTICLES_MAX,
        streaks_max=params.RUNTIME_FX_PARAMS_RAIN_STREAKS_MAX,
        masked_ns=gc.COVERAGE_MASKED_P50_NS_PX,
        box_ns=gc.COVERAGE_CLASS_C_P50_NS_PX,
        cell_px=params.RUNTIME_RENDER_PARAMS_CULLING_CELL_PX,
        frame_ms=gc.RATES_FRAME_US / 1000,
        load_ms=gc.LOAD_GE_P99_MS,
        minify_ns=gc.LAYER_MINIFY_NS_TEXEL,
        x_share_max=gc.REMEDY_X_ERROR_SHARE_MAX,
        misses_max=gc.MEASURED_GE_MISSES_MAX,
        # the causes the owner accepted over the budget (ruling LR-207; a site the PSP measured over with no remedy
        # within his error share, ruling LR-273); the lights' and the rain's are not among them
        accept=frozenset({"kept original", "masked composite", "layers", "blur", MEASURED_OVER}),
    )


def verified_fonts(folder: Path = FONTS_DIR, pins: Mapping[Face, FontPin] | None = None) -> dict[Face, Path]:
    """The pinned font files in `folder`, each checked against its SHA-256 (a missing file: FontMissingError, exit
    3; a different one: TargetError)."""
    out: dict[Face, Path] = {}
    for face, pin in (pins or font_pins()).items():
        path = folder / pin.file
        if not path.is_file():
            raise FontMissingError(f"{path}: the pinned {face} face is missing (tools/setup.sh --install)")
        digest = sha256_file(path)
        if digest != pin.sha256:
            raise TargetError(f"{path}: SHA-256 {digest}, the pin ({pin.release}) says {pin.sha256}: refused")
        out[face] = path
    return out


def psp_target(folder: Path = FONTS_DIR, pins: Mapping[Face, FontPin] | None = None) -> PspTarget:
    """The PSP target over the verified pinned faces."""
    return PspTarget(verified_fonts(folder, pins))
