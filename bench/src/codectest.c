// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// sceAudiocodec MP3: how many decoders the engine can really run at once (EBOOTs
// subahibi_audio and subahibi_check2).
//
// Real use is N streams, each decoded from its first frame, frame after frame, interleaved in
// one thread. So: every stream (4 different files) is first decoded alone in a fresh context
// and the CRC of each decoded frame kept as the reference; then 3 contexts, then 4, are opened
// and decode their streams round-robin from frame 0 for CODEC_FRAMES frames; every frame must
// be bit-identical to the reference (a context that shared state with another, or a decoder
// the firmware did not really give, shows up as a mismatch or an error). Separately: how many
// contexts open at all (opened until the firmware refuses, never decoded, all closed again).
//
// The first version of this test (results 2026-11-28) opened contexts until ME EDRAM ran out
// (29; the 30th failed with 0x807f0003 in sceAudiocodecGetEDRAM) and then decoded frame 10
// "cold" in each: an MP3 frame's main data may start in earlier frames (bit reservoir), so a
// decoder that never saw them fails on the PSP whatever the context count; PPSSPP's decoder
// tolerated it. Decoding from frame 0, as a player does, is the meaningful check.
#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include <pspkernel.h>

#include "avmath.h"
#include "bench.h"
#include "media.h"
#include "mp3dec.h"

#define CODEC_FILES    4
#define CODEC_FRAMES   50
#define CODEC_MAX_OPEN 32
#define CODEC_IX_CAP   512

typedef struct {
    Blob blob;
    Mp3Index ix;
    uint32_t off[CODEC_IX_CAP];
    uint16_t size[CODEC_IX_CAP];
    int frames; // frames used: min(CODEC_FRAMES, frames in the file)
    uint32_t ref_crc[CODEC_FRAMES];
    int ok;
} CodecStream;

static CodecStream g_cs[CODEC_FILES];
static const char *const CODEC_KEYS[CODEC_FILES] = {"bgm_a.file", "bgm_b.file", "loop.file", "mp3loop.file"};

static uint32_t out_crc(const Mp3Codec *c) {
    return crc32_buf(c->out, sizeof(c->out));
}

// Loads and indexes the streams; 0 if all are usable.
static int codec_load(const Params *P) {
    int all = 1;
    for (int i = 0; i < CODEC_FILES; i++) {
        CodecStream *s = &g_cs[i];
        memset(s, 0, sizeof(*s));
        if (media_load_param(P, CODEC_KEYS[i], &s->blob) != 0) {
            all = 0;
            continue;
        }
        s->ix.offset = s->off;
        s->ix.size = s->size;
        s->ix.cap = CODEC_IX_CAP;
        const int rc = mp3_index_build(&s->ix, s->blob.data, s->blob.size);
        if (rc != 0) {
            char k[64];
            snprintf(k, sizeof(k), "%s.index_rc", CODEC_KEYS[i]);
            res_int(k, rc);
            all = 0;
            continue;
        }
        s->frames = s->ix.count < CODEC_FRAMES ? s->ix.count : CODEC_FRAMES;
        s->ok = s->frames > 0;
        all &= s->ok;
    }
    return all ? 0 : -1;
}

static void codec_free(void) {
    for (int i = 0; i < CODEC_FILES; i++) {
        media_free(&g_cs[i].blob);
    }
}

static int decode_frame(Mp3Codec *c, const CodecStream *s, int f) {
    return mp3c_decode(c, s->blob.data + s->ix.offset[f], s->ix.size[f]);
}

// Single-context reference: each stream alone in a fresh context, from frame 0.
static int codec_reference(Mp3Codec *c) {
    int errors = 0, first = 0;
    for (int i = 0; i < CODEC_FILES; i++) {
        CodecStream *s = &g_cs[i];
        const int orc = mp3c_open(c);
        if (orc != 0) {
            res_hex("reference.open_rc", (uint32_t)orc);
            return -1;
        }
        for (int f = 0; f < s->frames; f++) {
            const int rc = decode_frame(c, s, f);
            if (rc < 0 && errors++ == 0) {
                first = rc;
            }
            s->ref_crc[f] = out_crc(c);
        }
        mp3c_close(c);
    }
    res_int("reference.decode_errors", errors);
    res_hex("reference.first_error", (uint32_t)first);
    return errors == 0 ? 0 : -1;
}

