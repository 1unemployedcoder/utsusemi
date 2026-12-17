# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The menus' art of a package (ui.md section 2; rulings LR-261, LR-330, LR-336): a copy's facts the game profile names
(`profiles/subahibi/interface`) and its pictures handed to the back end's relay with our words (`psp.uitext.LABELS`,
`CONFIG_LABELS`, `CONFIG_VALUES`): the art pictures of the ui class after the pieces and the layout's art items. The
conversion's mode picks the source: the full set (the JP, EN and KoHD copies) the JP copy's menus (`jp_source`,
`bgi.interface.jp_menu_pictures`, `psp.uimenu_jp`), the EN-only mode the EN copy's (`source`,
`bgi.interface.menu_pictures`, `psp.uimenu`): `build` with the JP copy's folder or without one.

`jp_source` is the relay's input another screen of the same art builds on (the gallery's: `uimenu_jp.Source.extra` holds
the JP copy's title buttons the port's title does not show, by role, e.g. `title_gallery`; `Source.title_gallery` puts
a button after the extra chapter).

The owner's offsets (ruling LR-356; `ir.menupos`, the profile's menu_offsets.json, written by the menu-review page) move
the buttons of each screen after the relay places them (`place`): the art items and the gallery's entries' places
(`gallery_art`) alike, so the cursor's button and the drawn one move together; offsets that move a button off the
screen or over another fail the conversion (`menupos.check`)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..bgi import interface, profile_schema
from ..bgi.profiles.subahibi import interface as pi
from ..ir import menupos
from ..ir import plan as pl
from ..ir.target import Face
from ..psp import pack as pk
from ..psp import uigallery, uilabel, uimenu, uimenu_jp, uitext

Bytes = npt.NDArray[np.uint8]


def source(game: Path) -> uimenu.Source:
    """The EN copy's menus' art as the back end takes it."""
    pics = interface.menu_pictures(game)
    return uimenu.Source(
        title_bg=pics[pi.TITLE_BACKGROUND],
        title_buttons={r: pics[s.name] for r, s in pi.TITLE_BUTTONS.items()},
        title_siblings=tuple(pics[h] for h in pi.TITLE_SIBLINGS),
        title_column=pi.TITLE_COLUMN,
        menu_strips=tuple(pics[h] for h in pi.MENU_STRIPS),
        menu_row=pi.MENU_ROW,
        menu_rows=pi.MENU_ROWS,
        config_bg=pics[pi.CONFIG_BACKGROUND],
        config_choices={
            row: (setting, y, (pics[a[0]], a[1]), (pics[b[0]], b[1]))
            for row, (setting, y, a, b) in pi.CONFIG_CHOICES.items()
        },
        config_square=pics[pi.CONFIG_SQUARE],
        config_sliders=pi.CONFIG_SLIDERS,
        config_step=pi.CONFIG_SQUARE_STEP,
        config_speakers=tuple(pics[h] for h in pi.CONFIG_SPEAKERS),
        config_speaker_row=pi.CONFIG_SPEAKER_ROW,
        config_cut=pi.CONFIG_CUT,
        config_speaker_flag=pi.SPEAKER_FLAG,
        save_bgs=tuple(pics[h] for h in pi.SAVE_BACKGROUNDS),
        save_tabs=tuple(pics[h] for h in pi.SAVE_TABS),
        save_tabs_at=pi.SAVE_TABS_AT,
        save_row=pics[pi.SAVE_ROW],
        save_rows_at=pi.SAVE_ROWS_AT,
        save_panel=pics[pi.SAVE_PANEL],
        save_panel_at=pi.SAVE_PANEL_AT,
    )


PORT_TITLE = ("title_new_game", "title_load", "title_extra", "title_config", "title_exit")  # the copy's the title shows


def _speaker(pics: Mapping[str, np.ndarray], k: int, fonts: Mapping[Face, Path]) -> np.ndarray:
    """The copy's speaker button k as the port's states (off, on, disabled); the last of the copy's (every other
    voice) with our upright label in each state, its disabled state its off one (the copy's has none: always on)."""
    st = uimenu._states(pics[pi.JP_CONFIG_SPEAKERS[k]], 3)
    if k == pi.JP_CONFIG_SPEAKER_BUTTONS[-1]:
        text = uitext.CONFIG_LABELS["others"]
        st = [uilabel.relabel(s, pi.JP_CONFIG_SPEAKER_LABEL, text, fonts, vertical=True) if s[..., 3].any() else s
              for s in st]  # fmt: skip
        st[0] = st[2]
    return np.concatenate([st[s] for s in pi.JP_CONFIG_SPEAKER_STATES], axis=1)


