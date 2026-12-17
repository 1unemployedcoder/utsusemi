# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic pictures only.
"""The gallery's art and definition (psp.uigallery; ui.md section 2 Gallery, formats.toml [ui.gallery]): the page tabs
cut from the copy's two tab pictures and right-aligned as the JP copy draws them, the label moving with them, more pages
than the pictures hold refused; the CG grid's rows closed up so its last row ends on the screen; each entry's frame and
thumbnail one picture per state; the music room's band centring its buttons; the definition's records (places,
sheets, contents, the seen bits of the commands showing each picture, replays' units and flags, tracks) and its
limits; and a package carrying it after the sheets, read back, a broken one refused."""

from __future__ import annotations

from fractions import Fraction

import numpy as np
import pytest

from utsusemi.gen import formats as gf
from utsusemi.gen import params
from utsusemi.ir import plan as pl
from utsusemi.psp import target as tg
from utsusemi.psp import uigallery, uimenu

FONTS = tg.verified_fonts()
W, H = uimenu.W, uimenu.H


def _rgba(h: int, w: int, seed: int, alpha: int = 255) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w]
    out = np.stack([(x * 3 + seed) % 200 + 40, (y * 5 + seed) % 200 + 40, (x + y + seed) % 200 + 40, x * 0 + alpha], -1)
    return out.astype(np.uint8)


def _tab_pictures(seed: int) -> tuple[np.ndarray, np.ndarray]:
    """The copy's two tab pictures (as shown, the page shown): nine 32 px squares at (824 + 43 k, 80), each with its own
    bar."""
    out = []
    for s in range(2):
        pic = _rgba(960, 1280, seed + s, 0)
        for k in range(9):
            x = 824 + 43 * k
            pic[80:112, x : x + 32] = (200, 200 - 40 * s, 200, 255)
            pic[88:104, x + 6 + 2 * k : x + 9 + 2 * k, :3] = 20
        out.append(pic)
    return out[0], out[1]


def _source() -> uigallery.Source:
    frame = _rgba(148, 196, 9, 255)
    frame[4:144, 4:192, 3] = 0  # the hole the thumbnail shows through
    rframe = _rgba(203, 269, 10, 255)
    rframe[4:199, 4:265, 3] = 0
    rects = []
    for i in range(39):  # two columns as the copy's: 20 and 19 buttons of 35 px
        col = 0 if i < 20 else 1
        rects.append(((153, 653)[col], 137 + 35 * (i if col == 0 else i - 20), 500, 35))
    return uigallery.Source(
        title_gallery=np.concatenate([_rgba(64, 448, s) for s in range(3)], axis=1),
        title_extras={
            r: np.concatenate([_rgba(64, 448, s + 4) for s in range(3)], axis=1)
            for r in ("title_cg", "title_replay", "title_music", "title_back")
        },
        title_states=(0, 2),
        cg_bg=_rgba(960, 1280, 1),
        cg_label=_rgba(32, 100, 2),
        cg_frame=frame,
        cg_tabs=uigallery.Tabs(_tab_pictures(30), 824, 43, 80, 32, 9, 1064),
        cg_grid=(66, 178, 240, 176, 5),
        replay_bg=_rgba(960, 1280, 3),
        replay_label=_rgba(32, 100, 4),
        replay_frame=rframe,
        replay_tabs=uigallery.Tabs(_tab_pictures(40), 824, 43, 80, 32, 9, 1064),
        replay_grid=(80, 240, 288, 288, 4),
        inset=4,
        music_bg=_rgba(960, 1280, 5),
        music_sheets=tuple(_rgba(960, 1280, 6 + s, 255) for s in range(3)),
        music_rects=tuple(rects),
    )


