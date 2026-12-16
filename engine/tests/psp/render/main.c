// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The render smoke (testing.md T-SMOKE's piece for render; ADR-0016): an EBOOT that runs render over the real scene,
// cache, loader, pack and io in PPSSPPHeadless's software renderer, on the synthetic package `utsusemi convert
// --synthetic` builds (its pack files copied beside the EBOOT; synthetic data only). It finds the package's pictures
// by their shape, reads their texels as the cache holds them, builds scenes through scene's ops, and compares every
// pixel render draws with the frame computed on the CPU from the scene's definition (cases.c, ../fx/model.c).
// Results go to rendersmoke.txt next to the EBOOT, one key=value per line, ending with rendersmoke.done=1;
// engine/tests/psp/run.sh checks them.

#include <stdio.h>
#include <string.h>

#include <pspkernel.h>

#include "base/us_assert.h"
#include "cache/cache.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "render/render.h"
#include "smoke.h"
#include "sys/sys.h"

PSP_MODULE_INFO("rendersmoke", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_MAIN_THREAD_PRIORITY(US_BUDGET_THREAD_US_MAIN_PRIORITY);
PSP_MAIN_THREAD_STACK_SIZE_KB(US_BUDGET_THREAD_US_MAIN_STACK_BYTES / 1024u);
PSP_HEAP_SIZE_KB(64);

#define W            MODEL_W
#define H            MODEL_H
#define STRIDE       US_VRAM_STRIDE_PX
#define OUT_MAX      8192u
#define PATH_MAX_LEN 128u
#define POOL_BLOCKS  40u
#define TEXELS_MAX   (64u * 1024u)
#define FRAME_US     16680u
#define TRIES        8u
#define FOUND_MAX    32u

static char s_out[OUT_MAX];
static size_t s_used;
static char s_dir[PATH_MAX_LEN]; // the EBOOT's folder, with its '/'
static char s_path[PATH_MAX_LEN];
static us_scene_t s_scene;
static uint64_t s_now = 1000000u;
static uint32_t s_back; // the frame buffer of the last frame drawn whole
static bool s_stalled;
static uint32_t s_texels[TEXELS_MAX];
static uint32_t s_texels_used;
static smoke_pics_t s_pics;
static uint8_t s_mask[SMOKE_MASK_H * SMOKE_MASK_W];
static uint32_t s_mask_id;

// ---- results ---------------------------------------------------------------------------------------

void smoke_put(const char *key, const char *value) {
    const int n = snprintf(s_out + s_used, OUT_MAX - s_used, "%s=%s\n", key, value);
    if (n > 0 && (size_t)n < OUT_MAX - s_used) {
        s_used += (size_t)n;
    }
}

void smoke_put_u(const char *key, uint32_t value) {
    char v[16];
    (void)snprintf(v, sizeof v, "%u", (unsigned)value);
    smoke_put(key, v);
}

void smoke_verdict(const char *key, bool ok) {
    smoke_put(key, ok ? "pass" : "fail");
}

static void write_out(void) {
    FILE *f = fopen(s_path, "w");
    if (f != NULL) {
        (void)fwrite(s_out, 1, s_used, f);
        (void)fclose(f);
    }
}

// A failed US_ASSERT ends the run with its place in the results.
static void panic_hook(const us_panic_t *p) {
    char v[96];
    (void)snprintf(v, sizeof v, "%s:%u err %d", p->file, (unsigned)p->line, (int)p->err);
    smoke_put("rendersmoke.panic", v);
    write_out();
    us_sys_exit();
}

// ---- frames ----------------------------------------------------------------------------------------

us_scene_t *smoke_scene(void) {
    return &s_scene;
}

uint64_t smoke_now(void) {
    return s_now;
}

bool smoke_apply(const us_op_t *op, const us_scene_facts_t *facts) {
    return us_scene_apply(&s_scene, op, s_now, false, facts) == US_OK;
}

static void pump(void) {
    for (uint32_t n = 0; us_loader_step() && n < 100000u; n++) {
    }
}

// The pictures smoke_find reads in the frame being built (NULL: none).
static bool (*s_reader)(void);

// One frame at the scene time (architecture.md section 6: phases 2, 4, 6, 7), finished by the GE; the clocks are
// held when it stalls. False on an error.
static bool frame(void) {
    if (us_render_frame_begin() != US_OK || us_scene_advance(&s_scene, s_now) != US_OK) {
        return false;
    }
    const uint32_t back = us_gpu_back_buffer().offset;
    const bool read = s_reader == NULL || s_reader();
    const us_err_t err = us_render_draw(&s_scene, NULL, s_now);
    s_stalled = us_render_stalled();
    us_render_frame_end();
    us_gpu_drain();
    if (!s_stalled) {
        s_back = back;
        s_now += FRAME_US;
    }
    pump();
    return read && err == US_OK;
}

bool smoke_drawn(void) {
    for (uint32_t i = 0; i < TRIES; i++) {
        if (!frame()) {
            return false;
        }
        if (!s_stalled) {
            return true;
        }
    }
    return false;
}

const uint32_t *smoke_frame(void) {
    return us_gpu_vram_view(s_back);
}

uint32_t smoke_bad(const model_img_t *want) {
    const uint32_t *fb = smoke_frame();
    uint32_t bad = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const bool off = ((fb[y * STRIDE + x] ^ want->px[y][x]) & 0x00FFFFFFu) != 0u;
            if (off && bad == 0u) {
                char v[64]; // the first pixel off: where, what the GE drew, what the model wants
                (void)snprintf(v, sizeof v, "%u,%u,%08x,%08x", (unsigned)x, (unsigned)y, (unsigned)fb[y * STRIDE + x],
                               (unsigned)want->px[y][x]);
                smoke_put("render.first_bad", v);
            }
            bad += off ? 1u : 0u;
        }
    }
    return bad;
}

