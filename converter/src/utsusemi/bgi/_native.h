// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Format facts: GARbro ArcBGI.cs, ImageCBG.cs (MIT); OpenBGI format documentation; the BF_Movie
// alpha forms and the DCT codec's interface: analysis note A-6 (observed, no code).
/*
 * _native.h - what _native.c and _native_dct.c share: the error buffer, the
 * bit reader, the weight-tree node, the CompressedBG header, the alpha forms
 * of the DCT codec, and the functions one file calls in the other. Internal
 * to the extension (hidden symbols); Python sees only the module's methods.
 */
#ifndef UTSUSEMI_BGI_NATIVE_H
#define UTSUSEMI_BGI_NATIVE_H

#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <math.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#if defined(_MSC_VER)
/* MSVC (the Windows build): a DLL exports only what it declares so (the module's PyInit), the rest is internal */
#define NATIVE_INTERNAL
#else
#define NATIVE_INTERNAL __attribute__((visibility("hidden")))
#endif

/* an error message buffer shared by the decoders of one call */
typedef struct {
    char msg[160];
} Err;

/* MSB-first bit reader over [p, p+len); reads past the end set `over` */
typedef struct {
    const uint8_t *p;
    size_t len;
    size_t pos;   // byte
    unsigned bit; // bits of p[pos] consumed
    int over;
} Bits;

typedef struct {
    uint32_t weight;
    int valid;
    int left, right; // children; -1 none
} WNode;

typedef struct {
    uint32_t w, h, bpp, inter_len, key, enc_len, version;
    uint8_t sum, xr;
} CbgHeader;

enum {
    ALPHA_NONE = 0,  // 24 bits: no plane
    ALPHA_PLAIN = 1, // the LZ plane without a mode word (BF_Movie type 0x10000)
    ALPHA_MODE = 2   // a 32-bit mode word first: 1 = LZ plane, 2 = some blocks (CompressedBG v2, BF_Movie 0x10001)
};

// helpers (_native.c)
NATIVE_INTERNAL uint32_t le16(const uint8_t *p);
NATIVE_INTERNAL uint32_t le32(const uint8_t *p);
NATIVE_INTERNAL int fail(Err *e, const char *fmt, ...);
NATIVE_INTERNAL void bits_init(Bits *b, const uint8_t *p, size_t len);
NATIVE_INTERNAL unsigned bits_get1(Bits *b);
NATIVE_INTERNAL uint32_t bits_get(Bits *b, unsigned n);
NATIVE_INTERNAL int read_varint(const uint8_t **pp, const uint8_t *end, uint32_t *out);

// the weight-built trees (_native_dct.c)
NATIVE_INTERNAL int build_wtree(WNode *nodes, const uint32_t *w, int leaves, int v2);
NATIVE_INTERNAL int read_wsym(Bits *b, const WNode *nodes, int root, int leaves);

// CompressedBG version 1 (_native.c)
NATIVE_INTERNAL int cbg_header(const uint8_t *s, size_t n, CbgHeader *h, Err *e);
NATIVE_INTERNAL uint8_t *cbg_table(const uint8_t *s, const CbgHeader *h, Err *e);
NATIVE_INTERNAL int cbg1_decode(const uint8_t *s, size_t n, const CbgHeader *h, uint8_t *pix, Err *e);

// the DCT codec's entry points (_native_dct.c)
NATIVE_INTERNAL PyObject *py_cbg_decode(PyObject *self, PyObject *args);
NATIVE_INTERNAL PyObject *py_dct_frame(PyObject *self, PyObject *args);

#endif
