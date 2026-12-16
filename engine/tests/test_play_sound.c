// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the session's sounds (play_sound.c, the sound side of play_assets.c and play_media.c; C-TEST-1,
// synthetic data only, G-DATA-1): a hand-assembled session over the real pack, loader, cache, VM, play and mixer
// (us_test_play.h, us_test_sound.h) with synthetic clips (a voice, a stereo SE, a looping music clip, each block
// naming its asset) and a stream. Every play finds its clip resident, read from its PRELOAD into the clip region or
// the loop pool, and the SAS reads exactly the clip's blocks (INV-IO-1's runtime half); a PRELOAD of a clip a play
// holds keeps its buffer, a looping clip's plays share one buffer, a release lets its load go, the stream reads
// itself; the allocations and frees run in the order of the ops (the plan ir.mixer simulates), and a session's end
// gives every buffer back. A session without one PRELOAD finds that clip missing at its play: a residency stall,
// counted (diag US_DIAG_CLIP_MISSES), the clocks held, the play then sounding its data.

#include <string.h>

#include "audio/audio.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "play/play_int.h"
#include "play/play_sound_int.h"
#include "us_test_pack.h"
#include "us_test_play.h"
#include "us_test_sound.h"

enum { CODE_MAX = 256, OPS_MAX = 64, CLIPS = 6, HUGE_BLOCKS = 65500 }; // a loop the loop pool holds alone

// The synthetic sounds: voice 0 and 1 (mono), the SE's left and right channels, a looping music clip; a stream.
enum { V0 = 0, V1 = 1, SE_L = 2, SE_R = 3, LOOP = 4, BIG = 5 };

static uint32_t s_code[CODE_MAX];
static uint32_t s_words;
static uint8_t s_clip_bytes[CLIPS][US_TEST_SECTOR * 8u];
static us_test_asset_t s_voice[3];
static us_test_asset_t s_se[2];
static us_test_asset_t s_music[3];
static uint8_t s_huge[32u + HUGE_BLOCKS * 16u];
static uint8_t s_stream[US_TEST_SECTOR * 10u];
static uint64_t s_ends[OPS_MAX];
static uint32_t s_ops;
static uint32_t s_muted = UINT32_MAX; // the character the voice_muted hook mutes (UINT32_MAX: none)
static uint32_t s_heard[CLIPS];       // key-ons whose buffer held exactly that clip's blocks
static uint32_t s_wrong;              // key-ons whose buffer held no clip's blocks
static uint32_t s_ons[US_BUDGET_SND_SAS_VOICES];
static const void *s_at[CLIPS]; // where each clip's last key-on read from

static void emit(uint32_t code, const uint32_t *operands, uint32_t n) {
    s_code[s_words++] = code | n << 8u;
    for (uint32_t i = 0; i < n; i++) {
        s_code[s_words++] = operands[i];
    }
}

#define OP(code, ...) emit((code), (const uint32_t[]){__VA_ARGS__}, (uint32_t)(sizeof((uint32_t[]){__VA_ARGS__}) / 4u))

static void record(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx, (void)unit, (void)pc, (void)op, (void)start_us;
    if (s_ops < OPS_MAX) {
        s_ends[s_ops++] = end_us;
    }
}

// The blocks of clip k: every byte names the clip and its place.
static uint8_t clip_byte(uint32_t k, uint32_t i) {
    return (uint8_t)(k * 37u + i * 5u + (i >> 7u));
}

static const uint32_t BLOCKS[CLIPS] = {300, 160, 200, 200, 120, 300};

// A clip asset (formats asset.clip: the 32-byte header, then its blocks) of clip k, its partner `partner`.
static us_test_asset_t make_clip(uint32_t k, bool loop, uint32_t partner) {
    uint8_t *b = s_clip_bytes[k];
    const uint32_t blocks = BLOCKS[k];
    const uint32_t granules = (blocks * 16u + 63u) / 64u;
    us_test_fill(b, 0, 32);
    us_test_put32(b + 0, US_BUDGET_AUDIO_MIX_RATE_HZ);
    us_test_put32(b + 4, blocks);
    us_test_put32(b + 8, loop ? 10u : UINT32_MAX);
    b[14] = 1;
    us_test_put32(b + 16, (uint32_t)(((uint64_t)blocks * 28u * 1000000u + 44099u) / 44100u)); // duration_us
    us_test_put32(b + 20, partner);
    us_test_put32(b + 24, granules);
    for (uint32_t i = 0; i < blocks * 16u; i++) {
        b[32u + i] = clip_byte(k, i);
    }
    return (us_test_asset_t){b, 32u + blocks * 16u, granules};
}

