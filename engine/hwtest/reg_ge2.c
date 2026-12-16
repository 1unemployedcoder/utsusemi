// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: PSPSDK pspgu.h (BSD) on the blend equations and factors and on GU_TFX_ADD (Cv = Cf + Ct,
// Av = At Af), as ruling W4-R23 cites it; the GE's blend product (provenance.md PF-13).
// The GE regression probes of the coverage composites, the lights and the diffusion's warp on the PSP (testing.md
// T-HW-REG; rulings W4-R23, LR-39, LR-40, LR-41), each one frame compared on every pixel with its exact model:
// REVERSE_SUBTRACT; the other operand's colour and its complement as the destination factor (the band times the
// frame) and as the source factor; TFX_ADD's saturated colour and its alpha At Af (which formula: the coverage band's
// first step); raw scissor commands in the middle of a list; the modulation of every texel byte by every vertex byte
// (one rounding per pass); bilinear sampling of a T32 texture before or after its palette (the lights' alpha sum); the
// rotated quad's texture coordinates and edges; a VRAM copy into a band right after a draw that sampled it (the warp's
// and the blur's band copies).

#include <stdio.h>
#include <string.h>

#include "base/base.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "reg.h"
#include "sys/sys.h"
#include "vram/vram.h"

#define W      US_VRAM_SCREEN_W
#define H      US_VRAM_SCREEN_H
#define STRIDE US_VRAM_STRIDE_PX
#define SIDE   256u
#define SUB    US_GPU_SUB
#define BLACK  0xFF000000u

static struct {
    us_dma_buf_t ramp;  // SIDE x 8 8888: texel u has every byte u
    us_dma_buf_t aramp; // SIDE x 8 8888: white with alpha u
    us_dma_buf_t coord; // SIDE x SIDE 8888: red u, green v, blue 0
    us_dma_buf_t t32;   // SIDE x 8 8888: alpha a random byte per column (a T32 index by its top byte)
    uint32_t pal[256];  // the T32 palette: grey of i * i / 255, alpha 255
    bool made;
    uint32_t match; // the formula a probe found
} s;

static uint32_t sat(uint32_t v) {
    return v > 255u ? 255u : v;
}

static void make(void) {
    if (s.made) {
        return;
    }
    s.ramp = hw_take(SIDE * 8u * 4u);
    s.aramp = hw_take(SIDE * 8u * 4u);
    s.coord = hw_take(SIDE * SIDE * 4u);
    s.t32 = hw_take(SIDE * 8u * 4u);
    uint32_t *r = s.ramp.ptr;
    uint32_t *a = s.aramp.ptr;
    uint32_t *q = s.t32.ptr;
    uint32_t seed = 0x7E327E32u;
    for (uint32_t i = 0; i < SIDE * 8u; i++) {
        r[i] = (i % SIDE) * 0x01010101u;
        a[i] = (i % SIDE) << 24 | 0x00FFFFFFu;
        q[i] = i < SIDE ? (hw_rand(&seed) & 0xFF000000u) | 0x00123456u : q[i % SIDE];
    }
    uint32_t *c = s.coord.ptr;
    for (uint32_t v = 0; v < SIDE; v++) {
        for (uint32_t u = 0; u < SIDE; u++) {
            c[v * SIDE + u] = 0xFF000000u | v << 8 | u;
        }
    }
    for (uint32_t i = 0; i < 256u; i++) {
        const uint32_t g = i * i / 255u;
        s.pal[i] = 0xFF000000u | g * 0x010101u;
    }
    us_sys_dma_to_device(&s.ramp, 0, s.ramp.bytes);
    us_sys_dma_to_device(&s.aramp, 0, s.aramp.bytes);
    us_sys_dma_to_device(&s.coord, 0, s.coord.bytes);
    us_sys_dma_to_device(&s.t32, 0, s.t32.bytes);
    s.made = true;
}

static us_gpu_tex_t tex(const us_dma_buf_t *b, uint32_t log2_h) {
    return (us_gpu_tex_t){.ram = b, .stride_px = SIDE, .log2_w = 8u, .log2_h = (uint8_t)log2_h};
}

static const us_gpu_rect_t k_full = {0, 0, (int16_t)W, (int16_t)H};

// ---- the blend equations and factors (W4-R23's coverage band) ----------------------------------------------------

typedef struct blend_case_t {
    us_gpu_blend_t b;
    uint32_t (*want)(uint32_t src, uint32_t dst);
} blend_case_t;
static const blend_case_t *s_blend;

