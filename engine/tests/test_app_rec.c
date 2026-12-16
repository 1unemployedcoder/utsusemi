// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of app's frame recorder (app.h us_app_rec_t, app_rec.c; render.md section 11; C-TEST-1, synthetic data
// only): the ring and what it finds over frames given as numbers (the frame pipeline as the PSP should run it: nothing;
// its seeds: a display that reports scanning out the frame buffer being drawn at a page change, a page older than one
// shown before, each found and dumped), the owner's mark, the dumps' text and their limit; then the recorder over app's
// frame loop on the host (a session with residency stalls, the display's model in gpu's host port), and the seed of a
// display that latches a vblank late found at every hand-over.

#include <string.h>

#include "us_test_app.h"

enum { A = 0, B = 1, TEXT_MAX = 65536 };

static char s_text[TEXT_MAX];

// gpu's frame pipeline as numbers (gpu.c): the list numbered `next` draws FB0 when odd, FB1 when even; the display was
// asked for the frame buffer of the last list handed over (`kicked`, 0: FB1 before the first).
typedef struct pipe_t {
    uint32_t next;
    uint32_t kicked;
} pipe_t;

static uint8_t fb_of(uint32_t list) {
    return (list & 1u) != 0u ? A : B;
}

// Frame `frame` of the pipeline: its list handed over (`hold`: none, the newest frame shown again), the display
// reporting the frame buffer asked for in effect and for the next frame, or with `late` the one the list draws in
// effect and the one asked for next (a swap latched a vblank late).
static us_app_rec_frame_t step(pipe_t *p, uint32_t frame, bool hold, bool late) {
    us_app_rec_frame_t f = {.frame = frame, .drawn = fb_of(p->next), .shown = fb_of(p->kicked)};
    f.seen = late ? f.drawn : f.shown;
    f.seen_next = f.shown;
    if (!hold) {
        f.list = p->next;
        p->kicked = p->next++;
    }
    return f;
}

// The key of page `serial` drawn from record `from` (app_rec.c's).
static uint64_t key(uint32_t serial, uint32_t from) {
    return (uint64_t)serial << 16u | from;
}

// The lines of the text of length `len`.
static uint32_t lines(const char *t, uint32_t len) {
    uint32_t n = 0;
    for (uint32_t i = 0; i < len; i++) {
        n += t[i] == '\n' ? 1u : 0u;
    }
    return n;
}

// The frame pipeline as it should run, the page changing every seven frames, typed records cleared within it, a frame
// without a page and residency stalls among them: nothing stale, nothing raced, no dump.
static void test_pipeline(void) {
    static us_app_rec_t r;
    us_test_fill(&r, 0, sizeof r);
    pipe_t p = {.next = 1u};
    for (uint32_t n = 0; n < 40u; n++) {
        const us_app_rec_frame_t f = step(&p, n, n % 9u == 4u, false);
        us_app_rec_add(&r, &f, n == 20u ? 0u : key(1u + n / 7u, n % 7u));
    }
    US_TEST_CHECK(r.frames == 40u && r.stale == 0u && r.races == 0u && r.reason == (uint32_t)US_APP_REC_NONE);
    US_TEST_CHECK(us_app_rec_take(&r, false, s_text, TEXT_MAX) == 0u && r.newest == key(6u, 3u));
    for (uint32_t n = 0; n < 40u; n++) {
        US_TEST_CHECK((r.ring[n].flags & (US_APP_REC_STALE | US_APP_REC_RACE)) == 0u);
    }
}

