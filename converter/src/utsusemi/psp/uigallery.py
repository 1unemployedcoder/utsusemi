# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: ui.md section 2 (Gallery; the menus' art), spec/formats.toml [ui.art] and [ui.gallery], the
# owner's decisions of 2026-12-12 (ruling LR-261: the game's scale with the backgrounds centre-cropped) and 2026-12-13
# (the title's gallery now); the copy's places as the game profile gives them.
"""The gallery's art and definition (ui.md section 2 Gallery): the JP copy's screens as its own programs draw them
(ruling LR-330), relaid for the PSP at the game's scale, 3/8, English labels where its pictures have text.

- The title's Extra button (`title_gallery`, after the extra chapter in the title's column) and the column it opens
  (`title_cg`, `title_replay`, `title_music`, `title_back`) at the column's places (`uimenu_jp.title`'s): the copy's
  own buttons (English words) in the states the title shows (`Source.title_states`).
- The CG pages: the background with its tab bar's label blitted on it where the copy blits it for the page count,
  cut to the band that starts at the tabs' row less `TOP` px; the page tabs cut from the copy's two tab pictures (as
  shown, the page shown) and right-aligned as the copy draws a count of tabs it does not know beforehand
  (8ba14d69f5ae208f:395-401 and 86d9900af0b5c98f:201 of the JP census); the grid's rows closed up by `CG_CLOSE` px
  each so its fourth row ends on the screen (the copy's rows are 3/8 of 176 px apart: the grid would end below it); each
  entry's frame and thumbnail composited at the copy's scale (the frame 4 px up and left of the thumbnail:
  8ba14d69f5ae208f:331, :446-447) and relaid as one picture per state, the locked entry its frame alone
  (`gallery_frame`, its x and y 0 from the entry's place).
- The scene replay's pages: the same at `REPLAY_BAND` (its tabs' row and its last row both fit as they are).
- The music room: its background cut so its buttons (`Source.music_rects`) are centred on the screen's rows, and its
  buttons' pictures, as shown and under the cursor (`music_list`), each track's rectangle in them.
- The thumbnails: per page a sheet, each entry's two states side by side, 1 px apart, three entries a row.
- The [ui.gallery] asset: its header, the entries (page, slot, contents, sheet rectangle, place), the replays (their
  unit and global flag), the contents (each its viewer picture's id and its seen bits), the tracks, the bits."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import params
from ..gen import vram as gv
from ..ir import plan as pl
from . import uiart, uimenu

Bytes = npt.NDArray[np.uint8]
W, H = gv.SCREEN
S38 = Fraction(3, 8)
TOP = 2  # the CG pages' tabs this far below the screen's top, px
CG_CLOSE = 7  # each row of the CG grid this much closer to the one above than the copy's at 3/8, px
REPLAY_BAND = 24  # the scene replay's band, px of the canvas at 3/8 (its tabs and its last row both fit)
SHEET_ACROSS = 3  # thumbnails a row of a sheet


class UiGalleryError(ConverterError):
    """A gallery whose art does not fit the screen or the format, or whose thumbnail is not a strip of three."""


@dataclass(frozen=True)
class Tabs:
    """A page screen's tabs as the copy cuts and draws them: its two pictures (as shown, the page shown) holding `cuts`
    tabs of `side` px at (x + step k, y), the label blitted at `label_x - step pages` on row y (86d9900af0b5c98f:201),
    the tabs drawn right-aligned on the last cut's place (8ba14d69f5ae208f:395-401)."""

    pictures: tuple[Bytes, Bytes]
    x: int
    step: int
    y: int
    side: int
    cuts: int
    label_x: int


@dataclass(frozen=True)
class Source:
    """The JP copy's gallery art (straight RGBA) and places (its screen's px), from the front end; the title's buttons
    are the copy's own strips of three states (English words)."""

    title_gallery: Bytes
    title_extras: Mapping[str, Bytes]  # role: its strip
    title_states: tuple[int, int]  # the states of the strips the port shows: as shown, under the cursor
    cg_bg: Bytes
    cg_label: Bytes
    cg_frame: Bytes
    cg_tabs: Tabs
    cg_grid: tuple[int, int, int, int, int]  # x, y of the first thumbnail, the column and row steps, columns
    replay_bg: Bytes
    replay_label: Bytes
    replay_frame: Bytes
    replay_tabs: Tabs
    replay_grid: tuple[int, int, int, int, int]
    inset: int  # the thumbnail's place inside its frame
    music_bg: Bytes
    music_sheets: Sequence[Bytes]  # the buttons' pictures: as shown, under the cursor (pressed not used)
    music_rects: Sequence[tuple[int, int, int, int]]  # each track's button: x, y, w, h in the copy's screen


