// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// ui's internal interface between its files: the buttons' edges and key repeat (ui_input.c), the lists of buttons
// every list screen shares (ui_list.c), the choice overlay and MENU's screen (ui_choice.c), the backlog view
// (ui_backlog.c), the in-game, quick save and title menus (ui_panel.c), the config and its save section
// (ui_config.c), the save and load requests, the notices and the error screen (ui_sys.c), the draw of the frame's
// primitives (ui_draw.c), and the module's state with the public calls (ui.c). Each screen lays itself out as a list
// of primitives, fills and glyph runs in screen pixels, which the draw emits and the host tests and the smoke read.
// Not a public header: only ui's own files, its host tests and its smoke include it.

#ifndef US_UI_INT_H
#define US_UI_INT_H

#include "cache/cache.h"
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "save/save.h"
#include "scene/scene.h"
#include "ui/ui.h"

// The buttons that repeat while held (the directions and the shoulders, which page a list or change a value).
#define US_UI_REPEATS 6u
// The most primitives a frame's screen lays out: a list's buttons, labels and values, the backlog's entries' runs,
// the error screen's lines, with the notice over any of them.
#define US_UI_PRIMS 96u
// A [text.page] style (formats.toml): a choice option's page.
#define US_UI_STYLE_CHOICE 3u
// The glyph records ui keeps of a choice's options, and gathers for one run it draws: a page's worth.
#define US_UI_RECORDS US_TEXT_PAGE_GLYPHS
// The most buttons a list of the script's holds (a choice's options, a MENU's buttons).
#define US_UI_ITEMS US_LIMIT_CHOICE_OPTIONS
// Full opacity (the scene's levels: the window's, text's glyph draw's).
#define US_UI_FULL US_SCENE_LEVEL_FULL

// The buttons of the frames so far: held now (the stick's directions folded into the D-pad's bits), pressed in this
// frame, and fired in this frame (pressed, or a repeating button's repeat falling due).
typedef struct us_ui_keys_t {
    uint32_t held;
    uint32_t pressed;
    uint32_t fired;
    uint32_t frames[US_UI_REPEATS]; // frames each repeating button has been held since its press
} us_ui_keys_t;

// A list of buttons (ADR-0068's text buttons; ui.md section 3): `count` items, the one selected, the first of those
// shown when they do not all fit.
typedef struct us_ui_list_t {
    uint32_t count;
    uint32_t selected;
    uint32_t first;
} us_ui_list_t;

// What a primitive draws.
typedef enum us_ui_prim_kind_t {
    US_UI_PRIM_FILL = 0,   // `r` filled with `abgr` (premultiplied) over the frame
    US_UI_PRIM_OPTION = 1, // the glyph records of the open choice's option `index`, its text area's origin at (x, y)
    US_UI_PRIM_PLATE = 2,  // the name plate's records of backlog entry `index` (back from the newest) at (x, y)
    US_UI_PRIM_LINE = 3,   // the line's records of backlog entry `index` at (x, y)
    US_UI_PRIM_TEXT = 4,   // interface text `index` (us_ui_text_t's numbering) at (x, y)
    US_UI_PRIM_HEX = 5,    // the low `index` hex digits of `value`, the most significant first, from (x, y) on
    US_UI_PRIM_ART = 6,    // the menus' art item `index` (us_ui_menuart_item) at (x, y)
    US_UI_PRIM_CHOICE = 7, // the open choice's option `index` as its picture (its state: selected or not) at (x, y)
    // a date of the save screen from (x, y) on, a digit's cell (runtime.ui.params.error.digit_pitch) a character in the
    // copy's form YYYY/MM/DD  hh:mm:ss (a34e400c5c19a32d:236): `value` us_ui_date_pack's, 0 the empty slot's dashes
    US_UI_PRIM_DATE = 8,
    US_UI_PRIM_THUMB = 9, // the save screen's snapshot scaled into `r` (us_ui_save_thumb_draw)
    // a rectangle `r` (x0, y0, x1, y1 of its full frame) of the gallery's picture `index` (an asset id: a thumbnail
    // sheet or a viewer picture the gallery holds resident this frame) at (x, y), 1:1 (us_ui_gallery_draw)
    US_UI_PRIM_GALLERY = 10,
} us_ui_prim_kind_t;

// One primitive of a frame, in screen pixels. A glyph run (every kind but a fill) draws at `opacity` (0 ...
// US_UI_FULL) the records whose baseline (y plus the record's y) lies in [r.y0, r.y1), every record when r is empty.
typedef struct us_ui_prim_t {
    us_ui_prim_kind_t kind;
    us_gpu_rect_t r;
    uint32_t abgr;
    int32_t x;
    int32_t y;
    uint32_t index;
    uint32_t opacity;
    uint64_t value;
    bool coloured;   // a glyph run in `colour` over its baked shadow in `shadow` (us_text_draw_glyphs_in), not the
                     // palette's
    uint32_t colour; // straight 0xAABBGGRR
    uint32_t shadow;
} us_ui_prim_t;

