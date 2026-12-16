// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of render's placements beyond the axis-aligned quad (T-RENDER-REC; render.md sections 2, 3.3, 8, 8.1) over
// gpu's host recorder and synthetic scenes, each against a model computed here from the design's words alone: a
// rotated object drawn as one rotated quad per tile, turned clockwise about its anchor; a sway's rows each moved by
// SWAY's -D(y) (analysis note A-9 section 3.7; the sine in float, C-FLT-1: within a unit of the original's); a
// scroll wrapped by the picture's
// width less the canvas's, nothing for a picture no wider than the canvas; the diffusion at full level drawing each
// picture's variant from the unit's table, fixed to the canvas, and a class-G cross-fade of the variants; the
// diffusion's warp (option B at a warp site; and at an option-A site while the level fades) as copies of the scene
// band's rows into the blur bands and one sprite per cell of the field, every cell's displacement the model's (our
// generator, A-4 section 3.3's level), the band above a copy drawn only after it; no VRAM read the list did not write
// (INV-GPU-8) and no pass sampling its own target (INV-GPU-7).
// Synthetic pictures only (us_test_render.h).

#include <math.h>
#include <string.h>

#include "us_test_render.h"
#include "us_test_warp.h"

enum { BLOCK_HEADER = 64, PAIR_BYTES = 20, VARIANT_BYTES = 12, STEP = 2, CELL = US_BUDGET_RENDER_WARP_CELL_PX };

static US_ALIGNED(64) uint8_t s_block[BLOCK_HEADER + 4 * PAIR_BYTES + 64 + 4 * VARIANT_BYTES];

// Gives the scene a unit block with `np` pairs (from, to, method; class G or C, box zero) and `nv` variants (asset,
// step, variant), each sorted by the caller, every other section empty.
static void tables(const uint32_t (*pairs)[3], uint32_t np, const uint32_t (*variants)[3], uint32_t nv) {
    us_test_fill(s_block, 0, sizeof s_block);
    us_test_put32(s_block + 20, np); // [unit.block] pairs
    us_test_put32(s_block + 24, nv); // variants
    for (uint32_t i = 0; i < np; i++) {
        uint8_t *e = s_block + BLOCK_HEADER + (size_t)i * PAIR_BYTES;
        us_test_put32(e, pairs[i][0]);
        us_test_put32(e + 4, pairs[i][1]);
        e[8] = (uint8_t)pairs[i][2];
    }
    const uint32_t at = (BLOCK_HEADER + np * PAIR_BYTES + 63u) / 64u * 64u;
    for (uint32_t i = 0; i < nv; i++) {
        for (uint32_t k = 0; k < 3u; k++) {
            us_test_put32(s_block + at + (size_t)i * VARIANT_BYTES + (size_t)4 * k, variants[i][k]);
        }
    }
    US_TEST_CHECK(us_scene_unit(&s_scene, s_block, at + nv * VARIANT_BYTES) == US_OK);
}

static void object_angle(uint32_t idx, uint32_t asset, int32_t x, int32_t y, int32_t ox, int32_t oy, int32_t angle,
                         uint32_t scale) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = idx,
                                     .asset = asset,
                                     .x = x * SUB,
                                     .y = y * SUB,
                                     .scale = scale,
                                     .angle = angle,
                                     .origin_x = ox * SUB,
                                     .origin_y = oy * SUB,
                                     .opacity = FULL,
                                     .key = 16u + idx};
    apply(&op, NULL);
}

static void diffuse(uint32_t level, uint32_t ms, uint32_t strength, uint32_t flags) {
    us_op_t op = {.code = US_OP_DIFFUSE};
    op.u.diffuse = (us_op_diffuse_t){.step = STEP, .level = level, .time = ms, .strength = strength, .flags = flags};
    apply(&op, NULL);
}

static void diffuse_off(void) {
    us_op_t op = {.code = US_OP_DIFFUSE_OFF};
    apply(&op, NULL);
}

// Whether the frame's events [s_n0, s_n1) bind a tile of `asset` (one not resident drew nothing).
static bool binds(uint32_t asset) {
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(us_cache_need(asset, &pic) == US_OK);
    for (uint32_t k = 0; pic != NULL && k < (uint32_t)pic->head.tiles_x * pic->head.tiles_y; k++) {
        if (bind_of(asset, k, s_n0, s_n1) < s_n1) {
            return true;
        }
    }
    return false;
}

// The copies of the frame (the warp's band copies).
static uint32_t copies(void) {
    uint32_t n = 0;
    for (uint32_t i = s_n0; i < s_n1; i++) {
        n += ev(i)->kind == US_GPU_HOST_COPY ? 1u : 0u;
    }
    return n;
}

// ---- rotation ------------------------------------------------------------------------------------------------------

// The tiles of the background B1 (all twelve reach the screen with the camera at rest) the frame draws: a picture over
// it that does not cover a tile's every pixel culls none.
static uint32_t bg_tiles(void) {
    uint32_t bg = 0;
    for (uint32_t k = 0; k < 12u; k++) {
        bg += bind_of(B1, k, s_n0, s_n1) < s_n1 ? 1u : 0u;
    }
    return bg;
}

// A picture point (px, relative to the origin) at half size turned clockwise by `deg` about the anchor (ax, ay): its
// screen point in sixteenths (the camera at rest).
static void turned(float px, float py, float deg, float ax, float ay, int32_t *x, int32_t *y) {
    const float t = deg * 3.14159265f / 180.0f;
    px /= 2.0f;
    py /= 2.0f;
    *x = (int32_t)lroundf((ax + cosf(t) * px - sinf(t) * py) * (float)SUB);
    *y = (int32_t)lroundf((ay + sinf(t) * px + cosf(t) * py) * (float)SUB);
}

