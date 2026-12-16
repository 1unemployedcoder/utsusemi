// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Format facts: GARbro ArcBGI.cs, ImageCBG.cs (MIT); OpenBGI format documentation.
/*
 * _native.c - the hot loops of the converter: DSC, CompressedBG version 1, the
 * Ogg page walk, the shared helpers and the module glue. The DCT codec
 * (CompressedBG version 2, the streamed BF_Movie) and the weight-built trees
 * are in _native_dct.c, written from analysis note A-6 (reconciliation R-1);
 * _native.h joins the two.
 *
 * Provenance. The format facts come from GARbro (morkt, MIT: ArcFormats/
 * Ethornell/ArcBGI.cs, ImageCBG.cs) and from OpenBGI's format documentation.
 * The repository is published under MIT, and no game data ever enters it
 * (CLAUDE.md).
 *
 * Unlike the original, every decoder here is strict: a stream that ends
 * early, a back reference before the start, a tree that leads nowhere or an
 * output that is not filled exactly is an error with a reason, never
 * garbage pixels. The inventory must see every such case.
 */
#include "_native.h"

/* ---- helpers ----------------------------------------------------------------------------- */

uint32_t le16(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8);
}
uint32_t le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* the engine's generator: one step per scrambled byte, the low byte of the
 * output is subtracted (docs/dev/formats/archives.md, "The generator") */
static uint8_t gen_next(uint32_t *key) {
    uint32_t k = *key;
    uint32_t lo = 20021u * (k & 0xffffu);
    uint32_t hi = 20021u * (k >> 16) + 346u * k;
    hi = (hi + (lo >> 16)) & 0xffffu;
    *key = (hi << 16) + (lo & 0xffffu) + 1u;
    return (uint8_t)hi;
}

int fail(Err *e, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(e->msg, sizeof e->msg, fmt, ap);
    va_end(ap);
    return 0;
}

void bits_init(Bits *b, const uint8_t *p, size_t len) {
    b->p = p;
    b->len = len;
    b->pos = 0;
    b->bit = 0;
    b->over = 0;
}

unsigned bits_get1(Bits *b) {
    unsigned v;
    if (b->pos >= b->len) {
        b->over = 1;
        return 0;
    }
    v = (b->p[b->pos] >> (7 - b->bit)) & 1u;
    if (++b->bit == 8) {
        b->bit = 0;
        b->pos++;
    }
    return v;
}

uint32_t bits_get(Bits *b, unsigned n) {
    uint32_t v = 0;
    while (n--) {
        v = (v << 1) | bits_get1(b);
    }
    return v;
}

/* varint: 7 bits per byte, low group first, bit 7 = more; 0 on a varint that
 * runs past `end` or past 32 bits */
int read_varint(const uint8_t **pp, const uint8_t *end, uint32_t *out) {
    const uint8_t *p = *pp;
    uint32_t v = 0;
    unsigned shift = 0;
    for (;;) {
        uint8_t c;
        if (p >= end || shift >= 35) {
            return 0;
        }
        c = *p++;
        if (shift < 32) {
            v |= (uint32_t)(c & 0x7f) << shift;
        }
        shift += 7;
        if (!(c & 0x80)) {
            break;
        }
    }
    *pp = p;
    *out = v;
    return 1;
}

/* ---- DSC FORMAT 1.00 ------------------------------------------------------------------------ */

#define DSC_MAX_NODES 2048
#define DSC_MAX_SLOTS 1024

