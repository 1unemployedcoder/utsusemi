# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the port's own texts and made-up names).
"""The interface text block (`psp.uitext`, formats.toml `[text.ui]`, rulings LR-7 item 4, LR-28): every id of
`us_ui_text_t` laid out in its area, the two layouts of a text naming the confirm button, the digits, the errors'
messages, the characters' names, the block the pack holds and the re-read checks, and the names the plan derives,
each check with its seeded error (R15)."""

from __future__ import annotations

import pytest

from utsusemi.gen import errors as ge
from utsusemi.gen import formats as gf
from utsusemi.gen import params
from utsusemi.ir import linebreak as lb
from utsusemi.ir.target import Size
from utsusemi.psp import bytecode as bc
from utsusemi.psp import target as tg
from utsusemi.psp import uitext as ut

CIRCLE, CROSS = (ord(b) for b in ut.BUTTONS)


@pytest.fixture(scope="module")
def facts() -> tg.PspTarget:
    return tg.psp_target()


def cps(p: bc.Page) -> list[int]:
    return [g.cp for g in p.glyphs]


def test_every_id_has_its_page_in_id_order(facts: tg.PspTarget) -> None:
    """Page i is interface text i (ui.h us_ui_text_t), every page style 3 and English; a label on the choice window's
    one line, an id with no text a page of no glyphs, the characters' names after `characters`."""
    pages = ut.pages(facts, ["Ann", ""])
    assert len(pages) == gf.TEXT_UI_CHARACTERS + 2 and [p.id for p in pages] == [str(i) for i in range(len(pages))]
    assert all(p.style == "choice" and p.lang == "en" and not p.speaker for p in pages)
    assert "".join(map(chr, cps(pages[gf.TEXT_UI_IDS_NEW_GAME]))) == "NewGame"  # spaces make no record
    assert len({g.y for g in pages[gf.TEXT_UI_IDS_LAST_CHOICE].glyphs}) == 1  # one line
    assert "".join(map(chr, cps(pages[gf.TEXT_UI_CHARACTERS]))) == "Ann" and pages[-1].glyphs == ()
    assert pages[gf.TEXT_UI_IDS_QUIT - 1 + 2 + 1].glyphs != ()  # retry's cross layout follows quit's two
    gap = gf.TEXT_UI_ERRORS + 2 * 16 * 15  # no family 15: an id with no text
    assert pages[gap].glyphs == ()


def test_a_text_naming_the_confirm_button_has_two_layouts(facts: tg.PspTarget) -> None:
    """`quit`, `retry` and an error whose message names {confirm}: the id with the circle, the id after it with the
    cross (C-23); another error's message takes both ids alike (seeded: the cross layout given the circle)."""
    pages = ut.pages(facts, [])
    quit_ = gf.TEXT_UI_IDS_QUIT
    assert CIRCLE in cps(pages[quit_]) and CROSS in cps(pages[quit_ + 1]) and CROSS not in cps(pages[quit_])
    named = [e for e in ge.ERRORS.values() if ut.CONFIRM in e.message]
    plain = [e for e in ge.ERRORS.values() if ut.CONFIRM not in e.message]
    assert named and plain
    for e, both in ((named[0], False), (plain[0], True)):
        i = gf.TEXT_UI_ERRORS + 2 * (16 * ge.FAMILIES[e.family] + e.n)
        assert (cps(pages[i]) == cps(pages[i + 1])) is both and pages[i].glyphs != ()
    assert CROSS in cps(pages[gf.TEXT_UI_ERRORS + 2 * (16 * ge.FAMILIES[named[0].family] + named[0].n) + 1])


def test_digits_are_one_glyph_at_the_left_edge_and_messages_wrap_in_the_error_area(facts: tg.PspTarget) -> None:
    """The 16 hex digits one glyph each at the area's left edge; an error's message breaks into lines of the error
    area (its pitch), within its line count; a label wider than its one line fails (the seed)."""
    pages = ut.pages(facts, [])
    digits = pages[gf.TEXT_UI_DIGITS : gf.TEXT_UI_DIGITS + 16]
    assert ["".join(map(chr, cps(p))) for p in digits] == list(ut.DIGITS) and all(p.glyphs[0].x <= 1 for p in digits)
    rows = {
        len({g.y for g in pages[gf.TEXT_UI_ERRORS + 2 * (16 * ge.FAMILIES[e.family] + e.n)].glyphs})
        for e in ge.ERRORS.values()
    }
    assert max(rows) > 1 and max(rows) <= ut.error_area().lines
    with pytest.raises(ut.UiTextError, match="lines of its area"):
        ut.pages(facts, ["A name far too long to sit on the one line of the choice window's text area at all"])


