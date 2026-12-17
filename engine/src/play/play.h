// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The reading session (docs/design/subsystems/script.md sections 4-9; ADR-0022, ADR-0031, ADR-0069, ADR-0087): the
// handlers of every op the VM does not run itself, on the VM's virtual clock. Each op's procedure is the bytecode
// spec's: its waits (timed waits, frame yields, hand-off yields to the original's own threads, yield loops, the
// player's input), the presents rule that decides where a hand-off yield or a typing poll crosses a vblank (the ops'
// draws, the running effects' present requests of analysis note A-16, the original's own threads: the animation
// queue, the removal records, the flipbooks, the frame sequences, the rain's redraws, the quake's hold), normal, auto
// and skip mode and the effect gate. The ops change the scene (`scene`), the window's text (`text`) and the sounds
// (`audio`) at their virtual times; PRELOAD and CALL keep the assets resident through the loader, the cache and the
// VM's script arena, a missing one being a residency stall that holds the clocks (script.md section 8). Choices and
// menus are handed to `ui`, movies to `video`, through the hooks `app` registers. The same code runs the host build,
// the trace oracle's host run (T-HOSTRUN) and the PSP; nothing here reads a wall clock but the step's budget.

#ifndef US_PLAY_H
#define US_PLAY_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "cache/cache.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "scene/scene.h"
#include "text/text.h"
#include "vm/vm.h"

// The small assets play holds itself (OBJ_TRACK's tracks, MENU's definitions, the headers of sounds and movies whose
// lengths time their waits; LR-14): this many at once, each up to the largest track (limits.keyframes keyframes).
#define US_PLAY_SMALL_SLOTS US_BUDGET_PLAY_SMALL_SLOTS
// The bytes of one small asset's slot: a track's header and limits.keyframes items, in whole DMA granules.
#define US_PLAY_SMALL_BYTES US_BUDGET_PLAY_SMALL_SLOT_BYTES
// The headers of sounds and movies play holds at once (one DMA granule each: their lengths time the waits).
#define US_PLAY_HEAD_SLOTS US_BUDGET_PLAY_HEAD_SLOTS
// The capture's room: the game record's sections play writes (position, scene, info), taken at each resumable op's
// start (spec/modules.toml runtime.play.params.capture_bytes).
#define US_PLAY_CAPTURE_BYTES US_BUDGET_PLAY_CAPTURE_BYTES
// The asset keys play remembers by asset id (a save names assets by key; the unit blocks' key tables give them).
#define US_PLAY_KEY_CACHE 64u

// The player's settings play reads (the config screen's, `[save.system]` config; ui owns them): the auto-wait
// setting (an index of the script header's auto table), the typing speed (an index of its speed table), the message
// window's transparency (its text's panel: us_text_window_transparency), whether screen effects are on (the effect
// gate, INV-SCR-7) and whether skip mode skips unseen lines too.
typedef struct us_play_config_t {
    uint32_t auto_wait;
    uint32_t text_speed;
    uint32_t window;
    bool effects;
    bool skip_unread;
    bool voice_stop; // a line's click wait ending stops the voices still sounding (the copy's voice stop; ruling LR-286
                     // (c))
    uint8_t pad[1];
} us_play_config_t;

// The player's input of one frame, as `ui` maps the pad (ui.md section 1): `confirm` pressed (advance, end a
// clickable wait), `skip` held, `auto_toggle` pressed, and `blocked` while a menu, the backlog or a system dialog is
// open (no input then reaches the session, INV-SCR-8).
typedef struct us_play_input_t {
    bool confirm;
    bool skip;
    bool auto_toggle;
    bool blocked;
} us_play_input_t;

