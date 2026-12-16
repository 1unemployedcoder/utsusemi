// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the VAG block layout (byte 0 filter and shift, byte 1 the loop flags, 28 four-bit samples low
// nibble first) of converter/src/utsusemi/psp/vag.py; an MPEG-1 Layer III frame of 128 kbit/s at 44.1 kHz is
// 417 bytes, one more with the padding bit (ISO/IEC 11172-3); the synthetic media of tools/gen_media.py.
// The PPSSPP smoke of snd (the Makefile beside this file, target smoke): the module on the firmware's calls, run
// on the main thread. It plays a synthetic SAS tone (a one-shot clip of one sine period per ADPCM block)
// and checks its pitch, its level and its end flag; fades a looping clip in and out with the envelope and
// checks the heights; decodes the first frames of the synthetic tone bgm_a.mp3 on every decoder, after a
// reset and after a resume, checks the decoded tone (period, level, both channels equal) and that every
// decode of a frame is the same to the bit; and plays the decoded frames on the SRC channel; then runs the mixer over
// the synthetic package beside the EBOOT (mixer.c: a stream through the loader, a clip, the replay, a resume). Writes
// sndsmoke.txt beside its EBOOT in engine/tests/psp/run.sh's format: key=value lines, each check pass or fail,
// ending with sndsmoke.done=1.
// PPSSPP is the firmware's stand-in for the calls and their results, not for audio timing or the data
// cache (T-HW-REG runs those on the PSP).

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <pspkernel.h>

#include "base/base.h"
#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "mem/mem.h"
#include "mixer.h"
#include "snd/snd.h"
#include "sys/sys.h"

