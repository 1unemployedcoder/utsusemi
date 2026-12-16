// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Synthetic packages for the host tests of pack, loader and cache (C-TEST-1; synthetic data only, G-DATA-1):
// pack files written byte by byte from spec/formats.toml's layouts (pack.header, pack.index_entry,
// asset.picture) by offsets of their own, so a reader that disagrees with the spec fails the tests, and
// picture assets whose every tile says which picture and tile it is.

#ifndef US_TEST_PACK_H
#define US_TEST_PACK_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include "base/base.h"
#include "us_test.h"

enum {
    US_TEST_SECTOR = 2048,   // formats.toml meta.sector
    US_TEST_BLOCK = 65536,   // formats.toml meta.block
    US_TEST_HEADER = 128,    // pack.header size
    US_TEST_ENTRY = 12,      // pack.index_entry size
    US_TEST_PICTURE = 48,    // asset.picture size
    US_TEST_PALETTE = 1024,  // a T8 palette: 256 colours of u32
    US_TEST_CLASSES = 13,    // one past the highest class number of pack.classes
    US_TEST_INDEX_BITS = 27, // key.asset.index_bits
    US_TEST_CRC_AT = 44,     // pack.header header_crc32's offset
};

// pack.classes by number, as their file names.
static inline const char *us_test_class_name(uint32_t cls) {
    static const char *const names[US_TEST_CLASSES] = {"",    "script", "text",  "font", "ui",    "bg",   "cg",
                                                       "obj", "fx",     "voice", "se",   "music", "movie"};
    return cls < US_TEST_CLASSES ? names[cls] : "";
}

// An asset to pack: its bytes and its index entry's meta.
typedef struct us_test_asset_t {
    const uint8_t *bytes;
    uint32_t size;
    uint32_t meta;
} us_test_asset_t;

static inline void us_test_put16(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8u);
}

static inline void us_test_put32(uint8_t *p, uint32_t v) {
    us_test_put16(p, v);
    us_test_put16(p + 2, v >> 16u);
}

// The bytes of `n` blocks, as an offset into memory.
static inline size_t us_test_blocks(uint32_t n) {
    return (size_t)n * US_TEST_BLOCK;
}

static inline uint32_t us_test_round(uint32_t v, uint32_t to) {
    return (v + to - 1u) / to * to;
}

// Sets the header CRC of the pack image at `p` (formats.toml pack.header header_crc32: the header with the
// field zeroed), after the header changed.
static inline void us_test_pack_restamp(uint8_t *p) {
    us_test_put32(p + US_TEST_CRC_AT, 0);
    us_test_put32(p + US_TEST_CRC_AT, us_base_crc32(0, p, US_TEST_HEADER));
}

// The pack file of part `part` of class `cls` whose earlier parts hold `first` assets, holding `assets`,
// stamped with package id `id` (16 bytes): the header, the index right after it, the data from the next
// sector, every asset from a sector boundary. Its size, or 0 when it does not fit `room`.
static inline uint32_t us_test_pack_build(uint8_t *out, uint32_t room, uint32_t cls, uint32_t part, uint32_t first,
                                          const us_test_asset_t *assets, uint32_t count, const uint8_t *id) {
    const uint32_t data_at = us_test_round(US_TEST_HEADER + count * US_TEST_ENTRY, US_TEST_SECTOR);
    uint32_t end = data_at;
    for (uint32_t i = 0; i < count; i++) {
        end += us_test_round(assets[i].size, US_TEST_SECTOR);
    }
    if (end > room) {
        return 0;
    }
    us_test_fill(out, 0, end);
    out[0] = 'U';
    out[1] = 'S';
    out[2] = 'P';
    out[3] = 'K';
    us_test_put16(out + 4, 1);
    out[6] = (uint8_t)cls;
    out[7] = (uint8_t)part;
    us_test_put32(out + 8, first);
    us_test_put32(out + 12, count);
    us_test_put32(out + 16, US_TEST_HEADER);
    us_test_put32(out + 20, data_at);
    us_test_copy(out + 24, id, 16);
    uint32_t at = data_at;
    for (uint32_t i = 0; i < count; i++) {
        uint8_t *e = out + US_TEST_HEADER + (size_t)i * US_TEST_ENTRY;
        us_test_put32(e, (at - data_at) / US_TEST_SECTOR);
        us_test_put32(e + 4, assets[i].size);
        us_test_put32(e + 8, assets[i].meta);
        us_test_copy(out + at, assets[i].bytes, assets[i].size);
        at += us_test_round(assets[i].size, US_TEST_SECTOR);
    }
    us_test_put32(out + 40, us_base_crc32(0, out + US_TEST_HEADER, count * US_TEST_ENTRY));
    us_test_pack_restamp(out);
    return end;
}

// Writes `bytes` of `data` to `path`, replacing it.
static inline bool us_test_file_write(const char *path, const uint8_t *data, uint32_t bytes) {
    FILE *f = fopen(path, "wb");
    if (f == NULL) {
        return false;
    }
    const size_t n = fwrite(data, 1, bytes, f);
    return fclose(f) == 0 && n == bytes;
}

