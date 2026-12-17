# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (made-up words, a fixed-advance target).
"""Passes 2 and 3 (utsusemi.ir.text, utsusemi.ir.layout, utsusemi.ir.linebreak): texts attached from alignment
rows (1:1, n:m merges and splits, the Japanese fallback, unmatched rows, rows missing), line breaking (greedy,
widow, kinsoku), pages (ADV, NVL, the long-unit split and its continued pages, a line left open continuing on
its row), positioned text (the translation's own placement winning), the text-flood, bold faces, ruby, name
plates, glyph records, and INV-CONV-3: a glyph outside its text area or overlapping another row fails the
conversion."""

from __future__ import annotations

from fractions import Fraction
from typing import Any

import pytest

from utsusemi.gen import ops as g
from utsusemi.ir import layout as lay
from utsusemi.ir import linebreak as lb
from utsusemi.ir import model as m
from utsusemi.ir import pager
from utsusemi.ir import text as tx
from utsusemi.ir.target import Costs, Face, GlyphBox, LineMetrics, Size, TargetFacts, Tiles
from utsusemi.psp.target import PspTarget, psp_costs

REV = "0123456789abcdef"
ADV = 7 * 64  # every glyph's advance (sub-pixels)
PX = {"small": 11, "body": 15, "plate": 18, "large": 20, "title": 26}


def _px(size: Size) -> int:
    return size if isinstance(size, int) else PX[size]


class Facts:
    """A target with a fixed advance and ink box per size, ASCII in the Latin faces, U+3000..U+30FF in the CJK
    ones (regular and bold alike), kerning only for the pair A V."""

    def has_glyph(self, face: Face, code_point: int) -> bool:
        return code_point < 0x80 if face.startswith("latin") else 0x3000 <= code_point < 0x3100

    def glyph_advance(self, face: Face, size: Size, code_point: int) -> int:
        return ADV * _px(size) // 15 if face.startswith("latin") else _px(size) * 64

    def glyph_box(self, face: Face, size: Size, code_point: int) -> GlyphBox:
        if code_point == 0x20:
            return GlyphBox(0, 0, 0, 0)
        return GlyphBox(0, -_px(size) * 44, _px(size) * 40, _px(size) * 12)

    def kerning(self, face: Face, size: Size, left: int, right: int) -> int:
        return -64 if (left, right) == (0x41, 0x56) else 0

    def line_metrics(self, face: Face, size: Size) -> LineMetrics:
        return LineMetrics(_px(size) * 70, _px(size) * 20, _px(size) * 85)

    def screen(self) -> tuple[int, int]:
        return 480, 272

    def tiles(self) -> Tiles:
        return Tiles(65536, 126)

    def costs(self) -> Costs:
        return psp_costs()

    def stored_crop(
        self, alpha: Any, scale: Fraction, anchor: tuple[int, int], region: tuple[int, int, int, int] | None
    ) -> tuple[int, int, int, int]:
        return PspTarget({}).stored_crop(alpha, scale, anchor, region)

    def frame_col(self, origin_px: int, scale: Fraction) -> int:
        return PspTarget({}).frame_col(origin_px, scale)


FACTS: TargetFacts = Facts()


def _src(id_: str, text: str, kind: str = "msg", speaker: str = "") -> tx.Source:
    return tx.Source(id_, kind, text, speaker)


def _row(cls: str, originals: tuple[str, ...], *texts: str, copy: str = "en", speaker: str = "Ann") -> tx.Row:
    return tx.Row(copy, cls, originals, tuple(tx.Translated(t, speaker) for t in texts), "doc:1")


# ---- pass 2 ---------------------------------------------------------------------------------------------------


def test_text_one_to_one_fallback_blank_and_unmatched() -> None:
    srcs = [_src("f:10", "jp one"), _src("f:20", "jp two", speaker="J"), _src("f:30", "  ")]
    rows = [
        _row("1:1", ("f:10",), "Hello there."),
        _row("jp_only", ("f:20",)),
        _row("jp_only", ("f:30",)),
        _row("en_only", (), "An extra line."),
    ]
    got = tx.attach(srcs, rows)
    assert got.by_id["f:10"] == tx.Text("f:10", "msg", "en", "en", ("Hello there.",), "Ann")
    assert got.by_id["f:20"].lang == "jp" and got.by_id["f:20"].origin == "jp" and got.by_id["f:20"].speaker == "J"
    assert got.by_id["f:30"].origin == "blank"
    assert len(got.unmatched) == 1 and got.counts["unmatched_translated_units"] == 1  # listed, never shown


def test_text_fails_on_a_unit_without_a_row_or_two_rows() -> None:
    with pytest.raises(tx.TextError, match="no alignment row"):
        tx.attach([_src("f:10", "x")], [])
    with pytest.raises(tx.TextError, match="two alignment rows"):
        tx.attach([_src("f:10", "x")], [_row("1:1", ("f:10",), "a"), _row("1:1", ("f:10",), "b")])
    with pytest.raises(tx.TextError, match="no translated unit"):
        tx.attach([_src("f:10", "x")], [_row("1:1", ("f:10",))])


def test_the_save_list_strings_are_the_texts_save_info_sets() -> None:
    """Ruling LR-74: a SAVE_INFO that sets the scene's name or the comment gives the save list its text unit's text as
    one line (the pieces joined by a space, runs of spaces as one), by its source offset; one whose text is blank
    gives none; the date sets no text; a SAVE_INFO whose text the pass did not give fails (seeded: the date's value
    taken for a text, a piece's own line breaks kept)."""
    u = _unit(
        m.op("SAVE_INFO", 0x10, kind=int(g.SaveInfo.SCENE_NAME), value=0),
        m.op("SAVE_INFO", 0x20, kind=int(g.SaveInfo.COMMENT), value=0),
        m.op("SAVE_INFO", 0x30, kind=int(g.SaveInfo.COMMENT), value=0),
        m.op("SAVE_INFO", 0x40, kind=int(g.SaveInfo.DATE), value=7 << 8 | 20),
    )
    texts = {
        f"{FH:016x}:10": tx.Text(f"{FH:016x}:10", "scene_name", "en", "en", ("The  scene",), ""),
        f"{FH:016x}:20": tx.Text(f"{FH:016x}:20", "comment", "en", "en", ("First part.", "Second\npart."), ""),
        f"{FH:016x}:30": tx.Text(f"{FH:016x}:30", "comment", "jp", "blank", ("  ",), ""),
    }
    got = tx.save_strings(u, tx.Texts(texts, (), (), {}))
    assert got == {0x10: "The scene", 0x20: "First part. Second part."}
    with pytest.raises(tx.TextError, match="a SAVE_INFO whose text the pass did not give"):
        tx.save_strings(_unit(m.op("SAVE_INFO", 0x50, kind=0, value=0)), tx.Texts(texts, (), (), {}))


