# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The menus as the package holds them, drawn by the runtime's own ui (ruling LR-261; uimock.py --built): each screen
a scenario the uimock EBOOT plays through ui's public calls (the frame's facts, the gallery's unlocks, the title, a
choice opened as play opens one, pad presses; `Scenario`, uiscreen.c's SEC_UI commands), and the same package items
placed by ui's rules (the mirror of ui_panel.c, ui_config.c, ui_choice.c and ui_save.c: the layout's art items, their
sheets, the boxes of the package's interface texts as ui draws them; the gallery's, ui_gallery.c's, in `gallery`) as the
draws the frame is checked against. The texts themselves are
left out of the equality, as every mock-up's are; the save screen's snapshot, which the GE scales with its filter,
is a loose region (its mean difference from the frame it was taken of, box-filtered and scaled on the Mac). A screen
to add: its scenario (the facts, the presses that reach it, the screen ui must then show) and its mirror, listed in
`screens`."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
from utsusemi.bgi.profile import PROFILE_DIR
from utsusemi.gen import formats as gf
from utsusemi.gen import ops, params
from utsusemi.psp import bytecode as bc
from utsusemi.psp import texture, uimenu
from utsusemi.psp.pack import NAMES, SHIFT

from . import art
from .run import H, Screen, W
from .screens import pack_assets

Bytes = art.Bytes
ENGINE = Path(__file__).resolve().parents[2] / "engine" / "src"
SECTOR = 2048  # formats.toml meta.sector: a pack's index entries count its data in sectors
UI_FULL = 256  # scene.h US_SCENE_LEVEL_FULL: ui's opacities
TEXT_OPAQUE = 255  # text.h US_TEXT_OPAQUE: the art's levels (ui_draw.c: opacity * US_TEXT_OPAQUE / US_UI_FULL)
TITLE_ORDER = ("title_new_game", "title_continue", "title_load", "title_config", "title_exit")  # ui_panel.c k_title
EXTRA_ORDER = ("title_cg", "title_replay", "title_music", "title_back")  # ui_panel.c k_extra
MENU_ORDER = ("menu_save", "menu_load", "menu_quick_save", "menu_quick_load", "menu_last_choice", "menu_backlog",
              "menu_auto", "menu_skip", "menu_config", "menu_hide", "menu_title", "menu_exit")  # fmt: skip
EXITS = frozenset({"title_exit", "menu_exit"})  # ui_panel.c there(): each only where the package's art holds it
SAVES = frozenset({"menu_save", "menu_quick_save"})  # ui_panel.c able(): taken while a save may be
LOADS = frozenset({"menu_load", "menu_quick_load", "menu_last_choice"})  # while a load may
# uiscreen.c's SEC_UI commands and UI_FRAME's facts (us_ui_frame_t's fields of those names)
UI_BACKDROP, UI_FRAME, UI_TITLE, UI_CHOICE, UI_PRESS, UI_EXPECT, UI_SLOTS = 1, 2, 3, 4, 5, 6, 7
UI_GFLAG, UI_UNLOCK, UI_WAIT = 8, 9, 10
FACTS = {"session": 1, "save_ok": 2, "load_ok": 4, "extra": 8, "auto_mode": 16, "skipping": 32}
SAVE_INFO = 6  # formats.toml key.site kind: a SAVE_INFO op's site
SAVE_PAGES, SAVE_ROWS = 8, 8  # ui_save.c PAGES, ROWS
DATE_FORM = "0000/00/00  00:00:00"  # ui.c gather_date's form, a digit's cell a character


def _header(name: str, pattern: str) -> dict[str, int]:
    """Constants of an engine header by `pattern` (a name group and a number group), lower-cased names."""
    text = (ENGINE / name).read_text(encoding="utf-8")
    return {m[1].lower(): int(m[2]) for m in re.finditer(pattern, text)}


PAD = {k: 1 << v for k, v in _header("pad/pad.h", r"#define US_PAD_(\w+) \(1u << (\d+)u\)").items()}
SCREENS = _header("ui/ui.h", r"US_UI_SCREEN_(\w+) = (\d+),")


