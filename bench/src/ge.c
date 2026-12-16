// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "ge.h"

#include <malloc.h>
#include <string.h>

#include <pspdisplay.h>
#include <pspdmac.h>
#include <pspge.h>
#include <pspkernel.h>

#include "bench.h"

#define DIRECT_WORDS (64 * 1024)  // 256 KiB
#define ARENA_WORDS  (256 * 1024) // 1 MiB

static uint32_t *g_direct;
static uint32_t *g_arena;
static size_t g_arena_used; // words
static uint32_t *g_building;

void ge_init(void) {
    if (g_direct) {
        return; // check2 runs several suites that each need the GE; one init serves all
    }
    g_direct = (uint32_t *)memalign(64, DIRECT_WORDS * 4);
    g_arena = (uint32_t *)memalign(64, ARENA_WORDS * 4);
    // pspgu writes lists through the uncached mirror; drop any cache lines that
    // malloc left so a later eviction cannot overwrite list contents.
    sceKernelDcacheWritebackInvalidateRange(g_direct, DIRECT_WORDS * 4);
    sceKernelDcacheWritebackInvalidateRange(g_arena, ARENA_WORDS * 4);

    sceGuInit();
    sceGuStart(GU_DIRECT, g_direct);
    sceGuDrawBuffer(GU_PSM_8888, (void *)OFF_FB0, FB_STRIDE);
    sceGuDispBuffer(SCR_W, SCR_H, (void *)OFF_FB1, FB_STRIDE);
    sceGuDepthBuffer((void *)OFF_ZBUF, FB_STRIDE);
    sceGuOffset(2048 - SCR_W / 2, 2048 - SCR_H / 2);
    sceGuViewport(2048, 2048, SCR_W, SCR_H);
    sceGuDepthRange(65535, 0);
    sceGuScissor(0, 0, SCR_W, SCR_H);
    sceGuEnable(GU_SCISSOR_TEST);
    ge_state_reset();
    sceGuFinish();
    sceGuSync(0, 0);
    sceDisplayWaitVblankStart();
    sceGuDisplay(GU_TRUE);
    ge_show(OFF_FB1);
}

void ge_shutdown(void) {
    sceGuSync(0, 0);
    sceGuTerm();
}

void gl_reset(void) {
    g_arena_used = 0;
}

void gl_begin(void) {
    g_building = g_arena + g_arena_used;
    sceGuStart(GU_CALL, g_building);
}

void *gl_end(void) {
    const int bytes = sceGuFinish();
    void *list = g_building;
    g_arena_used += (((size_t)bytes + 63) / 64) * 16;
    if (g_arena_used > ARENA_WORDS) {
        // Lists are small (tens of KiB); this would be a bench bug, not a measurement.
        res_error("call list arena overflow");
        bench_finish(1);
    }
    return list;
}

uint32_t gl_run(const void *call_list) {
    const uint64_t t0 = now_us();
    sceGuStart(GU_DIRECT, g_direct);
    sceGuCallList(call_list);
    sceGuFinish();
    sceGuSync(0, 0);
    const uint32_t us = (uint32_t)(now_us() - t0);
    wd_kick(); // after the timed region
    return us;
}

void gl_direct(void (*fn)(void *), void *arg) {
    sceGuStart(GU_DIRECT, g_direct);
    fn(arg);
    sceGuFinish();
    sceGuSync(0, 0);
}

void gl_direct_begin(void) {
    sceGuStart(GU_DIRECT, g_direct);
}

void gl_direct_end_sync(void) {
    sceGuFinish();
    sceGuSync(0, 0);
    wd_kick();
}

void ge_state_reset(void) {
    sceGuDisable(GU_ALPHA_TEST);
    sceGuDisable(GU_DEPTH_TEST);
    sceGuDisable(GU_STENCIL_TEST);
    sceGuDisable(GU_BLEND);
    sceGuDisable(GU_CULL_FACE);
    sceGuDisable(GU_DITHER);
    sceGuDisable(GU_FOG);
    sceGuDisable(GU_TEXTURE_2D);
    sceGuDisable(GU_LIGHTING);
    sceGuDisable(GU_COLOR_TEST);
    sceGuDisable(GU_COLOR_LOGIC_OP);
    sceGuDepthMask(GU_TRUE); // no depth writes
    ge_pmask(0, 0);
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    sceGuTexFilter(GU_NEAREST, GU_NEAREST);
    sceGuTexWrap(GU_CLAMP, GU_CLAMP);
    sceGuShadeModel(GU_SMOOTH);
    sceGuColor(0xFFFFFFFF);
    ge_fb(OFF_FB0, GU_PSM_8888, FB_STRIDE);
    ge_scissor(SCR_W, SCR_H);
}

