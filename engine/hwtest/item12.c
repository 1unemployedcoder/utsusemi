// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Check 3 item 12 (ruling LR-162; redesigned by lane BENCH2, ruling LR-178, and lane COSTFIT, ruling LR-191): the GE
// rates the cost model lacks, each the difference of two cases that differ in it alone, every case made large enough
// that each difference is milliseconds. Every frame is timed on two clocks: the GE's own (hw_ge_time: its signal at
// the list's head and its finish, stamped in the GE's interrupt, where no thread's scheduling enters) and the main
// thread's. The rounds run twice: first with no load beside them (`quiet`: the reader stopped, the mixer parked),
// then beside the real load (`load`, the cost model's condition), so that the noise's sources separate: the
// measurement point (thread against GE clock), the load (load against quiet on the GE's clock) and the GE's own.
//
// The first GE-stamped run (2026-12-10) identified eight rates but left four: blending, class G's first pass and the
// one-row strips came out below zero (quiet: -20, -18 and -109 us on 5.4 ms, intervals a few us wide) and bilinear
// sampling wide beside the load. Its round drew every case once with the order rotating, so `tiles`, the baseline of
// five pairs, followed `big_half` (another texture) and came before its partners in eleven rounds of fourteen; each
// tile case drawn after another tile case came out 11 to 27 us faster than `tiles` did. Blending and the cut read the
// destination in VRAM while the GE waits on texels from RAM: free within that order effect. And the one-row strips
// were 126 px wide where `tiles` drew 32-px strips: no strip's edge cut through a swizzled block (4 texels across) to
// be read twice, so the case read fewer texels than its baseline and its sprites were not what it differed in. So now:
//   - every pair is drawn as two adjacent frames, a round being every pair once in rotating order, each pair's two
//     orders in alternate rounds; its rate is the mean of its two orders' medians of the paired differences (what being
//     drawn first adds, `.first_us`, cancels), its 95% confidence interval the mean of theirs by order statistics;
//   - the program checks its own estimator (`c3.item12.crossover`: a synthetic order effect added to every first
//     frame must leave every pair's median and interval as they were; the seed c3.item12.seed.pooled pools the two
//     orders instead and must fail it) and its cases (`c3.item12.design`: a pair's two cases draw the same pixels,
//     sprites, binds, texels and palette loads but in what the pair measures; the seed c3.item12.seed.extra draws one
//     tile more in `tiles_blend` and must fail it);
//   - `thin` cuts each of `tiles`' 32-px strips into sprites of two rows: the same texels read in the same order,
//     only the sprites more (one-row sprites over three screens would overflow the display list);
//   - three pairs the cost model needs: `tile` (the runtime's own draw, tiles less the empty frame: the per-pixel rate
//     `ir.cost` prices), `align` (the strips cut at the swizzled blocks' edges against the runtime's cuts one texel
//     past them: what the tile's border costs) and `minify` (the same screen pixels drawn bilinearly from twice as
//     many texels each way: a picture drawn below its stored scale, which `linear` at 1:1 does not reach).
// The cases (REP screens each where a rate is per pixel):
//   empty       nothing drawn (the list's base state): the frame's fixed time
//   clear       CLEARS colour clears
//   big         REP screens from one 512 x 512 8888 texture, swizzled, from RAM, 1:1 at whole pixels, 32-pixel strips,
//               no blending (Stage 0's B1 configuration)
//   big_half    REP upper halves: with `big` the per-pixel rate, the fixed time and the binds cancelled
//   tiles       REP screens from the game's tiles: a bind of a 128 x 128 block per 126-texel tile (4 x 3, its texels
//               from the block's second), 32-pixel strips from the tile's left edge, else as big (render's own draw)
//   tiles_al    `tiles` with each tile's strips cut at the texel columns that are multiples of 4 (31, 32, 32, 31 wide)
//   rebind      `tiles` with every 32-pixel strip after a bind of its tile's block again: the same pixels and sprites,
//               more binds (each flushes the texture cache as the runtime's do)
//   tiles_lin   `tiles` a quarter pixel off (float vertices), sampled bilinearly
//   tiles_min   REP screens of tiles each drawn bilinearly into 63 x 63 screen pixels (from 126 x 126 texels)
//   tiles_blend `tiles` blended over the frame (SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
//   cut         `tiles` as class G's first pass (the frame times one less the source alpha, the source at a fixed
//               factor)
//   thin        `tiles` with each strip drawn as sprites of THIN_ROWS rows, sixteen a draw (render_draw.c's sway runs)
//   cluts       CLUTS palette loads of 256 8888 entries (four palettes in turn), nothing drawn
//   t8          REP screens from T8 tiles (a 256 x 256 block per 254-texel tile, 2 x 2, the palette loaded once each)
//   copy        COPIES copies of the back buffer to SNAP (pass 5)
//   vram        REP screens drawn from SNAP in VRAM (pass 6's source)
// The pairs (k_pairs; tools/rates.py turns them into the cost model's rates): clear - empty, big - big_half, tiles -
// empty, tiles - tiles_al, rebind - tiles, tiles_lin - tiles, tiles_min - tiles, tiles_blend - tiles, cut - tiles, thin
// - tiles, cluts - empty, copy - empty, vram - big, t8 - empty. Written: per condition and case the order statistics
// on both clocks over every frame of it (c3.item12.<cond>.<case>.ge_us and .cpu_us), each case's pixels, sprites,
// binds, texels and palette loads, the clock the rates are on (c3.item12.clock: ge when every frame had both stamps,
// else cpu; c3.item12.ge_misses), per condition and pair c3.item12.d.<cond>.<pair>.n, .median, .lo, .hi, .first_us
// (us) and .cases, and the two checks. Synthetic textures only.

