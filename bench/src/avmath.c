// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "avmath.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "pixmath.h"

// ---- params --------------------------------------------------------------------------------

int params_parse(Params *p, char *text) {
    p->n = 0;
    char *line = text;
    while (line && *line) {
        char *nl = strchr(line, '\n');
        if (nl) {
            *nl = '\0';
        }
        size_t len = strlen(line);
        if (len && line[len - 1] == '\r') {
            line[len - 1] = '\0';
        }
        char *eq = strchr(line, '=');
        if (eq && eq != line) {
            if (p->n >= PARAMS_MAX) {
                return -1;
            }
            *eq = '\0';
            p->key[p->n] = line;
            p->val[p->n] = eq + 1;
            p->n++;
        }
        line = nl ? nl + 1 : NULL;
    }
    return p->n;
}

const char *params_str(const Params *p, const char *key) {
    for (int i = 0; i < p->n; i++) {
        if (strcmp(p->key[i], key) == 0) {
            return p->val[i];
        }
    }
    return NULL;
}

long long params_int(const Params *p, const char *key, long long def) {
    const char *v = params_str(p, key);
    if (!v || !*v) {
        return def;
    }
    int neg = 0;
    if (*v == '-') {
        neg = 1;
        v++;
    }
    long long r = 0;
    for (; *v; v++) {
        if (*v < '0' || *v > '9') {
            return def;
        }
        r = r * 10 + (*v - '0');
    }
    return neg ? -r : r;
}

// ---- MP3 -----------------------------------------------------------------------------------

static const uint16_t BR_MPEG1[16] = {0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0};
static const uint16_t BR_MPEG2[16] = {0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0};
static const uint32_t SR_MPEG1[3] = {44100, 48000, 32000};

int mp3_parse_header(const uint8_t h[4], Mp3Header *out) {
    if (h[0] != 0xFF || (h[1] & 0xE0) != 0xE0) {
        return -1;
    }
    const int ver = (h[1] >> 3) & 3; // 3 MPEG-1, 2 MPEG-2, 0 MPEG-2.5
    const int layer = (h[1] >> 1) & 3;
    const int bri = h[2] >> 4, sri = (h[2] >> 2) & 3, pad = (h[2] >> 1) & 1;
    if (ver == 1 || layer != 1 || bri == 0 || bri == 15 || sri == 3) {
        return -1;
    }
    const int mpeg1 = ver == 3;
    const int mono = (h[3] >> 6) == 3;
    out->mpeg1 = mpeg1;
    out->bitrate_kbps = mpeg1 ? BR_MPEG1[bri] : BR_MPEG2[bri];
    out->sample_rate = (int)(SR_MPEG1[sri] >> (mpeg1 ? 0 : (ver == 2 ? 1 : 2)));
    out->channels = mono ? 1 : 2;
    out->samples = mpeg1 ? 1152 : 576;
    out->frame_bytes = (mpeg1 ? 144 : 72) * out->bitrate_kbps * 1000 / out->sample_rate + pad;
    out->side_info = mpeg1 ? (mono ? 17 : 32) : (mono ? 9 : 17);
    return 0;
}

static uint32_t be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

