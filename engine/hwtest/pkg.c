// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: spec/formats.toml (the script directory's sections and the unit block's, each 64-byte aligned
// in their stated order; a picture's head sector and its tiles of swizzled 16-byte by 8-row blocks with a 1-texel
// gutter; asset ids dense per class).
// The converted package on the card (hw.h, "the package"): the converter's pack files in package/ beside the EBOOT,
// opened at boot through pack (which starts io), with the loader, a picture pool for the cache, render and a scene
// the items build through scene's ops. Before the loader thread starts, boot reads the script directory itself;
// afterwards every read of the package goes through the loader (one owner of each file's position), the main thread
// waiting for its landing word. Without a package only io starts, and the items that need one record why they skip.

#include <stdio.h>
#include <string.h>

#include "base/us_assert.h"
#include "cache/cache.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "hw_int.h"
#include "io/io.h"
#include "loader/loader.h"
#include "pack/pack.h"
#include "render/render.h"
#include "sys/sys.h"

#define ALIGN      US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES
#define SECTOR     US_FORMATS_META_SECTOR
#define CHUNK      US_IO_CHUNK_BYTES
#define FRAME_US   16683u     // one vblank of scene time (59.94 Hz)
#define TRIES      64u        // frames a picture may take to become resident
#define POOL_KEEP  (1u << 20) // the partition left free after the pool: libc and the firmware's own allocations
#define POOL_FLOOR 48u        // blocks the items need at least (item 3's heaviest frame)
#define CAMERA_Y   44         // the canvas's 360 rows centred on the screen's 272
#define PATH_BYTES 192u
#define SLOW_US    5000000u // a read through the loader waiting this long is recorded (c3.pkg.slow_read)

static struct {
    bool up;
    char why[96];
    us_script_header_t header;
    us_dma_buf_t dir; // the script directory (the script class's asset 0), resident
    uint32_t dir_bytes;
    bool loader;
    uint32_t pkg_landed; // owner: loader (the landing word of the main thread's reads)
    uint32_t posted;
    uint32_t pool_blocks;
    us_scene_t scene;
    uint64_t now;
    uint32_t back; // the frame buffer of the last frame drawn whole
    bool stalled;
    bool (*reader)(void *ctx);
    void *reader_ctx;
    us_dma_buf_t unit; // the unit block read last
    uint32_t unit_cap;
    uint32_t unit_index;
    uint32_t unit_bytes;
} s = {.unit_index = UINT32_MAX};

static uint64_t align_up(uint64_t v) {
    return (v + (ALIGN - 1u)) & ~(uint64_t)(ALIGN - 1u);
}

// ---- boot --------------------------------------------------------------------------------------------

static void arena_of(uint32_t bytes, us_mem_arena_t *a) {
    void *mem = NULL;
    US_ASSERT(us_sys_mem_alloc(bytes, &mem) == US_OK);
    us_mem_arena_init(a, mem, bytes);
}

// A read through the loader waiting past SLOW_US since `t0` (a picture's head takes a few milliseconds on the card):
// recorded once with the loader's phase, the file closed after it (a stall then leaves its line on the card). True
// when it recorded.
static bool slow(const us_pack_asset_t *a, uint32_t offset, uint32_t bytes, uint64_t t0, const char *what) {
    if (hw_now_us() - t0 < SLOW_US) {
        return false;
    }
    char v[128];
    (void)snprintf(v, sizeof v, "asset 0x%08lx at %lu, %lu B: %s after %lu s (loader phase %lu)", (unsigned long)a->id,
                   (unsigned long)offset, (unsigned long)bytes, what, (unsigned long)(SLOW_US / 1000000u),
                   (unsigned long)us_loader_state().phase);
    hw_put("c3.pkg.slow_read", v);
    hw_stage("package read waits");
    return true;
}

