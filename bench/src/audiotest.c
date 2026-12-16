// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Stage 0 audio bench (EBOOT subahibi_audio). Every verdict is computed here; only the three
// listening questions at the end need the owner. Order:
//   limits   how many sceMp3 handles the firmware gives; sceAudiocodec MP3: 3 and 4 streams
//            decoded at once from frame 0 against single-context references, and how many
//            contexts open at all (codectest.c)
//   raw      sceAudiocodec frame decode: decoder delay vs the LAME tag (chirp correlation),
//            sample-exact loop seek (decoded samples after a seek compared bit for bit with
//            the continuous decode, for 0..3 priming frames), seam residual at the jump
//   mp3lib   sceMp3: its delay, and the seam of its whole-stream loop (sceMp3SetLoopNum)
//   sas      seam of a looping VAG voice in sceSasCore
//   mix      at 222 and 333 MHz, two designs, each 4 s with a 2 s crossfade plus voice and SE:
//            S = 2 sceMp3 handles mixed by us on one channel + SAS on another channel
//            R = 2 sceAudiocodec streams mixed by us + __sceSasCoreWithMix, one SRC channel
//            CPU load (idle-loop counter vs. an idle baseline), late buffers/underruns,
//            crossfade gains measured with Goertzel, voice end flags
//   listen   (owner) raw loop, sceMp3 loop, full mix: click/gap or clean
// ATRAC3plus is recorded as skipped when the Mac has no encoder (media/params.txt says so).
#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include <pspaudio.h>
#include <pspctrl.h>
#include <pspkernel.h>
#include <pspmp3.h>
#include <psputility.h>

#include "avmath.h"
#include "avsys.h"
#include "bench.h"
#include "media.h"
#include "mp3dec.h"

#define GRAIN      1024
#define MAX_FRAMES 512

typedef struct {
    Blob blob;
    Mp3Index ix;
    uint32_t off[MAX_FRAMES];
    uint16_t size[MAX_FRAMES];
    int ok;
    int64_t delay; // assumed decoded-timeline delay: LAME delay + MP3_DECODER_DELAY
} Mp3File;

typedef struct {
    Blob blob;
    uint8_t *adpcm; // copy of the ADPCM blocks at a 64-byte boundary (the SAS reads them by DMA)
    int bytes;
    int ok;
} VagFile;

static const Params *P;
static Mp3File g_loop, g_mp3loop, g_bgm_a, g_bgm_b;
static Blob g_marker;
static VagFile g_voice, g_click, g_chirp, g_sasloop;
static int AMP_EXPECT = 8192;
static int32_t g_raw_baseline = 64;

static int load_mp3(const char *key, Mp3File *f) {
    f->ok = 0;
    if (media_load_param(P, key, &f->blob) != 0) {
        return -1;
    }
    f->ix.offset = f->off;
    f->ix.size = f->size;
    f->ix.cap = MAX_FRAMES;
    const int rc = mp3_index_build(&f->ix, f->blob.data, f->blob.size);
    if (rc != 0) {
        char k[64];
        snprintf(k, sizeof(k), "%s.index_rc", key);
        res_int(k, rc);
        return rc;
    }
    f->delay = f->ix.enc_delay + MP3_DECODER_DELAY;
    f->ok = 1;
    return 0;
}

static int load_vag(const char *key, VagFile *v) {
    v->ok = 0;
    if (media_load_param(P, key, &v->blob) != 0) {
        return -1;
    }
    int rate = 0;
    const uint8_t *data = NULL;
    if (vag_parse(v->blob.data, v->blob.size, &data, &v->bytes, &rate) != 0 || rate != 44100) {
        res_str(key, "not a 44.1 kHz VAG");
        return -1;
    }
    v->adpcm = (uint8_t *)memalign(64, (size_t)v->bytes);
    if (!v->adpcm) {
        return -1;
    }
    memcpy(v->adpcm, data, (size_t)v->bytes);
    v->ok = 1;
    return 0;
}

static int16_t *alloc_pcm(size_t frames) {
    int16_t *p = (int16_t *)memalign(64, frames * 4);
    if (p) {
        memset(p, 0, frames * 4);
    }
    return p;
}

// ---------------------------------------------------------------------------------------
// limits

static void test_limits(void) {
    res_prefix("audio.limits.");
    ui_status("Audio: decoder limits");
    enum { MAX_LIB = 4 };
    Mp3Lib *lib[MAX_LIB] = {0};
    int handles = 0, fail = 0;
    for (int i = 0; i < MAX_LIB; i++) {
        lib[i] = (Mp3Lib *)memalign(64, sizeof(Mp3Lib));
        if (!lib[i]) {
            break;
        }
        const int h = mp3lib_open(lib[i], g_bgm_a.blob.data, (uint32_t)g_bgm_a.blob.size, g_bgm_a.ix.audio_start,
                                  g_bgm_a.ix.audio_end, 0);
        if (h < 0) {
            fail = h;
            free(lib[i]);
            lib[i] = NULL;
            break;
        }
        handles++;
    }
    res_int("mp3lib.handles", handles);
    res_int("mp3lib.tried", MAX_LIB);
    res_hex("mp3lib.fail_rc", (uint32_t)fail);
    for (int i = 0; i < MAX_LIB; i++) {
        if (lib[i]) {
            mp3lib_close(lib[i]);
            free(lib[i]);
        }
    }
    res_verdict("mp3lib.two_handles", handles >= 2, "sceMp3 gives >= 2 handles");

    res_str("atrac3plus", params_str(P, "atrac3plus") ? params_str(P, "atrac3plus") : "skipped: unknown");
    res_flush();
    codec_test(); // sceAudiocodec MP3 concurrency (codectest.c, shared with check2)
}

