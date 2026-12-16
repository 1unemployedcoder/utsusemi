// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module gpu (its shared logic, gpu.c, over the host recorder gpu/host/gpu_host.h): the init
// and its failures, the base state of every list with dither off (INV-GPU-3), the frame pipeline's order,
// fence, swap and vblanks, a held frame, the list write-back and texture binding by origin (INV-GPU-4), the texture
// state, targets and copies, the debug text screen, and misuse in child processes. What only a GE shows (pixels, stale
// texels, dither's effect) is the PPSSPP smoke's (tests/psp/gpu) and T-HW-REG's.

#include <stdint.h>
#include <string.h>

#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "gpu/gpu_port.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_death.h"

#define LIST_BYTES US_BUDGET_GPU_DISPLAY_LIST_BYTES

static US_ALIGNED(64) uint8_t s_mem[US_BUDGET_GPU_BYTES];
static US_ALIGNED(64) uint8_t s_texels[4096];
static us_mem_arena_t s_arena;

// ---- helpers ---------------------------------------------------------------------------------------

// Event i, or an event of no kind past the last one (a missing event fails its check, never the program).
static const us_gpu_host_event_t *ev(uint32_t i) {
    static const us_gpu_host_event_t none = {.kind = US_GPU_HOST_NONE};
    uint32_t n = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&n);
    return i < n ? &e[i] : &none;
}

static uint32_t ev_count(void) {
    uint32_t n = 0;
    (void)us_gpu_host_events(&n);
    return n;
}

// The index of the first event of `kind` at or after `from`, or UINT32_MAX.
static uint32_t find(us_gpu_host_kind_t kind, uint32_t from) {
    for (uint32_t i = from; i < ev_count(); i++) {
        if (ev(i)->kind == kind) {
            return i;
        }
    }
    return UINT32_MAX;
}

// The events of `kind` in [from, to).
static uint32_t count(us_gpu_host_kind_t kind, uint32_t from, uint32_t to) {
    uint32_t n = 0;
    for (uint32_t i = from; i < to && i < ev_count(); i++) {
        n += ev(i)->kind == kind ? 1u : 0u;
    }
    return n;
}

// Whether the event at `i` is SET(cap, on).
static bool is_set(uint32_t i, us_gpu_port_cap_t cap, bool on) {
    const us_gpu_host_event_t *e = ev(i);
    return e->kind == US_GPU_HOST_SET && e->a == (uint32_t)cap && e->b == (on ? 1u : 0u);
}

static bool died_in_gpu(us_test_death_t d) {
    return d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, "gpu.c") == 0 && d.trapped;
}

static void start(void) {
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_init(&s_arena, s_mem, sizeof s_mem);
}

static void frame(void) {
    us_gpu_frame_begin();
    us_gpu_frame_end();
}

// ---- init ------------------------------------------------------------------------------------------

static void init_short_edram(void) {
    start();
    us_gpu_host_set_edram(US_VRAM_TOTAL_BYTES - 1u);
    (void)us_gpu_init(&s_arena);
}

static void init_refused(void) {
    start();
    us_gpu_host_fail(US_GPU_HOST_CALL_INIT, -0x1234);
    (void)us_gpu_init(&s_arena);
}

static void test_init_failures(void) {
    // an arena short of the two lists: nothing is taken and nothing reaches the GE
    us_gpu_host_reset();
    us_mem_arena_t small;
    us_mem_arena_init(&small, s_mem, US_BUDGET_GPU_BYTES - US_DMA_ALIGN);
    US_TEST_CHECK(us_gpu_init(&small) == US_E_MEM_BUDGET && ev_count() == 0u);
    US_TEST_CHECK(us_mem_arena_left(&small) == US_BUDGET_GPU_BYTES - US_DMA_ALIGN);
    // ADR-0084: an eDRAM smaller than the map, and a GE that refuses to start, stop the program in gpu.c
    US_TEST_CHECK(died_in_gpu(us_test_death(init_short_edram, true, false)));
    US_TEST_CHECK(died_in_gpu(us_test_death(init_refused, true, false)));
}