#include <stdio.h>

#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "sys/sys.h"
#include "vram/vram.h"

#define W          US_VRAM_SCREEN_W
#define H          US_VRAM_SCREEN_H
#define SUB        16
#define STRIP      US_BUDGET_RENDER_STRIP_PX
#define BIG        512u // the one-bind texture's side
#define TILE       128u // the 8888 tile's block (spec/formats.toml meta.tile_8888)
#define PAYLOAD    126u // and its payload
#define MIN_PX     63u  // the screen pixels a minified tile's payload covers each way (half its texels)
#define SWIZZLE    4    // the 8888 texels across a swizzled block (16 bytes)
#define T8_TILE    256u // the T8 tile's block (meta.tile_t8)
#define T8_LOAD    254u // and its payload
#define REP        3u   // screens a per-pixel case draws: a difference of a nanosecond a pixel is 0.4 ms
#define CLEARS     8u   // clears of `clear`
#define COPIES     3u   // copies of `copy`
#define CLUTS      1024u
#define PALETTES   4u    // the palettes `cluts` loads in turn
#define RUN        16u   // a sway's strips a draw (render_draw.c SWAY_RUN)
#define THIN_ROWS  2     // the rows of a `thin` sprite (one-row sprites of REP screens would overflow the list)
#define ROUNDS_MAX 240u  // the rounds of the `load` condition (the `quiet` one runs half as many)
#define OCCURS_MAX 8u    // the pairs a case is drawn in at most (`tiles`)
#define CHECK_US   1000u // the synthetic order effect the estimator's check adds to every first frame

typedef enum rate_case_t {
    C_EMPTY,
    C_CLEAR,
    C_BIG,
    C_BIG_HALF,
    C_TILES,
    C_TILES_AL,
    C_REBIND,
    C_TILES_LIN,
    C_TILES_MIN,
    C_TILES_BLEND,
    C_CUT,
    C_THIN,
    C_CLUTS,
    C_T8,
    C_COPY,
    C_VRAM,
    C_CASES,
} rate_case_t;

static const char *const k_names[C_CASES] = {"empty",  "clear",     "big",       "big_half",    "tiles", "tiles_al",
                                             "rebind", "tiles_lin", "tiles_min", "tiles_blend", "cut",   "thin",
                                             "cluts",  "t8",        "copy",      "vram"};

// What a case draws, counted as it builds its list: the design check compares a pair's two cases by them.
typedef enum quantity_t { Q_PX, Q_SPRITES, Q_BINDS, Q_TEXELS, Q_LOADS, QS } quantity_t;
static const char *const k_quantities[QS] = {"px", "sprites", "binds", "texels", "loads"};
#define D(q) (1u << (q))