static PyObject *py_dsc_decode(PyObject *self, PyObject *args) {
    Py_buffer in;
    const uint8_t *s;
    size_t n;
    uint32_t key, size, count, i;
    uint8_t depth[512];
    uint16_t order[512];
    int leaves = 0;
    int16_t child[DSC_MAX_NODES][2];
    int16_t code[DSC_MAX_NODES];
    int cur[DSC_MAX_SLOTS], nxt[DSC_MAX_SLOTS], ncur = 1, used = 1, idx = 0, d;
    PyObject *out = NULL;
    uint8_t *o;
    size_t dst = 0;
    Bits b;
    Err e = {{0}};
    (void)self;

    if (!PyArg_ParseTuple(args, "y*", &in)) {
        return NULL;
    }
    s = (const uint8_t *)in.buf;
    n = (size_t)in.len;
    if (n < 0x220 || memcmp(s, "DSC FORMAT 1.00\0", 16) != 0) {
        fail(&e, "not a DSC stream");
        goto error;
    }
    key = le32(s + 0x10);
    size = le32(s + 0x14);
    count = le32(s + 0x18);
    for (i = 0; i < 512; i++) {
        depth[i] = (uint8_t)(s[0x20 + i] - gen_next(&key));
    }
    // the leaves sorted by (depth, symbol): a counting pass per depth keeps symbols ascending
    for (d = 1; d < 256; d++) {
        for (i = 0; i < 512; i++) {
            if (depth[i] == d) {
                order[leaves++] = (uint16_t)i;
            }
        }
    }
    if (leaves == 0) {
        fail(&e, "DSC: no code lengths");
        goto error;
    }
    /* the canonical tree, level by level: at each depth the leaves of that
     * depth take the first free slots (left to right), every other slot
     * becomes a parent of two slots of the next depth */
    for (i = 0; i < DSC_MAX_NODES; i++) {
        child[i][0] = child[i][1] = -1;
        code[i] = -1;
    }
    cur[0] = 0;
    for (d = 0; idx < leaves; d++) {
        int k = 0, j, nn = 0;
        while (idx < leaves && depth[order[idx]] == d) {
            if (k >= ncur) {
                fail(&e, "DSC: over-subscribed code lengths at depth %d", d);
                goto error;
            }
            code[cur[k++]] = (int16_t)order[idx++];
        }
        if (idx == leaves) {
            break;
        }
        for (j = k; j < ncur; j++) {
            if (used + 2 > DSC_MAX_NODES || nn + 2 > DSC_MAX_SLOTS) {
                fail(&e, "DSC: code tree too large");
                goto error;
            }
            child[cur[j]][0] = (int16_t)used;
            child[cur[j]][1] = (int16_t)(used + 1);
            nxt[nn++] = used;
            nxt[nn++] = used + 1;
            used += 2;
        }
        memcpy(cur, nxt, sizeof(int) * (size_t)nn);
        ncur = nn;
        if (ncur == 0) {
            fail(&e, "DSC: code lengths leave no room at depth %d", d + 1);
            goto error;
        }
    }

    out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)size);
    if (!out) {
        goto pyerror;
    }
    o = (uint8_t *)PyBytes_AS_STRING(out);
    bits_init(&b, s + 0x220, n - 0x220);
    for (i = 0; i < count; i++) {
        int node = 0;
        while (code[node] < 0) {
            node = child[node][bits_get1(&b)];
            if (node < 0) {
                fail(&e, "DSC: code leads nowhere at symbol %u", i);
                goto error;
            }
        }
        if (b.over) {
            fail(&e, "DSC: bit stream ends at symbol %u of %u", i, count);
            goto error;
        }
        if (code[node] < 256) {
            if (dst >= size) {
                fail(&e, "DSC: output overflow at symbol %u", i);
                goto error;
            }
            o[dst++] = (uint8_t)code[node];
        } else {
            size_t len = (size_t)(code[node] & 0xff) + 2, dist = (size_t)bits_get(&b, 12) + 2, k;
            if (b.over) {
                fail(&e, "DSC: bit stream ends in a back reference at symbol %u", i);
                goto error;
            }
            if (dist > dst) {
                fail(&e, "DSC: back reference before the start at symbol %u", i);
                goto error;
            }
            if (dst + len > size) {
                fail(&e, "DSC: output overflow at symbol %u", i);
                goto error;
            }
            for (k = 0; k < len; k++, dst++) {
                o[dst] = o[dst - dist];
            }
        }
    }
    if (dst != size) {
        fail(&e, "DSC: produced %zu of %u bytes", dst, size);
        goto error;
    }
    PyBuffer_Release(&in);
    return out;