// What play hands over (spec/modules.toml [meta.callbacks]), registered by `app`; NULL members are none. In auto
// mode with no ui (the trace oracle's host run) a choice takes its first option and a menu its first button offered.
typedef struct us_play_hooks_t {
    // CHOICE, at its start: its options (`count` pages of the running unit's block `b`, in option order; the block
    // stays only while the CHOICE runs) are shown in the options window, which fades in over `fade_us` from the
    // virtual time `in_us` (the open procedure's options lead after the window's own fades) and, once the answer has
    // been taken, fades out over `fade_us` from `out_us` after the vblank that took it (the close's hold and lead);
    // the options are up for the player's input from the first `choice_take` (the procedure's end). ui shows them
    // until the fade out has run.
    void (*choice_open)(void *ctx, const us_text_block_t *b, const uint32_t *pages, uint32_t count, uint64_t in_us,
                        uint32_t fade_us, uint32_t out_us);
    // The player's answer to the open choice or menu: an option's index (a menu's button, or -1 for back), or
    // US_PLAY_NO_ANSWER while there is none yet. Called once per step while the session waits for it, before the
    // step's ops: an answer ends the wait at the step's vblank.
    int32_t (*choice_take)(void *ctx);
    // After choice_open: the copy's pictures of the options (the CHOICE_PICTURE ops after the CHOICE; ruling LR-261),
    // `pictures[k]` option k's asset (0: its text) and `places[k]` its top-left (x | y << 16), `count` the options.
    // NULL: none told.
    void (*choice_pictures)(void *ctx, const uint32_t *pictures, const uint32_t *places, uint32_t count);
    // MENU: the menu definition `menu` (formats.toml [asset.menu] and its items, `bytes` long) is up; `offered` holds
    // per button whether its enabling flag is set.
    void (*menu_open)(void *ctx, const uint8_t *menu, uint32_t bytes, const bool *offered);
    // MOVIE: plays movie asset `asset` now, after its lead (the scene hidden meanwhile); `skippable`: whether the
    // player may skip it (its skip rule: always, or if_seen for a movie seen before). The session waits until
    // `movie_done`. NULL (the trace oracle's host run): the session times the movie by its header's length.
    void (*movie_play)(void *ctx, uint32_t asset, bool skippable);
    // Whether the movie `movie_play` started has ended (polled once per step while the session waits for it; the wait
    // ends at that step's vblank). Set exactly when movie_play is.
    bool (*movie_done)(void *ctx);
    // VOICE_PLAY: whether the config mutes the voices of character `character` (the op's index into the script
    // directory's voice mute table); a muted voice is not played, as in skip mode. NULL: none is muted.
    bool (*voice_muted)(void *ctx, uint32_t character);
    // Each op as it ends: its unit and word, the op, its virtual start and end (the host run's trace, the breadcrumbs).
    void (*trace)(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us);
    // A monotonic real-time clock in microseconds (it may wrap) for the VM step's budget (INV-TIME-4); NULL: none.
    uint32_t (*clock_us)(void *ctx);
    // The play time in ms (app's count of the session's reading) a record taken now keeps: the last choice's, taken
    // at each CHOICE's start (system.md section 1). NULL: 0.
    uint64_t (*play_ms)(void *ctx);
    void *ctx;
} us_play_hooks_t;

// `choice_take` while the player has not answered.
#define US_PLAY_NO_ANSWER INT32_MIN

// The script directory's tables play reads (the script class's asset 0, resident from boot; ruling LR-4).
typedef struct us_play_directory_t {
    const us_script_header_t *header;
    const uint8_t *units;          // header->units [script.unit] records
    const uint8_t *files;          // header->files [script.file] records (the site keys' file and revision)
    const uint8_t *auto_table;     // US_FORMATS_SCRIPT_HEADER_AUTO_TABLE_ENTRIES u32: us per byte per auto-wait setting
    const uint8_t *speeds;         // header->speeds [script.speed] records
    const uint16_t *const *curves; // the curve tables (257 samples each) by curve index: curves[k], k 1 ...
                                   // header->curves (index 0, the linear curve, has none)
    const uint8_t *curve_recs;     // header->curves [script.curve] records (each table's key, then its samples)
    const uint8_t *characters;     // header->characters [script.character] records: the voice mute table's keys
} us_play_directory_t;

