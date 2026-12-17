# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/formats.toml `[text.ui]` (the interface text block), ui.md section 2, engine/src/ui/ui.h
# `us_ui_text_t`, spec/errors.toml (the messages), text.md section 3 (the layout's lines), rulings LR-7 item 4, LR-28.
"""The interface text block (formats.toml `[text.ui]`; rulings LR-7 item 4, LR-28): the runtime's own texts, which
`ui` names by id (`us_ui_text_t`), laid out into pages of glyph records and encoded as a block of `[unit.block]`'s
layout holding only pages (style 3) and their glyphs: the text-class pack's one asset (`pack`).

- The texts are ours, in English (`LABELS`; provisional until the owner's look at the Stage 3 slice, as every
  interface text is): the menus', the config's, the notices' and the error screen's labels, each laid out on one line
  of the choice window's text area (`runtime.text.params.window.choice`); the 16 hex digits 0-9, a-f, one glyph each at
  the area's left edge; each error's message (spec/errors.toml, our words) in the error screen's message area
  (`runtime.ui.params.error` `text_w`, `text_h`, `lines`) at id `errors + 2 (16 family + n)`; the voice mute table's
  characters' names (`names`, in `[script.character]` order) from id `characters`, each on one line. A text that names
  the confirm button (`{confirm}`: the errors' that do, `quit`, `retry`) has two layouts: the id with the circle as the
  confirm button, the id after it with the cross (C-23: never hard-coded in the runtime); any other error's message
  takes both ids alike. An id with no text is a page of no glyphs.
- A line is laid out as the layout pass lays a line (`ir.linebreak`: the faces' advances and kerning, the line moved
  right by its first glyph's ink left of the pen, the pitch of the area's lines, each glyph at whole pixels with the
  spaces before it counted in its flags); a message breaks into lines at spaces; a label or a message that does not fit
  its area fails the build (`UiTextError`), and every page passes INV-CONV-3 (`ir.layout.check_page`)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from functools import cache

from ..common import ConverterError
from ..gen import errors as ge
from ..gen import formats as gf
from ..gen import params
from ..gen import vram as gv
from ..ir import layout
from ..ir import linebreak as lb
from ..ir import model as ir
from ..ir.target import Face, Size, TargetFacts
from ..ir.text import Text
from . import bytecode as bc

CONFIRM = "{confirm}"
CANCEL = "{cancel}"  # the other button: the cross where the circle confirms (the id's layout), the circle otherwise
BUTTONS = (
    chr(0x25CB),
    chr(0x00D7),
)  # the confirm button's glyph: the circle (the id's layout), the cross (the next id's)
TRIANGLE = chr(0x25B3)  # the triangle button
DIGITS = "0123456789abcdef"
SIZE: Size = "body"
LABELS: Mapping[str, str] = {  # our words, provisional (see the module text), by `[text.ui] ids` name
    "new_game": "New Game",
    "continue": "Continue",
    "load": "Load",
    "hide_window": "Hide Window",
    "config": "Config",
    "save": "Save",
    "quick_save": "Quick Save",
    "quick_load": "Quick Load",
    "last_choice": "Back to the Last Choice",
    "backlog": "Backlog",
    "auto": "Auto",
    "skip": "Skip",
    "title": "Title Screen",
    "text_speed": "Text Speed",
    "auto_wait": "Auto Wait",
    "skip_unread": "Skip Unread Text",
    "effects": "Screen Effects",
    "music": "Music",
    "se": "Sound Effects",
    "voice": "Voices",
    "on": "On",
    "off": "Off",
    "saving": "Saving…",
    "loading": "Loading…",
    "code": "Code",
    "site": "Site",
    "quit": f"Press {CONFIRM} to quit.",
    "retry": f"Press {CONFIRM} to retry.",
    "window": "Window Transparency",
    "extra": "Extra Chapter",  # the title's extra chapter (ruling LR-210): our label on its button (ruling LR-261)
    "exit": "Exit",
    "hint_menu": f"{CONFIRM} Select   {CANCEL} Back",
    "hint_choice": f"{CONFIRM} Choose",
    "hint_config": f"{CONFIRM} Change   {CANCEL} Back",
    # the backlog: the copy replays a line's voices where it is clicked (3bff02683e192e35:147-173)
    "hint_backlog": f"{CONFIRM} Voice   L R Page   {CANCEL} Back",
    # the save screen (the owner's decision of 2026-12-12: the copy's), one hint a row under its panel: Confirm saves or
    # loads, the triangle switches between saving and loading (the copy's button at 449, 884), L and R the pages
    "hint_save": f"{CONFIRM} Save",
    "hint_load": f"{CONFIRM} Load",
    "hint_to_load": f"{TRIANGLE} To Load",
    "hint_to_save": f"{TRIANGLE} To Save",
    "hint_back": f"{CANCEL} Back",
    "hint_page": "L R Page",
    "ask_overwrite": "Overwrite this save?",
    # a date's marks: the copy's form YYYY/MM/DD  hh:mm:ss (a34e400c5c19a32d:236), an empty slot's dashes (:239)
    "slash": "/",
    "colon": ":",
    "dash": "-",
    # the gallery (ui.md section 2 Gallery): the provisional labels of the title's Extra button and its column (the
    # copy's buttons carry their own), the hints of its pages and its music room
    "gallery": "Extra",
    "cg": "CG",
    "replay": "Scene Replay",
    "music_room": "Music",
    "back": "Back",
    "hint_gallery": f"{CONFIRM} View   L R Page   {CANCEL} Back",
    "hint_replay": f"{CONFIRM} Replay   L R Page   {CANCEL} Back",
    "hint_music": f"{CONFIRM} Play   {CANCEL} Back",
    "yes": "Yes",  # the question before leaving (ruling LR-286 (a)): its buttons and its lines
    "no": "No",
    "ask_title": "Return to the title screen?",
    "ask_exit": "Quit the game?",
    "voice_stop": "Stop Voice on Advance",  # the config's rows of the copy's the port takes now (ruling LR-286 (c))
    "skip_after_choice": "Skip After Choices",
    "auto_after_choice": "Auto After Choices",
    "master": "Master Volume",
}
# Our words drawn into the JP copy's config art where its pictures carry Japanese (ruling LR-330; `psp.uimenu`, by the
# profile's `interface.CONFIG_LABELS` and `CONFIG_VALUES` keys): its rows' labels, the sliders' ends, the choices'
# values (by their meaning in the copy's programs: the first value of skip, auto and voice keeps going, the second
# stops)
CONFIG_LABELS: Mapping[str, str] = {
    "window": "Window",
    "text_speed": "Text Speed",
    "auto_wait": "Auto Speed",
    "skip_unread": "Skip",
    "skip_after_choice": "Skip After Choices",
    "auto_after_choice": "Auto After Choices",
    "effects": "Screen Effects",
    "voice_stop": "Voice on Advance",
    "master": "Master Volume",
    "music": "Music",
    "se": "Sound Effects",
    "voice": "Voice",
    "speakers": "Character Voices",
    "speakers_note": "Press to switch on/off",
    "opaque": "Opaque",
    "min": "Min",
    "max": "Max",
    "others": "Others",
}
CONFIG_VALUES: Mapping[str, str] = {
    "read_only": "Read Only",
    "all": "All",
    "keep": "Continue",
    "stop": "Stop",
    "off": "Off",
    "on": "On",
}
TEXTS = "texts:text:"  # the block's identity: the text class's one asset (`pack`)


class UiTextError(ConverterError):
    """An interface text that does not fit its area, or a label id the format lacks."""


@cache
def error_area() -> lb.Window:
    """The error screen's message area (`runtime.ui.params.error`, spec/modules.toml) as a layout window."""
    p = params
    return lb.Window(
        "error", p.RUNTIME_UI_PARAMS_ERROR_TEXT_W, p.RUNTIME_UI_PARAMS_ERROR_TEXT_H, p.RUNTIME_UI_PARAMS_ERROR_LINES
    )