// ---------------------------------------------------------------------------------------
// raw sceAudiocodec: delay, sample-exact seek, seam

static void test_raw(void) {
    res_prefix("audio.raw.");
    ui_status("Audio: raw MP3 decode, delay and loop seek");
    Mp3File *f = &g_loop;
    res_int("lame_tag", f->ix.lame_tag);
    res_int("info_frame", f->ix.info_frame);
    res_int("enc_delay", f->ix.enc_delay);
    res_int("enc_padding", f->ix.enc_padding);
    res_int("frames", f->ix.count);
    const int64_t P_MARK = params_int(P, "loop.marker_pos", -1), S = params_int(P, "loop.s", -1),
                  E = params_int(P, "loop.e", -1);
    const int period = (int)params_int(P, "loop.period", 100);
    const int marker_len = (int)(g_marker.size / 2);
    Mp3Codec *c = (Mp3Codec *)memalign(64, sizeof(Mp3Codec));
    const size_t total = (size_t)f->ix.count * MP3_SPF;
    int16_t *cap = alloc_pcm(total);
    if (!c || !cap || P_MARK < 0 || S < 0 || E <= S) {
        res_str("error", "setup (memory or params)");
        free(c);
        free(cap);
        return;
    }
    const int orc = mp3c_open(c);
    res_hex("open_rc", (uint32_t)orc);
    if (orc != 0) {
        res_int("open_stage", c->stage);
        free(c);
        free(cap);
        return;
    }
    // Continuous decode of the whole file: the reference for everything below.
    uint32_t *us = (uint32_t *)malloc((size_t)f->ix.count * sizeof(uint32_t));
    int errors = 0, first_err = 0;
    for (int i = 0; i < f->ix.count; i++) {
        const uint64_t t0 = now_us();
        const int rc = mp3c_decode(c, f->blob.data + f->ix.offset[i], f->ix.size[i]);
        if (us) {
            us[i] = (uint32_t)(now_us() - t0);
        }
        if (rc < 0 && errors++ == 0) {
            first_err = rc;
        }
        memcpy(cap + (size_t)i * MP3_SPF * 2, c->out, sizeof(c->out));
    }
    res_int("decode_errors", errors);
    res_hex("decode_first_error", (uint32_t)first_err);
    if (us) {
        res_summary("decode_us", us, f->ix.count, NULL);
        free(us);
    }

    // Decoder delay: where the chirp lands in the decoded stream.
    int lag = -1;
    float conf = 0;
    const int lo = (int)P_MARK, hi = (int)P_MARK + 4000;
    const int xr = xcorr_best_lag(cap, 2, (int)total, (const int16_t *)g_marker.data, marker_len, lo, hi, &lag, &conf);
    const int64_t d_meas = xr == 0 ? lag - P_MARK : -1;
    res_int("delay_assumed", f->delay);
    res_int("delay_measured", d_meas);
    res_milli("delay_confidence", (long long)(conf * 1000));
    res_verdict("delay_matches_tag", d_meas == f->delay, "raw MP3 delay = LAME delay + 529");

    const int64_t d = f->delay; // the engine's choice: computed from the tag, not measured
    const int64_t base_at = S + d + 4096;
    const int32_t baseline = seam_peak(cap + 2 * base_at, 44100, 2, period, NULL);
    res_int("baseline_residual", baseline);
    g_raw_baseline = baseline;

    static const struct {
        int prime, reset;
        const char *tag;
    } V[] = {{0, 0, "k0"}, {1, 0, "k1"}, {2, 0, "k2"}, {3, 0, "k3"}, {2, 1, "k2_reset"}};
    enum { CMP = 4096 };
    int16_t *after = alloc_pcm(CMP);
    int min_exact = -1, min_aligned = -1;
    long k2_mismatch = -1;
    int k2_maxdiff = -1;
    uint32_t k2_seek_us = 0;
    for (size_t v = 0; v < sizeof(V) / sizeof(V[0]) && after; v++) {
        RawStream s;
        raw_init(&s, c, f->blob.data, &f->ix, V[v].prime);
        s.reset_on_seek = V[v].reset;
        // Arrive as a real loop does: the decoder has just decoded the frames around E.
        const int fe = (int)((E + d) / MP3_SPF);
        for (int i = fe - 1; i <= fe && i < f->ix.count; i++) {
            if (i >= 0) {
                mp3c_decode(c, f->blob.data + f->ix.offset[i], f->ix.size[i]);
            }
        }
        raw_seek(&s, S + d);
        raw_read(&s, after, CMP);
        long mism = 0;
        int maxdiff = 0;
        for (int i = 0; i < CMP * 2; i++) {
            const int diff = after[i] - cap[2 * (S + d) + i];
            if (diff) {
                mism++;
                maxdiff = diff < 0 ? (-diff > maxdiff ? -diff : maxdiff) : (diff > maxdiff ? diff : maxdiff);
            }
        }
        char k[48];
        snprintf(k, sizeof(k), "%s.mismatch", V[v].tag);
        res_int(k, mism);
        snprintf(k, sizeof(k), "%s.max_diff", V[v].tag);
        res_int(k, maxdiff);
        snprintf(k, sizeof(k), "%s.seek_us", V[v].tag);
        res_int(k, s.max_seek_us);
        if (!V[v].reset && mism == 0 && min_exact < 0) {
            min_exact = V[v].prime;
        }
        // A seek that lands even one sample off differs by ~2*pi*A/period (~500 LSB here);
        // a few LSB are decoder-state rounding (PPSSPP's float decoder shows +-1).
        if (!V[v].reset && maxdiff <= 4 && min_aligned < 0) {
            min_aligned = V[v].prime;
        }
        if (V[v].prime == 2 && !V[v].reset) {
            k2_mismatch = mism;
            k2_maxdiff = maxdiff;
            k2_seek_us = s.max_seek_us;
            // Seam: the last 2048 samples before E followed by what the seek produced.
            int16_t *seam = alloc_pcm(2048 + CMP);
            if (seam) {
                memcpy(seam, cap + 2 * (E + d - 2048), 2048 * 4);
                memcpy(seam + 2 * 2048, after, CMP * 4);
                int at = 0;
                const int32_t pk = seam_peak(seam, 2048 + CMP, 2, period, &at);
                res_int("seam_residual", pk);
                res_int("seam_residual_at", at - 2048);
                res_verdict("seam_clean", pk <= 2 * baseline + 32, "raw loop seam residual at noise level");
                free(seam);
            }
        }
    }
    res_int("min_prime_bit_exact", min_exact);
    res_int("min_prime_aligned", min_aligned);
    res_int("k2.bit_exact", k2_mismatch == 0);
    res_verdict("seek_aligned", k2_maxdiff >= 0 && k2_maxdiff <= 4, "raw MP3 loop seek sample-exact (2 priming)");
    res_int("k2_seek_us_max", k2_seek_us);
    free(after);
    mp3c_close(c);
    free(c);
    free(cap);
    res_flush();
}

