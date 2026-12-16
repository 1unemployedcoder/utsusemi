// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module loader (C-TEST-1) on a synthetic package (us_test_pack.h), its passes driven one
// by one (us_loader_step) over the host's files and switches: chunked reads into a buffer and into a chain of
// pool blocks, the class priority and earliest deadline first with a stream refill waiting one chunk at most
// (INV-TIME-2), cancel and promote, full rings, the removed card and the other package (INV-SYS-3), suspend
// and resume, and the thread itself after the seal (INV-TIME-1: main does no file IO).

#include <stdio.h>
#include <string.h>

#include "base/us_compiler.h"
#include "gen/us_formats.h"
#include "io/host/io_host.h"
#include "io/io.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "sys/host/sys_host.h"
#include "sys/sys.h"
#include "us_test.h"
#include "us_test_death.h"
#include "us_test_pack.h"

enum { BIG = 3 * US_TEST_BLOCK + 1000, SMALLS = 160, DONE_SLOTS = 256 };

static char s_dir[256];
static US_ALIGNED(64) uint8_t s_region[1u << 17u];
static US_ALIGNED(64) uint8_t s_dst_mem[6u * US_TEST_BLOCK];
static US_ALIGNED(64) uint8_t s_pool_mem[4u * US_TEST_BLOCK];
static uint8_t s_big[BIG];
static uint8_t s_music[2 * US_TEST_BLOCK];
static uint8_t s_pic[US_TEST_SECTOR + 3 * US_TEST_BLOCK];
static uint8_t s_small[SMALLS][64];
static us_test_asset_t s_bg[3];
static us_test_asset_t s_mu[1];
static us_test_asset_t s_se[SMALLS];
static us_test_package_t s_pkg;
static us_dma_buf_t s_dst;
static us_mem_pool_t s_pool;
static uint16_t s_pool_links[4];
static uint16_t s_chain[4];
static us_mem_ring_t s_done;
static us_mem_ring_t s_done_audio;
static uint8_t s_done_mem[DONE_SLOTS][8];
static uint8_t s_done_audio_mem[16][8];

static bool write_package(uint8_t id_byte) {
    for (uint32_t i = 0; i < BIG; i++) {
        s_big[i] = (uint8_t)(i * 13u + (i >> 9u));
    }
    for (uint32_t i = 0; i < sizeof s_music; i++) {
        s_music[i] = (uint8_t)(i * 3u + 1u);
    }
    for (uint32_t i = 0; i < SMALLS; i++) {
        us_test_fill(s_small[i], (uint8_t)i, sizeof s_small[i]);
        s_se[i] = (us_test_asset_t){.bytes = s_small[i], .size = sizeof s_small[i], .meta = 0};
    }
    const uint32_t pic = us_test_picture(s_pic, sizeof s_pic, 0, 3, 1, 1, 7);
    s_bg[0] = (us_test_asset_t){.bytes = s_big, .size = BIG, .meta = 0};
    s_bg[1] = (us_test_asset_t){.bytes = s_small[1], .size = 64, .meta = 0};
    s_bg[2] = (us_test_asset_t){.bytes = s_pic, .size = pic, .meta = 0};
    s_mu[0] = (us_test_asset_t){.bytes = s_music, .size = sizeof s_music, .meta = 0};
    s_pkg = (us_test_package_t){0};
    us_test_fill(s_pkg.id, id_byte, sizeof s_pkg.id);
    s_pkg.assets[US_ASSET_CLASS_BG] = s_bg;
    s_pkg.count[US_ASSET_CLASS_BG] = 3;
    s_pkg.assets[US_ASSET_CLASS_MUSIC] = s_mu;
    s_pkg.count[US_ASSET_CLASS_MUSIC] = 1;
    s_pkg.assets[US_ASSET_CLASS_SE] = s_se;
    s_pkg.count[US_ASSET_CLASS_SE] = SMALLS;
    return pic != 0u && us_test_package_write(s_dir, &s_pkg);
}

