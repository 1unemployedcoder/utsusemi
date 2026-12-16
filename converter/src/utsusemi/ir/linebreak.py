# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Line breaking of the layout pass (`layout`, text.md section 3): measured runs of glyphs, greedy filling of
lines with the target's advances and kerning, the widow rule, and Japanese line breaking (kinsoku) for the
Japanese fallback lines.

A run is measured glyph by glyph: each code point takes the first face that holds it (the line's language's
face, then the other language's face of the same weight: English text uses a few CJK characters, and the CJK
atlas holds exactly the used code points, text.md section 4); a code point neither face holds fails the layout
with the text unit's id. Pens are in sub-pixel units (`runtime.text.params.advance_subpixels`); kerning applies
between neighbours of the same face.

The first line of a run may have less room than the others (`first`): a message that continues on the row the
previous one left open (text.md section 3); when not even its first word fits there, that line stays empty and
the run starts on the next row.

The rows of a paragraph (`rows_of`): its forced line breaks, greedy lines (kinsoku for Japanese), the widow rule,
each line moved right by its first glyph's ink left of the pen, and its ruby centred above its base at the small
size (ADR-0033); the windows they are measured against (`runtime.text.params.window`) and the glyph record
(`formats.toml [text.glyph]`) the layout makes of them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from ..common import ConverterError
from ..gen import formats as fmt
from ..gen import params as p
from .target import Face, Size, TargetFacts
from .text import Text

NO_START = frozenset(
    chr(c)
    for c in (
        *(0x3001, 0x3002, 0x300D, 0x300F, 0xFF09, 0x21, 0x3F, 0xFF01, 0xFF1F),
        *(0x3041, 0x3043, 0x3045, 0x3047, 0x3049, 0x3063, 0x3083, 0x3085, 0x3087, 0x308E),
        *(0x30A1, 0x30A3, 0x30A5, 0x30A7, 0x30A9, 0x30C3, 0x30E3, 0x30E5, 0x30E7, 0x30EE, 0x30F5, 0x30F6, 0x30FC),
    )
)  # kinsoku (text.md section 3): no line starts with the ideographic comma or full stop, a closing bracket,
# ! or ?, or a small kana
NO_END = frozenset(chr(c) for c in (0x300C, 0x300E, 0xFF08))  # no line ends with an opening bracket
SPACE = " "
SUBPX = p.RUNTIME_TEXT_PARAMS_ADVANCE_SUBPIXELS
CONTINUE = "&"  # a text ending in it leaves its line open: the next message continues on it (one backlog entry)
FLAG_RUBY = 0x1  # formats.toml [text.glyph] flags bit 0
# formats.toml [text.glyph] flags: the spaces typed before the glyph, from this bit up, at most this many
SPACES_SHIFT, SPACES_MAX = fmt.TEXT_GLYPH_SPACES_SHIFT, fmt.TEXT_GLYPH_SPACES_MAX
EDGE_PX = 2  # pixels a line keeps free at each side for ink beyond the pen and the advance (side bearings)
OTHER: dict[Face, Face] = {"latin": "cjk", "cjk": "latin", "latin_bold": "cjk_bold", "cjk_bold": "latin_bold"}


class LineBreakError(ConverterError):
    """A code point no face holds, or a line no break can make fit, with the text unit's id."""


@dataclass(frozen=True)
class Cell:
    """A measured glyph: the code point, its face and size class, its pen offset from the line's start and its
    advance (sub-pixel units, the kerning to its left neighbour included in the offset), and its index in the
    measured text."""

    cp: int
    face: Face
    size: Size
    pen: int
    advance: int
    i: int = 0


def measure(facts: TargetFacts, text: str, lang_face: Face, size: Size, where: str) -> list[Cell]:
    """The cells of `text` laid end to end from pen 0 (see the module text)."""
    other = OTHER[lang_face]
    cells: list[Cell] = []
    pen = 0
    for i, ch in enumerate(text):
        cp = ord(ch)
        face = lang_face if facts.has_glyph(lang_face, cp) else other if facts.has_glyph(other, cp) else None
        if face is None:
            raise LineBreakError(f"{where}: no face holds U+{cp:04X}")
        if cells and cells[-1].face == face:
            pen += facts.kerning(face, size, cells[-1].cp, cp)
        adv = facts.glyph_advance(face, size, cp)
        cells.append(Cell(cp, face, size, pen, adv, i))
        pen += adv
    return cells


def _width(cells: Sequence[Cell]) -> int:
    """The extent of a line of cells, from its first pen to the last glyph's advance end."""
    return cells[-1].pen + cells[-1].advance - cells[0].pen if cells else 0


def _rebase(cells: Sequence[Cell]) -> list[Cell]:
    if not cells:
        return []
    p0 = cells[0].pen
    return [Cell(c.cp, c.face, c.size, c.pen - p0, c.advance, c.i) for c in cells]


