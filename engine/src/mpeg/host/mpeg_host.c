// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Format facts: the PSMF header's stream offset and size (analysis note A-7 section 3.2: big-endian words
// at 0x008 and 0x00C after the magic "PSMF").
// The Mac side of mpeg_port.h: a model of the decoder the host tests drive (mpeg_host.h). The ring holds `packets`
// packets of 2048 bytes laid out one after the other in the ring's memory, written by the feed in at most two runs
// (its end, then its start: the firmware's wrap) and read in order; every au_packets packets make one access unit,
// whose decode writes the unit's first word into the frame's first word, so a test reads which unit a frame shows;
// after a sleep the open decoder's calls fail until a decoder is created again.

#include "mpeg/host/mpeg_host.h"

#include <stddef.h>

#include "mpeg/mpeg_port.h"

// What the model's queries answer: no more than the PSP's (the budgets of spec/modules.toml hold either).
#define HOST_MEMORY_BYTES 4096

typedef struct host_t {
    int32_t fail[US_MPEG_HOST_CALLS];
    us_mpeg_host_record_t rec;
    uint32_t au_packets;
    uint8_t *ring;    // the ring's packets
    uint32_t packets; // its capacity
    uint32_t head;    // the oldest packet
    uint32_t filled;  // packets in it
    uint8_t taken[4]; // the access unit taken: its first word
    bool have_au;
    bool lost; // the open decoder slept (us_mpeg_host_sleep)
} host_t;

static host_t s = {.au_packets = 1};

// The call's switch, counted: 0 or the code it fails with.
static int32_t call(us_mpeg_host_call_t c) {
    s.rec.calls[c]++;
    return s.fail[c];
}

// A call on the open decoder, counted: 0, the code it fails with, or the lost decoder's code after a sleep.
static int32_t decoder_call(us_mpeg_host_call_t c) {
    const int32_t rc = call(c);
    return s.lost && rc == 0 ? US_MPEG_HOST_LOST_CODE : rc;
}

void us_mpeg_host_reset(void) {
    s = (host_t){.au_packets = 1};
}

void us_mpeg_host_fail(us_mpeg_host_call_t c, int32_t code) {
    s.fail[c] = code;
}

void us_mpeg_host_au_packets(uint32_t packets) {
    s.au_packets = packets > 0u ? packets : 1u;
}

void us_mpeg_host_sleep(void) {
    s.lost = s.ring != NULL;
}

const us_mpeg_host_record_t *us_mpeg_host_record(void) {
    return &s.rec;
}

uint32_t us_mpeg_host_ring_filled(void) {
    return s.filled;
}

int32_t us_mpeg_port_init(void) {
    return call(US_MPEG_HOST_INIT);
}

int32_t us_mpeg_port_finish(void) {
    return call(US_MPEG_HOST_FINISH);
}

int32_t us_mpeg_port_ring_query(uint32_t packets) {
    const int32_t rc = call(US_MPEG_HOST_RING_QUERY);
    return rc < 0 ? rc : (int32_t)(packets * US_MPEG_PACKET_BYTES);
}

int32_t us_mpeg_port_memory_query(void) {
    const int32_t rc = call(US_MPEG_HOST_MEMORY_QUERY);
    return rc < 0 ? rc : HOST_MEMORY_BYTES;
}

int32_t us_mpeg_port_ring_construct(uint32_t packets, void *mem, uint32_t bytes) {
    const int32_t rc = call(US_MPEG_HOST_RING_CONSTRUCT);
    if (rc < 0 || bytes < packets * US_MPEG_PACKET_BYTES) {
        return rc < 0 ? rc : -1;
    }
    s.ring = mem;
    s.packets = packets;
    s.head = 0;
    s.filled = 0;
    s.have_au = false;
    return 0;
}