// A frame's primitives being laid out: `n` of US_UI_PRIMS used.
typedef struct us_ui_prims_t {
    us_ui_prim_t p[US_UI_PRIMS];
    uint32_t n;
} us_ui_prims_t;

// The open choice (ADR-0068): its options' records copied at its start, the list, the answer not yet taken, and the
// options window's times (play's: the fade in from in_us, the fade out from out_at once the answer is taken).
typedef struct us_ui_choice_t {
    us_ui_list_t list;
    us_text_glyph_t *rec;         // the options' records (ui's arena, US_UI_RECORDS)
    uint32_t first[US_UI_ITEMS];  // each option's first record in rec
    uint32_t glyphs[US_UI_ITEMS]; // and its records
    uint32_t count;               // 0: no choice open
    int32_t answer;               // the option picked and not yet taken, US_UI_NO_ANSWER until then
    uint64_t in_us;
    uint64_t out_at;
    uint32_t fade_us;
    uint32_t out_us;
    bool up;      // play has polled: the options take input
    bool closing; // the answer was taken: the overlay fades out from out_at, then closes
    bool art;     // every option has its picture (us_ui_choice_set_pictures) and each is resident this frame
    bool pending; // every option has its picture and not all are resident: nothing is drawn yet, no input taken
    bool texts;   // an option has no picture or one the cache refused: the options are drawn as their texts
    uint8_t pad[3];
    // the copy's pictures of the options (CHOICE_PICTURE; ruling LR-261): each its asset (0: its text) and its place
    // (x | y << 16), and while resident this frame the cache's picture
    uint32_t picture[US_UI_ITEMS];
    uint32_t place[US_UI_ITEMS];
    const us_cache_pic_t *pic[US_UI_ITEMS];
    // while the pictures are shown, whether each lies wholly on the screen at its place: the cursor rests only on
    // those (a choice the owner had cropped keeps options off the screen; ui.md section 3)
    bool shown[US_UI_ITEMS];
} us_ui_choice_t;

// MENU's screen (ADR-0068, ui.md section 2's chapter menu): its buttons' labels and whether each may be taken.
typedef struct us_ui_script_t {
    us_ui_list_t list;
    uint32_t label[US_UI_ITEMS]; // each button's label: an interface text's id
    bool enabled[US_UI_ITEMS];
    uint32_t count; // 0: none open
    int32_t answer; // a button, -1 for back, US_UI_NO_ANSWER until then
    bool up;
    uint8_t pad[3];
} us_ui_script_t;

// No backlog entry (us_ui_backlog_t selected, playing).
#define US_UI_BACKLOG_NONE UINT32_MAX

// The backlog view (text.md section 6): the entry under the cursor (an entry with a voice the view shows; none while it
// shows none) and the entry shown lowest, each counted back from the newest (0); the entry whose voices replay in turn,
// the next of them and the frames until it is asked; the voice asked last and the voices asked since the view opened.
typedef struct us_ui_backlog_t {
    uint32_t selected; // US_UI_BACKLOG_NONE: none
    uint32_t bottom;
    uint32_t playing; // US_UI_BACKLOG_NONE: none
    uint32_t next;
    uint32_t wait;
    uint32_t replay; // an asset id (0: none asked)
    uint32_t asked;
    bool sounding; // the voice asked last has not ended (audio's us_audio_replay_sounding)
    uint8_t pad[3];
} us_ui_backlog_t;

// The in-game menu, the quick save menu and the title (ui.md section 2).
typedef enum us_ui_panel_t {
    US_UI_PANEL_MENU = 0,
    US_UI_PANEL_QUICK = 1,
    US_UI_PANEL_TITLE = 2,
    US_UI_PANEL_EXTRA = 3, // the title's second column, which its Extra button opens (ui.md section 2 Gallery)
} us_ui_panel_t;

// What a button of a panel does.
typedef enum us_ui_act_t {
    US_UI_ACT_NONE = 0,
    US_UI_ACT_SAVE = 1,
    US_UI_ACT_LOAD = 2,
    US_UI_ACT_QUICK_SAVE = 3,
    US_UI_ACT_QUICK_LOAD = 4,
    US_UI_ACT_LAST_CHOICE = 5,
    US_UI_ACT_BACKLOG = 6,
    US_UI_ACT_AUTO = 7,
    US_UI_ACT_SKIP = 8,
    US_UI_ACT_CONFIG = 9,
    US_UI_ACT_TITLE = 10,
    US_UI_ACT_NEW_GAME = 11,
    US_UI_ACT_CONTINUE = 12,
    US_UI_ACT_HIDE = 13,      // the in-game menu's hide the window: as the triangle (ruling LR-261)
    US_UI_ACT_EXTRA = 14,     // the title's extra chapter (ruling LR-210)
    US_UI_ACT_EXIT = 15,      // the title's and the in-game menu's exit (ruling LR-261)
    US_UI_ACT_OVERWRITE = 16, // the save screen's save over a slot that holds one (asked first)
    US_UI_ACT_GALLERY = 17,   // the title's Extra: its second column (01b1723b5f91e89c:149, :155)
    US_UI_ACT_CG = 18,        // the second column's CG pages
    US_UI_ACT_REPLAY = 19,    // its scene replay's pages
    US_UI_ACT_MUSIC = 20,     // its music room
    US_UI_ACT_BACK = 21,      // its Back: the title's first column
} us_ui_act_t;

