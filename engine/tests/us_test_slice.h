// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The slice run's driver (tools/slice.py; PLAN.md Stage 3's slice: T-HOSTRUN, T-SMOKE and T-PIX on the converter's
// real package), shared by the host program (test_slice.c `run`) and the test EBOOT (psp/slice/main.c): one session
// of the package in test mode as the trace oracle (us_app_env_t oracle: auto mode switched on at its first frame, the
// player confirming when the session waits for him, a choice's first option, a menu's first offered button), the
// product's frame loop and threads otherwise. Its plan (a text file) names the unit the session starts at (`root
// <unit>`), the op whose n-th end ends the run (`stop <op> <n>`; `stop MENU 1`: the opening's units return to the
// title's menu) and the frames to dump (`dump <scene us> <id>`, ascending: the frame shown at that scene time, which is
// the last frame drawn before it; testing.md section 4); and, as test_play.c's planned host runs take them
// (us_test_hostplan.h; tools/wholegame.py's sessions), the state the session is entered with (`var <var word>
// <value>`), the player's answers to its choices and menus in order (`answer <result>`: through play's choice_take
// hook, the oracle's answer past the last), the session's frames at most (`frames <n>`, 0: none) and the skip key of
// the whole game's skip check (`mode <held|first|onoff>`, us_test_skip.h: skip unread on). The title's hook
// starts the session itself (app_int.h us_app_session_start) so that the state is stored after the start has cleared
// the session's variables and before its first step, where the host run stores it, and then answers that no other
// session follows. It writes, into its output folder, every op as it ends (trace.txt: `op <unit> <word> <name> <start
// us> <end us>`, and after it, as test_play.c's host run prints them, the outcome of a capture its start took
// (`capture <ok> <position> <scene> <info> <error>`), while a capture is held its CRC32 (`cap <crc> <position> <scene>
// <info>`: the digest of the state a save there stores) and after a MSG or a held capture the window's text
// (`text <page shown> <page> <revealed> <hidden> <plate on>`)), the dumped frames (dumps.bin: per frame a record of
// SLICE_DUMP_HEAD bytes, little-endian words: "USDP", the id, the frame's scene time (two words) and number, the pixel
// bytes that follow, the camera's y (px) and scale (16.16), the window's opacity and its page's style (bit 8: a page
// shown), the colour filter's level and kind, the diffusion's level, the pictures the scene shows (their count, then a
// word of motion: bit 0 the screen quake runs, bit 1 a shake runs on the background or a shown object), the layers
// the frame drew minified (render's us_render_minified: their count, then SLICE_DUMP_MINIFIED pairs of the drawn
// variant's pack id and its texel density, 16.16 texels per screen pixel), a word of change (bit 0: a transition
// composites the snapshot, bit 1: a change is running, sl_changing), the camera's y and scale at the snapshot's frame
// (frame k: the old shot's view the snapshot holds), what T-PIX excludes by name ran in that frame or the one before it
// (sl_excluded's bits), then each shown picture's pack id (the background's first, an object's with bit 31 set when a
// mask is on it); then the screen's
// RGBA rows when the GE drew them, the PSP; the host's gpu draws none) and the results (slice.txt, key=value lines as
// engine/tests/psp/ run.sh reads them: the error, the frames, the missed vblanks, the stall and clip-miss counters, the
// underruns, the dumps taken and those taken late, the answers taken and given, the oracle's answers past them, whether
// the plan's frames ran out). Nothing it writes holds game data: unit indices, numbers and the frames' pixels, which
// stay outside the repository with the package.

#ifndef US_TEST_SLICE_H
#define US_TEST_SLICE_H

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app/app.h"
#include "app/app_int.h"
#include "base/base.h"
#include "diag/diag.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "render/render.h"
#include "us_test_session.h"
#include "us_test_skip.h"
#include "vm/vm.h"