static void test_init(void) {
    start();
    US_TEST_CHECK(us_gpu_init(&s_arena) == US_OK);
    US_TEST_CHECK(us_mem_arena_left(&s_arena) == 0u);
    const us_gpu_host_event_t *e = ev(0);
    US_TEST_CHECK(e->kind == US_GPU_HOST_INIT && e->a == US_VRAM_FB0_OFFSET && e->b == US_VRAM_FB1_OFFSET);
    // both frame buffers cleared to black before the display shows one
    const uint32_t t0 = find(US_GPU_HOST_TARGET, 0);
    const uint32_t t1 = find(US_GPU_HOST_TARGET, t0 + 1u);
    US_TEST_CHECK(t0 != UINT32_MAX && ev(t0)->surface.offset == US_VRAM_FB0_OFFSET);
    US_TEST_CHECK(t1 != UINT32_MAX && ev(t1)->surface.offset == US_VRAM_FB1_OFFSET);
    US_TEST_CHECK(ev(t0 + 1u)->kind == US_GPU_HOST_CLEAR && ev(t0 + 1u)->a == 0xFF000000u);
    US_TEST_CHECK(ev(t1 + 1u)->kind == US_GPU_HOST_CLEAR && ev(t1 + 1u)->a == 0xFF000000u);
    US_TEST_CHECK(ev(t1 + 2u)->kind == US_GPU_HOST_INIT_END && ev_count() == t1 + 3u);
    US_TEST_CHECK(us_gpu_display_offset() == US_VRAM_FB1_OFFSET);
    // INV-GPU-3: the init list starts from the base state too, dither off
    bool dither_off = false;
    for (uint32_t i = 0; i < ev_count(); i++) {
        dither_off = dither_off || is_set(i, US_GPU_PORT_CAP_DITHER, false);
    }
    US_TEST_CHECK(dither_off && find(US_GPU_HOST_SET, 0) < t0);
    // INV-GPU-4: the lists' cached lines are written back and dropped before sceGu writes them uncached
    const us_sys_host_dma_t dma = us_sys_host_dma();
    US_TEST_CHECK(dma.writebacks == 1u && dma.invalidates == 1u);
    US_TEST_CHECK(dma.last_ptr == s_mem && dma.last_bytes == 2u * LIST_BYTES && dma.last_writeback == 0u);
}

// ---- the base state (INV-GPU-3) --------------------------------------------------------------------

// INV-GPU-3: the init list and every display list turn dither off before they draw, and nothing ever turns
// it on; the other states every pass turns on itself start off too, the scissor on.
static void test_dither_off(void) {
    us_gpu_host_reset();
    for (int i = 0; i < 3; i++) {
        frame();
    }
    uint32_t lists = 0;
    for (uint32_t i = 0; i < ev_count(); i++) {
        US_TEST_CHECK(!is_set(i, US_GPU_PORT_CAP_DITHER, true));
        if (ev(i)->kind != US_GPU_HOST_LIST_START) {
            continue;
        }
        lists++;
        const uint32_t finish = find(US_GPU_HOST_LIST_FINISH, i);
        bool dither = false;
        bool texture = false;
        bool blend = false;
        bool scissor = false;
        for (uint32_t k = i + 1u; k < finish; k++) {
            dither = dither || is_set(k, US_GPU_PORT_CAP_DITHER, false);
            texture = texture || is_set(k, US_GPU_PORT_CAP_TEXTURE, false);
            blend = blend || is_set(k, US_GPU_PORT_CAP_BLEND, false);
            scissor = scissor || is_set(k, US_GPU_PORT_CAP_SCISSOR_TEST, true);
        }
        US_TEST_CHECK(dither && texture && blend && scissor);
    }
    US_TEST_CHECK(lists == 3u);
}

// ---- the frame pipeline (ADR-0041, architecture.md section 6) --------------------------------------

static void test_next_frame(uint32_t n, uint32_t back_n);

static void test_first_frames(void) {
    us_gpu_host_reset();
    us_sys_host_reset();
    const uint32_t first = us_gpu_vblank_count();
    us_gpu_frame_begin();
    const uint32_t n = us_gpu_list_number();
    // list n draws, from the list buffer list n - 2 used, the frame buffer list n - 2 drew: on screen while list
    // n is built, taken off by the swap before list n is handed over
    const us_gpu_surface_t back = us_gpu_back_buffer();
    US_TEST_CHECK(back.offset == us_gpu_display_offset() && back.stride_px == US_VRAM_STRIDE_PX);
    US_TEST_CHECK(back.w == US_VRAM_SCREEN_W && back.h == US_VRAM_SCREEN_H);
    US_TEST_CHECK(ev(0)->kind == US_GPU_HOST_LIST_START && ev(0)->b == back.offset);
    US_TEST_CHECK(ev(0)->ptr == s_mem + (size_t)(n % 2u) * LIST_BYTES && ev(0)->a == LIST_BYTES);
    us_gpu_frame_end();
    // phase 7 in order: finish, write back, wait for list n - 1, show its frame buffer, vblank, hand over
    const uint32_t fin = find(US_GPU_HOST_LIST_FINISH, 0);
    US_TEST_CHECK(ev(fin + 1u)->kind == US_GPU_HOST_WAIT_IDLE);
    US_TEST_CHECK(ev(fin + 2u)->kind == US_GPU_HOST_DISPLAY && ev(fin + 2u)->a != back.offset);
    US_TEST_CHECK(ev(fin + 3u)->kind == US_GPU_HOST_VBLANK);
    US_TEST_CHECK(ev(fin + 4u)->kind == US_GPU_HOST_KICK && ev(fin + 4u)->ptr == ev(0)->ptr);
    US_TEST_CHECK(ev_count() == fin + 5u);
    // INV-GPU-4: the list is written back, whole granules of what it holds, before the GE reads it
    const us_sys_host_dma_t dma = us_sys_host_dma();
    US_TEST_CHECK(dma.writebacks == 1u && dma.last_writeback == 1u && dma.last_ptr == ev(0)->ptr);
    US_TEST_CHECK(dma.last_bytes % US_DMA_ALIGN == 0u && dma.last_bytes >= ev(fin)->a &&
                  dma.last_bytes < ev(fin)->a + 64u);
    // the fence: list n - 1 is done once waited for; list n is in flight
    US_TEST_CHECK(us_gpu_list_done(n - 1u) && !us_gpu_list_done(n));
    US_TEST_CHECK(us_gpu_display_offset() == ev(fin + 2u)->a);
    US_TEST_CHECK(us_gpu_vblank_count() == first + 1u);
    test_next_frame(n, back.offset);
}

