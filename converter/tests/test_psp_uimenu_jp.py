# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic pictures only.
"""The full set's menus' art from the JP copy (rulings LR-330, LR-336; psp.uimenu_jp, psp.uilabel): a picture's label
is lifted out and ours drawn in its ink, ours flush left where the siblings' are, a label a shade off its plate still
measured; the title's column ends above the screen's bottom with ours in it, the copy's buttons under the cursor in
their pressed state, the gallery's Extra after the extra chapter; the in-game menu's twelve rows fit the screen; the
config's band, widgets and sliders' even steps; Yes and No; the save screen's eight of the copy's twelve pages; the
conversion's mode picks the JP copy's menus for the full set and the EN copy's for the EN-only mode."""

from __future__ import annotations

import numpy as np
import pytest

from utsusemi.psp import target as tg
from utsusemi.psp import uilabel, uimenu, uimenu_jp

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


def test_a_label_a_shade_off_its_plate_still_gives_its_ink() -> None:
    """Ruling LR-330: the JP copy's pressed buttons' labels stand a shade off their plate (well under CORE_FROM): their
    ink is still measured, its colour the labels'."""
    sibs = []
    for k in range(6):
        p = _labelled(30, 240, k)
        p[..., :3] = np.where(p[..., :3] == 20, 110, p[..., :3])  # the labels 100 levels off the plate, not 180
        sibs.append(p)
    look = uilabel.ink(sibs, uilabel.plate(sibs))
    assert look.colour[:3] == (110, 110, 110), "the shaded labels' colour"


def test_our_label_starts_where_flush_left_siblings_labels_start() -> None:
    """Ruling LR-330: the JP copy's buttons hold their words flush left: ours starts at their common left edge, not at
    their mean centre; only where the caller asks (the EN copy's pipeline keeps its centred labels: ruling LR-336)."""
    sibs = []
    for k in range(6):
        p = _labelled(30, 240, 0)
        p[..., :3] = np.where(p[..., :3] == 20, 200, p[..., :3])  # no label of the sample's own
        for j in range(4 + 3 * k):  # words of six lengths from x 12 to 16, each letter at its own place
            x = 12 + 2 * (k % 3) + 7 * j
            p[10:20, x : x + 2, :3] = 20
        sibs.append(p)
    plate = uilabel.plate(sibs)
    assert uilabel.ink(sibs, plate).left is None, "the EN copy's labels are centred as ever (ruling LR-336)"
    look = uilabel.ink(sibs, plate, flush=True)
    assert look.left == 14.0, "the siblings' common left edge"
    b = uilabel.button("Go", plate, look, FONTS)
    cols = np.nonzero((b != plate).any(axis=2).any(axis=0))[0]
    assert abs(int(cols[0]) - 14) <= 2, "our label does not start at the siblings' left edge"


