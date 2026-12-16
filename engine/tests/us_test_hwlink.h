// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame-counter build's debug channel (engine/tests/psp/perf, its README: the Mac drives and watches the PSP;
// tools/slice.py hw, tools/psp.sh run), shared by the build's entry and its host test (test_hwlink.c): the pad script
// the build reads, the anchors that time its presses, the telemetry rows it writes and the frame dump's picture. The
// channel's folder is the one the EBOOT or PRX was started from (the card's title folder; host0:/<run>/ under PSPLink,
// a folder on the Mac), so the same build runs with and without PSPLink.
//
// pad.txt (read once at boot): it may begin with its format, `utsusemi-pad/1`; then one line per press, `<anchor> <n>
// <action> [hold]`; empty lines and text from '#' on are skipped, a line that does not parse is counted (hl_t
// bad_lines). The anchors: `frame n` the n-th frame since boot; `title n` the n-th frame of the title shown with no
// overlay (0: its first); `session n` the n-th frame of a session; `op n` the first frame after the n-th op has ended
// (diag's op count); each fires once; `wait n` is standing: each time the session has waited for the player n frames in
// a row (0: at once) it fires again (hl_waits: a click wait, a waiting message without auto mode, a CHOICE or a MENU up
// for the player's input; the opening's `wait 0 CONFIRM` answers each choice with its top option, where ui's cursor
// starts: HL_OPENING_RULES). The actions: buttons joined by '+' (CONFIRM CANCEL TRIANGLE SQUARE L R START
// SELECT UP DOWN LEFT RIGHT) held for `hold` frames (default 1) from the next frame's sample, a press starting only
// after a frame with no scripted button (so every press is one the pad's edge sees); `DUMP` the frame on screen as a
// picture; `QUIT` the run written out and ended through app's exit path (INV-SYS-10); `FAULT` a store to an invalid
// address, the rows written first (PSPLink's exception print and tools/psp.sh exception: the probe of that path;
// without PSPLink it stops the PSP). The scripted buttons join the pad's own: the player keeps his controls. The
// statement `boot first` boots the build as a
// first boot, the card's system record unread (us_app_env_t first_boot): a run compared with the converter's timeline
// starts where it does (a record's seen flags hold frame yields and its global flags take other branches; its settings
// pace the session: lane HWRUN3). The statement `session <root>` (two words; with an action it is the anchor) starts
// the session at unit index `root` directly, once the boot has brought app to its title (hl_start: ui's title never
// shows, the entry's session hook keeps it away), as tools/wholegame.py's host runs start each session of the whole
// game (test_play.c `hostrun ... plan`; ruling LR-199: the PSP runs session windows); each `var <word> <value>` (a
// `var` operand's word of a flag, a work word or a register, spec/bytecode.toml types; a signed 32-bit value) is its
// entry state, stored once the session has started and before its first step. The statement `skip <held|first|onoff>`
// holds R, the product's skip key, by the whole game's skip check's key (us_test_skip.h, the key test_play.c's
// `hostrun <mode>` takes) while a session plays, its skip unread on (hl_skip_key); with `<ops>` after the mode only
// until that many ops have run (diag's op count, every op). The statement `hold <ops> <frames>` holds the reading from
// that many ops on: the standing wait rule then fires only after that many frames of waiting (ruling LR-281: the
// lights' CPU only bites while the reader stays on one line; test_play.c's `hostrun h<n1>:<n2>:<f>` the same). Once
// that session has ended and app's requests are done, the title asks the session hook, where the build writes its end
// (QUIT's).
//
// hwlink/telemetry.txt (rows of numbers, one space between fields; main fills a block of them and hands it over at
// least once a second while rows wait, and a thread of the channel's own below every runtime thread appends it with
// firmware calls, us_test_hlwrite.h: main never waits for the card or the link, lane CPUFRAME): `utsusemi-hwlink/2`
// first; per frame `frame <n> <elapsed> <scene us> <ops> <unit> <word> <stalls> <clip misses> <underruns> <kick> <vbl>
// <done> <flags> <end vbl> <end> <input us> <loader us> <step us> <effects us> <ui us> <draw us> <main run us> <loader
// run us> <audio run us>` (elapsed: vblanks since the frame
// before; unit and word: the last op ended; the three diag counters so far; the GE: the previous frame's list handed
// over at display line `kick`, found complete by this frame's fence `vbl` vblanks later at line `done`, by the frame
// recorder's display facts: the fence returns once both the GE's draw and the CPU's frame are done, so `done` is the
// later of the two; `end vbl` and `end`: the vblanks after the hand-over and the line at which the CPU reached the
// fence, so the CPU's time is measured and the GE's where the fence waited past it (HL_F_FENCE, done != end, is a coin
// when the CPU is the longer side: the line may move during the fence's own calls, lane HITCHGE); the six phases: the
// wall time of the frame's input (pad, ui's requests), the loader's installs and render's frame start, the VM step,
// fx's update, ui's facts and safe point, and the draw (render's list with text's and ui's), us_app_phase_t; the run
// times: the main, loader and audio threads' run time since the row before (the kernel's, 0 where it cannot tell);
// the flags: HL_F_*); after a frame row whose draw phase took HL_DRAW_ROW_US or more, `draw <frame> <plan us> <layers
// us> <composite us> <effects us> <window us>` (render's us_render_part_t, app's us_app_frame_t draw_us: the PSP's draw
// split, lane CPUFRAME); per op as it
// ends `op <unit> <word> <name> <start us> <end us>` (trace.txt's form,
// tools/slicekit/hostrun.py reads it); `press <frame> <buttons> <line>` as a scripted press starts (the pad script's
// line, from 1); `io <frame> <bytes> <us>` the writer's last append, told after the first frame row that follows it
// (its bytes and microseconds on the writer's thread; none of them main's: main makes no file or link call while a
// session plays, lane PERFIO; the writer also looks for dump.req, makes a dump's picture from the frame main holds on
// screen, appends the recorder's text main hands over, and puts the stdout lines main queues: us_test_hlwrite.h);
// `system <frame> <loaded>` once at the first frame after the boot: 1 when the card's system record was loaded (the
// session does not start from a first boot's state), 0 when not (none on the card, refused, or `boot first`);
// `save <frame> <kind> <on>` after the frame row of each frame in which a save request of `kind` started (`on` 1) or
// ended (0): hl_save_kind_t, app's own (the boot's load, END's save: the clocks held), ui's the player waits for (a
// screen up), or ui's that plays on (the safe point's save of the system record, its utility in the background);
// `ustart <frame> <why>` after the frame row of each frame whose overlay started a utility run of such a background
// save (hl_ustart_kind_t: 0 on a still frame, 1 urged by what waits for it, 2 at the still wait's bound; ruling
// LR-296); `start <frame> <root> <vars>` once the script's session has started directly (after frame `frame`, with that
// many variables stored); `dump <frame>`; `stop <error> <file>:<line>` from the fatal path; `quiet <frame> <us> <files
// at quit> <parked> <files> <mixer>` once the exit path QUIT asked after frame `frame` is done (INV-SYS-10, ruling
// LR-256: the microseconds it took, io's descriptors open at the QUIT, 1 when the loader has parked, the descriptors
// open now, 1 while the mixer's thread still runs; no frame row after the QUIT's); `link <frame> <way> <given> <files>
// <left> <mem back>` in a link run once everything is given back (engine/tests/psp/linkend.h, ruling LR-257: 1 the
// unload, 2 the park; 1 when the movie library, snd and sys gave back without error; the descriptors open; the module's
// threads left but the main one; 1 when the user partition's largest free block is as before boot); `end <frame>` once
// all is written, the exit or the unload next. hwlink/threads.txt (the perf build on the PSP, its writer's sampler
// while a background save's first HL_WATCH_FRAMES frames run and those after each utility start of it; lane CPUFRAME:
// where a late hand-over's time went): per sample, for each thread whose run time grew by at least 100 us since the
// sample before, `thr <name> <priority> <run us>`, then `who <frame> <wall us> <outside us>` (the time since the sample
// before, and the part of it no listed thread ran: other threads, interrupts, the CPU idle). Numbers and the firmware's
// thread names only: no game data.

