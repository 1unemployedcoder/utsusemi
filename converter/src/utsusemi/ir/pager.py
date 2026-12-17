# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The pages pass 3 (`layout`) fills (ADR-0034; docs/design/subsystems/text.md sections 2-3; `layout`'s module text
states the rules): the window's line pitch, a page being filled (`PageBuf`) and one unit's pages (`Pager`: rows placed
below each other or at their own top, positioned rows moved down past ink they would meet, overlay runs just inside the
area, a full page continued on the next), the glyph records a page is made of (`finish`) and INV-CONV-3 on each page
(`check_page`). A window page's id is its place in the unit's pages; its edits count the rows placed or continued, so a
path's key names the page as it stood (`layout`, `pageflow.Paths`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from ..common import ConverterError
from ..gen import params
from . import linebreak as lb
from .linebreak import FLAG_RUBY, SUBPX, WINDOWS, Glyph, Row, Window, round_px
from .pageflow import page_id
from .target import Face, Size, SizeClass, TargetFacts

PAGE_GLYPHS_MAX = params.RUNTIME_TEXT_PARAMS_PAGE_GLYPHS_MAX  # a page's and its name plate's records (ruling LR-17)
SIDE_STYLES = ("backlog", "choice")  # the side pages' styles: a choice's options, a backlog-only text


class LayoutError(ConverterError):
    """A page that breaks INV-CONV-3, or a text the layout cannot place, with its key."""


@dataclass(frozen=True)
class Page:
    """A page: its id (unit-local), window style, language, glyphs, the speaker's name-plate run, the glyph ranges of
    its positioned rows (each its own run for the order check) and of its overlay runs (the text-flood's instances,
    which may overlap each other)."""

    id: str
    style: str
    lang: str
    glyphs: tuple[Glyph, ...]
    speaker: tuple[Glyph, ...] = ()
    runs: tuple[tuple[int, int], ...] = ()
    overlays: tuple[tuple[int, int], ...] = ()


