# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The copies' own interface art (ui.md section 2): the pictures the game profile names (`profiles/subahibi/interface`)
found by the hashes of their names and decoded: the EN copy's pieces, each cut to the rectangle the original shows, with
the band of rows that stretches when the port relays it (`utsusemi.psp.uiart`), and its menus' pictures (the EN-only
mode's: ruling LR-336); the JP copy's menus' pictures (the full set's: rulings LR-330, LR-336). Only this front end
knows the copies: the back end gets straight RGBA and rows."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..common import ConverterError, name_hash
from . import picture
from .arc import Archive, sniff
from .layers import unwrap
from .profiles.subahibi.interface import PIECES, SYSTEM_ARCHIVE
from .profiles.subahibi.interface import Piece as ProfilePiece

Bytes = npt.NDArray[np.uint8]


class InterfaceError(ConverterError):
    """A piece the profile names that the copy does not hold as the profile describes it."""


@dataclass(frozen=True)
class Piece:
    """One interface picture as the original shows it: straight RGBA (rows, columns, 4), the band of rows [start, end)
    that stretches, and the colours of the text the original draws over it (colour, shadow; straight 0xAABBGGRR)."""

    rgba: Bytes
    stretch: tuple[int, int]
    text: tuple[int, int]


def cut(rgba: Bytes, p: ProfilePiece) -> Piece:
    """The profile's rectangle of a decoded picture, checked against its size and its band."""
    x, y, w, h = p.rect
    rows, cols = rgba.shape[:2]
    if x < 0 or y < 0 or x + w > cols or y + h > rows:
        raise InterfaceError(f"piece {p.name}: rectangle {p.rect} outside its {cols}x{rows} picture")
    s0, s1 = p.stretch
    if not 0 <= s0 < s1 <= h:
        raise InterfaceError(f"piece {p.name}: stretch band {p.stretch} outside its {h} rows")
    return Piece(np.ascontiguousarray(rgba[y : y + h, x : x + w]), p.stretch, p.text)


def pieces(game: Path, profile: Mapping[str, ProfilePiece] = PIECES, archive: str = SYSTEM_ARCHIVE) -> dict[str, Piece]:
    """Every piece of `profile` from the EN copy's folder `game`, by role: the entries of the archive whose name hashes
    to `archive`."""
    archives = [p for p in sorted(Path(game).iterdir()) if name_hash(p.name) == archive]
    if len(archives) != 1 or sniff(archives[0]) not in ("ARC20", "PackFile"):
        raise InterfaceError(f"the copy holds {len(archives)} archives of the system pictures' name hash")
    want = {p.name: role for role, p in profile.items()}
    found: dict[str, Piece] = {}
    with Archive(archives[0]) as a:
        for e in a.entries:
            role = want.get(name_hash(e.name))
            if role is None or role in found:  # the first entry of a name wins (archives.py)
                continue
            data, _, _ = unwrap(a.read(e))
            found[role] = cut(picture.decode(data).rgba, profile[role])
    missing = sorted(profile[r].name for r in profile if r not in found)
    if missing:
        raise InterfaceError(f"the system archive lacks the pieces {', '.join(missing)}")
    return found


def menu_names() -> list[str]:
    """Every picture of the menus' art the profile names (`profiles/subahibi/interface`), by its name's hash."""
    from .profiles.subahibi import interface as pi

    names = {pi.TITLE_BACKGROUND, pi.CONFIG_BACKGROUND, pi.CONFIG_SQUARE, *pi.TITLE_SIBLINGS, *pi.MENU_STRIPS}
    names |= {s.name for s in pi.TITLE_BUTTONS.values()} | set(pi.CONFIG_SPEAKERS)
    names |= {b[0] for _, _, *buttons in pi.CONFIG_CHOICES.values() for b in buttons}
    names |= {*pi.SAVE_BACKGROUNDS, *pi.SAVE_TABS, pi.SAVE_ROW, pi.SAVE_PANEL}
    return sorted(names)


