// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// gpu on macOS (gpu_port.h; ADR-0063, T-RENDER-REC): records every call instead of drawing, models the GE as
// far as the rules need it (a list handed over is in flight until a wait; its size is the sum of the bytes each
// call adds on the PSP, US_BUDGET_GPU_PORT_BYTES_*; VRAM content is written by targets and copies and read
// by sprites and copies), models the display (the frame buffer asked for scanned out from the next vblank, or a
// vblank later with a late latch) and the GE drawing the frame buffer it scans out, counts virtual vblanks, and
// offers a 2 MiB VRAM the tests read and write. Its switches and records are gpu_host.h's.

#include "gpu/host/gpu_host.h"

#include <stdbool.h>
#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu_port.h"

#define EVENTS_MAX    32768u
#define WRITTEN_MAX   64u
#define KEPT_MAX      4u
#define IN_FLIGHT_MAX 4u
// The display-list memory one list may hand out (us_gpu_port_list_memory): gpu.c's spans at a palette each.
#define LIST_MEMORY_BYTES 65536u
// The batch slots one list may reserve (us_gpu_port_batch): more than a display list of whole-pixel sprites holds.
#define BATCH_SLOTS 16384u

// A range of VRAM bytes [begin, end).
typedef struct span_t {
    uint64_t begin;
    uint64_t end;
} span_t;

static US_ALIGNED(64) uint8_t s_vram[US_VRAM_TOTAL_BYTES];
static US_ALIGNED(64) uint8_t s_list_memory[LIST_MEMORY_BYTES];
static us_gpu_host_event_t s_events[EVENTS_MAX];
// The batches' slots (a batch's vertices on the host: its sprites in sixteenths) and whether each was written.
static us_gpu_quad_t s_batch[BATCH_SLOTS];
static bool s_batch_set[BATCH_SLOTS];

typedef struct host_t {
    uint32_t count;
    uint32_t list_first; // the first event of the list being built
    int32_t fail[US_GPU_HOST_CALLS];
    uint32_t vcount;
    uint32_t extra;
    uint32_t edram;
    span_t kept[KEPT_MAX];
    uint32_t kept_count;
    span_t written[WRITTEN_MAX]; // merged, in the list being built
    uint32_t written_count;
    us_gpu_surface_t target;
    int32_t clip_y0; // the scissor's rows [clip_y0, clip_y1) of the target
    int32_t clip_y1;
    bool tex_in_vram; // the texture set last is in VRAM
    bool tex_linear;  // and sampled bilinearly
    uint32_t tex_offset;
    uint32_t tex_stride;
    uint32_t tex_bits; // the bits of one of its texels
    const void *in_flight[IN_FLIGHT_MAX];
    uint32_t in_flight_fb[IN_FLIGHT_MAX]; // the frame buffer each list in flight draws
    uint32_t in_flight_count;
    uint32_t building_fb; // the frame buffer the list started last draws
    // the display: the frame buffer it scans out, the one asked for since the last vblank, and with a late latch the
    // one asked for before it, which the next vblank applies
    uint32_t disp_current;
    uint32_t disp_asked;
    uint32_t disp_late;
    bool disp_due;
    bool disp_late_due;
    bool latch_late;
    uint32_t scan_hazards;
    uint32_t stale;
    uint32_t overwrites;
    uint32_t self_reads;
    uint32_t list_memory_used; // bytes of s_list_memory handed out in the list being built
    uint32_t batch_used;       // slots of s_batch reserved in the list being built
    uint32_t list_bytes;       // the bytes the PSP's list being built would hold (gpu_port.h's sizes)
    uint32_t list_cap;         // the size of the list being built
} host_t;

// The boot state: the eDRAM the map needs, and a list's size for calls made before the next list starts.
#define HOST_BOOT ((host_t){.edram = US_VRAM_TOTAL_BYTES, .list_cap = US_BUDGET_GPU_DISPLAY_LIST_BYTES})

static host_t s = HOST_BOOT;

// ---- the switches and records (gpu_host.h) ---------------------------------------------------------

void us_gpu_host_reset(void) {
    s = HOST_BOOT;
}

const us_gpu_host_event_t *us_gpu_host_events(uint32_t *count) {
    *count = s.count;
    return s_events;
}