// A stream asset (formats asset.stream) of 40 frames, its frames' first bytes 0xA5.
static us_test_asset_t make_stream(void) {
    uint8_t *m = s_stream;
    const uint32_t frames = 40;
    us_test_fill(m, 0, sizeof s_stream);
    us_test_put32(m + 0, US_BUDGET_AUDIO_MIX_RATE_HZ);
    m[4] = 2;
    us_test_put32(m + 8, frames);
    us_test_put32(m + 12, 1105);
    us_test_put32(m + 16, frames * 1152u - 2000u);
    us_test_put32(m + 20, UINT32_MAX);
    us_test_put32(m + 28, 48);
    us_test_put32(m + 32, US_TEST_SECTOR);
    us_test_put32(m + 48, 0); // one group of 32 frames from offset 0, another from 32 frames on; no padding
    us_test_put32(m + 52, 32u * US_BUDGET_AUDIO_MP3_FRAME_BYTES);
    for (uint32_t k = 0; k < frames; k++) {
        m[US_TEST_SECTOR + k * US_BUDGET_AUDIO_MP3_FRAME_BYTES] = 0xA5;
        m[US_TEST_SECTOR + k * US_BUDGET_AUDIO_MP3_FRAME_BYTES + 1u] = (uint8_t)k;
    }
    return (us_test_asset_t){m, US_TEST_SECTOR + frames * US_BUDGET_AUDIO_MP3_FRAME_BYTES, 0};
}

static uint32_t id(uint32_t cls, uint32_t index) {
    return US_PACK_ID(cls, index);
}

// app's voice_muted hook as the config gives it: the voices of character s_muted are muted.
static bool muted(void *ctx, uint32_t character) {
    (void)ctx;
    return character == s_muted;
}

// The package's sound assets: voices V0, V1 and BIG (voice 0, 1, 2), the stereo SE (se 0 its left, se 1 its right),
// the looping clip (music 0) and the stream (music 1).
static bool package(void) {
    s_voice[0] = make_clip(V0, false, 0);
    s_voice[1] = make_clip(V1, false, 0);
    s_voice[2] = make_clip(BIG, false, 0);
    s_se[0] = make_clip(SE_L, false, id(US_ASSET_CLASS_SE, 1));
    s_se[1] = make_clip(SE_R, false, 0);
    s_music[0] = make_clip(LOOP, true, 0);
    s_music[1] = make_stream();
    us_test_fill(s_huge, 0, sizeof s_huge); // music 2: a loop of HUGE_BLOCKS blocks
    us_test_put32(s_huge + 0, US_BUDGET_AUDIO_MIX_RATE_HZ);
    us_test_put32(s_huge + 4, HUGE_BLOCKS);
    us_test_put32(s_huge + 8, 0);
    s_huge[14] = 1;
    us_test_put32(s_huge + 24, HUGE_BLOCKS * 16u / 64u);
    s_music[2] = (us_test_asset_t){s_huge, sizeof s_huge, HUGE_BLOCKS * 16u / 64u};
    us_test_package_t pkg = {0};
    pkg.assets[US_ASSET_CLASS_VOICE] = s_voice;
    pkg.count[US_ASSET_CLASS_VOICE] = 3;
    pkg.assets[US_ASSET_CLASS_SE] = s_se;
    pkg.count[US_ASSET_CLASS_SE] = 2;
    pkg.assets[US_ASSET_CLASS_MUSIC] = s_music;
    pkg.count[US_ASSET_CLASS_MUSIC] = 3;
    const us_play_hooks_t hooks = {.trace = record, .voice_muted = muted};
    return pt_package(s_code, s_words, &pkg, &hooks);
}