def _choice(pics: Mapping[str, np.ndarray], button: tuple[str, int, int]) -> uimenu_jp.Choice:
    """A config choice's button (name hash, x, y) with our word for its value."""
    h, x, y = button
    return uimenu_jp.Choice(pics[h], x, y, uitext.CONFIG_VALUES[pi.JP_CONFIG_VALUES[h]])


def jp_source(game: Path, fonts: Mapping[Face, Path]) -> uimenu_jp.Source:
    """The JP copy's (folder `game`) menus' art as the back end takes it (the full set's)."""
    pics = interface.jp_menu_pictures(game)
    tabs = []
    tx, tstep, ty, side = pi.JP_SAVE_TABS_AT
    sheets = [pics[h] for h in pi.JP_SAVE_TAB_SHEETS]
    for page in range(len(range(tx, sheets[0].shape[1] - side + 1, tstep))):
        x = tx + tstep * page
        tabs.append(np.concatenate([s[ty : ty + side, x : x + side] for s in sheets], axis=1))
    sx, sy, sstep = pi.JP_CONFIG_SPEAKER_AT
    return uimenu_jp.Source(
        title_bg=pics[pi.JP_TITLE_BACKGROUND],
        title_band=pi.JP_TITLE_BAND,
        title_buttons={r: pics[h] for r, h in pi.JP_TITLE_BUTTONS.items() if r in PORT_TITLE},
        title_siblings=tuple(pics[h] for h in pi.JP_TITLE_SIBLINGS),
        title_column=pi.JP_TITLE_COLUMN,
        menu_buttons={r: pics[h] for r, h in pi.JP_MENU_BUTTONS.items()},
        menu_siblings=tuple(pics[h] for h in pi.JP_MENU_SIBLINGS),
        menu_column=pi.JP_MENU_COLUMN,
        config_bg=pics[pi.JP_CONFIG_BACKGROUND],
        config_band=pi.JP_CONFIG_BAND_ROW,
        config_labels=tuple((box, uitext.CONFIG_LABELS[key]) for box, key in pi.JP_CONFIG_LABELS),
        config_choices={
            setting: (_choice(pics, a), _choice(pics, b)) for setting, (a, b) in pi.JP_CONFIG_CHOICES.items()
        },
        config_square=pics[pi.JP_CONFIG_SQUARE],
        config_slider_xs=pi.JP_CONFIG_SLIDER_XS,
        config_sliders=pi.JP_CONFIG_SLIDERS,
        config_speakers=tuple(
            (_speaker(pics, k, fonts), sx + sstep * i, sy) for i, k in enumerate(pi.JP_CONFIG_SPEAKER_BUTTONS)
        ),
        config_speaker_flag=pi.SPEAKER_FLAG,
        save_bgs=tuple(pics[h] for h in pi.JP_SAVE_BACKGROUNDS),
        save_tabs=tuple(tabs),
        save_tabs_at=pi.JP_SAVE_TABS_AT,
        save_row=pics[pi.JP_SAVE_ROW],
        save_rows_at=pi.JP_SAVE_ROWS_AT,
        save_panel=pics[pi.JP_SAVE_PANEL],
        save_panel_at=pi.JP_SAVE_PANEL_AT,
        shown=pi.JP_BUTTON_SHOWN,
        cursor=pi.JP_BUTTON_CURSOR,
        extra={r: pics[h] for r, h in pi.JP_TITLE_BUTTONS.items() if r not in PORT_TITLE},
    )


def music_rects() -> list[tuple[int, int, int, int]]:
    """Each music room button's rectangle in the copy's screen (see the profile's MUSIC_* and its program's cuts)."""
    first_x, second_x, in_first = pi.MUSIC_COLUMNS
    num, den = pi.MUSIC_UNIT
    out, at = [], 0
    for i, w in enumerate(pi.MUSIC_WEIGHTS):
        at = 0 if i == in_first else at
        y0, y1 = pi.MUSIC_TOP + at * num // den, pi.MUSIC_TOP + (at + w) * num // den
        out.append((first_x if i < in_first else second_x, y0, pi.MUSIC_WIDTH, y1 - y0))
        at += w
    return out