// What decides which panel buttons may be taken now, and what the in-game menu's auto shows.
typedef struct us_ui_able_t {
    bool save;     // us_ui_frame_t save_ok
    bool load;     // load_ok
    bool extra;    // the title's extra chapter is offered (us_ui_frame_t extra): its button is there at all
    bool gallery;  // the title's Extra button is there (the gallery's definition and either global flag)
    bool music;    // the second column's music room button is there (either of its global flags)
    bool pictures; // the second column's CG and scene replay buttons are there (the gallery's global flag)
    bool replay;   // the session is the gallery's scene replay: no save or load (e3dd504bb9e48c4b:506-514)
    bool art;      // the panel is drawn from the menus' art (us_ui_menuart_frame: all its pictures resident)
    bool backlog;  // the backlog has entries
    bool auto_on;  // auto mode is on (us_ui_frame_t auto_mode): the auto button's value, ON or OFF
} us_ui_able_t;

// ---- primitives (ui_draw.c) ----------------------------------------------------------------------------------------

// `abgr` (premultiplied) at `opacity` (0 ... US_UI_FULL): every channel scaled, so it stays premultiplied.
US_THREADS(main)
uint32_t us_ui_scale(uint32_t abgr, uint32_t opacity);

// Adds a fill of `r` with `abgr` to `l` (an empty rectangle adds nothing; past US_UI_PRIMS asserted).
US_THREADS(main)
void us_ui_prims_fill(us_ui_prims_t *l, us_gpu_rect_t r, uint32_t abgr);

// Adds a glyph run of `kind` (not a fill or digits) for `index` at (x, y) and `opacity`, every record drawn, to `l`
// (past US_UI_PRIMS asserted); returns it, for a clip.
US_THREADS(main)
us_ui_prim_t *us_ui_prims_run(us_ui_prims_t *l, us_ui_prim_kind_t kind, uint32_t index, int32_t x, int32_t y,
                              uint32_t opacity);

// Appends art item `item` (us_ui_menuart_item) drawn with its rectangle's top-left at (x, y) at `opacity` (0 ...
// US_UI_FULL). Main.
US_THREADS(main)
void us_ui_prims_art(us_ui_prims_t *l, uint32_t item, int32_t x, int32_t y, uint32_t opacity);

// Appends the part (sx, sy, w, h) of art item `item`'s rectangle (from its top-left) drawn at (x, y) at `opacity`: a
// track's button of the music room's list. Main.
US_THREADS(main)
void us_ui_prims_art_part(us_ui_prims_t *l, uint32_t item, us_gpu_rect_t part, int32_t x, int32_t y, uint32_t opacity);

// Adds the low `digits` hex digits of `value` from (x, y) on, runtime.ui.params.error.digit_pitch apart.
US_THREADS(main)
void us_ui_prims_hex(us_ui_prims_t *l, uint64_t value, uint32_t digits, int32_t x, int32_t y);

// Adds a glyph run of `kind` (us_ui_prims_run's, or a date) for `index` and `value` at (x, y), fully opaque, in
// `colour` over its shadow in `shadow` (straight 0xAABBGGRR).
US_THREADS(main)
void us_ui_prims_run_in(us_ui_prims_t *l, us_ui_prim_kind_t kind, uint32_t index, uint64_t value, int32_t x, int32_t y,
                        uint32_t colour, uint32_t shadow);

// Adds the mark of the mode that runs in the reading's corner (runtime.ui.params.mode) under frame `f`: Skip while skip
// mode runs, else Auto while auto mode is on, else none.
US_THREADS(main)
void us_ui_mode_prims(const us_ui_frame_t *f, us_ui_prims_t *l);

// Adds the save screen's snapshot scaled into `r`.
US_THREADS(main)
void us_ui_prims_thumb(us_ui_prims_t *l, us_gpu_rect_t r);

// A date of the save screen as US_UI_PRIM_DATE's value (0 for an empty slot; any date of the slot index's is not 0).
US_THREADS(main)
uint64_t us_ui_date_pack(uint32_t year, uint32_t month, uint32_t day, uint32_t hour, uint32_t minute, uint32_t second);

