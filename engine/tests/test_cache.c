// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module cache (C-TEST-1) over the real pack and loader on a synthetic package
// (us_test_pack.h), the loader's passes driven by the test: pictures read into blocks with their heads, the
// tiles in order, residency stalls counted, pins (the scene state's, a PRELOAD's until its need) and LRU
// eviction, the release that cancels a read, promotion of a stalled preload, the GE fence (INV-GPU-9), a full
// loader ring, the boot floor, and the faults a package or a caller can have.

#include <stdio.h>
#include <string.h>

#include "base/us_compiler.h"
#include "cache/cache.h"
#include "diag/diag.h"
#include "gen/us_formats.h"
#include "io/host/io_host.h"
#include "io/io.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_death.h"
#include "us_test_pack.h"

enum { POOL_BLOCKS = 8, ZEROS = 130 };

#define BG0     US_PACK_ID(US_ASSET_CLASS_BG, 0)     // 8888, 2 x 2 tiles
#define BG1     US_PACK_ID(US_ASSET_CLASS_BG, 1)     // T8, 2 x 1
#define OBJ0    US_PACK_ID(US_ASSET_CLASS_OBJ, 0)    // I8, 1 x 1, 3 frames
#define OBJ1    US_PACK_ID(US_ASSET_CLASS_OBJ, 1)    // 8888, 1 x 1
#define BADT    US_PACK_ID(US_ASSET_CLASS_OBJ, 2)    // its header counts 3 x 1 tiles, its size holds 2
#define BADF    US_PACK_ID(US_ASSET_CLASS_OBJ, 3)    // an 8888 whose index meta says T8
#define CG0     US_PACK_ID(US_ASSET_CLASS_CG, 0)     // 8888, 3 x 1
#define ZERO(i) US_PACK_ID(US_ASSET_CLASS_FX, i)     // pictures without tiles
#define TRACK   US_PACK_ID(US_ASSET_CLASS_FX, ZEROS) // shorter than a picture's header

static char s_dir[256];
static US_ALIGNED(64) uint8_t s_region[1u << 16u];
static US_ALIGNED(64) uint8_t s_cache_region[400u << 10u];
static US_ALIGNED(64) uint8_t s_diag_region[32u << 10u];
static US_ALIGNED(64) uint8_t s_pool[POOL_BLOCKS * US_TEST_BLOCK];
static uint8_t s_pics[7][US_TEST_SECTOR + 4u * US_TEST_BLOCK];
static uint8_t s_zero[US_TEST_PICTURE];
static uint8_t s_track[36];
static us_test_asset_t s_bg[2];
static us_test_asset_t s_obj[4];
static us_test_asset_t s_cg[1];
static us_test_asset_t s_fx[ZEROS + 1];
static us_test_asset_t s_se[1];
static us_test_package_t s_pkg;
static uint32_t s_list; // the display list of the frame being built

static us_test_asset_t picture(uint32_t slot, uint32_t format, uint32_t tx, uint32_t ty, uint32_t frames) {
    const uint32_t n = us_test_picture(s_pics[slot], sizeof s_pics[slot], format, tx, ty, frames, slot + 1u);
    return (us_test_asset_t){.bytes = s_pics[slot], .size = n, .meta = us_test_picture_meta(s_pics[slot], 0)};
}

