// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The single owner of the Media Engine's video API, sceMpeg (ADR-0010, C-MOD-2): the firmware modules and the
// library's init at boot, then one PSMF decoder at a time over memory its caller owns (the ring buffer and the
// decoder's memory: video's, in the shared media arena): the ring fed through the caller's callback, the AVC
// decoder writing RGBA 8888 pictures into the caller's frame buffers, the teardown. Every firmware result becomes
// us_err_t with the raw code kept (us_mpeg_last_firmware_code), which the caller logs beside ours (system.md
// section 6). Two implementations behind this header: mpeg/psp/ (the firmware) and mpeg/host/ (macOS: a model
// decoder the host tests drive, mpeg/host/mpeg_host.h); the logic both share is mpeg.c.

#ifndef US_MPEG_H
#define US_MPEG_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "mem/us_dma.h"

// A PSMF pack, the ring buffer's unit (analysis note A-7 section 3.2: the stream is whole 2048-byte packs).
#define US_MPEG_PACKET_BYTES 2048u
// The PSMF header before the stream (A-7 section 3.2).
#define US_MPEG_HEADER_BYTES 2048u

// The caller's ring feed: copies up to `packets` PSMF packets, the next ones of the stream, to `dst` (room for
// `packets` packets) and returns how many it copied (0: none staged now). Called from inside us_mpeg_put, on its
// thread; mpeg writes the copied range back for the firmware afterwards (C-MEM-2).
typedef uint32_t (*us_mpeg_feed_t)(void *ctx, uint8_t *dst, uint32_t packets);

// A decoder's memory and feed (us_mpeg_open).
typedef struct us_mpeg_setup_t {
    us_dma_buf_t ring;   // the ring buffer's memory: at least us_mpeg_ring_bytes(packets)
    uint32_t packets;    // the PSMF packets the ring holds
    us_dma_buf_t memory; // the decoder's own memory: at least us_mpeg_memory_bytes()
    uint32_t stride_px;  // pixels per row of the frame buffers it decodes into
    us_mpeg_feed_t feed; // the ring's feed
    void *ctx;           // passed to `feed`
} us_mpeg_setup_t;

// Where the stream lies in a PSMF file, as the firmware reads its header.
typedef struct us_mpeg_stream_t {
    uint32_t offset; // the stream's first byte from the file's start
    uint32_t size;   // its bytes: whole packets
} us_mpeg_stream_t;

// Loads the firmware modules the decoder needs (avcodec, mpegbase, through sys) and starts the library. A movie is
// never fatal (video.md section 3): when this fails the caller plays no movie and logs the error. Errors:
// US_E_MODULE_LOAD (sys's raw code kept here too), US_E_VIDEO_DECODE (the library's init; raw code kept). Boot, main,
// once (no decoder open, asserted).
US_THREADS(main)
US_MUST_CHECK us_err_t us_mpeg_init(void);

// The bytes the firmware's ring buffer of `packets` packets needs; 0 when it refuses (raw code kept) or before a
// successful us_mpeg_init. Main.
US_THREADS(main)
uint32_t us_mpeg_ring_bytes(uint32_t packets);

// The bytes the decoder's own memory needs; 0 when the firmware refuses (raw code kept) or before a successful
// us_mpeg_init. Main.
US_THREADS(main)
uint32_t us_mpeg_memory_bytes(void);

// Opens the decoder over `setup`'s memory (the ring, then the decoder in RGBA 8888 at stride_px, its video stream,
// its elementary-stream buffer and access unit) and reads the stream's place from `header`, the PSMF file's first
// US_MPEG_HEADER_BYTES, into `*out`. Both buffers belong to the firmware until us_mpeg_close; their sizes below the
// query's, a decoder already open or no us_mpeg_init are failed US_ASSERTs. Errors: US_E_VIDEO_DECODE (raw code
// kept); the decoder is then closed again. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_mpeg_open(const us_mpeg_setup_t *setup, const uint8_t *header, us_mpeg_stream_t *out);

// Whether a decoder is open. Main.
US_THREADS(main)
bool us_mpeg_is_open(void);

// The packets the open decoder's ring has room for now (0 on a firmware error, raw code kept). Main.
US_THREADS(main)
uint32_t us_mpeg_ring_free(void);

// Puts up to `packets` (at most us_mpeg_ring_free()) packets into the ring: the feed copies them, mpeg writes them
// back (C-MEM-2); `*put` the packets the ring took. Errors: US_E_VIDEO_DECODE (raw code kept). Main, open decoder.
US_THREADS(main)
US_MUST_CHECK us_err_t us_mpeg_put(uint32_t packets, uint32_t *put);

// Decodes the next access unit into `frame` (RGBA 8888 at the setup's stride; the picture's rows from its first
// byte), invalidated in the data cache afterwards so a CPU reader sees the Media Engine's pixels (INV-GPU-4).
// `*picture` is true when a picture landed, false when the ring holds no whole access unit yet (feed more; at the
// stream's end: no picture is left). Errors: US_E_VIDEO_DECODE (raw code kept). Main, open decoder.
US_THREADS(main)
US_MUST_CHECK us_err_t us_mpeg_decode(const us_dma_buf_t *frame, bool *picture);

// Closes the open decoder (nothing when none is): its buffers are the caller's again. Main.
US_THREADS(main)
void us_mpeg_close(void);

// Ends what us_mpeg_init started, for a program that unloads itself instead of exiting (a link run, which PSPLink's
// `ld` started; the runtime's own exit ends everything and never calls it): an open decoder closed, then the library's
// end (sceMpegFinish), before sys unloads the modules it lives in. Only what is held is released: before a successful
// us_mpeg_init, or a second time, it asks the firmware nothing. Errors: US_E_VIDEO_DECODE (raw code kept). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_mpeg_term(void);

// The raw result of the last firmware call mpeg judged a failure (0 when none): logged next to our code, never
// shown alone (system.md section 6). Main.
US_THREADS(main)
int32_t us_mpeg_last_firmware_code(void);

#endif // US_MPEG_H
