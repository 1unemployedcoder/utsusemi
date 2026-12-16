// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// B5: a full rule transition, frame after frame with real vsync and double buffering:
// background (swizzled 8888 from RAM, the new scene's) + 3 alpha sprites + text window
// with glyphs + the 565-alias alpha pass + the old-scene snapshot composite. The palette
// is rebuilt every frame; the vague width sweeps 0..255 over the run.
// B11: an untextured full-screen pass against a full clear.
#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include <pspdisplay.h>

#include "gesuite.h"

#define SPR 256

static uint32_t *g_bg_swz;
static uint32_t *g_spr_swz[3];
static uint8_t *g_atlas_swz; // T4 256x64
static uint32_t *g_atlas_pal;

static void make_b5_assets(void) {
    if (g_bg_swz) {
        return;
    }
    uint32_t *tmp = g_ge.rb2; // scratch for linear versions
    g_bg_swz = (uint32_t *)memalign(64, FB_BYTES);
    for (int y = 0; y < SCR_H; y++) {
        for (int x = 0; x < FB_STRIDE; x++) {
            const int i = y * FB_STRIDE + x;
            tmp[i] = (g_ge.grad[i] & 0x00FFFFFFu) ^ (g_ge.noise[i] & 0x000F0F0Fu);
        }
    }
    swizzle_tex((uint8_t *)g_bg_swz, (const uint8_t *)tmp, FB_STRIDE * 4, SCR_H);
    for (int s = 0; s < 3; s++) {
        g_spr_swz[s] = (uint32_t *)memalign(64, SPR * SPR * 4);
        for (int y = 0; y < SPR; y++) {
            for (int x = 0; x < SPR; x++) {
                const int dx = x - SPR / 2, dy = y - SPR / 2;
                const int d2 = dx * dx + dy * dy;
                int a = 255 - (d2 - 100 * 100) / 40; // soft-edged disc
                a = a < 0 ? 0 : (a > 255 ? 255 : a);
                const uint32_t r = (uint32_t)((x * (s + 1) * 37) & 0xFF), g = (uint32_t)(y & 0xFF),
                               b = (uint32_t)((64 * s + x / 2) & 0xFF);
                tmp[y * SPR + x] = ((uint32_t)a << 24) | (b << 16) | (g << 8) | r;
            }
        }
        swizzle_tex((uint8_t *)g_spr_swz[s], (const uint8_t *)tmp, SPR * 4, SPR);
    }
    // Glyph atlas: 16x4 cells of 16x16, blocky random glyphs, index 15 opaque, 0 clear.
    uint8_t *lin = (uint8_t *)tmp;
    uint32_t seed = 0x6A7B8C9Du;
    memset(lin, 0, 128 * 64);
    for (int cell = 0; cell < 64; cell++) {
        const int cx = (cell % 16) * 16, cy = (cell / 16) * 16;
        for (int by = 0; by < 4; by++) {
            for (int bx = 0; bx < 4; bx++) {
                const int on = (xs32(&seed) & 3) != 0;
                for (int y = 0; y < 4; y++) {
                    for (int x = 0; x < 4; x++) {
                        const int px = cx + bx * 4 + x, py = cy + by * 4 + y;
                        const uint8_t v = (uint8_t)(on ? 15 : 0);
                        uint8_t *p = &lin[py * 128 + px / 2];
                        *p = (uint8_t)((px & 1) ? ((*p & 0x0F) | (v << 4)) : ((*p & 0xF0) | v));
                    }
                }
            }
        }
    }
    g_atlas_swz = (uint8_t *)memalign(64, 128 * 64);
    swizzle_tex(g_atlas_swz, lin, 128, 64);
    g_atlas_pal = (uint32_t *)memalign(64, 16 * 4);
    for (int i = 0; i < 16; i++) {
        g_atlas_pal[i] = i == 0 ? 0 : (((uint32_t)(i * 17) << 24) | 0x00F0F0F0u);
    }
    sceKernelDcacheWritebackAll();
}

