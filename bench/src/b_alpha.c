// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Alpha-byte items: B2 (alpha survives ordinary drawing), B3 (565-alias alpha write and
// the order-independent variant), B4 (destination-alpha composite), B6 (fallbacks),
// B10 (palette updated every frame), B12 (does dither change an 8888 framebuffer).
#include <stdio.h>
#include <string.h>

#include "gesuite.h"

static void key2(char *k, size_t n, const char *a, const char *b) {
    snprintf(k, n, "%s.%s", a, b);
}

// ---------------------------------------------------------------------------------------
// B2

static void b2_op(void *arg) {
    const int op = *(const int *)arg;
    ge_state_reset();
    switch (op) {
    case 0: // opaque textured draw
        sceGuEnable(GU_TEXTURE_2D);
        ge_texmode(GU_PSM_8888, 0);
        ge_tex(g_ge.grad, FB_STRIDE, 9, 9);
        ge_texflush();
        sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
        ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
        break;
    case 1: // SRC_ALPHA-blended draw (gradient alpha varies per pixel)
        sceGuEnable(GU_TEXTURE_2D);
        ge_texmode(GU_PSM_8888, 0);
        ge_tex(g_ge.grad, FB_STRIDE, 9, 9);
        ge_texflush();
        sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
        sceGuEnable(GU_BLEND);
        sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
        ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
        break;
    case 2: // colour-only clear with a non-zero alpha in the clear colour
        sceGuClearColor(0xC3A5F00Fu);
        sceGuClear(GU_COLOR_BUFFER_BIT);
        break;
    case 3: // logic-op draw
        sceGuEnable(GU_COLOR_LOGIC_OP);
        sceGuLogicalOp(GU_XOR);
        ge_sprite_c(0, 0, SCR_W, SCR_H, 0xA5C3E1F0u);
        break;
    default: // flat untextured opaque draw with vertex alpha 0x80
        ge_sprite_c(0, 0, SCR_W, SCR_H, 0x80406080u);
        break;
    }
    ge_state_reset();
}

void b2_alpha_survives(const Clock *c) {
    static const char *names[] = {"opaque_tex", "blend_src_alpha", "clear_color_only", "logic_xor", "flat_untextured"};
    ui_status("B2 alpha survives @%s", c->tag);
    res_prefix("b2.%s.", c->tag);
    int all = 1;
    for (int op = 0; op < 5; op++) {
        fb_load(OFF_FB0, g_ge.noise);
        gl_direct(b2_op, &op);
        fb_read(g_ge.rb, OFF_FB0);
        const int same = count_alpha_equal(g_ge.rb, g_ge.noise);
        char k[64];
        key2(k, sizeof(k), names[op], "alpha_unchanged");
        res_int(k, same);
        key2(k, sizeof(k), names[op], "crc");
        res_hex(k, fb_crc(g_ge.rb));
        all &= same == SCR_PIXELS;
    }
    res_int("pixels", SCR_PIXELS);
    res_verdict("verdict", all, "B2 alpha byte survives");
    res_flush();
}

// ---------------------------------------------------------------------------------------
// B3

typedef struct {
    uint32_t t;
    int vague;
} RampCase;

static const RampCase RAMP_CASES[] = {
    {T_ONE / 2, 64}, {T_ONE / 4, 1}, {3 * (T_ONE / 4), 255}, {T_ONE / 2, 0}, {(T_ONE / 10) * 3, 128},
};
#define N_RAMP_CASES ((int)(sizeof(RAMP_CASES) / sizeof(RAMP_CASES[0])))

static void record_alpha_match(const char *base, const AlphaMatch *am) {
    char k[96];
    key2(k, sizeof(k), base, "alpha_exact");
    res_int(k, am->exact);
    key2(k, sizeof(k), base, "alpha_shift_p1");
    res_int(k, am->shift_p1);
    key2(k, sizeof(k), base, "alpha_shift_m1");
    res_int(k, am->shift_m1);
    key2(k, sizeof(k), base, "alpha_shift_down1");
    res_int(k, am->shift_vp1);
    key2(k, sizeof(k), base, "alpha_shift_up1");
    res_int(k, am->shift_vm1);
}

static int count_alias_model(const uint32_t *fb, const uint8_t lut[256]) {
    // Exact sampling: the 8888 pixel becomes A = ramp, G = ramp, R = B = 0.
    int n = 0;
    for (int y = 0; y < SCR_H; y++) {
        for (int x = 0; x < SCR_W; x++) {
            const uint32_t a = lut[g_ge.mask[y * FB_STRIDE + x]];
            n += fb[y * FB_STRIDE + x] == ((a << 24) | (a << 8));
        }
    }
    return n;
}

