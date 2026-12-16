// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The planned session of test_play.c's `hostrun ... plan <file>` (C-TEST-1; tools/wholegame.py runs every session the
// converter's pass 9 runs on its real package, outside the gate; synthetic packages in tools/tests/test_wholegame.py):
// the plan (the entry state, the answers, the frames), the player's answers through the choice_take hook; every
// hostrun's frames drawn as the product's (render's residency: each drawn variant of a chain, a transition's rule
// mask, culling; a draw's stall holding the clocks; ruling LR-87) and the counted stalls and clip misses, each
// residency stall's place and a split message's page turns reported; and the still frames (system.md section 1,
// ruling LR-296): each frame's picture by the host model (us_test_still.h), every run of two or more drawn frames with
// one picture (`still <first drawn us> <last drawn us>`: what the hardware judge classes a missed frame `still` by),
// and the proof of play's word: every frame us_play_still called still for runtime.save.params.still_horizon_frames
// whose picture changed within them (`stillbad <its drawn us> <the change's>`, the first 20), summed up at the end
// (`stillcheck <frames called still> <of them changed> <runs printed>`), and how long play's word holds at a wait
// (`stillruns <runs> <p10> <p50> <p90> <max>`: the frames in a row it called still, each run a wait's still stretch
// less the horizon; each run as `stillrun <its first drawn us> <frames>`). Included by test_play.c.

#ifndef US_TEST_HOSTPLAN_H
#define US_TEST_HOSTPLAN_H

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "diag/diag.h"
#include "fx/fx.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "play/play_int.h"
#include "render/render.h"
#include "us_test_play.h"
#include "us_test_still.h"

// ---- a planned session (tools/wholegame.py: the whole game's sessions) ------------------------------------------

enum {
    PLAN_VARS_MAX = US_LIMIT_LFLAG + US_LIMIT_GFLAG + US_LIMIT_LWORK + US_LIMIT_GWORK + US_LIMIT_REGS,
    PLAN_ANSWERS_MAX = 1u << 16u,
};

// The plan of `hostrun ... plan <file>`: the state the session is entered with (`var <var word> <value>`: a `var`
// operand's word, spec/bytecode.toml types, stored once the session has started), the player's answers to its choices
// and menus in order (`answer <result>`: an option's index, a menu's button or -1 for back; each CHOICE and MENU takes
// the next, through the choice_take hook, at the first step that asks: the earliest vblank, as the oracle's answer),
// and the run's frames at most (`frames <n>`; 0: HOSTRUN_FRAMES). Past the last answer a choice takes the oracle's.
static struct {
    uint32_t var_words[PLAN_VARS_MAX];
    int32_t var_values[PLAN_VARS_MAX];
    uint32_t var_count;
    int32_t answers[PLAN_ANSWERS_MAX];
    uint32_t answer_count;
    uint32_t next;   // the answers taken
    uint32_t frames; // the run's frames at most
    uint32_t misses; // diag's clip misses reported so far
    uint32_t stalls; // diag's counted residency stalls reported so far
} s_plan;

// The run's frames at most: the plan's, else `otherwise`.
static uint32_t plan_frames(uint32_t otherwise) {
    return s_plan.frames != 0u ? s_plan.frames : otherwise;
}

// Reads the plan `path` (see s_plan); false when it cannot be read or holds more than its tables.
static bool plan_read(const char *path) {
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return false;
    }
    char line[96];
    bool ok = true;
    while (ok && fgets(line, sizeof line, f) != NULL) {
        char *end = NULL;
        if (strncmp(line, "var ", 4) == 0 && s_plan.var_count < PLAN_VARS_MAX) {
            s_plan.var_words[s_plan.var_count] = (uint32_t)strtoul(line + 4, &end, 10);
            s_plan.var_values[s_plan.var_count++] = (int32_t)strtol(end, NULL, 10);
        } else if (strncmp(line, "answer ", 7) == 0 && s_plan.answer_count < PLAN_ANSWERS_MAX) {
            s_plan.answers[s_plan.answer_count++] = (int32_t)strtol(line + 7, NULL, 10);
        } else if (strncmp(line, "frames ", 7) == 0) {
            s_plan.frames = (uint32_t)strtoul(line + 7, NULL, 10);
        } else {
            ok = line[0] == '\n' || line[0] == '#';
        }
    }
    (void)fclose(f);
    return ok;
}