error:
    PyErr_SetString(PyExc_ValueError, e.msg);
pyerror:
    Py_XDECREF(out);
    PyBuffer_Release(&in);
    return NULL;
}

/* ---- CompressedBG version 1 ------------------------------------------------------------------ */

int cbg_header(const uint8_t *s, size_t n, CbgHeader *h, Err *e) {
    if (n < 0x30 || memcmp(s, "CompressedBG___\0", 16) != 0) {
        return fail(e, "not a CompressedBG stream");
    }
    h->w = le16(s + 0x10);
    h->h = le16(s + 0x12);
    h->bpp = le32(s + 0x14) & 0xffffu;
    h->inter_len = le32(s + 0x20);
    h->key = le32(s + 0x24);
    h->enc_len = le32(s + 0x28);
    h->sum = s[0x2c];
    h->xr = s[0x2d];
    h->version = le16(s + 0x2e);
    if (h->w == 0 || h->h == 0) {
        return fail(e, "CBG: empty picture %ux%u", h->w, h->h);
    }
    if (h->enc_len > n - 0x30) {
        return fail(e, "CBG: encrypted table (%u bytes) runs past the end", h->enc_len);
    }
    return 1;
}

/* decrypt the table at s+0x30 into a new buffer and verify the sum / xor */
uint8_t *cbg_table(const uint8_t *s, const CbgHeader *h, Err *e) {
    uint8_t *t = (uint8_t *)malloc(h->enc_len ? h->enc_len : 1);
    uint32_t key = h->key, i;
    uint8_t sum = 0, xr = 0;
    if (!t) {
        fail(e, "out of memory");
        return NULL;
    }
    for (i = 0; i < h->enc_len; i++) {
        t[i] = (uint8_t)(s[0x30 + i] - gen_next(&key));
        sum = (uint8_t)(sum + t[i]);
        xr ^= t[i];
    }
    if (sum != h->sum || xr != h->xr) {
        free(t);
        fail(e, "CBG: table checksum mismatch");
        return NULL;
    }
    return t;
}

/* undo the average filter in place: each byte is the difference to the
 * rounded-down average of its left and upper neighbours, per channel */
static void unfilter(uint8_t *pix, uint32_t w, uint32_t h, uint32_t bpp) {
    size_t stride = (size_t)w * bpp, x, y, c;
    for (y = 0; y < h; y++) {
        uint8_t *row = pix + y * stride;
        for (x = 0; x < w; x++) {
            for (c = 0; c < bpp; c++) {
                uint8_t *d = row + x * bpp + c;
                int pred;
                if (y && x) {
                    pred = (d[-(ptrdiff_t)bpp] + d[-(ptrdiff_t)stride]) >> 1;
                } else if (y) {
                    pred = d[-(ptrdiff_t)stride];
                } else if (x) {
                    pred = d[-(ptrdiff_t)bpp];
                } else {
                    pred = 0;
                }
                *d = (uint8_t)(*d + pred);
            }
        }
    }
}