def test_the_block_holds_only_pages_and_glyphs_and_reads_back() -> None:
    """The block is a unit block's layout with no code, sites, seen rows, runs, asset keys, pairs or variants; its pages
    and glyph records decode back (a glyph id from the font's ids)."""
    pages = (bc.Page("0", "choice", "en", (bc.Glyph("latin", "body", 0x41, 0, 14),)), bc.Page("1", "choice", "en", ()))
    data = ut.block(pages, lambda face, size, cp: cp - 0x40)
    hd = gf.UnitBlock.unpack(data)
    assert (hd.code_words, hd.site_count, hd.seen, hd.runs, hd.asset_keys, hd.pairs, hd.variants) == (0,) * 7
    sec = bc.sections(data)
    assert hd.pages == 2 and hd.glyphs == 1 and gf.TextGlyph.unpack(sec["glyphs"]).glyph == 1
    assert gf.TextPage.unpack(sec["pages"], gf.TextPage.FORMAT.size).first_glyph == 1


def test_the_pack_holds_the_block_as_the_text_class_one_asset_and_the_reread_checks_it() -> None:
    """The synthetic package carries the interface text block as the text class's asset 0, which the re-read decodes
    (seeded: a glyph id past the font fails INV-DATA-2)."""
    from dataclasses import replace

    from utsusemi.cli import synthpkg
    from utsusemi.psp import pack as pk
    from utsusemi.psp import package, reread

    pkg = synthpkg.build(tg.verified_fonts())
    aid = pk.asset_id("text", 0)
    assert pkg.identities[aid] == pk.TEXTS and pkg.kinds[aid] == "texts"
    reread.reread(pkg.stamped(bytes(range(16))), pkg.identities, pkg.kinds)
    s = synthpkg.script()
    f, texts, _ = package.text(tg.verified_fonts(), tg.psp_target(), s.units, s.characters, 0)
    bad = replace(f, glyph=lambda *_: 0xFFFF)
    with pytest.raises(reread.RereadError, match="outside the font"):
        p = pk.build(s, f, synthpkg._assets(), texts=ut.block(ut.pages(tg.psp_target(), s.characters), bad.glyph))
        reread.reread(p.stamped(bytes(range(16))), p.identities, p.kinds)
    assert texts


def test_the_plan_names_each_character_by_the_name_plate_its_voiced_messages_carry() -> None:
    """`cli.plan.character_names`: per VOICE_PLAY character, the name plate most messages that speak its voices carry
    (none: ""); a message with no voice names no one (seeded: the plate of an unvoiced message counted)."""
    from utsusemi.cli import plan as cplan
    from utsusemi.gen import ops as g
    from utsusemi.ir import layout as lay
    from utsusemi.ir import linebreak as lb
    from utsusemi.ir import model as ir

    def plate(name: str) -> tuple[lb.Glyph, ...]:
        return tuple(lb.Glyph("latin", "body", ord(c), 7 * k, 12) for k, c in enumerate(name))

    pages = (lay.Page("u/p0", "adv", "en", (), plate("Kim")), lay.Page("u/p1", "adv", "en", (), plate("Lee")))

    def msg(src: int, voice: str | None) -> ir.Op:
        return ir.op("MSG", src, reveal_end=ir.imm(1), voice=ir.AssetRef(voice) if voice else None, auto_bytes=1,
                     flags=0, pages=1)  # fmt: skip

    body = (
        ir.op("VOICE_PLAY", 1, ch=0, asset=ir.AssetRef("v1"), volume=256, character=1),
        ir.op("PAGE", 1, page=ir.TextRef("u/p0"), select=ir.imm(0)),
        msg(2, "v1"),
        ir.op("PAGE", 3, page=ir.TextRef("u/p1"), select=ir.imm(0)),
        msg(4, None),
        msg(5, None),
    )
    unit = lay.UnitLayout(ir.Unit("u", "0123456789abcdef", body), pages, (), {})
    assert cplan.character_names({"u": unit}, 3) == ("", "Kim", ""), "an unvoiced message's plate named someone"
    assert g.LIMITS["objects"] > 0


def test_a_hint_names_both_buttons_in_each_layout_and_ends_at_its_area_s_right_edge(facts: tg.PspTarget) -> None:
    """The PSP buttons' hints (ruling LR-261): the confirm and cancel buttons swap between the two layouts (circle
    confirms in the id's, cross in the next), and each line is laid flush right, its last glyph's ink at the area's
    right edge less the 2 px the ink keeps, so ui draws it at the screen's right."""
    pages = ut.pages(facts, ())
    i = gf.TEXT_UI_IDS_HINT_MENU
    first = [chr(g.cp) for g in pages[i].glyphs]
    second = [chr(g.cp) for g in pages[i + 1].glyphs]
    assert first[0] == ut.BUTTONS[0] and ut.BUTTONS[1] in first, "the id's layout: circle confirms, cross cancels"
    assert second[0] == ut.BUTTONS[1] and ut.BUTTONS[0] in second, "the next layout: the buttons swapped"
    w = lb.WINDOWS["choice"].width
    last = pages[i].glyphs[-1]
    box = facts.glyph_box(last.face, last.size, last.cp)
    right = last.x * lb.SUBPX + box.x1
    assert (w - 4) * lb.SUBPX <= right <= w * lb.SUBPX, "the hint does not end at its area's right edge"
    label = pages[gf.TEXT_UI_IDS_EXIT].glyphs
    assert label[0].x < 4, "a label not flush left"