// Whether fan `e` is one of O1's four tiles at half size turned by `deg` about (240, 150): its first corner the tile's
// top-left texel's, every corner the model's (within a sixteenth: the sine's rounding), its texels the tile's payload.
static bool tile_fan(const us_gpu_host_event_t *e, float deg) {
    static const float cx[4] = {0.0f, 126.0f, 126.0f, 0.0f};
    static const float cy[4] = {0.0f, 0.0f, 126.0f, 126.0f};
    for (uint32_t t = 0; t < 4u; t++) {
        const float tx = (t & 1u) != 0u ? 0.0f : -126.0f;
        const float ty = (t & 2u) != 0u ? 0.0f : -126.0f;
        int32_t x = 0;
        int32_t y = 0;
        turned(tx, ty, deg, 240.0f, 150.0f, &x, &y);
        if (abs(e->fan[0].x - x) > 1 || abs(e->fan[0].y - y) > 1) {
            continue;
        }
        bool corners = true;
        for (uint32_t k = 0; k < 4u; k++) {
            turned(tx + cx[k], ty + cy[k], deg, 240.0f, 150.0f, &x, &y);
            corners = corners && abs(e->fan[k].x - x) <= 1 && abs(e->fan[k].y - y) <= 1 &&
                      e->fan[k].u == SUB * (1 + (int32_t)cx[k]) && e->fan[k].v == SUB * (1 + (int32_t)cy[k]);
        }
        return corners;
    }
    return false;
}

// O1 (2 x 2 tiles of 126) at half size turned by 90 and by 30 degrees about its centre at (240, 150): one fan per tile,
// every corner on the screen (tile_fan); the background under it drawn whole (a rotated picture covers no culling
// cell), also under the picture at full size.
static void test_rotated(void) {
    start();
    background(B1);
    const float degs[2] = {90.0f, 30.0f};
    for (uint32_t d = 0; d < 2u; d++) {
        object_angle(0, O1, 240, 150, 126, 126, (int32_t)(degs[d] * 100.0f), ONE / 2u);
        drawn();
        uint32_t fans = 0;
        uint32_t good = 0;
        for (uint32_t i = s_n0; i < s_n1; i++) {
            const us_gpu_host_event_t *e = ev(i);
            fans += e->kind == US_GPU_HOST_FAN ? 1u : 0u;
            good += e->kind == US_GPU_HOST_FAN && e->c == 4u && tile_fan(e, degs[d]) ? 1u : 0u;
        }
        US_TEST_CHECK(fans == 4u && good == 4u && bg_tiles() == 12u);
    }
    // at full size the unrotated picture would cover the background's tile (1, 1) whole; turned, it does not
    object_angle(0, O1, 240, 150, 126, 126, 3000, ONE);
    drawn();
    US_TEST_CHECK(bg_tiles() == 12u);
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u && us_gpu_host_self_reads() == 0u);
}

// ---- sway ----------------------------------------------------------------------------------------------------------

// SWAY's move of picture row y in sixteenths of a screen pixel at canvas scale: -D(y) rows of `unit` px, D(y) =
// floor(trunc(sin(2 pi (y + floor(phase / 65536)) / period) x w x amp) / 2) (A-9 section 3.7; the sine in float).
static float sway_move(int64_t y, uint32_t phase, int32_t amp, uint32_t period, int32_t unit, int64_t w) {
    const float s = sinf(2.0f * 3.14159265f * (float)((y + (phase >> 16u)) % period) / (float)period);
    const float t = truncf(s * (float)(w * amp));
    const float d = floorf(t / 2.0f);
    return -d * (float)unit / 65536.0f;
}

// O1 at (100, 50) with a sway of period 40 rows of 6 px (a source row) and amplitude 0.25 running: on every screen row
// the picture covers, its strips start where the model moves that row's picture row (within a sixteenth); rows the
// skew moves alike share one strip (fewer strips than rows).
static void test_sway(void) {
    start();
    background(B1);
    object(0, O1, 100, 50, 0, 0, ONE, US_BLEND_ALPHA);
    us_op_t op = {.code = US_OP_SWAY};
    op.u.sway = (us_op_sway_t){.obj = 0, .period = 40, .amplitude = ONE / 4, .speed = 2 * ONE, .tick = 4, .unit = 6};
    apply(&op, NULL);
    drawn();
    us_scene_obj_view_t o;
    us_scene_obj_view(&s_scene, 0, &o);
    US_TEST_CHECK(o.sway_amp == ONE / 4);
    const int64_t w = 252 * SUB / 6; // the picture's width in rows
    uint32_t rows = 0;
    uint32_t strips = 0;
    int32_t worst = 0;
    for (int32_t r = 50; r < (int32_t)US_VRAM_SCREEN_H; r++) {
        // the leftmost sprite over row r's centre: tile column 0's strip
        int32_t x0 = INT32_MAX;
        for (uint32_t i = s_n0; i < s_n1; i++) {
            const us_gpu_host_event_t *e = ev(i);
            if (e->kind == US_GPU_HOST_SPRITE && e->q.y0 <= r * SUB + 8 && r * SUB + 8 < e->q.y1 && e->q.x0 >= 0 &&
                e->q.x0 < 300 * SUB && i > bind_of(O1, 0, s_n0, s_n1)) {
                x0 = e->q.x0 < x0 ? e->q.x0 : x0;
            }
        }
        const int64_t y = ((int64_t)(r - 50) * SUB + SUB / 2) / 6; // the picture row at the row's centre
        const float want = 100.0f * (float)SUB + sway_move(y, o.sway_phase, o.sway_amp, o.sway_period, o.sway_unit, w);
        const int32_t off = abs(x0 - (int32_t)lroundf(want));
        worst = off > worst ? off : worst;
        rows++;
    }
    for (uint32_t i = bind_of(O1, 0, s_n0, s_n1); i < bind_of(O1, 1, s_n0, s_n1); i++) {
        strips += ev(i)->kind == US_GPU_HOST_SPRITE && ev(i)->q.x0 < 110 * SUB ? 1u : 0u;
    }
    US_TEST_CHECK(rows == US_VRAM_SCREEN_H - 50u && worst <= 1);
    US_TEST_CHECK(strips > 1u && strips < 126u); // tile 0's rows: merged where the skew repeats
    US_TEST_CHECK(bg_tiles() == 12u); // the swaying picture's unmoved quads would cover the background's tile (1, 1)
    (void)printf("test_render_geo: sway worst %d sixteenths, %u strips over tile 0's 126 rows\n", worst, strips);
}

