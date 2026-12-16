// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What the host tests of the module audio share (test_audio.c, test_audio_clip.c): every test runs in a child
// process on a fresh snd and audio (the mixer's state is the audio thread's alone, so no test resets it), with
// synthetic clips, synthetic streams in a synthetic package the test writes (us_test_pack.h) and reads through
// the real io, pack and loader (pumped before every grain, a budget of loader steps per grain when a test holds
// it back), and a model of the MP3 decoder. The model writes, for decoded sample d of a stream of decoder delay
// D, the stream's sample d - D as a value that names it (sample_value), and garbage for the two frames after a
// jump in the frame order, as a decoder that has not primed would: a mix that drops the wrong samples shows
// them. Like the PSP's decoder it refuses a frame whose bit reservoir it does not hold (bench/src/codectest.c: a
// frame decoded "cold" fails on the PSP, PPSSPP's decoder tolerates it): frame k may reach back into the
// mp3_priming_frames frames before it, so it fails while fewer of them were decoded since the decoder's last init
// (open or reset) than precede it (the worst case: both priming frames of a seek refused).

#ifndef AUDIO_FIXTURE_H
#define AUDIO_FIXTURE_H

#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>

#include "audio/audio.h"
#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "io/host/io_host.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "pack/pack.h"
#include "snd/host/snd_host.h"
#include "snd/snd.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_pack.h"

#define GRAIN       US_BUDGET_AUDIO_GRAIN_SAMPLES
#define SPF         US_SND_MP3_SAMPLES
#define FRAME_BYTES US_BUDGET_AUDIO_MP3_FRAME_BYTES
#define EVERY       US_FORMATS_ASSET_STREAM_INDEX_EVERY_FRAMES
#define GARBAGE     ((int16_t)-1) // what the model writes for a frame it has not primed for
#define BEFORE      ((int16_t)-2) // what it writes for the decoder's delay, before the stream's first sample
#define COLD        (-0x7E)       // its result for a frame decoded without its bit reservoir (a test's code)
#define STREAMS_MAX 6u
#define ASSET_BYTES (2u << 20u) // the synthetic streams' bytes

typedef struct fixture_t {
    US_ALIGNED(64) uint8_t snd_arena[US_BUDGET_SND_BYTES];
    US_ALIGNED(64) uint8_t audio_arena[US_BUDGET_AUDIO_BYTES + (64u << 10u)]; // the host's wider commands
    US_ALIGNED(64) uint8_t region[2u * 1048576u];                             // the clips' test buffers
    US_ALIGNED(64) uint8_t pack_arena[64u << 10u];
    uint8_t assets[ASSET_BYTES];
    us_test_asset_t stream[STREAMS_MAX];
    us_test_asset_t voice[STREAMS_MAX];
    uint32_t voices;
    uint32_t assets_used;
    us_mem_arena_t bufs;
    uint32_t streams;
    bool booted;         // the package is written and the loader runs
    uint32_t pump_steps; // loader steps before each grain (UINT32_MAX: until it has nothing to do)
    char dir[256];
    uint32_t delay;       // the model's decoder delay
    int16_t constant;     // nonzero: the model writes this for every sample instead
    uint32_t advance_us;  // the model advances the host clock by this per decode
    const void *ctx[8];   // the decoders the model has seen
    uint32_t prev[8];     // each one's last frame
    uint32_t garbage[8];  // frames it still writes garbage for
    uint32_t size_errors; // frames whose length was not the index's
    uint32_t decodes;
    uint32_t cold; // frames it refused for want of their bit reservoir
} fixture_t;

static fixture_t s_fx;

// The value the model writes for a stream's sample s: never 0, GARBAGE or BEFORE.
static inline int16_t sample_value(uint32_t s) {
    return (int16_t)((s & 0x3FFFu) + 1u);
}

static inline bool padded(uint32_t k) {
    return k % 3u == 1u;
}

static inline void put32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8u);
    p[2] = (uint8_t)(v >> 16u);
    p[3] = (uint8_t)(v >> 24u);
}

static inline uint32_t get32(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8u | (uint32_t)p[2] << 16u | (uint32_t)p[3] << 24u;
}