// ---- the package's pictures ------------------------------------------------------------------------

// The pictures of the bg and obj classes as found: their heads, and the texels of those the cases can draw.
static smoke_pic_t s_found[FOUND_MAX];
static bool s_read[FOUND_MAX];
static uint32_t s_found_count;

const smoke_pics_t *smoke_pics(void) {
    return &s_pics;
}

// Whether the cases can draw a picture: 8888, at stored scale one, one frame.
static bool drawable(const us_asset_picture_t *h) {
    return h->format == 0u && h->stored_scale == 0x10000u && h->frames == 1u && h->w > 0u && h->h > 0u;
}

// Texel (u, v) of a swizzled 8888 block of 128 texels square (16-byte by 8-row blocks, row-major).
static uint32_t swizzled(const uint8_t *block, uint32_t u, uint32_t v) {
    const uint32_t at = ((v / 8u) * 32u + u / 4u) * 128u + (v % 8u) * 16u + (u % 4u) * 4u;
    uint32_t t = 0;
    memcpy(&t, block + at, sizeof t);
    return t;
}

// Copies a resident picture's stored texels out of its tiles (payloads at texel (1, 1)).
static void copy_texels(const us_cache_pic_t *pic, smoke_pic_t *out) {
    const uint32_t w = pic->head.w;
    const uint32_t h = pic->head.h;
    const uint32_t n = US_FORMATS_META_TILE_8888_PAYLOAD_PX;
    uint32_t *px = &s_texels[s_texels_used];
    for (uint32_t y = 0; y < h; y++) {
        for (uint32_t x = 0; x < w; x++) {
            const us_dma_buf_t tile = us_cache_tile(pic, (y / n) * pic->head.tiles_x + x / n);
            px[y * w + x] = swizzled(tile.ptr, 1u + x % n, 1u + y % n);
        }
    }
    s_texels_used += w * h;
    out->px = px;
}