// The bytes the last frame's display list held (its LIST_FINISH).
static uint32_t list_bytes(void) {
    uint32_t bytes = 0;
    for (uint32_t i = s_n1; i < events(); i++) {
        bytes = ev(i)->kind == US_GPU_HOST_LIST_FINISH ? ev(i)->a : bytes;
    }
    return bytes;
}

// The CRC32 of that frame's sprites (their quads, in order) as the row-by-row code drew them (e6ffb76).
#define SWAY_FRAME_CRC 0x2092F50Eu

// The display list's room under three swaying pictures, the slice's frame at op 5 277 of 0b616d922467824a (record
// 303's D): three objects of four tile columns over the whole screen, swaying at a row of 6 sixteenths (a source
// row), so no two screen rows skew alike and every row of every tile column is a strip of its own; there each swaying
// layer took 191 676 of the list's 262 144 bytes and the second overran it. A row strip costs its sprite in a draw of
// many (gpu.h us_gpu_sprites_fine), not a call of its own cut into 32-px strips: the frame's list grows by at most the
// sprite's bytes and a sixteenth of a draw call per strip and keeps most of its room.
static void test_sway_list_room(void) {
    start();
    background(B1);
    for (uint32_t i = 0; i < 3u; i++) {
        object(i, B1, 0, 0, 0, 0, ONE, US_BLEND_ALPHA);
    }
    drawn();
    const uint32_t still = list_bytes();
    static const uint32_t k_period[3] = {180, 200, 220};
    static const uint32_t k_amp[3] = {1310, 1966, 2621};
    for (uint32_t i = 0; i < 3u; i++) {
        us_op_t op = {.code = US_OP_SWAY};
        op.u.sway =
            (us_op_sway_t){.obj = i, .period = k_period[i], .amplitude = k_amp[i], .speed = ONE, .tick = 4, .unit = 6};
        apply(&op, NULL);
    }
    drawn();
    uint32_t strips = 0;
    for (uint32_t i = s_n0; i < s_n1; i++) {
        strips += ev(i)->kind == US_GPU_HOST_SPRITE && i > bind_of(B1, 0, s_n0, s_n1) ? 1u : 0u;
    }
    const uint32_t bytes = list_bytes();
    uint32_t crc = 0;
    for (uint32_t i = s_n0; i < s_n1; i++) {
        crc = ev(i)->kind == US_GPU_HOST_SPRITE ? us_base_crc32(crc, &ev(i)->q, (uint32_t)sizeof ev(i)->q) : crc;
    }
    (void)printf("test_render_geo: three sways %u strips, list %u bytes (still %u), sprites' crc %08x\n", strips, bytes,
                 still, crc);
    US_TEST_CHECK(strips > 3u * 3u * US_VRAM_SCREEN_H); // a strip per screen row and tile column, nearly
    US_TEST_CHECK(bytes <= still + strips * 42u && bytes <= US_BUDGET_GPU_DISPLAY_LIST_BYTES * 3u / 5u);
    // every strip where the row-by-row code drew it (lane HWRUN3's sway work kept the frame's bytes: e6ffb76's frame)
    US_TEST_CHECK(strips == 3224u && bytes == 135588u && crc == SWAY_FRAME_CRC);
}

// The skew of one screen row as SWAY's doc gives it, worked out alone (the integer form render drew each row with until
// lane HITCHGE): the picture row at the row's centre, its wave row modulo the period, -D(y) rows of the unit at canvas
// scale through the drawn scale.
static int64_t fdiv(int64_t a, int64_t d) {
    const int64_t q = a / d;
    return (a % d != 0 && a < 0) ? q - 1 : q;
}

static int64_t skew_alone(const us_cache_pic_t *pic, const us_render_geo_t *g, int32_t row) {
    const us_render_sway_t *w = &g->sway;
    const us_asset_picture_t *h = &pic->head;
    const int64_t k = US_RENDER_PX * US_RENDER_ONE / (int64_t)h->stored_scale;
    const int64_t centre = ((int64_t)row * US_GPU_SUB + US_GPU_SUB / 2) * US_RENDER_SUB;
    const int64_t first = (int64_t)h->crop_y + us_render_frame_col(h->anchor_y, h->stored_scale);
    const int64_t point =
        (int64_t)h->anchor_y * US_RENDER_SUB + first * k + fdiv((centre - g->ax[1].at) * k, g->ax[1].step);
    const int64_t unit = (int64_t)w->unit * US_RENDER_SUB;
    const int64_t y = fdiv(point, unit);
    const int64_t width_px = (int64_t)h->src_w * US_CANVAS_SUBPIXELS * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN;
    const int64_t width = (width_px * US_RENDER_SUB + unit / 2) / unit;
    const int64_t period = (int64_t)w->period;
    const int64_t at = ((y + (int64_t)(w->phase >> 16u)) % period + period) % period;
    const int32_t sine = us_base_sin((uint32_t)(((uint64_t)at << 32u) / (uint64_t)period));
    const int64_t d = fdiv((int64_t)sine * width * w->amp / 65536, 2);
    const int64_t texels = fdiv(-d * w->unit * (int64_t)h->stored_scale, US_RENDER_ONE);
    return fdiv(texels * g->ax[0].step, US_RENDER_PX);
}