// The rates' pairs: the name tools/rates.py knows a pair by, the case with the coefficient and the one without, the
// quantities the two may draw differently (a pair against the empty frame: all).
static const struct {
    const char *name;
    rate_case_t a;
    rate_case_t b;
    uint32_t differs;
} k_pairs[] = {
    {"clear", C_CLEAR, C_EMPTY, 0u},
    {"px", C_BIG, C_BIG_HALF, D(Q_PX) | D(Q_TEXELS)},
    {"tile", C_TILES, C_EMPTY, 0u},
    {"align", C_TILES, C_TILES_AL, 0u},
    {"bind", C_REBIND, C_TILES, D(Q_BINDS)},
    {"linear", C_TILES_LIN, C_TILES, 0u},
    {"minify", C_TILES_MIN, C_TILES, D(Q_TEXELS) | D(Q_BINDS) | D(Q_SPRITES)},
    {"blend", C_TILES_BLEND, C_TILES, 0u},
    {"cut", C_CUT, C_TILES, 0u},
    {"sprite", C_THIN, C_TILES, D(Q_SPRITES)},
    {"clut", C_CLUTS, C_EMPTY, 0u},
    {"copy", C_COPY, C_EMPTY, 0u},
    {"vram", C_VRAM, C_BIG, 0u},
    {"t8", C_T8, C_EMPTY, 0u},
};
#define PAIRS (sizeof k_pairs / sizeof k_pairs[0])

typedef enum cond_t { QUIET, LOAD, CONDS } cond_t;
static const char *const k_conds[CONDS] = {"quiet", "load"};

typedef enum ck_t { GE, CPU, CLOCKS } ck_t;

static struct {
    us_dma_buf_t big;
    us_dma_buf_t tile;
    us_dma_buf_t t8;
    uint32_t t[CONDS][CLOCKS][PAIRS][2][ROUNDS_MAX]; // per pair and round: [0] its case a's frame, [1] its case b's
    uint32_t rounds[CONDS];
    uint32_t ge_misses;      // frames without both GE stamps
    uint32_t n[C_CASES][QS]; // each case's quantities a frame
    uint32_t sort_u[ROUNDS_MAX * OCCURS_MAX];
    int32_t sort_i[ROUNDS_MAX];
    rate_case_t drawing; // the case the frame being drawn counts for
    uint32_t extra;      // seed: tiles_blend draws one tile more
    bool pooled;         // seed: the estimator pools both orders
} s;

// Noise texels (their values do not change the cost: B1).
static us_dma_buf_t noise(uint32_t bytes, uint32_t seed) {
    us_dma_buf_t b = hw_take(bytes);
    uint32_t *p = b.ptr;
    for (uint32_t i = 0; i < bytes / 4u; i++) {
        p[i] = hw_rand(&seed) | 0x80000000u;
    }
    us_sys_dma_to_device(&b, 0, b.bytes);
    return b;
}

static us_gpu_tex_t tex_of(const us_dma_buf_t *b, uint32_t side, us_gpu_format_t f, bool linear) {
    uint32_t log2 = 0;
    while ((1u << log2) < side) {
        log2++;
    }
    return (us_gpu_tex_t){.ram = b,
                          .stride_px = side,
                          .log2_w = (uint8_t)log2,
                          .log2_h = (uint8_t)log2,
                          .format = f,
                          .swizzled = true,
                          .linear = linear};
}

// A quad of screen pixels [x0, x1) x [y0, y1) moved by `off` sixteenths, its texels from (u, v), `k` texels a pixel.
static us_gpu_quad_t quad_k(int32_t x0, int32_t y0, int32_t x1, int32_t y1, int32_t u, int32_t v, int32_t off,
                            int32_t k) {
    return (us_gpu_quad_t){.x0 = x0 * SUB + off,
                           .y0 = y0 * SUB + off,
                           .x1 = x1 * SUB + off,
                           .y1 = y1 * SUB + off,
                           .u0 = u * SUB,
                           .v0 = v * SUB,
                           .u1 = (u + k * (x1 - x0)) * SUB,
                           .v1 = (v + k * (y1 - y0)) * SUB};
}

static us_gpu_quad_t quad(int32_t x0, int32_t y0, int32_t x1, int32_t y1, int32_t u, int32_t v, int32_t off) {
    return quad_k(x0, y0, x1, y1, u, v, off, 1);
}

static void count(quantity_t q, uint32_t n) {
    s.n[s.drawing][q] += n;
}

static void count_px(uint32_t px, uint32_t texels, uint32_t sprites) {
    count(Q_PX, px);
    count(Q_TEXELS, texels);
    count(Q_SPRITES, sprites);
}

