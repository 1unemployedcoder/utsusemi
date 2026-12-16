# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""What the middle may know about the target (docs/design/subsystems/converter.md section 3): one declared
interface, a `typing.Protocol`, that the back end implements (`psp.target`) and the command line passes in,
so `ir` never imports `psp` (A-DEP-2, critic C-26).

Its members grow with the passes that consume them: the glyph metrics (the layout pass, ADR-0034), the screen's size
(the framing, wave 4: the camera's window into the canvas, render.md section 1), the tile geometry (the working set and
the preload plan, wave 4: render.md section 10, resources.md section 4), the GE cost model (the cost pass, wave 4:
render.md sections 3.3, 6, 9 and 12); the VRAM map with the pass that needs it. Metrics are in 1/64 px
(spec/modules.toml `runtime.text.params.advance_subpixels`), at the pixel size of a size class (or an exact pixel
size), with the load flags the atlas renders with, so the layout and the atlas cannot disagree."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Literal, Protocol

# the body face of the English text, the face of the Japanese fallback lines, and their bold weights (0x14c)
Face = Literal["latin", "cjk", "latin_bold", "cjk_bold"]
SizeClass = Literal["small", "body", "plate", "large", "title"]  # text.md section 3: the size classes of the layout
# a size class, or an exact pixel size (the text-flood's growing instances, ruling W3-R7)
Size = SizeClass | int


@dataclass(frozen=True)
class GlyphBox:
    """A glyph's ink box as the atlas draws it, relative to the pen on the baseline (x right, y down), in 1/64 px:
    the left and top edges included, the right and bottom ones excluded."""

    x0: int
    y0: int
    x1: int
    y1: int


@dataclass(frozen=True)
class LineMetrics:
    """A face at a size class: ascent and descent above and below the baseline, and the distance from one
    baseline to the next, in 1/64 px."""

    ascent: int
    descent: int
    height: int