class Scenario:
    """A ui screen's commands for the uimock EBOOT: each a head word (its kind | its arguments' count << 8) and its
    arguments (main.c's UI_* commands); after the last the EBOOT draws the frame once more."""

    def __init__(self) -> None:
        self.words: list[int] = []

    def _cmd(self, kind: int, *args: int) -> Scenario:
        self.words += [kind | len(args) << 8, *(a & 0xFFFFFFFF for a in args)]
        return self

    def backdrop(self, k: int) -> Scenario:
        """Backdrop k as the scene under ui from now on."""
        return self._cmd(UI_BACKDROP, k)

    def frame(self, *facts: str, speakers: int = 0, scene: Site | None = None, comment: Site | None = None) -> Scenario:
        """The frame's facts from now on (FACTS' names set, the others clear), its speakers that may be switched and
        the SAVE_INFO sites (file, src) of the scene's name and the comment a save's lines show."""
        sites: list[int] = []
        if scene is not None or comment is not None:
            for s in (scene, comment):
                sites += [SAVE_INFO, s[0] & 0xFFFFFFFF, s[0] >> 32, s[1]] if s is not None else [0, 0, 0, 0]
        return self._cmd(UI_FRAME, sum(FACTS[f] for f in facts), speakers, *sites)

    def title(self) -> Scenario:
        """The title shown (us_ui_title)."""
        return self._cmd(UI_TITLE)

    def choice(self, c: Choice) -> Scenario:
        """Choice `c` opened as play opens one."""
        return self._cmd(UI_CHOICE, c.unit, len(c.pages), *c.pages, *c.pictures, *c.places)

    def press(self, *buttons: str, times: int = 1) -> Scenario:
        """`times` frames with PAD's `buttons` held, each followed by frames with none until ui settles."""
        for _ in range(times):
            self._cmd(UI_PRESS, sum(PAD[b] for b in buttons))
        return self

    def expect(self, screen: str) -> Scenario:
        """The screen that takes the pad now must be SCREENS' `screen`."""
        return self._cmd(UI_EXPECT, SCREENS[screen])

    def slots(self) -> Scenario:
        """The slot index reported (uimock.txt: each used slot, its state and when it was written)."""
        return self._cmd(UI_SLOTS)

    def gflag(self, *flags: int) -> Scenario:
        """Global flags `flags` set in the frame's facts from now on, a command each."""
        for f in flags:
            self._cmd(UI_GFLAG, f)
        return self

    def unlock(self, *entries: int) -> Scenario:
        """CG entries `entries` seen (the first seen bit of each of their pictures set), a command each."""
        for e in entries:
            self._cmd(UI_UNLOCK, e)
        return self

    def wait(self, frames: int) -> Scenario:
        """`frames` frames with no button held, then until ui settles."""
        return self._cmd(UI_WAIT, frames)


Site = tuple[int, int]  # a SAVE_INFO site: its file, its src
Rect = tuple[int, int, int, int]  # x0, y0, x1, y1


@dataclass(frozen=True)
class UiTexts:
    """The package's interface texts as ui draws them (the text class's asset 0 over the font's glyph table): per text
    id the ink of each record from the draw's origin (its glyph's and its shadow's bitmaps: formats.toml [font.glyph]
    dx, dy from the pen on the baseline) and the records' rows (their y)."""

    ink: dict[int, list[Rect]]
    rows: dict[int, list[int]]

    @classmethod
    def of(cls, package: Path) -> UiTexts:
        font = pack_asset(package, "font", 0)
        size = gf.FontGlyph.FORMAT.size
        table = [gf.FontGlyph.unpack(font, k) for k in range(0, len(font) - size + 1, size)]
        block = pack_asset(package, "text", 0)
        sec = bc.sections(block)
        ink: dict[int, list[Rect]] = {}
        rows: dict[int, list[int]] = {}
        for i in range(gf.UnitBlock.unpack(block).pages):
            pg = gf.TextPage.unpack(sec["pages"], i * gf.TextPage.FORMAT.size)
            recs = [gf.TextGlyph.unpack(sec["glyphs"], (pg.first_glyph + k) * gf.TextGlyph.FORMAT.size)
                    for k in range(pg.glyphs)]  # fmt: skip
            rows[i] = [r.y for r in recs]
            ink[i] = []
            for r in recs:
                g = table[r.glyph]
                for dx, dy, w, h in ((g.dx, g.dy, g.w, g.h), (g.shadow_dx, g.shadow_dy, g.shadow_w, g.shadow_h)):
                    if w and h:
                        ink[i].append((r.x + dx, r.y + dy, r.x + dx + w, r.y + dy + h))
        return cls(ink, rows)

    def box(self, x: int, y: int, parts: Sequence[tuple[int, int]]) -> Rect | None:
        """The ink of texts `parts` (each an id and its move right, as ui gathers them) drawn at (x, y); None for
        none."""
        got = [(a + dx, b, c + dx, d) for i, dx in parts for a, b, c, d in self.ink.get(i, [])]
        if not got:
            return None
        return (x + min(r[0] for r in got), y + min(r[1] for r in got), x + max(r[2] for r in got),
                y + max(r[3] for r in got))  # fmt: skip

    def height(self, i: int) -> int:
        """ui's us_ui_text_height: from the first row's top to the last's (0: one row or none)."""
        rows = self.rows.get(i, [])
        return max(rows) - min(rows) if rows else 0