void us_gpu_host_forget(void) {
    s.count = 0u;
    s.list_first = 0u;
}

void us_gpu_host_fail(us_gpu_host_call_t call, int32_t code) {
    if (call < US_GPU_HOST_CALLS) {
        s.fail[call] = code;
    }
}

void us_gpu_host_overrun(uint32_t extra) {
    s.extra = extra;
}

void us_gpu_host_set_edram(uint32_t bytes) {
    s.edram = bytes;
}

void us_gpu_host_keep(uint32_t offset, uint32_t bytes) {
    US_ASSERT(s.kept_count < KEPT_MAX);
    s.kept[s.kept_count++] = (span_t){.begin = offset, .end = (uint64_t)offset + bytes};
}

uint32_t us_gpu_host_stale_reads(void) {
    return s.stale;
}

uint32_t us_gpu_host_list_overwrites(void) {
    return s.overwrites;
}

uint32_t us_gpu_host_self_reads(void) {
    return s.self_reads;
}

void us_gpu_host_latch_late(bool late) {
    s.latch_late = late;
}

uint32_t us_gpu_host_scan_hazards(void) {
    return s.scan_hazards;
}

uint8_t *us_gpu_host_vram(void) {
    return s_vram;
}

uint32_t us_gpu_host_list_bytes(void) {
    return s.list_bytes;
}

// ---- the model -------------------------------------------------------------------------------------

static us_gpu_host_event_t *record(us_gpu_host_kind_t kind) {
    US_ASSERT(s.count < EVENTS_MAX);
    us_gpu_host_event_t *e = &s_events[s.count++];
    *e = (us_gpu_host_event_t){.kind = kind};
    return e;
}

// A call that adds `bytes` to the PSP's list being built, which must have room for them and its finish (the PSP
// port's check before every call).
static void list_add(uint32_t bytes) {
    US_ASSERT((uint64_t)s.list_bytes + bytes + US_BUDGET_GPU_PORT_BYTES_FINISH <= s.list_cap);
    s.list_bytes += bytes;
}

static us_gpu_surface_t screen(uint32_t fb) {
    return (us_gpu_surface_t){
        .offset = fb, .stride_px = US_VRAM_STRIDE_PX, .w = US_VRAM_SCREEN_W, .h = US_VRAM_SCREEN_H};
}

// The bytes of rows [y0, y1) of a surface at `offset` with `stride` pixels per row (whole rows: the model
// does not track columns), clamped to rows [0, rows).
static span_t rows(uint32_t offset, uint32_t stride, int32_t y0, int32_t y1, uint32_t rows_max) {
    const int64_t top = y0 < 0 ? 0 : y0;
    const int64_t bottom = y1 > (int64_t)rows_max ? (int64_t)rows_max : y1;
    const uint64_t row = (uint64_t)stride * US_VRAM_PIXEL_BYTES;
    if (bottom <= top) {
        return (span_t){.begin = offset, .end = offset};
    }
    return (span_t){.begin = offset + (uint64_t)top * row, .end = offset + (uint64_t)bottom * row};
}

// Adds `w` to the written spans of the list, merging every span it touches.
static void wrote(span_t w) {
    if (w.end <= w.begin) {
        return;
    }
    uint32_t keep = 0;
    for (uint32_t i = 0; i < s.written_count; i++) {
        const span_t o = s.written[i];
        if (o.end < w.begin || w.end < o.begin) {
            s.written[keep++] = o;
        } else {
            w.begin = o.begin < w.begin ? o.begin : w.begin;
            w.end = o.end > w.end ? o.end : w.end;
        }
    }
    US_ASSERT(keep < WRITTEN_MAX);
    s.written[keep] = w;
    s.written_count = keep + 1u;
}

static bool within(span_t r, const span_t *spans, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        if (spans[i].begin <= r.begin && r.end <= spans[i].end) {
            return true;
        }
    }
    return false;
}

// A read of VRAM: content this list wrote before it, or content kept across frames (INV-GPU-8).
static void read_vram(span_t r) {
    if (r.end > r.begin && !within(r, s.written, s.written_count) && !within(r, s.kept, s.kept_count)) {
        s.stale++;
    }
}

