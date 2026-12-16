// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the PSPSDK headers (BSD) and its samples samples/gu/blit/blit.c (the GE init sequence: draw and
// display buffers, offset, viewport, scissor) and samples/gu/doublelist/doublelist.c (two display lists:
// build one with GU_SEND, sync the other, swap, send); the vertex layouts, the raw region and scissor
// commands, the 16-bit alias and the texture-cache facts of our own Stage 0 bench (bench/src/ge.h, ge.c,
// gesuite.c, b_copy.c, measured on the PSP); written from them, no code copied.
// gpu on the firmware (gpu_port.h): sceGu builds the lists, sceGe and sceDisplay run and show them, and
// pspDebugScreen draws the last-resort text with the CPU.

#include <pspdebug.h>
#include <pspdisplay.h>
#include <pspge.h>
#include <pspgu.h>

#include "base/us_assert.h"
#include "gen/us_vram.h"
#include "gpu/gpu_port.h"

// The GE's drawing space is 4096 pixels wide and high; the screen sits at its centre (the samples' offset and
// viewport). Through-mode draws, which are all of ours, use screen coordinates.
#define GE_CENTRE 2048
// The uncached mirror of an address (bit 30): the CPU reads VRAM through it (C-MEM-2), as the Stage 0
// bench's VRAM_UNCACHED did on the PSP.
#define UNCACHED 0x40000000u
// The GE's drawing region and scissor commands, each a top-left then a bottom-right corner (y << 10 | x): the
// 16-bit alias is twice as wide as the display, which sceGu's own calls assume (register facts, as the Stage 0
// bench's ge.h sent them).
#define GE_CMD_REGION1  0x15
#define GE_CMD_REGION2  0x16
#define GE_CMD_SCISSOR1 0xD4
#define GE_CMD_SCISSOR2 0xD5

// Through-mode vertices (GU_TRANSFORM_2D: screen coordinates, no transform), the layouts the bench drew with.
typedef struct vtx_fill_t {
    uint32_t color; // 0xAABBGGRR
    int16_t x;
    int16_t y;
    int16_t z;
    int16_t pad; // the vertex is 4-aligned by its colour
} vtx_fill_t;
#define VTX_FILL (GU_COLOR_8888 | GU_VERTEX_16BIT | GU_TRANSFORM_2D)

typedef struct vtx_tex_t {
    uint16_t u;
    uint16_t v;
    int16_t x;
    int16_t y;
    int16_t z;
} vtx_tex_t;
#define VTX_TEX (GU_TEXTURE_16BIT | GU_VERTEX_16BIT | GU_TRANSFORM_2D)

// The same at sub-pixel and sub-texel positions (through mode takes float pixels and texels).
typedef struct vtx_texf_t {
    float u;
    float v;
    float x;
    float y;
    float z;
} vtx_texf_t;
#define VTX_TEXF (GU_TEXTURE_32BITF | GU_VERTEX_32BITF | GU_TRANSFORM_2D)

// gpu.h's palette formats, blend operations and logic operations as the GE numbers them.
static const int k_clut_psm[] = {[US_GPU_CLUT_5650] = GU_PSM_5650, [US_GPU_CLUT_8888] = GU_PSM_8888};
static const int k_blend_op[] = {[US_GPU_BLEND_ADD] = GU_ADD,
                                 [US_GPU_BLEND_SUBTRACT] = GU_SUBTRACT,
                                 [US_GPU_BLEND_REVERSE_SUBTRACT] = GU_REVERSE_SUBTRACT};
static const int k_tex_psm[] = {[US_GPU_FORMAT_8888] = GU_PSM_8888,
                                [US_GPU_FORMAT_T8] = GU_PSM_T8,
                                [US_GPU_FORMAT_T32] = GU_PSM_T32,
                                [US_GPU_FORMAT_T4] = GU_PSM_T4};

// The GE states of gpu_port.h's names.
static const int k_caps[US_GPU_PORT_CAP_COUNT] = {
    [US_GPU_PORT_CAP_ALPHA_TEST] = GU_ALPHA_TEST,
    [US_GPU_PORT_CAP_DEPTH_TEST] = GU_DEPTH_TEST,
    [US_GPU_PORT_CAP_SCISSOR_TEST] = GU_SCISSOR_TEST,
    [US_GPU_PORT_CAP_STENCIL_TEST] = GU_STENCIL_TEST,
    [US_GPU_PORT_CAP_BLEND] = GU_BLEND,
    [US_GPU_PORT_CAP_CULL_FACE] = GU_CULL_FACE,
    [US_GPU_PORT_CAP_DITHER] = GU_DITHER,
    [US_GPU_PORT_CAP_FOG] = GU_FOG,
    [US_GPU_PORT_CAP_TEXTURE] = GU_TEXTURE_2D,
    [US_GPU_PORT_CAP_LIGHTING] = GU_LIGHTING,
    [US_GPU_PORT_CAP_COLOR_TEST] = GU_COLOR_TEST,
    [US_GPU_PORT_CAP_LOGIC_OP] = GU_COLOR_LOGIC_OP,
};