// Emits the primitives of `l` in order into the display list being built: each fill as premultiplied colour over the
// frame (ONE, ONE_MINUS_SRC_ALPHA), each run's records gathered into `buf` (US_UI_RECORDS) and drawn through text's
// glyph draw (us_text_draw_glyphs) of `t`; gpu's base draw state before and after.
US_THREADS(main)
void us_ui_emit(const us_ui_prims_t *l, const us_text_t *t, us_text_glyph_t *buf);

// ---- the buttons (ui_input.c) --------------------------------------------------------------------------------------

// Takes the pad's sample of this frame into `k`: the stick's offset of at least runtime.ui.params.stick_move_min in
// an axis holds that direction's D-pad bit; a button held now and not in the last frame is pressed; a repeating one
// fires at its press, after runtime.ui.params.repeat_delay_frames and then every repeat_interval_frames while held.
US_THREADS(main)
void us_ui_keys_update(us_ui_keys_t *k, const us_pad_t *pad);

// ---- lists of buttons (ui_list.c) ----------------------------------------------------------------------------------

// Starts `l` on `count` items, the first that `enabled` allows selected (NULL: all may be), shown from the top.
US_THREADS(main)
void us_ui_list_start(us_ui_list_t *l, uint32_t count, const bool *enabled);

// A list's input of a frame: an up or down that fires moves the selection to the item before or after that `enabled`
// allows (NULL: all), wrapping round the list; the items shown follow it.
US_THREADS(main)
void us_ui_list_input(us_ui_list_t *l, const us_ui_keys_t *k, const bool *enabled);

// The buttons a list shows at once: as many as fit the screen's height within the choice overlay's margins.
US_THREADS(main)
uint32_t us_ui_list_rows(void);

// The items `l` shows now (from its first).
US_THREADS(main)
uint32_t us_ui_list_shown(const us_ui_list_t *l);

// The button frame of the `row`-th item shown (below us_ui_list_shown): a centred list of buttons of the choice
// window's text area with the frame's margins (runtime.ui.params.choice), `gap` apart.
US_THREADS(main)
us_gpu_rect_t us_ui_list_button(const us_ui_list_t *l, uint32_t row);

// Lays the `row`-th shown item's button frame out into `l` at `opacity` (the selected one in its colour) and returns
// its text area's top-left in *x, *y.
US_THREADS(main)
void us_ui_list_frame(const us_ui_list_t *list, uint32_t row, uint32_t opacity, us_ui_prims_t *l, int32_t *x,
                      int32_t *y);

// ---- the choice overlay and MENU's screen (ui_choice.c) ------------------------------------------------------------

// Opens choice `c` (its record buffer set) on `count` option pages `pages` of block `b`, their records copied through
// `t` (us_text_records), the first selected, the options window's times as us_ui_choice_open has them. Errors:
// US_E_VM_BAD_OP for a count of none or beyond limits.choice_options, a page beyond the block's, one whose style is
// not a choice option's, or options whose records overflow US_UI_RECORDS; US_E_VM_BAD_HEADER for records that leave
// the block's or name a glyph beyond the font; `c` is then closed.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_choice_start(us_ui_choice_t *c, const us_text_t *t, const us_text_block_t *b,
                                          const uint32_t *pages, uint32_t count, uint64_t in_us, uint32_t fade_us,
                                          uint32_t out_us);

// The open choice's input of a frame, once it takes input (up, not answered, not closing): the list's moves, Confirm
// pressed picks the selected option.
US_THREADS(main)
void us_ui_choice_input(us_ui_choice_t *c, const us_ui_keys_t *k);

// play's poll at the scene time `now_us`: the first opens the options for input; the answer, once (the overlay then
// fades out from now_us plus the close's delay); US_UI_NO_ANSWER while there is none.
US_THREADS(main)
int32_t us_ui_choice_poll(us_ui_choice_t *c, uint64_t now_us);

// The overlay's opacity at `now_us` (0 ... US_UI_FULL): fading in from in_us, full, fading out from out_at; once
// the fade out has run the choice closes.
US_THREADS(main)
uint32_t us_ui_choice_level(us_ui_choice_t *c, uint64_t now_us);

// The copy's pictures of choice `c`'s options (ruling LR-261): `pictures[k]` option k's (0: its text), `places[k]`
// its top-left (x | y << 16); each preloaded and pinned. The options are pictures only when every one has its
// picture and the cache takes each (`texts` otherwise: all are their texts). Main.
US_THREADS(main)
void us_ui_choice_set_pictures(us_ui_choice_t *c, const uint32_t *pictures, const uint32_t *places, uint32_t count);

// This frame's pictures of choice `c` (frame phase ui): each resident one needed (pinned for the frame and the next),
// each other asked for again; `c->art` whether every option has its picture and all are resident, `c->pending`
// whether they will be (nothing drawn, no input taken until then). Main.
US_THREADS(main)
void us_ui_choice_art(us_ui_choice_t *c);

