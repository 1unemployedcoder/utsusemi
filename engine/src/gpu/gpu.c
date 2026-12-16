// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The logic of gpu.h both platforms share: the display lists from the arena and their cache state, the base
// state of every list (dither off, INV-GPU-3), the frame pipeline's numbering, ping-pong and fence, the
// frame buffer each list draws and the one on screen, what each frame end did for the frame recorder (the
// display's own reports while recording), what each texture origin needs before the GE samples it (INV-GPU-4),
// and the validation of every surface, texture and rectangle. The platform calls are gpu_port.h's.

#include "gpu/gpu.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu_port.h"
#include "sys/sys.h"

// The GE reads textures and transfers from 16-byte aligned addresses (PSPSDK pspgu.h, sceGuTexImage and
// sceGuCopyImage), and the frame buffers and allocations of spec/vram.toml start on such addresses.
#define GE_ALIGN 16u
// The spans of display-list memory one list may hand out (us_gpu_list_memory): the palettes of a frame (text's, the
// filter's, the rule ramp's, the mask's, one per T8 picture drawn); the list's room bounds their bytes.
#define LIST_MEMORY_MAX 64u

// The states every list starts with turned off (render.md section 3.3: each pass turns on what it uses).
// Dither is one of them and nothing turns it on: it changes 8888 output on the PSP and breaks the parity of
// PPSSPP's software renderer with it (ADR-0016, INV-GPU-3).
static const us_gpu_port_cap_t k_base_off[] = {
    US_GPU_PORT_CAP_ALPHA_TEST, US_GPU_PORT_CAP_DEPTH_TEST, US_GPU_PORT_CAP_STENCIL_TEST, US_GPU_PORT_CAP_BLEND,
    US_GPU_PORT_CAP_CULL_FACE,  US_GPU_PORT_CAP_DITHER,     US_GPU_PORT_CAP_FOG,          US_GPU_PORT_CAP_TEXTURE,
    US_GPU_PORT_CAP_LIGHTING,   US_GPU_PORT_CAP_COLOR_TEST, US_GPU_PORT_CAP_LOGIC_OP,
};

static struct {
    us_dma_buf_t lists[US_BUDGET_GPU_DISPLAY_LISTS];
    bool started;
    uint32_t next;                       // the number the next list gets (the first is 1)
    uint32_t building;                   // the list being built, 0 between frames
    uint32_t kicked;                     // the last list handed to the GE, 0 before the first
    uint32_t completed;                  // the last list the GE has completed (the fence), 0 before the first
    uint32_t shown;                      // the VRAM offset of the frame buffer on screen
    us_gpu_overlay_t overlay;            // what draws over a frame before it is shown (us_gpu_set_overlay)
    uint32_t overlaid;                   // the last list whose frame the overlay drew over, 0 before the first
    us_gpu_idle_t idle;                  // a test build's word that the GE is idle (us_gpu_set_idle)
    void *idle_ctx;                      // its context
    us_gpu_surface_t target;             // the target of the list being built
    bool texture_on;                     // texturing is on in the list being built
    bool tex_bound;                      // a texture is bound in the list being built
    uint32_t tex_indexes;                // the palette entries the bound texture indexes (0: not indexed)
    uint32_t clut_entries;               // the entries of the palette loaded last in the list (0: none)
    const uint8_t *mem[LIST_MEMORY_MAX]; // the list memory handed out in the list being built
    uint32_t mem_bytes[LIST_MEMORY_MAX];
    uint32_t mem_count;
    uint32_t copies;      // the copies of the list being built (us_gpu_facts_t copies)
    bool record;          // us_gpu_record: the display's reports and scanlines are read
    us_gpu_facts_t facts; // the last frame end's or hold's (us_gpu_facts)
} s;

// The frame buffer list `n` draws: odd lists FB0, even lists FB1. us_gpu_init shows FB1, so the first list
// draws the one not on screen, and from then on each list draws the one its predecessor's swap took off.
static uint32_t fb_of(uint32_t n) {
    return (n & 1u) != 0u ? US_VRAM_FB0_OFFSET : US_VRAM_FB1_OFFSET;
}

static us_gpu_surface_t screen_surface(uint32_t fb) {
    return (us_gpu_surface_t){
        .offset = fb, .stride_px = US_VRAM_STRIDE_PX, .w = US_VRAM_SCREEN_W, .h = US_VRAM_SCREEN_H};
}

