# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: ui.md section 2 (the menus' art), spec/formats.toml [ui.art] and [ui.gallery], the owner's
# decision of 2026-12-17 (ruling LR-356: the menus' buttons moved where he places them on the menu-review page).
"""The owner's places of the menus' buttons (ruling LR-356): per conversion source (`SOURCES`: the full set's menus
from the JP copy, the EN-only mode's from the EN copy) and per menu screen (`SCREENS`) an offset of the screen's
whole group of buttons and an offset of single buttons, in screen px, added to the places the converter's menu
placement gives them (`cli.menuart`: its art items and the gallery's entries' places alike, so the cursor's button
and the drawn one move together). The game profile's table `menu_offsets.json` (numbers and our identifiers only:
the screens' names, the [ui.art] roles' names, a widget's setting, value, page, row or slot number), written by the
menu-review page (`cli.menureview`), validated first (`problems`) and atomic.

A column screen (`Screen.column`: the title, the column Extra opens, the in-game menu) is drawn by the runtime as a
column, the first button's place and an even step from the second's on (ui_panel.c art_prims): its group moves either
way, a single button only sideways. `check` is the conversion's check of the offsets against the buttons as placed
before them: a button they move must stay on the screen (its whole rectangle, as the runtime draws it), and two
buttons of a screen whose places they move apart or together must not overlap (their pictures' opaque boxes)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..common import ConverterError, JsonObject, JsonValue
from ..gen import formats as gf
from ..gen.vram import SCREEN

W, H = SCREEN
FORMAT = "utsusemi-menu-offsets/1"
APPLIED_FORMAT = "utsusemi-menu-offsets-applied/1"  # the offsets a conversion applied (its <out>/ir/menu_offsets.json)
TABLE = "menu_offsets.json"
SOURCES = ("jp", "en")  # the full set's menus (the JP copy's), the EN-only mode's (the EN copy's)
OFFSET_MAX = max(W, H)  # an offset's magnitude, px: never more than the screen's size
ARG_MAX = 255  # a key's numbers (a setting, value, page, row, speaker or slot)
ROLES = frozenset(k[len("UI_ART_ROLES_") :].lower() for k in vars(gf) if k.startswith("UI_ART_ROLES_"))


class MenuPosError(ConverterError):
    """An offsets table that is not one, or offsets that move a button off the screen or over another."""


@dataclass(frozen=True)
class Screen:
    """A menu screen: its name, whether the runtime draws it as a column, its buttons' roles (a slot role: a
    [ui.gallery] entry's place by its slot, not an art item) and the roles drawn under them."""

    name: str
    column: bool
    roles: tuple[str, ...]
    under: tuple[str, ...]


SCREENS = (
    Screen(
        "title",
        True,
        (
            "title_new_game",
            "title_continue",
            "title_load",
            "title_extra",
            "title_gallery",
            "title_config",
            "title_exit",
        ),
        ("title_bg",),
    ),
    Screen("title_extra", True, ("title_cg", "title_replay", "title_music", "title_back"), ("title_bg",)),
    Screen(
        "menu",
        True,
        (
            "menu_save",
            "menu_load",
            "menu_quick_save",
            "menu_quick_load",
            "menu_last_choice",
            "menu_backlog",
            "menu_auto",
            "menu_skip",
            "menu_config",
            "menu_hide",
            "menu_title",
            "menu_exit",
        ),
        (),
    ),
    Screen("confirm", False, ("confirm_yes", "confirm_no"), ()),
    Screen("config", False, ("config_choice", "config_slider", "config_voice"), ("config_bg",)),
    Screen("save", False, ("save_tab", "save_slot", "save_panel"), ("save_bg",)),
    Screen("gallery", False, ("gallery_tab", "gallery_slot"), ("gallery_bg",)),
    Screen("replay", False, ("replay_tab", "replay_slot"), ("replay_bg",)),
    Screen("music", False, ("music_list",), ("music_bg",)),
)
BY_NAME = {s.name: s for s in SCREENS}
SLOT_ROLES = ("gallery_slot", "replay_slot")  # the CG pages' and the scene replay's entries' places by slot
ARG0 = frozenset({"config_choice", "config_slider", "config_voice", "save_tab", "save_slot", "gallery_tab",
                  "replay_tab", *SLOT_ROLES})  # fmt: skip