def test_red_the_tabs_are_the_copys_cuts_right_aligned_with_the_label_and_a_tenth_page_refused() -> None:
    """The JP copy cuts nine tabs from its two pictures at (824 + 43 k, 80) and draws a count of pages right-aligned on
    the last cut's place, the label 43 px left per page of (1064, 80) (8ba14d69f5ae208f:395-401, 86d9900af0b5c98f:201
    of the JP census): nine CG pages where they are cut, four replay pages five places right, each state its picture's
    cut; more pages than the pictures hold fail."""
    src = _source()
    cg, rp, _ = uigallery.screens(src, 9, 4)
    s38 = Fraction(3, 8)
    tabs = [e for e in cg if e.role == "gallery_tab" and e.state == 0]
    assert [e.arg0 for e in tabs] == list(range(9))
    assert [e.x for e in tabs] == [round((824 + 43 * k) * s38) for k in range(9)], "the CG tabs not where cut"
    rtabs = [e for e in rp if e.role == "replay_tab" and e.state == 1]
    assert [e.x for e in rtabs] == [round((824 + 43 * (5 + k)) * s38) for k in range(4)], "not right-aligned"
    cut = src.replay_tabs.pictures[1][80:112, 824 + 43 : 824 + 43 + 32]
    assert (rtabs[1].rgba == uimenu._by(np.ascontiguousarray(cut), s38)).all(), "a tab not its picture's cut"
    band = uigallery.cg_band(src)
    bg = uimenu._band(uigallery._over(src.cg_bg, src.cg_label, 1064 - 43 * 9, 80), band)
    assert (cg[0].rgba == bg).all(), "the label not where the copy blits it for nine pages"
    rbg = uimenu._band(uigallery._over(src.replay_bg, src.replay_label, 1064 - 43 * 4, 80), uigallery.REPLAY_BAND)
    assert (rp[0].rgba == rbg).all(), "the replay's label not moved with its four tabs"
    for e in tabs:
        assert e.y >= 0 and e.y + e.rgba.shape[0] <= H
    with pytest.raises(uigallery.UiGalleryError, match="hold 9"):
        uigallery.screens(src, 10, 4)


def test_red_the_cg_grid_ends_on_the_screen_with_its_rows_closed_up() -> None:
    """At 3/8 the copy's tabs-to-last-row span is taller than the screen: the rows close up by CG_CLOSE px each so the
    fourth row's frame ends on it; without the closing up it would leave it."""
    src = _source()
    g = uigallery.cg_grid(src)
    assert len(g.places) == 20 and g.size == (74, 56)
    bottom = max(y for _, y in g.places) + g.size[1]
    assert bottom <= H, "the grid's last row leaves the screen"
    with pytest.raises(uigallery.UiGalleryError, match="leaves the screen"):
        uigallery._grid(src.cg_grid, 20, src.cg_frame, src.inset, uigallery.cg_band(src), 0)


def test_red_an_entry_is_its_frame_and_thumbnail_as_one_picture_per_state_on_its_pages_sheet() -> None:
    """The thumbnail composited 4 px into its frame at the copy's scale and relaid at 3/8; two states side by side on
    the page's sheet, three entries a row."""
    src = _source()
    strips = [np.concatenate([_rgba(140, 188, 20 + k + s) for s in range(3)], axis=1) for k in range(4)]
    th = uigallery.thumbs([strips[:3], strips[3:]], src.cg_frame, src.inset)
    assert len(th.pictures) == 2 and th.size == (74, 56)
    assert th.places == ((0, 0, 0), (0, 150, 0), (0, 300, 0), (1, 0, 0)), "the entries' places on their sheets"
    one = uigallery.composite(src.cg_frame, strips[0][:, :188], src.inset)
    assert (one[4:144, 4:192, 3] == 255).all() and (one[0:4, :, :3] == src.cg_frame[0:4, :, :3]).all()
    with pytest.raises(uigallery.UiGalleryError, match="3 states"):
        uigallery.thumbs([[strips[0][:, :500]]], src.cg_frame, src.inset)


def test_the_music_room_centres_its_buttons_and_cuts_each_track_from_its_list() -> None:
    src = _source()
    music = uigallery.screens(src, 1, 1)[2]
    lists = [e for e in music if e.role == "music_list"]
    assert [e.state for e in lists] == [0, 1] and lists[0].x == round(153 * Fraction(3, 8))
    assert abs(lists[0].y + (837 - 137) * 3 / 16 - H / 2) < 2, "the buttons not centred"
    tracks = uigallery.music_tracks(src)
    assert len(tracks) == 39 and tracks[0][:2] == (0, 0) and tracks[20][0] == round((653 - 153) * Fraction(3, 8))