// The noise drawn over the gradient through the case's blend.
static void draw_blend(void *arg) {
    (void)arg;
    hw_image_draw(HW_IMG_GRADIENT);
    us_gpu_blend(&s_blend->b);
    hw_image_draw(HW_IMG_NOISE);
    us_gpu_blend(NULL);
}

static uint32_t want_blend(uint32_t x, uint32_t y) {
    return s_blend->want(hw_image_px(HW_IMG_NOISE, x, y), hw_image_px(HW_IMG_GRADIENT, x, y));
}

static uint32_t revsub(uint32_t src, uint32_t dst) { // dst x C0 - src x 50, at least 0
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        const uint32_t d = hw_mul(hw_ch(dst, k), 0xC0u);
        const uint32_t m = hw_mul(hw_ch(src, k), 0x50u);
        out |= (d > m ? d - m : 0u) << (8u * k);
    }
    return out;
}

static uint32_t other_dst(uint32_t src, uint32_t dst) { // the frame times the source's colour
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        out |= hw_mul(hw_ch(dst, k), hw_ch(src, k)) << (8u * k);
    }
    return out;
}

static uint32_t one_minus_other_dst(uint32_t src, uint32_t dst) { // the frame times the source's complement
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        out |= hw_mul(hw_ch(dst, k), 255u - hw_ch(src, k)) << (8u * k);
    }
    return out;
}

static uint32_t other_src(uint32_t src, uint32_t dst) { // the source times the frame's colour, plus the frame x 40
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        out |= sat(hw_mul(hw_ch(src, k), hw_ch(dst, k)) + hw_mul(hw_ch(dst, k), 0x40u)) << (8u * k);
    }
    return out;
}

static const blend_case_t k_blends[4] = {
    {{US_GPU_BLEND_REVERSE_SUBTRACT, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX, 0x00505050u, 0x00C0C0C0u}, revsub},
    {{US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_OTHER, 0u, 0u}, other_dst},
    {{US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_ONE_MINUS_OTHER, 0u, 0u}, one_minus_other_dst},
    {{US_GPU_BLEND_ADD, US_GPU_FACTOR_OTHER, US_GPU_FACTOR_FIX, 0u, 0x00404040u}, other_src},
};
static const char *const k_blend_name[4] = {"reverse_subtract", "other_dst", "one_minus_other_dst", "other_src"};

// ---- TFX_ADD: the colour saturated, the alpha At Af ---------------------------------------------------------------

#define ADD_COLOUR 0x00406090u // the vertex colour added to the ramp

static const uint32_t k_af[4] = {0x00u, 0x55u, 0xAAu, 0xFFu};

static void draw_tex_add(void *arg) {
    (void)arg;
    us_gpu_fill(&k_full, BLACK);
    us_gpu_tex_t t = tex(&s.ramp, 3u);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    us_gpu_tex_add(0xFF000000u | ADD_COLOUR);
    const us_gpu_rect_t uv = {0, 0, 256, 8};
    us_gpu_sprite(&(us_gpu_rect_t){0, 0, 256, 8}, &uv);
    // the alpha: white plus white saturates, so a blend by the source alpha writes 255 x Av
    t = tex(&s.aramp, 3u);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_blend_t b = {US_GPU_BLEND_ADD, US_GPU_FACTOR_SRC_ALPHA, US_GPU_FACTOR_FIX, 0u, 0u};
    us_gpu_blend(&b);
    for (uint32_t i = 0; i < 4u; i++) {
        us_gpu_tex_add(k_af[i] << 24 | 0x00FFFFFFu);
        us_gpu_sprite(&(us_gpu_rect_t){0, (int16_t)(16u + 8u * i), 256, (int16_t)(24u + 8u * i)}, &uv);
    }
    us_gpu_blend(NULL);
    us_gpu_modulate(0xFFFFFFFFu);
}

static uint32_t want_tex_add(uint32_t x, uint32_t y) {
    (void)y;
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        out |= sat(x + hw_ch(ADD_COLOUR, k)) << (8u * k);
    }
    return out;
}