// Every voice keyed on since the last look: whose blocks its buffer holds.
static void listen(void) {
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        const us_snd_host_voice_t hv = us_snd_host_voice(v);
        if (hv.key_ons == s_ons[v]) {
            continue;
        }
        s_ons[v] = hv.key_ons;
        uint32_t who = CLIPS;
        for (uint32_t k = 0; k < CLIPS && who == CLIPS; k++) {
            bool same = hv.bytes == BLOCKS[k] * 16u;
            for (uint32_t i = 0; same && i < hv.bytes; i++) {
                same = ((const uint8_t *)hv.adpcm)[i] == clip_byte(k, i);
            }
            who = same ? k : who;
        }
        if (who == CLIPS) {
            s_wrong++;
        } else {
            s_heard[who]++;
            s_at[who] = hv.adpcm;
        }
    }
}

static uint32_t s_first_frame; // the first stream frame decoded since it was reset

static int32_t stream_frames(const void *ctx, const uint8_t *frame, uint32_t bytes, int16_t *pcm, uint32_t since_init) {
    (void)ctx, (void)bytes, (void)since_init;
    s_first_frame = s_first_frame == UINT32_MAX && frame[0] == 0xA5 ? frame[1] : s_first_frame;
    for (uint32_t i = 0; i < 2u * US_SND_MP3_SAMPLES; i++) {
        pcm[i] = frame[0] == 0xA5 ? 100 : -1;
    }
    return 0;
}

// Runs the session in auto mode to its end, listening to every voice keyed on.
static void run(void) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    s_ops = 0;
    for (uint32_t k = 0; k < CLIPS; k++) {
        s_heard[k] = 0;
        s_at[k] = NULL;
    }
    s_wrong = 0;
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        s_ons[v] = 0;
    }
    us_snd_host_set_decoder(stream_frames);
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    for (uint32_t f = 0; f < 600u && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(pt_frame((us_play_input_t){.auto_toggle = f == 0u}, true) == US_OK);
        listen();
    }
    US_TEST_CHECK(us_play_ended(&s_pt_play));
}

// The session: PRELOADs ahead of every clip's play (pinned until it), a keep, a shared loop, a release, a stream.
static void session(bool preload_se) {
    const uint32_t pin = US_PRELOAD_FLAGS_PIN_UNTIL_USED;
    s_words = 0;
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 0), 400, pin);
    if (preload_se) {
        OP(US_OP_PRELOAD, id(US_ASSET_CLASS_SE, 0), 400, pin);
    }
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_MUSIC, 0), 400, pin);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_VOICE_PLAY, 0, id(US_ASSET_CLASS_VOICE, 0), 256, 0);
    OP(US_OP_MUS_PLAY, 8, id(US_ASSET_CLASS_MUSIC, 0), 200, 0);
    OP(US_OP_SE_PLAY, 1, id(US_ASSET_CLASS_SE, 0), 256, 0, 0);
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 0), 300, pin); // voice 0 plays: its buffer is kept for the next
    OP(US_OP_VOICE_WAIT, 0, 0);
    OP(US_OP_VOICE_PLAY, 0, id(US_ASSET_CLASS_VOICE, 0), 256, 0);
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 1), 300, pin);
    OP(US_OP_WAIT, 50, 0);
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 1), 0, US_PRELOAD_FLAGS_RELEASE); // its use never comes
    OP(US_OP_MUS_PLAY, 9, id(US_ASSET_CLASS_MUSIC, 0), 256, 0);                  // shares the loop's buffer
    OP(US_OP_MUS_PLAY, 0, id(US_ASSET_CLASS_MUSIC, 1), 256, 0);                  // the stream reads itself
    OP(US_OP_VOICE_WAIT, 0, 0);
    OP(US_OP_WAIT, 300, 0);
    OP(US_OP_MUS_STOP, 8, 0, 0, 0);
    OP(US_OP_MUS_STOP, 9, 100, 0, 0);
    OP(US_OP_SE_WAIT, 1, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
}

// Lets the session's sounds go (a new session) and runs frames until the mixer and the journal are done: every
// buffer is given back and the whole clip region is free again.
static void let_everything_go(void) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    us_play_sound_session(&s_pt_play);
    for (uint32_t f = 0; f < 10u; f++) {
        us_test_sound_grain();
        US_TEST_CHECK(us_play_assets_step(&s_pt_play) == US_OK);
    }
    const us_play_sound_stats_t st = us_play_sound_stats(&s_pt_play);
    US_TEST_CHECK(st.frees == st.loads && st.resident == 0u);
    us_dma_buf_t all;
    US_TEST_CHECK(us_audio_clip_alloc(US_BUDGET_AUDIO_CLIP_REGION_BYTES, &all));
    us_audio_clip_free(&all);
    US_TEST_CHECK(us_audio_loop_alloc(US_BUDGET_AUDIO_LOOP_POOL_BYTES, &all));
    us_audio_loop_free(&all);
    (void)config;
}