// Texel (u, v) of a swizzled 8-bit block of 256 texels square (16-byte by 8-row blocks, row-major).
static uint8_t swizzled8(const uint8_t *block, uint32_t u, uint32_t v) {
    return block[((v / 8u) * 16u + u / 16u) * 128u + (v % 8u) * 16u + u % 16u];
}

// Copies the canvas-sized I8 mask's texels out of its tiles (payloads at texel (1, 1)).
static void copy_mask(const us_cache_pic_t *pic, uint32_t id) {
    const uint32_t n = US_FORMATS_META_TILE_T8_PAYLOAD_PX;
    for (uint32_t y = 0; y < SMOKE_MASK_H; y++) {
        for (uint32_t x = 0; x < SMOKE_MASK_W; x++) {
            const us_dma_buf_t tile = us_cache_tile(pic, (y / n) * pic->head.tiles_x + x / n);
            s_mask[y * SMOKE_MASK_W + x] = swizzled8(tile.ptr, 1u + x % n, 1u + y % n);
        }
    }
    s_mask_id = id;
}

const uint8_t *smoke_mask(uint32_t *id) {
    *id = s_mask_id;
    return s_mask_id != 0u ? s_mask : NULL;
}

// The frame's reads: every picture not read yet that is resident now.
static bool read_found(void) {
    for (uint32_t i = 0; i < s_found_count; i++) {
        const us_cache_pic_t *pic = NULL;
        if (s_read[i] || us_cache_need(s_found[i].id, &pic) != US_OK || pic == NULL) {
            continue;
        }
        s_found[i].head = pic->head;
        s_read[i] = true;
        if (drawable(&pic->head) && s_texels_used + (uint32_t)pic->head.w * pic->head.h <= TEXELS_MAX) {
            copy_texels(pic, &s_found[i]);
        }
        const us_asset_picture_t *h = &pic->head;
        if (h->format == 3u && h->w == SMOKE_MASK_W && h->h == SMOKE_MASK_H && h->stored_scale == 0x10000u) {
            copy_mask(pic, s_found[i].id); // an I8 picture of the canvas's size: the object mask
        }
    }
    return true;
}

static bool all_read(void) {
    for (uint32_t i = 0; i < s_found_count; i++) {
        if (!s_read[i]) {
            return false;
        }
    }
    return true;
}

// The first picture of class `cls` the cases can draw, other than `not` and no wider than the screen; with `chain` one
// with a variant and an even full size (its centre on whole pixels); false when there is none.
static bool choose(uint32_t cls, bool chain, uint32_t not, smoke_pic_t *out) {
    for (uint32_t i = 0; i < s_found_count; i++) {
        const smoke_pic_t *p = &s_found[i];
        const bool even = p->head.full_w % 2u == 0u && p->head.full_h % 2u == 0u;
        us_cache_chain_t c = {0};
        const bool chained = us_cache_chain(p->id, &c) == US_OK && c.smaller != 0u; // its half follows it
        if (US_PACK_CLASS(p->id) == cls && p->px != NULL && p->id != not && p->head.full_w <= W &&
            (!chain || (chained && even))) {
            *out = *p;
            return true;
        }
    }
    return false;
}

// Whether two drawable pictures differ in alpha somewhere (their stored rectangles compared as placed at one origin).
static bool alpha_differs(const smoke_pic_t *a, const smoke_pic_t *b) {
    if (a->head.w != b->head.w || a->head.h != b->head.h || a->head.crop_x != b->head.crop_x ||
        a->head.crop_y != b->head.crop_y) {
        return true;
    }
    for (uint32_t i = 0; i < (uint32_t)a->head.w * a->head.h; i++) {
        if ((a->px[i] ^ b->px[i]) >> 24 != 0u) {
            return true;
        }
    }
    return false;
}

bool smoke_wide(smoke_pic_t *out) {
    for (uint32_t i = 0; i < s_found_count; i++) {
        if (s_found[i].px != NULL && s_found[i].head.full_w > W) {
            *out = s_found[i];
            return true;
        }
    }
    return false;
}

