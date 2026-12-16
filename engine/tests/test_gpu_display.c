// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of gpu's display fence (render.md section 11; gpu.h us_gpu_facts, us_gpu_record) over the host port's
// model of the display: the frame buffer each list draws is never the one scanned out when it is handed over, held
// frames included, and the facts give what the display reported; the seed, a display that latches a vblank late (the
// hazard the frame recorder looks for on the PSP), is caught at every hand-over.

#include <stdint.h>

#include "base/us_assert.h"
#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "sys/host/sys_host.h"
#include "us_test.h"

static US_ALIGNED(64) uint8_t s_mem[US_BUDGET_GPU_BYTES];

static void frame(void) {
    us_gpu_frame_begin();
    us_gpu_frame_end();
}

// render.md section 11's display fence over the host's display model: each list is handed to the GE only once the
// display scans out the other frame buffer, held frames included, and while recording the facts give what the display
// reported. The seed, a display that latches a vblank late (the hazard the frame recorder looks for on the PSP), is
// caught by the model at every hand-over and reported by the facts: the display scans out the frame buffer being drawn.
static void test_display_fence(void) {
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_mem, sizeof s_mem);
    US_TEST_CHECK(us_gpu_init(&a) == US_OK);
    US_TEST_CHECK(us_gpu_record(true) == 0u); // the host's clock stands still: the calls take no time
    for (uint32_t i = 0; i < 3u; i++) {
        us_gpu_frame_begin();
        const uint32_t n = us_gpu_list_number();
        const uint32_t back = us_gpu_back_buffer().offset;
        us_gpu_frame_end();
        const us_gpu_facts_t f = us_gpu_facts();
        US_TEST_CHECK(f.list == n && f.drawn == back && f.shown == us_gpu_display_offset());
        US_TEST_CHECK(f.seen == f.shown && f.seen_next == f.shown && f.seen != f.drawn);
        US_TEST_CHECK(f.done_vcount + 1u == us_gpu_vblank_count());
    }
    us_gpu_frame_begin();
    const uint32_t held = us_gpu_back_buffer().offset;
    us_gpu_frame_hold();
    us_gpu_facts_t f = us_gpu_facts();
    US_TEST_CHECK(f.list == 0u && f.drawn == held && f.seen == f.shown && f.seen != held);
    frame();
    US_TEST_CHECK(us_gpu_host_scan_hazards() == 0u);
    us_gpu_host_latch_late(true);
    frame();
    f = us_gpu_facts();
    US_TEST_CHECK(us_gpu_host_scan_hazards() == 1u && f.seen == f.drawn && f.seen != f.shown && f.seen_next == f.shown);
    frame();
    US_TEST_CHECK(us_gpu_host_scan_hazards() == 2u && us_gpu_facts().seen == us_gpu_facts().drawn);
    us_gpu_host_latch_late(false);
    frame();
    US_TEST_CHECK(us_gpu_host_scan_hazards() == 2u && us_gpu_facts().seen == us_gpu_facts().shown);
    // recording off: no report, no scanline
    US_TEST_CHECK(us_gpu_record(false) == 0u);
    frame();
    f = us_gpu_facts();
    US_TEST_CHECK(f.seen == US_GPU_SEEN_NONE && f.seen_next == US_GPU_SEEN_NONE && f.done_vcount == 0u && f.list != 0u);
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_gpu_display: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    test_display_fence();
    return us_test_result("test_gpu_display");
}