def gallery_names() -> list[str]:
    """The name hashes of the gallery's pictures in the JP copy's system archive (the profile's)."""
    return [pi.JP_TITLE_BUTTONS["title_gallery"], *pi.GALLERY_COLUMN.values(), pi.CG_BACKGROUND, pi.CG_LABEL,
            pi.CG_FRAME, *pi.CG_TAB_STRIPS, pi.REPLAY_BACKGROUND, pi.REPLAY_LABEL, pi.REPLAY_FRAME,
            *pi.REPLAY_TAB_STRIPS, pi.MUSIC_BACKGROUND, *pi.MUSIC_SHEETS]  # fmt: skip


def gallery_source(game_jp: Path) -> uigallery.Source:
    """The JP copy's gallery art as the back end takes it (ruling LR-330): its own Extra button and the buttons of the
    column it opens (English words; the port shows the states JP_BUTTON_SHOWN and JP_BUTTON_CURSOR as the title's)."""
    pics = interface.pictures(game_jp, gallery_names())

    def tabs(strips: tuple[str, ...]) -> uigallery.Tabs:
        x, step, y, side = pi.TAB_CUT
        return uigallery.Tabs((pics[strips[0]], pics[strips[1]]), x, step, y, side, pi.TAB_CUTS, pi.LABEL_X)

    return uigallery.Source(
        title_gallery=pics[pi.JP_TITLE_BUTTONS["title_gallery"]],
        title_extras={r: pics[h] for r, h in pi.GALLERY_COLUMN.items()},
        title_states=(pi.JP_BUTTON_SHOWN, pi.JP_BUTTON_CURSOR),
        cg_bg=pics[pi.CG_BACKGROUND],
        cg_label=pics[pi.CG_LABEL],
        cg_frame=pics[pi.CG_FRAME],
        cg_tabs=tabs(pi.CG_TAB_STRIPS),
        cg_grid=pi.CG_GRID,
        replay_bg=pics[pi.REPLAY_BACKGROUND],
        replay_label=pics[pi.REPLAY_LABEL],
        replay_frame=pics[pi.REPLAY_FRAME],
        replay_tabs=tabs(pi.REPLAY_TAB_STRIPS),
        replay_grid=pi.REPLAY_GRID,
        inset=pi.FRAME_INSET,
        music_bg=pics[pi.MUSIC_BACKGROUND],
        music_sheets=tuple(pics[h] for h in pi.MUSIC_SHEETS),
        music_rects=tuple(music_rects()),
    )


def source_name(game_jp: Path | None) -> str:
    """The conversion's menus' source (`menupos.SOURCES`): the full set's (the JP copy given), the EN-only mode's."""
    return "jp" if game_jp is not None else "en"


def buttons(name: str, elements: Sequence[uimenu.Element]) -> list[menupos.Button]:
    """Screen `name`'s buttons (`menupos.SCREENS`' roles) among its elements, as placed: each button's rectangle (a
    slider's squares all) and its states' opaque box."""
    out: dict[str, menupos.Button] = {}
    for e in elements:
        if e.role not in menupos.BY_NAME[name].roles:
            continue
        k = menupos.key(e.role, e.arg0, e.arg1)
        h, w = e.rgba.shape[:2]
        lit = np.nonzero(e.rgba[..., 3])
        box = None if not lit[0].size else (int(lit[1].min()), int(lit[0].min()), int(lit[1].max()) + 1,
                                              int(lit[0].max()) + 1)  # fmt: skip
        if e.role == "config_slider":  # its squares, `n` of them `step` px apart (formats.toml [ui.art] arg1)
            more = ((e.arg1 & 0xFF) - 1) * (e.arg1 >> 8)
            w += more
            box = None if box is None else (box[0], box[1], box[2] + more, box[3])
        was = out.get(k)
        if was is not None:
            if (was.x, was.y) != (e.x, e.y):
                raise menupos.MenuPosError(f"menu {name}: {k}'s states at two places")
            w, h = max(w, was.w), max(h, was.h)
            if was.box is not None:
                box = was.box if box is None else (min(box[0], was.box[0]), min(box[1], was.box[1]),
                                                   max(box[2], was.box[2]), max(box[3], was.box[3]))  # fmt: skip
        out[k] = menupos.Button(name, k, e.x, e.y, w, h, box)
    return list(out.values())