def _gallery() -> pl.Gallery:
    c = [pl.GalleryContent("gallery::src:a/x:1", (("u1", 8), ("u1", 40))), pl.GalleryContent("gallery::src:a/y:2", ())]
    entries = (pl.GalleryEntry(0, 0, "src:t/0:1", (c[0], c[1])), pl.GalleryEntry(0, 6, "src:t/1:2", (c[1],)))
    return pl.Gallery(entries, (pl.GalleryReplay(0, 1, "src:t/r:3", "u2", 151),), ("src:m/1:4",), 220, (221, 222))


def test_red_the_definition_names_each_pictures_commands_bits_the_replays_unit_and_the_places() -> None:
    """[ui.gallery]: the header's counts and flags, each entry's page, slot, contents' run, sheet rectangle and place
    on the grid, each picture's viewer picture and the seen bits of the commands showing it (one that is no command of
    its file left out), the replay's unit and flag, the tracks' streams (a music the package lacks: 0)."""
    src = _source()
    strips = [np.concatenate([_rgba(140, 188, k + s) for s in range(3)], axis=1) for k in range(2)]
    rstrip = np.concatenate([_rgba(195, 261, 7 + s) for s in range(3)], axis=1)
    cg = uigallery.thumbs([strips], src.cg_frame, src.inset)
    rp = uigallery.thumbs([[rstrip]], src.replay_frame, src.inset)
    grids = (uigallery.cg_grid(src), uigallery.replay_grid(src))
    make = uigallery.definition(_gallery(), cg, rp, 10, grids, [(0, 0, 9, 9)])
    ids = {"gallery::src:a/x:1": 0x20005, "gallery::src:a/y:2": 0x20006}
    bits = {("u1", 8): 17, ("u1", 40): 3}
    b = make(lambda i: ids.get(i or "", 0), lambda u: {"u2": 4}[u], lambda u, s: bits.get((u, s)))
    hd = gf.UiGallery.unpack(b)
    assert (hd.entries, hd.replays, hd.contents, hd.tracks, hd.bits) == (2, 1, 3, 1, 2)
    assert (hd.pages, hd.replay_pages, hd.open_flag, hd.music_flag, hd.music_flag2) == (1, 1, 220, 221, 222)
    e1 = gf.UiGalleryEntry.unpack(b, 32 + 16)
    assert (e1.slot, e1.first, e1.contents, e1.sheet, e1.sx) == (6, 2, 1, 10, 150)
    assert (e1.x, e1.y) == grids[0].places[6], "the entry's place is not its slot's on the grid"
    r = gf.UiGalleryReplay.unpack(b, 32 + 32)
    assert (r.unit, r.gflag, r.sheet) == (4, 151, 11), "the replay's unit, flag or sheet (after the CG sheets)"
    c0 = gf.UiGalleryContent.unpack(b, 32 + 48)
    assert (c0.picture, c0.first_bit, c0.bit_count) == (0x20005, 0, 2)
    run = [int.from_bytes(b[len(b) - 8 + 4 * k : len(b) - 4 + 4 * k], "little") for k in range(2)]
    assert run == [3, 17], "the picture's commands' bits, sorted"
    t = gf.UiGalleryTrack.unpack(b, 32 + 48 + 36)
    assert t.stream == 0 and (t.w, t.h) == (9, 9), "a track the package lacks: 0"
    many = pl.Gallery((pl.GalleryEntry(0, 0, "x", (_gallery().entries[0].contents[1],) * 33),), (), (), 220, (0, 0))
    none = uigallery.Thumbs((), (), (0, 0))
    over = uigallery.definition(many, uigallery.Thumbs((b"",), ((0, 0, 0),), (74, 56)), none, 1, grids, [])
    with pytest.raises(uigallery.UiGalleryError, match="at most"):
        over(lambda i: 1, lambda u: 0, lambda u, s: None)
    assert params.RUNTIME_UI_PARAMS_GALLERY_CONTENTS_MAX == 32


