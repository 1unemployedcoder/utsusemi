# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/uimock.py's kit on synthetic data: uimock.bin's sections as engine/tests/psp/uimock/main.c reads them (each a
16-byte head and its bytes, 64-aligned, the end's head last; a draw six words), a strip cut into its states, the
composite the engine's frame is checked against (a fill's and a picture's premultiplied "over", the texts' boxes
masked), the overlap check (a text over a button found, over a backdrop, inside its own row or over a dimmed screen
not), a census line's string literal and a picture name's format, a name plate read back from a font's own glyphs, the
built screens' mirror of ui's rules and a ui screen's commands."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest
from utsusemi.common import name_hash
from utsusemi.psp import atlas as at
from utsusemi.psp import bytecode as bc
from utsusemi.psp import target as tg

from uimockkit import art, built, run

# a synthetic program; its census file is named from it, never as a literal (G-DATA-2's census form)
PROG = "prog"
FONTS = tg.verified_fonts()


def _screen(texts: run.Texts | None = None) -> run.Screen:
    sc = run.Screen("synthetic")
    sc.fill(0, 0, run.W, run.H, 0xFF102030)
    button = np.zeros((20, 40, 4), np.uint8)
    button[...] = (200, 100, 50, 255)
    sc.pic(button, 100, 50, 255)
    sc.pic(button, 300, 50, 128)
    return sc


def test_uimock_bin_sections_are_aligned_heads_and_the_draws_six_words() -> None:
    sc = _screen()
    data = run.uimock_bin(sc, [b"T" * 20, b"P" * 100], b"B" * 70)
    assert struct.unpack_from("<I", data, 0)[0] == run.MAGIC
    at_, kinds = 64, []
    while True:
        kind, n, index, _ = struct.unpack_from("<4I", data, at_)
        kinds.append((kind, index, n))
        if kind == run.SEC_END:
            break
        assert at_ % 64 == 0, "a section that does not start 64-aligned"
        at_ = (at_ + 16 + n + 63) & ~63
    assert [k for k, _, _ in kinds] == [run.SEC_FONT, run.SEC_FONT, run.SEC_TEXTS, run.SEC_PICTURE, run.SEC_SCREEN, 0]
    assert kinds[-2][2] == 24 * len(sc.items), "a draw is not six words"
    assert len(sc.pictures) == 1, "the same picture twice is held twice"


def test_states_cut_a_strip_and_refuse_a_width_that_is_not_theirs() -> None:
    strip = np.arange(6 * 2 * 4, dtype=np.uint8).reshape(2, 6, 4)
    a, _b, c = art.states(strip, 3)
    assert a.shape == (2, 2, 4) and (c == strip[:, 4:6]).all()
    with pytest.raises(art.ArtError, match="not 4 states"):
        art.states(strip, 4)


def test_the_composite_blends_premultiplied_over_and_masks_the_texts() -> None:
    texts = run.Texts(tg.PspTarget(FONTS), FONTS)
    sc = _screen()
    sc.text(texts, "Back", 10, 200)
    f, mask = run.composite(sc)
    assert tuple(f[0, 0]) == (0x30, 0x20, 0x10), "the fill's colour (0xAABBGGRR) is not the composite's"
    assert tuple(f[60, 110]) == (200, 100, 50), "an opaque picture does not cover"
    half = f[60, 310]
    assert abs(half[0] - (200 * 128 / 255 + 0x30 * (1 - 128 / 255))) < 1e-6, "a picture's level is not premultiplied"
    assert mask[205, 20] and not mask[100, 20], "the text's box is not masked, or more is"


def test_overlaps_find_a_text_over_a_button_but_not_over_a_backdrop_or_inside_its_row() -> None:
    texts = run.Texts(tg.PspTarget(FONTS), FONTS)
    sc = _screen()
    big = np.zeros((run.H, run.W, 4), np.uint8)
    sc.pic(big, 0, 0)
    sc.text(texts, "Select", 400, 230)
    assert run.overlaps(sc) == [], "a text over a backdrop counted"
    sc.text(texts, "Back", 110, 55)
    assert len(run.overlaps(sc)) == 1, "a text over a button not found"
    assert run.overlaps(sc, frozenset({texts.add("Back")})) == [], "a text meant to lie on its row counted"
    sc.text(texts, "Off", 470, 100)
    assert any("leaves the screen" in o for o in run.overlaps(sc)), "a text off the screen not found"