@dataclass(frozen=True)
class Gallery:
    """The gallery's definition ([ui.gallery]): its head, its CG entries, scene replays, pictures, tracks and the seen
    bits' run."""

    head: gf.UiGallery
    entries: list[gf.UiGalleryEntry]
    replays: list[gf.UiGalleryReplay]
    contents: list[gf.UiGalleryContent]
    tracks: list[gf.UiGalleryTrack]
    bits: list[int]

    @classmethod
    def of(cls, d: bytes) -> Gallery:
        """The definition `d` read as ui_gallery.c reads it (its runs one after another; its size theirs)."""
        head = gf.UiGallery.unpack(d)
        e_at = gf.UiGallery.FORMAT.size
        r_at = e_at + gf.UiGalleryEntry.FORMAT.size * head.entries
        c_at = r_at + gf.UiGalleryReplay.FORMAT.size * head.replays
        t_at = c_at + gf.UiGalleryContent.FORMAT.size * head.contents
        b_at = t_at + gf.UiGalleryTrack.FORMAT.size * head.tracks
        if len(d) != b_at + 4 * head.bits:
            raise art.ArtError(f"a gallery definition of {len(d)} bytes, its runs {b_at + 4 * head.bits}")
        return cls(
            head,
            [gf.UiGalleryEntry.unpack(d, e_at + gf.UiGalleryEntry.FORMAT.size * k) for k in range(head.entries)],
            [gf.UiGalleryReplay.unpack(d, r_at + gf.UiGalleryReplay.FORMAT.size * k) for k in range(head.replays)],
            [gf.UiGalleryContent.unpack(d, c_at + gf.UiGalleryContent.FORMAT.size * k) for k in range(head.contents)],
            [gf.UiGalleryTrack.unpack(d, t_at + gf.UiGalleryTrack.FORMAT.size * k) for k in range(head.tracks)],
            [int.from_bytes(d[b_at + 4 * k : b_at + 4 * k + 4], "little") for k in range(head.bits)],
        )

    def _content_bits(self, k: int) -> list[int]:
        c = self.contents[k]
        return self.bits[c.first_bit : c.first_bit + c.bit_count]

    def unlock_bits(self, entries: Sequence[int], seen_bits: int) -> frozenset[int]:
        """The seen bits UI_UNLOCK sets for `entries` (uiscreen.c unlock: the first of each picture's, one without bits
        passed over); an entry with no such picture, or a bit the registry of `seen_bits` bits does not hold, refused
        as the EBOOT refuses it."""
        out = set()
        for k in entries:
            e = self.entries[k]
            got = [own[0] for i in range(e.contents) if (own := self._content_bits(e.first + i))]
            if not got:
                raise art.ArtError(f"CG entry {k}: no picture of it has a seen bit")
            if any(b >= seen_bits for b in got):
                raise art.ArtError(f"CG entry {k}: a seen bit beyond the registry's {seen_bits}")
            out.update(got)
        return frozenset(out)

    def seen(self, k: int, seen: frozenset[int], seen_bits: int) -> bool:
        """Whether picture `k` was seen (ui_gallery.c content_seen: any of its bits set within the registry)."""
        return any(b < seen_bits and b in seen for b in self._content_bits(k))

    def open_entries(self, seen: frozenset[int], seen_bits: int) -> frozenset[int]:
        """The CG entries that may be taken (ui_gallery.c open_entry: any of their pictures seen)."""
        return frozenset(k for k, e in enumerate(self.entries)
                         if any(self.seen(e.first + i, seen, seen_bits) for i in range(e.contents)))  # fmt: skip

    def open_replays(self, flags: set[int] | frozenset[int]) -> frozenset[int]:
        """The scene replays that may be taken (their global flag set)."""
        return frozenset(k for k, r in enumerate(self.replays) if r.gflag in flags)


@dataclass(frozen=True)
class Built:
    """The package's menus' art: the layout's art items, each sheet's full frame (premultiplied) by its ui asset
    index (the gallery's thumbnails' sheets among them), the interface texts (their ink), the script directory's text
    speeds and speakers, the save list's strings' sites in their order ([text.strings]: a save's panel lines), the
    gallery's definition (None: the layout names none) and the script header's seen bits."""

    items: list[gf.UiArt]
    sheets: dict[int, Bytes]
    texts: UiTexts
    speeds: int
    characters: int = 0
    strings: tuple[Site, ...] = ()
    gallery: Gallery | None = None
    seen_bits: int = 0


def _full(blob: bytes) -> Bytes:
    """A picture asset's first frame in its full frame (premultiplied), its crop put back."""
    hd, frames = texture.decode(blob)
    out = np.zeros((hd.full_h, hd.full_w, 4), np.uint8)
    out[hd.crop_y : hd.crop_y + hd.h, hd.crop_x : hd.crop_x + hd.w] = frames[0]
    return out


def pack_asset(package: Path, cls: str, idx: int) -> bytes:
    """Asset `idx` of class `cls` of the package, read alone (its packs in order, as pack_assets counts them)."""
    for f in sorted(package.glob(f"{cls}0*.usp")):
        with f.open("rb") as fh:
            hd = gf.PackHeader.unpack(fh.read(gf.PackHeader.FORMAT.size))
            if idx >= hd.asset_count:
                idx -= hd.asset_count
                continue
            fh.seek(hd.index_offset + gf.PackIndexEntry.FORMAT.size * idx)
            e = gf.PackIndexEntry.unpack(fh.read(gf.PackIndexEntry.FORMAT.size))
            fh.seek(hd.data_offset + e.sector * SECTOR)
            return fh.read(e.size)
    raise art.ArtError(f"the package holds no {cls} asset {idx}")