static bool write_package(void) {
    s_bg[0] = picture(0, 0, 2, 2, 1);
    s_bg[1] = picture(1, 1, 2, 1, 1);
    s_obj[0] = picture(2, 3, 1, 1, 3);
    s_obj[1] = picture(3, 0, 1, 1, 1);
    s_obj[2] = picture(4, 0, 2, 1, 1);
    s_pics[4][17] = 3; // tiles_x
    s_obj[3] = picture(5, 0, 1, 1, 1);
    s_obj[3].meta |= 1u; // T8
    s_cg[0] = picture(6, 0, 3, 1, 1);
    (void)us_test_picture(s_zero, sizeof s_zero, 0, 0, 0, 0, 0);
    for (uint32_t i = 0; i < ZEROS; i++) {
        s_fx[i] = (us_test_asset_t){.bytes = s_zero, .size = sizeof s_zero, .meta = us_test_picture_meta(s_zero, 0)};
    }
    s_fx[ZEROS] = (us_test_asset_t){.bytes = s_track, .size = sizeof s_track, .meta = 0};
    s_se[0] = (us_test_asset_t){.bytes = s_track, .size = sizeof s_track, .meta = 0};
    s_pkg = (us_test_package_t){0};
    us_test_fill(s_pkg.id, 0x5A, sizeof s_pkg.id);
    s_pkg.assets[US_ASSET_CLASS_BG] = s_bg;
    s_pkg.count[US_ASSET_CLASS_BG] = 2;
    s_pkg.assets[US_ASSET_CLASS_OBJ] = s_obj;
    s_pkg.count[US_ASSET_CLASS_OBJ] = 4;
    s_pkg.assets[US_ASSET_CLASS_CG] = s_cg;
    s_pkg.count[US_ASSET_CLASS_CG] = 1;
    s_pkg.assets[US_ASSET_CLASS_FX] = s_fx;
    s_pkg.count[US_ASSET_CLASS_FX] = ZEROS + 1u;
    s_pkg.assets[US_ASSET_CLASS_SE] = s_se;
    s_pkg.count[US_ASSET_CLASS_SE] = 1;
    return us_test_package_write(s_dir, &s_pkg);
}

// Boots io, pack, the loader, diag and the cache on a pool of `blocks` blocks against `floor` blocks.
static us_err_t boot(uint32_t blocks, uint32_t floor) {
    static bool booted;
    if (booted) {
        us_io_close_all();
    }
    booted = true;
    us_sys_host_reset();
    us_io_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_region, sizeof s_region);
    char root[300];
    us_test_join(root, sizeof root, s_dir, "/");
    US_TEST_CHECK(us_pack_init(&a, root) == US_OK && us_loader_init(&a) == US_OK);
    us_mem_arena_t d;
    us_mem_arena_init(&d, s_diag_region, sizeof s_diag_region);
    US_TEST_CHECK(us_diag_init(&d, "/dev/null") == US_OK);
    us_mem_arena_t c;
    us_mem_arena_init(&c, s_cache_region, sizeof s_cache_region);
    us_test_fill(s_pool, 0xEE, sizeof s_pool);
    s_list = 1;
    return us_cache_init(&c, s_pool, blocks * US_TEST_BLOCK, floor);
}

// The next frame: its list is one more, and the GE has completed every list but the last two (gpu's
// pipeline: us_gpu_frame_end waits for the list before the one it hands over).
static us_err_t frame(void) {
    s_list++;
    return us_cache_frame_begin(s_list, s_list - 2u);
}

// The next frame with the GE caught up (every list done): only the pins keep a picture.
static us_err_t frame_caught_up(void) {
    s_list++;
    return us_cache_frame_begin(s_list, s_list);
}

static void pump(void) {
    for (uint32_t n = 0; us_loader_step() && n < 10000u; n++) {
    }
}

static uint32_t stalls(void) {
    return us_diag_counter(US_DIAG_STALLS);
}

// Whether every tile of `pic` (picture slot `slot`) holds its own bytes, asked for in `order`.
static bool tiles_hold(const us_cache_pic_t *pic, uint32_t slot, const uint32_t *order, uint32_t n) {
    bool ok = true;
    for (uint32_t j = 0; j < n; j++) {
        const uint32_t k = order[j];
        const us_dma_buf_t b = us_cache_tile(pic, k);
        const uint8_t *want = s_pics[slot] + US_TEST_SECTOR + us_test_blocks(k);
        ok = ok && b.bytes == US_TEST_BLOCK && memcmp(b.ptr, want, US_TEST_BLOCK) == 0;
    }
    return ok;
}

// Whether a need of `asset` finds it missing (and requests it).
static bool stalled(uint32_t asset) {
    const us_cache_pic_t *pic = NULL;
    return us_cache_need(asset, &pic) == US_OK && pic == NULL;
}

// The resident picture `asset` this frame needs, NULL when it is not resident.
static const us_cache_pic_t *resident(uint32_t asset) {
    const us_cache_pic_t *pic = NULL;
    return us_cache_need(asset, &pic) == US_OK ? pic : NULL;
}

