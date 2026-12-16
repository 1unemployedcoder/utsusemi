// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module vram: its allocations against the generated map (INV-MEM-2), their lifetimes over
// frames the host GE recorder checks (INV-GPU-8: only SNAP's content is read by a later frame), with seeded
// stale reads, and the Check 3 branches of spec/modules.toml runtime.vram.params.

#include <stdint.h>
#include <string.h>

#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_death.h"
#include "vram/vram.h"

static US_ALIGNED(64) uint8_t s_mem[US_BUDGET_GPU_BYTES];

typedef struct span_t {
    uint32_t begin;
    uint32_t end;
} span_t;

static span_t span_of(us_vram_alloc_t a) {
    return (span_t){.begin = a.offset, .end = a.offset + a.bytes};
}

static bool disjoint(span_t a, span_t b) {
    return a.end <= b.begin || b.end <= a.begin;
}

static bool inside(span_t a, span_t outer) {
    return outer.begin <= a.begin && a.end <= outer.end;
}

// INV-MEM-2: every allocation lies inside the eDRAM, off the frame buffers, inside its region of spec/vram.toml,
// disjoint from every other; each is where the generated header puts it.
static void test_map(void) {
    const span_t fb0 = {US_VRAM_FB0_OFFSET, US_VRAM_FB0_OFFSET + US_VRAM_FB0_BYTES};
    const span_t fb1 = {US_VRAM_FB1_OFFSET, US_VRAM_FB1_OFFSET + US_VRAM_FB1_BYTES};
    const span_t r1 = {US_VRAM_R1_OFFSET, US_VRAM_R1_OFFSET + US_VRAM_R1_BYTES};
    const span_t r2 = {US_VRAM_R2_OFFSET, US_VRAM_R2_OFFSET + US_VRAM_R2_BYTES};
    const span_t r3 = {US_VRAM_R3_OFFSET, US_VRAM_R3_OFFSET + US_VRAM_R3_BYTES};
    const span_t region[US_VRAM_IDS] = {
        [US_VRAM_SNAP] = r1,    [US_VRAM_BLUR_BAND_A] = r2, [US_VRAM_BLUR_BAND_B] = r2,
        [US_VRAM_MAGNIFY] = r3, [US_VRAM_FILTER_BAND] = r3,
    };
    for (uint32_t i = 0; i < US_VRAM_IDS; i++) {
        const us_vram_alloc_t a = us_vram_alloc((us_vram_id_t)i);
        const span_t s = span_of(a);
        US_TEST_CHECK(a.offset % 16u == 0u && a.bytes > 0u && s.end <= US_VRAM_TOTAL_BYTES);
        US_TEST_CHECK(disjoint(s, fb0) && disjoint(s, fb1) && inside(s, region[i]));
        for (uint32_t k = i + 1u; k < US_VRAM_IDS; k++) {
            US_TEST_CHECK(disjoint(s, span_of(us_vram_alloc((us_vram_id_t)k))));
        }
    }
    US_TEST_CHECK(us_vram_alloc(US_VRAM_SNAP).offset == US_VRAM_SNAP_OFFSET);
    US_TEST_CHECK(us_vram_alloc(US_VRAM_SNAP).bytes == US_VRAM_SNAP_BYTES);
    US_TEST_CHECK(us_vram_alloc(US_VRAM_BLUR_BAND_B).offset == US_VRAM_BLUR_BAND_B_OFFSET);
    US_TEST_CHECK(us_vram_alloc(US_VRAM_MAGNIFY).bytes == US_VRAM_MAGNIFY_BYTES);
    US_TEST_CHECK(us_vram_alloc(US_VRAM_FILTER_BAND).offset == US_VRAM_FILTER_BAND_OFFSET);
}

static void alloc_out_of_range(void) {
    (void)us_vram_alloc(US_VRAM_IDS);
}

// ---- lifetimes (INV-GPU-8) -------------------------------------------------------------------------

static us_gpu_surface_t surface_of(us_vram_id_t id, uint32_t w, uint32_t h) {
    return (us_gpu_surface_t){.offset = us_vram_alloc(id).offset, .stride_px = US_VRAM_STRIDE_PX, .w = w, .h = h};
}

static us_gpu_tex_t tex_of(us_vram_id_t id) {
    return (us_gpu_tex_t){
        .offset = us_vram_alloc(id).offset, .stride_px = US_VRAM_STRIDE_PX, .log2_w = 9u, .log2_h = 9u};
}

static void keep_across_frames(void) {
    for (uint32_t i = 0; i < US_VRAM_IDS; i++) {
        const us_vram_alloc_t a = us_vram_alloc((us_vram_id_t)i);
        if (a.across_frames) {
            us_gpu_host_keep(a.offset, a.bytes);
        }
    }
}

