// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Pure logic of the A/V and system benches, shared by the PSP code and the host unit tests:
// media parameter files, MP3 frame indexing (LAME tag), seam/discontinuity analysis of a
// pure tone, cross-correlation, Goertzel amplitude, a stereo PCM FIFO, loop seek planning,
// the video frame-index cells, beep onset detection, a stored-deflate PNG encoder, VAG
// headers, PARAM.SFO lookup. No PSPSDK dependency.
#ifndef BENCH_AVMATH_H
#define BENCH_AVMATH_H

#include <stddef.h>
#include <stdint.h>

// ---- key=value parameter file (media/params.txt) ----------------------------------------
#define PARAMS_MAX 192
typedef struct {
    const char *key[PARAMS_MAX];
    const char *val[PARAMS_MAX];
    int n;
} Params;
// Parses in place (NULs are written into text). Lines without '=' are ignored.
// Returns the number of entries, or -1 if there are more than PARAMS_MAX.
int params_parse(Params *p, char *text);
const char *params_str(const Params *p, const char *key);
// def when the key is missing or not a number.
long long params_int(const Params *p, const char *key, long long def);

// ---- MP3 ---------------------------------------------------------------------------------
typedef struct {
    int mpeg1; // 1 MPEG-1, 0 MPEG-2/2.5
    int bitrate_kbps;
    int sample_rate;
    int channels;
    int frame_bytes;
    int samples;   // per frame: 1152 (MPEG-1) or 576
    int side_info; // bytes of side information after the 4-byte header
} Mp3Header;
// Layer III only. 0 on success, -1 if h is not a valid frame header.
int mp3_parse_header(const uint8_t h[4], Mp3Header *out);

typedef struct {
    uint32_t *offset; // caller-provided arrays of capacity cap
    uint16_t *size;
    int cap;
    int count;      // audio frames (an Info/Xing frame is not counted)
    int info_frame; // the stream starts with an Info/Xing frame (skipped)
    int lame_tag;   // that frame carries a LAME extension
    int enc_delay;  // from the LAME tag (samples), else 0
    int enc_padding;
    int sample_rate, channels, samples_per_frame;
    uint32_t audio_start; // byte offset of the first audio frame
    uint32_t audio_end;   // byte offset after the last frame
} Mp3Index;
// Indexes every frame after an optional ID3v2 tag. Returns 0, or a negative error:
// -1 no frame sync, -2 more frames than cap, -3 frames change format mid-stream.
int mp3_index_build(Mp3Index *ix, const uint8_t *data, size_t n);

// The ISO Layer III synthesis delay that LAME's delay field does not include.
#define MP3_DECODER_DELAY 529

// ---- tone seam analysis --------------------------------------------------------------------
// A pure sine x[n] = A sin(w n + p) satisfies x[n] - 2cos(w) x[n-1] + x[n-2] = 0, so the
// residual is ~0 (coding noise only) except where the waveform jumps: a click, a gap, a
// phase step. SeamScan feeds a stream through that predictor and records where the
// residual exceeds a threshold ("events"), its peak, and the longest near-silent run.
#define SEAM_MAX_EVENTS 16
typedef struct {
    int32_t c_q16;
    int32_t h1, h2;
    int64_t index;        // samples consumed so far
    int64_t ignore_until; // residuals before this index are not evaluated
    int32_t thr;
    int32_t peak; // largest |residual| at or after ignore_until
    int64_t peak_at;
    int events; // events, merged when closer than 512 samples
    int64_t event_at[SEAM_MAX_EVENTS];
    int32_t event_peak[SEAM_MAX_EVENTS];
    int32_t silent_thr;
    int64_t run, longest_run, longest_run_end;
} SeamScan;
void seam_init(SeamScan *s, int period, int32_t thr, int32_t silent_thr, int64_t ignore_until);
void seam_feed(SeamScan *s, const int16_t *x, int n, int stride);
// Largest |residual| of a buffer region (no state), for baselines; pos may be NULL.
int32_t seam_peak(const int16_t *x, int n, int stride, int period, int *pos);

