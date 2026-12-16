// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The app smoke (testing.md T-SMOKE): the runtime EBOOT in test mode in PPSSPPHeadless's software renderer. Every
// engine module and app's boot, threads and frame loop run as in the product; this entry replaces app/psp/app_psp.c and
// gives the hooks of test mode: the title starts the sessions of plan.txt (utsusemi.cli.appsmoke's, beside the EBOOT
// with the package's pack files) in order. A trace plan runs them as the trace oracle (T-HOSTRUN): auto mode is
// switched on at each session's first frame and the player confirms when the session waits for him, every op as it
// ends goes to the result file (appsmoke --check compares the trace with ir.timeline's), at each listed scene time the
// frame the GE drew is compared on every pixel with the frame fx/model.c computes (with ui's fills over it, the mark
// of auto mode; the pixels of ui's glyphs are the ui smoke's), and the session the plan names
// `nostall` (its preload plan) must run without a residency stall. A wiring plan (`mode wiring`) runs them through
// the product's wiring, the pad going through ui: Confirm pressed every other frame (Cancel while MENU's screen is up),
// the backlog opened with the square once it has an entry and closed with Cancel; it records that a choice, a menu, the
// backlog, a movie and the lights came up, and that MENU's buttons are labelled from the package's interface text block
// (app's load of the text class's asset into ui: each label's records gathered, the glyphs they draw). Both run with
// app's frame recorder (render.md section 11): every frame the display reports scanning out the frame buffer gpu
// asked for, never the one the list handed over draws, no frame shows a page older than one shown before, and frames
// that drew the window's page carry its key. Results go to appsmoke.txt next to the EBOOT, one key=value per line,
// ending with appsmoke.done=1; engine/tests/psp/run.sh checks them.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../fx/model.h"
#include "app/app.h"
#include "app/app_int.h"
#include "diag/diag.h"
#include "fx/fx_effects_int.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "sys/sys.h"
#include "ui/ui_int.h"
#include "video/video.h"

#define OUT_MAX      32768u
#define WIRE_FRAMES  3000u // a wiring run's frames at most (its sessions take a few hundred): past them, it hangs
#define SESSIONS_MAX 8u
#define FRAMES_MAX   8u
#define RGB          0x00FFFFFFu

// A listed frame: the session and scene time it is taken at, and the CPU model's input.
typedef struct listed_t {
    uint32_t session;
    uint64_t at_us;
    bool filter;   // fx/model.c's filter over `base`; else every pixel `base`
    uint32_t kind; // the filter's kind, colour (0xAABBGGRR) and level
    uint32_t color;
    uint32_t level;
    uint32_t base; // the colour under it (0xAABBGGRR)
    bool done;
    uint8_t pad[3];
} listed_t;

static struct {
    char out[OUT_MAX];
    size_t used;
    char path[US_APP_PATH_BYTES + 16u];
    us_app_env_t env;
    uint32_t units[SESSIONS_MAX];
    uint32_t sessions;
    uint32_t session; // the running session (SESSIONS_MAX before the first)
    bool toggled;     // auto mode switched on in this session
    listed_t frames[FRAMES_MAX];
    uint32_t listed;
    uint32_t frames_pass;
    bool wiring;                        // a wiring plan: the product's wiring, the pad through ui
    uint32_t nostall;                   // the session that must not stall (SESSIONS_MAX: none)
    uint32_t stalls[SESSIONS_MAX + 1u]; // diag's US_DIAG_STALLS at each session's start (and the run's end)
    uint32_t pad_frames;                // the pad's samples
    uint32_t backlog;                   // 0: not opened yet, 1: the square pressed, 2: seen open and Cancel pressed
    bool seen_choice;                   // a choice was up
    bool seen_menu;                     // MENU's screen was up
    bool seen_backlog;                  // the backlog view was open
    bool seen_movie;                    // a movie was active
    bool seen_lights;                   // the lights ran
    uint32_t text_runs;                 // MENU's labels laid out when its screen was first up
    uint32_t text_empty;                // ... of them, those that gathered no record
    uint32_t text_records;              // the records they gathered
    uint32_t text_sprites;              // the sprites text's glyph frame gives for them
    uint32_t rec_pages;                 // frames the recorder saw draw the window's page
    uint32_t rec_unseen;                // frames whose display report was not the frame buffer asked for
} s;