def test_merge_is_cut_at_the_sentence_nearest_the_length_ratio() -> None:
    # two original lines of lengths 6 and 10 share one translated unit: of its two sentence ends (after 4 and 20
    # of its 47 characters) the one nearest 6/16 of it (17.6) takes the cut
    srcs = [_src("f:10", "abcdef"), _src("f:20", "abcdefghij")]
    en = "One. Two three four. Five six seven eight nine."
    got = tx.attach(srcs, [_row("n:m", ("f:10", "f:20"), en)])
    assert got.by_id["f:10"].paragraphs == ("One. Two three four.",)
    assert got.by_id["f:20"].paragraphs == ("Five six seven eight nine.",)


def test_merge_without_a_boundary_continues_and_split_keeps_pages() -> None:
    srcs = [_src("f:10", "ab"), _src("f:20", "cd")]
    got = tx.attach(srcs, [_row("n:m", ("f:10", "f:20"), "no boundary here")])
    assert got.by_id["f:10"].paragraphs == ("no boundary here",)
    assert got.by_id["f:20"].continues and got.by_id["f:20"].paragraphs == ()
    split = tx.attach([_src("f:10", "ab")], [_row("n:m", ("f:10",), "First.", "Second.")])
    assert split.by_id["f:10"].paragraphs == ("First.", "Second.")


def test_undecoded_characters_are_pending_and_ruby_follows_the_copy() -> None:
    srcs = [_src("f:10", "jp"), _src("f:20", "jp2"), _src("f:30", "jp3")]
    rows = [
        _row("1:1", ("f:10",), "Bad " + tx.REPLACEMENT + "@ char"),
        _row("jp_only", ("f:20",)),
        _row("1:1", ("f:30",), "Fan text", copy="kohd"),
    ]
    rubies = [
        tx.Ruby("f:20", "b", "r"),
        tx.Ruby("f:30", "jb", "jr", ("Fan", "fr")),
        tx.Ruby("f:30", "jc", "jr", ("jc", "jr")),  # kept from the original: its base is in no translated line
        tx.Ruby("f:10", "x", "y"),
    ]
    got = tx.attach(srcs, rows, rubies)
    assert got.undecoded == ("f:10",)
    assert got.by_id["f:20"].ruby == (("b", "r"),)  # the fallback line keeps its own
    assert got.by_id["f:30"].ruby == (("Fan", "fr"),)  # the fan translation's, over a base its line holds
    assert got.counts["ruby.base_not_in_line"] == 1  # ruling W3-R7 (5): shown nowhere, counted
    assert got.by_id["f:10"].ruby == ()  # English: none


# ---- line breaking --------------------------------------------------------------------------------------------


def test_greedy_lines_widow_and_kinsoku() -> None:
    cells = lb.measure(FACTS, "aa bb cc dd ee", "latin", "body", "t")
    lines = lb.break_words(cells, 9 * ADV, "t")  # nine glyphs a line: "aa bb cc" / "dd ee"
    assert ["".join(chr(c.cp) for c in ln) for ln in lines] == ["aa bb cc", "dd ee"]
    one = lb.break_words(lb.measure(FACTS, "aa bb cc dd", "latin", "body", "t"), 9 * ADV, "t")
    assert ["".join(chr(c.cp) for c in ln) for ln in lb.widow(one, 9 * ADV)] == ["aa bb", "cc dd"]
    jp = "".join(chr(c) for c in (0x3042, 0x3044, 0x3046, 0x3001, 0x3048))  # three kana, the comma, a kana
    jl = lb.break_kinsoku(lb.measure(FACTS, jp, "cjk", "body", "t"), 3 * 15 * 64, "t")
    assert [len(ln) for ln in jl] == [2, 3]  # the comma may not start a line: the break moves back
    assert lb.measure(FACTS, "AV", "latin", "body", "t")[1].pen == ADV - 64  # kerning
    with pytest.raises(lb.LineBreakError, match="U\\+0100"):
        lb.measure(FACTS, chr(0x100), "latin", "body", "t")


# ---- pass 3 ---------------------------------------------------------------------------------------------------

FH = m.Unit("u", REV, ()).file_hash


def _msg(src: int, flags: int = g.MsgFlags.WAIT | g.MsgFlags.LINE_END) -> m.Op:
    return m.op("MSG", src, reveal_end=m.imm(0), voice=None, auto_bytes=0, flags=flags, pages=1)


def _texts(**by_src: str) -> tx.Texts:
    out = {}
    for k, v in by_src.items():
        tid = f"{FH:016x}:{int(k[1:], 16):x}"
        out[tid] = tx.Text(tid, "msg", "en", "en", (v,), "Ann")
    return tx.Texts(out, (), (), {})


def _unit(*items: m.Item) -> m.Unit:
    return m.Unit("u", REV, items)


def test_adv_pages_reveal_and_auto_bytes() -> None:
    u = _unit(_msg(0x10), _msg(0x20))
    ul = lay.layout_unit(u, _texts(s10="Hi there.", s20="Bye."), [], FACTS)
    ops = list(ul.unit.ops())
    assert [o.name for o in ops] == ["PAGE", "MSG", "PAGE", "MSG"]
    assert ul.index == (0, 2, 4)  # where each item of the lowered body (and its end) starts in the laid-out one
    assert ops[1]["reveal_end"] == m.imm(8) and ops[1]["auto_bytes"] == 9  # glyphs without the space; bytes with it
    assert ul.pages[0].speaker and ul.pages[0].style == "adv"
    g0 = ul.pages[0].glyphs[0]
    assert (g0.face, g0.size, g0.cp, g0.x) == ("latin", "body", ord("H"), 0)