#ifndef US_TEST_HWLINK_H
#define US_TEST_HWLINK_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "app/app.h"
#include "app/app_int.h"
#include "base/us_compiler.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "pad/pad.h"
#include "us_test_session.h"
#include "us_test_skip.h"

enum {
    HL_PRESSES_MAX = 64,              // pad script lines kept
    HL_PATH = US_APP_PATH_BYTES + 32, // a channel file's path
    HL_BLOCK = 16384,                 // a block of rows: main fills one while the writer appends the other
    HL_BLOCKS = 2,                    // the blocks (the telemetry not yet written: 32 KiB, as one buffer held before)
    HL_FLUSH_BYTES = 8192,            // a block handed over once this much waits
    HL_FLUSH_FRAMES = 60,             // or this many frames after the last hand-over
    HL_WRITER_PRIORITY = 0x6F,        // the writer: the lowest user priority a thread ran at on the PSP
                                      // (bench/src/avsys.c:108), so it takes only the CPU every other thread leaves
    HL_WRITER_STACK = 4096,           // its stack
    HL_WRITER_POLL_US = 4000,         // it looks for a block this often
    HL_LINES = 286,                   // the display's lines a frame (its 272 shown and the blanking; hw.py LINES)
    HL_WRITE_ROOM_US = 2500,          // an append starts only this long before the vblank at least, the GE idle till
                                      // then: above the appends' p90 on the PSP (2267 us a 5.5-5.9 KB block, the B+E
                                      // window of lane CPUFRAME, 2026-12-12)
    HL_DRAIN_US = 3000000,            // the run's end waits this long at most for its last blocks
    HL_SAYS = 4,                      // the stdout lines main may queue for the writer
    HL_SAY_BYTES = 48,                // one line's room
    HL_ROW = 320,                     // one row's room
    HL_HOLD_MAX = 600,                // the longest hold a line may ask for
    HL_BMP_HEAD = 54,                 // a BMP file's header (BITMAPFILEHEADER and BITMAPINFOHEADER)
    HL_VARS_MAX = 64,                 // the direct start's entry state lines kept
    HL_DRAW_ROW_US = 8000,            // a frame whose draw phase took this long gets a `draw` row (its parts)
    HL_WATCH_FRAMES = 12,             // a background save's first frames the writer samples every thread through
};

// The opening's rules of tools/slicekit/hw.py's pad script (tools/tests/test_hw.py holds the two equal): a first boot
// (the timeline's start: lane HWRUN3), New game from the title, auto mode at the session's first frame, each wait for
// the player confirmed at once (a choice's top option: the owner's rule, ruling LR-153).
#define HL_OPENING_RULES "boot first\ntitle 60 CONFIRM\nsession 0 L\nwait 0 CONFIRM\n"