static void emit_scene(void) {
    // Background, opaque: RGB only, the alpha byte (the transition mask) stays.
    sceGuEnable(GU_TEXTURE_2D);
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    ge_texmode(GU_PSM_8888, 1);
    ge_tex(g_bg_swz, FB_STRIDE, 9, 9);
    ge_texflush();
    ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
    // Three sprites, alpha-blended.
    sceGuEnable(GU_BLEND);
    sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
    static const int sx[3] = {-20, 120, 260}, sy[3] = {10, 30, 0};
    for (int s = 0; s < 3; s++) {
        ge_texmode(GU_PSM_8888, 1);
        ge_tex(g_spr_swz[s], SPR, 8, 8);
        ge_texflush();
        ge_strips_t(sx[s], sy[s], sx[s] + SPR, sy[s] + SPR, 0, 0, 64, 1, 1);
    }
    // Text window: translucent box, then 3 lines x 40 glyphs from a T4 atlas.
    sceGuDisable(GU_TEXTURE_2D);
    ge_sprite_c(10, 178, 470, 266, 0xA0281810u);
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(GU_PSM_T4, 1);
    ge_tex(g_atlas_swz, 256, 8, 6);
    ge_texflush();
    sceGuClutMode(GU_PSM_8888, 0, 0xFF, 0);
    sceGuClutLoad(2, g_atlas_pal);
    VtxT *v = (VtxT *)sceGuGetMemory((int)(240 * sizeof(VtxT)));
    for (int line = 0; line < 3; line++) {
        for (int i = 0; i < 40; i++) {
            const int g = line * 40 + i, cell = (g * 7) % 64;
            const int u = (cell % 16) * 16, vv = (cell / 16) * 16;
            const int x = 20 + i * 11, y = 186 + line * 26;
            VtxT *q = &v[2 * g];
            q[0].u = (uint16_t)u;
            q[0].v = (uint16_t)vv;
            q[0].x = (int16_t)x;
            q[0].y = (int16_t)y;
            q[0].z = 0;
            q[1].u = (uint16_t)(u + 16);
            q[1].v = (uint16_t)(vv + 16);
            q[1].x = (int16_t)(x + 16);
            q[1].y = (int16_t)(y + 16);
            q[1].z = 0;
        }
    }
    sceGuDrawArray(GU_SPRITES, VTX_T, 240, NULL, v);
    sceGuDisable(GU_BLEND);
    sceGuDisable(GU_TEXTURE_2D);
}

static void *build_frame(uint32_t back) {
    gl_begin();
    ge_state_reset();
    ge_fb(back, GU_PSM_8888, FB_STRIDE);
    emit_alias_pass(back, NULL, 0); // CLUT loaded by the per-frame direct list
    emit_scene();
    emit_composite(VRAM_ABS(OFF_SCRATCH));
    return gl_end();
}