def ceil_px(v: int) -> int:
    """Sub-pixels to whole pixels, rounded up."""
    return -(-v // SUBPX)


def row_pitch(facts: TargetFacts, w: Window, size: Size, face: Face) -> tuple[int, int]:
    """(pitch, descent) in sub-pixels for a row of the size in the window (see the module text)."""
    body = facts.line_metrics(face, "body")
    m = facts.line_metrics(face, size)
    pitch = w.pitch * SUBPX * m.height // body.height
    return pitch, pitch * m.descent // (m.ascent + m.descent)


def _px_of(facts: TargetFacts, face: Face, size: Size) -> int:
    """A size's height for ordering rows of mixed sizes (the face's line height at it)."""
    return facts.line_metrics(face, size).height


class PageBuf:
    """The page being filled (an accumulator, not a record)."""

    def __init__(self, id_: str, window: Window, lang: str) -> None:
        self.id = id_
        self.window = window
        self.lang = lang
        self.rows: list[Row] = []
        self.speaker: tuple[Glyph, ...] = ()
        self.positioned = False  # a positioned row is on the page: later rows move down past any ink they meet
        self.edits = 0  # rows placed or continued: a path's key names the page as it stood (`layout._key`)


class Pager:
    """One unit's pages as its texts are laid out (an accumulator)."""

    def __init__(self, unit: str, facts: TargetFacts) -> None:
        self.unit = unit
        self.facts = facts
        self.pages: list[Page] = []
        self.side: list[Page] = []  # side pages (`_side`): after the window's, whose ids are their places (`selected`)
        self.buf: PageBuf | None = None
        self.size: SizeClass = "body"
        self.bold = False

    # ---- vertical model ---------------------------------------------------------------------------------------

    def _ink(self, row: Row) -> tuple[int, int, int, int]:
        """The row's ink box relative to its pen origin and baseline (sub-pixels), its ruby's included."""
        f = self.facts
        boxes = [(c.pen, f.glyph_box(c.face, c.size, c.cp)) for c in row.cells if chr(c.cp) != " "]
        boxes += [(c.pen + x, replace(b, y0=b.y0 - row.ruby_lift, y1=b.y1 - row.ruby_lift))
                  for c, x, _ in row.ruby for b in (f.glyph_box(c.face, c.size, c.cp),)]  # fmt: skip
        if not boxes:
            return 0, 0, 0, 0
        return (
            min(pen + b.x0 for pen, b in boxes),
            min(b.y0 for _, b in boxes),
            max(pen + b.x1 for pen, b in boxes),
            max(b.y1 for _, b in boxes),
        )

    def _fits(self, buf: PageBuf, row: Row) -> Row | None:
        """The row placed on the page (below the page's rows, at its own top when positioned, just inside the
        area when an overlay run), or None when it would leave the text area."""
        if row.overlay:
            return self._overlay(buf.window, row)
        face = row.cells[0].face if row.cells else "latin"
        pitch, descent = row_pitch(self.facts, buf.window, row.size, face)
        top_ink = -self._ink(row)[1]
        if row.top is not None:
            base = max(row.top + pitch - descent + row.ruby_lift, row.top + ceil_px(top_ink) * SUBPX)
        elif buf.rows:
            base = buf.rows[-1].baseline + pitch + row.ruby_lift
        else:  # the first row: lower than its pitch when its ink (a taller glyph of the other face, ruby) needs it
            base = max(pitch - descent + row.ruby_lift, ceil_px(top_ink) * SUBPX)
        if buf.positioned or row.top is not None:
            while base + descent <= buf.window.height * SUBPX and self._meets(buf, row, base):
                base += pitch  # the first free line at or below its place (text.md section 3, positioned text)
        else:  # a row of a face whose ink is taller than its pitch (a bold run below a row of the other face) moves
            # down by its pitch until its ink meets no row's (INV-CONV-3); a row whose ink meets none keeps its line
            while base + descent <= buf.window.height * SUBPX and self._meets(buf, row, base, 0):
                base += pitch
        if base + descent > buf.window.height * SUBPX:
            return None
        return replace(row, baseline=base)

    def _boxes(self, row: Row, base: int, margin: int = SUBPX) -> list[tuple[int, int, int, int]]:
        """The row's ink boxes on the page at a baseline, `margin` (default a pixel) wider on every side (rounding)."""
        f = self.facts
        out = [(c.pen, base, f.glyph_box(c.face, c.size, c.cp)) for c in row.cells if chr(c.cp) != " "]
        out += [(c.pen + x, base - row.ruby_lift, f.glyph_box(c.face, c.size, c.cp)) for c, x, _ in row.ruby]
        return [(x + b.x0 - margin, y + b.y0 - margin, x + b.x1 + margin, y + b.y1 + margin) for x, y, b in out]

    def _meets(self, buf: PageBuf, row: Row, base: int, margin: int = SUBPX) -> bool:
        """Whether the row's ink at `base` meets the ink of a row already on the page (overlay runs aside), each box
        `margin` wider on every side."""
        mine = self._boxes(row, base, margin)
        if not mine:
            return False
        top, bottom = min(b[1] for b in mine), max(b[3] for b in mine)
        for other in buf.rows:
            if other.overlay:
                continue
            theirs = self._boxes(other, other.baseline, margin)
            if not theirs or min(b[1] for b in theirs) >= bottom or max(b[3] for b in theirs) <= top:
                continue
            if any(p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3] for p in mine for q in theirs):
                return True
        return False

    def _overlay(self, w: Window, row: Row) -> Row:
        """An overlay run at its placement (its ink's top at the placement's top), moved by whole pixels just
        inside the area where its ink, as the glyphs are rounded, would leave it."""
        f = self.facts
        ink = [(round_px(c.pen) * SUBPX, f.glyph_box(c.face, c.size, c.cp)) for c in row.cells if chr(c.cp) != " "]
        if not ink:
            return replace(row, baseline=0)
        x0, x1 = min(x + b.x0 for x, b in ink), max(x + b.x1 for x, b in ink)
        y0, y1 = min(b.y0 for _, b in ink), max(b.y1 for _, b in ink)
        right, bottom = w.width * SUBPX, w.height * SUBPX
        dx = ceil_px(-x0) if x0 < 0 else -ceil_px(x1 - right) if x1 > right else 0
        base = round_px((row.top or 0) - y0) * SUBPX
        if base + y0 < 0:
            base += ceil_px(-(base + y0)) * SUBPX
        if base + y1 > bottom:
            base -= ceil_px(base + y1 - bottom) * SUBPX
        cells = tuple(replace(c, pen=c.pen + dx * SUBPX) for c in row.cells)
        return replace(row, cells=cells, baseline=base)

    # ---- pages ------------------------------------------------------------------------------------------------

    def new_page(self, style: str, lang: str) -> PageBuf:
        """Close the page and open the next: a window page's id is its place, a side page's is apart (lane HWRUN2)."""
        self.close()
        id_ = f"{self.unit}/s{len(self.side)}" if style in SIDE_STYLES else page_id(self.unit, len(self.pages))
        self.buf = PageBuf(id_, WINDOWS[style], lang)
        return self.buf

    def close(self) -> None:
        if self.buf is not None:
            page = finish(self.buf)
            check_page(self.facts, page, WINDOWS[page.style])
            (self.side if page.style in SIDE_STYLES else self.pages).append(page)
            self.buf = None

    def glyph_count(self) -> int:
        """The glyph records of the page so far (spaces make none: _finish)."""
        return sum(sum(chr(c.cp) != " " for c in r.cells) + len(r.ruby) for r in self.buf.rows) if self.buf else 0

    def open_end(self) -> int | None:
        """Where the page's last row ends (sub-pixels), for a message that continues on it; None without rows."""
        if self.buf is None or not self.buf.rows:
            return None
        last = self.buf.rows[-1]
        if last.overlay:
            return None  # an overlay run (the text-flood's instance) is not a line to continue
        return last.cells[-1].pen + last.cells[-1].advance if last.cells else 0

    def join(self, row: Row) -> None:
        """Continue the page's last row with `row` (its pens already after the row's end)."""
        assert self.buf is not None and self.buf.rows
        last = self.buf.rows.pop()
        n = len(last.cells)
        size = max((last.size, row.size), key=lambda s: _px_of(self.facts, row.cells[0].face, s))
        merged = replace(
            last,
            cells=last.cells + row.cells,
            size=size,
            ruby=last.ruby + tuple((c, x, k + n) for c, x, k in row.ruby),
            ruby_lift=max(last.ruby_lift, row.ruby_lift),
        )
        placed = self._fits(self.buf, merged)
        if placed is None:
            raise LayoutError(f"{self.unit}: a continued row no longer fits the {self.buf.window.style} text area")
        self.buf.rows.append(placed)
        self.buf.edits += 1

    def add_rows(self, rows: Sequence[Row], style: str, lang: str, where: str) -> int:
        """Place rows on the current page, opening pages (continued by the same MSG) as each fills; the number of
        pages opened. A positioned row that does not fit fails (text.md section 3)."""
        opened = 0
        for row in rows:
            buf = self.buf or self.new_page(style, lang)
            placed = self._fits(buf, row)
            if placed is None and row.top is not None:
                raise LayoutError(f"{where}: positioned text leaves the {style} text area (INV-CONV-3)")
            if placed is None:
                buf = self.new_page(style, lang)
                opened += 1
                placed = self._fits(buf, row)
                if placed is None:
                    raise LayoutError(f"{self.unit}: a line taller than the {style} text area")
            buf.rows.append(placed)
            buf.edits += 1
            buf.positioned = buf.positioned or placed.top is not None
        return opened