static us_app_rec_t s_rec; // app's frame recorder

static us_text_glyph_t s_run[US_UI_RECORDS]; // one label's records

// ---- results ---------------------------------------------------------------------------------------------------

static void put(const char *key, const char *value) {
    const int n = snprintf(s.out + s.used, OUT_MAX - s.used, "%s=%s\n", key, value);
    if (n > 0 && (size_t)n < OUT_MAX - s.used) {
        s.used += (size_t)n;
    }
}

static void put_u(const char *key, uint32_t value) {
    char v[16];
    (void)snprintf(v, sizeof v, "%u", (unsigned)value);
    put(key, v);
}

static void write_out(void) {
    FILE *f = fopen(s.path, "w");
    if (f != NULL) {
        (void)fwrite(s.out, 1, s.used, f);
        (void)fclose(f);
    }
}

// ---- the plan --------------------------------------------------------------------------------------------------

// Reads plan.txt beside the EBOOT: `session <unit>` lines in order, `frame <session> <us> fill <abgr>` and
// `frame <session> <us> filter <kind> <abgr> <level> <base abgr>` lines. False when it cannot be read.
static bool plan(void) {
    char path[US_APP_PATH_BYTES + 16u];
    (void)snprintf(path, sizeof path, "%splan.txt", s.env.root);
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return false;
    }
    char line[160];
    while (fgets(line, sizeof line, f) != NULL) {
        unsigned unit = 0;
        unsigned session = 0;
        unsigned long long at = 0;
        unsigned kind = 0;
        unsigned color = 0;
        unsigned level = 0;
        unsigned base = 0;
        if (sscanf(line, "session %u", &unit) == 1 && s.sessions < SESSIONS_MAX) {
            s.units[s.sessions++] = unit;
        } else if (strncmp(line, "mode wiring", 11) == 0) {
            s.wiring = true;
        } else if (sscanf(line, "nostall %u", &session) == 1) {
            s.nostall = session;
        } else if (s.listed < FRAMES_MAX &&
                   sscanf(line, "frame %u %llu filter %u %x %u %x", &session, &at, &kind, &color, &level, &base) == 6) {
            s.frames[s.listed++] = (listed_t){.session = session,
                                              .at_us = at,
                                              .filter = true,
                                              .kind = kind,
                                              .color = color,
                                              .level = level,
                                              .base = base};
        } else if (s.listed < FRAMES_MAX && sscanf(line, "frame %u %llu fill %x", &session, &at, &base) == 3) {
            s.frames[s.listed++] = (listed_t){.session = session, .at_us = at, .base = base};
        }
    }
    (void)fclose(f);
    return s.sessions > 0u;
}

// ---- the hooks -------------------------------------------------------------------------------------------------

static bool h_session(void *ctx, uint32_t *unit) {
    (void)ctx;
    const uint32_t next = s.session == SESSIONS_MAX ? 0u : s.session + 1u;
    if (next >= s.sessions) {
        return false;
    }
    s.session = next;
    s.toggled = false;
    s.stalls[next] = us_diag_counter(US_DIAG_STALLS);
    *unit = s.units[next];
    return true;
}

// The wiring plan's player: the square once the backlog has an entry (then Cancel once it shows), Cancel while MENU's
// screen is up, else Confirm every other frame.
static void h_pad(void *ctx, us_pad_t *pad) {
    (void)ctx;
    const bool even = s.pad_frames++ % 2u == 0u;
    const us_ui_screen_t screen = us_ui_screen();
    pad->held = 0;
    if (s.backlog == 0u && screen == US_UI_SCREEN_NONE && us_text_backlog_count(&us_app_self()->play.text) > 0u) {
        pad->held = even ? US_PAD_SQUARE : 0u;
        s.backlog = even ? 1u : 0u;
    } else if (s.backlog == 1u && screen == US_UI_SCREEN_BACKLOG) {
        pad->held = even ? US_PAD_CANCEL : 0u;
        s.backlog = even ? 2u : 1u;
    } else if (us_ui_script_state()->count > 0u) {
        pad->held = even ? US_PAD_CANCEL : 0u; // MENU's back
    } else if (screen == US_UI_SCREEN_NONE) {
        pad->held = even ? US_PAD_CONFIRM : 0u;
    }
}

