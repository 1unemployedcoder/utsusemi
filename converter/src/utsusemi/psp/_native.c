// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: the PSX/PSP "VAG" ADPCM block format and the encoder's search as psp/vag.py's module text
// states them (28 samples per 16-byte block, five predictor filters, the shift search, the loop's history fixed point).
/*
 * _native.c - the PSP back end's hot loop: the VAG ADPCM encoder that `vag.encode` calls. It replaced a pure-Python
 * encoder byte for byte (the same search, the same order of candidates, the same ties: the first of equal errors
 * wins), which spent about ten CPU-hours on the game's voices.
 *
 * A block: for each filter, a shift is estimated from the largest residual against the unquantised samples, then
 * that shift and its two neighbours (within 0..12) are tried in ascending order with the quantisation fed back into
 * the history; the candidate with the least squared error is kept. Every division and right shift of a signed value
 * rounds towards minus infinity, as the reference decoder (`vag.decode`) does.
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { BLOCK_SAMPLES = 28, BLOCK_BYTES = 16, FILTERS = 5, SHIFT_MAX = 12, LOOP_PASSES = 16 };
enum { FLAG_LOOP_END = 0x01, FLAG_REPEAT = 0x02, FLAG_LOOP_START = 0x04 };

/* the predictor's coefficient pairs, in 1/64 */
static const int64_t kCoef[FILTERS][2] = {{0, 0}, {60, 0}, {115, -52}, {98, -55}, {122, -60}};

typedef struct {
    int32_t h1; /* the last output sample */
    int32_t h2; /* the one before it */
} History;

/* a / b rounded down, b > 0 */
static int64_t floor_div(int64_t a, int64_t b) {
    int64_t q = a / b;
    return (a % b != 0 && a < 0) ? q - 1 : q;
}

static int32_t clamp16(int64_t v) {
    if (v < -32768) {
        return -32768;
    }
    return v > 32767 ? 32767 : (int32_t)v;
}

static int64_t predict(int f, int32_t h1, int32_t h2) {
    return floor_div(h1 * kCoef[f][0] + h2 * kCoef[f][1], 64);
}

/* the shift for filter f from the largest residual against the block's own (unquantised) samples */
static int shift_estimate(const int16_t *x, History h, int f) {
    int64_t mx = 0;
    int32_t p1 = h.h1, p2 = h.h2;
    for (int i = 0; i < BLOCK_SAMPLES; i++) {
        int64_t r = x[i] - predict(f, p1, p2);
        if (r < 0) {
            r = -r;
        }
        if (r > mx) {
            mx = r;
        }
        p2 = p1;
        p1 = x[i];
    }
    int s = SHIFT_MAX;
    while (s > 0 && (7 * 4096) >> s < mx) {
        s--;
    }
    return s;
}

/* the block quantised with filter f and shift: its nibbles, the history after it; returns the squared error */
static int64_t quantise(const int16_t *x, History *h, int f, int shift, uint8_t nib[BLOCK_SAMPLES]) {
    int64_t err = 0;
    int64_t step = (int64_t)1 << shift;
    int32_t h1 = h->h1, h2 = h->h2;
    for (int i = 0; i < BLOCK_SAMPLES; i++) {
        int64_t pred = predict(f, h1, h2);
        int64_t scaled = (x[i] - pred) * step;
        /* the residual r = (n << 12) >> shift, so n = r * 2^shift / 4096, rounded half away from zero */
        int64_t n = floor_div(scaled + (scaled >= 0 ? 2048 : -2048), 4096);
        if (n > 7) {
            n = 7;
        } else if (n < -8) {
            n = -8;
        }
        int32_t y = clamp16(floor_div(n * 4096, step) + pred);
        int64_t d = x[i] - y;
        err += d * d;
        nib[i] = (uint8_t)((uint64_t)n & 0xFu);
        h2 = h1;
        h1 = y;
    }
    h->h1 = h1;
    h->h2 = h2;
    return err;
}

/* every block of the padded samples into out; a looping voice's blocks from loop_start repeat, and the loop-start
 * block is encoded against loop_hist; returns the history after the last block */