// The target's rows [y0, y1) a draw writes, within the scissor's.
static span_t drawn_rows(int32_t y0, int32_t y1) {
    return rows(s.target.offset, s.target.stride_px, y0 > s.clip_y0 ? y0 : s.clip_y0, y1 < s.clip_y1 ? y1 : s.clip_y1,
                s.target.h);
}

static void new_target(const us_gpu_surface_t *surface) {
    s.target = *surface;
    s.clip_y0 = 0;
    s.clip_y1 = (int32_t)surface->h;
}

static void new_list(uint32_t fb) {
    s.written_count = 0u;
    const us_gpu_surface_t fbs = screen(fb);
    new_target(&fbs);
    s.tex_in_vram = false;
    s.list_first = s.count;
    s.list_memory_used = 0u;
    s.batch_used = 0u;
    s.list_bytes = 0u;
}

// The whole rows from a coordinate in sixteenths down to the one past another (a sprite covers the pixel
// rows whose centres it covers; its texels are read from the rows its v range touches).
static int32_t row_floor(int32_t c) {
    return c >= 0 ? c / US_GPU_SUB : -((-c + US_GPU_SUB - 1) / US_GPU_SUB);
}

static int32_t row_ceil(int32_t c) {
    return -row_floor(-c);
}

static bool overlap(span_t a, span_t b) {
    return a.begin < b.end && b.begin < a.end;
}

// The bytes of `texels` texels of the texture set last (whole bytes: a T4 texel's byte holds its neighbour).
static uint64_t texel_bytes(uint64_t texels) {
    return (texels * s.tex_bits + 7u) / 8u;
}

// The bytes of the bound VRAM texture a sprite reads: from its first texel row to the last texel of its last
// row (one column more for a bilinear neighbour), so a texture that starts inside a surface's row ends inside
// that surface.
static span_t texel_span(const us_gpu_quad_t *q) {
    const int32_t v_lo = row_floor(q->v0 < q->v1 ? q->v0 : q->v1);
    const int32_t v_hi = row_ceil(q->v0 < q->v1 ? q->v1 : q->v0);
    const int32_t u_hi = row_ceil(q->u0 < q->u1 ? q->u1 : q->u0) + (s.tex_linear ? 1 : 0);
    const int64_t top = v_lo < 0 ? 0 : v_lo;
    const int64_t columns = u_hi < 1 ? 1 : (u_hi > (int32_t)s.tex_stride ? (int32_t)s.tex_stride : u_hi);
    const uint64_t row = texel_bytes(s.tex_stride);
    if (v_hi <= top) {
        return (span_t){.begin = s.tex_offset, .end = s.tex_offset};
    }
    return (span_t){.begin = s.tex_offset + (uint64_t)top * row,
                    .end = s.tex_offset + (uint64_t)(v_hi - 1) * row + texel_bytes((uint64_t)columns)};
}

// ---- the platform (gpu_port.h) ---------------------------------------------------------------------

int32_t us_gpu_port_init_begin(void *scratch, uint32_t scratch_bytes, uint32_t fb_draw, uint32_t fb_shown) {
    if (s.fail[US_GPU_HOST_CALL_INIT] != 0) {
        return s.fail[US_GPU_HOST_CALL_INIT];
    }
    us_gpu_host_event_t *e = record(US_GPU_HOST_INIT);
    e->ptr = scratch;
    e->a = fb_draw;
    e->b = fb_shown;
    new_list(fb_draw);
    s.list_cap = scratch_bytes;
    s.disp_current = fb_shown; // the init list's end turns the display on showing it
    return 0;
}

int32_t us_gpu_port_init_end(void) {
    (void)record(US_GPU_HOST_INIT_END);
    return 0;
}

uint32_t us_gpu_port_edram_bytes(void) {
    return s.edram;
}

int32_t us_gpu_port_list_start(void *list, uint32_t bytes, uint32_t fb) {
    if (s.fail[US_GPU_HOST_CALL_LIST_START] != 0) {
        return s.fail[US_GPU_HOST_CALL_LIST_START];
    }
    for (uint32_t i = 0; i < s.in_flight_count; i++) {
        if (s.in_flight[i] == list) {
            s.overwrites++;
        }
    }
    us_gpu_host_event_t *e = record(US_GPU_HOST_LIST_START);
    e->ptr = list;
    e->a = bytes;
    e->b = fb;
    new_list(fb);
    list_add(US_BUDGET_GPU_PORT_BYTES_LIST_START);
    s.list_cap = bytes;
    s.building_fb = fb;
    return 0;
}

