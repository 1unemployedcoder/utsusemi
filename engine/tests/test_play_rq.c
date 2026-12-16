// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the running effects' present requesters (play/play_rq.c, play/play_clock.c; script.md section 5's
// present requests, analysis note A-16, ruling W3-R49; the converter's `ir.presents` and `ir.threads` state the same
// rules) on the session of a one-unit package (us_test_play.h), with hand-made requesters and the presents rule's
// passes at the vblanks: a requester's look (its start and its last step in engine ms, us_play_look_t), when it has
// taken its last step, which passes have it request a present (a level where its integer level changes, a path at
// every pass through its end step, a shake's ticks), its next request, and the steps a wait took up to its end
// (us_play_take), from which the next pass steps it on. Where a hand-off yield or a typing poll crosses a vblank
// follows from these requests, and with it every op's virtual start: INV-SCR-4's one time rule (lane HWRUN3: two
// errors seeded into us_play_look_t's refactor passed every other play test and changed the real package's host run).
// Every expected value is worked out by hand beside it, on the grid of US_VM_VBLANK_US = 16680 us (vblank k at
// 16680 k us) and the engine's whole-ms clock (a virtual time of t us reads ceil(t / 1000) ms).
// INV-SCR-4

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "base/us_assert.h"
#include "gen/us_ops.h"
#include "play/play.h"
#include "play/play_int.h"
#include "us_test.h"
#include "us_test_play.h"

// The engine ms of vblank k's time, k = 0..7: ceil(16680 k / 1000).
static const int64_t VB_MS[8] = {0, 17, 34, 51, 67, 84, 101, 117};

// The level of these checks: a change of 2 over 100 ms from 0 on the linear curve (curve 0). Its factor
// F = floor(65536 c / 100) reaches 32768 at c = 50, so its level floor(2 F / 65536) is 0 up to 49 ms, 1 from 50 ms, and
// the whole change, 2, from its time, 100 ms: few changes, so its steps request at a few passes alone.
static const us_play_rq_t LEVEL = {.kind = US_PLAY_RQ_STEPS, .natural = 100000, .delta = 2, .total = 100};
// The path of these checks: a progress (a move) of 40 ms from 0, its runner presenting nothing after its end step.
static const us_play_rq_t PATH = {.kind = US_PLAY_RQ_EVERY, .natural = 40000};

static int64_t vb(uint32_t k) {
    return (int64_t)k * (int64_t)US_VM_VBLANK_US;
}

// The session's ledger as a session starts it: no requester runs, nothing drawn, no thread has work.
static us_play_t *fresh(void) {
    us_play_ledger_start(s_pt_play.led);
    return &s_pt_play;
}

// A pass's look from the pass at vblank k - 1 (for k = 1: from before the session's first us, -1) to vblank k.
static us_play_look_t window(uint32_t k) {
    return (us_play_look_t){.lo = k > 1u ? vb(k - 1u) : -1, .lo_ms = VB_MS[k - 1u], .t = vb(k), .t_ms = VB_MS[k]};
}

// What one pass should do, and why.
typedef struct pass_t {
    bool presents;
    const char *why;
} pass_t;

// Runs the threads' passes at vblanks `from`..`from + n - 1` (the presents rule's state stepped at each, as the
// session's passes step it) against `want`, printing each that differs; true when all agree.
static bool passes(const char *what, uint32_t from, const pass_t *want, uint32_t n) {
    bool ok = true;
    for (uint32_t i = 0; i < n; i++) {
        const bool got = us_play_presents(&s_pt_play, vb(from + i));
        if (got != want[i].presents) {
            (void)printf("test_play_rq: %s: the pass at vblank %u presents %d, want %d (%s)\n", what, from + i, got,
                         want[i].presents, want[i].why);
            ok = false;
        }
    }
    return ok;
}