static struct {
    uint32_t list_bytes; // the size of the list being built
} s;

// The bytes of the list being built so far.
static uint32_t used(void) {
    const int u = sceGuCheckList();
    US_ASSERT(u >= 0);
    return (uint32_t)u;
}

// sceGu writes a list without a bound: every call checks first that the bytes it adds at most (gpu_port.h's
// US_BUDGET_GPU_PORT_BYTES_*) fit with the list's finish, so a list never runs into the memory after it (the other
// list, which the GE may be reading). Returns the bytes so far, for room_end.
static uint32_t room(uint32_t bytes) {
    const uint32_t u = used();
    US_ASSERT((uint64_t)u + bytes + US_BUDGET_GPU_PORT_BYTES_FINISH <= s.list_bytes);
    return u;
}

// A call that started at `at` added no more than the `bytes` its room asked for: the sizes the host recorder
// models the list with are upper bounds (gpu_port.h).
static void room_end(uint32_t at, uint32_t bytes) {
    US_ASSERT(used() - at <= bytes);
}

// The drawing region and the scissor at [0, w) x [0, h) of the draw buffer. sceGuScissor keeps its rectangle
// in sceGu's context, which enabling the scissor test sends again (the base state of every list), so a target
// within the display goes through it; the alias's wider one is sent raw, and the next target's call replaces it.
static void clip(uint32_t w, uint32_t h) {
    const int corner = (int)(((h - 1u) << 10u) | (w - 1u));
    if (w <= US_VRAM_SCREEN_W && h <= US_VRAM_SCREEN_H) {
        sceGuScissor(0, 0, (int)w, (int)h);
    } else {
        sceGuSendCommandi(GE_CMD_SCISSOR1, 0);
        sceGuSendCommandi(GE_CMD_SCISSOR2, corner);
    }
    sceGuSendCommandi(GE_CMD_REGION1, 0);
    sceGuSendCommandi(GE_CMD_REGION2, corner);
}

static void *vram_abs(uint32_t offset) {
    return (uint8_t *)sceGeEdramGetAddr() + offset;
}

// What every list (and the init list) sets besides the on/off states: no depth writes (no depth buffer
// exists: nothing tests or writes depth), every colour bit written, texels replacing the fragment, clamped.
static void fixed_state(void) {
    sceGuDepthMask(GU_TRUE);
    sceGuPixelMask(0u);
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    sceGuTexWrap(GU_CLAMP, GU_CLAMP);
    sceGuShadeModel(GU_SMOOTH);
    sceGuColor(0xFFFFFFFFu);
}

int32_t us_gpu_port_init_begin(void *scratch, uint32_t scratch_bytes, uint32_t fb_draw, uint32_t fb_shown) {
    int rc = sceGuInit();
    if (rc < 0) {
        return rc;
    }
    rc = sceGuStart(GU_DIRECT, scratch);
    if (rc < 0) {
        return rc;
    }
    s.list_bytes = scratch_bytes;
    sceGuDrawBuffer(GU_PSM_8888, (void *)(uintptr_t)fb_draw, (int)US_VRAM_STRIDE_PX);
    sceGuDispBuffer((int)US_VRAM_SCREEN_W, (int)US_VRAM_SCREEN_H, (void *)(uintptr_t)fb_shown, (int)US_VRAM_STRIDE_PX);
    sceGuOffset(GE_CENTRE - US_VRAM_SCREEN_W / 2u, GE_CENTRE - US_VRAM_SCREEN_H / 2u);
    sceGuViewport(GE_CENTRE, GE_CENTRE, (int)US_VRAM_SCREEN_W, (int)US_VRAM_SCREEN_H);
    clip(US_VRAM_SCREEN_W, US_VRAM_SCREEN_H);
    fixed_state();
    return 0;
}