// Draws option `option`'s picture of choice `c` in its state (selected: under the cursor) at (x, y), every channel at
// `level` (0 ... US_TEXT_OPAQUE). Main.
US_THREADS(main)
void us_ui_choice_draw_picture(const us_ui_choice_t *c, uint32_t option, int32_t x, int32_t y, uint32_t level);

// Lays the open choice out into `l` at `opacity`: the options shown as the list's buttons, each with its option's
// text inside the frame's margins.
US_THREADS(main)
void us_ui_choice_prims(const us_ui_choice_t *c, uint32_t opacity, us_ui_prims_t *l);

// Opens MENU's screen `m` on definition `menu` of `bytes` bytes with `offered` per button (a label the interface
// texts lack draws nothing). Errors: US_E_PACK_ASSET for no buttons, more than US_UI_ITEMS or a definition past its
// bytes; `m` is then closed.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_script_start(us_ui_script_t *m, const uint8_t *menu, uint32_t bytes, const bool *offered);

// MENU's screen's input of a frame, once it takes input: the list's moves over the offered buttons, Confirm picks
// the selected one, Cancel answers back (-1).
US_THREADS(main)
void us_ui_script_input(us_ui_script_t *m, const us_ui_keys_t *k);

// play's poll: the first opens the buttons for input; the answer once, which closes the screen.
US_THREADS(main)
int32_t us_ui_script_poll(us_ui_script_t *m);

// Lays MENU's screen out into `l`: the buttons shown, each with its label, a button not offered with its label at
// runtime.ui.params.menu.disabled_level.
US_THREADS(main)
void us_ui_script_prims(const us_ui_script_t *m, us_ui_prims_t *l);

// ---- the backlog view (ui_backlog.c) -------------------------------------------------------------------------------

// Opens view `v` on the newest entry, shown lowest.
US_THREADS(main)
void us_ui_backlog_open(us_ui_backlog_t *v);

// The backlog's frame over `t`'s entries, its input `k` (ui.md section 2; the original's backlog, census
// 3bff02683e192e35): the cursor is only ever on an entry with a voice (the original lets only those be clicked,
// :298-302, :453): an up that fires moves it to the nearest older one the view shows, or, with none, scrolls the view
// one entry older (the original's arrow, :156-161); a down likewise newer; L and R scroll the view a page of entries
// older and newer (its page buttons, :177-191), the cursor kept on the entry it was on while that one is shown, else on
// the shown one with a voice nearest it; Confirm replays the cursor's entry's voices in turn, each the backlog
// view's replay_gap_frames after the one before has ended (:100-116, :173-175: at once, a replay under way replaced);
// Cancel and the square close the view, the replay stopped (:217). True when the view closed.
US_THREADS(main)
bool us_ui_backlog_input(us_ui_backlog_t *v, const us_text_t *t, const us_ui_keys_t *k);

// The height in pixels backlog entry `back` (counted from the newest) takes in the view: a row for its name plate if
// it has one, and its line's rows (from its first baseline to its last, plus a row).
US_THREADS(main)
uint32_t us_ui_backlog_entry_h(const us_text_t *t, uint32_t back);

// Lays the view out into `l`: the screen dimmed, then from the entry shown lowest upwards every entry that fits the
// view's text area, the selected one over its highlight, each its name plate's run and its line's run, their rows
// kept to the view's text area.
US_THREADS(main)
void us_ui_backlog_prims(const us_ui_backlog_t *v, const us_text_t *t, us_ui_prims_t *l);

// ---- the in-game, quick save and title menus (ui_panel.c) ----------------------------------------------------------

// The buttons of panel `p` under `a` (the title's extra chapter is a button only while `a` offers it).
US_THREADS(main)
uint32_t us_ui_panel_items(us_ui_panel_t p, const us_ui_able_t *a);

// Which of `p`'s buttons may be taken under `a`, into `out` (us_ui_panel_items of them).
US_THREADS(main)
void us_ui_panel_able(us_ui_panel_t p, const us_ui_able_t *a, bool *out);

// What button `item` of `p` under `a` does.
US_THREADS(main)
us_ui_act_t us_ui_panel_act(us_ui_panel_t p, const us_ui_able_t *a, uint32_t item);

// Lays panel `p` out into `l`: the title's backdrop or the menus' dim over the screen, then its buttons as a list,
// each with its label, a button that cannot be taken with its label at runtime.ui.params.menu.disabled_level; the
// auto button's value, ON or OFF by `a`, in the config's value column (runtime.ui.params.config value_x).
US_THREADS(main)
void us_ui_panel_prims(us_ui_panel_t p, const us_ui_list_t *list, const bool *able, const us_ui_able_t *a,
                       us_ui_prims_t *l);

// The question before leaving (ruling LR-286 (a)): its two buttons, Yes first.
#define US_UI_ASK_BUTTONS 2u
#define US_UI_ASK_YES     0u
#define US_UI_ASK_NO      1u