// The flags of a frame row. HL_F_FENCE: the fence waited, the display's line moved across it (the GE still drew the
// list before when the CPU came; a wait of whole frames to the same line, or under a line, does not show).
#define HL_F_SESSION 0x01u // a session runs
#define HL_F_HELD    0x02u // its clocks were held (a residency stall, an overlay)
#define HL_F_DRAWN   0x04u // the frame was drawn whole
#define HL_F_FENCE   0x08u // the fence waited for the GE: the GE, not the CPU, the frame's longer side (not a late GE)
#define HL_F_STALE   0x10u // the recorder found an earlier page shown again
#define HL_F_RACE    0x20u // the list handed over draws the frame buffer the display reported
#define HL_F_WAITING 0x40u // the session waits for the player
#define HL_F_SCRIPT  0x80u // a scripted button is held in this frame's sample

typedef enum hl_anchor_t { HL_AT_FRAME, HL_AT_TITLE, HL_AT_SESSION, HL_AT_OP, HL_AT_WAIT } hl_anchor_t;
// The `save` rows' kinds (tools/slicekit/hw.py SAVE_KINDS holds the same order).
typedef enum hl_save_kind_t { HL_SAVE_APP, HL_SAVE_PLAYER, HL_SAVE_BACKGROUND, HL_SAVE_KINDS } hl_save_kind_t;
typedef enum hl_action_t { HL_DO_PRESS, HL_DO_DUMP, HL_DO_QUIT, HL_DO_FAULT } hl_action_t;

typedef struct hl_press_t {
    uint32_t n;       // the anchor's count
    uint32_t buttons; // US_PAD_* (HL_DO_PRESS)
    uint32_t line;    // the script's line, from 1
    uint16_t hold;    // frames held
    uint8_t anchor;   // hl_anchor_t
    uint8_t action;   // hl_action_t
    bool fired;       // a one-shot anchor has fired
    uint8_t pad[3];
} hl_press_t;

// One frame's facts the anchors read.
typedef struct hl_facts_t {
    uint32_t frame;
    uint32_t ops;
    bool title;   // the title is the view, no overlay up
    bool session; // a session runs
    bool waiting; // the session waits for the player
    uint8_t pad;
} hl_facts_t;

// One frame row's numbers (see the header text).
typedef struct hl_frame_row_t {
    uint64_t scene_us;
    uint32_t frame, elapsed, ops, stalls, clip_misses, underruns, kick, vbl, done, flags;
    uint32_t end_vbl, end;            // the CPU at the fence: vblanks after the hand-over, line
    uint32_t phase_us[US_APP_PHASES]; // the frame's phases, wall time (us_app_frame_t)
    uint32_t run_us[3];               // the main, loader and audio threads' run time since the row before
} hl_frame_row_t;

// A file main hands the writer (us_test_hlwrite.h hl_job_hand): the frame dump's picture, made by the writer from the
// frame buffer on screen while main holds it there, or the recorder's text whole. Main alone writes all but `done` and
// `failed` (set before `handed` is raised; `cut` whenever); the writer alone writes those two.
typedef enum hl_job_kind_t { HL_JOB_PICTURE, HL_JOB_FLASH, HL_JOBS } hl_job_kind_t;
typedef struct hl_job_t {
    char path[HL_PATH];
    void *src;          // the entry's buffer (US_DMA_ALIGN-aligned): the bytes to append, or a picture's rows staged
    uint32_t room;      // its bytes (a multiple of US_DMA_ALIGN, asserted where it is appended)
    uint32_t bytes;     // the bytes to append (a text)
    const uint32_t *px; // a picture: the frame buffer on screen (8888, the uncached view), NULL for a text
    bool fresh;         // the file removed first (a new one)
    bool cut;           // main's hold ended before the picture was whole: the writer stops at its next rows
    uint32_t handed;    // the files handed over
    uint32_t done;      // ... and appended (the writer's)
    uint32_t failed;    // appends that failed (the writer's)
} hl_job_t;