enum {
    SLICE_DUMPS_MAX = 8192,                                              // frames one plan dumps at most
    SLICE_PATH = US_APP_PATH_BYTES + 32,                                 // an output file's path
    SLICE_DUMP_HEAD = 192,                                               // a dump record's head
    SLICE_DUMP_MINIFIED = 4,                                             // the minified layers it names at most
    SLICE_DUMP_CHANGE_AT = 96,                                           // the byte of its word of change
    SLICE_DUMP_PICTURE_AT = 112,                                         // the byte of its first picture
    SLICE_DUMP_PICTURES = (SLICE_DUMP_HEAD - SLICE_DUMP_PICTURE_AT) / 4, // the pictures it names at most
    SLICE_DUMP_PIXELS = US_VRAM_SCREEN_W * US_VRAM_SCREEN_H * 4,         // its RGBA rows
    SLICE_OUT_MAX = 8192,                                                // the results' bytes
    SLICE_VARS_MAX = 512,                                                // the state's variables one plan sets
    SLICE_ANSWERS_MAX = 1024,                                            // the answers one plan gives
};

typedef struct slice_dump_t {
    uint64_t at_us; // the scene time the frame is shown at
    uint32_t id;    // the plan's id (the points file's line)
    uint32_t pad;
} slice_dump_t;

static struct {
    char dir[US_APP_PATH_BYTES]; // the output folder, ending in '/'
    char out[SLICE_OUT_MAX];     // the results
    size_t used;
    FILE *trace;
    FILE *dumps;
    uint32_t root;
    char stop[24]; // the run ends once the stop_n-th op of this name has ended ("": at the session's end)
    uint32_t stop_n;
    bool done;          // ... it has
    bool finished;      // the results are written
    bool started;       // the session has been started
    bool toggled;       // auto mode switched on
    bool pixels;        // the dumps carry the frames' pixels (the GE drew them)
    bool planned;       // the plan holds a state, answers or frames: play's choice_take is the plan's
    bool plan_ok;       // every plan line was read (none past its table)
    bool out_of_frames; // the plan's frames ran out before the session ended
    bool ge_on;         // the GE draws the frame being run (the entry's switch, `ge`, left it on)
    bool ge_stale;      // the GE came on while a transition ran: its snapshot was taken with the GE off
    uint8_t pad[6];
    // The entry's switch of the GE (the whole game's EBOOT's, ge_off.c; NULL: the GE always draws): off from the
    // session's start but within `ge_lead` before each dump.
    void (*ge)(bool on);
    uint64_t ge_lead; // the plan's lead (us; 0: no window)
    uint32_t ops;
    uint32_t var_words[SLICE_VARS_MAX];
    int32_t var_values[SLICE_VARS_MAX];
    uint32_t var_count;
    int32_t answers[SLICE_ANSWERS_MAX];
    uint32_t answer_count;
    uint32_t answer_next; // the answers taken
    uint32_t answer_none; // the oracle's answers given past them
    uint32_t frames;      // the session's frames at most (0: none)
    uint32_t frames_run;  // the frames since the session started
    uint32_t cap_taken;   // play's captures reported so far
    uint32_t dump_count;
    uint32_t next_dump;
    uint32_t dumped;
    uint32_t late;  // dumps whose frame came after their time (a held clock, the session's first frames)
    int32_t snap_y; // the camera at the last snapshot's frame (frame k of a commit)
    uint32_t snap_scale;
    uint32_t snap_excluded; // sl_excluded at that frame or the one before it
    uint32_t excluded;      // sl_excluded at the last frame drawn
    slice_dump_t plan[SLICE_DUMPS_MAX];
} s_sl;

// Appends `text` to the string in buf[size] that *used bytes hold (cut at its room, always terminated).
static void sl_cat(char *buf, size_t size, size_t *used, const char *text) {
    while (*text != '\0' && *used + 1u < size) {
        buf[(*used)++] = *text++;
    }
    buf[*used] = '\0';
}

