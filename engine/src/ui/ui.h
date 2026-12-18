// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The player's side of the game (docs/design/subsystems/ui.md, system.md sections 1, 2 and 6; ADR-0053, ADR-0055,
// ADR-0068, ADR-0082): the pad mapped to what each button does (the reading layout of ui.md section 1, edge detection
// and key repeat; the confirm button is the system's, which pad applies); the choice overlay that shows a CHOICE's
// options as text buttons and takes the player's answer, and MENU's screen (play's hooks, registered by `app`); the
// backlog view over text's backlog ring; the player's hiding of the message window; the in-game menu, the quick save
// menu, the title, the config screen with the `config` section of the system record; the save and load requests
// through `save` (and through it the system's dialogs); the error and retry screen and the short notices; and the
// draw of all of it in the window band (render's ui hook, render.md section 3.3 pass 10), its texts drawn by text's
// glyph draw. ui never calls play: `app` hands the session the input ui maps (us_ui_input) and what ui asks for
// (us_ui_requests), and holds the session while a screen of ui pauses it (us_ui_pauses_session). One instance, the
// module's own state, because render's hook takes no argument. Main thread only.

#ifndef US_UI_H
#define US_UI_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "base/us_serial.h"
#include "gen/us_formats.h"
#include "mem/mem.h"
#include "pad/pad.h"
#include "text/text.h"

// us_ui_choice_take while the player has not answered: the value of play's US_PLAY_NO_ANSWER (play.h), which ui
// cannot include (ui never calls play; `app`, which registers the hook, asserts the two equal).
#define US_UI_NO_ANSWER INT32_MIN

// The screens of ui that take the pad (ui.md section 2). The choice overlay and MENU's screen are not screens: they
// lie over the reading, whose session goes on (it polls the answer).
typedef enum us_ui_screen_t {
    US_UI_SCREEN_NONE = 0,    // the reading: the reading layout (an open choice or menu takes the D-pad and Confirm)
    US_UI_SCREEN_BACKLOG = 1, // the backlog view: scroll, voice replay, back
    US_UI_SCREEN_MENU = 2,    // the in-game menu (Cancel, START)
    US_UI_SCREEN_QUICK = 3,   // the quick save menu (SELECT)
    US_UI_SCREEN_TITLE = 4,   // the title
    US_UI_SCREEN_CONFIG = 5,  // the config
    US_UI_SCREEN_BUSY = 6,    // a save or load request runs (a system dialog over the frame, or the notice)
    US_UI_SCREEN_ERROR = 7,   // the error screen (a fatal error) or the retry screen
    US_UI_SCREEN_CONFIRM = 8, // the Yes/No question before the title or the game's end, over the screen it was asked on
    US_UI_SCREEN_SAVE = 9, // the save screen, saving or loading (the copy's: its pages of slots and the slot's panel)
    // the gallery (ui.md section 2 Gallery): the CG pages or the scene replay's, a CG entry's viewer, the music room
    US_UI_SCREEN_GALLERY = 10,
    US_UI_SCREEN_VIEWER = 11,
    US_UI_SCREEN_MUSIC = 12,
} us_ui_screen_t;