// The seed of the hardware hazard: from frame 6 on the display reports the frame buffer each list handed over draws (a
// swap latched a vblank late), raced; page 2's first frame (7) shows, and at its second (8) the frame buffer scanned
// out still holds page 1 where the GE has not drawn yet: stale. The first race asks for a dump US_APP_REC_AFTER frames
// on, with the ring up to then.
static void test_late_swap(void) {
    static us_app_rec_t r;
    us_test_fill(&r, 0, sizeof r);
    pipe_t p = {.next = 1u};
    uint32_t n = 0;
    for (; n < 8u; n++) {
        const us_app_rec_frame_t f = step(&p, n, false, n >= 6u);
        us_app_rec_add(&r, &f, key(n < 7u ? 1u : 2u, 0u));
    }
    US_TEST_CHECK(r.stale == 0u && r.races == 2u && r.newest == key(2u, 0u) && r.trigger == 6u);
    us_app_rec_frame_t f = step(&p, n++, false, true);
    us_app_rec_add(&r, &f, key(2u, 0u));
    US_TEST_CHECK(r.stale == 1u && r.races == 3u && r.reason == (uint32_t)US_APP_REC_RACED);
    US_TEST_CHECK(r.ring[8].flags == (US_APP_REC_STALE | US_APP_REC_RACE) && r.ring[6].flags == US_APP_REC_RACE);
    while (n <= 6u + US_APP_REC_AFTER) {
        US_TEST_CHECK(us_app_rec_take(&r, false, s_text, TEXT_MAX) == 0u);
        f = step(&p, n++, false, true);
        us_app_rec_add(&r, &f, key(2u, 0u));
    }
    const uint32_t len = us_app_rec_take(&r, false, s_text, TEXT_MAX);
    US_TEST_CHECK(len > 0u && strncmp(s_text, "flash reason=race trigger=6 frames=37 stale=1 races=31 ", 55) == 0);
    US_TEST_CHECK(lines(s_text, len) == 2u + n && r.dumps == 1u && r.reason == (uint32_t)US_APP_REC_NONE);
    // frame 8's row: list 9 draws FB0, the display asked for FB1 and reporting FB0; stale and raced
    US_TEST_CHECK(strstr(s_text, "\n8 0 0 9 0 1 0 1 0 0 0 0 0x00000000 xr 0 0 ") != NULL);
    // which of its two reports the firmware means by the frame in effect is not measured: either one naming the frame
    // buffer being drawn is a race
    us_test_fill(&r, 0, sizeof r);
    f = step(&p, 0u, false, false);
    f.seen_next = f.drawn;
    us_app_rec_add(&r, &f, key(1u, 0u));
    US_TEST_CHECK(r.races == 1u && r.ring[0].flags == US_APP_REC_RACE);
}

// The seed of a software regression: the display as it should be, the window's page going back (page 5 drawn again
// after page 6 showed): stale, a dump asked for US_APP_REC_AFTER frames on; a frame without a page is never stale, and
// a record cleared off the page and shown again is.
static void test_page_back(void) {
    static us_app_rec_t r;
    us_test_fill(&r, 0, sizeof r);
    pipe_t p = {.next = 1u};
    const uint64_t keys[10] = {key(5u, 0u), key(5u, 0u), key(6u, 0u), key(6u, 0u), key(5u, 0u),
                               key(5u, 0u), 0u,          key(6u, 3u), key(6u, 1u), key(6u, 1u)};
    for (uint32_t n = 0; n < 8u; n++) {
        const us_app_rec_frame_t f = step(&p, n, false, false);
        us_app_rec_add(&r, &f, keys[n]);
    }
    // frame 4's page 5 shows at frame 5, and frame 6 shows frame 5's
    US_TEST_CHECK(r.stale == 2u && r.races == 0u && r.reason == (uint32_t)US_APP_REC_STALED && r.trigger == 5u);
    US_TEST_CHECK(r.ring[5].flags == US_APP_REC_STALE && r.ring[6].flags == US_APP_REC_STALE && r.ring[7].flags == 0u);
    for (uint32_t n = 8; n < 10u; n++) {
        const us_app_rec_frame_t f = step(&p, n, false, false);
        us_app_rec_add(&r, &f, keys[n]);
    }
    // frame 8 shows frame 7's page 6 from record 3; frame 9 shows frame 8's, where record 1, cleared since, is back
    US_TEST_CHECK(r.stale == 3u && r.ring[8].flags == 0u && r.ring[9].flags == US_APP_REC_STALE);
}

