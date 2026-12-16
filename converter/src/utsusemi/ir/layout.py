# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 3 of the converter, `layout` (ADR-0034; docs/design/subsystems/text.md sections 2-3): every text the
units show, laid out offline into pages of positioned glyphs with the target's metrics (`TargetFacts`), and
the units' `PAGE` ops and `MSG` operands that show them.

- Windows: the bottom window (ADV), the full page (NVL), the backlog view's page and a choice option's line of
  `runtime.text.params.window` (the last two, and the name plate, provisional until the owner's look at the
  Stage 3 slice). Each window's lines sit on a fixed pitch, its text height over its line count; the descent
  below each baseline is the pitch's share of the face's descent, and a larger size or a ruby row takes
  proportionally more. A choice's options and a backlog-only text are side pages, after the window's (`_side`).
- Messages: a message whose predecessor ended its line (the line-end flag, and no continuation mark `&`)
  starts a page in ADV and a row in NVL; one whose predecessor left its line open continues on that row, where
  the predecessor's text ended (as the original engine's cursor does). Lines accumulate until a page break, a
  style change or overflow. A text longer than the page continues on the next page under the same MSG (the
  long-unit split, text.md section 2): the MSG's `pages` operand counts the pages it spans (ruling LR-17); each
  further paragraph of an n:m text starts a page in ADV, a row in NVL (text.md
  section 3). A page holds one language: a message in the other language starts a page.
- Lines: greedy filling with advances and kerning, breaks at spaces, the widow rule; Japanese fallback lines
  break by kinsoku (`linebreak`). The weight (0x14c) picks the bold faces. Ruby sits centred above its base at
  the small size (ADR-0033); the speaker's name is its own run (the name plate).
- Positioned text (0x146 / 0x147): the placement the front end normalised to its source text area (`Place`)
  maps proportionally into the window's text area: the pen starts at the same share of the width, the line's
  top at the same share of the free height (the height less one line pitch), so the source's last line stays
  the last; a placement in character cells then goes to the nearest line of the window's grid (the source's
  lines are closer than the PSP's: 4 or 5 lines in the bottom window against 3, 14 or 19 on the page against
  13); a translated unit takes the translation's own placement, or none (the flow) when the translation has
  none (text.md section 3, "the EN position wins"); lines after the first wrap to the area's left edge (an
  adaptation: where the original wraps is inside its engine's text output). On a page
  that holds a positioned row, a row whose ink would meet another row's moves down a line at a time to the first
  free line (the source draws over; the PSP's metrics differ, so the same place can collide here and not there).
  A positioned line that would leave the text area fails the conversion with its key.
- The text-flood (`Flood`, rulings W3-R7, W3-R8): one message inside a loop drawn at each pass as one more
  instance, each at its own exact pixel size and placement (overlay runs: they may overlap each other, and each
  is moved just inside the area). The layout makes one page per possible count k (1 to the loop's maximum),
  holding the first k instances and the message after the loop as the original shows it on the same page; the
  `PAGE` before the loop's head selects page k from the loop's count (`select` = count - 1), the loop's
  `MSG.reveal_end` is (size counter - first + 1) x the instance's glyphs and the message after it reveals
  (size counter - first) x those glyphs plus its own, both computed in a register before the MSG.
- Glyph records (`formats.toml [text.glyph]`): the glyph by (face, size, code point), symbolic until the
  atlas (wave 5) numbers it; the pen origin in whole pixels of the text area (the pen accumulates in sub-pixels
  and each glyph is rounded, text.md section 3); flags (bit 0 ruby; bits 1-7 the spaces before the glyph in its row,
  each a typing node that draws nothing: the original types every space inside a line, ruling W3-R48; a line drops
  its trailing spaces and a wrap the space it breaks at, so a row's spaces precede a glyph of the message whose text
  holds them). A row's ruby glyphs follow the
  base glyph they sit over, so a later message joining the row never reorders what an earlier one revealed.
- A page and its name plate hold at most `runtime.text.params.page_glyphs_max` glyph records together (the window copies
  the page it shows; ruling LR-17): a page beyond it fails the build.
- INV-CONV-3: every glyph's ink box lies inside its text area, no two rows' ink overlaps and glyphs advance in
  order within a row (an overlay run: inside the area and in order within itself); a page that breaks it fails
  the conversion with its key.
- What the layout cannot know yet is listed, not guessed: a message whose window style differs by the path
  that reaches it (the timeline decides: listed `style-by-path`).
- Every unit's lines are found from its own block (ruling LR-53: the runtime's backlog and page restore walk the
  unit's ops from its start, never a caller's): a unit's first message opens its own page, as every message whose
  predecessor in the unit is none does, unless its text only continues another's page (an n:m row's empty piece,
  `ir.text`); such a first message fails the layout (`cli.textlayout.first_without_page`): a restating `PAGE`
  would clear the caller's page and type it again, which the original does not show.