def finish(buf: PageBuf) -> Page:
    glyphs: list[Glyph] = []
    runs: list[tuple[int, int]] = []
    overlays: list[tuple[int, int]] = []
    for r in buf.rows:
        start = len(glyphs)
        y = round_px(r.baseline)
        ry = round_px(r.baseline - r.ruby_lift)
        after: dict[int, list[tuple[lb.Cell, int]]] = {}
        for c, x, k in r.ruby:
            after.setdefault(k, []).append((c, x))
        spaces = 0  # the spaces before the next glyph of the row: each a typing node (formats.toml [text.glyph])
        for k, c in enumerate(r.cells):
            if chr(c.cp) == " ":
                spaces += 1
            else:
                if spaces > lb.SPACES_MAX:
                    raise LayoutError(f"page {buf.id}: {spaces} spaces in a row exceed the glyph record's count")
                glyphs.append(Glyph(c.face, c.size, c.cp, round_px(c.pen), y, spaces << lb.SPACES_SHIFT))
                spaces = 0
            glyphs += [
                Glyph(rc.face, rc.size, rc.cp, round_px(rc.pen + x), ry, FLAG_RUBY) for rc, x in after.get(k, ())
            ]
        if r.overlay:
            overlays.append((start, len(glyphs)))
        elif r.top is not None:
            runs.append((start, len(glyphs)))
    if len(glyphs) + len(buf.speaker) > PAGE_GLYPHS_MAX:  # the window's copy of the page it shows (ruling LR-17)
        raise LayoutError(
            f"page {buf.id}: {len(glyphs)} glyph records and a name plate of {len(buf.speaker)} pass the window's "
            f"{PAGE_GLYPHS_MAX} (runtime.text.params.page_glyphs_max)"
        )
    return Page(buf.id, buf.window.style, buf.lang, tuple(glyphs), buf.speaker, tuple(runs), tuple(overlays))