// The list after list n draws the other frame buffer from the other list buffer, and its end shows list n's.
static void test_next_frame(uint32_t n, uint32_t back_n) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    US_TEST_CHECK(us_gpu_list_number() == n + 1u && us_gpu_back_buffer().offset != back_n);
    US_TEST_CHECK(ev(0)->ptr == s_mem + (size_t)((n + 1u) % 2u) * LIST_BYTES);
    us_gpu_frame_end();
    US_TEST_CHECK(us_gpu_display_offset() == back_n && us_gpu_list_done(n) && !us_gpu_list_done(n + 1u));
    US_TEST_CHECK(us_gpu_host_list_overwrites() == 0u);
}

static void test_overrun_and_drain(void) {
    us_gpu_host_reset();
    const uint32_t v0 = us_gpu_vblank_count();
    us_gpu_host_overrun(2u); // a frame late by two vblanks: time advances by three (INV-TIME-3)
    frame();
    US_TEST_CHECK(us_gpu_vblank_count() == v0 + 3u);
    frame();
    US_TEST_CHECK(us_gpu_vblank_count() == v0 + 4u);
    us_gpu_frame_begin();
    const uint32_t n = us_gpu_list_number();
    us_gpu_frame_end();
    US_TEST_CHECK(!us_gpu_list_done(n));
    const uint32_t before = ev_count();
    us_gpu_drain();
    US_TEST_CHECK(us_gpu_list_done(n) && count(US_GPU_HOST_WAIT_IDLE, before, ev_count()) == 1u);
    us_gpu_drain(); // nothing in flight: no second wait
    US_TEST_CHECK(ev_count() == before + 1u);
    // the fence is wrap-safe
    US_TEST_CHECK(us_gpu_list_done(n - 0x7FFFFFFFu) && !us_gpu_list_done(n + 0x7FFFFFFFu));
    US_TEST_CHECK(us_gpu_host_list_overwrites() == 0u);
}

// A held frame (a residency stall, script.md section 8): its list is finished and never handed over; the list
// before it is completed and its frame buffer shown, and stays shown through a second hold; the next frame builds
// a list of the same number, in the same memory, into the same frame buffer, off screen.
static void test_hold(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const uint32_t before = us_gpu_list_number();
    us_gpu_frame_end();
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const uint32_t n = us_gpu_list_number();
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const void *mem = ev(0)->ptr;
    us_gpu_frame_hold();
    const uint32_t fin = find(US_GPU_HOST_LIST_FINISH, 0);
    US_TEST_CHECK(n == before + 1u && fin != UINT32_MAX && count(US_GPU_HOST_KICK, 0, ev_count()) == 0u);
    US_TEST_CHECK(ev(fin + 1u)->kind == US_GPU_HOST_WAIT_IDLE && ev(fin + 2u)->kind == US_GPU_HOST_DISPLAY);
    US_TEST_CHECK(ev(fin + 2u)->a != back.offset && ev(fin + 3u)->kind == US_GPU_HOST_VBLANK);
    US_TEST_CHECK(us_gpu_list_done(before) && us_gpu_display_offset() != back.offset);
    us_gpu_host_reset();
    us_gpu_frame_begin();
    US_TEST_CHECK(us_gpu_list_number() == n && us_gpu_back_buffer().offset == back.offset && ev(0)->ptr == mem);
    us_gpu_frame_hold();
    US_TEST_CHECK(count(US_GPU_HOST_KICK, 0, ev_count()) == 0u && us_gpu_display_offset() != back.offset);
    us_gpu_host_reset();
    us_gpu_frame_begin();
    US_TEST_CHECK(us_gpu_list_number() == n && us_gpu_back_buffer().offset == back.offset);
    us_gpu_frame_end();
    US_TEST_CHECK(find(US_GPU_HOST_KICK, 0) != UINT32_MAX && us_gpu_host_list_overwrites() == 0u);
    frame();
    US_TEST_CHECK(us_gpu_display_offset() == back.offset);
}