def _buttons(h: int, w: int, k: int) -> np.ndarray:
    """A button of three states (as shown, under the cursor, pressed): its own label on each state's plate; the hover
    with a gloss of its own beside the label (the JP copy's), the pressed without it."""
    states = []
    for s in range(3):
        st = _labelled(h, w, k)
        st[..., 1] = 200 - 40 * s  # each state its own plate
        if s == 1:
            st[2 : h // 4, w - 30 : w - 4, :3] = 255  # the hover's gloss
        states.append(st)
    return np.concatenate(states, axis=1)


def _speaker(k: int) -> np.ndarray:
    return np.concatenate([_rgba(132, 100, 3 * k + s) for s in range(3)], axis=1)


def _source() -> uimenu_jp.Source:
    sibs = [_buttons(60, 425, k) for k in range(10)]
    menu = [_buttons(76, 382, k) for k in range(11)]
    two = np.concatenate([_rgba(25, 100, 4), _rgba(25, 100, 5)], axis=1)
    sheet = [_rgba(960, 1280, 20 + s) for s in range(2)]
    return uimenu_jp.Source(
        title_bg=_rgba(960, 1280, 9),
        title_band=12,
        title_buttons=dict(
            zip(("title_new_game", "title_load", "title_extra", "title_config", "title_exit"), sibs, strict=False)
        ),
        title_siblings=sibs,
        title_column=(73, 422, 81),
        menu_buttons=dict(
            zip(
                (
                    "menu_save",
                    "menu_load",
                    "menu_quick_load",
                    "menu_backlog",
                    "menu_auto",
                    "menu_skip",
                    "menu_config",
                    "menu_hide",
                    "menu_title",
                    "menu_exit",
                ),
                menu,
                strict=False,
            )
        ),
        menu_siblings=menu,
        menu_column=(0, 47, 79),
        config_bg=_rgba(960, 1280, 7),
        config_band=197,
        config_labels=(((118, 200, 179, 30), "Window"), ((902, 203, 73, 26), None)),
        config_choices={
            "effects": (uimenu_jp.Choice(two, 600, 411, "Off"), uimenu_jp.Choice(two, 488, 410, "On")),
            "voice_stop": (uimenu_jp.Choice(two, 486, 445, "Continue"), uimenu_jp.Choice(two, 602, 446, "Stop")),
        },
        config_square=np.concatenate([_rgba(27, 27, 1), _rgba(27, 27, 2)], axis=1),
        config_slider_xs=(576, 607, 638, 670, 701, 732, 764, 795, 826, 857),
        config_sliders={"window": (202, 10), "text_speed": (237, 5), "master": (482, 10)},
        config_speakers=tuple((_speaker(k), 62 + 105 * k, 700) for k in range(9)),
        config_speaker_flag=240,
        save_bgs=(_rgba(960, 1280, 11), _rgba(960, 1280, 12)),
        save_tabs=[np.concatenate([s[80:112, 738 + 43 * k : 770 + 43 * k] for s in sheet], axis=1) for k in range(12)],
        save_tabs_at=(738, 43, 80, 32),
        save_row=_rgba(64, 755, 13),
        save_rows_at=(49, 144, 80),
        save_panel=_rgba(390, 390, 14),
        save_panel_at=(841, 142),
    )


def test_the_title_and_the_menu_fit_the_screen_with_ours_among_the_copys() -> None:
    """Ruling LR-330: the JP copy's buttons, as shown and under the cursor in its pressed state (its hover carries a
    Japanese gloss), our continue second on their plate; the column lifted to end above the screen's bottom; the
    background's band from the title's own row; the menu's twelve rows in the screen."""
    src = _source()
    title = uimenu_jp.title(src, {"title_continue": "Continue"}, FONTS)
    roles = [e.role for e in title if e.state == 0]
    assert roles == ["title_bg", *uimenu_jp.TITLE_ORDER], "the title's buttons not in the port's order"
    last = max(e.y + e.rgba.shape[0] for e in title if e.role != "title_bg")
    assert last == H - uimenu.BOTTOM, "the title's column does not end above the screen's bottom"
    assert {e.x for e in title if e.role != "title_bg"} == {round(73 * 3 / 8)}, "the column not at the copy's x"
    states = uimenu._states(src.title_buttons["title_load"], 3)
    load = {e.state: e.rgba for e in title if e.role == "title_load"}
    assert (load[0] == uimenu._by(states[0], uimenu.S38)).all(), "the button as shown is not the copy's"
    assert (load[1] == uimenu._by(states[2], uimenu.S38)).all(), "under the cursor is not the copy's pressed state"
    bg = next(e for e in title if e.role == "title_bg")
    assert (bg.rgba == uimenu._scaled(src.title_bg, W, 360)[12 : 12 + H]).all(), "the title's band not from its row"
    menu = uimenu_jp.menu(src, {"menu_quick_save": "Quick Save", "menu_last_choice": "Back to the Last Choice"}, FONTS)
    rows = [e for e in menu if e.state == 0]
    assert len(rows) == 12 and [e.role for e in rows][2:5] == ["menu_quick_save", "menu_quick_load", "menu_last_choice"]
    assert min(e.y for e in menu) >= 0 and max(e.y + e.rgba.shape[0] for e in menu) <= H, "the menu leaves the screen"
    save_cursor = next(e for e in menu if e.role == "menu_save" and e.state == 1)
    pressed = uimenu_jp._cut(src, src.menu_buttons["menu_save"])[1]
    assert (save_cursor.rgba == uimenu._by(pressed, uimenu_jp.menu_scale(src))).all(), "the menu's cursor state"


def test_the_galleries_extra_button_comes_after_the_extra_chapter() -> None:
    """The gallery's seam (lane GALLERY): a `title_gallery` strip in the source puts its button after the extra chapter,
    the column still ending above the screen's bottom."""
    import dataclasses

    src = dataclasses.replace(_source(), title_gallery=_buttons(60, 425, 3))
    title = uimenu_jp.title(src, {"title_continue": "Continue"}, FONTS)
    roles = [e.role for e in title if e.state == 0]
    assert "title_gallery" in roles, "the gallery's button is not on the title"
    assert roles.index("title_gallery") == roles.index("title_extra") + 1
    assert max(e.y + e.rgba.shape[0] for e in title if e.role != "title_bg") == H - uimenu.BOTTOM


def test_the_config_is_an_item_a_widget_a_slider_two_with_its_squares_and_step() -> None:
    """Rulings LR-286 (c), LR-330: the band from the copy's row under the display mode's; each choice's buttons and each
    slider's squares one item each with its setting, a slider's first square and step the least squares line through
    the copy's uneven places; the speakers' buttons each with its speaker and the global flag that lets it be
    switched."""
    src = _source()
    els = uimenu_jp.config(src, FONTS)
    band = round(197 * 3 / 8)
    sliders = [e for e in els if e.role == "config_slider"]
    assert len(sliders) == 6 and {e.arg0 for e in sliders} == {uimenu.SETTINGS[k] for k in ("window", "text_speed",
                                                                                            "master")}  # fmt: skip
    window = next(e for e in sliders if e.arg0 == uimenu.SETTINGS["window"])
    x0, step = uimenu_jp.slider_step(src.config_slider_xs)
    assert window.arg1 == 10 | 12 << 8 and window.x == x0 and window.y == round(202 * 3 / 8) - band
    off = [abs(x0 + step * k - x * 3 / 8) for k, x in enumerate(src.config_slider_xs)]
    assert max(off) < 2 and abs(sum(x0 + step * k - x * 3 / 8 for k, x in enumerate(src.config_slider_xs))) < 5, (
        "the squares not on the copy's places to within two pixels, their mean on theirs"
    )
    speed = next(e for e in sliders if e.arg0 == uimenu.SETTINGS["text_speed"])
    assert speed.arg1 & 0xFF == 5
    choices = [e for e in els if e.role == "config_choice"]
    assert len(choices) == 8 and {(e.arg0, e.arg1) for e in choices} >= {(uimenu.SETTINGS["effects"], 1)}
    stop = next(e for e in choices if e.arg0 == uimenu.SETTINGS["voice_stop"] and e.arg1 == 1 and e.state == 0)
    assert (stop.x, stop.y) == (round(602 * 3 / 8), round(446 * 3 / 8) - band)
    voices = [e for e in els if e.role == "config_voice"]
    assert len(voices) == 27 and els[0].role == "config_bg"
    assert {(e.arg0, e.arg1) for e in voices} == {(k, 240 + k) for k in range(9)}, "a speaker's flag"
    assert all(e.y >= 0 and e.y + e.rgba.shape[0] <= H for e in els), "a widget leaves the screen"


def test_a_label_is_lifted_out_and_ours_drawn_in_its_ink() -> None:
    """Ruling LR-330: a picture's label (its letters off the colours around them) replaced: lifted out to the mean of
    the pixels around it no letter covers (none of its strokes left), ours drawn there in the label's colour."""
    y, x = np.mgrid[0:80, 0:300]
    bg = np.stack([100 + x // 4, 120 + y // 2, 90 + (x + y) // 8, x * 0 + 255], -1).astype(np.uint8)  # a soft picture
    pic = bg.copy()
    pic[30:50, 40:140:6, :3] = 10  # the label's strokes: dark bars over the picture
    pic[30:50, 41:140:6, :3] = 10
    plain, letters = uilabel.unlabelled(pic, (40, 30, 100, 20))
    assert letters[30:50, 40:140].sum() >= 2 * 17 * 20, "the label's letters not found"
    assert np.abs(plain[30:50, 40:140, :3].astype(int) - bg[30:50, 40:140, :3]).max() < 16, "a stroke left in place"
    assert (plain[:10] == pic[:10]).all() and (plain[:, 200:] == pic[:, 200:]).all(), "the picture changed far off"
    ours = uilabel.relabel(pic, (40, 30, 100, 20), "Skip", FONTS)
    dark = (ours[25:55, 38:140, :3].max(axis=2) < 40).sum()
    assert dark > 20, "our label is not in the label's ink"
    assert (uilabel.relabel(pic, (40, 30, 100, 20), None, FONTS) == plain).all()
    side = uilabel.relabel(np.ascontiguousarray(pic[:, :80]), (6, 4, 24, 70), "Others", FONTS, vertical=True)
    assert side.shape == (80, 80, 4)


def test_the_question_has_yes_and_no_on_the_menus_plate_centred_under_its_line() -> None:
    """Ruling LR-286 (a): Yes and No in the in-game menu's look (our labels on its rows' plate), as shown and under the
    cursor, side by side and centred on the screen, their top a line and its gap below the question's area."""
    src = _source()
    els = uimenu_jp.confirm(src, {"confirm_yes": "Yes", "confirm_no": "No"}, FONTS)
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
    plate = uilabel.plate(list(uimenu_jp.menu_rows(src)[0]))
    assert (yes.rgba != no.rgba).any() and yes.rgba.shape[1] == round(plate.shape[1] * uimenu_jp.menu_scale(src))


def test_the_save_screen_has_both_backgrounds_eight_tabs_eight_rows_and_the_panel_in_its_band() -> None:
    """The JP copy's save screen at 3/8 from its 64th row (ruling LR-330): the save and load backgrounds, the port's
    eight pages' tabs (of the copy's twelve) as shown and as the page shown in their squares, a page's eight rows, the
    panel; a row leaving the screen fails."""
    src = _source()
    got = uimenu_jp.save(src)
    bgs = [e for e in got if e.role == "save_bg"]
    assert [(e.arg0, e.rgba.shape[:2], e.x, e.y) for e in bgs] == [(0, (272, 480), 0, 0), (1, (272, 480), 0, 0)]
    tabs = [e for e in got if e.role == "save_tab"]
    assert sorted((e.arg0, e.state) for e in tabs) == [(k, s) for k in range(8) for s in range(2)]
    assert {(e.arg0, e.x, e.y) for e in tabs} == {(k, round((738 + 43 * k) * 3 / 8), 30 - 24) for k in range(8)}
    assert all(e.rgba.shape[:2] == (12, 12) for e in tabs)
    rows = [e for e in got if e.role == "save_slot"]
    assert [(e.arg0, e.x, e.y, e.rgba.shape[:2]) for e in rows] == [
        (k, 18, round((144 + 80 * k) * 3 / 8) - 24, (24, 283)) for k in range(8)
    ]
    assert rows[-1].y + 24 <= 272
    panel = [e for e in got if e.role == "save_panel"]
    assert [(e.x, e.y, e.rgba.shape[:2]) for e in panel] == [(315, 29, (146, 146))]
    import dataclasses

    with pytest.raises(uimenu.UiMenuError, match="leaves the screen"):
        uimenu_jp.save(dataclasses.replace(src, save_rows_at=(49, 300, 80)))


def test_the_conversions_mode_picks_the_menus_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling LR-336: with the JP copy (the full set) the menus are the JP copy's (`menuart._jp`: `jp_source`,
    `uimenu_jp`); without it (the EN-only mode) the EN copy's (`menuart.source`, `uimenu`: its pipeline, which
    test_psp_uimenu covers, as before)."""
    from pathlib import Path

    from utsusemi.cli import menuart

    seen: list[str] = []

    class TookEnError(Exception):
        pass

    def en_source(game: Path) -> uimenu.Source:
        seen.append(f"en:{game}")
        raise TookEnError

    def jp(game_jp: Path, fonts: object, first: int, gallery: object, moves: object = None) -> uimenu.Sheets:
        seen.append(f"jp:{game_jp}:{first}")
        return uimenu.Sheets((b"jp",), ())

    monkeypatch.setattr(menuart, "source", en_source)
    monkeypatch.setattr(menuart, "_jp", jp)
    with pytest.raises(TookEnError):
        menuart.build(Path("en"), FONTS, 3)
    assert seen == ["en:en"], "the EN-only mode did not take the EN copy's menus"
    got = menuart.build(Path("en"), FONTS, 3, game_jp=Path("jp"))
    assert seen == ["en:en", "jp:jp:3"] and got.pictures == (b"jp",), "the full set did not take the JP copy's menus"


# A synthetic three-state strip as the profile's measured fact has the copy's buttons (interface.py JP_BUTTON_*): as
# shown, the hover (the pressed highlight and a Japanese gloss beside the word: CJK letters, here GLOSS's pixels) and
# the pressed one (the highlight with the word alone).
GLOSS = (250, 10, 250)


def _three_states(h: int = 40, w: int = 60) -> np.ndarray:
    st = [np.full((h, w, 4), (200, 200, 200, 255), np.uint8) for _ in range(3)]
    for s in st[1:]:
        s[..., :3] = 235  # the highlight
    for s in st:
        s[h // 3 : 2 * h // 3, 4:20, :3] = 30  # the English word
    st[1][h // 3 : 2 * h // 3, w - 24 : w - 6, :3] = GLOSS  # the hover's gloss
    return np.concatenate(st, axis=1)


def _glossed(state: np.ndarray) -> bool:
    return bool((state[..., :3] == np.array(GLOSS, np.uint8)).all(axis=-1).any())


def test_the_conversions_cursor_state_is_the_copys_pressed_one_without_the_gloss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling LR-330, the profile's measured fact: of a JP button's three states the hover carries a Japanese gloss
    beside the English word and the pressed one the word alone. The state the real conversion takes for the cursor
    (the profile's JP_BUTTON_CURSOR, passed by menuart.jp_source for the title and the menus and by
    menuart.gallery_source for the gallery's buttons) must be the pressed one: cut from such a strip, it holds no
    gloss, and the state shown is the plain one (seeded: the hover's state, 1, is red)."""
    from pathlib import Path

    from utsusemi.bgi import interface
    from utsusemi.cli import menuart

    strip = _three_states()

    class Every(dict[str, np.ndarray]):
        def __missing__(self, key: str) -> np.ndarray:
            return strip

    monkeypatch.setattr(interface, "pictures", lambda game, names: Every())
    gallery = menuart.gallery_source(Path("jp"))
    shown, cursor = gallery.title_states
    states = uimenu._states(gallery.title_gallery, 3)
    assert not _glossed(states[cursor]), "the gallery's buttons under the cursor show the hover's Japanese gloss"
    assert (states[shown][..., :3] == 200).any() and not _glossed(states[shown]), "the gallery's buttons as shown"

    taken: dict[str, object] = {}
    monkeypatch.setattr(interface, "jp_menu_pictures", lambda game: Every())
    monkeypatch.setattr(menuart, "_speaker", lambda pics, k, fonts: strip)
    monkeypatch.setattr(menuart, "_choice", lambda pics, button: None)
    monkeypatch.setattr(uimenu_jp, "Source", lambda **kw: taken.update(kw) or kw)
    menuart.jp_source(Path("jp"), FONTS)
    buttons = taken["title_buttons"]
    assert isinstance(buttons, dict) and isinstance(taken["cursor"], int)
    title = uimenu._states(next(iter(buttons.values())), 3)
    assert not _glossed(title[taken["cursor"]]), "the title's and the menus' buttons under the cursor show the gloss"