// Boots io, pack and the loader afresh; the completion rings and the block pool empty.
static void boot(void) {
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
    US_TEST_CHECK(us_pack_init(&a, root) == US_OK);
    US_TEST_CHECK(us_loader_init(&a) == US_OK);
    s_dst = (us_dma_buf_t){.ptr = s_dst_mem, .bytes = sizeof s_dst_mem};
    us_test_fill(s_dst_mem, 0xEE, sizeof s_dst_mem);
    us_mem_pool_init(&s_pool, s_pool_mem, sizeof s_pool_mem, US_TEST_BLOCK, s_pool_links, 4);
    us_mem_ring_init(&s_done, s_done_mem, 8, DONE_SLOTS);
    us_mem_ring_init(&s_done_audio, s_done_audio_mem, 8, 16);
    us_io_host_reset(); // the calls below are the loader's alone
}

// A request for all of asset `id` into s_dst at `at`.
static us_loader_req_t req_of(uint32_t id, uint32_t at, us_loader_class_t cls, uint64_t deadline, uint32_t tag) {
    us_pack_asset_t a;
    US_TEST_CHECK(us_pack_locate(id, &a) == US_OK);
    return (us_loader_req_t){.asset = a,
                             .bytes = a.size,
                             .dst = s_dst,
                             .dst_offset = at,
                             .head = a.size,
                             .deadline_us = deadline,
                             .cls = cls,
                             .tag = tag,
                             .reply = {.ring = &s_done, .landed = NULL}};
}

// The reply on completion ring `r`.
static us_loader_reply_t on(us_mem_ring_t *r) {
    return (us_loader_reply_t){.ring = r, .landed = NULL};
}

// The next completion on `ring`, as tag + 1000 * cancelled; -1 when none.
static int32_t next_done(us_mem_ring_t *ring) {
    const us_loader_done_t *d = us_mem_ring_peek(ring);
    if (d == NULL) {
        return -1;
    }
    const int32_t v = (int32_t)(d->tag + 1000u * d->cancelled);
    us_mem_ring_release(ring);
    return v;
}

static uint32_t steps_until_idle(void) {
    uint32_t n = 0;
    while (us_loader_step() && n < 10000u) {
        n++;
    }
    return n;
}

// A request longer than a chunk lands whole, one chunk a pass, in the buffer; one completion.
static void test_read(void) {
    boot();
    us_loader_req_t r = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 64, US_LOADER_PRELOAD, 0, 5);
    US_TEST_CHECK(us_loader_submit(&r));
    US_TEST_CHECK(us_loader_step() && next_done(&s_done) == -1 && us_io_host_calls().reads == 1u);
    US_TEST_CHECK(steps_until_idle() == 3u && us_io_host_calls().reads == 4u); // 3 chunks and 1000 bytes
    US_TEST_CHECK(next_done(&s_done) == 5 && next_done(&s_done) == -1);
    US_TEST_CHECK(memcmp(s_dst_mem + 64, s_big, BIG) == 0 && s_dst_mem[63] == 0xEEu);
    // a request of no bytes ends at once
    r.bytes = 0;
    r.head = 0;
    r.tag = 6;
    US_TEST_CHECK(us_loader_submit(&r) && us_loader_step() && next_done(&s_done) == 6);
    US_TEST_CHECK(us_io_host_calls().reads == 4u && us_loader_state().phase == US_LOADER_RUNNING);
}

