// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// app's internals: the application's one state (app.c holds it), the boot's arenas, and the functions its files share
// (app.c the boot, the threads and the hooks app registers, app_frame.c the frame loop, app_ui.c ui's requests and
// the sessions they start, app_system.c HOME, sleep, resume, the retry and the fatal path, app_state.c the state
// machine). Not a public header: only app includes it.

#ifndef US_APP_INT_H
#define US_APP_INT_H

#include "app/app.h"
#include "base/us_assert.h"
#include "mem/mem.h"
#include "save/save.h"
#include "scene/scene.h"
#include "text/text.h"

// The arenas boot carves (spec/modules.toml ram_bytes; architecture.md section 8), in this order. `sys`'s budget is
// the threads' stacks, which the kernel takes as it creates them; vm's is the package header's arena_floor.
typedef enum us_app_arena_t {
    US_APP_ARENA_DIAG = 0,
    US_APP_ARENA_GPU = 1,
    US_APP_ARENA_PACK = 2,
    US_APP_ARENA_LOADER = 3,
    US_APP_ARENA_CACHE = 4,
    US_APP_ARENA_SND = 5,
    US_APP_ARENA_AUDIO = 6,
    US_APP_ARENA_SCENE = 7, // the screens' empty scene (the session's scene is play's)
    US_APP_ARENA_TEXT = 8,
    US_APP_ARENA_SAVE = 9,
    US_APP_ARENA_PLAY = 10,
    US_APP_ARENA_UI = 11,    // ui's
    US_APP_ARENA_MEDIA = 12, // the shared media arena: fx's particles and video's player, never at once
    US_APP_ARENA_VM = 13,    // the script arena: the header's arena_floor
    US_APP_ARENAS = 14,      // the number of arenas above
} us_app_arena_t;

// Where the exit path or a suspend stands (system.md section 3).
typedef enum us_app_quiet_t {
    US_APP_QUIET_NONE = 0,   // nothing asked (a suspend: the mixer is asked to park, then the loader to close)
    US_APP_QUIET_ASKED = 1,  // the audio thread asked to halt (the exit) or parked (a suspend), the loader to close
    US_APP_QUIET_DONE = 2,   // both done, the GE drained: a suspend waits for the resume, the exit quits
    US_APP_QUIET_REOPEN = 3, // a resume: the loader reopens the packs and checks the package
} us_app_quiet_t;

// Why a session or the program ended (system.md section 6: the end record's reason; logged as its number).
typedef enum us_app_why_t {
    US_APP_WHY_END = 1,    // the script's END
    US_APP_WHY_RETURN = 2, // the root level returned (a RET, or its code's end, with an empty call stack)
    US_APP_WHY_TITLE = 3,  // the player's title (the in-game menu)
    US_APP_WHY_HOME = 4,   // HOME's quit
    US_APP_WHY_FATAL = 5,  // a fatal error
    US_APP_WHY_EXIT = 6,   // the title's or the in-game menu's exit (ruling LR-261)
} us_app_why_t;

// The title of the saves in the XMB's save list: the game's name (the owner's request of 2026-12-19; the converter
// gives the program on the card the same one, utsusemi.cli.xmbart). A save is found by save.c's game name and
// dlg_psp.c's key, never by this title: a save made under another one loads.
#define US_APP_GAME_TITLE "Subarashiki Hibi ~Furenzoku Sonzai~"

// The bytes of fx's effects section kept across a movie (us_fx_effects_write's: two simulations' flags, stamps, seeds
// and parameters, 38 bytes).
#define US_APP_FX_KEEP_BYTES 64u

