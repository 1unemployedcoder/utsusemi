// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of fx's warp, the diffusion's option B (render.md section 8.1; fx.h us_fx_warp), over the host GE
// recorder against the model of us_test_warp.h: at the camera's rest and at the `fit` camera's scale with the canvas's
// origin above and left of the screen, every cell of the screen drawn once from the copy of its band, displaced as the
// model says, no copy of rows already drawn over, no VRAM read the list did not write (INV-GPU-8) and none of the
// target (INV-GPU-7), the base draw state left behind; nothing at no level or no strength; the list's bytes a batch's
// per band. The pixels are the render smoke's (tests/psp/render, geo.warp).

#include <stdint.h>

#include "base/us_assert.h"
#include "base/us_compiler.h"
#include "fx/fx.h"
#include "gpu/gpu.h"
#include "gpu/gpu_port.h"
#include "mem/mem.h"
#include "sys/host/sys_host.h"
#include "us_test_warp.h"

enum { CELL = US_BUDGET_RENDER_WARP_CELL_PX };

static US_ALIGNED(64) uint8_t s_mem[US_BUDGET_GPU_BYTES];

static uint32_t count(void) {
    uint32_t n = 0;
    (void)us_gpu_host_events(&n);
    return n;
}

// One frame of the warp `w` over a cleared back buffer: its events [*from, *to), the list bytes it added.
static uint32_t warp_frame(const us_fx_warp_t *w, uint32_t *from, uint32_t *to) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    us_gpu_clear(0xFF000000u);
    *from = count();
    const uint32_t b0 = us_gpu_host_list_bytes();
    us_fx_warp(w);
    const uint32_t bytes = us_gpu_host_list_bytes() - b0;
    *to = count();
    us_gpu_frame_end();
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u && us_gpu_host_self_reads() == 0u);
    return bytes;
}

// The cells of the screen for a grid from (ox, oy): the cell columns and rows that meet it.
static uint32_t screen_cells(int32_t ox, int32_t oy) {
    const int32_t cols =
        us_test_warp_floor((int32_t)US_VRAM_SCREEN_W - 1 - ox, CELL) - us_test_warp_floor(-ox, CELL) + 1;
    const int32_t rows =
        us_test_warp_floor((int32_t)US_VRAM_SCREEN_H - 1 - oy, CELL) - us_test_warp_floor(-oy, CELL) + 1;
    return (uint32_t)(cols * rows);
}

static void test_warp(void) {
    // the camera at rest; then fit (272 / 360) with the canvas's origin 3 pixels left and 22 above the screen
    const us_fx_warp_t ws[3] = {
        {.strength = 256, .level = 256, .scale = 65536, .cell_px = CELL},
        {.strength = 200, .level = 131, .scale = 49516, .cell_px = CELL, .ox = -3, .oy = -22},
        {.strength = 7, .level = 256, .scale = 65536, .cell_px = CELL, .ox = 5, .oy = 4},
    };
    for (uint32_t k = 0; k < 3u; k++) {
        uint32_t from = 0;
        uint32_t to = 0;
        const uint32_t bytes = warp_frame(&ws[k], &from, &to);
        uint32_t n = 0;
        const us_gpu_host_event_t *e = us_gpu_host_events(&n);
        const us_test_warp_t m = {
            .strength = ws[k].strength, .level = ws[k].level, .scale = ws[k].scale, .ox = ws[k].ox, .oy = ws[k].oy};
        const uint32_t cells = us_test_warp_cells(e, from, to, &m);
        US_TEST_CHECK(cells == screen_cells(ws[k].ox, ws[k].oy));
        // the base state behind it: no blend, unmodulated (the warp sets neither), the back buffer the target
        uint32_t draws = 0;
        uint32_t binds = 0;
        for (uint32_t i = from; i < to; i++) {
            US_TEST_CHECK(e[i].kind != US_GPU_HOST_BLEND && e[i].kind != US_GPU_HOST_MODULATE &&
                          e[i].kind != US_GPU_HOST_TARGET);
            draws += e[i].kind == US_GPU_HOST_SPRITE && e[i].a == 0u ? 1u : 0u;
            binds += e[i].kind == US_GPU_HOST_TEX ? 1u : 0u;
        }
        // a batch per band: its jump and cells' vertices, its draw, its texture bound after a sync, its copy
        US_TEST_CHECK(draws == binds && draws >= 5u);
        const uint32_t per_band = US_BUDGET_GPU_PORT_BYTES_JUMP + US_BUDGET_GPU_PORT_BYTES_DRAW +
                                  US_BUDGET_GPU_PORT_BYTES_TEX + US_BUDGET_GPU_PORT_BYTES_TEX_SYNC +
                                  US_BUDGET_GPU_PORT_BYTES_TEX_FLUSH + US_BUDGET_GPU_PORT_BYTES_COPY;
        US_TEST_CHECK(bytes ==
                      cells * US_BUDGET_GPU_PORT_BYTES_SPRITE + draws * per_band + US_BUDGET_GPU_PORT_BYTES_SET);
        (void)printf("test_fx_warp: warp %u: %u cells in %u bands, %u list bytes\n", (unsigned)k, (unsigned)cells,
                     (unsigned)draws, (unsigned)bytes);
    }
    // nothing at level 0 or strength 0
    const us_fx_warp_t none[2] = {{.strength = 256, .level = 0, .scale = 65536, .cell_px = CELL},
                                  {.strength = 0, .level = 256, .scale = 65536, .cell_px = CELL}};
    for (uint32_t k = 0; k < 2u; k++) {
        uint32_t from = 0;
        uint32_t to = 0;
        US_TEST_CHECK(warp_frame(&none[k], &from, &to) == 0u && to == from);
    }
}

static void report_panic(const us_panic_t *p) {
    (void)printf("test_fx_warp: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_t arena;
    us_mem_arena_init(&arena, s_mem, sizeof s_mem);
    US_TEST_CHECK(us_gpu_init(&arena) == US_OK);
    test_warp();
    return us_test_result("test_fx_warp");
}