@cache
def list_rows() -> int:
    """The buttons a ui list shows at once, scrolling the rest (engine/src/ui/ui_list.c us_ui_list_rows): a button is
    the choice window's text area (`runtime.text.params.window.choice`) with the frame's margins above and below, the
    buttons `gap` apart, as many as fit the screen's height within the list's margins (`runtime.ui.params.choice`)."""
    gap = params.RUNTIME_UI_PARAMS_CHOICE_GAP
    step = lb.WINDOWS["choice"].height + 2 * params.RUNTIME_UI_PARAMS_CHOICE_FRAME_PAD_Y + gap
    return (gv.SCREEN[1] - 2 * params.RUNTIME_UI_PARAMS_CHOICE_MARGIN + gap) // step


def texts(names: Sequence[str], saves: Sequence[str] = ()) -> dict[int, tuple[str, lb.Window]]:
    """Every interface text by id with the area it is laid out in (see the module text), the two layouts of a text
    naming the confirm button resolved; the save strings (`saves`, in [text.strings] order) after the characters'."""
    line = lb.WINDOWS["choice"]
    out: dict[int, tuple[str, lb.Window]] = {}

    def put(i: int, text: str, w: lb.Window, two: bool) -> None:
        if two or CONFIRM in text:
            out[i] = (text.replace(CONFIRM, BUTTONS[0]).replace(CANCEL, BUTTONS[1]), w)
            out[i + 1] = (text.replace(CONFIRM, BUTTONS[1]).replace(CANCEL, BUTTONS[0]), w)
        else:
            out[i] = (text, w)

    for name, text in LABELS.items():
        i = getattr(gf, f"TEXT_UI_IDS_{name.upper()}", None)
        if not isinstance(i, int):
            raise UiTextError(f"interface text {name!r} has no id in formats.toml [text.ui]")
        put(i, text, line, name in gf.TEXT_UI_TWO_LAYOUTS)
    for k, d in enumerate(DIGITS):
        out[gf.TEXT_UI_DIGITS + k] = (d, line)
    for info in ge.ERRORS.values():
        f = ge.FAMILIES[info.family]
        put(gf.TEXT_UI_ERRORS + 2 * (16 * f + info.n), info.message, error_area(), True)
    for k, name in enumerate(names):
        out[gf.TEXT_UI_CHARACTERS + k] = (name, line)
    for k, text in enumerate(saves):
        out[gf.TEXT_UI_CHARACTERS + len(names) + k] = (text, save_line())
    return out