// The interface texts (ui.md section 2; spec/formats.toml [text.ui], whose ids these are: the text-class pack's one
// asset, laid out by the converter): text `id` is page `id` of the interface text block (us_ui_setup_t.texts), its
// glyph records placed in the area the text is drawn in: a label (a button's, a config value's, a notice's, a line's
// label) in the choice window's text area (runtime.text.params.window.choice, one line), a message in the error
// screen's message area (runtime.ui.params.error text_w, text_h, lines). A text that names a button ({confirm},
// {cancel}) has two layouts: `id` with the circle as the confirm button, `id` + 1 with the cross (pad's
// us_pad_cross_confirms).
typedef enum us_ui_text_t {
    US_UI_TEXT_NEW_GAME = US_FORMATS_TEXT_UI_IDS_NEW_GAME,
    US_UI_TEXT_CONTINUE = US_FORMATS_TEXT_UI_IDS_CONTINUE,
    US_UI_TEXT_LOAD = US_FORMATS_TEXT_UI_IDS_LOAD,
    US_UI_TEXT_HIDE_WINDOW = US_FORMATS_TEXT_UI_IDS_HIDE_WINDOW,
    US_UI_TEXT_CONFIG = US_FORMATS_TEXT_UI_IDS_CONFIG,
    US_UI_TEXT_SAVE = US_FORMATS_TEXT_UI_IDS_SAVE,
    US_UI_TEXT_QUICK_SAVE = US_FORMATS_TEXT_UI_IDS_QUICK_SAVE,
    US_UI_TEXT_QUICK_LOAD = US_FORMATS_TEXT_UI_IDS_QUICK_LOAD,
    US_UI_TEXT_LAST_CHOICE = US_FORMATS_TEXT_UI_IDS_LAST_CHOICE, // back to the last choice
    US_UI_TEXT_BACKLOG = US_FORMATS_TEXT_UI_IDS_BACKLOG,
    US_UI_TEXT_AUTO = US_FORMATS_TEXT_UI_IDS_AUTO,
    US_UI_TEXT_SKIP = US_FORMATS_TEXT_UI_IDS_SKIP,
    US_UI_TEXT_TITLE = US_FORMATS_TEXT_UI_IDS_TITLE,
    US_UI_TEXT_TEXT_SPEED = US_FORMATS_TEXT_UI_IDS_TEXT_SPEED, // the config's rows
    US_UI_TEXT_AUTO_WAIT = US_FORMATS_TEXT_UI_IDS_AUTO_WAIT,
    US_UI_TEXT_SKIP_UNREAD = US_FORMATS_TEXT_UI_IDS_SKIP_UNREAD,
    US_UI_TEXT_EFFECTS = US_FORMATS_TEXT_UI_IDS_EFFECTS,
    US_UI_TEXT_MUSIC = US_FORMATS_TEXT_UI_IDS_MUSIC,
    US_UI_TEXT_SE = US_FORMATS_TEXT_UI_IDS_SE,
    US_UI_TEXT_VOICE = US_FORMATS_TEXT_UI_IDS_VOICE,
    US_UI_TEXT_ON = US_FORMATS_TEXT_UI_IDS_ON,
    US_UI_TEXT_OFF = US_FORMATS_TEXT_UI_IDS_OFF,
    US_UI_TEXT_SAVING = US_FORMATS_TEXT_UI_IDS_SAVING, // the notices while a request without a dialog runs
    US_UI_TEXT_LOADING = US_FORMATS_TEXT_UI_IDS_LOADING,
    US_UI_TEXT_CODE = US_FORMATS_TEXT_UI_IDS_CODE, // the error screen's lines' labels
    US_UI_TEXT_SITE = US_FORMATS_TEXT_UI_IDS_SITE,
    US_UI_TEXT_QUIT = US_FORMATS_TEXT_UI_IDS_QUIT,     // "press {confirm} to quit": two layouts (id, id + 1)
    US_UI_TEXT_RETRY = US_FORMATS_TEXT_UI_IDS_RETRY,   // "press {confirm} to retry": two layouts (id, id + 1)
    US_UI_TEXT_WINDOW = US_FORMATS_TEXT_UI_IDS_WINDOW, // the config's row of the message window's transparency
    US_UI_TEXT_EXTRA = US_FORMATS_TEXT_UI_IDS_EXTRA,   // the title's extra chapter (ruling LR-210)
    US_UI_TEXT_EXIT = US_FORMATS_TEXT_UI_IDS_EXIT,
    // the PSP buttons' hints of the screens drawn from the copy's art (ruling LR-261), flush right in the choice
    // window's text area's width; two layouts each (the confirm and cancel buttons)
    US_UI_TEXT_HINT_MENU = US_FORMATS_TEXT_UI_IDS_HINT_MENU,
    US_UI_TEXT_HINT_CHOICE = US_FORMATS_TEXT_UI_IDS_HINT_CHOICE,
    US_UI_TEXT_HINT_CONFIG = US_FORMATS_TEXT_UI_IDS_HINT_CONFIG,
    US_UI_TEXT_HINT_BACKLOG = US_FORMATS_TEXT_UI_IDS_HINT_BACKLOG,
    // the save screen's, one a row under its panel (the copy's mouse buttons): two layouts each of save, load and back
    US_UI_TEXT_HINT_SAVE = US_FORMATS_TEXT_UI_IDS_HINT_SAVE,
    US_UI_TEXT_HINT_LOAD = US_FORMATS_TEXT_UI_IDS_HINT_LOAD,
    US_UI_TEXT_HINT_TO_LOAD = US_FORMATS_TEXT_UI_IDS_HINT_TO_LOAD,
    US_UI_TEXT_HINT_TO_SAVE = US_FORMATS_TEXT_UI_IDS_HINT_TO_SAVE,
    US_UI_TEXT_HINT_BACK = US_FORMATS_TEXT_UI_IDS_HINT_BACK,
    US_UI_TEXT_HINT_PAGE = US_FORMATS_TEXT_UI_IDS_HINT_PAGE,
    US_UI_TEXT_ASK_OVERWRITE = US_FORMATS_TEXT_UI_IDS_ASK_OVERWRITE, // before a save over a slot that holds one
    // a date's marks, one glyph each centred in a digit's cell
    US_UI_TEXT_SLASH = US_FORMATS_TEXT_UI_IDS_SLASH,
    US_UI_TEXT_COLON = US_FORMATS_TEXT_UI_IDS_COLON,
    US_UI_TEXT_DASH = US_FORMATS_TEXT_UI_IDS_DASH,
    // the question before leaving (ruling LR-286 (a)): its buttons and its lines, centred in their area
    US_UI_TEXT_YES = US_FORMATS_TEXT_UI_IDS_YES,
    US_UI_TEXT_NO = US_FORMATS_TEXT_UI_IDS_NO,
    US_UI_TEXT_ASK_TITLE = US_FORMATS_TEXT_UI_IDS_ASK_TITLE,
    US_UI_TEXT_ASK_EXIT = US_FORMATS_TEXT_UI_IDS_ASK_EXIT,
    // the config's rows of the copy's the port first left at their defaults (ruling LR-286 (c))
    US_UI_TEXT_VOICE_STOP = US_FORMATS_TEXT_UI_IDS_VOICE_STOP,
    US_UI_TEXT_SKIP_AFTER_CHOICE = US_FORMATS_TEXT_UI_IDS_SKIP_AFTER_CHOICE,
    US_UI_TEXT_AUTO_AFTER_CHOICE = US_FORMATS_TEXT_UI_IDS_AUTO_AFTER_CHOICE,
    US_UI_TEXT_MASTER = US_FORMATS_TEXT_UI_IDS_MASTER,
    // the gallery (ui.md section 2 Gallery): the provisional labels of the title's Extra button and the column it
    // opens, and the hints of its pages and its music room (two layouts each)
    US_UI_TEXT_GALLERY = US_FORMATS_TEXT_UI_IDS_GALLERY,
    US_UI_TEXT_CG = US_FORMATS_TEXT_UI_IDS_CG,
    US_UI_TEXT_REPLAY = US_FORMATS_TEXT_UI_IDS_REPLAY,
    US_UI_TEXT_MUSIC_ROOM = US_FORMATS_TEXT_UI_IDS_MUSIC_ROOM,
    US_UI_TEXT_BACK = US_FORMATS_TEXT_UI_IDS_BACK,
    US_UI_TEXT_HINT_GALLERY = US_FORMATS_TEXT_UI_IDS_HINT_GALLERY,
    US_UI_TEXT_HINT_REPLAY = US_FORMATS_TEXT_UI_IDS_HINT_REPLAY,
    US_UI_TEXT_HINT_MUSIC = US_FORMATS_TEXT_UI_IDS_HINT_MUSIC,
    // the 16 hex digits 0-9, a-f, one glyph each at the area's left edge (DIGITS ... DIGITS + 15)
    US_UI_TEXT_DIGITS = US_FORMATS_TEXT_UI_DIGITS,
    // error -(f << 8 | n)'s message (f, n < 16): two layouts at ERRORS + 2 (16 f + n)
    US_UI_TEXT_ERRORS = US_FORMATS_TEXT_UI_ERRORS,
    // the voice mute table's characters' names, one each in the table's order (us_ui_setup_t.characters), then the save
    // strings' panel lines, one each in the save list's strings' order (us_ui_setup_t.strings)
    US_UI_TEXT_CHARACTERS = US_FORMATS_TEXT_UI_CHARACTERS,
} us_ui_text_t;

