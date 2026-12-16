// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// cache.h: the picture table (an entry and a head slot per picture), the block pool and each picture's chain
// of blocks, pins, the LRU order of the unpinned, the GE fence, loads through the loader and their
// completions, residency stalls. Main thread only.

#include "cache/cache.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "loader/loader.h"
#include "pack/pack.h"

#define PICTURES   US_BUDGET_CACHE_PICTURES_MAX
#define BLOCKS_MAX US_BUDGET_CACHE_BLOCKS_MAX
#define BLOCK      US_FORMATS_META_BLOCK
#define SECTOR     US_FORMATS_META_SECTOR
#define NONE       0xFFFFu
// formats.toml asset.picture format: 0 8888, 1 T8 with a palette, 2 T4 (the font's atlases, never here), 3 I8
#define FORMAT_T8      1u
#define FORMAT_T4      2u
#define FORMAT_I8      3u
#define META_FORMAT    0xFu // pack.index_entry meta of a picture: format | smaller << 4 | stored_scale << 9
#define META_SMALLER   US_FORMATS_PACK_INDEX_ENTRY_PICTURE_SMALLER_SHIFT
#define META_SCALE     US_FORMATS_PACK_INDEX_ENTRY_PICTURE_SCALE_SHIFT
#define PALETTE_BYTES  (US_FORMATS_ASSET_PICTURE_T8_PALETTE_COLOURS * 4u)
#define PICTURE_HEADER ((uint32_t)sizeof(us_asset_picture_t))

// An entry's state.
enum {
    FREE = 0,
    WAIT = 1,     // blocks taken, its request not posted yet (the loader's ring was full)
    LOADING = 2,  // its request is the loader's
    RESIDENT = 3, // read and checked
};

typedef struct entry_t {
    us_cache_pic_t pic;
    us_pack_asset_t where;
    uint64_t deadline_us;
    uint32_t state;
    uint32_t cls;         // its load's us_loader_class_t
    uint32_t head_bytes;  // the asset's bytes before its first tile
    uint32_t first_block; // its tiles' chain, NONE without tiles
    uint32_t pinned;      // a PRELOAD's pin until its next need
    uint32_t cancel_sent; // a cancel of its load is on its way
    uint32_t need_frame;  // the last frame that needed it, 0 never
    uint32_t fence;       // the display list of that need, 0 none
    uint32_t cur_k;       // us_cache_tile's last tile and its block
    uint32_t cur_block;
    uint16_t prev; // the LRU order of resident pictures, least recently needed first
    uint16_t next;
} entry_t;

static struct {
    entry_t *entry;
    us_dma_buf_t heads; // PICTURES slots of SECTOR bytes
    uint16_t *chain;    // per block: the next block of its picture
    uint16_t *links;    // the pool's free list
    us_mem_pool_t pool;
    us_mem_ring_t done; // the loader's completions
    uint32_t frame;
    uint32_t list;
    uint32_t done_list;
    uint32_t lru_head;
    uint32_t lru_tail;
    bool missed;      // a need of this frame found its picture missing
    bool missed_prev; // one of the frame before did
    bool counting;    // the stalls count (us_cache_count_stalls)
} s;