static const us_dma_buf_t *list_buf(uint32_t n) {
    return &s.lists[n % US_BUDGET_GPU_DISPLAY_LISTS];
}

static void set_base_state(void) {
    for (size_t i = 0; i < sizeof k_base_off / sizeof k_base_off[0]; i++) {
        us_gpu_port_set(k_base_off[i], false);
    }
    us_gpu_port_set(US_GPU_PORT_CAP_SCISSOR_TEST, true);
    s.texture_on = false;
    s.tex_bound = false;
    s.tex_indexes = 0u;
    s.clut_entries = 0u;
    s.mem_count = 0u;
}

// The bits of one texel of `format`.
static uint32_t texel_bits(us_gpu_format_t format) {
    return format == US_GPU_FORMAT_T8 ? 8u : (format == US_GPU_FORMAT_T4 ? 4u : 32u);
}

// The palette entries the texels of `format` index (0: not indexed).
static uint32_t indexes(us_gpu_format_t format) {
    if (format == US_GPU_FORMAT_8888) {
        return 0u;
    }
    return format == US_GPU_FORMAT_T4 ? US_GPU_CLUT_ENTRIES_T4 : US_GPU_CLUT_ENTRIES;
}

// A surface the GE may draw into or read: 16-aligned, inside VRAM, no larger than the screen (the clear
// covers the screen-sized draw buffer of us_gpu_init, clipped by the scissor at the surface).
static void check_surface(const us_gpu_surface_t *sf) {
    US_ASSERT(sf->offset % GE_ALIGN == 0u && sf->w > 0u && sf->h > 0u && sf->w <= sf->stride_px);
    US_ASSERT(sf->w <= US_VRAM_SCREEN_W && sf->h <= US_VRAM_SCREEN_H);
    const uint64_t last = (uint64_t)sf->stride_px * (sf->h - 1u) + sf->w;
    US_ASSERT((uint64_t)sf->offset + last * US_VRAM_PIXEL_BYTES <= US_VRAM_TOTAL_BYTES);
}

static bool empty(const us_gpu_rect_t *r) {
    return r->x1 <= r->x0 || r->y1 <= r->y0;
}

static void wait_completed(void) {
    if (s.kicked != s.completed) {
        // a failed wait leaves the GE's state unknown, and the list memory it may still read would be
        // rewritten next: a fatal stop
        const int32_t rc = us_gpu_port_wait_idle();
        US_ASSERT(rc >= 0);
        s.completed = s.kicked;
    }
}

us_err_t us_gpu_init(us_mem_arena_t *arena) {
    // the frame pipeline alternates two lists (ADR-0041): the GE runs one while the CPU builds the other
    _Static_assert(US_BUDGET_GPU_DISPLAY_LISTS == 2u, "the frame pipeline is a ping-pong of two display lists");
    _Static_assert(US_BUDGET_GPU_DISPLAY_LIST_BYTES % US_DMA_ALIGN == 0u, "a display list is whole DMA granules");
    US_ASSERT(!s.started);
    us_dma_buf_t all;
    const us_err_t err =
        us_mem_arena_take_dma(arena, US_BUDGET_GPU_DISPLAY_LISTS * US_BUDGET_GPU_DISPLAY_LIST_BYTES, &all);
    if (err != US_OK) {
        return err;
    }
    // the lists may be written through the uncached mirror: write back and drop every cached line of them
    // first, so that no dirty line is written back over a list later (INV-GPU-4)
    us_sys_dma_to_device(&all, 0, all.bytes);
    us_sys_dma_from_device(&all, 0, all.bytes);
    for (uint32_t i = 0; i < US_BUDGET_GPU_DISPLAY_LISTS; i++) {
        s.lists[i] = (us_dma_buf_t){.ptr = (uint8_t *)all.ptr + (size_t)i * US_BUDGET_GPU_DISPLAY_LIST_BYTES,
                                    .bytes = US_BUDGET_GPU_DISPLAY_LIST_BYTES};
    }
    // the map is designed for the eDRAM PPSSPP models and Stage 0 measured (ADR-0084)
    const uint32_t edram = us_gpu_port_edram_bytes();
    US_ASSERT(edram >= US_VRAM_TOTAL_BYTES);
    // the init list runs in list 0's memory before any frame uses it
    const int32_t begun =
        us_gpu_port_init_begin(s.lists[0].ptr, s.lists[0].bytes, US_VRAM_FB0_OFFSET, US_VRAM_FB1_OFFSET);
    US_ASSERT(begun >= 0);
    set_base_state();
    const us_gpu_surface_t fb0 = screen_surface(US_VRAM_FB0_OFFSET);
    const us_gpu_surface_t fb1 = screen_surface(US_VRAM_FB1_OFFSET);
    us_gpu_port_target(&fb0);
    us_gpu_port_clear(0xFF000000u);
    us_gpu_port_target(&fb1);
    us_gpu_port_clear(0xFF000000u);
    const int32_t ended = us_gpu_port_init_end();
    US_ASSERT(ended >= 0);
    s.started = true;
    s.next = 1u;
    s.shown = US_VRAM_FB1_OFFSET;
    return US_OK;
}