static void h_input(void *ctx, bool awaits, us_play_input_t *in) {
    (void)ctx;
    in->auto_toggle = !s.toggled;
    s.toggled = true;
    in->confirm = awaits;
}

static void h_trace(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx;
    char v[96];
    (void)snprintf(v, sizeof v, "%u %u %u %s %llu %llu", (unsigned)s.session, (unsigned)unit, (unsigned)pc,
                   us_ops_name((uint32_t)op->code), (unsigned long long)start_us, (unsigned long long)end_us);
    put("app.op", v);
}

// ui's layer over the frame (its primitives as it laid the frame out: in the trace oracle's run the mark of auto mode
// in the reading's corner): its fills, and the screen rectangles of its glyph runs' sprites (text's glyph frame over
// the records ui gathers), whose pixels the ui smoke models.
#define UI_GLYPHS 64u
static struct {
    us_gpu_rect_t fill[US_UI_PRIMS];
    uint32_t abgr[US_UI_PRIMS];
    uint32_t fills;
    us_gpu_rect_t glyph[UI_GLYPHS];
    uint32_t glyphs;
} s_ui;

static void ui_layer(void) {
    const us_text_t *t = &us_app_self()->play.text;
    const us_ui_prims_t *l = us_ui_frame_prims();
    s_ui.fills = 0;
    s_ui.glyphs = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        const us_ui_prim_t *p = &l->p[i];
        if (p->kind == US_UI_PRIM_FILL) {
            s_ui.fill[s_ui.fills] = p->r;
            s_ui.abgr[s_ui.fills++] = p->abgr;
            continue;
        }
        const uint32_t n = us_ui_gather(p, s_run, US_UI_RECORDS);
        us_text_frame_t f;
        us_text_glyphs_frame(t, s_run, n, p->x, p->y, p->opacity, &f);
        us_text_sprite_t sp;
        while (us_text_sprite_next(t, &f, &sp) && s_ui.glyphs < UI_GLYPHS) {
            s_ui.glyph[s_ui.glyphs++] = sp.r;
        }
    }
}

static bool inside(const us_gpu_rect_t *r, uint32_t x, uint32_t y) {
    return (int32_t)x >= r->x0 && (int32_t)x < r->x1 && (int32_t)y >= r->y0 && (int32_t)y < r->y1;
}

// The pixels of the frame at VRAM `offset` whose colour differs from the model's: the scene's colour under ui's fills
// (premultiplied over), ui's glyph sprites' pixels left to the ui smoke.
static uint32_t bad_pixels(const listed_t *l, uint32_t offset) {
    const uint32_t scene = l->filter ? model_filter(l->kind, l->color, l->level, l->base) : l->base;
    const uint32_t *px = us_gpu_vram_view(offset);
    ui_layer();
    uint32_t bad = 0;
    for (uint32_t y = 0; y < MODEL_H; y++) {
        for (uint32_t x = 0; x < MODEL_W; x++) {
            uint32_t want = scene;
            bool glyph = false;
            for (uint32_t i = 0; i < s_ui.fills; i++) {
                const uint32_t c = s_ui.abgr[i];
                want = inside(&s_ui.fill[i], x, y) ? model_blend(c, 255u, want, 255u - (c >> 24u), false) : want;
            }
            for (uint32_t i = 0; i < s_ui.glyphs && !glyph; i++) {
                glyph = inside(&s_ui.glyph[i], x, y);
            }
            bad += !glyph && (px[y * US_VRAM_STRIDE_PX + x] & RGB) != (want & RGB) ? 1u : 0u;
        }
    }
    return bad;
}

