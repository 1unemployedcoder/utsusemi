# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The copies' own interface art the port carries (ui.md section 2): the English copy's (PLAN Stage 4, the owner's
decision of 2026-12-07: the interface taken from the Steam version, relaid for 480x272 and the PSP's buttons), its menus
the EN-only mode's; the JP HD copy's menus the full set's (the owner's decision of 2026-12-16, rulings LR-330, LR-336:
their section `JP_`). Read from the EN
copy's system programs as its census decompiles them (game behaviour, not GPL code; cited as `<program hash>:<line>`,
the FNV-1a 64 of the program's file name, lines of the EN copy's census files: the JP copy holds programs of the same
names whose window code differs, its HD window being another layout) and measured on the decoded pictures (sizes, rows):
identifiers, hashes and coordinates only, never a name or a picture.

The message window: the system graphics loader puts three pictures of the system archive at bitmap slots 1024 to 1026
(86d9900af0b5c98f:36-38): the button bar (the mouse's icons under the window; the port has no mouse bar), the ADV frame
and the NVL backdrop. The window manager creates the ADV window 1204 x 283 at (38, 610) of the 1280 x 960 screen with
its text area at (64, 56) in it, 5 rows of 40 px, and the NVL window at (0, 0) with its text area at (92, 60), 19 rows
(d280d81e18d7f219:14-47); its frame is a copy of the ADV picture (or the NVL one, blitted at its origin) drawn at the
player's transparency level (9 - v) x 256 / 9 (:109-132), so the frame's level is the setting's, as runtime.text.params
window_transparency_* say. The speaker's name is drawn on the frame itself at (64, 12), in a 38 px face over a 578 x 46
area (d280d81e18d7f219:118-119; the message program a99abe5292620a89:49-56): the copy's name plate is the frame's name
row, not a picture of its own. The text is black (the text style's colour, 0, set at a new session:
18dafea23bd409cb:189, 214) with a white edge (the style's edge colour 0xffffff and its edge switches,
18dafea23bd409cb:185-188; drawn by a99abe5292620a89:52, d280d81e18d7f219:88).

The pieces' rows: a band is relaid at the frame's width scale (the art keeps its proportions there) except one smooth
band, which takes the rest of the piece's height (measured on the decoded pictures, row to row: the ADV frame's rows 60
to 180 change by at most 0.6 grey levels a row, a gradient; the NVL backdrop's rows 96 to 370 are identical)."""

from __future__ import annotations

from dataclasses import dataclass

# the system archive the loader names (86d9900af0b5c98f:36), as its name's FNV-1a 64
SYSTEM_ARCHIVE = "87fc31b1bed43bdb"

# The choices the owner had cropped as the menus' backgrounds are instead of moved into the screen (PLAN.md, his
# decision of 2026-12-13 on the 60-option grid: the same option sixty times over the copy's whole screen, no effect on
# the story; ruling LR-322): each by its scenario file's FNV-1a 64 (of the lower-case name) and the choice command's
# offset. The placement check holds the crop only while the options stay the same and the result unobserved
# (`cli.placement`). By the copy lowered (`bgi.copyset`, ruling LR-336): the EN copy, which the Steam mode lowers, draws
# that choice (its file's one choice command) without option pictures (its conversion's placement check, 2026-12-17:
# the site names no choice drawn with pictures), so there is nothing of it to crop.
CROPPED_CHOICES = {
    "jp": frozenset({(0x2269F56DE7C8D3FC, 0x11CD4)}),
    "en": frozenset[tuple[int, int]](),
}


@dataclass(frozen=True)
class Piece:
    """One interface picture of the EN copy: its entry's name hash in SYSTEM_ARCHIVE, the rectangle of it the original
    shows (x, y, w, h in its pixels), and the band of rows (start, end, in the rectangle) that stretches; `cite` is the
    evidence."""

    name: str
    rect: tuple[int, int, int, int]
    stretch: tuple[int, int]
    cite: str
    text: tuple[int, int] = (0xFF000000, 0xFFFFFFFF)  # the window's text over it: colour, shadow (straight 0xAABBGGRR)


PIECES = {
    # the ADV frame (slot 1025, 86d9900af0b5c98f:37): 1204 x 283, all of it the window (d280d81e18d7f219:111-114)
    "adv_frame": Piece(
        "8845d23370e7d8c9", (0, 0, 1204, 283), (60, 180), "86d9900af0b5c98f:37, d280d81e18d7f219:111-120"
    ),
    # the NVL backdrop (slot 1026, 86d9900af0b5c98f:38): 1280 x 960, its opaque box (48, 40)-(1232, 856) the window
    # (d280d81e18d7f219:123-130; the box measured: no pixel with alpha outside it)
    "nvl_frame": Piece(
        "7f9c37336bffa3be", (48, 40, 1184, 816), (56, 330), "86d9900af0b5c98f:38, d280d81e18d7f219:123-130"
    ),
}


# ---- the menus' art (ui.md section 2; the owner's decisions of 2026-12-12, ruling LR-261) ----------------------------
# Every picture of the system archive by its name's hash, every place in the copy's 1280 x 960 screen, read from its
# system programs as the census decompiles them. A strip of `states` states side by side is cut by width (the loader's
# sub_119e, 86d9900af0b5c98f:275-285): as shown, under the cursor, pressed.


@dataclass(frozen=True)
class Strip:
    """A picture of `states` states side by side, its name's hash."""

    name: str
    states: int


# The title (01b1723b5f91e89c): its background, sprintf'd from :103 with the cleared flag 0 (:104-106), and its buttons,
# 80 px apart in a column at x 416 from y 498 (:333-446; the loader's 1792 + 1 .. + 28 slots, 86d9900af0b5c98f:180-188):
# new game, load, config, exit as the port's title takes them, every one of the ten a sibling of the plate our extra
# chapter's button is drawn on.
TITLE_BACKGROUND = "82542b4374857e59"
TITLE_BUTTONS = {
    "title_new_game": Strip("bdbc7969aa4f677f", 3),
    "title_load": Strip("b4a65e69a50b3a14", 3),
    "title_config": Strip("c51fb469ae2236ca", 3),
    "title_exit": Strip("99d04d69959a3d73", 3),
}
TITLE_SIBLINGS = (
    "bdbc7969aa4f677f", "b4a65e69a50b3a14", "ce364f69b3673db5", "c51fb469ae2236ca", "99d04d69959a3d73",
    "b071f534653371fc", "b98830346a77d5c7", "c231cb346f600ad2", "cb48063474a46e9d", "8dcc49345193e410",
)  # fmt: skip
TITLE_COLUMN = (416, 498, 80)  # x, the first button's y, the step
# the logo's box in the background (x0, y0, x1, y1 past the last), measured on the copy: every strong edge above the
# copyright line lies in it (the rest is a smooth ramp)
TITLE_LOGO = (195, 148, 1088, 394)
# the game's name as the PSP shows it (the program's title and the saves': the owner's request of 2026-12-19)
GAME_TITLE = "Subarashiki Hibi ~Furenzoku Sonzai~"

# The in-game menu (e3dd504bb9e48c4b:598-813): three strips of the whole screen, as shown, under the cursor and pressed
# (86d9900af0b5c98f:64-74), each holding the column's ten buttons, 388 x 80 from y 38 at x 0, in the order the menu
# shows them (:711-812): save, load, backlog, auto, skip, config, the scene jump (no port item: ruling LR-261), hide the
# window, title, exit (their actions :649 and :282-429).
MENU_STRIPS = ("dbaa112a7192a790", "dbaa122a7192a943", "dbaa132a7192aaf6")
MENU_ROW = (0, 38, 388, 80)  # x, the first row's y, a row's width and height (its step)
MENU_ROWS = {"menu_save": 0, "menu_load": 1, "menu_backlog": 2, "menu_auto": 3, "menu_skip": 4, "menu_config": 5,
             "menu_hide": 7, "menu_title": 8, "menu_exit": 9}  # fmt: skip

# The config (0c1564e2cb5ec77f): its background (the loader's 1152 + 0 with the cleared flag 0, 86d9900af0b5c98f:75-77)
# and its widgets (sub_05d0, :138-420): each choice of two its two buttons (two states: as shown, chosen) at their x on
# its row's y, each slider its squares (1152 + 1, two states: off, on) 34 apart, the nine per-speaker buttons (three
# states: off, on, disabled; :415-419) at 78 + 125k on y 721. A row's setting (:484-588 with the helper
# 1e8e670b4402f093): `None` for the display mode, which the PSP has none of (left out, its rows cut: CONFIG_CUT).
CONFIG_BACKGROUND = "6f94d4379057e842"
CONFIG_CHOICES = {  # row: (setting, the y, (the first value's button: name hash, x), (the second's))
    "display": (None, 168, ("7f47136a234fc22c", 679), ("885d4e6a289425f7", 510)),
    "skip_unread": ("skip_unread", 315, ("9106e96a2d7c5b02", 650), ("9a1d246a32c0becd", 510)),
    "skip_after_choice": ("skip_after_choice", 352, ("5ca0e76a0faf5ac0", 509), ("65b7226a14f3be8b", 604)),
    "auto_after_choice": ("auto_after_choice", 388, ("5ca0e76a0faf5ac0", 509), ("65b7226a14f3be8b", 604)),
    "effects": ("effects", 425, ("7630f86a1e0b94c1", 601), ("6ecdbd6a1a38c576", 510)),
    "voice_stop": ("voice_stop", 462, ("5ca0e76a0faf5ac0", 509), ("65b7226a14f3be8b", 604)),
}
CONFIG_SQUARE = "8ade979f66fa232f"
CONFIG_SLIDERS = {  # row: (setting, x, y, squares)
    "window": ("window", 653, 202, 10),
    "text_speed": ("text_speed", 606, 239, 5),
    "auto_wait": ("auto_wait", 606, 276, 5),
    "master": ("master", 599, 496, 10),
    "music": ("music", 599, 533, 10),
    "se": ("se", 599, 570, 10),
    "voice": ("voice", 599, 607, 10),
}
CONFIG_SQUARE_STEP = 34
# The display mode's rows cut from the background (ruling LR-286 (c): the PSP has no display mode): its label's rows lie
# between 164 and 193, the quiet rows of the label column above them from 150 to 163 and below them from 195 to 205
# (measured on the EN copy's background: rows where no more than a label's edge departs from the row's median); the
# blend runs over 153 to 163 against the rows 42 further down (195 to 205), the rows below moved up by 42.
CONFIG_CUT = (153, 164, 42)
CONFIG_SPEAKERS = ("ae02faca825e5bf2", "b56635ca86312b3d", "9c43a4ca78329c9c", "a559dfca7d770067", "8a16ceca6da931e6",
                   "932d09ca72ed95b1", "799d78ca64923530", "82b3b3ca69d698fb", "f2e252caa94258ea")  # fmt: skip
CONFIG_SPEAKER_ROW = (78, 721, 125)  # x of the first, y, the step

# The save screen (a34e400c5c19a32d; the owner's decision of 2026-12-12: the copy's, not the system's list): its
# background, one for saving and one for loading (its format at :22 with the mode 0 and 1); the eight page tabs (the
# loader's 1280 + 2k, two states: as shown, the page shown; 86d9900af0b5c98f:102-110), each centred in 32 x 32 at
# (868 + 43k, 80) (a34e400c5c19a32d:207-220); the slot row (the loader's 1280 + 29, :118), eight of it at
# (49, 144 + 80k) (:271-272), its date drawn on it (:236-247); the panel (1280 + 28, :117) at (843, 142) of the slot
# under the cursor (:278-281), its snapshot and two lines drawn on it (:249-267).
SAVE_BACKGROUNDS = ("bf91b7f14dae2340", "bf91b8f14dae24f3")  # saving, loading
SAVE_TABS = ("51461a5d6024864a", "5a5cb55d65698d35", "40ccc45d570d8994", "49e2df5d5c51b6ff", "2f0cee5d4ce0f0be",
             "37b6895d51c925c9", "1e93985d43c9f408", "25f6b35d479c8cf3")  # fmt: skip
SAVE_TABS_AT = (868, 43, 80, 32)  # x of the first, the step, y, the square each is centred in
SAVE_ROW = "3eaa79704ded52f0"
SAVE_ROWS_AT = (49, 144, 80)  # x, the first row's y, the step
SAVE_PANEL = "47c0b4705331b6bb"
SAVE_PANEL_AT = (843, 142)

# ---- the menus' art of the full set: the JP HD copy's (ui.md section 2; ruling LR-330, LR-336) ---------------------
# The owner's decision of 2026-12-16: the menus as the JP copy's own system programs draw them (the reference only runs
# those programs), relaid at the game's scale with English where a picture carries Japanese; the full set's (the JP, EN
# and KoHD copies), the EN-only mode keeping the EN copy's above (ruling LR-336). Every picture is an entry of
# SYSTEM_ARCHIVE by its name's hash, every place in the copy's 1280 x 960 screen, read from the JP copy's system
# programs as its census decompiles them (cited `<program hash>:<line>`, lines of the JP copy's census files) or
# measured on its decoded pictures. A strip of states side by side is cut by width (the loader's sub_13d5,
# 86d9900af0b5c98f:292-302).
# A three-state button's states the port shows: as shown, and under the cursor the copy's pressed state: its hover state
# adds a Japanese gloss beside the English word (measured: the hover holds CJK letters the shown and pressed states do
# not), the pressed one is the hover's highlight with the word alone.
JP_BUTTON_SHOWN, JP_BUTTON_CURSOR = 0, 2

# The title (01b1723b5f91e89c): its background 0 (:112-113; 1 and 2 after global flags 103 and 102, :106-109, which the
# port does not draw), its buttons of set 0 (the loader's sub_0ca2 with the background 0, 86d9900af0b5c98f:175-191), in
# a column at x 73 from y 422, 81 apart (sub_0aee, 01b1723b5f91e89c:351-354): new game, load, the extra chapter (shown
# once global flag 101 is set, :105, :383-393), the extra menu (the gallery's, shown once flags 220 or 221 are set,
# :102-104, :395-405), config, exit; its band from row JP_TITLE_BAND of 3/8 (the logo's top at row 42 of the copy's,
# measured: kept whole).
JP_TITLE_BACKGROUND = "82542b4374857e59"
JP_TITLE_BAND = 12
# the logo's box in the background (x0, y0, x1, y1 past the last), measured on the copy by the density of its strong
# edges against the art around it: rows 42 to 288, columns 48 to 656, the last rows rounded up to 300
JP_TITLE_LOGO = (48, 42, 656, 300)
JP_TITLE_BUTTONS = {
    "title_new_game": "bdbc7969aa4f677f",
    "title_load": "b4a65e69a50b3a14",
    "title_extra": "926d326991c7a488",
    "title_gallery": "ce364f69b3673db5",
    "title_config": "c51fb469ae2236ca",
    "title_exit": "99d04d69959a3d73",
}
JP_TITLE_SIBLINGS = (
    "bdbc7969aa4f677f", "b4a65e69a50b3a14", "ce364f69b3673db5", "c51fb469ae2236ca", "99d04d69959a3d73",
    "926d326991c7a488", "074c8d60b605494e", "0ff5a860baeca4d9", "f6d2b760aced7318", "2b38b960caba735a",
)  # fmt: skip
JP_TITLE_COLUMN = (73, 422, 81)  # x, the first button's y, the step

# The in-game menu (e3dd504bb9e48c4b): eleven buttons of three states, each loaded on its own (86d9900af0b5c98f:56-61),
# in a column at x 0 from y 47, 79 apart (sub_1d2e, e3dd504bb9e48c4b:665-806) over the game dimmed by half
# (:587): save, load, quick load (action 9: the load of slot 102 the quick save writes, :258-263 and :412-414), backlog,
# auto, skip, config, the scene jump (no port item: ruling LR-261), hide the window, title, exit.
JP_MENU_BUTTONS = {
    "menu_save": "dbaa112a7192a790",
    "menu_load": "e4c04c2a76d70b5b",
    "menu_quick_load": "90d41d3364c83981",
    "menu_backlog": "f6eca22a815f9c91",
    "menu_auto": "fe4fbd2a8532357c",
    "menu_skip": "edd6672a7c1b38c6",
    "menu_config": "0765f82a8a769947",
    "menu_hide": "223be92a99e75f88",
    "menu_title": "1925ce2a94a3321d",
    "menu_exit": "299f042a9db9f873",
}
JP_MENU_SIBLINGS = (*JP_MENU_BUTTONS.values(), "100f932a8f5ece52")  # the scene jump's too: the plate ours are drawn on
JP_MENU_COLUMN = (0, 47, 79)  # x, the first button's y, the step

# The config (0c1564e2cb5ec77f): its background (86d9900af0b5c98f:65-67) cut to the band from row JP_CONFIG_BAND_ROW
# (its first row, the display mode's at 166 to 195, which the PSP has none of, above the band: ruling LR-286 (c)), its
# widgets at their places (sub_05d0, :138-415): each choice of two its two buttons (two states: as shown, chosen; the
# first the setting's value 0), each slider its squares (two states: off, on) at the copy's ten x, the speakers' buttons
# at 62 + 105k on y 700 (k up to 10, :363-371), whose state the copy picks as 0 disabled, 1 on, 2 off (sub_1719,
# :416-420).
JP_CONFIG_BACKGROUND = "6f94d4379057e842"
JP_CONFIG_BAND_ROW = 197
JP_CONFIG_CHOICES = {  # setting: ((the first value's button: name hash, x, y), (the second's))
    "skip_unread": (("9106e96a2d7c5b02", 689, 306), ("9a1d246a32c0becd", 487, 306)),
    "skip_after_choice": (("5ca0e76a0faf5ac0", 486, 340), ("65b7226a14f3be8b", 602, 341)),
    "auto_after_choice": (("5ca0e76a0faf5ac0", 486, 375), ("65b7226a14f3be8b", 602, 376)),
    "effects": (("7630f86a1e0b94c1", 600, 411), ("6ecdbd6a1a38c576", 488, 410)),
    "voice_stop": (("5ca0e76a0faf5ac0", 486, 445), ("65b7226a14f3be8b", 602, 446)),
}
JP_CONFIG_SQUARE = "8ade979f66fa232f"
JP_CONFIG_SLIDER_XS = (576, 607, 638, 670, 701, 732, 764, 795, 826, 857)  # the squares' x (:192)
JP_CONFIG_SLIDERS = {  # setting: (y, squares) (:189-193)
    "window": (202, 10),
    "text_speed": (237, 5),
    "auto_wait": (272, 5),
    "master": (482, 10),
    "music": (517, 10),
    "se": (552, 10),
    "voice": (587, 10),
}
JP_CONFIG_SPEAKERS = ("ae02faca825e5bf2", "b56635ca86312b3d", "9c43a4ca78329c9c", "a559dfca7d770067",
                      "8a16ceca6da931e6", "932d09ca72ed95b1", "799d78ca64923530", "82b3b3ca69d698fb",
                      "f2e252caa94258ea", "fbf86dcaae868655", "0e6fe6d101953b83")  # fmt: skip
JP_CONFIG_SPEAKER_AT = (62, 700, 105)  # x of the first, y, the step
JP_CONFIG_SPEAKER_STATES = (2, 1, 0)  # the port's off, on and disabled as the copy's states
# The port's speakers (`SPEAKERS`, the copy's voice lists the port keeps) by the copy's button that shows each: the
# JP copy's first seven lists are the port's, its eighth holds the port's eighth's prefixes and one more
# (200e6c0b8c2c7e73:337-355 of the JP copy, :337-346 of the EN's, compared by hash), so buttons 0 to 7 are the port's
# speakers 0 to 7; the port's ninth, every other voice, is shown by the copy's last button (k 10, always enabled:
# 0c1564e2cb5ec77f:365), its upright
# label ours (JP_CONFIG_SPEAKER_LABEL, measured: the box of its letters in each state).
JP_CONFIG_SPEAKER_BUTTONS = (0, 1, 2, 3, 4, 5, 6, 7, 10)
JP_CONFIG_SPEAKER_LABEL = (6, 20, 24, 108)  # x, y, w, h in a state of the button
# The background's Japanese labels (measured: the boxes of its letters, x, y, w, h of the copy's screen), each with the
# `uitext.JP_CONFIG_LABELS` key of ours drawn in its place, its row's meaning from the widgets of its row (sub_05d0) and
# the slider ends' from their side; labels above the band are not drawn (the header and the display mode).
JP_CONFIG_LABELS = (
    ((118, 200, 179, 30), "window"),
    ((118, 238, 150, 27), "text_speed"),
    ((118, 274, 180, 24), "auto_wait"),
    ((118, 307, 144, 28), "skip_unread"),
    ((118, 342, 166, 26), "skip_after_choice"),
    ((118, 378, 206, 26), "auto_after_choice"),
    ((118, 411, 106, 28), "effects"),
    ((118, 443, 285, 39), "voice_stop"),
    ((120, 486, 192, 22), "master"),
    ((108, 518, 98, 28), "music"),
    ((118, 552, 86, 26), "se"),
    ((120, 586, 82, 28), "voice"),
    ((120, 622, 200, 28), "speakers"),
    ((488, 666, 214, 28), "speakers_note"),
    ((902, 203, 73, 26), "opaque"),
    ((490, 482, 70, 26), "min"),
    ((488, 518, 70, 26), "min"),
    ((488, 552, 70, 28), "min"),
    ((488, 588, 72, 26), "min"),
    ((907, 483, 63, 26), "max"),
    ((911, 519, 60, 26), "max"),
    ((901, 555, 70, 26), "max"),
    ((898, 589, 73, 26), "max"),
)
# The choices' buttons carry Japanese words only (measured): each drawn with ours, by its value's meaning
# (`uitext.JP_CONFIG_VALUES` key) in the setting's program (0c1564e2cb5ec77f with a99abe5292620a89 and
# b566d4fa0f3a2c1c).
JP_CONFIG_VALUES = {
    "9106e96a2d7c5b02": "read_only",
    "9a1d246a32c0becd": "all",
    "5ca0e76a0faf5ac0": "keep",
    "65b7226a14f3be8b": "stop",
    "7630f86a1e0b94c1": "off",
    "6ecdbd6a1a38c576": "on",
}

# The save screen (a34e400c5c19a32d; the owner's decision of 2026-12-12: the copy's, 64 slots): its backgrounds for
# saving and loading (formats at :22 with the cleared flag 0), the page tabs cut from two pictures of the whole screen
# (as shown, the page shown) at (738 + 43k, 80), 32 x 32 (86d9900af0b5c98f:91-108; the copy's twelve pages, the
# port's eight: SAVE_PAGES), the slot row eight times at (49, 144 + 80k) (a34e400c5c19a32d:271-272), the panel of the
# slot under the cursor at (841, 142) (:279-280).
JP_SAVE_BACKGROUNDS = ("bf91b7f14dae2340", "c8a7f2f152f2870b")  # saving, loading
JP_SAVE_TAB_SHEETS = ("51461a5d6024864a", "51461b5d602487fd")  # as shown, the page shown
JP_SAVE_TABS_AT = (738, 43, 80, 32)  # x of the first, the step, y, the square's side
JP_SAVE_ROW = "3eaa79704ded52f0"
JP_SAVE_ROWS_AT = (49, 144, 80)  # x, the first row's y, the step
JP_SAVE_PANEL = "47c0b4705331b6bb"
JP_SAVE_PANEL_AT = (841, 142)

# The config's per-speaker voice buttons (0c1564e2cb5ec77f:415-419, 586-587; ruling LR-286 (c)): the voice play
# (200e6c0b8c2c7e73:330-378) upper-cases a voice's name and compares it with nine lists of prefixes in the buttons'
# order (:337-346; the last a catch-all of 27), the first list holding a prefix of it naming its speaker, whose button
# off silences it (:358-359); a name in no list always plays. Each prefix as (its length, its name hash). Button k is
# greyed until global flag SPEAKER_FLAG + k is set (sub_0599, 0c1564e2cb5ec77f:133-136).
SPEAKERS = (
    ((5, "28de8e52d2e5a884"),),
    ((5, "448d524f3c748025"),),
    ((5, "a0703acf5c6e7b12"),),
    ((5, "44d05ad09bf116f3"),),
    ((4, "3993e384111894cf"),),
    ((5, "7519308db4522190"),),
    ((5, "ad0e236948dfbbfb"),),
    ((5, "c343a229de127ffb"), (5, "f39dec7d33f5cca9"),),
    ((4, "892754843e9ff442"), (5, "06deba5317fd0bce"), (4, "7d59a5e4031f4a75"), (4, "39bca384113b2d23"),
     (5, "7321c90d655a3015"), (5, "999d1bc7a9e51bf0"), (5, "ef498ef9b7a66e44"), (4, "da6ceba2a7a947c7"),
     (4, "905b7d84424b3435"), (5, "b94f8330507bad1d"), (5, "5ce9759f50a628ff"), (4, "20f265c59314cde5"),
     (5, "178baacf0f605b42"), (5, "b1325029d3a0bd49"), (6, "1060c2383100c092"), (6, "1056c23830f86c0d"),
     (6, "105a823830fbe824"), (6, "106b8238310a5b57"), (6, "106e8238310c912e"), (6, "1064c2383104a969"),
     (6, "a21687ac84190f21"), (5, "6e500df6c515a1d1"), (5, "6e4ccdf6c512ff3a"), (5, "436e6286be355d5f"),
     (5, "5e77e937f3eb6554"), (5, "873dfda3379ce96f"), (5, "317f6310ad9f5ae7"),),
)  # fmt: skip
SPEAKER_FLAG = 240

# ---- the gallery (ui.md section 2 Gallery; ADR-0076; the owner's decisions of 2026-12-13 and 2026-12-16, ruling
# LR-330: the JP HD copy's gallery as its own programs draw it, English labels where its pictures have text) ---------
# Every place below is the JP copy's census's (the programs 01b1723b5f91e89c, 8ba14d69f5ae208f, 4b401a0b439fd476 and the
# loader 86d9900af0b5c98f of r72's jp census), every picture the JP copy's system archive's.
# The title (01b1723b5f91e89c:102-109, :383-481) shows Extra once global flag GALLERY_FLAG or MUSIC_FLAGS[0] is set,
# the extra chapter (flag 101) before it; Extra opens the second column: CG and the scene replay once GALLERY_FLAG is
# set, the music room once MUSIC_FLAGS[0] is, a button never shown and Back: the copy's own buttons (the loader's
# 1792 + 7, + 19, + 22, + 25, + 31: 86d9900af0b5c98f:180-189; JP_TITLE_BUTTONS' title_gallery and GALLERY_COLUMN),
# English words, in the title's states (JP_BUTTON_SHOWN, JP_BUTTON_CURSOR).
GALLERY_FLAG = 220
MUSIC_FLAGS = (221, 221)
# The copy's own buttons of the column (86d9900af0b5c98f:180-189: + 19, + 22, + 25, + 31; in JP_TITLE_SIBLINGS).
GALLERY_COLUMN = {
    "title_cg": "074c8d60b605494e",
    "title_replay": "0ff5a860baeca4d9",
    "title_music": "f6d2b760aced7318",
    "title_back": "2b38b960caba735a",
}
# The lists the gallery's program runs as scenario files (8ba14d69f5ae208f:16, :127-135 of the JP census): the CG list
# (0x139 per entry after 0x13c, mode 0) and the scene replay's (0x13a per entry, mode 1); their thumbnails and the CG
# entries' pictures are loaded from the lookup group GALLERY_GROUP.
CG_LIST = "803a0b6401936de5"
REPLAY_LIST = "66b7594e6fdace7a"
GALLERY_GROUP = "9771870a1293028f"
# The CG pages (the loader's mode 4 with 0, 86d9900af0b5c98f:197-219): the background, a frame drawn 4 px up and left of
# every entry the page holds, the tab bar's label blitted at (1064 - 43 pages, 80) (:200-201), the page tabs cut from
# two pictures (as shown, the page shown) at (824 + 43k, 80), 32 px square (:203-217), drawn right-aligned at
# (1168 - 43 (pages - 1) + 43k, 80) (8ba14d69f5ae208f:395-401), 20 entries a page in a grid of five columns, each a
# thumbnail strip of three states 188 x 140; Back (:218), which the PSP's Cancel replaces.
CG_BACKGROUND = "81d4a19407b262bb"
CG_LABEL = "17d39b7ff028f5a8"
LABEL_X = 1064  # the label stands at x LABEL_X - TAB_CUT's step x the pages, on the tabs' row
CG_FRAME = "78be6694026dfef0"
CG_TAB_STRIPS = ("20e9b67ff56d2313", "20e9b57ff56d2160")
TAB_CUT = (824, 43, 80, 32)  # x of the first tab's square in the strips, the step, y, the side
TAB_CUTS = 9  # the tabs the strips hold (:207-215)
CG_GRID = (66, 178, 240, 176, 5)  # x, y of the first thumbnail, the column and row steps, columns
CG_THUMB = (188, 140)
FRAME_INSET = 4
# The scene replay's pages (mode 1: 86d9900af0b5c98f:221-241; 8ba14d69f5ae208f:340-342, :469): its background, frame,
# label and tab strips; 8 entries a page in four columns, each a strip of three states 261 x 195.
REPLAY_BACKGROUND = "d698d64af7eb0f9f"
REPLAY_LABEL = "e0b00eaad56fa25c"
REPLAY_FRAME = "cd82bb4af2a6e234"
REPLAY_TAB_STRIPS = ("e9c649aadab40627", "e9c648aadab40474")
REPLAY_GRID = (80, 240, 288, 288, 4)
REPLAY_THUMB = (261, 195)
# The music room (4b401a0b439fd476:135-153 of the JP census; the loader's mode 8, 86d9900af0b5c98f:255-271): its
# background and 39 buttons cut from three pictures (as shown, under the cursor, pressed), each 500 x 35, the first 20
# at x 153 and the rest at 653, from y 137 a row apart, drawn where they are cut from; a button plays its track (on the
# music channel the last did not use, the other fading out) by the hashes of the tracks' names in their order, from
# the lookup group MUSIC_GROUP; the buttons' Japanese titles are kept (no English names of the tracks exist).
MUSIC_GROUP = "da0e06c1ad0b543c"
MUSIC_BACKGROUND = "20150dd155396868"
MUSIC_SHEETS = ("1ab9c0e28c0e2f52", "1ab9c1e28c0e3105", "1ab9bee28c0e2bec")
MUSIC_COLUMNS = (153, 653, 20)  # x of the first column, of the second, the buttons in the first
MUSIC_TOP = 137
MUSIC_UNIT = (35, 1)  # a button's height: 35 px
MUSIC_WIDTH = 500
MUSIC_WEIGHTS = (1,) * 39
MUSIC_TRACKS = (
    "127ec5c17f72d81e", "1277b8c17f6ca359", "127b47c17f6fcc2d", "1277b5c17f6c9e40", "0b1b8cc17ba00c39",
    "127ec8c17f72dd37", "127b3ac17f6fb616", "127b3bc17f6fb7c9", "0b1b8dc17ba00dec", "127ec7c17f72db84",
    "127ec3c17f72d4b8", "127b46c17f6fca7a", "127ebbc17f72c720", "127ebcc17f72c8d3", "127b3dc17f6fbb2f",
    "127b3cc17f6fb97c", "127b3fc17f6fbe95", "127ec9c17f72deea", "127b3ec17f6fbce2", "0b1b92c17ba0166b",
    "0b1b8ec17ba00f9f", "1277bbc17f6ca872", "1277bcc17f6caa25", "0b1f13c17ba32775", "0b1f0cc17ba31b90",
    "0b1b8bc17ba00a86", "127b39c17f6fb463", "127ecac17f72e09d", "0b1f0fc17ba320a9", "127b38c17f6fb2b0",
    "0b1f0ec17ba31ef6", "0b1f0dc17ba31d43", "127ec6c17f72d9d1", "0b1b8ac17ba008d3", "1277b7c17f6ca1a6",
    "1277b6c17f6c9ff3", "1277bac17f6ca6bf", "1277b9c17f6ca50c", "1277c0c17f6cb0f1",
)  # fmt: skip