void us_gpu_frame_begin(void) {
    US_ASSERT(s.started && s.building == 0u);
    const uint32_t n = s.next;
    // the list's memory was last read by list n - 2, which the previous frame's end completed (architecture.md
    // section 7: a list is never rewritten while the GE may read it)
    US_ASSERT(n <= US_BUDGET_GPU_DISPLAY_LISTS || us_gpu_list_done(n - US_BUDGET_GPU_DISPLAY_LISTS));
    const us_dma_buf_t *buf = list_buf(n);
    const int32_t started = us_gpu_port_list_start(buf->ptr, buf->bytes, fb_of(n));
    US_ASSERT(started >= 0);
    set_base_state();
    s.target = screen_surface(fb_of(n));
    s.building = n;
    s.copies = 0u;
}

// After the fence: the overlay draws over the frame list `n` drew (completed, about to be shown), once per list.
static void draw_overlay(uint32_t n) {
    if (s.overlay != NULL && n != 0u && n != s.overlaid) {
        s.overlaid = n;
        s.overlay(fb_of(n));
    }
}

void us_gpu_set_overlay(us_gpu_overlay_t f) {
    s.overlay = f;
}

void us_gpu_set_idle(us_gpu_idle_t idle, void *ctx) {
    s.idle = idle;
    s.idle_ctx = ctx;
}

// The display's scanline now while recording (us_gpu_record), else 0.
static uint16_t scanline(void) {
    return s.record ? (uint16_t)us_gpu_port_scanline() : 0u;
}

// Phase 7 up to the hand-over, us_gpu_frame_end's and us_gpu_frame_hold's: the fence (the last list handed over is
// complete, so its frame buffer can be shown and nothing it sampled is read any more: render.md section 11), the
// overlay over its frame, that frame buffer shown from the next vblank, and that vblank waited for, from which the
// frame buffer the list being finished draws is off screen. What it did goes into *f.
static void fence_and_show(us_gpu_facts_t *f) {
    f->copies = s.copies;
    f->drawn = fb_of(s.building);
    f->end_line = scanline();
    f->end_vcount = s.record ? us_gpu_port_vblank_count() : 0u;
    wait_completed();
    if (s.record) {
        f->done_vcount = us_gpu_port_vblank_count();
        f->done_line = scanline();
    }
    draw_overlay(s.kicked);
    if (s.idle != NULL) {
        s.idle(s.idle_ctx, scanline()); // the GE idle until the hand-over after the vblank
    }
    if (s.kicked != 0u) {
        const int32_t shown = us_gpu_port_display(fb_of(s.kicked));
        US_ASSERT(shown >= 0);
        s.shown = fb_of(s.kicked);
    }
    f->shown = s.shown;
    const int32_t vblank = us_gpu_port_wait_vblank();
    US_ASSERT(vblank >= 0);
    f->seen = s.record ? us_gpu_port_display_now(false) : US_GPU_SEEN_NONE;
    f->seen_next = s.record ? us_gpu_port_display_now(true) : US_GPU_SEEN_NONE;
    f->kick_line = scanline();
}

void us_gpu_frame_end(void) {
    US_ASSERT(s.building != 0u);
    const uint32_t n = s.building;
    const us_dma_buf_t *buf = list_buf(n);
    const int32_t bytes = us_gpu_port_list_finish();
    US_ASSERT(bytes > 0 && (uint32_t)bytes <= buf->bytes);
    // the GE reads the list from memory (INV-GPU-4); a list is whole granules, so the rounding stays inside
    us_sys_dma_to_device(buf, 0, ((uint32_t)bytes + US_DMA_ALIGN - 1u) & ~(US_DMA_ALIGN - 1u));
    us_gpu_facts_t f = {.list = n};
    fence_and_show(&f);
    const int32_t kicked = us_gpu_port_list_kick(buf->ptr);
    US_ASSERT(kicked >= 0);
    s.kicked = n;
    s.building = 0u;
    s.next = n + 1u;
    s.facts = f;
}