// The application's state.
typedef struct us_app_t {
    us_app_env_t env;
    us_app_view_t view;
    us_app_stats_t stats;
    us_play_t play;
    us_script_header_t header;
    const uint16_t *curves[US_LIMIT_CURVES];
    us_play_directory_t dir;
    us_mem_arena_t arena[US_APP_ARENAS];
    us_scene_t *blank;     // the screens' empty scene (the title, ui's error and retry screens, the boot's frames)
    us_text_block_t texts; // the interface text block's sections (ui's arena; us_ui_setup_t.texts)
    us_dma_buf_t strings;  // the save list's strings (ui's arena; us_ui_setup_t.strings; no bytes: none)
    uint32_t strings_bytes;
    us_dma_buf_t art[US_FORMATS_UI_LAYOUT_PIECES_MAX]; // the interface pieces' pictures (ui's arena; us_ui_art)
    uint32_t art_bytes[US_FORMATS_UI_LAYOUT_PIECES_MAX];
    const uint8_t *layout; // the interface layout (ui's arena) its menus' art items ui keeps; NULL: none
    uint32_t layout_bytes;
    const uint8_t *gallery; // the gallery's definition (ui's arena) the layout names; NULL: none
    uint32_t gallery_bytes;
    // the frame loop
    uint32_t vcount;                     // the display's vblank counter at the previous frame's end
    uint64_t tick_us;                    // the time of the last power tick (us_sys_time_us)
    uint64_t now_us;                     // the time of the previous frame's end
    uint64_t phase_at;                   // a frame hook's phase clock: the time the running phase began
    uint32_t phase_us[US_APP_PHASES];    // the frame's phases so far (us_app_frame_t)
    uint64_t draw_at;                    // a frame hook's draw clock: the time the running part of the draw began
    uint32_t draw_us[US_APP_DRAW_PARTS]; // the draw's parts so far (us_app_frame_t)
    us_app_quiet_t exit_stage;
    us_app_quiet_t suspend_stage;
    us_save_outcome_t outcome;
    us_save_op_t save_op; // app's own request while `saving` (the boot's system load, END's system save)
    uint32_t reading_us;  // reading time not yet counted toward the system record's schedule (below a ms)
    uint64_t play_ms;     // the session's play time (a save's header)
    us_diag_end_t end;    // the last end record (us_app_end)
    uint32_t root;        // the unit the session started at (UINT32_MAX: it runs from a loaded record)
    uint32_t last_unit;   // the unit of the session's last op to end (UINT32_MAX: none yet)
    uint32_t last_pc;     // its word
    uint32_t last_code;   // its opcode (us_op_code_t)
    uint8_t fx_keep[US_APP_FX_KEEP_BYTES]; // fx's effects section while a movie has the shared media arena
    uint32_t fx_kept;                      // its bytes
    bool booted;                           // us_app_boot succeeded
    bool threads;                          // us_app_threads started the threads (else a host test pumps the loader)
    bool audio_running;                    // the audio thread runs (started, not halted)
    bool audio_asked;   // the mixer was asked to park (a suspend, the retry screen) and not yet resumed
    bool saving;        // app's own save request runs (the dialog overlay)
    bool save_waits;    // ... waits for ui's to end first (one request at a time: us_app_request)
    bool save_ended;    // it ended in the last frame's overlay (`outcome`)
    bool ui_up;         // ui started: its screens draw the title, the error and the retry screens
    bool movie;         // a movie had the shared media arena at the last frame
    bool battery_low;   // the battery reported low: the system record's save at the next safe point
    bool gpu_up;        // gpu started: the error screen can be shown
    bool screen;        // gpu's debug text shows the error (ui not up)
    bool quit;          // ui's error screen was confirmed (US_UI_REQ_QUIT)
    bool sessions_done; // a test EBOOT's title had no further session
    bool confirm_held;  // the confirm button was down at the last frame (a press is its going down)
} us_app_t;

// The application's state (app.c's). Main.
US_THREADS(main)
us_app_t *us_app_self(void);

// The fatal path for `err` (system.md section 6), `file`/`line` where it was detected (NULL, 0: no assertion): the
// stop hook, the crash record, the error overlay. Main.
US_THREADS(main)
void us_app_fatal(us_app_t *a, us_err_t err, const char *file, uint32_t line);