// A picture's request: its head into a slot, then one tile into each block of its chain, in chain order.
static void test_blocks(void) {
    boot();
    us_pack_asset_t a;
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_BG, 2), &a) == US_OK);
    s_chain[2] = 0;
    s_chain[0] = 3;
    const us_loader_req_t r = {.asset = a,
                               .bytes = a.size,
                               .dst = s_dst,
                               .head = US_TEST_SECTOR,
                               .pool = &s_pool,
                               .chain = s_chain,
                               .first_block = 2,
                               .cls = US_LOADER_NOW,
                               .tag = 9,
                               .reply = {.ring = &s_done, .landed = NULL}};
    us_test_fill(s_pool_mem, 0xEE, sizeof s_pool_mem);
    US_TEST_CHECK(us_loader_submit(&r) && steps_until_idle() == 4u && next_done(&s_done) == 9);
    US_TEST_CHECK(memcmp(s_dst_mem, s_pic, US_TEST_SECTOR) == 0);
    static const uint32_t block_of_tile[3] = {2, 0, 3};
    for (uint32_t k = 0; k < 3u; k++) {
        const uint8_t *b = s_pool_mem + us_test_blocks(block_of_tile[k]);
        US_TEST_CHECK(memcmp(b, s_pic + US_TEST_SECTOR + us_test_blocks(k), US_TEST_BLOCK) == 0);
    }
    US_TEST_CHECK(s_pool_mem[us_test_blocks(1)] == 0xEEu); // block 1 is not in the chain
}

// INV-TIME-2: classes in strict priority, earliest deadline first within one, arrival last; the queue's best
// is picked again between two chunks, so a refill posted while a long preload reads waits one chunk at most.
static void test_priority(void) {
    boot();
    const uint32_t big = US_PACK_ID(US_ASSET_CLASS_BG, 0);
    us_loader_req_t p = req_of(big, 0, US_LOADER_PRELOAD, 1000, 1);
    US_TEST_CHECK(us_loader_submit(&p) && us_loader_step()); // the preload's first chunk
    us_loader_req_t refill = req_of(US_PACK_ID(US_ASSET_CLASS_MUSIC, 0), 4 * US_TEST_BLOCK, US_LOADER_STREAM, 5000, 2);
    refill.bytes = US_TEST_BLOCK;
    refill.head = US_TEST_BLOCK;
    refill.reply.ring = &s_done_audio;
    // past the preload's last granule (BIG ends 1000 bytes into its fourth block)
    const uint32_t at = 3 * US_TEST_BLOCK + 2048;
    us_loader_req_t now = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 3), at, US_LOADER_NOW, 9000, 3);
    us_loader_req_t soon = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 4), at + 64, US_LOADER_PRELOAD, 10, 4);
    us_loader_req_t tie = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 5), at + 128, US_LOADER_PRELOAD, 10, 5);
    US_TEST_CHECK(us_loader_submit(&now) && us_loader_submit(&soon) && us_loader_submit(&tie));
    US_TEST_CHECK(us_loader_submit_audio(&refill));
    const uint32_t reads = us_io_host_calls().reads;
    US_TEST_CHECK(us_loader_step() && us_io_host_calls().reads == reads + 1u);
    US_TEST_CHECK(next_done(&s_done_audio) == 2 && next_done(&s_done) == -1); // the refill, next
    US_TEST_CHECK(us_loader_step() && next_done(&s_done) == 3);               // then what is needed now
    US_TEST_CHECK(us_loader_step() && next_done(&s_done) == 4);               // then the earliest deadline
    US_TEST_CHECK(us_loader_step() && next_done(&s_done) == 5);               // a tie: the earlier request
    US_TEST_CHECK(steps_until_idle() == 3u && next_done(&s_done) == 1);
    US_TEST_CHECK(memcmp(s_dst_mem, s_big, BIG) == 0 &&
                  memcmp(s_dst_mem + us_test_blocks(4), s_music, US_TEST_BLOCK) == 0);
    US_TEST_CHECK(memcmp(s_dst_mem + at, s_small[3], 64) == 0 && memcmp(s_dst_mem + at + 64, s_small[4], 64) == 0);
    US_TEST_CHECK(memcmp(s_dst_mem + at + 128, s_small[5], 64) == 0);
}