def test_long_unit_splits_under_one_msg_and_nvl_accumulates() -> None:
    long = " ".join(["word"] * 60)  # more than three lines of the bottom window
    ul = lay.layout_unit(_unit(_msg(0x10)), _texts(s10=long), [], FACTS)
    assert len(ul.pages) == 2 and ul.counts["msg.multi_page"] == 1
    assert [o.name for o in ul.unit.ops()] == ["PAGE", "MSG"]  # one MSG (INV-SCR-5) over both pages
    # ruling LR-17: the MSG's `pages` operand counts the pages it spans
    assert list(ul.unit.ops())[-1]["pages"] == 2 and ul.counts["pages.continued"] == 1
    assert list(ul.unit.ops())[-1]["reveal_end"] == m.imm(len(ul.pages[1].glyphs))  # in the MSG's last page
    style = m.op("WINDOW_STYLE", 0x5, style=g.Window.NVL, fade=0, lead=0, tail=0, hold=0)
    nvl = lay.layout_unit(_unit(style, _msg(0x10), _msg(0x20)), _texts(s10="One.", s20="Two."), [], FACTS)
    assert [o.name for o in nvl.unit.ops()] == ["WINDOW_STYLE", "PAGE", "MSG", "MSG"]
    msgs = [o for o in nvl.unit.ops() if o.name == "MSG"]
    assert msgs[0]["reveal_end"] == m.imm(4) and msgs[1]["reveal_end"] == m.imm(8)  # the page accumulates
    brk = lay.Directive(2, 0x18, "page_break")
    paged = lay.layout_unit(_unit(style, _msg(0x10), _msg(0x20)), _texts(s10="One.", s20="Two."), [brk], FACTS)
    assert [o.name for o in paged.unit.ops()] == ["WINDOW_STYLE", "PAGE", "MSG", "PAGE", "MSG"]


def test_an_open_line_continues_on_its_row() -> None:
    """Ruling W3-R7 (7): a message after one that left its line open (the `&` mark, or no line-end flag) continues
    on the same row where that text ended, in ADV and NVL; one that does not fit there starts the next row; the
    mark drops the message's line end (W3-R32)."""
    ul = lay.layout_unit(_unit(_msg(0x10), _msg(0x20)), _texts(s10="Half&", s20="rest."), [], FACTS)
    assert [o.name for o in ul.unit.ops()] == ["PAGE", "MSG", "MSG"]
    gl = ul.pages[0].glyphs
    assert all(chr(x.cp) != "&" for x in gl) and len({x.y for x in gl}) == 1  # one row
    assert [x.x for x in gl] == sorted(x.x for x in gl) and gl[4].x == gl[3].x + ADV // 64  # "rest" after "Half"
    assert ul.counts["msg.joined_row"] == 1
    # W3-R32: the mark drops the message's line end, as the original's handler does (no backlog push, no ADV clear)
    first, second = (o for o in ul.unit.ops() if o.name == "MSG")
    assert first["flags"] == g.MsgFlags.WAIT and second["flags"] == g.MsgFlags.WAIT | g.MsgFlags.LINE_END
    open_ = lay.layout_unit(
        _unit(_msg(0x10, g.MsgFlags.WAIT), _msg(0x20)), _texts(s10="No line end.", s20="Same row."), [], FACTS
    )
    assert len({x.y for x in open_.pages[0].glyphs}) == 1 and len(open_.pages) == 1
    nvl = m.op("WINDOW_STYLE", 0x5, style=g.Window.NVL, fade=0, lead=0, tail=0, hold=0)
    full = " ".join(["word"] * 12)  # 59 glyphs: no room for the next word on its row
    wrapped = lay.layout_unit(_unit(nvl, _msg(0x10, 0), _msg(0x20)), _texts(s10=full, s20="nextword"), [], FACTS)
    ys = sorted({x.y for x in wrapped.pages[0].glyphs})
    assert len(ys) == 2 and wrapped.pages[0].glyphs[-1].y == ys[1] and wrapped.pages[0].glyphs[-1].x < 9 * 7


def test_ruby_sits_above_its_base() -> None:
    t = tx.Text(f"{FH:016x}:10", "msg", "jp", "jp", (chr(0x3042) * 3,), "", ruby=((chr(0x3042), chr(0x3044)),))
    ul = lay.layout_unit(_unit(_msg(0x10)), tx.Texts({t.id: t}, (), (), {}), [], FACTS)
    ruby = [gl for gl in ul.pages[0].glyphs if gl.flags & lb.FLAG_RUBY]
    base = [gl for gl in ul.pages[0].glyphs if not gl.flags & lb.FLAG_RUBY]
    assert ruby and ruby[0].size == "small" and ruby[0].y < base[0].y


def test_inv_conv_3_fails_outside_the_area_or_on_overlap() -> None:
    """INV-CONV-3: a glyph outside the text area, or rows whose ink meets, fail the conversion."""
    w = lb.WINDOWS["adv"]
    ok = lay.Page("u/p0", "adv", "en", (lb.Glyph("latin", "body", 0x41, 0, 15),))
    lay.check_page(FACTS, ok, w)
    outside = lay.Page("u/p0", "adv", "en", (lb.Glyph("latin", "body", 0x41, w.width - 2, 15),))
    with pytest.raises(lay.LayoutError, match="leaves the adv text area"):
        lay.check_page(FACTS, outside, w)
    over = lay.Page(
        "u/p0", "adv", "en", (lb.Glyph("latin", "body", 0x41, 0, 15), lb.Glyph("latin", "body", 0x42, 3, 20))
    )
    with pytest.raises(lay.LayoutError, match="overlap"):
        lay.check_page(FACTS, over, w)
    order = lay.Page(
        "u/p0", "adv", "en", (lb.Glyph("latin", "body", 0x41, 9, 15), lb.Glyph("latin", "body", 0x42, 0, 15))
    )
    with pytest.raises(lay.LayoutError, match="out of order"):
        lay.check_page(FACTS, order, w)


class _TallBold(Facts):
    """The fake target with bold Latin ink twice as tall as its line (a bold face whose ink outgrows its pitch)."""

    def glyph_box(self, face: Face, size: Size, code_point: int) -> GlyphBox:
        box = super().glyph_box(face, size, code_point)
        return GlyphBox(box.x0, box.y0 * 3, box.x1, box.y1) if face == "latin_bold" else box


