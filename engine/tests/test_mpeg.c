// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of mpeg (C-TEST-1) over its host model (mpeg/host/mpeg_host.h): the boot's module loads and the
// library's init, the decoder's opening stage by stage with every failing stage turned into US_E_VIDEO_DECODE, its
// raw code kept and exactly what was made torn down, the ring fed through the caller's callback in the firmware's two
// runs and written back for the firmware, a decode's picture and its invalidate (INV-GPU-4), the "no access unit"
// answer that is not an error, a link run's end (the decoder closed, the library ended once), and the misuses that are
// failed assertions.

#include <stdint.h>
#include <string.h>

#include "mem/us_dma.h"
#include "mpeg/host/mpeg_host.h"
#include "mpeg/mpeg.h"
#include "mpeg/mpeg_port.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_death.h"

enum { PACKETS = 8, RAW = -0x7F9EFFF0 };

static US_ALIGNED(64) uint8_t s_ring_mem[PACKETS * US_MPEG_PACKET_BYTES];
static US_ALIGNED(64) uint8_t s_dec_mem[4096];
static US_ALIGNED(64) uint8_t s_frame_mem[512u * 4u * 4u];
static uint8_t s_header[US_MPEG_HEADER_BYTES];

// The stream the feed hands out: packet k's first word is k.
static struct {
    uint32_t next;  // the next packet of the stream
    uint32_t total; // the stream's packets
    uint32_t calls; // feed calls
    uint32_t limit; // packets the feed copies at most per call (0: no limit)
} s_feed;

static uint32_t feed(void *ctx, uint8_t *dst, uint32_t packets) {
    (void)ctx;
    s_feed.calls++;
    uint32_t n = 0;
    while (n < packets && s_feed.next < s_feed.total && (s_feed.limit == 0u || n < s_feed.limit)) {
        us_test_fill(dst + (size_t)n * US_MPEG_PACKET_BYTES, 0, US_MPEG_PACKET_BYTES);
        us_test_copy(dst + (size_t)n * US_MPEG_PACKET_BYTES, &s_feed.next, sizeof s_feed.next);
        s_feed.next++;
        n++;
    }
    return n;
}

static us_mpeg_setup_t setup(void) {
    return (us_mpeg_setup_t){.ring = {s_ring_mem, sizeof s_ring_mem},
                             .packets = PACKETS,
                             .memory = {s_dec_mem, sizeof s_dec_mem},
                             .stride_px = 512,
                             .feed = feed,
                             .ctx = NULL};
}

// A PSMF header whose stream starts at 2048 and holds `packets` packets (analysis note A-7 section 3.2).
static void header(uint32_t packets) {
    us_test_fill(s_header, 0, sizeof s_header);
    us_test_copy(s_header, "PSMF", 4);
    const uint32_t size = packets * US_MPEG_PACKET_BYTES;
    const uint8_t words[8] = {
        0, 0, 8, 0, (uint8_t)(size >> 24u), (uint8_t)(size >> 16u), (uint8_t)(size >> 8u), (uint8_t)size};
    us_test_copy(s_header + 8, words, sizeof words);
}

static void fresh(void) {
    us_mpeg_close();
    us_mpeg_host_reset();
    us_sys_host_reset();
    us_test_fill(&s_feed, 0, sizeof s_feed);
    US_TEST_CHECK(us_mpeg_init() == US_OK);
    header(20);
}

static void test_init(void) {
    fresh();
    US_TEST_CHECK(us_mpeg_ring_bytes(PACKETS) == PACKETS * US_MPEG_PACKET_BYTES && us_mpeg_memory_bytes() > 0u);
    us_mpeg_host_fail(US_MPEG_HOST_INIT, RAW);
    US_TEST_CHECK(us_mpeg_init() == US_E_VIDEO_DECODE && us_mpeg_last_firmware_code() == RAW);
    US_TEST_CHECK(us_mpeg_ring_bytes(PACKETS) == 0u && us_mpeg_memory_bytes() == 0u); // not started: no queries
    us_mpeg_host_fail(US_MPEG_HOST_INIT, 0);
    us_sys_host_fail(US_SYS_HOST_MODULE, RAW);
    US_TEST_CHECK(us_mpeg_init() == US_E_MODULE_LOAD && us_mpeg_last_firmware_code() == RAW);
    us_sys_host_fail(US_SYS_HOST_MODULE, 0);
    US_TEST_CHECK(us_mpeg_init() == US_OK);
}