// The loader's priority at each chunk it reads (lane CPUFRAME, ruling LR-269): a 64 KiB card read is the loader's own
// CPU on the PSP, so a burst of PRELOAD chunks read above main took main's frames. A PRELOAD whose deadline leaves
// time is read below main (runtime.loader.params.preload_priority); the session clock starts at 0.
static uint32_t loader_priority(void) {
    uint32_t sets = 0;
    return us_sys_host_priority(us_sys_thread_self().id, &sets);
}

static void test_preload_below_main(void) {
    boot();
    const uint32_t big = US_PACK_ID(US_ASSET_CLASS_BG, 0); // four chunks
    us_loader_req_t p = req_of(big, 0, US_LOADER_PRELOAD, 60000000u, 1);
    US_TEST_CHECK(us_loader_submit(&p) && us_loader_step());
    US_TEST_CHECK(loader_priority() == US_BUDGET_LOADER_PRELOAD_PRIORITY && "a PRELOAD with time left read above main");
    US_TEST_CHECK(US_BUDGET_LOADER_PRELOAD_PRIORITY > US_BUDGET_THREAD_US_MAIN_PRIORITY);
    US_TEST_CHECK(steps_until_idle() == 3u && next_done(&s_done) == 1);
}

// What raises the loader to its own priority (INV-TIME-2: a refill waits one chunk read at most): a refill or a read
// needed now as it is posted, mid-chunk (its chunk read at the loader's priority, the burst below main again after it).
static void test_raised_by_posts(void) {
    boot();
    const uint32_t high = US_BUDGET_THREAD_US_LOADER_PRIORITY;
    const uint32_t low = US_BUDGET_LOADER_PRELOAD_PRIORITY;
    us_loader_req_t p = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 60000000u, 1);
    US_TEST_CHECK(us_loader_submit(&p) && us_loader_step() && loader_priority() == low);
    us_loader_req_t refill = req_of(US_PACK_ID(US_ASSET_CLASS_MUSIC, 0), 4 * US_TEST_BLOCK, US_LOADER_STREAM, 5000, 2);
    refill.bytes = US_TEST_BLOCK;
    refill.head = US_TEST_BLOCK;
    refill.reply.ring = &s_done_audio;
    US_TEST_CHECK(us_loader_submit_audio(&refill) && loader_priority() == high); // raised as it is posted
    US_TEST_CHECK(us_loader_step() && next_done(&s_done_audio) == 2 && loader_priority() == high);
    US_TEST_CHECK(us_loader_step() && loader_priority() == low); // the burst below main again
    us_loader_req_t now = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 3), 3 * US_TEST_BLOCK + 2048, US_LOADER_NOW, 0, 3);
    US_TEST_CHECK(us_loader_submit(&now) && loader_priority() == high);
    US_TEST_CHECK(us_loader_step() && next_done(&s_done) == 3 && loader_priority() == high);
    US_TEST_CHECK(steps_until_idle() > 0u && next_done(&s_done) == 1);
}

// The session clock reaching the time a PRELOAD must be read by to land by its deadline at the plan's throughput, less
// the margin, raises the loader mid-chunk (main's us_loader_clock).
static void test_raised_by_clock(void) {
    boot();
    const uint32_t high = US_BUDGET_THREAD_US_LOADER_PRIORITY;
    const uint32_t low = US_BUDGET_LOADER_PRELOAD_PRIORITY;
    us_loader_req_t p = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 60000000u, 1);
    US_TEST_CHECK(us_loader_submit(&p) && us_loader_step() && us_loader_step() && loader_priority() == low);
    // before its third chunk the preload has BIG - 2 chunks = 66536 bytes left, which take 66536 x 1000 / 8115 = 8199
    // us at the plan's throughput, plus the margin's 54386 us: due at 60 000 000 - 62 585 us, in whole ms 59 937; a ms
    // before it leaves time, at it main raises the loader mid-chunk
    US_TEST_CHECK(BIG - 2u * US_TEST_BLOCK == 66536u && US_BUDGET_LOADER_PRELOAD_BYTES_PER_MS == 8115u &&
                  US_BUDGET_LOADER_PRELOAD_DUE_MARGIN_US == 54386u);
    us_loader_clock(59000000u);
    US_TEST_CHECK(us_loader_step() && loader_priority() == low); // the third chunk, below main
    us_loader_clock(59936999u);
    US_TEST_CHECK(loader_priority() == low);
    us_loader_clock(59937000u);
    US_TEST_CHECK(loader_priority() == high);
    // its last 1000 bytes are due at 60 000 000 - 123 - 54 386 us, 59 945 ms: time is left again, below main
    US_TEST_CHECK(us_loader_step() && loader_priority() == low && next_done(&s_done) == 1);
}