def test_inv_conv_3_a_row_whose_ink_outgrows_its_pitch_moves_down_a_line() -> None:
    """INV-CONV-3 (ruling LR-336, the Steam mode's bold runs): a flowing row whose ink would meet the row above moves
    down by its pitch until it meets none, so the page holds them without an overlap; rows that meet nothing keep their
    lines (the HD mode's pages are unchanged)."""
    facts = _TallBold()
    nvl = m.op("WINDOW_STYLE", 0x5, style=g.Window.NVL, fade=0, lead=0, tail=0, hold=0)
    bold = lay.Directive(1, 0x8, "font", "body", bold=True)
    unit = _unit(nvl, _msg(0x10), _msg(0x20))
    got = lay.layout_unit(unit, _texts(s10="Bold one.", s20="Bold two."), [bold], facts)
    rows = sorted({gl.y for gl in got.pages[0].glyphs})
    plain = lay.layout_unit(unit, _texts(s10="Plain one.", s20="Plain two."), [], FACTS)
    plain_rows = sorted({gl.y for gl in plain.pages[0].glyphs})
    assert len(rows) == 2 and rows[1] - rows[0] > plain_rows[1] - plain_rows[0], "the tall row kept its line"


def test_a_message_takes_the_style_the_replay_met_it_in() -> None:
    """A message the timeline's replay met in NVL is laid out in NVL even where the body order says ADV."""
    t = tx.Text(f"{FH:016x}:10", "msg", "en", "en", ("x",), "Hello.")
    texts = tx.Texts({t.id: t}, (), (), {})
    body = _unit(m.op("WINDOW_STYLE", 1, style=g.Window.ADV, fade=0, lead=0, tail=0, hold=0), _msg(0x10))
    assert {p.style for p in lay.layout_unit(body, texts, [], FACTS).pages} == {"adv"}
    assert {p.style for p in lay.layout_unit(body, texts, [], FACTS, ("adv", True), {0x10: "nvl"}).pages} == {"nvl"}


def test_inv_conv_3_a_name_wider_than_the_window_fails() -> None:
    """INV-CONV-3: the name plate run must fit the window."""
    t = tx.Text(f"{FH:016x}:10", "msg", "en", "en", ("x",), "N" * 80)
    with pytest.raises(lay.LayoutError, match="wider than the name plate"):
        lay.layout_unit(_unit(_msg(0x10)), tx.Texts({t.id: t}, (), (), {}), [], FACTS)


def test_inv_conv_3_the_name_plate_sits_on_its_line_at_the_plate_size() -> None:
    """Ruling LR-66 (the plate's baseline) at the owner's name size (LR-207 1.3: larger than the text, as in the
    original): the name is laid out at the plate size class, and its one line takes a page row's vertical model at that
    size, the pitch's share of the descent below the baseline, so its ink lies inside the plate."""
    t = tx.Text(f"{FH:016x}:10", "msg", "en", "en", ("Hello",), "Ann")
    (page,) = lay.layout_unit(_unit(_msg(0x10)), tx.Texts({t.id: t}, (), (), {}), [], FACTS).pages
    plate = lb.NAMEPLATE
    assert page.speaker and {gl.size for gl in page.speaker} == {"plate"}, "the name is not at the plate size class"
    for gl in page.speaker:
        b = FACTS.glyph_box(gl.face, gl.size, gl.cp)
        assert gl.y * lb.SUBPX + b.y0 >= 0 and gl.y * lb.SUBPX + b.y1 <= plate.height * lb.SUBPX, (
            "name plate baseline: a speaker glyph's ink leaves the plate's text area (INV-CONV-3)"
        )
    pitch, descent = lay.row_pitch(FACTS, plate, "body", page.speaker[0].face)  # the plate's own line
    assert {gl.y for gl in page.speaker} == {lb.round_px(pitch - descent)}, "name plate baseline: not the pitch's share"


class _TallFacts(Facts):
    """The synthetic target with one glyph (Q) whose ink reaches 7 pixels below its baseline."""

    def glyph_box(self, face: Face, size: Size, code_point: int) -> GlyphBox:
        b = super().glyph_box(face, size, code_point)
        return GlyphBox(b.x0, b.y0, b.x1, _px(size) * 30) if code_point == ord("Q") else b


def test_inv_conv_3_a_name_taller_than_the_plate_fails() -> None:
    """INV-CONV-3 beside the width check: a name whose ink would leave the plate's height fails with its key."""
    t = tx.Text(f"{FH:016x}:10", "msg", "en", "en", ("x",), "Quinn")
    with pytest.raises(lay.LayoutError, match="taller than the name plate"):
        lay.layout_unit(_unit(_msg(0x10)), tx.Texts({t.id: t}, (), (), {}), [], _TallFacts())


# ---- the front end's inputs (utsusemi.bgi.textsrc) ------------------------------------------------------------


def test_text_sources_rows_rubies_and_directives(tmp_path: object) -> None:
    import json
    from pathlib import Path

    from utsusemi.bgi import textsrc
    from utsusemi.bgi.lower_emit import Folded
    from utsusemi.common import fnv1a64

    assert isinstance(tmp_path, Path)
    unit = {"off": 0x10, "opt": None, "voice": None, "speaker": None, "picture": None}
    rows = [
        {"copy": "en", "file": "a", "kind": "msg", "class": "1:1", "conf": 1.0, "basis": "voice",
         "jp": [dict(unit, text="x")], "en": [dict(unit, text="Hello.", speaker="Ann")]},
        {"copy": "en", "file": "b", "kind": "msg", "class": "jp_only", "conf": 1.0, "basis": "structure",
         "jp": [dict(unit, text="y")], "en": []},
        {"copy": "kohd", "file": "b", "kind": "msg", "class": "1:1", "conf": 1.0, "basis": "voice",
         "jp": [dict(unit, text="y")], "en": [dict(unit, text="Fan.")]},
        {"copy": "kohd", "file": "b", "kind": "ruby", "class": "1:1", "conf": 1.0, "basis": "structure",
         "jp": [dict(unit, off=0x8, text="b" + textsrc.RUBY_SEP + "r")],
         "en": [dict(unit, off=0x8, text="Fan" + textsrc.RUBY_SEP + "f")]},
    ]  # fmt: skip
    path = tmp_path / "pairs.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    files = textsrc.read_rows([path])
    chosen = textsrc.chosen_rows(files)
    assert [(r.copy, r.originals) for r in chosen] == [
        ("en", (f"{fnv1a64(b'a'):016x}:10",)),
        ("kohd", (f"{fnv1a64(b'b'):016x}:10",)),  # the fan translation's rows replace the release's for its file
    ]
    u = m.Unit("b", REV, (_msg(0x10),))
    rb = textsrc.rubies(u, [Folded(0x8, 0x14B, ("b", "r"), 0)], files["b"])
    assert rb == [tx.Ruby(f"{u.file_hash:016x}:10", "b", "r", ("Fan", "f"))]
    folded = [Folded(1, 0x141, (), 0), Folded(2, 0x14C, (0, 34, 1), 1), Folded(3, 0x147, (1, None, None), 1)]
    dirs, pending = textsrc.directives(folded)
    assert [(d.kind, d.size, d.bold) for d in dirs] == [("page_break", None, False), ("font", "body", True)]
    assert pending == [(3, "text-flood")]
    assert [textsrc.size_class(s) for s in (24, 30, 40, 80)] == ["small", "body", "large", "title"]