// Reads `bytes` at `offset` of asset `a` into `dst` from its start, chunk by chunk: directly at boot, through the
// loader once its thread runs.
static us_err_t read_asset(const us_pack_asset_t *a, uint32_t offset, const us_dma_buf_t *dst, uint32_t bytes) {
    US_ASSERT(offset + bytes <= a->size && ((bytes + US_DMA_ALIGN - 1u) & ~(US_DMA_ALIGN - 1u)) <= dst->bytes);
    hw_page_work();
    if (!s.loader) {
        for (uint32_t done = 0; done < bytes; done += CHUNK) {
            const uint32_t n = bytes - done < CHUNK ? bytes - done : CHUNK;
            const us_err_t err = us_pack_read(a, offset + done, dst, done, n);
            if (err != US_OK) {
                return err;
            }
        }
        return US_OK;
    }
    const us_loader_req_t req = {.asset = *a,
                                 .offset = offset,
                                 .bytes = bytes,
                                 .dst = *dst,
                                 .head = bytes,
                                 .deadline_us = 0,
                                 .cls = US_LOADER_NOW,
                                 .tag = 0x0C30000u + (s.posted & 0xFFFFu),
                                 .reply = {.ring = NULL, .landed = &s.pkg_landed}};
    const uint64_t t0 = hw_now_us();
    bool noted = false;
    while (!us_loader_submit(&req)) {
        noted = noted || slow(a, offset, bytes, t0, "the loader's ring stays full");
        hw_tick();
        us_sys_sleep_us(1000u);
    }
    s.posted++;
    while (US_LOAD_ACQ(&s.pkg_landed) != s.posted) {
        const us_loader_state_t st = us_loader_state();
        if (st.phase == US_LOADER_STOPPED) {
            return st.err;
        }
        noted = noted || slow(a, offset, bytes, t0, "it has not landed");
        hw_tick();
        us_sys_sleep_us(500u);
    }
    return US_OK;
}

static void unavailable(const char *what, us_err_t err) {
    (void)snprintf(s.why, sizeof s.why, "no converted package in %s/ (%s: %s)", HW_PKG_DIR, what, us_err_name(err));
}

void hw_pkg_boot(void) {
    char root[PATH_BYTES];
    (void)snprintf(root, sizeof root, "%s/%s/", hw_data_dir(), HW_PKG_DIR);
    us_mem_arena_t files;
    arena_of(US_BUDGET_PACK_BYTES + US_BUDGET_LOADER_BYTES, &files);
    hw_stage("package open");
    us_err_t err = us_pack_init(&files, root); // starts io first, package or not (C-THR-3)
    if (err != US_OK) {
        unavailable("pack", err);
        hw_put("c3.pkg", s.why);
        hw_flush();
        return;
    }
    hw_put("c3.pkg.root", root);
    // the script directory (its units' key and pair tables) if the package has one: a test package may hold none
    us_pack_asset_t dir;
    if (us_pack_script_header(&s.header) == US_OK &&
        us_pack_locate(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 0u), &dir) == US_OK) {
        s.dir = hw_take(dir.size);
        s.dir_bytes = dir.size;
        err = read_asset(&dir, 0, &s.dir, dir.size);
    } else {
        memset(&s.header, 0, sizeof s.header);
        hw_put("c3.pkg.directory", "none: no units");
    }
    err = err == US_OK ? us_loader_init(&files) : err;
    if (err != US_OK) {
        unavailable("directory", err);
        hw_put("c3.pkg", s.why);
        hw_flush();
        return;
    }
    us_mem_arena_t table;
    arena_of(US_BUDGET_CACHE_BYTES, &table);
    const uint32_t free_bytes = us_sys_mem_max_free();
    const uint32_t blocks = free_bytes > POOL_KEEP ? (free_bytes - POOL_KEEP) / US_FORMATS_META_BLOCK : 0u;
    US_ASSERT(blocks >= POOL_FLOOR);
    void *pool = NULL;
    US_ASSERT(us_sys_mem_alloc(blocks * US_FORMATS_META_BLOCK, &pool) == US_OK);
    US_ASSERT(us_cache_init(&table, pool, blocks * US_FORMATS_META_BLOCK, POOL_FLOOR) == US_OK);
    s.pool_blocks = blocks;
    const us_render_hooks_t hooks = {0};
    us_render_init(&hooks);
    hw_scene_reset();
    const us_sys_thread_desc_t d = {US_BUDGET_THREAD_US_LOADER_NAME, US_BUDGET_THREAD_US_LOADER_PRIORITY,
                                    US_BUDGET_THREAD_US_LOADER_STACK_BYTES};
    us_sys_thread_t th;
    US_ASSERT(us_sys_thread_start(&d, us_loader_thread, NULL, &th) == US_OK);
    s.loader = true;
    s.up = true;
    hw_put("c3.pkg", "package/ opened");
    hw_put_u("c3.pkg.units", s.header.units);
    hw_put_u("c3.pkg.pool_blocks", blocks);
    hw_put_u("c3.pkg.pool_floor_blocks", s.header.pool_floor_blocks);
    for (uint32_t c = US_ASSET_CLASS_BG; c <= US_ASSET_CLASS_MOVIE; c++) {
        char k[32];
        (void)snprintf(k, sizeof k, "c3.pkg.class%lu", (unsigned long)c);
        hw_put_u(k, us_pack_count(c));
    }
    hw_flush();
}