// Appends `v` in decimal.
static void sl_cat_u(char *buf, size_t size, size_t *used, uint64_t v) {
    char d[24];
    size_t n = sizeof d - 1u;
    d[n] = '\0';
    do {
        d[--n] = (char)('0' + (v % 10u));
        v /= 10u;
    } while (v != 0u && n > 0u);
    sl_cat(buf, size, used, d + n);
}

static void sl_put(const char *key, const char *value) {
    sl_cat(s_sl.out, SLICE_OUT_MAX, &s_sl.used, "slice.");
    sl_cat(s_sl.out, SLICE_OUT_MAX, &s_sl.used, key);
    sl_cat(s_sl.out, SLICE_OUT_MAX, &s_sl.used, "=");
    sl_cat(s_sl.out, SLICE_OUT_MAX, &s_sl.used, value);
    sl_cat(s_sl.out, SLICE_OUT_MAX, &s_sl.used, "\n");
}

static void sl_put_u(const char *key, uint64_t value) {
    char v[24];
    size_t n = 0;
    sl_cat_u(v, sizeof v, &n, value);
    sl_put(key, v);
}

static FILE *sl_open(const char *name, const char *mode) {
    char path[SLICE_PATH];
    size_t n = 0;
    sl_cat(path, sizeof path, &n, s_sl.dir);
    sl_cat(path, sizeof path, &n, name);
    return fopen(path, mode);
}

// A plan line (see the module text) into s_sl; whether it named the root.
static bool sl_line(const char *line) {
    char *end = NULL;
    if (strncmp(line, "root ", 5) == 0) {
        s_sl.root = (uint32_t)strtoul(line + 5, &end, 10);
        return end != line + 5;
    }
    if (strncmp(line, "stop ", 5) == 0) {
        size_t n = 0;
        const char *p = line + 5;
        while (p[n] != ' ' && p[n] != '\0' && n + 1u < sizeof s_sl.stop) {
            s_sl.stop[n] = p[n];
            n++;
        }
        s_sl.stop[n] = '\0';
        s_sl.stop_n = (uint32_t)strtoul(p + n, &end, 10);
    } else if (strncmp(line, "dump ", 5) == 0 && s_sl.dump_count < SLICE_DUMPS_MAX) {
        const uint64_t at = strtoull(line + 5, &end, 10);
        const char *id = end;
        const uint32_t n = (uint32_t)strtoul(id, &end, 10);
        if (end != id) {
            s_sl.plan[s_sl.dump_count++] = (slice_dump_t){.at_us = at, .id = n};
        }
    } else if (strncmp(line, "var ", 4) == 0) {
        s_sl.planned = true;
        s_sl.plan_ok = s_sl.plan_ok && s_sl.var_count < (uint32_t)SLICE_VARS_MAX;
        if (s_sl.var_count < (uint32_t)SLICE_VARS_MAX) {
            s_sl.var_words[s_sl.var_count] = (uint32_t)strtoul(line + 4, &end, 10);
            s_sl.var_values[s_sl.var_count++] = (int32_t)strtol(end, NULL, 10);
        }
    } else if (strncmp(line, "answer ", 7) == 0) {
        s_sl.planned = true;
        s_sl.plan_ok = s_sl.plan_ok && s_sl.answer_count < (uint32_t)SLICE_ANSWERS_MAX;
        if (s_sl.answer_count < (uint32_t)SLICE_ANSWERS_MAX) {
            s_sl.answers[s_sl.answer_count++] = (int32_t)strtol(line + 7, NULL, 10);
        }
    } else if (strncmp(line, "ge_lead ", 8) == 0) {
        s_sl.ge_lead = strtoull(line + 8, NULL, 10);
    } else if (strncmp(line, "frames ", 7) == 0) {
        s_sl.planned = true;
        s_sl.frames = (uint32_t)strtoul(line + 7, NULL, 10);
    } else if (strncmp(line, "mode ", 5) == 0) {
        char mode[16] = {0};
        for (size_t i = 0; i + 1u < sizeof mode && line[5u + i] != '\0' && line[5u + i] != '\n'; i++) {
            mode[i] = line[5u + i];
        }
        s_sl.plan_ok = s_sl.plan_ok && sk_parse(mode);
    }
    return false;
}