// The player's answer to the open choice or menu: the plan's next, else the oracle's (a menu's first button offered,
// which play holds in op.n, or a choice's first option; `answer none` says so).
static int32_t plan_answer(void *ctx) {
    (void)ctx;
    const uint32_t k = s_plan.next++;
    if (k < s_plan.answer_count) {
        return s_plan.answers[k];
    }
    (void)printf("answer none\n");
    return (int32_t)s_pt_play.op.n;
}

static US_ALIGNED(64) uint8_t s_gpu_region[US_BUDGET_GPU_BYTES];
static US_ALIGNED(64) uint8_t s_fx_region[US_FX_EFFECTS_BYTES];

// Boots gpu (its host model; once a process: gpu.c asserts it, and a save's fresh boot keeps it as the GE keeps
// running), fx's effects and render over the booted cache: a session's frames are drawn as the product's
// (app_frame.c), so its pictures are needed as render's draw needs them (each drawn variant of a chain, a transition's
// rule mask, culling) and a draw that misses one holds the clocks. False on a failure.
static bool render_boot(void) {
    static bool s_gpu_started;
    if (!s_gpu_started) {
        us_gpu_host_reset();
        us_mem_arena_t g;
        us_mem_arena_init(&g, s_gpu_region, sizeof s_gpu_region);
        if (us_gpu_init(&g) != US_OK) {
            return false;
        }
        s_gpu_started = true;
    }
    us_mem_arena_t fx;
    us_mem_arena_init(&fx, s_fx_region, sizeof s_fx_region);
    if (us_fx_effects_init(&fx) != US_OK) {
        return false;
    }
    const us_render_hooks_t hooks = {.text_draw = NULL, .ui_draw = NULL}; // the window band's draws need no picture
    us_render_init(&hooks);
    return true;
}

// The last frame held the clocks (a draw's or the session's stall): the screen showed the player nothing new and the
// virtual time did not move, so no confirm reaches the next frame (in click mode every other frame gives one); a stall
// then leaves the trace the unstalled run's (script.md section 8).
static bool s_pt_held;

// Whether the player answers the session's wait for it at once (us_test_modes.h's modes answer only at their frames).
static bool s_pt_ask = true;

// The minified layers of each drawn frame (render's us_render_minified: T-PIX's minified class), printed when their
// count changes (`minified <count> <scene us>`): the stretches the owner's guide names (tools/slice.py guide).
static uint32_t s_pt_minified = UINT32_MAX;

static void minified_report(uint64_t now) {
    uint32_t asset = 0;
    uint32_t density = 0;
    const uint32_t n = us_render_minified(&asset, &density, 0u);
    if (n != s_pt_minified) {
        (void)printf("minified %" PRIu32 " %" PRIu64 "\n", n, now);
        s_pt_minified = n;
    }
}

// ---- the still frames (system.md section 1, ruling LR-296) -------------------------------------------------------

// The horizon play's word covers: still_horizon_frames vblanks of scene time.
#define STILL_HORIZON_US  ((uint64_t)US_BUDGET_SAVE_STILL_HORIZON_FRAMES * US_VM_VBLANK_US)
#define STILL_BAD_PRINTED 20u

// The run of frames with one picture the last frame ends: its picture, its first and last drawn times and frames, the
// last of its frames play called still (UINT64_MAX: none); the counts.
typedef struct still_run_t {
    uint64_t last;
    uint64_t from;
    uint64_t to;
    uint32_t run;
    uint64_t called;
    uint32_t still;
    uint32_t bad;
    uint32_t stretches;
    bool any;
} still_run_t;

static still_run_t s_still = {.called = UINT64_MAX};

