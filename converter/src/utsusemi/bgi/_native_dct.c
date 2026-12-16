// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Format facts: analysis note A-6 (its sources: GARbro ImageCBG.cs (MIT), ITU-T T.81, JFIF 1.02, measurement);
// Behaviour: analysis note A-6 (observed, no code).
//
// _native_dct.c - the DCT codec of the extension: CompressedBG version 2 pictures and the frames of the
// streamed BF_Movie, and the weight-built code trees that CompressedBG version 1 (_native.c) shares.
// Written from docs/design/analysis/A-6.md alone (style.md L-CR-1); every part names the section of the
// note it implements. The arithmetic of the IDCT is exact to the bit (A-6 D3): the three fused steps per
// pass are explicit fmaf calls and nothing else may be contracted, here and by the build's
// -ffp-contract=off.

#include "_native.h"

#if defined(_MSC_VER)
#pragma fp_contract(off) // MSVC's form of the same rule (the Windows build of CI)
#else
#pragma STDC FP_CONTRACT OFF
#endif

// ---- constants ------------------------------------------------------------------------------------------

enum {
    DC_SYMBOLS = 16,     // A-6 D2.2
    AC_SYMBOLS = 176,    // A-6 D2.2
    ALPHA_SYMBOLS = 256, // A-6 D6.3: the byte values
    SYM_END = 0,         // AC: end of block (A-6 D2.8)
    SYM_ZEROS = 0x0F,    // AC: sixteen zeros
    QUANT_BYTES = 128,   // the luma table, then the chroma table (A-6 D2.1, D1)
    ENC_LEN_MIN = 128    // a version 2 table holds at least the two quantisation tables
};

// A-6 D2.8: zigzag position k -> natural (row-major) index, ITU-T T.81 Figure A.6
static const uint8_t kZigzag[64] = {0,  1,  8,  16, 9,  2,  3,  10, 17, 24, 32, 25, 18, 11, 4,  5,
                                    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6,  7,  14, 21, 28,
                                    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
                                    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63};

// A-6 D2.9: the AAN scale factors A_0 = 1, A_k = sqrt(2) cos(k pi / 16), as binary64
static const double kAan[8] = {1.0, 1.387039845, 1.306562965, 1.175875602, 1.0, 0.785694958, 0.541196100, 0.275899379};

// A-6 D3.2: the IDCT constants, binary32 (written as their exact values)
#define IDCT_K1 0x1.6a09e6p+0f  // 1.414213562 (0x3FB504F3)
#define IDCT_K2 0x1.d906bcp+0f  // 1.847759065 (0x3FEC835E)
#define IDCT_K3 0x1.1517a8p+0f  // 1.082392200 (0x3F8A8BD4)
#define IDCT_K4 -0x1.4e7aeap+1f // -2.613125930 (0xC0273D75)

// A-6 D4: the JFIF 1.02 colour constants, binary32
#define YCC_B_CB 0x1.c5a1cap+0f  // 1.772 (0x3FE2D0E5)
#define YCC_G_CB -0x1.60663cp-2f // -0.34414 (0xBEB0331E)
#define YCC_G_CR -0x1.6da3c2p-1f // -0.71414 (0xBF36D1E1)
#define YCC_R_CR 0x1.66e978p+0f  // 1.402 (0x3FB374BC)

// ---- the weight-built trees (A-6 D1, D2.4) --------------------------------------------------------------

// The candidate of least weight among nodes 0..n-1, the lowest index among equal weights; `skip` is a node
// that is not a candidate (-1: none). -1 when no candidate is left.
static int lightest(const WNode *nodes, int n, int skip) {
    int best = -1;
    for (int i = 0; i < n; i++) {
        if (nodes[i].valid && i != skip && (best < 0 || nodes[i].weight < nodes[best].weight)) {
            best = i;
        }
    }
    return best;
}