static History encode_blocks(const int16_t *pcm, size_t blocks, size_t loop_start, int loop, History loop_hist,
                             uint8_t *out) {
    History h = {0, 0};
    for (size_t b = 0; b < blocks; b++) {
        const int16_t *x = pcm + b * BLOCK_SAMPLES;
        if (loop && b == loop_start) {
            h = loop_hist;
        }
        int64_t best = -1;
        int best_f = 0, best_shift = 0;
        uint8_t best_nib[BLOCK_SAMPLES] = {0};
        History best_h = h;
        for (int f = 0; f < FILTERS; f++) {
            int s = shift_estimate(x, h, f);
            int lo = s > 0 ? s - 1 : 0, hi = s < SHIFT_MAX ? s + 1 : SHIFT_MAX;
            for (int shift = lo; shift <= hi; shift++) {
                uint8_t nib[BLOCK_SAMPLES];
                History t = h;
                int64_t err = quantise(x, &t, f, shift, nib);
                if (best < 0 || err < best) {
                    best = err;
                    best_f = f;
                    best_shift = shift;
                    best_h = t;
                    memcpy(best_nib, nib, sizeof nib);
                }
            }
        }
        h = best_h;
        uint8_t flags = 0;
        if (loop) {
            flags = (uint8_t)(FLAG_REPEAT | (b == loop_start ? FLAG_LOOP_START : 0) |
                              (b == blocks - 1 ? FLAG_LOOP_END : 0));
        } else if (b == blocks - 1) {
            flags = (uint8_t)FLAG_LOOP_END;
        }
        uint8_t *o = out + b * BLOCK_BYTES;
        o[0] = (uint8_t)((best_f << 4) | best_shift);
        o[1] = flags;
        for (int i = 0; i < BLOCK_SAMPLES; i += 2) {
            o[2 + i / 2] = (uint8_t)(best_nib[i] | (best_nib[i + 1] << 4));
        }
    }
    return h;
}

/* vag_encode(pcm, loop_start_block, loop) -> bytes: see the stub (_native.pyi) */
static PyObject *py_vag_encode(PyObject *self, PyObject *args) {
    (void)self;
    Py_buffer in;
    Py_ssize_t loop_start = 0;
    int loop = 0;
    if (!PyArg_ParseTuple(args, "y*np", &in, &loop_start, &loop)) {
        return NULL;
    }
    if (in.len % (Py_ssize_t)sizeof(int16_t)) {
        PyBuffer_Release(&in);
        PyErr_SetString(PyExc_ValueError, "PCM of an odd number of bytes");
        return NULL;
    }
    size_t n = (size_t)in.len / sizeof(int16_t);
    size_t blocks = (n + BLOCK_SAMPLES - 1) / BLOCK_SAMPLES;
    if (loop && (loop_start < 0 || (size_t)loop_start >= blocks)) {
        PyBuffer_Release(&in);
        PyErr_SetString(PyExc_ValueError, "loop needs a loop_start_block inside the data");
        return NULL;
    }
    /* the samples padded with zeros to whole blocks (at least one element, so that calloc never sees zero) */
    int16_t *pcm = calloc(blocks * BLOCK_SAMPLES + 1, sizeof(int16_t));
    if (!pcm) {
        PyBuffer_Release(&in);
        return PyErr_NoMemory();
    }
    if (n) {
        memcpy(pcm, in.buf, n * sizeof(int16_t));
    }
    PyBuffer_Release(&in);
    PyObject *res = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)(blocks * BLOCK_BYTES));
    if (!res) {
        free(pcm);
        return NULL;
    }
    uint8_t *out = (uint8_t *)PyBytes_AS_STRING(res);
    int settled = 1;
    Py_BEGIN_ALLOW_THREADS if (!loop) {
        History none = {0, 0};
        (void)encode_blocks(pcm, blocks, 0, 0, none, out);
    }
    else {
        /* from the padded samples' own last two, iterated until the loop end's history is a fixed point */
        size_t last = blocks * BLOCK_SAMPLES - 1;
        History hist = {pcm[last], pcm[last - 1]};
        settled = 0;
        for (int pass = 0; pass < LOOP_PASSES && !settled; pass++) {
            History end = encode_blocks(pcm, blocks, (size_t)loop_start, 1, hist, out);
            settled = end.h1 == hist.h1 && end.h2 == hist.h2;
            hist = end;
        }
    }
    Py_END_ALLOW_THREADS free(pcm);
    if (!settled) {
        Py_DECREF(res);
        PyErr_SetString(PyExc_ValueError, "VAG loop history did not converge");
        return NULL;
    }
    return res;
}

static PyMethodDef kMethods[] = {
    {"vag_encode", py_vag_encode, METH_VARARGS,
     "vag_encode(pcm, loop_start_block, loop) -> bytes: native int16 mono samples as VAG ADPCM blocks"},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef kModule = {
    PyModuleDef_HEAD_INIT, "_native", "PSP back end hot loops", -1, kMethods, NULL, NULL, NULL, NULL};

PyMODINIT_FUNC PyInit__native(void) {
    return PyModule_Create(&kModule);
}