def test_a_census_literal_and_a_names_format(tmp_path: Path) -> None:
    (tmp_path / f"{PROG}.bpsrc").write_text('x = 1;\n    l4 = f(1, "one", "pic_%02d");\n')
    h = name_hash(f"{PROG}._bp")
    assert art.literal(tmp_path, h, 2, 1) == "pic_%02d"
    assert art.printf(art.literal(tmp_path, h, 2, 1), 3) == "pic_03"
    with pytest.raises(art.ArtError, match="2 string literals"):
        art.literal(tmp_path, h, 2, 2)
    with pytest.raises(art.ArtError, match="no program"):
        art.program(tmp_path, "0" * 16)
    with pytest.raises(art.ArtError, match="one integer"):
        art.printf("a%db%d", 1)


def test_a_plate_page_lays_the_name_out_at_the_plate_size() -> None:
    page, width = run.plate_page(tg.PspTarget(FONTS), "Ann")
    assert page.glyphs and {g.size for g in page.glyphs} == {"plate"} and width > 0
    assert [chr(g.cp) for g in page.glyphs] == ["A", "n", "n"]


def test_an_atlas_reads_back_its_glyphs_as_the_plates_reader_does() -> None:
    """The plate reader's premise (screens.plate_text): two atlases of the same face, size and code point hold equal
    bitmaps, whatever else each holds, so a glyph of the package's atlas is found among the candidates'."""
    one = at.build(at.used(("latin", "body", ord(c)) for c in "Ab"), FONTS)
    two = at.build(at.used(("latin", "body", c) for c in range(0x21, 0x7F)), FONTS)

    def bitmap(a: at.Atlas, cp: int) -> bytes:
        e = next(e for e in a.entries if e.key.cp == cp)
        r = e.glyph
        return at.levels_of(a.pages[r.page])[r.y : r.y + r.h, r.x : r.x + r.w].tobytes()

    assert bitmap(one, ord("A")) == bitmap(two, ord("A")) and bitmap(one, ord("b")) == bitmap(two, ord("b"))
    assert bitmap(one, ord("A")) != bitmap(two, ord("B"))
    assert bc.Page("p", "choice", "en", ()).glyphs == ()


def _built() -> built.Built:
    """A synthetic package art: one sheet; the title's buttons (two states each) 12 px apart from y 52, its background
    at 40; the in-game menu's from y 40; the question's Yes and No at y 200; the config's background, a choice of two,
    a slider of four squares 5 px apart, a speaker; the save screen's backgrounds, two page tabs, two slot rows and its
    panel; every interface text an ink of 10 x 12 above its pen at 0, one row (the first save line's two)."""
    from utsusemi.gen import formats as gf
    from utsusemi.psp import uimenu

    def art_item(role: int, st: int, x: int, y: int, w: int, h: int, a0: int = 0, a1: int = 0) -> gf.UiArt:
        return gf.UiArt(role=role, state=st, asset=1, x=x, y=y, sx=8 * st, sy=0, w=w, h=h, arg0=a0, arg1=a1)

    roles = ["title_bg", *built.TITLE_ORDER, "title_extra", *built.MENU_ORDER]
    items = []
    for i, role in enumerate(roles):
        for st in (0, 1):
            y = 40 + 12 * (built.MENU_ORDER.index(role) if role in built.MENU_ORDER else i)
            items.append(art_item(uimenu.ROLES[role], st, 10, y, 8, 10))
    for k, role in enumerate(("confirm_yes", "confirm_no")):
        for st in (0, 1):
            items.append(art_item(uimenu.ROLES[role], st, 100 + 50 * k, 200, 8, 10))
    s = uimenu.SETTINGS
    items.append(art_item(uimenu.ROLES["config_bg"], 0, 0, 0, 8, 10))
    for v in (0, 1):
        for st in (0, 1):
            items.append(art_item(uimenu.ROLES["config_choice"], st, 100 + 20 * v, 80, 8, 10, s["effects"], v))
    for st in (0, 1):
        items.append(art_item(uimenu.ROLES["config_slider"], st, 100, 60, 4, 4, s["window"], 4 | 5 << 8))
    for st in (0, 1, 2):
        items.append(art_item(uimenu.ROLES["config_voice"], st, 200, 100, 8, 10, 1))
    for loading in (0, 1):
        items.append(art_item(uimenu.ROLES["save_bg"], 0, 0, 0, 8, 10, loading))
    for p in (0, 1):
        for st in (0, 1):
            items.append(art_item(uimenu.ROLES["save_tab"], st, 300 + 10 * p, 10, 8, 10, p))
    for r in (0, 1):
        items.append(art_item(uimenu.ROLES["save_slot"], 0, 20, 40 + 30 * r, 8, 10, r))
    items.append(art_item(uimenu.ROLES["save_panel"], 0, 320, 50, 8, 10))
    sheet = np.zeros((10, 24, 4), np.uint8)
    sheet[:, :8] = (200, 0, 0, 255)
    sheet[:, 8:16] = (0, 200, 0, 255)
    sheet[:, 16:] = (0, 0, 200, 255)
    ink = {i: [(0, -12, 10, 0)] for i in range(gf.TEXT_UI_CHARACTERS + 2)}
    rows = {i: [0] for i in ink}
    rows[gf.TEXT_UI_CHARACTERS] = [0, 13]  # the first save string's line: two rows at the panel's pitch
    return built.Built(items, {1: sheet}, built.UiTexts(ink, rows), 3, 0, ((7, 1), (7, 2)))