static void bind(const us_dma_buf_t *b, uint32_t side, us_gpu_format_t f, bool linear) {
    const us_gpu_tex_t t = tex_of(b, side, f, linear);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    count(Q_BINDS, 1u);
}

// How a tiled screen is drawn: 32-pixel strips from the tile's left edge (render's cut); strips cut at the swizzled
// blocks' edges; each strip after a bind again; each strip as sprites of a few rows; minified, 32-pixel strips.
typedef enum tiling_t { STRIPS, ALIGNED, REBIND, ROWS, MINIFIED } tiling_t;

// One tile [x0, x1) x [y0, y1) of the block bound, its texels from the block's second, drawn as `how` says: render's
// 32-pixel strips (or minified, two texels a pixel each way) as one sprite call; the strips cut at the swizzled
// blocks' edges as one sprite call too; each strip after a bind again; each strip in sprites of THIN_ROWS rows, RUN a
// call.
static void tile(const us_dma_buf_t *b, uint32_t side, us_gpu_format_t f, bool linear, int32_t off, tiling_t how,
                 const int32_t r[4]) {
    const int32_t x0 = r[0];
    const int32_t y0 = r[1];
    const int32_t x1 = r[2];
    const int32_t y1 = r[3];
    const uint32_t px = (uint32_t)((x1 - x0) * (y1 - y0));
    if (how == STRIPS || how == MINIFIED) {
        const int32_t k = how == MINIFIED ? 2 : 1;
        const us_gpu_quad_t q = quad_k(x0, y0, x1, y1, 1, 1, off, k);
        us_gpu_sprite_fine(&q, STRIP);
        count_px(px, (uint32_t)(k * k) * px, (uint32_t)(x1 - x0 + (int32_t)STRIP - 1) / STRIP);
        return;
    }
    us_gpu_quad_t run[RUN];
    uint32_t n = 0;
    uint32_t sprites = 0;
    for (int32_t x = x0; x < x1;) {
        // render's cut: every STRIP pixels from the tile's edge; aligned: at the texel columns that are multiples of
        // the swizzled block's width
        int32_t xe = x + (int32_t)STRIP;
        if (how == ALIGNED) {
            xe -= (1 + x - x0 + (int32_t)STRIP) % SWIZZLE;
        }
        xe = xe < x1 ? xe : x1;
        if (how == REBIND) {
            if (x > x0) {
                bind(b, side, f, linear);
            }
            const us_gpu_quad_t q = quad(x, y0, xe, y1, 1 + x - x0, 1, off);
            us_gpu_sprite_fine(&q, 0u);
            sprites++;
        } else if (how == ALIGNED) {
            run[n++] = quad(x, y0, xe, y1, 1 + x - x0, 1, off);
            sprites++;
        } else {
            for (int32_t y = y0; y < y1; y += THIN_ROWS) {
                const int32_t ye = y + THIN_ROWS < y1 ? y + THIN_ROWS : y1;
                run[n++] = quad(x, y, xe, ye, 1 + x - x0, 1 + y - y0, off);
                sprites++;
                if (n == RUN || ye == y1) {
                    us_gpu_sprites_fine(run, n);
                    n = 0;
                }
            }
        }
        x = xe;
    }
    if (n > 0u) {
        us_gpu_sprites_fine(run, n);
    }
    count_px(px, px, sprites);
}

// The screen in tiles of `cover` screen pixels from `side` blocks, each bound once first (`extra`: tiles more).
static void tiles(const us_dma_buf_t *b, uint32_t side, uint32_t cover, us_gpu_format_t f, bool linear, int32_t off,
                  tiling_t how, uint32_t extra) {
    for (uint32_t ty = 0; ty * cover < H; ty++) {
        for (uint32_t tx = 0; tx * cover < W; tx++) {
            const int32_t x0 = (int32_t)(tx * cover);
            const int32_t y0 = (int32_t)(ty * cover);
            const int32_t r[4] = {x0, y0, x0 + (int32_t)cover < (int32_t)W ? x0 + (int32_t)cover : (int32_t)W,
                                  y0 + (int32_t)cover < (int32_t)H ? y0 + (int32_t)cover : (int32_t)H};
            bind(b, side, f, linear);
            tile(b, side, f, linear, off, how, r);
        }
    }
    for (uint32_t i = 0; i < extra; i++) {
        const int32_t r[4] = {0, 0, (int32_t)cover, (int32_t)cover};
        bind(b, side, f, linear);
        tile(b, side, f, linear, off, how, r);
    }
}