int32_t us_gpu_port_list_finish(void) {
    list_add(US_BUDGET_GPU_PORT_BYTES_FINISH);
    us_gpu_host_event_t *e = record(US_GPU_HOST_LIST_FINISH);
    e->a = s.list_bytes;
    return (int32_t)s.list_bytes;
}

int32_t us_gpu_port_list_kick(const void *list) {
    if (s.fail[US_GPU_HOST_CALL_KICK] != 0) {
        return s.fail[US_GPU_HOST_CALL_KICK];
    }
    US_ASSERT(s.in_flight_count < IN_FLIGHT_MAX);
    // the list handed over is the one started last; the GE starts drawing its frame buffer now
    s.scan_hazards += s.building_fb == s.disp_current ? 1u : 0u;
    s.in_flight_fb[s.in_flight_count] = s.building_fb;
    s.in_flight[s.in_flight_count++] = list;
    record(US_GPU_HOST_KICK)->ptr = list;
    return 0;
}

int32_t us_gpu_port_wait_idle(void) {
    if (s.fail[US_GPU_HOST_CALL_WAIT_IDLE] != 0) {
        return s.fail[US_GPU_HOST_CALL_WAIT_IDLE];
    }
    s.in_flight_count = 0u;
    (void)record(US_GPU_HOST_WAIT_IDLE);
    return 0;
}

int32_t us_gpu_port_display(uint32_t fb) {
    if (s.fail[US_GPU_HOST_CALL_DISPLAY] != 0) {
        return s.fail[US_GPU_HOST_CALL_DISPLAY];
    }
    record(US_GPU_HOST_DISPLAY)->a = fb;
    s.disp_asked = fb;
    s.disp_due = true;
    return 0;
}

int32_t us_gpu_port_wait_vblank(void) {
    if (s.fail[US_GPU_HOST_CALL_VBLANK] != 0) {
        return s.fail[US_GPU_HOST_CALL_VBLANK];
    }
    s.vcount += 1u + s.extra;
    s.extra = 0u;
    record(US_GPU_HOST_VBLANK)->a = s.vcount;
    // the display takes the frame buffer asked for at this vblank, or with a late latch the one asked for before it
    if (s.latch_late) {
        s.disp_current = s.disp_late_due ? s.disp_late : s.disp_current;
        s.disp_late = s.disp_asked;
        s.disp_late_due = s.disp_due;
    } else if (s.disp_due) {
        s.disp_current = s.disp_asked;
    }
    s.disp_due = false;
    // from here it scans out disp_current: a list still in flight that draws it draws the frame on screen
    for (uint32_t i = 0; i < s.in_flight_count; i++) {
        s.scan_hazards += s.in_flight_fb[i] == s.disp_current ? 1u : 0u;
    }
    return 0;
}

uint32_t us_gpu_port_vblank_count(void) {
    return s.vcount;
}

uint32_t us_gpu_port_display_now(bool next) {
    if (!next) {
        return s.disp_current;
    }
    // the frame buffer the next vblank applies: a late latch's waiting one, else one asked for since this vblank
    if (s.latch_late && s.disp_late_due) {
        return s.disp_late;
    }
    return s.disp_due ? s.disp_asked : s.disp_current;
}

uint32_t us_gpu_port_scanline(void) {
    return 0u; // no beam on the host
}

void us_gpu_port_set(us_gpu_port_cap_t cap, bool on) {
    list_add(cap == US_GPU_PORT_CAP_SCISSOR_TEST ? US_BUDGET_GPU_PORT_BYTES_SET_SCISSOR : US_BUDGET_GPU_PORT_BYTES_SET);
    us_gpu_host_event_t *e = record(US_GPU_HOST_SET);
    e->a = (uint32_t)cap;
    e->b = on ? 1u : 0u;
}

void us_gpu_port_target(const us_gpu_surface_t *surface) {
    list_add(US_BUDGET_GPU_PORT_BYTES_TARGET);
    record(US_GPU_HOST_TARGET)->surface = *surface;
    new_target(surface);
}