static void tex_add_probe(void) {
    hw_probe("tex_add.colour", draw_tex_add, want_tex_add, &(us_gpu_rect_t){0, 0, 256, 8}, false, 0u,
             "TFX_ADD's colour is not the texel plus the vertex colour, saturated");
    const uint32_t *fb = hw_frame_px();
    uint32_t match = HW_FORMULAS;
    for (uint32_t f = 0; f < HW_FORMULAS; f++) {
        uint32_t bad = 0;
        for (uint32_t i = 0; i < 4u; i++) {
            for (uint32_t x = 0; x < SIDE; x++) {
                bad += hw_ch(fb[(20u + 8u * i) * STRIDE + x], 0) != hw_mul(255u, hw_formula(f, x, k_af[i])) ? 1u : 0u;
            }
        }
        char k[64];
        (void)snprintf(k, sizeof k, "reg.ge.tex_add.alpha.%s_bad", hw_formula_name[f]);
        hw_put_u(k, bad);
        match = bad == 0u && match == HW_FORMULAS ? f : match;
    }
    hw_put("reg.ge.tex_add.alpha.formula", match < HW_FORMULAS ? hw_formula_name[match] : "none of the four");
    const uint32_t m = hw_measure("reg.ge.tex_add.alpha.as_modulate", match < HW_FORMULAS ? 1u : 0u);
    hw_verdict("reg.ge.tex_add.alpha", m == 1u,
               "TFX_ADD's alpha At Af matches none of the modulation's formulas (the coverage band's first step)");
}

// ---- raw scissor commands in the middle of a list ----------------------------------------------------------------

static const us_gpu_rect_t k_sc1 = {40, 30, 200, 120};
static const us_gpu_rect_t k_sc2 = {150, 90, 300, 200};

static bool inside(const us_gpu_rect_t *r, uint32_t x, uint32_t y) {
    return (int32_t)x >= r->x0 && (int32_t)x < r->x1 && (int32_t)y >= r->y0 && (int32_t)y < r->y1;
}

static void draw_scissor(void *arg) {
    (void)arg;
    const us_gpu_surface_t back = us_gpu_back_buffer();
    hw_image_draw(HW_IMG_GRADIENT);
    us_gpu_scissor(&k_sc1);
    us_gpu_fill(&k_full, 0xFFFFFFFFu);
    us_gpu_scissor(&k_sc2);
    hw_image_draw(HW_IMG_NOISE);
    us_gpu_target(&back); // the whole target again
    us_gpu_fill(&(us_gpu_rect_t){0, 250, (int16_t)W, 260}, 0xFF00FF00u);
}

static uint32_t want_scissor(uint32_t x, uint32_t y) {
    if (y >= 250u && y < 260u) {
        return 0x0000FF00u;
    }
    if (inside(&k_sc2, x, y)) {
        return hw_image_px(HW_IMG_NOISE, x, y) & 0x00FFFFFFu;
    }
    return inside(&k_sc1, x, y) ? 0x00FFFFFFu : hw_image_px(HW_IMG_GRADIENT, x, y) & 0x00FFFFFFu;
}

// ---- the modulation of every texel byte by every vertex byte -----------------------------------------------------

static void draw_rounding(void *arg) {
    const bool alpha = *(const bool *)arg;
    us_gpu_fill(&k_full, BLACK);
    us_gpu_tex_t t = tex(alpha ? &s.aramp : &s.ramp, 3u);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    if (alpha) {
        const us_gpu_blend_t b = {US_GPU_BLEND_ADD, US_GPU_FACTOR_SRC_ALPHA, US_GPU_FACTOR_FIX, 0u, 0u};
        us_gpu_blend(&b);
    }
    const us_gpu_rect_t uv = {0, 0, 256, 1};
    for (uint32_t g = 0; g < 256u; g++) {
        us_gpu_modulate(alpha ? g << 24 | 0x00FFFFFFu : g * 0x01010101u);
        us_gpu_sprite(&(us_gpu_rect_t){0, (int16_t)g, 256, (int16_t)(g + 1u)}, &uv);
    }
    us_gpu_blend(NULL);
    us_gpu_modulate(0xFFFFFFFFu);
}