def slot_buttons(name: str, grid: uigallery.Grid) -> list[menupos.Button]:
    """A gallery page screen's entries (`gallery`, `replay`) as buttons: each slot's frame at its place."""
    role = f"{name}_slot"
    w, h = grid.size
    return [
        menupos.Button(name, menupos.key(role, k), x, y, w, h, (0, 0, w, h)) for k, (x, y) in enumerate(grid.places)
    ]


def moved_grid(name: str, grid: uigallery.Grid, offsets: menupos.Offsets) -> uigallery.Grid:
    """A gallery page screen's entries' places with the offsets (`gallery_art`)."""
    places = []
    for k, (x, y) in enumerate(grid.places):
        dx, dy = menupos.offset(offsets, menupos.key(f"{name}_slot", k))
        places.append((x + dx, y + dy))
    return uigallery.Grid(tuple(places), grid.size)


def place(
    screens: Sequence[tuple[str, Sequence[uimenu.Element]]],
    offsets: menupos.Offsets,
    slots: Sequence[menupos.Button] = (),
) -> list[list[uimenu.Element]]:
    """Each named screen's elements with the offsets added to its buttons' places (`menupos`) and its buttons the
    offsets leave out left out (ruling LR-360: each its column's last, so the others keep their places), after
    `menupos.check` of them on the screens' buttons (and the gallery's entries, `slots`); any problem fails."""
    placed = [b for name, es in screens for b in buttons(name, es)] + list(slots)
    bad = menupos.check(placed, offsets)
    for name, es in screens:  # a button left out: its column's last (the runtime offers what the art holds)
        order = list(dict.fromkeys(e.role for e in es if e.role in menupos.BY_NAME[name].roles))
        gone = [r for r in order if r in menupos.removed(offsets, name)]
        if gone and order[-len(gone) :] != gone:
            bad.append(f"menu {name}: {', '.join(gone)} not its column's last buttons")
    if bad:
        raise menupos.MenuPosError(f"the profile's {menupos.TABLE}: " + "; ".join(bad))
    out = []
    for name, es in screens:
        row = []
        for e in es:
            if e.role in menupos.removed(offsets, name):
                continue
            dx, dy = (
                menupos.offset(offsets, menupos.key(e.role, e.arg0, e.arg1)) if e.role in menupos.SCREEN_OF else (0, 0)
            )
            row.append(replace(e, x=e.x + dx, y=e.y + dy) if (dx, dy) != (0, 0) else e)
        out.append(row)
    return out


def own() -> None:
    """The profile's declared writers (profile_schema.TABLES, ruling LR-366): the offsets table is the menu-review
    page's alone, which this validation checks (align neither compares nor removes it)."""
    bad = profile_schema.owned(profile_schema.MENU_REVIEW, (menupos.TABLE,))
    if bad:
        raise menupos.MenuPosError(f"the profile's declared writers: {bad}")


def offsets(root: Path, ir_out: Path, game_jp: Path | None) -> dict[str, menupos.Offsets]:
    """The profile's offsets (folder `root`) by source, the conversion's source's recorded in `ir_out` for the
    menu-review page (`menupos.applied`); the table must be declared the menu-review page's (`own`)."""
    own()
    moves = menupos.read(root)
    source = source_name(game_jp)
    record = menupos.applied(source, moves.get(source, menupos.NONE))
    (ir_out / menupos.TABLE).write_text(menupos.dumps(record), encoding="ascii")
    return dict(moves)


def build(
    game: Path,
    fonts: Mapping[Face, Path],
    first: int,
    gallery: pl.Gallery | None = None,
    game_jp: Path | None = None,
    offsets: Mapping[str, menupos.Offsets] | None = None,
) -> uimenu.Sheets:
    """The menus' art pictures and items, the first picture the ui class's asset `first`: the full set's from the JP
    copy (its folder `game_jp`; rulings LR-330, LR-336), with `gallery` the title's Extra button, the column it opens
    and the gallery's screens too; the EN-only mode's (no JP copy) from the EN copy's folder `game`, without the
    gallery (the EN copy's own gallery: lane ENONLY's follow-up). The buttons moved by `offsets` (by source: the
    profile's menu_offsets.json, `menupos.read`), the source's of this mode (`source_name`; ruling LR-356)."""
    moves = (offsets or {}).get(source_name(game_jp), menupos.NONE)
    if game_jp is not None:
        return _jp(game_jp, fonts, first, gallery, moves)
    src = source(game)
    labels = {
        "menu_quick_save": uitext.LABELS["quick_save"],
        "menu_quick_load": uitext.LABELS["quick_load"],
        "menu_last_choice": uitext.LABELS["last_choice"],
    }
    title = {"title_continue": uitext.LABELS["continue"], "title_extra": uitext.LABELS["extra"]}
    ask = {"confirm_yes": uitext.LABELS["yes"], "confirm_no": uitext.LABELS["no"]}
    screens = [
        ("title", uimenu.title(src, title, fonts)),
        ("menu", uimenu.menu(src, labels, fonts)),
        ("config", uimenu.config(src)),
        ("confirm", uimenu.confirm(src, ask, fonts)),
        ("save", uimenu.save(src)),
    ]
    return uimenu.sheets(place(screens, moves), first)