static void big(uint32_t h) {
    bind(&s.big, BIG, US_GPU_FORMAT_8888, false);
    const us_gpu_quad_t q = quad(0, 0, (int32_t)W, (int32_t)h, 0, 0, 0);
    us_gpu_sprite_fine(&q, STRIP);
    count_px(W * h, W * h, W / STRIP);
}

static void cluts(void) {
    uint32_t *pal[PALETTES];
    for (uint32_t p = 0; p < PALETTES; p++) {
        pal[p] = us_gpu_list_memory(US_GPU_CLUT_ENTRIES * 4u);
        for (uint32_t k = 0; k < US_GPU_CLUT_ENTRIES; k++) {
            pal[p][k] = 0xFF000000u | (k + p) * 0x010101u;
        }
    }
    for (uint32_t i = 0; i < CLUTS; i++) {
        us_gpu_clut(pal[i % PALETTES], US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 0u);
    }
    count(Q_LOADS, CLUTS);
}

static void t8(void) {
    uint32_t *pal = us_gpu_list_memory(US_GPU_CLUT_ENTRIES * 4u);
    for (uint32_t k = 0; k < US_GPU_CLUT_ENTRIES; k++) {
        pal[k] = 0xFF000000u | k * 0x010203u;
    }
    us_gpu_clut(pal, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 0u);
    count(Q_LOADS, 1u);
    tiles(&s.t8, T8_TILE, T8_LOAD, US_GPU_FORMAT_T8, false, 0, STRIPS, 0u);
}

static void copy(void) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t snap = {
        .offset = us_vram_alloc(US_VRAM_SNAP).offset, .stride_px = US_VRAM_STRIDE_PX, .w = back.w, .h = back.h};
    const us_gpu_rect_t r = {0, 0, (int16_t)back.w, (int16_t)back.h};
    us_gpu_copy(&back, &r, &snap, 0, 0);
    count(Q_PX, W * H);
}

static void from_vram(void) {
    const us_gpu_tex_t t = {.offset = us_vram_alloc(US_VRAM_SNAP).offset,
                            .stride_px = US_VRAM_STRIDE_PX,
                            .log2_w = 9u,
                            .log2_h = 9u,
                            .format = US_GPU_FORMAT_8888};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_VRAM_COPY);
    count(Q_BINDS, 1u);
    const us_gpu_quad_t q = quad(0, 0, (int32_t)W, (int32_t)H, 0, 0, 0);
    us_gpu_sprite_fine(&q, STRIP);
    count_px(W * H, W * H, W / STRIP);
}

static void draw_tiles(rate_case_t c) {
    static const us_gpu_blend_t k_over = {
        .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_SRC_ALPHA, .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA};
    static const us_gpu_blend_t k_cut = {.op = US_GPU_BLEND_ADD,
                                         .src = US_GPU_FACTOR_FIX,
                                         .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA,
                                         .src_fix = 0x00808080u};
    if (c == C_TILES_BLEND || c == C_CUT) {
        us_gpu_modulate(c == C_CUT ? 0xC0FFFFFFu : 0xFFFFFFFFu);
        us_gpu_blend(c == C_CUT ? &k_cut : &k_over);
    }
    const bool lin = c == C_TILES_LIN || c == C_TILES_MIN;
    tiling_t how = STRIPS;
    if (c == C_TILES_AL) {
        how = ALIGNED;
    } else if (c == C_REBIND) {
        how = REBIND;
    } else if (c == C_THIN) {
        how = ROWS;
    } else if (c == C_TILES_MIN) {
        how = MINIFIED;
    }
    const uint32_t cover = c == C_TILES_MIN ? MIN_PX : PAYLOAD;
    const int32_t off = c == C_TILES_LIN ? SUB / 4 : 0;
    for (uint32_t i = 0; i < REP; i++) {
        tiles(&s.tile, TILE, cover, US_GPU_FORMAT_8888, lin, off, how, c == C_TILES_BLEND && i == 0u ? s.extra : 0u);
    }
    if (c == C_TILES_BLEND || c == C_CUT) {
        us_gpu_blend(NULL);
        us_gpu_modulate(0xFFFFFFFFu);
    }
}