// A PRELOAD due as it is posted (a CALL's block, deadline 0) raises the loader then; one due from the start (deadline 0
// at clock 0) is read at its own priority.
static void test_raised_when_due(void) {
    boot();
    const uint32_t high = US_BUDGET_THREAD_US_LOADER_PRIORITY;
    const uint32_t low = US_BUDGET_LOADER_PRELOAD_PRIORITY;
    us_loader_req_t far = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 90000000u, 6);
    US_TEST_CHECK(us_loader_submit(&far) && us_loader_step() && loader_priority() == low);
    us_loader_req_t block = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 6), 3 * US_TEST_BLOCK + 2240, US_LOADER_PRELOAD, 0, 7);
    US_TEST_CHECK(us_loader_submit(&block) && loader_priority() == high);
    US_TEST_CHECK(steps_until_idle() > 0u && next_done(&s_done) == 7 && next_done(&s_done) == 6);
    boot();
    us_loader_req_t due = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 0, 4);
    US_TEST_CHECK(us_loader_submit(&due) && us_loader_step() && loader_priority() != low);
    US_TEST_CHECK(steps_until_idle() == 3u && next_done(&s_done) == 4);
}

// A cancel ends a request at its next chunk (what was read stays); a promote moves it to US_LOADER_NOW.
static void test_cancel_promote(void) {
    boot();
    us_loader_req_t p = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 0, 1);
    US_TEST_CHECK(us_loader_submit(&p) && us_loader_step());
    US_TEST_CHECK(us_loader_cancel(77, on(&s_done)) && us_loader_cancel(1, on(&s_done_audio))); // name nothing
    US_TEST_CHECK(us_loader_step() && next_done(&s_done) == -1);                                // a second chunk
    US_TEST_CHECK(us_loader_cancel(1, on(&s_done)) && us_loader_step() && next_done(&s_done) == 1001);
    US_TEST_CHECK(memcmp(s_dst_mem, s_big, us_test_blocks(2)) == 0 && s_dst_mem[us_test_blocks(2)] == 0xEEu);
    US_TEST_CHECK(!us_loader_step()); // nothing left
    // a promote: the later deadline goes first once it is needed now
    us_loader_req_t a = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 0), 0, US_LOADER_PRELOAD, 50, 10);
    us_loader_req_t b = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 1), 64, US_LOADER_PRELOAD, 5, 11);
    US_TEST_CHECK(us_loader_submit(&a) && us_loader_submit(&b) && us_loader_promote(10, on(&s_done)));
    US_TEST_CHECK(us_loader_step() && next_done(&s_done) == 10 && us_loader_step() && next_done(&s_done) == 11);
    // a cancel after the last chunk: the request ended whole
    US_TEST_CHECK(us_loader_submit(&a) && us_loader_step() && us_loader_cancel(10, on(&s_done)));
    US_TEST_CHECK(us_loader_step() && !us_loader_step());
    US_TEST_CHECK(next_done(&s_done) == 10 && next_done(&s_done) == -1);
}

