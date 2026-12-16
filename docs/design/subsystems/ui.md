<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Menus and input

Modules: `ui`, `pad`. ADRs: 0055, 0068, 0076, 0082.
Invariants: INV-SCR-5 (`invariants.md`).

## 1. Input (ADR-0055)

The confirm button follows the system setting (`PSP_SYSTEMPARAM_ID_INT_BUTTON_SWAP`, as the
Stage 0 save dialog did: `bench/src/systest.c:124`); "Confirm" below means ○ on a Japanese
PSP and × on a western one. Default reading layout (the owner may change it at the Stage 3
review; open question Q3):

| Button | Reading | Menus |
|---|---|---|
| Confirm | advance / complete the typing | select |
| Cancel | open the in-game menu | back |
| △ | hide/show the window | — |
| □ | backlog | — |
| R (hold) | skip while held | page down |
| L | auto mode on/off | page up |
| START | in-game menu | — |
| SELECT | quick save menu | — |
| D-pad | choices, backlog scroll | move |
| analog stick | backlog scroll | move |

Pad sampled once per frame (`sceCtrlPeekBufferPositive`); edge detection and key repeat in
`ui`; the analog stick has a dead zone of ±40 [s:modules:runtime.pad.params.analog_dead_zone=40] around its centre (of the 0..255 range [s:modules:runtime.pad.params.analog_axis_max=255]) and only
scrolls: past `runtime.ui.params.stick_move_min` it moves a list as the D-pad does. The
directions and the shoulders repeat while held (`repeat_delay_frames`, then every
`repeat_interval_frames`; provisional feel). No input reaches the VM while a menu, the backlog or a
system dialog is open, or while the player has hidden the window (the triangle; Confirm, Cancel or
the triangle shows it again and does nothing else), and the reading is paused meanwhile; a click
during a non-clickable wait is discarded (script.md §5). Messages name buttons through
`{confirm}` / `{cancel}`, resolved from the system setting, never a fixed glyph.

## 2. Screens