int build_wtree(WNode *nodes, const uint32_t *w, int leaves, int v2) {
    uint64_t total = 0;
    for (int i = 0; i < leaves; i++) {
        nodes[i].weight = w[i];
        nodes[i].valid = w[i] != 0;
        nodes[i].left = nodes[i].right = -1;
        total += w[i];
    }
    if (total == 0) {
        return -1;
    }
    for (int n = leaves; n < 2 * leaves - 1; n++) {
        int first = lightest(nodes, n, -1), second;
        uint64_t sum;
        if (first >= 0) {
            nodes[first].valid = 0;
        }
        // the v2 rule: node 1 is no candidate for the second choice while node 0 still is
        second = lightest(nodes, n, v2 && nodes[0].valid ? 1 : -1);
        if (second >= 0) {
            nodes[second].valid = 0;
        }
        // the sum of the children's (32-bit) weights decides the root; the parent keeps it in 32 bits
        sum = (uint64_t)(first >= 0 ? nodes[first].weight : 0u) + (second >= 0 ? nodes[second].weight : 0u);
        nodes[n].left = first;
        nodes[n].right = second;
        nodes[n].weight = (uint32_t)sum;
        nodes[n].valid = 1;
        if (sum >= total) {
            return n;
        }
    }
    // only when the total passes 32 bits: a reduced parent weight lost the difference, no unreduced sum reaches
    // the total, and the last parent is the root (A-6 D2.4)
    return 2 * leaves - 2;
}

int read_wsym(Bits *b, const WNode *nodes, int root, int leaves) {
    int node = root;
    while (node >= leaves) {
        node = bits_get1(b) ? nodes[node].right : nodes[node].left;
        if (node < 0) {
            return -1;
        }
    }
    return node;
}

// ---- the IDCT and the colour conversion (A-6 D3, D4) ---------------------------------------------------

// One 8-point pass, the equation table of A-6 D3.2: every quantity binary32, three fused steps.
static void idct_pass(const float *x, float *y) {
    const float p1 = x[0] + x[4], p2 = x[0] - x[4];
    const float p3 = x[2] + x[6];
    const float p4 = fmaf(x[2] - x[6], IDCT_K1, -p3);
    const float e0 = p1 + p3, e3 = p1 - p3;
    const float e1 = p2 + p4, e2 = p2 - p4;
    const float q1 = x[5] + x[3], q2 = x[5] - x[3];
    const float q3 = x[1] + x[7], q4 = x[1] - x[7];
    const float o7 = q3 + q1;
    const float r1 = (q3 - q1) * IDCT_K1;
    const float r2 = (q2 + q4) * IDCT_K2;
    const float r3 = fmaf(IDCT_K3, q4, -r2);
    const float r4 = fmaf(IDCT_K4, q2, r2);
    const float o6 = r4 - o7;
    const float o5 = r1 - o6;
    const float o4 = r3 + o5;
    y[0] = e0 + o7;
    y[7] = e0 - o7;
    y[1] = e1 + o6;
    y[6] = e1 - o6;
    y[2] = e2 + o5;
    y[5] = e2 - o5;
    y[4] = e3 + o4;
    y[3] = e3 - o4;
}

// A-6 D3.3: S = clamp(floor(T(y) / 8) + 128), T truncating toward zero. |y| stays far inside the int32
// range for any 16-bit coefficients and table bytes.
static uint8_t idct_sample(float y) {
    const int32_t t = (int32_t)y;
    int32_t s = t / 8;
    if (t % 8 != 0 && t < 0) {
        s -= 1;
    }
    s += 128;
    return (uint8_t)(s < 0 ? 0 : s > 255 ? 255 : s);
}

// The block's coefficients (natural order) through the prescaled multipliers `q`, columns then rows.
static void idct_block(const int16_t *c, const float *q, uint8_t *out) {
    float ws[64], x[8], y[8];
    for (int v = 0; v < 8; v++) {
        int ac = 0;
        for (int u = 0; u < 8; u++) {
            x[u] = (float)c[8 * u + v] * q[8 * u + v];
            ac |= u > 0 && c[8 * u + v] != 0;
        }
        if (ac) {
            idct_pass(x, y);
        } else { // every output of a column without AC inputs is its dequantised DC (A-6 D3.2)
            for (int u = 0; u < 8; u++) {
                y[u] = x[0];
            }
        }
        for (int u = 0; u < 8; u++) {
            ws[8 * u + v] = y[u];
        }
    }
    for (int u = 0; u < 8; u++) {
        idct_pass(ws + 8 * u, y);
        for (int v = 0; v < 8; v++) {
            out[8 * u + v] = idct_sample(y[v]);
        }
    }
}

static uint8_t ycc_byte(float biased) {
    const int32_t n = (int32_t)biased - 256; // the biased value is positive: truncation is the floor
    return (uint8_t)(n < 0 ? 0 : n > 255 ? 255 : n);
}