us_err_t us_cache_init(us_mem_arena_t *arena, void *pool, uint32_t pool_bytes, uint32_t floor_blocks) {
    void *entries = NULL;
    void *chain = NULL;
    void *links = NULL;
    void *ring = NULL;
    us_err_t err = us_mem_arena_take(arena, PICTURES * (uint32_t)sizeof(entry_t), 8u, &entries);
    if (err == US_OK) {
        err = us_mem_arena_take_dma(arena, PICTURES * SECTOR, &s.heads);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, BLOCKS_MAX * (uint32_t)sizeof(uint16_t), 2u, &chain);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, BLOCKS_MAX * (uint32_t)sizeof(uint16_t), 2u, &links);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, PICTURES * (uint32_t)sizeof(us_loader_done_t), 8u, &ring);
    }
    if (err != US_OK) {
        return err;
    }
    s.entry = entries;
    s.chain = chain;
    s.links = links;
    us_mem_pool_init(&s.pool, pool, pool_bytes, BLOCK, s.links, BLOCKS_MAX);
    if (s.pool.blocks < floor_blocks) {
        return US_E_MEM_BUDGET;
    }
    // one completion at most per entry is ever outstanding, so the ring never refuses the loader
    us_mem_ring_init(&s.done, ring, (uint32_t)sizeof(us_loader_done_t), PICTURES);
    for (uint32_t i = 0; i < PICTURES; i++) {
        s.entry[i].state = FREE;
        s.entry[i].pic.asset = 0;
    }
    s.frame = 1;
    s.list = 0;
    s.done_list = 0;
    s.lru_head = NONE;
    s.lru_tail = NONE;
    s.missed = false;
    s.missed_prev = false;
    s.counting = true;
    return US_OK;
}

// ---- the LRU order -------------------------------------------------------------------------------------

static void lru_remove(uint32_t i) {
    entry_t *e = &s.entry[i];
    if (e->prev != NONE) {
        s.entry[e->prev].next = e->next;
    } else {
        s.lru_head = e->next;
    }
    if (e->next != NONE) {
        s.entry[e->next].prev = e->prev;
    } else {
        s.lru_tail = e->prev;
    }
}

static void lru_append(uint32_t i) {
    entry_t *e = &s.entry[i];
    e->prev = (uint16_t)s.lru_tail;
    e->next = NONE;
    if (s.lru_tail != NONE) {
        s.entry[s.lru_tail].next = (uint16_t)i;
    } else {
        s.lru_head = i;
    }
    s.lru_tail = i;
}

// ---- pins and eviction ---------------------------------------------------------------------------------

// Pinned by the scene state: needed this frame or the one before (the state at the start of this frame's
// step is the one the frame before drew, so a picture it still shows keeps its pin while the step runs).
static bool state_pinned(const entry_t *e) {
    return e->need_frame != 0u && e->need_frame + 1u >= s.frame;
}

static bool wanted(const entry_t *e) {
    return e->pinned != 0u || state_pinned(e);
}

// INV-GPU-9: the last list that sampled the picture is complete (wrap-safe, as gpu numbers lists).
static bool fence_done(const entry_t *e) {
    return e->fence == 0u || (int32_t)(e->fence - s.done_list) <= 0;
}

static bool evictable(const entry_t *e) {
    return e->state == RESIDENT && !wanted(e) && fence_done(e);
}

// Frees the entry and gives its blocks back to the pool. Never a LOADING one: those are the loader's.
static void drop(uint32_t i) {
    entry_t *e = &s.entry[i];
    US_ASSERT(e->state != LOADING);
    if (e->state == RESIDENT) {
        lru_remove(i);
    }
    uint32_t b = e->first_block;
    for (uint32_t k = 0; k < e->pic.tiles; k++) {
        const uint32_t next = s.chain[b];
        us_mem_pool_give(&s.pool, b);
        b = next;
    }
    e->state = FREE;
    e->pic.asset = 0;
}

// Evicts the least recently needed picture nothing pins and the GE no longer samples; false when none.
static bool evict_one(void) {
    for (uint32_t i = s.lru_head; i != NONE; i = s.entry[i].next) {
        if (evictable(&s.entry[i])) {
            drop(i);
            return true;
        }
    }
    return false;
}

// ---- loads ---------------------------------------------------------------------------------------------

static uint32_t find(uint32_t asset) {
    for (uint32_t i = 0; i < PICTURES; i++) {
        if (s.entry[i].state != FREE && s.entry[i].pic.asset == asset) {
            return i;
        }
    }
    return NONE;
}