// A full ring refuses; a full queue leaves the rest on its ring until room comes; a full completion ring
// keeps a completion until its requester takes one.
static void test_full(void) {
    boot();
    uint32_t posted = 0;
    for (uint32_t i = 0; i < SMALLS; i++) {
        us_loader_req_t r = req_of(US_PACK_ID(US_ASSET_CLASS_SE, i), 0, US_LOADER_PRELOAD, i, i);
        posted += us_loader_submit(&r) ? 1u : 0u;
    }
    US_TEST_CHECK(posted == US_BUDGET_LOADER_MAIN_RING);
    for (uint32_t i = posted; i < SMALLS;) {
        (void)us_loader_step();
        us_loader_req_t r = req_of(US_PACK_ID(US_ASSET_CLASS_SE, i), 0, US_LOADER_PRELOAD, i, i);
        i += us_loader_submit(&r) ? 1u : 0u;
    }
    (void)steps_until_idle();
    uint32_t done = 0;
    for (int32_t t = next_done(&s_done); t >= 0; t = next_done(&s_done)) {
        US_TEST_CHECK(t == (int32_t)done); // deadline order is arrival order here
        done++;
    }
    US_TEST_CHECK(done == SMALLS);
    // a completion ring of one slot
    us_mem_ring_t one;
    uint8_t one_mem[1][8];
    us_mem_ring_init(&one, one_mem, 8, 1);
    us_loader_req_t r = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 0), 0, US_LOADER_NOW, 0, 20);
    r.reply.ring = &one;
    US_TEST_CHECK(us_loader_submit(&r));
    r.tag = 21;
    US_TEST_CHECK(us_loader_submit(&r));
    (void)steps_until_idle();
    US_TEST_CHECK(next_done(&one) == 20 && next_done(&one) == -1);
    US_TEST_CHECK(us_loader_step() && next_done(&one) == 21);
}

// INV-SYS-3: a read that finds no medium stops the loader at once with US_E_IO_MS_REMOVED (the retry screen
// comes from the frame's state, well inside runtime.loader.params.card_removed_notice_s); nothing is read
// while stopped; on the player's retry with the card back the same package reads on from the stopped chunk;
// another package is a fatal mismatch.
static void test_removed(void) {
    US_TEST_CHECK(write_package(0x11));
    boot();
    us_loader_req_t p = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 0, 1);
    US_TEST_CHECK(us_loader_submit(&p) && us_loader_step());
    us_io_host_medium(false);
    US_TEST_CHECK(us_loader_step());
    us_loader_state_t st = us_loader_state();
    US_TEST_CHECK(st.phase == US_LOADER_STOPPED && st.err == US_E_IO_MS_REMOVED && st.settled);
    const uint32_t reads = us_io_host_calls().reads;
    US_TEST_CHECK(!us_loader_step() && us_io_host_calls().reads == reads && next_done(&s_done) == -1);
    // a retry with no medium yet: still stopped
    us_loader_resume();
    US_TEST_CHECK(!us_loader_state().settled && !us_loader_step());
    st = us_loader_state();
    US_TEST_CHECK(st.settled && st.phase == US_LOADER_STOPPED && st.err == US_E_IO_MS_REMOVED);
    // the card back
    us_io_host_medium(true);
    us_loader_resume();
    (void)steps_until_idle();
    st = us_loader_state();
    US_TEST_CHECK(st.settled && st.phase == US_LOADER_RUNNING && st.err == US_OK);
    US_TEST_CHECK(next_done(&s_done) == 1 && memcmp(s_dst_mem, s_big, BIG) == 0);
}