void us_gpu_port_scissor(const us_gpu_rect_t *r) {
    list_add(US_BUDGET_GPU_PORT_BYTES_SCISSOR);
    record(US_GPU_HOST_SCISSOR)->r = *r;
    s.clip_y0 = r->y0;
    s.clip_y1 = r->y1;
}

void us_gpu_port_target_alias16(const us_gpu_surface_t *surface) {
    list_add(US_BUDGET_GPU_PORT_BYTES_ALIAS16);
    record(US_GPU_HOST_ALIAS16)->surface = *surface;
    new_target(surface); // the same bytes, two 16-bit pixels per 8888 pixel
}

void *us_gpu_port_list_memory(uint32_t bytes) {
    list_add(US_GPU_PORT_BYTES_LIST_MEMORY(bytes));
    const uint32_t at = (s.list_memory_used + 63u) & ~63u;
    US_ASSERT(at <= LIST_MEMORY_BYTES && bytes <= LIST_MEMORY_BYTES - at);
    s.list_memory_used = at + bytes;
    us_gpu_host_event_t *e = record(US_GPU_HOST_LIST_MEMORY);
    e->ptr = s_list_memory + at;
    e->a = bytes;
    return s_list_memory + at;
}

void us_gpu_port_clut(const void *entries, us_gpu_clut_format_t format, uint32_t count, uint32_t shift) {
    list_add(US_BUDGET_GPU_PORT_BYTES_CLUT);
    us_gpu_host_event_t *e = record(US_GPU_HOST_CLUT);
    e->ptr = entries;
    e->a = (uint32_t)format;
    e->b = shift;
    e->c = count;
}

void us_gpu_port_blend_func(const us_gpu_blend_t *blend) {
    list_add(US_BUDGET_GPU_PORT_BYTES_BLEND);
    record(US_GPU_HOST_BLEND)->blend = *blend;
}

void us_gpu_port_logic_op(us_gpu_logic_t op) {
    list_add(US_BUDGET_GPU_PORT_BYTES_LOGIC);
    record(US_GPU_HOST_LOGIC)->a = (uint32_t)op;
}

void us_gpu_port_modulate(uint32_t abgr) {
    list_add(US_BUDGET_GPU_PORT_BYTES_MODULATE);
    record(US_GPU_HOST_MODULATE)->a = abgr;
}

void us_gpu_port_tex_add(uint32_t abgr) {
    list_add(US_BUDGET_GPU_PORT_BYTES_TEX_ADD);
    record(US_GPU_HOST_TEX_ADD)->a = abgr;
}

void us_gpu_port_clear(uint32_t abgr) {
    list_add(US_BUDGET_GPU_PORT_BYTES_CLEAR);
    record(US_GPU_HOST_CLEAR)->a = abgr;
    wrote(rows(s.target.offset, s.target.stride_px, 0, (int32_t)s.target.h, s.target.h));
}

void us_gpu_port_fill(const us_gpu_rect_t *r, uint32_t abgr) {
    list_add(US_BUDGET_GPU_PORT_BYTES_FILL);
    us_gpu_host_event_t *e = record(US_GPU_HOST_FILL);
    e->r = *r;
    e->a = abgr;
    wrote(drawn_rows(r->y0, r->y1));
}

void us_gpu_port_tex(const us_gpu_tex_t *tex, const void *addr) {
    list_add(US_BUDGET_GPU_PORT_BYTES_TEX);
    us_gpu_host_event_t *e = record(US_GPU_HOST_TEX);
    e->ptr = addr;
    e->tex = *tex;
    const uintptr_t p = (uintptr_t)addr;
    const uintptr_t base = (uintptr_t)s_vram;
    s.tex_in_vram = p >= base && p < base + sizeof s_vram;
    s.tex_offset = s.tex_in_vram ? (uint32_t)(p - base) : 0u;
    s.tex_stride = tex->stride_px;
    s.tex_linear = tex->linear;
    s.tex_bits = tex->format == US_GPU_FORMAT_T8 ? 8u : (tex->format == US_GPU_FORMAT_T4 ? 4u : 32u);
}

void us_gpu_port_tex_sync(void) {
    list_add(US_BUDGET_GPU_PORT_BYTES_TEX_SYNC);
    (void)record(US_GPU_HOST_TEX_SYNC);
}

