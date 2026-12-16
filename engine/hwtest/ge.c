// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the PSPSDK debug font (libpspdebug's `msx`, BSD) as the text-like strokes of one test image.
// The frame's GE services (hw.h): one timed frame of gpu's pipeline, the frames' pixels, VRAM CRCs, and the
// synthetic screen images the items draw (made on the PSP from fixed seeds, so every run draws the same pixels).

#include <stddef.h>

#include <pspgu.h>
#include <pspthreadman.h>

#include "base/base.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "sys/sys.h"
#include "vram/vram.h"

extern unsigned char msx[];

#define W      US_VRAM_SCREEN_W
#define H      US_VRAM_SCREEN_H
#define STRIDE US_VRAM_STRIDE_PX

static struct {
    us_dma_buf_t img[HW_IMAGES];
    bool made;
    uint32_t back[2]; // the frame buffers of the last two frames, the newest first
} s;

uint32_t hw_ge_us(hw_draw_t draw, void *arg) {
    us_gpu_frame_begin();
    s.back[1] = s.back[0];
    s.back[0] = us_gpu_back_buffer().offset;
    draw(arg);
    us_gpu_frame_end();
    const uint64_t t0 = us_sys_time_us();
    us_gpu_drain();
    const uint64_t t1 = us_sys_time_us();
    hw_tick();
    return (uint32_t)(t1 - t0);
}

// ---- the GE's own clock (item 12) ------------------------------------------------------------------

#define SIG_START 0x5Au // the signal at the list's head (its id; pspgu passes the low 16 bits)

// The stamps, written in the GE's interrupt and read by main after the frame's wait (which the finish precedes).
static volatile uint32_t s_sig_at;
static volatile uint32_t s_fin_at;
static volatile uint32_t s_sig_n;
static volatile uint32_t s_fin_n;
static void *s_old_sig; // the callbacks hw_ge_clock replaced (none: gpu sets none)
static void *s_old_fin;

static void on_signal(int id) {
    if (((uint32_t)id & 0xFFu) == SIG_START) {
        s_sig_at = sceKernelGetSystemTimeLow();
        s_sig_n = s_sig_n + 1u;
    }
}

static void on_finish(int id) {
    (void)id;
    s_fin_at = sceKernelGetSystemTimeLow();
    s_fin_n = s_fin_n + 1u;
}

void hw_ge_clock(bool on) {
    if (on) {
        s_old_sig = sceGuSetCallback(GU_CALLBACK_SIGNAL, on_signal);
        s_old_fin = sceGuSetCallback(GU_CALLBACK_FINISH, on_finish);
        return;
    }
    (void)sceGuSetCallback(GU_CALLBACK_SIGNAL, (GuCallback)(uintptr_t)s_old_sig);
    (void)sceGuSetCallback(GU_CALLBACK_FINISH, (GuCallback)(uintptr_t)s_old_fin);
}

hw_ge_time_t hw_ge_time(hw_draw_t draw, void *arg) {
    us_gpu_frame_begin();
    s.back[1] = s.back[0];
    s.back[0] = us_gpu_back_buffer().offset;
    sceGuSignal(GU_SIGNAL_NOWAIT, (int)SIG_START); // the GE stamps its start without waiting for the handler
    draw(arg);
    const uint32_t sig0 = s_sig_n;
    const uint32_t fin0 = s_fin_n;
    const uint32_t before = (uint32_t)us_sys_time_us(); // before the vblank wait and the hand-over
    us_gpu_frame_end();
    const uint64_t t0 = us_sys_time_us();
    us_gpu_drain();
    const uint64_t t1 = us_sys_time_us();
    hw_tick();
    hw_ge_time_t r = {.cpu_us = (uint32_t)(t1 - t0), .ge_us = 0u, .ge_ok = false};
    // once each, in order, and both inside the frame's window on the same system clock (a stamp the interrupt could
    // not take is no time of that window); the GE's window may start before the thread's t0 (the thread preempted
    // after the hand-over: the first PSP run's clear of 22 us), never before the hand-over's call
    const uint32_t window = (uint32_t)t1 - before;
    const uint32_t sig = s_sig_at - before;
    const uint32_t fin = s_fin_at - before;
    r.ge_ok = s_sig_n == sig0 + 1u && s_fin_n == fin0 + 1u && sig < fin && fin <= window;
    r.ge_us = r.ge_ok ? fin - sig : 0u;
    return r;
}

const uint32_t *hw_frame_px(void) {
    return us_gpu_vram_view(s.back[0]);
}

const uint32_t *hw_prev_frame_px(void) {
    return us_gpu_vram_view(s.back[1]);
}

const uint32_t *hw_screen_px(void) {
    return us_gpu_vram_view(us_gpu_display_offset());
}

uint32_t hw_crc_vram(uint32_t offset, uint32_t bytes) {
    return us_base_crc32(0u, us_gpu_vram_view(offset), bytes);
}

