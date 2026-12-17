// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The seen registry (text.md section 7, ADR-0075; script.md sections 5 and 7): one bit per original command and
// command-less statement of the lowered game, by file and source offset, kept across sessions in play's memory; the
// VM reads and marks it before each op (us_vm_seen_attach), skip-read reads a message command's bit. The system save
// keeps it with the revision set, the SHA-256 (FIPS 180-4) prefix over every file's revision in the script directory's
// file order, so a registry of another revision set is reset (with a one-time notice) instead of read across
// revisions, which has no mapping.
//
// Layout of the system record's `seen` section (version 1): the revision set u8[8]; the bits u32 and the registry in
// ceil(bits / 32) u32 words (bit i: word i / 32, bit i % 32); then the CG and the movie registries, each its bits u32
// and its words likewise: the CGs none (zero bits: the gallery reads the command bits of the commands that show each
// picture, ui.md section 2 Gallery),
// the movies `seen_movie`'s bits by movie-class index (two words, the low first). A registry of another length is
// read whole and taken as far as this build keeps it.

#include "base/us_assert.h"
#include "play/play_int.h"

// ---- SHA-256 (FIPS 180-4, the public standard)
// ------------------------------------------------------------------------

static const uint32_t K[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u,
};

typedef struct sha_t {
    uint32_t h[8];
    uint8_t block[64];
    uint32_t fill;
    uint64_t bytes;
} sha_t;

static uint32_t rotr(uint32_t x, uint32_t n) {
    return (x >> n) | (x << (32u - n));
}