// A-6 D4: one pixel's B, G, R bytes from its Y, Cb, Cr samples; each step rounded to binary32.
static void ycc_pixel(uint8_t ys, uint8_t cbs, uint8_t crs, uint8_t *px) {
    const float y = (float)ys, cb = (float)((int)cbs - 128), cr = (float)((int)crs - 128);
    float b = YCC_B_CB * cb, g = YCC_G_CB * cb, gr = YCC_G_CR * cr, r = YCC_R_CR * cr;
    b = b + 0.5f;
    b = b + y;
    g = y + g;
    gr = gr + 0.5f;
    g = g + gr;
    r = r + 0.5f;
    r = r + y;
    px[0] = ycc_byte(b + 256.0f);
    px[1] = ycc_byte(g + 256.0f);
    px[2] = ycc_byte(r + 256.0f);
}

// ---- one frame of the codec (A-6 D2.2-D2.8, D6) ---------------------------------------------------------

typedef struct {
    const uint8_t *s; // the stream; offsets count from its first byte
    size_t n;
    size_t pad_w, cols, rows;
    int planes; // 3 colour, 1 gray
    int alpha;  // ALPHA_*
    size_t table;
    float q[2][64]; // the prescaled multipliers, luma then chroma (A-6 D2.9)
    WNode dc[2 * DC_SYMBOLS - 1], ac[2 * AC_SYMBOLS - 1];
    int dc_root, ac_root;
    size_t *present; // the band's present columns, left to right
    int16_t *coef;   // planes x cols blocks of 64 coefficients
} Frame;

static void frame_close(Frame *f) {
    free(f->present);
    free(f->coef);
    f->present = NULL;
    f->coef = NULL;
}

static uint32_t table_word(const Frame *f, size_t i) {
    return le32(f->s + f->table + 4 * i);
}

// The weights, the two trees and the offset table's room; nothing of the picture buffer is touched.
static int frame_open(Frame *f, const uint8_t *s, size_t n, const uint8_t *quant, uint32_t w, uint32_t h, int planes,
                      int alpha, Err *e) {
    uint32_t wdc[DC_SYMBOLS], wac[AC_SYMBOLS];
    const uint8_t *p = s, *end = s + n;
    memset(f, 0, sizeof *f);
    f->s = s;
    f->n = n;
    f->pad_w = ((size_t)w + 7) / 8 * 8;
    f->cols = f->pad_w / 8;
    f->rows = ((size_t)h + 7) / 8;
    f->planes = planes;
    f->alpha = alpha;
    for (int t = 0; t < 2; t++) {
        for (int i = 0; i < 64; i++) {
            f->q[t][i] = (float)((double)quant[64 * t + i] * (kAan[i / 8] * kAan[i % 8]));
        }
    }
    for (int i = 0; i < DC_SYMBOLS + AC_SYMBOLS; i++) {
        uint32_t *slot = i < DC_SYMBOLS ? &wdc[i] : &wac[i - DC_SYMBOLS];
        if (!read_varint(&p, end, slot)) {
            return fail(e, "DCT: weight %d of %d incomplete or longer than 5 bytes", i, DC_SYMBOLS + AC_SYMBOLS);
        }
    }
    f->dc_root = build_wtree(f->dc, wdc, DC_SYMBOLS, 1);
    f->ac_root = build_wtree(f->ac, wac, AC_SYMBOLS, 1);
    f->table = (size_t)(p - s);
    if ((n - f->table) / 4 < f->rows + 1) {
        return fail(e, "DCT: offset table of %zu words cut at the stream's end", f->rows + 1);
    }
    f->present = (size_t *)malloc(f->cols * sizeof *f->present);
    f->coef = (int16_t *)malloc((size_t)planes * f->cols * 64 * sizeof *f->coef);
    if (!f->present || !f->coef) {
        frame_close(f);
        return fail(e, "out of memory");
    }
    return 1;
}

// ITU-T T.81 F.2.2.1 EXTEND: the s raw bits v as a signed difference
static int32_t extend(uint32_t v, unsigned s) {
    if (s == 0) {
        return 0;
    }
    return v >= (1u << (s - 1)) ? (int32_t)v : (int32_t)v - (int32_t)((1u << s) - 1);
}