# the save screen's hints: one a row under its panel, from the panel's left edge (ui_save.c), so flush left; the CG
# pages' at the screen's top left (ui_gallery.c: its grid fills the screen's height)
SAVE_HINTS = frozenset(
    {"hint_save", "hint_load", "hint_to_load", "hint_to_save", "hint_back", "hint_page", "hint_gallery"}
)


def right_aligned() -> frozenset[int]:
    """The ids laid out flush right in their area (the PSP buttons' hints, drawn at the screen's right edge: ruling
    LR-261, but for the save screen's), both layouts of each."""
    names = [n for n in LABELS if n.startswith("hint_") and n not in SAVE_HINTS]
    return frozenset(getattr(gf, f"TEXT_UI_IDS_{n.upper()}") + k for n in names for k in (0, 1))


def centred() -> frozenset[int]:
    """The ids laid out centred in their area (the questions: ruling LR-286 (a), the save screen's overwrite)."""
    return frozenset(getattr(gf, f"TEXT_UI_IDS_{n.upper()}") for n in ("ask_title", "ask_exit", "ask_overwrite"))


def marks() -> frozenset[int]:
    """The date's marks: each one glyph centred in a digit's cell (`runtime.ui.params.error` digit_pitch)."""
    return frozenset(getattr(gf, f"TEXT_UI_IDS_{n.upper()}") for n in ("slash", "colon", "dash"))