| Screen | Content | Source of its data |
|---|---|---|
| Title | New game, Continue (newest save; ours), Load, the extra chapter (once its global flag is set: ruling LR-210; ours, in the copy's look: ruling LR-261), Config, Exit; the copy's own column at the game's scale (ruling LR-261) | the menus' art (below); unlock state from gflags; the extra chapter's root and flag from the script header (`extra_entry`, `extra_flag`: the JP copy's title shows its button third, after Load, once its flag is set: `profiles/subahibi/procedures.py` TITLE_EXTRA_FLAG) |
| Chapter menu (0x169) | one button per gflag, enabled by gflags 230..238 [s1:jp/census/commands.json «enabled by global flags 230..238»]; its music is the converter's ordinary music ops around `MENU` (ruling LR-52) | `MENU` definition asset |
| In-game menu | Save, Load (the save screen), Quick save, Quick load, Back to the last choice (the last three ours, in the copy's look), Backlog, Auto (shows its state, sets the other), Skip, Config, Hide window, Title, Exit: the copy's items with ours added, no scene jump (the owner's decision of 2026-12-12; ruling LR-261); Title and Exit ask first (below) | the menus' art; the last-choice snapshot is the in-RAM save BGI's choice handler also keeps (0x168 "saves a quick-return state") |
| The question before leaving | Yes and No (No selected; Cancel answers No) over the screen it is asked on, before the in-game menu's Title and Exit and the title's Exit: the original's engine asks (its menu runs title and exit without fading out and comes back to the menu when the call returns, e3dd504bb9e48c4b:677-687; its config's, save screen's and backlog's quit buttons call the same function: 0c1564e2cb5ec77f:478, a34e400c5c19a32d:389, and the backlog's); ruling LR-286 (a) | Yes and No are `psp.uilabel`'s, our labels on the in-game menu's rows' plate (roles confirm_yes, confirm_no, loaded with the title's and the menu's pictures); the question an interface text centred above them (runtime.ui.params.art ask_x, ask_gap) |
| Save screen | the copy's (the owner's decision of 2026-12-12 on its mock-up; census `a34e400c5c19a32d`), saving or loading, opened by the in-game menu's Save and Load and the title's Load: its pages of slots (runtime.save.params.slots in all), a page's tabs and rows, each row the slot's local time in the copy's form (year/month/day hours:minutes:seconds, an empty slot's dashes: a34e400c5c19a32d:236-239) in its colours (a34e400c5c19a32d:244-247), the slot under the cursor marked by the config's band and, holding a save, shown in the panel (a34e400c5c19a32d:278-284): its snapshot (ICON0 read back) and its two lines, the scene's and the comment's save strings (a34e400c5c19a32d:252-267); up and down the rows, left, right, L and R the pages, the triangle saving or loading where a save may be taken now (the copy's switch button), Cancel back; saving, an empty slot is written at once and a slot holding a save asks first (the copy's question, a34e400c5c19a32d:339-342, with Yes and No as the question before leaving); loading, a slot holding a save loads with no question and an empty one does nothing (the copy's, a34e400c5c19a32d:361-375); a save stays on the screen (the copy's) | save's slot index (system.md section 1); the menus' art (roles save_bg, save_tab, save_slot, save_panel); `[text.ui]`'s save string pages; runtime.ui.params.save |
| Backlog | scrolling pages, voice replay (Confirm) | `text` backlog ring |
| Config | the copy's screen (ruling LR-261) and every row of it but the display mode, which the PSP has none of (ruling LR-286 (c): its rows cut from the background, the rows below closed up, the PSP buttons' hint at the bottom): the message window's transparency (the original's option, ruling LR-126), text speed, auto wait, skip unread, skip and auto after a choice (the copy's first button: the mode the choice suspended goes on; its second: off after it, b566d4fa0f3a2c1c:263-311), screen effects on/off, voice stop (a line's click wait ending stops the voices still sounding; off at first boot, a99abe5292620a89:287-305), the master volume (each volume played at its own level less what the master takes away, the copy's mix 1e8e670b4402f093:48-92), music, SE and voice; the copy's nine speakers, each switching its voices (a voice's speaker: the first of the copy's lists of voice-name prefixes holding one of its name's, as the copy's voice play matches them: the converter's `VOICE_PLAY.character`), each greyed until its global flag is set (0c1564e2cb5ec77f:133-136) | the menus' art; `[save.system].config` (this build's layout; the one before it read and migrated) |
| Gallery | CG thumbnails and viewer, music room, scene replay | gallery/replay definitions from `803a0b6401936de5` and `66b7594e6fdace7a` (ADR-0076), seen registries |
| Choice overlay | the EN copy's option pictures at their places (ruling LR-261), else the options as text buttons in our font | `CHOICE_PICTURE`, `CHOICE` pages |
| Error / retry | `subsystems/system.md` §6 | errors.toml |

All screens are laid out for 480×272 [s:vram:meta.screen[0]=480] [s:vram:meta.screen[1]=272]; the original UI art (1280×960 [s:bytecode:canvas.source_width=1280] [s:bytecode:canvas.source_height=960], the English copy's
system pictures: the owner's decision of 2026-12-07, the interface taken from the Steam version) is
not scaled down blindly: the converter relays each piece to its rectangle of the screen and `ui`
places it by the interface layout, the UI pack's first asset (formats.toml `[ui.layout]`). The visual
design of the screens is the owner's review item, screen by screen from mock-ups the engine's own
code draws; the mechanism (data-driven layout, text through the same atlas) is fixed here.

**Interface pieces** (built for the message window and the thoughts; the menus follow the owner's
approval of these). The game profile names each piece by the hash of its picture's name and the
rectangle the original shows (`profiles/subahibi/interface.py`, from the copy's system programs as
the census decompiles them); `bgi.interface` finds it in the English copy and `psp.uiart` relays it:
every column at the rectangle's width scale, the rows above and below the piece's stretch band at
that scale too, and the stretch band, a run of rows measured as a smooth gradient or as identical
rows, takes the height left, so rims, corners and patterns keep their drawn proportions
(`runtime.ui.params.art`: the rectangles; a piece whose fixed rows alone are taller than its
rectangle, or whose rectangle does not hold the text areas drawn over it, fails the build). A piece
is one 8888 picture at native scale that the runtime draws 1:1; the layout's item gives its place
and the colours of the window's text over it (the copy's own: black text with a white edge over its
light frame), and its picture is the ui class's asset after the layout in the item's order. App
reads the layout and the pieces into ui's arena at boot (its art room, `runtime.ui.params.art.bytes`,
which the converter checks) and `us_ui_art` turns them into the window's panel pictures: the ADV
frame and the NVL backdrop, drawn by text under the page at the transparency setting's level (the
original's ten steps) times the window's opacity, moved by the window's shake; the copy's name plate
is the frame's name row (its speaker's name is drawn on the frame), so the name plate's text area
lies in that row. A package without pieces (a layout of none) keeps the provisional fills; a ui
class whose first asset is no layout fails the boot before any piece is read (US_E_VM_BAD_HEADER). The
mock-ups: `tools/uimock.py` relays the copy's art for each screen (`tools/uimockkit/screens.py`, from
the copy's system programs) and `engine/tests/psp/uimock` (built by the gate) draws it in
PPSSPPHeadless's software renderer, the pictures through text's picture draw and our texts in the
art's colours (`us_text_draw_picture`, `us_text_draw_glyphs_in`); with `--built` the EBOOT boots ui itself from a
package (its layout, texts, strings and pictures through the cache) and each screen is ui's own draw, reached through
ui's calls and pad presses as app makes them; every frame is checked against the same draws composited on the Mac
(`tools/uimockkit/built.py` places the package's items by ui's rules), and the PNGs stay outside the repository.

**The menus' art** (the owner's decisions of 2026-12-12, ruling LR-261: the game's scale with the
backgrounds centre-cropped, the copy's buttons and ours in their look, the PSP buttons' hints). The
title, the in-game menu, the config and the save screen are the copy's own screens at the game's scale, 3/8
[s:bytecode:canvas.scale_num=3] [s:bytecode:canvas.scale_den=8] (its canvas), each full-screen
background cut to the centred band of the screen's rows; what then no longer fits moves: the title's
column ends above the screen's bottom, the in-game menu's rows close up into the screen's height,
the config's header and bottom buttons leave (the hints replace them), the save screen's band starts at the copy's
64th row so its tabs and its last row both fit, its mouse buttons replaced by hints under the panel. `psp.uimenu` relays them from
the EN copy's system pictures the profile names by hash (`profiles/subahibi/interface.py`) into a few
sheets per screen, an identical picture once, and writes an art item per drawn thing after the
layout's pieces (formats.toml `[ui.art]`: its role, its state, its rectangle of a sheet, its place,
its role's arguments: a config widget's setting and value, a slider's squares and step). A button
the copy does not have (Continue, the extra chapter, quick save, quick load, the last choice) is
`psp.uilabel`'s: the plate the copy's sibling buttons share (per pixel their median) with our label
drawn in their measured ink, edge and letter height. At boot ui keeps the items; a screen's sheets
are pictures of the ui class read through the cache when the screen opens (preloaded pinned, then
needed every frame it is drawn), and the screen is drawn from its items only once they are all
resident, its provisional list until then (INV-SCR-12). The selected button is its item in the
copy's second state; a button that cannot be taken now is dimmed as the provisional list's. The
PSP buttons' hints are interface texts laid out flush right in the choice window's width, one layout
per confirm button (`runtime.ui.params.art` `hint_*`). The owner's review saw them as mock-ups
before they were built.