static void draw(void *arg) {
    const rate_case_t c = *(const rate_case_t *)arg;
    s.drawing = c;
    for (uint32_t q = 0; q < (uint32_t)QS; q++) {
        s.n[c][q] = 0u;
    }
    switch (c) {
    case C_EMPTY:
        break;
    case C_CLEAR:
        for (uint32_t i = 0; i < CLEARS; i++) {
            us_gpu_clear(i);
            count(Q_PX, W * H);
        }
        break;
    case C_BIG:
    case C_BIG_HALF:
        for (uint32_t i = 0; i < REP; i++) {
            big(c == C_BIG ? H : H / 2u);
        }
        break;
    case C_TILES:
    case C_TILES_AL:
    case C_REBIND:
    case C_TILES_LIN:
    case C_TILES_MIN:
    case C_TILES_BLEND:
    case C_CUT:
    case C_THIN:
        draw_tiles(c);
        break;
    case C_CLUTS:
        cluts();
        break;
    case C_T8:
        for (uint32_t i = 0; i < REP; i++) {
            t8();
        }
        break;
    case C_COPY:
        for (uint32_t i = 0; i < COPIES; i++) {
            copy();
        }
        break;
    case C_VRAM:
        for (uint32_t i = 0; i < REP; i++) {
            from_vram();
        }
        break;
    case C_CASES:
        break;
    }
}

// One frame of case c into slot k of pair p's round r under `cond`.
static void frame(cond_t cond, uint32_t p, uint32_t r, uint32_t k) {
    rate_case_t c = k == 0u ? k_pairs[p].a : k_pairs[p].b;
    const hw_ge_time_t t = hw_ge_time(draw, &c);
    s.t[cond][GE][p][k][r] = t.ge_us;
    s.t[cond][CPU][p][k][r] = t.cpu_us;
    s.ge_misses += t.ge_ok ? 0u : 1u;
}

// `n` rounds under condition `cond`: every pair once, as two adjacent frames, the pairs' order rotating by the round
// and each pair's two orders in alternate rounds.
static void rounds(cond_t cond, uint32_t n) {
    char key[48];
    (void)snprintf(key, sizeof key, "item12 %s rounds", k_conds[cond]);
    hw_stage(key);
    for (uint32_t r = 0; r < n; r++) {
        for (uint32_t i = 0; i < (uint32_t)PAIRS; i++) {
            const uint32_t p = (i + r) % (uint32_t)PAIRS;
            const bool a_first = ((r + p) & 1u) == 0u;
            frame(cond, p, r, a_first ? 0u : 1u);
            frame(cond, p, r, a_first ? 1u : 0u);
        }
    }
    s.rounds[cond] = n;
}

// Sorts n signed values (Shell sort, as hw_stats).
static void sort_i(int32_t *v, uint32_t n) {
    for (uint32_t gap = n / 2u; gap > 0u; gap /= 2u) {
        for (uint32_t i = gap; i < n; i++) {
            const int32_t x = v[i];
            uint32_t j = i;
            while (j >= gap && v[j - gap] > x) {
                v[j] = v[j - gap];
                j -= gap;
            }
            v[j] = x;
        }
    }
}

static uint32_t isqrt(uint32_t v) {
    uint32_t r = 0;
    while ((r + 1u) * (r + 1u) <= v) {
        r++;
    }
    return r;
}

// x / 2 rounded down (C's division rounds towards zero: a shift of every value would not shift a negative half).
static int32_t half_down(int32_t x) {
    return x >= 0 ? x / 2 : -((-x + 1) / 2);
}

// A median and its 95% confidence interval (us).
typedef struct est_t {
    int32_t median;
    int32_t lo;
    int32_t hi;
} est_t;

// The median of the n sorted values and its interval by order statistics: the ranks n/2 -+ ceil(0.98 sqrt(n)) (the
// binomial's normal approximation).
static est_t order_stats(const int32_t *v, uint32_t n) {
    if (n == 0u) {
        return (est_t){0, 0, 0};
    }
    const uint32_t half = (98u * isqrt(n * 10000u) + 9999u) / 10000u;
    const uint32_t lo = n / 2u > half ? n / 2u - half - 1u : 0u;
    const uint32_t hi = n / 2u + half >= n + 1u ? n - 1u : n / 2u + half - 1u;
    return (est_t){half_down(v[(n - 1u) / 2u] + v[n / 2u]), v[lo], v[hi < n ? hi : n - 1u]};
}