int32_t us_gpu_port_init_end(void) {
    const int bytes = sceGuFinish();
    if (bytes < 0) {
        return bytes;
    }
    int rc = sceGuSync(GU_SYNC_FINISH, GU_SYNC_WHAT_DONE);
    if (rc < 0) {
        return rc;
    }
    rc = sceDisplayWaitVblankStart();
    if (rc < 0) {
        return rc;
    }
    const int was_on = sceGuDisplay(GU_TRUE);
    return was_on < 0 ? was_on : 0;
}

uint32_t us_gpu_port_edram_bytes(void) {
    return sceGeEdramGetSize();
}

int32_t us_gpu_port_list_start(void *list, uint32_t bytes, uint32_t fb) {
    const int rc = sceGuStart(GU_SEND, list);
    if (rc < 0) {
        return rc;
    }
    s.list_bytes = bytes;
    sceGuDrawBufferList(GU_PSM_8888, (void *)(uintptr_t)fb, (int)US_VRAM_STRIDE_PX);
    clip(US_VRAM_SCREEN_W, US_VRAM_SCREEN_H);
    fixed_state();
    US_ASSERT(used() <= US_BUDGET_GPU_PORT_BYTES_LIST_START);
    return 0;
}

int32_t us_gpu_port_list_finish(void) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_FINISH);
    // the list is closed after it, so its size is the result, not sceGuCheckList
    const int bytes = sceGuFinish();
    US_ASSERT(bytes < 0 || (uint32_t)bytes - at <= US_BUDGET_GPU_PORT_BYTES_FINISH);
    return bytes;
}

int32_t us_gpu_port_list_kick(const void *list) {
    return sceGuSendList(GU_TAIL, list, NULL);
}

int32_t us_gpu_port_wait_idle(void) {
    return sceGuSync(GU_SYNC_FINISH, GU_SYNC_WHAT_DONE);
}

int32_t us_gpu_port_display(uint32_t fb) {
    return sceDisplaySetFrameBuf(vram_abs(fb), (int)US_VRAM_STRIDE_PX, PSP_DISPLAY_PIXEL_FORMAT_8888,
                                 PSP_DISPLAY_SETBUF_NEXTFRAME);
}

int32_t us_gpu_port_wait_vblank(void) {
    return sceDisplayWaitVblankStart();
}

uint32_t us_gpu_port_vblank_count(void) {
    return sceDisplayGetVcount();
}

// The physical address bits (the cached, uncached and kernel mirrors of an address differ above them).
#define PHYSICAL 0x1FFFFFFFu

uint32_t us_gpu_port_display_now(bool next) {
    void *top = NULL;
    int width = 0;
    int format = 0;
    // NEXTHSYNC (PSPSDK's IMMEDIATE): the frame buffer in effect now; NEXTVSYNC: the one for the next frame
    const int sync = next ? PSP_DISPLAY_SETBUF_NEXTVSYNC : PSP_DISPLAY_SETBUF_NEXTHSYNC;
    if (sceDisplayGetFrameBuf(&top, &width, &format, sync) < 0 || top == NULL) {
        return US_GPU_SEEN_NONE;
    }
    const uint32_t edram = (uint32_t)(uintptr_t)sceGeEdramGetAddr() & PHYSICAL;
    const uint32_t at = (uint32_t)(uintptr_t)top & PHYSICAL;
    return at >= edram && at - edram < US_VRAM_TOTAL_BYTES ? at - edram : US_GPU_SEEN_NONE;
}

uint32_t us_gpu_port_scanline(void) {
    const int line = sceDisplayGetCurrentHcount();
    return line < 0 ? 0u : (uint32_t)line;
}

void us_gpu_port_set(us_gpu_port_cap_t cap, bool on) {
    const uint32_t bytes =
        cap == US_GPU_PORT_CAP_SCISSOR_TEST ? US_BUDGET_GPU_PORT_BYTES_SET_SCISSOR : US_BUDGET_GPU_PORT_BYTES_SET;
    const uint32_t at = room(bytes);
    if (on) {
        sceGuEnable(k_caps[cap]);
    } else {
        sceGuDisable(k_caps[cap]);
    }
    room_end(at, bytes);
}

void us_gpu_port_target(const us_gpu_surface_t *surface) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_TARGET);
    sceGuDrawBufferList(GU_PSM_8888, (void *)(uintptr_t)surface->offset, (int)surface->stride_px);
    clip(surface->w, surface->h);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_TARGET);
}