// ---- the images ------------------------------------------------------------------------------------

static uint32_t rgb(uint32_t r, uint32_t g, uint32_t b) {
    return 0xFF000000u | (b > 255u ? 255u : b) << 16 | (g > 255u ? 255u : g) << 8 | (r > 255u ? 255u : r);
}

// A smooth image like a photograph's sky and shading: two linear ramps and a radial falloff.
static uint32_t gradient(uint32_t x, uint32_t y) {
    const int32_t dx = (int32_t)x - 300;
    const int32_t dy = (int32_t)y - 90;
    const uint32_t d2 = (uint32_t)(dx * dx + dy * dy); // at most about 3.0e5
    const uint32_t fall = d2 / 1200u;                  // 0 .. about 250
    return rgb(40u + x * 180u / (W - 1u), 60u + y * 150u / (H - 1u), fall < 230u ? 230u - fall : 0u);
}

// Text-like strokes: rows of the debug font's glyphs, black on white, at one and at two times their size.
static uint32_t edges(uint32_t x, uint32_t y) {
    const uint32_t scale = y < H / 2u ? 1u : 2u;
    const uint32_t gx = x / scale;
    const uint32_t gy = (y % (H / 2u)) / scale;
    const uint32_t ch = 33u + ((gy / 10u) * 61u + gx / 8u) % 94u; // printable ASCII
    const uint32_t row = gy % 10u;
    const bool ink = row < 8u && (msx[ch * 8u + row] & (0x80u >> (gx % 8u))) != 0u;
    return ink ? rgb(0u, 0u, 0u) : rgb(255u, 255u, 255u);
}

static void fill(hw_image_t i) {
    uint32_t seed = 0x5EED0000u + (uint32_t)i;
    uint32_t *px = s.img[i].ptr;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            uint32_t c = 0;
            const uint32_t n = hw_rand(&seed);
            if (i == HW_IMG_GRADIENT) {
                c = gradient(x, y);
            } else if (i == HW_IMG_EDGES) {
                c = edges(x, y);
            } else if (i == HW_IMG_NOISE) {
                c = 0xFF000000u | (n & 0x00FFFFFFu);
            } else if (y >= 200u) {
                c = edges(x, y); // the composite: a text band at the bottom,
            } else if (x >= 60u && x < 140u && y >= 30u && y < 170u) {
                c = rgb(200u, 40u, 40u); // flat shapes with hard edges,
            } else if (x >= 330u && x < 420u && y >= 50u && y < 120u) {
                c = rgb(20u, 20u, 180u);
            } else if (x >= 180u && x < 300u && y >= 60u && y < 180u) {
                const uint32_t g = gradient(x, y); // a noisy patch over the gradient
                c = 0xFF000000u | (((g & 0x00FEFEFEu) >> 1) + ((n & 0x00FEFEFEu) >> 1));
            } else {
                c = gradient(x, y); // and the gradient elsewhere
            }
            px[y * STRIDE + x] = c;
        }
    }
    us_sys_dma_to_device(&s.img[i], 0, s.img[i].bytes);
}

void hw_images_make(void) {
    if (s.made) {
        return;
    }
    for (uint32_t i = 0; i < HW_IMAGES; i++) {
        s.img[i] = hw_take(STRIDE * H * 4u);
        fill((hw_image_t)i);
        hw_tick();
    }
    s.made = true;
}

void hw_image_draw(hw_image_t i) {
    const us_gpu_tex_t t = {.ram = &s.img[i], .stride_px = STRIDE, .log2_w = 9u, .log2_h = 9u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = (int16_t)W, .y1 = (int16_t)H};
    us_gpu_sprite(&r, &r);
}

void hw_image_draw_strips(hw_image_t i) {
    const us_gpu_tex_t t = {.ram = &s.img[i], .stride_px = STRIDE, .log2_w = 9u, .log2_h = 9u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_quad_t q = {0, 0, (int32_t)W * US_GPU_SUB, (int32_t)H * US_GPU_SUB,
                             0, 0, (int32_t)W * US_GPU_SUB, (int32_t)H * US_GPU_SUB};
    us_gpu_sprite_fine(&q, US_BUDGET_RENDER_STRIP_PX);
}

uint32_t hw_image_px(hw_image_t i, uint32_t x, uint32_t y) {
    const uint32_t *px = s.img[i].ptr;
    return px[y * STRIDE + x];
}

static void to_snap(void *arg) {
    const hw_image_t i = *(const hw_image_t *)arg;
    hw_image_draw(i);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t snap = {.offset = us_vram_alloc(US_VRAM_SNAP).offset, .stride_px = STRIDE, .w = W, .h = H};
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = (int16_t)W, .y1 = (int16_t)H};
    us_gpu_copy(&back, &r, &snap, 0u, 0u);
}

void hw_image_to_snap(hw_image_t i) {
    (void)hw_ge_us(to_snap, &i);
}
