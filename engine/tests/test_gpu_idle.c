// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of gpu's idle word (gpu.h us_gpu_set_idle; lane CPUFRAME: the frame-counter build's debug channel writes
// to the link only while the GE is idle, its USB transfers having slowed the GE's draws they overlapped on the PSP)
// over the host recorder: in every frame end and hold, once the fence has returned and the overlay has drawn, before
// the frame buffer is shown, the vblank waited for and the next list handed over; with its context and the scanline;
// none when unset.

#include <stdint.h>
#include <stdio.h>

#include "base/us_assert.h"
#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "sys/host/sys_host.h"
#include "us_test.h"

static US_ALIGNED(64) uint8_t s_mem[US_BUDGET_GPU_BYTES];

// The word's calls: how many, the last one's context and line, and the event count at it; the overlay's event count.
static uint32_t s_calls;
static void *s_ctx;
static uint32_t s_line;
static uint32_t s_at;
static uint32_t s_overlay_at;
static int s_token;

static void idle(void *ctx, uint32_t line) {
    s_calls++;
    s_ctx = ctx;
    s_line = line;
    (void)us_gpu_host_events(&s_at);
}

static void overlay(uint32_t fb) {
    (void)fb;
    (void)us_gpu_host_events(&s_overlay_at);
}

// The last event of `kind` before event `before`, or UINT32_MAX.
static uint32_t last_before(us_gpu_host_kind_t kind, uint32_t before) {
    uint32_t n = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&n);
    for (uint32_t i = before < n ? before : n; i-- > 0;) {
        if (e[i].kind == kind) {
            return i;
        }
    }
    return UINT32_MAX;
}

// The first event of `kind` at or after event `from`, or UINT32_MAX.
static uint32_t first_from(us_gpu_host_kind_t kind, uint32_t from) {
    uint32_t n = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&n);
    for (uint32_t i = from; i < n; i++) {
        if (e[i].kind == kind) {
            return i;
        }
    }
    return UINT32_MAX;
}

// Whether the word's last call came with the GE idle: in a frame end or hold (after its list was finished), after the
// fence that followed the last hand-over and after the overlay, before that end's frame buffer was shown and its vblank
// waited for (the next hand-over comes after that vblank).
static bool idle_between(void) {
    const uint32_t finish = last_before(US_GPU_HOST_LIST_FINISH, s_at);
    const uint32_t kick = last_before(US_GPU_HOST_KICK, s_at);
    const uint32_t fence = last_before(US_GPU_HOST_WAIT_IDLE, s_at);
    const uint32_t vblank = last_before(US_GPU_HOST_VBLANK, s_at);
    const uint32_t display = last_before(US_GPU_HOST_DISPLAY, s_at);
    const bool not_yet = (vblank == UINT32_MAX || vblank < finish) && (display == UINT32_MAX || display < finish);
    return s_ctx == &s_token && s_line == 0u && finish != UINT32_MAX && fence != UINT32_MAX &&
           (kick == UINT32_MAX || kick < fence) && not_yet && s_overlay_at <= s_at &&
           first_from(US_GPU_HOST_VBLANK, s_at) != UINT32_MAX;
}

static void test_idle(void) {
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_mem, sizeof s_mem);
    US_TEST_CHECK(us_gpu_init(&a) == US_OK);
    us_gpu_frame_begin();
    us_gpu_frame_end();
    US_TEST_CHECK(s_calls == 0u); // unset: none
    us_gpu_set_overlay(overlay);
    us_gpu_set_idle(idle, &s_token);
    us_gpu_frame_begin();
    us_gpu_frame_end(); // list 1 completes, list 2 handed over after the vblank
    US_TEST_CHECK(s_calls == 1u && idle_between());
    us_gpu_frame_begin();
    us_gpu_frame_hold(); // a hold: list 2 completes, nothing handed over
    US_TEST_CHECK(s_calls == 2u && idle_between());
    us_gpu_frame_begin();
    us_gpu_frame_end();
    US_TEST_CHECK(s_calls == 3u && idle_between());
    us_gpu_set_idle(NULL, NULL);
    us_gpu_frame_begin();
    us_gpu_frame_end();
    US_TEST_CHECK(s_calls == 3u);
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_gpu_idle: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    test_idle();
    return us_test_result("test_gpu_idle");
}