// Reads the script directory `dir` of `bytes` bytes (the script class's asset 0, resident from boot; formats.toml
// [script.header] and its sections, each 64-byte aligned) into `*header` and `*out`, the curve tables' samples into
// `curves` by curve index (US_LIMIT_CURVES pointers into `dir`, which must outlive the session; [0] NULL, the linear
// curve). Errors: US_E_VM_BAD_HEADER when a section leaves the directory's bytes, the speed table or the unit table is
// empty, the tables exceed limits.curves less the linear one, or the entry (a new game's unit) is not below the units.
// Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_play_directory_read(const uint8_t *dir, uint32_t bytes, us_script_header_t *header,
                                              const uint16_t *curves[US_LIMIT_CURVES], us_play_directory_t *out);

// A small asset play holds (US_PLAY_SMALL_SLOTS of them).
typedef struct us_play_small_t {
    uint32_t asset;
    uint32_t bytes;
    uint32_t tag;   // its load's tag
    uint32_t used;  // the step that needed it last (the least recently needed goes first)
    uint8_t state;  // play.c's small-slot states
    uint8_t pinned; // a PRELOAD pinned it until its use
    uint8_t pad[2];
} us_play_small_t;

// The session's internals (play_int.h).
struct us_play_ledger_t;
// The session's sounds: the clip loads and the channels (play_sound.c).
struct us_play_snd_t;
// A deferred change of the scene or the text (play_int.h).
struct us_play_visual_t;

// The game record's sections play writes, as of the last resumable op's start (play_save.c): written at that start,
// copied into a save while the op runs; a load stages a record's sections here for the session's resume.
typedef struct us_play_capture_t {
    uint8_t *buf;    // US_PLAY_CAPTURE_BYTES from play's arena: the position's, the scene's and the info's regions
    uint32_t at[3];  // where each region starts in buf
    uint32_t len[3]; // each section's bytes in its region
    bool ok;         // the running op's capture: a save may be taken
    uint8_t staged;  // a bit per section a load staged; all three: the next step resumes the session
    uint8_t resume;  // the resume's stage (play_save.c), 0 none
    uint8_t prep;    // a load's prepare (play_load.c): 0 none, reading the record's blocks, reading the session's back
    bool prep_reading; // the prepare's block read is out
    bool prep_tables;  // the scene held the running unit's tables when the prepare began
    bool registered;   // the sections are registered with save (us_play_save_register): CHOICE takes the last choice
    uint8_t pad;
    us_err_t prep_err; // a refused prepare's error, returned once the session's blocks are back
    uint32_t modes;    // the staged position's mode word
    int64_t shift;     // the last resume's restart of the line's voice (us later than it was played)
    uint32_t taken;    // captures taken so far, and the last one's error (US_OK: `ok`): the host run's report of
    us_err_t err;      // each capture against US_PLAY_CAPTURE_BYTES (ruling LR-54)
} us_play_capture_t;

// A loaded backlog's lookups (play_backlog.c): the block read into the free space between the arena's ends, and the
// block that space held, read again once every entry is found.
typedef struct us_play_backlog_t {
    uint32_t unit;   // the unit whose block lies at `at` (UINT32_MAX: none)
    uint32_t at;     // its arena offset
    uint32_t reload; // the unit of the stall's block in the slot the lookups displaced (UINT32_MAX: none)
    uint32_t ahead[US_BUDGET_VM_PREFETCH_BLOCKS_MAX]; // the running level's blocks read ahead they displaced, in order
    uint32_t ahead_for[US_BUDGET_VM_PREFETCH_BLOCKS_MAX]; // the unit each was read for (US_VM_NONE: the level's own)
    uint32_t aheads;
    bool on;      // lookups under way (the free space between the arena's ends lent)
    bool reading; // the block's read is out
    uint8_t pad[2];
} us_play_backlog_t;

// An asset id and its key (us_play_t's cache).
typedef struct us_play_akey_t {
    uint64_t key;
    uint32_t asset;
    uint32_t pad;
} us_play_akey_t;