int mp3_index_build(Mp3Index *ix, const uint8_t *data, size_t n) {
    size_t p = 0;
    ix->count = 0;
    ix->info_frame = ix->lame_tag = 0;
    ix->enc_delay = ix->enc_padding = 0;
    ix->sample_rate = ix->channels = ix->samples_per_frame = 0;
    ix->audio_start = ix->audio_end = 0;
    if (n >= 10 && memcmp(data, "ID3", 3) == 0) {
        p = 10 + (((size_t)(data[6] & 0x7F) << 21) | ((size_t)(data[7] & 0x7F) << 14) |
                  ((size_t)(data[8] & 0x7F) << 7) | (data[9] & 0x7F));
        if (data[5] & 0x10) {
            p += 10; // footer
        }
    }
    int first = 1;
    while (p + 4 <= n) {
        Mp3Header h;
        if (mp3_parse_header(data + p, &h) != 0 || p + (size_t)h.frame_bytes > n) {
            break; // end of audio (ID3v1 tag, junk or a truncated frame)
        }
        if (first) {
            first = 0;
            ix->sample_rate = h.sample_rate;
            ix->channels = h.channels;
            ix->samples_per_frame = h.samples;
            const uint8_t *x = data + p + 4 + h.side_info;
            if (h.frame_bytes >= 4 + h.side_info + 8 && (memcmp(x, "Xing", 4) == 0 || memcmp(x, "Info", 4) == 0)) {
                ix->info_frame = 1;
                const uint32_t flags = be32(x + 4);
                size_t o =
                    8 + ((flags & 1) ? 4 : 0) + ((flags & 2) ? 4 : 0) + ((flags & 4) ? 100 : 0) + ((flags & 8) ? 4 : 0);
                if (4 + (size_t)h.side_info + o + 24 <= (size_t)h.frame_bytes && memcmp(x + o, "LAME", 4) == 0) {
                    const uint8_t *d = x + o + 21;
                    ix->lame_tag = 1;
                    ix->enc_delay = (d[0] << 4) | (d[1] >> 4);
                    ix->enc_padding = ((d[1] & 0xF) << 8) | d[2];
                }
                p += (size_t)h.frame_bytes;
                ix->audio_start = (uint32_t)p;
                continue;
            }
            ix->audio_start = (uint32_t)p;
        } else if (h.sample_rate != ix->sample_rate || h.channels != ix->channels) {
            return -3;
        }
        if (ix->count >= ix->cap) {
            return -2;
        }
        ix->offset[ix->count] = (uint32_t)p;
        ix->size[ix->count] = (uint16_t)h.frame_bytes;
        ix->count++;
        p += (size_t)h.frame_bytes;
        ix->audio_end = (uint32_t)p;
    }
    return ix->count > 0 ? 0 : -1;
}

// ---- seam analysis ---------------------------------------------------------------------------

static int32_t sine_c_q16(int period) {
    return (int32_t)lround(2.0 * cos(2.0 * 3.14159265358979323846 / (double)period) * 65536.0);
}

void seam_init(SeamScan *s, int period, int32_t thr, int32_t silent_thr, int64_t ignore_until) {
    memset(s, 0, sizeof(*s));
    s->c_q16 = sine_c_q16(period);
    s->thr = thr;
    s->silent_thr = silent_thr;
    s->ignore_until = ignore_until < 2 ? 2 : ignore_until;
}

static inline int32_t resid(int32_t x, int32_t h1, int32_t h2, int32_t c_q16) {
    const int64_t r = ((int64_t)x << 16) - (int64_t)c_q16 * h1 + ((int64_t)h2 << 16);
    return (int32_t)(r >= 0 ? (r + 32768) >> 16 : -((-r + 32768) >> 16));
}

void seam_feed(SeamScan *s, const int16_t *x, int n, int stride) {
    for (int i = 0; i < n; i++) {
        const int32_t v = x[i * stride];
        if (s->index >= s->ignore_until) {
            int32_t r = resid(v, s->h1, s->h2, s->c_q16);
            r = r < 0 ? -r : r;
            if (r > s->peak) {
                s->peak = r;
                s->peak_at = s->index;
            }
            if (r > s->thr) {
                if (s->events > 0 && s->index - s->event_at[(s->events - 1) % SEAM_MAX_EVENTS] < 512) {
                    int32_t *pk = &s->event_peak[(s->events - 1) % SEAM_MAX_EVENTS];
                    *pk = r > *pk ? r : *pk;
                } else {
                    // Keeps the first SEAM_MAX_EVENTS events; later ones are only counted.
                    if (s->events < SEAM_MAX_EVENTS) {
                        s->event_at[s->events] = s->index;
                        s->event_peak[s->events] = r;
                    }
                    s->events++;
                }
            }
            if ((v < 0 ? -v : v) <= s->silent_thr) {
                s->run++;
                if (s->run > s->longest_run) {
                    s->longest_run = s->run;
                    s->longest_run_end = s->index;
                }
            } else {
                s->run = 0;
            }
        }
        s->h2 = s->h1;
        s->h1 = v;
        s->index++;
    }
}