static void rounding_probe(bool alpha) {
    const char *part = alpha ? "alpha" : "colour";
    char k[64];
    hw_stage(alpha ? "reg ge rounding alpha" : "reg ge rounding colour");
    (void)hw_ge_us(draw_rounding, &alpha);
    const uint32_t *fb = hw_frame_px();
    uint32_t match = HW_FORMULAS;
    for (uint32_t f = 0; f < HW_FORMULAS; f++) {
        uint32_t bad = 0;
        for (uint32_t g = 0; g < 256u; g++) {
            for (uint32_t x = 0; x < SIDE; x++) {
                const uint32_t m = hw_formula(f, x, g);
                bad += hw_ch(fb[g * STRIDE + x], 0) != (alpha ? hw_mul(255u, m) : m) ? 1u : 0u;
            }
        }
        (void)snprintf(k, sizeof k, "reg.ge.rounding.%s.%s_bad", part, hw_formula_name[f]);
        hw_put_u(k, bad);
        match = bad == 0u && match == HW_FORMULAS ? f : match;
    }
    (void)snprintf(k, sizeof k, "reg.ge.rounding.%s.formula", part);
    hw_put(k, match < HW_FORMULAS ? hw_formula_name[match] : "none of the four");
    (void)snprintf(k, sizeof k, "reg.ge.rounding.%s.crc", part);
    hw_put_x(k, us_base_crc32(0u, hw_frame_px(), STRIDE * 256u * 4u));
    (void)snprintf(k, sizeof k, "reg.ge.rounding.%s.matched", part);
    const uint32_t m = hw_measure(k, match < HW_FORMULAS ? 1u : 0u);
    (void)snprintf(k, sizeof k, "reg.ge.rounding.%s", part);
    hw_verdict(k, m == 1u, "a texel byte modulated by a vertex byte matches none of the four formulas");
}

// ---- T32 sampled bilinearly: the palette before or after the filter ---------------------------------------------

static void draw_t32(void *arg) {
    (void)arg;
    us_gpu_fill(&k_full, BLACK);
    uint32_t *pal = us_gpu_list_memory(sizeof s.pal);
    memcpy(pal, s.pal, sizeof s.pal);
    us_gpu_clut(pal, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 24u); // the index: the texel's alpha byte
    us_gpu_tex_t t = tex(&s.t32, 3u);
    t.format = US_GPU_FORMAT_T32;
    t.linear = true;
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    // the quad moved right by half a pixel (as the half-texel probe of reg_ge.c): pixel x samples halfway between
    // texels x - 1 and x
    const us_gpu_quad_t q = {SUB / 2, 0, 256 * SUB + SUB / 2, 8 * SUB, 0, 0, 256 * SUB, 8 * SUB};
    us_gpu_sprite_fine(&q, 0u);
}

static uint32_t t32_index(uint32_t x) {
    const uint32_t *q = s.t32.ptr;
    return q[x] >> 24;
}

static void t32_probe(void) {
    hw_stage("reg ge t32 bilinear");
    (void)hw_ge_us(draw_t32, NULL);
    const uint32_t *fb = hw_frame_px();
    uint32_t after_bad = 0;
    uint32_t before_bad = 0;
    uint32_t diff = 0;
    for (uint32_t x = 1; x < 256u; x++) {
        const uint32_t got = hw_ch(fb[4u * STRIDE + x], 0);
        const uint32_t a = (hw_ch(s.pal[t32_index(x - 1u)], 0) + hw_ch(s.pal[t32_index(x)], 0)) / 2u;
        const uint32_t b = hw_ch(s.pal[(t32_index(x - 1u) + t32_index(x)) / 2u], 0);
        const uint32_t d = got > a ? got - a : a - got;
        diff = d > diff ? d : diff;
        after_bad += d > 1u ? 1u : 0u;
        before_bad += got != b ? 1u : 0u;
    }
    hw_put_u("reg.ge.t32_bilinear.after_bad", after_bad);
    hw_put_u("reg.ge.t32_bilinear.before_bad", before_bad);
    hw_put_u("reg.ge.t32_bilinear.after_max_diff", diff);
    hw_put("reg.ge.t32_bilinear.order",
           after_bad == 0u ? "after the palette" : (before_bad == 0u ? "before the palette" : "neither"));
    const uint32_t bad = hw_measure("reg.ge.t32_bilinear.bad_px", after_bad);
    hw_verdict("reg.ge.t32_bilinear", bad == 0u,
               "a T32 texture sampled bilinearly is not the mean of its palette's colours (the lights' alpha sum)");
}

// ---- the rotated quad: texture coordinates and edges ---------------------------------------------------------------

typedef struct rot_t {
    const char *name;
    float cx, cy; // the quad's centre on the screen (pixels)
    float cs, sn; // cos and sin of its angle
    float hw, hh; // half its size (texels = pixels: drawn 1:1)
} rot_t;

static const rot_t k_rot[2] = {
    {"rotated", 240.0f, 136.0f, 0.8660254f, 0.5f, 100.0f, 80.0f},      // 30 degrees inside the screen
    {"rotated_cut", 420.0f, 30.0f, -0.8660254f, 0.5f, 120.0f, 100.0f}, // 150 degrees, cut by the screen's corner
};
static const rot_t *s_rot;