// The engine's whole-ms clock rounds up: vblank k reads VB_MS[k], the first pass's lo (-1 us) reads 0. A requester's
// look: a path started at 2.5 ms (start ceil(2.5) = 3 ms) and ending at 42.5 ms takes its end step
// ceil(42.5) - 3 = 40 ms after its start; an op that ends it sooner, at 30 ms, leaves it the step before,
// ceil(29.999) - 3 = 27 ms; an endless one has none. A level of 40 ms takes its last step at its time at the latest
// (an end at 80 ms: ceil(79.999) - 3 = 77, held to 40; endless: 40). A shake's ticks need neither.
static void check_look(void) {
    for (uint32_t v = 0; v < 8u; v++) {
        US_TEST_CHECK(us_play_engine_ms(vb(v)) == VB_MS[v]);
    }
    US_TEST_CHECK(us_play_engine_ms(-1) == 0);
    const us_play_rq_t path = {.kind = US_PLAY_RQ_EVERY, .start = 2500, .natural = 42500};
    us_play_look_t k = window(1);
    us_play_rq_look(&path, 42500, &k);
    US_TEST_CHECK(k.start_ms == 3 && k.stop == 40);
    us_play_rq_look(&path, 30000, &k);
    US_TEST_CHECK(k.start_ms == 3 && k.stop == 27);
    us_play_rq_look(&path, US_PLAY_ENDLESS, &k);
    US_TEST_CHECK(k.start_ms == 3 && k.stop == US_PLAY_NONE);
    const us_play_rq_t level = {.kind = US_PLAY_RQ_STEPS, .start = 2500, .natural = 42500, .delta = 2, .total = 40};
    us_play_rq_look(&level, 80000, &k);
    US_TEST_CHECK(k.start_ms == 3 && k.stop == 40);
    us_play_rq_look(&level, US_PLAY_ENDLESS, &k);
    US_TEST_CHECK(k.start_ms == 3 && k.stop == 40);
    const us_play_rq_t ticks = {.kind = US_PLAY_RQ_TICKS, .natural = US_PLAY_ENDLESS};
    us_play_rq_look(&ticks, 50000, &k);
    US_TEST_CHECK(k.start_ms == US_PLAY_NONE && k.stop == US_PLAY_NONE);
}

// Whether a requester has taken its last step by a pass's lo (where the previous pass took its steps to), whatever the
// pass's t: the path of 40 ms has not by lo 34 ms (vblank 2) though t, 51 ms (vblank 3), is past its end step, and has
// by lo 40 ms; a shake's ticks have by its end (50 ms), never when endless.
static void check_over(void) {
    us_play_look_t k = window(3);
    us_play_rq_look(&PATH, 40000, &k);
    US_TEST_CHECK(k.start_ms == 0 && k.stop == 40);
    const bool not_over_before_its_end_step = !us_play_rq_over(&PATH, &k, 40000);
    US_TEST_CHECK(not_over_before_its_end_step);
    k.lo = 40000;
    k.lo_ms = 40;
    US_TEST_CHECK(us_play_rq_over(&PATH, &k, 40000));
    const us_play_rq_t ticks = {.kind = US_PLAY_RQ_TICKS, .natural = US_PLAY_ENDLESS};
    us_play_look_t tk = {.lo = 49999, .lo_ms = US_PLAY_NONE, .t = vb(3), .t_ms = US_PLAY_NONE};
    us_play_rq_look(&ticks, 50000, &tk);
    US_TEST_CHECK(!us_play_rq_over(&ticks, &tk, 50000));
    tk.lo = 50000;
    US_TEST_CHECK(us_play_rq_over(&ticks, &tk, 50000) && !us_play_rq_over(&ticks, &tk, US_PLAY_ENDLESS));
}

// One pass's look at a requester: the pass at `vblank` from the one before, its effect ending at `end`.
typedef struct look_case_t {
    const us_play_rq_t *r;
    int64_t end;
    uint32_t vblank;
    bool want;
    const char *why;
} look_case_t;

// Which passes have a requester request (us_play_rq_requested), each case's steps (c0, c1] in engine ms after its
// start, c1 held to its last step.
static void check_requested(void) {
    static const us_play_rq_t ticks = {.kind = US_PLAY_RQ_TICKS, .natural = US_PLAY_ENDLESS};
    static const look_case_t cases[] = {
        {&LEVEL, 100000, 1, true, "the level's first step (0, 17] always"},
        {&LEVEL, 100000, 2, false, "the level over (17, 34]: 0 throughout"},
        {&LEVEL, 100000, 3, true, "the level over (34, 51]: 0 -> 1 at 50 ms"},
        {&LEVEL, 100000, 4, false, "the level over (51, 67]: 1 throughout"},
        {&LEVEL, 100000, 6, true, "the level over (84, 100]: 1 -> 2, its whole change at its time"},
        {&LEVEL, 100000, 7, false, "the level over (101, 100]: no step after its last"},
        {&LEVEL, 60000, 3, true, "the level an op ends at 60 ms, over (34, 51]: 0 -> 1 before the op"},
        {&LEVEL, 60000, 4, false, "the level an op ended at 60 ms, at 66.72 ms: no step from the op on"},
        {&PATH, 40000, 2, true, "the path over (17, 34]: every step requests"},
        {&PATH, 40000, 3, true, "the path over (34, 40]: its end step among them"},
        {&PATH, 40000, 4, false, "the path over (51, 40]: no step after its end step"},
        {&ticks, US_PLAY_ENDLESS, 3, true, "an endless shake: a tick at every pass after another"},
        {&ticks, 50000, 3, false, "a shake that ended at 50 ms, at 50.04 ms"},
    };
    for (uint32_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const look_case_t *c = &cases[i];
        us_play_look_t k = window(c->vblank);
        us_play_rq_look(c->r, c->end, &k);
        const bool got = us_play_rq_requested(&s_pt_play, c->r, &k, c->end);
        if (got != c->want) {
            (void)printf("test_play_rq: requested %d, want %d: %s\n", got, c->want, c->why);
        }
        US_TEST_CHECK(got == c->want);
    }
}