// ---------------------------------------------------------------------------------------
// sceMp3: delay and whole-stream loop

static void test_mp3lib(void) {
    res_prefix("audio.mp3lib.");
    ui_status("Audio: sceMp3 delay and loop");
    Mp3Lib *m = (Mp3Lib *)memalign(64, sizeof(Mp3Lib));
    enum { CAPN = 24000 }; // marker + 6000 lags of search + the 4096-sample marker
    int16_t *cap = alloc_pcm(CAPN);
    if (!m || !cap) {
        res_str("error", "out of memory");
        free(m);
        free(cap);
        return;
    }
    const int64_t P_MARK = params_int(P, "loop.marker_pos", -1);
    int rc =
        mp3lib_open(m, g_loop.blob.data, (uint32_t)g_loop.blob.size, g_loop.ix.audio_start, g_loop.ix.audio_end, 0);
    res_hex("open_rc", (uint32_t)rc);
    if (rc >= 0) {
        int got = 0;
        while (got < CAPN) {
            int16_t *pcm;
            const int n = mp3lib_decode(m, &pcm);
            if (n <= 0) {
                res_hex("delay_decode_rc", (uint32_t)n);
                break;
            }
            const int take = n < CAPN - got ? n : CAPN - got;
            memcpy(cap + 2 * got, pcm, (size_t)take * 4);
            got += take;
        }
        int lag = -1;
        float conf = 0;
        const int marker_len = (int)(g_marker.size / 2);
        const int ok = got == CAPN && xcorr_best_lag(cap, 2, CAPN, (const int16_t *)g_marker.data, marker_len,
                                                     (int)P_MARK, (int)P_MARK + 6000, &lag, &conf) == 0;
        res_int("delay_measured", ok ? lag - P_MARK : -1);
        res_milli("delay_confidence", (long long)(conf * 1000));
        res_int("delay_raw_assumed", g_loop.delay);
        mp3lib_close(m);
    }

    // Whole-stream loop of a 3 s sine.
    const int period = (int)params_int(P, "mp3loop.period", 100);
    const int64_t len = params_int(P, "mp3loop.samples", 132300);
    rc = mp3lib_open(m, g_mp3loop.blob.data, (uint32_t)g_mp3loop.blob.size, g_mp3loop.ix.audio_start,
                     g_mp3loop.ix.audio_end, -1);
    res_hex("loop_open_rc", (uint32_t)rc);
    if (rc >= 0) {
        SeamScan s;
        seam_init(&s, period, 0x7FFFFFFF, 64, 4000);
        const int64_t total = (int64_t)g_mp3loop.ix.count * MP3_SPF * 7 / 2 + 4000;
        int64_t got = 0;
        int baseline_set = 0, err = 0;
        while (got < total) {
            int16_t *pcm;
            const int n = mp3lib_decode(m, &pcm);
            if (n <= 0) {
                err = n;
                break;
            }
            seam_feed(&s, pcm, n, 2);
            got += n;
            if (!baseline_set && got >= 30000) {
                baseline_set = 1;
                res_int("baseline_residual", s.peak);
                s.thr = 2 * s.peak + 64;
                s.peak = 0;
                s.events = 0;
                s.longest_run = s.run = 0;
            }
            if ((got & 0x3FFF) < (int64_t)n) {
                exit_checkpoint();
            }
        }
        res_hex("loop_decode_rc", (uint32_t)err);
        res_int("loop_decoded", got);
        res_int("loop_source_len", len);
        res_int("loop_frames_samples", (long long)g_mp3loop.ix.count * MP3_SPF);
        res_int("loop_events", s.events);
        for (int i = 0; i < s.events && i < 4; i++) {
            char k[40];
            snprintf(k, sizeof(k), "loop_event%d.at", i);
            res_int(k, s.event_at[i]);
            snprintf(k, sizeof(k), "loop_event%d.residual", i);
            res_int(k, s.event_peak[i]);
        }
        res_int("loop_longest_silent_run", s.longest_run);
        res_int("loop_num", sceMp3GetLoopNum(m->handle));
        res_verdict("loop_seamless", s.events == 0 && err >= 0, "sceMp3 whole-stream loop without a seam");
        mp3lib_close(m);
    }
    free(m);
    free(cap);
    res_flush();
}

// ---------------------------------------------------------------------------------------
// SAS loop seam