PSP_MODULE_INFO("sndsmoke", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_HEAP_SIZE_KB(256);

#define GRAIN      US_BUDGET_AUDIO_GRAIN_SAMPLES
#define DECODERS   US_BUDGET_AUDIO_STREAM_DECODERS_MAX
#define BLOCK      28u          // samples per ADPCM block
#define TONE_BLKS  315u         // the one-shot tone: 8820 samples, 0.2 s
#define LOOP_BLKS  10u          // the looping clip
#define FADE       2048u        // the fade-in and fade-out, in samples: two grains
#define TONE_PEAK  (7 * 2048)   // the clips' largest sample: nibble 7 at shift 1
#define FRAMES     24u          // MP3 frames decoded per pass
#define FILE_MAX   65536u       // the bytes of bgm_a.mp3 read
#define WORK_BYTES (512u << 10) // the smoke's own buffers
#define PATH_LEN   256

enum { FLAG_LOOP_END = 1, FLAG_REPEAT = 2, FLAG_LOOP_START = 4 };

static struct {
    FILE *out;
    char dir[PATH_LEN];
    us_mem_arena_t work;
    us_dma_buf_t grain;
    int failures;
} s;

static void put(const char *key, long v) {
    if (s.out != NULL) {
        (void)fprintf(s.out, "snd.%s=%ld\n", key, v);
        (void)fflush(s.out);
    }
}

static int check(const char *key, int ok) {
    if (s.out != NULL) {
        (void)fprintf(s.out, "snd.%s=%s\n", key, ok ? "pass" : "fail");
        (void)fflush(s.out);
    }
    s.failures += ok ? 0 : 1;
    return ok;
}

static void finish(void) {
    put("failures", s.failures);
    if (s.out != NULL) {
        (void)fprintf(s.out, "sndsmoke.done=1\n");
    }
    if (s.out != NULL) {
        (void)fclose(s.out);
    }
    us_sys_exit();
}

// A failed US_ASSERT: recorded, then the run ends (the runner fails on the line).
static void on_panic(const us_panic_t *p) {
    if (s.out != NULL) {
        (void)fprintf(s.out, "sndsmoke.panic=%s:%lu %s\n", p->file, (unsigned long)p->line, us_err_name(p->err));
        (void)fclose(s.out);
    }
    us_sys_exit();
}

// Opens `name` in the EBOOT's folder; NULL when it cannot.
static FILE *open_in_dir(const char *name, const char *mode) {
    char path[PATH_LEN];
    const int n = snprintf(path, sizeof path, "%s/%s", s.dir, name);
    return n > 0 && (size_t)n < sizeof path ? fopen(path, mode) : NULL;
}

static us_dma_buf_t take(uint32_t bytes) {
    us_dma_buf_t b = {NULL, 0};
    US_ASSERT(us_mem_arena_take_dma(&s.work, bytes, &b) == US_OK);
    return b;
}

// ---- the SAS tone and the envelope -----------------------------------------------------------------

// One sine period per block, filter 0 and shift 1: a sample is its nibble times 2048.
static us_dma_buf_t tone_clip(uint32_t blocks, int loop) {
    const us_dma_buf_t b = take(blocks * 16u);
    uint8_t *p = b.ptr;
    for (uint32_t k = 0; k < blocks; k++, p += 16) {
        const int last = k + 1u == blocks;
        p[0] = 1u; // filter 0, shift 1
        p[1] = (uint8_t)(loop ? FLAG_REPEAT | (k == 0u ? FLAG_LOOP_START : 0) | (last ? FLAG_LOOP_END : 0)
                              : (last ? FLAG_LOOP_END : 0));
        for (uint32_t i = 0; i < BLOCK; i++) {
            const int32_t sn = us_base_sin((uint32_t)(((uint64_t)i << 32) / BLOCK));
            const int32_t n = (7 * sn + (sn >= 0 ? 32768 : -32768)) / 65536; // round(7 sin)
            const uint8_t nib = (uint8_t)((uint32_t)n & 0xFu);
            p[2u + i / 2u] = (uint8_t)((i % 2u) != 0u ? p[2u + i / 2u] | (uint8_t)(nib << 4) : nib);
        }
    }
    return b;
}

// Mixes one grain of the voices into s.grain over a constant `dc` (the mixer's streams), makes it readable,
// and plays it.
static int mix_grain_over(int16_t dc) {
    int16_t *x = s.grain.ptr;
    for (uint32_t i = 0; i < 2u * GRAIN; i++) {
        x[i] = dc;
    }
    int ok = us_snd_sas_mix(&s.grain, 0) == US_OK;
    // the SAS may have written the grain through the cache or by DMA: written back, then dropped, it reads
    // as memory holds it (the caller analyses it after the output)
    us_sys_dma_to_device(&s.grain, 0, s.grain.bytes);
    us_sys_dma_from_device(&s.grain, 0, s.grain.bytes);
    return us_snd_out_write(&s.grain, 0) == US_OK && ok;
}

static int mix_grain(void) {
    return mix_grain_over(0);
}

// The sum over n stereo frames of channel 0 times itself `lag` frames later.
static int64_t corr(const int16_t *x, uint32_t n, uint32_t lag) {
    int64_t sum = 0;
    for (uint32_t i = 0; i + lag < n; i++) {
        sum += (int64_t)x[2u * i] * x[2u * (i + lag)];
    }
    return sum;
}

static int32_t abs32(int32_t v) {
    return v < 0 ? -v : v;
}

// The largest magnitude of channel 0 over n stereo frames; the largest difference of the channels into
// `*lr_diff` if that is larger than what it holds.
static int32_t peak(const int16_t *x, uint32_t n, int32_t *lr_diff) {
    int32_t pk = 0;
    for (uint32_t i = 0; i < n; i++) {
        const int32_t l = x[2u * i];
        const int32_t d = abs32(l - x[2u * i + 1u]);
        pk = abs32(l) > pk ? abs32(l) : pk;
        *lr_diff = d > *lr_diff ? d : *lr_diff;
    }
    return pk;
}

// A tone of `period` frames: the frames `period` apart agree and those half a period apart are opposite.
static int is_tone(const int16_t *x, uint32_t n, uint32_t period) {
    const int64_t e = corr(x, n, 0);
    const int64_t c1 = corr(x, n, period);
    const int64_t ch = corr(x, n, period / 2u);
    return e > 0 && c1 * 10 > e * 9 && ch * 10 < -e * 9;
}

static void test_tone(void) {
    const us_dma_buf_t clip = tone_clip(TONE_BLKS, 0);
    const us_snd_voice_t v = {clip, clip.bytes, false, US_SND_VOLUME_MAX, US_SND_VOLUME_MAX, 0};
    check("tone.start", us_snd_voice_start(0, &v) == US_OK);
    const uint32_t end_grain = TONE_BLKS * BLOCK / GRAIN; // the grain the clip's last sample falls in
    int mixed = 1, tone = 1, sounding = 1;
    int32_t pk = 0, lr = 0;
    uint32_t ended_at = UINT32_MAX;
    for (uint32_t g = 0; g <= end_grain + 2u; g++) {
        mixed = mix_grain() && mixed;
        if (g < end_grain) {
            tone = tone && is_tone(s.grain.ptr, GRAIN, BLOCK);
            const int32_t p = peak(s.grain.ptr, GRAIN, &lr);
            pk = p > pk ? p : pk;
            sounding = sounding && (us_snd_voice_ended() & 1u) == 0u;
        }
        ended_at = ended_at == UINT32_MAX && (us_snd_voice_ended() & 1u) != 0u ? g : ended_at;
    }
    put("tone.peak", pk);
    put("tone.lr_diff", lr);
    put("tone.ended_at_grain", (long)ended_at);
    check("tone.mixed_and_played", mixed);
    check("tone.period", tone);
    check("tone.level", pk * 10 > TONE_PEAK * 9 && pk * 10 < TONE_PEAK * 11 && lr == 0); // at full volume
    check("tone.end_flag", sounding && ended_at >= end_grain && ended_at <= end_grain + 1u);
}

// Layout R (ADR-0008): the voices are added to the streams already in the grain, which stay.
static void test_with_mix(void) {
    enum { DC = 4000 };
    const us_dma_buf_t clip = tone_clip(TONE_BLKS, 0);
    const us_snd_voice_t v = {clip, clip.bytes, false, US_SND_VOLUME_MAX, US_SND_VOLUME_MAX, 0};
    int ok = us_snd_voice_start(2, &v) == US_OK && mix_grain_over(DC);
    int16_t *x = s.grain.ptr;
    int32_t sum = 0;
    for (uint32_t i = 0; i < 2u * GRAIN; i++) {
        sum += x[i];
        x[i] = (int16_t)(x[i] - DC);
    }
    const int32_t mean = sum / (int32_t)(2u * GRAIN);
    int32_t lr = 0;
    put("with_mix.mean", mean);
    ok = ok && us_snd_voice_stop(2, 0) == US_OK;
    check("with_mix", ok && mean > DC - 300 && mean < DC + 300 && is_tone(x, GRAIN, BLOCK) &&
                          peak(x, GRAIN, &lr) * 10 > TONE_PEAK * 9);
}

static uint32_t envelope(uint32_t voice) {
    uint32_t h = 0;
    (void)check("envelope.read", us_snd_voice_envelope(voice, &h) == US_OK);
    return h;
}

// Within a tenth of the full height of `expect`: a fade is checked for its shape and its time, not to the
// sample (PPSSPP's attack runs a few samples behind its release, far under a grain; the PSP's pace is
// T-HW-REG's).
static int near_height(uint32_t h, uint32_t expect) {
    const uint32_t tol = US_SND_ENVELOPE_MAX / 10u;
    return h + tol >= expect && h <= expect + tol;
}

static void test_envelope(void) {
    const us_dma_buf_t clip = tone_clip(LOOP_BLKS, 1);
    const us_snd_voice_t v = {clip, clip.bytes, true, US_SND_VOLUME_MAX, US_SND_VOLUME_MAX, FADE};
    check("fade.start", us_snd_voice_start(1, &v) == US_OK);
    int ok = mix_grain(); // a grain into the attack: half way
    const uint32_t h1 = envelope(1);
    ok = mix_grain() && ok; // the attack's end
    const uint32_t h2 = envelope(1);
    ok = mix_grain() && ok; // held
    const uint32_t h3 = envelope(1);
    ok = ok && us_snd_voice_stop(1, FADE) == US_OK;
    ok = mix_grain() && ok; // a grain into the release
    const uint32_t h4 = envelope(1);
    const int playing = (us_snd_voice_ended() & 2u) == 0u;
    ok = mix_grain() && ok; // the release's end
    const uint32_t h5 = envelope(1);
    ok = mix_grain() && ok;
    const int ended = (us_snd_voice_ended() & 2u) != 0u;
    put("fade.in_half", (long)h1);
    put("fade.in_full", (long)h2);
    put("fade.out_half", (long)h4);
    put("fade.out_end", (long)h5);
    check("fade.calls", ok);
    check("fade.in", near_height(h1, US_SND_ENVELOPE_MAX / 2u) && near_height(h2, US_SND_ENVELOPE_MAX));
    check("fade.hold", h3 == US_SND_ENVELOPE_MAX && playing); // full by the grain after the fade's time
    check("fade.out", near_height(h4, US_SND_ENVELOPE_MAX / 2u) && h5 == 0u && ended);
}

// ---- MP3 -------------------------------------------------------------------------------------------

typedef struct media_t {
    long period;  // bgm_a's sine period in samples
    long amp;     // its amplitude
    long delay;   // LAME's encoder delay
    long decoder; // the decoder's own delay
} media_t;

static int read_params(media_t *m) {
    char line[128];
    FILE *f = open_in_dir("params.txt", "r");
    if (f == NULL) {
        return 0;
    }
    while (fgets(line, sizeof line, f) != NULL) {
        char *eq = strchr(line, '=');
        if (eq == NULL) {
            continue;
        }
        *eq = '\0';
        const long v = strtol(eq + 1, NULL, 10);
        m->period = strcmp(line, "bgm_a.period") == 0 ? v : m->period;
        m->amp = strcmp(line, "amp") == 0 ? v : m->amp;
        m->delay = strcmp(line, "bgm_a.enc_delay") == 0 ? v : m->delay;
        m->decoder = strcmp(line, "decoder_delay_assumed") == 0 ? v : m->decoder;
    }
    (void)fclose(f);
    return m->period > 0 && m->amp > 0 && m->delay > 0 && m->decoder > 0;
}

// The first FRAMES frames of the file in `mp3` (`len` bytes): their offsets and sizes.
static int walk_frames(const uint8_t *mp3, uint32_t len, uint32_t *off, uint32_t *size) {
    uint32_t p = 0;
    for (uint32_t f = 0; f < FRAMES; f++) {
        // MPEG-1 Layer III, 128 kbit/s, 44.1 kHz: the streams of the package (audio.md section 3)
        if (p + 4u > len || mp3[p] != 0xFFu || (mp3[p + 1u] & 0xFEu) != 0xFAu || (mp3[p + 2u] & 0xFCu) != 0x90u) {
            return 0;
        }
        off[f] = p;
        size[f] = 417u + ((mp3[p + 2u] >> 1) & 1u);
        p += size[f];
    }
    return p <= len;
}

static uint32_t load_mp3(us_dma_buf_t *file) {
    FILE *f = open_in_dir("bgm_a.mp3", "rb");
    if (f == NULL) {
        return 0;
    }
    *file = take(FILE_MAX);
    const size_t n = fread(file->ptr, 1, FILE_MAX, f);
    (void)fclose(f);
    return (uint32_t)n;
}

typedef struct stream_t {
    us_dma_buf_t file;
    uint32_t off[FRAMES];
    uint32_t size[FRAMES];
    us_dma_buf_t ref; // the reference pass: FRAMES frames of PCM
    uint32_t crc[FRAMES];
} stream_t;

static stream_t s_mp3;

// Decodes the stream's frames on `decoder` from a reset; 1 when every frame decoded and, with `compare`,
// equals the reference to the bit.
static int decode_pass(uint32_t decoder, const us_dma_buf_t *pcm, int compare) {
    int ok = us_snd_mp3_reset(decoder) == US_OK;
    for (uint32_t f = 0; f < FRAMES; f++) {
        const uint32_t at = compare ? 0u : f * US_SND_MP3_PCM_BYTES;
        ok = us_snd_mp3_decode(decoder, &s_mp3.file, s_mp3.off[f], s_mp3.size[f], pcm, at) == US_OK && ok;
        const uint32_t crc = us_base_crc32(0, (const uint8_t *)pcm->ptr + at, US_SND_MP3_PCM_BYTES);
        ok = ok && (compare ? crc == s_mp3.crc[f] : 1);
        s_mp3.crc[f] = compare ? s_mp3.crc[f] : crc;
    }
    return ok;
}

// Every decoder at once, frame by frame in turn, each against the reference.
static int decode_interleaved(const us_dma_buf_t *pcm) {
    int ok = 1;
    for (uint32_t d = 0; d < DECODERS; d++) {
        ok = us_snd_mp3_reset(d) == US_OK && ok;
    }
    for (uint32_t f = 0; f < FRAMES; f++) {
        for (uint32_t d = 0; d < DECODERS; d++) {
            const uint32_t at = d * US_SND_MP3_PCM_BYTES;
            ok = us_snd_mp3_decode(d, &s_mp3.file, s_mp3.off[f], s_mp3.size[f], pcm, at) == US_OK && ok;
            ok = ok && us_base_crc32(0, (const uint8_t *)pcm->ptr + at, US_SND_MP3_PCM_BYTES) == s_mp3.crc[f];
        }
    }
    return ok;
}

// Plays the reference PCM grain by grain, the voices (none left) mixed in.
static int play_reference(void) {
    int ok = 1;
    const uint32_t grains = FRAMES * US_SND_MP3_SAMPLES / GRAIN;
    for (uint32_t g = 0; g < grains; g++) {
        memcpy(s.grain.ptr, (const uint8_t *)s_mp3.ref.ptr + g * GRAIN * 4u, GRAIN * 4u);
        ok = us_snd_sas_mix(&s.grain, 0) == US_OK && ok;
        ok = us_snd_out_write(&s.grain, 0) == US_OK && ok;
    }
    return ok;
}

static void test_mp3(void) {
    media_t m = {0, 0, 0, 0};
    const uint32_t len = load_mp3(&s_mp3.file);
    if (!check("mp3.media", read_params(&m) && walk_frames(s_mp3.file.ptr, len, s_mp3.off, s_mp3.size))) {
        return;
    }
    s_mp3.ref = take(FRAMES * US_SND_MP3_PCM_BYTES);
    const us_dma_buf_t pcm = take(DECODERS * US_SND_MP3_PCM_BYTES);
    check("mp3.decode", decode_pass(0, &s_mp3.ref, 0));
    put("mp3.last_firmware_code", (long)us_snd_last_firmware_code());
    // past the Info frame, the delays and the onset: the steady tone
    const uint32_t skip = US_SND_MP3_SAMPLES + (uint32_t)(m.delay + m.decoder) + GRAIN;
    const int16_t *x = (const int16_t *)s_mp3.ref.ptr + 2u * skip;
    const uint32_t n = FRAMES * US_SND_MP3_SAMPLES - skip;
    int32_t lr = 0;
    const int32_t pk = peak(x, n, &lr);
    put("mp3.peak", pk);
    put("mp3.lr_diff", lr);
    check("mp3.period", is_tone(x, n, (uint32_t)m.period));
    check("mp3.level", pk * 10 > m.amp * 9 && pk * 10 < m.amp * 11 && lr <= 2);
    check("mp3.reset_same", decode_pass(0, &pcm, 1));
    check("mp3.decoders_same", decode_interleaved(&pcm));
    check("mp3.resume", us_snd_resume() == US_OK);
    check("mp3.resume_same", decode_pass(DECODERS - 1u, &pcm, 1));
    check("mp3.played", play_reference());
}

int main(int argc, char *argv[]) {
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) : 0u;
    if (len == 0u || len >= sizeof s.dir) {
        us_sys_exit();
    }
    memcpy(s.dir, self, len);
    s.out = open_in_dir("sndsmoke.txt", "w");
    us_panic_set_hook(on_panic);
    if (s.out != NULL) {
        (void)fprintf(s.out, "sndsmoke.format=utsusemi-psptest/1\n");
    }
    void *snd_mem = NULL;
    void *work_mem = NULL;
    us_mem_arena_t arena;
    US_ASSERT(us_sys_mem_alloc(US_BUDGET_SND_BYTES, &snd_mem) == US_OK);
    US_ASSERT(us_sys_mem_alloc(WORK_BYTES, &work_mem) == US_OK);
    us_mem_arena_init(&arena, snd_mem, US_BUDGET_SND_BYTES);
    us_mem_arena_init(&s.work, work_mem, WORK_BYTES);
    s.grain = take(GRAIN * 4u);
    const us_err_t err = us_snd_init(&arena);
    put("init_firmware_code", (long)us_snd_last_firmware_code());
    if (check("init", err == US_OK)) {
        test_tone();
        test_with_mix();
        test_envelope();
        test_mp3();
        s.failures += audio_smoke(s.out, s.dir); // the mixer over the synthetic package (mixer.c)
    }
    finish();
    return 0;
}