// render's row-by-row skew (us_render_sway_skew) equals each row's worked out alone, over pictures stored from a tenth
// of canvas scale to eight times it, drawn minified and magnified, above and below the screen's top, with sways of
// every unit from a sixteenth of a pixel, periods of one row and up, phases and amplitudes of both signs' waves.
static void test_sway_skew_exact(void) {
    uint32_t seed = 12345u;
    uint32_t worst = 0;
    for (uint32_t n = 0; n < 400u; n++) {
        uint32_t v[12];
        for (uint32_t i = 0; i < 12u; i++) {
            seed = seed * 1664525u + 1013904223u;
            v[i] = seed >> 8u;
        }
        us_cache_pic_t pic = {0};
        pic.head.stored_scale = 6554u + v[0] % (8u * 65536u);
        pic.head.crop_y = (int16_t)(v[1] % 600u);
        pic.head.anchor_y = (int32_t)(v[2] % 160000u) - 40000;
        pic.head.src_w = (uint16_t)(1u + v[3] % 12000u);
        us_render_geo_t g = {0};
        g.ax[1].step = (int64_t)(1u + v[4] % 4000u) * US_RENDER_PX / 1000;
        g.ax[1].at = ((int64_t)(v[5] % 2000u) - 1000) * US_RENDER_PX + (int64_t)(v[6] % US_RENDER_PX);
        g.ax[0].step = (int64_t)(1u + v[7] % 4000u) * US_RENDER_PX / 1000;
        g.sway = (us_render_sway_t){.phase = v[8] * 7u,
                                    .amp = (int32_t)(v[9] % 200000u) - 100000,
                                    .period = n % 7u == 0u ? 1u : 1u + v[10] % (n % 5u == 0u ? 2000u : 400u),
                                    .unit = 1 + (int32_t)(v[11] % 64u)};
        // the same picture again at other phases (its table's rows read again), then drawn at another scale across
        for (uint32_t k = 0; k < 3u; k++) {
            g.sway.phase += k == 0u ? 0u : v[8] % (3u << 16u) * k;
            g.ax[0].step += k == 2u ? 1 : 0;
            int64_t got[US_VRAM_SCREEN_H];
            us_render_sway_skew(&pic, &g, 0, (int32_t)US_VRAM_SCREEN_H, got);
            for (int32_t r = 0; r < (int32_t)US_VRAM_SCREEN_H; r++) {
                const int64_t want = skew_alone(&pic, &g, r);
                worst += got[r] != want ? 1u : 0u;
            }
        }
    }
    US_TEST_CHECK(worst == 0u);
}

// The CPU work of the same three sways (hitch A of the PSP's opening run, lane HITCHGE: 0b616d922467824a:0x134a0 to
// 0x13838 ran at 15 fps for 73 s, the CPU at about 64 ms a frame): each swaying layer works out the skew of each screen
// row it covers once a frame, whatever its tile columns and strips, not once per tile and twice per strip.
static void test_sway_rows_once(void) {
    start();
    background(B1);
    static const uint32_t k_period[3] = {180, 200, 220};
    static const uint32_t k_amp[3] = {1310, 1966, 2621};
    for (uint32_t i = 0; i < 3u; i++) {
        object(i, B1, 0, 0, 0, 0, ONE, US_BLEND_ALPHA);
        us_op_t op = {.code = US_OP_SWAY};
        op.u.sway =
            (us_op_sway_t){.obj = i, .period = k_period[i], .amplitude = k_amp[i], .speed = ONE, .tick = 4, .unit = 6};
        apply(&op, NULL);
    }
    const uint32_t before = us_render_sway_rows();
    const us_render_work_t wa = us_render_work();
    drawn();
    const uint32_t rows = us_render_sway_rows() - before;
    (void)printf("test_render_geo: three sways worked out %u rows' skew in a frame\n", rows);
    US_TEST_CHECK(rows > 0u && rows <= 3u * US_VRAM_SCREEN_H);
    // half a second on, the phases moving each frame (lane HWRUN3: the sways' draw took the PSP's CPU about 18 ms a
    // frame): each wave row's sine once (each picture's table by wave row, the phase out of its key); in a frame no
    // tile edge's product per row and tile (the edges worked out once a tile), no division for a strip's top or bottom
    // (stepped by quotient and remainder), a division only for an edge the screen clips (one per screen edge a row)
    us_render_work_t w0 = us_render_work();
    for (uint32_t f = 0; f < 30u; f++) {
        us_gpu_host_forget(); // a frame's events at a time
        w0 = us_render_work();
        frame();
    }
    const us_render_work_t w1 = us_render_work();
    const uint32_t tiles = 4u * 12u; // the background's and each swaying picture's (us_render_geo_range)
    (void)printf("test_render_geo: 31 frames worked out %u wave rows; the last %u axis spans, %u coordinates\n",
                 w1.waves - wa.waves, w1.axes - w0.axes, w1.coords - w0.coords);
    US_TEST_CHECK(w1.waves - wa.waves <= 180u + 200u + 220u);
    US_TEST_CHECK(w1.axes - w0.axes <= 4u * tiles);
    US_TEST_CHECK(w1.coords - w0.coords <= 2u * 3u * US_VRAM_SCREEN_H);
}

