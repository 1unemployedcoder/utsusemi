// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Host unit tests for avmath (the pure logic of the A/V and system benches) and wdlogic (the
// watchdog).
//   av_tests [media dir]   with a media dir, the MP3 indexer is also cross-checked against
//                          the files and params.txt written by tools/gen_media.py
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../src/avmath.h"
#include "../src/pixmath.h"
#include "../src/wdlogic.h"

static int g_checks, g_failed;

#define CHECK(cond, ...)                                                                                               \
    do {                                                                                                               \
        g_checks++;                                                                                                    \
        if (!(cond)) {                                                                                                 \
            g_failed++;                                                                                                \
            fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__);                                                       \
            fprintf(stderr, __VA_ARGS__);                                                                              \
            fputc('\n', stderr);                                                                                       \
        }                                                                                                              \
    } while (0)

static void sine_fill(int16_t *x, int n, int stride, int period, int amp, int phase) {
    for (int i = 0; i < n; i++) {
        x[i * stride] = (int16_t)lround(amp * sin(2 * M_PI * (i + phase) / period));
    }
}

static void test_params(void) {
    char text[] = "format=x\r\nsr=44100\nnoequals\nneg=-12\nbad=12a\n=novalue\nempty=\n";
    Params p;
    CHECK(params_parse(&p, text) == 5, "params count %d", p.n);
    CHECK(strcmp(params_str(&p, "format"), "x") == 0, "CRLF stripped");
    CHECK(params_int(&p, "sr", 0) == 44100, "int");
    CHECK(params_int(&p, "neg", 0) == -12, "negative int");
    CHECK(params_int(&p, "bad", 7) == 7, "non-number gives default");
    CHECK(params_int(&p, "empty", 9) == 9, "empty gives default");
    CHECK(params_str(&p, "missing") == NULL, "missing key");
}

static void test_mp3_header(void) {
    Mp3Header h;
    const uint8_t a[4] = {0xFF, 0xFB, 0x90, 0x64}; // MPEG-1 L3 128k 44.1k joint stereo
    CHECK(mp3_parse_header(a, &h) == 0 && h.frame_bytes == 417 && h.samples == 1152 && h.channels == 2 &&
              h.side_info == 32 && h.sample_rate == 44100,
          "MPEG-1 header: bytes %d", h.frame_bytes);
    const uint8_t b[4] = {0xFF, 0xFB, 0x92, 0xC4}; // padding, mono
    CHECK(mp3_parse_header(b, &h) == 0 && h.frame_bytes == 418 && h.channels == 1 && h.side_info == 17,
          "padded mono header");
    const uint8_t c[4] = {0xFF, 0xF3, 0x80, 0x44}; // MPEG-2 L3 64k 22.05k
    CHECK(mp3_parse_header(c, &h) == 0 && h.sample_rate == 22050 && h.samples == 576 && h.frame_bytes == 208,
          "MPEG-2 header: sr %d bytes %d", h.sample_rate, h.frame_bytes);
    const uint8_t d[4] = {0xFF, 0xFD, 0x90, 0x64}; // layer II
    CHECK(mp3_parse_header(d, &h) == -1, "layer II rejected");
    const uint8_t e[4] = {0xFF, 0xFB, 0xF0, 0x64}; // bad bitrate
    CHECK(mp3_parse_header(e, &h) == -1, "bitrate 15 rejected");
}