def _states(strip: Bytes, n: int) -> list[Bytes]:
    w = strip.shape[1] // n
    if w * n != strip.shape[1]:
        raise UiGalleryError(f"a strip {strip.shape[1]} wide is not {n} states")
    return [np.ascontiguousarray(strip[:, k * w : (k + 1) * w]) for k in range(n)]


def _over(base: Bytes, top: Bytes, x: int, y: int) -> Bytes:
    """`top` blended over `base` (straight RGBA, source over) with its top-left at (x, y), clipped to `base`."""
    out = base.astype(np.float64)
    h, w = top.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, base.shape[1]), min(y + h, base.shape[0])
    if x1 <= x0 or y1 <= y0:
        return base.copy()
    t = top[y0 - y : y1 - y, x0 - x : x1 - x].astype(np.float64)
    b = out[y0:y1, x0:x1]
    ta, ba = t[..., 3:] / 255.0, b[..., 3:] / 255.0
    oa = ta + ba * (1 - ta)
    rgb = np.where(oa > 0, (t[..., :3] * ta + b[..., :3] * ba * (1 - ta)) / np.maximum(oa, 1e-9), 0)
    out[y0:y1, x0:x1, :3] = rgb
    out[y0:y1, x0:x1, 3:] = oa * 255
    return out.round().clip(0, 255).astype(np.uint8)


def tab_states(tabs: Tabs, pages: int) -> list[tuple[Bytes, Bytes]]:
    """Per page its tab's two states (as shown, the page shown), cut from the copy's pictures; more pages than the
    copy cuts fail."""
    if not 0 < pages <= tabs.cuts:
        raise UiGalleryError(f"{pages} pages: the copy's tab pictures hold {tabs.cuts}")
    out = []
    for k in range(pages):
        x = tabs.x + tabs.step * k
        a, b = (np.ascontiguousarray(p[tabs.y : tabs.y + tabs.side, x : x + tabs.side]) for p in tabs.pictures)
        out.append((a, b))
    return out


@dataclass(frozen=True)
class Grid:
    """Where a mode's entries go: per slot the frame's top-left on the screen, the frame's size on the screen."""

    places: tuple[tuple[int, int], ...]
    size: tuple[int, int]


def _grid(
    src_grid: tuple[int, int, int, int, int], slots: int, frame: Bytes, inset: int, band: int, close: int
) -> Grid:
    x0, y0, dx, dy, cols = src_grid
    fh, fw = frame.shape[:2]
    places = []
    for k in range(slots):
        col, row = k % cols, k // cols
        x = round((x0 + dx * col - inset) * S38)
        y = round((y0 + dy * row - inset) * S38) - band - close * row
        places.append((x, y))
    size = (round(fw * S38), round(fh * S38))
    for x, y in places:
        if x < 0 or y < 0 or x + size[0] > W or y + size[1] > H:
            raise UiGalleryError(f"a gallery entry at ({x}, {y}) of {size[0]} x {size[1]} leaves the screen")
    return Grid(tuple(places), size)


def cg_band(src: Source) -> int:
    """The CG pages' band: its first row at 3/8, the tabs `TOP` px below the screen's top."""
    return round(src.cg_tabs.y * S38) - TOP


def cg_grid(src: Source) -> Grid:
    return _grid(src.cg_grid, 20, src.cg_frame, src.inset, cg_band(src), CG_CLOSE)


def replay_grid(src: Source) -> Grid:
    return _grid(src.replay_grid, 8, src.replay_frame, src.inset, REPLAY_BAND, 0)


def music_band(src: Source) -> int:
    """The music room's band: its buttons centred on the screen's rows."""
    top = min(r[1] for r in src.music_rects)
    end = max(r[1] + r[3] for r in src.music_rects)
    return round((top + end) / 2 * S38 - H / 2)


def _page_screen(prefix: str, bg: Bytes, label: Bytes, tabs: Tabs, pages: int, band: int) -> list[uimenu.Element]:
    shift = tabs.step * (tabs.cuts - pages)  # the copy's right alignment: its tabs and label this far right
    composed = _over(bg, label, tabs.label_x - tabs.step * pages, tabs.y)
    out = [uimenu.Element(f"{prefix}_bg", 0, uimenu._band(composed, band), 0, 0)]
    for page, states in enumerate(tab_states(tabs, pages)):
        x = round((tabs.x + tabs.step * page + shift) * S38)
        for k, st in enumerate(states):
            out.append(uimenu.Element(f"{prefix}_tab", k, uimenu._by(st, S38), x, round(tabs.y * S38) - band, page))
    for e in out[1:]:
        h, w = e.rgba.shape[:2]
        if e.x < 0 or e.y < 0 or e.x + w > W or e.y + h > H:
            raise UiGalleryError(f"a page tab at ({e.x}, {e.y}) leaves the screen")
    return out