// The DC part, the byte alignment and the AC part of a band's `blocks` blocks (A-6 D2.8, D5).
static int band_coefficients(Frame *f, Bits *b, size_t r, size_t blocks, Err *e) {
    uint32_t pred = 0; // the DC predictor; only its low 16 bits matter
    memset(f->coef, 0, blocks * 64 * sizeof *f->coef);
    for (size_t i = 0; i < blocks; i++) {
        const int s = read_wsym(b, f->dc, f->dc_root, DC_SYMBOLS);
        if (s < 0) {
            return fail(e, "DCT: band %zu: a DC code of block %zu leads nowhere", r, i);
        }
        pred = (pred + (uint32_t)extend(bits_get(b, (unsigned)s), (unsigned)s)) & 0xffffu;
        f->coef[64 * i] = (int16_t)(pred >= 0x8000u ? (int32_t)pred - 0x10000 : (int32_t)pred);
    }
    if (b->bit) { // to the next byte boundary
        b->bit = 0;
        b->pos++;
    }
    for (size_t i = 0; i < blocks && !b->over; i++) {
        int16_t *blk = f->coef + 64 * i;
        unsigned k = 1;
        while (k < 64) {
            const int a = read_wsym(b, f->ac, f->ac_root, AC_SYMBOLS);
            unsigned size;
            if (a < 0) {
                return fail(e, "DCT: band %zu: an AC code of block %zu leads nowhere", r, i);
            }
            if (a == SYM_END) {
                break;
            }
            if (a == SYM_ZEROS) {
                k += 16;
                continue;
            }
            size = (unsigned)a >> 4;
            k += (unsigned)a & 15u;
            if (k > 63) { // the run passes the block: its magnitude bits are read and dropped (A-6 D5)
                (void)bits_get(b, size);
                break;
            }
            blk[kZigzag[k]] = (int16_t)extend(bits_get(b, size), size);
            k++;
        }
    }
    if (b->over) {
        return fail(e, "DCT: band %zu: the codes run past the band's end", r);
    }
    return 1;
}

// The decoded blocks of band r into the buffer: the k-th present column takes the k-th block of each plane.
static void band_put(const Frame *f, uint8_t *buf, size_t r, size_t present) {
    uint8_t ys[64], cbs[64], crs[64];
    for (size_t k = 0; k < present; k++) {
        idct_block(f->coef + 64 * k, f->q[0], ys);
        if (f->planes == 3) {
            idct_block(f->coef + 64 * (present + k), f->q[1], cbs);
            idct_block(f->coef + 64 * (2 * present + k), f->q[1], crs);
        }
        for (size_t y = 0; y < 8; y++) {
            uint8_t *px = buf + ((8 * r + y) * f->pad_w + 8 * f->present[k]) * 4;
            for (size_t x = 0; x < 8; x++, px += 4) {
                const size_t i = 8 * y + x;
                if (f->planes == 3) {
                    ycc_pixel(ys[i], cbs[i], crs[i], px);
                } else {
                    px[0] = px[1] = px[2] = ys[i];
                }
            }
        }
    }
}

// A-6 D2.6, D2.7: band r's bitmap, coefficient count and bit stream.
static int band_decode(Frame *f, uint8_t *buf, size_t r, Err *e) {
    const size_t off = table_word(f, r), next = table_word(f, r + 1), bm = (f->cols + 7) / 8;
    size_t end, present = 0, blocks;
    const uint8_t *p;
    uint32_t count;
    Bits b;
    if (off >= f->n || f->n - off <= bm) {
        return fail(e, "DCT: band %zu at offset %zu leaves no room for its bitmap and count", r, off);
    }
    end = (next < off || next > f->n) ? f->n : next;
    for (size_t c = 0; c < f->cols; c++) {
        if ((f->s[off + c / 8] >> (c % 8)) & 1u) {
            f->present[present++] = c;
        }
    }
    p = f->s + off + bm;
    if (!read_varint(&p, f->s + end, &count)) {
        return fail(e, "DCT: band %zu: its coefficient count runs past the band's end", r);
    }
    blocks = (size_t)f->planes * present;
    if ((uint64_t)count != 64u * (uint64_t)blocks) {
        return fail(e, "DCT: band %zu codes %u coefficients for %zu blocks", r, count, blocks);
    }
    if (blocks == 0) {
        return 1;
    }
    if (f->dc_root < 0 || f->ac_root < 0) {
        return fail(e, "DCT: band %zu codes blocks, but a code tree is empty (all weights 0)", r);
    }
    bits_init(&b, p, (size_t)(f->s + end - p));
    if (!band_coefficients(f, &b, r, blocks, e)) {
        return 0;
    }
    band_put(f, buf, r, present);
    return 1;
}