static uint32_t free_entry(void) {
    for (uint32_t i = 0; i < PICTURES; i++) {
        if (s.entry[i].state == FREE) {
            return i;
        }
    }
    return NONE;
}

static us_dma_buf_t head_slot(uint32_t i) {
    return (us_dma_buf_t){.ptr = (uint8_t *)s.heads.ptr + (uintptr_t)i * SECTOR, .bytes = SECTOR};
}

// Where the cache's loads tell their ends: its completion ring.
static us_loader_reply_t reply(void) {
    return (us_loader_reply_t){.ring = &s.done, .landed = NULL};
}

// Posts the entry's request: the head into its slot, every tile into its block.
static void submit(uint32_t i) {
    entry_t *e = &s.entry[i];
    const us_loader_req_t r = {
        .asset = e->where,
        .offset = 0,
        .bytes = e->where.size,
        .dst = head_slot(i),
        .dst_offset = 0,
        .head = e->head_bytes,
        .pool = e->pic.tiles != 0u ? &s.pool : NULL,
        .chain = s.chain,
        .first_block = e->first_block,
        .deadline_us = e->deadline_us,
        .cls = (us_loader_class_t)e->cls,
        .tag = i,
        .reply = reply(),
    };
    e->state = us_loader_submit(&r) ? LOADING : WAIT;
}

// Locates `asset` and checks that it is a picture's.
static us_err_t locate_picture(uint32_t asset, us_pack_asset_t *where) {
    const uint32_t cls = US_PACK_CLASS(asset);
    const bool picture = cls == US_ASSET_CLASS_UI || cls == US_ASSET_CLASS_BG || cls == US_ASSET_CLASS_CG ||
                         cls == US_ASSET_CLASS_OBJ || cls == US_ASSET_CLASS_FX;
    return picture ? us_pack_locate(asset, where) : US_E_PACK_ASSET;
}

// Takes an entry and the picture's blocks, evicting what it must, and posts its load into `*out`.
static us_err_t load(const us_pack_asset_t *where, uint32_t cls, uint64_t deadline_us, uint32_t *out) {
    // a head below one sector, then whole tiles (formats.toml asset.picture: tiles from a sector boundary)
    const uint32_t tiles = where->size / BLOCK;
    const uint32_t head = where->size % BLOCK;
    if (head < PICTURE_HEADER || head > SECTOR) {
        return US_E_PACK_ASSET;
    }
    uint32_t i = free_entry();
    while (i == NONE) {
        if (!evict_one()) {
            return US_E_MEM_POOL;
        }
        i = free_entry();
    }
    entry_t *e = &s.entry[i];
    e->state = WAIT; // taken: eviction below never picks it
    while (tiles > s.pool.free_count) {
        if (tiles > s.pool.blocks || !evict_one()) {
            e->state = FREE;
            return US_E_MEM_POOL;
        }
    }
    uint32_t first = NONE;
    uint32_t last = NONE;
    for (uint32_t k = 0; k < tiles; k++) {
        const uint32_t b = us_mem_pool_take(&s.pool);
        if (last == NONE) {
            first = b;
        } else {
            s.chain[last] = (uint16_t)b;
        }
        last = b;
    }
    if (last != NONE) {
        s.chain[last] = NONE;
    }
    *e = (entry_t){
        .pic = {.asset = where->id, .head_buf = head_slot(i), .tiles = tiles},
        .where = *where,
        .deadline_us = deadline_us,
        .state = WAIT,
        .cls = cls,
        .head_bytes = head,
        .first_block = first,
        .prev = NONE,
        .next = NONE,
    };
    submit(i);
    *out = i;
    return US_OK;
}

// Whether `bytes` at `at` lie inside the head, after its header.
static bool inside(uint32_t at, uint32_t bytes, uint32_t head) {
    return at >= PICTURE_HEADER && at <= head && bytes <= head - at;
}