def screens(src: Source, pages: int, replay_pages: int) -> list[list[uimenu.Element]]:
    """The CG pages', the scene replay's and the music room's art elements (see the module text) for `pages` CG pages
    and `replay_pages` replay pages."""
    cg = _page_screen("gallery", src.cg_bg, src.cg_label, src.cg_tabs, pages, cg_band(src))
    cg.append(uimenu.Element("gallery_frame", 0, uimenu._by(src.cg_frame, S38), 0, 0))
    rp = _page_screen("replay", src.replay_bg, src.replay_label, src.replay_tabs, replay_pages, REPLAY_BAND)
    rp.append(uimenu.Element("replay_frame", 0, uimenu._by(src.replay_frame, S38), 0, 0))
    band = music_band(src)
    music = [uimenu.Element("music_bg", 0, uimenu._band(src.music_bg, band), 0, 0)]
    x0 = min(r[0] for r in src.music_rects)
    y0 = min(r[1] for r in src.music_rects)
    x1 = max(r[0] + r[2] for r in src.music_rects)
    y1 = max(r[1] + r[3] for r in src.music_rects)
    for k in range(2):  # the buttons' area of the copy's picture of state k, at 3/8, at its place
        area = np.ascontiguousarray(src.music_sheets[k][y0:y1, x0:x1])
        pic = uimenu._by(area, S38)
        music.append(uimenu.Element("music_list", k, pic, round(x0 * S38), round(y0 * S38) - band))
    return [cg, rp, music]


def music_tracks(src: Source) -> list[tuple[int, int, int, int]]:
    """Each track's button as a rectangle of the music_list pictures (see `screens`), px."""
    x0 = min(r[0] for r in src.music_rects)
    y0 = min(r[1] for r in src.music_rects)
    out = []
    for x, y, w, h in src.music_rects:
        sx, sy = round((x - x0) * S38), round((y - y0) * S38)
        out.append((sx, sy, round((x + w - x0) * S38) - sx, round((y + h - y0) * S38) - sy))
    return out


def title_elements(src: Source, column: Sequence[uimenu.Element]) -> list[uimenu.Element]:
    """The column the title's Extra opens (see the module text), at `column`'s places: its buttons from the column's
    first on, the column's step apart."""
    first = next(e for e in column if e.role == "title_new_game" and e.state == 0)
    second = next(e for e in column if e.role == "title_continue" and e.state == 0)
    step = second.y - first.y
    out = []
    for i, role in enumerate(("title_cg", "title_replay", "title_music", "title_back")):
        st3 = _states(src.title_extras[role], 3)
        for k, st in enumerate(st3[s] for s in src.title_states):
            out.append(uimenu.Element(role, k, uimenu._by(st, S38), first.x, first.y + step * i))
    return out


# ---- the thumbnails ----------------------------------------------------------------------------------------------


def composite(frame: Bytes, thumb_state: Bytes | None, inset: int) -> Bytes:
    """An entry as the copy shows it: its frame with the thumbnail's state `inset` px in (None: the frame alone)."""
    return frame.copy() if thumb_state is None else _over(frame, thumb_state, inset, inset)


@dataclass(frozen=True)
class Thumbs:
    """The thumbnails' sheets (picture assets, 8888 at native scale) and per entry (sheet index, sx, sy) in order."""

    pictures: tuple[bytes, ...]
    places: tuple[tuple[int, int, int], ...]
    size: tuple[int, int]