def test_red_a_package_carries_the_definition_after_the_sheets_with_the_scripts_seen_bits_and_reads_back(
    tmp_path: object,
) -> None:
    """The layout names the definition (the ui class's asset after the sheets); a picture's bits are its commands'
    global seen bits (their file's first bit plus their rank, the directory's); the re-read takes it and refuses a bit
    beyond the directory's and a viewer picture that is not one 8888 frame at canvas scale."""
    import struct
    from pathlib import Path

    from test_psp_pack import _files, _id, _patch
    from utsusemi.cli import synthpkg
    from utsusemi.psp import manifest as mf
    from utsusemi.psp import pack as pk
    from utsusemi.psp import package as pg
    from utsusemi.psp import reread, texture, uiart
    from utsusemi.psp import resample as rs

    out = Path(str(tmp_path))
    s = synthpkg.script()
    firsts = pk.seen_firsts(s)
    u = max(s.units, key=lambda x: firsts[x.unit.name])  # a unit whose file's bits do not start at zero
    assert firsts[u.unit.name] > 0 and u.seen.sites
    site = u.seen.sites[-1]
    view = "gallery::src:t/v:1"
    pic = texture.encode(texture.place([_rgba(360, 480, 3)], Fraction(1)), indexed=False).blob()
    viewer = pk.Asset(view, "cg", "picture", lambda ids: pic)
    content = pl.GalleryContent(view, ((u.unit.name, site), (u.unit.name, site + 100000)))
    g = pl.Gallery((pl.GalleryEntry(0, 0, "src:t/0:1", (content,)),), (), (), 220, (221, 222))
    src = _source()
    strips = [np.concatenate([_rgba(140, 188, s_ + 1) for s_ in range(3)], axis=1)]
    cg = uigallery.thumbs([strips], src.cg_frame, src.inset)
    none = uigallery.Thumbs((), (), (0, 0))
    make = uigallery.definition(g, cg, none, 1, (uigallery.cg_grid(src), uigallery.replay_grid(src)), [])
    layout = uiart.with_art(pk.EMPTY_LAYOUT, [], gallery=1 + len(cg.pictures))
    font = pg.font(tg.verified_fonts(), s.units[0].pages)
    built = pk.build(s, font, [*synthpkg._assets(), viewer], interface=pk.Interface(layout, (), cg.pictures, make))
    mf.write(out, built, {"synthetic": "0" * 64}, "c" * 64)  # the manifest's write re-reads the package
    files = _files(out)
    gid = _id(built, pk.GALLERY)
    assert gid == (gf.CLASSES["ui"] << pk.SHIFT) + 1 + len(cg.pictures), "the definition is not after the sheets"
    first = pk.seen_firsts(s)[u.unit.name]
    name, off, size = __import__("test_psp_pack")._locate(files, gid)
    b = files[name][off : off + size]
    hd = gf.UiGallery.unpack(b)
    bits = [int.from_bytes(b[len(b) - 4 * hd.bits + 4 * k :][:4], "little") for k in range(hd.bits)]
    assert bits == [first + list(u.seen.sites).index(site)], "the command's global seen bit (an unknown offset out)"
    at = len(b) - 4
    with pytest.raises(reread.RereadError, match="seen bit"):
        reread.reread(_patch(files, gid, at, struct.pack("<I", 1 << 30)), built.identities, built.kinds, built.entry)
    native = texture.encode(texture.place([_rgba(360, 480, 3)], rs.NATIVE), indexed=False).blob()
    wrong = pk.Asset(view, "cg", "picture", lambda ids: native)
    bad = pk.build(s, font, [*synthpkg._assets(), wrong], interface=pk.Interface(layout, (), cg.pictures, make))
    (out / "bad").mkdir()
    with pytest.raises(reread.RereadError, match="canvas scale"):
        mf.write(out / "bad", bad, {"synthetic": "0" * 64}, "c" * 64)