def strings(package: Path) -> tuple[Site, ...]:
    """The save list's strings' sites in their order (the text class's asset 1, [text.strings]; none without it)."""
    try:
        d = pack_asset(package, "text", 1)
    except art.ArtError:
        return ()
    n = gf.TextStrings.unpack(d).count
    at, size = gf.TextStrings.FORMAT.size, gf.TextString.FORMAT.size
    return tuple((e.file, e.src) for e in (gf.TextString.unpack(d, at + size * k) for k in range(n)))


def art_items(layout: bytes) -> tuple[list[gf.UiArt], int]:
    """A layout's art items ([ui.art], after its head and its pieces' items) and the ui class asset its head names as
    the gallery's definition (0: none)."""
    head = gf.UiLayout.unpack(layout)
    base = gf.UiLayout.FORMAT.size + gf.UiLayoutItem.FORMAT.size * head.count
    return [gf.UiArt.unpack(layout, base + gf.UiArt.FORMAT.size * k) for k in range(head.art)], head.gallery


def built(package: Path) -> Built:
    """The menus' art the package holds (its ui class: the layout's art items after its pieces, their sheets; the
    gallery's definition the layout names and its thumbnails' sheets)."""
    items, at = art_items(pack_asset(package, "ui", 0))
    if not items:
        raise art.ArtError("the package's layout holds no art items")
    g = Gallery.of(pack_asset(package, "ui", at)) if at else None
    used = {it.asset for it in items}
    if g is not None:  # the thumbnails' sheets
        used |= {e.sheet for e in g.entries} | {r.sheet for r in g.replays}
    sheets = {a: _full(pack_asset(package, "ui", a)) for a in sorted(used)}
    head_ = gf.ScriptHeader.unpack(pack_asset(package, "script", 0))
    return Built(items, sheets, UiTexts.of(package), head_.speeds, head_.characters, strings(package), g,
                 head_.seen_bits)  # fmt: skip


def _find(b: Built, role: str, state: int) -> gf.UiArt:
    """The first art item of `role` in `state` (us_ui_menuart_find)."""
    for it in b.items:
        if it.role == uimenu.ROLES[role] and it.state == state:
            return it
    raise art.ArtError(f"no art item {role} in state {state}")


def _level(opacity: int) -> int:
    return opacity * TEXT_OPAQUE // UI_FULL


def _draw(sc: Screen, b: Built, it: gf.UiArt, x: int, y: int, opacity: int = UI_FULL) -> None:
    sc.pic(b.sheets[it.asset][it.sy : it.sy + it.h, it.sx : it.sx + it.w], x, y, _level(opacity))


def _text(sc: Screen, b: Built, text_id: int, x: int, y: int, within: Rect | None = None) -> None:
    """Interface text `text_id` as ui draws it at (x, y): its ink's box (`within`: the picture it is meant to lie
    in)."""
    r = b.texts.box(x, y, [(text_id, 0)])
    if r is not None:
        sc.box(*r, within=within)


def _hint(sc: Screen, b: Built, text_id: int) -> None:
    """A screen's hint: the interface text (circle confirms: the id's layout) at the hint area, flush right in it."""
    _text(sc, b, text_id, params.RUNTIME_UI_PARAMS_ART_HINT_X, params.RUNTIME_UI_PARAMS_ART_HINT_Y)


# ---- ui's rules (the mirror) ----------------------------------------------------------------------------------------


def panel(sc: Screen, b: Built, order: Sequence[str], selected: int, able: Sequence[bool]) -> None:
    """A panel from the copy's art (ui_panel.c art_prims): the title's background or the menus' dim, each button from
    the first one's place at the step to the second, the selected one in its second state, one that cannot be taken at
    the dimmed level; the in-game menu's hint."""
    title = order[0].startswith("title_")
    a0, a1 = _find(b, order[0], 0), _find(b, order[1], 0)
    if title:
        bg = _find(b, "title_bg", 0)
        _draw(sc, b, bg, bg.x, bg.y)
    else:
        sc.fill(0, 0, W, H, params.RUNTIME_UI_PARAMS_ART_MENU_DIM)
    for i, role in enumerate(order):
        it = _find(b, role, 1 if i == selected else 0)
        _draw(
            sc,
            b,
            it,
            it.x,
            a0.y + (a1.y - a0.y) * i,
            UI_FULL if able[i] else params.RUNTIME_UI_PARAMS_MENU_DISABLED_LEVEL,
        )
    if not title:
        _hint(sc, b, gf.TEXT_UI_IDS_HINT_MENU)


def title_order(extra: bool, gallery: bool = False) -> list[str]:
    """The title's buttons (ui_panel.c k_title: the extra chapter after Load, then Extra, each while offered)."""
    order = list(TITLE_ORDER)
    if extra:
        order.insert(3, "title_extra")
    if gallery:
        order.insert(order.index("title_config"), "title_gallery")
    return order


def extra_order(pictures: bool, music: bool) -> list[str]:
    """The column the title's Extra opens (ui_panel.c k_extra, there(): CG and Scene while the pictures are offered,
    the music room while it is, Back always; the JP copy's rule, 01b1723b5f91e89c:430-459)."""
    shown = {"title_cg": pictures, "title_replay": pictures, "title_music": music, "title_back": True}
    return [r for r in EXTRA_ORDER if shown[r]]


