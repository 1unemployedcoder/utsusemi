// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The application (architecture.md sections 5, 6, 8 and 9; system.md sections 1-7; ADR-0040, ADR-0052, ADR-0038,
// ADR-0006, ADR-0007, ADR-0041, ADR-0054): the boot order, the threads, the top-level state machine, the frame loop
// that runs the phases of spec/modules.toml [[meta.frame_phase]] over play, render, text, fx, audio, video, ui, the
// loader and the cache, the overrun policy of render.md section 6 and its counters, the wiring of every module into
// the product (play's hooks into ui and video, render's into text and ui, gpu's overlay driving the system dialogs,
// the save sections of play, audio and fx, ui's requests turned into sessions, loads and quits), HOME, sleep and
// resume at frame boundaries, the Memory Stick's retry, the fatal path and ui's error screen, the watchdog's heartbeat
// and the power tick. The PSP's `main` is app/psp/app_psp.c; a test EBOOT gives its own entry and the hooks below
// (testing.md T-SMOKE's test mode). Main thread only.

#ifndef US_APP_H
#define US_APP_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "diag/diag.h"
#include "gen/us_ops.h"
#include "pad/pad.h"
#include "play/play.h"

// The longest path app keeps (the package's folder, the crash record's file), its terminator included: io's.
#define US_APP_PATH_BYTES 128u

// The top-level states (architecture.md section 9): BOOT, then the title and the screens it opens.
typedef enum us_app_state_t {
    US_APP_BOOT = 0,    // boot: the modules, then the system record's load
    US_APP_TITLE = 1,   // the title (ui's screen; a test EBOOT's session hook starts its sessions instead)
    US_APP_PLAY = 2,    // a reading session
    US_APP_MENU = 3,    // the title's menus (ui)
    US_APP_GALLERY = 4, // the gallery (ui)
    US_APP_CONFIG = 5,  // the configuration (ui)
    US_APP_STATES = 6,  // the number of states above
} us_app_state_t;

// The overlays over any state (architecture.md section 9), as bits: each holds the clocks while it is up.
typedef enum us_app_overlay_t {
    US_APP_DIALOG = 1u << 0u,    // a system utility runs (system.md section 2; INV-SYS-6)
    US_APP_RETRY = 1u << 1u,     // the Memory Stick is gone: the retry screen (system.md section 4; INV-SYS-3)
    US_APP_SUSPENDED = 1u << 2u, // a suspend: from the power callback to the loader's reopen (system.md section 3)
    US_APP_ERROR = 1u << 3u,     // a fatal error: the error screen, then the exit (system.md section 6)
    US_APP_EXITING = 1u << 4u,   // HOME's quit: the exit path (system.md section 3; INV-SYS-4)
} us_app_overlay_t;

// What changes the state machine (us_app_transition).
typedef enum us_app_event_t {
    US_APP_EV_BOOTED = 0,        // boot is done: BOOT -> TITLE
    US_APP_EV_ENTER_PLAY = 1,    // the title starts a session: TITLE -> PLAY
    US_APP_EV_ENTER_MENU = 2,    // TITLE -> MENU (ui)
    US_APP_EV_ENTER_GALLERY = 3, // TITLE -> GALLERY (ui)
    US_APP_EV_ENTER_CONFIG = 4,  // TITLE -> CONFIG (ui)
    US_APP_EV_LEAVE = 5,         // back to the title: a session's end, a screen closed
    US_APP_EV_DIALOG_BEGIN = 6,  // a system utility starts
    US_APP_EV_DIALOG_END = 7,    // it has shut down
    US_APP_EV_RETRY_BEGIN = 8,   // the loader stopped on a removed Memory Stick
    US_APP_EV_RETRY_END = 9,     // the loader reads again
    US_APP_EV_SUSPEND = 10,      // the power callback reported a suspend
    US_APP_EV_RESUMED = 11,      // the resume is complete: the loader reopened and checked the package
    US_APP_EV_FATAL = 12,        // a fatal error
    US_APP_EV_EXIT = 13,         // HOME's quit
    US_APP_EVENTS = 14,          // the number of events above
} us_app_event_t;

// Where the state machine stands: the state and the overlays over it.
typedef struct us_app_view_t {
    us_app_state_t state;
    uint32_t overlays; // us_app_overlay_t bits
} us_app_view_t;

