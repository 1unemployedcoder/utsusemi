// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The save writer interface (us_serial.h): a little-endian cursor that fails once and stays failed.

#include "base/us_serial.h"

#include <stddef.h>

void us_serial_writer(us_serial_t *s, uint8_t *out, uint32_t capacity) {
    *s = (us_serial_t){.out = out, .in = NULL, .size = capacity, .pos = 0, .err = US_OK};
}

void us_serial_reader(us_serial_t *s, const uint8_t *in, uint32_t size) {
    *s = (us_serial_t){.out = NULL, .in = in, .size = size, .pos = 0, .err = US_OK};
}

// Reserves `bytes` at the cursor: where they start, or NULL after a failure that reserves nothing.
static uint8_t *put_room(us_serial_t *s, uint32_t bytes) {
    if (s->err != US_OK || s->out == NULL || bytes > s->size - s->pos) {
        if (s->err == US_OK) {
            s->err = US_E_SAVE_FAILED;
        }
        return NULL;
    }
    uint8_t *p = s->out + s->pos;
    s->pos += bytes;
    return p;
}

static const uint8_t *get_room(us_serial_t *s, uint32_t bytes) {
    if (s->err != US_OK || s->in == NULL || bytes > s->size - s->pos) {
        if (s->err == US_OK) {
            s->err = US_E_SAVE_CORRUPT;
        }
        return NULL;
    }
    const uint8_t *p = s->in + s->pos;
    s->pos += bytes;
    return p;
}

static void put_le(us_serial_t *s, uint64_t v, uint32_t bytes) {
    uint8_t *p = put_room(s, bytes);
    if (p != NULL) {
        for (uint32_t i = 0; i < bytes; i++) {
            p[i] = (uint8_t)(v >> (8u * i));
        }
    }
}

static uint64_t get_le(us_serial_t *s, uint32_t bytes) {
    const uint8_t *p = get_room(s, bytes);
    uint64_t v = 0;
    if (p != NULL) {
        for (uint32_t i = 0; i < bytes; i++) {
            v |= (uint64_t)p[i] << (8u * i);
        }
    }
    return v;
}

void us_serial_put_u8(us_serial_t *s, uint8_t v) {
    put_le(s, v, 1u);
}

void us_serial_put_u16(us_serial_t *s, uint16_t v) {
    put_le(s, v, 2u);
}

void us_serial_put_u32(us_serial_t *s, uint32_t v) {
    put_le(s, v, 4u);
}

void us_serial_put_u64(us_serial_t *s, uint64_t v) {
    put_le(s, v, 8u);
}

void us_serial_put_i32(us_serial_t *s, int32_t v) {
    put_le(s, (uint32_t)v, 4u);
}

void us_serial_put_bytes(us_serial_t *s, const void *data, uint32_t bytes) {
    uint8_t *p = put_room(s, bytes);
    const uint8_t *from = data;
    for (uint32_t i = 0; p != NULL && i < bytes; i++) {
        p[i] = from[i];
    }
}

uint8_t us_serial_get_u8(us_serial_t *s) {
    return (uint8_t)get_le(s, 1u);
}

uint16_t us_serial_get_u16(us_serial_t *s) {
    return (uint16_t)get_le(s, 2u);
}

uint32_t us_serial_get_u32(us_serial_t *s) {
    return (uint32_t)get_le(s, 4u);
}

uint64_t us_serial_get_u64(us_serial_t *s) {
    return get_le(s, 8u);
}

int32_t us_serial_get_i32(us_serial_t *s) {
    // two's complement back from the u32 the writer stored, without relying on an out-of-range conversion
    const uint32_t u = (uint32_t)get_le(s, 4u);
    return u <= (uint32_t)INT32_MAX ? (int32_t)u : -(int32_t)(~u) - 1;
}

void us_serial_get_bytes(us_serial_t *s, void *data, uint32_t bytes) {
    const uint8_t *p = get_room(s, bytes);
    uint8_t *to = data;
    for (uint32_t i = 0; i < bytes; i++) {
        to[i] = p != NULL ? p[i] : 0u;
    }
}

us_err_t us_serial_status(const us_serial_t *s) {
    return s->err;
}
