// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of gpu's batches and list sizes (ruling LR-24; gpu.h us_gpu_batch, US_BUDGET_GPU_PORT_BYTES_*) over
// the host recorder: a batch's slots written in any order and drawn in parts, each part one draw call of its slots'
// sprites; sprites written by one put into their own slots; runs drawn by one call with their modulations; the list's
// size as the sum of the bytes each call adds on the PSP, from a list's start to its finish; and misuse in child
// processes (a slot past the room, a part past it, a batch of an earlier list, a negative texel, an unwritten slot
// drawn, a batch the list has no room for, a put past the room or of an empty sprite, a run past the room or empty);
// the rotated quad (gpu.h us_gpu_quad4) cut to the target on the CPU into one triangle fan, its texture coordinates
// carried along the cut edges, nothing for a quad off the target, a quad that is no parallelogram refused. What the GE
// draws from a batch and a rotated quad is the PPSSPP smokes' (tests/psp/gpu, tests/psp/render).

#include <stdint.h>
#include <string.h>

#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gpu/gpu.h"
#include "gpu/gpu_port.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_death.h"

static US_ALIGNED(64) uint8_t s_mem[US_BUDGET_GPU_BYTES];
static US_ALIGNED(64) uint8_t s_texels[4096];

// The events recorded since the last reset, and their number.
static const us_gpu_host_event_t *events(uint32_t *n) {
    return us_gpu_host_events(n);
}

static us_dma_buf_t texels(void) {
    return (us_dma_buf_t){.ptr = s_texels, .bytes = sizeof s_texels};
}

