// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// B7: snapshot capture with sceGuCopyImage (framebuffer -> VRAM texture) and sampling it
// right after, with and without TEXSYNC. B8: render-to-texture sampled with and without
// TEXFLUSH. Every iteration uses a new colour, so a stale read is visible as the previous
// iteration's colour.
#include <stdio.h>

#include "gesuite.h"

static uint32_t iter_color(int i) {
    return 0xFF000000u | ((0x102030u + (uint32_t)i * 0x0F1E2Du) & 0x00FFFFFFu);
}

static int count_rgb_not(const uint32_t *fb, int x0, int y0, int w, int h, uint32_t color) {
    int n = 0;
    for (int y = y0; y < y0 + h; y++) {
        for (int x = x0; x < x0 + w; x++) {
            n += ((fb[y * FB_STRIDE + x] ^ color) & 0x00FFFFFFu) != 0;
        }
    }
    return n;
}

typedef struct {
    int i;
    int texsync;
} B7Arg;

static void b7_iter(void *arg) {
    const B7Arg *a = (const B7Arg *)arg;
    ge_state_reset();
    sceGuClearColor(iter_color(a->i));
    sceGuClear(GU_COLOR_BUFFER_BIT);
    sceGuCopyImage(GU_PSM_8888, 0, 0, SCR_W, SCR_H, FB_STRIDE, VRAM_ABS(OFF_FB0), 0, 0, FB_STRIDE,
                   VRAM_ABS(OFF_SCRATCH));
    if (a->texsync) {
        ge_texsync();
    }
    ge_texflush();
    ge_fb(OFF_FB1, GU_PSM_8888, FB_STRIDE);
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(GU_PSM_8888, 0);
    ge_tex(VRAM_ABS(OFF_SCRATCH), FB_STRIDE, 9, 9);
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
    ge_state_reset();
}

void b7_copyimage(const Clock *c) {
    ui_status("B7 sceGuCopyImage snapshot @%s", c->tag);
    res_prefix("b7.%s.", c->tag);
    gl_reset();
    gl_begin();
    ge_state_reset();
    sceGuCopyImage(GU_PSM_8888, 0, 0, SCR_W, SCR_H, FB_STRIDE, VRAM_ABS(OFF_FB0), 0, 0, FB_STRIDE,
                   VRAM_ABS(OFF_SCRATCH));
    ge_texsync(); // the list ends only when the transfer has landed
    void *copy = gl_end();
    Summary s;
    time_list("copy.us", copy, g_ge.reps, &s);

    const int iters = g_env.smoke ? 3 : 30;
    int sync_bad_px = 0;
    for (int texsync = 0; texsync < 2; texsync++) {
        int bad_iters = 0, bad_px = 0;
        for (int i = 0; i < iters; i++) {
            B7Arg a = {i + texsync * iters, texsync};
            gl_direct(b7_iter, &a);
            fb_read(g_ge.rb, OFF_FB1);
            const int n = count_rgb_not(g_ge.rb, 0, 0, SCR_W, SCR_H, iter_color(a.i));
            bad_px += n;
            bad_iters += n > 0;
        }
        res_int(texsync ? "texsync.bad_iterations" : "no_texsync.bad_iterations", bad_iters);
        res_int(texsync ? "texsync.bad_pixels" : "no_texsync.bad_pixels", bad_px);
        if (texsync) {
            sync_bad_px = bad_px;
        }
    }
    res_int("iterations", iters);
    ui_repaint();
    res_verdict("verdict_time", s.p99 <= 2000, "B7 copy p99 <= 2 ms");
    res_verdict("verdict_texsync", sync_bad_px == 0, "B7 deterministic with TEXSYNC");
    res_flush();
}

// ---------------------------------------------------------------------------------------
// B8

#define RT_W      32
#define RT_STRIDE 64
#define TILES_X   (SCR_W / RT_W)

static void *build_b8(int iters, int flush) {
    gl_reset();
    gl_begin();
    ge_state_reset();
    ge_texmode(GU_PSM_8888, 0);
    ge_tex(VRAM_ABS(OFF_SCRATCH), RT_STRIDE, 5, 5);
    ge_texflush();
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    for (int i = 0; i < iters; i++) {
        // Render the RT tile in a new colour...
        ge_fb(OFF_SCRATCH, GU_PSM_8888, RT_STRIDE);
        ge_scissor(RT_W, RT_W);
        sceGuDisable(GU_TEXTURE_2D);
        ge_sprite_c(0, 0, RT_W, RT_W, iter_color(i));
        // ...then sample it into tile i of FB0.
        ge_fb(OFF_FB0, GU_PSM_8888, FB_STRIDE);
        ge_scissor(SCR_W, SCR_H);
        sceGuEnable(GU_TEXTURE_2D);
        if (flush) {
            ge_texflush();
        }
        const int tx = (i % TILES_X) * RT_W, ty = (i / TILES_X) * RT_W;
        ge_sprite_t(tx, ty, tx + RT_W, ty + RT_W, 0, 0, RT_W, RT_W);
    }
    ge_state_reset();
    return gl_end();
}

void b8_rtt(const Clock *c) {
    ui_status("B8 render-to-texture flush @%s", c->tag);
    res_prefix("b8.%s.", c->tag);
    const int iters = g_env.smoke ? 8 : 64;
    int flushed_bad = 0;
    for (int flush = 0; flush < 2; flush++) {
        fb_load(OFF_FB0, g_ge.noise);
        gl_run(build_b8(iters, flush));
        fb_read(g_ge.rb, OFF_FB0);
        int bad_tiles = 0, bad_px = 0;
        for (int i = 0; i < iters; i++) {
            const int n = count_rgb_not(g_ge.rb, (i % TILES_X) * RT_W, (i / TILES_X) * RT_W, RT_W, RT_W, iter_color(i));
            bad_px += n;
            bad_tiles += n > 0;
        }
        res_int(flush ? "texflush.bad_tiles" : "no_texflush.bad_tiles", bad_tiles);
        res_int(flush ? "texflush.bad_pixels" : "no_texflush.bad_pixels", bad_px);
        if (flush) {
            flushed_bad = bad_px;
        }
    }
    res_int("tiles", iters);
    res_verdict("verdict_texflush", flushed_bad == 0, "B8 RTT exact with TEXFLUSH");
    res_flush();
}