void us_gpu_port_tex_flush(void) {
    list_add(US_BUDGET_GPU_PORT_BYTES_TEX_FLUSH);
    (void)record(US_GPU_HOST_TEX_FLUSH);
}

// Records the sprites of one draw call (one vertex array): each sprite's event with its index in the call and the
// call's count, the VRAM texels it reads and the target rows it writes.
static void draw_sprites(const us_gpu_quad_t *quads, uint32_t count) {
    const span_t target = rows(s.target.offset, s.target.stride_px, 0, (int32_t)s.target.h, s.target.h);
    for (uint32_t i = 0; i < count; i++) {
        const us_gpu_quad_t *q = &quads[i];
        us_gpu_host_event_t *e = record(US_GPU_HOST_SPRITE);
        e->q = *q;
        e->a = i;
        e->b = count;
        if (s.tex_in_vram) {
            const span_t texels = texel_span(q);
            read_vram(texels);
            s.self_reads += overlap(texels, target) ? 1u : 0u;
        }
        wrote(drawn_rows(row_floor(q->y0), row_ceil(q->y1)));
    }
}

// Whether every coordinate of the quads is whole and fits the 16-bit vertex (texels unsigned): the PSP port's
// choice of whole-pixel vertices, which decides the list bytes.
static bool whole(const us_gpu_quad_t *q, uint32_t count) {
    for (uint32_t i = 0; i < count; i++) {
        const int32_t c[8] = {q[i].x0, q[i].y0, q[i].x1, q[i].y1, q[i].u0, q[i].v0, q[i].u1, q[i].v1};
        for (uint32_t k = 0; k < 8u; k++) {
            const int32_t lo = k < 4u ? INT16_MIN * US_GPU_SUB : 0;
            if (c[k] % US_GPU_SUB != 0 || c[k] < lo || c[k] > INT16_MAX * US_GPU_SUB) {
                return false;
            }
        }
    }
    return true;
}

void us_gpu_port_sprites(const us_gpu_quad_t *quads, uint32_t count) {
    US_ASSERT(count > 0u && count <= US_GPU_PORT_SPRITES_MAX);
    const uint32_t vertices =
        whole(quads, count) ? US_BUDGET_GPU_PORT_BYTES_SPRITE : US_BUDGET_GPU_PORT_BYTES_SPRITE_FINE;
    list_add(US_BUDGET_GPU_PORT_BYTES_JUMP + US_BUDGET_GPU_PORT_BYTES_DRAW + count * vertices);
    draw_sprites(quads, count);
}

void us_gpu_port_fan(const us_gpu_vertex_t *v, uint32_t count) {
    US_ASSERT(count >= 3u && count <= US_GPU_FAN_MAX);
    list_add(US_GPU_PORT_BYTES_FAN(count));
    us_gpu_host_event_t *e = record(US_GPU_HOST_FAN);
    e->c = count;
    // the bounding box of the corners and of their texture coordinates, as a sprite's quad, for the VRAM model
    us_gpu_quad_t box = {
        .x0 = v[0].x, .y0 = v[0].y, .x1 = v[0].x, .y1 = v[0].y, .u0 = v[0].u, .v0 = v[0].v, .u1 = v[0].u, .v1 = v[0].v};
    for (uint32_t i = 0; i < count; i++) {
        US_ASSERT(v[i].x >= 0 && v[i].y >= 0 && v[i].x <= (int32_t)s.target.w * US_GPU_SUB &&
                  v[i].y <= (int32_t)s.target.h * US_GPU_SUB);
        e->fan[i] = v[i];
        box.x0 = v[i].x < box.x0 ? v[i].x : box.x0;
        box.y0 = v[i].y < box.y0 ? v[i].y : box.y0;
        box.x1 = v[i].x > box.x1 ? v[i].x : box.x1;
        box.y1 = v[i].y > box.y1 ? v[i].y : box.y1;
        box.u0 = v[i].u < box.u0 ? v[i].u : box.u0;
        box.v0 = v[i].v < box.v0 ? v[i].v : box.v0;
        box.u1 = v[i].u > box.u1 ? v[i].u : box.u1;
        box.v1 = v[i].v > box.v1 ? v[i].v : box.v1;
    }
    if (s.tex_in_vram) {
        const span_t texels = texel_span(&box);
        read_vram(texels);
        s.self_reads +=
            overlap(texels, rows(s.target.offset, s.target.stride_px, 0, (int32_t)s.target.h, s.target.h)) ? 1u : 0u;
    }
    wrote(drawn_rows(row_floor(box.y0), row_ceil(box.y1)));
}