// ---- alpha (A-6 D6) ------------------------------------------------------------------------------------

// A-6 D6.2: the LZ plane over the alpha bytes of all `total` pixels of the padded buffer.
static int alpha_lz(const uint8_t *p, const uint8_t *end, uint8_t *buf, size_t total, size_t pad_w, Err *e) {
    size_t i = 0;
    while (i < total) {
        unsigned flags;
        if (p >= end) {
            return fail(e, "alpha: LZ stream ends at pixel %zu of %zu", i, total);
        }
        flags = *p++;
        for (unsigned t = 0; t < 8 && i < total; t++) {
            uint32_t tok;
            int64_t dx, dy, src;
            size_t count;
            if (!((flags >> t) & 1u)) {
                if (p >= end) {
                    return fail(e, "alpha: LZ stream ends at pixel %zu of %zu", i, total);
                }
                buf[4 * i++ + 3] = *p++;
                continue;
            }
            if (end - p < 2) {
                return fail(e, "alpha: LZ copy token cut at pixel %zu of %zu", i, total);
            }
            tok = le16(p);
            p += 2;
            dx = (int64_t)(tok & 0x3fu) - ((tok & 0x20u) ? 64 : 0);
            dy = (tok >> 6) & 7u ? (int64_t)((tok >> 6) & 7u) - 8 : 0;
            count = (size_t)(tok >> 9) + 3;
            src = (int64_t)i + dy * (int64_t)pad_w + dx;
            if (src < 0 || (uint64_t)src >= i) {
                return fail(e, "alpha: LZ copy at pixel %zu reads outside the decoded plane", i);
            }
            for (size_t j = (size_t)src; count > 0 && i < total; count--, j++) {
                buf[4 * i++ + 3] = buf[4 * j + 3];
            }
        }
    }
    return 1;
}

// A-6 D6.3: the alpha blocks of mode 2 (N, 256 weights, N bytes coded with one v2 tree).
static int alpha_blocks(const Frame *f, const uint8_t *p, const uint8_t *end, uint8_t *buf, Err *e) {
    const size_t blocks = f->cols * f->rows, bmb = (blocks + 7) / 8;
    uint32_t wt[ALPHA_SYMBOLS], n;
    WNode nodes[2 * ALPHA_SYMBOLS - 1];
    size_t marked = 0;
    uint8_t *bm;
    Bits b;
    int root;
    if (end - p < 4) {
        return fail(e, "alpha blocks: the byte count is cut");
    }
    n = le32(p);
    p += 4;
    for (int i = 0; i < ALPHA_SYMBOLS; i++) {
        if (!read_varint(&p, end, &wt[i])) {
            return fail(e, "alpha blocks: weight %d of %d incomplete", i, ALPHA_SYMBOLS);
        }
    }
    root = build_wtree(nodes, wt, ALPHA_SYMBOLS, 1);
    if (root < 0) {
        return fail(e, "alpha blocks: all weights zero");
    }
    if (n < bmb || (uint64_t)n > (uint64_t)bmb + 64u * (uint64_t)blocks) {
        return fail(e, "alpha blocks: %u bytes for %zu blocks", n, blocks);
    }
    bits_init(&b, p, (size_t)(end - p));
    bm = (uint8_t *)malloc(bmb);
    if (!bm) {
        return fail(e, "out of memory");
    }
    for (size_t i = 0; i < bmb; i++) {
        const int v = read_wsym(&b, nodes, root, ALPHA_SYMBOLS);
        if (v < 0 || b.over) {
            free(bm);
            return fail(e, "alpha blocks: the codes end or lead nowhere at byte %zu of %u", i, n);
        }
        bm[i] = (uint8_t)v;
    }
    for (size_t k = 0; k < blocks; k++) {
        marked += (bm[k / 8] >> (k % 8)) & 1u;
    }
    if ((uint64_t)n != (uint64_t)bmb + 64u * (uint64_t)marked) {
        free(bm);
        return fail(e, "alpha blocks: %u bytes, but %zu blocks are marked", n, marked);
    }
    for (size_t k = 0; k < blocks; k++) {
        if (!((bm[k / 8] >> (k % 8)) & 1u)) {
            continue;
        }
        for (size_t i = 0; i < 64; i++) {
            const int v = read_wsym(&b, nodes, root, ALPHA_SYMBOLS);
            if (v < 0 || b.over) {
                free(bm);
                return fail(e, "alpha blocks: the codes end or lead nowhere in block %zu", k);
            }
            buf[(((k / f->cols) * 8 + i / 8) * f->pad_w + (k % f->cols) * 8 + i % 8) * 4 + 3] = (uint8_t)v;
        }
    }
    free(bm);
    return 1;
}