// Opens the question before button `act` leaves the reading or the game (ruling LR-286 (a)), over screen `from`, No
// selected. Main.
US_THREADS(main)
void us_ui_ask_open(us_ui_act_t act, us_ui_screen_t from);

// The button that asked the open question. Main.
US_THREADS(main)
us_ui_act_t us_ui_ask_act(void);

// The screen the open question lies over. Main.
US_THREADS(main)
us_ui_screen_t us_ui_ask_from(void);

// The question's input of a frame: Cancel answers No; up, down, left and right move between Yes and No; Confirm answers
// the selected one. The answer (US_UI_ASK_YES or US_UI_ASK_NO), -1 while none. Main.
US_THREADS(main)
int32_t us_ui_ask_input(const us_ui_keys_t *k);

// Lays the open question (its line the asking button's interface text) out into `l` over the screen laid out before
// it: from the menus' art where `art` (the screen it lies over drawn from its art) and the art has its buttons: the
// copy's dim over that screen, the question's line centred above the buttons (runtime.ui.params.art ask_x, ask_gap),
// Yes and No at their items' places, the selected one in its state under the cursor; else the provisional list's dim,
// Yes and No as its buttons, the question a button's step above the first.
US_THREADS(main)
void us_ui_ask_prims(bool art, us_ui_prims_t *l);

// ---- the config (ui_config.c) --------------------------------------------------------------------------------------

// Starts the config at boot: the first boot's settings, the voice mutes' bits from `arena`, the system record's
// `config` section registered with save. Errors: us_mem_arena_take's.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_config_init(const us_ui_setup_t *setup, us_mem_arena_t *arena);

// Opens the config screen on its first row.
US_THREADS(main)
void us_ui_config_open(void);

// This frame's speakers that may be switched (us_ui_frame_t speakers). Main.
US_THREADS(main)
void us_ui_config_speakers(uint32_t speakers);

// The config screen's input of a frame: the list's moves over its rows, left and right (repeating) step the selected
// row's value (a switch flips), which asks for the settings' hand-over (US_UI_REQ_CONFIG). True when Cancel closed
// the screen.
US_THREADS(main)
bool us_ui_config_input(const us_ui_keys_t *k, bool art);

// Lays the config screen out into `l`: the menus' dim, then its rows as a list, each its label and its value (the ON
// or OFF text, or a bar of its steps).
US_THREADS(main)
void us_ui_config_prims(us_ui_prims_t *l, bool art);

// ---- requests, notices and the error screen (ui_sys.c) -------------------------------------------------------------

// Starts the requests' part at boot with the save dialogs' title and the save list's strings (formats.toml
// [text.strings]; NULL: none). Errors: US_E_PACK_ASSET for strings that are not the format's.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_sys_init(const char *game_title, const uint8_t *strings, uint32_t bytes);

// Fills ICON0 (us_save_icon_row) from the frame on screen, box-filtered down to its size (system.md section 1: the
// scene as it was when the menu opened); a save started after it carries it.
US_THREADS(main)
void us_ui_sys_icon(void);

// Starts save request `op` from screen `from` (where its end returns), a save's metadata from `f`: the subtitle the
// string of the SAVE_INFO that set the scene's name, the detail the comment's, the in-game date and the play time,
// each cut to its room before a character that does not fit whole. None running, asserted.
US_THREADS(main)
void us_ui_sys_start(us_save_op_t op, us_ui_screen_t from, const us_ui_frame_t *f);

// Starts manual slot `slot`'s request `op` (US_SAVE_MANUAL_SAVE with the slot's info, us_ui_save_info; or
// US_SAVE_MANUAL_LOAD) from screen `from`, as us_ui_sys_start. Main.
US_THREADS(main)
void us_ui_sys_start_slot(us_save_op_t op, uint32_t slot, us_ui_screen_t from, const us_ui_frame_t *f);

// The index of the save string at site (file, src) among the save list's strings, into *index; false when there is
// none. Main.
US_THREADS(main)
bool us_ui_sys_string_index(uint64_t file, uint32_t src, uint32_t *index);

// Starts the system record's save at a safe point of the reading (system.md section 1): no screen, the session
// playing on while it writes (its utility in the session's idle time: save.h us_save_meta_t background), the notice
// Saving meanwhile. None running, asserted.
US_THREADS(main)
void us_ui_sys_autosave(const us_ui_frame_t *f);

// Whether a request runs, and whether it is the system record's save us_ui_sys_autosave started.
US_THREADS(main)
bool us_ui_sys_running(void);
US_THREADS(main)
bool us_ui_sys_background(void);

// The screen the running request returns to, and a change of it (the title shown while it runs).
US_THREADS(main)
us_ui_screen_t us_ui_sys_from(void);
US_THREADS(main)
void us_ui_sys_return(us_ui_screen_t from);