bool hw_pkg_up(void) {
    return s.up;
}

bool hw_pkg_need(const char *key) {
    if (!s.up) {
        hw_skip(key, s.why);
    }
    return s.up;
}

bool hw_pkg_read(uint32_t id, uint32_t offset, const us_dma_buf_t *dst, uint32_t bytes) {
    us_pack_asset_t a;
    return s.up && us_pack_locate(id, &a) == US_OK && offset + bytes <= a.size &&
           read_asset(&a, offset, dst, bytes) == US_OK;
}

uint32_t hw_pkg_size(uint32_t id) {
    us_pack_asset_t a;
    return s.up && us_pack_locate(id, &a) == US_OK ? a.size : 0u;
}

uint32_t hw_pkg_meta(uint32_t id) {
    us_pack_asset_t a;
    return s.up && us_pack_locate(id, &a) == US_OK ? a.meta : 0u;
}

// ---- the script directory and the unit blocks ------------------------------------------------------------

// The directory's sections (formats.toml [script.*]): header, files, units, each section aligned.
static uint64_t files_at(void) {
    return align_up(sizeof(us_script_header_t));
}

static uint64_t units_at(void) {
    return align_up(files_at() + (uint64_t)s.header.files * sizeof(us_script_file_t));
}

uint32_t hw_pkg_units(void) {
    return s.up ? s.header.units : 0u;
}

uint32_t hw_pkg_file_unit(uint64_t name_hash) {
    for (uint32_t i = 0; s.up && i < s.header.files; i++) {
        const uint64_t at = files_at() + (uint64_t)i * sizeof(us_script_file_t);
        if (at + sizeof(us_script_file_t) > s.dir_bytes) {
            break;
        }
        us_script_file_t f;
        us_script_file_read((const uint8_t *)s.dir.ptr + at, &f);
        if (f.name_hash == name_hash) {
            return f.unit;
        }
    }
    return UINT32_MAX;
}

bool hw_pkg_unit(uint32_t i, const uint8_t **block, uint32_t *bytes) {
    if (!s.up || i >= s.header.units) {
        return false;
    }
    if (i != s.unit_index) {
        const uint64_t at = units_at() + (uint64_t)i * sizeof(us_script_unit_t);
        US_ASSERT(at + sizeof(us_script_unit_t) <= s.dir_bytes);
        us_script_unit_t u;
        us_script_unit_read((const uint8_t *)s.dir.ptr + at, &u);
        if (u.block_bytes > s.unit_cap) {
            // the buffer grows to the largest block met (the work arena's: kept for the run)
            s.unit = hw_take(u.block_bytes);
            s.unit_cap = u.block_bytes;
        }
        s.unit_index = UINT32_MAX;
        if (!hw_pkg_read(u.block, 0, &s.unit, u.block_bytes)) {
            return false;
        }
        s.unit_index = i;
        s.unit_bytes = u.block_bytes;
    }
    *block = s.unit.ptr;
    *bytes = s.unit_bytes;
    return true;
}

// The sections of a unit block hw_pkg reads.
enum { SEC_KEYS, SEC_PAIRS, SEC_VARIANTS };

// The asset key, pair or variant section (`which`) of unit block `b` (formats.toml [unit.block] order: header, code,
// sites, seen, pages, glyphs, runs, asset keys, pairs, variants, each aligned): its first record and count (0 when
// the block is short).
static const uint8_t *section_of(const uint8_t *b, uint32_t bytes, uint32_t which, uint32_t *count) {
    *count = 0;
    if (bytes < sizeof(us_unit_block_t)) {
        return b;
    }
    us_unit_block_t h;
    us_unit_block_read(b, &h);
    uint64_t at = align_up(sizeof(us_unit_block_t));
    at = align_up(at + (uint64_t)h.code_words * 4u);
    at = align_up(at + (uint64_t)h.site_count * sizeof(us_unit_site_t));
    at = align_up(at + (uint64_t)h.seen * sizeof(us_unit_seen_t));
    at = align_up(at + (uint64_t)h.pages * sizeof(us_text_page_t));
    at = align_up(at + (uint64_t)h.glyphs * sizeof(us_text_glyph_t));
    at = align_up(at + (uint64_t)h.runs * sizeof(us_text_run_t));
    uint32_t n = h.asset_keys;
    uint64_t size = sizeof(us_unit_asset_key_t);
    if (which != SEC_KEYS) {
        at = align_up(at + (uint64_t)h.asset_keys * sizeof(us_unit_asset_key_t));
        n = h.pairs;
        size = sizeof(us_unit_pair_t);
    }
    if (which == SEC_VARIANTS) {
        at = align_up(at + (uint64_t)h.pairs * sizeof(us_unit_pair_t));
        n = h.variants;
        size = sizeof(us_unit_variant_t);
    }
    if (at + (uint64_t)n * size > bytes) {
        return b;
    }
    *count = n;
    return b + at;
}