@cache
def save_line() -> lb.Window:
    """The save screen's panel lines (`runtime.ui.params.save`): a save string's area, its rows at the small size."""
    p = params
    rows = p.RUNTIME_UI_PARAMS_SAVE_LINE_ROWS
    return lb.Window("save", p.RUNTIME_UI_PARAMS_SAVE_LINE_W, p.RUNTIME_UI_PARAMS_SAVE_LINE_PITCH * rows, rows)


def _page(facts: TargetFacts, i: int, text: str, w: lb.Window) -> bc.Page:
    """Text `i` laid out in area `w` (see the module text); a hint flush right, a question and a save string centred,
    a date's mark centred in a digit's cell."""
    page = layout.Page(str(i), "choice", "en", ())
    if text:
        t = Text(f"ui:{i}", "ui", "en", "port", (text,), "")
        save = w.style == "save"
        size: Size = "small" if save else SIZE
        rows = lb.rows_of(facts, t, text, size, w)
        if len(rows) > w.lines:
            raise UiTextError(f"interface text {i} takes {len(rows)} lines of its area's {w.lines}")
        face: Face = rows[0].cells[0].face if rows[0].cells else "latin"
        body = facts.line_metrics(face, size)
        pitch = w.pitch * lb.SUBPX
        descent = pitch * body.descent // (body.ascent + body.descent)
        glyphs: list[lb.Glyph] = []
        for r, row in enumerate(rows):
            y = lb.round_px((r + 1) * pitch - descent)
            end = max((c.pen + c.advance for c in row.cells), default=0)
            room = (w.width - 2) * lb.SUBPX - end  # 2 px kept for the ink
            cell = params.RUNTIME_UI_PARAMS_ERROR_DIGIT_PITCH * lb.SUBPX - end
            shift = room if i in right_aligned() else room // 2 if i in centred() or save else 0
            shift = cell // 2 if i in marks() else shift
            spaces = 0
            for c in row.cells:
                if chr(c.cp) == lb.SPACE:
                    spaces += 1
                    continue
                x = lb.round_px(c.pen + shift)
                glyphs.append(lb.Glyph(c.face, c.size, c.cp, x, y, spaces << lb.SPACES_SHIFT))
                spaces = 0
        page = layout.Page(str(i), "choice", "en", tuple(glyphs))
        try:
            layout.check_page(facts, page, w)
        except layout.LayoutError as e:
            raise UiTextError(f"interface text {i}: {e}") from e
    return bc.Page(
        page.id, page.style, page.lang, tuple(bc.Glyph(g.face, g.size, g.cp, g.x, g.y, g.flags) for g in page.glyphs)
    )


def pages(facts: TargetFacts, names: Sequence[str], saves: Sequence[str] = ()) -> tuple[bc.Page, ...]:
    """The block's pages in id order (see the module text): ids `0` to the save strings' last, an id with no text a
    page of no glyphs."""
    got = texts(names, saves)
    end = max(gf.TEXT_UI_CHARACTERS + len(names) + len(saves), max(got) + 1)
    return tuple(_page(facts, i, *got.get(i, ("", lb.WINDOWS["choice"]))) for i in range(end))


def block(ui_pages: Sequence[bc.Page], glyph: Callable[[Face, Size, int], int]) -> bytes:
    """The interface text block of `ui_pages` (`glyph`: the font pack's glyph id): a block of no code, sites, seen rows,
    runs, asset keys, pairs or variants."""
    empty = ir.Unit("texts", "0" * 16, ())

    def none(_: str) -> int:
        raise UiTextError("the interface text block names no asset, unit or curve")

    return bc.block(empty, ui_pages, bc.Resolver(none, none, none, glyph)).data