// The owner's mark: flags the last frame, a dump at the next frame, however many came before; the stale and raced
// dumps stop at US_APP_REC_DUMPS_MAX; the entry's dump comes at once; the ring keeps the last US_APP_REC_FRAMES
// frames, oldest first.
static void test_mark_and_dumps(void) {
    static us_app_rec_t r;
    us_test_fill(&r, 0, sizeof r);
    pipe_t p = {.next = 1u};
    for (uint32_t n = 0; n < US_APP_REC_FRAMES + 10u; n++) {
        const us_app_rec_frame_t f = step(&p, n, false, false);
        us_app_rec_add(&r, &f, key(1u, 0u));
    }
    us_app_rec_mark(&r);
    US_TEST_CHECK(r.marks == 1u && r.reason == (uint32_t)US_APP_REC_MARKED);
    US_TEST_CHECK(r.ring[(US_APP_REC_FRAMES + 9u) % US_APP_REC_FRAMES].flags == US_APP_REC_MARK);
    uint32_t len = us_app_rec_take(&r, false, s_text, TEXT_MAX);
    US_TEST_CHECK(len > 0u && strncmp(s_text, "flash reason=mark trigger=265 frames=266 ", 41) == 0);
    US_TEST_CHECK(lines(s_text, len) == 2u + US_APP_REC_FRAMES);
    const char *first = strchr(strchr(s_text, '\n') + 1, '\n') + 1; // the oldest row kept: frame 10
    US_TEST_CHECK(strncmp(first, "10 0 0 11 0 1 1 1 ", 18) == 0);
    for (uint32_t i = 1; i <= US_APP_REC_DUMPS_MAX; i++) {
        us_app_rec_mark(&r);
        US_TEST_CHECK(us_app_rec_take(&r, false, s_text, TEXT_MAX) > 0u);
    }
    US_TEST_CHECK(r.marks == 1u + US_APP_REC_DUMPS_MAX && r.dumps == 1u + US_APP_REC_DUMPS_MAX && r.auto_dumps == 0u);
    // past the limit of stale and raced dumps: a stale frame is counted, not dumped; the owner's mark still is
    r.auto_dumps = US_APP_REC_DUMPS_MAX;
    us_app_rec_frame_t f = step(&p, US_APP_REC_FRAMES + 10u, false, false);
    us_app_rec_add(&r, &f, key(1u, 0u));
    r.holds[f.drawn] = key(0u, 9u); // as if the frame just drawn had been an earlier page
    f = step(&p, US_APP_REC_FRAMES + 11u, false, false);
    us_app_rec_add(&r, &f, key(1u, 0u));
    US_TEST_CHECK(r.stale == 1u && r.reason == (uint32_t)US_APP_REC_NONE);
    us_app_rec_mark(&r);
    US_TEST_CHECK(us_app_rec_take(&r, false, s_text, TEXT_MAX) > 0u);
    len = us_app_rec_take(&r, true, s_text, TEXT_MAX);
    US_TEST_CHECK(len > 0u && strncmp(s_text, "flash reason=end ", 17) == 0 && r.dumps == 3u + US_APP_REC_DUMPS_MAX);
    // a buffer too short cuts the text, never past it
    s_text[40] = '#';
    US_TEST_CHECK(us_app_rec_take(&r, true, s_text, 40u) == 40u && s_text[40] == '#');
}

// ---- over app's frame loop (each in a child) ---------------------------------------------------------------------

static us_app_rec_t s_rec;

// A session whose clocks are held while its picture loads (test_app.c's stall scenario) recorded, the display
// latching a vblank late from the third frame on with `late`; the frames whose clocks were held.
static uint32_t session_recorded(bool late) {
    s_words = 0;
    OP(US_OP_BG_FADE, US_PACK_ID(US_ASSET_CLASS_BG, 0u), 0, 0);
    OP(US_OP_WAIT, 50, 0);
    OP(US_OP_WAIT, 70, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.pump_every = 5;
    s_h.rec = &s_rec;
    US_TEST_CHECK(boot(true) == US_OK);
    uint32_t held = 0;
    for (uint32_t n = 0; n < FRAMES_MAX && frame() == US_APP_CONTINUE; n++) {
        held += (s_rec.ring[(s_rec.frames - 1u) % US_APP_REC_FRAMES].flags & US_APP_REC_HELD) != 0u ? 1u : 0u;
        if (late && n == 2u) {
            us_gpu_host_latch_late(true);
        }
    }
    US_TEST_CHECK(s_rec.frames == s_h.frames && s_rec.gpu_ns == 0u); // the host's clock stands still at boot
    return held;
}

// Every frame recorded with its list and frame buffers as gpu ran them, the display reporting the frame buffer asked
// for, never the one drawn: nothing stale, nothing raced.
static void check_session(void) {
    const uint32_t held = session_recorded(false);
    US_TEST_CHECK(held > 0u && s_rec.races == 0u && s_rec.stale == 0u && us_gpu_host_scan_hazards() == 0u);
    const uint32_t recorded = s_rec.frames < US_APP_REC_FRAMES ? s_rec.frames : US_APP_REC_FRAMES;
    uint32_t sessions = 0;
    for (uint32_t i = 0; i < recorded; i++) {
        const us_app_rec_frame_t *f = &s_rec.ring[i];
        US_TEST_CHECK(f->seen == f->shown && f->seen_next == f->shown && f->seen < 2u);
        US_TEST_CHECK(f->list == 0u || f->drawn != f->seen);
        sessions += (f->flags & US_APP_REC_SESSION) != 0u ? 1u : 0u;
    }
    US_TEST_CHECK(sessions > 0u);
}

// The seed: from the late latch on, every list is handed over while the display scans out its frame buffer, each a
// race the host's display model counts too; the first asks for a dump.
static void check_late(void) {
    (void)session_recorded(true);
    US_TEST_CHECK(s_rec.races > 0u && us_gpu_host_scan_hazards() == s_rec.races);
    US_TEST_CHECK(s_rec.reason == (uint32_t)US_APP_REC_RACED && s_rec.trigger == 3u);
}

int main(void) {
    test_pipeline();
    test_late_swap();
    test_page_back();
    test_mark_and_dumps();
    child(check_session, "recorded session");
    child(check_late, "recorded session, late latch");
    return us_test_result("test_app_rec");
}