// What ui needs at boot.
typedef struct us_ui_setup_t {
    const us_text_t *text;        // the session's text (play's): its backlog, the font ui's texts are drawn in
    const us_text_block_t *texts; // the interface texts (us_ui_text_t), resident; NULL: none (nothing is written)
    const uint8_t *characters;    // the script directory's [script.character] records: the voice mutes' keys
    uint32_t character_count;     // their number
    uint32_t speeds;              // the script directory's text speeds (at least one)
    const char *game_title;       // the save dialogs' title (the game's), resident
    const uint8_t *strings;       // the save list's strings ([text.strings]: the text class's asset 1), resident; NULL:
                                  // none (a save's subtitle and detail then name no scene and no comment)
    uint32_t strings_bytes;       // their bytes
    bool cross_confirms;          // pad's us_pad_cross_confirms: texts naming buttons take their cross layout
    const uint8_t *layout;        // the interface layout (the ui class's asset 0, resident): its menus' art items
                                  // ([ui.art]); NULL: none (the provisional lists)
    uint32_t layout_bytes;
    const uint8_t *gallery; // the gallery's definition ([ui.gallery]: the ui class's asset the layout names, resident);
                            // NULL: none (no Extra button on the title)
    uint32_t gallery_bytes;
} us_ui_setup_t;