// Corner k's screen position (pixels) of the quad, its texture coordinate in texels.
static void corner(const rot_t *r, uint32_t k, float *x, float *y, float *u, float *v) {
    const float su = k == 1u || k == 2u ? 1.0f : -1.0f;
    const float sv = k >= 2u ? 1.0f : -1.0f;
    const float lx = su * r->hw;
    const float ly = sv * r->hh;
    *x = r->cx + lx * r->cs - ly * r->sn;
    *y = r->cy + lx * r->sn + ly * r->cs;
    *u = 128.0f + lx;
    *v = 128.0f + ly;
}

static int32_t to_sub(float v) {
    return (int32_t)(v * (float)SUB + (v >= 0.0f ? 0.5f : -0.5f));
}

static void draw_rot(void *arg) {
    (void)arg;
    us_gpu_fill(&k_full, 0xFFFF0000u); // blue: the texture has none
    const us_gpu_tex_t t = tex(&s.coord, 8u);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    us_gpu_vertex_t v[4];
    for (uint32_t k = 0; k < 4u; k++) {
        float x = 0.0f;
        float y = 0.0f;
        float u = 0.0f;
        float w = 0.0f;
        corner(s_rot, k, &x, &y, &u, &w);
        v[k] = (us_gpu_vertex_t){to_sub(x), to_sub(y), to_sub(u), to_sub(w)};
    }
    us_gpu_quad4(v);
}

// The texel the centre of pixel (x, y) maps to (texels) and how deep inside the quad it lies (pixels: negative
// outside).
static void map_centre(const rot_t *r, uint32_t x, uint32_t y, float *u, float *v, float *depth) {
    const float dx = (float)x + 0.5f - r->cx;
    const float dy = (float)y + 0.5f - r->cy;
    const float lx = dx * r->cs + dy * r->sn;
    const float ly = -dx * r->sn + dy * r->cs;
    *u = 128.0f + lx;
    *v = 128.0f + ly;
    const float ex = r->hw - (lx < 0.0f ? -lx : lx);
    const float ey = r->hh - (ly < 0.0f ? -ly : ly);
    *depth = ex < ey ? ex : ey;
}

static float frac_dist(float v) { // the distance to the nearest whole number
    const float f = v - (float)(int32_t)v;
    return f < 0.5f ? f : 1.0f - f;
}

static void rot_probe(const rot_t *r) {
    s_rot = r;
    hw_stage(r->name[7] == '\0' ? "reg ge rotated" : "reg ge rotated cut");
    (void)hw_ge_us(draw_rot, NULL);
    const uint32_t *fb = hw_frame_px();
    const float tol = 2.0f / 16.0f;     // an edge's rounding: the GE's sixteenth and the corners' own to it
    const float tex_tol = 2.0f / 16.0f; // the coordinates' interpolation (the render smoke's bound, record 256)
    uint32_t coord_bad = 0;
    uint32_t edge_bad = 0;
    uint32_t drawn = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            float u = 0.0f;
            float v = 0.0f;
            float depth = 0.0f;
            map_centre(r, x, y, &u, &v, &depth);
            const uint32_t px = fb[y * STRIDE + x];
            const bool is = hw_ch(px, 2) == 0u;
            drawn += is ? 1u : 0u;
            if ((depth >= tol && !is) || (depth <= -tol && is)) {
                edge_bad++;
            }
            if (is && depth >= tol && frac_dist(u) >= tex_tol && frac_dist(v) >= tex_tol) {
                const uint32_t eu = u < 0.0f ? 0u : (u > 255.0f ? 255u : (uint32_t)u);
                const uint32_t ev = v < 0.0f ? 0u : (v > 255.0f ? 255u : (uint32_t)v);
                coord_bad += hw_ch(px, 0) != eu || hw_ch(px, 1) != ev ? 1u : 0u;
            }
        }
    }
    char k[64];
    (void)snprintf(k, sizeof k, "reg.ge.%s.drawn", r->name);
    hw_put_u(k, drawn);
    (void)snprintf(k, sizeof k, "reg.ge.%s.crc", r->name);
    hw_put_x(k, us_base_crc32(0u, fb, STRIDE * H * 4u));
    (void)snprintf(k, sizeof k, "reg.ge.%s.coord_bad", r->name);
    const uint32_t cb = hw_measure(k, coord_bad);
    (void)snprintf(k, sizeof k, "reg.ge.%s.edge_bad", r->name);
    const uint32_t eb = hw_measure(k, edge_bad);
    (void)snprintf(k, sizeof k, "reg.ge.%s", r->name);
    hw_verdict(k, cb == 0u && eb == 0u && drawn > 0u,
               "a rotated quad's pixel took a texel 2/16 off its centre's, or its edge is 2/16 px off");
}