// Starts the host GE (once a process: gpu.c asserts it) and a list with a 16 x 16 RAM texture bound.
static void begin_textured(void) {
    static bool started;
    if (!started) {
        us_sys_host_reset();
        us_gpu_host_reset();
        us_mem_arena_t a;
        us_mem_arena_init(&a, s_mem, sizeof s_mem);
        US_TEST_CHECK(us_gpu_init(&a) == US_OK);
        started = true;
    }
    us_gpu_frame_begin();
    static us_dma_buf_t buf;
    buf = texels();
    const us_gpu_tex_t t = {.ram = &buf, .stride_px = 16u, .log2_w = 4u, .log2_h = 4u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
}

static us_gpu_rect_t rect(int x0, int y0, int x1, int y1) {
    return (us_gpu_rect_t){.x0 = (int16_t)x0, .y0 = (int16_t)y0, .x1 = (int16_t)x1, .y1 = (int16_t)y1};
}

// Whether event `e` is sprite `index` of a draw call of `count` drawing `r` from `uv` (in sixteenths).
static bool is_sprite(const us_gpu_host_event_t *e, uint32_t index, uint32_t count, us_gpu_rect_t r, us_gpu_rect_t uv) {
    const int32_t s = US_GPU_SUB;
    return e->kind == US_GPU_HOST_SPRITE && e->a == index && e->b == count && e->q.x0 == r.x0 * s &&
           e->q.y0 == r.y0 * s && e->q.x1 == r.x1 * s && e->q.y1 == r.y1 * s && e->q.u0 == uv.x0 * s &&
           e->q.v0 == uv.y0 * s && e->q.u1 == uv.x1 * s && e->q.v1 == uv.y1 * s;
}

// ---- the batch -----------------------------------------------------------------------------------------------------

// Slots written out of order and drawn in parts: each part one draw call of its slots in slot order, a part of none
// draws nothing, a part drawn again draws again; the list grows by the reservation's jump and vertices, texturing's
// state once and a draw per part; a sprite of its own is a batch of one.
static void test_batch(void) {
    begin_textured();
    const us_gpu_rect_t r[3] = {rect(0, 0, 8, 8), rect(10, 0, 18, 4), rect(-4, 20, 4, 30)};
    const us_gpu_rect_t uv[3] = {rect(0, 0, 8, 8), rect(8, 0, 16, 4), rect(0, 6, 8, 16)};
    const uint32_t b0 = us_gpu_host_list_bytes();
    uint32_t n0 = 0;
    (void)events(&n0);
    const us_gpu_batch_t b = us_gpu_batch(4u);
    US_TEST_CHECK(us_gpu_host_list_bytes() - b0 == US_GPU_PORT_BYTES_BATCH(4u));
    for (uint32_t k = 3; k > 0; k--) {
        us_gpu_batch_set(&b, k - 1u, &r[k - 1u], &uv[k - 1u]);
    }
    uint32_t n = 0;
    (void)events(&n);
    US_TEST_CHECK(n == n0); // reserving and writing record nothing
    us_gpu_batch_draw(&b, 0u, 2u);
    us_gpu_batch_draw(&b, 2u, 1u);
    us_gpu_batch_draw(&b, 1u, 0u);
    us_gpu_batch_draw(&b, 1u, 1u);
    const us_gpu_host_event_t *e = events(&n);
    // texturing on, then the three parts that draw
    US_TEST_CHECK(n == n0 + 5u && e[n0].kind == US_GPU_HOST_SET && e[n0].a == (uint32_t)US_GPU_PORT_CAP_TEXTURE);
    US_TEST_CHECK(is_sprite(&e[n0 + 1u], 0u, 2u, r[0], uv[0]) && is_sprite(&e[n0 + 2u], 1u, 2u, r[1], uv[1]));
    US_TEST_CHECK(is_sprite(&e[n0 + 3u], 0u, 1u, r[2], uv[2]) && is_sprite(&e[n0 + 4u], 0u, 1u, r[1], uv[1]));
    US_TEST_CHECK(us_gpu_host_list_bytes() - b0 ==
                  US_GPU_PORT_BYTES_BATCH(4u) + US_BUDGET_GPU_PORT_BYTES_SET + 3u * US_BUDGET_GPU_PORT_BYTES_DRAW);
    const uint32_t b1 = us_gpu_host_list_bytes();
    us_gpu_sprite(&r[0], &uv[0]);
    e = events(&n);
    US_TEST_CHECK(is_sprite(&e[n - 1u], 0u, 1u, r[0], uv[0]));
    US_TEST_CHECK(us_gpu_host_list_bytes() - b1 == US_GPU_PORT_BYTES_BATCH(1u) + US_BUDGET_GPU_PORT_BYTES_DRAW);
    us_gpu_frame_end();
}

// Sprites written by one put, each into its own slot in any order: drawn as if set one by one (slot order), the
// reservation's bytes alone (a put adds nothing to the list).
static void test_put(void) {
    begin_textured();
    const us_gpu_sprite_t sp[3] = {{rect(0, 0, 8, 8), 2u}, {rect(10, 0, 18, 4), 0u}, {rect(-4, 20, 4, 30), 1u}};
    const us_gpu_rect_t uv = rect(1, 1, 9, 9);
    const uint32_t b0 = us_gpu_host_list_bytes();
    uint32_t n0 = 0;
    (void)events(&n0);
    const us_gpu_batch_t b = us_gpu_batch(3u);
    us_gpu_batch_put(&b, sp, 3u, &uv);
    US_TEST_CHECK(us_gpu_host_list_bytes() - b0 == US_GPU_PORT_BYTES_BATCH(3u));
    us_gpu_batch_draw(&b, 0u, 3u);
    uint32_t n = 0;
    const us_gpu_host_event_t *e = events(&n);
    US_TEST_CHECK(n == n0 + 4u && e[n0].kind == US_GPU_HOST_SET); // texturing on, then one call of three
    US_TEST_CHECK(is_sprite(&e[n0 + 1u], 0u, 3u, sp[1].r, uv) && is_sprite(&e[n0 + 2u], 1u, 3u, sp[2].r, uv) &&
                  is_sprite(&e[n0 + 3u], 2u, 3u, sp[0].r, uv));
    us_gpu_frame_end();
}

// Runs drawn by one call: each its modulation, then its sprites as one draw call, the bytes of a modulation and a draw
// a run; the last modulation holds.
static void test_runs(void) {
    begin_textured();
    const us_gpu_sprite_t sp[3] = {{rect(0, 0, 8, 8), 0u}, {rect(10, 0, 18, 4), 1u}, {rect(-4, 20, 4, 30), 2u}};
    const us_gpu_rect_t uv = rect(1, 1, 9, 9);
    const us_gpu_batch_t b = us_gpu_batch(3u);
    us_gpu_batch_put(&b, sp, 3u, &uv);
    const us_gpu_run_t runs[2] = {{.first = 0u, .count = 2u, .abgr = 0xFF808080u},
                                  {.first = 2u, .count = 1u, .abgr = 0xFF040404u}};
    const uint32_t b0 = us_gpu_host_list_bytes();
    uint32_t n0 = 0;
    (void)events(&n0);
    us_gpu_batch_draw_runs(&b, runs, 2u);
    uint32_t n = 0;
    const us_gpu_host_event_t *e = events(&n);
    US_TEST_CHECK(n == n0 + 6u && e[n0].kind == US_GPU_HOST_SET); // texturing on, then two runs
    US_TEST_CHECK(e[n0 + 1u].kind == US_GPU_HOST_MODULATE && e[n0 + 1u].a == runs[0].abgr);
    US_TEST_CHECK(is_sprite(&e[n0 + 2u], 0u, 2u, sp[0].r, uv) && is_sprite(&e[n0 + 3u], 1u, 2u, sp[1].r, uv));
    US_TEST_CHECK(e[n0 + 4u].kind == US_GPU_HOST_MODULATE && e[n0 + 4u].a == runs[1].abgr);
    US_TEST_CHECK(is_sprite(&e[n0 + 5u], 0u, 1u, sp[2].r, uv));
    US_TEST_CHECK(us_gpu_host_list_bytes() - b0 ==
                  US_BUDGET_GPU_PORT_BYTES_SET +
                      2u * (US_BUDGET_GPU_PORT_BYTES_MODULATE + US_BUDGET_GPU_PORT_BYTES_DRAW));
    us_gpu_frame_end();
}

// The list's size: a list starts with its start and the base state (every state off but the scissor, which sceGu
// sends with its rectangle) and ends with its finish; the finish reports the sum, and each call adds its bytes, the
// coverage band's texel addition and reverse subtraction (ruling W4-R23) recorded as such.
static void test_list_bytes(void) {
    begin_textured();
    const uint32_t base = US_BUDGET_GPU_PORT_BYTES_LIST_START +
                          (US_GPU_PORT_CAP_COUNT - 1u) * US_BUDGET_GPU_PORT_BYTES_SET +
                          US_BUDGET_GPU_PORT_BYTES_SET_SCISSOR;
    const uint32_t bind = US_BUDGET_GPU_PORT_BYTES_TEX + US_BUDGET_GPU_PORT_BYTES_TEX_FLUSH;
    US_TEST_CHECK(us_gpu_host_list_bytes() == base + bind);
    const us_gpu_rect_t r = rect(0, 0, 4, 4);
    us_gpu_fill(&r, 0xFF000000u);
    us_gpu_clear(0u);
    us_gpu_modulate(0x80808080u);
    us_gpu_clut(us_gpu_list_memory(64u), US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 0u);
    // the coverage band's state (ruling W4-R23): texels added to a colour, a reverse subtraction
    uint32_t n = 0;
    (void)events(&n);
    us_gpu_tex_add(0x40FFFFFFu);
    const us_gpu_blend_t rev = {.op = US_GPU_BLEND_REVERSE_SUBTRACT,
                                .src = US_GPU_FACTOR_SRC_ALPHA,
                                .dst = US_GPU_FACTOR_FIX,
                                .dst_fix = 0xFFFFFFu};
    us_gpu_blend(&rev);
    const uint32_t calls = US_BUDGET_GPU_PORT_BYTES_FILL + US_BUDGET_GPU_PORT_BYTES_CLEAR +
                           US_BUDGET_GPU_PORT_BYTES_MODULATE + US_GPU_PORT_BYTES_LIST_MEMORY(64u) +
                           US_BUDGET_GPU_PORT_BYTES_CLUT + US_BUDGET_GPU_PORT_BYTES_TEX_ADD +
                           US_BUDGET_GPU_PORT_BYTES_BLEND + US_BUDGET_GPU_PORT_BYTES_SET;
    US_TEST_CHECK(us_gpu_host_list_bytes() == base + bind + calls);
    const us_gpu_host_event_t *e = events(&n);
    US_TEST_CHECK(e[n - 3u].kind == US_GPU_HOST_TEX_ADD && e[n - 3u].a == 0x40FFFFFFu);
    US_TEST_CHECK(e[n - 2u].kind == US_GPU_HOST_BLEND && e[n - 2u].blend.op == US_GPU_BLEND_REVERSE_SUBTRACT);
    us_gpu_blend(NULL);
    us_gpu_modulate(0xFFFFFFFFu);
    const uint32_t restore = US_BUDGET_GPU_PORT_BYTES_SET + US_BUDGET_GPU_PORT_BYTES_MODULATE;
    us_gpu_frame_end();
    e = events(&n);
    uint32_t fin = n;
    while (fin > 0u && e[fin - 1u].kind != US_GPU_HOST_LIST_FINISH) {
        fin--;
    }
    US_TEST_CHECK(fin > 0u && e[fin - 1u].a == base + bind + calls + restore + US_BUDGET_GPU_PORT_BYTES_FINISH);
}

// ---- the rotated quad -----------------------------------------------------------------------------------------------

static us_gpu_vertex_t vtx(int32_t x, int32_t y, int32_t u, int32_t v) {
    return (us_gpu_vertex_t){.x = x, .y = y, .u = u, .v = v};
}

// The last event, a fan of `count` corners, and the list's growth by it since `b0` (one fan's bytes).
static const us_gpu_host_event_t *last_fan(uint32_t count, uint32_t b0) {
    uint32_t n = 0;
    const us_gpu_host_event_t *e = events(&n);
    US_TEST_CHECK(n > 0u && e[n - 1u].kind == US_GPU_HOST_FAN && e[n - 1u].c == count);
    US_TEST_CHECK(us_gpu_host_list_bytes() - b0 == US_GPU_PORT_BYTES_FAN(count));
    return &e[n - 1u];
}

// The affine map of a rotated square of side 20 px about (100, 50), turned so that its texels' columns run along
// (12, 16) / 20 and its rows along (-16, 12) / 20 (sixteenths of a texel per sixteenth of a pixel scaled by 16):
// texel (u, v) at pixel corner (x0 + (12 u - 16 v) / 20, y0 + (16 u + 12 v) / 20).
static void square(int32_t x0, int32_t y0, us_gpu_vertex_t v[4]) {
    const int32_t s = US_GPU_SUB;
    v[0] = vtx(x0 * s, y0 * s, 0, 0);
    v[1] = vtx((x0 + 12) * s, (y0 + 16) * s, 20 * s, 0);
    v[2] = vtx((x0 - 4) * s, (y0 + 28) * s, 20 * s, 20 * s);
    v[3] = vtx((x0 - 16) * s, (y0 + 12) * s, 0, 20 * s);
}

// Whether corner c lies on the square's affine map within one sixteenth of a texel (the cut's rounding).
static bool on_map(const us_gpu_vertex_t *c, int32_t x0, int32_t y0) {
    const int64_t dx = (int64_t)c->x - (int64_t)x0 * US_GPU_SUB;
    const int64_t dy = (int64_t)c->y - (int64_t)y0 * US_GPU_SUB;
    // the inverse of x = (12 u - 16 v) / 20, y = (16 u + 12 v) / 20: u = (12 dx + 16 dy) / 20, v = (-16 dx + 12 dy) /
    // 20
    const int64_t u = (12 * dx + 16 * dy) / 20;
    const int64_t v = (-16 * dx + 12 * dy) / 20;
    return u - c->u >= -1 && u - c->u <= 1 && v - c->v >= -1 && v - c->v <= 1;
}

// A quad inside the target is one fan of its four corners; one across the left edge is cut there, its texture
// coordinate at the cut half way; one across a corner of the target loses that corner and gains the cuts, every corner
// on the target and on the quad's affine map; one off the target draws nothing and adds nothing.
static void test_quad4(void) {
    begin_textured();
    const int32_t s = US_GPU_SUB;
    us_gpu_vertex_t q[4];
    square(100, 50, q);
    uint32_t b0 = us_gpu_host_list_bytes();
    us_gpu_quad4(q);
    const us_gpu_host_event_t *f = last_fan(4u, b0 + US_BUDGET_GPU_PORT_BYTES_SET); // texturing turned on first
    for (uint32_t i = 0; i < 4u; i++) {
        US_TEST_CHECK(memcmp(&f->fan[i], &q[i], sizeof q[i]) == 0);
    }
    // a rectangle from x = -32 to 32 px: cut at x = 0, its texels from u = 128 sixteenths on
    const us_gpu_vertex_t r[4] = {vtx(-32 * s, 10 * s, 0, 0), vtx(32 * s, 10 * s, 256, 0),
                                  vtx(32 * s, 20 * s, 256, 128), vtx(-32 * s, 20 * s, 0, 128)};
    b0 = us_gpu_host_list_bytes();
    us_gpu_quad4(r);
    f = last_fan(4u, b0);
    const us_gpu_vertex_t want[4] = {vtx(0, 10 * s, 128, 0), vtx(32 * s, 10 * s, 256, 0), vtx(32 * s, 20 * s, 256, 128),
                                     vtx(0, 20 * s, 128, 128)};
    for (uint32_t i = 0; i < 4u; i++) {
        US_TEST_CHECK(memcmp(&f->fan[i], &want[i], sizeof want[i]) == 0);
    }
    // the square about the top-left corner of the target: two cuts on each edge but one corner off
    square(4, -6, q);
    b0 = us_gpu_host_list_bytes();
    us_gpu_quad4(q);
    uint32_t n = 0;
    const us_gpu_host_event_t *e = events(&n);
    f = &e[n - 1u];
    US_TEST_CHECK(f->kind == US_GPU_HOST_FAN && f->c >= 5u && f->c <= US_GPU_FAN_MAX);
    US_TEST_CHECK(us_gpu_host_list_bytes() - b0 == US_GPU_PORT_BYTES_FAN(f->c));
    for (uint32_t i = 0; i < f->c && i < US_GPU_FAN_MAX; i++) {
        US_TEST_CHECK(f->fan[i].x >= 0 && f->fan[i].y >= 0 && on_map(&f->fan[i], 4, -6));
    }
    // wholly above the target
    square(100, -40, q);
    const uint32_t n0 = n;
    b0 = us_gpu_host_list_bytes();
    us_gpu_quad4(q);
    (void)events(&n);
    US_TEST_CHECK(n == n0 && us_gpu_host_list_bytes() == b0);
    us_gpu_frame_end();
}

// ---- misuse --------------------------------------------------------------------------------------------------------

static void set_past_room(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(2u);
    const us_gpu_rect_t r = rect(0, 0, 1, 1);
    us_gpu_batch_set(&b, 2u, &r, &r);
}

static void draw_past_room(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(2u);
    us_gpu_batch_draw(&b, 1u, 2u);
}

static void batch_of_earlier_list(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(2u);
    us_gpu_frame_end();
    begin_textured();
    const us_gpu_rect_t r = rect(0, 0, 1, 1);
    us_gpu_batch_set(&b, 0u, &r, &r);
}

static void negative_texel(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(1u);
    const us_gpu_rect_t r = rect(0, 0, 4, 4);
    const us_gpu_rect_t uv = rect(-1, 0, 3, 4);
    us_gpu_batch_set(&b, 0u, &r, &uv);
}

static void empty_slot(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(1u);
    const us_gpu_rect_t r = rect(4, 4, 4, 8);
    us_gpu_batch_set(&b, 0u, &r, &r);
}

static void draw_unwritten(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(2u);
    const us_gpu_rect_t r = rect(0, 0, 1, 1);
    us_gpu_batch_set(&b, 0u, &r, &r);
    us_gpu_batch_draw(&b, 0u, 2u);
}

// a put of a sprite past the batch's room, a put of an empty sprite
static void put_past_room(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(2u);
    const us_gpu_sprite_t sp[2] = {{rect(0, 0, 1, 1), 0u}, {rect(0, 0, 1, 1), 2u}};
    us_gpu_batch_put(&b, sp, 2u, &sp[0].r);
}

static void put_empty(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(2u);
    const us_gpu_sprite_t sp[2] = {{rect(0, 0, 1, 1), 0u}, {rect(4, 4, 8, 4), 1u}};
    us_gpu_batch_put(&b, sp, 2u, &sp[0].r);
}

// a run past the room, an empty run
static void run_past_room(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(2u);
    const us_gpu_run_t r = {.first = 1u, .count = 2u, .abgr = 0xFF808080u};
    us_gpu_batch_draw_runs(&b, &r, 1u);
}

static void run_empty(void) {
    begin_textured();
    const us_gpu_batch_t b = us_gpu_batch(2u);
    const us_gpu_run_t r = {.first = 0u, .count = 0u, .abgr = 0xFF808080u};
    us_gpu_batch_draw_runs(&b, &r, 1u);
}

// a quad whose corners make no parallelogram
static void not_parallelogram(void) {
    begin_textured();
    const us_gpu_vertex_t v[4] = {vtx(0, 0, 0, 0), vtx(160, 0, 16, 0), vtx(160, 160, 16, 16), vtx(32, 160, 0, 16)};
    us_gpu_quad4(v);
}

// more sprites than a display list holds besides its finish
static void batch_over_list(void) {
    begin_textured();
    (void)us_gpu_batch(US_BUDGET_GPU_DISPLAY_LIST_BYTES / US_BUDGET_GPU_PORT_BYTES_SPRITE);
}

static bool died_in(us_test_death_t d, const char *file) {
    return d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, file) == 0 && d.trapped;
}