// ---- textures (render.md section 11, INV-GPU-4) ----------------------------------------------------

static us_dma_buf_t texels(void) {
    return (us_dma_buf_t){.ptr = s_texels, .bytes = sizeof s_texels};
}

// INV-GPU-4: RAM and a render target get TEXFLUSH; a copy gets TEXSYNC before it and TEXFLUSH; the address is
// the texels' in RAM, and VRAM's at the offset.
static void test_tex_bind(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t ram = {
        .ram = &buf, .offset = 64u, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u, .swizzled = true};
    uint32_t i = ev_count();
    us_gpu_tex_bind(&ram, US_GPU_ORIGIN_RAM);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_TEX && ev(i)->ptr == s_texels + 64 && ev(i)->tex.swizzled);
    US_TEST_CHECK(ev(i + 1u)->kind == US_GPU_HOST_TEX_FLUSH && ev_count() == i + 2u);
    const us_gpu_tex_t snap = {
        .offset = US_VRAM_SNAP_OFFSET, .stride_px = US_VRAM_STRIDE_PX, .log2_w = 9u, .log2_h = 9u};
    i = ev_count();
    us_gpu_tex_bind(&snap, US_GPU_ORIGIN_VRAM_COPY);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_TEX_SYNC);
    US_TEST_CHECK(ev(i + 1u)->kind == US_GPU_HOST_TEX && ev(i + 1u)->ptr == us_gpu_host_vram() + US_VRAM_SNAP_OFFSET);
    US_TEST_CHECK(ev(i + 2u)->kind == US_GPU_HOST_TEX_FLUSH && ev_count() == i + 3u);
    i = ev_count();
    us_gpu_tex_bind(&snap, US_GPU_ORIGIN_VRAM_TARGET);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_TEX && ev(i + 1u)->kind == US_GPU_HOST_TEX_FLUSH && ev_count() == i + 2u);
    us_gpu_frame_end();
}

// Texturing is on exactly for sprites; empty rectangles draw nothing.
static void test_draw_state(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const us_gpu_rect_t r = {.x0 = 1, .y0 = 2, .x1 = 9, .y1 = 7};
    const us_gpu_rect_t none = {.x0 = 5, .y0 = 5, .x1 = 5, .y1 = 9};
    uint32_t i = ev_count();
    us_gpu_fill(&r, 0xFF112233u);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_FILL && ev(i)->a == 0xFF112233u && ev(i)->r.x1 == 9 &&
                  ev_count() == i + 1u);
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t t = {.ram = &buf, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    i = ev_count();
    us_gpu_sprite(&r, &r);
    US_TEST_CHECK(is_set(i, US_GPU_PORT_CAP_TEXTURE, true) && ev(i + 1u)->kind == US_GPU_HOST_SPRITE);
    us_gpu_sprite(&r, &r);
    US_TEST_CHECK(ev(i + 2u)->kind == US_GPU_HOST_SPRITE && ev_count() == i + 3u);
    us_gpu_fill(&r, 0u);
    US_TEST_CHECK(is_set(i + 3u, US_GPU_PORT_CAP_TEXTURE, false) && ev(i + 4u)->kind == US_GPU_HOST_FILL);
    i = ev_count();
    us_gpu_fill(&none, 0u);
    us_gpu_sprite(&none, &r);
    us_gpu_clear(0xFF0000FFu);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_CLEAR && ev(i)->a == 0xFF0000FFu && ev_count() == i + 1u);
    us_gpu_frame_end();
}

static void test_target_and_copy(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t band = {.offset = US_VRAM_BLUR_BAND_A_OFFSET, .stride_px = 512u, .w = 480u, .h = 68u};
    uint32_t i = ev_count();
    us_gpu_target(&band);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_TARGET && ev(i)->surface.offset == band.offset && ev(i)->surface.h == 68u);
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 100, .x1 = 480, .y1 = 168};
    i = ev_count();
    us_gpu_copy(&back, &r, &band, 0u, 0u);
    const us_gpu_host_event_t *e = ev(i);
    US_TEST_CHECK(e->kind == US_GPU_HOST_COPY && e->surface.offset == back.offset && e->dst.offset == band.offset);
    US_TEST_CHECK(e->r.y0 == 100 && e->r.y1 == 168 && e->a == 0u && e->b == 0u);
    us_gpu_target(&back);
    us_gpu_frame_end();
    // the frame's facts name the copy by its regions: the back buffer (FB0 or FB1) into R2
    const uint32_t from = us_gpu_region(back.offset);
    US_TEST_CHECK(from <= 1u && us_gpu_facts().copies == 1u << (5u * from + 3u));
    US_TEST_CHECK(us_gpu_region(US_VRAM_FB0_OFFSET) == 0u && us_gpu_region(US_VRAM_FB1_OFFSET) == 1u);
    US_TEST_CHECK(us_gpu_region(US_VRAM_SNAP_OFFSET) == 2u && us_gpu_region(US_VRAM_R2_OFFSET - 1u) == 2u);
    US_TEST_CHECK(us_gpu_region(US_VRAM_R2_OFFSET) == 3u && us_gpu_region(US_VRAM_TOTAL_BYTES - 1u) == 4u);
    frame();
    US_TEST_CHECK(us_gpu_facts().copies == 0u);
    // the CPU's view of VRAM is the host's VRAM at the offset
    US_TEST_CHECK((const uint8_t *)us_gpu_vram_view(US_VRAM_SNAP_OFFSET) == us_gpu_host_vram() + US_VRAM_SNAP_OFFSET);
}