Box = tuple[int, int, int, int]


def check_page(facts: TargetFacts, page: Page, w: Window) -> None:
    """INV-CONV-3 on one page (see the module text): ink inside the area, glyphs in order within a row (a
    positioned row or an overlay run is a row of its own), and no glyph's ink meeting the ink of a glyph of
    another row (overlay runs: inside the area, in order within each)."""
    in_overlay = {k for a, b in page.overlays for k in range(a, b)}
    rows: dict[tuple[int, int, int], list[Box]] = {}
    last_x: dict[tuple[int, int, int], int] = {}
    run = {k: n for n, (a, b) in enumerate((*page.runs, *page.overlays), 1) for k in range(a, b)}
    for k, gl in enumerate(page.glyphs):
        b = facts.glyph_box(gl.face, gl.size, gl.cp)
        box = (gl.x * SUBPX + b.x0, gl.y * SUBPX + b.y0, gl.x * SUBPX + b.x1, gl.y * SUBPX + b.y1)
        if box[0] < 0 or box[1] < 0 or box[2] > w.width * SUBPX or box[3] > w.height * SUBPX:
            raise LayoutError(
                f"page {page.id}: U+{gl.cp:04X} at ({gl.x}, {gl.y}) leaves the {w.style} text area (INV-CONV-3)"
            )
        key = (run.get(k, 0), gl.y, gl.flags & FLAG_RUBY)
        if gl.x < last_x.get(key, gl.x):
            raise LayoutError(f"page {page.id}: glyphs out of order in the row at {gl.y} (INV-CONV-3)")
        last_x[key] = gl.x
        if k not in in_overlay:
            rows.setdefault(key, []).append(box)
    _check_rows(page, rows)


def _check_rows(page: Page, rows: Mapping[tuple[int, int, int], list[Box]]) -> None:
    bands: list[tuple[int, int, tuple[int, int, int]]] = []
    for key, boxes in rows.items():
        inked = [bx for bx in boxes if bx[3] > bx[1] and bx[2] > bx[0]]
        if inked:
            bands.append((min(bx[1] for bx in inked), max(bx[3] for bx in inked), key))
    bands.sort()
    for i, (_a0, a1, ak) in enumerate(bands):
        for b0, _b1, bk in bands[i + 1 :]:
            if b0 >= a1:
                break
            for p0 in rows[ak]:
                for q in rows[bk]:
                    if p0[0] < q[2] and q[0] < p0[2] and p0[1] < q[3] and q[1] < p0[3]:
                        raise LayoutError(f"page {page.id}: the rows at {ak[1]} and {bk[1]} overlap (INV-CONV-3)")