static void *build_alias(const uint16_t *pal, int strip) {
    gl_reset();
    gl_begin();
    ge_state_reset();
    emit_alias_pass(OFF_FB0, pal, strip);
    return gl_end();
}

static void *build_dprime(const uint32_t *pal32) {
    gl_reset();
    gl_begin();
    ge_state_reset();
    emit_dprime_pass(OFF_FB0, pal32);
    return gl_end();
}

void b3_alias(const Clock *c) {
    ui_status("B3 565-alias alpha write @%s", c->tag);
    res_prefix("b3.%s.", c->tag);
    uint8_t lut[256];
    int d_ok = 1, dp_ok = 1;
    for (int i = 0; i < N_RAMP_CASES; i++) {
        ramp_lut(lut, RAMP_CASES[i].t, RAMP_CASES[i].vague);
        clut_5650_from_lut(g_ge.pal16[0], lut);
        clut_dprime_from_lut(g_ge.pal32[0], lut);
        sceKernelDcacheWritebackRange(g_ge.pal16[0], 512);
        sceKernelDcacheWritebackRange(g_ge.pal32[0], 1024);
        char base[64];
        for (int variant = 0; variant < 2; variant++) {
            const int strip = variant ? 64 : 0;
            fb_load(OFF_FB0, g_ge.noise);
            gl_run(build_alias(g_ge.pal16[0], strip));
            fb_read(g_ge.rb, OFF_FB0);
            AlphaMatch am;
            alpha_match(g_ge.rb, lut, &am);
            snprintf(base, sizeof(base), "case%d.d.%s", i, variant ? "strip64" : "sprite");
            record_alpha_match(base, &am);
            char k[96];
            key2(k, sizeof(k), base, "pixel_model_exact");
            res_int(k, count_alias_model(g_ge.rb, lut));
            key2(k, sizeof(k), base, "crc");
            res_hex(k, fb_crc(g_ge.rb));
            d_ok &= alpha_match_pass(&am);
        }
        fb_load(OFF_FB0, g_ge.noise);
        gl_run(build_dprime(g_ge.pal32[0]));
        fb_read(g_ge.rb, OFF_FB0);
        AlphaMatch am;
        alpha_match(g_ge.rb, lut, &am);
        snprintf(base, sizeof(base), "case%d.dprime", i);
        record_alpha_match(base, &am);
        const int rgb_same = count_rgb_equal(g_ge.rb, g_ge.noise);
        char k[96];
        key2(k, sizeof(k), base, "rgb_unchanged");
        res_int(k, rgb_same);
        key2(k, sizeof(k), base, "crc");
        res_hex(k, fb_crc(g_ge.rb));
        dp_ok &= alpha_match_pass(&am) && rgb_same == SCR_PIXELS;
        exit_checkpoint();
    }
    res_int("pixels", SCR_PIXELS);
    res_flush();

    // Timing with the first case's CLUT.
    ramp_lut(lut, RAMP_CASES[0].t, RAMP_CASES[0].vague);
    clut_5650_from_lut(g_ge.pal16[0], lut);
    clut_dprime_from_lut(g_ge.pal32[0], lut);
    sceKernelDcacheWritebackRange(g_ge.pal16[0], 512);
    sceKernelDcacheWritebackRange(g_ge.pal32[0], 1024);
    Summary s_sprite, s_strip, s_dp;
    time_list("d.sprite.us", build_alias(g_ge.pal16[0], 0), g_ge.reps * 2, &s_sprite);
    time_list("d.strip64.us", build_alias(g_ge.pal16[0], 64), g_ge.reps * 2, &s_strip);
    time_list("dprime.us", build_dprime(g_ge.pal32[0]), g_ge.reps * 2, &s_dp);
    const uint32_t best_p99 = s_sprite.p99 < s_strip.p99 ? s_sprite.p99 : s_strip.p99;
    res_verdict("d.verdict_alpha", d_ok, "B3 (d) alpha == ramp[mask]");
    res_verdict("d.verdict_time", best_p99 <= 1500, "B3 (d) p99 <= 1.5 ms");
    res_verdict("dprime.verdict_alpha_rgb", dp_ok, "B3 (d') alpha ok, RGB kept");
    res_verdict("dprime.verdict_time", s_dp.p99 <= 1500, "B3 (d') p99 <= 1.5 ms");
    res_flush();
}

