# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic pictures only.
"""The menus' art (ruling LR-261; psp.uimenu, psp.uilabel, the layout's art items): a plate is the siblings' common
pixels and our label lands on it in their look; the title's column ends above the screen's bottom with ours in it; the
in-game menu's twelve rows fit the screen; the config's widgets are one item each (a slider two: its square off and on,
its squares and step in its argument); the sheets hold every rectangle an item names, an identical picture once; the
layout carries the art items after the pieces' and the re-read refuses an item outside its picture."""

from __future__ import annotations

import numpy as np
import pytest

from utsusemi.gen import formats as gf
from utsusemi.psp import target as tg
from utsusemi.psp import uiart, uilabel, uimenu

FONTS = tg.verified_fonts()
W, H = uimenu.W, uimenu.H


def _rgba(h: int, w: int, seed: int) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w]
    out = np.stack([(x * 3 + seed) % 200 + 40, (y * 5 + seed) % 200 + 40, (x + y + seed) % 200 + 40, x * 0 + 255], -1)
    return out.astype(np.uint8)


def _labelled(h: int, w: int, k: int) -> np.ndarray:
    """A sibling: one plate (a gradient) with its own dark label (a bar at its own place)."""
    p = np.zeros((h, w, 4), np.uint8)
    p[..., 0] = np.linspace(180, 220, w, dtype=np.uint8)[None, :]
    p[..., 1:3] = 200
    p[..., 3] = 255
    x0 = 4 + 36 * (k % 6)  # labels apart: no pixel under more than two of them
    p[h // 3 : 2 * h // 3, x0 : x0 + w // 8, :3] = 20
    return p


def test_a_plate_is_the_siblings_common_pixels_and_our_label_lands_on_it() -> None:
    sibs = [_labelled(30, 240, k) for k in range(6)]
    p = uilabel.plate(sibs)
    assert (p[..., 0] >= 180).all(), "a label's pixel stayed in the plate"
    look = uilabel.ink(sibs, p)
    assert look.colour[:3] == (20, 20, 20) and 5 <= look.height <= 11, "the labels' colour or height"
    b = uilabel.button("Continue", p, look, FONTS)
    assert b.shape == p.shape and (b != p).any(axis=2).sum() > 30, "our label is not on the plate"
    assert (b[..., 3] == 255).all()
    with pytest.raises(uilabel.UiLabelError, match="no plate"):
        uilabel.plate(sibs[:2])


def _source() -> uimenu.Source:
    strip = np.concatenate([_rgba(64, 448, 1), _rgba(64, 448, 2), _rgba(64, 448, 3)], axis=1)
    sibs = [np.concatenate([_labelled(64, 448, k)] * 3, axis=1) for k in range(10)]
    screens = []
    for s in range(3):
        scr = np.zeros((960, 1280, 4), np.uint8)
        for k in range(10):
            scr[38 + 80 * k + 10 : 38 + 80 * k + 70, 0:388] = _labelled(60, 388, k + s)
        screens.append(scr)
    two = np.concatenate([_rgba(25, 100, 4), _rgba(25, 100, 5)], axis=1)
    return uimenu.Source(
        title_bg=_rgba(960, 1280, 9),
        title_buttons=dict.fromkeys(("title_new_game", "title_load", "title_config", "title_exit"), strip),
        title_siblings=sibs,
        title_column=(416, 498, 80),
        menu_strips=screens,
        menu_row=(0, 38, 388, 80),
        menu_rows={
            "menu_save": 0,
            "menu_load": 1,
            "menu_backlog": 2,
            "menu_auto": 3,
            "menu_skip": 4,
            "menu_config": 5,
            "menu_hide": 7,
            "menu_title": 8,
            "menu_exit": 9,
        },
        config_bg=_rgba(960, 1280, 7),
        config_choices={
            "a": ("effects", 425, (two, 601), (two, 510)),
            "b": (None, 168, (two, 679), (two, 510)),
            "c": ("voice_stop", 462, (two, 509), (two, 604)),
        },
        config_square=np.concatenate([_rgba(30, 30, 1), _rgba(30, 30, 2)], axis=1),
        config_sliders={"w": ("window", 653, 202, 10), "m": ("master", 599, 496, 10)},
        config_step=34,
        config_speakers=[np.concatenate([_rgba(112, 120, k)] * 3, axis=1) for k in range(9)],
        config_speaker_row=(78, 721, 125),
        config_cut=(153, 164, 42),
        config_speaker_flag=240,
        save_bgs=(_rgba(960, 1280, 11), _rgba(960, 1280, 12)),
        save_tabs=[np.concatenate([_rgba(26, 15 + k % 3, k), _rgba(26, 15 + k % 3, k + 1)], axis=1) for k in range(8)],
        save_tabs_at=(868, 43, 80, 32),
        save_row=_rgba(64, 752, 13),
        save_rows_at=(49, 144, 80),
        save_panel=_rgba(388, 388, 14),
        save_panel_at=(843, 142),
    )


def test_the_title_and_the_menu_fit_the_screen_with_ours_among_the_copys() -> None:
    src = _source()
    title = uimenu.title(src, {"title_continue": "Continue", "title_extra": "Extra Chapter"}, FONTS)
    roles = [e.role for e in title if e.state == 0]
    assert roles == [
        "title_bg",
        "title_new_game",
        "title_continue",
        "title_load",
        "title_extra",
        "title_config",
        "title_exit",
    ], "the title's buttons not in the port's order"
    last = max(e.y + e.rgba.shape[0] for e in title if e.role != "title_bg")
    assert last == H - uimenu.BOTTOM, "the title's column does not end above the screen's bottom"
    menu = uimenu.menu(
        src,
        {
            "menu_quick_save": "Quick Save",
            "menu_quick_load": "Quick Load",
            "menu_last_choice": "Back to the Last Choice",
        },
        FONTS,
    )
    rows = [e for e in menu if e.state == 0]
    assert len(rows) == 12 and [e.role for e in rows][2:5] == ["menu_quick_save", "menu_quick_load", "menu_last_choice"]
    assert min(e.y for e in menu) >= 0 and max(e.y + e.rgba.shape[0] for e in menu) <= H, "the menu leaves the screen"


def test_the_config_is_an_item_a_widget_a_slider_two_with_its_squares_and_step() -> None:
    """Ruling LR-286 (c): every row the port takes (no display mode: its row has no setting and is left out), each
    choice's buttons and each slider's squares one item each with its setting, the rows below the cut moved up by it;
    the speakers' buttons each with its speaker and the global flag that lets it be switched."""
    src = _source()
    els = uimenu.config(src)
    sliders = [e for e in els if e.role == "config_slider"]
    assert len(sliders) == 4 and {e.arg1 for e in sliders} == {10 | round(34 * 3 / 8) << 8}
    assert {e.arg0 for e in sliders} == {uimenu.SETTINGS["window"], uimenu.SETTINGS["master"]}
    choices = [e for e in els if e.role == "config_choice"]
    assert len(choices) == 8, "the display mode's row is drawn"
    assert {(e.arg0, e.arg1) for e in choices} >= {(uimenu.SETTINGS["effects"], 1), (uimenu.SETTINGS["voice_stop"], 1)}
    shift = round(42 * 3 / 8)
    window = next(e for e in sliders if e.arg0 == uimenu.SETTINGS["window"])
    assert window.y == round((202 - 42) * 3 / 8) - uimenu.CONFIG_BAND, "a row below the cut not moved up by it"
    stop = next(e for e in choices if e.arg0 == uimenu.SETTINGS["voice_stop"])
    assert stop.y == round((462 - 42) * 3 / 8) - uimenu.CONFIG_BAND and shift > 0
    voices = [e for e in els if e.role == "config_voice"]
    assert len(voices) == 27 and els[0].role == "config_bg"
    assert {(e.arg0, e.arg1) for e in voices} == {(k, 240 + k) for k in range(9)}, "a speaker's flag"


def test_the_config_background_loses_the_cut_rows_through_a_blend() -> None:
    """Ruling LR-286 (c): the copy's background with the display mode's rows cut out: above the blend its own rows,
    below it the rows the cut's height further down, between them each row a mix of the two, from the upper's to the
    lower's."""
    src = _source()
    out = uimenu.config_background(src)
    bg = src.config_bg
    a, b, d = 153, 164, 42
    assert out.shape == bg.shape
    assert (out[:a] == bg[:a]).all() and (out[b : 960 - d] == bg[b + d :]).all(), "the rows around the blend"
    mid = (a + b) // 2
    lo = np.minimum(bg[mid], bg[mid + d]).astype(int)
    hi = np.maximum(bg[mid], bg[mid + d]).astype(int)
    assert ((out[mid].astype(int) >= lo) & (out[mid].astype(int) <= hi)).all(), "a blended row outside its two rows"


def test_sheets_hold_every_rectangle_once_and_the_layout_carries_the_items() -> None:
    src = _source()
    screens = [uimenu.title(src, {"title_continue": "C", "title_extra": "E"}, FONTS), uimenu.config(src)]
    sh = uimenu.sheets(screens, 3)
    assert len(sh.items) == sum(len(s) for s in screens)
    for raw in sh.items:
        it = gf.UiArt.unpack(raw)
        h = gf.AssetPicture.unpack(sh.pictures[it.asset - 3])
        assert it.sx + it.w <= h.full_w and it.sy + it.h <= h.full_h, "an item's rectangle leaves its picture"
    square_items = {
        (gf.UiArt.unpack(r).sx, gf.UiArt.unpack(r).sy, gf.UiArt.unpack(r).asset)
        for r in sh.items
        if gf.UiArt.unpack(r).role == uimenu.ROLES["config_slider"]
    }
    assert len(square_items) == 2, "the slider's identical squares are not held once"
    once = uimenu.sheets(screens[:1], 3).pictures
    twice = uimenu.sheets([[*screens[0], screens[0][0]]], 3).pictures  # the background named twice
    assert [len(b) for b in twice] == [len(b) for b in once], "an identical picture held twice in the sheets"
    layout = uiart.with_art(gf.UiLayout(count=0, art=0, gallery=0).pack(), sh.items)
    head = gf.UiLayout.FORMAT.size
    assert gf.UiLayout.unpack(layout).art == len(sh.items) and len(layout) == head + 24 * len(sh.items)
    with pytest.raises(uimenu.UiMenuError, match="art items"):
        uimenu.sheets([screens[1]] * (gf.UI_ART_MAX // len(screens[1]) + 1), 3)


def test_the_question_has_yes_and_no_on_the_menus_plate_centred_under_its_line() -> None:
    """Ruling LR-286 (a): Yes and No in the in-game menu's look (our labels on its rows' plate), as shown and under the
    cursor, side by side and centred on the screen, their top a line and its gap below the question's area."""
    src = _source()
    els = uimenu.confirm(src, {"confirm_yes": "Yes", "confirm_no": "No"}, FONTS)
    assert [(e.role, e.state) for e in els] == [
        ("confirm_yes", 0),
        ("confirm_yes", 1),
        ("confirm_no", 0),
        ("confirm_no", 1),
    ]
    yes, no = els[0], els[2]
    assert yes.rgba.shape == no.rgba.shape and yes.y == no.y, "the buttons are not one size on one row"
    assert yes.x + yes.rgba.shape[1] < no.x, "the buttons overlap"
    assert abs((yes.x + no.x + no.rgba.shape[1]) - W) <= 1, "the buttons are not centred"
    top = yes.y - uimenu.ASK_GAP - uimenu.ASK_LINE_H
    assert top >= 0 and abs(2 * top + (yes.y + yes.rgba.shape[0] - top) - H) <= 1, "the question is not centred"
    plate = uilabel.plate(list(uimenu.menu_rows(src)[0]))
    assert (yes.rgba != no.rgba).any() and yes.rgba.shape[1] == round(plate.shape[1] * uimenu.menu_scale(src))


def test_a_plate_strip_has_our_label_on_each_state_of_its_siblings_plate() -> None:
    """Ruling LR-286 (d): KoHD's options in the copy's option pictures' look: per state (as shown, under the cursor,
    pressed) the plate the siblings of the commonest size share, our label on it in their ink; a sibling of another
    size is left out."""
    sibs = [np.concatenate([_labelled(40, 200, k + s) for s in range(3)], axis=1) for k in range(6)]
    odd = np.concatenate([_labelled(30, 100, 0)] * 3, axis=1)
    out = uilabel.strip("Go on", [*sibs, odd], 3, FONTS)
    assert out.shape == (40, 600, 4), "the strip is not three states of the siblings' size"
    for s in range(3):
        st = out[:, 200 * s : 200 * (s + 1)]
        plate = uilabel.plate([b[:, 200 * s : 200 * (s + 1)] for b in sibs])
        assert (st != plate).any(axis=2).sum() > 30, f"state {s} has no label on its plate"


def test_the_package_draws_a_plate_picture_from_its_key() -> None:
    """Ruling LR-286 (d): a `choiceplate` key's picture is uilabel's strip of its label (the key's hex) over the EN
    copy's pictures of its sources' names."""
    from utsusemi.psp import package

    sibs = {f"src:a.arc/o{k}:{k:016x}": np.concatenate([_labelled(40, 200, k + s) for s in range(3)], axis=1)
            for k in range(6)}  # fmt: skip

    class _En:
        def picture_en(self, key: str) -> np.ndarray:
            return sibs[key]

    key = f"choiceplate:{b'Go on'.hex()}:" + ",".join(sibs)
    frames, interval = package.pixels(key, _En())  # type: ignore[arg-type]
    want = uilabel.strip("Go on", list(sibs.values()), package.CHOICE_STATES, FONTS)
    assert interval == 0 and len(frames) == 1 and (frames[0] == want).all(), "the plate picture is not the strip"


def test_the_save_screen_has_both_backgrounds_eight_tabs_eight_rows_and_the_panel_in_its_band() -> None:
    """The copy's save screen at 3/8 from its 64th row (mock-up 13): the save and load backgrounds, each page's tab
    as shown and as the page shown centred in its square, a page's eight rows, the panel; a row leaving the screen
    fails."""
    src = _source()
    got = uimenu.save(src)
    bgs = [e for e in got if e.role == "save_bg"]
    assert [(e.arg0, e.rgba.shape[:2], e.x, e.y) for e in bgs] == [(0, (272, 480), 0, 0), (1, (272, 480), 0, 0)]
    tabs = [e for e in got if e.role == "save_tab"]
    assert sorted((e.arg0, e.state) for e in tabs) == [(k, s) for k in range(8) for s in range(2)]
    assert {(e.arg0, e.x, e.y) for e in tabs} == {(k, round((868 + 43 * k) * 3 / 8), 30 - 24) for k in range(8)}
    assert all(e.rgba.shape[:2] == (12, 12) for e in tabs)
    rows = [e for e in got if e.role == "save_slot"]
    assert [(e.arg0, e.x, e.y, e.rgba.shape[:2]) for e in rows] == [
        (k, 18, round((144 + 80 * k) * 3 / 8) - 24, (24, 282)) for k in range(8)
    ]
    assert rows[-1].y + 24 <= 272
    panel = [e for e in got if e.role == "save_panel"]
    assert [(e.x, e.y, e.rgba.shape[:2]) for e in panel] == [(316, 29, (146, 146))]
    import dataclasses

    with pytest.raises(uimenu.UiMenuError, match="leaves the screen"):
        uimenu.save(dataclasses.replace(src, save_rows_at=(49, 300, 80)))