// Checks a delivered head against its asset and makes the picture resident; a head that does not match
// drops it (US_E_PACK_ASSET).
static us_err_t land(uint32_t i) {
    entry_t *e = &s.entry[i];
    us_asset_picture_t h;
    us_asset_picture_read(e->pic.head_buf.ptr, &h);
    const uint32_t tiles = e->pic.tiles;
    bool ok = h.format == (e->where.meta & META_FORMAT) && h.format != FORMAT_T4 && h.format <= FORMAT_I8;
    ok = ok && (uint32_t)h.tiles_x * h.tiles_y * h.frames == tiles;
    ok = ok && (tiles == 0u || h.tile_offset == e->head_bytes);
    ok = ok && (h.format != FORMAT_T8 || inside(h.palette_offset, PALETTE_BYTES, e->head_bytes));
    ok = ok && (tiles == 0u || inside(h.opaque_mask_offset, (tiles + 7u) / 8u, e->head_bytes));
    ok = ok && h.stored_scale == e->where.meta >> META_SCALE; // the scale its chain's level was chosen by
    if (!ok) {
        e->state = WAIT; // not resident, not the loader's: drop gives its blocks back
        drop(i);
        return US_E_PACK_ASSET;
    }
    e->pic.head = h;
    e->state = RESIDENT;
    e->cur_k = 0;
    e->cur_block = e->first_block;
    lru_append(i);
    return US_OK;
}

// ---- the frame -----------------------------------------------------------------------------------------

us_err_t us_cache_frame_begin(uint32_t list, uint32_t done_list) {
    s.frame++;
    s.list = list;
    s.done_list = done_list;
    s.missed_prev = s.missed;
    s.missed = false;
    us_err_t err = US_OK;
    for (const us_loader_done_t *d = us_mem_ring_peek(&s.done); d != NULL; d = us_mem_ring_peek(&s.done)) {
        const uint32_t i = d->tag;
        const bool cut = d->cancelled != 0u;
        us_mem_ring_release(&s.done);
        US_ASSERT(i < PICTURES && s.entry[i].state == LOADING);
        entry_t *e = &s.entry[i];
        e->cancel_sent = 0;
        if (cut) {
            // a picture cut short is read again when it is still wanted, else dropped
            e->state = WAIT;
            if (!wanted(e)) {
                drop(i);
            }
        } else {
            const us_err_t landed = land(i);
            err = err == US_OK ? landed : err;
        }
    }
    for (uint32_t i = 0; i < PICTURES; i++) {
        if (s.entry[i].state == WAIT) {
            submit(i);
        }
    }
    return err;
}

us_err_t us_cache_preload(uint32_t asset, uint64_t deadline_us, bool pin) {
    uint32_t i = find(asset);
    if (i == NONE) {
        us_pack_asset_t where;
        us_err_t err = locate_picture(asset, &where);
        if (err == US_OK) {
            err = load(&where, US_LOADER_PRELOAD, deadline_us, &i);
        }
        if (err == US_E_MEM_POOL && !pin) {
            return US_OK; // an unpinned preload with no room reads nothing
        }
        if (err != US_OK) {
            return err;
        }
    }
    entry_t *e = &s.entry[i];
    e->pinned = pin ? 1u : e->pinned;
    if (e->state == RESIDENT) {
        lru_remove(i);
        lru_append(i);
    }
    return US_OK;
}

void us_cache_release(uint32_t asset) {
    const uint32_t i = find(asset);
    if (i == NONE) {
        return;
    }
    entry_t *e = &s.entry[i];
    e->pinned = 0;
    if (state_pinned(e)) {
        return; // the scene shows it: nothing to cancel
    }
    if (e->state == WAIT) {
        drop(i);
    } else if (e->state == LOADING && e->cancel_sent == 0u && us_loader_cancel(i, reply())) {
        e->cancel_sent = 1;
    }
}