// The state machine (architecture.md section 9, system.md sections 2-6): the view after `e` in view `v`. BOOT leaves
// only for the title; the title enters PLAY, MENU, GALLERY or CONFIG and each leaves back to it; an overlay's begin and
// end set and clear its bit; a suspend is taken in every view but after the exit has begun, and its resume clears it;
// a fatal error and HOME's quit are taken in every view, the quit even over the error screen; once EXITING is up
// nothing else changes. An event a view does not take leaves it as it is. Pure; main.
US_THREADS(main)
us_app_view_t us_app_transition(us_app_view_t v, us_app_event_t e);

// Whether the session's clocks run in view `v`: PLAY with no overlay up (system.md sections 2-4: a dialog, the retry
// screen, a suspend, the error screen and the exit hold them). Pure; main.
US_THREADS(main)
bool us_app_clocks_run(us_app_view_t v);

// The phases of a drawn frame whose wall time a frame hook is given (architecture.md section 6; lane HITCHGE: the PSP's
// frames over the period put to the work that took them): the player's input with ui's requests, the loader's installs
// with render's frame start (the cache's), the VM step, fx's update, ui's facts and its safe point, the draw (render's
// list with text's and ui's draws). The fence and the vblank after them are the display's lines (us_gpu_facts_t).
typedef enum us_app_phase_t {
    US_APP_PHASE_INPUT = 0,
    US_APP_PHASE_LOADER = 1,
    US_APP_PHASE_STEP = 2,
    US_APP_PHASE_EFFECTS = 3,
    US_APP_PHASE_UI = 4,
    US_APP_PHASE_DRAW = 5,
    US_APP_PHASES = 6,
} us_app_phase_t;

// The parts of the draw phase a frame hook is given the wall time of (render.h us_render_part_t; lane CPUFRAME: the
// PSP's draw split): the plan, the layers, the composite, fx's effects, the window band.
#define US_APP_DRAW_PARTS 5u

// One frame as the frame hook sees it (after phase 7).
typedef struct us_app_frame_t {
    uint32_t frame;     // frames run since boot's first, from 0
    uint32_t vblanks;   // the vblanks the session's clock advanced by (0 while held)
    uint32_t elapsed;   // the display's vblanks since the previous frame's (1 on time; more: an overrun)
    uint64_t scene_us;  // the scene time the frame shows (us_play_scene_time)
    uint32_t target;    // the VRAM offset of the frame buffer this frame's list draws into (when `drawn`; the GE
                        // has finished it once us_gpu_drain returns)
    us_app_view_t view; // the state machine after the frame
    bool drawn;         // the frame was drawn whole (not a residency stall)
    bool session;       // a session runs (PLAY, or an overlay over it)
    uint8_t pad[2];
    uint32_t phase_us[US_APP_PHASES];    // each phase's wall time in a drawn frame (0: not run)
    uint32_t draw_us[US_APP_DRAW_PARTS]; // the draw phase's parts (render's us_render_part_t; 0: not reached)
} us_app_frame_t;

// What a test EBOOT (testing.md T-SMOKE's test mode) adds; a NULL member is none (the product sets none).
typedef struct us_app_hooks_t {
    // The title: the unit the next session starts at into *unit; false when none is to start (a test EBOOT then
    // exits). NULL: ui's title starts the sessions (the product).
    bool (*session)(void *ctx, uint32_t *unit);
    // The trace oracle's input (us_app_env_t oracle only): the player's input of this frame into *in (frame phase 1),
    // `awaits` whether the session waits for the player's confirm (us_play_awaits_input).
    void (*input)(void *ctx, bool awaits, us_play_input_t *in);
    // The pad's sample of this frame into *pad in place of pad's (frame phase 1; ui maps it); NULL: pad's sample.
    void (*pad)(void *ctx, us_pad_t *pad);
    // Each op as it ends (play's trace hook: unit, word, the op, its virtual start and end).
    void (*trace)(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us);
    // After each frame (phase 7 done): the GE draws the frame into `f->target`.
    void (*frame)(void *ctx, const us_app_frame_t *f);
    // In phase 7 once the GE is idle until the next hand-over (gpu.h us_gpu_idle_t; a test build's, lane CPUFRAME): the
    // display's scanline then (0 unless the frame recorder runs). NULL: none.
    void (*idle)(void *ctx, uint32_t line);
    // The fatal path, before the crash record and the exit: the error and where it was detected (`file` NULL when no
    // assertion or panic stopped the program).
    void (*stop)(void *ctx, us_err_t err, const char *file, uint32_t line);
    // A session's end, or the program's (HOME's quit, a fatal error): its record (us_app_end's), at the frame boundary
    // it ends at, before the title shows again or the exit begins (the frame-counter build writes perf.txt here).
    void (*end)(void *ctx, const us_diag_end_t *e);
    void *ctx;
} us_app_hooks_t;