void *us_gpu_port_batch(uint32_t count) {
    list_add(US_GPU_PORT_BYTES_BATCH(count));
    US_ASSERT(count <= BATCH_SLOTS - s.batch_used);
    us_gpu_quad_t *at = &s_batch[s.batch_used];
    for (uint32_t i = 0; i < count; i++) {
        s_batch_set[s.batch_used + i] = false;
    }
    s.batch_used += count;
    return at;
}

void us_gpu_port_batch_set(void *at, uint32_t i, const us_gpu_rect_t *r, const us_gpu_rect_t *uv) {
    us_gpu_quad_t *q = (us_gpu_quad_t *)at + i;
    US_ASSERT(q >= s_batch && q < s_batch + s.batch_used);
    *q = (us_gpu_quad_t){.x0 = r->x0 * US_GPU_SUB,
                         .y0 = r->y0 * US_GPU_SUB,
                         .x1 = r->x1 * US_GPU_SUB,
                         .y1 = r->y1 * US_GPU_SUB,
                         .u0 = uv->x0 * US_GPU_SUB,
                         .v0 = uv->y0 * US_GPU_SUB,
                         .u1 = uv->x1 * US_GPU_SUB,
                         .v1 = uv->y1 * US_GPU_SUB};
    s_batch_set[q - s_batch] = true;
}

bool us_gpu_port_batch_put(void *at, uint32_t room, const us_gpu_sprite_t *sprites, uint32_t n,
                           const us_gpu_rect_t *uv) {
    bool ok = true;
    for (uint32_t i = 0; i < n; i++) {
        const us_gpu_sprite_t *sp = &sprites[i];
        const bool fits = sp->slot < room;
        ok = ok && fits && sp->r.x1 > sp->r.x0 && sp->r.y1 > sp->r.y0;
        if (fits) {
            us_gpu_port_batch_set(at, sp->slot, &sp->r, uv);
        }
    }
    return ok;
}

void us_gpu_port_batch_draw(const void *at, uint32_t first, uint32_t count) {
    list_add(US_BUDGET_GPU_PORT_BYTES_DRAW);
    const us_gpu_quad_t *q = (const us_gpu_quad_t *)at + first;
    US_ASSERT(q >= s_batch && count <= (uint32_t)(s_batch + s.batch_used - q));
    // a slot never written draws whatever the list memory held
    for (uint32_t i = 0; i < count; i++) {
        US_ASSERT(s_batch_set[q - s_batch + i]);
    }
    draw_sprites(q, count);
}

void us_gpu_port_batch_runs(const void *at, const us_gpu_run_t *runs, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        us_gpu_port_modulate(runs[i].abgr);
        us_gpu_port_batch_draw(at, runs[i].first, runs[i].count);
    }
}

void us_gpu_port_copy(const us_gpu_surface_t *src, uint32_t sx, uint32_t sy, uint32_t w, uint32_t h,
                      const us_gpu_surface_t *dst, uint32_t dx, uint32_t dy) {
    list_add(US_BUDGET_GPU_PORT_BYTES_COPY);
    us_gpu_host_event_t *e = record(US_GPU_HOST_COPY);
    e->surface = *src;
    e->r = (us_gpu_rect_t){.x0 = (int16_t)sx, .y0 = (int16_t)sy, .x1 = (int16_t)(sx + w), .y1 = (int16_t)(sy + h)};
    e->dst = *dst;
    e->a = dx;
    e->b = dy;
    read_vram(rows(src->offset, src->stride_px, (int32_t)sy, (int32_t)(sy + h), src->h));
    wrote(rows(dst->offset, dst->stride_px, (int32_t)dy, (int32_t)(dy + h), dst->h));
}

const void *us_gpu_port_vram_addr(uint32_t offset) {
    return s_vram + offset;
}

const void *us_gpu_port_vram_view(uint32_t offset) {
    return s_vram + offset;
}

void us_gpu_port_debug_text(uint32_t fb, const char *text) {
    (void)text;
    record(US_GPU_HOST_DEBUG_TEXT)->a = fb;
}