void us_gpu_port_target_alias16(const us_gpu_surface_t *surface) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_ALIAS16);
    sceGuDrawBufferList(GU_PSM_5650, (void *)(uintptr_t)surface->offset, (int)(2u * surface->stride_px));
    clip(2u * surface->w, surface->h);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_ALIAS16);
}

void us_gpu_port_scissor(const us_gpu_rect_t *r) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_SCISSOR);
    // raw, as clip() sends the alias's: sceGu's context keeps the target's rectangle, which the next target restores
    sceGuSendCommandi(GE_CMD_SCISSOR1, (int)(((uint32_t)r->y0 << 10u) | (uint32_t)r->x0));
    sceGuSendCommandi(GE_CMD_SCISSOR2, (int)(((uint32_t)(r->y1 - 1) << 10u) | (uint32_t)(r->x1 - 1)));
    room_end(at, US_BUDGET_GPU_PORT_BYTES_SCISSOR);
}

void *us_gpu_port_list_memory(uint32_t bytes) {
    const uint32_t at = room(US_GPU_PORT_BYTES_LIST_MEMORY(bytes));
    uint8_t *p = sceGuGetMemory((int)(bytes + 63u));
    room_end(at, US_GPU_PORT_BYTES_LIST_MEMORY(bytes));
    return p == NULL ? NULL : (void *)(((uintptr_t)p + 63u) & ~(uintptr_t)63u);
}

void us_gpu_port_clut(const void *entries, us_gpu_clut_format_t format, uint32_t count, uint32_t shift) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_CLUT);
    // the index is ((texel >> shift) & mask) | (csa << 4) (pspgu.h): the mask keeps it inside the palette
    sceGuClutMode((unsigned)k_clut_psm[format], shift, count - 1u, 0u);
    // the load counts blocks of 32 bytes: 16 or 256 entries of 16 or 32 bits
    sceGuClutLoad((int)(count * (format == US_GPU_CLUT_5650 ? 2u : 4u) / 32u), entries);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_CLUT);
}

void us_gpu_port_blend_func(const us_gpu_blend_t *blend) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_BLEND);
    sceGuBlendFunc(k_blend_op[blend->op], (int)blend->src, (int)blend->dst, blend->src_fix, blend->dst_fix);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_BLEND);
}

void us_gpu_port_logic_op(us_gpu_logic_t op) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_LOGIC);
    US_ASSERT(op == US_GPU_LOGIC_XOR);
    sceGuLogicalOp(GU_XOR);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_LOGIC);
}

void us_gpu_port_modulate(uint32_t abgr) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_MODULATE);
    sceGuTexFunc(abgr == 0xFFFFFFFFu ? GU_TFX_REPLACE : GU_TFX_MODULATE, GU_TCC_RGBA);
    sceGuColor(abgr);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_MODULATE);
}

void us_gpu_port_tex_add(uint32_t abgr) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_TEX_ADD);
    sceGuTexFunc(GU_TFX_ADD, GU_TCC_RGBA);
    sceGuColor(abgr);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_TEX_ADD);
}

void us_gpu_port_clear(uint32_t abgr) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_CLEAR);
    sceGuClearColor(abgr);
    sceGuClear(GU_COLOR_BUFFER_BIT);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_CLEAR);
}

void us_gpu_port_fill(const us_gpu_rect_t *r, uint32_t abgr) {
    _Static_assert(sizeof(vtx_fill_t) == 12u && sizeof(vtx_tex_t) == 10u, "the GE's through-mode vertex layouts");
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_FILL);
    vtx_fill_t *v = sceGuGetMemory((int)(2u * sizeof(vtx_fill_t)));
    v[0] = (vtx_fill_t){.color = abgr, .x = r->x0, .y = r->y0, .z = 0, .pad = 0};
    v[1] = (vtx_fill_t){.color = abgr, .x = r->x1, .y = r->y1, .z = 0, .pad = 0};
    sceGuDrawArray(GU_SPRITES, VTX_FILL, 2, NULL, v);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_FILL);
}

void us_gpu_port_tex(const us_gpu_tex_t *tex, const void *addr) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_TEX);
    sceGuTexMode(k_tex_psm[tex->format], 0, 0, tex->swizzled ? GU_TRUE : GU_FALSE);
    // sceGuTexImage flushes the texture cache itself (the bench's ge.h); gpu.c flushes after it regardless
    sceGuTexImage(0, (int)(1u << tex->log2_w), (int)(1u << tex->log2_h), (int)tex->stride_px, addr);
    const int filter = tex->linear ? GU_LINEAR : GU_NEAREST;
    sceGuTexFilter(filter, filter);
    room_end(at, US_BUDGET_GPU_PORT_BYTES_TEX);
}