// Starts the session of the package just written, applies the audio section `rec`, and runs frames: the loop
// keyed on at level 200 (its SAS volume) and the stream decoding from the frame the seek to `pos` begins at.
static void run_restore(const uint8_t *rec, uint32_t bytes, uint32_t pos) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        s_ons[v] = 0;
    }
    s_heard[LOOP] = 0;
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    us_serial_t r;
    us_serial_reader(&r, rec, bytes);
    US_TEST_CHECK(us_play_audio_load(&r, true, &s_pt_play) == US_OK);
    us_snd_host_set_decoder(stream_frames);
    s_first_frame = UINT32_MAX;
    for (uint32_t f = 0; f < 12u; f++) {
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
        listen();
    }
    US_TEST_CHECK(s_heard[LOOP] == 1u);
    bool level = false;
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        level = level || (us_snd_host_voice(v).adpcm == s_at[LOOP] && us_snd_host_voice(v).left == 3200u);
    }
    US_TEST_CHECK(level);
    US_TEST_CHECK(s_first_frame == (pos + 1105u) / 1152u - US_BUDGET_AUDIO_MP3_PRIMING_FRAMES);
}

// INV-IO-1 (the runtime's half): every play finds its clip resident, and the SAS reads exactly its blocks; the keep,
// the shared loop and the release follow the plan; the stream decodes its own frames.
static void every_play_finds_its_data(void) {
    session(true);
    run();
    const us_play_sound_stats_t st = us_play_sound_stats(&s_pt_play);
    if (st.misses != 0u) {
        (void)printf("every play finds its data: %u plays found their clip not resident\n", st.misses);
    }
    US_TEST_CHECK(st.misses == 0u && us_diag_counter(US_DIAG_CLIP_MISSES) == 0u);
    US_TEST_CHECK(s_wrong == 0u && s_heard[V0] == 2u && s_heard[SE_L] == 1u && s_heard[SE_R] == 1u);
    US_TEST_CHECK(s_heard[LOOP] == 2u && s_heard[V1] == 0u); // two plays of the loop, one buffer
    US_TEST_CHECK(st.loads == 4u); // voice 0 once (the second play took the kept buffer), the SE, the loop, voice 1
    US_TEST_CHECK(us_snd_host_record()->decodes != 0u);
    let_everything_go();
}

// A seeded missing preload: the SE's play finds its clip missing, a residency stall counted once with the clocks
// held (every op ends when it did with the PRELOAD), and the play sounds its blocks once they land.
static void a_missing_preload_stalls(void) {
    session(true);
    run();
    uint64_t want[OPS_MAX] = {0};
    const uint32_t n = s_ops;
    for (uint32_t i = 0; i < n; i++) {
        want[i] = s_ends[i];
    }
    session(false);
    const uint32_t misses = us_diag_counter(US_DIAG_CLIP_MISSES);
    run();
    US_TEST_CHECK(us_play_sound_stats(&s_pt_play).misses == 1u && us_diag_counter(US_DIAG_CLIP_MISSES) == misses + 1u);
    US_TEST_CHECK(s_ops + 1u == n && s_heard[SE_L] == 1u && s_heard[SE_R] == 1u && s_wrong == 0u);
    bool same = s_ends[0] == want[0];
    for (uint32_t i = 1; i + 1u < n; i++) {
        same = same && s_ends[i] == want[i + 1u]; // the run without the SE's PRELOAD (op 1): one op less
    }
    US_TEST_CHECK(same);
    let_everything_go();
}

