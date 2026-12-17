# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/uimock.py's kit on synthetic data: uimock.bin's sections as engine/tests/psp/uimock/main.c reads them (each a
16-byte head and its bytes, 64-aligned, the end's head last; a draw six words), a strip cut into its states, the
composite the engine's frame is checked against (a fill's and a picture's premultiplied "over", the texts' boxes
masked), the overlap check (a text over a button found, over a backdrop, inside its own row or over a dimmed screen
not), a census line's string literal and a picture name's format, a name plate read back from a font's own glyphs, the
built screens' mirror of ui's rules (the gallery's too: its definition and unlocks, its pages, viewer and music room)
and a ui screen's commands."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest
from utsusemi.common import name_hash
from utsusemi.psp import atlas as at
from utsusemi.psp import bytecode as bc
from utsusemi.psp import target as tg

from uimockkit import art, built, gallery, run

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


def test_the_built_menus_offer_an_exit_only_where_the_art_holds_it() -> None:
    """Ruling LR-360 (ui_panel.c there()): a package whose art leaves out the title's and the menu's Exit offers neither
    (the mirror's orders end before them); one whose art holds them offers both."""
    from dataclasses import replace

    from utsusemi.psp import uimenu

    b = _built()
    assert built.offered(b, built.title_order(False))[-1] == "title_exit"
    assert built.offered(b, built.MENU_ORDER) == list(built.MENU_ORDER)
    exits = {uimenu.ROLES["title_exit"], uimenu.ROLES["menu_exit"]}
    gone = replace(b, items=[it for it in b.items if it.role not in exits])
    assert built.offered(gone, built.title_order(False)) == list(built.title_order(False))[:-1]
    assert built.offered(gone, built.MENU_ORDER) == list(built.MENU_ORDER)[:-1]
    assert built.menu_able(True, True, built.offered(gone, built.MENU_ORDER)) == [True] * 5 + [False] + [True] * 5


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


def test_a_layout_s_art_items_follow_its_head_and_its_pieces() -> None:
    """The layout's art items start after its head ([ui.layout], with the gallery's asset) and its pieces' items."""
    from utsusemi.gen import formats as gf

    arts = [gf.UiArt(role=r, state=0, asset=1, x=r, y=2, sx=0, sy=0, w=4, h=4, arg0=0, arg1=0) for r in (0, 1)]
    piece = gf.UiLayoutItem(piece=0, x=0, y=0, colour=0, shadow=0)
    layout = gf.UiLayout(count=1, art=2, gallery=5).pack() + piece.pack() + b"".join(a.pack() for a in arts)
    assert built.art_items(layout) == (arts, 5), "the art items not read after the layout's head and its pieces"


def _gallery() -> tuple[built.Built, built.Gallery]:
    """A synthetic gallery: five CG entries on two pages (page 0: three on the first row at x 20, 40, 60, one on the
    second; page 1: one), six pictures (entry 0's two, the first seen by bit 3, the second by bit 4 or 5; entry 1's by
    bit 7; entry 2's by none; entry 3's by bit 9; entry 4's by bit 7 too), two scene replays (flags 150, 151), four
    tracks (the second one the package lacks, the third in the second column, wider than the list's picture); their art
    items over sheet 1 (three colours, 8 px each), the thumbnails' sheet 2 (each pixel its x and y) and the music
    list's sheet 3 (each pixel its x)."""
    from utsusemi.gen import formats as gf
    from utsusemi.psp import uimenu

    def it(role: str, st: int, x: int, y: int, a0: int = 0, asset: int = 1, w: int = 8, sx: int = -1) -> gf.UiArt:
        return gf.UiArt(role=uimenu.ROLES[role], state=st, asset=asset, x=x, y=y, sx=8 * st if sx < 0 else sx, sy=0,
                        w=w, h=10, arg0=a0, arg1=0)  # fmt: skip

    items = [it("title_bg", 0, 0, 0)]
    for i, role in enumerate([*built.TITLE_ORDER, "title_extra", "title_gallery", *built.EXTRA_ORDER]):
        items += [it(role, st, 10, 40 + 12 * i) for st in (0, 1)]
    for pre, pages in (("gallery", 2), ("replay", 1)):
        items.append(it(f"{pre}_bg", 0, 0, 0))
        items += [it(f"{pre}_tab", st, 300 + 14 * p, 2, p) for p in range(pages) for st in (0, 1)]
        items.append(it(f"{pre}_frame", 0, -1, -1))
    items.append(it("music_bg", 0, 0, 0))
    items += [it("music_list", st, 10, 20, asset=3, w=40, sx=40 * st) for st in (0, 1)]
    sheet = np.zeros((10, 24, 4), np.uint8)
    sheet[:, :8], sheet[:, 8:16], sheet[:, 16:] = (200, 0, 0, 255), (0, 200, 0, 255), (0, 0, 200, 255)
    thumbs = np.zeros((30, 70, 4), np.uint8)
    thumbs[..., 0] = np.arange(70, dtype=np.uint8)[None, :]
    thumbs[..., 1] = np.arange(30, dtype=np.uint8)[:, None]
    thumbs[..., 3] = 255
    music = np.zeros((10, 80, 4), np.uint8)
    music[..., 0] = np.arange(80, dtype=np.uint8)[None, :]
    music[..., 3] = 255
    head = gf.UiGallery(entries=5, replays=2, contents=6, tracks=4, bits=5, pages=2, replay_pages=1, thumb_w=10,
                        thumb_h=8, replay_w=10, replay_h=8, open_flag=220, music_flag=221, music_flag2=222)  # fmt: skip
    entries = [gf.UiGalleryEntry(page=p, slot=s, contents=n, first=f, sheet=2, sx=sx, sy=sy, x=x, y=y)
               for p, s, n, f, sx, sy, x, y in ((0, 0, 2, 0, 0, 0, 20, 40), (0, 1, 1, 2, 22, 0, 40, 40),
                                                (0, 2, 1, 3, 0, 9, 60, 40), (0, 3, 1, 4, 22, 9, 30, 60),
                                                (1, 0, 1, 5, 0, 18, 20, 40))]  # fmt: skip
    replays = [gf.UiGalleryReplay(page=0, slot=k, gflag=150 + k, unit=1 + k, sheet=2, sx=44, sy=9 * k, x=20 + 20 * k,
                                  y=100) for k in (0, 1)]  # fmt: skip
    contents = [gf.UiGalleryContent(picture=0x1000 + k, first_bit=f, bit_count=n)
                for k, (f, n) in enumerate(((0, 1), (1, 2), (3, 1), (4, 0), (4, 1), (3, 1)))]  # fmt: skip
    places = ((0x2000, 0, 0, 20), (0, 0, 4, 20), (0x2001, 21, 0, 30), (0x2002, 0, 8, 20))
    tracks = [gf.UiGalleryTrack(stream=s, sx=x, sy=y, w=w, h=4) for s, x, y, w in places]
    bits = (3, 4, 5, 7, 9)
    d = head.pack() + b"".join(r.pack() for r in entries) + b"".join(r.pack() for r in replays)
    d += b"".join(r.pack() for r in contents) + b"".join(r.pack() for r in tracks)
    g = built.Gallery.of(d + b"".join(b.to_bytes(4, "little") for b in bits))
    b = built.Built(items, {1: sheet, 2: thumbs, 3: music}, built.UiTexts({i: [(0, -12, 10, 0)] for i in range(80)},
                    {i: [0] for i in range(80)}), 3, 0, (), g, 64)  # fmt: skip
    return b, g


def _pictures(sc: run.Screen) -> list[tuple[int, int, int, int, int]]:
    """Each picture draw: its first pixel's red and green, its place, its level."""
    return [(int(sc.prems[i][0, 0, 0]), int(sc.prems[i][0, 0, 1]), x, y, a)
            for k, i, x, y, a, _ in sc.items if k == run.PICTURE]  # fmt: skip


def test_a_gallery_definition_is_read_and_its_unlocks_mirror_the_eboot_s() -> None:
    """The definition's records read back; UI_UNLOCK's mirror sets the first bit of each picture of an entry (one
    without bits passed over) and refuses an entry with none or a bit beyond the registry; an entry is open once any
    bit of any of its pictures is seen (a bit two entries share opens both), a replay once its flag is set."""
    _b, g = _gallery()
    assert (len(g.entries), len(g.replays), len(g.contents), len(g.tracks), g.bits) == (5, 2, 6, 4, [3, 4, 5, 7, 9])
    assert g.unlock_bits([0], 64) == frozenset({3, 4}) and g.unlock_bits([3], 64) == frozenset({9})
    with pytest.raises(art.ArtError, match="no picture"):
        g.unlock_bits([2], 64)
    with pytest.raises(art.ArtError, match="beyond"):
        g.unlock_bits([3], 8)
    assert g.open_entries(frozenset({3, 4}), 64) == frozenset({0})
    assert g.open_entries(frozenset({7}), 64) == frozenset({1, 4}), "a shared bit opens both entries"
    assert g.open_entries(frozenset({9}), 8) == frozenset(), "a bit beyond the registry counted"
    assert g.open_replays({151}) == frozenset({1})


def test_the_gallery_pages_follow_ui_s_rules_the_tabs_the_locked_frames_the_cursor() -> None:
    """The pages' mirror (ui_gallery.c page_art): the background, every page's tab (the open page's in its second
    state), a locked entry's frame alone at its offset from the entry's place, an open one's thumbnail (its second state
    thumb_w + 1 to the right under the cursor), the CG pages' hint at their top left and the replay's at the menus'
    place; the cursor's first entry and its steps (along a row wrapping round it, down to the nearest row by x)."""
    from utsusemi.gen import formats as gf
    from utsusemi.gen import params

    b, g = _gallery()
    sc = run.Screen("g")
    gallery.gallery_page(sc, b, g, False, 0, frozenset({0, 1, 3}), 1)
    draws = _pictures(sc)
    assert draws[0][2:4] == (0, 0) and [d[:4] for d in draws[1:3]] == [(0, 200, 300, 2), (200, 0, 314, 2)], "tabs"
    assert [d[:4] for d in draws[3:]] == [(0, 0, 20, 40), (33, 0, 40, 40), (200, 0, 59, 39), (22, 9, 30, 60)]
    assert {it[1] for it in sc.items if it[0] == run.PICTURE and sc.prems[it[1]].shape[:2] == (8, 10)}, "thumb size"
    hx, hy = params.RUNTIME_UI_PARAMS_GALLERY_HINT_X, params.RUNTIME_UI_PARAMS_GALLERY_HINT_Y
    assert _boxes(sc) == [(hx, hy - 12, hx + 10, hy)], "the CG pages' hint not at their top left"
    sc = run.Screen("r")
    gallery.gallery_page(sc, b, g, True, 0, g.open_replays({150}), 0)
    assert [d[:4] for d in _pictures(sc)[2:]] == [(55, 0, 20, 100), (200, 0, 39, 99)], "the replay's entries"
    ax, ay = params.RUNTIME_UI_PARAMS_ART_HINT_X, params.RUNTIME_UI_PARAMS_ART_HINT_Y
    assert _boxes(sc) == [(ax, ay - 12, ax + 10, ay)], "the replay's hint not at the menus' place"
    cells, open_ = gallery.cells(g, False), frozenset({0, 1, 3})
    assert gallery.first_open(cells, 0, open_) == 0 and gallery.first_open(cells, 1, open_) == -1
    assert gallery.step(cells, 0, open_, 0, "right") == 1 and gallery.step(cells, 0, open_, 1, "right") == 0, "the row"
    assert gallery.step(cells, 0, open_, 0, "down") == 3 and gallery.step(cells, 0, open_, 3, "down") == 0, "the rows"
    assert gallery.step(cells, 0, open_, 1, "left") == 0
    row = frozenset({0, 1, 2})
    assert gallery.step(cells, 0, row, 1, "right") == 2 and gallery.step(cells, 0, row, 2, "right") == 0, (
        "nearest ahead"
    )
    assert gallery.step(cells, 0, row, 1, "left") == 0 and gallery.step(cells, 0, row, 0, "left") == 2, "wrapping left"
    assert gf.TEXT_UI_IDS_HINT_GALLERY != gf.TEXT_UI_IDS_HINT_REPLAY


def test_the_viewer_shows_a_picture_s_centre_band_and_the_music_room_its_buttons() -> None:
    """The viewer's mirror: black, then the band of the picture's full frame the screen holds, centred (a picture not
    larger than the copy's screen at the game's scale; a larger one pans by itself: refused). The music room's mirror
    (ui_gallery.c us_ui_music_prims): its background, each track's rectangle of the list's picture (the selected one's
    second state) at the list's place plus its own, cut to the list's picture, one the package lacks dimmed; its hint;
    the first track the package holds selected first, down to the next in its column, right to the other column."""
    from utsusemi.gen import params

    b, g = _gallery()
    full = np.zeros((360, 480, 4), np.uint8)
    full[..., 1] = np.minimum(np.arange(360), 255).astype(np.uint8)[:, None]
    full[..., 3] = 255
    sc = run.Screen("v")
    gallery.viewer(sc, full)
    assert sc.items[0][0] == run.FILL and sc.items[0][4] == 0xFF000000
    (pic,) = [sc.prems[i] for k, i, *_ in sc.items if k == run.PICTURE]
    assert pic.shape[:2] == (run.H, run.W) and pic[0, 0, 1] == (360 - run.H) // 2, "the band not centred"
    with pytest.raises(art.ArtError, match="pans"):
        gallery.viewer(run.Screen("w"), np.zeros((360, 542, 4), np.uint8))
    sc = run.Screen("m")
    gallery.music(sc, b, g, 0)
    draws = _pictures(sc)
    dim = params.RUNTIME_UI_PARAMS_MENU_DISABLED_LEVEL * 255 // 256
    assert [(r, x, y, a) for r, _g, x, y, a in draws[1:]] == [(40, 10, 20, 255), (0, 10, 24, dim), (21, 31, 20, 255),
                                                             (0, 10, 28, 255)]  # fmt: skip
    widths = [sc.prems[i].shape[1] for k, i, *_ in sc.items if k == run.PICTURE][1:]
    assert widths == [20, 20, 19, 20], "the second column's button not cut to the list's picture"
    ax, ay = params.RUNTIME_UI_PARAMS_ART_HINT_X, params.RUNTIME_UI_PARAMS_ART_HINT_Y
    assert _boxes(sc) == [(ax, ay - 12, ax + 10, ay)]
    assert gallery.music_first(g) == 0 and gallery.music_step(g, 0, "down") == 3, "the dimmed track not passed over"
    assert gallery.music_step(g, 0, "right") == 2 and gallery.music_step(g, 2, "left") == 0
    assert gallery.music_step(g, 3, "down") == 3, "a step past the column's last"


def test_the_gallery_s_commands_and_the_title_s_columns() -> None:
    """UI_GFLAG, UI_UNLOCK and UI_WAIT one command per flag, per entry, a frame count; ui's gallery screens read from
    ui.h; the title's column with Extra after the extra chapter, the column it opens with CG and Scene only when the
    pictures are offered (the definition's open flag) and the music room only when it is (its flags; the JP copy's
    rule, 01b1723b5f91e89c:430-459)."""
    words = built.Scenario().gflag(220, 222).unlock(3).wait(5).words
    assert words == [built.UI_GFLAG | 1 << 8, 220, built.UI_GFLAG | 1 << 8, 222, built.UI_UNLOCK | 1 << 8, 3,
                     built.UI_WAIT | 1 << 8, 5]  # fmt: skip
    assert (built.SCREENS["gallery"], built.SCREENS["viewer"], built.SCREENS["music"]) == (10, 11, 12)
    order = built.title_order(True, True)
    assert order.index("title_extra") + 1 == order.index("title_gallery") == order.index("title_config") - 1
    assert "title_gallery" not in built.title_order(False)
    assert built.extra_order(True, False) == ["title_cg", "title_replay", "title_back"]
    assert built.extra_order(True, True) == list(built.EXTRA_ORDER)
    assert built.extra_order(False, True) == ["title_music", "title_back"], "CG and Scene without the pictures' flag"