void us_gpu_port_tex_sync(void) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_TEX_SYNC);
    sceGuTexSync();
    room_end(at, US_BUDGET_GPU_PORT_BYTES_TEX_SYNC);
}

void us_gpu_port_tex_flush(void) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_TEX_FLUSH);
    sceGuTexFlush();
    room_end(at, US_BUDGET_GPU_PORT_BYTES_TEX_FLUSH);
}

// Whether every coordinate of the quads is whole and fits the 16-bit vertex (texels unsigned).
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

static float sub(int32_t c) {
    return (float)c * (1.0f / (float)US_GPU_SUB);
}

// A whole-pixel through-mode vertex of `x`, `y` at texel `u`, `v` (validated by gpu.c or whole()).
static vtx_tex_t vtx(int32_t u, int32_t v, int32_t x, int32_t y) {
    return (vtx_tex_t){.u = (uint16_t)u, .v = (uint16_t)v, .x = (int16_t)x, .y = (int16_t)y, .z = 0};
}

void us_gpu_port_sprites(const us_gpu_quad_t *q, uint32_t count) {
    _Static_assert(sizeof(vtx_texf_t) == 20u, "the GE's through-mode float vertex layout");
    _Static_assert(2u * sizeof(vtx_tex_t) == US_BUDGET_GPU_PORT_BYTES_SPRITE, "a whole-pixel sprite's vertices");
    _Static_assert(2u * sizeof(vtx_texf_t) == US_BUDGET_GPU_PORT_BYTES_SPRITE_FINE, "a sub-pixel sprite's vertices");
    US_ASSERT(count > 0u && count <= US_GPU_PORT_SPRITES_MAX);
    // whole positions keep the 16-bit vertices the Stage 0 measurements drew with
    const bool w = whole(q, count);
    const uint32_t bytes = US_BUDGET_GPU_PORT_BYTES_JUMP + US_BUDGET_GPU_PORT_BYTES_DRAW +
                           count * (w ? US_BUDGET_GPU_PORT_BYTES_SPRITE : US_BUDGET_GPU_PORT_BYTES_SPRITE_FINE);
    const uint32_t at = room(bytes);
    if (w) {
        vtx_tex_t *v = sceGuGetMemory((int)(2u * count * sizeof(vtx_tex_t)));
        for (uint32_t i = 0; i < count; i++) {
            const int32_t s16 = US_GPU_SUB;
            v[2u * i] = vtx(q[i].u0 / s16, q[i].v0 / s16, q[i].x0 / s16, q[i].y0 / s16);
            v[2u * i + 1u] = vtx(q[i].u1 / s16, q[i].v1 / s16, q[i].x1 / s16, q[i].y1 / s16);
        }
        sceGuDrawArray(GU_SPRITES, VTX_TEX, (int)(2u * count), NULL, v);
    } else {
        vtx_texf_t *v = sceGuGetMemory((int)(2u * count * sizeof(vtx_texf_t)));
        for (uint32_t i = 0; i < count; i++) {
            v[2u * i] = (vtx_texf_t){.u = sub(q[i].u0), .v = sub(q[i].v0), .x = sub(q[i].x0), .y = sub(q[i].y0)};
            v[2u * i + 1u] = (vtx_texf_t){.u = sub(q[i].u1), .v = sub(q[i].v1), .x = sub(q[i].x1), .y = sub(q[i].y1)};
        }
        sceGuDrawArray(GU_SPRITES, VTX_TEXF, (int)(2u * count), NULL, v);
    }
    room_end(at, bytes);
}

void us_gpu_port_fan(const us_gpu_vertex_t *v, uint32_t count) {
    US_ASSERT(count >= 3u && count <= US_GPU_FAN_MAX);
    const uint32_t bytes = US_GPU_PORT_BYTES_FAN(count);
    const uint32_t at = room(bytes);
    vtx_texf_t *f = sceGuGetMemory((int)(count * sizeof(vtx_texf_t)));
    for (uint32_t i = 0; i < count; i++) {
        f[i] = (vtx_texf_t){.u = sub(v[i].u), .v = sub(v[i].v), .x = sub(v[i].x), .y = sub(v[i].y)};
    }
    sceGuDrawArray(GU_TRIANGLE_FAN, VTX_TEXF, (int)count, NULL, f);
    room_end(at, bytes);
}