// What ends an op's wait before its time (us_play_op_t.mask): the player's confirm (a clickable wait).
#define US_PLAY_ENDS_CLICK 0x1u
// Skip mode entered during the wait (a wait on changes: WAIT_FX but a record's loop, a waiting COMMIT_NOW).
#define US_PLAY_ENDS_SKIP 0x2u

// The session's per-op procedure state (play.c): where a handler's procedure stands across its waits.
typedef struct us_play_op_t {
    int64_t now; // the procedure's virtual time
    int64_t t0;  // the op's start as the trace shows it
    int64_t end; // the end the procedure reaches
    int64_t a;   // procedure scratch kept across its waits
    int64_t b;
    int64_t c;
    int64_t d;
    int64_t e;
    int64_t f;
    uint32_t stage; // the stage reached (0: the op's start)
    uint32_t n;
    uint32_t m;
    uint32_t k;
    uint32_t mask;  // what ends the op's wait early: US_PLAY_ENDS_CLICK (a clickable one), US_PLAY_ENDS_SKIP
    uint32_t stall; // the asset an op's residency stall waits for (0: none)
    uint32_t code;  // the op
    uint32_t arg;   // WAIT_UNTIL's variable, WAIT_FX's target (what a click ends)
    bool staged;
    bool event;     // the procedure waits for an event (the player, a resident asset)
    bool presented; // the op's start presented (a MSG's: its first poll waited for the next vblank)
    uint8_t pad;
} us_play_op_t;

// The session. The caller allocates it (app's state; the host tests' statics) and reads it through the functions
// below; its fields are this module's. It holds the VM, the scene and the window's text it drives.
typedef struct us_play_t {
    us_vm_t vm;
    us_scene_t scene;
    us_text_t text;
    us_vm_handlers_t handlers;
    us_play_hooks_t hooks;
    us_play_directory_t dir;
    us_play_config_t config;
    struct us_play_ledger_t *led;     // from play's arena
    struct us_play_visual_t *visuals; // from play's arena, US_PLAY_VISUALS
    struct us_play_snd_t *snd;        // from play's arena
    uint32_t visual_count;
    us_play_op_t op;
    us_text_block_t block;   // the running unit's text sections (the block us_vm_block gives)
    const uint8_t *block_at; // the block they were read from
    uint32_t sections_unit;  // and its unit (another unit's block may lie there later: the arena's two ends)
    // the small assets
    us_dma_buf_t small_buf;
    us_play_small_t small[US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS];
    us_mem_ring_t replies; // the loader's completions of play's requests
    uint32_t next_tag;
    uint32_t steps;
    // the unit blocks' loads
    uint32_t block_unit;
    uint32_t block_tag;
    bool block_loading;
    // the modes of the player
    bool auto_mode;
    bool skipping;
    bool stalled;      // a residency stall: the clocks are held until it ends
    bool confirmed;    // a confirm reached the session this step
    bool skip_latched; // a choice stopped skip: it runs again only once the skip key is pressed anew
    bool stall_run;    // the last step stopped on a residency stall of play's own (counted once per run)
    bool presented;    // the session has presented since its start or a load's resume: its load phase is over
    uint32_t speeds_count;
    uint32_t info_date;        // SAVE_INFO's in-game date, month << 8 | day (0: none)
    us_key_site_t info_key[2]; // the site keys of the SAVE_INFO ops that set the scene name and the comment (kind 0:
                               // none): a save finds their text in the save list's strings by them (formats.toml
                               // [text.strings])
    us_err_t failed;           // a fatal error a load reported
    us_play_capture_t cap;     // the saves' sections (play_save.c)
    us_play_backlog_t bl;      // a loaded backlog's lookups (play_backlog.c)
    us_play_akey_t akeys[US_PLAY_KEY_CACHE];
    uint32_t *seen;       // the seen registry, the header's seen_bits bits (play_seen.c)
    uint8_t revisions[8]; // the revision set: the SHA-256 prefix over the files' revisions
    // The movies seen, a bit per movie-class index ([save.system] seen_movie, ADR-0075: MOVIE marks its movie; the
    // if_seen skip rule reads it). The system save's seen section writes and reads it; a session start keeps it.
    uint64_t seen_movie;
    bool seen_reset; // a system load found another revision set and reset the registry
    uint8_t pad2[3];
} us_play_t;