typedef struct hl_t {
    US_ALIGNED(64) char buf[HL_BLOCKS][HL_BLOCK]; // the rows' blocks (below: who writes them), first: no padding
    char dir[US_APP_PATH_BYTES];                  // the channel's folder, ending in '/' ("": the current one)
    hl_press_t press[HL_PRESSES_MAX];
    uint32_t presses;
    uint32_t bad_lines;
    bool script; // pad.txt was read
    bool dump_due;
    bool quit_due;
    bool fault_due;
    bool first_boot; // `boot first`: the build boots as a first boot (us_app_env_t first_boot)
    bool released;   // a frame's sample held no scripted button since the last press began
    uint32_t title_frames, session_frames, wait_frames;
    uint32_t held, hold_left; // the scripted buttons and the samples left that hold them
    uint32_t sampled;         // the scripted buttons of the last sample
    uint32_t pressed;         // presses begun
    uint32_t unit, word;      // the last op ended
    bool direct;              // the script's `session <root>`: the session started directly
    bool started;             // ... and started (hl_start)
    bool skip;                // the script's `skip <mode>`: the skip check's key (us_test_skip.h)
    uint32_t skip_until;      // ... held until this many ops have run (0: all along)
    uint32_t hold_ops;        // the script's `hold <ops> <frames>`: from this many ops on (0: no hold)
    uint32_t hold_frames;     // ... the wait rule fires only after this many frames of waiting
    uint32_t root;            // its root unit
    uint32_t vars;            // its entry state's `var` lines
    uint32_t var_words[HL_VARS_MAX];
    int32_t var_values[HL_VARS_MAX];
    char tele[HL_PATH]; // hwlink/telemetry.txt's path
    // The rows: main fills block `handed` % HL_BLOCKS (`used` bytes) and hands it over (hl_hand); the writer appends
    // the blocks handed over in order and frees each (us_test_hlwrite.h). Main alone writes `used`, `since_flush`,
    // `dropped` (a row with no room in either block, counted), `handed`, `bytes` (a block's count, written before it is
    // handed over), `told` (the appends told in `io` rows), `stop` (the writer ends once the blocks handed over are
    // written) and `running` (the writer was started); the writer alone writes `freed`, `written` (bytes appended),
    // `writes`, `last_bytes` and `last_us` (its appends, the last one's bytes and microseconds) and `ended`, until it
    // has ended (hl_finish's main then writes alone). Not the product's single-writer annotation: these are a test
    // build's.
    uint32_t used, since_flush, dropped;
    uint32_t handed;
    uint32_t freed;
    uint32_t bytes[HL_BLOCKS];
    uint32_t written;
    uint32_t writes, last_bytes, last_us;
    // When the writer appends (lane CPUFRAME: the link's USB transfers slowed the GE's draws they overlapped): only
    // while the GE is idle, until the vblank less HL_WRITE_ROOM_US. Main alone writes `room_until` (that moment, the
    // low 32 bits of the system time in microseconds: hl_idle) and `refused` (the hand-overs refused, every block still
    // to be written, modulo 2^16); the writer alone writes `forced_seen` (main's `refused` as it last acted on it) and
    // `forced` (below `running`: the appends made at once, the GE perhaps drawing, because main was refused one).
    uint32_t room_until;
    uint16_t refused, forced_seen;
    uint32_t told;
    uint32_t stop;
    uint32_t ended;
    bool running;
    uint16_t forced;
    // The writer's sampler (the perf build's on the PSP: every thread's run time while a background save's first
    // HL_WATCH_FRAMES frames run, lane CPUFRAME): main alone writes `frame_now` (the last frame row's) and
    // `watch_until` (the last frame to sample through, 0: none); `sample` (NULL: none) runs on the writer's thread,
    // told whether there is room to write (us_test_hlwrite.h hl_room).
    uint32_t frame_now;
    uint32_t watch_until;
    void (*sample)(void *ctx, bool room);
    void *sample_ctx;
    // The writer's errands, so main makes no file or link call while a session plays (lane PERFIO; the perf build's
    // watch, us_test_iowatch.h): the entry's `take` (the file at a path removed, true when it was there) and `speak`
    // (a line to stdout), both firmware calls on the writer's thread (NULL: none); the dump request (dump.req in the
    // channel's folder), which the writer looks for (us_test_hlwrite.h hl_poll: `polled_at`, `polls` and `asks`, the
    // requests found, are its; main's `asks_seen`); the stdout lines main queues (`said` main's, `spoken` the
    // writer's); the files main hands over whole.
    bool (*take)(void *ctx, const char *path);
    void (*speak)(void *ctx, const char *text, uint32_t len);
    void *io_ctx;
    uint32_t polled_at, polls, asks, asks_seen;
    char say[HL_SAYS][HL_SAY_BYTES];
    uint32_t said, spoken;
    hl_job_t job[HL_JOBS];
} hl_t;

// Appends `text` to the string in buf[size] that *used bytes hold (cut at its room, always terminated).
static inline void hl_cat(char *buf, size_t size, size_t *used, const char *text) {
    while (*text != '\0' && *used + 1u < size) {
        buf[(*used)++] = *text++;
    }
    buf[*used] = '\0';
}

// Appends ` v` (a space, then `v` in decimal; `first`: no space).
static inline void hl_num(char *buf, size_t size, size_t *used, uint64_t v, bool first) {
    char d[24];
    size_t n = sizeof d - 1u;
    d[n] = '\0';
    do {
        d[--n] = (char)('0' + (v % 10u));
        v /= 10u;
    } while (v != 0u && n > 0u);
    if (!first) {
        hl_cat(buf, size, used, " ");
    }
    hl_cat(buf, size, used, d + n);
}

// The US_PAD_* bit of a button's name (`len` bytes at `name`), 0 for none.
static inline uint32_t hl_button(const char *name, size_t len) {
    static const struct {
        uint32_t bit;
        const char *name;
    } k[] = {
        {US_PAD_CONFIRM, "CONFIRM"}, {US_PAD_CANCEL, "CANCEL"}, {US_PAD_TRIANGLE, "TRIANGLE"},
        {US_PAD_SQUARE, "SQUARE"},   {US_PAD_L, "L"},           {US_PAD_R, "R"},
        {US_PAD_START, "START"},     {US_PAD_SELECT, "SELECT"}, {US_PAD_UP, "UP"},
        {US_PAD_DOWN, "DOWN"},       {US_PAD_LEFT, "LEFT"},     {US_PAD_RIGHT, "RIGHT"},
    };
    for (size_t i = 0; i < sizeof k / sizeof k[0]; i++) {
        if (strlen(k[i].name) == len && strncmp(name, k[i].name, len) == 0) {
            return k[i].bit;
        }
    }
    return 0u;
}