// ---------------------------------------------------------------------------------------
// B4

static void b4_scene(void *arg) {
    (void)arg;
    ge_state_reset();
    emit_alias_pass(OFF_FB0, g_ge.pal16[0], 0);
    emit_fill_from(OFF_FB0, g_ge.grad, GU_PSM_8888, 0); // new scene, opaque
}

void b4_composite(const Clock *c) {
    ui_status("B4 dst-alpha composite @%s", c->tag);
    res_prefix("b4.%s.", c->tag);
    uint8_t lut[256];
    ramp_lut(lut, T_ONE / 2, 128);
    clut_5650_from_lut(g_ge.pal16[0], lut);
    sceKernelDcacheWritebackRange(g_ge.pal16[0], 512);
    ge_upload(OFF_SCRATCH, g_ge.snap, FB_BYTES);

    fb_load(OFF_FB0, g_ge.noise);
    gl_direct(b4_scene, NULL);
    fb_read(g_ge.rb, OFF_FB0); // before: RGB = new scene, alpha = ramp
    gl_reset();
    gl_begin();
    ge_state_reset();
    emit_composite(VRAM_ABS(OFF_SCRATCH));
    void *list = gl_end();
    gl_run(list);
    fb_read(g_ge.rb2, OFF_FB0); // after

    int within1 = 0, exact = 0, alpha_kept = 0, worst = 0;
    for (int y = 0; y < SCR_H; y++) {
        for (int x = 0; x < SCR_W; x++) {
            const int i = y * FB_STRIDE + x;
            const uint32_t want = ge_dst_alpha_composite(g_ge.snap[i], g_ge.rb[i]);
            const int e = rgb_max_absdiff(g_ge.rb2[i], want);
            within1 += e <= 1;
            exact += e == 0;
            worst = e > worst ? e : worst;
            alpha_kept += (g_ge.rb2[i] >> 24) == (g_ge.rb[i] >> 24);
        }
    }
    res_int("within_1lsb", within1);
    res_int("exact", exact);
    res_int("worst_lsb", worst);
    res_int("alpha_kept", alpha_kept);
    res_hex("crc", fb_crc(g_ge.rb2));
    Summary s;
    time_list("composite.us", list, g_ge.reps, &s);
    res_verdict("verdict", within1 == SCR_PIXELS && alpha_kept == SCR_PIXELS, "B4 composite within 1 LSB");
    res_flush();
}

// ---------------------------------------------------------------------------------------
// B6

static void emit_bitplanes(const uint32_t *pal32) {
    // One stencil clear (alpha = 0, colour untouched), then one pass per alpha bit: the
    // alpha test keeps texels whose ramp has bit b set, stencil REPLACE 0xFF writes only
    // bit b through the alpha write mask, RGB is masked off.
    sceGuClearStencil(0);
    sceGuClear(GU_STENCIL_BUFFER_BIT);
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(GU_PSM_T8, 1);
    ge_tex(VRAM_ABS(OFF_MASK), FB_STRIDE, 9, 9);
    ge_texflush();
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    sceGuClutMode(GU_PSM_8888, 0, 0xFF, 0);
    sceGuClutLoad(256 * 4 / 32, pal32);
    sceGuEnable(GU_STENCIL_TEST);
    sceGuStencilFunc(GU_ALWAYS, 0xFF, 0xFF);
    sceGuStencilOp(GU_KEEP, GU_KEEP, GU_REPLACE);
    sceGuEnable(GU_ALPHA_TEST);
    for (int b = 0; b < 8; b++) {
        sceGuAlphaFunc(GU_EQUAL, 1 << b, 1 << b);
        ge_pmask(0xFFFFFF, 0xFFu & ~(1u << b));
        ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
    }
    sceGuDisable(GU_ALPHA_TEST);
    sceGuDisable(GU_STENCIL_TEST);
    sceGuDisable(GU_TEXTURE_2D);
    ge_pmask(0, 0);
}