int32_t seam_peak(const int16_t *x, int n, int stride, int period, int *pos) {
    const int32_t c = sine_c_q16(period);
    int32_t peak = 0;
    int at = 0;
    for (int i = 2; i < n; i++) {
        int32_t r = resid(x[i * stride], x[(i - 1) * stride], x[(i - 2) * stride], c);
        r = r < 0 ? -r : r;
        if (r > peak) {
            peak = r;
            at = i;
        }
    }
    if (pos) {
        *pos = at;
    }
    return peak;
}

// ---- correlation / spectrum -----------------------------------------------------------------

int xcorr_best_lag(const int16_t *x, int stride, int nx, const int16_t *ref, int nref, int lag_lo, int lag_hi, int *lag,
                   float *confidence) {
    if (lag_lo < 0 || lag_hi < lag_lo || lag_hi + nref > nx) {
        return -1;
    }
    const int nl = lag_hi - lag_lo + 1;
    float *c = (float *)malloc((size_t)nl * sizeof(float));
    if (!c) {
        return -1;
    }
    int best = 0;
    for (int l = 0; l < nl; l++) {
        const int16_t *xp = x + (size_t)(lag_lo + l) * (size_t)stride;
        float acc = 0.0f;
        for (int i = 0; i < nref; i++) {
            acc += (float)xp[i * stride] * (float)ref[i];
        }
        c[l] = acc;
        if (acc > c[best]) {
            best = l;
        }
    }
    float second = 0.0f;
    for (int l = 0; l < nl; l++) {
        if ((l < best - 16 || l > best + 16) && fabsf(c[l]) > second) {
            second = fabsf(c[l]);
        }
    }
    *lag = lag_lo + best;
    *confidence = second > 0.0f ? c[best] / second : (c[best] > 0.0f ? 1e9f : 0.0f);
    free(c);
    return 0;
}

float goertzel_amp(const int16_t *x, int stride, int n, float period) {
    const float coeff = 2.0f * cosf(2.0f * 3.14159265f / period);
    float s1 = 0.0f, s2 = 0.0f;
    for (int i = 0; i < n; i++) {
        const float s0 = (float)x[i * stride] + coeff * s1 - s2;
        s2 = s1;
        s1 = s0;
    }
    float power = s1 * s1 + s2 * s2 - coeff * s1 * s2;
    if (power < 0.0f) {
        power = 0.0f;
    }
    return 2.0f * sqrtf(power) / (float)n;
}

// ---- PCM FIFO ----------------------------------------------------------------------------------

void fifo_init(PcmFifo *f, int16_t *storage, int cap_frames) {
    f->buf = storage;
    f->cap = cap_frames;
    f->rd = 0;
    f->count = 0;
}

int fifo_space(const PcmFifo *f) {
    return f->cap - f->count;
}

int fifo_push(PcmFifo *f, const int16_t *src, int frames) {
    if (frames > f->cap - f->count) {
        frames = f->cap - f->count;
    }
    for (int i = 0; i < frames; i++) {
        const int w = (f->rd + f->count + i) % f->cap;
        f->buf[2 * w] = src[2 * i];
        f->buf[2 * w + 1] = src[2 * i + 1];
    }
    f->count += frames;
    return frames;
}

int fifo_pull(PcmFifo *f, int16_t *dst, int frames) {
    if (frames > f->count) {
        frames = f->count;
    }
    for (int i = 0; i < frames; i++) {
        const int r = (f->rd + i) % f->cap;
        dst[2 * i] = f->buf[2 * r];
        dst[2 * i + 1] = f->buf[2 * r + 1];
    }
    f->rd = (f->rd + frames) % f->cap;
    f->count -= frames;
    return frames;
}

// ---- seek ------------------------------------------------------------------------------------

SeekPlan seek_plan(int64_t target, int samples_per_frame, int prime_frames) {
    SeekPlan p;
    p.frame = (int)(target / samples_per_frame);
    p.skip = (int)(target % samples_per_frame);
    p.prime_from = p.frame - prime_frames < 0 ? 0 : p.frame - prime_frames;
    return p;
}

