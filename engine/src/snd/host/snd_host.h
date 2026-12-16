// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The switches and records of snd's host implementation (snd/host/snd_host.c), for host tests and the host
// build's driver only: firmware calls made to fail, the end flags and envelopes a SAS would report, and what
// each call was asked to do. Not part of snd.h: nothing on the PSP has them, and no module includes this
// header.

#ifndef US_SND_HOST_H
#define US_SND_HOST_H

#include <stdbool.h>
#include <stdint.h>

#include "snd/snd.h"

// A firmware call the host can make fail, and the name of each call in the record of calls.
typedef enum us_snd_host_call_t {
    US_SND_HOST_SRC_RESERVE = 0,
    US_SND_HOST_SRC_OUTPUT = 1,
    US_SND_HOST_MP3_NEED_MEM = 2,
    US_SND_HOST_MP3_EDRAM_GET = 3,
    US_SND_HOST_MP3_INIT = 4,
    US_SND_HOST_MP3_EDRAM_RELEASE = 5,
    US_SND_HOST_MP3_DECODE = 6,
    US_SND_HOST_SAS_INIT = 7,
    US_SND_HOST_SAS_SET_VOICE = 8,
    US_SND_HOST_SAS_SET_PITCH = 9,
    US_SND_HOST_SAS_SET_VOLUME = 10,
    US_SND_HOST_SAS_SET_LINEAR = 11,
    US_SND_HOST_SAS_SET_RATES = 12,
    US_SND_HOST_SAS_SET_RELEASE = 13,
    US_SND_HOST_SAS_KEY_ON = 14,
    US_SND_HOST_SAS_KEY_OFF = 15,
    US_SND_HOST_SAS_ENVELOPE = 16,
    US_SND_HOST_SAS_MIX = 17,
    US_SND_HOST_SRC_RELEASE = 18,
    US_SND_HOST_CALLS = 19, // the number of calls above
} us_snd_host_call_t;

// The calls the record keeps, oldest first (later calls are counted, not kept).
#define US_SND_HOST_LOG 64u

// What a SAS voice was last asked to be.
typedef struct us_snd_host_voice_t {
    const void *adpcm; // the blocks set
    uint32_t bytes;    // their length
    bool loop;         // the loop flag set
    uint32_t left;     // the volume per side
    uint32_t right;
    uint32_t attack;   // the attack rate
    uint32_t release;  // the release rate
    uint32_t key_ons;  // key-ons
    uint32_t key_offs; // key-offs
} us_snd_host_voice_t;

// What the firmware was asked since the last us_snd_host_reset.
typedef struct us_snd_host_record_t {
    uint32_t calls;                          // every call that reached the platform, failed ones included
    us_snd_host_call_t log[US_SND_HOST_LOG]; // the first US_SND_HOST_LOG of them, in order
    const void *core;                        // the SAS core's state, as last initialised
    const void *last_ctx;                    // the context of the last MP3 call
    const void *last_frame;                  // the last decode's frame
    uint32_t last_frame_bytes;               // its length
    const void *last_pcm;                    // the last decode's output, or the last grain mixed or output
    uint32_t grain;                          // the SAS core's and the SRC channel's grain, as set
    uint32_t rate_hz;                        // their rate
    uint32_t sas_voices;                     // the SAS core's voices
    uint32_t outputs;                        // grains output
    uint32_t mixes;                          // grains mixed
    uint32_t decodes;                        // frames decoded
    uint32_t edram_held;                     // contexts holding Media Engine memory now
    uint32_t src_reserved;                   // 1 while the SRC channel is reserved
} us_snd_host_record_t;

// A model of the Media Engine's decode for a host test: the frame's bytes in, US_SND_MP3_PCM_BYTES of stereo
// samples out; `ctx` tells the decoders apart, `since_init` counts the decodes the context ran since it was last
// initialised (opened or reset), this one excluded (a decoder's bit reservoir holds only frames it decoded since).
// Returns the decode's firmware result: 0, or a negative code the decode then fails with.
typedef int32_t (*us_snd_host_decoder_t)(const void *ctx, const uint8_t *frame, uint32_t bytes, int16_t *pcm,
                                         uint32_t since_init);

// Puts every switch and record back to its boot state: nothing fails, no voice has ended, every envelope at
// 0, no call recorded, decodes write silence.
void us_snd_host_reset(void);

// Makes every decode the firmware does not fail write what `decoder` writes and return its result (NULL: silence
// again, every decode succeeds).
void us_snd_host_set_decoder(us_snd_host_decoder_t decoder);

// Makes `call` return the firmware code `code` (negative) from now on; 0 makes it succeed again.
void us_snd_host_fail(us_snd_host_call_t call, int32_t code);

// Limits the failure us_snd_host_fail set for `call` to its next `times` calls (0: no limit, the default);
// the calls after them succeed (a channel that refuses its release while its last grain plays).
void us_snd_host_fail_times(us_snd_host_call_t call, uint32_t times);

// Sets the end flags the SAS reports (bit v: voice v has ended).
void us_snd_host_set_ended(uint32_t flags);

// Turns the end-flag model on or off (off at boot and after us_snd_host_reset). On, the SAS reports the flags
// us_snd_host_set_ended set and those the model raises, as the PSP's SAS does (T-HW-REG's results; Check 3 item 13
// decides the key-off at once): a key-on clears its voice's flag; each mix advances every sounding voice by the SAS
// core's grain and raises the flag of one that ended in it: a voice keyed off once its release has fallen from full
// height to silence at its release rate as last set (a rate of US_SND_ENVELOPE_MAX: in its first sample; 0: never), a
// one-shot (its loop flag clear) once its blocks' samples are mixed, whichever comes first; a looping voice keyed on
// never ends by itself; an init of the core clears every voice and flag. A refused call changes nothing. Off, the
// flags are us_snd_host_set_ended's alone (the host tests that drive the mixer's end handling set them by hand); the
// host build's product path runs with it on (engine/tests/us_test_app.h).
void us_snd_host_model(bool on);

// Sets the envelope height the SAS reports for voice `voice`.
void us_snd_host_set_envelope(uint32_t voice, uint32_t height);

// The record of calls.
const us_snd_host_record_t *us_snd_host_record(void);

// What voice `voice` was last asked to be.
us_snd_host_voice_t us_snd_host_voice(uint32_t voice);

#endif // US_SND_HOST_H