def _jp(
    game_jp: Path,
    fonts: Mapping[Face, Path],
    first: int,
    gallery: pl.Gallery | None,
    moves: menupos.Offsets = menupos.NONE,
) -> uimenu.Sheets:
    """The full set's menus' art from the JP copy (see `build`)."""
    src = jp_source(game_jp, fonts)
    g = gallery_source(game_jp) if gallery is not None else None
    if g is not None:  # the gallery's Extra after the extra chapter (uimenu_jp.title)
        src = replace(src, title_gallery=g.title_gallery)
    labels = {"menu_quick_save": uitext.LABELS["quick_save"], "menu_last_choice": uitext.LABELS["last_choice"]}
    ask = {"confirm_yes": uitext.LABELS["yes"], "confirm_no": uitext.LABELS["no"]}
    column = uimenu_jp.title(src, {"title_continue": uitext.LABELS["continue"]}, fonts)
    screens: list[tuple[str, Sequence[uimenu.Element]]] = [
        ("title", column),
        ("menu", uimenu_jp.menu(src, labels, fonts)),
        ("config", uimenu_jp.config(src, fonts)),
        ("confirm", uimenu_jp.confirm(src, ask, fonts)),
        ("save", uimenu_jp.save(src)),
    ]
    slots: list[menupos.Button] = []
    if gallery is not None and g is not None:
        pages = 1 + max((e.page for e in gallery.entries), default=-1)
        replay_pages = 1 + max((r.page for r in gallery.replays), default=-1)
        screens.append(("title_extra", uigallery.title_elements(g, column)))
        screens += zip(("gallery", "replay", "music"), uigallery.screens(g, pages, replay_pages), strict=True)
        slots = slot_buttons("gallery", uigallery.cg_grid(g)) + slot_buttons("replay", uigallery.replay_grid(g))
    return uimenu.sheets(place(screens, moves, slots), first)


@dataclass(frozen=True)
class GalleryArt:
    """The gallery's thumbnail sheets (the ui class's pictures after the menus' art), the [ui.gallery] asset's maker
    (`psp.pack.build`'s `gallery`) and its index in the ui class (the asset after the sheets)."""

    pictures: tuple[bytes, ...]
    make: pk.GalleryMaker
    index: int


def gallery_art(
    game_jp: Path | None,
    thumb: Callable[[str], Bytes],
    g: pl.Gallery | None,
    first_sheet: int,
    offsets: menupos.Offsets = menupos.NONE,
) -> GalleryArt | None:
    """The thumbnails (each by its source key through `thumb`: the JP copy's) on per-page sheets from the ui class's
    asset `first_sheet` on, and the definition's maker, the entries at their slots' places moved by `offsets` (the full
    set's, `build`'s check of them); None without a gallery or the JP copy (`build`'s)."""
    if g is None or game_jp is None:
        return None
    src = gallery_source(game_jp)
    pages: dict[int, list[Bytes]] = {}
    for e in g.entries:
        pages.setdefault(e.page, []).append(thumb(e.thumb))
    replay_pages: dict[int, list[Bytes]] = {}
    for r in g.replays:
        replay_pages.setdefault(r.page, []).append(thumb(r.thumb))
    cg = uigallery.thumbs([pages[k] for k in sorted(pages)], src.cg_frame, src.inset)
    rp = uigallery.thumbs([replay_pages[k] for k in sorted(replay_pages)], src.replay_frame, src.inset)
    grids = (
        moved_grid("gallery", uigallery.cg_grid(src), offsets),
        moved_grid("replay", uigallery.replay_grid(src), offsets),
    )
    make = uigallery.definition(g, cg, rp, first_sheet, grids, uigallery.music_tracks(src))
    pictures = cg.pictures + rp.pictures
    return GalleryArt(pictures, make, first_sheet + len(pictures))
