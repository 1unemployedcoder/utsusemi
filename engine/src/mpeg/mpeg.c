// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the call order of Stage 0 path A (bench/src/videotest.c, own; ruling LR-1: path A may be reused), which
// decoded every frame of both Stage 0 movies on the PSP (video.md section 1): the modules avcodec and mpegbase, the
// library's init; per movie the ring of 2048-byte packets, the decoder at the frame stride, RGBA 8888, the video
// stream, the elementary-stream buffer, the access unit, the stream's offset and size from the header; per picture
// the ring fed, an access unit taken (none yet is not an error), the decode; the teardown in the reverse order.
// The logic of mpeg.h both platforms share: the order of the firmware calls, their results into us_err_t (the raw
// code kept), the data-cache maintenance of the ring and of each decoded frame (C-MEM-2, INV-GPU-4). The platform
// calls are mpeg_port.h's.

#include "mpeg/mpeg.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "mpeg/mpeg_port.h"
#include "sys/sys.h"

static struct {
    int32_t last_code;   // the last failing firmware result
    bool ready;          // us_mpeg_init succeeded
    us_mpeg_made_t made; // how far the open decoder came (US_MPEG_MADE_NONE: closed)
    us_mpeg_setup_t setup;
} s;

// Keeps a failing firmware result; true when `code` is a failure.
static bool failed(int32_t code) {
    if (code < 0) {
        s.last_code = code;
        return true;
    }
    return false;
}

us_err_t us_mpeg_init(void) {
    US_ASSERT(s.made == US_MPEG_MADE_NONE);
    s.ready = false;
    us_err_t err = us_sys_module_load(US_SYS_MODULE_AVCODEC);
    if (err == US_OK) {
        err = us_sys_module_load(US_SYS_MODULE_MPEGBASE);
    }
    if (err != US_OK) {
        s.last_code = us_sys_last_firmware_code();
        return err;
    }
    if (failed(us_mpeg_port_init())) {
        return US_E_VIDEO_DECODE;
    }
    s.ready = true;
    return US_OK;
}

uint32_t us_mpeg_ring_bytes(uint32_t packets) {
    const int32_t n = s.ready ? us_mpeg_port_ring_query(packets) : -1;
    return failed(n) ? 0u : (uint32_t)n;
}

uint32_t us_mpeg_memory_bytes(void) {
    const int32_t n = s.ready ? us_mpeg_port_memory_query() : -1;
    return failed(n) ? 0u : (uint32_t)n;
}

bool us_mpeg_is_open(void) {
    return s.made != US_MPEG_MADE_NONE;
}

// The stages of us_mpeg_open after the ring; false at the first failure (the stage reached kept in s.made).
static bool open_decoder(const us_mpeg_setup_t *setup) {
    if (failed(us_mpeg_port_create(setup->memory.ptr, setup->memory.bytes, setup->stride_px))) {
        return false;
    }
    s.made = US_MPEG_MADE_DECODER;
    if (failed(us_mpeg_port_decode_mode()) || failed(us_mpeg_port_register())) {
        return false;
    }
    s.made = US_MPEG_MADE_STREAM;
    if (failed(us_mpeg_port_es_take())) {
        return false;
    }
    s.made = US_MPEG_MADE_ES;
    return !failed(us_mpeg_port_au_init());
}

us_err_t us_mpeg_open(const us_mpeg_setup_t *setup, const uint8_t *header, us_mpeg_stream_t *out) {
    US_ASSERT(s.ready && s.made == US_MPEG_MADE_NONE && setup->feed != NULL && setup->packets > 0u);
    const uint32_t ring = us_mpeg_ring_bytes(setup->packets);
    const uint32_t memory = us_mpeg_memory_bytes();
    US_ASSERT(ring != 0u && memory != 0u && setup->ring.bytes >= ring && setup->memory.bytes >= memory);
    *out = (us_mpeg_stream_t){0};
    s.setup = *setup;
    // the firmware's own structures live in this memory from now on: nothing the CPU left there may be written back
    // over them (INV-GPU-4)
    us_sys_dma_from_device(&setup->ring, 0, setup->ring.bytes);
    us_sys_dma_from_device(&setup->memory, 0, setup->memory.bytes);
    if (failed(us_mpeg_port_ring_construct(setup->packets, setup->ring.ptr, setup->ring.bytes))) {
        return US_E_VIDEO_DECODE;
    }
    s.made = US_MPEG_MADE_RING;
    uint32_t offset = 0;
    uint32_t size = 0;
    if (!open_decoder(setup) || failed(us_mpeg_port_stream(header, &offset, &size))) {
        us_mpeg_close();
        return US_E_VIDEO_DECODE;
    }
    *out = (us_mpeg_stream_t){.offset = offset, .size = size};
    return US_OK;
}

