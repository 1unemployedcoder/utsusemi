// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Format facts: the PNG specification (ISO/IEC 15948: signature, IHDR, IDAT, IEND, chunk CRC-32), zlib (RFC 1950:
// header, Adler-32) and deflate's stored block (RFC 1951), public standards; the icon's size and form are the ones
// Stage 0 saved on the PSP (system.md section 1, spec/modules.toml runtime.save.params.icon0_bytes).
// ICON0 (save_int.h): a 144x80 RGB PNG whose one IDAT holds one stored deflate block, so the scaler writes the icon's
// rows straight into the PNG and sealing it is two checksums; nothing is compressed and no picture buffer exists
// beside it.

#include <stddef.h>

#include "base/base.h"
#include "base/us_assert.h"
#include "save/save_int.h"

// A row: its filter byte (0, none), then the pixels.
#define ROW_BYTES (1u + US_SAVE_ICON_W * 3u)
// What the stored block holds.
#define RAW_BYTES (ROW_BYTES * US_SAVE_ICON_H)
// The chunks' places: the 8-byte signature, IHDR (a 13-byte body), IDAT (the zlib header, the stored block's
// 5-byte header, the rows, the Adler-32), IEND. A chunk is its length, its type, its body and the CRC-32 of type and
// body.
#define IHDR_AT     8u
#define IDAT_AT     (IHDR_AT + 12u + 13u)
#define IDAT_BODY   (2u + 5u + RAW_BYTES + 4u)
#define RAW_AT      (IDAT_AT + 8u + 2u + 5u)
#define ADLER_AT    (RAW_AT + RAW_BYTES)
#define IDAT_CRC_AT (ADLER_AT + 4u)
#define IEND_AT     (IDAT_CRC_AT + 4u)
// Adler-32's modulus (RFC 1950).
#define ADLER_BASE 65521u

_Static_assert(IEND_AT + 12u == US_SAVE_ICON_BYTES, "ICON0 is the stored-deflate PNG of the size Stage 0 saved");
_Static_assert(RAW_BYTES <= 0xFFFFu, "one stored block holds the rows");

static struct {
    uint8_t *png; // save's ICON0 buffer
} s;

static void be32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24u);
    p[1] = (uint8_t)(v >> 16u);
    p[2] = (uint8_t)(v >> 8u);
    p[3] = (uint8_t)v;
}

static void le16(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8u);
}

// Starts the chunk at `at`: its body's length and its type.
static void chunk(uint32_t at, uint32_t body, const char type[4]) {
    be32(s.png + at, body);
    for (uint32_t i = 0; i < 4u; i++) {
        s.png[at + 4u + i] = (uint8_t)type[i];
    }
}

// Ends the chunk at `at` of `body` bytes: the CRC-32 of its type and body.
static void chunk_crc(uint32_t at, uint32_t body) {
    be32(s.png + at + 8u + body, us_base_crc32(0, s.png + at + 4u, 4u + body));
}

static uint32_t adler32(const uint8_t *p, uint32_t bytes) {
    uint32_t a = 1;
    uint32_t b = 0;
    for (uint32_t i = 0; i < bytes; i++) {
        a = (a + p[i]) % ADLER_BASE;
        b = (b + a) % ADLER_BASE;
    }
    return (b << 16u) | a;
}

void us_save_icon_init(uint8_t *buf) {
    static const uint8_t SIGNATURE[8] = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1A, '\n'};
    s.png = buf;
    for (uint32_t i = 0; i < US_SAVE_ICON_BYTES; i++) {
        buf[i] = 0; // black rows, filter bytes 0 (none), and every zero field below
    }
    for (uint32_t i = 0; i < 8u; i++) {
        buf[i] = SIGNATURE[i];
    }
    chunk(IHDR_AT, 13u, "IHDR");
    be32(buf + IHDR_AT + 8u, US_SAVE_ICON_W);
    be32(buf + IHDR_AT + 12u, US_SAVE_ICON_H);
    buf[IHDR_AT + 16u] = 8u; // bits per sample
    buf[IHDR_AT + 17u] = 2u; // colour type: RGB (compression, filter and interlace methods stay 0)
    chunk_crc(IHDR_AT, 13u);
    chunk(IDAT_AT, IDAT_BODY, "IDAT");
    buf[IDAT_AT + 8u] = 0x78u;  // zlib: deflate with a 32 KiB window
    buf[IDAT_AT + 9u] = 0x01u;  // no dictionary, level 0; the header is a multiple of 31
    buf[IDAT_AT + 10u] = 0x01u; // the final block, stored
    le16(buf + IDAT_AT + 11u, RAW_BYTES);
    le16(buf + IDAT_AT + 13u, ~RAW_BYTES & 0xFFFFu);
    chunk(IEND_AT, 0u, "IEND");
    chunk_crc(IEND_AT, 0u);
}