static void finish(us_err_t err);

// MENU's screen's labels as ui lays them out now: each interface text's records gathered from the block app handed ui,
// and the sprites text's glyph frame gives for them (the glyphs the font draws).
static void menu_texts(void) {
    const us_text_t *t = &us_app_self()->play.text;
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i < l->n; i++) {
        const us_ui_prim_t *p = &l->p[i];
        if (p->kind != US_UI_PRIM_TEXT) {
            continue;
        }
        const uint32_t n = us_ui_gather(p, s_run, US_UI_RECORDS);
        s.text_runs++;
        s.text_empty += n == 0u ? 1u : 0u;
        s.text_records += n;
        us_text_frame_t f;
        us_text_glyphs_frame(t, s_run, n, p->x, p->y, p->opacity, &f);
        us_text_sprite_t sp;
        while (us_text_sprite_next(t, &f, &sp)) {
            s.text_sprites++;
        }
    }
}

static void h_frame(void *ctx, const us_app_frame_t *f) {
    (void)ctx;
    const us_app_rec_frame_t *r = &s_rec.ring[(s_rec.frames - 1u) % US_APP_REC_FRAMES];
    s.rec_pages += r->serial != 0u ? 1u : 0u;
    s.rec_unseen += r->seen != r->shown || r->seen_next != r->shown ? 1u : 0u;
    if (s.wiring && f->frame >= WIRE_FRAMES) {
        put("app.wire_frames", "fail");
        finish(US_OK);
    }
    s.seen_choice = s.seen_choice || us_ui_choice_state()->count > 0u;
    if (!s.seen_menu && us_ui_script_state()->count > 0u) {
        menu_texts();
    }
    s.seen_menu = s.seen_menu || us_ui_script_state()->count > 0u;
    s.seen_backlog = s.seen_backlog || us_ui_screen() == US_UI_SCREEN_BACKLOG;
    s.seen_movie = s.seen_movie || us_video_active();
    s.seen_lights = s.seen_lights || us_fx_effects_lights()->count > 0u;
    for (uint32_t k = 0; k < s.listed; k++) {
        listed_t *l = &s.frames[k];
        if (l->done || !f->session || !f->drawn || l->session != s.session || f->scene_us < l->at_us) {
            continue;
        }
        l->done = true;
        us_gpu_drain(); // the frame's list is done: the CPU reads what it drew
        const uint32_t bad = bad_pixels(l, f->target);
        char key[32];
        (void)snprintf(key, sizeof key, "app.frame.%u.bad", (unsigned)k);
        put_u(key, bad);
        (void)snprintf(key, sizeof key, "app.frame.%u.ui", (unsigned)k); // ui's fills over the scene
        put_u(key, s_ui.fills);
        (void)snprintf(key, sizeof key, "app.frame.%u", (unsigned)k);
        put(key, bad == 0u ? "pass" : "fail");
        s.frames_pass += bad == 0u ? 1u : 0u;
    }
}

static void h_stop(void *ctx, us_err_t err, const char *file, uint32_t line) {
    (void)ctx;
    char v[96];
    (void)snprintf(v, sizeof v, "%s:%u %s", file != NULL ? file : "-", (unsigned)line, us_err_name(err));
    put("appsmoke.panic", v);
    write_out();
}

// ---- the run ---------------------------------------------------------------------------------------------------