ARG1 = frozenset({"config_choice"})  # a choice's button: its setting and its value
# the buttons the owner may leave out (ruling LR-360): the title's and the in-game menu's Exit, each its column's last
# (the PSP's HOME menu leaves the game; the runtime offers an Exit only where the art holds it: ui_panel.c there())
REMOVABLE = ("title_exit", "menu_exit")
SCREEN_OF = {r: s for s in SCREENS for r in s.roles}
KEY = re.compile(r"^([a-z_]{1,24})(?::([0-9]{1,3}))?(?::([0-9]{1,3}))?$")
if not {r for s in SCREENS for r in (*s.roles, *s.under)} - set(SLOT_ROLES) <= ROLES:
    raise ConverterError("menupos.SCREENS names a role spec/formats.toml [ui.art] roles has not")

Offset = tuple[int, int]
Box = tuple[int, int, int, int]  # x0, y0, x1, y1


def key(role: str, arg0: int = 0, arg1: int = 0) -> str:
    """A button's key: its role, with its setting, speaker, page, row or slot (`ARG0`) and a choice's value (`ARG1`)."""
    if role in ARG1:
        return f"{role}:{arg0}:{arg1}"
    return f"{role}:{arg0}" if role in ARG0 else role


def role_of(k: str) -> str | None:
    """The role of a well-formed key (None: not a key)."""
    m = KEY.match(k)
    if m is None:
        return None
    role, a0, a1 = m.group(1), m.group(2), m.group(3)
    want = 2 if role in ARG1 else 1 if role in ARG0 else 0
    if role not in SCREEN_OF or (a0 is not None) + (a1 is not None) != want:
        return None
    if any(a is not None and int(a) > ARG_MAX for a in (a0, a1)):
        return None
    return role


@dataclass(frozen=True)
class Move:
    """A screen's offsets: its group's, every button's of it; each button's own (by key) on top."""

    group: Offset = (0, 0)
    buttons: Mapping[str, Offset] = field(default_factory=dict)
    removed: frozenset[str] = frozenset()  # the screen's buttons left out (`REMOVABLE`'s)

    def of(self, k: str) -> Offset:
        b = self.buttons.get(k, (0, 0))
        return self.group[0] + b[0], self.group[1] + b[1]


Offsets = Mapping[str, Move]  # one source's, by screen name
NONE: Offsets = {}


def offset(offsets: Offsets, k: str) -> Offset:
    """The offset of the button of key `k` (its screen's group's and its own)."""
    role = role_of(k)
    s = SCREEN_OF.get(role) if role is not None else None
    if s is None or s.name not in offsets:
        return 0, 0
    return offsets[s.name].of(k)


# ---- the table ----------------------------------------------------------------------------------------------------


def _pair(v: object) -> bool:
    return isinstance(v, list) and len(v) == 2 and all(type(x) is int and -OFFSET_MAX <= x <= OFFSET_MAX for x in v)


