# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The English copy's own interface art the port carries (ui.md section 2; PLAN Stage 4, the owner's decision of
2026-12-07: the interface taken from the Steam version, relaid for 480x272 and the PSP's buttons). Read from the EN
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
# (`cli.placement`).
CROPPED_CHOICES = frozenset({(0x2269F56DE7C8D3FC, 0x11CD4)})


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
