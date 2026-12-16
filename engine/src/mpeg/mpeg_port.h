// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// mpeg's private seam between the logic both platforms share (mpeg.c) and the platform: every function here but
// us_mpeg_fed is implemented twice, by mpeg/psp/mpeg_psp.c on the firmware (one firmware call each, the firmware's
// structures kept there) and by mpeg/host/mpeg_host.c on macOS. Results are the firmware's raw codes (negative: an
// error); mpeg.c turns them into us_err_t and keeps the last failing one. Not a public header: only mpeg includes it.

#ifndef US_MPEG_PORT_H
#define US_MPEG_PORT_H

#include "mpeg/mpeg.h"

// The firmware's code for "no whole access unit in the ring" (bench/src/videotest.c path A, Stage 0; provenance.md
// section 1, the mpeg row): not an error.
#define US_MPEG_PORT_NO_DATA ((int32_t)0x80618001u)

// How far us_mpeg_open came: what the teardown undoes, in the reverse order.
typedef enum us_mpeg_made_t {
    US_MPEG_MADE_NONE = 0,    // closed
    US_MPEG_MADE_RING = 1,    // the ring
    US_MPEG_MADE_DECODER = 2, // and the decoder
    US_MPEG_MADE_STREAM = 3,  // and the video stream
    US_MPEG_MADE_ES = 4,      // and the elementary-stream buffer (the access unit needs nothing undone)
} us_mpeg_made_t;

// Starts the library (sceMpegInit); its result code.
US_THREADS(main)
int32_t us_mpeg_port_init(void);

// Ends the library (sceMpegFinish); its result code (0 where the firmware gives none).
US_THREADS(main)
int32_t us_mpeg_port_finish(void);

// The memory a ring of `packets` packets needs, or a negative code.
US_THREADS(main)
int32_t us_mpeg_port_ring_query(uint32_t packets);

// The memory the decoder needs, or a negative code.
US_THREADS(main)
int32_t us_mpeg_port_memory_query(void);

// Builds the ring over `bytes` at `mem` for `packets` packets, its feed us_mpeg_fed; its result code.
US_THREADS(main)
int32_t us_mpeg_port_ring_construct(uint32_t packets, void *mem, uint32_t bytes);

// Creates the decoder over `bytes` at `mem` on the ring, decoding at `stride_px`; its result code.
US_THREADS(main)
int32_t us_mpeg_port_create(void *mem, uint32_t bytes, uint32_t stride_px);

// Sets the decoder's output to RGBA 8888; its result code.
US_THREADS(main)
int32_t us_mpeg_port_decode_mode(void);

// Registers the video stream; 0, or a negative code when the firmware gives none.
US_THREADS(main)
int32_t us_mpeg_port_register(void);

// Takes the elementary-stream buffer; 0, or a negative code when the firmware gives none.
US_THREADS(main)
int32_t us_mpeg_port_es_take(void);

// Initialises the access unit over the elementary-stream buffer; its result code.
US_THREADS(main)
int32_t us_mpeg_port_au_init(void);

// Reads the stream's offset and size from the PSMF header at `header`; the first failing result code, or 0.
US_THREADS(main)
int32_t us_mpeg_port_stream(const uint8_t *header, uint32_t *offset, uint32_t *size);

// The ring's free packets, or a negative code.
US_THREADS(main)
int32_t us_mpeg_port_ring_free(void);

// Puts up to `packets` packets into the ring of `free_packets` free ones (the feed runs inside); the packets taken,
// or a negative code.
US_THREADS(main)
int32_t us_mpeg_port_put(uint32_t packets, uint32_t free_packets);

// Takes the next whole access unit from the ring; 0, US_MPEG_PORT_NO_DATA, or another negative code.
US_THREADS(main)
int32_t us_mpeg_port_au_get(void);

// Decodes the access unit taken last into `frame` at `stride_px`; its result code, `*picture` set when a picture
// landed.
US_THREADS(main)
int32_t us_mpeg_port_decode(void *frame, uint32_t stride_px, bool *picture);

// The teardown in the firmware's order: the elementary-stream buffer, the stream, the decoder, the ring; every step
// only for what was made (`made`, at least US_MPEG_MADE_RING).
US_THREADS(main)
void us_mpeg_port_teardown(us_mpeg_made_t made);

// The feed the firmware's ring calls inside us_mpeg_port_put (mpeg.c): `packets` packets to `dst`; the count copied.
US_THREADS(main)
uint32_t us_mpeg_fed(uint8_t *dst, uint32_t packets);

#endif // US_MPEG_PORT_H