// The next request after a pass at t, at the first us its engine ms reach its step (c ms from a start at 0: (c - 1) x
// 1000 + 1 us): after 16.68 ms (17 ms, level 0) the level's change at 50 ms, 49001 us; after 50.04 ms (51 ms, level 1)
// its whole change at 100 ms, 99001 us; none from its time on. The path's next step after 33.36 ms (34 ms) is 35 ms,
// 34001 us; none from its end step (40 ms) on.
static void check_next(void) {
    us_play_t *p = fresh();
    const uint32_t key = us_play_key(US_TARGET_FILTER, US_PLAY_LP_OWN); // a shake's alone reads it
    US_TEST_CHECK(us_play_rq_next_at(p, &LEVEL, key, vb(1), 100000) == 49001);
    US_TEST_CHECK(us_play_rq_next_at(p, &LEVEL, key, vb(3), 100000) == 99001);
    US_TEST_CHECK(us_play_rq_next_at(p, &LEVEL, key, 100000, 100000) == US_PLAY_NONE);
    US_TEST_CHECK(us_play_rq_next_at(p, &PATH, key, vb(2), 40000) == 34001);
    US_TEST_CHECK(us_play_rq_next_at(p, &PATH, key, 40000, 40000) == US_PLAY_NONE);
}

// The path of 40 ms from 0 on object 3 requests at every pass from its first step through its end step: the passes at
// vblanks 1, 2 and 3 step it over (0, 17], (17, 34] and (34, 40] ms, its end step at 40 ms before vblank 3's 50.04 ms,
// so it is not over by that pass's lo; the pass at vblank 4 (from 51 ms) finds it over and drops it, and nothing else
// presents.
static void check_path_passes(void) {
    us_play_t *p = fresh();
    const uint32_t key = us_play_key(3, US_PLAY_P_X);
    us_play_fx_start(p, key, 0, 40000, US_PLAY_NONE, &PATH);
    static const pass_t through[3] = {
        {true, "its steps (0, 17]"},
        {true, "its steps (17, 34]"},
        {true, "its steps (34, 40], the end step among them: not over by lo 34 ms"},
    };
    const bool path_requests_through_its_end_step = passes("the path of 40 ms", 1u, through, 3u);
    US_TEST_CHECK(path_requests_through_its_end_step);
    const bool path_live_until_the_pass_after_its_end_step = p->led->fx[key].has_rq == 1u;
    US_TEST_CHECK(path_live_until_the_pass_after_its_end_step);
    static const pass_t after[1] = {{false, "over by lo 51 ms: dropped, nothing presents"}};
    US_TEST_CHECK(passes("the path of 40 ms", 4u, after, 1u) && p->led->fx[key].has_rq == 0u);
}

// A commit's path (its runner presents in the pass after its end step, script.md section 5): the end step is first
// taken at 39.001 ms (engine 40 ms), whose pass is at vblank 3; the runner's present comes in the pass after, vblank 4
// (66.72 ms), which its over requester requests though it steps no more; vblank 5 (from 66.72 ms) drops it.
static void check_path_after(void) {
    us_play_t *p = fresh();
    const uint32_t key = us_play_key(3, US_PLAY_P_X);
    const us_play_rq_t commit = {.kind = US_PLAY_RQ_EVERY, .staged = 1, .after = 1};
    us_play_fx_start(p, key, 0, 40000, US_PLAY_NONE, &commit);
    US_TEST_CHECK(us_play_after_end(p, &p->led->fx[key].rq, 40000) == vb(4));
    static const pass_t want[5] = {
        {true, "its steps (0, 17]"},
        {true, "its steps (17, 34]"},
        {true, "its steps (34, 40], the end step among them"},
        {true, "its runner's present in the pass after its end step"},
        {false, "over, and its runner's present made: dropped"},
    };
    US_TEST_CHECK(passes("a commit's path of 40 ms", 1u, want, 5u) && p->led->fx[key].has_rq == 0u);
}