def problems(doc: object) -> list[str]:
    """Errors of a menu_offsets.json document (empty: valid): its format; per source (`SOURCES`) per screen
    (`SCREENS`) an optional group's offset and optional buttons' offsets by key (`key`: a role of that screen), each
    a pair of whole numbers within +-OFFSET_MAX and not zero (the table holds what was moved); a column screen's
    button moved sideways only; an optional list of the screen's buttons left out, each of `REMOVABLE`, sorted, once."""
    if not isinstance(doc, dict):
        return ["not an object"]
    bad = []
    if doc.get("format") != FORMAT:
        bad.append(f"format: not {FORMAT}")
    sources = doc.get("sources")
    if set(doc) != {"format", "sources"} or not isinstance(sources, dict):
        return [*bad, "fields: not exactly format and sources"]
    for src, screens in sources.items():
        if src not in SOURCES or not isinstance(screens, dict):
            bad.append(f"sources: {str(src)[:24]!r} is not one of {', '.join(SOURCES)} with its screens")
            continue
        for name, m in screens.items():
            at = f"{src}.{str(name)[:24]}"
            s = BY_NAME.get(name)
            if s is None or not isinstance(m, dict) or not m or not set(m) <= {"group", "buttons", "removed"}:
                bad.append(f"{at}: not a screen's group, buttons and buttons left out")
                continue
            gone = m.get("removed", [])
            if (
                not isinstance(gone, list)
                or ("removed" in m and not gone)
                or gone != sorted(set(gone))
                or any(k not in REMOVABLE or SCREEN_OF[k] is not s for k in gone)
            ):
                bad.append(f"{at}.removed: not the screen's buttons that may be left out ({', '.join(REMOVABLE)})")
            if "group" in m and (not _pair(m["group"]) or m["group"] == [0, 0]):
                bad.append(f"{at}.group: not a moved offset (two whole numbers within {OFFSET_MAX}, not both 0)")
            buttons = m.get("buttons", {})
            if not isinstance(buttons, dict) or ("buttons" in m and not buttons):
                bad.append(f"{at}.buttons: not buttons' offsets by key")
                continue
            for k, v in buttons.items():
                role = role_of(k) if isinstance(k, str) else None
                if role is None or SCREEN_OF[role] is not s:
                    bad.append(f"{at}: {str(k)[:32]!r} is not a button key of the screen")
                elif not _pair(v) or v == [0, 0]:
                    bad.append(f"{at}.{k}: not a moved offset (two whole numbers within {OFFSET_MAX}, not both 0)")
                elif s.column and v[1] != 0:
                    bad.append(f"{at}.{k}: a column's button moves sideways only (the runtime draws its column at an "
                               "even step; its group moves either way)")  # fmt: skip
    return bad


def _offset(v: Sequence[int]) -> Offset:
    return int(v[0]), int(v[1])


def from_doc(doc: Mapping[str, Any]) -> dict[str, dict[str, Move]]:
    """A valid table's offsets by source and screen."""
    out: dict[str, dict[str, Move]] = {}
    for src, screens in doc["sources"].items():
        out[src] = {
            name: Move(
                _offset(m.get("group", (0, 0))),
                {k: _offset(v) for k, v in m.get("buttons", {}).items()},
                frozenset(m.get("removed", ())),
            )
            for name, m in screens.items()
        }
    return out


def document(by_source: Mapping[str, Offsets]) -> JsonObject:
    """The table of `by_source`: only what was moved or left out (a zero offset, a screen or a source with none
    omitted), in the screens' and keys' order."""
    sources: JsonObject = {}
    for src in SOURCES:
        screens: JsonObject = {}
        for s in SCREENS:
            m = by_source.get(src, {}).get(s.name)
            if m is None:
                continue
            entry: JsonObject = {}
            if tuple(m.group) != (0, 0):
                entry["group"] = [int(m.group[0]), int(m.group[1])]
            buttons: JsonObject = {
                k: [int(v[0]), int(v[1])] for k, v in sorted(m.buttons.items()) if tuple(v) != (0, 0)
            }
            if buttons:
                entry["buttons"] = buttons
            if m.removed:
                entry["removed"] = list[JsonValue](sorted(m.removed))
            if entry:
                screens[s.name] = entry
        if screens:
            sources[src] = screens
    return {"format": FORMAT, "sources": sources}


def read(root: Path) -> dict[str, dict[str, Move]]:
    """The profile's offsets by source (empty: no table, nothing moved); a table that is not one fails."""
    p = root / TABLE
    if not p.is_file():
        return {}
    doc = json.loads(p.read_text(encoding="ascii"))
    bad = problems(doc)
    if bad:
        raise MenuPosError(f"{TABLE} is not a menu offsets table: {bad[:3]}")
    return from_doc(doc)