// ---- cells -------------------------------------------------------------------------------------

static int cells_check(int index) {
    return ~((index >> 8) ^ (index >> 4) ^ index) & 0xF;
}

void cells_bits(int index, uint8_t bits[16]) {
    const int chk = cells_check(index);
    for (int k = 0; k < 12; k++) {
        bits[k] = (uint8_t)((index >> (11 - k)) & 1);
    }
    for (int k = 0; k < 4; k++) {
        bits[12 + k] = (uint8_t)((chk >> (3 - k)) & 1);
    }
}

int cells_read(const uint32_t *px, int stride, int cells, int cell_w, int y) {
    int idx = 0, chk = 0;
    for (int k = 0; k < cells && k < 16; k++) {
        const int x = k * cell_w + cell_w / 2;
        const uint32_t *row = px + (size_t)y * (size_t)stride;
        const int g = (int)(((row[x - 2] >> 8) & 0xFF) + ((row[x] >> 8) & 0xFF) + ((row[x + 2] >> 8) & 0xFF)) / 3;
        const int bit = g >= 128;
        if (k < 12) {
            idx = (idx << 1) | bit;
        } else {
            chk = (chk << 1) | bit;
        }
    }
    return chk == cells_check(idx) ? idx : -1;
}

// ---- onsets -------------------------------------------------------------------------------------

void onset_init(OnsetDet *d, int32_t thr, int quiet_samples) {
    memset(d, 0, sizeof(*d));
    d->thr = thr;
    d->quiet_needed = quiet_samples;
    d->quiet = quiet_samples;
}

void onset_feed(OnsetDet *d, const int16_t *x, int n, int stride) {
    for (int i = 0; i < n; i++) {
        const int32_t v = x[i * stride];
        if ((v < 0 ? -v : v) >= d->thr) {
            if (d->quiet >= d->quiet_needed && d->count < ONSET_MAX) {
                d->at[d->count++] = d->index;
            }
            d->quiet = 0;
        } else if (d->quiet < d->quiet_needed) {
            d->quiet++;
        }
        d->index++;
    }
}

// ---- PNG ----------------------------------------------------------------------------------------

uint32_t adler32_buf(const uint8_t *p, size_t n) {
    uint32_t a = 1, b = 0;
    while (n) {
        size_t k = n < 5552 ? n : 5552;
        n -= k;
        while (k--) {
            a += *p++;
            b += a;
        }
        a %= 65521u;
        b %= 65521u;
    }
    return (b << 16) | a;
}

size_t png_stored_bound(int w, int h) {
    const size_t raw = (size_t)h * (size_t)(1 + 3 * w);
    return 8 + 25 + 12 + 2 + raw + 5 * (raw / 65535 + 1) + 4 + 12;
}

static uint8_t *put32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
    return p + 4;
}

// Chunk CRC covers type and data (CRC-32, the same polynomial as crc32_buf).
static uint8_t *end_chunk(uint8_t *start_of_type, uint8_t *end_of_data) {
    return put32(end_of_data, crc32_buf(start_of_type, (size_t)(end_of_data - start_of_type)));
}