bool smoke_other_alpha(const smoke_pic_t *like, uint32_t not, smoke_pic_t *out) {
    for (uint32_t i = 0; i < s_found_count; i++) {
        const smoke_pic_t *p = &s_found[i];
        if (p->px != NULL && p->id != like->id && p->id != not && alpha_differs(p, like)) {
            *out = *p;
            return true;
        }
    }
    return false;
}

// Finds the pictures of the bg and obj classes, reads them through frames of an empty scene, and chooses the cases'.
static bool smoke_find(void) {
    const uint32_t classes[2] = {US_ASSET_CLASS_BG, US_ASSET_CLASS_OBJ};
    for (uint32_t c = 0; c < 2u; c++) {
        for (uint32_t i = 0; i < us_pack_count(classes[c]) && s_found_count < FOUND_MAX; i++) {
            s_found[s_found_count++] = (smoke_pic_t){.id = US_PACK_ID(classes[c], i)};
        }
    }
    s_reader = read_found;
    for (uint32_t i = 0; i < TRIES && !all_read(); i++) {
        if (!frame()) {
            break;
        }
    }
    s_reader = NULL;
    smoke_put_u("render.pictures", s_found_count);
    return all_read() && choose(US_ASSET_CLASS_BG, true, 0, &s_pics.bg) &&
           choose(US_ASSET_CLASS_OBJ, false, 0, &s_pics.a) && choose(US_ASSET_CLASS_OBJ, false, s_pics.a.id, &s_pics.b);
}

// ---- the run ---------------------------------------------------------------------------------------

static bool arena(uint32_t bytes, us_mem_arena_t *a) {
    void *mem = NULL;
    if (us_sys_mem_alloc(bytes, &mem) != US_OK) {
        return false;
    }
    us_mem_arena_init(a, mem, bytes);
    return true;
}

static bool boot(void) {
    us_mem_arena_t files;
    us_mem_arena_t diag;
    us_mem_arena_t cache;
    us_mem_arena_t gpu;
    void *pool = NULL;
    const uint32_t pool_bytes = POOL_BLOCKS * US_FORMATS_META_BLOCK;
    if (!arena(US_BUDGET_PACK_BYTES + US_BUDGET_LOADER_BYTES, &files) || !arena(US_BUDGET_DIAG_BYTES, &diag) ||
        !arena(US_BUDGET_CACHE_BYTES, &cache) || !arena(US_BUDGET_GPU_BYTES, &gpu) ||
        us_sys_mem_alloc(pool_bytes, &pool) != US_OK) {
        return false;
    }
    char crash[PATH_MAX_LEN + sizeof "crash.txt"];
    (void)snprintf(crash, sizeof crash, "%scrash.txt", s_dir);
    if (us_pack_init(&files, s_dir) != US_OK || us_loader_init(&files) != US_OK ||
        us_diag_init(&diag, crash) != US_OK || us_cache_init(&cache, pool, pool_bytes, 0) != US_OK ||
        us_gpu_init(&gpu) != US_OK || us_scene_init(&s_scene, NULL, 0) != US_OK) {
        return false;
    }
    const us_render_hooks_t hooks = {0};
    us_render_init(&hooks);
    return true;
}

int main(int argc, char *argv[]) {
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) + 1u : 0u;
    if (len == 0u || len + sizeof "rendersmoke.txt" > sizeof s_path) {
        us_sys_exit();
    }
    memcpy(s_dir, self, len);
    s_dir[len] = '\0';
    memcpy(s_path, self, len);
    memcpy(s_path + len, "rendersmoke.txt", sizeof "rendersmoke.txt");
    us_panic_set_hook(panic_hook);
    smoke_put("rendersmoke.format", "utsusemi-psptest/1");
    const bool booted = boot();
    smoke_verdict("render.init", booted);
    const bool found = booted && smoke_find();
    smoke_verdict("render.find", found);
    if (found) {
        cases_run();
    }
    smoke_put("rendersmoke.done", "1");
    write_out();
    us_sys_exit();
}