// The level of 100 ms from 0 on the filter layer requests at its first step and where its level changes: vblank 1
// ((0, 17] ms), vblank 3 ((34, 51]: 0 -> 1 at 50 ms) and vblank 6 ((84, 100]: its end step at 100 ms, 1 -> 2, not over
// by that pass's lo 84 ms); vblank 7 (from 101 ms) finds it over and drops it.
static void check_level_passes(void) {
    us_play_t *p = fresh();
    const uint32_t key = us_play_key(US_TARGET_FILTER, US_PLAY_LP_OWN);
    us_play_fx_start(p, key, 0, 100000, US_PLAY_NONE, &LEVEL);
    US_TEST_CHECK(p->led->fx[key].rq.total == 100u && p->led->fx[key].rq.natural == 100000);
    static const pass_t steps[6] = {
        {true, "its first step (0, 17] always"},
        {false, "(17, 34]: level 0 throughout"},
        {true, "(34, 51]: its level becomes 1 at 50 ms"},
        {false, "(51, 67]: level 1 throughout"},
        {false, "(67, 84]: level 1 throughout"},
        {true, "(84, 100]: its end step at 100 ms, the whole change 2: not over by lo 84 ms"},
    };
    const bool level_requests_where_it_changes_through_its_end_step = passes("the level of 100 ms", 1u, steps, 6u);
    US_TEST_CHECK(level_requests_where_it_changes_through_its_end_step);
    static const pass_t after[1] = {{false, "over by lo 101 ms: dropped, nothing presents"}};
    US_TEST_CHECK(passes("the level of 100 ms", 7u, after, 1u) && p->led->fx[key].has_rq == 0u);
}

// The level of 100 ms after passes at vblanks 1 and 2, a wait that ended at `took` (us_play_take: it returns in the
// pass that took the running effects' steps up to its end), then the pass at vblank 3 against `third`, and on as
// check_level_passes; whether that third pass agrees.
static bool level_taken(int64_t took, const pass_t *third) {
    us_play_t *p = fresh();
    const uint32_t key = us_play_key(US_TARGET_FILTER, US_PLAY_LP_OWN);
    us_play_fx_start(p, key, 0, 100000, US_PLAY_NONE, &LEVEL);
    static const pass_t first[2] = {{true, "its first step (0, 17]"}, {false, "(17, 34]: level 0 throughout"}};
    US_TEST_CHECK(passes("the level of 100 ms", 1u, first, 2u));
    us_play_take(p, took);
    US_TEST_CHECK(p->led->fx[key].taken == took);
    const bool agrees = passes("the level of 100 ms, its steps taken by a wait", 3u, third, 1u);
    static const pass_t rest[4] = {
        {false, "(51, 67]: level 1, the steps taken all before lo"},
        {false, "(67, 84]: level 1 throughout"},
        {true, "(84, 100]: its end step, 1 -> 2"},
        {false, "over by lo 101 ms: dropped"},
    };
    const bool level_requests_its_end_step_after_the_steps_taken =
        passes("the level of 100 ms, its steps taken by a wait", 4u, rest, 4u);
    US_TEST_CHECK(level_requests_its_end_step_after_the_steps_taken);
    US_TEST_CHECK(p->led->fx[key].has_rq == 0u && p->led->fx[key].taken == US_PLAY_NONE);
    return agrees;
}

// The next pass steps a requester on from where a wait took its steps, when that is after its lo (script.md section
// 5: a wait that ends with its effects resumes the script in the pass after their end steps', and that pass took
// them): steps taken up to 50 ms leave the pass at vblank 3 the level's steps (50, 51] ms, level 1 at both, so it
// requests nothing (from its own lo, 34 ms, it would see 0 -> 1 again); steps taken up to 40 ms leave it (40, 51], and
// the change at 50 ms requests.
static void check_taken(void) {
    static const pass_t from_50[1] = {{false, "(50, 51] from the steps taken to 50 ms: level 1 at both"}};
    const bool steps_a_wait_took_request_nothing_again = level_taken(50000, from_50);
    US_TEST_CHECK(steps_a_wait_took_request_nothing_again);
    static const pass_t from_40[1] = {{true, "(40, 51] from the steps taken to 40 ms: 0 -> 1 at 50 ms"}};
    const bool a_change_after_the_steps_taken_requests = level_taken(40000, from_40);
    US_TEST_CHECK(a_change_after_the_steps_taken_requests);
}

// ---- the animation queue (script.md section 5, the original's own threads; the converter's `ir.threads`) ----------

