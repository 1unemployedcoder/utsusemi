# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The screens of the mock-ups, relaid for 480 x 272 from the EN copy's system programs as the census decompiles them
(cited `<program hash>:<line>`, lines of the EN copy's census; coordinates of its 1280 x 960 screen): each a list of
draws (`run.Screen`). Two relays (NOTES2.ru.md, the owner's question 1): the game's scale 3/8 (the pictures at the size
the game's own pictures have on the PSP, the 360 rows of a 4:3 screen cut to a centred band of 272 and what no longer
fits moved) and the whole screen at 272/960 (everything in place, a quarter smaller, its own background darkened in
the side bands). The window cases (01 to 04) are the message window the first batch showed, over the same backdrops and
pages, with the speaker's name at the plate size (LR-207 1.3)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt
from utsusemi.common import name_hash
from utsusemi.gen import formats as gf
from utsusemi.gen import params
from utsusemi.ir.target import Face, TargetFacts
from utsusemi.psp import atlas as at
from utsusemi.psp import bytecode as bc
from utsusemi.psp import resample as rs
from utsusemi.psp import texture

from . import art
from .run import BLACK, CLEAR, WHITE, H, Screen, Texts, W, plate_page

Bytes = npt.NDArray[np.uint8]
S38 = Fraction(3, 8)  # the game's own scale: its canvas 480 x 360 of 1280 x 960
FIT = Fraction(H, 960)  # the whole 4:3 screen in the PSP's height
CIRCLE, CROSS, TRIANGLE, ARROWS = chr(0x25CB), chr(0xD7), chr(0x25B3), chr(0x2191) + chr(0x2193)
KOHD_BUTTON = "926d326991c7a488"  # the JP copy's title button of its extra chapter (its loader's 1792 + 16)


@dataclass
class Ctx:
    """What the screens are built from: the copies' pictures, the EN census's programs, the mock-up's texts, the
    package's packs."""

    pic: art.Pictures
    census: Path
    texts: Texts
    package: Path


def pack_assets(package: Path, cls: str) -> list[bytes]:
    """Class `cls`'s assets of the package, in id order."""
    out = []
    for f in sorted(package.glob(f"{cls}0*.usp")):
        d = f.read_bytes()
        hd = gf.PackHeader.unpack(d)
        for i in range(hd.asset_count):
            e = gf.PackIndexEntry.unpack(d, hd.index_offset + 12 * i)
            off = hd.data_offset + e.sector * 2048
            out.append(d[off : off + e.size])
    return out


def backdrops(package: Path) -> list[Bytes]:
    """The package's first 60 backgrounds that decode as opaque landscape pictures, at the screen's width and cut to
    its height, darkest first (the first batch's choice: by mean brightness)."""
    cands = []
    for b in pack_assets(package, "bg")[:60]:
        try:
            hd, frames = texture.decode(b)
        except Exception:  # noqa: BLE001 - a background of another format: not a backdrop
            continue
        f = frames[0]
        if f.shape[2] != 4 or hd.full_w < hd.full_h:
            continue
        cands.append((float((f[..., :3].astype(float) @ [0.299, 0.587, 0.114]).mean()), f))
    cands.sort(key=lambda t: t[0])
    out = []
    for _, f in cands:
        h, w = f.shape[:2]
        rows = round(h * W / w)
        o = rs.quantised(
            rs.resample(
                f.astype(np.float64),
                rs.Axis(rows, Fraction(0), Fraction(h, rows)),
                rs.Axis(W, Fraction(0), Fraction(w, W)),
            )
        )
        top = max(0, (rows - H) // 2)
        o = o[top : top + H].copy()
        o[..., 3] = 255
        out.append(np.ascontiguousarray(o))
    return out


def crop38(rgba: Bytes, y0: int) -> Bytes:
    """A 1280 x 960 picture at 3/8, its rows [y0, y0 + 272) of 360."""
    return art.scaled(rgba, W, 360)[y0 : y0 + H]


def hints(ctx: Ctx, sc: Screen, pairs: Sequence[tuple[str, str]], y: int = H - 20) -> None:
    """A row of PSP button hints at the bottom right: each a button and what it does."""
    s = "   ".join(f"{b} {label}" for b, label in pairs)
    sc.text(ctx.texts, s, W - 8 - ctx.texts.width(s), y)


def title(ctx: Ctx) -> Screen:
    """The title (01b1723b5f91e89c:103-118): its background, its buttons in a column (x 416, 80 apart from y 498:
    :333-446), the extra chapter's button third as the JP copy's title has it (shown once its flag is set)."""
    sc = Screen("10-title")
    bg = ctx.pic(name_hash(art.printf(art.literal(ctx.census, "01b1723b5f91e89c", 103, 0), 0)))
    sc.pic(crop38(bg, 44), 0, 0)
    names = [("bdbc7969aa4f677f", "en"), ("b4a65e69a50b3a14", "en"), (KOHD_BUTTON, "jp"),
             ("ce364f69b3673db5", "en"), ("c51fb469ae2236ca", "en"), ("99d04d69959a3d73", "en")]  # fmt: skip
    y = H - 6 - (len(names) * 30 - 6)  # the column lifted: at 3/8 the copy's leaves the screen's bottom
    for k, (h, copy) in enumerate(names):
        st = art.states(ctx.pic(h, copy), 3)
        sc.pic(art.by(st[1 if k == 0 else 0], S38), round(416 * S38), y + 30 * k)
    return sc


def start_menu(ctx: Ctx, scene: Bytes) -> Screen:
    """The in-game menu (e3dd504bb9e48c4b:598-813): the scene dimmed by half, the column of ten buttons cut from its
    three strips (rows of 388 x 80 from y 38: 86d9900af0b5c98f:63-74), at 5/16 so that ten fit the height."""
    sc = Screen("11-start-menu")
    sc.backdrop(scene)
    sc.fill(0, 0, W, H, 0x80000000)
    strips = ["dbaa112a7192a790", "dbaa122a7192a943"]  # normal, under the cursor
    y0 = (H - 10 * 25) // 2
    for k in range(10):
        row = ctx.pic(strips[1 if k == 0 else 0])[38 + 80 * k : 118 + 80 * k, 0:388]
        sc.pic(art.scaled(row, 121, 25), 0, y0 + 25 * k)
    hints(ctx, sc, [(CIRCLE, "Select"), (CROSS, "Back")])
    return sc


def backlog(ctx: Ctx, pages: Sequence[tuple[int, int, bool]]) -> Screen:
    """The backlog (3bff02683e192e35:32-503): its frame, our pages black with a white edge as the copy draws them, its
    knob as the position, the mouse's arrows and bar dropped, its three buttons (page up, page down, back: :147-191)
    with the PSP's buttons that do them."""
    sc = Screen("12-backlog")
    sc.pic(crop38(ctx.pic("e99594a762aabb08"), 44), 0, 0)
    sc.pic(art.by(art.states(ctx.pic("7eaa06f9ab08499c"), 2)[0], S38), W - 11, 18)
    y = 12
    for u, p, plate in pages:
        if plate:
            sc.page(u, p, 14, y, BLACK, WHITE, plate=True)
            y += 20
        sc.page(u, p, 14, y, BLACK, WHITE)
        y += 3 * 18 + 6
        if y > H - 60:
            break
    for k, (h, b) in enumerate([("ed40067bafb6e10b", "L"), ("e429cb7baa727d40", "R"), ("fdb9dc7bb8ceb741", CROSS)]):
        px = 28 + 80 * k
        sc.pic(art.by(art.states(ctx.pic(h), 3)[0], S38), px, H - 19)
        sc.text(ctx.texts, b, px - 13, H - 22)
    hints(ctx, sc, [(CIRCLE, "Voice"), (ARROWS, "Scroll")])
    return sc


def save_steam(ctx: Ctx, thumb: Bytes) -> tuple[Screen, frozenset[int]]:
    """The save screen (a34e400c5c19a32d:22-29, 174-328) at the game's scale: 8 page tabs (868 + 43k, 80), 8 slots
    (49, 144 + 80k) with their date in our font, the chosen slot's panel (843, 142) with a scene and two lines of ours;
    the mouse's buttons (back, quit, save or load) become hints under the panel. Also the texts meant to lie on a
    picture."""
    sc = Screen("13-save-steam")
    y0 = 24
    bg = ctx.pic(name_hash(art.printf(art.literal(ctx.census, "a34e400c5c19a32d", 22, 0), 0)))
    sc.pic(crop38(bg, y0), 0, 0)
    tabs = ["51461a5d6024864a", "5a5cb55d65698d35", "40ccc45d570d8994", "49e2df5d5c51b6ff",
            "2f0cee5d4ce0f0be", "37b6895d51c925c9", "1e93985d43c9f408", "25f6b35d479c8cf3"]  # fmt: skip
    for k, h in enumerate(tabs):  # each state centred into 32 x 32 (86d9900af0b5c98f:99-112)
        st = art.states(ctx.pic(h), 2)[1 if k == 0 else 0]
        icon = np.zeros((32, 32, 4), np.uint8)
        hh, ww = st.shape[:2]
        icon[(32 - hh) >> 1 : ((32 - hh) >> 1) + hh, (32 - ww) >> 1 : ((32 - ww) >> 1) + ww] = st
        sc.pic(art.by(icon, S38), round((868 + 43 * k) * S38), round(80 * S38) - y0)
    row = ctx.pic("3eaa79704ded52f0")
    stamps = ["2026/12/10 22:41", "2026/12/11 08:03", None, "2026/12/11 23:15", None, None, None, None]
    inside = set()
    for k, stamp in enumerate(stamps):
        ry = round((144 + 80 * k) * S38) - y0
        sc.pic(art.by(row, S38), round(49 * S38), ry)
        sc.text(ctx.texts, stamp or "NO DATA", round(49 * S38) + round(160 * S38), ry + 3, 0xFF800000, CLEAR)
        inside.add(ctx.texts.add(stamp or "NO DATA"))
    px, py = round(843 * S38), round(142 * S38) - y0
    sc.pic(art.by(ctx.pic("47c0b4705331b6bb"), S38), px, py)
    sc.pic(art.scaled(thumb, 120, 68), px + 13, py + 22)
    for s, dy in (("Save 1", 98), (stamps[0] or "", 114)):
        sc.text(ctx.texts, s, px + 13, py + dy, BLACK, WHITE)
        inside.add(ctx.texts.add(s))
    for k, (b, label) in enumerate([(CIRCLE, "Save"), (TRIANGLE, "To Load"), (CROSS, "Back"), ("L R", "Page")]):
        sc.text(ctx.texts, f"{b} {label}", px + 4, py + 152 + 19 * k)
    return sc, frozenset(inside)


def choice(ctx: Ctx, scene: Bytes) -> Screen:
    """A choice of two (a scenario's 0x168: options' pictures at (160, 320) and (160, 480), three states each:
    8841e50a96ff1b7a:405-412), at the game's scale, the first under the cursor."""
    sc = Screen("14-choice")
    sc.backdrop(scene)
    for k, (h, x, y) in enumerate([("1895dfa88a737480", 160, 320), ("1895e2a88a737999", 160, 480)]):
        st = art.states(ctx.pic(h), 3)[1 if k == 0 else 0]
        sc.pic(art.by(st, S38), round(x * S38), round(y * S38) - 44)
    hints(ctx, sc, [(CIRCLE, "Choose")])
    return sc


# the config's items (0c1564e2cb5ec77f:165-412): (slot offset, x, y, chosen) for the choices of two, (x, y, squares,
# value) for the sliders (squares 34 apart), the per-character buttons (78 + 125k, 721), the three buttons at y 886
RADIOS = [(4, 679, 168, True), (7, 510, 168, False), (10, 650, 315, False), (13, 510, 315, True),
          (22, 509, 352, True), (25, 604, 352, False), (22, 509, 388, False), (25, 604, 388, True),
          (19, 601, 425, False), (16, 510, 425, True), (22, 509, 462, True), (25, 604, 462, False)]  # fmt: skip
SLIDERS = [(653, 202, 10, 6), (606, 239, 5, 3), (606, 276, 5, 2), (599, 496, 10, 8), (599, 533, 10, 8),
           (599, 570, 10, 10), (599, 607, 10, 7)]  # fmt: skip
SLOTS = {1: "8ade979f66fa232f", 4: "7f47136a234fc22c", 7: "885d4e6a289425f7", 10: "9106e96a2d7c5b02",
         13: "9a1d246a32c0becd", 16: "6ecdbd6a1a38c576", 19: "7630f86a1e0b94c1", 22: "5ca0e76a0faf5ac0",
         25: "65b7226a14f3be8b"}  # fmt: skip
CHARS = ["ae02faca825e5bf2", "b56635ca86312b3d", "9c43a4ca78329c9c", "a559dfca7d770067", "8a16ceca6da931e6",
         "932d09ca72ed95b1", "799d78ca64923530", "82b3b3ca69d698fb", "f2e252caa94258ea"]  # fmt: skip
BOTTOM = [("c798dbe0ba1b32c5", 675), ("c035c0e0b64899da", 867), ("b71f85e0b104360f", 1059)]


def config(ctx: Ctx, fit: bool) -> Screen:
    """The config: `fit` the whole screen at 272/960 over its own background darkened, else at 3/8 with rows 133 to
    858 of the copy's screen shown (its header and bottom buttons off the screen, hints at the top right)."""
    sc = Screen("15-config-a-whole" if fit else "15-config-b-game-scale")
    bg = ctx.pic("6f94d4379057e842")
    if fit:
        s, ox, oy = FIT, (W - round(1280 * FIT)) // 2, 0
        sc.pic(crop38(bg, 44), 0, 0)
        sc.fill(0, 0, W, H, 0x99000000)
        sc.pic(art.scaled(bg, round(1280 * FIT), H), ox, 0)
    else:
        s, ox, oy = S38, 0, 50
        sc.pic(crop38(bg, oy), 0, 0)

    def place(x: int, y: int) -> tuple[int, int]:
        return ox + round(x * s), round(y * s) - oy

    for off, x, y, on in RADIOS:
        sc.pic(art.by(art.states(ctx.pic(SLOTS[off]), 2)[1 if on else 0], s), *place(x, y))
    square = art.states(ctx.pic(SLOTS[1]), 2)
    for x, y, n, v in SLIDERS:
        for k in range(n):
            sc.pic(art.by(square[1 if k < v else 0], s), *place(x + 34 * k, y))
    for k, h in enumerate(CHARS):
        sc.pic(art.by(art.states(ctx.pic(h), 3)[0], s), *place(78 + 125 * k, 721))
    if fit:
        for h, x in BOTTOM:
            sc.pic(art.by(art.states(ctx.pic(h), 3)[0], s), *place(x, 886))
    else:
        hints(ctx, sc, [(CIRCLE, "Change"), (CROSS, "Back")], y=0)
    return sc


# ---- the window cases: the first batch's 01 to 04 with the name at the plate size ------------------------------------


def adv_pages(package: Path, n: int) -> list[tuple[int, int, bool]]:
    """`n` ADV pages of 20 records or more from the entry unit on: (unit, page, has a name plate)."""
    script = pack_assets(package, "script")
    head = gf.ScriptHeader.unpack(script[0])
    out = []
    for u in [head.entry] + [u for u in range(head.units) if u != head.entry]:
        hd = gf.UnitBlock.unpack(script[1 + u])
        sec = bc.sections(script[1 + u])
        for i in range(hd.pages):
            p = gf.TextPage.unpack(sec["pages"], i * 16)
            if p.style == 0 and p.glyphs >= 20:
                out.append((u, i, p.speaker != 0xFF))
            if len(out) == n:
                return out
    return out


def first_batch_pages(package: Path) -> dict[str, tuple[int, int]]:
    """The pages the first batch showed (its driver's search): a named ADV page and an unnamed one, each of two rows
    or more and 60 records or more, from the entry unit on."""
    script = pack_assets(package, "script")
    head = gf.ScriptHeader.unpack(script[0])
    want: dict[str, tuple[int, int]] = {}
    for u in [head.entry] + [u for u in range(head.units) if u != head.entry]:
        sec = bc.sections(script[1 + u])
        for i in range(gf.UnitBlock.unpack(script[1 + u]).pages):
            p = gf.TextPage.unpack(sec["pages"], i * 16)
            rows = {gf.TextGlyph.unpack(sec["glyphs"], (p.first_glyph + k) * 8).y for k in range(p.glyphs)}
            if p.style == 0 and len(rows) >= 2 and p.glyphs >= 60:
                want.setdefault("named" if p.speaker != 0xFF else "plain", (u, i))
        if len(want) == 2:
            break
    return want


def plate_text(package: Path, unit: int, page: int, facts: TargetFacts, fonts: Mapping[Face, Path]) -> str:
    """The speaker's name a page's plate shows, read back from the package's own glyphs: each plate record's bitmap in
    the package's atlas matched against the plate size's rendering of the printable ASCII (the same pinned face, flags
    and size: equal bitmaps), kept in memory only. A glyph no candidate matches fails."""
    script = pack_assets(package, "script")
    sec = bc.sections(script[1 + unit])
    p = gf.TextPage.unpack(sec["pages"], page * 16)
    run = gf.TextRun.unpack(sec["runs"], p.speaker * 8)
    records = [gf.TextGlyph.unpack(sec["glyphs"], (run.first_glyph + k) * 8) for k in range(run.glyphs)]
    font = pack_assets(package, "font")
    table = [gf.FontGlyph.unpack(font[0], i * gf.FontGlyph.FORMAT.size) for i in range(len(font[0]) // 20)]
    pages = [at.levels_of(a[gf.META_SECTOR :]) for a in font[1:]]
    cands = [chr(c) for c in range(0x21, 0x7F)]
    mine = at.build(at.used(("latin", "plate", ord(c)) for c in cands), fonts)
    mine_pages = [at.levels_of(p) for p in mine.pages]

    def bitmap(levels: list[Bytes], pg: int, x: int, y: int, w: int, h: int) -> bytes:
        return bytes(levels[pg][y : y + h, x : x + w].tobytes()) + bytes((w, h))

    known = {}
    for e in mine.entries:
        r = e.glyph
        known[bitmap(mine_pages, r.page, r.x, r.y, r.w, r.h)] = chr(e.key.cp)
    out, last_x = [], None
    for rec in records:
        g = table[rec.glyph]
        ch = known.get(bitmap(pages, g.page, g.x, g.y, g.w, g.h))
        if ch is None:
            raise art.ArtError("a name glyph no printable ASCII glyph matches")
        if last_x is not None and (rec.flags >> 1) > 0:
            out.append(" " * (rec.flags >> 1))
        out.append(ch)
        last_x = rec.x
    return "".join(out)


def window_cases(
    ctx: Ctx, facts: TargetFacts, fonts: Mapping[Face, Path], adv: art.Bytes, bright: Bytes, dark: Bytes
) -> list[tuple[Screen, frozenset[int]]]:
    """The first batch's 01 to 04 again: the relaid ADV frame at the transparency setting's level (5 of 9: 4/9; 0:
    whole), the page's records at the ADV text area (runtime.text.params.window.adv), the name at the plate size in
    the name row (window.nameplate), black with a white edge (the frame's colours). Each with its texts meant to lie
    on a picture (the name on the frame's name row)."""
    want = first_batch_pages(ctx.package)
    out = []
    ax, ay = params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_TEXT_X, params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_TEXT_Y
    nx, ny = params.RUNTIME_TEXT_PARAMS_WINDOW_NAMEPLATE_TEXT_X, params.RUNTIME_TEXT_PARAMS_WINDOW_NAMEPLATE_TEXT_Y
    fx, fy = params.RUNTIME_UI_PARAMS_ART_ADV_FRAME_X, params.RUNTIME_UI_PARAMS_ART_ADV_FRAME_Y
    steps = params.RUNTIME_TEXT_PARAMS_WINDOW_TRANSPARENCY_STEPS - 1
    cases = [("01-adv-name-t5-bright", "named", 5, bright), ("02-adv-name-t5-dark", "named", 5, dark),
             ("03-adv-name-t0-opaque", "named", 0, bright), ("04-adv-narration-t5", "plain", 5, dark)]  # fmt: skip
    for name, key, v, bd in cases:
        if key not in want:
            continue
        u, p = want[key]
        sc = Screen(name)
        sc.backdrop(bd)
        sc.pic(adv, fx, fy, round(255 * (steps - v) / steps))
        sc.page(u, p, ax, ay, BLACK, WHITE)
        inside: frozenset[int] = frozenset()
        if key == "named":
            page, width = plate_page(facts, plate_text(ctx.package, u, p, facts, fonts))
            sc.glyphs(ctx.texts, page, width, nx, ny, BLACK, WHITE)
            inside = frozenset({sc.items[-1][1]})
        out.append((sc, inside))
    return out