// Sets up the session at boot (once, after the cache, the loader and the font): takes play's state from `arena`
// (spec/modules.toml runtime.play ram_bytes: the ledger, the deferred changes, the small assets' slots), the script
// arena for the VM (vm's), sets up the scene with the directory's curve tables and the text with `text_arena`, and
// registers `hooks` (copied). The text's font must still be read by the caller (us_text_font_dst, ready). Errors:
// us_mem_arena_take(_dma)'s (US_E_MEM_BUDGET, US_E_MEM_SEALED), us_vm_init's and us_scene_init's (US_E_VM_BAD_HEADER)
// and us_text_init's. Boot, main, once.
US_THREADS(main)
US_MUST_CHECK us_err_t us_play_init(us_play_t *p, us_mem_arena_t *arena, us_mem_arena_t *vm_arena,
                                    us_mem_arena_t *text_arena, const us_play_directory_t *dir, us_vm_grid_t grid,
                                    const us_play_hooks_t *hooks);

// Starts a reading session at unit `unit` (a unit the title enters) with RAND's seed `seed`: the VM at time 0, the
// scene and the ledger at their session start (window hidden, ADV, bar on, the player in control), the backlog
// empty, `config` the player's settings. The unit's block is read through the loader before the first op runs.
// Errors: us_vm_start's (US_E_VM_UNIT). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_play_start(us_play_t *p, uint32_t unit, uint32_t seed, const us_play_config_t *config);

// The player's settings changed (the config screen): they apply from the next op, the window's transparency from the
// next frame drawn. Main.
US_THREADS(main)
void us_play_set_config(us_play_t *p, const us_play_config_t *config);

// The player's input of this frame (frame phase 1, before us_play_step): a confirm ends the player's wait or a
// clickable one (completing a message's typing first, ending its auto wait), skip held runs skip mode while the script
// allows it (on a message's typing and wait the input, where skip-read lets it), the auto toggle switches auto mode,
// which a message waiting now follows (script.md section 6); nothing reaches the session while `blocked`, no confirm
// or skip while MODE player_control is off (the toggle does: the player's setting), and a confirm during a wait that
// is not clickable is discarded (INV-SCR-8). Main.
US_THREADS(main)
void us_play_input(us_play_t *p, const us_play_input_t *in);

// Whether the player's auto mode is on (ui shows it, and the in-game menu's auto its state). Main.
US_THREADS(main)
bool us_play_auto_mode(const us_play_t *p);

// Whether global flag `flag` is set (the VM's gflag, which the system record keeps; false beyond limits gflag): the
// title's extra chapter shows once its flag is (ruling LR-210). Main.
US_THREADS(main)
bool us_play_gflag(const us_play_t *p, uint32_t flag);

// The global flags' words (the VM's gflag, limits.gflag bits): what the gallery's unlocks read (ui.md section 2
// Gallery). Main.
US_THREADS(main)
const uint32_t *us_play_gflags(const us_play_t *p);

// The seen registry's words with its bits in *bits (play_seen.c, ADR-0075; NULL before us_play_seen_init): what the
// gallery's unlocks read. Main.
US_THREADS(main)
const uint32_t *us_play_seen_words(const us_play_t *p, uint32_t *bits);

// Whether skip mode runs now (the skip key held or the menu's skip, the script allowing it, skip-read not stopped at a
// line not seen): ui shows it. Main.
US_THREADS(main)
bool us_play_skipping(const us_play_t *p);