def menu_pictures(game: Path, archive: str = SYSTEM_ARCHIVE) -> dict[str, Bytes]:
    """The menus' pictures (`menu_names`) from the EN copy's system archive, straight RGBA by name hash; a picture the
    archive lacks fails."""
    return _pictures(game, set(menu_names()), archive)


def jp_menu_names() -> list[str]:
    """Every picture of the JP copy's menus' art the profile names (its `JP_` facts), by its name's hash."""
    from .profiles.subahibi import interface as pi

    names = {pi.JP_TITLE_BACKGROUND, *pi.JP_TITLE_SIBLINGS, *pi.JP_TITLE_BUTTONS.values(), *pi.JP_MENU_SIBLINGS}
    names |= {pi.JP_CONFIG_BACKGROUND, pi.JP_CONFIG_SQUARE, *pi.JP_CONFIG_SPEAKERS}
    names |= {b[0] for buttons in pi.JP_CONFIG_CHOICES.values() for b in buttons}
    names |= {*pi.JP_SAVE_BACKGROUNDS, *pi.JP_SAVE_TAB_SHEETS, pi.JP_SAVE_ROW, pi.JP_SAVE_PANEL}
    return sorted(names)


def jp_menu_pictures(game: Path, archive: str = SYSTEM_ARCHIVE) -> dict[str, Bytes]:
    """The JP copy's menus' pictures (`jp_menu_names`) from its system archive (folder `game`), straight RGBA by name
    hash; a picture the archive lacks fails."""
    return _pictures(game, set(jp_menu_names()), archive)


def gallery_names() -> list[str]:
    """The name hashes of the gallery's pictures in the JP copy's system archive (the profile's)."""
    from .profiles.subahibi import interface as pi

    return [pi.JP_TITLE_BUTTONS["title_gallery"], *pi.GALLERY_COLUMN.values(), pi.CG_BACKGROUND, pi.CG_LABEL,
            pi.CG_FRAME, *pi.CG_TAB_STRIPS, pi.REPLAY_BACKGROUND, pi.REPLAY_LABEL, pi.REPLAY_FRAME,
            *pi.REPLAY_TAB_STRIPS, pi.MUSIC_BACKGROUND, *pi.MUSIC_SHEETS]  # fmt: skip


def drawn_names() -> dict[str, frozenset[str]]:
    """The copies ("jp", "en") whose pictures of the system archive the HD mode's interface draws, by name hash: its
    menus and gallery the JP copy's (rulings LR-330, LR-336), its window pieces the EN copy's."""
    jp = {*jp_menu_names(), *gallery_names()}
    en = {p.name for p in PIECES.values()}
    return {n: frozenset({"jp"} if n not in en else {"en"} if n not in jp else {"jp", "en"}) for n in jp | en}


def pictures(game: Path, names: list[str], archive: str = SYSTEM_ARCHIVE) -> dict[str, Bytes]:
    """The pictures of name hashes `names` from a copy's system archive (either copy's: the gallery's are the JP
    copy's, ruling LR-330), straight RGBA by name hash; a picture the archive lacks fails."""
    return _pictures(game, set(names), archive)


def _pictures(game: Path, want: set[str], archive: str) -> dict[str, Bytes]:
    archives = [p for p in sorted(Path(game).iterdir()) if name_hash(p.name) == archive]
    if len(archives) != 1 or sniff(archives[0]) not in ("ARC20", "PackFile"):
        raise InterfaceError(f"the copy holds {len(archives)} archives of the system pictures' name hash")
    found: dict[str, Bytes] = {}
    with Archive(archives[0]) as a:
        for e in a.entries:
            h = name_hash(e.name)
            if h in want and h not in found:  # the first entry of a name wins (archives.py)
                data, _, _ = unwrap(a.read(e))
                found[h] = picture.decode(data).rgba
    missing = sorted(want - set(found))
    if missing:
        raise InterfaceError(f"the system archive lacks the pictures {', '.join(missing)}")
    return found