static void sha_block(sha_t *c) {
    uint32_t w[64];
    for (uint32_t i = 0; i < 16u; i++) {
        const uint8_t *b = c->block + (size_t)4u * i;
        w[i] = (uint32_t)b[0] << 24u | (uint32_t)b[1] << 16u | (uint32_t)b[2] << 8u | b[3];
    }
    for (uint32_t i = 16; i < 64u; i++) {
        const uint32_t s0 = rotr(w[i - 15u], 7u) ^ rotr(w[i - 15u], 18u) ^ (w[i - 15u] >> 3u);
        const uint32_t s1 = rotr(w[i - 2u], 17u) ^ rotr(w[i - 2u], 19u) ^ (w[i - 2u] >> 10u);
        w[i] = w[i - 16u] + s0 + w[i - 7u] + s1;
    }
    uint32_t v[8];
    for (uint32_t i = 0; i < 8u; i++) {
        v[i] = c->h[i];
    }
    for (uint32_t i = 0; i < 64u; i++) {
        const uint32_t t1 = v[7] + (rotr(v[4], 6u) ^ rotr(v[4], 11u) ^ rotr(v[4], 25u)) +
                            ((v[4] & v[5]) ^ (~v[4] & v[6])) + K[i] + w[i];
        const uint32_t t2 =
            (rotr(v[0], 2u) ^ rotr(v[0], 13u) ^ rotr(v[0], 22u)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
        for (uint32_t k = 7; k > 0u; k--) {
            v[k] = v[k - 1u];
        }
        v[4] += t1;
        v[0] = t1 + t2;
    }
    for (uint32_t i = 0; i < 8u; i++) {
        c->h[i] += v[i];
    }
}

static void sha_put(sha_t *c, uint8_t b) {
    c->block[c->fill++] = b;
    c->bytes++;
    if (c->fill == 64u) {
        sha_block(c);
        c->fill = 0;
    }
}

static void sha_init(sha_t *c) {
    static const uint32_t H0[8] = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
                                   0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
    *c = (sha_t){.fill = 0, .bytes = 0};
    for (uint32_t i = 0; i < 8u; i++) {
        c->h[i] = H0[i];
    }
}

// The digest's first 8 bytes.
static void sha_prefix(sha_t *c, uint8_t out[8]) {
    const uint64_t bits = c->bytes * 8u;
    sha_put(c, 0x80u);
    while (c->fill != 56u) {
        sha_put(c, 0);
    }
    for (uint32_t i = 0; i < 8u; i++) {
        c->block[56u + i] = (uint8_t)(bits >> (56u - 8u * i));
    }
    sha_block(c);
    for (uint32_t i = 0; i < 8u; i++) {
        out[i] = (uint8_t)(c->h[i / 4u] >> (24u - 8u * (i % 4u)));
    }
}

// ---- the registry
// -------------------------------------------------------------------------------------------------------

// The movie registry's bits (us_play_t.seen_movie).
#define MOVIE_BITS 64u

static uint32_t words_of(uint32_t bits) {
    return (bits + 31u) / 32u;
}

us_err_t us_play_seen_init(us_play_t *p, us_mem_arena_t *arena) {
    const uint32_t bits = p->dir.header->seen_bits;
    if (words_of(bits) * 4u > US_BUDGET_PLAY_SEEN_BYTES) {
        return US_E_VM_BAD_HEADER; // a registry beyond play's budget (spec/modules.toml runtime.play.params.seen_bytes)
    }
    void *words = NULL;
    us_err_t err = us_mem_arena_take(arena, words_of(bits) * 4u, 8u, &words);
    if (err != US_OK) {
        return err;
    }
    p->seen = words;
    for (uint32_t i = 0; i < words_of(bits); i++) {
        p->seen[i] = 0;
    }
    us_vm_seen_attach(&p->vm, p->seen, bits);
    sha_t c;
    sha_init(&c);
    for (uint32_t f = 0; f < p->dir.header->files; f++) {
        us_script_file_t rec;
        us_script_file_read(p->dir.files + (size_t)f * sizeof(us_script_file_t), &rec);
        for (uint32_t i = 0; i < 8u; i++) {
            sha_put(&c, rec.revision[i]);
        }
    }
    sha_prefix(&c, p->revisions);
    return US_OK;
}

us_err_t us_play_seen_write(us_play_t *p, us_serial_t *w) {
    const uint32_t bits = p->dir.header->seen_bits;
    us_serial_put_bytes(w, p->revisions, 8u);
    us_serial_put_u32(w, bits);
    for (uint32_t i = 0; i < words_of(bits); i++) {
        us_serial_put_u32(w, p->seen[i]);
    }
    us_serial_put_u32(w, 0); // the CG registry: none yet
    us_serial_put_u32(w, MOVIE_BITS);
    us_serial_put_u32(w, (uint32_t)p->seen_movie);
    us_serial_put_u32(w, (uint32_t)(p->seen_movie >> 32u));
    return us_serial_status(w);
}

// Reads a registry of a bits count and its words, keeping its first two words (0 for words it lacks).
static uint64_t registry(us_serial_t *r) {
    const uint32_t n = us_serial_get_u32(r);
    uint64_t kept = 0;
    for (uint32_t i = 0; i < words_of(n) && us_serial_status(r) == US_OK; i++) {
        const uint64_t v = us_serial_get_u32(r);
        kept |= i < 2u ? v << (32u * i) : 0u;
    }
    return kept;
}

us_err_t us_play_seen_read(us_play_t *p, us_serial_t *r, bool apply) {
    uint8_t revisions[8];
    us_serial_get_bytes(r, revisions, 8u);
    const uint32_t bits = us_serial_get_u32(r);
    bool same = bits == p->dir.header->seen_bits;
    for (uint32_t i = 0; i < 8u; i++) {
        same = same && revisions[i] == p->revisions[i];
    }
    for (uint32_t i = 0; i < words_of(bits) && us_serial_status(r) == US_OK; i++) {
        const uint32_t v = us_serial_get_u32(r);
        if (apply && same) {
            p->seen[i] = v;
        }
    }
    (void)registry(r); // the CGs: none kept yet
    const uint64_t movies = registry(r);
    if (us_serial_status(r) != US_OK) {
        return US_E_SAVE_CORRUPT;
    }
    if (apply) {
        p->seen_movie = same ? movies : 0u;
    }
    if (apply && !same) { // another revision set: the registries start empty, with a notice (text.md section 7)
        for (uint32_t i = 0; i < words_of(p->dir.header->seen_bits); i++) {
            p->seen[i] = 0;
        }
        p->seen_reset = true;
    }
    return US_OK;
}

bool us_play_seen_reset(us_play_t *p) {
    const bool was = p->seen_reset;
    p->seen_reset = false;
    return was;
}