// The next word of *p (ended by a space or the end) into [*w, *w + returned length); *p moves past it and its spaces.
static inline size_t hl_word(const char **p, const char **w) {
    while (**p == ' ' || **p == '\t') {
        (*p)++;
    }
    *w = *p;
    while (**p != '\0' && **p != ' ' && **p != '\t') {
        (*p)++;
    }
    return (size_t)(*p - *w);
}

// A decimal number of `len` bytes at `w` into *v; false when it is none.
static inline bool hl_uint(const char *w, size_t len, uint32_t *v) {
    uint64_t x = 0;
    for (size_t i = 0; i < len; i++) {
        if (w[i] < '0' || w[i] > '9' || x > 100000000u) {
            return false;
        }
        x = x * 10u + (uint64_t)(w[i] - '0');
    }
    *v = (uint32_t)x;
    return len > 0u;
}

// One pad script line (line number `line`, its comment cut) into the script; false when it does not parse (an empty
// line or the format line parses).
// The action word (`len` bytes at `w`) into *pr: DUMP, QUIT, FAULT, or buttons joined by '+'; false when it is none.
static inline bool hl_action(hl_press_t *pr, const char *w, size_t len) {
    static const struct {
        const char *name;
        hl_action_t action;
    } k[] = {{"DUMP", HL_DO_DUMP}, {"QUIT", HL_DO_QUIT}, {"FAULT", HL_DO_FAULT}};
    for (size_t i = 0; i < sizeof k / sizeof k[0]; i++) {
        if (strlen(k[i].name) == len && strncmp(w, k[i].name, len) == 0) {
            pr->action = (uint8_t)k[i].action;
            return true;
        }
    }
    pr->action = HL_DO_PRESS;
    if (len == 0u || w[len - 1u] == '+') {
        return false; // an empty button's name
    }
    const char *end = w + len;
    while (w < end) {
        const char *plus = memchr(w, '+', (size_t)(end - w));
        const char *stop = plus != NULL ? plus : end;
        const uint32_t bit = hl_button(w, (size_t)(stop - w));
        if (bit == 0u) {
            return false;
        }
        pr->buttons |= bit;
        w = plus != NULL ? plus + 1 : end;
    }
    return true;
}

// The anchor word (`len` bytes at `w`), 255 for none.
static inline uint8_t hl_anchor(const char *w, size_t len) {
    static const char *const k[] = {"frame", "title", "session", "op", "wait"};
    for (uint8_t a = 0; a < 5u; a++) {
        if (strlen(k[a]) == len && strncmp(w, k[a], len) == 0) {
            return a;
        }
    }
    return 255u;
}

// A decimal number of `len` bytes at `w`, a '-' before it allowed with `sign`, within [lo, hi], into *v; false when it
// is none.
static inline bool hl_int(const char *w, size_t len, bool sign, int64_t lo, int64_t hi, int64_t *v) {
    const bool neg = sign && len > 0u && w[0] == '-';
    int64_t x = 0;
    for (size_t i = neg ? 1u : 0u; i < len; i++) {
        if (w[i] < '0' || w[i] > '9' || x > 100000000000LL) {
            return false;
        }
        x = x * 10 + (int64_t)(w[i] - '0');
    }
    x = neg ? -x : x;
    *v = x;
    return len > (neg ? 1u : 0u) && x >= lo && x <= hi;
}

// Whether `word`, a `var` operand's (spec/bytecode.toml types val: the kind in bits 28 to 31, the index below), names a
// variable a store takes (us_vm_store asserts it): a flag, a work word or a register within its kind's limit.
static inline bool hl_writable(uint32_t word) {
    static const uint32_t limit[US_VAL_KIND_REG + 1] = {[US_VAL_KIND_LFLAG] = US_LIMIT_LFLAG,
                                                        [US_VAL_KIND_GFLAG] = US_LIMIT_GFLAG,
                                                        [US_VAL_KIND_LWORK] = US_LIMIT_LWORK,
                                                        [US_VAL_KIND_GWORK] = US_LIMIT_GWORK,
                                                        [US_VAL_KIND_REG] =
                                                            US_LIMIT_REGS}; // 0 for an immediate: no store takes it
    const uint32_t kind = word >> 28u;
    return kind <= (uint32_t)US_VAL_KIND_REG && (word & 0x0FFFFFFFu) < limit[kind];
}

// The direct start's statements after their first word (at *p): `session <root>` (`len` the word's: 7) and
// `var <word> <value>` (3); false when the rest does not parse, the script names a second root or its table is full.
static inline bool hl_direct(hl_t *h, const char *p, size_t len) {
    const char *w = NULL;
    int64_t a = 0;
    int64_t b = 0;
    size_t n = hl_word(&p, &w);
    if (!hl_int(w, n, false, 0, UINT32_MAX, &a)) {
        return false;
    }
    if (len == 7u) {
        const bool ok = !h->direct && hl_word(&p, &w) == 0u;
        h->direct = h->direct || ok;
        h->root = ok ? (uint32_t)a : h->root;
        return ok;
    }
    n = hl_word(&p, &w);
    if (!hl_int(w, n, true, INT32_MIN, INT32_MAX, &b) || hl_word(&p, &w) != 0u || !hl_writable((uint32_t)a) ||
        h->vars >= HL_VARS_MAX) {
        return false;
    }
    h->var_words[h->vars] = (uint32_t)a;
    h->var_values[h->vars++] = (int32_t)b;
    return true;
}