// `n` frames, every one fine.
static bool frames(uint32_t n) {
    bool ok = true;
    for (uint32_t i = 0; i < n; i++) {
        ok = frame() == US_OK && ok;
    }
    return ok;
}

// A need of a picture not resident stalls the frame and requests it; once delivered it is there. Stalls count
// runs of frames.
static void test_need(void) {
    US_TEST_CHECK(boot(POOL_BLOCKS, POOL_BLOCKS) == US_OK);
    US_TEST_CHECK(frame() == US_OK && stalled(BG0) && stalls() == 1u);
    US_TEST_CHECK(stalled(BG1) && stalls() == 1u); // one stall a frame
    US_TEST_CHECK(us_cache_stats().loading == 2u && us_cache_stats().blocks_free == POOL_BLOCKS - 6u);
    US_TEST_CHECK(frame() == US_OK && stalled(BG0) && stalls() == 1u);
    pump();
    US_TEST_CHECK(frame() == US_OK && resident(BG0) != NULL && stalls() == 1u);
    US_TEST_CHECK(us_cache_stats().pictures == 2u && us_cache_stats().loading == 0u);
}

// (test_need's pictures) Every tile in its block, in order or not; the head checked and kept: the palette
// and the opaque-tile mask as read.
static void test_delivered(void) {
    static const uint32_t in_order[4] = {0, 1, 2, 3};
    static const uint32_t out_of_order[4] = {3, 1, 2, 0};
    const us_cache_pic_t *pic = resident(BG0);
    US_TEST_CHECK(pic != NULL && pic->asset == BG0 && pic->tiles == 4u && pic->head.tiles_x == 2u);
    US_TEST_CHECK(pic != NULL && pic->head.format == 0u && tiles_hold(pic, 0, in_order, 4));
    US_TEST_CHECK(pic != NULL && tiles_hold(pic, 0, out_of_order, 4));
    pic = resident(BG1);
    const uint8_t *head = pic != NULL ? pic->head_buf.ptr : NULL;
    US_TEST_CHECK(head != NULL && pic->head.format == 1u);
    US_TEST_CHECK(head != NULL &&
                  memcmp(head + pic->head.palette_offset, s_pics[1] + US_TEST_PICTURE, US_TEST_PALETTE) == 0);
    US_TEST_CHECK(head != NULL && head[pic->head.opaque_mask_offset] == 0x1u);
}

// (test_delivered's state) A new run of missing frames is another stall; a picture of three frames (I8).
static void test_stall_runs(void) {
    US_TEST_CHECK(frame() == US_OK && stalled(OBJ1) && stalls() == 2u);
    pump();
    US_TEST_CHECK(frame() == US_OK && resident(OBJ1) != NULL && stalls() == 2u);
    // three frames on nothing pins them: OBJ0 takes their blocks
    US_TEST_CHECK(frames(3) && stalled(OBJ0) && stalls() == 3u);
    pump();
    US_TEST_CHECK(frame() == US_OK);
    static const uint32_t order[3] = {0, 1, 2};
    const us_cache_pic_t *pic = resident(OBJ0);
    US_TEST_CHECK(pic != NULL && pic->tiles == 3u && pic->head.format == 3u && tiles_hold(pic, 2, order, 3));
}

// The least recently needed unpinned picture goes first; the scene state's pin holds through the next frame.
static void test_lru(void) {
    US_TEST_CHECK(boot(POOL_BLOCKS, 0) == US_OK);
    US_TEST_CHECK(frame() == US_OK && stalled(BG0) && stalled(CG0));
    pump();
    US_TEST_CHECK(frame() == US_OK && resident(BG0) != NULL);
    US_TEST_CHECK(frame_caught_up() == US_OK && resident(CG0) != NULL); // BG0 less recent
    US_TEST_CHECK(us_cache_stats().blocks_free == 1u);
    // BG0 was needed the frame before: still pinned (its list is done, so the pin alone holds it), and an
    // unpinned preload of two blocks finds no room
    US_TEST_CHECK(us_cache_preload(BG1, 0, false) == US_OK && us_cache_stats().loading == 0u);
    US_TEST_CHECK(frame() == US_OK); // BG0's need is two frames old now, CG0's one
    US_TEST_CHECK(us_cache_preload(BG1, 0, true) == US_OK && us_cache_stats().loading == 1u);
    US_TEST_CHECK(us_cache_stats().pictures == 1u); // BG0 went, CG0 stayed
    pump();
}

