# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The menus' art of a package (ui.md section 2; ruling LR-261): the copy's facts the game profile names
(`profiles/subahibi/interface`) and its pictures (`bgi.interface.menu_pictures`) handed to the back end's relay
(`psp.uimenu`) with our labels (`psp.uitext.LABELS`): the art pictures of the ui class after the pieces and the layout's
art items."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from ..bgi import interface
from ..bgi.profiles.subahibi import interface as pi
from ..ir.target import Face
from ..psp import uimenu, uitext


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


def build(game: Path, fonts: Mapping[Face, Path], first: int) -> uimenu.Sheets:
    """The menus' art pictures and items, the first picture the ui class's asset `first`."""
    src = source(game)
    labels = {
        "menu_quick_save": uitext.LABELS["quick_save"],
        "menu_quick_load": uitext.LABELS["quick_load"],
        "menu_last_choice": uitext.LABELS["last_choice"],
    }
    title = {"title_continue": uitext.LABELS["continue"], "title_extra": uitext.LABELS["extra"]}
    ask = {"confirm_yes": uitext.LABELS["yes"], "confirm_no": uitext.LABELS["no"]}
    screens = [
        uimenu.title(src, title, fonts),
        uimenu.menu(src, labels, fonts),
        uimenu.config(src),
        uimenu.confirm(src, ask, fonts),
        uimenu.save(src),
    ]
    return uimenu.sheets(screens, first)