// The runs of frames play called still in a row: their lengths (the first STILL_RUNS_MAX), the one going on and its
// first drawn time.
#define STILL_RUNS_MAX 65536u
static uint32_t s_still_runs[STILL_RUNS_MAX];
static uint32_t s_still_run_count;
static uint32_t s_still_run;
static uint64_t s_still_run_at;

// A run of frames play called still has ended: printed and kept.
static void still_run_end(void) {
    (void)printf("stillrun %" PRIu64 " %" PRIu32 "\n", s_still_run_at, s_still_run);
    if (s_still_run_count < STILL_RUNS_MAX) {
        s_still_runs[s_still_run_count] = s_still_run;
    }
    s_still_run_count++;
    s_still_run = 0;
}

// The run that ended before a frame of another picture drawn at `now` (NULL: the session's end): printed when two or
// more frames long; a frame play called still whose horizon reaches `now` is a change within it.
static void still_close(const uint64_t *now) {
    if (s_still.run >= 2u) {
        (void)printf("still %" PRIu64 " %" PRIu64 "\n", s_still.from, s_still.to);
        s_still.stretches++;
    }
    if (now != NULL && s_still.called != UINT64_MAX && *now <= s_still.called + STILL_HORIZON_US) {
        s_still.bad++;
        if (s_still.bad <= STILL_BAD_PRINTED) {
            (void)printf("stillbad %" PRIu64 " %" PRIu64 "\n", s_still.called, *now);
        }
    }
}

// A frame at drawn time `now` (`drawn`: render drew it; else the frame before stays on screen): its picture into the
// run, and play's word on it.
static void still_frame(uint64_t now, bool drawn) {
    const uint64_t c = drawn ? us_test_capture(&s_pt_play.scene, &s_pt_play.text, now) : s_still.last;
    if (s_still.any && c == s_still.last) {
        s_still.to = now;
        s_still.run++;
    } else {
        if (s_still.any) {
            still_close(&now);
        }
        s_still = (still_run_t){.last = c,
                                .from = now,
                                .to = now,
                                .run = 1u,
                                .called = UINT64_MAX,
                                .still = s_still.still,
                                .bad = s_still.bad,
                                .stretches = s_still.stretches,
                                .any = true};
    }
    const bool still = drawn && us_play_still(&s_pt_play, STILL_HORIZON_US);
    if (still) {
        s_still.still++;
        s_still.called = now;
        s_still_run_at = s_still_run == 0u ? now : s_still_run_at;
        s_still_run++;
    } else if (s_still_run > 0u) {
        still_run_end();
    }
}

static int still_cmp(const void *a, const void *b) {
    const uint32_t x = *(const uint32_t *)a;
    const uint32_t y = *(const uint32_t *)b;
    return x < y ? -1 : (x > y ? 1 : 0);
}

// The still frames' summary at the session's end (`stillcheck ...`), the last run printed.
static void still_report(void) {
    if (s_still.any) {
        still_close(NULL);
    }
    (void)printf("stillcheck %" PRIu32 " %" PRIu32 " %" PRIu32 "\n", s_still.still, s_still.bad, s_still.stretches);
    if (s_still_run > 0u) { // the run the session ended in
        still_run_end();
    }
    const uint32_t n = s_still_run_count < STILL_RUNS_MAX ? s_still_run_count : STILL_RUNS_MAX;
    qsort(s_still_runs, n, sizeof s_still_runs[0], still_cmp);
    const uint32_t p10 = n > 0u ? s_still_runs[n / 10u] : 0u;
    const uint32_t p50 = n > 0u ? s_still_runs[n / 2u] : 0u;
    const uint32_t p90 = n > 0u ? s_still_runs[n * 9u / 10u] : 0u;
    (void)printf("stillruns %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\n", s_still_run_count, p10, p50,
                 p90, n > 0u ? s_still_runs[n - 1u] : 0u);
}

