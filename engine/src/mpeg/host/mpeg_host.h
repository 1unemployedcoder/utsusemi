// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The switches and records of mpeg's host implementation (mpeg/host/mpeg_host.c), for host tests and the host
// build's driver only: a model of the decoder (a ring of packets, every `au_packets` packets one access unit whose
// picture carries the access unit's first word), firmware calls made to fail, and what each call was asked to do.
// Not part of mpeg.h: nothing on the PSP has them, and no module includes this header.

#ifndef US_MPEG_HOST_H
#define US_MPEG_HOST_H

#include <stdbool.h>
#include <stdint.h>

#include "mpeg/mpeg.h"

// A firmware call the host can make fail.
typedef enum us_mpeg_host_call_t {
    US_MPEG_HOST_INIT = 0,
    US_MPEG_HOST_RING_QUERY = 1,
    US_MPEG_HOST_MEMORY_QUERY = 2,
    US_MPEG_HOST_RING_CONSTRUCT = 3,
    US_MPEG_HOST_CREATE = 4,
    US_MPEG_HOST_DECODE_MODE = 5,
    US_MPEG_HOST_REGISTER = 6,
    US_MPEG_HOST_ES_TAKE = 7,
    US_MPEG_HOST_AU_INIT = 8,
    US_MPEG_HOST_STREAM = 9,
    US_MPEG_HOST_RING_FREE = 10,
    US_MPEG_HOST_PUT = 11,
    US_MPEG_HOST_AU_GET = 12,
    US_MPEG_HOST_DECODE = 13,
    US_MPEG_HOST_FINISH = 14, // the library's end (us_mpeg_term)
    US_MPEG_HOST_CALLS = 15,  // the number of calls above
} us_mpeg_host_call_t;

// What the firmware was asked since the last us_mpeg_host_reset.
typedef struct us_mpeg_host_record_t {
    uint32_t calls[US_MPEG_HOST_CALLS]; // each call that reached the platform, failed ones included
    uint32_t opens;                     // decoders created
    uint32_t teardowns;                 // teardowns, and how far the last one undid
    uint32_t last_teardown;             // its us_mpeg_open stage (mpeg_port.h us_mpeg_made_t)
    uint32_t packets_in;                // packets the feed copied into the ring
    uint32_t pictures;                  // pictures decoded
    uint32_t stride_px;                 // the decoder's stride
    const void *last_frame;             // the frame the last picture was written to
} us_mpeg_host_record_t;

// Puts every switch and record back to its boot state: nothing fails, one packet per access unit, no decoder, the
// library not started.
void us_mpeg_host_reset(void);

// Makes `call` return the firmware code `code` (negative) from now on; 0 makes it succeed again.
void us_mpeg_host_fail(us_mpeg_host_call_t call, int32_t code);

// Makes every `packets` packets of the stream one access unit (at least one).
void us_mpeg_host_au_packets(uint32_t packets);

// The code a call on a decoder that slept fails with (us_mpeg_host_sleep).
#define US_MPEG_HOST_LOST_CODE ((int32_t)0x806101FEu)

// The PSP slept: the open decoder's state is lost with the Media Engine's, so every call on it (the ring's room, a
// put, an access unit, a decode) fails with US_MPEG_HOST_LOST_CODE until a decoder is created again (the
// teardown still runs).
void us_mpeg_host_sleep(void);

// The record of calls.
const us_mpeg_host_record_t *us_mpeg_host_record(void);

// The packets in the model's ring now.
uint32_t us_mpeg_host_ring_filled(void);

#endif // US_MPEG_HOST_H