# ---- positioned text, the text-flood, bold (ruling W3-R7) -----------------------------------------------------


def _jp_texts(**by_src: str) -> tx.Texts:
    out = {}
    for k, v in by_src.items():
        tid = f"{FH:016x}:{int(k[1:], 16):x}"
        out[tid] = tx.Text(tid, "msg", "jp", "jp", (v,), "")
    return tx.Texts(out, (), (), {})


def test_positioned_text_maps_proportionally_and_the_translation_wins() -> None:
    """text.md section 3: the placement maps into the text area by the same share of the width (the pen) and of
    the free height (the line's top); a Japanese line takes the original's placement, a translated unit its own
    (or the flow when the translation has none); a placement the source refuses leaves the text where it was."""
    w = lb.WINDOWS["nvl"]
    jp_pl = tx.Place(Fraction(1, 2), Fraction(0), Fraction(1))  # the middle of the line, the last line in the full page
    cur = lay.Directive(1, 0x18, "cursor", place=jp_pl)
    nvl = m.op("WINDOW_STYLE", 0x5, style=g.Window.NVL, fade=0, lead=0, tail=0, hold=0)
    jp = lay.layout_unit(_unit(nvl, _msg(0x20)), _jp_texts(s20=chr(0x3042) * 2), [cur], FACTS)
    first = jp.pages[0].glyphs[0]
    pitch = w.pitch
    assert first.x == round((w.width - 2 * lb.EDGE_PX) / 2) and jp.counts["positioned"] == 1
    descent = pitch * 64 * 20 // 90  # the fake face: descent 20 of 70 + 20
    assert first.y == lb.round_px(w.height * 64 - pitch * 64 + pitch * 64 - descent)  # the last line's baseline
    en_place = tx.Place(Fraction(0), Fraction(0), Fraction(0))
    tid = f"{FH:016x}:20"
    own = tx.Texts({tid: tx.Text(tid, "msg", "en", "en", ("Top left.",), "", place=en_place)}, (), (), {})
    en = lay.layout_unit(_unit(nvl, _msg(0x20)), own, [cur], FACTS)
    assert en.pages[0].glyphs[0].x == 0  # the translation's own placement wins over the original's
    flows = lay.layout_unit(_unit(nvl, _msg(0x20)), _texts(s20="In the flow."), [cur], FACTS)
    assert flows.counts["positioned.translation_flows"] == 1 and "positioned" not in flows.counts
    refused = tx.Place(Fraction(1, 2), None, None)
    kept = lay.layout_unit(
        _unit(nvl, _msg(0x10, 0), _msg(0x20)), _jp_texts(s10=chr(0x3042), s20=chr(0x3044)),
        [lay.Directive(2, 0x18, "cursor", place=refused)], FACTS,
    )  # fmt: skip
    assert kept.counts["positioned.refused"] == 1 and len({x.y for x in kept.pages[0].glyphs}) == 1


def test_the_steam_modes_own_placements_are_its_messages_own() -> None:
    """The Steam mode (the EN copy lowered, ruling LR-336): the copy's cursor directive before a message becomes that
    message's own placement (`cli.textlayout.own_places`), so the English line is placed as the HD mode places the
    English release's own placement, not left in the flow."""
    from utsusemi.cli.textlayout import own_places

    nvl = m.op("WINDOW_STYLE", 0x5, style=g.Window.NVL, fade=0, lead=0, tail=0, hold=0)
    top_left = tx.Place(Fraction(0), Fraction(0), Fraction(0))
    unit = _unit(nvl, _msg(0x10), _msg(0x20))
    dirs = [lay.Directive(2, 0x18, "cursor", place=top_left)]
    placed = own_places(unit, dirs, _texts(s10="In the flow.", s20="Top left."))
    assert placed.by_id[f"{FH:016x}:20"].place == top_left, "the directive did not become the next message's own"
    assert placed.by_id[f"{FH:016x}:10"].place is None, "a message before the directive took its placement"
    got = lay.layout_unit(unit, placed, dirs, FACTS)
    assert got.counts["positioned"] == 1 and "positioned.translation_flows" not in got.counts


def test_positioned_text_wraps_to_the_left_edge_and_overflow_fails() -> None:
    long = chr(0x3042) * 40  # 40 glyphs of 15 px: more than the rest of the line from the middle
    pl = lay.Directive(0, 0x8, "cursor", place=tx.Place(Fraction(1, 2), Fraction(0), Fraction(0)))
    ul = lay.layout_unit(_unit(_msg(0x10)), _jp_texts(s10=long), [pl], FACTS)
    rows = sorted({x.y for x in ul.pages[0].glyphs})
    assert len(rows) == 2 and min(x.x for x in ul.pages[0].glyphs if x.y == rows[1]) == 0
    assert ul.counts["positioned.wrapped"] == 1
    big = lay.Directive(0, 0x8, "font", "title")
    low = lay.Directive(0, 0x9, "cursor", place=tx.Place(Fraction(0), Fraction(1), Fraction(1)))
    with pytest.raises(lay.LayoutError, match="positioned text leaves"):
        lay.layout_unit(_unit(_msg(0x10)), _jp_texts(s10=chr(0x3042) * 30), [big, low], FACTS)


