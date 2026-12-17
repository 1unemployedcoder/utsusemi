# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: ui.md section 2 (the menus' art), spec/formats.toml [ui.layout] and [ui.art], the owner's
# decisions of 2026-12-12 (ruling LR-261: the game's scale with the backgrounds centre-cropped, the START menu with
# quick save, quick load and the last choice added, the title's extra chapter with our English label; mock-ups 10, 11,
# 15-b).
"""The menus' art (ui.md section 2; ruling LR-261): the copy's title, in-game menu and config relaid for the PSP's
screen at the game's own scale, 3/8 of the copy's 1280 x 960 (its canvas 480 x 360), each full-screen background cut
to the centred band of the screen's 272 rows, and what then no longer fits moved:

- the title: its background; its buttons (as shown, under the cursor) in their column at the copy's x, the column
  lifted to end above the screen's bottom (at 3/8 the copy's column leaves it), the extra chapter's button third (the
  JP copy's order; `uilabel`: our label on the plate its siblings share);
- the in-game menu: the column of the copy's buttons, at the scale that fits its rows and ours in the screen's height
  (its rows cut to the band their art fills), ours (quick save, quick load, the last choice) after load, on the
  plate of the copy's rows;
- the config: its background cut at rows `CONFIG_BAND` (its header and bottom buttons off the screen), its widgets at
  their places: each choice of two's buttons, each slider's squares (as shown and on), the speakers' buttons (each with
  the global flag that lets it be switched); the copy's display mode, which the PSP has none of, left out (ruling
  LR-286 (c)): the rows of its band cut from the background, the rows above and below the cut blended over the quiet
  rows between its labels, the rows below moved up by the cut;
- the question before leaving (ruling LR-286 (a)): Yes and No, ours on the in-game menu's rows' plate at its scale,
  side by side and centred on the screen under the question's line (the runtime's interface text).

`elements` gives each element (role, state, picture, place, arguments); `sheets` packs them into the ui class's pictures
(identical pictures once) and gives the [ui.art] items naming rectangles of those pictures."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import params
from ..gen import vram as gv
from ..ir import placement as pl
from ..ir.target import Face
from . import resample as rs
from . import uiart, uilabel

Bytes = npt.NDArray[np.uint8]
W, H = gv.SCREEN
S38 = Fraction(3, 8)  # the game's own scale: its canvas of the copy's screen
BAND = pl.BAND  # the centred band's first row of a 1280 x 960 picture at 3/8 (the choices' crop too)
CONFIG_BAND = 50  # the config's band: its rows from the copy's 133 on (the header off, its widgets from 168 on)
BOTTOM = 6  # the title's column ends this far above the screen's bottom, px
SAVE_BAND = 24  # the save screen's band: its rows from the copy's 64 on, its tabs (at 80) in and its last row (to 768)
SAVE_ROWS = 8  # the slots of a page (a34e400c5c19a32d:288)
SAVE_PAGES = 8  # the pages (:220)
MENU_ROWS_MAX_H = H - 16  # the in-game menu's column fits this height, px
ASK_GAP = params.RUNTIME_UI_PARAMS_ART_ASK_GAP  # the question's line ends this far above Yes and No, px
ASK_LINE_H = params.RUNTIME_TEXT_PARAMS_WINDOW_CHOICE_TEXT_H  # the question's line: the choice window's text area
ASK_BETWEEN = 16  # between Yes and No, px
SHEET_W = 480  # a sheet's width, px
GAP = 1  # between two rectangles of a sheet, px


ROLES = {k[len("UI_ART_ROLES_") :].lower(): v for k, v in vars(gf).items() if k.startswith("UI_ART_ROLES_")}
SETTINGS = {k[len("UI_ART_SETTINGS_") :].lower(): v for k, v in vars(gf).items() if k.startswith("UI_ART_SETTINGS_")}


class UiMenuError(ConverterError):
    """A menu whose art does not fit the screen or the format."""


@dataclass(frozen=True)
class Source:
    """The copy's menus' art (the front end's menu pictures): straight RGBA pictures and the copy's places (its
    screen's px)."""

    title_bg: Bytes
    title_buttons: Mapping[str, Bytes]  # role: its strip of three states
    title_siblings: Sequence[Bytes]  # every title button's strip (three states each)
    title_column: tuple[int, int, int]  # x, the first button's y, the step
    menu_strips: Sequence[Bytes]  # as shown, under the cursor (the copy's whole screen each)
    menu_row: tuple[int, int, int, int]  # x, the first row's y, a row's width and height
    menu_rows: Mapping[str, int]  # role: its row of the strips
    config_bg: Bytes
    config_choices: Mapping[str, tuple[str | None, int, tuple[Bytes, int], tuple[Bytes, int]]]
    config_square: Bytes  # two states: off, on
    config_sliders: Mapping[str, tuple[str | None, int, int, int]]
    config_step: int
    config_speakers: Sequence[Bytes]  # three states each: off, on, disabled
    config_speaker_row: tuple[int, int, int]
    config_cut: tuple[int, int, int]  # the blend's first row, the row after it, the rows cut (the copy's px)
    config_speaker_flag: int  # speaker k's button may be switched once global flag this + k is set
    save_bgs: Sequence[Bytes] = ()  # the save screen's backgrounds: saving, loading
    save_tabs: Sequence[Bytes] = ()  # its page tabs, two states each: as shown, the page shown
    save_tabs_at: tuple[int, int, int, int] = (0, 0, 0, 0)  # x of the first, the step, y, the square each is centred in
    save_row: Bytes | None = None  # a slot's row
    save_rows_at: tuple[int, int, int] = (0, 0, 0)  # x, the first row's y, the step
    save_panel: Bytes | None = None  # the panel of the slot under the cursor
    save_panel_at: tuple[int, int] = (0, 0)
    title_gallery: Bytes | None = (
        None  # the title's Extra button (the gallery's; ui.md section 2 Gallery), a strip of three
    )


@dataclass(frozen=True)
class Element:
    """An element of a screen: its role and state ([ui.art]), its picture (premultiplied RGBA), its place on the screen
    and its role's arguments."""

    role: str
    state: int
    rgba: Bytes
    x: int
    y: int
    arg0: int = 0
    arg1: int = 0


def _states(strip: Bytes, n: int) -> list[Bytes]:
    w = strip.shape[1] // n
    if w * n != strip.shape[1]:
        raise UiMenuError(f"a strip {strip.shape[1]} wide is not {n} states")
    return [np.ascontiguousarray(strip[:, k * w : (k + 1) * w]) for k in range(n)]


def _scaled(rgba: Bytes, w: int, h: int) -> Bytes:
    rows, cols = rgba.shape[:2]
    out = rs.resample(
        rs.premultiplied(rgba), rs.Axis(h, Fraction(0), Fraction(rows, h)), rs.Axis(w, Fraction(0), Fraction(cols, w))
    )
    return rs.quantised(out)


def _by(rgba: Bytes, s: Fraction) -> Bytes:
    rows, cols = rgba.shape[:2]
    return _scaled(rgba, max(1, round(cols * s)), max(1, round(rows * s)))


def _band(rgba: Bytes, y0: int) -> Bytes:
    """A full-screen picture at 3/8, its rows [y0, y0 + the screen's height)."""
    return np.ascontiguousarray(_scaled(rgba, W, 360)[y0 : y0 + H])


def title(src: Source, labels: Mapping[str, str], fonts: Mapping[Face, Path]) -> list[Element]:
    """The title (see the module text): the background, then each button as shown and under the cursor; ours
    (`labels`: continue, the extra chapter) on the plate of the copy's."""
    out = [Element("title_bg", 0, _band(src.title_bg, BAND), 0, 0)]
    siblings = [_states(s, 3) for s in src.title_siblings]
    ours: dict[str, list[Bytes]] = {r: [] for r in labels}
    for k in range(2):
        p = uilabel.plate([s[k] for s in siblings])
        look = uilabel.ink([s[k] for s in siblings], p)
        for r, text in labels.items():
            ours[r].append(uilabel.button(text, p, look, fonts))
    order = ["title_new_game", "title_continue", "title_load", "title_extra", "title_config", "title_exit"]
    buttons = dict(src.title_buttons)
    if src.title_gallery is not None:  # the copy's Extra button after the extra chapter (the JP copy's order)
        order.insert(4, "title_gallery")
        buttons["title_gallery"] = src.title_gallery
    states = {r: _states(buttons[r], 3)[:2] for r in order if r not in ours} | ours
    step = round(src.title_column[2] * S38)
    h = round(states["title_new_game"][0].shape[0] * S38)
    y0 = H - BOTTOM - ((len(order) - 1) * step + h)
    x = round(src.title_column[0] * S38)
    for i, role in enumerate(order):
        for k in range(2):
            out.append(Element(role, k, _by(states[role][k], S38), x, y0 + step * i))
    return out


MENU_ORDER = ("menu_save", "menu_load", "menu_quick_save", "menu_quick_load", "menu_last_choice", "menu_backlog",
              "menu_auto", "menu_skip", "menu_config", "menu_hide", "menu_title", "menu_exit")  # fmt: skip


def menu_rows(src: Source) -> list[list[Bytes]]:
    """The in-game menu's ten rows of the copy, as shown and under the cursor, each cut to the band its art fills."""
    x0, y0, rw, rh = src.menu_row
    rows = [[np.ascontiguousarray(s[y0 + rh * k : y0 + rh * (k + 1), x0 : x0 + rw]) for k in range(10)]
            for s in src.menu_strips[:2]]  # fmt: skip
    lit = np.nonzero(np.stack([r[..., 3] for r in rows[0]]).max(axis=(0, 2)) > 0)[0]
    top, bottom = int(lit[0]), int(lit[-1]) + 1  # the band of a row its art fills
    return [[r[top:bottom] for r in rs_] for rs_ in rows]


def menu_scale(src: Source) -> Fraction:
    """The in-game menu's scale: 5/16, or less where its rows and ours do not fit the screen's height."""
    band = menu_rows(src)[0][0].shape[0]
    return min(Fraction(5, 16), Fraction(MENU_ROWS_MAX_H, len(MENU_ORDER) * (band + 4)))


def menu(src: Source, labels: Mapping[str, str], fonts: Mapping[Face, Path]) -> list[Element]:
    """The in-game menu (see the module text): its rows as shown and under the cursor, ours after load."""
    x0 = src.menu_row[0]
    rows = menu_rows(src)
    ours = ["menu_quick_save", "menu_quick_load", "menu_last_choice"]
    order = MENU_ORDER
    band = rows[0][0].shape[0]
    s = menu_scale(src)
    plates = [uilabel.plate(rs_) for rs_ in rows]
    looks = [uilabel.ink(rs_, p) for rs_, p in zip(rows, plates, strict=True)]
    step = round((band + 4) * s)
    y = (H - step * len(order)) // 2
    out = []
    for i, role in enumerate(order):
        for k in range(2):
            pic = (
                uilabel.button(labels[role], plates[k], looks[k], fonts)
                if role in ours
                else rows[k][src.menu_rows[role]]
            )
            out.append(Element(role, k, _by(pic, s), round(x0 * s), y + step * i))
    return out


def confirm(src: Source, labels: Mapping[str, str], fonts: Mapping[Face, Path]) -> list[Element]:
    """The question's Yes and No (see the module text; `labels`: confirm_yes, confirm_no), each as shown and under the
    cursor."""
    rows = menu_rows(src)
    s = menu_scale(src)
    plates = [uilabel.plate(rs_) for rs_ in rows]
    looks = [uilabel.ink(rs_, p) for rs_, p in zip(rows, plates, strict=True)]
    pics = {r: [_by(uilabel.button(labels[r], plates[k], looks[k], fonts), s) for k in range(2)]
            for r in ("confirm_yes", "confirm_no")}  # fmt: skip
    h, w = pics["confirm_yes"][0].shape[:2]
    x = (W - (2 * w + ASK_BETWEEN)) // 2
    y = (H - (ASK_LINE_H + ASK_GAP + h)) // 2 + ASK_LINE_H + ASK_GAP
    if x < 0:
        raise UiMenuError(f"Yes and No {w} px wide do not fit the screen side by side")
    return [Element(r, k, pics[r][k], x + i * (w + ASK_BETWEEN), y) for i, r in enumerate(pics) for k in range(2)]


def save(src: Source) -> list[Element]:
    """The save screen at the game's scale (the owner's decision of 2026-12-12: the copy's screen, mock-up 13), its
    band from the copy's 64th row on so its tabs and its last row both fit: the two backgrounds (`save_bg`, its argument
    0 saving, 1 loading), each page's tab as shown and as the page shown (`save_tab`, its argument the page), each row
    of a page (`save_slot`, its argument the row) and the panel (`save_panel`)."""
    if src.save_row is None or src.save_panel is None or len(src.save_bgs) != 2 or len(src.save_tabs) != SAVE_PAGES:
        raise UiMenuError("the save screen's art is not the copy's two backgrounds, eight tabs, a row and a panel")
    out = [Element("save_bg", 0, _band(bg, SAVE_BAND), 0, 0, mode) for mode, bg in enumerate(src.save_bgs)]
    tx, tstep, ty, square = src.save_tabs_at
    for page, strip in enumerate(src.save_tabs):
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


def config_background(src: Source) -> Bytes:
    """The copy's config background with the display mode's rows cut out (see the module text): rows above the blend
    its own, rows from the blend's end on those the cut's height further down (the last row repeated below), each row
    of the blend from the upper row's to the lower row's in equal steps."""
    a, b, d = src.config_cut
    bg = src.config_bg
    h = bg.shape[0]
    out = np.concatenate([bg[:a], bg[a:b], bg[b + d :], np.repeat(bg[-1:], d, axis=0)])
    for r in range(a, b):
        w = Fraction(2 * (r - a) + 1, 2 * (b - a))
        mix = bg[r].astype(np.int64) * w.denominator + (bg[r + d].astype(np.int64) - bg[r]) * w.numerator
        out[r] = ((2 * mix + w.denominator) // (2 * w.denominator)).astype(np.uint8)
    if out.shape[0] != h:
        raise UiMenuError("the config's cut leaves the background another height")
    return out


def config(src: Source) -> list[Element]:
    """The config at the game's scale (see the module text): the background's band, each choice's buttons (as shown,
    chosen), each slider's squares (off, on), the speakers' buttons (off, on, disabled); a row with no setting (the
    display mode) left out, the rows below the cut moved up."""
    settings = SETTINGS
    _, cut_end, d = src.config_cut

    def place(x: int, y: int) -> tuple[int, int]:
        y = y - d if y >= cut_end else y
        return round(x * S38), round(y * S38) - CONFIG_BAND

    out = [Element("config_bg", 0, _band(config_background(src), CONFIG_BAND), 0, 0)]
    for setting, y, *buttons in src.config_choices.values():
        if setting is None:
            continue
        for value, (strip, x) in enumerate(buttons):
            for k, st in enumerate(_states(strip, 2)):
                out.append(Element("config_choice", k, _by(st, S38), *place(x, y), settings[setting], value))
    square = [_by(st, S38) for st in _states(src.config_square, 2)]
    step = round(src.config_step * S38)
    for setting, x, y, n in src.config_sliders.values():  # a slider: its square off and on at the first's place
        if setting is None:
            continue
        for k in range(2):
            out.append(Element("config_slider", k, square[k], *place(x, y), settings[setting], n | step << 8))
    sx, sy, sstep = src.config_speaker_row
    for i, strip in enumerate(src.config_speakers):
        for k, st in enumerate(_states(strip, 3)):
            flag = src.config_speaker_flag + i
            out.append(Element("config_voice", k, _by(st, S38), *place(sx + sstep * i, sy), i, flag))
    return out


@dataclass(frozen=True)
class Sheets:
    """The ui class's pictures of the menus' art (each an [asset.picture], 8888 at native scale) and the [ui.art] items
    (`first`: the ui class's id of the first picture)."""

    pictures: tuple[bytes, ...]
    items: tuple[bytes, ...]


def sheets(screens: Sequence[Sequence[Element]], first: int) -> Sheets:
    """Each screen's elements packed into pictures of its own (a screen loads only its own: shelves of rows, a
    full-screen picture alone, an identical picture once) and the items in the elements' order; more items than
    [ui.art] max fail."""
    pictures: list[bytes] = []
    items: list[bytes] = []
    for elements in screens:
        got = _sheets(elements, first + len(pictures))
        pictures += got.pictures
        items += got.items
    if len(items) > gf.UI_ART_MAX:
        raise UiMenuError(f"{len(items)} art items, the format holds {gf.UI_ART_MAX}")
    return Sheets(tuple(pictures), tuple(items))


def _sheets(elements: Sequence[Element], first: int) -> Sheets:
    if len(elements) > gf.UI_ART_MAX:
        raise UiMenuError(f"{len(elements)} art items, the format holds {gf.UI_ART_MAX}")
    placed: dict[bytes, tuple[int, int, int]] = {}  # picture bytes: sheet, x, y
    shelves: list[list[tuple[int, int, Bytes]]] = []  # per sheet its rectangles (x, y, picture)
    cursor: list[tuple[int, int, int]] = []  # per sheet: the shelf's x, its y, its height
    for e in elements:
        key = e.rgba.tobytes() + repr(e.rgba.shape).encode()
        if key in placed:
            continue
        h, w = e.rgba.shape[:2]
        if w >= W and h >= H // 2:  # a full-screen picture: a sheet of its own
            shelves.append([(0, 0, e.rgba)])
            cursor.append((SHEET_W, H, 0))
            placed[key] = (len(shelves) - 1, 0, 0)
            continue
        for s, (cx, cy, ch) in enumerate(cursor):
            if shelves[s] and shelves[s][0][2].shape[1] >= W:
                continue
            if cx + w <= SHEET_W:
                shelves[s].append((cx, cy, e.rgba))
                cursor[s] = (cx + w + GAP, cy, max(ch, h))
                placed[key] = (s, cx, cy)
                break
            if cy + ch + GAP + h <= 2 * H:
                ny = cy + ch + GAP
                shelves[s].append((0, ny, e.rgba))
                cursor[s] = (w + GAP, ny, h)
                placed[key] = (s, 0, ny)
                break
        else:
            shelves.append([(0, 0, e.rgba)])
            cursor.append((w + GAP, 0, h))
            placed[key] = (len(shelves) - 1, 0, 0)
    pictures = []
    for rects in shelves:
        sw = max(x + r.shape[1] for x, _, r in rects)
        sh = max(y + r.shape[0] for _, y, r in rects)
        sheet = np.zeros((sh, sw, 4), np.uint8)
        for x, y, r in rects:
            sheet[y : y + r.shape[0], x : x + r.shape[1]] = r
        pictures.append(uiart.encode(uiart.Relaid("sheet", sheet, 0, 0)))
    roles = ROLES
    items = []
    for e in elements:
        s, x, y = placed[e.rgba.tobytes() + repr(e.rgba.shape).encode()]
        h, w = e.rgba.shape[:2]
        items.append(
            gf.UiArt(
                role=roles[e.role], state=e.state, asset=first + s, x=e.x, y=e.y, sx=x, sy=y, w=w, h=h,
                arg0=e.arg0, arg1=e.arg1,
            ).pack()
        )  # fmt: skip
    return Sheets(tuple(pictures), tuple(items))