// ---- the sway's strips, exactly ------------------------------------------------------------------------------------

// a / d rounded up, d > 0.
static int64_t cdiv(int64_t a, int64_t d) {
    return -fdiv(-a, d);
}

// The texture coordinate at x of edges [x0, x1) whose coordinates are u0, u1 (sixteenths): rounded to the nearest,
// a half up (gpu's strips take it so).
static int32_t coord_ref(int64_t x, int64_t x0, int64_t x1, int64_t u0, int64_t u1) {
    return (int32_t)(u0 + fdiv(2 * (x - x0) * (u1 - u0) + (x1 - x0), 2 * (x1 - x0)));
}

// One screen axis of `texels` payload texels between the edges e0, e1 (US_RENDER_PX), cut to [0, limit) sixteenths:
// the edges rounded to sixteenths, an edge's texel coordinate the payload's (from texel 1) or, cut, the coordinate at
// the screen's edge, the pixels whose centres it holds; false when none.
static bool span_ref(int64_t e0, int64_t e1, int64_t texels, int32_t limit, us_render_span_t *s) {
    const int64_t x0 = fdiv(e0 + US_RENDER_SUB / 2, US_RENDER_SUB);
    const int64_t x1 = fdiv(e1 + US_RENDER_SUB / 2, US_RENDER_SUB);
    if (x1 <= 0 || x0 >= limit || x1 <= x0) {
        return false;
    }
    s->x0 = (int32_t)(x0 < 0 ? 0 : x0);
    s->x1 = (int32_t)(x1 > limit ? limit : x1);
    s->u0 = x0 < 0 ? coord_ref(0, x0, x1, SUB, SUB * (1 + texels)) : SUB;
    s->u1 = x1 > limit ? coord_ref(limit, x0, x1, SUB, SUB * (1 + texels)) : (int32_t)(SUB * (1 + texels));
    s->p0 = (int32_t)cdiv(s->x0 - SUB / 2, SUB);
    s->p1 = (int32_t)cdiv(s->x1 - SUB / 2, SUB);
    return s->p1 > s->p0;
}

// The strip of rows [r0, r1) of a sway's tile over the tile's rows `sy`, its span `sx`: its top and bottom where the
// tile's quad has them, at the rows' edges.
static us_render_piece_t strip_ref(const us_render_span_t *sx, const us_render_span_t *sy, int32_t r0, int32_t r1) {
    const int32_t y0 = r0 * SUB > sy->x0 ? r0 * SUB : sy->x0;
    const int32_t y1 = r1 * SUB < sy->x1 ? r1 * SUB : sy->x1;
    return (us_render_piece_t){.q = {.x0 = sx->x0,
                                     .y0 = y0,
                                     .x1 = sx->x1,
                                     .y1 = y1,
                                     .u0 = sx->u0,
                                     .v0 = coord_ref(y0, sy->x0, sy->x1, sy->u0, sy->u1),
                                     .u1 = sx->u1,
                                     .v1 = coord_ref(y1, sy->x0, sy->x1, sy->u0, sy->u1)},
                               .px = {sx->p0, r0, sx->p1, r1}};
}

// The pieces of tile (tx, ty) of a picture as the design's words give them, into out[0 ..), their count: unswayed its
// quad; swaying each screen row the tile covers moved by its skew worked out alone (skew_alone), a strip per run of
// rows whose cut spans are the same.
static uint32_t pieces_ref(const us_cache_pic_t *pic, const us_render_geo_t *g, uint32_t tx, uint32_t ty,
                           us_render_piece_t *out) {
    const int64_t n = us_render_payload(pic);
    const int64_t a0 = tx * n;
    const int64_t a1 = ty * n;
    const int64_t b0 = a0 + n < pic->head.w ? a0 + n : pic->head.w;
    const int64_t b1 = a1 + n < pic->head.h ? a1 + n : pic->head.h;
    us_render_span_t sy;
    const int64_t h_at = g->ax[1].at;
    if (!span_ref(h_at + a1 * g->ax[1].step, h_at + b1 * g->ax[1].step, b1 - a1, (int32_t)US_VRAM_SCREEN_H * SUB,
                  &sy)) {
        return 0;
    }
    if (g->sway.amp == 0) {
        us_render_span_t sx;
        const int64_t w_at = g->ax[0].at;
        if (!span_ref(w_at + a0 * g->ax[0].step, w_at + b0 * g->ax[0].step, b0 - a0, (int32_t)US_VRAM_SCREEN_W * SUB,
                      &sx)) {
            return 0;
        }
        out[0] = (us_render_piece_t){.q = {sx.x0, sy.x0, sx.x1, sy.x1, sx.u0, sy.u0, sx.u1, sy.u1},
                                     .px = {sx.p0, sy.p0, sx.p1, sy.p1}};
        return 1;
    }
    uint32_t k = 0;
    int32_t r0 = sy.p0;
    us_render_span_t run = {0};
    bool run_on = false;
    for (int32_t r = sy.p0; r <= sy.p1; r++) {
        us_render_span_t sx = {0};
        bool on = false;
        if (r < sy.p1) {
            const int64_t e = g->ax[0].at + skew_alone(pic, g, r);
            on =
                span_ref(e + a0 * g->ax[0].step, e + b0 * g->ax[0].step, b0 - a0, (int32_t)US_VRAM_SCREEN_W * SUB, &sx);
        }
        const bool same =
            on == run_on && (!on || (sx.x0 == run.x0 && sx.x1 == run.x1 && sx.u0 == run.u0 && sx.u1 == run.u1));
        if (r > sy.p0 && (r == sy.p1 || !same)) {
            out[k] = strip_ref(&run, &sy, r0, r);
            k += run_on ? 1u : 0u;
        }
        if (r == sy.p0 || !same) {
            r0 = r;
            run = sx;
            run_on = on;
        }
    }
    return k;
}