// `<dir>/<class><part:02>.usp`.
static inline void us_test_pack_path(char *out, size_t room, const char *dir, uint32_t cls, uint32_t part) {
    const char digits[] = {(char)('0' + part / 10u % 10u), (char)('0' + part % 10u), '.', 'u', 's', 'p', '\0'};
    char name[32];
    char at_dir[300];
    us_test_join(name, sizeof name, us_test_class_name(cls), digits);
    us_test_join(at_dir, sizeof at_dir, dir, "/");
    us_test_join(out, room, at_dir, name);
}

// A package to write: per class its assets (part 0 only); classes without any get an empty pack.
typedef struct us_test_package_t {
    const us_test_asset_t *assets[US_TEST_CLASSES];
    uint32_t count[US_TEST_CLASSES];
    uint8_t id[16];
} us_test_package_t;

// Room for one pack image while a package is written.
static uint8_t s_test_pack_image[24u << 20u];

// Writes every class's pack of `pkg` into `dir`; true when every file was written.
static inline bool us_test_package_write(const char *dir, const us_test_package_t *pkg) {
    for (uint32_t c = 1; c < US_TEST_CLASSES; c++) {
        const uint32_t n = us_test_pack_build(s_test_pack_image, (uint32_t)sizeof s_test_pack_image, c, 0, 0,
                                              pkg->assets[c], pkg->count[c], pkg->id);
        char path[300];
        us_test_pack_path(path, sizeof path, dir, c, 0);
        if (n == 0u || !us_test_file_write(path, s_test_pack_image, n)) {
            return false;
        }
    }
    return true;
}

// A fresh temporary directory named after `what` into `out`; true when made.
static inline bool us_test_tmpdir(char *out, size_t room, const char *what) {
    const char *tmp = getenv("TMPDIR");
    char head[300];
    char tail[64];
    us_test_join(head, sizeof head, tmp != NULL ? tmp : "/tmp", "/us_test_");
    us_test_join(tail, sizeof tail, what, "_XXXXXX");
    us_test_join(out, room, head, tail);
    return mkdtemp(out) != NULL;
}

// What a test tile holds at byte `i`: tile `k` of picture `tag`, so a block shows which tile landed in it.
static inline uint8_t us_test_tile_byte(uint32_t tag, uint32_t k, uint32_t i) {
    return (uint8_t)(tag * 31u + k * 7u + (i >> 6u) + i);
}

// A picture asset (formats.toml asset.picture) of `format` (0 8888, 1 T8 with a palette, 3 I8) with
// tiles_x * tiles_y * frames tiles: the header, the palette of a T8, the opaque-tile mask, then the tiles from
// the next sector, each one block filled by us_test_tile_byte(tag, k, i). Its size, or 0 when it does not fit
// `room`.
static inline uint32_t us_test_picture(uint8_t *out, uint32_t room, uint32_t format, uint32_t tx, uint32_t ty,
                                       uint32_t frames, uint32_t tag) {
    const uint32_t tiles = tx * ty * frames;
    const uint32_t pal = format == 1u ? US_TEST_PICTURE : 0u;
    const uint32_t mask_at = US_TEST_PICTURE + (format == 1u ? US_TEST_PALETTE : 0u);
    const uint32_t mask_end = mask_at + (tiles + 7u) / 8u;
    const uint32_t tile_at = tiles != 0u ? us_test_round(mask_end, US_TEST_SECTOR) : mask_end;
    const uint32_t size = tile_at + tiles * US_TEST_BLOCK;
    if (size > room) {
        return 0;
    }
    us_test_fill(out, 0, tile_at);
    us_test_put16(out + 0, tx * 126u);  // w
    us_test_put16(out + 2, ty * 126u);  // h
    us_test_put32(out + 4, 0x10000u);   // stored_scale
    us_test_put16(out + 12, tx * 126u); // full_w
    us_test_put16(out + 14, ty * 126u); // full_h
    us_test_put16(out + 36, tx * 336u); // src_w: the frame in source pixels (126 canvas pixels are 336)
    us_test_put16(out + 38, ty * 336u); // src_h; anchor_x, anchor_y zero: the top-left corner
    out[16] = (uint8_t)format;
    out[17] = (uint8_t)tx;
    out[18] = (uint8_t)ty;
    out[19] = (uint8_t)frames;
    us_test_put32(out + 24, pal);
    us_test_put32(out + 28, tile_at);
    us_test_put32(out + 32, mask_at);
    for (uint32_t i = 0; pal != 0u && i < US_TEST_PALETTE; i++) {
        out[pal + i] = (uint8_t)(i ^ tag);
    }
    for (uint32_t k = 0; k < tiles; k += 2u) {
        out[mask_at + k / 8u] = (uint8_t)(out[mask_at + k / 8u] | 1u << (k % 8u)); // every other tile opaque
    }
    for (uint32_t k = 0; k < tiles; k++) {
        for (uint32_t i = 0; i < US_TEST_BLOCK; i++) {
            out[tile_at + k * US_TEST_BLOCK + i] = us_test_tile_byte(tag, k, i);
        }
    }
    return size;
}

// The index entry meta of picture `pic` (formats.toml pack.index_entry: its header's format and stored scale) with
// `smaller` variants of its chain after it.
static inline uint32_t us_test_picture_meta(const uint8_t *pic, uint32_t smaller) {
    const uint32_t scale =
        (uint32_t)pic[4] | (uint32_t)pic[5] << 8u | (uint32_t)pic[6] << 16u | (uint32_t)pic[7] << 24u;
    return (uint32_t)pic[16] | smaller << 4u | scale << 9u;
}

#endif // US_TEST_PACK_H