- Paths (INV-CONV-6, ruling LR-245; `pageflow`): the layout walks the body in order, as the runtime's page restore and
  backlog read it, and follows the unit's jumps: a message continues a page only where every path that reaches it
  (both sides of every branch, a branch on `skipping` among them) brings that page as body order has it; where paths
  bring other pages (a label they jump to, a loop's head) the next message starts a page of its own, which every path
  shows alike, listed `page-by-path` where a path that continued a page now shows it cleared. A blank NVL row (a line
  break) past the page's end ends the page: the next message starts the next one with its PAGE. The pages the
  pass makes (`pager`) are checked on every path by `pageflow.check` (`cli.textlayout.path_findings`).
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction

from ..gen import ops as g
from . import linebreak as lb
from . import model as ir
from . import pageflow
from .linebreak import (
    EDGE_PX,
    NAMEPLATE,
    SUBPX,
    WINDOWS,
    Glyph,
    Row,
    Window,
    auto_bytes,
    displayed,
    face_of,
    round_px,
    rows_of,
)
from .pageflow import page_id as page_id  # re-exported: a page's id and the pages after it (`pageflow`)
from .pageflow import selected as selected
from .pager import PAGE_GLYPHS_MAX as PAGE_GLYPHS_MAX  # re-exported: the page model's names its callers name here
from .pager import LayoutError as LayoutError
from .pager import Page as Page
from .pager import Pager, ceil_px
from .pager import check_page as check_page
from .pager import row_pitch as row_pitch
from .target import Face, SizeClass, TargetFacts
from .text import Place, Text, Texts

SIZE_ORDER: tuple[SizeClass, ...] = ("small", "body", "large", "title")
FLOOD_REG = g.LIMITS["regs"] - 1  # the register the text-flood's reveal count is computed in


PAGE_STYLE = {"adv": 0, "nvl": 1, "backlog": 2, "choice": 3}  # formats.toml [text.page] style
_SIDE = ("BACKLOG_ADD", "CHOICE")  # the ops laid out on side pages (`pager.SIDE_STYLES` their styles)


@dataclass(frozen=True)
class Flood:
    """The text-flood of one message (see the module text): its instances' exact pixel sizes and placements, the
    variable holding the size counter at the message and its value at the first instance, and the label of the
    loop's head."""

    sizes: tuple[int, ...]
    places: tuple[Place, ...]
    counter: ir.Val
    first: int
    head: str
    count: ir.Val  # the variable holding the loop's pass count before its head


@dataclass(frozen=True)
class _FloodPages:
    """A text-flood waiting for the message after its loop: the flood, the instances' rows (unplaced), the glyphs
    of one instance, the body index of the loop's head, the MSG's site, style and language."""

    flood: Flood
    rows: tuple[Row, ...]
    each: int
    head: int
    src: int
    style: str
    lang: str


@dataclass(frozen=True)
class Directive:
    """A layout input of the front end, acting before the unit's body item `at`: a page break, a line break, a
    cursor placement (`place`: the original's own, None when it is not known), a font (size class and weight),
    or the text-flood of the message at `at`."""

    at: int
    src: int
    kind: str  # page_break | line_break | cursor | font | flood | indent (auto mode counts one byte more)
    size: SizeClass | None = None
    bold: bool = False
    place: Place | None = None
    flood: Flood | None = None


@dataclass(frozen=True)
class UnitLayout:
    """A unit laid out: the unit with its PAGE ops and MSG operands, its pages, what waits for a fact, its counts,
    and per item of the unit it was laid out from (and its end) the index in the laid-out body where its items
    start (a folded command's position, `Directive.at`, carried over); the save list's strings its SAVE_INFO ops set,
    by source offset (`ir.text.save_strings`: no glyphs, the system's dialog shows them)."""

    unit: ir.Unit
    pages: tuple[Page, ...]
    pending: tuple[tuple[int, str], ...]
    counts: Mapping[str, int]
    index: tuple[int, ...] = ()
    strings: Mapping[int, str] = field(default_factory=dict)


def speaker_run(facts: TargetFacts, t: Text) -> tuple[Glyph, ...]:
    """The speaker's name-plate run, at the plate size and the regular weight (the original's name window has a
    font of its own, larger than the text's: LR-207 1.3), on the plate's one line as a page's first row sits on its
    line (the pitch's share of the descent below the baseline, lower where the ink needs it); a name whose ink leaves
    the plate, in width or in height, fails (INV-CONV-3)."""
    if not t.speaker:
        return ()
    face = face_of(t.lang)
    cells = lb.measure(facts, t.speaker, face, "plate", t.id)
    if cells and cells[-1].pen + cells[-1].advance > NAMEPLATE.width * SUBPX:
        raise LayoutError(f"{t.id}: the speaker's name is wider than the name plate (INV-CONV-3)")
    inked = [(c, facts.glyph_box(c.face, c.size, c.cp)) for c in cells if chr(c.cp) != " "]
    pitch, descent = row_pitch(facts, NAMEPLATE, "body", face)  # the plate's own line (its height: the plate size's)
    base = round_px(max(pitch - descent, ceil_px(max((-b.y0 for _, b in inked), default=0)) * SUBPX))
    if any(base * SUBPX + b.y0 < 0 or base * SUBPX + b.y1 > NAMEPLATE.height * SUBPX for _, b in inked):
        raise LayoutError(f"{t.id}: the speaker's name is taller than the name plate (INV-CONV-3)")
    return tuple(Glyph(c.face, c.size, c.cp, round_px(c.pen), base) for c, _ in inked)


# ---- the unit ------------------------------------------------------------------------------------------------


class _Walk:
    """The state of one unit's walk (an accumulator, not a record): the style, whether every path agrees on it,
    whether the previous message ended its line, the placement for the next message, and the unit's new body,
    pending sites and counts."""

    def __init__(self, style: str, known: bool) -> None:
        self.style = style
        self.known = known
        self.line_done = True
        self.place: Place | None = None  # the original's cursor placement before the next message
        self.indent = 0  # the next message's extra auto byte (an `indent` directive)
        self.flood: Flood | None = None
        self.flood_pages: _FloodPages | None = None
        self.body: list[ir.Item] = []
        self.index: list[int] = []  # per item walked so far, where its items start in `body` (`UnitLayout.index`)
        self.pending: list[tuple[int, str]] = []
        self.counts: dict[str, int] = {}
        self.merged = False  # the paths here bring other pages than body order (`pageflow.Paths`): `_settle`
        self.continued: set[str] = set()  # ... the languages of the pages they continue

    def count(self, k: str, n: int = 1) -> None:
        self.counts[k] = self.counts.get(k, 0) + n


def _key(pg: Pager, w: _Walk) -> Hashable:
    """The page the walk would continue at the next message, as it stands (`pageflow.Paths`): the page buffer, its
    edits and whether its line ended; None where the next message starts a page whatever came (no page open, or an ADV
    line ended); MERGED with the languages of the pages its paths continue where the walk is merged already."""
    if w.merged:
        return pageflow.MERGED, frozenset(w.continued)
    if pg.buf is None or (w.style == "adv" and w.line_done):
        return None
    return pg.buf, pg.buf.edits, w.line_done


def _merge(w: _Walk, keys: list[Hashable]) -> None:
    """A merged label (`pageflow.Paths.arrive`): the walk merged, with the languages of the pages its paths continue
    (`_key`: a page's, or a merged walk's)."""
    langs = set(w.continued) if w.merged else set()
    for k in keys:
        if isinstance(k, tuple) and k[0] == pageflow.MERGED:
            langs |= k[1]
        elif isinstance(k, tuple):
            langs.add(k[0].lang)
    w.continued, w.merged = langs, True


def _settle(pg: Pager, w: _Walk, src: int, lang: str | None = None) -> None:
    """A message (in `lang`) or a line break where the walk is merged: its page starts anew, which every path shows
    alike; listed `page-by-path` where a path that reaches it brings a page it would continue (that path shows it
    cleared)."""
    if w.merged:
        pg.close()
        w.merged, w.line_done = False, True
        if lang in w.continued or (lang is None and w.continued):
            w.count("flow.page_by_path")
            w.pending.append((src, "page-by-path"))


def _text(texts: Texts, tid: str, where: str) -> Text:
    t = texts.by_id.get(tid)
    if t is None:
        raise LayoutError(f"{where}: text unit {tid} has no text (pass 2)")
    return t


def _directive(d: Directive, pg: Pager, w: _Walk, facts: TargetFacts) -> None:
    if w.flood_pages is not None and d.kind in ("page_break", "flood"):
        _flood_pages(pg, w, facts, None)
    if d.kind == "page_break":
        pg.close()
        w.line_done, w.merged = True, False
    elif d.kind == "line_break":
        if pg.buf is not None and w.style == "nvl":
            _settle(pg, w, d.src)
        if pg.buf is not None and w.style == "nvl":
            if pg._fits(pg.buf, Row((), pg.size)) is None:  # a blank row past the page's end: the next message's
                pg.close()  # page starts the next (its PAGE), as a row would not fit (record 461)
                w.count("nvl.blank_row_page")
            else:
                pg.add_rows([Row((), pg.size)], w.style, pg.buf.lang, f"{pg.unit} site {d.src:#x}")
            w.line_done = True
    elif d.kind == "cursor":
        w.place = d.place
    elif d.kind == "indent":
        w.indent = 1
    elif d.kind == "font" and d.size is not None:
        pg.size, pg.bold = d.size, d.bold
    elif d.kind == "flood" and d.flood is not None:
        w.flood = d.flood
    else:
        raise LayoutError(f"{pg.unit} site {d.src:#x}: layout directive {d.kind!r}")


def _place_of(t: Text, w: _Walk) -> Place | None:
    """The placement a message takes: a translated unit the translation's own (or the flow), a Japanese line the
    original's (text.md section 3)."""
    if t.lang != "jp" and w.place is not None and t.place is None:
        w.count("positioned.translation_flows")
    return t.place if t.lang != "jp" else w.place


def _positioned(pg: Pager, place: Place, win: Window, face: Face) -> tuple[int, int] | None:
    """(pen, top) in sub-pixels of a placement in the window (see the module text); None where the source refuses
    it in this style."""
    y = place.y(win.style)
    if y is None:
        return None
    pitch, _ = row_pitch(pg.facts, win, "body", face)
    top = round(y * (win.height * SUBPX - pitch))
    if place.grid:  # a placement in character cells: its line goes to the nearest line of the window's grid
        top = round(Fraction(top, pitch)) * pitch
    return round(place.x * (win.width - 2 * EDGE_PX) * SUBPX), top


def _lay_out(t: Text, pg: Pager, w: _Walk, facts: TargetFacts, place: Place | None, new_page: bool, where: str) -> int:
    """A message's rows on the current page (positioned, continuing the open row, or below), opening the pages it
    runs over; the number of pages opened."""
    paras, _ = displayed(t)
    win = WINDOWS[w.style]
    face = face_of(t.lang, pg.bold)
    opened = 0
    for k, para in enumerate(paras):
        if k and w.style == "adv":
            pg.new_page(w.style, t.lang)
            opened += 1
        lead, top = None, None
        at = _positioned(pg, place, win, face) if k == 0 and place is not None else None
        if k == 0 and place is not None and at is None:
            w.count("positioned.refused")  # the source leaves the cursor where it is: the text follows on
        join = k == 0 and at is None and not w.line_done and not new_page and pg.open_end() is not None
        if at is not None:
            lead, top = at
            w.count("positioned")
        elif join:
            lead = pg.open_end()
        rows = rows_of(facts, t, para, pg.size, win, pg.bold, lead)
        if top is not None:
            rows[0] = replace(rows[0], top=top)
            w.count("positioned.wrapped", int(len(rows) > 1))
        if join and rows and rows[0].cells:
            pg.join(rows[0])
            w.count("msg.joined_row")
            rows = rows[1:]
        elif join and rows:
            rows = rows[1:]  # nothing fits the open row: the text starts on the next one
        opened += pg.add_rows(rows, w.style, t.lang, where)
    return opened


def _msg(o: ir.Op, t: Text, pg: Pager, w: _Walk, facts: TargetFacts) -> list[ir.Item]:
    """A message's pages: the PAGE before it when it opens one, its MSG with reveal_end, auto_bytes and its line end
    (the command's, dropped when the displayed text ends in the continuation mark, as the original's message handler
    drops it, census a99abe5292620a89:332-339; ruling W3-R32)."""
    assert o.src is not None
    where = f"{pg.unit} site {o.src:#x}"
    if not w.known:
        w.pending.append((o.src, "style-by-path"))
    paras, cont = displayed(t)
    place = _place_of(t, w)
    out: list[ir.Item] = []
    opened = 0
    _settle(pg, w, o.src, t.lang)
    if not t.continues:
        new_page = pg.buf is None or pg.buf.lang != t.lang or (w.line_done and w.style == "adv")
        if new_page:
            buf = pg.new_page(w.style, t.lang)
            if w.style == "adv":
                buf.speaker = speaker_run(facts, t)
            out.append(_page(o.src, buf.id))
        opened = _lay_out(t, pg, w, facts, place, new_page, where)
    if opened:
        w.count("msg.multi_page")
    _ruby_counts(t, paras, o.src, w)
    reveal = pg.glyph_count()
    w.line_done = not cont and bool(_flag(o, "flags") & g.MsgFlags.LINE_END)
    flags = int(_flag(o, "flags") & ~g.MsgFlags.LINE_END | (g.MsgFlags.LINE_END if w.line_done else 0))
    args = _with(o, reveal_end=ir.imm(reveal), auto_bytes=auto_bytes(t) + w.indent, flags=flags, pages=opened + 1)
    out.append(replace(o, args=args))
    w.place, w.indent = None, 0
    w.count(f"msg.{w.style}")
    return out


def _page(src: int, page: str, select: ir.Val | None = None) -> ir.Op:
    return ir.op("PAGE", src, page=ir.TextRef(page), select=select or ir.imm(0))


def _ruby_counts(t: Text, paras: Sequence[str], src: int, w: _Walk) -> None:
    w.count("ruby.placed", sum(1 for base, _ in t.ruby if base and any(base in para for para in paras)))
    if any(not base or not any(base in para for para in paras) for base, _ in t.ruby):
        w.pending.append((src, "ruby-base-not-in-text"))


def _flood(o: ir.Op, t: Text, pg: Pager, w: _Walk, facts: TargetFacts, fl: Flood) -> list[ir.Item]:
    """The text-flood's instances (laid out with the message after the loop, `_flood_pages`) and the loop's MSG
    with its computed reveal (see the module text)."""
    assert o.src is not None
    where = f"{pg.unit} site {o.src:#x}"
    heads = [k for k, it in enumerate(w.body) if isinstance(it, ir.Label) and it.name == fl.head]
    if len(heads) != 1 or len(fl.sizes) != len(fl.places) or not fl.sizes:
        raise LayoutError(f"{where}: the text-flood's loop head {fl.head!r} or its instances do not match")
    win = WINDOWS[w.style]
    pg.close()
    w.merged = False
    paras, _ = displayed(t)
    text = " ".join(paras)
    face = face_of(t.lang, pg.bold)
    rows: list[Row] = []
    for size, place in zip(fl.sizes, fl.places, strict=True):
        cells = tuple(lb.measure(facts, text, face, size, t.id))
        at = _positioned(pg, place, win, face)
        if at is None:
            raise LayoutError(f"{where}: a text-flood instance placed outside the {w.style} text area")
        pen, top = at
        rows.append(Row(tuple(replace(c, pen=c.pen + pen) for c in cells), size, top=top, overlay=True))
    each = sum(1 for ch in text if ch != " ")
    w.flood_pages = _FloodPages(fl, tuple(rows), each, heads[0], o.src, w.style, t.lang)
    w.count("flood.instances", len(fl.sizes))
    reg = ir.Val(g.ValKind.REG, FLOOD_REG)
    calc = [
        ir.op("CALC", o.src, dst=reg, op=int(g.Calc.SUB), a=fl.counter, b=ir.imm(fl.first - 1)),
        ir.op("CALC", o.src, dst=reg, op=int(g.Calc.MUL), a=reg, b=ir.imm(each)),
    ]
    w.line_done, w.place, w.flood = False, None, None
    w.count(f"msg.{w.style}")
    return [*calc, replace(o, args=_with(o, reveal_end=reg, auto_bytes=auto_bytes(t)))]


def _flood_pages(pg: Pager, w: _Walk, facts: TargetFacts, follow: tuple[ir.Op, Text] | None) -> list[ir.Item]:
    """The text-flood's pages, one per count k holding the first k instances and the message after the loop (when
    one follows on the page), the selecting PAGE before the loop's head, and that message's computed reveal."""
    pf = w.flood_pages
    assert pf is not None
    w.flood_pages, w.merged = None, False
    where = f"{pg.unit} site {pf.src:#x}"
    first_id = ""
    own: set[int] = set()
    for k in range(1, len(pf.rows) + 1):
        counted = dict(w.counts)  # the message after the loop is counted once, not once per page
        buf = pg.new_page(pf.style, pf.lang)
        first_id = first_id or buf.id
        pg.add_rows(pf.rows[:k], pf.style, pf.lang, where)
        if follow is not None:
            o, t = follow
            if pf.style == "adv":
                buf.speaker = speaker_run(facts, t)
            if t.lang != pf.lang or _lay_out(t, pg, w, facts, _place_of(t, w), True, where):
                raise LayoutError(f"{where}: the message after the text-flood does not fit the flood's page")
            own.add(pg.glyph_count() - k * pf.each)
        if k < len(pf.rows):
            w.counts = counted
    pg.close()
    w.count("flood.pages", len(pf.rows))
    reg = ir.Val(g.ValKind.REG, FLOOD_REG)
    select = [
        ir.op("CALC", pf.src, dst=reg, op=int(g.Calc.SUB), a=pf.flood.count, b=ir.imm(1)),
        _page(pf.src, first_id, reg),
    ]
    w.body[pf.head : pf.head] = select  # the items walked since the loop's head start that much later
    w.index[:] = [k + len(select) if k > pf.head else k for k in w.index]
    if follow is None:
        return []
    o, t = follow
    if len(own) != 1:
        raise LayoutError(f"{where}: the message after the text-flood lays out differently by the count")
    _ruby_counts(t, displayed(t)[0], o.src or 0, w)
    calc = [
        ir.op("CALC", o.src, dst=reg, op=int(g.Calc.SUB), a=pf.flood.counter, b=ir.imm(pf.flood.first)),
        ir.op("CALC", o.src, dst=reg, op=int(g.Calc.MUL), a=reg, b=ir.imm(pf.each)),
        ir.op("CALC", o.src, dst=reg, op=int(g.Calc.ADD), a=reg, b=ir.imm(own.pop())),
    ]
    w.line_done, w.place = True, None  # the page closes with it (each count has its own page)
    w.count(f"msg.{w.style}")
    return [*calc, replace(o, args=_with(o, reveal_end=reg, auto_bytes=auto_bytes(t)))]


def _flag(o: ir.Op, name: str) -> int:
    v = o[name]
    return v if isinstance(v, int) else 0


def _with(o: ir.Op, **values: ir.Value) -> tuple[ir.Value, ...]:
    names = [x.name for x in o.spec.fixed] + ([o.spec.list_name] if o.spec.list_name else [])
    return tuple(values.get(n, v) for n, v in zip(names, o.args, strict=True))


def _side(o: ir.Op, pg: Pager, texts: Texts, facts: TargetFacts, w: _Walk) -> ir.Op:
    """A backlog-only page or a choice's option pages: side pages, apart from the window's ids (`new_page`)."""
    keep, pg.buf = pg.buf, None  # the window's page stays open across them
    refs: list[ir.TextRef] = []
    style = "backlog" if o.name == "BACKLOG_ADD" else "choice"
    items = o["page"] if o.name == "BACKLOG_ADD" else o["options"]
    for ref in items if isinstance(items, tuple) else (items,):
        assert isinstance(ref, ir.TextRef)
        t = _text(texts, ref.unit, f"{pg.unit} site {o.src}")
        buf = pg.new_page(style, t.lang)
        rows = [r for para in displayed(t)[0] for r in rows_of(facts, t, para, "body", WINDOWS[style])]
        if pg.add_rows(rows, style, t.lang, f"{pg.unit} site {o.src}"):
            raise LayoutError(f"{t.id}: a {style} text longer than its page (INV-CONV-3)")
        refs.append(ir.TextRef(buf.id))
        pg.close()
        w.count(f"page.{style}")
    pg.buf = keep
    if o.name == "BACKLOG_ADD":
        return replace(o, args=_with(o, page=refs[0]))
    return replace(o, args=_with(o, options=tuple(refs)))


def layout_unit(
    unit: ir.Unit,
    texts: Texts,
    directives: Sequence[Directive],
    facts: TargetFacts,
    entry: tuple[str, bool] = ("adv", True),
    styles: Mapping[int, str] | None = None,
) -> UnitLayout:
    """The unit's pages and its body with PAGE ops and MSG operands (see the module text); `entry` the window style
    the unit starts in and whether every path agrees on it, `styles` the style the timeline's replay met each message
    in (by source offset): where it is not the body order's, the message starts a page in it, as a style change. The
    unit's jumps are followed (`pageflow.Paths`): walked again with the labels a backward jump disagreed with merged,
    until none is new."""
    by_at: dict[int, list[Directive]] = {}
    for d in directives:
        by_at.setdefault(d.at, []).append(d)
    merged: dict[str, list[Hashable]] = {}
    while True:
        pg, w, paths = _walk(unit, texts, by_at, facts, entry, styles or {}, merged)
        if paths.conflicts.keys() <= merged.keys():
            break
        merged |= {k: v for k, v in paths.conflicts.items() if k not in merged}
    pg.close()
    pages = tuple(pg.pages)
    w.count("pages", len(pages) + len(pg.side))
    msgs = [o for o in w.body if isinstance(o, ir.Op) and o.name == "MSG"]
    w.count("pages.continued", sum(_flag(o, "pages") - 1 for o in msgs))  # the pages a MSG continues on
    return UnitLayout(
        ir.Unit(unit.name, unit.revision, tuple(w.body)),
        (*pages, *pg.side),
        tuple(w.pending),
        dict(sorted(w.counts.items())),
        tuple(w.index),
    )


def _walk(
    unit: ir.Unit,
    texts: Texts,
    by_at: Mapping[int, Sequence[Directive]],
    facts: TargetFacts,
    entry: tuple[str, bool],
    styles: Mapping[int, str],
    merged: Mapping[str, list[Hashable]],
) -> tuple[Pager, _Walk, pageflow.Paths]:
    """One walk of the unit's body in order (`layout_unit`)."""
    pg = Pager(f"{unit.file_hash:016x}", facts)  # page ids and messages name the file by its hash
    w = _Walk(entry[0], entry[1])
    paths = pageflow.Paths(unit.body, merged)
    for i, it in enumerate([*unit.body, None]):
        w.index.append(len(w.body))
        for d in by_at.get(i, ()):
            _directive(d, pg, w, facts)
        if it is None:
            break
        if isinstance(it, ir.Label) and w.flood is None and w.flood_pages is None:  # the flood's loop: its own pages
            merge, keys = paths.arrive(it.name, _key(pg, w))
            if merge:
                _merge(w, keys)
        _item(it, unit, texts, pg, w, facts, styles)
        paths.passed(i, _key(pg, w))
    if w.flood_pages is not None:
        _flood_pages(pg, w, facts, None)
    return pg, w, paths


def _item(
    it: ir.Item, unit: ir.Unit, texts: Texts, pg: Pager, w: _Walk, facts: TargetFacts, styles: Mapping[int, str]
) -> None:
    """One body item laid out into the walk's body."""
    if w.flood_pages is not None and isinstance(it, ir.Op) and it.name in ("WINDOW_STYLE", *_SIDE):
        _flood_pages(pg, w, facts, None)
    if isinstance(it, ir.Op) and it.name == "WINDOW_STYLE":
        pg.close()
        w.style, w.known, w.line_done, w.merged = ("nvl" if it["style"] == g.Window.NVL else "adv"), True, True, False
    if not (isinstance(it, ir.Op) and it.name == "MSG"):
        w.body.append(_side(it, pg, texts, facts, w) if isinstance(it, ir.Op) and it.name in _SIDE else it)
        return
    assert it.src is not None
    by_path = styles.get(it.src)
    if by_path is not None:
        if by_path != w.style:
            pg.close()
            w.style, w.line_done, w.merged = by_path, True, False
        w.known = True
    t = _text(texts, f"{unit.file_hash:016x}:{it.src:x}", f"{unit.file_hash:016x} site {it.src:#x}")
    if w.flood is not None:
        w.body += _flood(it, t, pg, w, facts, w.flood)
    elif w.flood_pages is not None:
        w.body += _flood_pages(pg, w, facts, (it, t))
    else:
        w.body += _msg(it, t, pg, w, facts)