void b5_transition(const Clock *c, int with_sas) {
    const int frames = g_ge.frames;
    ui_status("B5 full transition %d frames @%s%s", frames, c->tag, with_sas ? " +SAS" : "");
    res_prefix("b5.%s.%s.", c->tag, with_sas ? "sas" : "nosas");
    make_b5_assets();
    ge_upload(OFF_SCRATCH, g_ge.snap, FB_BYTES);
    gl_reset();
    void *fl[2];
    fl[0] = build_frame(OFF_FB0);
    fl[1] = build_frame(OFF_FB1);

    uint32_t *ge_us = (uint32_t *)malloc((size_t)frames * sizeof(uint32_t));
    uint32_t *vc = (uint32_t *)malloc((size_t)frames * sizeof(uint32_t));
    if (!ge_us || !vc) {
        res_str("error", "out of memory");
        free(ge_us);
        free(vc);
        return;
    }
    sas_set_running(with_sas);
    const uint32_t grains0 = sas_grains();
    uint8_t lut[256];
    sceDisplayWaitVblankStart();
    for (int f = 0; f < frames; f++) {
        const int b = f & 1;
        const uint32_t t = (uint32_t)(((uint64_t)(f % 100) * T_ONE) / 99);
        int vague = f * 256 / frames;
        vague = vague > 255 ? 255 : vague;
        ramp_lut(lut, t, vague);
        uint16_t *pal = g_ge.pal16[b];
        clut_5650_from_lut(pal, lut);
        sceKernelDcacheWritebackRange(pal, 512);
        const uint64_t t0 = now_us();
        gl_direct_begin();
        sceGuClutMode(GU_PSM_5650, 0, 0xFF, 0);
        sceGuClutLoad(16, pal);
        sceGuCallList(fl[b]);
        gl_direct_end_sync();
        ge_us[f] = (uint32_t)(now_us() - t0);
        sceDisplayWaitVblankStart();
        // Inside vblank: switch now, so the next frame never draws into the shown buffer.
        sceDisplaySetFrameBuf(VRAM_ABS(b ? OFF_FB1 : OFF_FB0), FB_STRIDE, PSP_DISPLAY_PIXEL_FORMAT_8888,
                              PSP_DISPLAY_SETBUF_IMMEDIATE);
        vc[f] = (uint32_t)sceDisplayGetVcount();
        if ((f % 30) == 0) {
            ui_power_tick();
            exit_checkpoint();
        }
    }
    const uint32_t grains = sas_grains() - grains0;
    sas_set_running(0);
    int dropped = 0;
    for (int f = 1; f < frames; f++) {
        const int d = (int)(vc[f] - vc[f - 1]);
        dropped += d > 1 ? d - 1 : 0;
    }
    Summary s;
    res_summary("ge_us", ge_us, frames, &s);
    res_int("dropped_vblanks", dropped);
    res_int("sas_grains", grains);
    free(ge_us);
    free(vc);

    // B13: a deterministic frame for cross-renderer comparison (t = 0.5, V = 128).
    ramp_lut(lut, T_ONE / 2, 128);
    clut_5650_from_lut(g_ge.pal16[0], lut);
    sceKernelDcacheWritebackRange(g_ge.pal16[0], 512);
    fb_load(OFF_FB0, g_ge.noise);
    gl_direct_begin();
    sceGuClutMode(GU_PSM_5650, 0, 0xFF, 0);
    sceGuClutLoad(16, g_ge.pal16[0]);
    sceGuCallList(fl[0]);
    gl_direct_end_sync();
    fb_read(g_ge.rb, OFF_FB0);
    res_hex("frame_crc", fb_crc(g_ge.rb));
    char what[64];
    snprintf(what, sizeof(what), "B5 %s p99<=14ms, 0 dropped", with_sas ? "+SAS" : "noSAS");
    res_verdict("verdict", s.p99 <= 14000 && dropped == 0, what);
    ge_show(OFF_FB1);
    ui_repaint();
    res_flush();
}

// ---------------------------------------------------------------------------------------
// B11

void b11_untextured(const Clock *c) {
    ui_status("B11 untextured pass vs clear @%s", c->tag);
    res_prefix("b11.%s.", c->tag);
    gl_reset();
    void *l[6];
    gl_begin();
    ge_state_reset();
    sceGuClearColor(0xFF203040u);
    sceGuClear(GU_COLOR_BUFFER_BIT);
    l[0] = gl_end();
    gl_begin();
    ge_state_reset();
    sceGuClearColor(0xFF203040u);
    sceGuClear(GU_COLOR_BUFFER_BIT | GU_FAST_CLEAR_BIT);
    l[1] = gl_end();
    gl_begin();
    ge_state_reset();
    sceGuClearColor(0xFF203040u);
    sceGuClearStencil(0);
    sceGuClear(GU_COLOR_BUFFER_BIT | GU_STENCIL_BUFFER_BIT);
    l[2] = gl_end();
    gl_begin();
    ge_state_reset();
    ge_sprite_c(0, 0, SCR_W, SCR_H, 0xFF203040u);
    l[3] = gl_end();
    gl_begin();
    ge_state_reset();
    sceGuEnable(GU_BLEND);
    sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
    ge_sprite_c(0, 0, SCR_W, SCR_H, 0x80203040u);
    sceGuDisable(GU_BLEND);
    l[4] = gl_end();
    gl_begin();
    ge_state_reset();
    for (int x = 0; x < SCR_W; x += 64) {
        ge_sprite_c(x, 0, x + 64 < SCR_W ? x + 64 : SCR_W, SCR_H, 0xFF203040u);
    }
    l[5] = gl_end();
    static const char *names[] = {"clear_color",   "clear_color_fast", "clear_color_stencil",
                                  "sprite_opaque", "sprite_blend",     "strips64_opaque"};
    Summary s[6];
    for (int i = 0; i < 6; i++) {
        char k[64];
        snprintf(k, sizeof(k), "%s.us", names[i]);
        time_list(k, l[i], g_ge.reps, &s[i]);
    }
    if (s[0].mean_milli > 0) {
        res_milli("sprite_opaque_vs_clear_ratio", s[3].mean_milli * 1000 / s[0].mean_milli);
    }
    res_flush();
}