void *us_gpu_port_batch(uint32_t count) {
    const uint32_t bytes = US_GPU_PORT_BYTES_BATCH(count);
    const uint32_t at = room(bytes);
    void *v = sceGuGetMemory((int)(2u * count * sizeof(vtx_tex_t)));
    room_end(at, bytes);
    return v;
}

void us_gpu_port_batch_set(void *at, uint32_t i, const us_gpu_rect_t *r, const us_gpu_rect_t *uv) {
    vtx_tex_t *v = (vtx_tex_t *)at + 2u * i;
    v[0] = vtx(uv->x0, uv->y0, r->x0, r->y0);
    v[1] = vtx(uv->x1, uv->y1, r->x1, r->y1);
}

bool us_gpu_port_batch_put(void *at, uint32_t room, const us_gpu_sprite_t *sprites, uint32_t n,
                           const us_gpu_rect_t *uv) {
    bool ok = true;
    vtx_tex_t *v = at;
    for (uint32_t i = 0; i < n; i++) {
        const us_gpu_sprite_t *sp = &sprites[i];
        const bool fits = sp->slot < room;
        ok = ok && fits && sp->r.x1 > sp->r.x0 && sp->r.y1 > sp->r.y0;
        if (fits) {
            vtx_tex_t *w = v + 2u * sp->slot;
            w[0] = vtx(uv->x0, uv->y0, sp->r.x0, sp->r.y0);
            w[1] = vtx(uv->x1, uv->y1, sp->r.x1, sp->r.y1);
        }
    }
    return ok;
}

void us_gpu_port_batch_draw(const void *at, uint32_t first, uint32_t count) {
    const uint32_t start = room(US_BUDGET_GPU_PORT_BYTES_DRAW);
    sceGuDrawArray(GU_SPRITES, VTX_TEX, (int)(2u * count), NULL, (const vtx_tex_t *)at + 2u * first);
    room_end(start, US_BUDGET_GPU_PORT_BYTES_DRAW);
}

void us_gpu_port_batch_runs(const void *at, const us_gpu_run_t *runs, uint32_t n) {
    const uint32_t bytes = n * (US_BUDGET_GPU_PORT_BYTES_MODULATE + US_BUDGET_GPU_PORT_BYTES_DRAW);
    const uint32_t start = room(bytes);
    for (uint32_t i = 0; i < n; i++) {
        const us_gpu_run_t *r = &runs[i];
        sceGuTexFunc(r->abgr == 0xFFFFFFFFu ? GU_TFX_REPLACE : GU_TFX_MODULATE, GU_TCC_RGBA);
        sceGuColor(r->abgr);
        sceGuDrawArray(GU_SPRITES, VTX_TEX, (int)(2u * r->count), NULL, (const vtx_tex_t *)at + 2u * r->first);
    }
    room_end(start, bytes);
}

void us_gpu_port_copy(const us_gpu_surface_t *src, uint32_t sx, uint32_t sy, uint32_t w, uint32_t h,
                      const us_gpu_surface_t *dst, uint32_t dx, uint32_t dy) {
    const uint32_t at = room(US_BUDGET_GPU_PORT_BYTES_COPY);
    sceGuCopyImage(GU_PSM_8888, (int)sx, (int)sy, (int)w, (int)h, (int)src->stride_px, vram_abs(src->offset), (int)dx,
                   (int)dy, (int)dst->stride_px, vram_abs(dst->offset));
    room_end(at, US_BUDGET_GPU_PORT_BYTES_COPY);
}

const void *us_gpu_port_vram_addr(uint32_t offset) {
    return vram_abs(offset);
}

const void *us_gpu_port_vram_view(uint32_t offset) {
    return (const void *)(((uintptr_t)sceGeEdramGetAddr() | UNCACHED) + offset);
}

void us_gpu_port_debug_text(uint32_t fb, const char *text) {
    void *base = (void *)(((uintptr_t)sceGeEdramGetAddr() | UNCACHED) + fb);
    pspDebugScreenInitEx(base, PSP_DISPLAY_PIXEL_FORMAT_8888, 1); // 1: sets the display to it
    pspDebugScreenClear();
    pspDebugScreenSetXY(0, 0);
    (void)pspDebugScreenPuts(text);
    // the display takes the new frame buffer at the next vblank; the text is on screen once it has passed
    if (sceDisplayWaitVblankStart() < 0) {
        return; // the fatal path has nothing left to do about it
    }
}