// ---- a VRAM copy into a band right after a draw sampled it -------------------------------------------------------

#define BAND_ROWS 64u
#define AT1       100u // the rows the first draw from the band lands on
#define AT2       180u // and the second

static void draw_copy_after(void *arg) {
    (void)arg;
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t band = {
        .offset = us_vram_alloc(US_VRAM_BLUR_BAND_A).offset, .stride_px = STRIDE, .w = W, .h = BAND_ROWS};
    const us_gpu_rect_t rows = {0, 0, (int16_t)W, (int16_t)BAND_ROWS};
    const us_gpu_tex_t bt = {.offset = band.offset, .stride_px = STRIDE, .log2_w = 9u, .log2_h = 6u};
    hw_image_draw(HW_IMG_GRADIENT);
    us_gpu_copy(&back, &rows, &band, 0u, 0u); // the band holds the gradient's first rows
    us_gpu_tex_bind(&bt, US_GPU_ORIGIN_VRAM_COPY);
    us_gpu_sprite(&(us_gpu_rect_t){0, (int16_t)AT1, (int16_t)W, (int16_t)(AT1 + BAND_ROWS)}, &rows);
    // new rows into the frame, copied into the band right after the draw that sampled it
    const us_gpu_tex_t nt = tex(&s.coord, 8u);
    us_gpu_tex_bind(&nt, US_GPU_ORIGIN_RAM);
    us_gpu_sprite(&(us_gpu_rect_t){0, 0, 256, (int16_t)BAND_ROWS}, &(us_gpu_rect_t){0, 0, 256, (int16_t)BAND_ROWS});
    us_gpu_copy(&back, &rows, &band, 0u, 0u);
    us_gpu_tex_bind(&bt, US_GPU_ORIGIN_VRAM_COPY);
    us_gpu_sprite(&(us_gpu_rect_t){0, (int16_t)AT2, (int16_t)W, (int16_t)(AT2 + BAND_ROWS)}, &rows);
}

static uint32_t new_row(uint32_t x, uint32_t y) {
    return x < 256u ? (y << 8 | x) : hw_image_px(HW_IMG_GRADIENT, x, y) & 0x00FFFFFFu;
}

static uint32_t want_copy_after(uint32_t x, uint32_t y) {
    if (y >= AT1 && y < AT1 + BAND_ROWS) {
        return hw_image_px(HW_IMG_GRADIENT, x, y - AT1) & 0x00FFFFFFu; // the band's first content
    }
    if (y >= AT2 && y < AT2 + BAND_ROWS) {
        return new_row(x, y - AT2);
    }
    return y < BAND_ROWS ? new_row(x, y) : hw_image_px(HW_IMG_GRADIENT, x, y) & 0x00FFFFFFu;
}

// ---- the probes ----------------------------------------------------------------------------------------------------

void hw_reg_ge2(void) {
    hw_images_make();
    make();
    static const char *const k_why[4] = {
        "REVERSE_SUBTRACT is not the destination term less the source term, floored at 0",
        "the source's colour as the destination factor does not multiply the frame by it",
        "its complement as the destination factor does not multiply the frame by 1 - it",
        "the destination's colour as the source factor does not multiply the source by it",
    };
    for (uint32_t i = 0; i < 4u; i++) {
        s_blend = &k_blends[i];
        char name[48];
        (void)snprintf(name, sizeof name, "blend.%s", k_blend_name[i]);
        hw_probe(name, draw_blend, want_blend, &k_full, false, 0u, k_why[i]);
    }
    tex_add_probe();
    hw_probe("scissor_mid_list", draw_scissor, want_scissor, &k_full, false, 0u,
             "a scissor set in the middle of a list did not cut the draws after it exactly, or was not reset");
    rounding_probe(false);
    rounding_probe(true);
    t32_probe();
    rot_probe(&k_rot[0]);
    rot_probe(&k_rot[1]);
    hw_probe("copy_after_draw", draw_copy_after, want_copy_after, &k_full, false, 0u,
             "a VRAM copy into a band overtook the draw before it that sampled the band (the warp's and the blur's)");
}
