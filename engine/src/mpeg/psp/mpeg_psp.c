// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the sceMpeg calls and parameters of Stage 0 path A (bench/src/videotest.c, own; ruling LR-1: path A may
// be reused), which decoded every frame on the PSP (video.md section 1): a ring of 2048-byte packets whose firmware
// structure is 48 bytes, PSPSDK's 44 and the caller's $gp the constructor stores after them (the bench's union,
// dumped on a PSP); the decoder at the frame stride with both unknown arguments 0; RGBA 8888 with the mode's first
// word -1; the video stream as stream 0; the decode handed the address of the buffer pointer; every call taking the
// handle by pointer, sceMpegUnRegistStream too, which PSPSDK declares by value (provenance.md PF-3; each fact's source:
// provenance.md section 1, the mpeg row).
// The firmware side of mpeg_port.h: one firmware call per function; the firmware's structures live here, aligned
// to the data cache's line as the bench kept them (the firmware keeps pointers into them).

#include <stddef.h>

#include <pspmpeg.h>

#include "mpeg/mpeg_port.h"

// The firmware's ring structure: PSPSDK's and the word the constructor stores after it, with room to spare.
typedef union mpeg_ring_t {
    SceMpegRingbuffer rb;
    uint8_t raw[64];
} mpeg_ring_t;

_Static_assert(sizeof(SceMpegRingbuffer) + 4u <= sizeof(mpeg_ring_t), "the ring structure holds the caller's $gp");

static struct {
    US_ALIGNED(64) mpeg_ring_t ring;
    US_ALIGNED(64) SceMpegAu au;
    SceMpeg mpeg;
    SceMpegStream *stream;
    ScePVoid es;
} s;

static SceInt32 on_ring(ScePVoid data, SceInt32 packets, ScePVoid param) {
    (void)param;
    return packets <= 0 ? 0 : (SceInt32)us_mpeg_fed((uint8_t *)data, (uint32_t)packets);
}

int32_t us_mpeg_port_init(void) {
    return sceMpegInit();
}

int32_t us_mpeg_port_finish(void) {
    sceMpegFinish(); // PSPSDK declares it with no result
    return 0;
}

int32_t us_mpeg_port_ring_query(uint32_t packets) {
    return sceMpegRingbufferQueryMemSize((SceInt32)packets);
}

int32_t us_mpeg_port_memory_query(void) {
    return sceMpegQueryMemSize(0);
}

int32_t us_mpeg_port_ring_construct(uint32_t packets, void *mem, uint32_t bytes) {
    return sceMpegRingbufferConstruct(&s.ring.rb, (SceInt32)packets, mem, (SceInt32)bytes, on_ring, NULL);
}

int32_t us_mpeg_port_create(void *mem, uint32_t bytes, uint32_t stride_px) {
    return sceMpegCreate(&s.mpeg, mem, (SceInt32)bytes, &s.ring.rb, (SceInt32)stride_px, 0, 0);
}

int32_t us_mpeg_port_decode_mode(void) {
    SceMpegAvcMode mode = {-1, SCE_MPEG_AVC_FORMAT_8888};
    return sceMpegAvcDecodeMode(&s.mpeg, &mode);
}

int32_t us_mpeg_port_register(void) {
    s.stream = sceMpegRegistStream(&s.mpeg, 0, 0);
    return s.stream != NULL ? 0 : -1;
}

int32_t us_mpeg_port_es_take(void) {
    s.es = sceMpegMallocAvcEsBuf(&s.mpeg);
    return s.es != NULL ? 0 : -1;
}

int32_t us_mpeg_port_au_init(void) {
    return sceMpegInitAu(&s.mpeg, s.es, &s.au);
}

int32_t us_mpeg_port_stream(const uint8_t *header, uint32_t *offset, uint32_t *size) {
    SceInt32 at = 0;
    SceInt32 bytes = 0;
    const int32_t a = sceMpegQueryStreamOffset(&s.mpeg, (ScePVoid)header, &at);
    const int32_t b = sceMpegQueryStreamSize((ScePVoid)header, &bytes);
    *offset = at > 0 ? (uint32_t)at : 0u;
    *size = bytes > 0 ? (uint32_t)bytes : 0u;
    return a < 0 ? a : b;
}

int32_t us_mpeg_port_ring_free(void) {
    return sceMpegRingbufferAvailableSize(&s.ring.rb);
}

int32_t us_mpeg_port_put(uint32_t packets, uint32_t free_packets) {
    return sceMpegRingbufferPut(&s.ring.rb, (SceInt32)packets, (SceInt32)free_packets);
}

int32_t us_mpeg_port_au_get(void) {
    SceInt32 unused = 0;
    return sceMpegGetAvcAu(&s.mpeg, s.stream, &s.au, &unused);
}

int32_t us_mpeg_port_decode(void *frame, uint32_t stride_px, bool *picture) {
    SceInt32 pictures = 0;
    void *buffer = frame;
    const int32_t rc = sceMpegAvcDecode(&s.mpeg, &s.au, (SceInt32)stride_px, (ScePVoid)&buffer, &pictures);
    *picture = rc >= 0 && pictures > 0;
    return rc;
}

void us_mpeg_port_teardown(us_mpeg_made_t made) {
    if (made >= US_MPEG_MADE_ES) {
        sceMpegFreeAvcEsBuf(&s.mpeg, s.es);
    }
    if (made >= US_MPEG_MADE_STREAM) {
        sceMpegUnRegistStream((SceMpeg)&s.mpeg, s.stream);
    }
    if (made >= US_MPEG_MADE_DECODER) {
        sceMpegDelete(&s.mpeg);
    }
    sceMpegRingbufferDestruct(&s.ring.rb);
    s.stream = NULL;
    s.es = NULL;
}