int cbg1_decode(const uint8_t *s, size_t n, const CbgHeader *h, uint8_t *pix, Err *e) {
    uint32_t bytespp = h->bpp / 8, weights[256], i;
    size_t out_len = (size_t)h->w * h->h * bytespp, dst = 0;
    const uint8_t *p, *end;
    uint8_t *table, *inter;
    WNode nodes[511];
    int root, copy = 1;
    Bits b;

    table = cbg_table(s, h, e);
    if (!table) {
        return 0;
    }
    p = table;
    end = table + h->enc_len;
    for (i = 0; i < 256; i++) {
        if (!read_varint(&p, end, &weights[i])) {
            free(table);
            return fail(e, "CBG1: weight table truncated at %u", i);
        }
    }
    free(table);
    root = build_wtree(nodes, weights, 256, 0);
    if (root < 0) {
        return fail(e, "CBG1: all weights zero");
    }
    inter = (uint8_t *)malloc(h->inter_len ? h->inter_len : 1);
    if (!inter) {
        return fail(e, "out of memory");
    }
    bits_init(&b, s + 0x30 + h->enc_len, n - 0x30 - h->enc_len);
    for (i = 0; i < h->inter_len; i++) {
        int sym = read_wsym(&b, nodes, root, 256);
        if (sym < 0 || b.over) {
            free(inter);
            return fail(e, "CBG1: Huffman stream %s at symbol %u of %u", sym < 0 ? "leads nowhere" : "ends", i,
                        h->inter_len);
        }
        inter[i] = (uint8_t)sym;
    }
    // the zero runs: a literal run first, then zeros, alternating, each with its varint length
    p = inter;
    end = inter + h->inter_len;
    while (p < end && dst < out_len) {
        uint32_t len;
        if (!read_varint(&p, end, &len)) {
            free(inter);
            return fail(e, "CBG1: run length truncated");
        }
        if (len > out_len - dst) {
            free(inter);
            return fail(e, "CBG1: run of %u bytes overflows the picture at %zu", len, dst);
        }
        if (copy) {
            if (len > (size_t)(end - p)) {
                free(inter);
                return fail(e, "CBG1: literal run past the end of the stream");
            }
            memcpy(pix + dst, p, len);
            p += len;
        } else {
            memset(pix + dst, 0, len);
        }
        dst += len;
        copy = !copy;
    }
    free(inter);
    if (dst != out_len) {
        return fail(e, "CBG1: runs give %zu of %zu bytes", dst, out_len);
    }
    unfilter(pix, h->w, h->h, bytespp);
    return 1;
}

/* ---- Ogg pages ---------------------------------------------------------------------------- */

static uint32_t g_ogg_crc[256];

static void ogg_crc_init(void) {
    uint32_t i, j;
    for (i = 0; i < 256; i++) {
        uint32_t r = i << 24;
        for (j = 0; j < 8; j++) {
            r = (r & 0x80000000u) ? (r << 1) ^ 0x04c11db7u : r << 1;
        }
        g_ogg_crc[i] = r;
    }
}

/* ogg_scan(data) -> (pages, last_granule, bos_pages, eos_pages, serial_count, first_packet)
 * Walks every page from offset 0: capture pattern, version 0, CRC, the page
 * must be complete and the pages must fill the data exactly. `first_packet`
 * is the first packet of the first page (the Vorbis identification header).
 * ValueError with the reason otherwise. */