// (test_lru's state) A PRELOAD's pin holds until the picture's need, even at the head of the LRU order; a
// resident picture preloaded again reads nothing.
static void test_preload_pin(void) {
    US_TEST_CHECK(frame() == US_OK && resident(CG0) != NULL); // BG1 now the LRU head
    US_TEST_CHECK(frames(2));                                 // CG0's need two frames old
    // BG0 needs four blocks of three free: BG1, at the head, is pinned by its preload, so CG0 goes
    US_TEST_CHECK(us_cache_preload(BG0, 0, true) == US_OK && us_cache_stats().loading == 1u);
    US_TEST_CHECK(us_cache_stats().pictures == 1u);
    pump();
    US_TEST_CHECK(frame() == US_OK && resident(BG1) != NULL && resident(BG0) != NULL);
    const uint32_t reads = us_io_host_calls().reads;
    US_TEST_CHECK(us_cache_preload(BG0, 0, true) == US_OK && us_cache_stats().loading == 0u);
    pump();
    US_TEST_CHECK(us_io_host_calls().reads == reads);
    // three frames on, BG1 is pinned by nothing, BG0 by its second preload: a need of CG0 evicts BG1
    US_TEST_CHECK(frames(3) && stalled(CG0) && us_cache_stats().loading == 1u);
    US_TEST_CHECK(us_cache_stats().pictures == 1u && resident(BG0) != NULL);
}

// Among unpinned pictures the least recently needed goes first, as many as the load needs.
static void test_lru_order(void) {
    US_TEST_CHECK(boot(POOL_BLOCKS, 0) == US_OK);
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(frame() == US_OK && us_cache_need(OBJ1, &pic) == US_OK && us_cache_need(BG1, &pic) == US_OK);
    US_TEST_CHECK(us_cache_need(CG0, &pic) == US_OK);
    pump();
    US_TEST_CHECK(frame() == US_OK && us_cache_need(OBJ1, &pic) == US_OK && pic != NULL);
    US_TEST_CHECK(frame() == US_OK && us_cache_need(BG1, &pic) == US_OK && pic != NULL);
    US_TEST_CHECK(frame() == US_OK && us_cache_need(CG0, &pic) == US_OK && pic != NULL);
    US_TEST_CHECK(frame() == US_OK && frame() == US_OK && frame() == US_OK); // none pinned now
    // four blocks of two free: OBJ1 (one block) then BG1 (two) go, CG0 stays
    US_TEST_CHECK(us_cache_need(BG0, &pic) == US_OK && pic == NULL && us_cache_stats().pictures == 1u);
    US_TEST_CHECK(us_cache_need(CG0, &pic) == US_OK && pic != NULL); // the one resident: OBJ1 and BG1 went
}

// INV-GPU-9: a picture a display list sampled is not handed to the loader before the GE completed that list.
static void test_fence(void) {
    US_TEST_CHECK(boot(4, 0) == US_OK);
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(frame() == US_OK && us_cache_need(BG0, &pic) == US_OK);
    pump();
    US_TEST_CHECK(frame() == US_OK && us_cache_need(BG0, &pic) == US_OK && pic != NULL);
    const uint32_t sampled = s_list;
    // two frames on, but the GE is stuck before the list that sampled it
    for (uint32_t i = 0; i < 2u; i++) {
        s_list++;
        US_TEST_CHECK(us_cache_frame_begin(s_list, sampled - 1u) == US_OK);
    }
    US_TEST_CHECK(us_cache_preload(OBJ1, 0, false) == US_OK && us_cache_stats().loading == 0u);
    US_TEST_CHECK(us_cache_preload(OBJ1, 0, true) == US_E_MEM_POOL && us_cache_stats().pictures == 1u);
    s_list++;
    US_TEST_CHECK(us_cache_frame_begin(s_list, sampled) == US_OK);
    US_TEST_CHECK(us_cache_preload(OBJ1, 0, false) == US_OK && us_cache_stats().loading == 1u);
    US_TEST_CHECK(us_cache_stats().pictures == 0u && us_cache_stats().blocks_free == 3u);
}