// Pair p's differences a - b under `cond` on clock `ck`, `order`: 0 the rounds a was drawn first in, 1 those b was,
// 2 every round (the pooled estimator); `effect` us added to every first frame (the estimator's own check).
static est_t differences(cond_t cond, ck_t ck, uint32_t p, uint32_t order, uint32_t effect) {
    uint32_t n = 0;
    for (uint32_t r = 0; r < s.rounds[cond]; r++) {
        const bool a_first = ((r + p) & 1u) == 0u;
        if (order < 2u && a_first != (order == 0u)) {
            continue;
        }
        const int32_t a = (int32_t)(s.t[cond][ck][p][0][r] + (a_first ? effect : 0u));
        const int32_t b = (int32_t)(s.t[cond][ck][p][1][r] + (a_first ? 0u : effect));
        s.sort_i[n++] = a - b;
    }
    sort_i(s.sort_i, n);
    return order_stats(s.sort_i, n);
}

// Pair p's rate under `cond` on clock `ck` with an order effect `effect`: the mean of its two orders' medians and
// intervals (what being drawn first adds cancels), or with the seed c3.item12.seed.pooled every round's together.
static est_t estimate(cond_t cond, ck_t ck, uint32_t p, uint32_t effect, int32_t *first) {
    const est_t ab = differences(cond, ck, p, 0u, effect);
    const est_t ba = differences(cond, ck, p, 1u, effect);
    *first = half_down(ab.median - ba.median);
    if (s.pooled) {
        return differences(cond, ck, p, 2u, effect);
    }
    return (est_t){half_down(ab.median + ba.median), half_down(ab.lo + ba.lo), half_down(ab.hi + ba.hi)};
}

static void put_pair(cond_t cond, uint32_t p, ck_t ck) {
    int32_t first = 0;
    const est_t e = estimate(cond, ck, p, 0u, &first);
    char key[64];
    char v[48];
    (void)snprintf(key, sizeof key, "c3.item12.d.%s.%s.cases", k_conds[cond], k_pairs[p].name);
    (void)snprintf(v, sizeof v, "%s-%s", k_names[k_pairs[p].a], k_names[k_pairs[p].b]);
    hw_put(key, v);
    (void)snprintf(key, sizeof key, "c3.item12.d.%s.%s.n", k_conds[cond], k_pairs[p].name);
    hw_put_u(key, s.rounds[cond]);
    (void)snprintf(key, sizeof key, "c3.item12.d.%s.%s.median", k_conds[cond], k_pairs[p].name);
    hw_put_i(key, e.median);
    (void)snprintf(key, sizeof key, "c3.item12.d.%s.%s.lo", k_conds[cond], k_pairs[p].name);
    hw_put_i(key, e.lo);
    (void)snprintf(key, sizeof key, "c3.item12.d.%s.%s.hi", k_conds[cond], k_pairs[p].name);
    hw_put_i(key, e.hi);
    (void)snprintf(key, sizeof key, "c3.item12.d.%s.%s.first_us", k_conds[cond], k_pairs[p].name);
    hw_put_i(key, first);
}

// The estimator's own check: a synthetic order effect added to every first frame leaves every pair's estimate as it
// was (the pooled seed spreads its interval over the effect).
static void put_crossover(ck_t ck) {
    for (uint32_t c = 0; c < (uint32_t)CONDS; c++) {
        for (uint32_t p = 0; p < (uint32_t)PAIRS; p++) {
            int32_t first = 0;
            const est_t raw = estimate((cond_t)c, ck, p, 0u, &first);
            const est_t shifted = estimate((cond_t)c, ck, p, CHECK_US, &first);
            if (raw.median != shifted.median || raw.lo != shifted.lo || raw.hi != shifted.hi) {
                char why[96];
                (void)snprintf(why, sizeof why, "%s %s: [%ld, %ld] moved to [%ld, %ld] by a first frame's %u us",
                               k_conds[c], k_pairs[p].name, (long)raw.lo, (long)raw.hi, (long)shifted.lo,
                               (long)shifted.hi, CHECK_US);
                hw_put("c3.item12.crossover", "fail");
                hw_put("c3.item12.crossover.why", why);
                return;
            }
        }
    }
    hw_put("c3.item12.crossover", "pass");
}