void us_gpu_frame_hold(void) {
    US_ASSERT(s.building != 0u);
    const int32_t bytes = us_gpu_port_list_finish();
    US_ASSERT(bytes > 0 && (uint32_t)bytes <= list_buf(s.building)->bytes);
    // the last list handed over drew the last whole frame: shown as us_gpu_frame_end shows it, once complete
    us_gpu_facts_t f = {.list = 0u};
    fence_and_show(&f);
    // the list was never handed over: its number, memory and frame buffer are the next frame's again
    s.building = 0u;
    s.facts = f;
}

uint32_t us_gpu_region(uint32_t offset) {
    const uint32_t starts[4] = {US_VRAM_FB1_OFFSET, US_VRAM_R1_OFFSET, US_VRAM_R2_OFFSET, US_VRAM_R3_OFFSET};
    uint32_t r = 0;
    while (r < 4u && offset >= starts[r]) {
        r++;
    }
    return r;
}

// The rounds us_gpu_record times its calls over.
#define RECORD_ROUNDS 16u

uint32_t us_gpu_record(bool on) {
    s.record = on;
    if (!on) {
        return 0u;
    }
    // the seven calls a frame end makes while recording (fence_and_show)
    const uint64_t t0 = us_sys_time_us();
    for (uint32_t i = 0; i < RECORD_ROUNDS; i++) {
        (void)us_gpu_port_scanline();
        (void)us_gpu_port_vblank_count();
        (void)us_gpu_port_vblank_count();
        (void)us_gpu_port_scanline();
        (void)us_gpu_port_display_now(false);
        (void)us_gpu_port_display_now(true);
        (void)us_gpu_port_scanline();
    }
    const uint64_t ns = (us_sys_time_us() - t0) * 1000u / RECORD_ROUNDS;
    return ns > UINT32_MAX ? UINT32_MAX : (uint32_t)ns;
}

us_gpu_facts_t us_gpu_facts(void) {
    return s.facts;
}

void us_gpu_drain(void) {
    US_ASSERT(s.building == 0u);
    wait_completed();
}

uint32_t us_gpu_vblank_count(void) {
    return us_gpu_port_vblank_count();
}

uint32_t us_gpu_list_number(void) {
    US_ASSERT(s.building != 0u);
    return s.building;
}

bool us_gpu_list_done(uint32_t list) {
    return (int32_t)(s.completed - list) >= 0;
}

us_gpu_surface_t us_gpu_back_buffer(void) {
    US_ASSERT(s.building != 0u);
    return screen_surface(fb_of(s.building));
}

void us_gpu_target(const us_gpu_surface_t *surface) {
    US_ASSERT(s.building != 0u);
    check_surface(surface);
    us_gpu_port_target(surface);
    s.target = *surface;
}

void us_gpu_target_alias16(const us_gpu_surface_t *surface) {
    US_ASSERT(s.building != 0u);
    check_surface(surface);
    us_gpu_port_target_alias16(surface);
    s.target = *surface;
    s.target.w *= 2u; // the alias's pixels: two a pixel of the surface
}

void us_gpu_scissor(const us_gpu_rect_t *r) {
    US_ASSERT(s.building != 0u && !empty(r) && r->x0 >= 0 && r->y0 >= 0);
    US_ASSERT((uint32_t)r->x1 <= s.target.w && (uint32_t)r->y1 <= s.target.h);
    us_gpu_port_scissor(r);
}

uint32_t us_gpu_display_offset(void) {
    return s.shown;
}

const void *us_gpu_vram_view(uint32_t offset) {
    US_ASSERT(offset < US_VRAM_TOTAL_BYTES);
    return us_gpu_port_vram_view(offset);
}