static void test_misuse(void) {
    void (*const in_gpu[])(void) = {set_past_room, draw_past_room,    batch_of_earlier_list, negative_texel,
                                    empty_slot,    not_parallelogram, put_past_room,         put_empty,
                                    run_past_room, run_empty};
    for (size_t i = 0; i < sizeof in_gpu / sizeof in_gpu[0]; i++) {
        const us_test_death_t d = us_test_death(in_gpu[i], true, false);
        if (!died_in(d, "gpu.c")) {
            (void)printf("misuse case %zu: hook calls %d, file %s\n", i, d.hook_calls, d.file);
        }
        US_TEST_CHECK(died_in(d, "gpu.c"));
    }
    // the recorder's checks: a slot drawn unwritten, a list with no room left for its finish (the PSP port's check)
    void (*const in_host[])(void) = {draw_unwritten, batch_over_list};
    for (size_t i = 0; i < sizeof in_host / sizeof in_host[0]; i++) {
        const us_test_death_t d = us_test_death(in_host[i], true, false);
        if (!died_in(d, "gpu_host.c")) {
            (void)printf("host misuse case %zu: hook calls %d, file %s\n", i, d.hook_calls, d.file);
        }
        US_TEST_CHECK(died_in(d, "gpu_host.c"));
    }
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_gpu_batch: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout); // the trap that follows ends the process without flushing it
}

int main(void) {
    us_panic_set_hook(report_panic);
    test_batch();
    test_put();
    test_runs();
    test_list_bytes();
    test_quad4();
    test_misuse();
    return us_test_result("test_gpu_batch");
}