// The run's results after its last frame (or a wiring run past its frames: its sessions hang), then the exit.
static void finish(us_err_t err) {
    const us_app_stats_t st = us_app_stats();
    put("app.error", us_err_name(err != US_OK ? err : st.error));
    put_u("app.sessions", st.sessions);
    put_u("app.frames", st.frames);
    put_u("app.missed", st.missed);
    put_u("app.held", st.held);
    put_u("app.stalled", st.stalled);
    put_u("app.stalls", us_diag_counter(US_DIAG_STALLS));
    put_u("app.underruns", us_diag_counter(US_DIAG_UNDERRUNS));
    put_u("app.listed", s.listed);
    if (!s.wiring) {
        put("app.frames_compared", s.frames_pass == s.listed && s.listed > 0u ? "pass" : "fail");
    }
    put_u("app.rec.frames", s_rec.frames);
    put_u("app.rec.stale", s_rec.stale);
    put_u("app.rec.races", s_rec.races);
    put_u("app.rec.pages", s.rec_pages);
    put_u("app.rec.unseen", s.rec_unseen);
    put_u("app.rec.cost_mean_ns", s_rec.frames > 0u ? (uint32_t)(s_rec.cost_sum_us * 1000u / s_rec.frames) : 0u);
    put_u("app.rec.cost_max_us", s_rec.cost_max_us);
    put_u("app.rec.gpu_ns", s_rec.gpu_ns);
    const bool rec =
        s_rec.frames == st.frames && s_rec.stale == 0u && s_rec.races == 0u && s.rec_unseen == 0u && s.rec_pages > 0u;
    put("app.rec", rec ? "pass" : "fail");
    put("app.system_load", us_err_name(st.system_load));
    put("app.system_save", us_err_name(st.system_save));
    s.stalls[s.sessions] = us_diag_counter(US_DIAG_STALLS);
    if (s.nostall < s.sessions) {
        const uint32_t n = s.stalls[s.nostall + 1u] - s.stalls[s.nostall];
        put_u("app.nostall.stalls", n);
        put("app.nostall", n == 0u ? "pass" : "fail");
    }
    if (s.wiring) {
        put("wire.choice", s.seen_choice ? "pass" : "fail");
        put("wire.menu", s.seen_menu ? "pass" : "fail");
        put("wire.backlog", s.seen_backlog ? "pass" : "fail");
        const us_video_stats_t v = us_video_stats();
        put("wire.movie", s.seen_movie && v.err == US_OK && v.shown == v.frames && v.frames > 0u ? "pass" : "fail");
        put_u("wire.movie.shown", v.shown);
        put_u("wire.movie.frames", v.frames);
        put_u("wire.movie.decoded", v.decoded);
        put("wire.movie.err", us_err_name(v.err));
        put_u("wire.movie.raw", (uint32_t)v.raw);
        put("wire.lights", s.seen_lights ? "pass" : "fail");
        const us_text_block_t *t = us_ui_texts();
        put_u("wire.texts.pages", t != NULL ? t->page_count : 0u);
        put_u("wire.texts.runs", s.text_runs);
        put_u("wire.texts.records", s.text_records);
        put_u("wire.texts.sprites", s.text_sprites);
        const bool texts = t != NULL && t->page_count >= (uint32_t)US_UI_TEXT_CHARACTERS && s.text_runs > 0u &&
                           s.text_empty == 0u && s.text_sprites > 0u;
        put("wire.texts", texts ? "pass" : "fail");
    }
    put("appsmoke.done", "1");
    write_out();
    us_diag_wdog_disarm();
    us_sys_exit();
}

int main(int argc, char *argv[]) {
    us_app_paths(argc > 0 ? argv[0] : NULL, &s.env);
    (void)snprintf(s.path, sizeof s.path, "%sappsmoke.txt", s.env.root);
    put("appsmoke.format", "utsusemi-psptest/1");
    s.session = SESSIONS_MAX;
    s.nostall = SESSIONS_MAX;
    s.env.test = true;
    put("app.plan", plan() ? "pass" : "fail");
    s.env.oracle = !s.wiring;
    s.env.hooks = (us_app_hooks_t){.session = h_session,
                                   .input = s.wiring ? NULL : h_input,
                                   .pad = s.wiring ? h_pad : NULL,
                                   .trace = h_trace,
                                   .frame = h_frame,
                                   .stop = h_stop};
    s.env.rec = &s_rec;
    us_err_t err = us_app_boot(&s.env);
    put("app.boot", us_err_name(err));
    err = err == US_OK ? us_app_threads() : err;
    while (err == US_OK && us_app_frame() == US_APP_CONTINUE) {
    }
    finish(err);
}