// The frame recorder (below), which an entry may give the application.
typedef struct us_app_rec_t us_app_rec_t;

// What the entry gives the application.
typedef struct us_app_env_t {
    char root[US_APP_PATH_BYTES];  // the package's folder, ending in '/' ("" for the current one)
    char crash[US_APP_PATH_BYTES]; // the crash record's file (system.md section 6)
    char end[US_APP_PATH_BYTES];   // the file diag appends each end record's line to (system.md section 6; "": none)
    // Test mode (testing.md T-SMOKE, T-PIX): the session's clock is virtual, one vblank per frame whatever the
    // display's vblanks did (an overrun is still counted), and the VM step has no time budget (deterministic replay).
    bool test;
    // With `test`: the trace oracle's host run (T-HOSTRUN, whose op trace ir.timeline states): play is given no ui
    // and no movie hooks (a choice takes its first option, a menu its first offered button, a movie is timed by its
    // header), and the input hook's input reaches the session instead of ui's mapping of the pad.
    bool oracle;
    // Boots as a first boot (the frame-counter build's driven runs, its pad script's `boot first`): the system record
    // on the card is not read, so the session starts from the first boot's settings, seen flags and global variables,
    // the state the converter's timeline starts from (a record's seen flags hold frame yields, its global flags take
    // other branches: lane HWRUN3); the session's system saves still write the record. The product sets it false.
    bool first_boot;
    uint8_t pad;
    us_app_hooks_t hooks;
    // The frame recorder app fills after every frame (the frame-counter build's; NULL: none, the product), which turns
    // gpu's recording on at boot.
    us_app_rec_t *rec;
} us_app_env_t;

// Sets env's paths from the EBOOT's path `argv0` (the PSP's argv[0], "ms0:/PSP/GAME/<folder>/EBOOT.PBP"): the
// package's folder is the EBOOT's, the crash record that folder's crash.txt and the end records its perf.txt (system.md
// section 6). A path without a '/' (or NULL) gives the current folder. A folder longer than the room left for the
// record's name is cut to "". Pure; main.
US_THREADS(main)
void us_app_paths(const char *argv0, us_app_env_t *env);

// Boots the runtime (architecture.md section 8): the panic hook, sys and the clock (ADR-0006), diag and the watchdog's
// thread (the boot is watched, system.md section 7), every arena of spec/modules.toml as a partition block (the script
// arena of the package header's arena_floor, the script directory by its size), diag, gpu, the packs (pack starts io)
// and the script directory, the loader, the cache's pool (the planned pool, US_BUDGET_POOL_BLOCKS, from the largest
// block left, at least the header's pool_floor_blocks: INV-MEM-4, ruling LR-301), snd and audio, video and fx's
// particles over the shared media arena, save, the session with the text and its font and play's hooks into ui and
// video, the save sections (play's, audio's, fx's), ui (its config section), pad, the render hooks (text's glyph draw,
// ui's draw), gpu's overlay (the system dialogs) and, with env's frame recorder, gpu's recording (its cost into the
// recorder's gpu_ns). The loader's and the mixer's threads are us_app_threads'. Errors: the first module's that fails
// (US_E_MEM_BUDGET when the RAM falls short, the packs' and the directory's, US_E_THREAD, US_E_CODEC_INIT,
// US_E_MODULE_LOAD, ui's US_E_PACK_ASSET); all fatal. Boot, main, once.
US_THREADS(main)
US_MUST_CHECK us_err_t us_app_boot(const us_app_env_t *env);

// Starts the loader's and the audio thread of spec/modules.toml [meta.threads] (C-THR-1; the watchdog's started at
// boot), each registered with diag. Errors: US_E_THREAD. Boot, main, once, after us_app_boot.
US_THREADS(main)
US_MUST_CHECK us_err_t us_app_threads(void);

// What the frame loop does after a frame.
typedef enum us_app_next_t {
    US_APP_CONTINUE = 0, // run the next frame
    US_APP_QUIT = 1,     // the exit path is done: return to the system menu
} us_app_next_t;

// One frame of the loop (architecture.md section 6): the callbacks' events and the heartbeat, the pad through ui (or
// the oracle's input) and ui's requests, the loader's state, the frame's start (the cache's installs), the VM step,
// which advances the scene to the vblank the frame shows, fx's particles, ui's facts, the draw (the session's scene,
// or the screens' empty scene under ui's title, error and retry screens; a movie's frame while one plays), the
// frame's end at the vblank with the system dialog's update over it (render.md section 6's overrun policy: the
// session's clock advances by the vblanks elapsed, a missed vblank is counted), the power tick and the system
// record's safe point. A fatal error raises the error overlay; the error screen's confirm, the exit path's end or the
// end of a test EBOOT's last session return US_APP_QUIT. Main, after us_app_boot.
US_THREADS(main)
us_app_next_t us_app_frame(void);