void b6_fallbacks(const Clock *c) {
    ui_status("B6 fallbacks (a') bit-planes, (b) CPU @%s", c->tag);
    res_prefix("b6.%s.", c->tag);
    uint8_t lut[256];
    int a_ok = 1;
    void *list = NULL;
    for (int i = 0; i < 3; i++) {
        ramp_lut(lut, RAMP_CASES[i].t, RAMP_CASES[i].vague);
        clut_alpha8888_from_lut(g_ge.pal32[0], lut);
        sceKernelDcacheWritebackRange(g_ge.pal32[0], 1024);
        fb_load(OFF_FB0, g_ge.noise);
        gl_reset();
        gl_begin();
        ge_state_reset();
        emit_bitplanes(g_ge.pal32[0]);
        list = gl_end();
        gl_run(list);
        fb_read(g_ge.rb, OFF_FB0);
        AlphaMatch am;
        alpha_match(g_ge.rb, lut, &am);
        char base[32];
        snprintf(base, sizeof(base), "a.case%d", i);
        record_alpha_match(base, &am);
        const int rgb_same = count_rgb_equal(g_ge.rb, g_ge.noise);
        char k[64];
        key2(k, sizeof(k), base, "rgb_unchanged");
        res_int(k, rgb_same);
        a_ok &= am.exact == SCR_PIXELS && rgb_same == SCR_PIXELS;
    }
    Summary sa;
    time_list("a.us", list, g_ge.reps, &sa);
    res_verdict("a.verdict_alpha", a_ok, "B6 (a') alpha exact, RGB kept");
    res_verdict("a.verdict_time", sa.p99 <= 6000, "B6 (a') p99 <= 6 ms");
    res_flush();

    // (b): the CPU writes ramp[mask] into the alpha bytes of a RAM snapshot each frame,
    // then writes the data cache back so the GE sees it.
    uint32_t *s = g_ge.rb2;
    memcpy(s, g_ge.snap, FB_BYTES);
    const int frames = g_env.smoke ? 2 : 30;
    static uint32_t cpu_us[64], wb_range_us[64];
    for (int f = 0; f < frames; f++) {
        const uint32_t t = (uint32_t)((uint64_t)f * T_ONE / (uint32_t)(frames - 1));
        const uint64_t t0 = now_us();
        ramp_lut(lut, t, 64);
        uint8_t *s8 = (uint8_t *)s;
        for (int y = 0; y < SCR_H; y++) {
            const uint8_t *m = g_ge.mask + y * FB_STRIDE;
            uint8_t *d = s8 + (size_t)y * FB_STRIDE * 4 + 3;
            for (int x = 0; x < SCR_W; x++) {
                d[4 * x] = lut[m[x]];
            }
        }
        sceKernelDcacheWritebackAll();
        cpu_us[f] = (uint32_t)(now_us() - t0);
        // The same writeback by range, timed alone (the cache is clean now, so this is the
        // cost of walking 557,056 bytes of range).
        const uint64_t t1 = now_us();
        sceKernelDcacheWritebackRange(s, FB_BYTES);
        wb_range_us[f] = (uint32_t)(now_us() - t1);
    }
    // Verify through the uncached mirror that memory (not just the cache) holds the alpha.
    const volatile uint32_t *unc = (const volatile uint32_t *)((uintptr_t)s | 0x40000000u);
    int b_match = 0;
    for (int y = 0; y < SCR_H; y++) {
        for (int x = 0; x < SCR_W; x++) {
            b_match += (unc[y * FB_STRIDE + x] >> 24) == lut[g_ge.mask[y * FB_STRIDE + x]];
        }
    }
    res_int("b.alpha_in_memory", b_match);
    Summary sb;
    res_summary("b.cpu_us", cpu_us, frames, &sb);
    res_summary("b.wb_range_clean_us", wb_range_us, frames, NULL);
    res_verdict("b.verdict_time", sb.p99 <= 3000 && b_match == SCR_PIXELS, "B6 (b) CPU p99 <= 3 ms");
    res_flush();
}

// ---------------------------------------------------------------------------------------
// B10