def test_the_question_before_leaving_is_centred_in_its_area(facts: tg.PspTarget) -> None:
    """Ruling LR-286 (a): each question's line is laid out centred in the choice window's text area (ui draws the area
    centred on the screen), its ink as far from the area's left edge as from its right within a pixel or two."""
    pages = ut.pages(facts, ())
    w = lb.WINDOWS["choice"].width * lb.SUBPX
    for i in (gf.TEXT_UI_IDS_ASK_TITLE, gf.TEXT_UI_IDS_ASK_EXIT):
        gs = pages[i].glyphs
        first, last = gs[0], gs[-1]
        left = first.x * lb.SUBPX + facts.glyph_box(first.face, first.size, first.cp).x0
        right = last.x * lb.SUBPX + facts.glyph_box(last.face, last.size, last.cp).x1
        assert abs(left - (w - right)) <= 4 * lb.SUBPX, f"question {i} is not centred"


def test_the_save_strings_follow_the_characters_centred_in_the_panel_lines_at_the_small_size(
    facts: tg.PspTarget,
) -> None:
    """The save screen's panel lines (the copy's two centred lines, a34e400c5c19a32d:252-267): one page per save string
    in [text.strings] order from the characters' end on, at the small size, centred in the panel's line width, a long
    one on a second row; a string longer than the rows a line may take fails the build."""
    names = ("Speaker A", "Speaker B")
    saves = ("A short scene", "A longer scene name, on two rows now")
    pages = ut.pages(facts, names, saves)
    first = gf.TEXT_UI_CHARACTERS + len(names)
    assert len(pages) == first + len(saves)
    w = params.RUNTIME_UI_PARAMS_SAVE_LINE_W * lb.SUBPX
    small: Size = "small"
    for k, text in enumerate(saves):
        gs = pages[first + k].glyphs
        assert {g.size for g in gs} == {"small"} and len(gs) == len(text.replace(" ", ""))
        row = [g for g in gs if g.y == gs[0].y]
        left = row[0].x * lb.SUBPX + facts.glyph_box(row[0].face, small, row[0].cp).x0
        right = row[-1].x * lb.SUBPX + facts.glyph_box(row[-1].face, small, row[-1].cp).x1
        assert abs(left - (w - right)) <= 4 * lb.SUBPX, f"save string {k} is not centred"
    assert len({g.y for g in pages[first].glyphs}) == 1 and len({g.y for g in pages[first + 1].glyphs}) == 2
    with pytest.raises(ut.UiTextError, match="lines"):
        ut.pages(facts, names, ("word " * 40,))


def test_a_dates_marks_are_one_glyph_centred_in_a_digits_cell(facts: tg.PspTarget) -> None:
    """The save screen's dates (the copy's YYYY/MM/DD  hh:mm:ss and an empty slot's dashes, a34e400c5c19a32d:236-239):
    the slash, the colon and the dash one glyph each, its ink centred in a digit's cell (ui draws a date cell by
    cell)."""
    pages = ut.pages(facts, ())
    cell = params.RUNTIME_UI_PARAMS_ERROR_DIGIT_PITCH * lb.SUBPX
    for i, mark in ((gf.TEXT_UI_IDS_SLASH, "/"), (gf.TEXT_UI_IDS_COLON, ":"), (gf.TEXT_UI_IDS_DASH, "-")):
        (g,) = pages[i].glyphs
        assert chr(g.cp) == mark
        box = facts.glyph_box(g.face, g.size, g.cp)
        middle = g.x * lb.SUBPX + (box.x0 + box.x1) // 2
        assert abs(2 * middle - cell) <= 4 * lb.SUBPX, f"mark {mark!r} is not centred in its cell"


def test_the_save_screens_hints_are_flush_left_under_its_panel(facts: tg.PspTarget) -> None:
    """The save screen's hints (ui_save.c): one a row under its panel, from the panel's left edge, so each is laid out
    flush left in its area (the other screens' hints are flush right at the screen's right edge)."""
    pages = ut.pages(facts, ())
    names = ("hint_save", "hint_load", "hint_to_load", "hint_to_save", "hint_back", "hint_page")
    for name in names:
        base = getattr(gf, f"TEXT_UI_IDS_{name.upper()}")
        for i in (base, base + 1) if name in gf.TEXT_UI_TWO_LAYOUTS else (base,):
            gs = pages[i].glyphs
            assert gs and gs[0].x <= 2, f"save hint {name} ({i}) is not flush left"
    hint = pages[gf.TEXT_UI_IDS_HINT_MENU].glyphs
    assert hint[0].x > 100, "the in-game menu's hint stays flush right"
