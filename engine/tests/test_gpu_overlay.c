// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of gpu's overlay slot (ruling LR-32; gpu.h us_gpu_set_overlay) over the host recorder: what draws over a
// frame (the system dialog's update, system.md section 2) runs after the fence and before the swap, with the frame
// buffer about to be shown, once per list's frame: not before the first list, once after a hold, not again when the
// held frame is shown once more; none when unset.

#include <stdint.h>

#include "base/us_assert.h"
#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "sys/host/sys_host.h"
#include "us_test.h"

static US_ALIGNED(64) uint8_t s_mem[US_BUDGET_GPU_BYTES];

// The overlay's calls: how many, the last one's frame buffer and the event count at it.
static uint32_t s_calls;
static uint32_t s_fb;
static uint32_t s_at;

static void overlay(uint32_t fb) {
    s_calls++;
    s_fb = fb;
    (void)us_gpu_host_events(&s_at);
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

// Whether the overlay's last call drew over `fb` after the GE completed every list (the fence) and before that frame
// buffer was shown and the next list handed over.
static bool between(uint32_t fb) {
    uint32_t n = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&n);
    const uint32_t shown = first_from(US_GPU_HOST_DISPLAY, s_at);
    const uint32_t fence = last_before(US_GPU_HOST_WAIT_IDLE, s_at);
    const uint32_t kick = first_from(US_GPU_HOST_KICK, s_at);
    return s_fb == fb && fence != UINT32_MAX && last_before(US_GPU_HOST_LIST_FINISH, s_at) < s_at &&
           shown != UINT32_MAX && e[shown].a == fb && (kick == UINT32_MAX || shown < kick) &&
           last_before(US_GPU_HOST_KICK, s_at) < fence;
}

static void test_overlay(void) {
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_mem, sizeof s_mem);
    US_TEST_CHECK(us_gpu_init(&a) == US_OK);
    us_gpu_set_overlay(overlay);
    us_gpu_frame_begin(); // list 1 draws FB0
    us_gpu_frame_end();
    US_TEST_CHECK(s_calls == 0u); // nothing completed before the first list
    us_gpu_frame_begin();         // list 2 draws FB1
    us_gpu_frame_end();           // list 1 completes: its FB0 drawn over, then shown
    US_TEST_CHECK(s_calls == 1u && between(US_VRAM_FB0_OFFSET));
    us_gpu_frame_begin(); // list 3, stalled: held
    us_gpu_frame_hold();  // list 2 completes: its FB1 drawn over, then shown
    US_TEST_CHECK(s_calls == 2u && between(US_VRAM_FB1_OFFSET));
    us_gpu_frame_begin(); // list 3 again
    us_gpu_frame_end();   // FB1 shown once more, not drawn over twice
    US_TEST_CHECK(s_calls == 2u);
    us_gpu_frame_begin();
    us_gpu_frame_end(); // list 3 completes: its FB0
    US_TEST_CHECK(s_calls == 3u && between(US_VRAM_FB0_OFFSET));
    us_gpu_set_overlay(NULL);
    us_gpu_frame_begin();
    us_gpu_frame_end();
    US_TEST_CHECK(s_calls == 3u);
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_gpu_overlay: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    test_overlay();
    return us_test_result("test_gpu_overlay");
}