// Reads the plan `path` and opens the outputs in `dir` (ending in '/'); false when either fails.
static bool sl_start(const char *path, const char *dir, bool pixels) {
    size_t used = 0;
    sl_cat(s_sl.dir, sizeof s_sl.dir, &used, dir);
    s_sl.pixels = pixels;
    s_sl.ge_on = true; // the boot's lists reach the GE: an entry's switch turns it off once the session has started
    sl_put("format", "utsusemi-psptest/1");
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return false;
    }
    char line[96];
    bool root = false;
    s_sl.plan_ok = true;
    while (fgets(line, sizeof line, f) != NULL) {
        root = sl_line(line) || root;
    }
    (void)fclose(f);
    s_sl.trace = sl_open("trace.txt", "w");
    s_sl.dumps = s_sl.dump_count > 0u ? sl_open("dumps.bin", "wb") : NULL;
    sl_put("plan", root && s_sl.plan_ok ? "pass" : "fail");
    return root && s_sl.plan_ok && s_sl.trace != NULL && (s_sl.dump_count == 0u || s_sl.dumps != NULL);
}

// The player's answer to the open choice or menu (play's choice_take, a planned session's): the plan's next, else the
// oracle's (a menu's first button offered, which play holds in op.n, or a choice's first option), counted.
static int32_t sl_answer(void *ctx) {
    (void)ctx;
    const uint32_t k = s_sl.answer_next++;
    if (k < s_sl.answer_count) {
        return s_sl.answers[k];
    }
    s_sl.answer_none++;
    return (int32_t)us_app_self()->play.op.n;
}

// The title's hook: starts the plan's session itself with its state (us_test_session.h ses_start: stored after the
// start has cleared the session's variables, before its first step, the system record not marked changed by it), a
// planned session's answers through play's choice_take; then no further session (app quits once this one has ended).
static bool sl_session(void *ctx, uint32_t *unit) {
    (void)ctx;
    (void)unit;
    us_app_t *a = us_app_self();
    s_sl.started = true;
    if (s_sl.planned) {
        a->play.hooks.choice_take = sl_answer;
    }
    if (ses_start(a, s_sl.root, s_sl.var_words, s_sl.var_values, s_sl.var_count) && s_sk.kind != SK_NONE) {
        us_play_config_t config = us_app_play_config();
        config.skip_unread = true; // the skip check's forced skip (us_test_skip.h)
        us_play_set_config(&a->play, &config);
    }
    return false;
}

// The oracle's input: auto mode switched on at the session's first input (the hook is asked from the boot's first
// frames on, before the title starts the session, when nothing reaches a session yet), the confirm when asked.
static void sl_input(void *ctx, bool awaits, us_play_input_t *in) {
    (void)ctx;
    in->auto_toggle = s_sl.started && !s_sl.toggled;
    s_sl.toggled = s_sl.toggled || in->auto_toggle;
    in->confirm = awaits;
    sk_input(&us_app_self()->play, in);
}

// Appends `v` as eight hexadecimal digits.
static void sl_cat_x8(char *buf, size_t size, size_t *used, uint32_t v) {
    char d[9];
    for (uint32_t i = 0; i < 8u; i++) {
        d[i] = "0123456789abcdef"[(v >> (28u - 4u * i)) & 0xFu];
    }
    d[8] = '\0';
    sl_cat(buf, size, used, d);
}