static uint32_t next_rand(uint32_t *seed) {
    *seed = *seed * 1664525u + 1013904223u;
    return *seed >> 8u;
}

// A picture of either tile size stored at a tenth of canvas scale to four times it, placed across and beyond the
// screen's edges, drawn minified and magnified, swaying by every row size and period (the m-th of a run: every fifth a
// period past the tables', every eleventh unswayed).
static void random_sway(uint32_t *seed, uint32_t m, us_cache_pic_t *pic, us_render_geo_t *g) {
    *pic = (us_cache_pic_t){0};
    pic->head.format = (uint8_t)(next_rand(seed) % 2u == 0u ? US_RENDER_FORMAT_8888 : US_RENDER_FORMAT_T8);
    const uint32_t n = us_render_payload(pic);
    pic->head.w = (uint16_t)(1u + next_rand(seed) % 700u);
    pic->head.h = (uint16_t)(1u + next_rand(seed) % 700u);
    pic->head.tiles_x = (uint8_t)((pic->head.w + n - 1u) / n);
    pic->head.tiles_y = (uint8_t)((pic->head.h + n - 1u) / n);
    pic->head.stored_scale = 6554u + next_rand(seed) % (4u * 65536u);
    pic->head.crop_y = (int16_t)(next_rand(seed) % 300u);
    pic->head.anchor_y = (int32_t)(next_rand(seed) % 20000u) - 10000;
    pic->head.src_w = (uint16_t)(1u + next_rand(seed) % 2000u);
    *g = (us_render_geo_t){0};
    for (uint32_t i = 0; i < 2u; i++) {
        g->ax[i].step = (int64_t)(100u + next_rand(seed) % 3000u) * US_RENDER_PX / 1000;
        g->ax[i].at = ((int64_t)(next_rand(seed) % 1200u) - 700) * US_RENDER_PX + next_rand(seed) % US_RENDER_PX;
    }
    g->sway = (us_render_sway_t){.phase = next_rand(seed) * 5u,
                                 .amp = (int32_t)(next_rand(seed) % 40000u) - 20000,
                                 .period = 1u + next_rand(seed) % (m % 5u == 0u ? 900u : 300u),
                                 .unit = 1 + (int32_t)(next_rand(seed) % 48u)};
    g->sway.amp = m % 11u == 0u ? 0 : g->sway.amp;
}

// The pieces of tile (tx, ty) render gives that differ from the design's (a missing or extra one counts), the design's
// strips counted into *strips.
static uint32_t tile_mismatches(const us_cache_pic_t *pic, const us_render_geo_t *g, uint32_t tx, uint32_t ty,
                                uint32_t *strips) {
    static us_render_piece_t want[US_VRAM_SCREEN_H];
    const uint32_t k = pieces_ref(pic, g, tx, ty, want);
    us_render_pieces_t it;
    us_render_piece_t p;
    uint32_t got = 0;
    uint32_t bad = 0;
    us_render_pieces_begin(&it, pic, g, tx, ty);
    while (us_render_pieces_next(&it, &p)) {
        const us_render_piece_t *w = got < k ? &want[got] : &p;
        bad += memcmp(&p.q, &w->q, sizeof p.q) != 0 || memcmp(p.px, w->px, sizeof p.px) != 0 ? 1u : 0u;
        got++;
    }
    *strips += k;
    bad += got != k ? 1u : 0u;
    if (g->turned || g->sway.amp == 0) {
        return bad;
    }
    // the same strips a run at a time (us_render_strips_next: draw_tile's runs, lane CPUFRAME), whatever the runs'
    // length
    us_gpu_quad_t q[16];
    int32_t px[16][4];
    const uint32_t max = 1u + (tx * 7u + ty * 3u + k) % 16u;
    uint32_t i = 0;
    us_render_pieces_begin(&it, pic, g, tx, ty);
    for (uint32_t n; (n = us_render_strips_next(&it, q, px, max)) > 0u;) {
        for (uint32_t j = 0; j < n; j++, i++) {
            bad += i >= k || memcmp(&q[j], &want[i].q, sizeof q[j]) != 0 || memcmp(px[j], want[i].px, sizeof px[j]) != 0
                       ? 1u
                       : 0u;
        }
    }
    return bad + (i != k ? 1u : 0u);
}

// render's strips of a swaying picture (us_render_pieces_*: each tile's edges worked out once, a strip's top and bottom
// stepped by quotient and remainder, each row's skew from the picture's tables) are the design's, strip for strip,
// over 300 random placements and sways (random_sway); an unswayed tile's one quad is the design's too.
static void test_sway_pieces_exact(void) {
    uint32_t seed = 777u;
    uint32_t bad = 0;
    uint32_t strips = 0;
    for (uint32_t m = 0; m < 300u; m++) {
        us_cache_pic_t pic;
        us_render_geo_t g;
        random_sway(&seed, m, &pic, &g);
        for (uint32_t ty = 0; ty < pic.head.tiles_y; ty++) {
            for (uint32_t tx = 0; tx < pic.head.tiles_x; tx++) {
                bad += tile_mismatches(&pic, &g, tx, ty, &strips);
            }
        }
    }
    (void)printf("test_render_geo: %u strips of swaying tiles as the design's\n", strips);
    US_TEST_CHECK(bad == 0u && strips > 10000u);
}