// A-6 D6.1: the alpha section at word `rows` of the offset table, in the caller's form.
static int frame_alpha(const Frame *f, uint8_t *buf, Err *e) {
    const size_t off = table_word(f, f->rows);
    const uint8_t *p, *end = f->s + f->n;
    uint32_t mode = 1;
    if (f->alpha == ALPHA_NONE) {
        return 1;
    }
    if (off >= f->n) {
        return fail(e, "alpha: section offset %zu at or past the stream's end", off);
    }
    p = f->s + off;
    if (f->alpha == ALPHA_MODE) {
        if (f->n - off < 4) {
            return fail(e, "alpha: the mode word is cut");
        }
        mode = le32(p);
        p += 4;
    }
    if (mode == 1) {
        return alpha_lz(p, end, buf, f->pad_w * f->rows * 8, f->pad_w, e);
    }
    if (mode == 2) {
        return alpha_blocks(f, p, end, buf, e);
    }
    return fail(e, "alpha: unknown mode %u", mode);
}

// Every band, then the alpha section, over `buf` (pad_w x pad_h pixels of B, G, R, A).
static int frame_decode(Frame *f, uint8_t *buf, Err *e) {
    for (size_t r = 0; r < f->rows; r++) {
        if (!band_decode(f, buf, r, e)) {
            return 0;
        }
    }
    return frame_alpha(f, buf, e);
}

// ---- CompressedBG (A-6 D1, D2.1, D2.10) ----------------------------------------------------------------

typedef struct {
    CbgHeader h;
    uint8_t *pix; // version 2: the padded buffer; versions 0 and 1: the packed rows
    size_t pad_w;
} CbgOut;

static int cbg2_decode(const uint8_t *s, size_t n, CbgOut *o, Err *e) {
    const CbgHeader *h = &o->h;
    uint8_t *table;
    Frame f;
    int ok;
    if (h->enc_len < ENC_LEN_MIN) {
        return fail(e, "CBG2: table of %u bytes, at least %d needed", h->enc_len, ENC_LEN_MIN);
    }
    table = cbg_table(s, h, e);
    if (!table) {
        return 0;
    }
    ok = frame_open(&f, s + 0x30 + h->enc_len, n - 0x30 - h->enc_len, table, h->w, h->h, h->bpp == 8 ? 1 : 3,
                    h->bpp == 32 ? ALPHA_MODE : ALPHA_NONE, e);
    free(table);
    if (!ok) {
        return 0;
    }
    o->pad_w = f.pad_w;
    o->pix = (uint8_t *)calloc(f.pad_w * f.rows * 8, 4);
    if (!o->pix) {
        frame_close(&f);
        return fail(e, "out of memory");
    }
    ok = frame_decode(&f, o->pix, e);
    frame_close(&f);
    return ok;
}

// Header, depth and version checks, then the version's decoder; no Python API (the GIL is released).
static int cbg_run(const uint8_t *s, size_t n, CbgOut *o, Err *e) {
    if (!cbg_header(s, n, &o->h, e)) {
        return 0;
    }
    if (o->h.bpp != 8 && o->h.bpp != 24 && o->h.bpp != 32) {
        return fail(e, "CBG: %u bits per pixel", o->h.bpp);
    }
    if (o->h.version > 2) {
        return fail(e, "CBG: version %u", o->h.version);
    }
    if (o->h.version == 2) {
        return cbg2_decode(s, n, o, e);
    }
    o->pix = (uint8_t *)malloc((size_t)o->h.w * o->h.h * (o->h.bpp / 8));
    if (!o->pix) {
        return fail(e, "out of memory");
    }
    return cbg1_decode(s, n, &o->h, o->pix, e);
}

// The output rows of a version 2 picture from its padded buffer: B, G, R (A), or the gray B byte.
static void cbg2_crop(const CbgOut *o, uint8_t *dst) {
    const size_t bytes = o->h.bpp / 8;
    for (size_t y = 0; y < o->h.h; y++) {
        const uint8_t *src = o->pix + y * o->pad_w * 4;
        for (size_t x = 0; x < o->h.w; x++, src += 4, dst += bytes) {
            memcpy(dst, src, bytes);
        }
    }
}