static void test_sas_loop(void) {
    res_prefix("audio.sas.");
    ui_status("Audio: SAS looping voice");
    const int rc = avsas_init(GRAIN);
    res_hex("init_rc", (uint32_t)rc);
    if (rc < 0 || !g_sasloop.ok) {
        return;
    }
    const int period = (int)params_int(P, "sas.sasloop.period", 100);
    res_hex("voice_rc", (uint32_t)avsas_voice(0, g_sasloop.adpcm, g_sasloop.bytes, 1, 0x1000));
    res_hex("key_on_rc", (uint32_t)avsas_key_on(0));
    enum { GRAINS = 48 };
    int16_t *out = alloc_pcm((size_t)GRAINS * GRAIN);
    if (!out) {
        return;
    }
    int mix_err = 0;
    for (int g = 0; g < GRAINS; g++) {
        const int r = avsas_mix(out + (size_t)g * GRAIN * 2);
        if (r < 0 && !mix_err) {
            mix_err = r;
        }
    }
    res_hex("mix_rc", (uint32_t)mix_err);
    res_hex("envelope", (uint32_t)avsas_envelope(0));
    // Baseline from the first loop pass (after the attack), then events over the rest.
    const int32_t baseline = seam_peak(out + 2 * 256, 6000, 2, period, NULL);
    SeamScan s;
    seam_init(&s, period, 2 * baseline + 64, 64, 256);
    seam_feed(&s, out, GRAINS * GRAIN, 2);
    res_int("baseline_residual", baseline);
    res_int("loop_events", s.events);
    if (s.events) {
        res_int("loop_event0.at", s.event_at[0]);
        res_int("loop_event0.residual", s.event_peak[0]);
    }
    res_int("loop_longest_silent_run", s.longest_run);
    res_int("loop_amp", (long long)goertzel_amp(out + 2 * 7000, 2, 7000, (float)period));
    res_verdict("loop_seamless", s.events == 0 && mix_err >= 0 && baseline < 2000, "SAS VAG loop without a seam");
    avsas_key_off(0);
    free(out);
    res_flush();
}

// ---------------------------------------------------------------------------------------
// mix: crossfade + voice + SE, CPU load

#define XF_START   22050
#define XF_LEN     88200
#define WIN        4400 // 44 periods of 100 samples, 55 of 80: no leakage between the two tones
#define NWIN       6    // A alone, 4 inside the fade, B alone
#define MAX_GRAINS 512

typedef struct {
    int design; // 'S' or 'R'
    int64_t run_samples;
    volatile int stop;
    // BGM state
    Mp3Lib *lib[2];
    PcmFifo fifo[2];
    int16_t *fifo_mem[2];
    Mp3Codec *codec[2];
    RawStream raw[2];
    AudioOut bgm_out, sas_out;
    int64_t bgm_pos, sas_pos;
    int16_t *win[NWIN]; // captured BGM mix, left channel: A alone, 4 fade windows, B alone
    int decode_errors;
    uint32_t proc_us[MAX_GRAINS];
    int proc_n;
    // SAS schedule
    int voice_end_checks, voice_end_ok;
    int sas_errors;
    SceUID th_bgm, th_sas;
} MixRun;

static MixRun g_mix;
static int16_t g_bgm_buf[2][GRAIN * 2] __attribute__((aligned(64)));
static int16_t g_sas_buf[2][GRAIN * 2] __attribute__((aligned(64)));
static int16_t g_tmp[MP3_SPF * 2] __attribute__((aligned(64)));

static int64_t win_start(int j) {
    if (j == 0) {
        return XF_START - WIN - 2048;
    }
    if (j == NWIN - 1) {
        return XF_START + XF_LEN + 2048;
    }
    return XF_START + (int64_t)(j - 1) * XF_LEN / 4 + XF_LEN / 8 - WIN / 2;
}

static inline int16_t sat16(int32_t v) {
    return (int16_t)(v > 32767 ? 32767 : (v < -32768 ? -32768 : v));
}

// Mixes A and B (frames each) with the crossfade gains at stream position pos.
static void bgm_mix(int16_t *out, const int16_t *a, const int16_t *b, int frames, int64_t pos) {
    for (int i = 0; i < frames; i++) {
        const int32_t ga = xfade_gain_q15(pos + i - XF_START, XF_LEN), gb = 32768 - ga;
        out[2 * i] = sat16((a[2 * i] * ga + b[2 * i] * gb) >> 15);
        out[2 * i + 1] = sat16((a[2 * i + 1] * ga + b[2 * i + 1] * gb) >> 15);
    }
    for (int j = 0; j < NWIN; j++) {
        const int64_t w0 = win_start(j);
        for (int i = 0; i < frames; i++) {
            const int64_t k = pos + i - w0;
            if (k >= 0 && k < WIN) {
                g_mix.win[j][k] = out[2 * i];
            }
        }
    }
}

// SAS voice schedule (samples): voice at 0.2 s and 2.3 s, click every 0.7 s, chirp every 1.3 s.
static void sas_schedule(int64_t pos) {
    static const int64_t voice_on[2] = {8820, 101430};
    const int64_t end = pos + GRAIN;
    for (int i = 0; i < 2; i++) {
        if (voice_on[i] >= pos && voice_on[i] < end) {
            g_mix.sas_errors += avsas_key_on(1) < 0;
        }
        // One-shot end flag: clear half way through, set after the 2 s voice + 2 grains.
        const int64_t mid = voice_on[i] + 44100, after = voice_on[i] + 88200 + 2 * GRAIN;
        if (mid >= pos && mid < end) {
            g_mix.voice_end_checks++;
            g_mix.voice_end_ok += (avsas_end_flags() & 2u) == 0;
        }
        if (after >= pos && after < end && after < g_mix.run_samples) {
            g_mix.voice_end_checks++;
            g_mix.voice_end_ok += (avsas_end_flags() & 2u) != 0;
        }
    }
    if (pos / 30870 != end / 30870) {
        g_mix.sas_errors += avsas_key_on(2) < 0;
    }
    if (pos / 57330 != end / 57330) {
        g_mix.sas_errors += avsas_key_on(3) < 0;
    }
}