// Frame phase 1's events of the callbacks (us_sys_poll_events) into the state machine: HOME's quit, a suspend, a
// resume, the battery. Main.
US_THREADS(main)
void us_app_events(us_app_t *a);

// The overlays' work of this frame: the exit path, the suspend and the resume, the retry screen, the error screen, the
// running save request. True when the exit path is done or the error screen was confirmed (quit). Main.
US_THREADS(main)
bool us_app_overlays(us_app_t *a);

// Takes the loader's state at frame phase 2: a removed Memory Stick raises the retry screen (the mixer paused), its
// end resumes the mixer, another error is fatal. Main.
US_THREADS(main)
void us_app_loader_check(us_app_t *a);

// The confirm button's press this frame in `pad` (it went down since the last frame; pad swaps it as the system's
// setting says): a movie's skip, gpu's debug error screen's confirm. Main.
US_THREADS(main)
bool us_app_confirm_pressed(us_app_t *a, const us_pad_t *pad);

// Asks the mixer to park (system.md section 3 suspend step 1, section 4's paused audio) once: true once it has parked
// (at once without the audio thread: host tests). Main.
US_THREADS(main)
bool us_app_audio_park(us_app_t *a);

// The mixer going on after us_app_audio_park (system.md section 3 resume step 3): snd re-creates the codec contexts
// and the SAS core, then audio re-keys its clips and re-seeks its streams. Errors: us_snd_resume's (fatal). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_app_audio_wake(us_app_t *a);

// ui's requests of this frame (us_ui_requests): the settings handed to play and audio, a load's resume, a new game,
// the title, the retry, the quit. Main.
US_THREADS(main)
void us_app_requests(us_app_t *a);

// The player's settings (ui's config) handed to play (us_play_set_config) and to audio's master levels. Main.
US_THREADS(main)
void us_app_config(us_app_t *a);

// The settings play starts a session with: ui's config (its first boot's are the manifest's defaults). Main.
US_THREADS(main)
us_play_config_t us_app_play_config(void);

// Starts a session at unit `unit` (the title's new game, a test EBOOT's session): fatal on play's error. Main.
US_THREADS(main)
void us_app_session_start(us_app_t *a, uint32_t unit);

// The session ends (END, its root level's return, the in-game menu's title): its end record (us_app_end_note), its
// sounds stop, the title shows again, the system record is saved (system.md section 1: at END and on return to title;
// the menu's own title saves it through ui). Main.
US_THREADS(main)
void us_app_session_end(us_app_t *a, us_app_why_t why);

// The end record of a session's or the program's end for `why` (`err`: a fatal error's, else US_OK), at the frame
// boundary it ends at (system.md section 6): why, where (the session's root, its last op's unit, word and the unit's
// file, the newest message's site, the scene's) and when (the scene time, the play time, the suspends and resumes);
// kept (us_app_end), logged, queued for diag's end file (the product's perf.txt) and handed to the end hook. Main.
US_THREADS(main)
void us_app_end_note(us_app_t *a, us_app_why_t why, us_err_t err);

// Whether a save request runs or waits: app's own or ui's (the system record's save at a safe point among them; a save
// write in flight, which the exit lets finish: INV-SYS-4). Main.
US_THREADS(main)
bool us_app_request_running(const us_app_t *a);

// Starts app's own save request `op` (the boot's system load, END's system save) as the dialog overlay, the clocks
// held while it runs; gpu's overlay drives it (us_app_overlay). While ui's request runs (the system record's save at a
// safe point, which the session plays on through) it waits, the overlay up, and starts at the first frame's end after
// ui's has ended (us_app_request_wait). Main.
US_THREADS(main)
void us_app_request(us_app_t *a, us_save_op_t op);