int32_t us_mpeg_port_create(void *mem, uint32_t bytes, uint32_t stride_px) {
    (void)mem;
    (void)bytes;
    const int32_t rc = call(US_MPEG_HOST_CREATE);
    if (rc == 0) {
        s.lost = false;
        s.rec.opens++;
        s.rec.stride_px = stride_px;
    }
    return rc;
}

int32_t us_mpeg_port_decode_mode(void) {
    return call(US_MPEG_HOST_DECODE_MODE);
}

int32_t us_mpeg_port_register(void) {
    return call(US_MPEG_HOST_REGISTER);
}

int32_t us_mpeg_port_es_take(void) {
    return call(US_MPEG_HOST_ES_TAKE);
}

int32_t us_mpeg_port_au_init(void) {
    return call(US_MPEG_HOST_AU_INIT);
}

static uint32_t be32(const uint8_t *p) {
    return (uint32_t)p[0] << 24u | (uint32_t)p[1] << 16u | (uint32_t)p[2] << 8u | (uint32_t)p[3];
}

int32_t us_mpeg_port_stream(const uint8_t *header, uint32_t *offset, uint32_t *size) {
    const int32_t rc = call(US_MPEG_HOST_STREAM);
    *offset = 0;
    *size = 0;
    if (rc < 0 || header[0] != 'P' || header[1] != 'S' || header[2] != 'M' || header[3] != 'F') {
        return rc < 0 ? rc : -1;
    }
    *offset = be32(header + 8);
    *size = be32(header + 12);
    return 0;
}

int32_t us_mpeg_port_ring_free(void) {
    const int32_t rc = decoder_call(US_MPEG_HOST_RING_FREE);
    return rc < 0 ? rc : (int32_t)(s.packets - s.filled);
}

int32_t us_mpeg_port_put(uint32_t packets, uint32_t free_packets) {
    const int32_t rc = decoder_call(US_MPEG_HOST_PUT);
    if (rc < 0) {
        return rc;
    }
    uint32_t want = packets < free_packets ? packets : free_packets;
    uint32_t put = 0;
    while (want > 0u) { // the end of the ring first, then its start
        const uint32_t tail = (s.head + s.filled) % s.packets;
        const uint32_t run = want < s.packets - tail ? want : s.packets - tail;
        const uint32_t n = us_mpeg_fed(s.ring + (size_t)tail * US_MPEG_PACKET_BYTES, run);
        s.filled += n;
        put += n;
        s.rec.packets_in += n;
        if (n < run) {
            break;
        }
        want -= run;
    }
    return (int32_t)put;
}

int32_t us_mpeg_port_au_get(void) {
    const int32_t rc = decoder_call(US_MPEG_HOST_AU_GET);
    if (rc < 0) {
        return rc;
    }
    if (s.filled < s.au_packets) {
        return US_MPEG_PORT_NO_DATA;
    }
    for (uint32_t i = 0; i < sizeof s.taken; i++) {
        s.taken[i] = s.ring[(size_t)s.head * US_MPEG_PACKET_BYTES + i];
    }
    s.head = (s.head + s.au_packets) % s.packets;
    s.filled -= s.au_packets;
    s.have_au = true;
    return 0;
}

int32_t us_mpeg_port_decode(void *frame, uint32_t stride_px, bool *picture) {
    (void)stride_px;
    const int32_t rc = decoder_call(US_MPEG_HOST_DECODE);
    *picture = false;
    if (rc < 0 || !s.have_au) {
        return rc < 0 ? rc : -1;
    }
    for (uint32_t i = 0; i < sizeof s.taken; i++) {
        ((uint8_t *)frame)[i] = s.taken[i];
    }
    s.have_au = false;
    *picture = true;
    s.rec.pictures++;
    s.rec.last_frame = frame;
    return 0;
}

void us_mpeg_port_teardown(us_mpeg_made_t made) {
    s.lost = false;
    s.rec.teardowns++;
    s.rec.last_teardown = (uint32_t)made;
    s.ring = NULL;
    s.packets = 0;
    s.filled = 0;
    s.have_au = false;
}