// The cases' own check: each pair's two cases draw the same in every quantity but those it may differ in (against the
// empty frame: the empty frame draws nothing).
static void put_design(void) {
    for (uint32_t p = 0; p < (uint32_t)PAIRS; p++) {
        const rate_case_t a = k_pairs[p].a;
        const rate_case_t b = k_pairs[p].b;
        for (uint32_t q = 0; q < (uint32_t)QS; q++) {
            const bool may = b == C_EMPTY || (k_pairs[p].differs & D(q)) != 0u;
            const bool bad = b == C_EMPTY ? s.n[b][q] != 0u : (!may && s.n[a][q] != s.n[b][q]);
            if (bad) {
                char why[96];
                (void)snprintf(why, sizeof why, "%s: %s %lu against %lu", k_pairs[p].name, k_quantities[q],
                               (unsigned long)s.n[a][q], (unsigned long)s.n[b][q]);
                hw_put("c3.item12.design", "fail");
                hw_put("c3.item12.design.why", why);
                return;
            }
        }
    }
    hw_put("c3.item12.design", "pass");
}

// Case c's order statistics under `cond` on both clocks, over every frame of it (each pair it is drawn in).
static void put_case(cond_t cond, rate_case_t c) {
    static const char *const clocks[CLOCKS] = {"ge_us", "cpu_us"};
    for (uint32_t k = 0; k < (uint32_t)CLOCKS; k++) {
        uint32_t n = 0;
        for (uint32_t p = 0; p < (uint32_t)PAIRS; p++) {
            for (uint32_t side = 0; side < 2u; side++) {
                if ((side == 0u ? k_pairs[p].a : k_pairs[p].b) != c) {
                    continue;
                }
                for (uint32_t r = 0; r < s.rounds[cond] && n < ROUNDS_MAX * OCCURS_MAX; r++) {
                    s.sort_u[n++] = s.t[cond][k][p][side][r];
                }
            }
        }
        const hw_stats_t st = hw_stats(s.sort_u, n);
        char key[64];
        (void)snprintf(key, sizeof key, "c3.item12.%s.%s.%s", k_conds[cond], k_names[c], clocks[k]);
        hw_put_stats(key, &st);
    }
}

void hw_item12(void) {
    if (!hw_load_can_mix(12u)) {
        return;
    }
    if (s.big.ptr == NULL) {
        s.big = noise(BIG * BIG * 4u, 12u);
        s.tile = noise(TILE * TILE * 4u, 34u);
        s.t8 = noise(T8_TILE * T8_TILE, 56u);
    }
    s.extra = hw_seed("c3.item12.seed.extra", 0u);
    s.pooled = hw_seed("c3.item12.seed.pooled", 0u) != 0u;
    const uint32_t frames = hw_frames();
    const uint32_t n = frames > ROUNDS_MAX ? ROUNDS_MAX : frames;
    s.ge_misses = 0;
    hw_ge_clock(true);
    rate_case_t copy_case = C_COPY; // SNAP holds a frame for `vram` to sample
    (void)hw_ge_time(draw, &copy_case);
    hw_load_hush();
    rounds(QUIET, (n + 1u) / 2u);
    hw_load_unhush();
    hw_load_start(true, true);
    rounds(LOAD, n);
    hw_ge_clock(false);
    hw_put_u("c3.item12.rounds.quiet", s.rounds[QUIET]);
    hw_put_u("c3.item12.rounds.load", s.rounds[LOAD]);
    hw_put_u("c3.item12.t8.palettes", REP);
    hw_put_u("c3.item12.ge_misses", s.ge_misses);
    const bool ge = s.ge_misses == 0u;
    hw_put("c3.item12.clock", ge ? "ge" : "cpu");
    for (uint32_t c = 0; c < (uint32_t)C_CASES; c++) {
        char key[48];
        for (uint32_t q = 0; q < (uint32_t)QS; q++) {
            (void)snprintf(key, sizeof key, "c3.item12.%s.%s", k_names[c], k_quantities[q]);
            hw_put_u(key, s.n[c][q]);
        }
        put_case(QUIET, (rate_case_t)c);
        put_case(LOAD, (rate_case_t)c);
        hw_flush();
    }
    for (uint32_t p = 0; p < (uint32_t)PAIRS; p++) {
        put_pair(QUIET, p, ge ? GE : CPU);
        put_pair(LOAD, p, ge ? GE : CPU);
    }
    put_design();
    put_crossover(ge ? GE : CPU);
    hw_flush();
    hw_branch(12u, "recorded", "the rates for tools/rates.py (rulings LR-162, LR-178, LR-191)");
}