// A commit frame as render.md section 3.3 orders it: the scene drawn, the scene band copied to SNAP (pass 5), and
// a blur band written and read back within the frame (pass 8).
static void commit_frame(void) {
    const us_gpu_rect_t screen = {.x0 = 0, .y0 = 0, .x1 = 480, .y1 = 272};
    const us_gpu_rect_t band_rows = {.x0 = 0, .y0 = 0, .x1 = 480, .y1 = 68};
    us_gpu_frame_begin();
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t snap = surface_of(US_VRAM_SNAP, 480u, 272u);
    const us_gpu_surface_t band = surface_of(US_VRAM_BLUR_BAND_A, 480u, 68u);
    us_gpu_clear(0xFF203040u);
    us_gpu_copy(&back, &screen, &snap, 0u, 0u);
    us_gpu_copy(&back, &band_rows, &band, 0u, 0u);
    const us_gpu_tex_t band_tex = tex_of(US_VRAM_BLUR_BAND_A);
    us_gpu_tex_bind(&band_tex, US_GPU_ORIGIN_VRAM_COPY);
    us_gpu_sprite(&band_rows, &band_rows);
    us_gpu_frame_end();
}

// A frame of the transition: SNAP composited (pass 6), read from the commit frame.
static void transition_frame(void) {
    const us_gpu_rect_t screen = {.x0 = 0, .y0 = 0, .x1 = 480, .y1 = 272};
    us_gpu_frame_begin();
    us_gpu_clear(0xFF000000u);
    const us_gpu_tex_t snap_tex = tex_of(US_VRAM_SNAP);
    us_gpu_tex_bind(&snap_tex, US_GPU_ORIGIN_VRAM_COPY);
    us_gpu_sprite(&screen, &screen);
    us_gpu_frame_end();
}

// Seeded: a blur band read in a frame that has not written it (it would hold an earlier frame's band).
static void stale_band_frame(void) {
    const us_gpu_rect_t band_rows = {.x0 = 0, .y0 = 0, .x1 = 480, .y1 = 68};
    us_gpu_frame_begin();
    us_gpu_clear(0xFF000000u);
    const us_gpu_tex_t band_tex = tex_of(US_VRAM_BLUR_BAND_A);
    us_gpu_tex_bind(&band_tex, US_GPU_ORIGIN_VRAM_TARGET);
    us_gpu_sprite(&band_rows, &band_rows);
    us_gpu_frame_end();
}

// Seeded: the back buffer copied before the frame drew it (it holds the frame two lists ago).
static void stale_back_frame(void) {
    const us_gpu_rect_t screen = {.x0 = 0, .y0 = 0, .x1 = 480, .y1 = 272};
    us_gpu_frame_begin();
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t snap = surface_of(US_VRAM_SNAP, 480u, 272u);
    us_gpu_copy(&back, &screen, &snap, 0u, 0u);
    us_gpu_frame_end();
}

// INV-GPU-8: only SNAP is kept across frames; frames that follow the map's lifetimes read nothing stale, and a
// read of any other allocation (or of the back buffer) that the frame did not write first is caught.
static void test_lifetimes(void) {
    for (uint32_t i = 0; i < US_VRAM_IDS; i++) {
        US_TEST_CHECK(us_vram_alloc((us_vram_id_t)i).across_frames == (i == US_VRAM_SNAP));
    }
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_t arena;
    us_mem_arena_init(&arena, s_mem, sizeof s_mem);
    US_TEST_CHECK(us_gpu_init(&arena) == US_OK);
    keep_across_frames();
    commit_frame();
    transition_frame();
    transition_frame();
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u);
    stale_band_frame();
    US_TEST_CHECK(us_gpu_host_stale_reads() == 1u);
    stale_back_frame();
    US_TEST_CHECK(us_gpu_host_stale_reads() == 2u);
    // SNAP read a frame after its copy is fine only because the map keeps it: without that, it is caught too
    us_gpu_host_reset();
    transition_frame();
    US_TEST_CHECK(us_gpu_host_stale_reads() == 1u);
    US_TEST_CHECK(us_gpu_host_list_overwrites() == 0u);
}

// The Check 3 branches follow spec/modules.toml runtime.vram.params.
static void test_branches(void) {
    US_TEST_CHECK(us_vram_filter_branch() ==
                  (US_BUDGET_VRAM_FILTER_BANDED != 0u ? US_VRAM_FILTER_BANDED : US_VRAM_FILTER_IN_PLACE));
    US_TEST_CHECK(us_vram_snap_survives_suspend() == (US_BUDGET_VRAM_SNAP_SURVIVES_SUSPEND != 0u));
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_vram: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout); // the trap that follows ends the process without flushing it
}

int main(void) {
    us_panic_set_hook(report_panic);
    test_map();
    const us_test_death_t d = us_test_death(alloc_out_of_range, true, false);
    US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, "vram.c") == 0);
    test_lifetimes();
    test_branches();
    return us_test_result("test_vram");
}