// A release cancels the rest of a pinned preload's read and drops what was read; a read already whole stays,
// unpinned; a stalled preload is promoted ahead of an earlier deadline.
static void test_release_promote(void) {
    US_TEST_CHECK(boot(POOL_BLOCKS, 0) == US_OK);
    US_TEST_CHECK(frame() == US_OK && us_cache_preload(CG0, 100, true) == US_OK);
    US_TEST_CHECK(us_loader_step()); // its head
    us_cache_release(CG0);
    pump();
    US_TEST_CHECK(frame() == US_OK && us_cache_stats().pictures == 0u && us_cache_stats().loading == 0u);
    US_TEST_CHECK(us_cache_stats().blocks_free == POOL_BLOCKS);
    US_TEST_CHECK(us_cache_preload(OBJ1, 100, true) == US_OK);
    pump();
    us_cache_release(OBJ1);
    US_TEST_CHECK(frame() == US_OK && us_cache_stats().pictures == 1u);
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(us_cache_need(OBJ1, &pic) == US_OK && pic != NULL);
    // a release of what the cache does not hold, and of what the scene shows, changes nothing
    us_cache_release(BG1);
    us_cache_release(OBJ1);
    US_TEST_CHECK(frame() == US_OK && us_cache_stats().pictures == 1u);
    // promote: BG1 (deadline 50) would be read before BG0 (deadline 500) until BG0 is needed now
    US_TEST_CHECK(us_cache_preload(BG1, 50, true) == US_OK && us_cache_preload(BG0, 500, true) == US_OK);
    US_TEST_CHECK(us_cache_need(BG0, &pic) == US_OK && pic == NULL);
    for (uint32_t i = 0; i < 5u; i++) {
        US_TEST_CHECK(us_loader_step()); // BG0's head and four tiles
    }
    US_TEST_CHECK(frame() == US_OK && us_cache_need(BG0, &pic) == US_OK && pic != NULL);
    US_TEST_CHECK(us_cache_stats().loading == 1u);
}

// A load the loader's ring has no room for waits and is posted at a later frame.
static void test_ring_full(void) {
    US_TEST_CHECK(boot(POOL_BLOCKS, 0) == US_OK);
    static uint8_t ring_mem[US_BUDGET_LOADER_MAIN_RING][8];
    static US_ALIGNED(64) uint8_t dst[64];
    us_mem_ring_t ring;
    us_mem_ring_init(&ring, ring_mem, 8, US_BUDGET_LOADER_MAIN_RING);
    us_pack_asset_t a;
    US_TEST_CHECK(us_pack_locate(ZERO(0), &a) == US_OK);
    const us_loader_req_t r = {.asset = a,
                               .bytes = a.size,
                               .dst = {.ptr = dst, .bytes = sizeof dst},
                               .head = a.size,
                               .cls = US_LOADER_PRELOAD,
                               .reply = {.ring = &ring, .landed = NULL}};
    for (uint32_t i = 0; i < US_BUDGET_LOADER_MAIN_RING; i++) {
        US_TEST_CHECK(us_loader_submit(&r));
    }
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(frame() == US_OK && us_cache_need(OBJ1, &pic) == US_OK && pic == NULL);
    US_TEST_CHECK(us_cache_stats().loading == 1u);
    US_TEST_CHECK(us_loader_step()); // the ring drained into the queue
    US_TEST_CHECK(frame() == US_OK); // posted now
    pump();
    US_TEST_CHECK(frame() == US_OK && us_cache_need(OBJ1, &pic) == US_OK && pic != NULL);
}

// The boot floor; assets that are no pictures of the package.
static void test_kinds(void) {
    US_TEST_CHECK(boot(POOL_BLOCKS, POOL_BLOCKS + 1u) == US_E_MEM_BUDGET);
    US_TEST_CHECK(boot(POOL_BLOCKS, 0) == US_OK);
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(frame() == US_OK);
    US_TEST_CHECK(us_cache_need(US_PACK_ID(US_ASSET_CLASS_SE, 0), &pic) == US_E_PACK_ASSET && pic == NULL);
    US_TEST_CHECK(us_cache_need(0, &pic) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_cache_need(US_PACK_ID(US_ASSET_CLASS_BG, 2), &pic) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_cache_preload(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 0), 0, true) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_cache_need(TRACK, &pic) == US_E_PACK_ASSET);
}