// What `app` tells ui each frame, after the VM step and before the draw (us_ui_frame).
typedef struct us_ui_frame_t {
    uint64_t scene_us;     // the scene time the frame shows (us_play_scene_time): the choice overlay's fades
    uint64_t play_ms;      // the session's play time: a save's header, the last choice's, its detail's
    us_key_site_t scene;   // the SAVE_INFO that set the scene's name (play's us_play_info; kind 0: none): a save's
                           // subtitle is its string in the save list's strings, looked up when a save starts
    us_key_site_t comment; // the SAVE_INFO that set the comment, as scene: the first line of a save's detail
    uint32_t date;         // SAVE_INFO's in-game date, month << 8 | day (0: none): the detail's next line
    bool session;          // a reading session runs: the in-game menus may open
    bool save_ok;          // a save may be taken now (a resumable wait, MODE save_allowed: INV-SCR-5)
    bool load_ok;          // a load may replace the session now (MODE load_allowed)
    bool extra;            // the title offers its extra chapter: the package names one and its global flag is set
    bool auto_mode;        // the player's auto mode is on (us_play_auto_mode): the reading's mark, the menu's auto
    bool skipping;         // skip mode runs (us_play_skipping): the reading's mark
    uint8_t pad[2];
    // bit k: the config's speaker k may be switched (its global flag us_ui_speaker_flag(k) set, or none named: ruling
    // LR-286 (c)); a speaker that may not is drawn greyed and passed over
    uint32_t speakers;
    // the gallery's unlocks (ui.md section 2 Gallery): the seen registry's words of `seen_bits` bits (play's: one bit
    // per original command, ADR-0075) and the global flags' words (the VM's, limits.gflag bits); NULL: none known yet
    const uint32_t *seen;
    uint32_t seen_bits;
    const uint32_t *gflags;
} us_ui_frame_t;

