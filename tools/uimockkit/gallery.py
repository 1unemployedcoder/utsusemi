# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The gallery's screens as the package holds them, drawn by the runtime's own ui (ui.md section 2 Gallery; uimock.py
--built, after `built`'s): each a scenario the uimock EBOOT plays (the gallery's unlocks - global flags, CG entries
seen - the title, pad presses, the viewer's fades waited out) and the mirror of ui_gallery.c's draw over the package's
items (the layout's art items, the definition's records, the thumbnails' sheets, a viewer picture)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from utsusemi.gen import formats as gf
from utsusemi.gen import ops, params
from utsusemi.psp.pack import NAMES, SHIFT

from . import art
from .built import (
    EXTRA_ORDER,
    UI_FULL,
    Built,
    Bytes,
    Gallery,
    Scenario,
    _draw,
    _find,
    _full,
    _header,
    _hint,
    _item,
    _level,
    _screen,
    _text,
    extra_order,
    offered,
    pack_asset,
    panel,
    title_order,
)
from .run import H, Screen, W

FPS = _header("gen/us_budget.h", r"#define US_BUDGET_(APP_FRAME_RATE_FPS) (\d+)u")["app_frame_rate_fps"]
FADE_FRAMES = params.RUNTIME_UI_PARAMS_GALLERY_FADE_MS * FPS // 1000  # ui_gallery.c fade_frames (effects on)
PRIMS = _header("ui/ui_int.h", r"#define US_UI_(PRIMS) (\d+)u")["prims"]  # a frame's primitives, at most


@dataclass(frozen=True)
class Cell:
    """A record of the gallery's pages (a CG entry or a scene replay): its page, its place, its thumbnail's sheet and
    rectangle's top-left there."""

    page: int
    x: int
    y: int
    sheet: int
    sx: int
    sy: int


def cells(g: Gallery, replay: bool) -> list[Cell]:
    """The CG pages' records, or the scene replay's (ui_gallery.c cell)."""
    return [Cell(r.page, r.x, r.y, r.sheet, r.sx, r.sy) for r in (g.replays if replay else g.entries)]


def first_open(cs: Sequence[Cell], page: int, open_: frozenset[int]) -> int:
    """The first record of page `page` that may be taken, -1 when none (ui_gallery.c first_open)."""
    return next((k for k, c in enumerate(cs) if c.page == page and k in open_), -1)


def step(cs: Sequence[Cell], page: int, open_: frozenset[int], sel: int, direction: str) -> int:
    """The record the cursor moves to from `sel` (ui_gallery.c step): along its row for left and right, wrapping round
    it; to the nearest row above or below for up and down, wrapping round the page, nearest by x; `sel` when none."""
    at = cs[sel]
    across = direction in ("left", "right")
    sign = 1 if direction in ("right", "down") else -1
    best, best_key = sel, None
    for k, c in enumerate(cs):
        if k == sel or c.page != page or k not in open_ or (c.y != at.y if across else c.y == at.y):
            continue
        main = c.x - at.x if across else c.y - at.y
        key = ((main * sign + 4096) % 4096) * 8192 + (0 if across else abs(c.x - at.x))
        if best_key is None or key < best_key:
            best, best_key = k, key
    return best


def gallery_page(sc: Screen, b: Built, g: Gallery, replay: bool, page: int, open_: frozenset[int], sel: int) -> None:
    """A page of the CG entries or the scene replays from the copy's art (ui_gallery.c page_art): its background, every
    page's tab (the open page's in its second state), each record of the page: one that may be taken its thumbnail
    (its second state, thumb_w + 1 to the right in its sheet, under the cursor), a locked one its frame alone at the
    frame item's offset from the record's place; the hint (the CG pages' at their top left, the replay's at the menus'
    place)."""
    pre = "replay" if replay else "gallery"
    bg, frame = _find(b, f"{pre}_bg", 0), _find(b, f"{pre}_frame", 0)
    _draw(sc, b, bg, bg.x, bg.y)
    for p in range(g.head.replay_pages if replay else g.head.pages):
        tab = _item(b, f"{pre}_tab", 1 if p == page else 0, p)
        if tab is None:
            raise art.ArtError(f"the package's layout holds no {pre} tab for page {p + 1}")
        _draw(sc, b, tab, tab.x, tab.y)
    w, h = (g.head.replay_w, g.head.replay_h) if replay else (g.head.thumb_w, g.head.thumb_h)
    for k, c in enumerate(cells(g, replay)):
        if c.page != page:
            continue
        if k not in open_:
            _draw(sc, b, frame, c.x + frame.x, c.y + frame.y)
            continue
        sx = c.sx + (w + 1 if k == sel else 0)
        sc.pic(b.sheets[c.sheet][c.sy : c.sy + h, sx : sx + w], c.x, c.y)
    if replay:
        _hint(sc, b, gf.TEXT_UI_IDS_HINT_REPLAY)
    else:
        hx, hy = params.RUNTIME_UI_PARAMS_GALLERY_HINT_X, params.RUNTIME_UI_PARAMS_GALLERY_HINT_Y
        _text(sc, b, gf.TEXT_UI_IDS_HINT_GALLERY, hx, hy)


def oversize(full_w: int, full_h: int) -> bool:
    """Whether a viewer picture pans by itself (ui_gallery.c place: wider or taller than the copy's screen at the
    game's scale)."""
    return full_w > ops.CANVAS["width"] or full_h > ops.CANVAS["height"]


def viewer(sc: Screen, full: Bytes) -> None:
    """The viewer with its picture past its fade (ui_gallery.c us_ui_viewer_prims): black, then the screen's rectangle
    of the picture's full frame (premultiplied), centred where it is larger than the screen."""
    fh, fw = full.shape[:2]
    if oversize(fw, fh):
        raise art.ArtError(f"a viewer picture of {fw} x {fh} pans by itself: its place depends on the frame")
    px, py = (fw - W) // 2 if fw > W else 0, (fh - H) // 2 if fh > H else 0
    sc.fill(0, 0, W, H, 0xFF000000)
    sc.pic(np.ascontiguousarray(full[py : py + H, px : px + W]), 0, 0)


def music_first(g: Gallery) -> int:
    """The track selected as the music room opens: the first the package holds (ui_gallery.c us_ui_music_open)."""
    return next((k for k, t in enumerate(g.tracks) if t.stream != 0), 0)


def music_step(g: Gallery, sel: int, direction: str) -> int:
    """The track the cursor moves to (ui_gallery.c music_step): up and down the nearest in its column (its tracks share
    their sx) on that side, left and right the other column's nearest in height on that side; `sel` when none; a track
    the package lacks passed over."""
    at = g.tracks[sel]
    across = direction in ("left", "right")
    sign = 1 if direction in ("right", "down") else -1
    best, best_key = sel, None
    for k, t in enumerate(g.tracks):
        if k == sel or t.stream == 0 or ((t.sx == at.sx) if across else (t.sx != at.sx)):
            continue
        dx, dy = t.sx - at.sx, t.sy - at.sy
        if (dx if across else dy) * sign <= 0:
            continue
        if best_key is None or abs(dy) < best_key:
            best, best_key = k, abs(dy)
    return best


def music(sc: Screen, b: Built, g: Gallery, sel: int) -> None:
    """The music room from the copy's art (ui_gallery.c us_ui_music_prims): its background, each track's rectangle of
    the list's picture (the selected one's second state) at the list's place plus the rectangle's own, cut to the
    list's picture, a track the package lacks at the dimmed level; the hint."""
    bg = _find(b, "music_bg", 0)
    lists = [_find(b, "music_list", 0), _find(b, "music_list", 1)]
    _draw(sc, b, bg, bg.x, bg.y)
    if 1 + len(g.tracks) + 2 > PRIMS:
        raise art.ArtError(f"{len(g.tracks)} tracks: ui draws at most {PRIMS - 3} of them")
    for k, t in enumerate(g.tracks):
        it = lists[1 if k == sel else 0]
        w = t.w if t.sx + t.w < it.w else it.w - t.sx  # ui_menuart.c us_ui_menuart_draw_part
        h = t.h if t.sy + t.h < it.h else it.h - t.sy
        if w <= 0 or h <= 0:
            continue
        x0, y0 = it.sx + t.sx, it.sy + t.sy
        level = UI_FULL if t.stream != 0 else params.RUNTIME_UI_PARAMS_MENU_DISABLED_LEVEL
        sc.pic(b.sheets[it.asset][y0 : y0 + h, x0 : x0 + w], it.x + t.sx, it.y + t.sy, _level(level))
    _hint(sc, b, gf.TEXT_UI_IDS_HINT_MUSIC)


def _unlockable(g: Gallery, k: int, seen_bits: int) -> bool:
    try:
        g.unlock_bits([k], seen_bits)
    except art.ArtError:
        return False
    return True


def screens(package: Path, b: Built) -> list[Screen]:
    """The gallery's screens, each its scenario and its mirror: the title with its Extra button (the definition's
    open flag set), the column it opens with the music room (its flag set too), the CG pages' first page with every
    other entry of it that can be unlocked seen (the cursor stepped right from the first one open) and their second
    page (R), the viewer of the first open entry of the first page whose first seen picture does not pan by itself,
    past its fades, the scene replay's first page with its first two replays' flags set, and the music room (the
    cursor stepped down from its first track)."""
    g = b.gallery
    if g is None:
        raise art.ArtError("the package's layout names no gallery")
    hd, sb = g.head, b.seen_bits
    order = offered(b, title_order(False, True))
    cs = cells(g, False)
    picks = []  # every other entry that can be unlocked, of the first page and of the second
    for page in (0, 1):
        picks += [k for k, c in enumerate(cs) if c.page == page and _unlockable(g, k, sb)][::2]
    open_ = g.open_entries(g.unlock_bits(picks, sb), sb) if picks else frozenset()

    def column(*flags: int, unlock: Sequence[int] = ()) -> Scenario:
        s = Scenario().gflag(*flags)
        if unlock:
            s.unlock(*unlock)
        return s.frame().title().press("down", times=order.index("title_gallery")).press("confirm")

    out = []
    sc = _screen("47-title-extra", Scenario().gflag(hd.open_flag).frame().title().expect("title"))
    panel(sc, b, order, 0, [True] * len(order))
    out.append(sc)
    sc = _screen("48-extra-column", column(hd.open_flag, hd.music_flag).expect("title"))
    panel(sc, b, extra_order(True, True), 0, [True] * len(EXTRA_ORDER))
    out.append(sc)
    first = first_open(cs, 0, open_)
    if first < 0:
        raise art.ArtError("no entry of the CG pages' first page can be unlocked")
    pages = (("49-cg-page", "right", 0, step(cs, 0, open_, first, "right")),
             ("50-cg-page2", "r", 1 % hd.pages, first_open(cs, 1 % hd.pages, open_)))  # fmt: skip
    for name, button, page, sel in pages:
        sc = _screen(name, column(hd.open_flag, unlock=picks).press("confirm").expect("gallery").press(button)
                     .expect("gallery"))  # fmt: skip
        gallery_page(sc, b, g, False, page, open_, sel)
        out.append(sc)
    sel, rights = first, 0
    while True:  # the first open entry whose first seen picture does not pan by itself, the cursor stepped right to it
        e = g.entries[sel]
        pid = g.contents[next(e.first + i for i in range(e.contents) if g.seen(e.first + i, g.unlock_bits(picks, sb),
                                                                               sb))].picture  # fmt: skip
        blob = pack_asset(package, NAMES[pid >> SHIFT], pid & ((1 << SHIFT) - 1))
        hdr = gf.AssetPicture.unpack(blob)
        if not oversize(hdr.full_w, hdr.full_h):
            break
        sel, rights = step(cs, 0, open_, sel, "right"), rights + 1
        if sel == first:
            raise art.ArtError("every open entry's first picture of the CG pages' first page pans by itself")
    to_viewer = column(hd.open_flag, unlock=picks).press("confirm").press("right", times=rights).press("confirm")
    sc = _screen("51-viewer", to_viewer.wait(2 * FADE_FRAMES + FPS // 2).expect("viewer"))
    viewer(sc, _full(blob))
    out.append(sc)
    rs = [k for k, r in enumerate(g.replays) if r.page == 0][:2]
    flags = {g.replays[k].gflag for k in rs}
    open_r = g.open_replays(flags)
    to_replay = column(hd.open_flag, *sorted(flags)).press("down").press("confirm")
    sc = _screen("52-replay-page", to_replay.expect("gallery"))
    gallery_page(sc, b, g, True, 0, open_r, first_open(cells(g, True), 0, open_r))
    out.append(sc)
    to_music = column(hd.open_flag, hd.music_flag).press("down", times=extra_order(True, True).index("title_music"))
    sc = _screen("53-music-room", to_music.press("confirm").expect("music").press("down").expect("music"))
    music(sc, b, g, music_step(g, music_first(g), "down"))
    out.append(sc)
    return out