def dumps(doc: JsonObject) -> str:
    return json.dumps(doc, indent=1) + "\n"


def write(root: Path, by_source: Mapping[str, Offsets]) -> JsonObject:
    """The table, validated, written atomically (a temporary file beside it renamed over it); its document."""
    doc = document(by_source)
    bad = problems(doc)
    if bad:
        raise MenuPosError(f"{TABLE}: refused, {bad[:3]}")
    p = root / TABLE
    part = p.with_name(TABLE + ".part")
    part.write_text(dumps(doc), encoding="ascii")
    part.replace(p)
    return doc


def applied(source: str, offsets: Offsets) -> JsonObject:
    """The record of the offsets a conversion applied (its source's), for the review page's base places."""
    screens = document({source: offsets})["sources"]
    assert isinstance(screens, dict)
    got: JsonValue = screens.get(source, {})
    return {"format": APPLIED_FORMAT, "source": source, "screens": got}


def read_applied(path: Path) -> tuple[str, dict[str, Move]] | None:
    """A conversion's record (`applied`): its source and offsets (None: no record, a package made before them)."""
    if not path.is_file():
        return None
    doc = json.loads(path.read_text(encoding="ascii"))
    if not isinstance(doc, dict) or doc.get("format") != APPLIED_FORMAT or doc.get("source") not in SOURCES:
        raise MenuPosError(f"{path.name} is not a record of applied menu offsets")
    src = str(doc["source"])
    table = {"format": FORMAT, "sources": {src: doc["screens"]} if doc["screens"] else {}}
    bad = problems(table)
    if bad:
        raise MenuPosError(f"{path.name}: {bad[:3]}")
    return src, from_doc(table).get(src, {})


# ---- the check ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Button:
    """A button as placed before the offsets: its screen, key, rectangle on the screen (as the runtime draws it: a
    slider's every square) and its pictures' opaque box (relative to its rectangle's top-left; None: no pixel)."""

    screen: str
    key: str
    x: int
    y: int
    w: int
    h: int
    box: Box | None


def moved(b: Button, offsets: Offsets) -> Button:
    dx, dy = offset(offsets, b.key)
    return Button(b.screen, b.key, b.x + dx, b.y + dy, b.w, b.h, b.box)


def _opaque(b: Button) -> Box | None:
    return None if b.box is None else (b.x + b.box[0], b.y + b.box[1], b.x + b.box[2], b.y + b.box[3])


def removed(offsets: Offsets, screen: str) -> frozenset[str]:
    """The keys of screen `screen`'s buttons the offsets leave out."""
    m = offsets.get(screen)
    return m.removed if m is not None else frozenset()


def check(buttons: Sequence[Button], offsets: Offsets) -> list[str]:
    """The offsets' problems on `buttons` (placed before them; empty: none), those they leave out left out: a button
    they move whose rectangle leaves the screen, two buttons of a screen whose places they change against each other
    with their opaque boxes overlapping."""
    bad = []
    by_screen: dict[str, list[Button]] = {}
    for b in buttons:
        if b.key not in removed(offsets, b.screen):
            by_screen.setdefault(b.screen, []).append(b)
    for name, bs in by_screen.items():
        for b in bs:
            m = moved(b, offsets)
            if (m.x, m.y) != (b.x, b.y) and (m.x < 0 or m.y < 0 or m.x + m.w > W or m.y + m.h > H):
                bad.append(f"menu {name}: {b.key} at ({m.x}, {m.y}) {m.w} x {m.h} leaves the {W} x {H} screen")
        for i, a in enumerate(bs):
            for b in bs[i + 1 :]:
                if offset(offsets, a.key) == offset(offsets, b.key):
                    continue  # placed against each other as before
                p, q = _opaque(moved(a, offsets)), _opaque(moved(b, offsets))
                if p is not None and q is not None and p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3]:
                    bad.append(f"menu {name}: {a.key} over {b.key}")
    return bad