// (test_kinds' state) A delivered head that does not match its asset: the package is damaged. A picture
// without tiles is fine.
static void test_damaged(void) {
    US_TEST_CHECK(stalled(BADT));
    pump();
    US_TEST_CHECK(frame() == US_E_PACK_ASSET && us_cache_stats().blocks_free == POOL_BLOCKS);
    US_TEST_CHECK(stalled(BADF));
    pump();
    US_TEST_CHECK(frame() == US_E_PACK_ASSET && us_cache_stats().pictures == 0u);
    US_TEST_CHECK(stalled(ZERO(0)));
    pump();
    US_TEST_CHECK(frame() == US_OK);
    const us_cache_pic_t *pic = resident(ZERO(0));
    US_TEST_CHECK(pic != NULL && pic->tiles == 0u);
}

// (test_damaged's state) Pins beyond the pool or the table (INV-MEM-3 broken): fatal.
static void test_beyond(void) {
    US_TEST_CHECK(stalled(BG0) && stalled(CG0));
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(us_cache_need(BG1, &pic) == US_E_MEM_POOL);
    pump();
    US_TEST_CHECK(frames(3));
    us_err_t err = US_OK;
    uint32_t i = 0;
    while (i < ZEROS && err == US_OK) {
        err = us_cache_need(ZERO(i), &pic);
        i++;
    }
    US_TEST_CHECK(err == US_E_MEM_POOL && i == US_BUDGET_CACHE_PICTURES_MAX + 1u);
}

static void tile_past_end(void) {
    const us_cache_pic_t *pic = NULL;
    (void)frame();
    (void)us_cache_need(OBJ1, &pic);
    if (pic != NULL) {
        (void)us_cache_tile(pic, 1); // OBJ1 has one tile
    }
}

static void test_misuse(void) {
    US_TEST_CHECK(boot(POOL_BLOCKS, 0) == US_OK);
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(frame() == US_OK && us_cache_need(OBJ1, &pic) == US_OK);
    pump();
    const us_test_death_t d = us_test_death(tile_past_end, true, false);
    US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && !d.returned);
}

// A session's load phase (play's: resources.md section 6, ruling W4-R16 S4): with the count off a run of missing
// frames counts no stall; the frame after a missing one reports it, the one after a frame drawn whole does not; with
// the count on again a new run counts.
static void test_count_switch(void) {
    US_TEST_CHECK(boot(POOL_BLOCKS, POOL_BLOCKS) == US_OK);
    const uint32_t s0 = stalls();
    us_cache_count_stalls(false);
    US_TEST_CHECK(frame() == US_OK && !us_cache_missed_last() && stalled(BG0) && stalls() == s0);
    US_TEST_CHECK(frame() == US_OK && us_cache_missed_last() && stalled(BG0) && stalls() == s0);
    pump();
    US_TEST_CHECK(frame() == US_OK && resident(BG0) != NULL && us_cache_missed_last());
    US_TEST_CHECK(frame() == US_OK && resident(BG0) != NULL && !us_cache_missed_last());
    us_cache_count_stalls(true);
    US_TEST_CHECK(frame() == US_OK && stalled(BG1) && stalls() == s0 + 1u);
}

// A stop outside a death test names its place before the trap.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_cache: stopped at %s:%u (%s)\n", p->file, (unsigned)p->line, us_err_name(p->err));
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    if (!us_test_tmpdir(s_dir, sizeof s_dir, "cache") || !write_package()) {
        (void)printf("test_cache: no synthetic package\n");
        return 1;
    }
    test_need();
    test_delivered();
    test_stall_runs();
    test_lru();
    test_preload_pin();
    test_lru_order();
    test_fence();
    test_release_promote();
    test_ring_full();
    test_kinds();
    test_damaged();
    test_beyond();
    test_misuse();
    test_count_switch();
    return us_test_result("test_cache");
}