// One frame of the product's loop with `in` (app_frame.c drawn_frame: phases 2-7; the player confirming as soon as
// the session waits for it while `s_pt_ask`, never in a frame after a held one): render's frame begun, the session's
// step, fx's update, the draw of its scene, the frame ended (the host's GE record forgotten), a grain of the mixer, the
// clock advanced unless the draw missed a picture or the session stalls. The first error.
static us_err_t drawn_frame(us_play_input_t in) {
    in.confirm = !s_pt_held && (in.confirm || (s_pt_ask && us_play_awaits_input(&s_pt_play)));
    us_play_input(&s_pt_play, &in);
    if (s_pt_frame % s_pt_pump_every == 0u) {
        pt_pump();
    }
    us_err_t err = us_render_frame_begin();
    if (err == US_OK) {
        err = us_play_step(&s_pt_play);
    }
    const uint64_t now = us_play_scene_time(&s_pt_play);
    us_fx_effects_update(&s_pt_play.scene, now);
    const us_err_t drew = us_render_draw(&s_pt_play.scene, &s_pt_play.text, now);
    err = err != US_OK ? err : drew;
    const bool drawn = err == US_OK && !us_render_stalled();
    if (drawn) {
        minified_report(now);
    }
    us_render_frame_end();
    still_frame(now, drawn);
    us_gpu_host_forget();
    us_test_sound_grain();
    const bool advanced = drawn && !us_play_stalled(&s_pt_play);
    us_play_advance(&s_pt_play, advanced ? 1u : 0u);
    s_pt_held = !advanced;
    s_pt_frame++;
    return err;
}

// The most blocks the pool held at once (us_cache_stats blocks_held: pinned or being read), printed when it grows
// (`pool <blocks held> <blocks>`): what the run needed at once, which pass 9's working set bounds (INV-MEM-3).
static uint32_t s_pool_peak;

static void pool_report(void) {
    const us_cache_stats_t st = us_cache_stats();
    if (st.blocks_held > s_pool_peak) {
        s_pool_peak = st.blocks_held;
        (void)printf("pool %" PRIu32 " %" PRIu32 "\n", st.blocks_held, st.blocks);
    }
}

// Each frame diag counted a clip miss or a residency stall in (`miss <unit> <word> <op>`, `counted <unit> <word> <op>`:
// the op running then; a stall the load phase does not count, ruling W4-R16 S4, is not one).
static void counter_report(void) {
    const uint32_t m = us_diag_counter(US_DIAG_CLIP_MISSES);
    const uint32_t n = us_diag_counter(US_DIAG_STALLS);
    const char *op = us_ops_name(s_pt_play.op.code);
    if (m != s_plan.misses) {
        (void)printf("miss %" PRIu32 " %" PRIu32 " %s\n", s_pt_play.vm.op_unit, s_pt_play.vm.op_pc, op);
    }
    if (n != s_plan.stalls) {
        (void)printf("counted %" PRIu32 " %" PRIu32 " %s\n", s_pt_play.vm.op_unit, s_pt_play.vm.op_pc, op);
    }
    s_plan.misses = m;
    s_plan.stalls = n;
    pool_report();
}

// A residency stall's first frame (`stall <unit> <word> <op> <what>`: the op that waits, and what it waits for: the
// VM's unit block, play's head or small slot, or another read play waits on), so a stall names its place.
static bool s_stalling; // the last frame was a residency stall

static void stall_report(void) {
    const us_play_t *p = &s_pt_play;
    const bool vm = us_vm_stalled(&p->vm);
    const bool own = p->op.event && p->op.stall != 0u;
    const bool now = vm || own;
    if (now && !s_stalling) {
        const char *what = vm                               ? "block"
                           : p->op.m == US_PLAY_STALL_HEAD  ? "head"
                           : p->op.m == US_PLAY_STALL_SMALL ? "small"
                                                            : "other";
        (void)printf("stall %" PRIu32 " %" PRIu32 " %s %s\n", p->vm.op_unit, p->vm.op_pc, us_ops_name(p->op.code),
                     what);
    }
    s_stalling = now;
}