def offered(b: Built, order: Sequence[str]) -> list[str]:
    """`order`'s buttons the package offers (ui_panel.c there()): an Exit only where its art holds it (ruling LR-360:
    the owner may leave the title's and the menu's Exit out; the PSP's HOME menu leaves the game)."""
    held = {it.role for it in b.items if it.state == 0}
    return [r for r in order if r not in EXITS or uimenu.ROLES[r] in held]


def menu_able(save_ok: bool, load_ok: bool, order: Sequence[str] = MENU_ORDER) -> list[bool]:
    """The in-game menu's buttons that may be taken (ui_panel.c able(): the backlog with entries, none here)."""
    return [(r not in SAVES or save_ok) and (r not in LOADS or load_ok) and r != "menu_backlog" for r in order]


def ask(sc: Screen, b: Built, question: int, selected: int) -> None:
    """The question before leaving over the screen drawn before it (ui_panel.c ask_art): the menus' dim, its line at
    ask_x a gap and a line above Yes, Yes and No at their places, the selected one in its second state."""
    sc.fill(0, 0, W, H, params.RUNTIME_UI_PARAMS_ART_MENU_DIM)
    roles = ("confirm_yes", "confirm_no")
    its = [_find(b, r, 1 if i == selected else 0) for i, r in enumerate(roles)]
    y = its[0].y - params.RUNTIME_UI_PARAMS_ART_ASK_GAP - params.RUNTIME_TEXT_PARAMS_WINDOW_CHOICE_TEXT_H
    _text(sc, b, question, params.RUNTIME_UI_PARAMS_ART_ASK_X, y)
    for it in its:
        _draw(sc, b, it, it.x, it.y)


def first_boot(b: Built) -> dict[int, int]:
    """The config's settings at first boot by ui.art.settings row (ui_config.c us_ui_config_init, value()): the copy's
    defaults, every volume and the master full."""
    s, steps = uimenu.SETTINGS, params.RUNTIME_UI_PARAMS_CONFIG_VOLUME_STEPS
    return {s["text_speed"]: min(params.RUNTIME_PLAY_PARAMS_TEXT_SPEED_DEFAULT, b.speeds - 1),
            s["auto_wait"]: params.RUNTIME_PLAY_PARAMS_AUTO_WAIT_DEFAULT,
            s["window"]: params.RUNTIME_TEXT_PARAMS_WINDOW_TRANSPARENCY_DEFAULT,
            s["skip_unread"]: 0, s["effects"]: 1, s["voice_stop"]: 0, s["skip_after_choice"]: 0,
            s["auto_after_choice"]: 0, s["music"]: steps, s["se"]: steps, s["voice"]: steps,
            s["master"]: steps}  # fmt: skip


def config(sc: Screen, b: Built, values: dict[int, int], speakers: int) -> None:
    """The config from the copy's art on its first row (ui_config.c art_prims): its background, the cursor's band
    across the screen under the selected row's first widget, each speaker's button on (none muted) or greyed while it
    may not be switched (bit k of `speakers`), each choice's chosen button, each slider's squares on up to its value
    (a volume's: below its steps), the hint."""
    s = uimenu.SETTINGS
    bg = _find(b, "config_bg", 0)
    _draw(sc, b, bg, bg.x, bg.y)
    roles = uimenu.ROLES
    selected = s["window"]  # ui_config.c k_order's first row
    for it in b.items:
        first = it.state == 0 and (
            it.role == roles["config_slider"] or (it.role == roles["config_choice"] and it.arg1 == 0)
        )
        if first and it.arg0 == selected:
            sc.fill(4, it.y - 2, W - 8, it.h + 4, params.RUNTIME_UI_PARAMS_ART_CURSOR)
    volumes = {s["music"], s["se"], s["voice"], s["master"]}
    for it in b.items:
        if it.role == roles["config_voice"]:
            if it.state == (1 if (speakers >> it.arg0) & 1 else 2):
                _draw(sc, b, it, it.x, it.y)
        elif it.role == roles["config_choice"]:
            if it.state == (1 if values[it.arg0] == it.arg1 else 0):
                _draw(sc, b, it, it.x, it.y)
        elif it.role == roles["config_slider"]:
            squares = values[it.arg0] + (0 if it.arg0 in volumes else 1)
            for i in range(it.arg1 & 0xFF):
                if (i < squares) == (it.state == 1):
                    _draw(sc, b, it, it.x + (it.arg1 >> 8) * i, it.y)
    _hint(sc, b, gf.TEXT_UI_IDS_HINT_CONFIG)


@dataclass(frozen=True)
class Choice:
    """A CHOICE whose options are all pictures: its unit, its option pages, their pictures and places (x | y << 16,
    each signed), and whether the profile lists it as one the EN copy has no pictures of (its pictures our plates:
    `choiceplate`, ruling LR-286 (d))."""

    unit: int
    pages: tuple[int, ...]
    pictures: tuple[int, ...]
    places: tuple[int, ...]
    plate: bool = False