def test_bold_weight_takes_the_bold_faces_and_the_name_plate_stays_regular() -> None:
    bold = lay.Directive(0, 0x8, "font", "body", bold=True)
    ul = lay.layout_unit(_unit(_msg(0x10)), _texts(s10="Strong."), [bold], FACTS)
    assert {x.face for x in ul.pages[0].glyphs} == {"latin_bold"}
    assert {x.face for x in ul.pages[0].speaker} == {"latin"}
    assert lb.measure(FACTS, "a" + chr(0x3042), "latin_bold", "body", "t")[1].face == "cjk_bold"


def _flood_unit() -> tuple[m.Unit, m.Val, m.Val]:
    """A loop as the lowering writes the text-flood's: the count copied, the size set before the head, the exit
    test and the count's decrement at the head, the message, the size stepped, the jump back, then the message
    the original shows on the same page."""
    counter, count = m.Val(g.ValKind.LWORK, 254), m.Val(g.ValKind.LWORK, 253)
    reg = m.Val(g.ValKind.REG, 0)
    body: list[m.Item] = [
        m.op("SET", 0x100, dst=count, src=m.Val(g.ValKind.LWORK, 252)),
        m.op("SET", 0x104, dst=counter, src=m.imm(42)),
        m.Label("head"),
        m.op("JUMP_IF", 0x108, cmp=int(g.Cmp.EQ), a=count, b=m.imm(0), target=m.LabelRef("exit")),
        m.op("CALC", 0x10C, dst=reg, op=int(g.Calc.SUB), a=count, b=m.imm(1)),
        m.op("SET", 0x10C, dst=count, src=reg),
        _msg(0x200, 0),
        m.op("CALC", 0x300, dst=reg, op=int(g.Calc.ADD), a=counter, b=m.imm(1)),
        m.op("SET", 0x300, dst=counter, src=reg),
        m.op("JUMP", 0x320, target=m.LabelRef("head")),
        m.Label("exit"),
        _msg(0x400),
        m.op("END", 0x500),
    ]
    return _unit(*body), counter, count


def test_text_flood_has_a_page_per_count_selected_by_the_loop() -> None:
    """Rulings W3-R7, W3-R8: one page per pass count k, holding the first k instances (exact sizes, overlapping
    placements) and the message after the loop, as the original shows them on one page; the PAGE before the
    loop's head selects page k (count - 1); the loop's MSG reveals (counter - first + 1) x the instance's glyphs
    and the message after it (counter - first) x those glyphs plus its own, from a register (INV-SCR-6 holds)."""
    from utsusemi.bgi.lower import check_registers

    unit, counter, count = _flood_unit()
    z = Fraction(0)
    places = (tx.Place(z, z, z), tx.Place(Fraction(1, 100), z, z), tx.Place(Fraction(1), Fraction(1), Fraction(1)))
    flood = lay.Flood((19, 20, 21), places, counter, 42, "head", count)
    after = lay.Directive(11, 0x3F0, "cursor", place=tx.Place(Fraction(1, 2), Fraction(1), Fraction(1)))
    d = lay.Directive(6, 0x200, "flood", flood=flood)
    ul = lay.layout_unit(unit, _jp_texts(s200=chr(0x3042) * 3, s400=chr(0x3044) * 2), [d, after], FACTS)
    names = [it.name if isinstance(it, (m.Op, m.Label)) else "" for it in ul.unit.body]
    assert names[:5] == ["SET", "SET", "CALC", "PAGE", "head"]
    ops = list(ul.unit.ops())
    sel, page = ops[2], ops[3]
    reg = m.Val(g.ValKind.REG, lay.FLOOD_REG)
    assert (sel["op"], sel["a"], sel["b"], page["select"]) == (g.Calc.SUB, count, m.imm(1), reg)
    msgs = [k for k, o in enumerate(ops) if o.name == "MSG"]
    sub, mul = ops[msgs[0] - 2], ops[msgs[0] - 1]
    assert (sub["op"], sub["a"], sub["b"], mul["a"], mul["b"]) == (g.Calc.SUB, counter, m.imm(41), reg, m.imm(3))
    assert ops[msgs[0]]["reveal_end"] == reg
    c1, c2, c3 = ops[msgs[1] - 3 : msgs[1]]
    assert (c1["a"], c1["b"], c2["b"], c3["op"], c3["b"]) == (counter, m.imm(42), m.imm(3), g.Calc.ADD, m.imm(2))
    assert ops[msgs[1]]["reveal_end"] == reg and names.count("PAGE") == 1  # one PAGE selects among the pages
    assert len(ul.pages) == 3 and [len(pa.overlays) for pa in ul.pages] == [1, 2, 3]
    assert [len(pa.glyphs) for pa in ul.pages] == [5, 8, 11]  # k instances of 3 glyphs, then the message's 2
    assert [x.size for x in ul.pages[2].glyphs[:9:3]] == [19, 20, 21]
    assert ul.counts["positioned"] == 1 and ul.counts["flood.pages"] == 3  # the message after it counted once
    check_registers(ul.unit)
    for pa in ul.pages:
        lay.check_page(FACTS, pa, lb.WINDOWS["adv"])  # overlapping instances: allowed, inside the area


def test_text_flood_select_keeps_where_each_item_starts() -> None:
    """The text-flood's selecting PAGE goes in before the loop's head after the loop was walked: every lowered item's
    laid-out start (`UnitLayout.index`, where the timeline reads the seen flags the lowering put before it, ruling
    W3-R31) still names that item, those after the head included (they started two items early, so the session read
    the loop exit's flags at its jump back)."""
    unit, counter, count = _flood_unit()
    z = Fraction(0)
    flood = lay.Flood((19, 20), (tx.Place(z, z, z), tx.Place(z, z, z)), counter, 42, "head", count)
    ul = lay.layout_unit(
        unit, _jp_texts(s200=chr(0x3042), s400=chr(0x3044)), [lay.Directive(3, 0x200, "flood", flood=flood)], FACTS
    )
    assert len(ul.index) == len(unit.body) + 1 and ul.index[-1] == len(ul.unit.body)
    for k, it in enumerate(unit.body):
        span = ul.unit.body[ul.index[k] : ul.index[k + 1]]  # the head's begins with the select ahead of it
        if isinstance(it, m.Op) and it.name == "MSG":  # its reveal's CALCs, then itself with its operands
            assert [(x.name, x.src) for x in span if isinstance(x, m.Op)][-1] == ("MSG", it.src), k
        else:
            assert it in span, k