static void sas_setup_voices(void) {
    avsas_voice(1, g_voice.adpcm, g_voice.bytes, 0, 0x0C00);
    avsas_voice(2, g_click.adpcm, g_click.bytes, 0, 0x0800);
    avsas_voice(3, g_chirp.adpcm, g_chirp.bytes, 0, 0x0800);
}

// Fills frames of decoded BGM for track t (design S: sceMp3 through a FIFO; R: raw stream).
static int bgm_fill(int t, int16_t *dst, int frames) {
    if (g_mix.design == 'R') {
        return raw_read(&g_mix.raw[t], dst, frames);
    }
    while (g_mix.fifo[t].count < frames) {
        int16_t *pcm;
        const int n = mp3lib_decode(g_mix.lib[t], &pcm);
        if (n <= 0) {
            g_mix.decode_errors++;
            return fifo_pull(&g_mix.fifo[t], dst, frames);
        }
        fifo_push(&g_mix.fifo[t], pcm, n);
    }
    return fifo_pull(&g_mix.fifo[t], dst, frames);
}

static int16_t g_a[GRAIN * 2] __attribute__((aligned(64)));
static int16_t g_b[GRAIN * 2] __attribute__((aligned(64)));

static int bgm_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    int buf = 0;
    while (!g_mix.stop && g_mix.bgm_pos < g_mix.run_samples) {
        const uint64_t t0 = now_us();
        int16_t *out = g_bgm_buf[buf];
        buf ^= 1;
        const int na = bgm_fill(0, g_a, GRAIN), nb = bgm_fill(1, g_b, GRAIN);
        if (na < GRAIN || nb < GRAIN) {
            g_mix.decode_errors++;
        }
        bgm_mix(out, g_a, g_b, GRAIN, g_mix.bgm_pos);
        if (g_mix.design == 'R') {
            sas_schedule(g_mix.bgm_pos);
            g_mix.sas_errors += avsas_mix_into(out) < 0;
        }
        if (g_mix.proc_n < MAX_GRAINS) {
            g_mix.proc_us[g_mix.proc_n++] = (uint32_t)(now_us() - t0);
        }
        aout_write(&g_mix.bgm_out, out);
        g_mix.bgm_pos += GRAIN;
    }
    return 0;
}

static int sas_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    int buf = 0;
    while (!g_mix.stop && g_mix.sas_pos < g_mix.run_samples) {
        int16_t *out = g_sas_buf[buf];
        buf ^= 1;
        sas_schedule(g_mix.sas_pos);
        g_mix.sas_errors += avsas_mix(out) < 0;
        aout_write(&g_mix.sas_out, out);
        g_mix.sas_pos += GRAIN;
    }
    return 0;
}

// The decoded tone amplitude is measured where each track plays alone (LAME's output is not
// exactly the source level); inside the fade each must follow the linear gain within 5%.
static void mix_record_xfade(int *ok) {
    const float ref_a = goertzel_amp(g_mix.win[0], 1, WIN, 100.0f),
                ref_b = goertzel_amp(g_mix.win[NWIN - 1], 1, WIN, 80.0f);
    res_int("xfade.ref_a", (long long)ref_a);
    res_int("xfade.ref_b", (long long)ref_b);
    int32_t worst = 0;
    for (int j = 1; j < NWIN - 1; j++) {
        const float a = goertzel_amp(g_mix.win[j], 1, WIN, 100.0f), b = goertzel_amp(g_mix.win[j], 1, WIN, 80.0f);
        const float frac = (2 * (j - 1) + 1) / 8.0f;
        const float ea = ref_a * (1.0f - frac), eb = ref_b * frac;
        char k[64];
        snprintf(k, sizeof(k), "xfade%d.a", j);
        res_int(k, (long long)a);
        snprintf(k, sizeof(k), "xfade%d.b", j);
        res_int(k, (long long)b);
        const int32_t ea_err = (int32_t)(a > ea ? a - ea : ea - a), eb_err = (int32_t)(b > eb ? b - eb : eb - b);
        worst = ea_err > worst ? ea_err : worst;
        worst = eb_err > worst ? eb_err : worst;
    }
    res_int("xfade_worst_error", worst);
    *ok = ref_a > AMP_EXPECT / 2 && ref_b > AMP_EXPECT / 2 && worst <= (int32_t)(ref_a < ref_b ? ref_a : ref_b) / 20;
}