Until the owner's pieces exist, every list screen (the in-game and quick save menus, the title,
MENU's screen, the config's rows) is the choice overlay's list of text buttons over the dimmed scene
or the title's backdrop (`runtime.ui.params.menu`, provisional); a button that cannot be taken now
(a save away from a resumable wait the script allows, a load the script forbids, the chapters while
locked) keeps its place with its label dimmed. The port's own texts are the interface text table of
the text-class pack (`us_ui_text_t` in `engine/src/ui/ui.h`: labels laid out in the choice window's
text area, messages in the error screen's message area, a text naming a button in two layouts for
the system's confirm button); the error screen shows the code and the site key in hex digits.
Leaving the config saves the system record; its `config` section stores a muted character by its
key. MENU's screen lies over the reading as a choice does, since the session polls its answer.

## 3. Choices (ADR-0068)

The original options are picture buttons. The port shows the EN copy's pictures (the owner's
decision of 2026-12-12, ruling LR-261; it closes open question Q4): for every option the profile's
`ui.json` lists with an EN picture, the lowering puts a `CHOICE_PICTURE` after the `CHOICE` naming the
option, its picture (the EN copy's, a derived `choice` asset of the picture class) and its place at
the game's scale in the screen's centred band. A place in the rows the band cuts lies above or below
the screen, so the middle moves a choice's options together into it, once, by the pictures' sizes as
the package stores them (`cli.placement.choice_places`: one offset for all, a set past an edge moved
back by its overhang, one wider or taller than the screen kept at its left or top edge); a choice
whose options do not fit the screen together fails the conversion (the placement check, ruling
LR-309). One does not move: the grid of options over the copy's whole screen, one option many times
over, which the owner had cropped as the menus' backgrounds are (PLAN.md, his decision of
2026-12-13; ruling LR-322; the profile's `interface.CROPPED_CHOICES`): it keeps its places in the
band, its rows above and below the screen cut, the cursor resting only on the options wholly on the
screen; the placement check holds the crop only while the options stay the same picture and label
and the choice's result is never read (`cli.placement.crop_problems`). play reads them as the `CHOICE` opens (from the code
after it, so a load resuming at the `CHOICE` shows them too) and hands them to `ui`, which draws each
option as its picture's first state, the selected one in its second, at the place it is given, with the PSP
buttons' hint; until all of them are resident nothing is drawn and no press is taken, and a choice
one of whose options has no picture, or one the cache refuses, is drawn as its texts (INV-SCR-12).
Their text is what the EN copy's labels (kept for
the backlog) carry, 111 of 111 aligned [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#by_kind.aligned/choice.1:1=111,#by_kind.aligned/choice.jp_units=111]
and the KoHD options (2 [s1:../converter/src/utsusemi/bgi/profiles/subahibi/alignment/summary.json#by_kind.jp_only_files/choice.jp_only=2]) come from its readme; those two, which the EN copy has no picture of (`ui.json` `en_missing`), are drawn as the copy's option pictures all the same (ruling LR-286 (d)): a derived `choiceplate` picture, our label on the plate the EN option pictures share (`psp.uilabel` over the first of them the profile lists, those of the commonest size, per state), at the option's place. Without a picture the port renders an option as a text button
in the body font over a shared button frame. Each option's page is laid out by
the converter in the choice window's text area; `ui` puts it inside its button, the buttons a
centred list that scrolls with the selection when they do not all fit, the selection wrapping round
(the frame's margins, gap and colours: `runtime.ui.params.choice`, provisional until the review).
play hands the options to `ui` at the CHOICE's start with the options window's times: the overlay
fades in over the options fade, takes input once play waits for the answer, and after the answer
fades out from the close's hold and lead (the frames and texts fade together: provisional).

## 4. Config effects

"Screen effects off" applies the effect gate (durations of visual ops → zero unless the scene
forces them with `MODE force_effects`), as the original's config did
(`subsystems/script.md` §5).