def test_text_flood_directive_reads_the_lowered_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """The front end's flood: 30 instances from a generator seeded by the site key (the same every build), each
    inside the source area; the lowered loop must show the profile's counter and count."""
    from utsusemi.bgi import textsrc
    from utsusemi.bgi.profiles.subahibi import procedures as proc

    unit, counter, count = _flood_unit()
    held = (
        m.op("JUMP_IF", 0x10, cmp=int(g.Cmp.NE), a=m.Val(g.ValKind.LWORK, 252), b=m.imm(31), target=m.LabelRef("x")),
        m.op("SET", 0x14, dst=m.Val(g.ValKind.LWORK, 252), src=m.imm(30)),
        m.Label("x"),
    )
    loop = unit.body
    unit = _unit(*held, *loop)
    monkeypatch.setattr(proc, "TEXT_FLOOD_FILE", unit.file_hash)
    monkeypatch.setattr(proc, "TEXT_FLOOD_MSG", {"jp": 0x200, "en": 0x200})
    dirs, pending = textsrc.directives([], unit, None)
    (d,) = dirs
    assert d.kind == "flood" and d.flood is not None and not pending
    assert d.flood.counter == counter and d.flood.count == count and d.flood.head == "head"
    assert len(d.flood.sizes) == 30
    assert d.flood.sizes[0] == round(42 * 15 / 34) and d.flood.sizes == tuple(sorted(d.flood.sizes))
    assert all(0 <= pl.x < 1 and pl.y_adv is not None and 0 <= pl.y_adv <= 1 for pl in d.flood.places)
    assert textsrc.directives([], unit, None)[0][0].flood == d.flood  # fixed per build
    broken = _unit(*held, *(it for it in loop if not (isinstance(it, m.Op) and it.name == "CALC")))
    with pytest.raises(textsrc.TextSourceError, match="does not show the profile's"):
        textsrc.directives([], broken, None)


def test_cursor_placements_normalise_by_the_copys_own_text_area() -> None:
    """procedures.TEXT_AREAS: the JP window (cells 34 px, pitch 45, 28 x 4 / 14 lines) and the EN window (cells 32,
    pitch 40, 5 / 19 lines); a placement the handler refuses in a style has no top there."""
    from utsusemi.bgi import textsrc

    assert textsrc.place("jp", 0, 4, 2) == tx.Place(
        Fraction(4 * 34, 960), Fraction(90, 188 - 45), Fraction(90, 638 - 45), True
    )
    assert textsrc.place("jp", 0, 0, 5) == tx.Place(
        Fraction(0), None, Fraction(225, 638 - 45), True
    )  # no line 5 at the bottom
    assert textsrc.place("en", 1, 120, 30) == tx.Place(
        Fraction(120, 1128), Fraction(30, 208 - 40), Fraction(30, 768 - 40)
    )
    assert textsrc.place("jp", 0, 28, 0) == tx.Place(Fraction(0), None, None, True)  # column 28: refused
    assert textsrc.place("jp", 1, None, 3) is None


def test_a_positioned_row_moves_down_past_ink_it_would_meet() -> None:
    """text.md section 3: on a page holding a positioned row, a row whose ink would meet another row's moves down
    to the first free line (the source draws over; the PSP's fewer, taller lines collide where the source's do
    not), and a cell placement goes to the nearest line of the window's grid."""
    nvl = m.op("WINDOW_STYLE", 0x5, style=g.Window.NVL, fade=0, lead=0, tail=0, hold=0)
    w = lb.WINDOWS["nvl"]
    line1 = Fraction(1, 3 * (w.lines - 1))  # a third of the way to the second line: the grid takes the first
    at_top = lay.Directive(2, 0x18, "cursor", place=tx.Place(Fraction(0), None, line1, grid=True))
    ul = lay.layout_unit(
        _unit(nvl, _msg(0x10), _msg(0x20)), _jp_texts(s10=chr(0x3042) * 3, s20=chr(0x3044) * 3), [at_top], FACTS
    )
    ys = sorted({x.y for x in ul.pages[0].glyphs})
    assert len(ys) == 2 and ys[1] - ys[0] == w.pitch  # moved one line down, onto the grid
    lay.check_page(FACTS, ul.pages[0], w)


def test_the_english_release_custom_characters_take_the_adopted_ones(tmp_path: object) -> None:
    """Ruling W3-R8: the English release's undefined codes EF40 / EF41 / EF43 (decoded as U+FFFD and the trail byte)
    become the profile's adopted characters in the release's texts and speakers; another copy's text is untouched."""
    import json
    from pathlib import Path

    from utsusemi.bgi import textsrc

    assert isinstance(tmp_path, Path)
    unit = {"off": 0x10, "opt": None, "voice": None, "picture": None, "cursor": None}
    odd = "a" + tx.REPLACEMENT + "@" + tx.REPLACEMENT + "@ b" + tx.REPLACEMENT + "A c" + tx.REPLACEMENT + "C"
    rows = [
        {"copy": "en", "file": "a", "kind": "msg", "class": "1:1", "jp": [dict(unit, text="x", speaker=None)],
         "en": [dict(unit, text=odd, speaker="N" + tx.REPLACEMENT + "A")]},
        {"copy": "kohd", "file": "b", "kind": "msg", "class": "1:1", "jp": [dict(unit, text="y", speaker=None)],
         "en": [dict(unit, text=odd, speaker=None)]},
    ]  # fmt: skip
    path = tmp_path / "pairs.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    files = textsrc.read_rows([path])
    en = files["a"].rows["en"][0].translated[0]
    bar, note, star = chr(0x2015), chr(0x266A), chr(0x2606)
    assert en.text == f"a{bar}{bar} b{note} c{star}" and en.speaker == "N" + note
    assert files["b"].rows["kohd"][0].translated[0].text == odd


