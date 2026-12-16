// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// B9: colour filters.
//  - 3-pass depal colour matrix: the 8888 framebuffer read as a T32 index texture, CLUT
//    shift 0/8/16 picks R/G/B, each pass looks up that channel's contribution and the
//    passes add up (FIX 0xFF blend factors pass colours through exactly).
//  - the same in place, in 32x64 tiles (one tile = 8 KiB, the texture cache size): exact
//    only if the cache keeps the tile across the three passes.
//  - T16 from a 5650 buffer (fields 5/6/5 as indices).
//  - negative via logic op (~dst) and via reverse blend (white - dst).
//  - CPU pre-filter of a RAM image.
#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include "gesuite.h"

static uint32_t (*g_lut)[256];   // 3 x 256 CLUT entries (64-byte aligned)
static uint32_t (*g_lut10)[256]; // CPU lanes

typedef struct {
    int psm;      // T32 or T16
    uint32_t src; // VRAM offset of the source buffer
    int shift[3];
    int mask[3];
} DepalCfg;

static void emit_depal_passes(const DepalCfg *d, uint32_t dst) {
    ge_fb(dst, GU_PSM_8888, FB_STRIDE);
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(d->psm, 0);
    ge_tex(VRAM_ABS(d->src), FB_STRIDE, 9, 9);
    ge_texflush();
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGB);
    for (int p = 0; p < 3; p++) {
        sceGuClutMode(GU_PSM_8888, d->shift[p], d->mask[p], 0);
        sceGuClutLoad(256 * 4 / 32, g_lut[p]);
        if (p == 0) {
            sceGuDisable(GU_BLEND);
        } else {
            sceGuEnable(GU_BLEND);
            sceGuBlendFunc(GU_ADD, GU_FIX, GU_FIX, 0xFFFFFF, 0xFFFFFF);
        }
        ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
    }
    sceGuDisable(GU_BLEND);
    sceGuDisable(GU_TEXTURE_2D);
    ge_fb(OFF_FB0, GU_PSM_8888, FB_STRIDE);
}

static void emit_depal_tiled_inplace(void) {
    ge_fb(OFF_FB0, GU_PSM_8888, FB_STRIDE);
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(GU_PSM_T32, 0);
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGB);
    for (int ty = 0; ty < SCR_H; ty += 64) {
        const int th = ty + 64 <= SCR_H ? 64 : SCR_H - ty;
        for (int tx = 0; tx < SCR_W; tx += 32) {
            ge_texflush();
            ge_tex(VRAM_ABS(OFF_FB0 + (uint32_t)(ty * FB_STRIDE + tx) * 4), FB_STRIDE, 5, 6);
            for (int p = 0; p < 3; p++) {
                sceGuClutMode(GU_PSM_8888, 8 * p, 0xFF, 0);
                sceGuClutLoad(256 * 4 / 32, g_lut[p]);
                if (p == 0) {
                    sceGuDisable(GU_BLEND);
                } else {
                    sceGuEnable(GU_BLEND);
                    sceGuBlendFunc(GU_ADD, GU_FIX, GU_FIX, 0xFFFFFF, 0xFFFFFF);
                }
                ge_sprite_t(tx, ty, tx + 32, ty + th, 0, 0, 32, th);
            }
        }
    }
    sceGuDisable(GU_BLEND);
    sceGuDisable(GU_TEXTURE_2D);
}