const uint8_t *hw_pkg_unit_pairs(const uint8_t *block, uint32_t bytes, uint32_t *count) {
    return section_of(block, bytes, SEC_PAIRS, count);
}

const uint8_t *hw_pkg_unit_variants(const uint8_t *block, uint32_t bytes, uint32_t *count) {
    return section_of(block, bytes, SEC_VARIANTS, count);
}

uint32_t hw_pkg_unit_key(const uint8_t *block, uint32_t bytes, uint64_t key) {
    uint32_t n = 0;
    const uint8_t *k = section_of(block, bytes, SEC_KEYS, &n);
    uint32_t lo = 0;
    uint32_t hi = n; // sorted by key
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2u;
        us_unit_asset_key_t e;
        us_unit_asset_key_read(k + (size_t)mid * sizeof(us_unit_asset_key_t), &e);
        if (e.key == key) {
            return e.asset;
        }
        if (e.key < key) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return 0u;
}

// ---- the scene -------------------------------------------------------------------------------------------

us_scene_t *hw_scene(void) {
    return &s.scene;
}

uint64_t hw_scene_now(void) {
    return s.now;
}

void hw_scene_reset(void) {
    US_ASSERT(us_scene_init(&s.scene, NULL, 0) == US_OK);
    s.now = s.now == 0u ? 1000000u : s.now;
    us_op_t cam = {.code = US_OP_CAMERA};
    cam.u.camera = (us_op_camera_t){.y = CAMERA_Y * 16, .scale = 65536u};
    US_ASSERT(hw_scene_op(&cam));
}

int32_t hw_scene_camera_y(void) {
    return CAMERA_Y;
}

bool hw_scene_op(const us_op_t *op) {
    return us_scene_apply(&s.scene, op, s.now, false, NULL) == US_OK;
}

uint32_t hw_scene_bg_rect(const us_asset_picture_t *h, hw_rect_t *r) {
    // its frame at canvas scale (asset.picture src_w: the size its ops place it by), centred on the canvas, whose
    // centre the camera shows at the screen's centre column and CAMERA_Y rows above the canvas's centre row
    const int32_t w = (int32_t)(h->src_w * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN);
    const int32_t hh = (int32_t)(h->src_h * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN);
    const int32_t cx = (int32_t)US_CANVAS_WIDTH / 2;
    const int32_t cy = (int32_t)US_CANVAS_HEIGHT / 2 - CAMERA_Y;
    const int32_t x0 = cx - w / 2;
    const int32_t y0 = cy - hh / 2;
    r->x0 = x0 < 0 ? 0u : (uint32_t)x0;
    r->y0 = y0 < 0 ? 0u : (uint32_t)y0;
    r->x1 = x0 + w <= 0 ? 0u : ((uint32_t)(x0 + w) < US_VRAM_SCREEN_W ? (uint32_t)(x0 + w) : US_VRAM_SCREEN_W);
    r->y1 = y0 + hh <= 0 ? 0u : ((uint32_t)(y0 + hh) < US_VRAM_SCREEN_H ? (uint32_t)(y0 + hh) : US_VRAM_SCREEN_H);
    r->x1 = r->x1 < r->x0 ? r->x0 : r->x1;
    r->y1 = r->y1 < r->y0 ? r->y0 : r->y1;
    return (r->x1 - r->x0) * (r->y1 - r->y0);
}