void us_gpu_tex_bind(const us_gpu_tex_t *tex, us_gpu_origin_t origin) {
    US_ASSERT(s.building != 0u);
    US_ASSERT(tex->offset % GE_ALIGN == 0u && tex->stride_px > 0u);
    US_ASSERT(tex->format == US_GPU_FORMAT_8888 || tex->format == US_GPU_FORMAT_T8 ||
              tex->format == US_GPU_FORMAT_T32 || tex->format == US_GPU_FORMAT_T4);
    // a swizzled row is whole blocks of 16 bytes (the GE's swizzle, the converter's psp.texture.swizzle)
    US_ASSERT(!tex->swizzled || (uint64_t)tex->stride_px * texel_bits(tex->format) % ((uint64_t)GE_ALIGN * 8u) == 0u);
    const void *addr = NULL;
    switch (origin) {
    case US_GPU_ORIGIN_RAM:
        US_ASSERT(tex->ram != NULL && tex->ram->ptr != NULL && tex->offset < tex->ram->bytes);
        addr = (const uint8_t *)tex->ram->ptr + tex->offset;
        break;
    case US_GPU_ORIGIN_VRAM_COPY:
    case US_GPU_ORIGIN_VRAM_TARGET:
        US_ASSERT(tex->ram == NULL && tex->offset < US_VRAM_TOTAL_BYTES);
        addr = us_gpu_port_vram_addr(tex->offset);
        break;
    }
    US_ASSERT(addr != NULL);
    // render.md section 11: a copy lands asynchronously, so the GE waits for it before it reads (Stage 0 B7:
    // stale texels without TEXSYNC [r:bench:b7.333.no_texsync.bad_pixels=2172]); the texture cache is flushed
    // for every origin (B8: stale texels of a render target without TEXFLUSH
    // [r:bench:b8.333.no_texflush.bad_pixels=64512]), and for RAM a block may hold another picture than when
    // it was last sampled
    if (origin == US_GPU_ORIGIN_VRAM_COPY) {
        us_gpu_port_tex_sync();
    }
    us_gpu_port_tex(tex, addr);
    us_gpu_port_tex_flush();
    s.tex_bound = true;
    s.tex_indexes = indexes(tex->format);
}

void us_gpu_clear(uint32_t abgr) {
    US_ASSERT(s.building != 0u);
    us_gpu_port_clear(abgr);
}

void us_gpu_fill(const us_gpu_rect_t *r, uint32_t abgr) {
    US_ASSERT(s.building != 0u);
    if (empty(r)) {
        return;
    }
    if (s.texture_on) {
        us_gpu_port_set(US_GPU_PORT_CAP_TEXTURE, false);
        s.texture_on = false;
    }
    us_gpu_port_fill(r, abgr);
}

// The texture coordinate of q at x (sixteenths), rounded to the nearest sixteenth: exact for the 1:1 and
// whole-ratio strips the passes draw.
static int32_t u_at(const us_gpu_quad_t *q, int64_t x) {
    const int64_t num = (x - q->x0) * ((int64_t)q->u1 - q->u0);
    const int64_t den = (int64_t)q->x1 - q->x0;
    const int64_t half = den / 2;
    return (int32_t)(q->u0 + (num >= 0 ? (num + half) / den : -((-num + half) / den)));
}

// What every textured draw needs: a texture bound in this list and, for an indexed one, a palette of this list that
// holds its indices (an index past the palette loaded reads whatever the GE's palette memory holds there).
static void check_textured(void) {
    US_ASSERT(s.building != 0u && s.tex_bound);
    US_ASSERT(s.tex_indexes <= s.clut_entries);
}

static void texture_on(void) {
    if (!s.texture_on) {
        us_gpu_port_set(US_GPU_PORT_CAP_TEXTURE, true);
        s.texture_on = true;
    }
}

// Draws q in strips of strip_px pixels (0: one sprite), US_GPU_PORT_SPRITES_MAX sprites per port call.
static void sprites(const us_gpu_quad_t *q, uint32_t strip_px) {
    check_textured();
    if (q->x1 <= q->x0 || q->y1 <= q->y0) {
        return;
    }
    texture_on();
    if (strip_px == 0u) {
        us_gpu_port_sprites(q, 1u);
        return;
    }
    const int64_t step = (int64_t)strip_px * US_GPU_SUB;
    us_gpu_quad_t batch[US_GPU_PORT_SPRITES_MAX];
    uint32_t n = 0;
    for (int64_t x = q->x0; x < q->x1; x += step) {
        const int64_t xe = x + step < q->x1 ? x + step : q->x1;
        batch[n++] = (us_gpu_quad_t){.x0 = (int32_t)x,
                                     .y0 = q->y0,
                                     .x1 = (int32_t)xe,
                                     .y1 = q->y1,
                                     .u0 = u_at(q, x),
                                     .v0 = q->v0,
                                     .u1 = u_at(q, xe),
                                     .v1 = q->v1};
        if (n == US_GPU_PORT_SPRITES_MAX) {
            us_gpu_port_sprites(batch, n);
            n = 0;
        }
    }
    if (n > 0u) {
        us_gpu_port_sprites(batch, n);
    }
}