// (test_removed's state) Another build's package on the card is a fatal mismatch; a card that is there but
// fails every read stops the loader with US_E_IO_READ after io's retries; both read on after a retry.
static void test_other_card(void) {
    us_loader_req_t p = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 0, 1);
    US_TEST_CHECK(write_package(0x22));
    us_loader_resume();
    (void)us_loader_step();
    const us_loader_state_t st = us_loader_state();
    US_TEST_CHECK(st.settled && st.phase == US_LOADER_STOPPED && st.err == US_E_PACK_MISMATCH);
    US_TEST_CHECK(write_package(0x11));
    us_loader_resume();
    (void)us_loader_step();
    US_TEST_CHECK(us_loader_state().phase == US_LOADER_RUNNING);
    US_TEST_CHECK(us_loader_submit(&p));
    us_io_host_fail_reads(100, -5);
    (void)us_loader_step();
    US_TEST_CHECK(us_loader_state().phase == US_LOADER_STOPPED && us_loader_state().err == US_E_IO_READ);
    us_io_host_fail_reads(0, 0);
    us_loader_resume();
    (void)steps_until_idle();
    US_TEST_CHECK(us_loader_state().phase == US_LOADER_RUNNING && next_done(&s_done) == 1);
}

// A landing word (a stream's refills on the audio thread's ring, audio.md section 5): the requests naming it
// are read and counted in the order posted, whatever their deadlines; a cancelled one counts too, but only
// once those posted before it have ended.
static void test_landing(void) {
    boot();
    static uint32_t landed; // written by the loader alone
    const us_loader_reply_t word = {.ring = NULL, .landed = &landed};
    for (uint32_t k = 0; k < 3u; k++) {
        us_loader_req_t r =
            req_of(US_PACK_ID(US_ASSET_CLASS_SE, 10u + k), 64u * k, US_LOADER_STREAM, 300u - 100u * k, 40u + k);
        r.reply = word;
        US_TEST_CHECK(us_loader_submit_audio(&r));
    }
    for (uint32_t k = 0; k < 3u; k++) {
        US_TEST_CHECK(us_loader_step() && US_LOAD_ACQ(&landed) == k + 1u);
        US_TEST_CHECK(memcmp(s_dst_mem + (size_t)64u * k, s_small[10u + k], 64) == 0); // the posted order, landed
    }
    // A (four chunks), then B and C cancelled before A is read: they count once A has
    us_loader_req_t a = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_STREAM, 900, 50);
    us_loader_req_t b = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 20), 4 * US_TEST_BLOCK, US_LOADER_STREAM, 1, 51);
    a.reply = word;
    b.reply = word;
    US_TEST_CHECK(us_loader_submit_audio(&a) && us_loader_submit_audio(&b) && us_loader_submit_audio(&b));
    US_TEST_CHECK(us_loader_cancel_audio(51, word) && us_loader_step() && US_LOAD_ACQ(&landed) == 3u);
    US_TEST_CHECK(steps_until_idle() == 3u && US_LOAD_ACQ(&landed) == 6u && memcmp(s_dst_mem, s_big, BIG) == 0);
    US_TEST_CHECK(next_done(&s_done) == -1 && next_done(&s_done_audio) == -1);
}

// A suspend closes every file after the chunk being read; requests keep queueing; a resume reopens, checks
// the package and reads on.
static void test_suspend(void) {
    boot();
    us_loader_req_t p = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 0, 1);
    US_TEST_CHECK(us_loader_submit(&p) && us_loader_step());
    us_loader_suspend();
    US_TEST_CHECK(!us_loader_state().settled);
    const uint32_t closes = us_io_host_calls().closes;
    (void)us_loader_step();
    us_loader_state_t st = us_loader_state();
    // every descriptor: the twelve packs share open_files_max of them
    US_TEST_CHECK(st.settled && st.phase == US_LOADER_SUSPENDED &&
                  us_io_host_calls().closes == closes + US_BUDGET_IO_OPEN_FILES_MAX);
    us_loader_req_t q = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 9), 3 * US_TEST_BLOCK + 1024, US_LOADER_NOW, 0, 2);
    const uint32_t reads = us_io_host_calls().reads;
    US_TEST_CHECK(us_loader_submit(&q) && us_loader_step() && us_io_host_calls().reads == reads);
    us_loader_resume();
    (void)steps_until_idle();
    st = us_loader_state();
    US_TEST_CHECK(st.settled && st.phase == US_LOADER_RUNNING && us_io_host_calls().opens >= 12u);
    US_TEST_CHECK(next_done(&s_done) == 2 && next_done(&s_done) == 1);
    US_TEST_CHECK(memcmp(s_dst_mem, s_big, us_test_blocks(3)) == 0);
}