// What the player's input of a frame asks of the reading session (`app` hands it to us_play_input as play's
// us_play_input_t, field for field): Confirm pressed (advance, complete the typing, end a clickable wait), the skip
// button held (or skip mode the in-game menu started), the auto button pressed (or the menu's auto), and `blocked`
// while nothing may reach the session (a screen of ui open, the window hidden by the player: INV-SCR-8).
typedef struct us_ui_reading_t {
    bool confirm;
    bool skip;
    bool auto_toggle;
    bool blocked;
} us_ui_reading_t;

// The player's settings (ADR-0082; the `config` section of the system record; the copy's rows, ruling LR-286 (c)):
// `app` hands the reading's to play (us_play_set_config: text_speed, auto_wait, effects, skip_unread, window,
// voice_stop), the volumes to audio (us_audio_masters) and the mutes to the voice ops (us_ui_voice_muted) when ui asks
// (US_UI_REQ_CONFIG); ui itself keeps the choices' (skip and auto after a choice). The first boot's are the copy's
// defaults (0c1564e2cb5ec77f:421-444).
typedef struct us_ui_config_t {
    uint32_t text_speed; // an index of the speed table (first boot: runtime.play.params.text_speed_default)
    uint32_t auto_wait;  // an index of the auto table (first boot: runtime.play.params.auto_wait_default)
    // the levels audio plays music, SE and voices at, 0 ... US_AUDIO_LEVEL_FULL: each its own volume less what the
    // master volume takes away, as the copy mixes them (1e8e670b4402f093:48-92: max(0, own + master - full))
    uint32_t music;
    uint32_t se;
    uint32_t voice;
    uint32_t layout; // the button layout: 0, the default of ui.md section 1 (the only one until the owner's review)
    uint32_t window; // the message window's transparency, 0 (its panel at the full level) ... steps - 1 (first boot:
                     // runtime.text.params.window_transparency_default; ruling LR-126)
    bool skip_unread;
    bool effects;    // screen effects (first boot: on)
    bool voice_stop; // advancing past a line stops its voice (first boot: off, voices play to their end:
                     // a99abe5292620a89:287-305)
    // a choice leaves skip mode, auto mode off after it (first boot: off, the mode the choice suspended goes on:
    // b566d4fa0f3a2c1c:263-311)
    bool choice_stops_skip;
    bool choice_stops_auto;
    uint8_t pad[3];
} us_ui_config_t;

// What ui asks of `app` (us_ui_requests), bits. The settings changed: hand us_ui_config to play and audio.
#define US_UI_REQ_CONFIG (1u << 0u)
// A game record was applied (a load, a quick load, continue, the last choice): resume the session from it.
#define US_UI_REQ_LOADED (1u << 1u)
// The title's new game: a session from the package's entry (app's: the header's entry).
#define US_UI_REQ_NEW_GAME (1u << 2u)
// The title's or the in-game menu's exit: the game ends (ruling LR-261), as HOME's quit does.
#define US_UI_REQ_EXIT (1u << 3u)
// The in-game menu's title: end the session and show the title (us_ui_title).
#define US_UI_REQ_TITLE (1u << 4u)
// The retry screen's Confirm: retry the failed action.
#define US_UI_REQ_RETRY (1u << 5u)
// The error screen's Confirm: append the crash record and quit.
#define US_UI_REQ_QUIT (1u << 6u)
// The title's extra chapter: a session from the package's extra root (app's: the header's extra_entry; LR-210).
#define US_UI_REQ_EXTRA (1u << 7u)
// The gallery's scene replay: a session from the unit us_ui_replay_unit names; its end comes back to the gallery's
// replay pages (us_ui_title), and while it runs no save or load is offered (e3dd504bb9e48c4b:506-514).
#define US_UI_REQ_REPLAY (1u << 8u)