// The cover test of a piece's pixels as the design's words give it: every cell holding a pixel set.
static bool covered_ref(const uint32_t cover[US_RENDER_CELL_ROWS], const int32_t px[4]) {
    const int32_t cell = (int32_t)US_BUDGET_RENDER_CULLING_CELL_PX;
    for (int32_t r = px[1] / cell; r <= (px[3] - 1) / cell; r++) {
        for (int32_t c = px[0] / cell; c <= (px[2] - 1) / cell; c++) {
            if ((cover[r] >> (uint32_t)c & 1u) == 0u) {
                return false;
            }
        }
    }
    return true;
}

// The n-th random cover test: a grid full, dense or half set, the pixels of a piece on the screen (every third as wide
// or tall as the screen at most, else 40 pixels).
static void random_cover(uint32_t *seed, uint32_t n, uint32_t cover[US_RENDER_CELL_ROWS], int32_t px[4]) {
    for (uint32_t r = 0; r < US_RENDER_CELL_ROWS; r++) {
        const uint32_t bits = next_rand(seed) << 8u | next_rand(seed);
        cover[r] = n % 4u == 0u ? UINT32_MAX : n % 4u == 1u ? bits : bits | next_rand(seed);
    }
    for (uint32_t i = 0; i < 2u; i++) {
        const uint32_t lim = i == 0u ? US_VRAM_SCREEN_W : US_VRAM_SCREEN_H;
        const uint32_t len = 1u + next_rand(seed) % (n % 3u == 0u ? lim : 40u);
        px[i] = (int32_t)(next_rand(seed) % (lim - (len < lim ? len : lim) + 1u));
        px[i + 2u] = px[i] + (int32_t)len;
    }
}

// us_render_covered reads one word of the grid per row of cells (lane HWRUN3: a sway's strip, one screen row, tested
// each of its cells) and answers as the design's words over pixels of every width and height on the screen and grids
// from empty to full.
static void test_covered(void) {
    uint32_t full[US_RENDER_CELL_ROWS];
    for (uint32_t r = 0; r < US_RENDER_CELL_ROWS; r++) {
        full[r] = UINT32_MAX;
    }
    const int32_t row[4] = {0, 0, (int32_t)US_VRAM_SCREEN_W, 1};
    const int32_t two[4] = {3, 8, (int32_t)US_VRAM_SCREEN_W - 1, 24};
    const uint32_t c0 = us_render_work().cells;
    US_TEST_CHECK(us_render_covered(full, row) && us_render_work().cells - c0 == 1u);
    US_TEST_CHECK(us_render_covered(full, two) && us_render_work().cells - c0 == 3u);
    uint32_t seed = 4242u;
    uint32_t bad = 0;
    uint32_t yes = 0;
    for (uint32_t n = 0; n < 40000u; n++) {
        uint32_t cover[US_RENDER_CELL_ROWS];
        int32_t px[4];
        random_cover(&seed, n, cover, px);
        const bool got = us_render_covered(cover, px);
        bad += got != covered_ref(cover, px) ? 1u : 0u;
        yes += got ? 1u : 0u;
    }
    US_TEST_CHECK(bad == 0u && yes > 1000u && yes < 39000u);
}

// ---- scroll --------------------------------------------------------------------------------------------------------

// B1 (504 canvas px wide) as an object at x 0 scrolling 10 canvas px a second for 3 s: wrapped by 504 - 480 = 24 px it
// sits 6 px left (its first visible texel the 7th); O1 (252 wide) scrolling does not move.
static void test_scroll(void) {
    start();
    object(0, B1, 0, 0, 0, 0, ONE, US_BLEND_ALPHA);
    object(1, O1, 300, 100, 0, 0, ONE, US_BLEND_ALPHA);
    for (uint32_t k = 0; k < 2u; k++) {
        us_op_t op = {.code = US_OP_OBJ_SCROLL};
        op.u.obj_scroll = (us_op_obj_scroll_t){.obj = k, .speed = 10 * SUB};
        apply(&op, NULL);
    }
    s_now += 3000000u;
    drawn();
    const us_gpu_host_event_t *first = NULL;
    const us_gpu_host_event_t *last = NULL;
    US_TEST_CHECK(strips(bind_of(B1, 0, s_n0, s_n1), &first, &last) > 0u);
    US_TEST_CHECK(first->q.x0 == 0 && first->q.u0 == (1 + 6) * SUB);
    US_TEST_CHECK(strips(bind_of(O1, 0, s_n0, s_n1), &first, &last) > 0u);
    US_TEST_CHECK(first->q.x0 == 300 * SUB && first->q.u0 == SUB);
}

// ---- diffusion -----------------------------------------------------------------------------------------------------

// At full level with variants (option A): O1's variant B2 drawn instead of O1, fixed to the canvas (its texel (1, 1)
// at the camera's view of the canvas origin), no warp; the background, which has no variant, drawn as it is; with
// DIFFUSE_OFF faded out, O1 again.
static void test_variants(void) {
    start();
    camera(30, ONE);
    const uint32_t v[1][3] = {{O1, STEP, B2}};
    tables(NULL, 0u, v, 1u);
    background(B1);
    object(0, O1, 60, 40, 0, 0, ONE, US_BLEND_ALPHA);
    diffuse(FULL, 0, 100, 0);
    drawn();
    US_TEST_CHECK(binds(B2) && !binds(O1) && binds(B1) && copies() == 0u);
    const us_gpu_host_event_t *first = NULL;
    const us_gpu_host_event_t *last = NULL;
    US_TEST_CHECK(strips(bind_of(B2, 0, s_n0, s_n1), &first, &last) > 0u);
    US_TEST_CHECK(first->q.x0 == 0 && first->q.y0 == 0 && first->q.v0 == (1 + 30) * SUB); // 30 rows above the screen
    diffuse_off();
    drawn();
    US_TEST_CHECK(binds(O1) && !binds(B2));
    camera(0, ONE);
}

