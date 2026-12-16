# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: text.md section 5 (the draw in palette runs), engine/src/text/text_draw.c's emission and the
# runtime's bytes per GE call (`runtime.gpu.params.port_bytes`), rulings LR-24, LR-29, LR-39, LR-54.
"""The display-list bytes a page's text draw takes at most (rulings LR-24, LR-29: the page model the per-frame list
check adds to render's, LR-39, LR-54: `psp.framelist`), from the bytes each GE call adds (`psp.listbytes`: one source).

The runtime draws a frame's sprites (text.md section 5) in two passes, the shadows then the glyphs, each the name
plate's records then the page's; a record whose bitmap in that pass is empty draws nothing. Consecutive sprites of one
palette are a run (the shadow pass is one; in the glyph pass a run is a stretch of one colour): its palette loaded
(`CLUT`), its slots reserved in one batch (`BATCH` of its sprites: every record of the run with a bitmap, typed or not),
and per atlas page of the run a bind (`TEX`, `TEX_FLUSH`), a modulation (`MODULATE`) and a draw call (`DRAW`); a glyph
mid-fade is drawn on its own, at most a bind, a modulation and a draw more. Around them: every palette written once
into the list's memory (`LIST_MEMORY` of the shadow's and the colours' sixteen 8888 entries each), the blend set and
turned on and off, texturing turned on, the base modulation after (`BLEND`, three `SET`, `MODULATE`), and the
window's panel under the text (its `FILL` with texturing turned off, a `SET`; ruling LR-126). So a page's
largest frame is at most that sum with every record revealed and, per pass, the glyphs fading at once (the speed
table's longest fade over its glyph interval, rounded up: `ir.plan`'s speeds) each drawn alone; this is an upper bound
of what the runtime's draw adds (its binds and modulations are skipped where the GE already has them).

`measure` gives per unit the most bytes one of its pages' draws takes, and the interface texts' most: the text a frame
of that unit may draw (`psp.framelist` adds it to render's bytes of the frame)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import params
from . import atlas
from . import bytecode as bc
from . import listbytes as lb

LEVELS = gf.TEXT_GLYPH_ATLAS_ALPHA_LEVELS  # a glyph palette's entries
CLUTS = 1 + len(params.RUNTIME_TEXT_PARAMS_COLOURS)  # the shadow's palette and one per colour
SHADOW = -1  # the shadow pass's palette, besides the colours' indices


class TextListError(ConverterError):
    """A page whose records name a glyph the atlas lacks."""


def fixed() -> int:
    """What a frame with sprites adds besides its runs: the palettes, the blend on and off, texturing on, the base
    modulation after, the window's panel (its fill, texturing off: text_draw.c)."""
    return lb.list_memory(CLUTS * LEVELS * 4) + lb.BLEND + 3 * lb.SET + lb.MODULATE + lb.FILL + lb.SET


def page_call() -> int:
    """One atlas page's draw of a run (or a glyph mid-fade drawn alone): a bind, a modulation, a draw call."""
    return lb.TEX + lb.TEX_FLUSH + lb.MODULATE + lb.DRAW


@dataclass(frozen=True)
class Ink:
    """A record as a pass draws it: its palette (`SHADOW` or the glyph's colour) and the atlas page of its bitmap, None
    for an empty bitmap (it draws nothing and takes no slot)."""

    palette: int
    page: int | None


def page_bytes(passes: Sequence[Sequence[Ink]], fading: int) -> int:
    """The most display-list bytes a page's draw takes (see the module text): `passes` the records of each pass in the
    walk's order (the plate's then the page's), `fading` the most glyphs fading at once."""
    total = 0
    for records in passes:
        total += min(fading, sum(1 for r in records if r.page is not None)) * page_call()
        k = 0
        while k < len(records):  # a run: the consecutive records of one palette
            e = k
            while e < len(records) and records[e].palette == records[k].palette:
                e += 1
            pages = [r.page for r in records[k:e] if r.page is not None]
            if pages:
                total += lb.CLUT + lb.batch(len(pages)) + len(set(pages)) * page_call()
            k = e
    return total + fixed() if total else 0


def inks(page: bc.Page, glyph: Callable[[bc.Glyph], atlas.Entry]) -> tuple[list[Ink], list[Ink]]:
    """A page's records as the two passes draw them: the shadow pass and the glyph pass, each the plate's then the
    page's (`glyph`: a record's atlas entry). A glyph's colour is the bytecode's (the window style's first)."""
    records = [*page.speaker, *page.glyphs]
    entries = [glyph(g) for g in records]
    shadow = [Ink(SHADOW, e.shadow.page if e.shadow.w and e.shadow.h else None) for e in entries]
    glyphs = [Ink(0, e.glyph.page if e.glyph.w and e.glyph.h else None) for e in entries]
    return shadow, glyphs


def fading(speeds: Iterable[tuple[int, int, int]]) -> int:
    """The most glyphs of a page fading in at once under the speed table (glyph interval, fade, form feed; us): a
    speed's fade over its glyph interval, rounded up (a speed that fades with no interval is `cli.plan`'s failure)."""
    return max((-(-f // gi) for gi, f, _ in speeds if f and gi), default=0)


@dataclass(frozen=True)
class Pages:
    """The pages' draws (`measure`): per unit (by name) and page style the most bytes one of its pages takes, the
    interface texts' most, and the glyphs fading at once the bound assumed."""

    units: Mapping[str, Mapping[str, int]]
    interface: int
    fading: int

    @property
    def most(self) -> int:
        return max([self.interface, *(n for styles in self.units.values() for n in styles.values())])


def measure(pages: Iterable[tuple[str | None, bc.Page]], a: atlas.Atlas, fading: int) -> Pages:
    """Every page's draw (see the module text); `pages` each with its unit's name (None: an interface text)."""

    def glyph(g: bc.Glyph) -> atlas.Entry:
        try:
            return a.entries[a.glyph_id(g.face, g.size, g.cp)]
        except atlas.AtlasError as e:
            raise TextListError(str(e)) from e

    units: dict[str, dict[str, int]] = {}
    interface = 0
    for unit, p in pages:
        n = page_bytes(inks(p, glyph), fading)
        if unit is None:
            interface = max(interface, n)
        else:
            styles = units.setdefault(unit, {})
            styles[p.style] = max(styles.get(p.style, 0), n)
    return Pages(units, interface, fading)