// Ends the run the way HOME's quit does, without its end record: an entry's own end (the frame-counter build's
// scripted QUIT and its end once a direct session is done) takes the exit path of system.md section 3, after which
// us_app_frame returns US_APP_QUIT, so that no thread of the program is inside a firmware call when the entry hands
// the PSP back (INV-SYS-10: the mixer's thread returned, the loader parked with every file closed, the GE drained;
// PSPLink's reset on exit suspends every user thread where it stands, ruling LR-256). Main (an entry's hook).
US_THREADS(main)
void us_app_quit(void);

// The product's loop: us_app_boot, us_app_threads, us_app_frame until it quits, then the system menu (us_sys_exit).
// A boot failure takes the fatal path. Never returns. Main, once (the entry's only call).
US_THREADS(main)
US_NORETURN void us_app_run(const us_app_env_t *env);

// The frame loop's counters (render.md section 6, INV-TIME-3; T-HW-PERF reads them with diag's).
typedef struct us_app_stats_t {
    uint32_t frames;      // frames run
    uint32_t missed;      // frames that missed their vblank (each also counted in diag's US_DIAG_VBLANK_MISSES)
    uint32_t dropped;     // vblanks a late frame cost beyond its own (T-HW-PERF's dropped vblanks)
    uint32_t worst;       // the most vblanks one frame took
    uint32_t stalled;     // frames a residency stall held (nothing drawn, the last frame shown again)
    uint32_t held;        // frames the clocks were held in a session (a stall, an overlay)
    uint32_t sessions;    // sessions started
    uint32_t power_ticks; // power ticks given (INV-SYS-7)
    uint32_t suspends;    // suspends taken
    uint32_t resumes;     // resumes completed
    us_err_t error;       // the fatal error the error overlay shows (US_OK while none)
    us_err_t system_load; // how the boot's load of the system record ended (US_E_SAVE_NO_DATA on a first boot)
    us_err_t system_save; // how the last system record's save ended (US_OK before any)
} us_app_stats_t;

// The counters now. Main.
US_THREADS(main)
us_app_stats_t us_app_stats(void);

// The state machine now. Main.
US_THREADS(main)
us_app_view_t us_app_view(void);

// The last end record (system.md section 6): why the last session ended, or the program (HOME's quit, a fatal error),
// where and when; its reason is NULL while nothing has ended. Main.
US_THREADS(main)
const us_diag_end_t *us_app_end(void);

// ---- the frame recorder (render.md section 11; the frame-counter build's flash.log) ------------------------------

// The frames the recorder keeps: four seconds and more at 60 fps, the time the owner takes to mark a flash he saw.
#define US_APP_REC_FRAMES 256u
// The frames a dump waits for after a stale or raced frame triggered it, so that the ring holds what followed.
#define US_APP_REC_AFTER 30u
// The stale and raced dumps a run takes at most (a run that keeps triggering them is not stopped by the writes); the
// owner's marks and the entry's dumps are never refused.
#define US_APP_REC_DUMPS_MAX 16u

// What a frame was (us_app_rec_frame_t flags): a session runs.
#define US_APP_REC_SESSION 0x01u
// The session's clocks were held (a residency stall, an overlay).
#define US_APP_REC_HELD 0x02u
// A save request ran (app's, or ui's: the system record's autosave among them).
#define US_APP_REC_SAVING 0x04u
// The display scans out a page older than one shown before (by the page key).
#define US_APP_REC_STALE 0x08u
// The list handed to the GE draws a frame buffer the display reported, in effect or for the next frame (after the
// vblank asked for, both should be the one asked for: which of the two the firmware's report means is not measured).
#define US_APP_REC_RACE 0x10u
// The owner marked a flash here.
#define US_APP_REC_MARK 0x20u