// A class-G cross-fade from O1 to O4 under the diffusion: the composite of their variants B2 (old) and O6 (new), the
// first pass from the old variant (render.md section 8.1: displacement commutes with the mix).
static void test_variant_xfade(void) {
    start();
    const uint32_t p[1][3] = {{O1, O4, 0u}};
    const uint32_t v[2][3] = {{O1, STEP, B2}, {O4, STEP, O6}};
    tables(p, 1u, v, 2u);
    object(0, O1, 60, 40, 0, 0, ONE, US_BLEND_ALPHA);
    diffuse(FULL, 0, 100, 0);
    drawn();
    us_op_t op = {.code = US_OP_OBJ_XFADE};
    op.u.obj_xfade = (us_op_obj_xfade_t){.obj = 0, .asset = O4, .time = 200};
    apply(&op, NULL);
    s_now += 5u * FRAME;
    drawn();
    const uint32_t cut = blend_at(bind_of(B2, 0, s_n0, s_n1))->blend.dst;
    US_TEST_CHECK(binds(B2) && binds(O6) && !binds(O1) && !binds(O4));
    US_TEST_CHECK(cut == US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA); // pass 1, the frame times one less the old variant's alpha
    US_TEST_CHECK(bind_of(B2, 0, s_n0, s_n1) < bind_of(O6, 0, s_n0, s_n1));
}

// The frame's warp at `strength` and `level` with the camera at rest (us_test_warp.h); its cells.
static uint32_t warp_cells(uint32_t strength, uint32_t level) {
    uint32_t n = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&n);
    const us_test_warp_t w = {.strength = strength, .level = level, .scale = ONE};
    return us_test_warp_cells(e, s_n0, s_n1, &w);
}

// A warp site (option B): O1 itself (no variant drawn though the table has one), then the warp at the op's strength,
// every one of the screen's 60 x 34 cells displaced as the model says; no VRAM read the list did not write.
static void test_warp_site(void) {
    start();
    const uint32_t v[1][3] = {{O1, STEP, B2}};
    tables(NULL, 0u, v, 1u);
    background(B1);
    object(0, O1, 60, 40, 0, 0, ONE, US_BLEND_ALPHA);
    diffuse(FULL, 0, 200, US_DIFFUSE_FLAGS_WARP);
    drawn();
    US_TEST_CHECK(binds(O1) && !binds(B2) && copies() >= 2u);
    const uint32_t cells = warp_cells(200, FULL);
    US_TEST_CHECK(cells == (US_VRAM_SCREEN_W / CELL) * (US_VRAM_SCREEN_H / CELL));
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u && us_gpu_host_self_reads() == 0u);
    diffuse_off();
}

// An option-A site fading in over 1 s: at its start (level 0) nothing; half way the plain pictures warped with the
// displacement scaled by the level; at full level the variants, no warp.
static void test_level_fade(void) {
    start();
    const uint32_t v[1][3] = {{O1, STEP, B2}};
    tables(NULL, 0u, v, 1u);
    background(B1);
    object(0, O1, 60, 40, 0, 0, ONE, US_BLEND_ALPHA);
    diffuse(FULL, 1000, 256, 0);
    drawn();
    US_TEST_CHECK(copies() == 0u && binds(O1)); // the first frame: level 0
    s_now += 500000u;
    drawn();
    bool shown = false;
    const uint32_t level = us_scene_effect_view(&s_scene, US_TARGET_DIFFUSION, &shown, NULL);
    US_TEST_CHECK(level > 0u && level < FULL && binds(O1) && !binds(B2));
    US_TEST_CHECK(warp_cells(256, level) == (US_VRAM_SCREEN_W / CELL) * (US_VRAM_SCREEN_H / CELL));
    s_now += 600000u;
    drawn();
    US_TEST_CHECK(copies() == 0u && binds(B2) && !binds(O1));
    diffuse_off();
}

// The minified layers of a frame (us_render_minified, the slice's T-PIX class): a picture whose stored scale is the
// drawn scale is not one (B1 at scale one; O4 at one half drawn from its half O5), O4 at three quarters has no variant
// at or below one and is drawn minified, four stored texels to three screen pixels (16.16).
static void test_minified(void) {
    start();
    background(B1);
    object(0, O4, 100, 100, 0, 0, ONE / 2u, US_BLEND_ALPHA);
    drawn();
    uint32_t assets[2] = {0};
    uint32_t dens[2] = {0};
    US_TEST_CHECK(us_render_minified(assets, dens, 2) == 0u);
    object(1, O4, 300, 100, 0, 0, ONE * 3u / 4u, US_BLEND_ALPHA);
    drawn();
    US_TEST_CHECK(us_render_minified(assets, dens, 2) == 1u && assets[0] == O4 && dens[0] == ONE * 4u / 3u);
    US_TEST_CHECK(us_render_minified(assets, dens, 0) == 1u); // counted beyond the room it is given
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_render_geo: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    if (!us_test_tmpdir(s_dir, sizeof s_dir, "render_geo") || !write_package()) {
        (void)printf("test_render_geo: no synthetic package\n");
        return 1;
    }
    boot();
    test_rotated();
    test_sway();
    test_sway_list_room();
    test_sway_rows_once();
    test_sway_skew_exact();
    test_sway_pieces_exact();
    test_covered();
    test_scroll();
    test_variants();
    test_variant_xfade();
    test_minified();
    test_warp_site();
    test_level_fade();
    return us_test_result("test_render_geo");
}