def _draws(sc: run.Screen) -> list[tuple[int, int, int]]:
    """Each picture draw: its picture's first channel at its top-left (state 0 red, state 1 green), its place."""
    return [(int(sc.prems[it[1]][0, 0, 0]), it[2], it[3]) for it in sc.items if it[0] == run.PICTURE]


def _boxes(sc: run.Screen) -> list[tuple[int, int, int, int]]:
    return [(it[2], it[3], it[4], it[5]) for it in sc.items if it[0] == run.BOX]


def test_the_built_menus_follow_ui_s_rules_the_column_the_cursor_the_hint() -> None:
    """The built screens' mirror places the package's art items as ui does (ruling LR-261): the title's buttons from
    the first one's place at the step to the second, the selected one in its second state, the extra chapter fourth
    only with its flag; the in-game menu's twelve rows over the dim, those that cannot be taken dimmed, and its hint;
    the question's dim, its line and No selected; the config's chosen button, its lit squares and a greyed speaker."""
    from utsusemi.gen import formats as gf
    from utsusemi.gen import params

    b = _built()
    sc = run.Screen("t")
    built.panel(sc, b, built.title_order(False), 0, [True] * 5)
    title = _draws(sc)
    assert [y for _, _, y in title[1:]] == [52 + 12 * i for i in range(5)], "the column's step"
    assert [r for r, _, _ in title[1:]] == [0] + [200] * 4, "the first button not the only one selected"
    sc = run.Screen("t")
    built.panel(sc, b, built.title_order(True), 5, [True] * 6)
    extra = _draws(sc)
    assert len(extra) == 7 and extra[4][2] == 52 + 12 * 3, "the extra chapter not fourth"
    assert extra[6][0] == 0, "the last button not selected"
    menu = run.Screen("m")
    able = built.menu_able(False, True)
    built.panel(menu, b, built.MENU_ORDER, able.index(True), able)
    assert any(it[0] == run.FILL for it in menu.items) and len(_draws(menu)) == 12
    levels = [it[4] for it in menu.items if it[0] == run.PICTURE]
    assert levels.count(255) == 12 - 3 and set(levels) == {255, 96 * 255 // 256}, "save, quick save, backlog dimmed"
    hx, hy = params.RUNTIME_UI_PARAMS_ART_HINT_X, params.RUNTIME_UI_PARAMS_ART_HINT_Y
    assert _boxes(menu) == [(hx, hy - 12, hx + 10, hy)], "the hint's ink at the hint area"
    built.ask(menu, b, gf.TEXT_UI_IDS_ASK_EXIT, 1)
    yes_no = _draws(menu)[-2:]
    assert yes_no == [(200, 100, 200), (0, 150, 200)], "Yes as shown, No selected, at their places"
    assert _boxes(menu)[-1][3] == 200 - 6 - 18, "the question's line not a gap and a line above Yes"
    assert run.overlaps(menu) == [], "the question's line checked against the dimmed menu under it"
    sc = run.Screen("c")
    built.config(sc, b, built.first_boot(b), 0)
    config = _draws(sc)
    choice = [(r, x) for r, x, y in config if y == 80]
    assert choice == [(200, 100), (0, 120)], "the effects' buttons: off as shown, on (first boot) chosen"
    lit = sorted(x for r, x, y in config if y == 60 and r == 0)
    assert lit == [100 + 5 * k for k in range(4)], "the window's squares not lit up to its first boot value"
    assert [(r, x) for r, x, y in config if y == 100] == [(0, 200)], "the speaker not greyed (its third state)"
    assert any(it[0] == run.FILL and it[3] == 58 for it in sc.items), "the cursor's band under the window's row"


def test_the_save_screen_follows_ui_s_rules_the_page_the_rows_the_panel() -> None:
    """The save screen's mirror (ui_save.c): saving's background, the page's tab in its second state, each row's plate
    and date, the cursor's band on the selected row, the panel of a used slot with its snapshot (a loose region at its
    place: the scene box-filtered to ICON0 and scaled) and its lines one under the other by their rows, four hints
    while the switch may be taken; loading's background and an empty slot's no panel."""
    from utsusemi.gen import params

    b = _built()
    scene = np.zeros((run.H, run.W, 4), np.uint8)
    scene[..., :3] = 90
    sc = run.Screen("s")
    built.save(sc, b, built.SaveState(False, True, 1, 0, frozenset({8}), scene, (0, 1)))
    draws = _draws(sc)
    assert draws[0] == (200, 0, 0) and draws[1:3] == [(200, 300, 10), (0, 310, 10)], "the background, page 2's tab"
    assert [(x, y) for _, x, y in draws[3:5]] == [(20, 40), (20, 70)] and draws[5][1:] == (320, 50), "rows, panel"
    assert [it[2:4] for it in sc.items if it[0] == run.FILL] == [(20, 40)], "the cursor on the first row"
    (want,) = sc.loose
    ((tx, ty),) = [it[2:4] for it in sc.items if it[0] == run.LOOSE]
    assert (tx, ty) == (320 + params.RUNTIME_UI_PARAMS_SAVE_THUMB_X, 50 + params.RUNTIME_UI_PARAMS_SAVE_THUMB_Y)
    assert want.shape[:2] == (params.RUNTIME_UI_PARAMS_SAVE_THUMB_H, params.RUNTIME_UI_PARAMS_SAVE_THUMB_W)
    assert (want[..., :3] == 90).all(), "a flat scene's snapshot not flat"
    boxes = _boxes(sc)
    assert len(boxes) == 2 + 2 + 4, "two dates, two lines, four hints"
    assert sc.within == [(20, 40, 28, 50), (20, 70, 28, 80), (320, 50, 328, 60), (320, 50, 328, 60)], "their pictures"
    ly = 50 + params.RUNTIME_UI_PARAMS_SAVE_LINE_Y
    pitch, gap = params.RUNTIME_UI_PARAMS_SAVE_LINE_PITCH, params.RUNTIME_UI_PARAMS_SAVE_LINE_GAP
    assert [bx[3] for bx in boxes[2:4]] == [ly, ly + 2 * pitch + gap], "the second line not under the first's two rows"
    sc = run.Screen("l")
    built.save(sc, b, built.SaveState(True, False, 0, 1, frozenset({8}), scene, ()))
    assert _draws(sc)[0] == (200, 0, 0) and len(_draws(sc)) == 1 + 2 + 2, "loading's background, no panel"
    assert not sc.loose and len(_boxes(sc)) == 2 + 3, "two dates, three hints (no switch)"


def test_icon_and_thumb_mirror_ui_s_snapshot() -> None:
    """ICON0 is the rounded mean of each pixel's box of the screen (ui_sys.c), and its scaled snapshot a bilinear
    resample that keeps a flat picture flat and a ramp's ends."""
    frame = np.zeros((run.H, run.W, 4), np.uint8)
    frame[:, :240, 0] = 255
    ic = built.icon(frame)
    assert ic.shape == (80, 144, 4) and (ic[..., 3] == 255).all()
    assert ic[0, 0, 0] == 255 and ic[0, 143, 0] == 0 and 0 < ic[0, 71, 0] <= 255, "the boxes' means"
    ramp = np.zeros((80, 144, 4), np.uint8)
    ramp[..., 0] = np.arange(144, dtype=np.uint8)[None, :]
    t = built.thumb(ramp, 120, 67)
    assert (
        t.shape == (67, 120, 4)
        and t[0, 0, 0] < 3
        and t[0, -1, 0] > 140
        and (np.diff(t[0, :, 0].astype(int)) >= 0).all()
    )


def test_a_ui_screen_is_its_backdrops_and_its_commands() -> None:
    """A ui screen's uimock.bin (uiscreen.c SEC_UI): its backdrops and its scenario's words, each command a head word
    (its kind | its arguments' count << 8) and its arguments, the pad's buttons and ui's screens read from the engine's
    headers, a frame's SAVE_INFO sites four words each; no picture, font or text of the composite's; the used slots
    read back from uimock.txt."""
    assert built.PAD["confirm"] == 1 and built.PAD["start"] and built.SCREENS["confirm"] == 8
    c = built.Choice(7, (1, 2), (0x1000, 0x1001), (5 | 6 << 16, 0xFFFF))
    sc = run.Screen("u")
    sc.ui = built.Scenario().backdrop(0).frame("session", "load_ok").choice(c).press("up", times=2).expect("none").words
    sc.backdrop(np.zeros((run.H, run.W, 4), np.uint8))
    sc.pic(np.zeros((4, 4, 4), np.uint8), 0, 0)
    sc.box(10, 20, 30, 40)
    assert sc.ui[:5] == [built.UI_BACKDROP | 1 << 8, 0, built.UI_FRAME | 2 << 8, 1 | 4, 0]
    assert sc.ui[5:14] == [built.UI_CHOICE | 8 << 8, 7, 2, 1, 2, 0x1000, 0x1001, 5 | 6 << 16, 0xFFFF]
    assert sc.ui[14:] == [built.UI_PRESS | 1 << 8, built.PAD["up"]] * 2 + [built.UI_EXPECT | 1 << 8, 0]
    data = run.uimock_bin(sc, [b"T" * 20], b"B" * 70)
    at_, kinds = 64, []
    while True:
        kind, n, _, _ = struct.unpack_from("<4I", data, at_)
        kinds.append(kind)
        if kind == run.SEC_END:
            break
        if kind == run.SEC_UI:
            assert list(struct.unpack_from(f"<{n // 4}I", data, at_ + 16)) == sc.ui
        at_ = (at_ + 16 + n + 63) & ~63
    assert kinds == [run.SEC_BACKDROP, run.SEC_UI, run.SEC_END]
    f = built.Scenario().frame("session", scene=(0x1122334455667788, 9)).slots().words
    assert f == [built.UI_FRAME | 10 << 8, 1, 0, built.SAVE_INFO, 0x55667788, 0x11223344, 9, 0, 0, 0, 0,
                 built.UI_SLOTS]  # fmt: skip
    assert run.slots_used("uimock.slot.3=1 uimock.slot_date.3=20261213 uimock.slot.0=2 uimock.ok=1") == (0, 3)
    mask = run.composite(sc)[1]
    assert mask[20, 10] and mask[39, 29] and not mask[60, 60], "a ui text's box masked, with its margin only"
    sc.box(50, 50, 60, 60, within=(40, 40, 70, 70))
    assert run.overlaps(sc) == [], "a text inside its picture counted"
    sc.box(50, 50, 80, 60, within=(40, 40, 70, 70))
    assert any("leaves its picture" in o for o in run.overlaps(sc)), "a text leaving its picture not found"
    draw = run.Screen("d")
    draw.box(0, 0, 1, 1)
    with pytest.raises(ValueError, match="ui screen"):
        run.uimock_bin(draw, [], b"")