void us_gpu_sprite(const us_gpu_rect_t *r, const us_gpu_rect_t *uv) {
    check_textured();
    if (empty(r)) {
        return;
    }
    const us_gpu_batch_t b = us_gpu_batch(1u);
    us_gpu_batch_set(&b, 0u, r, uv);
    us_gpu_batch_draw(&b, 0u, 1u);
}

us_gpu_batch_t us_gpu_batch(uint32_t room) {
    US_ASSERT(s.building != 0u && room > 0u);
    void *at = us_gpu_port_batch(room);
    US_ASSERT(at != NULL);
    return (us_gpu_batch_t){.at = at, .list = s.building, .room = room};
}

// The whole-pixel vertex holds unsigned texels of 16 bits (the GE's through mode; positions are signed).
static bool texels_ok(const us_gpu_rect_t *uv) {
    return uv->x0 >= 0 && uv->y0 >= 0 && uv->x1 >= 0 && uv->y1 >= 0;
}

void us_gpu_batch_set(const us_gpu_batch_t *b, uint32_t i, const us_gpu_rect_t *r, const us_gpu_rect_t *uv) {
    US_ASSERT(s.building != 0u && b->list == s.building && i < b->room);
    US_ASSERT(!empty(r) && texels_ok(uv));
    us_gpu_port_batch_set(b->at, i, r, uv);
}

void us_gpu_batch_put(const us_gpu_batch_t *b, const us_gpu_sprite_t *sprites, uint32_t n, const us_gpu_rect_t *uv) {
    US_ASSERT(s.building != 0u && b->list == s.building && texels_ok(uv));
    // the port checks every sprite's slot and pixels as it writes it (one pass over the sprites)
    US_ASSERT(us_gpu_port_batch_put(b->at, b->room, sprites, n, uv));
}

void us_gpu_batch_draw(const us_gpu_batch_t *b, uint32_t first, uint32_t count) {
    check_textured();
    US_ASSERT(b->list == s.building && first <= b->room && count <= b->room - first);
    if (count == 0u) {
        return;
    }
    texture_on();
    us_gpu_port_batch_draw(b->at, first, count);
}

void us_gpu_batch_draw_runs(const us_gpu_batch_t *b, const us_gpu_run_t *runs, uint32_t n) {
    check_textured();
    US_ASSERT(b->list == s.building);
    for (uint32_t i = 0; i < n; i++) {
        US_ASSERT(runs[i].count > 0u && runs[i].first <= b->room && runs[i].count <= b->room - runs[i].first);
    }
    if (n == 0u) {
        return;
    }
    texture_on();
    us_gpu_port_batch_runs(b->at, runs, n);
}

void us_gpu_sprite_fine(const us_gpu_quad_t *q, uint32_t strip_px) {
    sprites(q, strip_px);
}

void us_gpu_sprites_fine(const us_gpu_quad_t *quads, uint32_t count) {
    check_textured();
    // none empty and one port call's worth (a sway's runs): the quads go to the port as they are, not copied first
    uint32_t empty = count > US_GPU_PORT_SPRITES_MAX ? 1u : 0u;
    for (uint32_t i = 0; i < count && empty == 0u; i++) {
        empty = quads[i].x1 > quads[i].x0 && quads[i].y1 > quads[i].y0 ? 0u : 1u;
    }
    if (empty == 0u) {
        if (count > 0u) {
            texture_on();
            us_gpu_port_sprites(quads, count);
        }
        return;
    }
    us_gpu_quad_t batch[US_GPU_PORT_SPRITES_MAX];
    uint32_t n = 0;
    for (uint32_t i = 0; i < count; i++) {
        const us_gpu_quad_t *q = &quads[i];
        if (q->x1 > q->x0 && q->y1 > q->y0) {
            batch[n++] = *q;
        }
        if (n == US_GPU_PORT_SPRITES_MAX || (n > 0u && i + 1u == count)) {
            texture_on();
            us_gpu_port_sprites(batch, n);
            n = 0;
        }
    }
}

// a / d rounded to the nearest (halves away from zero), d not zero.
static int64_t round_div(int64_t a, int64_t d) {
    if (d < 0) {
        a = -a;
        d = -d;
    }
    return a >= 0 ? (2 * a + d) / (2 * d) : -((-2 * a + d) / (2 * d));
}