// Drives the running request one frame: true when it ended in this frame, with its outcome, its op and the screen it
// started from.
US_THREADS(main)
bool us_ui_sys_update(us_save_outcome_t *out, us_save_op_t *op, us_ui_screen_t *from);

// Shows interface text `text` as the notice for runtime.ui.params.notice.frames frames.
US_THREADS(main)
void us_ui_notice(uint32_t text);

// One frame of the notice: its frames counted down.
US_THREADS(main)
void us_ui_notice_tick(void);

// Lays the notice out into `l` when one shows (a request without a dialog running shows Saving or Loading).
US_THREADS(main)
void us_ui_notice_prims(us_ui_prims_t *l);

// The message text of `err` in the layout of the system's confirm button: its two layouts' first,
// US_UI_TEXT_ERRORS + 2 (16 f + n) for err -(f << 8 | n), plus one for the cross.
US_THREADS(main)
uint32_t us_ui_error_text(us_err_t err);

// The layout of a text that names a button (its first id) for the system's confirm button.
US_THREADS(main)
uint32_t us_ui_text_button(uint32_t id);

// Opens the error screen on `err` with the site key `site` (NULL: none).
US_THREADS(main)
void us_ui_error_open(us_err_t err, const us_key_site_t *site);

// The error screen's input of a frame: Confirm pressed gives what it asks (US_UI_REQ_QUIT for a fatal error,
// US_UI_REQ_RETRY for a retry one), else 0.
US_THREADS(main)
uint32_t us_ui_error_input(const us_ui_keys_t *k);

// Lays the error screen out into `l`: the backdrop, the message, the code's line, the site key's line if any, the
// line that says what Confirm does.
US_THREADS(main)
void us_ui_error_prims(us_ui_prims_t *l);

// ---- the module's state (ui.c) -------------------------------------------------------------------------------------

// Adds `bits` (US_UI_REQ_*) to what ui asks of `app`.
US_THREADS(main)
void us_ui_request(uint32_t bits);

// The interface text block (NULL: none) and whether texts naming buttons take their cross layout.
US_THREADS(main)
const us_text_block_t *us_ui_texts(void);
US_THREADS(main)
bool us_ui_cross(void);

// Gathers the records run `p` draws (every kind but a fill) into `out` (room for `room`), in its text area's
// coordinates, those outside its clip left out: the choice's option, a backlog entry's plate or line, an interface
// text, the digits each moved by its pitch; returns their number (0 for a text the block lacks).
US_THREADS(main)
uint32_t us_ui_gather(const us_ui_prim_t *p, us_text_glyph_t *out, uint32_t room);

// The primitives of the frame as the state now lays them out (what us_ui_draw emits).
US_THREADS(main)
const us_ui_prims_t *us_ui_frame_prims(void);

// The open choice, MENU's screen and the backlog view, for the host tests.
US_THREADS(main)
const us_ui_choice_t *us_ui_choice_state(void);
US_THREADS(main)
const us_ui_script_t *us_ui_script_state(void);
US_THREADS(main)
const us_ui_backlog_t *us_ui_backlog_state(void);

// ---- the menus' art (ui_menuart.c; formats.toml [ui.art], ruling LR-261) -----------------------------------------

// Keeps the art items of interface layout `layout` (`bytes` long: the ui class's asset 0) after its pieces' items;
// NULL keeps none. Errors: US_E_VM_BAD_HEADER for a layout whose bytes are not its head and items, or an item of an
// unknown role or state or of no rectangle (none kept then). Main, at boot.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_menuart_set(const uint8_t *layout, uint32_t bytes);

// The index of the first art item of role `role` (formats.toml ui.art.roles) and state `state`; -1 when none. Main.
US_THREADS(main)
int32_t us_ui_menuart_find(uint32_t role, uint32_t state);

// Art item `k` (below us_ui_menuart_count, asserted). Main.
US_THREADS(main)
const us_ui_art_t *us_ui_menuart_item(uint32_t k);

// The art items kept. Main.
US_THREADS(main)
uint32_t us_ui_menuart_count(void);

// Whether screen `screen` has art items (the title, the in-game menu, the config). Main.
US_THREADS(main)
bool us_ui_menuart_has(us_ui_screen_t screen);

// This frame's art of screen `screen` (frame phase ui, before the draw): when it opens, each picture its items name is
// preloaded and pinned (us_cache_preload); each frame, each one resident is needed (us_cache_need: pinned for this
// frame and the next) and one not yet resident asked for again; whether all are resident and drawable (8888, one frame,
// stored 1:1), so the screen is drawn from its art. A screen without art: false. Main.
US_THREADS(main)
bool us_ui_menuart_frame(us_ui_screen_t screen);

// No art screen open any more: its pictures are no longer needed (the cache may evict them). Main.
US_THREADS(main)
void us_ui_menuart_close(void);