// One frame as the recorder keeps it: gpu's facts of its end (us_gpu_facts_t; frame buffers as 0 FB0, 1 FB1, 2 none
// or another), the window's page it drew (text's serial and the records drawn) and the state around it. Numbers only.
typedef struct us_app_rec_frame_t {
    uint32_t frame;       // the frame (us_app_frame_t frame)
    uint32_t vcount;      // the vblank counter after its end
    uint32_t list;        // the list handed to the GE after the vblank (0: held)
    uint32_t done_vcount; // the vblank counter once the list before was complete
    uint32_t end_vcount;  // and as the frame's end began (the CPU at the fence)
    uint32_t copies;      // gpu's copies bits
    uint32_t serial;      // the window's page drawn: text's serial (0: no page drawn)
    uint32_t page;        // that page's index in its unit
    uint32_t ops;         // the VM ops run so far (diag's US_DIAG_OPS): the frame's place in the session's op trace
    uint16_t end_line;    // the display's scanlines: at the frame's end, after the fence, at the hand-over
    uint16_t done_line;
    uint16_t kick_line;
    uint16_t from;     // the page's records drawn: [from, to)
    uint16_t to;       //
    uint16_t cost_us;  // the recorder's own time in the frame (app's side)
    uint8_t drawn;     // the frame buffer the list draws
    uint8_t shown;     // the one the display was asked to show
    uint8_t seen;      // the one the display reported in effect
    uint8_t seen_next; // and the one it reported for the next frame
    uint8_t elapsed;   // vblanks since the frame before (at most 255)
    uint8_t plate;     // the name plate's records drawn (at most 255)
    uint8_t opacity;   // the window's opacity, 0 ... 255
    uint8_t feed;      // the form feed's level, 0 ... 255
    uint8_t screen;    // ui's screen (ui.h us_ui_screen_t)
    uint8_t flags;     // US_APP_REC_*
    uint8_t pad[3];
} us_app_rec_frame_t;

// Why a dump was taken.
typedef enum us_app_rec_reason_t {
    US_APP_REC_NONE = 0,   // none pending
    US_APP_REC_STALED = 1, // a stale frame, US_APP_REC_AFTER frames on
    US_APP_REC_RACED = 2,  // the run's first raced frame, US_APP_REC_AFTER frames on
    US_APP_REC_MARKED = 3, // the owner's mark, at the next frame
    US_APP_REC_ENDED = 4,  // the entry asked (the end of a session's play)
} us_app_rec_reason_t;

// The frame recorder (lane FLASH; render.md section 11): a ring of the last US_APP_REC_FRAMES frames and what it found.
// A frame's page key is text's serial and the first record it drew (0: no page drawn); a frame buffer holds the key of
// the frame whose list drew it last, and the display scans out the frame buffer it reports (else the one asked for; a
// raced frame's: the one being drawn).
// A frame is stale when the frame buffer scanned out holds a key older than the newest key shown so far: the owner's
// flash of an earlier page. A raced frame (its list draws the frame buffer scanned out) shows its own key too, where
// the GE has drawn already: so a display that latches a vblank late is stale at the second frame of a new page, the
// first having shown it. Zeroed by its owner; app fills it after every frame.
struct us_app_rec_t {
    us_app_rec_frame_t ring[US_APP_REC_FRAMES];
    uint32_t frames;      // frames recorded
    uint64_t holds[3];    // the page key of the frame FB0, FB1 hold (2: an unknown frame buffer, always 0)
    uint64_t newest;      // the newest page key shown
    uint32_t stale;       // stale frames
    uint32_t races;       // raced frames
    uint32_t marks;       // the owner's marks
    uint32_t dumps;       // dumps taken
    uint32_t auto_dumps;  // stale and raced dumps asked for
    uint32_t due;         // frames left before the pending dump
    uint32_t reason;      // its reason (us_app_rec_reason_t)
    uint32_t trigger;     // the frame that triggered it
    uint32_t cost_max_us; // the most one frame's recording took (app's side)
    uint64_t cost_sum_us; // over every frame recorded
    uint32_t gpu_ns;      // what gpu's recording calls take a frame (us_gpu_record's measurement at boot)
};

// Adds frame `f` to the ring: sets its stale and race flags, counts them, updates the keys the frame buffers hold and
// the newest key shown, and asks for a dump (the first race, a stale frame while none is pending, within
// US_APP_REC_DUMPS_MAX); `key` is f's page key. Pure; main.
US_THREADS(main)
void us_app_rec_add(us_app_rec_t *r, const us_app_rec_frame_t *f, uint64_t key);

// The owner's mark of a flash he saw (the frame-counter build's button combination): flags the last frame and asks for
// a dump at the next frame, unless one is pending (which then holds the mark). Main.
US_THREADS(main)
void us_app_rec_mark(us_app_rec_t *r);

// The pending dump, once its frames have passed (or at once with `now`, which takes one even with none pending, as
// US_APP_REC_ENDED): the ring as text into `out` (a header line of the counters, a line naming the columns, one line
// of numbers per frame, oldest first; cut at `bytes`), its length; 0 when none is ready. Main.
US_THREADS(main)
uint32_t us_app_rec_take(us_app_rec_t *r, bool now, char *out, uint32_t bytes);

#endif // US_APP_H