// Compares a filtered readback with the integer LUT model and the exact reference.
static void check_filter(const char *base, const uint32_t *out, const uint32_t *src, const ColorMatrix *cm, int is565,
                         int *bitexact_out, int *within2_out) {
    int bitexact = 0, within2 = 0, worst = 0;
    const uint16_t *src16 = (const uint16_t *)src;
    for (int y = 0; y < SCR_H; y++) {
        for (int x = 0; x < SCR_W; x++) {
            const int i = y * FB_STRIDE + x;
            uint32_t model, exact;
            if (is565) {
                model = cm_apply_lut_565((const uint32_t (*)[256])g_lut, src16[i]);
                exact = cm_apply_exact_565(cm, src16[i]);
            } else {
                model = cm_apply_lut((const uint32_t (*)[256])g_lut, src[i]);
                exact = cm_apply_exact(cm, src[i]);
            }
            bitexact += ((out[i] ^ model) & 0x00FFFFFFu) == 0;
            const int e = rgb_max_absdiff(out[i], exact);
            within2 += e <= 2;
            worst = e > worst ? e : worst;
        }
    }
    char k[96];
    snprintf(k, sizeof(k), "%s.bitexact_vs_model", base);
    res_int(k, bitexact);
    snprintf(k, sizeof(k), "%s.within_2lsb_vs_exact", base);
    res_int(k, within2);
    snprintf(k, sizeof(k), "%s.worst_lsb_vs_exact", base);
    res_int(k, worst);
    snprintf(k, sizeof(k), "%s.crc", base);
    res_hex(k, fb_crc(out));
    *bitexact_out = bitexact;
    *within2_out = within2;
}