// Misuse stops the program on the requester's thread.
static void submit_overflowing(void) {
    us_loader_req_t r = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_NOW, 0, 1);
    r.dst.bytes = US_TEST_BLOCK; // the asset does not fit
    (void)us_loader_submit(&r);
}
static void submit_past_asset(void) {
    us_loader_req_t r = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 0), 0, US_LOADER_NOW, 0, 1);
    r.offset = 1; // 64 bytes from byte 1 of a 64-byte asset
    (void)us_loader_submit(&r);
}
static void submit_two_replies(void) {
    us_loader_req_t r = req_of(US_PACK_ID(US_ASSET_CLASS_SE, 0), 0, US_LOADER_NOW, 0, 1);
    static uint32_t landed;
    r.reply.landed = &landed; // and the ring req_of named
    (void)us_loader_submit(&r);
}
static void submit_short_chain(void) {
    us_loader_req_t r = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 2), 0, US_LOADER_NOW, 0, 1);
    r.head = US_TEST_SECTOR;
    r.pool = &s_pool;
    r.chain = s_chain;
    r.first_block = 1;
    s_chain[1] = 9; // three tiles, and the chain leaves the pool after one
    (void)us_loader_submit(&r);
}

static void test_misuse(void) {
    boot();
    void (*const fns[])(void) = {submit_overflowing, submit_past_asset, submit_short_chain, submit_two_replies};
    for (uint32_t i = 0; i < sizeof fns / sizeof fns[0]; i++) {
        const us_test_death_t d = us_test_death(fns[i], true, false);
        US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && !d.returned);
    }
}

// The thread: after us_mem_seal the main thread only posts and polls (INV-TIME-1: io would stop a read on
// main), and the loader's thread reads and completes. Runs last: the seal stays.
static void test_thread(void) {
    boot();
    us_sys_thread_t th;
    const us_sys_thread_desc_t desc = {.name = US_BUDGET_THREAD_US_LOADER_NAME,
                                       .priority = US_BUDGET_THREAD_US_LOADER_PRIORITY,
                                       .stack_bytes = US_BUDGET_THREAD_US_LOADER_STACK_BYTES};
    US_TEST_CHECK(us_sys_thread_start(&desc, us_loader_thread, NULL, &th) == US_OK);
    us_mem_seal();
    us_loader_req_t p = req_of(US_PACK_ID(US_ASSET_CLASS_BG, 0), 0, US_LOADER_PRELOAD, 0, 4);
    US_TEST_CHECK(us_loader_submit(&p));
    int32_t got = -1;
    for (uint32_t spin = 0; got < 0 && spin < 2000000u; spin++) {
        got = next_done(&s_done);
        us_sys_sleep_us(100);
    }
    US_TEST_CHECK(got == 4 && memcmp(s_dst_mem, s_big, BIG) == 0);
    us_loader_suspend();
    for (uint32_t spin = 0; !us_loader_state().settled && spin < 2000000u; spin++) {
        us_sys_sleep_us(100);
    }
    US_TEST_CHECK(us_loader_state().phase == US_LOADER_SUSPENDED);
}

int main(void) {
    if (!us_test_tmpdir(s_dir, sizeof s_dir, "loader") || !write_package(0x11)) {
        (void)printf("test_loader: no synthetic package\n");
        return 1;
    }
    test_read();
    test_blocks();
    test_priority();
    test_preload_below_main();
    test_raised_by_posts();
    test_raised_by_clock();
    test_raised_when_due();
    test_cancel_promote();
    test_full();
    test_landing();
    test_removed();
    test_other_card();
    test_suspend();
    test_misuse();
    test_thread();
    return us_test_result("test_loader");
}