// The plan's order: a buffer let go (VOICE_STOP) before a PRELOAD of a clip of its size in the same step is given
// back first, once the mixer no longer reads it, so the first fit puts the new clip where the old one was (the
// order of ir.mixer's simulation), however late the voice's end flag comes.
static void frees_before_later_allocations(void) {
    const uint32_t pin = US_PRELOAD_FLAGS_PIN_UNTIL_USED;
    s_words = 0;
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 0), 100, pin);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_VOICE_PLAY, 0, id(US_ASSET_CLASS_VOICE, 0), 256, 0);
    OP(US_OP_WAIT, 50, 0);
    OP(US_OP_VOICE_STOP, 0);
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 2), 100, pin); // the same blocks as voice 0
    OP(US_OP_WAIT, 100, 0); // the voice's end flag, then the new clip's header and blocks: a few frames
    OP(US_OP_VOICE_PLAY, 1, id(US_ASSET_CLASS_VOICE, 2), 256, 0);
    OP(US_OP_WAIT, 50, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run();
    US_TEST_CHECK(s_heard[V0] == 1u && s_heard[BIG] == 1u && s_at[BIG] == s_at[V0]);
    US_TEST_CHECK(us_play_sound_stats(&s_pt_play).misses == 0u);
    let_everything_go();
}

// Ruling LR-97: a one-shot played again while an earlier play of it still sounds shares that play's buffer (as a loop's
// plays do, its users counted), on another channel and on its own channel: no load of its own, no clip miss; the
// PRELOAD the plan puts after the first play (a keep) reads nothing, and the buffer goes once its last play has ended.
static void a_replayed_one_shot_shares_its_buffer(void) {
    const uint32_t pin = US_PRELOAD_FLAGS_PIN_UNTIL_USED;
    s_words = 0;
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 0), 100, pin);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_VOICE_PLAY, 0, id(US_ASSET_CLASS_VOICE, 0), 256, 0);
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 0), 50, pin); // the plan's keep: the play holds the buffer
    OP(US_OP_WAIT, 50, 0);                                   // the first play still sounds
    OP(US_OP_VOICE_PLAY, 1, id(US_ASSET_CLASS_VOICE, 0), 256, 0);
    OP(US_OP_WAIT, 50, 0);
    OP(US_OP_VOICE_PLAY, 1, id(US_ASSET_CLASS_VOICE, 0), 256, 0); // again on its own channel, replacing itself
    OP(US_OP_VOICE_WAIT, 1, 0);
    OP(US_OP_VOICE_WAIT, 0, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    const uint32_t misses = us_diag_counter(US_DIAG_CLIP_MISSES);
    run();
    const us_play_sound_stats_t st = us_play_sound_stats(&s_pt_play);
    US_TEST_CHECK(st.misses == 0u && us_diag_counter(US_DIAG_CLIP_MISSES) == misses); // no play waits for a load
    US_TEST_CHECK(st.loads == 1u && s_heard[V0] == 3u && s_wrong == 0u);              // one load, three plays of it
    let_everything_go();
}

// The save's audio section (formats save.game audio): written at a session's wait, read back (a damaged count is
// refused), and applied to a new session, whose first steps restore the music: the looping clip keyed on again at
// its level, the stream from its sample position on the session's clock (its first frame decoded is the seek's).
static void save_and_restore(void) {
    s_pt_keys[0] = 0x1111u;
    s_pt_key_ids[0] = id(US_ASSET_CLASS_MUSIC, 0);
    s_pt_keys[1] = 0x2222u;
    s_pt_key_ids[1] = id(US_ASSET_CLASS_MUSIC, 1);
    s_pt_key_count = 2;
    s_words = 0;
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_MUSIC, 0), 100, US_PRELOAD_FLAGS_PIN_UNTIL_USED);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_MUS_PLAY, 8, id(US_ASSET_CLASS_MUSIC, 0), 200, 0);
    OP(US_OP_MUS_PLAY, 0, id(US_ASSET_CLASS_MUSIC, 1), 256, 0);
    OP(US_OP_MUS_VOLUME, 0, 100, 2000);
    OP(US_OP_WAIT, 1000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    while (us_vm_vblank_us(&s_pt_play.vm) < 600000u && !us_play_ended(&s_pt_play)) {
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
    }
    static uint8_t rec[512];
    us_serial_t w;
    us_serial_writer(&w, rec, sizeof rec);
    us_play_audio_save(&w, &s_pt_play);
    US_TEST_CHECK(us_serial_status(&w) == US_OK);
    const int64_t now = (int64_t)us_vm_vblank_us(&s_pt_play.vm);
    const uint32_t pos = (uint32_t)((now - 100000) * 44100 / 1000000);
    us_serial_t r;
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_serial_get_u32(&r) == US_LIMIT_MUSIC_CHANNELS && us_serial_get_u64(&r) == 0x2222u);
    const uint32_t volume = us_serial_get_u16(&r);
    const uint32_t want = (uint32_t)(256 - 156 * (now - 100000) / 2000000);
    US_TEST_CHECK(volume + 1u >= want && volume <= want + 1u && us_serial_get_u16(&r) == 100u);
    const uint32_t left = us_serial_get_u32(&r);
    US_TEST_CHECK(left == (uint32_t)((2100000 - now) / 1000) && us_serial_get_u32(&r) == pos);
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_play_audio_load(&r, false, &s_pt_play) == US_OK);
    rec[0] = 13; // another channel count: refused
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_play_audio_load(&r, false, &s_pt_play) == US_E_SAVE_CORRUPT);
    rec[0] = US_LIMIT_MUSIC_CHANNELS;
    s_words = 0; // the resumed session: the same unit's keys, nothing of its own playing
    OP(US_OP_WAIT, 500, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run_restore(rec, w.pos, pos);
}