// The VM step of the current vblank (frame phase 3): takes the loader's replies to play's reads, runs the ops whose
// virtual starts fall before the next vblank (each op's procedure as far as its waits allow), then advances the scene
// to the next vblank, the time the frame shows. A residency stall (a unit block, a picture or a small asset an op
// needs that is not resident) stops there with its side effects done once and holds the clocks: us_play_stalled,
// and the caller then advances no vblank (us_play_advance with 0). Errors: the VM's (US_E_VM_*), the handlers'
// (US_E_VM_BAD_OP for an op the scene or text refuses, US_E_PACK_ASSET), a load's (US_E_PACK_ASSET, US_E_MEM_POOL);
// all fatal. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_play_step(us_play_t *p);

// Moves the session's clock by `vblanks` (frame phase 7: one normally, none while the clocks are held). Main.
US_THREADS(main)
void us_play_advance(us_play_t *p, uint32_t vblanks);

// Whether the session waits for the player's confirm (a WAIT_CLICK, a waiting message without auto mode): ui shows
// the cursor; the trace oracle's host run gives its input then. Main.
US_THREADS(main)
bool us_play_awaits_input(const us_play_t *p);

// Whether the last step stopped on a residency stall (the clocks are held until the loader delivers). Main.
US_THREADS(main)
bool us_play_stalled(const us_play_t *p);

// Whether the session stands in a MSG's waits (system.md section 1: the safe point where the system record is saved
// when due), no residency stall holding it. Main.
US_THREADS(main)
bool us_play_msg_wait(const us_play_t *p);

// Whether the session's picture (its scene with the full-screen effects, and the window's text) stays as the frame of
// the last step drew it through the scene time `span_us` past that frame's, as far as the session decides it (system.md
// section 1: the still frame a background save's utility starts on, ruling LR-296): it stands in a MSG's wait whose
// typing has ended and that holds it beyond that time (us_play_msg_wait; the auto advance's earliest return, an auto
// page turn's time, or the player's confirm, which only the player brings sooner), not skipping, no deferred change
// waiting, and neither the scene (us_scene_still) nor the window's text (us_text_still) moves. Main.
US_THREADS(main)
bool us_play_still(const us_play_t *p, uint64_t span_us);

// What the session's sounds did: the plays that found their clip not resident (each a residency stall, diag
// US_DIAG_CLIP_MISSES; none on the plan), the clip loads begun and given back, the loads the clip region or the loop
// pool had no room for, and the loads resident now.
typedef struct us_play_sound_stats_t {
    uint32_t misses;
    uint32_t loads;
    uint32_t frees;
    uint32_t no_room;
    uint32_t resident;
} us_play_sound_stats_t;

// The session's sound statistics. Main.
US_THREADS(main)
us_play_sound_stats_t us_play_sound_stats(const us_play_t *p);

// The game save's `audio` section (formats.toml save.game audio, layout 1; save.h us_save_write_t, `ctx` the
// session): the music channels (asset key, level, the running ramp's target and time left, sample position), the
// looping SE channels (asset key, level, block position), the line's voice (asset key) and the timer base, every
// position on the session's clock. Main.
US_THREADS(main)
void us_play_audio_save(us_serial_t *w, void *ctx);

// Reads the section us_play_audio_save wrote (save.h us_save_read_t): `apply` false checks it (US_E_SAVE_CORRUPT for
// counts other than the limits', a level above full, a short section); `apply` true keeps it for the resumed
// session, which restores its channels at its first steps once the resumed unit's block gives the keys' ids. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_play_audio_load(us_serial_t *r, bool apply, void *ctx);

// Whether the session has ended (END, or a RET with an empty call stack). Main.
US_THREADS(main)
bool us_play_ended(const us_play_t *p);

// The virtual time the frame of the last step shows (the vblank after its ops): the scene time render draws at.
US_THREADS(main)
uint64_t us_play_scene_time(const us_play_t *p);