// ---- the draw state of the passes (fx) -------------------------------------------------------------

// List memory is 64-aligned inside the list; a palette from it loads with its format and shift; blending, the
// logic operation and modulation reach the port as set; NULL and OFF turn their state off.
static void test_draw_api(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    uint32_t i = ev_count();
    uint32_t *pal = us_gpu_list_memory(2048u);
    US_TEST_CHECK(((uintptr_t)pal & 63u) == 0u && ev(i)->kind == US_GPU_HOST_LIST_MEMORY && ev(i)->a == 2048u);
    us_gpu_clut(pal + 64, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 16u);
    US_TEST_CHECK(ev(i + 1u)->kind == US_GPU_HOST_CLUT && ev(i + 1u)->ptr == pal + 64 && ev(i + 1u)->b == 16u);
    US_TEST_CHECK(ev(i + 1u)->a == (uint32_t)US_GPU_CLUT_8888 && ev(i + 1u)->c == US_GPU_CLUT_ENTRIES);
    const us_gpu_blend_t b = {.op = US_GPU_BLEND_SUBTRACT,
                              .src = US_GPU_FACTOR_FIX,
                              .dst = US_GPU_FACTOR_ONE_MINUS_OTHER,
                              .src_fix = 0x00102030u};
    i = ev_count();
    us_gpu_blend(&b);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_BLEND && ev(i)->blend.op == US_GPU_BLEND_SUBTRACT &&
                  ev(i)->blend.src_fix == 0x00102030u && is_set(i + 1u, US_GPU_PORT_CAP_BLEND, true));
    us_gpu_blend(NULL);
    US_TEST_CHECK(is_set(i + 2u, US_GPU_PORT_CAP_BLEND, false));
    i = ev_count();
    us_gpu_logic(US_GPU_LOGIC_XOR);
    us_gpu_logic(US_GPU_LOGIC_OFF);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_LOGIC && is_set(i + 1u, US_GPU_PORT_CAP_LOGIC_OP, true));
    US_TEST_CHECK(is_set(i + 2u, US_GPU_PORT_CAP_LOGIC_OP, false) && ev_count() == i + 3u);
    i = ev_count();
    us_gpu_modulate(0x80808080u);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_MODULATE && ev(i)->a == 0x80808080u);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    i = ev_count();
    us_gpu_target_alias16(&back);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_ALIAS16 && ev(i)->surface.offset == back.offset);
    us_gpu_target(&back);
    us_gpu_frame_end();
}

// A sprite at sixteenths in strips: each strip's texels its share of the quad's, US_GPU_PORT_SPRITES_MAX per port
// call; an empty quad draws nothing; a whole-pixel sprite is the same quad in sixteenths.
static void test_fine_sprites(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t t = {.ram = &buf, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u, .format = US_GPU_FORMAT_T8};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    us_gpu_clut(us_gpu_list_memory(US_GPU_CLUT_ENTRIES * 2u), US_GPU_CLUT_5650, US_GPU_CLUT_ENTRIES, 0u);
    // 1100 pixels in strips of 64 (18 strips: two port calls), texels at half the rate, from -8 sixteenths
    const us_gpu_quad_t q = {
        .x0 = 0, .y0 = 0, .x1 = 1100 * 16, .y1 = 16, .u0 = -8, .v0 = 0, .u1 = 550 * 16 - 8, .v1 = 16};
    uint32_t i = ev_count();
    us_gpu_sprite_fine(&q, 64u);
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, i, ev_count()) == 18u);
    const us_gpu_quad_t *s1 = &ev(find(US_GPU_HOST_SPRITE, i) + 1u)->q;
    US_TEST_CHECK(s1->x0 == 64 * 16 && s1->x1 == 128 * 16 && s1->u0 == 32 * 16 - 8 && s1->u1 == 64 * 16 - 8);
    US_TEST_CHECK(ev(ev_count() - 1u)->q.x1 == 1100 * 16 && ev(ev_count() - 1u)->q.u1 == 550 * 16 - 8);
    i = ev_count();
    const us_gpu_quad_t none = {.x0 = 16, .x1 = 16, .y1 = 16};
    us_gpu_sprite_fine(&none, 0u);
    const us_gpu_rect_t r = {.x0 = 1, .y0 = 2, .x1 = 3, .y1 = 4};
    us_gpu_sprite(&r, &r);
    US_TEST_CHECK(ev_count() == i + 1u && ev(i)->q.x0 == 16 && ev(i)->q.y1 == 64 && ev(i)->q.v0 == 32);
    US_TEST_CHECK(ev(find(US_GPU_HOST_TEX, 0))->tex.format == US_GPU_FORMAT_T8);
    us_gpu_frame_end();
}