// Starts ui at boot (again for a new instance in the host tests), after save's us_save_init and the font's
// us_text_font_ready: takes its buffers from `arena` (spec/modules.toml runtime.ui ram_bytes: the choice's option
// records, the glyph runs it draws, the voice mutes), registers the system record's `config` section with save, and
// starts with no screen, no choice, the window not hidden, no key held, no error and the first boot's settings.
// Errors: us_mem_arena_take's (US_E_MEM_BUDGET, US_E_MEM_SEALED); US_E_PACK_ASSET for an interface text whose records
// leave the block's or name a glyph beyond the font, or save list's strings that are not the format's (entries past
// the asset or out of key order, a string past its end). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_init(const us_ui_setup_t *setup, us_mem_arena_t *arena);

// The interface pieces (ui.md section 2; formats.toml [ui.layout]): the layout `layout` of `bytes` bytes (the ui
// class's asset 0, resident) and its pieces' pictures `pieces[k]` of `piece_bytes[k]` bytes (the class's assets 1 to
// its count in order, each read whole into a resident buffer), as the window's panel pictures by window style (text's
// us_text_set_panel): out[0] the ADV frame's, out[1] the NVL backdrop's, bit s of *set where out[s] is one. Pure; the
// buffers are only read. Errors: US_E_VM_BAD_HEADER for a layout or a picture the format does not allow (a count past
// formats ui.layout.pieces_max or other than `count`, a piece twice or unknown, a picture other than one 8888 frame at
// native scale, its tiles past its bytes or short of its rectangle, its rectangle off the screen); *set is then 0.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_art(const uint8_t *layout, uint32_t bytes, const us_dma_buf_t *pieces,
                                 const uint32_t *piece_bytes, uint32_t count, us_text_panel_t out[US_TEXT_PANELS],
                                 uint32_t *set);

// The pad's sample of this frame (frame phase 1, us_pad_sample's): updates the buttons' edges and key repeat and
// applies them to the open screen, else to the open choice or menu and the reading layout (ui.md section 1: Confirm
// advances or picks the selected option, Cancel and START open the in-game menu (Cancel answers back on MENU's
// screen), SELECT the quick save menu, the triangle hides and shows the window, the square opens the backlog, R held
// skips, L switches auto mode, the D-pad and the stick move a list's selection), and returns what reaches the
// session. A press that opens or closes a screen or shows the hidden window does nothing else. Main.
US_THREADS(main)
us_ui_reading_t us_ui_input(const us_pad_t *pad);

// This frame's facts from `app` (after the VM step, before the draw; `f` copied): the scene time, the play time,
// whether a save or a load may be taken, the title's chapters, the player's modes (the reading shows a mark of auto
// mode or skip mode in its corner, the in-game menu's auto its state, ON or OFF, and sets the other). Main.
US_THREADS(main)
void us_ui_frame(const us_ui_frame_t *f);

// What ui asks of `app` since the last call (US_UI_REQ_* bits), which it clears. Main.
US_THREADS(main)
uint32_t us_ui_requests(void);

// Shows the title (`app`, at boot after the splash and on US_UI_REQ_TITLE): the session's overlays and views closed.
// Main.
US_THREADS(main)
void us_ui_title(void);

// The unit the scene replay US_UI_REQ_REPLAY asked for starts at ([script.unit] index). Main.
US_THREADS(main)
uint32_t us_ui_replay_unit(void);

// The screen that takes the pad now. Main.
US_THREADS(main)
us_ui_screen_t us_ui_screen(void);

// Whether the message window's text is not drawn: the player has hidden it (the triangle), or a screen of ui covers
// the scene (the backlog, the menus, the config, the error screen; the display list's room is then ui's). `app` draws
// the frame without the window's text (us_render_draw with no text). Main.
US_THREADS(main)
bool us_ui_window_hidden(void);