// A need found its picture missing: the frame stalls; the first frame of a run of them counts one stall (outside a
// session's load phase).
static void miss(void) {
    if (s.counting && !s.missed && !s.missed_prev) {
        us_diag_count(US_DIAG_STALLS, 1);
    }
    s.missed = true;
}

us_err_t us_cache_need(uint32_t asset, const us_cache_pic_t **out) {
    *out = NULL;
    uint32_t i = find(asset);
    if (i == NONE) {
        us_pack_asset_t where;
        us_err_t err = locate_picture(asset, &where);
        if (err == US_OK) {
            err = load(&where, US_LOADER_NOW, 0, &i);
        }
        if (err != US_OK) {
            return err;
        }
    }
    entry_t *e = &s.entry[i];
    e->need_frame = s.frame;
    e->pinned = 0;
    if (e->state == RESIDENT) {
        e->fence = s.list;
        lru_remove(i);
        lru_append(i);
        *out = &e->pic;
        return US_OK;
    }
    // a load under way is promoted (its class changes once the promote is posted); one waiting to be posted, or
    // to be read again after a cancel, goes as needed now
    const bool promote = e->state == LOADING && e->cancel_sent == 0u && e->cls > US_LOADER_NOW;
    if (!promote || us_loader_promote(i, reply())) {
        e->cls = US_LOADER_NOW;
    }
    miss();
    return US_OK;
}

void us_cache_count_stalls(bool on) {
    s.counting = on;
}

bool us_cache_missed_last(void) {
    return s.missed_prev;
}

us_dma_buf_t us_cache_tile(const us_cache_pic_t *pic, uint32_t k) {
    // the entry whose public part `pic` is (its first member)
    const uintptr_t at = (uintptr_t)pic - (uintptr_t)s.entry;
    const uint32_t i = (uint32_t)(at / sizeof(entry_t));
    US_ASSERT((uintptr_t)pic >= (uintptr_t)s.entry && i < PICTURES);
    entry_t *e = &s.entry[i];
    US_ASSERT(&e->pic == pic && e->state == RESIDENT && k < e->pic.tiles);
    if (k < e->cur_k) {
        e->cur_k = 0;
        e->cur_block = e->first_block;
    }
    while (e->cur_k < k) {
        e->cur_block = s.chain[e->cur_block];
        e->cur_k++;
    }
    return us_mem_pool_block(&s.pool, e->cur_block);
}

us_err_t us_cache_chain(uint32_t asset, us_cache_chain_t *out) {
    us_pack_asset_t where;
    const us_err_t err = locate_picture(asset, &where);
    if (err != US_OK) {
        return err;
    }
    *out =
        (us_cache_chain_t){.scale = where.meta >> META_SCALE,
                           .smaller = (where.meta >> META_SMALLER) & US_FORMATS_PACK_INDEX_ENTRY_PICTURE_SMALLER_MAX};
    return US_OK;
}

us_cache_held_t us_cache_held(uint32_t asset, const us_cache_pic_t **out) {
    *out = NULL;
    const uint32_t i = find(asset);
    if (i == NONE) {
        return US_CACHE_ABSENT;
    }
    if (s.entry[i].state != RESIDENT) {
        return US_CACHE_PENDING;
    }
    *out = &s.entry[i].pic;
    return US_CACHE_RESIDENT;
}

us_cache_stats_t us_cache_stats(void) {
    us_cache_stats_t st = {.blocks = s.pool.blocks, .blocks_free = s.pool.free_count};
    for (uint32_t i = 0; i < PICTURES; i++) {
        const entry_t *e = &s.entry[i];
        const bool loading = e->state == WAIT || e->state == LOADING;
        st.pictures += e->state == RESIDENT ? 1u : 0u;
        st.loading += loading ? 1u : 0u;
        st.blocks_held += e->state != FREE && (loading || wanted(e)) ? e->pic.tiles : 0u;
    }
    return st;
}