void ge_fb(uint32_t off, int psm, int stride) {
    sceGuSendCommandi(GE_PSM, psm);
    sceGuSendCommandi(GE_FBP, (int)(off & 0xFFFFFF));
    sceGuSendCommandi(GE_FBW, (int)(((off >> 8) & 0xFF0000) | (uint32_t)stride));
}

void ge_scissor(int w, int h) {
    const int br = ((h - 1) << 10) | (w - 1);
    sceGuSendCommandi(GE_SCISSOR1, 0);
    sceGuSendCommandi(GE_SCISSOR2, br);
    sceGuSendCommandi(GE_REGION1, 0);
    sceGuSendCommandi(GE_REGION2, br);
}

void ge_texmode(int psm, int swizzle) {
    sceGuSendCommandi(GE_TMODE, swizzle ? 1 : 0);
    sceGuSendCommandi(GE_TPSM, psm);
}

void ge_tex(const void *addr, int tbw, int log2w, int log2h) {
    const uint32_t a = (uint32_t)(uintptr_t)addr;
    sceGuSendCommandi(GE_TBP0, (int)(a & 0xFFFFFF));
    sceGuSendCommandi(GE_TBW0, (int)(((a >> 8) & 0x0F0000) | (uint32_t)tbw));
    sceGuSendCommandi(GE_TSIZE0, (log2h << 8) | log2w);
}

void ge_texflush(void) {
    sceGuSendCommandi(GE_TEXFLUSH, 0);
}

void ge_texsync(void) {
    sceGuSendCommandi(GE_TEXSYNC, 0);
}

void ge_pmask(uint32_t rgb_mask, uint32_t alpha_mask) {
    sceGuSendCommandi(GE_PMSKC, (int)(rgb_mask & 0xFFFFFF));
    sceGuSendCommandi(GE_PMSKA, (int)(alpha_mask & 0xFF));
}

void ge_sprite_t(int x0, int y0, int x1, int y1, int u0, int v0, int u1, int v1) {
    VtxT *v = (VtxT *)sceGuGetMemory(2 * sizeof(VtxT));
    v[0].u = (uint16_t)u0;
    v[0].v = (uint16_t)v0;
    v[0].x = (int16_t)x0;
    v[0].y = (int16_t)y0;
    v[0].z = 0;
    v[1].u = (uint16_t)u1;
    v[1].v = (uint16_t)v1;
    v[1].x = (int16_t)x1;
    v[1].y = (int16_t)y1;
    v[1].z = 0;
    sceGuDrawArray(GU_SPRITES, VTX_T, 2, NULL, v);
}

void ge_sprite_c(int x0, int y0, int x1, int y1, uint32_t color) {
    VtxC *v = (VtxC *)sceGuGetMemory(2 * sizeof(VtxC));
    v[0].color = color;
    v[0].x = (int16_t)x0;
    v[0].y = (int16_t)y0;
    v[0].z = 0;
    v[0].pad = 0;
    v[1] = v[0];
    v[1].x = (int16_t)x1;
    v[1].y = (int16_t)y1;
    sceGuDrawArray(GU_SPRITES, VTX_C, 2, NULL, v);
}

void ge_strips_t(int x0, int y0, int x1, int y1, int u0, int v0, int strip, int num, int den) {
    const int count = (x1 - x0 + strip - 1) / strip;
    VtxT *v = (VtxT *)sceGuGetMemory((int)(2 * (size_t)count * sizeof(VtxT)));
    int i = 0;
    for (int x = x0; x < x1; x += strip) {
        const int xe = x + strip < x1 ? x + strip : x1;
        v[i].u = (uint16_t)(u0 + (x - x0) * num / den);
        v[i].v = (uint16_t)v0;
        v[i].x = (int16_t)x;
        v[i].y = (int16_t)y0;
        v[i].z = 0;
        i++;
        v[i].u = (uint16_t)(u0 + (xe - x0) * num / den);
        v[i].v = (uint16_t)(v0 + (y1 - y0));
        v[i].x = (int16_t)xe;
        v[i].y = (int16_t)y1;
        v[i].z = 0;
        i++;
    }
    sceGuDrawArray(GU_SPRITES, VTX_T, 2 * count, NULL, v);
}

void ge_upload(uint32_t vram_off, const void *src, uint32_t bytes) {
    sceKernelDcacheWritebackRange(src, bytes);
    sceDmacMemcpy(VRAM_ABS(vram_off), src, bytes);
}

void ge_readback(void *dst, uint32_t vram_off, uint32_t bytes) {
    sceKernelDcacheWritebackInvalidateRange(dst, bytes);
    sceDmacMemcpy(dst, VRAM_ABS(vram_off), bytes);
    sceKernelDcacheInvalidateRange(dst, bytes);
}

void ge_show(uint32_t off) {
    sceDisplaySetFrameBuf(VRAM_ABS(off), FB_STRIDE, PSP_DISPLAY_PIXEL_FORMAT_8888, PSP_DISPLAY_SETBUF_NEXTFRAME);
}