static void run_mix(int design, const Clock *clk, uint64_t idle_rate) {
    char pre[48];
    snprintf(pre, sizeof(pre), "audio.mix.%c.%s.", design, clk->tag);
    res_prefix("%s", pre);
    memset(&g_mix, 0, sizeof(g_mix));
    g_mix.design = design;
    g_mix.run_samples = (g_env.smoke ? 3 : 4) * 44100;
    for (int j = 0; j < NWIN; j++) {
        g_mix.win[j] = (int16_t *)memalign(64, WIN * 2);
    }
    int setup_rc = 0;
    if (design == 'S') {
        for (int t = 0; t < 2; t++) {
            Mp3File *f = t ? &g_bgm_b : &g_bgm_a;
            g_mix.lib[t] = (Mp3Lib *)memalign(64, sizeof(Mp3Lib));
            g_mix.fifo_mem[t] = alloc_pcm(4096);
            fifo_init(&g_mix.fifo[t], g_mix.fifo_mem[t], 4096);
            const int h = g_mix.lib[t] ? mp3lib_open(g_mix.lib[t], f->blob.data, (uint32_t)f->blob.size,
                                                     f->ix.audio_start, f->ix.audio_end, -1)
                                       : -1;
            if (h < 0 && !setup_rc) {
                setup_rc = h;
            }
        }
        // sceMp3 output starts with the decoder delay; skip it so both tones start at once.
        for (int t = 0; t < 2 && setup_rc == 0; t++) {
            Mp3File *f = t ? &g_bgm_b : &g_bgm_a;
            for (int64_t skip = f->delay; skip > 0;) {
                const int n = bgm_fill(t, g_tmp, skip > MP3_SPF ? MP3_SPF : (int)skip);
                if (n <= 0) {
                    break;
                }
                skip -= n;
            }
        }
    } else {
        for (int t = 0; t < 2; t++) {
            Mp3File *f = t ? &g_bgm_b : &g_bgm_a;
            g_mix.codec[t] = (Mp3Codec *)memalign(64, sizeof(Mp3Codec));
            const int rc = g_mix.codec[t] ? mp3c_open(g_mix.codec[t]) : -1;
            if (rc != 0 && !setup_rc) {
                setup_rc = rc;
                continue;
            }
            raw_init(&g_mix.raw[t], g_mix.codec[t], f->blob.data, &f->ix, 2);
            const int64_t samples = params_int(P, t ? "bgm_b.samples" : "bgm_a.samples", 0);
            g_mix.raw[t].loop_start = f->delay;
            g_mix.raw[t].loop_end = f->delay + samples;
            raw_seek(&g_mix.raw[t], f->delay);
        }
    }
    sas_setup_voices();
    res_hex("setup_rc", (uint32_t)setup_rc);
    const int orc = aout_open(&g_mix.bgm_out, design == 'R', GRAIN);
    res_hex("bgm_channel_rc", (uint32_t)orc);
    if (design == 'S') {
        res_hex("sas_channel_rc", (uint32_t)aout_open(&g_mix.sas_out, 0, GRAIN));
    }
    if (setup_rc == 0 && orc >= 0) {
        g_mix.th_bgm = sceKernelCreateThread("bench_bgm", bgm_thread, 0x12, 0x4000, PSP_THREAD_ATTR_USER, NULL);
        sceKernelStartThread(g_mix.th_bgm, 0, NULL);
        if (design == 'S') {
            g_mix.th_sas = sceKernelCreateThread("bench_sasmix", sas_thread, 0x12, 0x4000, PSP_THREAD_ATTR_USER, NULL);
            sceKernelStartThread(g_mix.th_sas, 0, NULL);
        }
        sceKernelDelayThread(200 * 1000); // let the pipeline settle before counting
        const int ms = (int)(g_mix.run_samples * 1000 / 44100) - 600;
        const uint64_t loaded = cpuload_measure(ms);
        SceUInt timeout = 3 * 1000 * 1000;
        sceKernelWaitThreadEnd(g_mix.th_bgm, &timeout);
        sceKernelDeleteThread(g_mix.th_bgm);
        if (design == 'S') {
            timeout = 3 * 1000 * 1000;
            sceKernelWaitThreadEnd(g_mix.th_sas, &timeout);
            sceKernelDeleteThread(g_mix.th_sas);
        }
        res_int("idle_per_s", (long long)idle_rate);
        res_int("loaded_per_s", (long long)loaded);
        res_int("load_permille", load_permille(loaded, idle_rate));
        res_int("grains", g_mix.proc_n);
        res_summary("proc_us", g_mix.proc_us, g_mix.proc_n, NULL);
        res_int("bgm.late", g_mix.bgm_out.late);
        res_int("bgm.underruns", g_mix.bgm_out.underruns);
        res_int("bgm.max_gap_us", g_mix.bgm_out.max_gap_us);
        res_hex("bgm.first_error", (uint32_t)g_mix.bgm_out.first_error);
        int lost = (int)(g_mix.bgm_out.late + g_mix.bgm_out.underruns);
        if (design == 'S') {
            res_int("sas.late", g_mix.sas_out.late);
            res_int("sas.underruns", g_mix.sas_out.underruns);
            lost += (int)(g_mix.sas_out.late + g_mix.sas_out.underruns);
        } else {
            for (int t = 0; t < 2; t++) {
                char k[32];
                snprintf(k, sizeof(k), "raw%d.max_seek_us", t);
                res_int(k, g_mix.raw[t].max_seek_us);
            }
        }
        res_int("decode_errors", g_mix.decode_errors);
        res_int("sas_errors", g_mix.sas_errors);
        res_int("voice_end_checks", g_mix.voice_end_checks);
        res_int("voice_end_ok", g_mix.voice_end_ok);
        int xf_ok = 0;
        mix_record_xfade(&xf_ok);
        res_verdict("no_dropouts", lost == 0 && g_mix.decode_errors == 0,
                    design == 'S' ? "mix S: no late buffers" : "mix R: no late buffers");
        res_verdict("crossfade", xf_ok,
                    design == 'S' ? "mix S: crossfade gains within 5%" : "mix R: crossfade gains within 5%");
        res_verdict("voice_end_flag",
                    g_mix.voice_end_checks >= 2 && g_mix.voice_end_ok == g_mix.voice_end_checks &&
                        g_mix.sas_errors == 0,
                    design == 'S' ? "mix S: SAS voice ends on its flag" : "mix R: SAS voice ends on its flag");
    }
    aout_close(&g_mix.bgm_out);
    aout_close(&g_mix.sas_out);
    for (int t = 0; t < 2; t++) {
        if (g_mix.lib[t]) {
            mp3lib_close(g_mix.lib[t]);
            free(g_mix.lib[t]);
        }
        free(g_mix.fifo_mem[t]);
        if (g_mix.codec[t]) {
            mp3c_close(g_mix.codec[t]);
            free(g_mix.codec[t]);
        }
    }
    for (int j = 0; j < NWIN; j++) {
        free(g_mix.win[j]);
    }
    for (int v = 1; v <= 3; v++) {
        avsas_key_off(v);
    }
    res_flush();
}