// Whether the reading must not advance: a screen of ui is open or the window hidden by the player (audio.md section 7:
// opening the backlog pauses the VM; system.md section 2: a dialog holds the clocks). `app` then runs no VM step and
// holds the session's clocks. Main.
US_THREADS(main)
bool us_ui_pauses_session(void);

// The player's settings now. Main.
US_THREADS(main)
const us_ui_config_t *us_ui_config(void);

// Whether the config mutes the voices of character `character` (VOICE_PLAY's index into the voice mute table, the
// copy's speakers; one beyond the table: never). Main.
US_THREADS(main)
bool us_ui_voice_muted(uint32_t character);

// The global flag whose setting lets the config's speaker `k` be switched (the copy's greyed button until then:
// 0c1564e2cb5ec77f:133-136, 415-419), as the menus' art names it; UINT32_MAX when none is named (a package without the
// art: it may always be). Main.
US_THREADS(main)
uint32_t us_ui_speaker_flag(uint32_t k);

// play's choice_open hook (us_play_hooks_t; spec/modules.toml [meta.callbacks]), at the CHOICE's start: its options,
// `count` page indices `pages` of block `b`, are copied (the block stays only while the CHOICE runs) and shown, the
// first selected, the overlay fading in over `fade_us` from the scene time `in_us`; they take input from the first
// us_ui_choice_take; after the answer is taken the overlay fades out over `fade_us` from `out_us` after the frame that
// took it, and closes. A count of none or beyond limits.choice_options, a page beyond the block's, one that is not a
// choice option, or records that leave the block's, name a glyph beyond the font or overflow ui's option records, are
// a package error (us_ui_error: US_E_VM_BAD_OP, US_E_VM_BAD_HEADER) and open nothing. `ctx` is the hooks' and unused.
// Main.
US_THREADS(main)
void us_ui_choice_open(void *ctx, const us_text_block_t *b, const uint32_t *pages, uint32_t count, uint64_t in_us,
                       uint32_t fade_us, uint32_t out_us);

// play's choice_pictures hook (us_play_hooks_t; spec/modules.toml [meta.callbacks]), after choice_open: the copy's
// pictures of the open choice's options (CHOICE_PICTURE; ruling LR-261), `pictures[k]` option k's asset (0: its text)
// and `places[k]` its top-left (x | y << 16), `count` the choice's options; each preloaded, the options drawn as
// their pictures once every one is resident (nothing of them until then), as their texts where one has none. `ctx` is
// the hooks' and unused. Main.
US_THREADS(main)
void us_ui_choice_pictures(void *ctx, const uint32_t *pictures, const uint32_t *places, uint32_t count);

// play's choice_take hook: the index of the option (or MENU's button, -1 for back) the player picked, once;
// US_UI_NO_ANSWER while there is none (or nothing is open). Its first call opens the options for input. `ctx` is the
// hooks' and unused. Main.
US_THREADS(main)
int32_t us_ui_choice_take(void *ctx);

// play's menu_open hook: MENU's definition `menu` ([asset.menu] and its items, `bytes` long) is up, `offered` holding
// per button whether the player may take it: ui shows its buttons as a centred list over the scene (each its label
// text, us_ui_setup_t.texts), the first offered selected, the others' labels dimmed; Confirm answers the selected
// button, Cancel back (-1). A definition of no buttons, more than limits.choice_options or past its bytes is a
// package error (us_ui_error: US_E_PACK_ASSET). `ctx` is the hooks' and unused. Main.
US_THREADS(main)
void us_ui_menu_open(void *ctx, const uint8_t *menu, uint32_t bytes, const bool *offered);

// Drives a running save or load request one frame (system.md section 2; us_save_update's place: after the frame's
// display list has completed and before the swap, where the utility draws over the frame) and acts on its outcome:
// a load applied asks for the session's resume (US_UI_REQ_LOADED), a failure shows its message as a notice. Counts
// down a notice's frames. Main.
US_THREADS(main)
void us_ui_dialogs(void);