// ---- correlation / spectrum ----------------------------------------------------------------
// Lag in [lag_lo, lag_hi] maximising sum x[(lag + i) * stride] * ref[i], i < nref; every
// lag must keep the window inside x (nx samples). confidence = best / best outside +-16
// lags (>= 1). Returns 0, or -1 on a bad range.
int xcorr_best_lag(const int16_t *x, int stride, int nx, const int16_t *ref, int nref, int lag_lo, int lag_hi, int *lag,
                   float *confidence);
// Peak amplitude of the sinusoid with `period` samples in x[0..n) (n a whole number of periods
// gives an exact, leakage-free estimate).
float goertzel_amp(const int16_t *x, int stride, int n, float period);

// ---- stereo PCM FIFO (frames = L/R int16 pairs) -----------------------------------------
typedef struct {
    int16_t *buf;
    int cap; // frames
    int rd;
    int count;
} PcmFifo;
void fifo_init(PcmFifo *f, int16_t *storage, int cap_frames);
int fifo_space(const PcmFifo *f);
int fifo_push(PcmFifo *f, const int16_t *src, int frames); // returns frames pushed
int fifo_pull(PcmFifo *f, int16_t *dst, int frames);       // returns frames pulled

// ---- sample-exact seek in a frame-based decoder ------------------------------------------
// To output decoded sample `target` (decoded timeline, i.e. including the decoder delay):
// decode frames prime_from .. frame-1 and drop them (they rebuild the decoder state: bit
// reservoir and filterbank overlap), decode `frame`, skip `skip` samples of it.
typedef struct {
    int frame;
    int skip;
    int prime_from;
} SeekPlan;
SeekPlan seek_plan(int64_t target, int samples_per_frame, int prime_frames);

// ---- video frame index cells -----------------------------------------------------------------
// 16 cells across the top band: bits 0..11 the frame index MSB first, 12..15 the complement
// of the XOR of its three nibbles (catches any single wrong cell; an all-black band is
// invalid). px: 8888 pixels (R in bits 0-7); the cell centre and +-2 px are read.
// Returns the index, or -1 if the check bits do not match.
int cells_read(const uint32_t *px, int stride, int cells, int cell_w, int y);
void cells_bits(int index, uint8_t bits[16]);

// ---- beep onsets ------------------------------------------------------------------------------
#define ONSET_MAX 64
typedef struct {
    int32_t thr;
    int quiet_needed; // samples below thr before a new onset may start
    int quiet;
    int64_t index;
    int count;
    int64_t at[ONSET_MAX];
} OnsetDet;
void onset_init(OnsetDet *d, int32_t thr, int quiet_samples);
void onset_feed(OnsetDet *d, const int16_t *x, int n, int stride);

// ---- PNG (RGB8, filter 0, stored deflate blocks: no compressor needed) -------------------
size_t png_stored_bound(int w, int h);
// Returns the PNG size, or 0 if cap is too small.
size_t png_stored_rgb(uint8_t *out, size_t cap, const uint8_t *rgb, int w, int h);
uint32_t adler32_buf(const uint8_t *p, size_t n);

// ---- PARAM.SFO (PSF) ---------------------------------------------------------------------------
// Copies the string value of `key` (format 0x0204 or 0x0004) into out, NUL-terminated and cut
// to n-1 bytes. 0 on success, -1 if data is not a PSF, the key is missing or is not a string,
// or a table points outside the data.
int sfo_find_str(const uint8_t *data, size_t size, const char *key, char *out, size_t n);

// ---- misc --------------------------------------------------------------------------------------
// CPU load in permille from idle-loop counts per second (loaded vs. idle), clamped 0..1000.
int load_permille(uint64_t loaded, uint64_t idle);
// Linear crossfade gain in Q15: 32768 at pos 0 down to 0 at pos >= len.
int32_t xfade_gain_q15(int64_t pos, int64_t len);
// "VAGp" header: data pointer/size and sample rate. 0 on success, -1 if not a VAG.
int vag_parse(const uint8_t *data, size_t n, const uint8_t **adpcm, int *bytes, int *rate);

#endif