bool hw_scene_bg_op(const us_op_t *op, uint32_t id) {
    us_asset_picture_t h;
    if (!hw_pic_head(id, &h)) {
        return false;
    }
    // the size its ops place it by: its source frame at canvas scale, in sixteenths (play's facts of a background);
    // seed 1 (the smoke's) takes its stored size instead, which misplaces a picture not stored at canvas scale
    us_scene_facts_t f = {
        .w_px = (int32_t)((uint32_t)h.src_w * US_CANVAS_SUBPIXELS * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN),
        .h_px = (int32_t)((uint32_t)h.src_h * US_CANVAS_SUBPIXELS * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN)};
    if (hw_seed("c3.scene.facts_stored", 0u) != 0u) {
        f.w_px = (int32_t)h.full_w * (int32_t)US_CANVAS_SUBPIXELS;
        f.h_px = (int32_t)h.full_h * (int32_t)US_CANVAS_SUBPIXELS;
    }
    return us_scene_apply(&s.scene, op, s.now, false, &f) == US_OK;
}

bool hw_scene_background(uint32_t id) {
    us_op_t op = {.code = US_OP_BG_FADE}; // not staged: shown from the next frame, at once with no time
    op.u.bg_fade = (us_op_bg_fade_t){.asset = id};
    return hw_scene_bg_op(&op, id);
}

void hw_scene_reader(bool (*reader)(void *ctx), void *ctx) {
    s.reader = reader;
    s.reader_ctx = ctx;
}

void hw_scene_tick(void) {
    US_ASSERT(us_scene_advance(&s.scene, s.now) == US_OK);
    s.now += FRAME_US;
}

uint32_t hw_scene_frame(bool drain) {
    US_ASSERT(us_render_frame_begin() == US_OK);
    US_ASSERT(us_scene_advance(&s.scene, s.now) == US_OK);
    const uint32_t back = us_gpu_back_buffer().offset;
    if (s.reader != NULL) {
        (void)s.reader(s.reader_ctx);
    }
    US_ASSERT(us_render_draw(&s.scene, NULL, s.now) == US_OK);
    s.stalled = us_render_stalled();
    us_render_frame_end();
    uint32_t ge = 0;
    if (drain) {
        const uint64_t t0 = us_sys_time_us();
        us_gpu_drain();
        ge = (uint32_t)(us_sys_time_us() - t0);
    }
    if (!s.stalled) {
        s.back = back;
        s.now += FRAME_US;
    }
    hw_tick();
    return ge;
}

bool hw_scene_stalled(void) {
    return s.stalled;
}

bool hw_scene_drawn(void) {
    for (uint32_t i = 0; i < TRIES; i++) {
        (void)hw_scene_frame(true);
        if (!s.stalled) {
            return true;
        }
        us_sys_sleep_us(2000u);
    }
    return false;
}

const uint32_t *hw_scene_px(void) {
    return us_gpu_vram_view(s.back);
}

// ---- pictures --------------------------------------------------------------------------------------------

uint32_t hw_pic_levels(uint32_t id) {
    const uint32_t smaller = (hw_pkg_meta(id) >> US_FORMATS_PACK_INDEX_ENTRY_PICTURE_SMALLER_SHIFT) &
                             US_FORMATS_PACK_INDEX_ENTRY_PICTURE_SMALLER_MAX;
    return 1u + smaller;
}

uint32_t hw_pic_step(uint32_t id) {
    // seed 0 (the smoke's): every id, a chain's smaller levels taken as pictures of their own (the first PSP runs)
    return hw_seed("c3.pkg.chain_walk", 1u) != 0u ? hw_pic_levels(id) : 1u;
}

bool hw_pic_head(uint32_t id, us_asset_picture_t *out) {
    const uint32_t mark = hw_mark();
    const us_dma_buf_t b = hw_take(SECTOR);
    const bool ok = hw_pkg_size(id) >= sizeof(us_asset_picture_t) && hw_pkg_read(id, 0, &b, sizeof(us_asset_picture_t));
    if (ok) {
        us_asset_picture_read(b.ptr, out);
    }
    hw_release(mark);
    return ok;
}

// Texel (u, v) of a swizzled 8888 block of 128 texels square, and of a swizzled 8-bit block of 256.
static uint32_t swz32(const uint8_t *block, uint32_t u, uint32_t v) {
    const uint32_t at = ((v / 8u) * 32u + u / 4u) * 128u + (v % 8u) * 16u + (u % 4u) * 4u;
    uint32_t t = 0;
    memcpy(&t, block + at, sizeof t);
    return t;
}

static uint8_t swz8(const uint8_t *block, uint32_t u, uint32_t v) {
    return block[((v / 8u) * 16u + u / 16u) * 128u + (v % 8u) * 16u + u % 16u];
}