void b9_filters(const Clock *c) {
    ui_status("B9 colour filters @%s", c->tag);
    res_prefix("b9.%s.", c->tag);
    if (!g_lut) {
        g_lut = (uint32_t (*)[256])memalign(64, 3 * 256 * 4);
        g_lut10 = (uint32_t (*)[256])memalign(64, 3 * 256 * 4);
    }
    static const struct {
        const char *name;
        const ColorMatrix *cm;
    } mats[] = {{"grey", &CM_GREY}, {"sepia", &CM_SEPIA}};
    int depal_ok = 1, cpu_ok = 1;
    char base[48], k[96];

    for (int mi = 0; mi < 2; mi++) {
        const ColorMatrix *cm = mats[mi].cm;
        cm_build_luts(cm, g_lut);
        sceKernelDcacheWritebackRange(g_lut, 3 * 256 * 4);

        // 3-pass depal from the 8888 framebuffer into the scratch buffer.
        fb_load(OFF_FB0, g_ge.noise);
        DepalCfg d32 = {GU_PSM_T32, OFF_FB0, {0, 8, 16}, {0xFF, 0xFF, 0xFF}};
        gl_reset();
        gl_begin();
        ge_state_reset();
        emit_depal_passes(&d32, OFF_SCRATCH);
        void *list = gl_end();
        gl_run(list);
        fb_read(g_ge.rb, OFF_SCRATCH);
        int bx, w2;
        snprintf(base, sizeof(base), "%s.depal3", mats[mi].name);
        check_filter(base, g_ge.rb, g_ge.noise, cm, 0, &bx, &w2);
        Summary s;
        snprintf(k, sizeof(k), "%s.us", base);
        time_list(k, list, g_ge.reps, &s);
        depal_ok &= w2 == SCR_PIXELS && s.p99 <= 4000;

        // The same in place, 32x64 tiles.
        fb_load(OFF_FB0, g_ge.noise);
        gl_reset();
        gl_begin();
        ge_state_reset();
        emit_depal_tiled_inplace();
        list = gl_end();
        gl_run(list);
        fb_read(g_ge.rb, OFF_FB0);
        snprintf(base, sizeof(base), "%s.tiled_inplace", mats[mi].name);
        check_filter(base, g_ge.rb, g_ge.noise, cm, 0, &bx, &w2);
        snprintf(k, sizeof(k), "%s.bitexact", base);
        res_str(k, bx == SCR_PIXELS ? "yes" : "no (dropped)");
        snprintf(k, sizeof(k), "%s.us", base);
        time_list(k, list, g_ge.reps, &s); // timing only: content is re-filtered each run

        // T16 from a 5650 buffer.
        uint16_t *src16 = (uint16_t *)g_ge.rb2;
        for (int i = 0; i < FB_STRIDE * SCR_H; i++) {
            src16[i] = ge_8888_to_565(g_ge.noise[i]);
        }
        sceGuSync(0, 0);
        ge_upload(OFF_FB0, src16, FB_STRIDE * SCR_H * 2);
        cm_build_luts_565(cm, g_lut);
        sceKernelDcacheWritebackRange(g_lut, 3 * 256 * 4);
        DepalCfg d16 = {GU_PSM_T16, OFF_FB0, {0, 5, 11}, {0x1F, 0x3F, 0x1F}};
        gl_reset();
        gl_begin();
        ge_state_reset();
        emit_depal_passes(&d16, OFF_SCRATCH);
        list = gl_end();
        gl_run(list);
        fb_read(g_ge.rb, OFF_SCRATCH);
        snprintf(base, sizeof(base), "%s.t16_from_5650", mats[mi].name);
        check_filter(base, g_ge.rb, g_ge.rb2, cm, 1, &bx, &w2);
        snprintf(k, sizeof(k), "%s.us", base);
        time_list(k, list, g_ge.reps, &s);

        // CPU pre-filter of a RAM image (alpha kept).
        cm_build_luts10(cm, g_lut10);
        uint32_t *dst = g_ge.rb2;
        const int reps = g_env.smoke ? 2 : 10;
        static uint32_t cpu_us[16];
        for (int r = 0; r < reps; r++) {
            const uint64_t t0 = now_us();
            for (int y = 0; y < SCR_H; y++) {
                const uint32_t *sp = g_ge.noise + y * FB_STRIDE;
                uint32_t *dp = dst + y * FB_STRIDE;
                for (int x = 0; x < SCR_W; x++) {
                    const uint32_t px = sp[x];
                    dp[x] = cm_apply_lut10((const uint32_t (*)[256])g_lut10, px) | (px & 0xFF000000u);
                }
            }
            cpu_us[r] = (uint32_t)(now_us() - t0);
        }
        cm_build_luts(cm, g_lut); // the model the CPU result must equal
        snprintf(base, sizeof(base), "%s.cpu", mats[mi].name);
        check_filter(base, dst, g_ge.noise, cm, 0, &bx, &w2);
        snprintf(k, sizeof(k), "%s.us", base);
        res_summary(k, cpu_us, reps, &s);
        cpu_ok &= bx == SCR_PIXELS && s.p99 <= 8000;
        exit_checkpoint();
    }

    // Negative: logic op ~dst, and white - dst by reverse blend.
    int neg_ok = 1;
    for (int mode = 0; mode < 2; mode++) {
        fb_load(OFF_FB0, g_ge.noise);
        gl_reset();
        gl_begin();
        ge_state_reset();
        if (mode == 0) {
            sceGuEnable(GU_COLOR_LOGIC_OP);
            sceGuLogicalOp(GU_INVERTED);
        } else {
            sceGuEnable(GU_BLEND);
            sceGuBlendFunc(GU_SUBTRACT, GU_FIX, GU_FIX, 0xFFFFFF, 0xFFFFFF);
        }
        ge_sprite_c(0, 0, SCR_W, SCR_H, 0xFFFFFFFFu);
        ge_state_reset();
        void *list = gl_end();
        gl_run(list);
        fb_read(g_ge.rb, OFF_FB0);
        int exact = 0, alpha_kept = 0;
        for (int y = 0; y < SCR_H; y++) {
            for (int x = 0; x < SCR_W; x++) {
                const int i = y * FB_STRIDE + x;
                exact += ((g_ge.rb[i] ^ ~g_ge.noise[i]) & 0x00FFFFFFu) == 0;
                alpha_kept += (g_ge.rb[i] >> 24) == (g_ge.noise[i] >> 24);
            }
        }
        const char *nm = mode == 0 ? "negative_logicop" : "negative_subtract";
        snprintf(k, sizeof(k), "%s.exact", nm);
        res_int(k, exact);
        snprintf(k, sizeof(k), "%s.alpha_kept", nm);
        res_int(k, alpha_kept);
        snprintf(k, sizeof(k), "%s.crc", nm);
        res_hex(k, fb_crc(g_ge.rb));
        Summary s;
        snprintf(k, sizeof(k), "%s.us", nm);
        time_list(k, list, g_ge.reps, &s);
        neg_ok &= exact == SCR_PIXELS;
    }
    res_int("pixels", SCR_PIXELS);
    res_verdict("verdict_depal", depal_ok, "B9 depal <=2 LSB, p99 <= 4 ms");
    res_verdict("verdict_negative", neg_ok, "B9 negatives exact");
    res_verdict("verdict_cpu", cpu_ok, "B9 CPU filter p99 <= 8 ms");
    res_flush();
}