static inline int32_t model_decode(const void *ctx, const uint8_t *frame, uint32_t bytes, int16_t *pcm,
                                   uint32_t since_init) {
    uint32_t d = 0;
    while (d < 8u && s_fx.ctx[d] != NULL && s_fx.ctx[d] != ctx) {
        d++;
    }
    if (d == 8u) {
        return 0;
    }
    if (s_fx.ctx[d] == NULL) {
        s_fx.ctx[d] = ctx;
        s_fx.prev[d] = UINT32_MAX;
    }
    const uint32_t k = get32(frame);
    s_fx.size_errors += bytes == FRAME_BYTES + (padded(k) ? 1u : 0u) ? 0u : 1u;
    if (k == 0u) {
        s_fx.garbage[d] = 0; // frame 0 needs no history
    } else if (k != s_fx.prev[d] + 1u) {
        s_fx.garbage[d] = US_BUDGET_AUDIO_MP3_PRIMING_FRAMES;
    }
    s_fx.prev[d] = k;
    for (uint32_t i = 0; i < SPF; i++) {
        const uint32_t at = k * SPF + i;
        int16_t v = at < s_fx.delay ? BEFORE : sample_value(at - s_fx.delay);
        v = s_fx.garbage[d] != 0u ? GARBAGE : v;
        v = s_fx.constant != 0 ? s_fx.constant : v;
        pcm[(size_t)2u * i] = v;
        pcm[(size_t)2u * i + 1u] = v;
    }
    s_fx.garbage[d] -= s_fx.garbage[d] != 0u ? 1u : 0u;
    s_fx.decodes++;
    us_sys_host_advance_us(s_fx.advance_us);
    const uint32_t reach = k < US_BUDGET_AUDIO_MP3_PRIMING_FRAMES ? k : US_BUDGET_AUDIO_MP3_PRIMING_FRAMES;
    s_fx.cold += since_init < reach ? 1u : 0u;
    return since_init < reach ? COLD : 0;
}

// A synthetic stream asset (formats asset.stream: the header, the index from byte 48, the frames from the next
// sector) of `frames` frames (frame k: its number in its first 4 bytes; every third one padded), of `total`
// samples after the model's delay, looping over [loop_start, loop_end) unless loop_start is UINT32_MAX, at `rate`;
// its number among the package's music assets (made before fx_boot writes the package).
static inline uint32_t make_stream_at(uint32_t frames, uint32_t total, uint32_t loop_start, uint32_t loop_end,
                                      uint32_t rate) {
    US_TEST_CHECK(s_fx.streams < STREAMS_MAX && !s_fx.booted);
    uint8_t *m = s_fx.assets + s_fx.assets_used;
    const uint32_t groups = (frames + EVERY - 1u) / EVERY;
    const uint32_t data = us_test_round(48u + 4u * groups + (frames + 7u) / 8u, US_TEST_SECTOR);
    put32(m + 0, rate);
    m[4] = 2;
    put32(m + 8, frames);
    put32(m + 12, s_fx.delay);
    put32(m + 16, total);
    put32(m + 20, loop_start);
    put32(m + 24, loop_start == UINT32_MAX ? 0u : loop_end);
    put32(m + 28, 48u);
    put32(m + 32, data);
    uint32_t bytes = 0;
    for (uint32_t k = 0; k < frames; k++) {
        if (k % EVERY == 0u) {
            put32(m + 48u + (size_t)4u * (k / EVERY), bytes);
        }
        if (padded(k)) {
            m[48u + (size_t)4u * groups + k / 8u] |= (uint8_t)(1u << (k % 8u));
        }
        put32(m + data + bytes, k);
        bytes += FRAME_BYTES + (padded(k) ? 1u : 0u);
    }
    US_TEST_CHECK(s_fx.assets_used + data + bytes <= ASSET_BYTES);
    s_fx.stream[s_fx.streams] = (us_test_asset_t){m, data + bytes, 0};
    s_fx.assets_used += us_test_round(data + bytes, 64u);
    return s_fx.streams++;
}

static inline uint32_t make_stream(uint32_t frames, uint32_t total, uint32_t loop_start, uint32_t loop_end) {
    return make_stream_at(frames, total, loop_start, loop_end, US_BUDGET_AUDIO_MIX_RATE_HZ);
}

// The byte of voice v's block bytes at i (a voice's blocks name it).
static inline uint8_t voice_byte(uint32_t v, uint32_t i) {
    return (uint8_t)(v * 41u + i * 3u + (i >> 9u));
}

// A synthetic voice clip asset (formats asset.clip: the header, then `blocks` blocks of voice_byte); its number among
// the package's voice assets (made before fx_boot writes the package).
static inline uint32_t make_voice(uint32_t blocks) {
    US_TEST_CHECK(s_fx.voices < STREAMS_MAX && !s_fx.booted);
    uint8_t *m = s_fx.assets + s_fx.assets_used;
    const uint32_t v = s_fx.voices;
    for (uint32_t i = 0; i < 32u; i++) {
        m[i] = 0;
    }
    put32(m + 0, US_BUDGET_AUDIO_MIX_RATE_HZ);
    put32(m + 4, blocks);
    put32(m + 8, UINT32_MAX);
    m[14] = 1;
    put32(m + 24, (blocks * 16u + 63u) / 64u);
    for (uint32_t i = 0; i < blocks * 16u; i++) {
        m[32u + i] = voice_byte(v, i);
    }
    s_fx.voice[v] = (us_test_asset_t){m, 32u + blocks * 16u, (blocks * 16u + 63u) / 64u};
    s_fx.assets_used += us_test_round(32u + blocks * 16u, 64u);
    return s_fx.voices++;
}