static void test_mix(void) {
    cpuload_init();
    for (int ci = 0; ci < 2; ci++) {
        const Clock *clk = &CLOCKS[ci];
        clock_apply(clk);
        res_prefix("audio.mix.%s.", clk->tag);
        ui_status("Audio: mix at %s MHz (idle baseline, design S, design R)", clk->tag);
        const uint64_t idle = cpuload_measure(1000);
        res_int("idle_per_s", (long long)idle);
        res_flush();
        run_mix('S', clk, idle);
        exit_checkpoint();
        run_mix('R', clk, idle);
        exit_checkpoint();
    }
    clock_apply(&CLOCKS[0]);
}

// ---------------------------------------------------------------------------------------
// listening (owner)

typedef struct {
    int kind; // 0 raw loop, 1 sceMp3 loop, 2 mix R
    volatile int stop;
    AudioOut out;
    RawStream raw;
    Mp3Codec *codec;
    Mp3Lib *lib;
    PcmFifo fifo;
    int16_t *fifo_mem;
    SeamScan scan;
    int64_t pos;
    int64_t run_samples;
} Listen;

static Listen g_ls;

static int listen_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    int buf = 0;
    while (!g_ls.stop && g_ls.pos < g_ls.run_samples) {
        int16_t *out = g_bgm_buf[buf];
        buf ^= 1;
        if (g_ls.kind == 0) {
            raw_read(&g_ls.raw, out, GRAIN);
            seam_feed(&g_ls.scan, out, GRAIN, 2);
        } else if (g_ls.kind == 1) {
            while (g_ls.fifo.count < GRAIN) {
                int16_t *pcm;
                const int n = mp3lib_decode(g_ls.lib, &pcm);
                if (n <= 0) {
                    break;
                }
                fifo_push(&g_ls.fifo, pcm, n);
            }
            memset(out, 0, GRAIN * 4);
            fifo_pull(&g_ls.fifo, out, GRAIN);
        } else {
            bgm_fill(0, g_a, GRAIN);
            bgm_fill(1, g_b, GRAIN);
            bgm_mix(out, g_a, g_b, GRAIN, g_mix.bgm_pos);
            sas_schedule(g_mix.bgm_pos);
            avsas_mix_into(out);
            g_mix.bgm_pos += GRAIN;
        }
        aout_write(&g_ls.out, out);
        g_ls.pos += GRAIN;
    }
    return 0;
}

// Plays one listening item; returns 1 when it played to the end.
static int listen_play(int kind, int seconds) {
    memset(&g_ls, 0, sizeof(g_ls));
    g_ls.kind = kind;
    g_ls.run_samples = (int64_t)seconds * 44100;
    const int64_t S = params_int(P, "loop.s", 0), E = params_int(P, "loop.e", 0);
    if (kind == 0) {
        g_ls.codec = (Mp3Codec *)memalign(64, sizeof(Mp3Codec));
        if (!g_ls.codec || mp3c_open(g_ls.codec) != 0) {
            free(g_ls.codec);
            return 0;
        }
        raw_init(&g_ls.raw, g_ls.codec, g_loop.blob.data, &g_loop.ix, 2);
        g_ls.raw.loop_start = S + g_loop.delay;
        g_ls.raw.loop_end = E + g_loop.delay;
        raw_seek(&g_ls.raw, S + g_loop.delay);
        seam_init(&g_ls.scan, (int)params_int(P, "loop.period", 100), 2 * g_raw_baseline + 32, 64, 64);
    } else if (kind == 1) {
        g_ls.lib = (Mp3Lib *)memalign(64, sizeof(Mp3Lib));
        g_ls.fifo_mem = alloc_pcm(4096);
        fifo_init(&g_ls.fifo, g_ls.fifo_mem, 4096);
        if (!g_ls.lib || mp3lib_open(g_ls.lib, g_mp3loop.blob.data, (uint32_t)g_mp3loop.blob.size,
                                     g_mp3loop.ix.audio_start, g_mp3loop.ix.audio_end, -1) < 0) {
            free(g_ls.lib);
            free(g_ls.fifo_mem);
            return 0;
        }
    } else {
        memset(&g_mix, 0, sizeof(g_mix));
        g_mix.design = 'R';
        g_mix.run_samples = g_ls.run_samples;
        for (int j = 0; j < NWIN; j++) {
            g_mix.win[j] = (int16_t *)memalign(64, WIN * 2);
        }
        for (int t = 0; t < 2; t++) {
            Mp3File *f = t ? &g_bgm_b : &g_bgm_a;
            g_mix.codec[t] = (Mp3Codec *)memalign(64, sizeof(Mp3Codec));
            mp3c_open(g_mix.codec[t]);
            raw_init(&g_mix.raw[t], g_mix.codec[t], f->blob.data, &f->ix, 2);
            g_mix.raw[t].loop_start = f->delay;
            g_mix.raw[t].loop_end = f->delay + params_int(P, t ? "bgm_b.samples" : "bgm_a.samples", 0);
            raw_seek(&g_mix.raw[t], f->delay);
        }
        sas_setup_voices();
    }
    aout_open(&g_ls.out, 0, GRAIN);
    const SceUID th = sceKernelCreateThread("bench_listen", listen_thread, 0x12, 0x4000, PSP_THREAD_ATTR_USER, NULL);
    sceKernelStartThread(th, 0, NULL);
    int last_shown = -1;
    const uint64_t t0 = now_us();
    while (g_ls.pos < g_ls.run_samples && now_us() - t0 < (uint64_t)(seconds + 5) * 1000000) {
        const int sec = (int)(g_ls.pos / 44100);
        if (sec != last_shown && kind != 2) {
            last_shown = sec;
            if (sec % 3 == 0 && sec > 0) {
                ui_status("   ... loop point (%d s)", sec);
            }
        }
        exit_checkpoint();
        sceKernelDelayThread(50 * 1000);
    }
    g_ls.stop = 1;
    SceUInt timeout = 2 * 1000 * 1000;
    sceKernelWaitThreadEnd(th, &timeout);
    sceKernelDeleteThread(th);
    aout_close(&g_ls.out);
    if (kind == 0) {
        mp3c_close(g_ls.codec);
        free(g_ls.codec);
    } else if (kind == 1) {
        mp3lib_close(g_ls.lib);
        free(g_ls.lib);
        free(g_ls.fifo_mem);
    } else {
        for (int t = 0; t < 2; t++) {
            mp3c_close(g_mix.codec[t]);
            free(g_mix.codec[t]);
        }
        for (int j = 0; j < NWIN; j++) {
            free(g_mix.win[j]);
        }
        for (int v = 1; v <= 3; v++) {
            avsas_key_off(v);
        }
    }
    return 1;
}