typedef struct read_t {
    uint32_t id;
    hw_pic_t *out;
    bool done;
} read_t;

// The frame's read: the picture resident now (us_cache_need inside the frame), its stored texels copied out.
static bool read_now(void *ctx) {
    read_t *r = ctx;
    const us_cache_pic_t *pic = NULL;
    if (r->done || us_cache_need(r->id, &pic) != US_OK || pic == NULL) {
        return false;
    }
    const us_asset_picture_t *h = &pic->head;
    hw_pic_t *o = r->out;
    o->id = r->id;
    o->head = *h;
    const uint32_t w = h->w;
    const uint32_t n = w * h->h;
    if (h->format == 3u) { // I8: the grey bytes
        const uint32_t side = US_FORMATS_META_TILE_T8_PAYLOAD_PX;
        o->grey = hw_take(n).ptr;
        for (uint32_t y = 0; y < h->h; y++) {
            for (uint32_t x = 0; x < w; x++) {
                const us_dma_buf_t t = us_cache_tile(pic, (y / side) * h->tiles_x + x / side);
                o->grey[y * w + x] = swz8(t.ptr, 1u + x % side, 1u + y % side);
            }
        }
    } else { // 8888 premultiplied, or T8 through its palette (frame 0)
        const bool t8 = h->format == 1u;
        const uint32_t side = t8 ? US_FORMATS_META_TILE_T8_PAYLOAD_PX : US_FORMATS_META_TILE_8888_PAYLOAD_PX;
        const uint8_t *pal = (const uint8_t *)pic->head_buf.ptr + h->palette_offset;
        o->px = hw_take(n * 4u).ptr;
        for (uint32_t y = 0; y < h->h; y++) {
            for (uint32_t x = 0; x < w; x++) {
                const us_dma_buf_t t = us_cache_tile(pic, (y / side) * h->tiles_x + x / side);
                uint32_t c = 0;
                if (t8) {
                    memcpy(&c, pal + 4u * swz8(t.ptr, 1u + x % side, 1u + y % side), sizeof c);
                } else {
                    c = swz32(t.ptr, 1u + x % side, 1u + y % side);
                }
                o->px[y * w + x] = c;
            }
        }
    }
    r->done = true;
    return true;
}

bool hw_pic_read(uint32_t id, hw_pic_t *out) {
    if (!s.up) {
        return false;
    }
    memset(out, 0, sizeof *out);
    read_t r = {.id = id, .out = out, .done = false};
    hw_scene_reader(read_now, &r);
    for (uint32_t i = 0; i < TRIES && !r.done; i++) {
        (void)hw_scene_frame(true);
        us_sys_sleep_us(2000u);
    }
    hw_scene_reader(NULL, NULL);
    return r.done;
}

uint32_t hw_pkg_canvas_mask(uint32_t scan_max) {
    const uint32_t classes[5] = {US_ASSET_CLASS_FX, US_ASSET_CLASS_OBJ, US_ASSET_CLASS_CG, US_ASSET_CLASS_BG,
                                 US_ASSET_CLASS_UI};
    uint32_t read = 0;
    for (uint32_t c = 0; c < 5u && s.up; c++) {
        for (uint32_t i = 0; i < us_pack_count(classes[c]) && read < scan_max;
             i += hw_pic_step(US_PACK_ID(classes[c], i)), read++) {
            const uint32_t id = US_PACK_ID(classes[c], i);
            us_asset_picture_t h;
            if (hw_pic_head(id, &h) && h.format == 3u && h.w == US_CANVAS_WIDTH && h.h == US_CANVAS_HEIGHT &&
                h.stored_scale == 65536u && h.frames == 1u && h.crop_x == 0 && h.crop_y == 0) {
                return id;
            }
        }
    }
    return 0u;
}

// ---- streams ---------------------------------------------------------------------------------------------

bool hw_pkg_stream(uint32_t id, us_asset_stream_t *out) {
    if (hw_pkg_meta(id) != 0u || hw_pkg_size(id) < sizeof(us_asset_stream_t)) {
        return false; // a clip's meta is its granules (formats.toml pack.index_entry)
    }
    const uint32_t mark = hw_mark();
    const us_dma_buf_t b = hw_take(SECTOR);
    const bool ok = hw_pkg_read(id, 0, &b, sizeof(us_asset_stream_t));
    if (ok) {
        us_asset_stream_read(b.ptr, out);
    }
    hw_release(mark);
    return ok && out->frames > 0u && out->channels >= 1u && out->channels <= 2u;
}