static PyObject *py_ogg_scan(PyObject *self, PyObject *args) {
    Py_buffer in;
    const uint8_t *s;
    size_t n, pos = 0;
    unsigned long pages = 0, bos = 0, eos = 0;
    long long last_gran = -1;
    uint32_t serials[16];
    int nserial = 0;
    Err e = {{0}};
    PyObject *first = NULL;
    (void)self;
    if (!PyArg_ParseTuple(args, "y*", &in)) {
        return NULL;
    }
    s = (const uint8_t *)in.buf;
    n = (size_t)in.len;
    while (pos < n) {
        size_t hdr, body = 0, i;
        uint32_t crc = 0, want, serial;
        uint8_t segs, flags;
        long long gran;
        int known = 0, k;
        if (n - pos < 27 || memcmp(s + pos, "OggS", 4) != 0) {
            fail(&e, "Ogg: no page at byte %zu", pos);
            goto error;
        }
        if (s[pos + 4] != 0) {
            fail(&e, "Ogg: page version %u at byte %zu", s[pos + 4], pos);
            goto error;
        }
        flags = s[pos + 5];
        segs = s[pos + 26];
        hdr = 27 + (size_t)segs;
        if (n - pos < hdr) {
            fail(&e, "Ogg: segment table truncated at byte %zu", pos);
            goto error;
        }
        for (i = 0; i < segs; i++) {
            body += s[pos + 27 + i];
        }
        if (n - pos - hdr < body) {
            fail(&e, "Ogg: page at byte %zu truncated", pos);
            goto error;
        }
        want = le32(s + pos + 22);
        for (i = 0; i < hdr + body; i++) {
            uint8_t c = (i >= 22 && i < 26) ? 0 : s[pos + i];
            crc = (crc << 8) ^ g_ogg_crc[((crc >> 24) ^ c) & 0xff];
        }
        if (crc != want) {
            fail(&e, "Ogg: CRC mismatch on page %lu at byte %zu", pages, pos);
            goto error;
        }
        gran = (long long)((uint64_t)le32(s + pos + 6) | ((uint64_t)le32(s + pos + 10) << 32));
        if (gran != -1) {
            last_gran = gran;
        }
        serial = le32(s + pos + 14);
        for (k = 0; k < nserial; k++) {
            if (serials[k] == serial) {
                known = 1;
            }
        }
        if (!known && nserial < 16) {
            serials[nserial++] = serial;
        }
        if (flags & 2) {
            bos++;
        }
        if (flags & 4) {
            eos++;
        }
        if (pages == 0) {
            size_t plen = 0;
            for (i = 0; i < segs; i++) {
                plen += s[pos + 27 + i];
                if (s[pos + 27 + i] < 255) {
                    break;
                }
            }
            first = PyBytes_FromStringAndSize((const char *)s + pos + hdr, (Py_ssize_t)plen);
            if (!first) {
                goto pyerror;
            }
        }
        pages++;
        pos += hdr + body;
    }
    PyBuffer_Release(&in);
    if (!first) {
        first = PyBytes_FromStringAndSize("", 0);
        if (!first) {
            return NULL;
        }
    }
    return Py_BuildValue("(kLkkiN)", pages, last_gran, bos, eos, nserial, first);
error:
    PyErr_SetString(PyExc_ValueError, e.msg);
pyerror:
    Py_XDECREF(first);
    PyBuffer_Release(&in);
    return NULL;
}

/* ---- module ------------------------------------------------------------------------------- */

static PyMethodDef kMethods[] = {
    {"dsc_decode", py_dsc_decode, METH_VARARGS, "dsc_decode(data) -> bytes: undo the DSC FORMAT 1.00 layer"},
    {"cbg_decode", py_cbg_decode, METH_VARARGS,
     "cbg_decode(data) -> bytes: CompressedBG v1/v2 to the raw picture (0x10 header + packed rows)"},
    {"dct_frame", py_dct_frame, METH_VARARGS,
     "dct_frame(stream, quant, w, h, alpha, buf): a streamed BF_Movie frame over a padded BGRA buffer"},
    {"ogg_scan", py_ogg_scan, METH_VARARGS,
     "ogg_scan(data) -> (pages, last_granule, bos, eos, serials, first_packet): verify every Ogg page"},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef kModule = {
    PyModuleDef_HEAD_INIT, "_native", "Converter hot loops", -1, kMethods, NULL, NULL, NULL, NULL};

PyMODINIT_FUNC PyInit__native(void) {
    PyObject *m;
    ogg_crc_init();
    m = PyModule_Create(&kModule);
    if (m) {
        PyModule_AddIntConstant(m, "ALPHA_NONE", ALPHA_NONE);
        PyModule_AddIntConstant(m, "ALPHA_PLAIN", ALPHA_PLAIN);
        PyModule_AddIntConstant(m, "ALPHA_MODE", ALPHA_MODE);
    }
    return m;
}
