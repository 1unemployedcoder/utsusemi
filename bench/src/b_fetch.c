// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// B1: texture fetch cost matrix, after pspautotests gpu/timing/blittiming. Full-screen
// 480x272 draws into an 8888 framebuffer: format x RAM/VRAM x swizzled/linear x strip
// width x 1:1 / 2:1 (each texel stretched to two pixels horizontally, the pattern of the
// alias pass) x blend off/on (SRC_ALPHA, ONE_MINUS_SRC_ALPHA). Texel values do not
// change the cost, so one noise buffer serves every format.
#include <stdio.h>

#include "gesuite.h"

typedef struct {
    const char *name;
    int psm;
    int clut;
    int dxt;
} TexFmt;

static const TexFmt FMTS[] = {
    {"8888", GU_PSM_8888, 0, 0}, {"5650", GU_PSM_5650, 0, 0}, {"4444", GU_PSM_4444, 0, 0}, {"t8", GU_PSM_T8, 1, 0},
    {"t4", GU_PSM_T4, 1, 0},     {"dxt1", GU_PSM_DXT1, 0, 1}, {"dxt5", GU_PSM_DXT5, 0, 1},
};
static const int STRIPS[] = {32, 64, 128, 480};

typedef struct {
    const TexFmt *f;
    const void *tex;
    int swz, strip, scale, blend;
} B1Cfg;

static void b1_build(const B1Cfg *c) {
    ge_state_reset();
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(c->f->psm, c->swz);
    ge_tex(c->tex, FB_STRIDE, 9, 9);
    ge_texflush();
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    if (c->f->clut) {
        sceGuClutMode(GU_PSM_8888, 0, 0xFF, 0);
        sceGuClutLoad(256 * 4 / 32, g_ge.pal32[1]);
    }
    if (c->blend) {
        sceGuEnable(GU_BLEND);
        sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
    }
    ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, c->strip, 1, c->scale);
    sceGuDisable(GU_BLEND);
    sceGuDisable(GU_TEXTURE_2D);
}

void b1_fetch(const Clock *c, int with_sas) {
    const int reps = g_env.smoke ? 1 : 8;
    ui_status("B1 fetch matrix @%s%s", c->tag, with_sas ? " +SAS" : "");
    // CLUT for T8/T4: noise colours with varied alpha (only the timing matters).
    for (int i = 0; i < 256; i++) {
        g_ge.pal32[1][i] = g_ge.noise[i];
    }
    sceKernelDcacheWritebackRange(g_ge.pal32[1], 1024);
    ge_upload(OFF_SCRATCH, g_ge.noise, FB_BYTES); // the VRAM copy of the texture

    sas_set_running(with_sas);
    const uint32_t grains0 = sas_grains();
    res_prefix("b1.%s.%s.", c->tag, with_sas ? "sas" : "nosas");
    int configs = 0, ok24 = 0;
    // Per class (format, location, layout): best 1:1 ns/px over strip widths, blend off/on.
    long long best_cls[7][2][2][2];
    for (int i = 0; i < 7 * 2 * 2 * 2; i++) {
        (&best_cls[0][0][0][0])[i] = -1;
    }
    for (size_t fi = 0; fi < sizeof(FMTS) / sizeof(FMTS[0]); fi++) {
        for (int loc = 0; loc < 2; loc++) {
            for (int swz = 0; swz < 2; swz++) {
                if (FMTS[fi].dxt && swz) {
                    continue; // DXT has no swizzled layout; recorded once below
                }
                for (size_t si = 0; si < sizeof(STRIPS) / sizeof(STRIPS[0]); si++) {
                    for (int scale = 1; scale <= 2; scale++) {
                        for (int blend = 0; blend < 2; blend++) {
                            B1Cfg cfg = {&FMTS[fi], loc ? VRAM_ABS(OFF_SCRATCH) : (const void *)g_ge.noise,
                                         swz,       STRIPS[si],
                                         scale,     blend};
                            gl_reset();
                            gl_begin();
                            b1_build(&cfg);
                            void *list = gl_end();
                            gl_run(list); // warm-up
                            uint32_t best = 0xFFFFFFFFu;
                            uint64_t sum = 0;
                            for (int r = 0; r < reps; r++) {
                                const uint32_t us = gl_run(list);
                                sum += us;
                                best = us < best ? us : best;
                            }
                            // ns per pixel in thousandths: mean_us * 1e6 / pixels
                            const long long ns_px_milli =
                                (long long)((sum * 1000000ull) / (unsigned long long)reps / SCR_PIXELS);
                            char k[96];
                            const char *base_fmt = "%s.%s.%s.w%d.x%d.bl%d.";
                            char base[64];
                            snprintf(base, sizeof(base), base_fmt, FMTS[fi].name, loc ? "vram" : "ram",
                                     swz ? "swz" : "lin", STRIPS[si], scale, blend);
                            snprintf(k, sizeof(k), "%sus_min", base);
                            res_int(k, best);
                            snprintf(k, sizeof(k), "%sns_px", base);
                            res_milli(k, ns_px_milli);
                            configs++;
                            if (ns_px_milli <= 24000) {
                                ok24++;
                            }
                            long long *bc = &best_cls[fi][loc][swz][blend];
                            if (scale == 1 && (*bc < 0 || ns_px_milli < *bc)) {
                                *bc = ns_px_milli;
                            }
                        }
                    }
                }
                exit_checkpoint();
                ui_power_tick();
            }
        }
    }
    for (size_t fi = 0; fi < sizeof(FMTS) / sizeof(FMTS[0]); fi++) {
        for (int loc = 0; loc < 2; loc++) {
            for (int swz = 0; swz < 2; swz++) {
                for (int blend = 0; blend < 2; blend++) {
                    const long long b = best_cls[fi][loc][swz][blend];
                    if (b < 0) {
                        continue;
                    }
                    char k[96];
                    snprintf(k, sizeof(k), "class.%s.%s.%s.bl%d.best_ns_px", FMTS[fi].name, loc ? "vram" : "ram",
                             swz ? "swz" : "lin", blend);
                    res_milli(k, b);
                    snprintf(k, sizeof(k), "class.%s.%s.%s.bl%d.le24", FMTS[fi].name, loc ? "vram" : "ram",
                             swz ? "swz" : "lin", blend);
                    res_int(k, b <= 24000);
                }
            }
        }
    }
    res_int("configs", configs);
    res_int("configs_le_24ns_px", ok24);
    res_str("dxt_swizzled", "not applicable");
    res_int("sas_grains", (long long)(sas_grains() - grains0));
    sas_set_running(0);
    res_flush();
}
