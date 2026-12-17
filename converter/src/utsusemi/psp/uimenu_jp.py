# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: ui.md section 2 (the menus' art), spec/formats.toml [ui.layout] and [ui.art], the owner's
# decisions of 2026-12-12 (ruling LR-261: the game's scale with the backgrounds centre-cropped, the START menu with
# quick save, quick load and the last choice added, the title's extra chapter; mock-ups 10, 11, 15-b) and of 2026-12-16
# (ruling LR-330: the menus as the JP HD copy draws them, English where its picture carries Japanese; the full set's,
# the EN-only mode keeping `uimenu`'s: ruling LR-336).
"""The full set's menus' art (ui.md section 2; rulings LR-261, LR-330, LR-336): the JP copy's title, in-game menu,
config and save screen relaid for the PSP's screen at the game's own scale, 3/8 of the copy's 1280 x 960 (its canvas
480 x 360), each full-screen background cut to a band of the screen's 272 rows, and what then no longer fits moved:

- a button of the copy's three states is shown in two: as the copy shows it, and under the cursor in the copy's pressed
  state (its hover adds a Japanese gloss beside the English word; `Source.cursor`);
- the title: its background's band from `Source.title_band` (its logo whole); its buttons in their column at the copy's
  x and step, the column lifted to end above the screen's bottom (at 3/8 it leaves it); our continue second, on the
  plate the buttons share (`uilabel`); the gallery's Extra after the extra chapter where the source holds it;
- the in-game menu: the copy's column at the scale that fits its rows and ours in the screen's height, ours (quick
  save, the last choice) on the plate its buttons share;
- the config: its background's band from `Source.config_band` (the display mode's row, the PSP has none of, above it:
  ruling LR-286 (c)), its Japanese labels replaced by ours (`uilabel.relabel`), its widgets at their places: each
  choice's buttons with our words, each slider's squares (as shown and on) at the copy's places' nearest even step, the
  speakers' buttons (each with the global flag that lets it be switched);
- the question before leaving (ruling LR-286 (a)): Yes and No, ours on the in-game menu's plate at its scale, side by
  side and centred on the screen under the question's line (the runtime's interface text);
- the save screen: its two backgrounds' band from `uimenu.SAVE_BAND`, the port's eight pages' tabs, a page's eight
  rows, the panel.

The elements are `uimenu`'s (`uimenu.Element`), packed as its are (`uimenu.sheets`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..ir.target import Face
from . import uilabel
from .uimenu import (
    ASK_BETWEEN,
    ASK_GAP,
    ASK_LINE_H,
    BOTTOM,
    MENU_ORDER,
    MENU_ROWS_MAX_H,
    S38,
    SAVE_BAND,
    SAVE_ROWS,
    SETTINGS,
    Element,
    H,
    UiMenuError,
    W,
    _band,
    _by,
    _states,
)

Bytes = npt.NDArray[np.uint8]
Box = tuple[int, int, int, int]
SAVE_PAGES = 8  # the port's pages (runtime.save.params.slots: the owner's 64 slots; the copy has twelve)
STATES = 3  # a button's states in the copy: as shown, under the cursor, pressed


@dataclass(frozen=True)
class Choice:
    """A config choice's button: its picture (two states side by side: as shown, chosen), its place (the copy's px) and
    our word for its value."""

    strip: Bytes
    x: int
    y: int
    text: str


@dataclass(frozen=True)
class Source:
    """The copy's menus' art (the front end's menu pictures, straight RGBA), its places (the copy's screen's px) and
    our words for its Japanese labels. A button is a strip of `STATES` states side by side; `shown` and `cursor` are the
    states the port shows."""

    title_bg: Bytes
    title_band: int  # the title's band: its first row at 3/8
    title_buttons: Mapping[str, Bytes]  # role: its strip
    title_siblings: Sequence[Bytes]  # every title button's strip: the plate ours are drawn on
    title_column: tuple[int, int, int]  # x, the first button's y, the step
    menu_buttons: Mapping[str, Bytes]  # role: its strip
    menu_siblings: Sequence[Bytes]  # every menu button's strip: the plate ours are drawn on
    menu_column: tuple[int, int, int]  # x, the first button's y, the step
    config_bg: Bytes
    config_band: int  # the config's band: the copy's row it starts at
    config_labels: Sequence[
        tuple[Box, str | None]
    ]  # the background's labels (box, the copy's px), ours in place (None: none)
    config_choices: Mapping[str, tuple[Choice, Choice]]  # setting: its values' buttons
    config_square: Bytes  # two states: off, on
    config_slider_xs: Sequence[int]  # the squares' x
    config_sliders: Mapping[str, tuple[int, int]]  # setting: its y, its squares
    config_speakers: Sequence[tuple[Bytes, int, int]]  # per speaker its button (states off, on, disabled) and place
    config_speaker_flag: int  # speaker k's button may be switched once global flag this + k is set
    save_bgs: Sequence[Bytes] = ()  # the save screen's backgrounds: saving, loading
    save_tabs: Sequence[Bytes] = ()  # per page its tab: two states side by side (as shown, the page shown)
    save_tabs_at: tuple[int, int, int, int] = (0, 0, 0, 0)  # x of the first, the step, y, the square each is cut to
    save_row: Bytes | None = None  # a slot's row
    save_rows_at: tuple[int, int, int] = (0, 0, 0)  # x, the first row's y, the step
    save_panel: Bytes | None = None  # the panel of the slot under the cursor
    save_panel_at: tuple[int, int] = (0, 0)
    shown: int = 0  # the copy's state shown as is
    cursor: int = 2  # the copy's state shown under the cursor
    extra: Mapping[str, Bytes] = field(default_factory=dict)  # the copy's other title buttons by role (the gallery's)
    title_gallery: Bytes | None = None  # the title's Extra button (the gallery's), a strip of `STATES`: after the
    # extra chapter (the JP copy's order, 01b1723b5f91e89c:395-405)


def _band_at(rgba: Bytes, y0: int) -> Bytes:
    """`uimenu._band` from row `y0`, a band leaving the picture's 360 rows at 3/8 refused."""
    if not 0 <= y0 <= 360 - H:
        raise UiMenuError(f"a band from row {y0} leaves the picture's 360 rows at 3/8")
    return _band(rgba, y0)


def _two(src: Source, strip: Bytes) -> list[Bytes]:
    """A button's two states the port shows: as shown, under the cursor."""
    st = _states(strip, STATES)
    return [st[src.shown], st[src.cursor]]


def _ours(src: Source, siblings: Sequence[Bytes], labels: Mapping[str, str], fonts: Mapping[Face, Path]) -> dict[
        str, list[Bytes]]:  # fmt: skip
    """Our `labels` (role: text) as buttons in the siblings' look: per shown state the plate they share, ours on it."""
    pairs = [_two(src, s) for s in siblings]
    ours: dict[str, list[Bytes]] = {r: [] for r in labels}
    for k in range(2):
        p = uilabel.plate([s[k] for s in pairs])
        look = uilabel.ink([s[k] for s in pairs], p, flush=True)
        for r, text in labels.items():
            ours[r].append(uilabel.button(text, p, look, fonts))
    return ours


TITLE_ORDER = ("title_new_game", "title_continue", "title_load", "title_extra", "title_config", "title_exit")


def title(src: Source, labels: Mapping[str, str], fonts: Mapping[Face, Path],
          order: Sequence[str] = TITLE_ORDER) -> list[Element]:  # fmt: skip
    """The title (see the module text): the background, then each button of `order` as shown and under the cursor; the
    copy's (`Source.title_buttons`, `Source.extra`) as it draws them, ours (`labels`: continue) on the plate of the
    copy's."""
    out = [Element("title_bg", 0, _band_at(src.title_bg, src.title_band), 0, 0)]
    ours = _ours(src, src.title_siblings, labels, fonts)
    copy = {**src.title_buttons, **src.extra}
    if src.title_gallery is not None and "title_gallery" not in order:  # the gallery's Extra after the extra chapter
        order = [*order[: list(order).index("title_extra") + 1], "title_gallery",
                 *order[list(order).index("title_extra") + 1 :]]  # fmt: skip
        copy["title_gallery"] = src.title_gallery
    states = {r: (ours[r] if r in ours else _two(src, copy[r])) for r in order}
    x0, _, step0 = src.title_column
    step = round(step0 * S38)
    h = round(states[order[0]][0].shape[0] * S38)
    y0 = H - BOTTOM - ((len(order) - 1) * step + h)
    x = round(x0 * S38)
    if y0 < 0:
        raise UiMenuError(f"the title's {len(order)} buttons {step} px apart do not fit the screen's height")
    for i, role in enumerate(order):
        for k in range(2):
            out.append(Element(role, k, _by(states[role][k], S38), x, y0 + step * i))
    return out


def menu_rows(src: Source) -> list[list[Bytes]]:
    """The in-game menu's buttons (its siblings), as shown and under the cursor, each cut to the band of rows any of
    them fills."""
    pairs = [_two(src, s) for s in src.menu_siblings]
    lit = np.nonzero(np.stack([p[..., 3] for pr in pairs for p in pr]).max(axis=(0, 2)) > 0)[0]
    top, bottom = int(lit[0]), int(lit[-1]) + 1
    return [[pr[k][top:bottom] for pr in pairs] for k in range(2)]


def _cut(src: Source, strip: Bytes) -> list[Bytes]:
    """A menu button's two shown states cut to its siblings' band of rows (`menu_rows`)."""
    pairs = [_two(src, s) for s in src.menu_siblings]
    lit = np.nonzero(np.stack([p[..., 3] for pr in pairs for p in pr]).max(axis=(0, 2)) > 0)[0]
    top, bottom = int(lit[0]), int(lit[-1]) + 1
    return [st[top:bottom] for st in _two(src, strip)]


def menu_scale(src: Source) -> Fraction:
    """The in-game menu's scale: 5/16, or less where its rows and ours do not fit the screen's height."""
    band = menu_rows(src)[0][0].shape[0]
    return min(Fraction(5, 16), Fraction(MENU_ROWS_MAX_H, len(MENU_ORDER) * (band + 4)))


def _menu_ours(src: Source, labels: Mapping[str, str], fonts: Mapping[Face, Path]) -> dict[str, list[Bytes]]:
    rows = menu_rows(src)
    plates = [uilabel.plate(rs_) for rs_ in rows]
    looks = [uilabel.ink(rs_, p, flush=True) for rs_, p in zip(rows, plates, strict=True)]
    return {r: [uilabel.button(t, plates[k], looks[k], fonts) for k in range(2)] for r, t in labels.items()}


def menu(src: Source, labels: Mapping[str, str], fonts: Mapping[Face, Path]) -> list[Element]:
    """The in-game menu (see the module text): the copy's buttons as shown and under the cursor, ours (`labels`: quick
    save, the last choice) on their plate."""
    ours = _menu_ours(src, labels, fonts)
    band = menu_rows(src)[0][0].shape[0]
    s = menu_scale(src)
    step = round((band + 4) * s)
    y = (H - step * len(MENU_ORDER)) // 2
    x = round(src.menu_column[0] * s)
    out = []
    for i, role in enumerate(MENU_ORDER):
        pics = ours[role] if role in ours else _cut(src, src.menu_buttons[role])
        for k in range(2):
            out.append(Element(role, k, _by(pics[k], s), x, y + step * i))
    return out


def confirm(src: Source, labels: Mapping[str, str], fonts: Mapping[Face, Path]) -> list[Element]:
    """The question's Yes and No (see the module text; `labels`: confirm_yes, confirm_no), each as shown and under the
    cursor."""
    s = menu_scale(src)
    pics = {r: [_by(p, s) for p in ps] for r, ps in _menu_ours(src, labels, fonts).items()}
    h, w = pics["confirm_yes"][0].shape[:2]
    x = (W - (2 * w + ASK_BETWEEN)) // 2
    y = (H - (ASK_LINE_H + ASK_GAP + h)) // 2 + ASK_LINE_H + ASK_GAP
    if x < 0:
        raise UiMenuError(f"Yes and No {w} px wide do not fit the screen side by side")
    return [Element(r, k, pics[r][k], x + i * (w + ASK_BETWEEN), y) for i, r in enumerate(pics) for k in range(2)]


def save(src: Source) -> list[Element]:
    """The save screen at the game's scale (the owner's decision of 2026-12-12: the copy's screen, mock-up 13), its
    band from the copy's 64th row on so its tabs and its last row both fit: the two backgrounds (`save_bg`, its argument
    0 saving, 1 loading), the port's pages' tabs as shown and as the page shown (`save_tab`, its argument the page),
    each row of a page (`save_slot`, its argument the row) and the panel (`save_panel`)."""
    if src.save_row is None or src.save_panel is None or len(src.save_bgs) != 2 or len(src.save_tabs) < SAVE_PAGES:
        raise UiMenuError("the save screen's art is not two backgrounds, the pages' tabs, a row and a panel")
    out = [Element("save_bg", 0, _band(bg, SAVE_BAND), 0, 0, mode) for mode, bg in enumerate(src.save_bgs)]
    tx, tstep, ty, square = src.save_tabs_at
    for page, strip in enumerate(src.save_tabs[:SAVE_PAGES]):
        for k, st in enumerate(_states(strip, 2)):
            h, w = st.shape[:2]
            if h > square or w > square:
                raise UiMenuError(f"a page tab {w} x {h} is larger than its square")
            icon = np.zeros((square, square, 4), np.uint8)
            icon[(square - h) // 2 : (square - h) // 2 + h, (square - w) // 2 : (square - w) // 2 + w] = st
            x, y = round((tx + tstep * page) * S38), round(ty * S38) - SAVE_BAND
            out.append(Element("save_tab", k, _by(icon, S38), x, y, page))
    rx, ry, rstep = src.save_rows_at
    row = _by(src.save_row, S38)
    for k in range(SAVE_ROWS):
        y = round((ry + rstep * k) * S38) - SAVE_BAND
        if y + row.shape[0] > H:
            raise UiMenuError(f"the save screen's row {k} leaves the screen")
        out.append(Element("save_slot", 0, row, round(rx * S38), y, k))
    px, py = src.save_panel_at
    out.append(Element("save_panel", 0, _by(src.save_panel, S38), round(px * S38), round(py * S38) - SAVE_BAND))
    return out


def config_background(src: Source, fonts: Mapping[Face, Path]) -> Bytes:
    """The copy's config background with its Japanese labels replaced by ours (`Source.config_labels`, each in its
    label's look: `uilabel.relabel`)."""
    bg = src.config_bg
    for box, text in src.config_labels:
        bg = uilabel.relabel(bg, box, text, fonts)
    return bg


def slider_step(xs: Sequence[int]) -> tuple[int, int]:
    """A slider's first square's x and the whole step between its squares at 3/8 (the runtime steps them evenly by
    whole pixels; the copy's places are uneven by a pixel): the step the copy's places' least squares slope rounded, the
    first x that puts the squares' mean on the copy's."""
    n = len(xs)
    if n < 2:
        raise UiMenuError("a slider of fewer than two squares")
    mean_k = Fraction(n - 1, 2)
    mean_x = Fraction(sum(xs), n) * S38
    num = sum((k - mean_k) * (x * S38 - mean_x) for k, x in enumerate(xs))
    step = round(num / sum((k - mean_k) ** 2 for k in range(n)))
    return round(mean_x - step * mean_k), step


def _relabel_strip(strip: Bytes, states: int, text: str, fonts: Mapping[Face, Path]) -> Bytes:
    """A button carrying Japanese only (a config choice's) with our `text` in its place, per state in its own ink: the
    whole picture its label's box, widened to the right where ours needs it."""
    out = []
    for st in _states(strip, states):
        h, w = st.shape[:2]
        need = uilabel.text_width(text, h, fonts) + 8
        wide = np.concatenate([st, np.repeat(st[:, -1:], max(0, need - w), axis=1)], axis=1) if need > w else st
        out.append(uilabel.relabel(np.ascontiguousarray(wide), (0, 0, w, h), text, fonts))
    width = max(o.shape[1] for o in out)
    return np.concatenate([np.pad(o, ((0, 0), (0, width - o.shape[1]), (0, 0))) for o in out], axis=1)


def config(src: Source, fonts: Mapping[Face, Path]) -> list[Element]:
    """The config at the game's scale (see the module text): the background's band with our labels, each choice's
    buttons with our words (as shown, chosen), each slider's squares (off, on; its squares and step in its argument),
    the speakers' buttons (off, on, disabled)."""
    band = round(src.config_band * S38)

    def place(x: int, y: int) -> tuple[int, int]:
        return round(x * S38), round(y * S38) - band

    out = [Element("config_bg", 0, _band_at(config_background(src, fonts), band), 0, 0)]
    for setting, buttons in src.config_choices.items():
        for value, b in enumerate(buttons):
            for k, st in enumerate(_states(_relabel_strip(b.strip, 2, b.text, fonts), 2)):
                out.append(Element("config_choice", k, _by(st, S38), *place(b.x, b.y), SETTINGS[setting], value))
    square = [_by(st, S38) for st in _states(src.config_square, 2)]
    for setting, (y, n) in src.config_sliders.items():  # a slider: its square off and on at the first's place
        x0, step = slider_step(src.config_slider_xs[:n])
        for k in range(2):
            out.append(Element("config_slider", k, square[k], x0, place(0, y)[1], SETTINGS[setting], n | step << 8))
    for i, (strip, x, y) in enumerate(src.config_speakers):
        for k, st in enumerate(_states(strip, 3)):
            flag = src.config_speaker_flag + i
            out.append(Element("config_voice", k, _by(st, S38), *place(x, y), i, flag))
    for e in out:
        if e.y < 0 or e.y + e.rgba.shape[0] > H:
            raise UiMenuError(f"the config's {e.role} at y {e.y} leaves the screen")
    return out