// The result object: the input's 16 bytes at 0x10, then the rows (Python's MemoryError when it fails).
static PyObject *cbg_bytes(const CbgOut *o, const uint8_t *header) {
    const size_t size = (size_t)o->h.w * o->h.h * (o->h.bpp / 8);
    PyObject *out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)(16 + size));
    uint8_t *dst;
    if (!out) {
        return NULL;
    }
    dst = (uint8_t *)PyBytes_AS_STRING(out);
    memcpy(dst, header, 16);
    if (o->h.version == 2) {
        cbg2_crop(o, dst + 16);
    } else {
        memcpy(dst + 16, o->pix, size);
    }
    return out;
}

PyObject *py_cbg_decode(PyObject *self, PyObject *args) {
    Py_buffer in;
    CbgOut o;
    Err e = {{0}};
    PyObject *out = NULL;
    PyThreadState *ts;
    int ok;
    (void)self;
    if (!PyArg_ParseTuple(args, "y*", &in)) {
        return NULL;
    }
    memset(&o, 0, sizeof o);
    ts = PyEval_SaveThread();
    ok = cbg_run((const uint8_t *)in.buf, (size_t)in.len, &o, &e);
    PyEval_RestoreThread(ts);
    if (ok) {
        out = cbg_bytes(&o, (const uint8_t *)in.buf + 0x10);
    } else {
        PyErr_SetString(PyExc_ValueError, e.msg);
    }
    free(o.pix);
    PyBuffer_Release(&in);
    return out;
}

// ---- the streamed BF_Movie frame (A-6 D1, D7) ----------------------------------------------------------

// The argument checks of A-6 D1, in its order; 1 when the frame may be decoded.
static int frame_args(const Py_buffer *quant, unsigned int w, unsigned int h, int alpha, const Py_buffer *buf, Err *e) {
    const size_t pad_w = ((size_t)w + 7) / 8 * 8, pad_h = ((size_t)h + 7) / 8 * 8;
    if (quant->len != QUANT_BYTES) {
        return fail(e, "dct_frame: quantisation tables of %zd bytes, not %d", quant->len, QUANT_BYTES);
    }
    if (w == 0 || h == 0 || pad_w > (size_t)PY_SSIZE_T_MAX / 4 / pad_h || (size_t)buf->len != pad_w * pad_h * 4) {
        return fail(e, "dct_frame: a %ux%u frame needs a buffer of %zu x %zu x 4 bytes, not %zd", w, h, pad_w, pad_h,
                    buf->len);
    }
    if (alpha < ALPHA_NONE || alpha > ALPHA_MODE) {
        return fail(e, "dct_frame: alpha form %d", alpha);
    }
    return 1;
}

// One frame over the caller's buffer; no Python API (the GIL is released).
static int frame_run(const Py_buffer *stream, const Py_buffer *quant, uint32_t w, uint32_t h, int alpha,
                     const Py_buffer *buf, Err *e) {
    Frame f;
    int ok = frame_open(&f, (const uint8_t *)stream->buf, (size_t)stream->len, (const uint8_t *)quant->buf, w, h, 3,
                        alpha, e);
    if (ok) {
        ok = frame_decode(&f, (uint8_t *)buf->buf, e);
        frame_close(&f);
    }
    return ok;
}

PyObject *py_dct_frame(PyObject *self, PyObject *args) {
    Py_buffer stream, quant, buf;
    unsigned int w, h;
    int alpha, ok;
    Err e = {{0}};
    (void)self;
    if (!PyArg_ParseTuple(args, "y*y*IIiw*", &stream, &quant, &w, &h, &alpha, &buf)) {
        return NULL;
    }
    ok = frame_args(&quant, w, h, alpha, &buf, &e);
    if (ok) {
        PyThreadState *ts = PyEval_SaveThread();
        ok = frame_run(&stream, &quant, w, h, alpha, &buf, &e);
        PyEval_RestoreThread(ts);
    }
    PyBuffer_Release(&stream);
    PyBuffer_Release(&quant);
    PyBuffer_Release(&buf);
    if (!ok) {
        PyErr_SetString(PyExc_ValueError, e.msg);
        return NULL;
    }
    Py_RETURN_NONE;
}