size_t png_stored_rgb(uint8_t *out, size_t cap, const uint8_t *rgb, int w, int h) {
    if (cap < png_stored_bound(w, h)) {
        return 0;
    }
    static const uint8_t sig[8] = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1A, '\n'};
    uint8_t *p = out;
    memcpy(p, sig, 8);
    p += 8;
    p = put32(p, 13);
    uint8_t *t = p;
    memcpy(p, "IHDR", 4);
    p = put32(p + 4, (uint32_t)w);
    p = put32(p, (uint32_t)h);
    *p++ = 8; // bit depth
    *p++ = 2; // RGB
    *p++ = 0;
    *p++ = 0;
    *p++ = 0;
    p = end_chunk(t, p);

    const size_t row = (size_t)(1 + 3 * w);
    const size_t raw = row * (size_t)h;
    const size_t blocks = (raw + 65534) / 65535;
    const size_t idat_len = 2 + raw + 5 * blocks + 4;
    p = put32(p, (uint32_t)idat_len);
    t = p;
    memcpy(p, "IDAT", 4);
    p += 4;
    *p++ = 0x78; // zlib: deflate, 32 KiB window
    *p++ = 0x01; // no preset dictionary, fastest; (0x7801 % 31 == 0)
    uint32_t a = 1, b = 0;
    size_t done = 0;
    for (size_t blk = 0; blk < blocks; blk++) {
        const size_t len = raw - done < 65535 ? raw - done : 65535;
        *p++ = (uint8_t)(blk + 1 == blocks ? 1 : 0); // BFINAL, BTYPE 00 (stored)
        *p++ = (uint8_t)(len & 0xFF);
        *p++ = (uint8_t)(len >> 8);
        *p++ = (uint8_t)(~len & 0xFF);
        *p++ = (uint8_t)((~len >> 8) & 0xFF);
        for (size_t i = 0; i < len; i++) {
            const size_t o = done + i;
            const size_t y = o / row, x = o % row;
            const uint8_t v = x == 0 ? 0 : rgb[y * (size_t)w * 3 + (x - 1)];
            *p++ = v;
            a = (a + v) % 65521u;
            b = (b + a) % 65521u;
        }
        done += len;
    }
    p = put32(p, (b << 16) | a);
    p = end_chunk(t, p);
    p = put32(p, 0);
    t = p;
    memcpy(p, "IEND", 4);
    p = end_chunk(t, p + 4);
    return (size_t)(p - out);
}

// ---- misc -----------------------------------------------------------------------------------------

int load_permille(uint64_t loaded, uint64_t idle) {
    if (idle == 0) {
        return 0;
    }
    if (loaded >= idle) {
        return 0;
    }
    return (int)(1000 - loaded * 1000 / idle);
}

int32_t xfade_gain_q15(int64_t pos, int64_t len) {
    if (pos <= 0) {
        return 32768;
    }
    if (pos >= len) {
        return 0;
    }
    return (int32_t)(32768 - pos * 32768 / len);
}

int vag_parse(const uint8_t *data, size_t n, const uint8_t **adpcm, int *bytes, int *rate) {
    if (n < 48 || memcmp(data, "VAGp", 4) != 0) {
        return -1;
    }
    const uint32_t size = be32(data + 12);
    if (48 + (size_t)size > n || size % 16 != 0 || size == 0) {
        return -1;
    }
    *adpcm = data + 48;
    *bytes = (int)size;
    *rate = (int)be32(data + 16);
    return 0;
}

// ---- PARAM.SFO ---------------------------------------------------------------------------------

static uint32_t rd_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

int sfo_find_str(const uint8_t *data, size_t size, const char *key, char *out, size_t n) {
    if (n == 0) {
        return -1;
    }
    out[0] = '\0';
    if (!data || size < 20 || memcmp(data, "\0PSF", 4) != 0) {
        return -1;
    }
    const uint32_t key_start = rd_le32(data + 8), data_start = rd_le32(data + 12), count = rd_le32(data + 16);
    if (key_start > size || data_start > size || count > (size - 20) / 16) {
        return -1;
    }
    const size_t klen = strlen(key);
    for (uint32_t i = 0; i < count; i++) {
        const uint8_t *e = data + 20 + 16 * (size_t)i;
        const uint32_t key_off = (uint32_t)e[0] | ((uint32_t)e[1] << 8), fmt = (uint32_t)e[2] | ((uint32_t)e[3] << 8);
        const uint32_t len = rd_le32(e + 4), data_off = rd_le32(e + 12);
        const size_t kpos = (size_t)key_start + key_off;
        if (kpos + klen + 1 > size || memcmp(data + kpos, key, klen + 1) != 0) {
            continue;
        }
        if (fmt != 0x0204 && fmt != 0x0004) {
            return -1;
        }
        const size_t dpos = (size_t)data_start + data_off;
        if (dpos > size || len > size - dpos) {
            return -1;
        }
        size_t m = 0;
        while (m < len && m + 1 < n && data[dpos + m] != 0) {
            out[m] = (char)data[dpos + m];
            m++;
        }
        out[m] = '\0';
        return 0;
    }
    return -1;
}