def _strip(cells: Sequence[Cell]) -> list[Cell]:
    a, b = 0, len(cells)
    while b > a and chr(cells[b - 1].cp) == SPACE:
        b -= 1
    return list(cells[a:b])


def break_words(cells: Sequence[Cell], width: int, where: str, first: int | None = None) -> list[list[Cell]]:
    """Greedy lines of words (breaks at spaces; hyphenation off): each line as long as it fits; a word wider than
    a line is broken between its glyphs; the first line within `first` (see the module text)."""
    lines: list[list[Cell]] = []
    start = 0
    n = len(cells)
    while start < n:
        while start < n and chr(cells[start].cp) == SPACE and lines:
            start += 1
        if start >= n:
            break
        room = first if first is not None and not lines else width
        end, last_space = start, -1
        while end < n and _width(cells[start : end + 1]) <= room:
            if chr(cells[end].cp) == SPACE:
                last_space = end
            end += 1
        if end < n and last_space > start:
            end = last_space
        if room < width and (end == start or (end < n and last_space <= start)):
            lines.append([])  # not even the first word fits the open row: the run starts on the next row
            continue
        if end == start:
            raise LineBreakError(f"{where}: a glyph wider than the line")
        lines.append(_rebase(_strip(cells[start:end])))
        start = end
    return lines


def widow(lines: list[list[Cell]], width: int) -> list[list[Cell]]:
    """The widow rule (text.md section 3): a last line of one word takes the previous line's last word when that
    line keeps at least one word and the moved word fits."""
    if len(lines) < 2 or any(chr(c.cp) == SPACE for c in lines[-1]):
        return lines
    prev = lines[-2]
    spaces = [i for i, c in enumerate(prev) if chr(c.cp) == SPACE]
    if not spaces:
        return lines
    cut = spaces[-1]
    moved = prev[cut + 1 :]
    gap = prev[cut].advance
    last = lines[-1]
    shift = _width(moved) + gap
    joined = [*_rebase(moved), *[Cell(c.cp, c.face, c.size, c.pen + shift, c.advance, c.i) for c in last]]
    if not moved or _width(joined) > width:
        return lines
    space = Cell(prev[cut].cp, prev[cut].face, prev[cut].size, _width(moved), gap, prev[cut].i)
    joined.insert(len(moved), space)
    return [*lines[:-2], _rebase(_strip(prev[:cut])), joined]


def break_kinsoku(cells: Sequence[Cell], width: int, where: str, first: int | None = None) -> list[list[Cell]]:
    """Greedy lines of Japanese text, breaking between any two glyphs except where kinsoku forbids: the next line
    may not start with a NO_START glyph and a line may not end with a NO_END glyph (the break moves back); the
    first line within `first` (see the module text)."""
    lines: list[list[Cell]] = []
    start, n = 0, len(cells)
    while start < n:
        room = first if first is not None and not lines else width
        end = start
        while end < n and _width(cells[start : end + 1]) <= room:
            end += 1
        while start + 1 < end < n and (chr(cells[end].cp) in NO_START or chr(cells[end - 1].cp) in NO_END):
            end -= 1
        if end == start and room < width:
            lines.append([])  # nothing fits the open row: the run starts on the next row
            continue
        if end == start:
            raise LineBreakError(f"{where}: a glyph wider than the line")
        lines.append(_rebase(cells[start:end]))
        start = end
    return lines


# ---- the rows of a text ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    """A text area: its size in pixels and its line count."""

    style: str
    width: int
    height: int
    lines: int

    @property
    def pitch(self) -> int:
        return self.height // self.lines


def _window(style: str) -> Window:
    """A window of `runtime.text.params.window.<style>` (spec/modules.toml)."""
    name = f"RUNTIME_TEXT_PARAMS_WINDOW_{style.upper()}"
    return Window(style, getattr(p, f"{name}_TEXT_W"), getattr(p, f"{name}_TEXT_H"), getattr(p, f"{name}_LINES"))


WINDOWS = {style: _window(style) for style in ("adv", "nvl", "backlog", "choice")}
NAMEPLATE = _window("nameplate")


@dataclass(frozen=True)
class Glyph:
    """A glyph record: (face, size, code point), the pen origin on the baseline in whole pixels of the text area,
    flags."""

    face: Face
    size: Size
    cp: int
    x: int
    y: int
    flags: int = 0


@dataclass(frozen=True)
class Row:
    """A placed line: its cells, its size, its ruby cells (cell, x offset, the index of the base cell it follows),
    the ruby's lift above the baseline, the baseline (sub-pixels), the line's top when it is positioned
    (sub-pixels), and whether it is an overlay run."""

    cells: tuple[Cell, ...]
    size: Size
    ruby: tuple[tuple[Cell, int, int], ...] = ()
    ruby_lift: int = 0
    baseline: int = 0
    top: int | None = None
    overlay: bool = False


