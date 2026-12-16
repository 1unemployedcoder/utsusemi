// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame recorder (app.h us_app_rec_t; render.md section 11; lane FLASH): the frame after its end as gpu's facts,
// the window's page, the ops run and the state around it describe it; the ring of the last frames; the page each frame
// buffer holds and the newest page shown, from which a stale frame (an earlier page shown again) and a raced one (the
// GE handed a list that draws the frame buffer the display reports scanning out) are found; the dumps they, the owner's
// mark and the entry ask for, written as numbers only.

#include "app/app.h"
#include "app/app_int.h"
#include "diag/diag.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "sys/sys.h"
#include "text/text.h"
#include "ui/ui.h"

// ---- the ring and what it finds ----------------------------------------------------------------------------------

// The frame buffer at VRAM offset `fb` as the ring keeps it: 0 FB0, 1 FB1, 2 none or another.
static uint8_t fb_index(uint32_t fb) {
    return fb == US_VRAM_FB0_OFFSET ? 0u : (fb == US_VRAM_FB1_OFFSET ? 1u : 2u);
}

// Asks for a dump `after` frames on, unless one is pending; a stale or raced one within US_APP_REC_DUMPS_MAX.
static void schedule(us_app_rec_t *r, us_app_rec_reason_t reason, uint32_t after, uint32_t frame) {
    const bool owner = reason == US_APP_REC_MARKED;
    if (r->reason == (uint32_t)US_APP_REC_NONE && (owner || r->auto_dumps < US_APP_REC_DUMPS_MAX)) {
        r->reason = (uint32_t)reason;
        r->due = after;
        r->trigger = frame;
        r->auto_dumps += owner ? 0u : 1u;
    }
}

void us_app_rec_add(us_app_rec_t *r, const us_app_rec_frame_t *f, uint64_t key) {
    us_app_rec_frame_t g = *f;
    // the display scans out the frame buffer it reports, else the one it was asked for, which holds the frame of the
    // list that drew it last; while the list handed over now draws that very frame buffer (raced), the scan shows
    // this frame where the GE has drawn already and the frame before where it has not
    // (which of its two reports the firmware means by the frame in effect is not measured: either one may be the latch)
    const bool raced = g.list != 0u && g.drawn < 2u && (g.seen == g.drawn || g.seen_next == g.drawn);
    const uint8_t shows = raced ? g.drawn : (g.seen < 2u ? g.seen : g.shown);
    const uint64_t held = shows < 2u ? r->holds[shows] : 0u;
    const bool stale = held != 0u && held < r->newest;
    const uint64_t newest = raced && key > held ? key : held;
    r->newest = newest > r->newest ? newest : r->newest;
    if (g.list != 0u && g.drawn < 2u) {
        r->holds[g.drawn] = key;
    }
    if (raced) {
        g.flags |= US_APP_REC_RACE;
        if (r->races++ == 0u) {
            schedule(r, US_APP_REC_RACED, US_APP_REC_AFTER, g.frame);
        }
    }
    if (stale) {
        g.flags |= US_APP_REC_STALE;
        r->stale++;
        schedule(r, US_APP_REC_STALED, US_APP_REC_AFTER, g.frame);
    }
    if (r->reason != (uint32_t)US_APP_REC_NONE && r->due > 0u && g.frame != r->trigger) {
        r->due--;
    }
    r->ring[r->frames % US_APP_REC_FRAMES] = g;
    r->frames++;
    r->cost_sum_us += g.cost_us;
    r->cost_max_us = g.cost_us > r->cost_max_us ? g.cost_us : r->cost_max_us;
}

void us_app_rec_mark(us_app_rec_t *r) {
    r->marks++;
    const uint32_t last = r->frames > 0u ? r->frames - 1u : 0u;
    r->ring[last % US_APP_REC_FRAMES].flags |= US_APP_REC_MARK;
    schedule(r, US_APP_REC_MARKED, 0u, r->ring[last % US_APP_REC_FRAMES].frame);
}

// ---- the dump ----------------------------------------------------------------------------------------------------

// Text written into a caller's buffer, cut at its end.
typedef struct text_t {
    char *out;
    uint32_t bytes;
    uint32_t len;
} text_t;

static void put_c(text_t *t, char c) {
    if (t->len < t->bytes) {
        t->out[t->len++] = c;
    }
}

static void put_s(text_t *t, const char *s) {
    for (; *s != '\0'; s++) {
        put_c(t, *s);
    }
}

static void put_u(text_t *t, uint64_t v) {
    char d[20];
    uint32_t n = 0;
    do {
        d[n++] = (char)('0' + (int)(v % 10u));
        v /= 10u;
    } while (v != 0u);
    while (n > 0u) {
        put_c(t, d[--n]);
    }
}

static void put_x(text_t *t, uint32_t v) {
    static const char HEX[] = "0123456789abcdef";
    put_s(t, "0x");
    for (int32_t shift = 28; shift >= 0; shift -= 4) {
        put_c(t, HEX[(v >> (uint32_t)shift) & 0xFu]);
    }
}

// ` key=value`.
static void put_kv(text_t *t, const char *key, uint64_t v) {
    put_c(t, ' ');
    put_s(t, key);
    put_c(t, '=');
    put_u(t, v);
}

static void put_flags(text_t *t, uint8_t flags) {
    static const char LETTERS[] = "phvxrm"; // session, held, saving, stale, race, mark (US_APP_REC_* in bit order)
    bool any = false;
    for (uint32_t b = 0; b < 6u; b++) {
        if ((flags & (1u << b)) != 0u) {
            put_c(t, LETTERS[b]);
            any = true;
        }
    }
    if (!any) {
        put_c(t, '-');
    }
}