@dataclass(frozen=True)
class Tiles:
    """The target's tile geometry (render.md section 10, resources.md section 4): the bytes of one cache block, which
    holds one 8888 tile, and the payload of a tile's side in texels (its side less a gutter on each edge)."""

    block_bytes: int
    payload_px: int

    def blocks(self, width: int, height: int) -> int:
        """The cache blocks a picture of width x height stored texels takes as 8888 tiles (0 for an empty one)."""
        return -(-width // self.payload_px) * -(-height // self.payload_px)


@dataclass(frozen=True)
class Costs:
    """The target's GE cost model and frame budget (render.md sections 3.3, 5, 6, 9; `spec/cost-model.toml`): passes
    in ms, rates in ns per covered pixel or per live light or rain streak; the GE's budget per frame, the culling grid's
    cell, the runtime's caps on live lights and streaks."""

    budget_ms: float  # the GE's work per frame, p99 (INV-TIME-3)
    px_ns: float  # a covered pixel of a background, an object or a picture's variant
    screen_px: int  # the screen's pixels: a layer covers at most these
    clear_ms: float  # pass 2: a frame with no background
    rule_ms: float  # pass 1: a rule mask through the ramp into the alpha byte
    copy_ms: float  # pass 5: the commit frame's copy into SNAP
    composite_ms: float  # pass 6: a transition's composite of SNAP
    filter_ms: Mapping[int, float]  # pass 7 by filter kind (`enums.filter`)
    # pass 8 (render.md section 7): per narrow width its measured cost without and with a rule transition in the frame;
    # the wide path's line, per those two (fixed ms, ns per pixel its passes draw, the margin above it); the widths of
    # each path, the factor's divisor and largest value, and the screen (width, rows) the passes cover
    blur_narrow_ms: Mapping[int, tuple[float, float]]
    blur_wide_fit: tuple[tuple[float, float, float], tuple[float, float, float]]
    blur_narrow_to_w: int
    blur_wide_from_w: int
    blur_factor_den: int
    blur_f_max: int
    blur_screen: tuple[int, int]
    magnify_ms: float  # pass 9
    warp_ms: float  # diffusion's option B, the warp of the scene band (render.md section 8.1)
    window_ms: Mapping[int, float]  # pass 10 by window style (`enums.window`)
    particle_ns: tuple[float, float, float]  # a drawn light's GE work, a live light's CPU update, a drawn light's draw
    lights_drawn: float  # the share of the live lights a frame draws (analysis note A-18)
    glow_ms: float  # the lights' glow: its band passes over the screen when a light is drawn (render.md section 8)
    streak_ns: tuple[float, float]  # a drawn rain streak's GE work, a live one's CPU update
    streaks_drawn: float  # the share of the live rain streaks an image draws (analysis note A-18)
    particles_max: int  # the runtime's caps
    streaks_max: int
    masked_ns: float  # a moving masked sprite's coverage composite per pixel of its footprint (render.md section 5)
    box_ns: float  # a class-C cross-fade's coverage composite per screen pixel of its difference box (section 9)
    cell_px: int  # the side of a cell of the culling grid (render.md section 6)
    # every rate above is a median beside the load (Check 3 item 12, ruling LR-191): a frame adds the list's fixed time
    # and, once, what the load adds from its median to its p99, but a frame whose blur is priced (a p99: render.md 6)
    frame_ms: float = 0.0
    load_ms: float = 0.0
    # a texel a picture drawn below its chain level's scale reads beyond its pixels, its tiles' binds with it (Check 3
    # item 12's `minify`)
    minify_ns: float = 0.0
    # the owner's decisions of 2026-12-11 (ruling LR-207): the GE remedy moves a class-C pair to class X only where its
    # approximation's error area is at most this share of the pair's frame; and a frame over the budget with no remedy
    # left whose cause is one of `accept` (a pair kept in class C, the masked composite, the pictures and passes, the
    # blur) is accepted as listed, not failed (defaults: every pair movable, nothing accepted)
    x_share_max: float = 1.0
    accept: frozenset[str] = frozenset()
    # a PSP run's GE misses over the budget a site may show and still be measured within it (spec/cost-model.toml
    # [measured]: its p99 hides its costliest frames; lane COSTLOOP)
    misses_max: int = 0

    def blur_factor(self, w: int, shift: int) -> int:
        """The reduction factor the runtime draws a box of width w with under `factor_shift` `shift` (render.md section
        7, fx_blur.c): none up to the narrow path's widths, else the largest power of two at most w / the divisor, times
        two to the shift, at most the largest factor; a narrow width shifted takes the smallest wide factor."""
        f = 1
        while w > self.blur_narrow_to_w and 2 * f <= w // self.blur_factor_den:
            f *= 2
        for _ in range(shift):
            f = min(2 * f, self.blur_f_max)
        return f

    def blur_px(self, w: int, f: int) -> int:
        """The pixels the wide path's passes draw over the screen for a box of width w at factor f >= 2 (fx_blur.c, band
        by band): the log2(f) halvings (the band's width less its last's), the reduced band's margins of m + 1, the
        reduced box's 2m + 1 taps over the reduced band and its two columns, the interpolation back over the band; m the
        box's half-width in reduced pixels."""
        sw, rows = self.blur_screen
        m = (w + f - 1) // (2 * f)
        return rows * (2 * sw - sw // f + 2 * (m + 1) + (2 * m + 1) * (sw // f + 2))

    def blur_ms(self, w: int, shift: int, transition: bool) -> float:
        """The blur's price for a box of width w (odd, at least 3) under `factor_shift` `shift`, with or without a rule
        transition in the frame (render.md section 7, ruling LR-179): a narrow width as measured, a wide one the line
        through the measured wide widths over its pixels plus its margin."""
        f = self.blur_factor(w, shift)
        if f == 1:
            return self.blur_narrow_ms[w][1 if transition else 0]
        fixed, ns, margin = self.blur_wide_fit[1 if transition else 0]
        return fixed + ns * self.blur_px(w, f) / 1e6 + margin


class TargetFacts(Protocol):
    """The target's facts the passes ask for (members added by the waves that consume them)."""

    def has_glyph(self, face: Face, code_point: int) -> bool:
        """Whether the face holds a glyph for the code point."""
        ...

    def glyph_advance(self, face: Face, size: Size, code_point: int) -> int:
        """The glyph's advance at the size class, in 1/64 px."""
        ...

    def glyph_box(self, face: Face, size: Size, code_point: int) -> GlyphBox:
        """The glyph's ink box at the size class (the layout's overflow and overlap check, INV-CONV-3)."""
        ...

    def kerning(self, face: Face, size: Size, left: int, right: int) -> int:
        """The kerning between two code points at the size class, in 1/64 px (0 when the face has none)."""
        ...

    def line_metrics(self, face: Face, size: Size) -> LineMetrics:
        """The face's line metrics at the size class."""
        ...

    def screen(self) -> tuple[int, int]:
        """The screen's width and height in pixels: the camera's window into the canvas (render.md section 1)."""
        ...

    def tiles(self) -> Tiles:
        """The tile geometry of a stored picture (8888 everywhere: an upper bound of the blocks, decision D10 of wave
        4; the texture encoder's T8 choice can only lower it)."""
        ...

    def stored_crop(
        self, alpha: Any, scale: Fraction, anchor: tuple[int, int], region: tuple[int, int, int, int] | None
    ) -> tuple[int, int, int, int]:
        """The alpha crop of a picture's variant as the texture encoder stores it (x0, y0, x1, y1 in its lattice frame,
        the last two exclusive; all zero: none): `alpha` the picture's alpha (h, w; uint8), resampled to `scale` (of
        canvas scale) on the lattice anchored at `anchor` (px), within `region` (source px) for a crop chain's level."""
        ...

    def frame_col(self, origin_px: int, scale: Fraction) -> int:
        """The lattice column, about the origin a picture is drawn with (px), of its stored frame's first column at
        `scale` (render.md section 10: minus the origin's ceiling at the stored scale)."""
        ...

    def costs(self) -> Costs:
        """The GE cost model and the frame budgets (the cost pass, render.md section 12)."""
        ...