def round_px(v: int) -> int:
    """Sub-pixels to the nearest whole pixel, halves up."""
    return (2 * v + SUBPX) // (2 * SUBPX)


def face_of(lang: str, bold: bool = False) -> Face:
    if lang == "jp":
        return "cjk_bold" if bold else "cjk"
    return "latin_bold" if bold else "latin"


def displayed(t: Text) -> tuple[list[str], bool]:
    """The paragraphs as shown (the continuation mark removed) and whether the text continues into the next."""
    paras = list(t.paragraphs)
    cont = bool(paras) and paras[-1].rstrip().endswith(CONTINUE)
    if cont:
        paras[-1] = paras[-1].rstrip()[: -len(CONTINUE)]
    return paras, cont


def auto_bytes(t: Text) -> int:
    """MSG.auto_bytes (ADR-0031, script.md section 6): the displayed text's bytes, UTF-8 for English, Shift-JIS
    for a Japanese line (line breaks not counted)."""
    paras, _ = displayed(t)
    text = "".join(paras).replace("\n", "")
    return len(text.encode("cp932", "replace") if t.lang == "jp" else text.encode("utf-8"))


def rows_of(
    facts: TargetFacts,
    t: Text,
    para: str,
    size: Size,
    w: Window,
    bold: bool = False,
    lead: int | None = None,
) -> list[Row]:
    """The rows of one paragraph: its forced line breaks, greedy lines (kinsoku for Japanese), the widow rule, its
    ruby. With `lead` (sub-pixels) the first line starts there (a continued row's end, a placement's pen) and
    has the rest of the line's room; an empty first row then means the text starts on the next row."""
    face = face_of(t.lang, bold)
    out: list[Row] = []
    pos = 0
    width = (w.width - 2 * EDGE_PX) * SUBPX
    for n, chunk in enumerate(para.split("\n")):
        cells = measure(facts, chunk, face, size, t.id)
        cells = [replace(c, i=c.i + pos) for c in cells]
        pos += len(chunk) + 1
        first = width - lead if lead is not None and n == 0 else None
        if not cells:
            out.append(Row((), size))
            continue
        if first is not None and first <= 0:
            lines: list[list[Cell]] = [[], *_lines(t, cells, width, None)]
        else:
            lines = _lines(t, cells, width, first)
        rows = [Row(_inset(facts, line), size) for line in lines]
        if first is not None and lead is not None and rows[0].cells:
            rows[0] = replace(rows[0], cells=tuple(replace(c, pen=c.pen + lead) for c in rows[0].cells))
        out += rows
    return _with_ruby(facts, t, para, out, w, face)


def _lines(t: Text, cells: list[Cell], width: int, first: int | None) -> list[list[Cell]]:
    if t.lang == "jp":
        return break_kinsoku(cells, width, t.id, first)
    return widow(break_words(cells, width, t.id, first), width)


def _inset(facts: TargetFacts, line: Sequence[Cell]) -> tuple[Cell, ...]:
    """A line moved right by its first glyph's ink left of the pen (a whole number of pixels; the line width keeps
    EDGE_PX free on each side for it), so no ink leaves the text area's left edge."""
    if not line:
        return ()
    first = line[0]
    lead = facts.glyph_box(first.face, first.size, first.cp).x0
    shift = -(lead // SUBPX) * SUBPX if lead < 0 else 0
    return tuple(replace(c, pen=c.pen + shift) for c in line)


def _with_ruby(facts: TargetFacts, t: Text, para: str, rows: list[Row], w: Window, face: Face) -> list[Row]:
    """Each ruby centred above the first occurrence of its base after the previous ruby's (ADR-0033), following
    the last glyph of its base in the row."""
    at = 0
    for base, reading in t.ruby:
        k = para.find(base, at) if base else -1
        if k < 0:
            continue  # the ruby's base is in another paragraph of the text: it rides with that one
        at = k + len(base)
        span = set(range(k, at))
        for n, r in enumerate(rows):
            idx = [j for j, c in enumerate(r.cells) if c.i in span]
            if not idx:
                continue
            under = [r.cells[j] for j in idx]
            rcells = measure(facts, reading, face, "small", t.id)
            mid = (under[0].pen + under[-1].pen + under[-1].advance) // 2
            width = rcells[-1].pen + rcells[-1].advance if rcells else 0
            x = min(max(0, mid - width // 2), w.width * SUBPX - width)
            top = min(facts.glyph_box(c.face, c.size, c.cp).y0 for c in under)
            bottom = max((facts.glyph_box(c.face, c.size, c.cp).y1 for c in rcells), default=0)
            lift = max(r.ruby_lift, bottom - top + SUBPX)
            rows[n] = replace(r, ruby=r.ruby + tuple((c, x, idx[-1]) for c in rcells), ruby_lift=lift)
            break
    return rows