def _aligned(n: int) -> int:
    return -(-n // bc.ALIGN) * bc.ALIGN


def choices(package: Path) -> list[Choice]:
    """Every CHOICE whose CHOICE_PICTUREs after it name a picture for each option, from the entry unit on; a plate
    choice is one at a site (its unit's file, its site's source offset) the profile's ui.json lists `en_missing`."""
    import json

    doc = json.loads((PROFILE_DIR / "ui.json").read_text(encoding="ascii"))
    missing = {(str(c["file"]), int(c["off"])) for c in doc["choices"] if c.get("en_picture") == "en_missing"}
    script = pack_assets(package, "script")
    d = script[0]
    head = gf.ScriptHeader.unpack(d)
    files_at = _aligned(gf.ScriptHeader.FORMAT.size)  # the directory's sections, each 64-aligned (play.c's reader)
    units_at = files_at + _aligned(head.files * gf.ScriptFile.FORMAT.size)
    out = []
    for u in [head.entry] + [u for u in range(head.units) if u != head.entry]:
        unit = gf.ScriptUnit.unpack(d, units_at + gf.ScriptUnit.FORMAT.size * u)
        file = gf.ScriptFile.unpack(d, files_at + gf.ScriptFile.FORMAT.size * unit.file)
        sec = bc.sections(script[1 + u])
        size = gf.UnitSite.FORMAT.size
        src = {s.pc: s.src for s in (gf.UnitSite.unpack(sec["sites"], k) for k in range(0, len(sec["sites"]), size))}
        code = list(np.frombuffer(sec["code"], "<u4").tolist())
        pc = 0
        while pc < len(code):
            op, nxt = ops.decode(code, pc)
            if isinstance(op, ops.ChoiceOp):
                pics: dict[int, tuple[int, int]] = {}
                at = nxt
                while at < len(code):
                    p, after = ops.decode(code, at)
                    if not isinstance(p, ops.ChoicePictureOp):
                        break
                    pics[p.option] = (p.picture, p.place)
                    at = after
                if len(pics) == op.count:
                    plate = (f"{file.name_hash:016x}", src.get(pc, -1)) in missing
                    pictures = tuple(pics[k][0] for k in range(op.count))
                    places = tuple(pics[k][1] for k in range(op.count))
                    out.append(Choice(u, tuple(op.options), pictures, places, plate))
            pc = nxt
    return out


def choice(package: Path, sc: Screen, c: Choice) -> None:
    """A choice of pictures as ui draws it (ui_choice.c): each option its picture's first state, the first under the
    cursor in its second, at its place, the options moved together into the screen; the hint."""
    opts = []
    for pid, place in zip(c.pictures, c.places, strict=True):
        full = _full(pack_asset(package, NAMES[pid >> SHIFT], pid & ((1 << SHIFT) - 1)))
        x, y = np.int16(place & 0xFFFF).item(), np.int16((place >> 16) & 0xFFFF).item()
        opts.append((full, x, y))
    w = [f.shape[1] // 3 for f, _, _ in opts]
    x0, y0 = min(x for _, x, _ in opts), min(y for _, _, y in opts)
    x1 = max(x + wk for (_, x, _), wk in zip(opts, w, strict=True))
    y1 = max(y + f.shape[0] for f, _, y in opts)
    dx, dy = (W - x1 if x1 > W else 0), (H - y1 if y1 > H else 0)
    dx, dy = (-x0 if x0 + dx < 0 else dx), (-y0 if y0 + dy < 0 else dy)
    for k, ((full, x, y), wk) in enumerate(zip(opts, w, strict=True)):
        st = 1 if k == 0 else 0
        sc.pic(full[:, st * wk : (st + 1) * wk], x + dx, y + dy)


# ---- the save screen (ui_save.c) -----------------------------------------------------------------------------------


def _item(b: Built, role: str, state: int, arg0: int) -> gf.UiArt | None:
    """The first art item of `role`, `state` and first argument `arg0` (ui_save.c item_of); None when none."""
    for it in b.items:
        if it.role == uimenu.ROLES[role] and it.state == state and it.arg0 == arg0:
            return it
    return None


def date_parts() -> list[tuple[int, int]]:
    """A date's texts as ui gathers them (ui.c gather_date), each digit's cell any of the digits or the dash: the box
    every date and the dashes lie in."""
    pitch = params.RUNTIME_UI_PARAMS_ERROR_DIGIT_PITCH
    out = []
    for c, ch in enumerate(DATE_FORM):
        ids = {"/": [gf.TEXT_UI_IDS_SLASH], ":": [gf.TEXT_UI_IDS_COLON]}.get(
            ch, [gf.TEXT_UI_DIGITS + d for d in range(10)] + [gf.TEXT_UI_IDS_DASH] if ch == "0" else []
        )
        out += [(i, c * pitch) for i in ids]
    return out


def icon(frame: Bytes) -> Bytes:
    """ICON0 of the frame on screen when the menu opened (ui_sys.c us_ui_sys_icon: each pixel the rounded mean of its
    box of the screen), opaque RGBA."""
    iw, ih = 144, 80  # save.h US_SAVE_ICON_W, US_SAVE_ICON_H
    out = np.zeros((ih, iw, 4), np.uint8)
    f = frame[..., :3].astype(np.int64)
    for y in range(ih):
        y0, y1 = y * H // ih, (y + 1) * H // ih
        for x in range(iw):
            x0, x1 = x * W // iw, (x + 1) * W // iw
            n = (x1 - x0) * (y1 - y0)
            out[y, x, :3] = (f[y0:y1, x0:x1].sum(axis=(0, 1)) + n // 2) // n
    out[..., 3] = 255
    return out


def thumb(ic: Bytes, w: int, h: int) -> Bytes:
    """The snapshot as the GE draws it into a w x h sprite from its texels (0, 0) to (143, 79) (ui_save.c: the last
    column and row left out), bilinear at each pixel's centre."""
    ih, iw = ic.shape[:2]

    def axis(
        n: int, span: int, size: int
    ) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.int64], npt.NDArray[np.float64]]:
        s = (np.arange(n) + 0.5) * span / n - 0.5
        lo = np.clip(np.floor(s), 0, size - 1).astype(np.int64)
        return lo, np.clip(lo + 1, 0, size - 1), np.clip(s - lo, 0.0, 1.0)

    (x0, x1, fx), (y0, y1, fy) = axis(w, iw - 1, iw), axis(h, ih - 1, ih)
    c = ic.astype(np.float64)
    top = c[y0][:, x0] * (1 - fx)[None, :, None] + c[y0][:, x1] * fx[None, :, None]
    bottom = c[y1][:, x0] * (1 - fx)[None, :, None] + c[y1][:, x1] * fx[None, :, None]
    return np.round(top * (1 - fy)[:, None, None] + bottom * fy[:, None, None]).astype(np.uint8)


@dataclass(frozen=True)
class SaveState:
    """The save screen as a scenario leaves it: loading or saving, the switch allowed, the page and row under the
    cursor, the slots that hold a save, the scene the snapshot was taken of, the panel lines' save strings (their
    indices in the save list's strings)."""

    loading: bool
    can_save: bool
    page: int
    row: int
    used: frozenset[int]
    scene: Bytes
    lines: tuple[int, ...]


def save(sc: Screen, b: Built, st: SaveState) -> None:
    """The save screen from the copy's art (ui_save.c us_ui_save_prims): its background (loading's or saving's), the
    page tabs (the page's in its second state), each row's plate with the cursor's band on the selected one and its
    date, the panel of the slot under the cursor when it holds a save (its snapshot, its lines), the hints."""
    bg = _item(b, "save_bg", 0, 1 if st.loading else 0)
    pn = _item(b, "save_panel", 0, 0)
    if bg is None or pn is None:
        raise art.ArtError("the package's layout holds no save screen")
    _draw(sc, b, bg, bg.x, bg.y)
    for p in range(SAVE_PAGES):
        tab = _item(b, "save_tab", 1 if p == st.page else 0, p)
        if tab is not None:
            _draw(sc, b, tab, tab.x, tab.y)
    dates = date_parts()
    for r in range(SAVE_ROWS):
        it = _item(b, "save_slot", 0, r)
        if it is None:
            continue
        _draw(sc, b, it, it.x, it.y)
        if r == st.row:
            sc.fill(it.x, it.y, it.w, it.h, params.RUNTIME_UI_PARAMS_ART_CURSOR)
        box = b.texts.box(
            it.x + params.RUNTIME_UI_PARAMS_SAVE_DATE_X, it.y + params.RUNTIME_UI_PARAMS_SAVE_DATE_Y, dates
        )
        if box is not None:
            sc.box(*box, within=(it.x, it.y, it.x + it.w, it.y + it.h))  # the date on its row
    if st.page * SAVE_ROWS + st.row in st.used:
        _draw(sc, b, pn, pn.x, pn.y)
        tx, ty = pn.x + params.RUNTIME_UI_PARAMS_SAVE_THUMB_X, pn.y + params.RUNTIME_UI_PARAMS_SAVE_THUMB_Y
        tw, th = params.RUNTIME_UI_PARAMS_SAVE_THUMB_W, params.RUNTIME_UI_PARAMS_SAVE_THUMB_H
        sc.loose_pic(thumb(icon(st.scene), tw, th), tx, ty)
        ly = pn.y + params.RUNTIME_UI_PARAMS_SAVE_LINE_Y
        pitch = params.RUNTIME_UI_PARAMS_SAVE_LINE_PITCH
        for k in st.lines:
            text = gf.TEXT_UI_CHARACTERS + b.characters + k
            _text(sc, b, text, pn.x + params.RUNTIME_UI_PARAMS_SAVE_LINE_X, ly, (pn.x, pn.y, pn.x + pn.w, pn.y + pn.h))
            h = b.texts.height(text)
            ly += (1 + (h + pitch // 2) // pitch) * pitch + params.RUNTIME_UI_PARAMS_SAVE_LINE_GAP  # rows_of
    hints = [gf.TEXT_UI_IDS_HINT_LOAD if st.loading else gf.TEXT_UI_IDS_HINT_SAVE]
    if st.can_save:
        hints.append(gf.TEXT_UI_IDS_HINT_TO_SAVE if st.loading else gf.TEXT_UI_IDS_HINT_TO_LOAD)
    hints += [gf.TEXT_UI_IDS_HINT_BACK, gf.TEXT_UI_IDS_HINT_PAGE]
    for i, h in enumerate(hints):
        y = pn.y + params.RUNTIME_UI_PARAMS_SAVE_HINT_DY + i * params.RUNTIME_UI_PARAMS_SAVE_HINT_STEP
        _text(sc, b, h, pn.x + params.RUNTIME_UI_PARAMS_SAVE_HINT_DX, y)


# ---- the screens ----------------------------------------------------------------------------------------------------


def _screen(name: str, scenario: Scenario) -> Screen:
    sc = Screen(name)
    sc.ui = scenario.words
    return sc


def _saving(b: Built) -> tuple[Scenario, tuple[int, ...]]:
    """The save screen saving with two slots written, the cursor back on the first (its snapshot read): a session's
    frame whose scene and comment are the save list's first two strings (its saves' panel lines), the in-game menu's
    Save (the slot index learnt first: the slot scan), the first slot written, the second, then up. Also the lines'
    strings."""
    lines = tuple(range(min(2, len(b.strings))))
    sites = [b.strings[k] for k in lines]
    s = Scenario().backdrop(0)
    s.frame("session", "save_ok", "load_ok", scene=sites[0] if sites else None, comment=sites[1] if lines[1:] else None)
    s.press("start").press("confirm").expect("save")  # the in-game menu's first row, Save
    return s.press("confirm").press("down").press("confirm").press("up"), lines


def screens(package: Path, b: Built, scene: Bytes) -> list[Screen]:
    """The screens, each its scenario and its mirror: the title (with the extra chapter), the in-game menu over the
    scene (a save and a load allowed), the config at first boot (reached from the title), a choice of the EN copy's
    pictures and the plate choice, the question before the in-game menu's Title and the title's Exit, the save screen
    saving with two slots written, its question before a save over one, and loading (the triangle) (the gallery's:
    `gallery.screens`)."""
    out = []
    for extra in (False, True):
        sc = _screen("30-title-extra" if extra else "30-title",
                     Scenario().frame(*(["extra"] if extra else [])).title().expect("title"))  # fmt: skip
        panel(sc, b, offered(b, title_order(extra)), 0, [True] * len(offered(b, title_order(extra))))
        out.append(sc)
    sc = _screen(
        "31-start", Scenario().backdrop(0).frame("session", "save_ok", "load_ok").press("start").expect("menu")
    )
    sc.backdrop(scene)
    menu_order = offered(b, MENU_ORDER)
    panel(sc, b, menu_order, 0, menu_able(True, True, menu_order))
    out.append(sc)
    order = offered(b, title_order(False))
    to_config = Scenario().frame().title().press("down", times=order.index("title_config")).press("confirm")
    sc = _screen("32-config", to_config.expect("config"))
    config(sc, b, first_boot(b), 0)
    out.append(sc)
    found = choices(package)
    for name, pick in (
        ("33-choice", [c for c in found if not c.plate]),
        ("34-choice-kohd", [c for c in found if c.plate]),
    ):
        if not pick:
            raise art.ArtError(f"the package holds no choice for {name}")
        sc = _screen(name, Scenario().backdrop(0).frame("session").choice(pick[0]).expect("none"))
        sc.backdrop(scene)
        choice(package, sc, pick[0])
        _hint(sc, b, gf.TEXT_UI_IDS_HINT_CHOICE)
        out.append(sc)
    no = 1  # the question opens on No (ui.c ask)
    menu = Scenario().backdrop(0).frame("session", "save_ok", "load_ok").press("start")
    up = len(menu_order) - menu_order.index("menu_title")  # up from the first wraps round to the last
    sc = _screen("35-confirm-title", menu.press("up", times=up).press("confirm").expect("confirm"))
    sc.backdrop(scene)
    panel(sc, b, menu_order, menu_order.index("menu_title"), menu_able(True, True, menu_order))
    ask(sc, b, gf.TEXT_UI_IDS_ASK_TITLE, no)
    out.append(sc)
    if "title_exit" in order:  # the title's Exit and its question, where the package offers it
        up = len(order) - order.index("title_exit")
        sc = _screen("35-confirm-exit",
                     Scenario().frame().title().press("up", times=up).press("confirm").expect("confirm"))  # fmt: skip
        panel(sc, b, order, order.index("title_exit"), [True] * len(order))
        ask(sc, b, gf.TEXT_UI_IDS_ASK_EXIT, no)
        out.append(sc)
    for name, presses, screen, loading in (
        ("36-save", (), "save", False),
        ("36-save-ask", ("confirm",), "confirm", False),  # Confirm on a slot that holds a save: the question
        ("36-load", ("triangle",), "save", True),  # the triangle: loading
    ):
        scenario, lines = _saving(b)
        for button in presses:
            scenario.press(button)
        sc = _screen(name, scenario.expect(screen).slots())
        sc.backdrop(scene)
        sc.slots = (0, 1)
        save(sc, b, SaveState(loading, True, 0, 0, frozenset(sc.slots), scene, lines))
        if screen == "confirm":
            ask(sc, b, gf.TEXT_UI_IDS_ASK_OVERWRITE, no)
        out.append(sc)
    return out
