// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// GE helpers: VRAM layout, display lists, raw GE commands, transfers and readback.
#ifndef BENCH_GE_H
#define BENCH_GE_H

#include <stdint.h>

#include <pspgu.h>

#include "pixmath.h"

// VRAM layout (offsets from the start of the 2 MiB EDRAM).
#define OFF_FB0     0x000000u // 480x272 8888, stride 512: the render target for tests
#define OFF_FB1     0x088000u // 480x272 8888, stride 512: status screen / second buffer
#define OFF_SCRATCH 0x110000u // 0x88000 bytes: snapshot, VRAM textures, filter target
#define OFF_MASK    0x198000u // 0x22000 bytes: T8 rule mask 512x272
#define OFF_ZBUF    0x1BA000u // 0x44000 bytes: depth buffer pointer (never written)
#define FB_BYTES    (FB_STRIDE * SCR_H * 4)
#define MASK_BYTES  (FB_STRIDE * SCR_H)

#define VRAM_ABS(off)      ((void *)(0x04000000u + (uint32_t)(off)))
#define VRAM_UNCACHED(off) ((void *)(0x44000000u + (uint32_t)(off)))

// GE command numbers used raw.
#define GE_REGION1  0x15
#define GE_REGION2  0x16
#define GE_FBP      0x9C
#define GE_FBW      0x9D
#define GE_TBP0     0xA0
#define GE_TBW0     0xA8
#define GE_TSIZE0   0xB8
#define GE_TMODE    0xC2
#define GE_TPSM     0xC3
#define GE_TEXFLUSH 0xCB
#define GE_TEXSYNC  0xCC
#define GE_PSM      0xD2
#define GE_SCISSOR1 0xD4
#define GE_SCISSOR2 0xD5
#define GE_PMSKC    0xE8
#define GE_PMSKA    0xE9

typedef struct {
    uint16_t u, v;
    int16_t x, y, z;
} VtxT; // GU_TEXTURE_16BIT | GU_VERTEX_16BIT | GU_TRANSFORM_2D

typedef struct {
    uint32_t color;
    int16_t x, y, z, pad;
} VtxC; // GU_COLOR_8888 | GU_VERTEX_16BIT | GU_TRANSFORM_2D

#define VTX_T (GU_TEXTURE_16BIT | GU_VERTEX_16BIT | GU_TRANSFORM_2D)
#define VTX_C (GU_COLOR_8888 | GU_VERTEX_16BIT | GU_TRANSFORM_2D)

void ge_init(void);
void ge_shutdown(void);

// Display lists. Call lists are built into an arena and executed from a small direct
// list, so the timed region contains no CPU list building.
void gl_reset(void);
void gl_begin(void);
void *gl_end(void);
// Runs a call list and waits for the GE; returns elapsed microseconds.
uint32_t gl_run(const void *call_list);
// Builds and runs a one-off direct list around fn (not for timing).
void gl_direct(void (*fn)(void *), void *arg);
// Direct list builders for frame loops: begin/end around commands, end waits for the GE.
void gl_direct_begin(void);
void gl_direct_end_sync(void);

// State and raw commands (emit into the list being built).
void ge_state_reset(void);
void ge_fb(uint32_t off, int psm, int stride);
void ge_scissor(int w, int h);
// Raw texture commands: unlike sceGuTexMode/sceGuTexImage these never emit TEXFLUSH,
// so the bench decides exactly where the texture cache is flushed.
void ge_texmode(int psm, int swizzle);
void ge_tex(const void *addr, int tbw, int log2w, int log2h);
void ge_texflush(void);
void ge_texsync(void);
void ge_pmask(uint32_t rgb_mask, uint32_t alpha_mask);
void ge_sprite_t(int x0, int y0, int x1, int y1, int u0, int v0, int u1, int v1);
void ge_sprite_c(int x0, int y0, int x1, int y1, uint32_t color);
// Sprites in vertical strips; texture u advances by strip * num / den texels per strip.
void ge_strips_t(int x0, int y0, int x1, int y1, int u0, int v0, int strip, int num, int den);

// Transfers between RAM and VRAM through sceDmacMemcpy (what PPSSPP's hardware renderers
// intercept for framebuffer readback/upload).
void ge_upload(uint32_t vram_off, const void *src, uint32_t bytes);
void ge_readback(void *dst, uint32_t vram_off, uint32_t bytes);
void ge_show(uint32_t off);

#endif