static int32_t corner_at(const us_gpu_vertex_t *p, uint32_t axis) {
    return axis == 0u ? p->x : p->y;
}

// Whether corner p lies on the kept side of the edge where coordinate `axis` equals `at` (`low`: at or above it).
static bool kept(const us_gpu_vertex_t *p, uint32_t axis, int32_t at, bool low) {
    return low ? corner_at(p, axis) >= at : corner_at(p, axis) <= at;
}

// The point of segment a-b (on the edge's two sides) where coordinate `axis` equals `at`: the other position and the
// texture coordinate interpolated along it, rounded to the nearest sixteenth (exact for the affine map up to that).
static us_gpu_vertex_t cut_at(const us_gpu_vertex_t *a, const us_gpu_vertex_t *b, uint32_t axis, int32_t at) {
    const int64_t num = (int64_t)at - corner_at(a, axis);
    const int64_t den = (int64_t)corner_at(b, axis) - corner_at(a, axis);
    const int32_t x = axis == 0u ? at : a->x + (int32_t)round_div(num * ((int64_t)b->x - a->x), den);
    const int32_t y = axis == 1u ? at : a->y + (int32_t)round_div(num * ((int64_t)b->y - a->y), den);
    return (us_gpu_vertex_t){.x = x,
                             .y = y,
                             .u = a->u + (int32_t)round_div(num * ((int64_t)b->u - a->u), den),
                             .v = a->v + (int32_t)round_div(num * ((int64_t)b->v - a->v), den)};
}

// The convex polygon `in` (n corners) cut at one edge of the target into `out`: its corner count (at most n + 1).
static uint32_t cut_edge(const us_gpu_vertex_t *in, uint32_t n, us_gpu_vertex_t *out, uint32_t axis, int32_t at,
                         bool low) {
    uint32_t m = 0;
    for (uint32_t i = 0; i < n; i++) {
        const us_gpu_vertex_t *cur = &in[i];
        const us_gpu_vertex_t *prev = &in[(i + n - 1u) % n];
        const bool cur_in = kept(cur, axis, at, low);
        if (cur_in != kept(prev, axis, at, low)) {
            out[m++] = cut_at(prev, cur, axis, at);
        }
        if (cur_in) {
            out[m++] = *cur;
        }
    }
    return m;
}

void us_gpu_quad4(const us_gpu_vertex_t v[4]) {
    check_textured();
    // a parallelogram up to the rounding of its corners to sixteenths: one affine map holds on both triangles
    const int32_t dx = v[0].x + v[2].x - v[1].x - v[3].x;
    const int32_t dy = v[0].y + v[2].y - v[1].y - v[3].y;
    const int32_t du = v[0].u + v[2].u - v[1].u - v[3].u;
    const int32_t dv = v[0].v + v[2].v - v[1].v - v[3].v;
    US_ASSERT(dx >= -2 && dx <= 2 && dy >= -2 && dy <= 2 && du >= -2 && du <= 2 && dv >= -2 && dv <= 2);
    us_gpu_vertex_t a[US_GPU_FAN_MAX];
    us_gpu_vertex_t b[US_GPU_FAN_MAX];
    for (uint32_t i = 0; i < 4u; i++) {
        a[i] = v[i];
    }
    const int32_t w = (int32_t)s.target.w * US_GPU_SUB;
    const int32_t h = (int32_t)s.target.h * US_GPU_SUB;
    uint32_t n = cut_edge(a, 4u, b, 0u, 0, true);
    n = cut_edge(b, n, a, 0u, w, false);
    n = cut_edge(a, n, b, 1u, 0, true);
    n = cut_edge(b, n, a, 1u, h, false);
    if (n < 3u) {
        return;
    }
    texture_on();
    us_gpu_port_fan(a, n);
}

void *us_gpu_list_memory(uint32_t bytes) {
    US_ASSERT(s.building != 0u && bytes > 0u && bytes % GE_ALIGN == 0u && s.mem_count < LIST_MEMORY_MAX);
    uint8_t *p = us_gpu_port_list_memory(bytes);
    US_ASSERT(p != NULL && (uintptr_t)p % US_DMA_ALIGN == 0u);
    s.mem[s.mem_count] = p;
    s.mem_bytes[s.mem_count] = bytes;
    s.mem_count++;
    return p;
}