// A play whose clip finds no room on the first fit (none on the plan) sounds nothing, and what its channel played
// stops as a replacement would: the loop's voice is keyed off and its buffer goes back, so nothing waits on it.
static void no_room_stops_the_replaced_sound(void) {
    s_words = 0;
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_MUSIC, 0), 100, US_PRELOAD_FLAGS_PIN_UNTIL_USED);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_MUS_PLAY, 8, id(US_ASSET_CLASS_MUSIC, 0), 256, 0);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_MUS_PLAY, 8, id(US_ASSET_CLASS_MUSIC, 2), 256, 0); // the pool holds the small loop: no room
    OP(US_OP_WAIT, 200, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run();
    const us_play_sound_stats_t st = us_play_sound_stats(&s_pt_play);
    US_TEST_CHECK(s_heard[LOOP] == 1u && st.no_room == 1u);
    bool off = false;
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        off = off || (us_snd_host_voice(v).adpcm == s_at[LOOP] && us_snd_host_voice(v).key_offs == 1u);
    }
    US_TEST_CHECK(off && st.frees == 2u); // the small loop's buffer and the huge one's entry
}

// VOICE_PLAY's doc: a voice whose character the config mutes is not played (as in skip mode), the other sounds are.
static void a_muted_character_plays_no_voice(void) {
    s_muted = 0; // the session's VOICE_PLAYs name character 0
    session(true);
    run();
    US_TEST_CHECK(s_wrong == 0u && s_heard[V0] == 0u && s_heard[SE_L] == 1u && s_heard[LOOP] == 2u);
    s_muted = UINT32_MAX;
    let_everything_go();
}

// The line's voice a save names (formats save.game audio) at virtual time `at_us` of the session just packaged: the
// section's last two words are the voice's key and the timer.
static uint64_t saved_voice_at(uint64_t at_us) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    while (us_vm_vblank_us(&s_pt_play.vm) < at_us && !us_play_ended(&s_pt_play)) {
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
    }
    static uint8_t rec[512];
    us_serial_t w;
    us_serial_writer(&w, rec, sizeof rec);
    us_play_audio_save(&w, &s_pt_play);
    US_TEST_CHECK(us_serial_status(&w) == US_OK && w.pos >= 16u);
    us_serial_t r;
    us_serial_reader(&r, rec + w.pos - 16u, 16u);
    return us_serial_get_u64(&r);
}