uint32_t us_mpeg_ring_free(void) {
    US_ASSERT(s.made != US_MPEG_MADE_NONE);
    const int32_t n = us_mpeg_port_ring_free();
    return failed(n) ? 0u : (uint32_t)n;
}

uint32_t us_mpeg_fed(uint8_t *dst, uint32_t packets) {
    const us_dma_buf_t *ring = &s.setup.ring;
    const uint8_t *base = ring->ptr;
    US_ASSERT(dst >= base && (size_t)(dst - base) + (size_t)packets * US_MPEG_PACKET_BYTES <= ring->bytes);
    const uint32_t n = s.setup.feed(s.setup.ctx, dst, packets);
    US_ASSERT(n <= packets);
    if (n != 0u) { // the firmware reads the packets the CPU copied: whole granules around them, inside the ring
        const uint32_t at = (uint32_t)(dst - base);
        const uint32_t lo = at / US_DMA_ALIGN * US_DMA_ALIGN;
        uint32_t hi = (at + n * US_MPEG_PACKET_BYTES + US_DMA_ALIGN - 1u) / US_DMA_ALIGN * US_DMA_ALIGN;
        hi = hi > ring->bytes ? ring->bytes : hi;
        us_sys_dma_to_device(ring, lo, hi - lo);
    }
    return n;
}

us_err_t us_mpeg_put(uint32_t packets, uint32_t *put) {
    US_ASSERT(s.made != US_MPEG_MADE_NONE);
    *put = 0;
    if (packets == 0u) {
        return US_OK;
    }
    const int32_t room = us_mpeg_port_ring_free();
    if (failed(room)) {
        return US_E_VIDEO_DECODE;
    }
    US_ASSERT(packets <= (uint32_t)room);
    const int32_t n = us_mpeg_port_put(packets, (uint32_t)room);
    if (failed(n)) {
        return US_E_VIDEO_DECODE;
    }
    *put = (uint32_t)n;
    return US_OK;
}

us_err_t us_mpeg_decode(const us_dma_buf_t *frame, bool *picture) {
    US_ASSERT(s.made == US_MPEG_MADE_ES && frame->ptr != NULL);
    US_ASSERT(frame->bytes >= s.setup.stride_px * 4u);
    *picture = false;
    const int32_t got = us_mpeg_port_au_get();
    if (got == US_MPEG_PORT_NO_DATA) {
        return US_OK;
    }
    if (failed(got) || failed(us_mpeg_port_decode(frame->ptr, s.setup.stride_px, picture))) {
        *picture = false;
        return US_E_VIDEO_DECODE;
    }
    if (*picture) { // the Media Engine wrote the frame by DMA: a CPU reader must see memory (INV-GPU-4)
        us_sys_dma_from_device(frame, 0, frame->bytes);
    }
    return US_OK;
}

void us_mpeg_close(void) {
    if (s.made == US_MPEG_MADE_NONE) {
        return;
    }
    us_mpeg_port_teardown(s.made);
    s.made = US_MPEG_MADE_NONE;
}

us_err_t us_mpeg_term(void) {
    us_mpeg_close();
    if (!s.ready) {
        return US_OK;
    }
    s.ready = false;
    return failed(us_mpeg_port_finish()) ? US_E_VIDEO_DECODE : US_OK;
}

int32_t us_mpeg_last_firmware_code(void) {
    return s.last_code;
}