static void listen_item(const char *key, int kind, int seconds, const char *what, const char *ok_text,
                        const char *bad_text) {
    res_prefix("audio.listen.");
    for (int round = 0; round < 3; round++) {
        ui_prompt("LISTEN: %s", what);
        ui_prompt("Playing %d s...", seconds);
        listen_play(kind, seconds);
        if (kind == 0) {
            char k[48];
            snprintf(k, sizeof(k), "%s.realtime_seam_events", key);
            res_int(k, g_ls.scan.events);
        }
        ui_prompt("CIRCLE = %s   CROSS = %s", ok_text, bad_text);
        ui_prompt("TRIANGLE = play again   (60 s, then skipped)");
        const uint32_t b = ui_wait_button(PSP_CTRL_CIRCLE | PSP_CTRL_CROSS | PSP_CTRL_TRIANGLE, 60 * 1000);
        if (b == PSP_CTRL_TRIANGLE) {
            continue;
        }
        res_str(key, b == PSP_CTRL_CIRCLE ? "clean" : (b == PSP_CTRL_CROSS ? "artefact" : "no answer"));
        ui_status("   recorded: %s", b == PSP_CTRL_CIRCLE ? "clean" : (b == PSP_CTRL_CROSS ? "artefact" : "no answer"));
        res_flush();
        return;
    }
    res_str(key, "no answer (replayed 3 times)");
    res_flush();
}

static void test_listen(void) {
    res_prefix("audio.listen.");
    if (g_env.smoke) {
        static const char *reason = "skipped: smoke mode (PPSSPPHeadless has no listener)";
        res_str("rawloop", reason);
        res_str("mp3libloop", reason);
        res_str("mix", reason);
        res_flush();
        return;
    }
    ui_status("Audio: three listening checks (headphones help).");
    listen_item("rawloop", 0, 12, "441 Hz tone, sample-exact loop every 3 s.", "no click", "click/gap heard");
    listen_item("mp3libloop", 1, 12, "same tone looped by sceMp3 (a gap is expected).", "no gap/click",
                "gap/click heard");
    listen_item("mix", 2, 8, "two tones crossfading + voice + clicks + chirps.", "clean", "crackle/dropout");
}

// ---------------------------------------------------------------------------------------

void audio_suite(void) {
    res_prefix("audio.");
    ui_status("Loading audio modules and media");
    int mrc = av_load_module(PSP_MODULE_AV_AVCODEC, "avcodec");
    mrc |= av_load_module(PSP_MODULE_AV_MP3, "mp3");
    mrc |= av_load_module(PSP_MODULE_AV_SASCORE, "sascore");
    res_hex("mp3lib_init_resource_rc", (uint32_t)sceMp3InitResource());
    P = media_params();
    if (!P || mrc != 0) {
        res_error(!P ? "audio: media missing" : "audio: AV modules did not load");
        return;
    }
    AMP_EXPECT = (int)params_int(P, "amp", 8192);
    res_prefix("audio.media.");
    load_mp3("loop.file", &g_loop);
    load_mp3("mp3loop.file", &g_mp3loop);
    load_mp3("bgm_a.file", &g_bgm_a);
    load_mp3("bgm_b.file", &g_bgm_b);
    media_load_param(P, "loop.marker_file", &g_marker);
    load_vag("sas.voice.file", &g_voice);
    load_vag("sas.se_click.file", &g_click);
    load_vag("sas.se_chirp.file", &g_chirp);
    load_vag("sas.sasloop.file", &g_sasloop);
    const int all = g_loop.ok && g_mp3loop.ok && g_bgm_a.ok && g_bgm_b.ok && g_marker.data && g_voice.ok &&
                    g_click.ok && g_chirp.ok && g_sasloop.ok;
    res_int("all_loaded", all);
    res_flush();
    if (!all) {
        res_error("audio: a media file is missing or invalid");
        return;
    }
    test_limits();
    exit_checkpoint();
    test_raw();
    exit_checkpoint();
    test_mp3lib();
    exit_checkpoint();
    test_sas_loop();
    exit_checkpoint();
    test_mix();
    exit_checkpoint();
    test_listen();
}
