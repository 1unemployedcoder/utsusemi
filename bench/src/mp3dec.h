// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// MP3 decoding on the Media Engine, two ways:
//  - Mp3Codec/RawStream: sceAudiocodec frame by frame. We pick the frames, so a loop can
//    jump to any sample: seek to the frame holding it, decode `prime` frames before it to
//    rebuild the decoder state, drop the samples in front of it.
//  - Mp3Lib: the sceMp3 library (streaming, whole-stream loops only, 2 handles).
#ifndef BENCH_MP3DEC_H
#define BENCH_MP3DEC_H

#include <stdint.h>

#include <pspkerneltypes.h>
#include <pspmp3.h>

#include "avmath.h"

#define MP3_SPF 1152

// sceAudiocodec context: the fields at word 6..10 are input pointer, input bytes, output
// pointer, output bytes, input bytes again (as PMPlayer Advance's audiodecoder.c sets
// them). Allocate with memalign(64, sizeof(Mp3Codec)) or statically.
typedef struct {
    unsigned long ctx[65] __attribute__((aligned(64)));
    uint8_t in[2048] __attribute__((aligned(64)));
    int16_t out[MP3_SPF * 2] __attribute__((aligned(64)));
    int edram;
    int inited;
    int stage; // which call failed in mp3c_open: 1 CheckNeedMem, 2 GetEDRAM, 3 Init
} Mp3Codec;

// 0 on success, else the failing call's return code (c->stage says which call).
int mp3c_open(Mp3Codec *c);
// Decodes one frame into c->out; returns MP3_SPF or a negative error code.
int mp3c_decode(Mp3Codec *c, const uint8_t *frame, int bytes);
void mp3c_close(Mp3Codec *c);
// Reinitialises the decoder state of an open context (sceAudiocodecInit again).
int mp3c_reset(Mp3Codec *c);

// Positions are on the decoded timeline: decoded sample i is source sample i - delay,
// delay = LAME encoder delay + MP3_DECODER_DELAY.
typedef struct {
    Mp3Codec *c;
    const uint8_t *data;
    const Mp3Index *ix;
    int prime;          // frames decoded and dropped before a seek target's frame
    int reset_on_seek;  // also reinitialise the decoder on every seek
    int64_t loop_start; // decoded index to jump to at loop_end
    int64_t loop_end;   // <= 0: no loop, play to the end
    int64_t pos;        // decoded index of the next sample raw_read returns
    int next_frame;
    int pcm_len, pcm_pos; // samples available in c->out / consumed
    int seeks;
    int decode_errors;
    int first_error;
    int ended;
    uint32_t max_seek_us; // longest seek (priming included)
} RawStream;

void raw_init(RawStream *s, Mp3Codec *c, const uint8_t *data, const Mp3Index *ix, int prime);
int raw_seek(RawStream *s, int64_t target);
// Fills dst with up to frames stereo frames; returns the count (less only at the end of
// a non-looping stream).
int raw_read(RawStream *s, int16_t *dst, int frames);

typedef struct {
    SceMp3InitArg arg;
    SceInt32 handle;
    const uint8_t *data;
    uint32_t size;
    uint8_t buf[16 * 1024] __attribute__((aligned(64)));
    int16_t pcm[MP3_SPF * 2 * 2] __attribute__((aligned(64)));
    int feeds;
    int first_error;
} Mp3Lib;

// sceMp3InitResource must have been called. Stream = data[start, end). loops: -1 forever,
// 0 play once. Returns the handle (>= 0) or the failing call's error code.
int mp3lib_open(Mp3Lib *m, const uint8_t *data, uint32_t size, uint32_t start, uint32_t end, int loops);
// Next decoded block: returns stereo frames (0 at the end) or a negative error; *pcm points
// into the library's PCM buffer.
int mp3lib_decode(Mp3Lib *m, int16_t **pcm);
void mp3lib_close(Mp3Lib *m);

#endif