// Rulings LR-45, LR-74: a muted character's VOICE_PLAY plays no voice and clears its channel in the session's ledger,
// as skip mode's does (an earlier line's voice is not this line's): a VOICE_WAIT on the channel ends at once though
// the earlier voice still sounds, and a save then names no line voice (the earlier one plays on and is not restarted
// at a load, and no key table names it: ir.saves); before the muted line the save names the earlier voice.
static void a_muted_line_clears_its_channel(void) {
    s_pt_keys[0] = 0x3333u;
    s_pt_key_ids[0] = id(US_ASSET_CLASS_VOICE, 0);
    s_pt_key_count = 1;
    s_muted = 0; // character 0's voices are muted
    s_words = 0;
    OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 0), 100, US_PRELOAD_FLAGS_PIN_UNTIL_USED);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_VOICE_PLAY, 0, id(US_ASSET_CLASS_VOICE, 0), 256, 1); // voice 0 (190 ms), character 1: played
    OP(US_OP_WAIT, 50, 0);
    OP(US_OP_VOICE_PLAY, 0, id(US_ASSET_CLASS_VOICE, 1), 256, 0); // character 0: muted
    OP(US_OP_WAIT, 40, 0);
    OP(US_OP_VOICE_WAIT, 0, 0);
    OP(US_OP_WAIT, 50, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run();
    US_TEST_CHECK(s_ops >= 7u && s_heard[V0] == 1u && s_heard[V1] == 0u);
    if (s_ends[6] != s_ends[5]) {
        (void)printf("a muted line clears its channel: VOICE_WAIT waited %llu us for the earlier line's voice\n",
                     (unsigned long long)(s_ends[6] - s_ends[5]));
    }
    US_TEST_CHECK(s_ends[6] == s_ends[5]);
    let_everything_go();
    US_TEST_CHECK(saved_voice_at(120000u) == 0x3333u); // voice 0 is the line's
    let_everything_go();
    const uint64_t key = saved_voice_at(170000u);
    const us_play_snd_t *snd = s_pt_play.snd;
    US_TEST_CHECK(snd->chan[us_play_snd_chan(US_AUDIO_VOICE, 0)].asset == id(US_ASSET_CLASS_VOICE, 0)); // it sounds
    if (key != 0u) {
        (void)printf("a muted line clears its channel: the save names the earlier line's voice %llx\n",
                     (unsigned long long)key);
    }
    US_TEST_CHECK(key == 0u);
    let_everything_go();
    s_muted = UINT32_MAX;
    s_pt_key_count = 0;
}

// Ruling LR-286 (c) (the copy's voice stop, a99abe5292620a89:287-305): a line's click wait that ends while a voice
// still sounds stops it where the config's voice stop is on; off (the copy's first boot) the voice plays on to its end.
// A wait of another op (a WAIT) stops nothing either way.
static void a_line_s_end_stops_its_voice_only_with_voice_stop(void) {
    for (uint32_t on = 0; on < 2u; on++) {
        s_words = 0;
        OP(US_OP_PRELOAD, id(US_ASSET_CLASS_VOICE, 0), 100, US_PRELOAD_FLAGS_PIN_UNTIL_USED);
        OP(US_OP_WAIT, 100, 0);
        OP(US_OP_VOICE_PLAY, 0, id(US_ASSET_CLASS_VOICE, 0), 256, 1); // voice 0: 190 ms
        OP(US_OP_WAIT, 400, 0);
        emit(US_OP_END, NULL, 0);
        US_TEST_CHECK(package());
        const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true, .voice_stop = on != 0u};
        US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
        const uint32_t ci = us_play_snd_chan(US_AUDIO_VOICE, 0);
        const us_play_snd_t *snd = s_pt_play.snd;
        for (uint32_t f = 0; f < 600u && snd->chan[ci].asset == 0u; f++) {
            US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
        }
        US_TEST_CHECK(snd->chan[ci].asset == id(US_ASSET_CLASS_VOICE, 0) && "the voice sounds");
        const int64_t now = snd->chan[ci].end - 50000; // 50 ms before the voice's end
        const us_op_t wait = {.code = US_OP_WAIT};
        us_play_sound_done(&s_pt_play, &wait, now);
        US_TEST_CHECK(snd->chan[ci].asset != 0u && "a WAIT's end stops no voice");
        const us_op_t msg = {.code = US_OP_MSG, .u.msg = {.flags = US_MSG_FLAGS_WAIT}};
        us_play_sound_done(&s_pt_play, &msg, now);
        US_TEST_CHECK((snd->chan[ci].asset == 0u) == (on != 0u) && "a line's end stops its voice with voice stop on");
        let_everything_go();
    }
}

int main(void) {
    every_play_finds_its_data();
    a_line_s_end_stops_its_voice_only_with_voice_stop();
    a_muted_character_plays_no_voice();
    a_muted_line_clears_its_channel();
    a_missing_preload_stalls();
    frees_before_later_allocations();
    a_replayed_one_shot_shares_its_buffer();
    save_and_restore();
    no_room_stops_the_replaced_sound();
    return us_test_result("test_play_sound");
}