// The lines after an op's that test_play.c's host run prints (the module text): a capture its start took, the held
// capture's CRC32, the window's text after a MSG or with a held capture.
static void sl_trace_capture(const us_op_t *op) {
    const us_play_t *p = &us_app_self()->play;
    char line[256];
    size_t n = 0;
    if (p->cap.taken != s_sl.cap_taken) {
        s_sl.cap_taken = p->cap.taken;
        sl_cat(line, sizeof line, &n, "capture ");
        sl_cat_u(line, sizeof line, &n, p->cap.ok ? 1u : 0u);
        for (uint32_t part = 0; part < 3u; part++) {
            sl_cat(line, sizeof line, &n, " ");
            sl_cat_u(line, sizeof line, &n, p->cap.len[part]);
        }
        sl_cat(line, sizeof line, &n, " ");
        sl_cat(line, sizeof line, &n, us_err_name(p->cap.err));
        sl_cat(line, sizeof line, &n, "\n");
    }
    if (p->cap.ok) {
        uint32_t crc = 0;
        for (uint32_t part = 0; part < 3u; part++) {
            crc = us_base_crc32(crc, p->cap.buf + p->cap.at[part], p->cap.len[part]);
        }
        sl_cat(line, sizeof line, &n, "cap ");
        sl_cat_x8(line, sizeof line, &n, crc);
        for (uint32_t part = 0; part < 3u; part++) {
            sl_cat(line, sizeof line, &n, " ");
            sl_cat_u(line, sizeof line, &n, p->cap.len[part]);
        }
        sl_cat(line, sizeof line, &n, "\n");
    }
    if (op->code == US_OP_MSG || p->cap.ok) {
        const us_text_t *t = &p->text;
        const uint32_t v[5] = {(uint32_t)t->has_page, t->shown_page, t->revealed, t->hidden, (uint32_t)t->plate_on};
        sl_cat(line, sizeof line, &n, "text");
        for (uint32_t i = 0; i < 5u; i++) {
            sl_cat(line, sizeof line, &n, " ");
            sl_cat_u(line, sizeof line, &n, v[i]);
        }
        sl_cat(line, sizeof line, &n, "\n");
    }
    if (n > 0u) {
        (void)fputs(line, s_sl.trace);
    }
}

static void sl_trace(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx;
    s_sl.ops++;
    const char *name = us_ops_name((uint32_t)op->code);
    char line[128];
    size_t n = 0;
    sl_cat(line, sizeof line, &n, "op ");
    sl_cat_u(line, sizeof line, &n, unit);
    sl_cat(line, sizeof line, &n, " ");
    sl_cat_u(line, sizeof line, &n, pc);
    sl_cat(line, sizeof line, &n, " ");
    sl_cat(line, sizeof line, &n, name);
    sl_cat(line, sizeof line, &n, " ");
    sl_cat_u(line, sizeof line, &n, start_us);
    sl_cat(line, sizeof line, &n, " ");
    sl_cat_u(line, sizeof line, &n, end_us);
    sl_cat(line, sizeof line, &n, "\n");
    (void)fputs(line, s_sl.trace);
    sl_trace_capture(op);
    if (s_sl.stop_n > 0u && strcmp(name, s_sl.stop) == 0) {
        s_sl.stop_n--;
        s_sl.done = s_sl.stop_n == 0u;
    }
}

static void sl_put32(uint8_t *p, uint32_t v) {
    for (uint32_t i = 0; i < 4u; i++) {
        p[i] = (uint8_t)(v >> (8u * i));
    }
}

// The dump's motion word of scene `sc`: bit 0 the screen quake runs, bit 1 a shake runs on the background or a shown
// object (their seeded paths are not the reference's RNG: T-PIX excludes those frames by name, testing.md section 4).
static uint32_t sl_motion(const us_scene_t *sc) {
    bool shaking = sc->bg.cur.asset != 0u && sc->bg.shake.on != 0u;
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        shaking = shaking || (sc->obj[i].asset != 0u && sc->obj[i].shake.on != 0u);
    }
    return (sc->quake.on != 0u ? 1u : 0u) | (shaking ? 2u : 0u);
}