// The statement `skip <mode> [<ops>]` after its first word (at *p): the skip check's key of us_test_skip.h, held until
// that many ops have run where given; false when the mode is none of its keys, the bound no number, a word follows or
// the script named a key already.
static inline bool hl_skip_mode(hl_t *h, const char *p) {
    const char *m = NULL;
    const char *w = NULL;
    const size_t len = hl_word(&p, &m);
    char mode[8] = {0};
    int64_t until = 0;
    const size_t n = hl_word(&p, &w);
    if (len == 0u || len >= sizeof mode || (n > 0u && !hl_int(w, n, false, 1, UINT32_MAX, &until)) ||
        hl_word(&p, &w) != 0u) {
        return false;
    }
    for (size_t i = 0; i < len; i++) {
        mode[i] = m[i];
    }
    const bool ok = !h->skip && sk_parse(mode);
    h->skip = h->skip || ok;
    h->skip_until = ok ? (uint32_t)until : h->skip_until;
    return ok;
}

// The statement `hold <ops> <frames>` after its first word (at *p): from that many ops on, the standing wait rule
// fires only after that many frames of waiting (the held reading, ruling LR-281); false when either is no number, a
// word follows or the script named a hold already.
static inline bool hl_hold(hl_t *h, const char *p) {
    const char *w = NULL;
    int64_t ops = 0;
    int64_t frames = 0;
    size_t n = hl_word(&p, &w);
    if (h->hold_ops != 0u || !hl_int(w, n, false, 1, UINT32_MAX, &ops)) {
        return false;
    }
    n = hl_word(&p, &w);
    if (!hl_int(w, n, false, 0, UINT32_MAX, &frames) || hl_word(&p, &w) != 0u) {
        return false;
    }
    h->hold_ops = (uint32_t)ops;
    h->hold_frames = (uint32_t)frames;
    return true;
}

// The number of words left at `p`.
static inline uint32_t hl_words(const char *p) {
    const char *w = NULL;
    uint32_t n = 0;
    while (hl_word(&p, &w) > 0u) {
        n++;
    }
    return n;
}

// One pad script line (line number `line`, its comment cut) into the script; false when it does not parse (an empty
// line or the format line parses).
static inline bool hl_parse(hl_t *h, const char *text, uint32_t line) {
    const char *p = text;
    const char *w = NULL;
    size_t len = hl_word(&p, &w);
    if (len == 0u || (len == 14u && strncmp(w, "utsusemi-pad/1", 14) == 0)) {
        return len == 0u || hl_word(&p, &w) == 0u;
    }
    if (len == 4u && strncmp(w, "boot", 4) == 0) { // the statement `boot first`
        len = hl_word(&p, &w);
        const bool ok = len == 5u && strncmp(w, "first", 5) == 0 && hl_word(&p, &w) == 0u;
        h->first_boot = h->first_boot || ok;
        return ok;
    }
    if (len == 4u && strncmp(w, "skip", 4) == 0) { // the statement `skip <held|first|onoff> [<ops>]`
        return hl_skip_mode(h, p);
    }
    if (len == 4u && strncmp(w, "hold", 4) == 0) { // the statement `hold <ops> <frames>`
        return hl_hold(h, p);
    }
    if ((len == 3u && strncmp(w, "var", 3) == 0) || (len == 7u && strncmp(w, "session", 7) == 0 && hl_words(p) == 1u)) {
        return hl_direct(h, p, len); // `var <word> <value>`; `session <root>` (with an action: the anchor)
    }
    hl_press_t pr = {.line = line, .hold = 1u, .anchor = hl_anchor(w, len)};
    len = hl_word(&p, &w);
    if (pr.anchor == 255u || !hl_uint(w, len, &pr.n)) {
        return false;
    }
    len = hl_word(&p, &w);
    if (!hl_action(&pr, w, len)) {
        return false;
    }
    len = hl_word(&p, &w);
    uint32_t hold = 1u;
    if (len > 0u && (pr.action != HL_DO_PRESS || !hl_uint(w, len, &hold) || hold == 0u || hold > HL_HOLD_MAX)) {
        return false;
    }
    pr.hold = (uint16_t)hold;
    if (hl_word(&p, &w) != 0u || h->presses >= HL_PRESSES_MAX) {
        return false;
    }
    h->press[h->presses++] = pr;
    return true;
}

// Reads the pad script at `path` (none: no script); its bad lines counted.
static inline void hl_load(hl_t *h, const char *path) {
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return;
    }
    h->script = true;
    char line[128];
    uint32_t n = 0;
    while (fgets(line, sizeof line, f) != NULL) {
        n++;
        size_t cut = 0;
        while (cut + 1u < sizeof line && line[cut] != '\0' && line[cut] != '#' && line[cut] != '\r' &&
               line[cut] != '\n') {
            cut++;
        }
        line[cut] = '\0';
        h->bad_lines += hl_parse(h, line, n) ? 0u : 1u;
    }
    (void)fclose(f);
}