static void test_open(void) {
    fresh();
    const us_mpeg_setup_t su = setup();
    us_mpeg_stream_t st;
    US_TEST_CHECK(us_mpeg_open(&su, s_header, &st) == US_OK && us_mpeg_is_open());
    US_TEST_CHECK(st.offset == 2048u && st.size == 20u * US_MPEG_PACKET_BYTES);
    US_TEST_CHECK(us_mpeg_host_record()->opens == 1u && us_mpeg_host_record()->stride_px == 512u);
    us_mpeg_close();
    US_TEST_CHECK(!us_mpeg_is_open() && us_mpeg_host_record()->last_teardown == US_MPEG_MADE_ES);
    us_mpeg_close(); // closing a closed decoder does nothing
    US_TEST_CHECK(us_mpeg_host_record()->teardowns == 1u);
    // each stage failing: the error, its raw code, and the teardown of exactly what was made
    const struct {
        us_mpeg_host_call_t call;
        uint32_t made;
    } stages[] = {
        {US_MPEG_HOST_CREATE, US_MPEG_MADE_RING},      {US_MPEG_HOST_DECODE_MODE, US_MPEG_MADE_DECODER},
        {US_MPEG_HOST_REGISTER, US_MPEG_MADE_DECODER}, {US_MPEG_HOST_ES_TAKE, US_MPEG_MADE_STREAM},
        {US_MPEG_HOST_AU_INIT, US_MPEG_MADE_ES},       {US_MPEG_HOST_STREAM, US_MPEG_MADE_ES},
    };
    for (uint32_t i = 0; i < sizeof stages / sizeof stages[0]; i++) {
        fresh();
        us_mpeg_host_fail(stages[i].call, RAW - (int32_t)i);
        US_TEST_CHECK(us_mpeg_open(&su, s_header, &st) == US_E_VIDEO_DECODE && !us_mpeg_is_open());
        US_TEST_CHECK(us_mpeg_last_firmware_code() == RAW - (int32_t)i);
        US_TEST_CHECK(us_mpeg_host_record()->teardowns == 1u && us_mpeg_host_record()->last_teardown == stages[i].made);
    }
    fresh(); // the ring refused: nothing to tear down
    us_mpeg_host_fail(US_MPEG_HOST_RING_CONSTRUCT, RAW);
    US_TEST_CHECK(us_mpeg_open(&su, s_header, &st) == US_E_VIDEO_DECODE && us_mpeg_host_record()->teardowns == 0u);
    fresh(); // not a PSMF header: the firmware refuses it
    s_header[0] = 'X';
    US_TEST_CHECK(us_mpeg_open(&su, s_header, &st) == US_E_VIDEO_DECODE && st.size == 0u);
}

// Decodes pictures `first` .. `last` - 1 from the ring: each shows its access unit's first word, and is invalidated
// after the Media Engine wrote it (INV-GPU-4).
static void decodes_in_order(uint32_t first, uint32_t last) {
    const us_dma_buf_t frame = {s_frame_mem, sizeof s_frame_mem};
    for (uint32_t k = first; k < last; k++) {
        bool picture = false;
        uint32_t got = UINT32_MAX;
        US_TEST_CHECK(us_mpeg_decode(&frame, &picture) == US_OK && picture);
        us_test_copy(&got, s_frame_mem, sizeof got);
        US_TEST_CHECK(got == k);
        const us_sys_host_dma_t v = us_sys_host_dma();
        US_TEST_CHECK(v.last_writeback == 0u && v.last_ptr == s_frame_mem && v.last_bytes == sizeof s_frame_mem);
    }
}

static void test_feed_and_decode(void) {
    fresh();
    const us_mpeg_setup_t su = setup();
    us_mpeg_stream_t st;
    US_TEST_CHECK(us_mpeg_open(&su, s_header, &st) == US_OK);
    s_feed.total = 20;
    uint32_t put = 0;
    US_TEST_CHECK(us_mpeg_ring_free() == PACKETS);
    US_TEST_CHECK(us_mpeg_put(5, &put) == US_OK && put == 5u && us_mpeg_host_ring_filled() == 5u);
    // the copied packets written back for the firmware, whole granules inside the ring (C-MEM-2)
    const us_sys_host_dma_t d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks >= 1u && d.last_writeback == 1u && d.last_ptr == s_ring_mem &&
                  d.last_bytes == 5u * US_MPEG_PACKET_BYTES);
    decodes_in_order(0, 4);
    // the ring wraps: its end, then its start, in two runs of the feed
    const uint32_t calls = s_feed.calls;
    US_TEST_CHECK(us_mpeg_put(us_mpeg_ring_free(), &put) == US_OK && put == 7u && s_feed.calls == calls + 2u);
    decodes_in_order(4, 12);
    us_mpeg_close();
}