// Many quads a sprite each (us_gpu_sprites_fine, a sway's row strips): no strips, the empty one left out, the rest in
// port calls of up to US_GPU_PORT_SPRITES_MAX, the list growing by a fine sprite's bytes each and a call's per 16.
static void test_sprites_fine(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t t = {.ram = &buf, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u, .format = US_GPU_FORMAT_T8};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    us_gpu_clut(us_gpu_list_memory(US_GPU_CLUT_ENTRIES * 2u), US_GPU_CLUT_5650, US_GPU_CLUT_ENTRIES, 0u);
    us_gpu_quad_t q[21];
    for (int32_t k = 0; k < 21; k++) { // rows one pixel tall, 200 px wide, half a pixel apart
        q[k] = (us_gpu_quad_t){
            .x0 = 8 * k, .y0 = 16 * k, .x1 = 8 * k + 3200, .y1 = 16 * k + 16, .u0 = 0, .v0 = 0, .u1 = 256, .v1 = 16};
    }
    q[7].x1 = q[7].x0; // empty
    const uint32_t i = ev_count();
    const uint32_t before = us_gpu_host_list_bytes();
    us_gpu_sprites_fine(q, 21u);
    const uint32_t bytes = us_gpu_host_list_bytes() - before;
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, i, ev_count()) == 20u);
    const uint32_t first = find(US_GPU_HOST_SPRITE, i);
    US_TEST_CHECK(ev(first)->b == 16u && ev(first + 16u)->b == 4u && ev(first + 7u)->q.x0 == q[8].x0);
    US_TEST_CHECK(ev(first + 19u)->q.x1 == q[20].x1 && ev(first + 19u)->q.u1 == 256);
    US_TEST_CHECK(bytes <= 20u * US_BUDGET_GPU_PORT_BYTES_SPRITE_FINE +
                               2u * (US_BUDGET_GPU_PORT_BYTES_JUMP + US_BUDGET_GPU_PORT_BYTES_DRAW) +
                               US_BUDGET_GPU_PORT_BYTES_SET);
    us_gpu_frame_end();
}

// A T4 texture (the glyph atlases, LR-17) binds with its format and draws after a 16-entry palette from list
// memory: the load carries 16 entries, shift 0; a palette of 256 entries serves a T4 texture too, and texturing
// state and palette are both per list.
static void test_t4_palette(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const us_dma_buf_t buf = texels();
    // 64 x 32 texels, two a byte: 32 bytes a row, two swizzle blocks
    const us_gpu_tex_t t = {
        .ram = &buf, .stride_px = 64u, .log2_w = 6u, .log2_h = 5u, .format = US_GPU_FORMAT_T4, .swizzled = true};
    uint32_t i = ev_count();
    uint32_t *pal = us_gpu_list_memory(US_GPU_CLUT_ENTRIES_T4 * 4u);
    us_gpu_clut(pal, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 0u);
    const us_gpu_host_event_t *c = ev(i + 1u);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_LIST_MEMORY && ev(i)->a == 64u);
    US_TEST_CHECK(c->kind == US_GPU_HOST_CLUT && c->ptr == pal && c->c == US_GPU_CLUT_ENTRIES_T4 && c->b == 0u);
    US_TEST_CHECK(c->a == (uint32_t)US_GPU_CLUT_8888);
    i = ev_count();
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    US_TEST_CHECK(ev(i)->kind == US_GPU_HOST_TEX && ev(i)->tex.format == US_GPU_FORMAT_T4 && ev(i)->tex.swizzled);
    US_TEST_CHECK(ev(i + 1u)->kind == US_GPU_HOST_TEX_FLUSH);
    const us_gpu_rect_t r = {.x0 = 10, .y0 = 20, .x1 = 74, .y1 = 52};
    const us_gpu_rect_t uv = {.x0 = 0, .y0 = 0, .x1 = 64, .y1 = 32};
    i = ev_count();
    us_gpu_sprite(&r, &uv);
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, i, ev_count()) == 1u);
    // a 5650 palette of 16 entries is 32 bytes; a whole palette indexes T4 as well
    us_gpu_clut(us_gpu_list_memory(32u), US_GPU_CLUT_5650, US_GPU_CLUT_ENTRIES_T4, 0u);
    us_gpu_clut(us_gpu_list_memory(US_GPU_CLUT_ENTRIES * 4u), US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 0u);
    i = ev_count();
    us_gpu_sprite(&r, &uv);
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, i, ev_count()) == 1u);
    us_gpu_frame_end();
}