// A safe point of the reading (a MSG wait, system.md section 1): the system record's save starts now when it is due
// (us_save_system_due with `battery_low`), no screen is open and no request runs; true when it started. It opens no
// screen: the session plays on while it writes (its record is the state of this moment), the notice Saving shows,
// and a request the player makes meanwhile waits for it (its screen busy), as the caller's own must
// (us_ui_request_running). Main.
US_THREADS(main)
bool us_ui_safe_point(bool battery_low);

// Whether a save or load request of ui's runs (the system record's save at a safe point among them) or waits for one:
// save takes one request at a time (us_save_start). Main.
US_THREADS(main)
bool us_ui_request_running(void);

// Whether the player's request waits for the system record's save under its busy screen (save.h us_save_still: what
// waits for that save urges its utility's start). Main.
US_THREADS(main)
bool us_ui_request_waiting(void);

// The player's request waiting for the system record's save is dropped, its screen back where it started (HOME's
// exit waits for nothing but a save write in flight: INV-SYS-4). Main.
US_THREADS(main)
void us_ui_drop_waiting(void);

// An error to show the player (system.md section 6): a fatal one opens the error screen (its message, its code, the
// site key `site` if not NULL, "press {confirm} to quit": US_UI_REQ_QUIT), a retry one the retry screen
// (US_UI_REQ_RETRY and back), a recover one a notice of its message while play goes on. Main.
US_THREADS(main)
void us_ui_error_show(us_err_t err, const us_key_site_t *site);

// The package error ui found (a choice's or a menu's malformed data), US_OK while none: `app` stops on it as on a
// step's fatal error. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_error(void);

// render's ui hook (render.h us_render_hooks_t ui_draw; spec/modules.toml [meta.callbacks]): draws the open screen,
// else the open choice or menu, and the notice, over everything else, nothing of the reading's while the window is
// hidden, into the display list being built: fills as premultiplied colour over the frame, texts through text's glyph
// draw. gpu.h's base draw state before and after. Only while a list is being built (gpu's asserts). Main.
US_THREADS(main)
void us_ui_draw(void);

// Whether this frame (us_ui_frame's) shows nothing new: a screen of the menus' art whose pictures are being read holds
// the last frame on screen (`app` draws none: render.h us_render_hold) instead of its provisional list, at most
// spec/modules.toml runtime.ui.params.art.wait_frames frames in a row; past them its provisional list shows, the
// opening counted (us_ui_art_late). A refused picture (no art coming) holds nothing. Main.
US_THREADS(main)
bool us_ui_holds_frame(void);

// The screens of art that showed their provisional list because their pictures were not all resident within
// runtime.ui.params.art.wait_frames frames of holding, since us_ui_init. Main.
US_THREADS(main)
uint32_t us_ui_art_late(void);

// save's writer of the system record's `config` section (us_save_section_t; [meta.callbacks]). Main.
US_THREADS(main)
void us_ui_config_write(us_serial_t *w, void *ctx);

// save's reader of the `config` section: us_ui_config_read_layout of the layout the record holds
// (us_save_read_version). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_config_read(us_serial_t *r, bool apply, void *ctx);

// Reads a `config` section of layout `version`: 3, this build's, or 2, the one before it (migrated: the copy's rows it
// lacked at their first boot's values, its muted characters' keys, which named voice prefixes, dropped); checks every
// value (a speed or auto setting beyond the tables, a volume beyond its steps, a flag or layout this build does not
// know: US_E_SAVE_CORRUPT; layout 3: a muted speaker's key the voice mute table lacks: US_E_SAVE_REVISION), then with
// `apply` sets the settings and asks for their hand-over (US_UI_REQ_CONFIG). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_config_read_layout(us_serial_t *r, bool apply, uint32_t version);

#endif // US_UI_H