// Hands the block main fills over to the writer and goes on in the next (main): false when that one is still being
// written (main's rows stay where they are). A block with no row is not handed over.
static inline bool hl_hand(hl_t *h) {
    if (h->used == 0u) {
        return true;
    }
    if (h->handed + 1u - US_LOAD_ACQ(&h->freed) >= (uint32_t)HL_BLOCKS) {
        US_STORE_REL(&h->refused,
                     (uint16_t)(h->refused + 1u)); // the writer appends the oldest block at once (hl_write)
        return false;
    }
    h->bytes[h->handed % HL_BLOCKS] = h->used;
    US_STORE_REL(&h->handed, h->handed + 1u);
    h->used = 0;
    h->since_flush = 0;
    return true;
}

// Appends a row (a newline added) to the telemetry not yet written (main): a full block is handed over first; a row
// that finds no room in either block is dropped (counted).
static inline void hl_row(hl_t *h, const char *row) {
    const size_t n = strlen(row);
    if (h->used + n + 1u > HL_BLOCK && !hl_hand(h)) {
        h->dropped++;
        return;
    }
    char *b = h->buf[h->handed % HL_BLOCKS];
    for (size_t i = 0; i < n; i++) {
        b[h->used + i] = row[i];
    }
    b[h->used + n] = '\n';
    h->used += (uint32_t)n + 1u;
}

// `<word> <n> [<m>]` as a row.
static inline void hl_event(hl_t *h, const char *word, uint32_t n, const uint32_t *m, uint32_t count) {
    char row[HL_ROW];
    size_t used = 0;
    hl_cat(row, sizeof row, &used, word);
    hl_num(row, sizeof row, &used, n, false);
    for (uint32_t i = 0; i < count; i++) {
        hl_num(row, sizeof row, &used, m[i], false);
    }
    hl_row(h, row);
}

// The anchors after frame `f`: the counters advance; the actions whose anchors are reached fire (a press only once
// the last one has been released). Main (the frame hook).
static inline void hl_frame(hl_t *h, const hl_facts_t *f) {
    h->title_frames = f->title ? h->title_frames + 1u : 0u;
    h->session_frames = f->session ? h->session_frames + 1u : 0u;
    h->wait_frames = f->session && f->waiting ? h->wait_frames + 1u : 0u;
    for (uint32_t i = 0; i < h->presses; i++) {
        hl_press_t *pr = &h->press[i];
        bool reached = false;
        switch (pr->anchor) {
        case HL_AT_FRAME:
            reached = f->frame >= pr->n;
            break;
        case HL_AT_TITLE:
            reached = h->title_frames > pr->n;
            break;
        case HL_AT_SESSION:
            reached = h->session_frames > pr->n;
            break;
        case HL_AT_OP:
            reached = f->ops >= pr->n;
            break;
        default:
            reached = h->wait_frames > (h->hold_ops != 0u && f->ops >= h->hold_ops ? h->hold_frames : pr->n);
            break;
        }
        if (!reached || pr->fired) {
            continue;
        }
        if (pr->action == HL_DO_DUMP) {
            h->dump_due = true;
        } else if (pr->action == HL_DO_QUIT) {
            h->quit_due = true;
        } else if (pr->action == HL_DO_FAULT) {
            h->fault_due = true;
        } else if (h->hold_left == 0u && h->released) {
            h->held = pr->buttons;
            h->hold_left = pr->hold;
            h->released = false;
            h->pressed++;
            const uint32_t m[2] = {pr->buttons, pr->line};
            hl_event(h, "press", f->frame, m, 2u);
        } else {
            continue; // a press waits for the last one's release
        }
        pr->fired = pr->anchor != HL_AT_WAIT;
        h->wait_frames = pr->anchor == HL_AT_WAIT ? 0u : h->wait_frames;
    }
}

// Whether app's session waits for the player: a click wait, a waiting message without auto mode, an open CHOICE or
// MENU (play's op procedure waits on its event: its options are up for the player's input).
static inline bool hl_waits(const us_app_t *a) {
    const us_play_t *p = &a->play;
    const bool choosing = p->op.event && (p->op.code == (uint32_t)US_OP_CHOICE || p->op.code == (uint32_t)US_OP_MENU);
    return a->view.state == US_APP_PLAY && (us_play_awaits_input(p) || choosing);
}

// The anchors' facts of app's frame `f` (the frame hook's), `waiting` hl_waits's.
static inline hl_facts_t hl_app_facts(const us_app_frame_t *f, bool waiting) {
    return (hl_facts_t){.frame = f->frame,
                        .ops = us_diag_counter(US_DIAG_OPS),
                        .title = f->view.state == US_APP_TITLE && f->view.overlays == 0u,
                        .session = f->session,
                        .waiting = f->session && waiting};
}

// The script's session started directly (`session <root>`), once the boot has brought app to its title with nothing
// over it (main, between frames: before the next frame's step), with its entry state's `var` lines (us_test_session.h
// ses_start; the entry's session hook keeps ui's title away). Whether it started now (a refused root takes app's fatal
// path).
static inline bool hl_start(hl_t *h, us_app_t *a) {
    if (!h->direct || h->started || a->view.state != US_APP_TITLE || a->view.overlays != 0u) {
        return false;
    }
    h->started = true;
    (void)ses_start(a, h->root, h->var_words, h->var_values, h->vars);
    return true;
}