// The recorder's VRAM read model counts a T4 texture's bytes at 4 bits a texel: 64 rows of 512 texels are the
// 16 KiB of 8 rows of a 512-wide 8888 surface, so a T4 texture over a band whose 8 rows this list wrote reads
// nothing stale, and one row more does.
static void test_t4_vram_reads(void) {
    us_gpu_host_reset();
    us_gpu_frame_begin();
    const us_gpu_surface_t band = {.offset = US_VRAM_BLUR_BAND_A_OFFSET, .stride_px = 512u, .w = 480u, .h = 8u};
    us_gpu_target(&band);
    us_gpu_clear(0u);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    us_gpu_target(&back);
    us_gpu_clut(us_gpu_list_memory(US_GPU_CLUT_ENTRIES_T4 * 4u), US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 0u);
    const us_gpu_tex_t t = {
        .offset = band.offset, .stride_px = 512u, .log2_w = 9u, .log2_h = 7u, .format = US_GPU_FORMAT_T4};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_VRAM_TARGET);
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = 480, .y1 = 64};
    us_gpu_sprite(&r, &r);
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u);
    const us_gpu_rect_t more = {.x0 = 0, .y0 = 0, .x1 = 480, .y1 = 65};
    us_gpu_sprite(&more, &more);
    US_TEST_CHECK(us_gpu_host_stale_reads() == 1u);
    us_gpu_frame_end();
}

// ---- misuse ----------------------------------------------------------------------------------------

static void end_without_begin(void) {
    us_gpu_frame_end();
}

static void begin_twice(void) {
    us_gpu_frame_begin();
    us_gpu_frame_begin();
}

static void fill_between_frames(void) {
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = 1, .y1 = 1};
    us_gpu_fill(&r, 0u);
}

static void sprite_unbound(void) {
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = 1, .y1 = 1};
    us_gpu_frame_begin();
    us_gpu_sprite(&r, &r);
}

static void tex_past_buffer(void) {
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t t = {.ram = &buf, .offset = sizeof s_texels, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u};
    us_gpu_frame_begin();
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
}

static void tex_misaligned(void) {
    const us_gpu_tex_t t = {.offset = US_VRAM_SNAP_OFFSET + 8u, .stride_px = 512u, .log2_w = 9u, .log2_h = 9u};
    us_gpu_frame_begin();
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_VRAM_TARGET);
}

static void tex_vram_with_buffer(void) {
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t t = {.ram = &buf, .offset = 0u, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u};
    us_gpu_frame_begin();
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_VRAM_COPY);
}

static void target_past_vram(void) {
    const us_gpu_surface_t sf = {.offset = US_VRAM_FILTER_BAND_OFFSET, .stride_px = 512u, .w = 480u, .h = 272u};
    us_gpu_frame_begin();
    us_gpu_target(&sf);
}

static void target_over_screen(void) {
    const us_gpu_surface_t sf = {.offset = US_VRAM_SNAP_OFFSET, .stride_px = 512u, .w = 512u, .h = 16u};
    us_gpu_frame_begin();
    us_gpu_target(&sf);
}

static void copy_outside_source(void) {
    us_gpu_frame_begin();
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_rect_t r = {.x0 = 400, .y0 = 0, .x1 = 481, .y1 = 8};
    us_gpu_copy(&back, &r, &back, 0u, 0u);
}

static void copy_outside_destination(void) {
    us_gpu_frame_begin();
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = 8, .y1 = 8};
    us_gpu_copy(&back, &r, &back, 0u, 265u);
}

static void wait_fails(void) {
    us_gpu_host_fail(US_GPU_HOST_CALL_WAIT_IDLE, -1);
    frame();
    frame(); // the second frame waits for the first list
}

static void kick_fails(void) {
    us_gpu_host_fail(US_GPU_HOST_CALL_KICK, -1);
    frame();
}

static void view_past_vram(void) {
    (void)us_gpu_vram_view(US_VRAM_TOTAL_BYTES);
}

static void number_between_frames(void) {
    (void)us_gpu_list_number();
}

static void drain_while_building(void) {
    us_gpu_frame_begin();
    us_gpu_drain();
}

static void clut_outside_list(void) {
    us_gpu_frame_begin();
    us_gpu_clut(s_texels, US_GPU_CLUT_5650, US_GPU_CLUT_ENTRIES, 0u);
}

static void clut_bad_shift(void) {
    us_gpu_frame_begin();
    us_gpu_clut(us_gpu_list_memory(1024u), US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 4u);
}