// Whether a change is running in scene `sc` after `now_us` (the dump's bit 1: T-PIX judges the frame as a
// mid-transition one, testing.md section 4): a transition, or an awaited timed effect of an object, the background,
// the scene band or a full-screen effect's level that ends at a fixed time after it (a shake or a looping track,
// which end at none, is the motion word's).
static bool sl_changing(const us_scene_t *sc, uint64_t now_us) {
    us_scene_transition_view_t tr;
    us_scene_transition_view(sc, &tr);
    bool changing = tr.kind != 0u;
    static const uint32_t layers[] = {US_TARGET_BACKGROUND, US_TARGET_SCENE,   US_TARGET_FILTER,
                                      US_TARGET_BLUR,       US_TARGET_MAGNIFY, US_TARGET_DIFFUSION};
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS + sizeof layers / sizeof layers[0] && !changing; i++) {
        const uint32_t target = i < US_LIMIT_OBJECTS ? i : layers[i - US_LIMIT_OBJECTS];
        const uint64_t until = us_scene_busy_until(sc, target);
        changing = until > now_us && until != US_SCENE_END_OPEN;
    }
    return changing;
}

// What T-PIX excludes by name runs in scene `sc` (testing.md section 4): bits 0 and 1 the motion word's, bit 2 the
// in-place luminance filter, bit 3 the diffusion.
static uint32_t sl_excluded(const us_scene_t *sc) {
    bool shown = false;
    const uint32_t *params = NULL;
    const bool luma = us_scene_effect_view(sc, US_TARGET_FILTER, &shown, &params) != 0u && params != NULL &&
                      params[0] == (uint32_t)US_FILTER_LUMA;
    const bool diffused = us_scene_effect_view(sc, US_TARGET_DIFFUSION, &shown, &params) != 0u;
    return sl_motion(sc) | (luma ? 4u : 0u) | (diffused ? 8u : 0u);
}

