# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The card's EBOOT: the runtime's program dressed as the game for the PSP's XMB (`psp.xmb`) from the copy the package
is made from - the JP HD copy's title screen in the HD mode, the EN Steam copy's in the Steam mode - with the game
profile's title-screen facts. `make-psp` writes it onto the card's folder, and so does tools/package.py with the
frame-counter build."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..bgi import interface
from ..bgi.profiles.subahibi import interface as pi
from ..psp import uimenu, xmb


@dataclass(frozen=True)
class Facts:
    """A copy's title screen: its background picture (the hash of its name), the logo's box in it, its band's row."""

    name: str
    background: str
    logo: xmb.Box
    band: int


JP = Facts("jp", pi.JP_TITLE_BACKGROUND, pi.JP_TITLE_LOGO, pi.JP_TITLE_BAND)
EN = Facts("en", pi.TITLE_BACKGROUND, pi.TITLE_LOGO, uimenu.BAND)


def program(eboot: Path, game: Path, facts: Facts) -> bytes:
    """The EBOOT `eboot` with the game's title and the title pictures of the copy in the folder `game`."""
    try:
        picture = interface.pictures(game, [facts.background])[facts.background]
    except interface.InterfaceError as exc:
        raise xmb.XmbError(f"the copy has no title picture to make the game's icon on the PSP from: {exc}") from exc
    return xmb.dressed(eboot.read_bytes(), pi.GAME_TITLE, picture, facts.logo, facts.band)