// Ends a running full-screen transition at its end state now (system.md section 3, resume branch 6B: its snapshot did
// not survive the suspend in VRAM; a pending one's batch applies first); the session's timing runs on as it would
// have (the transition op's wait ends where it was to end, the frame shows the end state meanwhile). No transition
// running: nothing. Errors: a staged op's (US_E_VM_BAD_OP), fatal. Main, at the resume, before the clocks resume.
US_THREADS(main)
US_MUST_CHECK us_err_t us_play_transition_finish(us_play_t *p);

// ---- saves (system.md sections 1 and 3; formats.toml [save.game] position, scene, info, [save.system] flags, seen) --

// Registers the session's sections with `save` (spec/modules.toml [meta.callbacks] save_sections): in the game
// record `position` (the VM's: us_vm_position_write), `scene` (the scene's state, us_scene_save, then the session's
// timing state of it: the running effects, the staged batch, the original's own threads, the sounds' ends) and
// `info` (the SAVE_INFO ops' site keys and the date), each as the session captured it at the resumable op's start;
// in the system record `flags` (the VM's gflag and gwork) and `seen` (the revision set and the seen registry). A
// load's sections are checked by their owners; then play's prepare (us_save_register_prepare, ruling LR-35) reads the
// record's call stack into the script arena over the running session's blocks with the clocks held and looks every
// key of the position, the scene, the info and the audio sections up in them: when one fails the load is refused
// (US_E_SAVE_REVISION) once the running session's blocks are read back, and the session runs on as it was; else every
// section is applied (play's staged) and the next us_play_step resumes the session from them, in the blocks the
// prepare read. While a load's request runs the session takes no step (ui holds it). From then on each CHOICE's start
// takes the in-RAM "back to the last choice" record (us_save_last_choice_take, ruling LR-38: play takes it as it takes
// the capture) with the hooks' play_ms; a CHOICE whose state could not be captured leaves none. Boot, after
// us_save_init and us_play_init, once. Main.
US_THREADS(main)
void us_play_save_register(us_play_t *p);

// Whether a save may be taken now (system.md section 1): the session runs a resumable op (MSG, CHOICE, MENU, WAIT,
// WAIT_CLICK) whose state it captured at its start, no residency stall or resume holds it, and no MODE save_allowed 0
// has run (a save is allowed until one does, as skip is). Main.
US_THREADS(main)
bool us_play_save_allowed(const us_play_t *p);

// Whether a load may be started from the session (no MODE load_allowed 0 has run). Main.
US_THREADS(main)
bool us_play_load_allowed(const us_play_t *p);

// Finds a loaded backlog's entries again (text.md section 6, ruling LR-35): the game record's backlog section keeps
// each entry's MSG site key and voice key only, so after a load the entries hold no glyphs until the backlog view
// opens; then, a few each call, newest first, each entry's line is found again in its unit's block (one on the call
// stack, or read into the free space between the arena's ends; the blocks read ahead it displaced are read again after)
// by the ops before its site: the page bound, what the messages since the line's start revealed, over the pages it ran
// on, and its voice by its key (a choice's log: the option the choice's variable holds; BACKLOG_ADD's: its page). An
// entry that cannot be found (no site, a site the unit lacks) leaves the backlog. *done once none is left. `app` calls
// it each frame while the backlog view is open; ui shows the view once none is left. Only while the session takes no
// step (ui holds it). Errors: a broken package's (US_E_PACK_ASSET), fatal. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_play_backlog_step(us_play_t *p, bool *done);

// Whether the last system load found another revision set and reset the seen registry (text.md section 7): true
// once, for ui's one-time notice. Main.
US_THREADS(main)
bool us_play_seen_reset(us_play_t *p);

// What a save slot shows (SAVE_INFO): the site keys of the ops that set the scene name and the comment (kind 0: none),
// whose text ui finds in the save list's strings (formats.toml [text.strings]: by the key alone, so after a load too,
// whether the op's unit is on the call stack or not), and the in-game date, month << 8 | day (0: none). Main.
US_THREADS(main)
void us_play_info(const us_play_t *p, us_key_site_t *scene_name, us_key_site_t *comment, uint32_t *date);

#endif // US_PLAY_H