// Writes dump `d` of the frame `f` drew: its record's head, then the screen's rows (RGBA, the alpha byte as the GE
// left it) when the GE drew them.
static void sl_dump(const slice_dump_t *d, const us_app_frame_t *f) {
    uint8_t head[SLICE_DUMP_HEAD] = {'U', 'S', 'D', 'P'};
    sl_put32(head + 4, d->id);
    sl_put32(head + 8, (uint32_t)f->scene_us);
    sl_put32(head + 12, (uint32_t)(f->scene_us >> 32u));
    sl_put32(head + 16, f->frame);
    const bool pixels = s_sl.pixels && s_sl.ge_on; // the GE drew this frame
    sl_put32(head + 20, pixels ? (uint32_t)SLICE_DUMP_PIXELS : 0u);
    const us_play_t *p = &us_app_self()->play;
    const us_scene_t *sc = &p->scene;
    int32_t cam_y = 0;
    uint32_t scale = 0;
    us_scene_camera_view(sc, &cam_y, &scale);
    sl_put32(head + 24, (uint32_t)cam_y);
    sl_put32(head + 28, scale);
    int32_t sx = 0;
    int32_t sy = 0;
    sl_put32(head + 32, us_scene_window_view(sc, &sx, &sy));
    sl_put32(head + 36, (uint32_t)p->text.shown_style | (uint32_t)p->text.has_page << 8u);
    bool shown = false;
    const uint32_t *params = NULL;
    sl_put32(head + 40, us_scene_effect_view(sc, US_TARGET_FILTER, &shown, &params));
    sl_put32(head + 44, params != NULL ? params[0] : 0u);
    sl_put32(head + 48, us_scene_effect_view(sc, US_TARGET_DIFFUSION, &shown, &params));
    uint32_t n = 0;
    if (sc->bg.cur.asset != 0u) {
        sl_put32(head + SLICE_DUMP_PICTURE_AT, sc->bg.cur.asset);
        n++;
    }
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS && n < (uint32_t)SLICE_DUMP_PICTURES; i++) {
        if (sc->obj[i].asset != 0u) {
            const uint32_t id = sc->obj[i].asset | (sc->obj[i].mask != 0u ? 1u << 31u : 0u);
            sl_put32(head + SLICE_DUMP_PICTURE_AT + ((size_t)4u * n), id);
            n++;
        }
    }
    sl_put32(head + 52, n);
    sl_put32(head + 56, sl_motion(sc));
    uint32_t assets[SLICE_DUMP_MINIFIED] = {0};
    uint32_t dens[SLICE_DUMP_MINIFIED] = {0};
    sl_put32(head + 60, us_render_minified(assets, dens, SLICE_DUMP_MINIFIED));
    for (uint32_t i = 0; i < (uint32_t)SLICE_DUMP_MINIFIED; i++) {
        sl_put32(head + 64 + ((size_t)8u * i), assets[i]);
        sl_put32(head + 68 + ((size_t)8u * i), dens[i]);
    }
    us_scene_transition_view_t tr;
    us_scene_transition_view(sc, &tr);
    const uint32_t change = (tr.snapshot_used != 0u ? 1u : 0u) | (sl_changing(sc, f->scene_us) ? 2u : 0u) |
                            (s_sl.ge_stale && tr.snapshot_used != 0u ? 4u : 0u);
    sl_put32(head + SLICE_DUMP_CHANGE_AT, change);
    sl_put32(head + SLICE_DUMP_CHANGE_AT + 4, (uint32_t)s_sl.snap_y);
    sl_put32(head + SLICE_DUMP_CHANGE_AT + 8, s_sl.snap_scale);
    sl_put32(head + SLICE_DUMP_CHANGE_AT + 12, s_sl.snap_excluded);
    (void)fwrite(head, 1, sizeof head, s_sl.dumps);
    if (pixels) {
        us_gpu_drain(); // the frame's list is done: the CPU reads what it drew
        const uint32_t *px = us_gpu_vram_view(f->target);
        for (uint32_t y = 0; y < US_VRAM_SCREEN_H; y++) {
            (void)fwrite(px + ((size_t)y * (size_t)US_VRAM_STRIDE_PX), 4, US_VRAM_SCREEN_W, s_sl.dumps);
        }
    }
    s_sl.dumped++;
}

// The dumps due by the next frame's scene time `next`, from frame `f` (the last drawn before them), and the snapshot's
// camera at frame k of a commit.
static void sl_frame_dumps(const us_app_frame_t *f, const us_scene_t *sc, uint64_t next) {
    while (s_sl.next_dump < s_sl.dump_count && s_sl.plan[s_sl.next_dump].at_us <= next) {
        const slice_dump_t *d = &s_sl.plan[s_sl.next_dump++];
        s_sl.late += d->at_us <= f->scene_us ? 1u : 0u;
        sl_dump(d, f);
    }
    const uint32_t excluded = sl_excluded(sc);
    us_scene_transition_view_t tr;
    us_scene_transition_view(sc, &tr);
    if (tr.snapshot_due != 0u) { // frame k: the snapshot holds this frame's view
        us_scene_camera_view(sc, &s_sl.snap_y, &s_sl.snap_scale);
        s_sl.snap_excluded = excluded | s_sl.excluded;
    }
    s_sl.excluded = excluded;
}

// The GE's state for the next frame (an entry with a switch, the session started): on while the next frame's scene
// time lies within the plan's lead before the next dump (that dump then comes from a frame the GE drew), off otherwise;
// a GE switched on while a transition runs leaves its snapshot stale (taken with the GE off) until it has ended.
static void sl_ge(const us_scene_t *sc, uint64_t next) {
    us_scene_transition_view_t tr;
    us_scene_transition_view(sc, &tr);
    s_sl.ge_stale = s_sl.ge_stale && tr.kind != 0u;
    bool on = false;
    if (s_sl.ge_lead != 0u && s_sl.next_dump < s_sl.dump_count) {
        const uint64_t at = s_sl.plan[s_sl.next_dump].at_us;
        on = next <= at && next + s_sl.ge_lead >= at;
    }
    if (on != s_sl.ge_on) {
        s_sl.ge(on);
        s_sl.ge_on = on;
        s_sl.ge_stale = on && tr.kind != 0u;
    }
}