// n contexts, stream i % CODEC_FILES each, round-robin from frame 0. Returns 1 if every
// context opened and every frame matched its reference.
static int codec_concurrent(int n, Mp3Codec **c) {
    char k[64];
    int opened = 0, open_rc = 0, open_stage = 0;
    for (int i = 0; i < n; i++) {
        open_rc = mp3c_open(c[i]);
        if (open_rc != 0) {
            open_stage = c[i]->stage;
            break;
        }
        opened++;
    }
    snprintf(k, sizeof(k), "n%d.opened", n);
    res_int(k, opened);
    snprintf(k, sizeof(k), "n%d.open_rc", n);
    res_hex(k, (uint32_t)open_rc);
    if (opened < n) {
        snprintf(k, sizeof(k), "n%d.open_stage", n);
        res_int(k, open_stage); // 1 CheckNeedMem, 2 GetEDRAM, 3 Init
    }
    int errors = 0, first_error = 0, mismatched = 0, first_ctx = -1, first_frame = -1, decoded = 0;
    uint32_t round_us_max = 0;
    for (int f = 0; f < CODEC_FRAMES && opened == n; f++) {
        const uint64_t t0 = now_us();
        for (int i = 0; i < n; i++) {
            const CodecStream *s = &g_cs[i % CODEC_FILES];
            if (f >= s->frames) {
                continue;
            }
            const int rc = decode_frame(c[i], s, f);
            decoded++;
            if (rc < 0) {
                if (errors++ == 0) {
                    first_error = rc;
                }
            }
            if (out_crc(c[i]) != s->ref_crc[f]) {
                if (mismatched++ == 0) {
                    first_ctx = i;
                    first_frame = f;
                }
            }
        }
        const uint32_t us = (uint32_t)(now_us() - t0);
        round_us_max = us > round_us_max ? us : round_us_max;
        if ((f & 15) == 0) {
            exit_checkpoint();
        }
    }
    for (int i = 0; i < opened; i++) {
        mp3c_close(c[i]);
    }
    snprintf(k, sizeof(k), "n%d.frames_decoded", n);
    res_int(k, decoded);
    snprintf(k, sizeof(k), "n%d.decode_errors", n);
    res_int(k, errors);
    snprintf(k, sizeof(k), "n%d.first_error", n);
    res_hex(k, (uint32_t)first_error);
    snprintf(k, sizeof(k), "n%d.mismatched_frames", n);
    res_int(k, mismatched);
    snprintf(k, sizeof(k), "n%d.first_mismatch_ctx", n);
    res_int(k, first_ctx);
    snprintf(k, sizeof(k), "n%d.first_mismatch_frame", n);
    res_int(k, first_frame);
    // One frame of every stream, back to back: the decode budget per 26 ms of audio.
    snprintf(k, sizeof(k), "n%d.round_us_max", n);
    res_int(k, round_us_max);
    return opened == n && errors == 0 && mismatched == 0 && decoded > 0;
}

// How many contexts open at once (no decoding).
static void codec_max_open(Mp3Codec **c) {
    int n = 0, rc = 0, stage = 0;
    for (int i = 0; i < CODEC_MAX_OPEN; i++) {
        rc = mp3c_open(c[i]);
        if (rc != 0) {
            stage = c[i]->stage;
            break;
        }
        n++;
    }
    for (int i = 0; i < n; i++) {
        mp3c_close(c[i]);
    }
    res_int("max_open", n);
    res_int("max_open_tried", CODEC_MAX_OPEN);
    res_int("max_open_limit_reached", rc != 0);
    res_hex("max_open_fail_rc", (uint32_t)rc);
    res_int("max_open_fail_stage", stage);
}

void codec_test(void) {
    char saved[96];
    res_prefix_save(saved, sizeof(saved));
    res_prefix("audio.codec.");
    ui_status("sceAudiocodec: 3 and 4 MP3 decoders at once");
    res_int("frames_per_stream", CODEC_FRAMES);
    res_int("streams", CODEC_FILES);
    const Params *P = media_params();
    Mp3Codec *c[CODEC_MAX_OPEN] = {0};
    int have = 0;
    for (; have < CODEC_MAX_OPEN; have++) {
        c[have] = (Mp3Codec *)memalign(64, sizeof(Mp3Codec));
        if (!c[have]) {
            break;
        }
    }
    bc_stage("audio.codec.load");
    const int lrc = P && have == CODEC_MAX_OPEN ? codec_load(P) : -1;
    res_int("media_ok", lrc == 0);
    if (lrc != 0) {
        res_str("status", "failed: media or memory");
        res_verdict("three_concurrent", 0, "3 MP3 decoders at once");
    } else {
        bc_stage("audio.codec.reference");
        const int ref_ok = codec_reference(c[0]) == 0;
        bc_stage("audio.codec.n3");
        const int ok3 = ref_ok && codec_concurrent(3, c);
        res_verdict("three_concurrent", ok3, "3 MP3 decoders at once");
        bc_stage("audio.codec.n4");
        const int ok4 = ref_ok && codec_concurrent(4, c);
        res_int("four_concurrent", ok4); // headroom, recorded; the design needs 3
        bc_stage("audio.codec.max_open");
        codec_max_open(c);
    }
    for (int i = 0; i < have; i++) {
        free(c[i]);
    }
    codec_free();
    res_flush();
    res_prefix("%s", saved);
}