// Asset and curve keys for a ledger that names none (the queue's save below holds no asset).
static bool no_key(void *ctx, uint32_t id, uint64_t *key) {
    (void)ctx;
    (void)key;
    return id == 0u;
}

static bool no_id(void *ctx, uint64_t key, uint32_t *id) {
    (void)ctx;
    *id = 0;
    return key == 0u;
}

static const us_scene_keys_t NO_KEYS = {
    .asset_key = no_key, .asset_id = no_id, .curve_key = no_key, .curve_index = no_id};

// The ledger saved and loaded back in place (the queue's messages kept by a save: formats.toml save `scene`).
static bool ledger_round_trip(us_play_t *p) {
    static uint8_t buf[US_PLAY_CAPTURE_BYTES];
    us_serial_t w;
    us_serial_writer(&w, buf, sizeof buf);
    if (us_play_ledger_save(p, &w, &NO_KEYS) != US_OK) {
        return false;
    }
    us_serial_t r;
    us_serial_reader(&r, buf, w.pos);
    return us_play_ledger_load(p, &r, &NO_KEYS, true) == US_OK;
}

// Skip mode's transitions at the session's start (the crash of 2026-12-12: New game, skip pressed; play_clock.c:333):
// each posts a free of every sprite object below 32 and holds one hand-off yield, then hand-off yields while one of
// those animations runs, so where the clock does not move between them the queue keeps what one pass did not take,
// 31 messages a transition, without bound: the original's manager takes one per pass whatever it holds. Every pass
// here presents (the particle layer is shown), so each takes one vblank, and the passes are counted by the clock:
// object 3's flipbook starts at vblank 10 (its START taken by the hand-off yield's pass, which presents: vblank 11);
// the first transition's 32 frees take five passes (0, 1, 2, then 3's in two, its flipbook running: vblank 16, 28
// left), the four others one each (vblank 20, 28 + 4 x 31 = 152 left); then a flipbook's start on object 40 waits for
// the 152 frees ahead of it, resuming in the pass that takes it (script.md section 5): its hand-off yield's pass and
// 151 more, vblank 172, where it starts. A save taken with the 152 queued keeps every message (with `saved` it is).
static bool skip_frees(bool saved) {
    us_play_t *p = fresh();
    p->led->layers |= 1u << US_PLAY_L_PARTICLES; // every pass presents
    int64_t t = us_play_start_animation(p, 3u, 100000, 3u, vb(10));
    bool ok = t == vb(11) && p->led->anim[3].on != 0u;
    uint8_t objs[32];
    for (uint32_t i = 0; i < 32u; i++) {
        objs[i] = (uint8_t)i;
    }
    for (uint32_t k = 0; k < 5u; k++) {
        t = us_play_free_animations(p, objs, 32u, 1u, t);
    }
    ok = ok && t == vb(20) && p->led->queue_count == 152u && p->led->anim[3].on == 0u;
    if (saved) {
        ok = ok && ledger_round_trip(p) && p->led->queue_count == 152u;
    }
    t = us_play_start_animation(p, 40u, 50000, 2u, t);
    ok = ok && t == vb(172) && p->led->queue_count == 0u && p->led->anim[40].on != 0u && p->led->anim[40].start == t;
    if (!ok) {
        (void)printf("test_play_rq: skip's frees (saved %d): at %lld us, %u queued, flipbook 40 on %u\n", (int)saved,
                     (long long)t, p->led->queue_count, (unsigned)p->led->anim[40].on);
    }
    return ok;
}

// A stop reported before the trap that follows it (a US_ASSERT names its place).
static void panic(const us_panic_t *pn) {
    (void)printf("test_play_rq: panic %s:%u %s\n", pn->file, (unsigned)pn->line, us_err_name(pn->err));
    (void)fflush(stdout);
}

static void check_queue(void) {
    const bool skip_mode_s_frees_queue_without_bound = skip_frees(false);
    US_TEST_CHECK(skip_mode_s_frees_queue_without_bound);
    const bool a_save_keeps_every_queued_message = skip_frees(true);
    US_TEST_CHECK(a_save_keeps_every_queued_message);
}

int main(void) {
    us_panic_set_hook(panic);
    US_TEST_CHECK(US_VM_VBLANK_US == 16680u); // the grid every value here is worked out on
    static const uint32_t code[1] = {(uint32_t)US_OP_END};
    const us_play_hooks_t hooks = {0};
    US_TEST_CHECK(pt_package(code, 1u, NULL, &hooks));
    check_look();
    check_over();
    check_requested();
    check_next();
    check_path_passes();
    check_path_after();
    check_level_passes();
    check_taken();
    check_queue();
    return us_test_result("test_play_rq");
}