// After each frame: the dumps due by the next frame's scene time come from this one (the last drawn before them);
// then the GE's state for the next frame.
static void sl_frame(void *ctx, const us_app_frame_t *f) {
    (void)ctx;
    if (s_sl.started && s_sl.frames != 0u && ++s_sl.frames_run >= s_sl.frames && !s_sl.done) {
        s_sl.done = true; // the plan's frames ran out (a planned host run ends there too)
        s_sl.out_of_frames = true;
    }
    const us_scene_t *sc = &us_app_self()->play.scene;
    const uint64_t next = f->scene_us + US_VM_VBLANK_US;
    if (f->session && f->drawn) {
        sl_frame_dumps(f, sc, next);
    }
    if (s_sl.ge != NULL && s_sl.started) {
        sl_ge(sc, next);
    }
}

static void sl_finish(us_err_t err);

static void sl_stop(void *ctx, us_err_t err, const char *file, uint32_t line) {
    (void)ctx;
    char v[160];
    size_t n = 0;
    sl_cat(v, sizeof v, &n, file != NULL ? file : "-");
    sl_cat(v, sizeof v, &n, ":");
    sl_cat_u(v, sizeof v, &n, line);
    sl_cat(v, sizeof v, &n, " ");
    sl_cat(v, sizeof v, &n, us_err_name(err));
    sl_put("panic", v);
    sl_finish(err);
}

// The results after the run's last frame.
static void sl_finish(us_err_t err) {
    if (s_sl.finished) {
        return;
    }
    s_sl.finished = true;
    const us_app_stats_t st = us_app_stats();
    sl_put("error", us_err_name(err != US_OK ? err : st.error));
    sl_put_u("ops", s_sl.ops);
    sl_put("stop", s_sl.stop[0] != '\0' && s_sl.stop_n == 0u ? "reached" : "not reached");
    sl_put_u("frames", st.frames);
    sl_put_u("missed", st.missed);
    sl_put_u("dropped", st.dropped);
    sl_put_u("worst", st.worst);
    sl_put_u("stalled", st.stalled);
    sl_put_u("held", st.held);
    sl_put_u("stalls", us_diag_counter(US_DIAG_STALLS));
    sl_put_u("clip_misses", us_diag_counter(US_DIAG_CLIP_MISSES));
    sl_put_u("underruns", us_diag_counter(US_DIAG_UNDERRUNS));
    sl_put_u("dumps_planned", s_sl.dump_count);
    sl_put_u("dumps", s_sl.dumped);
    sl_put_u("dumps_late", s_sl.late);
    sl_put_u("answers_taken", s_sl.answer_next);
    sl_put_u("answers_given", s_sl.answer_count);
    sl_put_u("answers_none", s_sl.answer_none);
    sl_put_u("frames_out", s_sl.out_of_frames ? 1u : 0u);
    sl_put("done", "1");
    if (s_sl.trace != NULL) {
        (void)fclose(s_sl.trace);
        s_sl.trace = NULL;
    }
    if (s_sl.dumps != NULL) {
        (void)fclose(s_sl.dumps);
        s_sl.dumps = NULL;
    }
    FILE *f = sl_open("slice.txt", "w");
    if (f != NULL) {
        (void)fwrite(s_sl.out, 1, s_sl.used, f);
        (void)fclose(f);
    }
}

// The environment of the run: test mode as the trace oracle, this driver's hooks.
static void sl_env(us_app_env_t *env) {
    env->test = true;
    env->oracle = true;
    env->hooks = (us_app_hooks_t){
        .session = sl_session, .input = sl_input, .trace = sl_trace, .frame = sl_frame, .stop = sl_stop};
}

#endif // US_TEST_SLICE_H