// At a frame's end: app's waiting request starts once ui's has ended. Main.
US_THREADS(main)
void us_app_request_wait(us_app_t *a);

// gpu's overlay as app registers it (spec/modules.toml [meta.callbacks] gpu_overlay; ruling LR-32): between the fence
// and the swap of each frame a list drew, the running save request's frame (us_save_update through dlg's update):
// app's own, else ui's (us_ui_dialogs, which also counts its notices' frames). `fb` is unused. Main.
US_THREADS(main)
void us_app_overlay(uint32_t fb);

// gpu's idle word as app registers it for a test build ([meta.callbacks] gpu_idle; gpu.h us_gpu_idle_t): the entry's
// idle hook (us_app_hooks_t idle) with the display's scanline. `ctx` is unused. Main.
US_THREADS(main)
void us_app_idle(void *ctx, uint32_t line);

// base's panic hook as app registers it ([meta.callbacks] base_panic): on any thread, the stop hook, the crash record
// and the exit to the system menu (C-THR-4 lets no other thread do more). Any thread.
US_THREADS(any)
void us_app_panic(const us_panic_t *p);

// play's movie_play hook ([meta.callbacks] play_video_movie_play): fx's particles' parameters kept (the movie takes
// the shared media arena, us_app_frame gives them back when it has ended), then video plays the movie. Main.
US_THREADS(main)
void us_app_movie_play(void *ctx, uint32_t asset, bool skippable);

// play's movie_done hook ([meta.callbacks] play_video_movie_done): the movie has ended and released all it used. Main.
US_THREADS(main)
bool us_app_movie_done(void *ctx);

// play's play_ms hook ([meta.callbacks] play_play_ms): the session's play time a record taken now keeps (the last
// choice's, at each CHOICE's start). Main.
US_THREADS(main)
uint64_t us_app_play_ms(void *ctx);

// play's voice_muted hook ([meta.callbacks] play_ui_voice_muted): ui's config mutes the character's voices. Main.
US_THREADS(main)
bool us_app_voice_muted(void *ctx, uint32_t character);

// The overrun policy of render.md section 6 after a frame's end: the vblanks `elapsed` since the previous frame's end
// counted (a miss when more than one), and the vblanks the session's clock moves by: none while held, one in test mode,
// else `elapsed`. Main.
US_THREADS(main)
uint32_t us_app_overrun(us_app_t *a, uint32_t elapsed, bool held);

// The power tick (INV-SYS-7): every runtime.sys.params.power_tick_period_s while a session plays by itself (its clocks
// run and it does not wait for the player). Main.
US_THREADS(main)
void us_app_power_tick(us_app_t *a, uint64_t now_us, bool by_itself);

// play's trace hook as app registers it (spec/modules.toml [meta.callbacks] play_trace): counts the op for diag
// (US_DIAG_OPS) and passes it to the environment's trace hook. Main.
US_THREADS(main)
void us_app_op_done(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us);

// The frame recorder's frame (env.rec, app_rec.c), after the frame's end: gpu's facts, the window's page drawn from
// `text` (NULL: none drawn) at scene time `now_us`, the vblanks `elapsed` since the frame before, the clocks `held`, a
// save request, ui's screen, the ops run, and the time it took itself. Main.
US_THREADS(main)
void us_app_rec_frame(us_app_t *a, uint32_t elapsed, bool held, const us_text_t *text, uint64_t now_us);

// play's step clock as app registers it outside test mode (spec/modules.toml [meta.callbacks] play_clock): the low
// word of us_sys_time_us. Main.
US_THREADS(main)
uint32_t us_app_clock_us(void *ctx);

// A test build's draw clock (render's us_render_hooks_t part, installed when a frame hook is): the wall time since the
// last part of the draw ended, into us_app_frame_t draw_us[part]. Main.
US_THREADS(main)
void us_app_draw_part(uint32_t part);

#endif // US_APP_INT_H