def test_interior_spaces_are_typing_nodes_of_the_glyph_after_them() -> None:
    """Ruling W3-R48: the original types every space inside a line (the English PC version), so each glyph record
    counts the spaces before it in its row (formats.toml [text.glyph] flags bits 1-7), a run of several included and a
    joining message's leading space with it; a wrap's space and a line's trailing ones make none."""
    ul = lay.layout_unit(_unit(_msg(0x10, g.MsgFlags.WAIT), _msg(0x20)), _texts(s10="ab  c d", s20=" e"), [], FACTS)
    gl = ul.pages[0].glyphs
    assert [(chr(x.cp), x.flags >> 1) for x in gl] == [("a", 0), ("b", 0), ("c", 2), ("d", 1), ("e", 1)]
    assert all(x.flags & 1 == 0 for x in gl)  # no ruby
    full = " ".join(["word"] * 16)  # wraps: the space it breaks at makes no node on the next row
    wrapped = lay.layout_unit(_unit(_msg(0x10)), _texts(s10=full), [], FACTS).pages[0].glyphs
    rows = sorted({x.y for x in wrapped})
    first_of_row2 = next(x for x in wrapped if x.y == rows[1])
    assert first_of_row2.flags >> 1 == 0 and sum(x.flags >> 1 for x in wrapped) == 15 - (len(rows) - 1)


def test_a_page_and_its_name_plate_beyond_the_windows_records_fail() -> None:
    """Ruling LR-17: the window copies the page it shows, at most `runtime.text.params.page_glyphs_max` records of the
    page and its name plate together (seed: a check that leaves out the plate fails here)."""
    full = lay.PAGE_GLYPHS_MAX
    buf = pager.PageBuf("u/p0", lb.WINDOWS["adv"], "en")
    buf.speaker = tuple(lb.Glyph("latin", "body", 65, k, 0) for k in range(2))
    row = lb.Row(tuple(lb.Cell(65, "latin", "body", 64 * k, 64) for k in range(full - 2)), "body")
    buf.rows.append(row)
    assert len(pager.finish(buf).glyphs) == full - 2
    buf.rows.append(lb.Row((lb.Cell(66, "latin", "body", 0, 64),), "body"))
    with pytest.raises(lay.LayoutError, match="pass the window"):
        pager.finish(buf)


def test_a_units_first_message_shows_a_page_of_its_own() -> None:
    """Ruling LR-53: a unit's lines are found from its own block, so its first message opens a page of the unit; one
    whose text only continues another's page (an n:m row's empty piece) is found (`first_without_page`) for the
    layout's failure (seeded: a unit whose first message continues)."""
    from utsusemi.cli.textlayout import first_without_page

    texts = _texts(s10="Hi there.", s20="Bye.")
    assert first_without_page(lay.layout_unit(_unit(_msg(0x10), _msg(0x20)), texts, [], FACTS)) is None
    tid = f"{FH:016x}:10"
    cont = tx.Texts({**texts.by_id, tid: tx.Text(tid, "msg", "en", "en", (), "", continues=True)}, (), (), {})
    ul = lay.layout_unit(_unit(_msg(0x10), _msg(0x20)), cont, [], FACTS)
    assert first_without_page(ul) == 0x10, "a first message continuing a caller's page passes"
    assert [o.name for o in ul.unit.ops()][:2] == ["MSG", "PAGE"]


def test_side_pages_laid_out_while_a_window_page_is_open_keep_their_own_ids() -> None:
    """A CHOICE's options and a BACKLOG_ADD's text are laid out apart from the window's page; while that page is still
    open (the message before them left it open) each still gets a page of its own: every page id names one page, the
    CHOICE's options name choice pages, the BACKLOG_ADD a backlog page, each PAGE its window page, and a window page's
    id is its place in the unit's pages (PAGE's `select` and a MSG's `pages` count on from it: `selected`). Found on
    the PSP (lane HWRUN2): the first option took the open page's id, so the encoder's id index named the window's page
    for it and ui refused the CHOICE (US_E_VM_BAD_OP), 18 of the real package's 23 CHOICEs and 18 of its 101
    BACKLOG_ADDs."""
    texts = _texts(s10="Hi there.", s20="Bye.", s30="Yes", s31="No", s40="Logged.", s50="Last.")
    opts = (m.TextRef(f"{FH:016x}:30"), m.TextRef(f"{FH:016x}:31"))
    choice = m.op("CHOICE", 0x30, dst=m.Val(g.ValKind.LWORK, 1), open_yields=2, fade=0, lead=0, tail=0, show_fade=0,
                  show_lead=0, show_tail=0, options_fade=0, options_lead=0, options_tail=0, close_hold=0, close_tail=0,
                  count=2, options=opts)  # fmt: skip
    backlog = m.op("BACKLOG_ADD", 0x40, page=m.TextRef(f"{FH:016x}:40"))
    long = " ".join(["word"] * 60)  # over two pages: its MSG's second page counts on from its first
    texts = tx.Texts({**texts.by_id, f"{FH:016x}:50": tx.Text(f"{FH:016x}:50", "msg", "en", "en", (long,), "Ann")},
                     (), (), {})  # fmt: skip
    ul = lay.layout_unit(_unit(_msg(0x10), choice, _msg(0x20), backlog, _msg(0x50)), texts, [], FACTS)
    ids = [p.id for p in ul.pages]
    assert len(set(ids)) == len(ids), f"page ids name more than one page: {ids}"
    by_id = {p.id: p for p in ul.pages}
    ops = list(ul.unit.ops())

    def ref(o: m.Op, name: str) -> str:
        v = o[name]
        assert isinstance(v, m.TextRef)
        return v.unit

    options = next(o for o in ops if o.name == "CHOICE")["options"]
    assert isinstance(options, tuple) and [by_id[r.unit].style for r in options] == ["choice", "choice"]
    assert by_id[ref(next(o for o in ops if o.name == "BACKLOG_ADD"), "page")].style == "backlog"
    shown = [ref(o, "page") for o in ops if o.name == "PAGE"]
    assert [by_id[p].style for p in shown] == ["adv"] * 3
    last = [o for o in ops if o.name == "MSG"][-1]
    assert last["pages"] == 2 and by_id[lay.selected(shown[-1], 1)].style == "adv"
    assert all(ids.index(p) == int(p.rpartition("/p")[2]) for p in shown)  # a window page's id is its place