// Writes the package of the streams and voices made and starts io, pack and the loader on it.
static inline void fx_boot(void) {
    us_test_package_t pkg = {0};
    us_test_fill(pkg.id, 0x33, sizeof pkg.id);
    pkg.assets[US_ASSET_CLASS_MUSIC] = s_fx.stream;
    pkg.count[US_ASSET_CLASS_MUSIC] = s_fx.streams;
    pkg.assets[US_ASSET_CLASS_VOICE] = s_fx.voice;
    pkg.count[US_ASSET_CLASS_VOICE] = s_fx.voices;
    US_TEST_CHECK(us_test_tmpdir(s_fx.dir, sizeof s_fx.dir, "audio") && us_test_package_write(s_fx.dir, &pkg));
    us_io_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_fx.pack_arena, sizeof s_fx.pack_arena);
    char root[300];
    us_test_join(root, sizeof root, s_fx.dir, "/");
    US_TEST_CHECK(us_pack_init(&a, root) == US_OK && us_loader_init(&a) == US_OK);
    s_fx.booted = true;
}

// Stream `i` to play from sample `start`.
static inline us_audio_sound_t stream_sound(uint32_t i, uint32_t start) {
    us_audio_sound_t snd = {0};
    snd.asset = US_PACK_ID(US_ASSET_CLASS_MUSIC, i);
    snd.stream = true;
    US_TEST_CHECK(us_pack_locate(snd.asset, &snd.mp3.asset) == US_OK);
    snd.mp3.start_sample = start;
    return snd;
}

// A synthetic mono clip of `blocks` blocks, or a stereo one, in the clip region; `loop` says it loops.
static inline us_audio_sound_t make_clip(uint32_t blocks, bool stereo, bool loop) {
    us_audio_sound_t snd = {0};
    us_dma_buf_t l = {NULL, 0};
    us_dma_buf_t r = {NULL, 0};
    const uint32_t bytes = blocks * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES;
    US_TEST_CHECK(us_audio_clip_alloc(bytes, &l));
    if (stereo) {
        US_TEST_CHECK(us_audio_clip_alloc(bytes, &r));
    }
    snd.asset = 0x2000u;
    snd.clip = (us_audio_clip_t){.left = l, .right = r, .blocks = blocks, .loop = loop};
    return snd;
}

// Lets the loader read (s_fx.pump_steps steps at most) what the streams asked for.
static inline void pump(void) {
    for (uint32_t n = 0; s_fx.booted && n < s_fx.pump_steps && us_loader_step(); n++) {
    }
}

// Runs one grain after the loader's reads and copies its output's left channel into out[0 .. GRAIN) (NULL:
// dropped).
static inline void grain(int16_t *out) {
    pump();
    us_audio_grain();
    const int16_t *pcm = us_snd_host_record()->last_pcm;
    for (uint32_t i = 0; out != NULL && i < GRAIN; i++) {
        out[i] = pcm[(size_t)2u * i];
    }
}

// Runs fn() in a child process on a fresh snd and audio; a failed check there fails the parent's run, and so does a
// child that runs past US_TEST_CHILD_SECONDS (us_test.h).
static inline void isolated(void (*fn)(void)) {
    (void)fflush(stdout);
    const pid_t pid = fork();
    if (pid == 0) {
        us_test_child_bound(US_TEST_CHILD_SECONDS);
        s_test_failures = 0; // the child counts its own
        us_snd_host_reset();
        us_sys_host_reset();
        us_snd_host_set_decoder(model_decode);
        s_fx.delay = 1105u;
        s_fx.pump_steps = UINT32_MAX;
        us_mem_arena_init(&s_fx.bufs, s_fx.region, sizeof s_fx.region);
        us_mem_arena_t a;
        us_mem_arena_init(&a, s_fx.snd_arena, sizeof s_fx.snd_arena);
        US_TEST_CHECK(us_snd_init(&a) == US_OK);
        us_mem_arena_init(&a, s_fx.audio_arena, sizeof s_fx.audio_arena);
        US_TEST_CHECK(us_audio_init(&a) == US_OK);
        fn();
        (void)fflush(stdout);
        (void)kill(getpid(), s_test_failures == 0 ? SIGUSR1 : SIGUSR2); // its verdict, with no exit call
    }
    int status = 0;
    US_TEST_CHECK(pid > 0 && waitpid(pid, &status, 0) == pid);
    (void)us_test_child_timed_out(status, "isolated");
    US_TEST_CHECK(WIFSIGNALED(status) && WTERMSIG(status) == SIGUSR1);
}

#endif // AUDIO_FIXTURE_H