def thumbs(pages: Sequence[Sequence[Bytes]], frame: Bytes, inset: int) -> Thumbs:
    """Per page a sheet of its entries' thumbnails (each a strip of three states, the copy's), each entry's two states
    (as shown, under the cursor) composited into its frame and relaid at 3/8, side by side 1 px apart, three entries a
    row; `places` per entry in the pages' order."""
    size: tuple[int, int] | None = None
    pictures: list[bytes] = []
    places: list[tuple[int, int, int]] = []
    for strips in pages:
        cells: list[list[Bytes]] = []
        for strip in strips:
            states = _states(strip, 3)[:2]
            cells.append([uimenu._by(composite(frame, st, inset), S38) for st in states])
        if not cells:
            continue
        h, w = cells[0][0].shape[:2]
        size = size or (w, h)
        if any(c.shape[:2] != (h, w) for pair in cells for c in pair) or (w, h) != size:
            raise UiGalleryError("thumbnails of more than one size")
        pair_w = 2 * w + 1
        rows = -(-len(cells) // SHEET_ACROSS)
        sheet = np.zeros((rows * (h + 1), SHEET_ACROSS * (pair_w + 1), 4), np.uint8)
        for i, pair in enumerate(cells):
            sx, sy = (i % SHEET_ACROSS) * (pair_w + 1), (i // SHEET_ACROSS) * (h + 1)
            for k, c in enumerate(pair):
                sheet[sy : sy + h, sx + k * (w + 1) : sx + k * (w + 1) + w] = c
            places.append((len(pictures), sx, sy))
        pictures.append(uiart.encode(uiart.Relaid("sheet", sheet, 0, 0)))
    return Thumbs(tuple(pictures), tuple(places), size or (0, 0))


# ---- the definition --------------------------------------------------------------------------------------------------


def definition(
    g: pl.Gallery,
    cg: Thumbs,
    rp: Thumbs,
    first_sheet: int,
    grids: tuple[Grid, Grid],
    tracks: Sequence[tuple[int, int, int, int]],
) -> Callable[[Callable[[str | None], int], Callable[[str], int], Callable[[str, int], int | None]], bytes]:
    """The [ui.gallery] asset's maker, given the pack's asset ids (`asset`: an identity to its id; a music the package
    does not hold to 0), unit indices (`unit`) and seen bits (`bit`: a command's global seen bit, None for an offset
    that is no command of its file): the CG thumbnails' sheets are the ui class's assets from `first_sheet`, the
    replays' after them."""
    if len(cg.places) != len(g.entries) or len(rp.places) != len(g.replays):
        raise UiGalleryError("thumbnails for other entries than the definition's")
    cg_grid, rp_grid = grids

    def make(
        asset: Callable[[str | None], int], unit: Callable[[str], int], bit: Callable[[str, int], int | None]
    ) -> bytes:
        entries: list[bytes] = []
        contents: list[bytes] = []
        bits: list[int] = []
        for e, (sheet, sx, sy) in zip(g.entries, cg.places, strict=True):
            if len(e.contents) > params.RUNTIME_UI_PARAMS_GALLERY_CONTENTS_MAX:
                raise UiGalleryError(f"a CG entry of {len(e.contents)} pictures, the viewer keeps at most "
                                     f"{params.RUNTIME_UI_PARAMS_GALLERY_CONTENTS_MAX}")  # fmt: skip
            entries.append(gf.UiGalleryEntry(page=e.page, slot=e.slot, contents=len(e.contents), first=len(contents),
                                             sheet=first_sheet + sheet, sx=sx, sy=sy, x=cg_grid.places[e.slot][0],
                                             y=cg_grid.places[e.slot][1]).pack())  # fmt: skip
            for c in e.contents:
                own = sorted({b for u, src in c.sites if (b := bit(u, src)) is not None})
                contents.append(gf.UiGalleryContent(picture=asset(c.picture), first_bit=len(bits), bit_count=len(own),
                                                    pad=0).pack())  # fmt: skip
                bits += own
        replays = []
        base = first_sheet + len(cg.pictures)
        for r, (sheet, sx, sy) in zip(g.replays, rp.places, strict=True):
            replays.append(gf.UiGalleryReplay(page=r.page, slot=r.slot, gflag=r.gflag, unit=unit(r.unit),
                                              sheet=base + sheet, sx=sx, sy=sy, x=rp_grid.places[r.slot][0],
                                              y=rp_grid.places[r.slot][1]).pack())  # fmt: skip
        if len(tracks) != len(g.tracks):
            raise UiGalleryError(f"{len(tracks)} track buttons for {len(g.tracks)} tracks")
        recs = [gf.UiGalleryTrack(stream=asset(k), sx=x, sy=y, w=w, h=h).pack()
                for k, (x, y, w, h) in zip(g.tracks, tracks, strict=True)]  # fmt: skip
        head = gf.UiGallery(
            entries=len(entries), replays=len(replays), contents=len(contents), tracks=len(recs), bits=len(bits),
            pages=1 + max((e.page for e in g.entries), default=-1),
            replay_pages=1 + max((r.page for r in g.replays), default=-1),
            thumb_w=cg_grid.size[0], thumb_h=cg_grid.size[1], replay_w=rp_grid.size[0], replay_h=rp_grid.size[1],
            open_flag=g.open_flag, music_flag=g.music_flags[0], music_flag2=g.music_flags[-1], pad=bytes(8),
        )  # fmt: skip
        if (cg.pictures and cg.size != cg_grid.size) or (rp.pictures and rp.size != rp_grid.size):
            raise UiGalleryError("thumbnails of another size than their frames on the screen")
        return (
            head.pack()
            + b"".join(entries + replays + contents + recs)
            + b"".join(b.to_bytes(4, "little") for b in bits)
        )

    return make