// A page turn of a message over several pages (ruling LR-87) since the last frame, same MSG: `turn <page> <ms>`, the
// page shown and the engine clock's ms its typing counts from (where the turn happened, T-HOSTRUN's turns).
static void turn_report(void) {
    static int64_t op = -1;
    static uint32_t page;
    const us_play_t *p = &s_pt_play;
    const int64_t now = p->vm.in_op && p->vm.op.code == US_OP_MSG ? p->op.t0 : -1;
    if (now >= 0 && now == op && p->text.shown_page != page) {
        (void)printf("turn %" PRIu32 " %" PRIu32 "\n", p->text.shown_page, p->text.typing.base_ms);
    }
    op = now;
    page = p->text.shown_page;
}

// ---- the state T-SKIP-EQ compares --------------------------------------------------------------------------------

// The variables a clock read reached, by var word (a CLOCK's destination, and a SET's or a CALC's from one of them),
// at most PT_CLOCKED_MAX at once: the state T-SKIP-EQ compares leaves them out, as its relation excludes clocks
// (script.md section 10): skip mode's clock is not auto mode's.
enum { PT_CLOCKED_MAX = 64 };
static struct {
    uint32_t word[PT_CLOCKED_MAX];
    uint32_t n;
} s_clocked;

static bool pt_clocked(uint32_t word) {
    for (uint32_t i = 0; i < s_clocked.n; i++) {
        if (s_clocked.word[i] == word) {
            return true;
        }
    }
    return false;
}

static void pt_clock_mark(uint32_t word, bool reached) {
    uint32_t i = 0;
    while (i < s_clocked.n && s_clocked.word[i] != word) {
        i++;
    }
    if (reached && i == s_clocked.n && s_clocked.n < PT_CLOCKED_MAX) {
        s_clocked.word[s_clocked.n++] = word;
    } else if (!reached && i < s_clocked.n) {
        s_clocked.word[i] = s_clocked.word[--s_clocked.n];
    }
}

// The op `op` has ended: the variable it wrote, from a clock read or not.
static void pt_clock_reached(const us_op_t *op) {
    if (op->code == US_OP_CLOCK) {
        pt_clock_mark(op->u.clock.dst, true);
    } else if (op->code == US_OP_SET) {
        pt_clock_mark(op->u.set.dst, pt_clocked(op->u.set.src));
    } else if (op->code == US_OP_CALC) {
        pt_clock_mark(op->u.calc.dst, pt_clocked(op->u.calc.a) || pt_clocked(op->u.calc.b));
    } else if (op->code == US_OP_RAND) {
        pt_clock_mark(op->u.rand.dst, false);
    }
}

// Prints the state at a CHOICE or at the end (`state <when> ...`: T-SKIP-EQ, INV-SCR-2): the local work words but
// those a clock read reached, the local flags, each committed object's sort key, the music channels.
static void print_state(const char *when) {
    const us_play_t *p = &s_pt_play;
    (void)printf("state %s", when);
    for (uint32_t i = 0; i < US_LIMIT_LWORK; i++) {
        if (p->vm.lwork[i] != 0 && !pt_clocked((uint32_t)US_VAL_KIND_LWORK << 28u | i)) {
            (void)printf(" w%" PRIu32 "=%" PRId32, i, p->vm.lwork[i]);
        }
    }
    for (uint32_t i = 0; i < US_LIMIT_LFLAG / 32u; i++) {
        if (p->vm.lflag[i] != 0u) {
            (void)printf(" f%" PRIu32 "=%08" PRIx32, i, p->vm.lflag[i]);
        }
    }
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        if ((p->led->committed & (1ull << i)) != 0u) {
            (void)printf(" o%" PRIu32 "=%" PRIu32, i, p->led->keys[i]);
        }
    }
    for (uint32_t c = 0; c < US_LIMIT_MUSIC_CHANNELS; c++) {
        if (p->led->music[c] != 0u) {
            (void)printf(" m%" PRIu32 "=%" PRIx32, c, p->led->music[c]);
        }
    }
    (void)printf("\n");
}

#endif // US_TEST_HOSTPLAN_H