static void put_frame(text_t *t, const us_app_rec_frame_t *f) {
    const uint32_t a[] = {f->frame, f->vcount,    f->elapsed,  f->list,        f->drawn,     f->shown,
                          f->seen,  f->seen_next, f->end_line, f->done_vcount, f->done_line, f->kick_line};
    for (uint32_t i = 0; i < sizeof a / sizeof a[0]; i++) {
        if (i > 0u) {
            put_c(t, ' ');
        }
        put_u(t, a[i]);
    }
    put_c(t, ' ');
    put_x(t, f->copies);
    put_c(t, ' ');
    put_flags(t, f->flags);
    const uint32_t b[] = {f->serial,  f->page, f->from,   f->to,  f->plate,
                          f->opacity, f->feed, f->screen, f->ops, f->cost_us};
    for (uint32_t i = 0; i < sizeof b / sizeof b[0]; i++) {
        put_c(t, ' ');
        put_u(t, b[i]);
    }
    put_c(t, '\n');
}

uint32_t us_app_rec_take(us_app_rec_t *r, bool now, char *out, uint32_t bytes) {
    static const char *const REASONS[] = {"none", "stale", "race", "mark", "end"};
    if (!now && (r->reason == (uint32_t)US_APP_REC_NONE || r->due > 0u)) {
        return 0u;
    }
    const bool pending = r->reason != (uint32_t)US_APP_REC_NONE;
    const uint32_t reason = pending ? r->reason : (uint32_t)US_APP_REC_ENDED;
    const uint32_t last = r->frames > 0u ? r->ring[(r->frames - 1u) % US_APP_REC_FRAMES].frame : 0u;
    text_t t = {.out = out, .bytes = bytes, .len = 0};
    put_s(&t, "flash reason=");
    put_s(&t, REASONS[reason < 5u ? reason : 0u]);
    put_kv(&t, "trigger", pending ? r->trigger : last);
    put_kv(&t, "frames", r->frames);
    put_kv(&t, "stale", r->stale);
    put_kv(&t, "races", r->races);
    put_kv(&t, "marks", r->marks);
    put_kv(&t, "dumps", r->dumps + 1u);
    put_kv(&t, "cost_mean_ns", r->frames > 0u ? r->cost_sum_us * 1000u / r->frames : 0u);
    put_kv(&t, "cost_max_us", r->cost_max_us);
    put_kv(&t, "gpu_ns", r->gpu_ns);
    put_s(
        &t,
        "\nframe vcount elapsed list drawn shown seen seen_next end_line done_vcount done_line kick_line copies flags "
        "serial page from to plate opacity feed screen ops cost_us\n");
    const uint32_t n = r->frames < US_APP_REC_FRAMES ? r->frames : US_APP_REC_FRAMES;
    for (uint32_t i = r->frames - n; i < r->frames; i++) {
        put_frame(&t, &r->ring[i % US_APP_REC_FRAMES]);
    }
    r->dumps++;
    r->reason = (uint32_t)US_APP_REC_NONE;
    r->due = 0u;
    return t.len;
}

// ---- the frame ---------------------------------------------------------------------------------------------------

// `v` of 0 ... US_SCENE_LEVEL_FULL as 0 ... 255.
static uint8_t level_of(uint32_t v) {
    const uint32_t l = v * 255u / US_SCENE_LEVEL_FULL;
    return (uint8_t)(l > 255u ? 255u : l);
}

static uint8_t clamp8(uint32_t v) {
    return (uint8_t)(v > 255u ? 255u : v);
}

void us_app_rec_frame(us_app_t *a, uint32_t elapsed, bool held, const us_text_t *text, uint64_t now_us) {
    us_app_rec_t *r = a->env.rec;
    const uint64_t t0 = us_sys_time_us();
    const us_gpu_facts_t g = us_gpu_facts();
    const bool session = a->view.state == US_APP_PLAY;
    us_app_rec_frame_t f = {.frame = a->stats.frames - 1u,
                            .vcount = a->vcount,
                            .list = g.list,
                            .done_vcount = g.done_vcount,
                            .end_vcount = g.end_vcount,
                            .copies = g.copies,
                            .end_line = g.end_line,
                            .done_line = g.done_line,
                            .kick_line = g.kick_line,
                            .drawn = fb_index(g.drawn),
                            .shown = fb_index(g.shown),
                            .seen = g.seen == US_GPU_SEEN_NONE ? 2u : fb_index(g.seen),
                            .seen_next = g.seen_next == US_GPU_SEEN_NONE ? 2u : fb_index(g.seen_next),
                            .elapsed = clamp8(elapsed),
                            .screen = a->ui_up ? (uint8_t)us_ui_screen() : 0u};
    f.flags = (uint8_t)((session ? US_APP_REC_SESSION : 0u) | (held ? US_APP_REC_HELD : 0u) |
                        (us_app_request_running(a) ? US_APP_REC_SAVING : 0u));
    uint64_t key = 0;
    if (text != NULL) {
        us_text_frame_t tf;
        us_text_frame(text, &a->play.scene, now_us, &tf);
        if (tf.opacity != 0u) { // the window shows a page
            f.serial = text->serial;
            f.page = text->shown_page;
            f.from = (uint16_t)tf.from[1];
            f.to = (uint16_t)tf.to[1];
            f.plate = clamp8(tf.to[0] - tf.from[0]);
            f.opacity = level_of(tf.opacity);
            f.feed = level_of(tf.feed);
            key = (uint64_t)text->serial << 16u | f.from;
        }
    }
    f.ops = us_diag_counter(US_DIAG_OPS);
    const uint64_t spent = us_sys_time_us() - t0;
    f.cost_us = (uint16_t)(spent > UINT16_MAX ? UINT16_MAX : spent);
    us_app_rec_add(r, &f, key);
}