// No access unit is not an error; a feed with less than asked; the decode's and the put's failures with their codes.
static void test_short_and_failing(void) {
    fresh();
    const us_mpeg_setup_t su = setup();
    us_mpeg_stream_t st;
    US_TEST_CHECK(us_mpeg_open(&su, s_header, &st) == US_OK);
    const us_dma_buf_t frame = {s_frame_mem, sizeof s_frame_mem};
    bool picture = true;
    US_TEST_CHECK(us_mpeg_decode(&frame, &picture) == US_OK && !picture);
    s_feed.total = 20;
    s_feed.limit = 1; // the feed has one packet staged at a time: the ring takes what it gave
    uint32_t put = 0;
    US_TEST_CHECK(us_mpeg_put(4, &put) == US_OK && put == 1u);
    us_mpeg_host_fail(US_MPEG_HOST_DECODE, RAW);
    US_TEST_CHECK(us_mpeg_decode(&frame, &picture) == US_E_VIDEO_DECODE && !picture);
    US_TEST_CHECK(us_mpeg_last_firmware_code() == RAW);
    us_mpeg_host_fail(US_MPEG_HOST_PUT, RAW - 1);
    US_TEST_CHECK(us_mpeg_put(1, &put) == US_E_VIDEO_DECODE && put == 0u && us_mpeg_last_firmware_code() == RAW - 1);
    us_mpeg_host_fail(US_MPEG_HOST_PUT, 0);
    US_TEST_CHECK(us_mpeg_put(0, &put) == US_OK && put == 0u);
    us_mpeg_close();
}

static void open_twice(void) {
    const us_mpeg_setup_t su = setup();
    us_mpeg_stream_t st;
    (void)us_mpeg_open(&su, s_header, &st);
    (void)us_mpeg_open(&su, s_header, &st);
}

static void decode_closed(void) {
    const us_dma_buf_t frame = {s_frame_mem, sizeof s_frame_mem};
    bool picture = false;
    (void)us_mpeg_decode(&frame, &picture);
}

static void ring_short(void) {
    us_mpeg_setup_t su = setup();
    su.ring.bytes = US_MPEG_PACKET_BYTES; // less than the firmware's query
    us_mpeg_stream_t st;
    (void)us_mpeg_open(&su, s_header, &st);
}

// A link run's end (us_mpeg_term): an open decoder torn down, then the library's end once; a second end, or one before
// any start, asks the firmware nothing; a failing end is US_E_VIDEO_DECODE with its raw code.
static void test_term(void) {
    fresh();
    const us_mpeg_setup_t su = setup();
    us_mpeg_stream_t st;
    US_TEST_CHECK(us_mpeg_open(&su, s_header, &st) == US_OK && us_mpeg_is_open());
    US_TEST_CHECK(us_mpeg_term() == US_OK && !us_mpeg_is_open());
    const us_mpeg_host_record_t *r = us_mpeg_host_record();
    US_TEST_CHECK(r->teardowns == 1u && r->calls[US_MPEG_HOST_FINISH] == 1u);
    US_TEST_CHECK(us_mpeg_term() == US_OK && r->calls[US_MPEG_HOST_FINISH] == 1u); // released already
    fresh();
    us_mpeg_host_fail(US_MPEG_HOST_FINISH, RAW);
    US_TEST_CHECK(us_mpeg_term() == US_E_VIDEO_DECODE && us_mpeg_last_firmware_code() == RAW);
    us_mpeg_host_reset();
    us_mpeg_host_fail(US_MPEG_HOST_INIT, RAW);
    US_TEST_CHECK(us_mpeg_init() == US_E_VIDEO_DECODE);
    US_TEST_CHECK(us_mpeg_term() == US_OK && us_mpeg_host_record()->calls[US_MPEG_HOST_FINISH] == 0u); // never started
}

// Each misuse fails a US_ASSERT in mpeg.
static void test_misuse(void) {
    fresh();
    void (*const cases[])(void) = {open_twice, decode_closed, ring_short};
    for (uint32_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const us_test_death_t d = us_test_death(cases[i], true, false);
        US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && !d.returned && strcmp(d.file, "mpeg.c") == 0);
    }
}

int main(void) {
    test_init();
    test_open();
    test_feed_and_decode();
    test_short_and_failing();
    test_term();
    test_misuse();
    return us_test_result("test_mpeg");
}