// The skip check's key of the script's `skip <mode>` for this frame's sample (us_test_skip.h: the whole game's skip
// check, the key test_play.c's `hostrun <held|first|onoff>` takes, from the session's own state): R, the product's skip
// key, while the mode's key is down; the session's skip unread switched on, the check's forced skip (hostrun's).
// Nothing before a session plays. Main (the pad hook, frame phase 1, before ui maps the pad).
static inline uint32_t hl_skip_key(hl_t *h, us_app_t *a) {
    if (!h->skip || a->view.state != US_APP_PLAY ||
        (h->skip_until != 0u && us_diag_counter(US_DIAG_OPS) >= h->skip_until)) {
        return 0u;
    }
    if (!a->play.config.skip_unread) {
        us_play_config_t c = a->play.config;
        c.skip_unread = true;
        us_play_set_config(&a->play, &c);
    }
    us_play_input_t in = {.skip = false};
    sk_input(&a->play, &in);
    return in.skip ? US_PAD_R : 0u;
}

// The scripted buttons of this frame's sample (frame phase 1). Main (the pad hook).
static inline uint32_t hl_pad(hl_t *h) {
    h->sampled = h->hold_left > 0u ? h->held : 0u;
    h->released = h->released || h->hold_left == 0u;
    h->hold_left -= h->hold_left > 0u ? 1u : 0u;
    return h->sampled;
}

static inline void hl_row_frame(hl_t *h, const hl_frame_row_t *r) {
    char row[HL_ROW];
    size_t used = 0;
    hl_cat(row, sizeof row, &used, "frame");
    const uint64_t v[] = {r->frame,       r->elapsed,     r->scene_us,    r->ops,         h->unit,
                          h->word,        r->stalls,      r->clip_misses, r->underruns,   r->kick,
                          r->vbl,         r->done,        r->flags,       r->end_vbl,     r->end,
                          r->phase_us[0], r->phase_us[1], r->phase_us[2], r->phase_us[3], r->phase_us[4],
                          r->phase_us[5], r->run_us[0],   r->run_us[1],   r->run_us[2]};
    for (size_t i = 0; i < sizeof v / sizeof v[0]; i++) {
        hl_num(row, sizeof row, &used, v[i], false);
    }
    hl_row(h, row);
}

static inline void hl_row_op(hl_t *h, uint32_t unit, uint32_t word, const char *name, uint64_t start_us,
                             uint64_t end_us) {
    h->unit = unit;
    h->word = word;
    char row[HL_ROW];
    size_t used = 0;
    hl_cat(row, sizeof row, &used, "op");
    hl_num(row, sizeof row, &used, unit, false);
    hl_num(row, sizeof row, &used, word, false);
    hl_cat(row, sizeof row, &used, " ");
    hl_cat(row, sizeof row, &used, name);
    hl_num(row, sizeof row, &used, start_us, false);
    hl_num(row, sizeof row, &used, end_us, false);
    hl_row(h, row);
}

// A channel file's path: the folder, then `name`.
static inline void hl_path(const hl_t *h, char *out, size_t room, const char *name) {
    size_t used = 0;
    hl_cat(out, room, &used, h->dir);
    hl_cat(out, room, &used, name);
}

// The channel at folder `dir`: its pad script read, its output folder (hwlink/) made, the telemetry file begun.
static inline void hl_open(hl_t *h, const char *dir) {
    size_t used = 0;
    hl_cat(h->dir, sizeof h->dir, &used, dir);
    char path[HL_PATH];
    h->released = true;
    hl_path(h, path, sizeof path, "pad.txt");
    hl_load(h, path);
    hl_path(h, path, sizeof path, "hwlink");
    (void)mkdir(path, 0777);
    hl_path(h, h->tele, sizeof h->tele, "hwlink/telemetry.txt");
    FILE *f = fopen(h->tele, "w"); // begun empty: the writer appends
    if (f != NULL) {
        (void)fclose(f);
    }
    hl_row(h, "utsusemi-hwlink/2");
}

// The GE idle until the next hand-over, the display at `line` (main, gpu's idle word: us_app_hooks_t idle) at system
// time `now_us`: the writer may start an append until HL_WRITE_ROOM_US before that vblank (none when less is left).
static inline void hl_idle(hl_t *h, uint32_t line, uint64_t now_us) {
    const uint32_t vblank_us = (uint32_t)(US_BUDGET_GPU_VBLANK_MS * 1000.0f + 0.5f);
    const uint32_t left = (HL_LINES - (line < (uint32_t)HL_LINES ? line : (uint32_t)HL_LINES)) * vblank_us / HL_LINES;
    if (left >= (uint32_t)HL_WRITE_ROOM_US) {
        US_STORE_REL(&h->room_until, (uint32_t)now_us + left - (uint32_t)HL_WRITE_ROOM_US);
    }
}

// Hands the rows waiting over to the writer (main, at a frame's end: once HL_FLUSH_BYTES wait or HL_FLUSH_FRAMES
// frames have passed, or at once with `now`): the bytes handed over (0: none, or the writer has the other block yet,
// and they wait for a later frame). Main writes nothing (lane CPUFRAME: the writes it made took its frames).
static inline uint32_t hl_flush(hl_t *h, bool now) {
    h->since_flush++;
    if (h->used == 0u || (!now && h->used < HL_FLUSH_BYTES && h->since_flush < HL_FLUSH_FRAMES)) {
        return 0u;
    }
    const uint32_t n = h->used;
    return hl_hand(h) ? n : 0u;
}

#endif // US_TEST_HWLINK_H