uint8_t *us_save_icon_pixels(uint32_t y) {
    US_ASSERT(y < US_SAVE_ICON_H);
    const uint32_t at = RAW_AT + y * ROW_BYTES + 1u;
    return s.png + at;
}

const uint8_t *us_save_icon_seal(void) {
    be32(s.png + ADLER_AT, adler32(s.png + RAW_AT, RAW_BYTES));
    chunk_crc(IDAT_AT, IDAT_BODY);
    return s.png;
}

// The big-endian word at `p`.
static uint32_t get_be32(const uint8_t *p) {
    return (uint32_t)p[0] << 24u | (uint32_t)p[1] << 16u | (uint32_t)p[2] << 8u | (uint32_t)p[3];
}

// Whether `png` (US_SAVE_ICON_BYTES) is an ICON0 this build writes: the frame's fixed bytes as us_save_icon_init
// writes them, every row's filter byte none, the Adler-32 and the IDAT chunk's CRC-32 those of its rows.
static bool icon_form(const uint8_t *png) {
    for (uint32_t i = 0; i < RAW_AT; i++) {
        if (png[i] != s.png[i]) {
            return false;
        }
    }
    for (uint32_t i = IEND_AT; i < US_SAVE_ICON_BYTES; i++) {
        if (png[i] != s.png[i]) {
            return false;
        }
    }
    for (uint32_t y = 0; y < US_SAVE_ICON_H; y++) {
        if (png[RAW_AT + y * ROW_BYTES] != 0u) {
            return false;
        }
    }
    return get_be32(png + ADLER_AT) == adler32(png + RAW_AT, RAW_BYTES) &&
           get_be32(png + IDAT_CRC_AT) == us_base_crc32(0, png + IDAT_AT + 4u, 4u + IDAT_BODY);
}

// The pixels the unpack writes over before reading them: those of row 0 whose 8888 lands on their own RGB bytes or
// a later pixel's (4 i < RAW_AT + 1 + 3 i, i.e. i below RAW_AT + 1), copied aside first.
#define AHEAD (RAW_AT + 1u)

bool us_save_icon_unpack(uint8_t *buf, uint32_t bytes, uint32_t room) {
    const uint32_t pixels = US_SAVE_ICON_W * US_SAVE_ICON_H;
    US_ASSERT(room >= 4u * pixels && room >= US_SAVE_ICON_BYTES);
    if (bytes != US_SAVE_ICON_BYTES || !icon_form(buf)) {
        return false;
    }
    uint8_t head[3u * AHEAD];
    for (uint32_t i = 0; i < 3u * AHEAD; i++) {
        head[i] = buf[RAW_AT + 1u + i];
    }
    // from the last pixel back: pixel i's 8888 bytes [4 i, 4 i + 4) lie at or after its RGB bytes for i from AHEAD on
    // (4 i >= RAW_AT + 1 + 433 y + 3 x there), so no pixel before it is written over unread
    for (uint32_t i = pixels; i-- > 0u;) {
        const uint32_t y = i / US_SAVE_ICON_W;
        const uint32_t x = i % US_SAVE_ICON_W;
        const uint8_t *rgb =
            i < AHEAD ? head + (size_t)3u * i : buf + RAW_AT + (size_t)y * ROW_BYTES + 1u + (size_t)3u * x;
        const uint8_t r = rgb[0];
        const uint8_t g = rgb[1];
        const uint8_t b = rgb[2];
        uint8_t *out = buf + (size_t)4u * i;
        out[0] = r;
        out[1] = g;
        out[2] = b;
        out[3] = 0xFFu;
    }
    return true;
}