void b10_palette(const Clock *c) {
    ui_status("B10 palette every frame @%s", c->tag);
    res_prefix("b10.%s.", c->tag);
    const int frames = g_ge.b10_frames;
    uint8_t lut[256];
    int ok = 1;
    for (int variant = 0; variant < 2; variant++) {
        int wrong = 0;
        for (int f = 0; f < frames; f++) {
            const uint32_t t = (uint32_t)((uint64_t)f * T_ONE / (uint32_t)(frames - 1));
            ramp_lut(lut, t, 64);
            uint16_t *pal = variant == 0 ? g_ge.pal16[f & 1] : g_ge.pal16[0];
            clut_5650_from_lut(pal, lut);
            sceKernelDcacheWritebackRange(pal, 512);
            gl_reset();
            gl_begin();
            ge_state_reset();
            emit_alias_pass(OFF_FB0, pal, 0);
            gl_run(gl_end());
            fb_read(g_ge.rb, OFF_FB0);
            AlphaMatch am;
            alpha_match(g_ge.rb, lut, &am);
            wrong += !alpha_match_pass(&am);
            if ((f & 15) == 0) {
                exit_checkpoint();
                ui_power_tick();
            }
        }
        res_int(variant == 0 ? "pingpong.wrong_frames" : "same_buffer.wrong_frames", wrong);
        ok &= wrong == 0;
    }
    res_int("frames", frames);

    // CLUT load cost: CLOAD of 16 blocks (256 x 5650) and 32 blocks (256 x 8888).
    gl_reset();
    gl_begin();
    void *empty = gl_end();
    gl_begin();
    sceGuClutMode(GU_PSM_5650, 0, 0xFF, 0);
    sceGuClutLoad(16, g_ge.pal16[0]);
    void *l16 = gl_end();
    gl_begin();
    sceGuClutMode(GU_PSM_8888, 0, 0xFF, 0);
    sceGuClutLoad(32, g_ge.pal32[0]);
    void *l32 = gl_end();
    Summary se, s16, s32;
    time_list("empty.us", empty, g_ge.reps * 2, &se);
    time_list("clut5650_load.us", l16, g_ge.reps * 2, &s16);
    time_list("clut8888_load.us", l32, g_ge.reps * 2, &s32);
    res_verdict("verdict", ok, "B10 palette per frame, 0 wrong frames");
    res_flush();
}

// ---------------------------------------------------------------------------------------
// B12

static int g_b12_mode, g_b12_dither;

static void b12_draw(void *arg) {
    (void)arg;
    static const ScePspIMatrix4 dm = {{-4, 0, -3, 1}, {2, -2, 3, -1}, {-3, 1, -4, 0}, {3, -1, 2, -2}};
    ge_state_reset();
    sceGuSetDither(&dm);
    if (g_b12_dither) {
        sceGuEnable(GU_DITHER);
    }
    if (g_b12_mode == 2) {
        // Gouraud-shaded full-screen quad.
        VtxC *v = (VtxC *)sceGuGetMemory(4 * sizeof(VtxC));
        const uint32_t col[4] = {0xFF000000u, 0xFF0000FFu, 0xFFFF0000u, 0xFF00FF00u};
        const int16_t xs[4] = {0, SCR_W, 0, SCR_W}, ys[4] = {0, 0, SCR_H, SCR_H};
        for (int i = 0; i < 4; i++) {
            v[i].color = col[i];
            v[i].x = xs[i];
            v[i].y = ys[i];
            v[i].z = 0;
            v[i].pad = 0;
        }
        sceGuDrawArray(GU_TRIANGLE_STRIP, VTX_C, 4, NULL, v);
    } else {
        sceGuEnable(GU_TEXTURE_2D);
        ge_texmode(GU_PSM_8888, 0);
        ge_tex(g_ge.grad, FB_STRIDE, 9, 9);
        ge_texflush();
        sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
        if (g_b12_mode == 1) {
            sceGuEnable(GU_BLEND);
            sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
        }
        ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
    }
    ge_state_reset();
}

void b12_dither(const Clock *c) {
    static const char *names[] = {"tex_replace", "tex_blend", "gouraud"};
    ui_status("B12 dither on 8888 @%s", c->tag);
    res_prefix("b12.%s.", c->tag);
    int any = 0;
    for (int mode = 0; mode < 3; mode++) {
        g_b12_mode = mode;
        g_b12_dither = 0;
        fb_load(OFF_FB0, g_ge.noise);
        gl_direct(b12_draw, NULL);
        fb_read(g_ge.rb, OFF_FB0);
        g_b12_dither = 1;
        fb_load(OFF_FB0, g_ge.noise);
        gl_direct(b12_draw, NULL);
        fb_read(g_ge.rb2, OFF_FB0);
        const int changed = SCR_PIXELS - count_rgb_equal(g_ge.rb, g_ge.rb2);
        char k[64];
        key2(k, sizeof(k), names[mode], "pixels_changed");
        res_int(k, changed);
        key2(k, sizeof(k), names[mode], "crc_dither_on");
        res_hex(k, fb_crc(g_ge.rb2));
        any |= changed > 0;
    }
    res_str("dither_changes_8888", any ? "yes" : "no");
    res_flush();
}