// This frame's hold (ui.h us_ui_holds_frame): `missing`, the open screen of art is not drawn from it this frame; it
// holds while the pictures us_ui_menuart_frame opened are still being read (none refused by the cache, which leaves the
// screen to its provisional list at once), at most runtime.ui.params.art.wait_frames frames in a row, past which the
// opening is counted (us_ui_art_late). Main, once a frame after us_ui_menuart_frame.
US_THREADS(main)
void us_ui_menuart_hold(bool missing);

// Draws art item `item` with its rectangle's top-left at (x, y), every channel at `level` (0 ... US_TEXT_OPAQUE),
// premultiplied over the frame (the caller's blend); nothing while its picture is not resident this frame. Main.
US_THREADS(main)
void us_ui_menuart_draw(uint32_t item, int32_t x, int32_t y, uint32_t level);

// Draws the part `part` (x0, y0, x1, y1 from its rectangle's top-left) of art item `item` at (x, y), as
// us_ui_menuart_draw. Main.
US_THREADS(main)
void us_ui_menuart_draw_part(uint32_t item, const us_gpu_rect_t *part, int32_t x, int32_t y, uint32_t level);

// Draws the rectangle (sx, sy, w, h) of picture `pic`'s full frame (a cache picture: 8888 tiles of
// formats.toml meta.tile_8888) at (x, y), 1:1, every channel at `level`, a sprite per tile it meets. Main.
US_THREADS(main)
void us_ui_picture_rect(const us_cache_pic_t *pic, int32_t sx, int32_t sy, int32_t w, int32_t h, int32_t x, int32_t y,
                        uint32_t level);

// ---- the save screen (ui_save.c) -----------------------------------------------------------------------------------

// What the save screen's input asks of ui.
typedef enum us_ui_save_act_t {
    US_UI_SAVE_NONE = 0,
    US_UI_SAVE_BACK = 1,  // back to the screen it opened from
    US_UI_SAVE_WRITE = 2, // write the slot under the cursor (us_ui_save_slot): it is empty
    US_UI_SAVE_ASK = 3,   // ask before writing over the save the slot under the cursor holds
    US_UI_SAVE_LOAD = 4,  // load the slot under the cursor
} us_ui_save_act_t;

// Takes the snapshot's device buffer (runtime.ui.params.thumb_bytes) from `arena`; the save strings' panel lines are
// the interface texts from `first_line` on. Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_save_init(us_mem_arena_t *arena, uint32_t first_line);

// Opens the screen loading, or saving where `can_save` (a session whose save may be taken now: the switch too), at the
// page and row the player left. Main.
US_THREADS(main)
void us_ui_save_open(bool loading, bool can_save);

// The slot under the cursor. Main.
US_THREADS(main)
uint32_t us_ui_save_slot(void);

// Whether the screen loads (else it saves). Main.
US_THREADS(main)
bool us_ui_save_loading(void);

// The screen's input of a frame: the cursor, the page and the switch move here; what else it asks is returned. Main.
US_THREADS(main)
us_ui_save_act_t us_ui_save_input(const us_ui_keys_t *k);

// The info the slot index keeps of a save taken now (`f`'s scene and comment sites). Main.
US_THREADS(main)
void us_ui_save_info(const us_ui_frame_t *f, uint8_t out[US_SAVE_SLOT_INFO_BYTES]);

// A frame of the open screen: when `idle` (no request of the player's runs or waits) and the slot under the cursor
// holds a valid save whose snapshot is not in the buffer (nor failed at its generation), starts its read. Main.
US_THREADS(main)
void us_ui_save_frame(bool idle);

// Whether a snapshot's read runs (no other request may start meanwhile). Main.
US_THREADS(main)
bool us_ui_save_reading(void);

// Drives the snapshot's read one frame (us_save_update's place in the frame): true while it runs. Main.
US_THREADS(main)
bool us_ui_save_read_update(void);

// Draws the snapshot, when the buffer holds the one of the slot under the cursor, scaled into `r` at `level` (0 ...
// US_TEXT_OPAQUE). Only while a list is being built. Main.
US_THREADS(main)
void us_ui_save_thumb_draw(const us_gpu_rect_t *r, uint32_t level);

// Lays the screen out into `l`: from its art items when `art` (its pictures resident) and the package has them, else
// the provisional screen. Main.
US_THREADS(main)
void us_ui_save_prims(us_ui_prims_t *l, bool art);

// The session's text ui was set up with (us_ui_setup_t text). Main.
US_THREADS(main)
const us_text_t *us_ui_session_text(void);

// The height of interface text `id`'s records from its first row's top to its last row's (0 for one row or none):
// the rows a save string's panel line takes. Main.
US_THREADS(main)
uint32_t us_ui_text_height(uint32_t id);

#include "ui/ui_gallery_int.h" // the gallery's part (ui_gallery.c, ui_music.c)

#endif // US_UI_INT_H