static void test_mp3_index_synthetic(void) {
    static uint8_t s[16 + 418 * 6 + 128];
    memset(s, 0, sizeof(s));
    // ID3v2 with a 6-byte body.
    memcpy(s, "ID3\x03\x00\x00\x00\x00\x00\x06", 10);
    size_t p = 16;
    for (int f = 0; f < 6; f++) {
        s[p] = 0xFF;
        s[p + 1] = 0xFB;
        s[p + 2] = 0x90;
        s[p + 3] = 0x64;
        if (f == 0) {
            uint8_t *x = s + p + 4 + 32;
            memcpy(x, "Info", 4);
            x[7] = 0x0F; // frames, bytes, TOC, quality present
            uint8_t *lame = x + 8 + 4 + 4 + 100 + 4;
            memcpy(lame, "LAME3.100", 9);
            lame[21] = 0x24; // delay 576 = 0x240, padding 0x2E1 = 737
            lame[22] = 0x02;
            lame[23] = 0xE1;
        }
        p += 417;
    }
    memcpy(s + p, "TAG", 3);
    uint32_t off[8];
    uint16_t sz[8];
    Mp3Index ix = {off, sz, 8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
    CHECK(mp3_index_build(&ix, s, p + 128) == 0, "index builds");
    CHECK(ix.count == 5 && ix.info_frame && ix.lame_tag && ix.enc_delay == 576 && ix.enc_padding == 737,
          "info frame skipped, LAME delay %d padding %d count %d", ix.enc_delay, ix.enc_padding, ix.count);
    CHECK(ix.audio_start == 16 + 417 && ix.offset[0] == 16 + 417 && ix.audio_end == 16 + 6 * 417, "offsets");
    Mp3Index small = {off, sz, 3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
    CHECK(mp3_index_build(&small, s, p) == -2, "capacity overflow reported");
}

static long file_read(const char *path, uint8_t **out) {
    FILE *f = fopen(path, "rb");
    if (!f) {
        return -1;
    }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    *out = (uint8_t *)malloc((size_t)n + 1);
    if (fread(*out, 1, (size_t)n, f) != (size_t)n) {
        n = -1;
    }
    (*out)[n < 0 ? 0 : n] = 0;
    fclose(f);
    return n;
}

static void test_media(const char *dir) {
    char path[512];
    snprintf(path, sizeof(path), "%s/params.txt", dir);
    uint8_t *txt = NULL;
    CHECK(file_read(path, &txt) > 0, "read %s", path);
    if (!txt) {
        return;
    }
    Params p;
    CHECK(params_parse(&p, (char *)txt) > 20, "params.txt parses");
    static const char *names[] = {"loop", "mp3loop", "bgm_a", "bgm_b"};
    for (int i = 0; i < 4; i++) {
        char key[64];
        snprintf(path, sizeof(path), "%s/%s.mp3", dir, names[i]);
        uint8_t *data = NULL;
        const long n = file_read(path, &data);
        CHECK(n > 0, "read %s", path);
        if (n <= 0) {
            continue;
        }
        static uint32_t off[4096];
        static uint16_t sz[4096];
        Mp3Index ix = {off, sz, 4096, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
        CHECK(mp3_index_build(&ix, data, (size_t)n) == 0, "%s indexes", names[i]);
        snprintf(key, sizeof(key), "%s.enc_delay", names[i]);
        CHECK(ix.enc_delay == params_int(&p, key, -1), "%s: C delay %d vs params %lld", names[i], ix.enc_delay,
              params_int(&p, key, -1));
        snprintf(key, sizeof(key), "%s.enc_padding", names[i]);
        CHECK(ix.enc_padding == params_int(&p, key, -1), "%s padding", names[i]);
        snprintf(key, sizeof(key), "%s.frames", names[i]);
        CHECK(ix.count == params_int(&p, key, -1), "%s: C frames %d vs params %lld", names[i], ix.count,
              params_int(&p, key, -1));
        snprintf(key, sizeof(key), "%s.samples", names[i]);
        CHECK((long long)ix.count * 1152 == ix.enc_delay + params_int(&p, key, -1) + ix.enc_padding,
              "%s: frames * 1152 = delay + samples + padding", names[i]);
        free(data);
    }
    free(txt);
}

static void test_seam(void) {
    enum { N = 20000 };
    static int16_t x[N * 2];
    sine_fill(x, N, 2, 100, 8192, 0);
    CHECK(seam_peak(x, N, 2, 100, NULL) <= 2, "clean sine residual %d", seam_peak(x, N, 2, 100, NULL));
    SeamScan s;
    seam_init(&s, 100, 64, 16, 0);
    seam_feed(&s, x, 7000, 2);
    seam_feed(&s, x + 2 * 7000, N - 7000, 2); // chunked feeding = one stream
    CHECK(s.events == 0 && s.peak <= 2, "no events in a clean sine (peak %d)", s.peak);
    // Phase jump: drop 7 samples at 10000.
    static int16_t y[N];
    for (int i = 0; i < N; i++) {
        y[i] = (int16_t)lround(8192 * sin(2 * M_PI * (i < 10000 ? i : i + 7) / 100));
    }
    seam_init(&s, 100, 64, 16, 0);
    seam_feed(&s, y, N, 1);
    CHECK(s.events == 1 && s.event_at[0] >= 10000 && s.event_at[0] <= 10002, "phase jump found at %lld (%d events)",
          (long long)s.event_at[0], s.events);
    CHECK(s.peak > 500, "phase-jump residual %d", s.peak);
    // Gap of 300 silent samples.
    for (int i = 0; i < N; i++) {
        y[i] = (int16_t)((i >= 5000 && i < 5300) ? 0 : lround(8192 * sin(2 * M_PI * i / 100)));
    }
    seam_init(&s, 100, 64, 16, 0);
    seam_feed(&s, y, N, 1);
    CHECK(s.events == 1 && s.longest_run >= 300 && s.longest_run < 310, "gap (edges merge): %d events, run %lld",
          s.events, (long long)s.longest_run);
    seam_init(&s, 100, 64, 16, 6000);
    seam_feed(&s, y, N, 1);
    CHECK(s.events == 0, "events before ignore_until are not counted");
}

static void test_xcorr_goertzel(void) {
    enum { NX = 12000, NR = 1024 };
    static int16_t x[NX], ref[NR];
    uint32_t st = 99;
    for (int i = 0; i < NX; i++) {
        x[i] = (int16_t)((int)(xs32(&st) % 2001) - 1000);
    }
    for (int i = 0; i < NR; i++) {
        ref[i] = (int16_t)((int)(xs32(&st) % 20001) - 10000);
        x[1234 + i] = (int16_t)(x[1234 + i] / 2 + ref[i] / 2);
    }
    int lag = -1;
    float conf = 0;
    CHECK(xcorr_best_lag(x, 1, NX, ref, NR, 0, NX - NR, &lag, &conf) == 0 && lag == 1234 && conf > 3.0f,
          "xcorr lag %d confidence %.2f", lag, conf);
    CHECK(xcorr_best_lag(x, 1, NX, ref, NR, 0, NX - NR + 1, &lag, &conf) == -1, "xcorr range check");

    static int16_t s[4400 * 2];
    for (int i = 0; i < 4400; i++) {
        const double v = 8192 * sin(2 * M_PI * i / 100) + 4096 * sin(2 * M_PI * i / 80 + 1.0);
        s[2 * i] = (int16_t)lround(v);
        s[2 * i + 1] = 0;
    }
    const float a = goertzel_amp(s, 2, 4400, 100.0f), b = goertzel_amp(s, 2, 4400, 80.0f);
    CHECK(fabsf(a - 8192) < 20 && fabsf(b - 4096) < 20, "goertzel %.1f %.1f", a, b);
}

static void test_fifo_seek(void) {
    int16_t st[2 * 10];
    PcmFifo f;
    fifo_init(&f, st, 10);
    int16_t in[2 * 7], out[2 * 10];
    int next = 0, expect = 0, bad = 0;
    for (int round = 0; round < 50; round++) {
        for (int i = 0; i < 7; i++) {
            in[2 * i] = (int16_t)(next + i);
            in[2 * i + 1] = (int16_t)-(next + i);
        }
        next += fifo_push(&f, in, 7);
        const int got = fifo_pull(&f, out, 4 + round % 5);
        for (int i = 0; i < got; i++) {
            bad += out[2 * i] != expect || out[2 * i + 1] != -expect;
            expect++;
        }
    }
    CHECK(bad == 0 && f.count == next - expect, "fifo order across wraparound (%d bad)", bad);
    SeekPlan p = seek_plan(45982, 1152, 2);
    CHECK(p.frame == 39 && p.skip == 1054 && p.prime_from == 37, "seek plan %d %d %d", p.frame, p.skip, p.prime_from);
    p = seek_plan(1000, 1152, 2);
    CHECK(p.frame == 0 && p.skip == 1000 && p.prime_from == 0, "seek plan clamps priming at frame 0");
}

static void test_cells_onset(void) {
    static uint32_t fb[512 * 32];
    int bad = 0;
    for (int idx = 0; idx < 4096; idx += 7) {
        uint8_t bits[16];
        cells_bits(idx, bits);
        for (int k = 0; k < 16; k++) {
            for (int x = k * 30 + 4; x < k * 30 + 26; x++) {
                // Slight noise around black/white, as after decoding.
                fb[16 * 512 + x] = bits[k] ? 0xFFE8EAE6u : 0xFF141210u;
            }
        }
        bad += cells_read(fb, 512, 16, 30, 16) != idx;
    }
    CHECK(bad == 0, "cells round trip (%d bad)", bad);
    int undetected = 0;
    for (int k = 0; k < 16; k++) { // every single flipped cell must be caught
        for (int x = k * 30 + 4; x < k * 30 + 26; x++) {
            fb[16 * 512 + x] ^= 0x0000FF00u;
        }
        undetected += cells_read(fb, 512, 16, 30, 16) != -1;
        for (int x = k * 30 + 4; x < k * 30 + 26; x++) {
            fb[16 * 512 + x] ^= 0x0000FF00u;
        }
    }
    CHECK(undetected == 0, "every single corrupted cell is detected by the check bits (%d not)", undetected);
    memset(fb, 0, sizeof(fb));
    CHECK(cells_read(fb, 512, 16, 30, 16) == -1, "an all-black band is not a valid index");

    enum { N = 44100 };
    static int16_t a[N * 2];
    for (int i = 0; i < N; i++) {
        double v = 1000 * sin(2 * M_PI * i * 220.0 / 44100);
        for (int b = 0; b < 3; b++) {
            const int s0 = 5000 + b * 13000;
            if (i >= s0 && i < s0 + 4410) {
                v += 16384 * sin(2 * M_PI * 1000.0 * (i - s0) / 44100) * fmin(1.0, (i - s0) / 88.0);
            }
        }
        a[2 * i] = a[2 * i + 1] = (int16_t)lround(v);
    }
    OnsetDet d;
    onset_init(&d, 6000, 4410);
    onset_feed(&d, a, 20000, 2);
    onset_feed(&d, a + 40000, N - 20000, 2);
    CHECK(d.count == 3, "3 beeps found (%d)", d.count);
    int off_bad = 0;
    for (int b = 0; b < d.count && b < 3; b++) {
        const long long e = d.at[b] - (5000 + b * 13000);
        off_bad += e < 0 || e > 60;
    }
    CHECK(off_bad == 0, "onsets within 60 samples of the beep start");
}

static uint32_t rd32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

static void test_png(int w, int h) {
    uint8_t *rgb = (uint8_t *)malloc((size_t)w * h * 3);
    for (int i = 0; i < w * h * 3; i++) {
        rgb[i] = (uint8_t)(i * 7 + i / 3);
    }
    const size_t cap = png_stored_bound(w, h);
    uint8_t *png = (uint8_t *)malloc(cap);
    const size_t n = png_stored_rgb(png, cap, rgb, w, h);
    CHECK(n > 0 && n <= cap, "png size %zu cap %zu", n, cap);
    CHECK(memcmp(png, "\x89PNG\r\n\x1a\n", 8) == 0, "png signature");
    // Walk the chunks, verify CRCs, collect the zlib stream.
    size_t p = 8;
    uint8_t *z = (uint8_t *)malloc(n);
    size_t zn = 0;
    int chunks = 0, crc_bad = 0, ihdr_ok = 0;
    while (p + 12 <= n) {
        const uint32_t len = rd32(png + p);
        if (crc32_buf(png + p + 4, len + 4) != rd32(png + p + 8 + len)) {
            crc_bad++;
        }
        if (memcmp(png + p + 4, "IHDR", 4) == 0) {
            ihdr_ok = rd32(png + p + 8) == (uint32_t)w && rd32(png + p + 12) == (uint32_t)h && png[p + 16] == 8 &&
                      png[p + 17] == 2;
        }
        if (memcmp(png + p + 4, "IDAT", 4) == 0) {
            memcpy(z + zn, png + p + 8, len);
            zn += len;
        }
        chunks++;
        p += 12 + len;
    }
    CHECK(p == n && chunks == 3 && crc_bad == 0 && ihdr_ok, "png chunks %d crc_bad %d ihdr %d", chunks, crc_bad,
          ihdr_ok);
    // Inflate the stored blocks.
    CHECK(zn > 6 && ((z[0] << 8) | z[1]) % 31 == 0 && (z[0] & 0x0F) == 8, "zlib header");
    const size_t raw_n = (size_t)h * (1 + 3 * (size_t)w);
    uint8_t *raw = (uint8_t *)malloc(raw_n);
    size_t q = 2, r = 0;
    int final = 0, block_bad = 0;
    while (!final && q + 5 <= zn) {
        final = z[q] & 1;
        block_bad += (z[q] & 6) != 0;
        const unsigned len = z[q + 1] | (z[q + 2] << 8), nlen = z[q + 3] | (z[q + 4] << 8);
        block_bad += (len ^ 0xFFFF) != nlen || r + len > raw_n;
        if (r + len <= raw_n) {
            memcpy(raw + r, z + q + 5, len);
        }
        r += len;
        q += 5 + len;
    }
    CHECK(final && block_bad == 0 && r == raw_n && q + 4 == zn, "stored blocks (%d bad, %zu/%zu)", block_bad, r, raw_n);
    CHECK(rd32(z + q) == adler32_buf(raw, raw_n), "adler32");
    int pix_bad = 0;
    for (int y = 0; y < h; y++) {
        pix_bad += raw[(size_t)y * (1 + 3 * w)] != 0;
        pix_bad += memcmp(raw + (size_t)y * (1 + 3 * w) + 1, rgb + (size_t)y * w * 3, (size_t)w * 3) != 0;
    }
    CHECK(pix_bad == 0, "png rows round trip (%dx%d)", w, h);
    CHECK(png_stored_rgb(png, cap - 1, rgb, w, h) == 0, "png refuses a short buffer");
    free(raw);
    free(z);
    free(png);
    free(rgb);
}

static void test_misc(void) {
    CHECK(load_permille(500, 1000) == 500 && load_permille(1200, 1000) == 0 && load_permille(0, 1000) == 1000 &&
              load_permille(5, 0) == 0,
          "load_permille");
    CHECK(xfade_gain_q15(0, 100) == 32768 && xfade_gain_q15(50, 100) == 16384 && xfade_gain_q15(100, 100) == 0 &&
              xfade_gain_q15(-5, 100) == 32768,
          "xfade gain");
    CHECK(adler32_buf((const uint8_t *)"Wikipedia", 9) == 0x11E60398u, "adler32 reference value");
    uint8_t v[48 + 32];
    memset(v, 0, sizeof(v));
    memcpy(v, "VAGp", 4);
    v[15] = 32;
    v[18] = 0xAC;
    v[19] = 0x44;
    const uint8_t *d;
    int bytes, rate;
    CHECK(vag_parse(v, sizeof(v), &d, &bytes, &rate) == 0 && bytes == 32 && rate == 44100 && d == v + 48, "vag_parse");
    v[15] = 48;
    CHECK(vag_parse(v, sizeof(v), &d, &bytes, &rate) == -1, "vag_parse size check");
}

// A PSF with the entries the firmware writes into a save's PARAM.SFO (layout as tools/sfo.py
// reads it): string 0x0204, special string 0x0004, int 0x0404.
static size_t sfo_build(uint8_t *out) {
    static const struct {
        const char *key;
        int fmt;
        const char *val;
        uint32_t ival;
    } E[] = {{"CATEGORY", 0x0204, "MS", 0},
             {"PARENTAL_LEVEL", 0x0404, NULL, 1},
             {"SAVEDATA_DIRECTORY", 0x0204, "SUBA00001AUTO", 0},
             {"SAVEDATA_PARAMS", 0x0004, "A1B2", 0},
             {"TITLE", 0x0204, "Subahibi Stage 0", 0}};
    const int n = 5;
    uint8_t keys[256], data[512];
    size_t kl = 0, dl = 0;
    memset(out, 0, 1024);
    memcpy(out, "\0PSF", 4);
    out[4] = 1;
    for (int i = 0; i < n; i++) {
        uint8_t *e = out + 20 + 16 * i;
        e[0] = (uint8_t)kl;
        e[1] = (uint8_t)(kl >> 8);
        e[2] = (uint8_t)E[i].fmt;
        e[3] = (uint8_t)(E[i].fmt >> 8);
        memcpy(keys + kl, E[i].key, strlen(E[i].key) + 1);
        kl += strlen(E[i].key) + 1;
        uint32_t len, max;
        if (E[i].fmt == 0x0404) {
            memcpy(data + dl, &E[i].ival, 4);
            len = max = 4;
        } else {
            len = (uint32_t)strlen(E[i].val) + (E[i].fmt == 0x0204 ? 1 : 0);
            max = (len + 3) & ~3u;
            memset(data + dl, 0, max);
            memcpy(data + dl, E[i].val, strlen(E[i].val));
        }
        memcpy(e + 4, &len, 4);
        memcpy(e + 8, &max, 4);
        const uint32_t off = (uint32_t)dl;
        memcpy(e + 12, &off, 4);
        dl += max;
    }
    const uint32_t key_start = 20 + 16 * (uint32_t)n, data_start = (uint32_t)((key_start + kl + 3) & ~(size_t)3);
    memcpy(out + 8, &key_start, 4);
    memcpy(out + 12, &data_start, 4);
    const uint32_t cnt = (uint32_t)n;
    memcpy(out + 16, &cnt, 4);
    memcpy(out + key_start, keys, kl);
    memcpy(out + data_start, data, dl);
    return data_start + dl;
}

static void test_sfo(void) {
    uint8_t sfo[1024];
    const size_t size = sfo_build(sfo);
    char v[64];
    CHECK(sfo_find_str(sfo, size, "TITLE", v, sizeof(v)) == 0 && strcmp(v, "Subahibi Stage 0") == 0, "TITLE '%s'", v);
    CHECK(sfo_find_str(sfo, size, "CATEGORY", v, sizeof(v)) == 0 && strcmp(v, "MS") == 0, "CATEGORY");
    CHECK(sfo_find_str(sfo, size, "SAVEDATA_PARAMS", v, sizeof(v)) == 0 && strcmp(v, "A1B2") == 0,
          "special string (0x0004) read up to its length");
    CHECK(sfo_find_str(sfo, size, "PARENTAL_LEVEL", v, sizeof(v)) == -1, "an int is not a string");
    CHECK(sfo_find_str(sfo, size, "TITL", v, sizeof(v)) == -1, "a key prefix does not match");
    CHECK(sfo_find_str(sfo, size, "MISSING", v, sizeof(v)) == -1, "missing key");
    char small[5];
    CHECK(sfo_find_str(sfo, size, "TITLE", small, sizeof(small)) == 0 && strcmp(small, "Suba") == 0,
          "value cut to the buffer");
    CHECK(sfo_find_str(sfo, 40, "TITLE", v, sizeof(v)) == -1, "truncated file: tables outside the data");
    sfo[1] = 'X';
    CHECK(sfo_find_str(sfo, size, "TITLE", v, sizeof(v)) == -1, "bad magic");
}

static void test_watchdog(void) {
    const uint32_t T = 20000000u, GAP = 2000000u, TICK = 250000u;
    WdState w;
    // Fed regularly: never fires over 10 minutes; the longest stall is one feed period.
    wd_init(&w, 0, T, GAP);
    int fired = 0;
    uint32_t now = 0;
    for (int i = 0; i < 2400; i++) {
        now += TICK;
        if (i % 4 == 0) {
            wd_feed(&w, now);
        }
        fired += wd_tick(&w, now, 7);
    }
    CHECK(fired == 0 && w.max_stall_us <= 4 * TICK && w.suspend_gaps == 0, "fed watchdog: fired %d, stall %u", fired,
          (unsigned)w.max_stall_us);
    // Stuck: fires once, at the first tick past the timeout, and records the stage.
    wd_init(&w, 1000, T, GAP);
    now = 1000;
    int first = -1;
    fired = 0;
    for (int i = 1; i <= 200; i++) {
        now += TICK;
        if (wd_tick(&w, now, 42)) {
            fired++;
            if (first < 0) {
                first = i;
            }
        }
    }
    CHECK(fired == 1 && first == (int)(T / TICK) + 1 && w.max_stall_stage == 42, "stuck: fired %d at tick %d", fired,
          first);
    // Long legitimate wait that feeds (an owner prompt): no fire.
    wd_init(&w, 0, T, GAP);
    now = 0;
    fired = 0;
    for (int i = 0; i < 4000; i++) { // ~17 minutes
        now += TICK;
        if (i % 20 == 0) { // a checkpoint every 5 s
            wd_feed(&w, now);
        }
        fired += wd_tick(&w, now, 1);
    }
    CHECK(fired == 0, "prompt that feeds every 5 s");
    // The PSP sleeps 60 s (the watchdog does not run): the gap is not a stall.
    wd_init(&w, 0, T, GAP);
    wd_tick(&w, TICK, 3);
    now = TICK + 60000000u;
    CHECK(wd_tick(&w, now, 3) == 0 && w.suspend_gaps == 1, "suspend gap ignored");
    fired = 0;
    for (int i = 0; i < 40; i++) { // 10 s more without a feed: still below the timeout
        now += TICK;
        fired += wd_tick(&w, now, 3);
    }
    CHECK(fired == 0, "10 s after a resume without a feed");
    // The 32-bit microsecond clock wraps (every 71.6 min): differences still hold.
    wd_init(&w, 0xFFFFFFFFu - 1000000u, T, GAP);
    now = 0xFFFFFFFFu - 1000000u;
    fired = 0;
    for (int i = 0; i < 60; i++) { // 15 s across the wrap, unfed
        now += TICK;
        fired += wd_tick(&w, now, 0);
    }
    CHECK(fired == 0 && w.max_stall_us == 60 * TICK, "wrap: stall %u", (unsigned)w.max_stall_us);
    for (int i = 0; i < 30; i++) { // 7.5 s more: past 20 s
        now += TICK;
        fired += wd_tick(&w, now, 0);
    }
    CHECK(fired == 1, "wrap: fires after 20 s");
    // A feed stamped after the tick's clock read is no stall (and no fire).
    wd_init(&w, 5000000u, T, GAP);
    wd_feed(&w, 5000000u + 300u);
    CHECK(wd_tick(&w, 5000000u + 100u, 0) == 0 && w.max_stall_us == 0, "feed newer than the tick");
}

int main(int argc, char **argv) {
    test_params();
    test_mp3_header();
    test_mp3_index_synthetic();
    test_seam();
    test_xcorr_goertzel();
    test_fifo_seek();
    test_cells_onset();
    test_png(3, 2);
    test_png(144, 80);
    test_png(200, 120); // > 65535 raw bytes: several stored blocks
    test_misc();
    test_sfo();
    test_watchdog();
    if (argc > 1) {
        test_media(argv[1]);
    }
    printf("av_tests: %d checks, %d failed\n", g_checks, g_failed);
    return g_failed ? 1 : 0;
}