static void clut_bad_count(void) {
    us_gpu_frame_begin();
    us_gpu_clut(us_gpu_list_memory(1024u), US_GPU_CLUT_8888, 32u, 0u);
}

// a 16-entry palette past its list memory: 64 bytes of 8888 from 32 handed out
static void clut16_past_memory(void) {
    us_gpu_frame_begin();
    us_gpu_clut(us_gpu_list_memory(32u), US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 0u);
}

static void clut16_with_shift(void) {
    us_gpu_frame_begin();
    us_gpu_clut(us_gpu_list_memory(64u), US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 8u);
}

static void bind_t4(void) {
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t t = {.ram = &buf, .stride_px = 64u, .log2_w = 6u, .log2_h = 5u, .format = US_GPU_FORMAT_T4};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
}

static void draw_one(void) {
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = 8, .y1 = 8};
    us_gpu_sprite(&r, &r);
}

static void t4_without_palette(void) {
    us_gpu_frame_begin();
    bind_t4();
    draw_one();
}

// the palette was loaded in the list before: each list starts with none
static void t4_palette_of_previous_list(void) {
    us_gpu_frame_begin();
    us_gpu_clut(us_gpu_list_memory(64u), US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 0u);
    us_gpu_frame_end();
    us_gpu_frame_begin();
    bind_t4();
    draw_one();
}

static void t8_with_16_entries(void) {
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t t = {.ram = &buf, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u, .format = US_GPU_FORMAT_T8};
    us_gpu_frame_begin();
    us_gpu_clut(us_gpu_list_memory(64u), US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 0u);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    draw_one();
}

// 16 T4 texels are 8 bytes: half a swizzle block a row
static void t4_swizzled_narrow(void) {
    const us_dma_buf_t buf = texels();
    const us_gpu_tex_t t = {
        .ram = &buf, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u, .format = US_GPU_FORMAT_T4, .swizzled = true};
    us_gpu_frame_begin();
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
}

static void blend_bad_fix(void) {
    const us_gpu_blend_t b = {
        .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_FIX, .src_fix = 0x01000000u};
    us_gpu_frame_begin();
    us_gpu_blend(&b);
}

static void list_memory_unaligned(void) {
    us_gpu_frame_begin();
    (void)us_gpu_list_memory(24u);
}

static void test_misuse(void) {
    void (*const cases[])(void) = {
        end_without_begin,
        begin_twice,
        fill_between_frames,
        sprite_unbound,
        tex_past_buffer,
        tex_misaligned,
        tex_vram_with_buffer,
        target_past_vram,
        target_over_screen,
        copy_outside_source,
        copy_outside_destination,
        wait_fails,
        kick_fails,
        view_past_vram,
        number_between_frames,
        drain_while_building,
        clut_outside_list,
        clut_bad_shift,
        blend_bad_fix,
        list_memory_unaligned,
        clut_bad_count,
        clut16_past_memory,
        clut16_with_shift,
        t4_without_palette,
        t4_palette_of_previous_list,
        t8_with_16_entries,
        t4_swizzled_narrow,
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const us_test_death_t d = us_test_death(cases[i], true, false);
        if (!died_in_gpu(d)) {
            (void)printf("misuse case %zu: hook calls %d, file %s, returned %d\n", i, d.hook_calls, d.file, d.returned);
        }
        US_TEST_CHECK(died_in_gpu(d));
    }
}

// ---- the debug text screen -------------------------------------------------------------------------

// The fatal path: whatever the GE runs completes first, a list being built is abandoned, and the text is
// drawn on FB0, which is then on screen.
static void test_debug_text(void) {
    us_gpu_host_reset();
    frame();
    us_gpu_frame_begin();
    us_gpu_debug_text("fatal");
    US_TEST_CHECK(ev_count() >= 2u);
    const uint32_t last = ev_count() - 1u;
    US_TEST_CHECK(ev(last)->kind == US_GPU_HOST_DEBUG_TEXT && ev(last)->a == US_VRAM_FB0_OFFSET);
    US_TEST_CHECK(ev(last - 1u)->kind == US_GPU_HOST_WAIT_IDLE && count(US_GPU_HOST_KICK, 0, ev_count()) == 1u);
    US_TEST_CHECK(us_gpu_display_offset() == US_VRAM_FB0_OFFSET);
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_gpu: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout); // the trap that follows ends the process without flushing it
}

int main(void) {
    us_panic_set_hook(report_panic);
    test_init_failures();
    test_init();
    test_dither_off();
    test_first_frames();
    test_overrun_and_drain();
    test_hold();
    test_tex_bind();
    test_draw_state();
    test_target_and_copy();
    test_draw_api();
    test_fine_sprites();
    test_sprites_fine();
    test_t4_palette();
    test_t4_vram_reads();
    test_misuse();
    test_debug_text();
    return us_test_result("test_gpu");
}