// Whether [p, p + bytes) lies in list memory us_gpu_list_memory handed out in the list being built.
static bool in_list_memory(const void *p, uint32_t bytes) {
    const uintptr_t a = (uintptr_t)p;
    for (uint32_t i = 0; i < s.mem_count; i++) {
        const uintptr_t m = (uintptr_t)s.mem[i];
        if (a >= m && a - m <= s.mem_bytes[i] && bytes <= s.mem_bytes[i] - (a - m)) {
            return true;
        }
    }
    return false;
}

void us_gpu_clut(const void *entries, us_gpu_clut_format_t format, uint32_t count, uint32_t shift) {
    US_ASSERT(s.building != 0u);
    US_ASSERT(format == US_GPU_CLUT_5650 || format == US_GPU_CLUT_8888);
    US_ASSERT(count == US_GPU_CLUT_ENTRIES || count == US_GPU_CLUT_ENTRIES_T4);
    const uint32_t bytes = count * (format == US_GPU_CLUT_5650 ? 2u : 4u);
    US_ASSERT((uintptr_t)entries % GE_ALIGN == 0u && in_list_memory(entries, bytes));
    // a shift picks a byte of a T32 texel, which only a whole palette indexes
    US_ASSERT(shift % 8u == 0u && shift <= 24u && (shift == 0u || count == US_GPU_CLUT_ENTRIES));
    us_gpu_port_clut(entries, format, count, shift);
    s.clut_entries = count;
}

static bool factor_ok(us_gpu_factor_t f) {
    return f <= US_GPU_FACTOR_ONE_MINUS_DST_ALPHA || f == US_GPU_FACTOR_FIX;
}

void us_gpu_blend(const us_gpu_blend_t *blend) {
    US_ASSERT(s.building != 0u);
    if (blend == NULL) {
        us_gpu_port_set(US_GPU_PORT_CAP_BLEND, false);
        return;
    }
    US_ASSERT(blend->op == US_GPU_BLEND_ADD || blend->op == US_GPU_BLEND_SUBTRACT ||
              blend->op == US_GPU_BLEND_REVERSE_SUBTRACT);
    US_ASSERT(factor_ok(blend->src) && factor_ok(blend->dst));
    US_ASSERT(blend->src_fix <= 0x00FFFFFFu && blend->dst_fix <= 0x00FFFFFFu);
    us_gpu_port_blend_func(blend);
    us_gpu_port_set(US_GPU_PORT_CAP_BLEND, true);
}

void us_gpu_logic(us_gpu_logic_t op) {
    US_ASSERT(s.building != 0u && (op == US_GPU_LOGIC_OFF || op == US_GPU_LOGIC_XOR));
    if (op != US_GPU_LOGIC_OFF) {
        us_gpu_port_logic_op(op);
    }
    us_gpu_port_set(US_GPU_PORT_CAP_LOGIC_OP, op != US_GPU_LOGIC_OFF);
}

void us_gpu_modulate(uint32_t abgr) {
    US_ASSERT(s.building != 0u);
    us_gpu_port_modulate(abgr);
}

void us_gpu_tex_add(uint32_t abgr) {
    US_ASSERT(s.building != 0u);
    us_gpu_port_tex_add(abgr);
}

void us_gpu_copy(const us_gpu_surface_t *src, const us_gpu_rect_t *r, const us_gpu_surface_t *dst, uint32_t dx,
                 uint32_t dy) {
    US_ASSERT(s.building != 0u);
    check_surface(src);
    check_surface(dst);
    US_ASSERT(r->x0 >= 0 && r->y0 >= 0 && !empty(r));
    const uint32_t x0 = (uint32_t)r->x0;
    const uint32_t y0 = (uint32_t)r->y0;
    const uint32_t w = (uint32_t)(r->x1 - r->x0);
    const uint32_t h = (uint32_t)(r->y1 - r->y0);
    US_ASSERT(x0 + w <= src->w && y0 + h <= src->h);
    US_ASSERT(dx <= dst->w && w <= dst->w - dx && dy <= dst->h && h <= dst->h - dy);
    us_gpu_port_copy(src, x0, y0, w, h, dst, dx, dy);
    s.copies |= 1u << (5u * us_gpu_region(src->offset) + us_gpu_region(dst->offset));
}

void us_gpu_debug_text(const char *text) {
    // the fatal path: whatever the GE still runs finishes first, so it cannot draw over the text; a list being
    // built is never handed over
    if (s.started) {
        wait_completed();
        s.building = 0u;
    }
    us_gpu_port_debug_text(US_VRAM_FB0_OFFSET, text);
    s.shown = US_VRAM_FB0_OFFSET;
}
