// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The save writer interface (spec/formats.toml save.*; ADR-0050): each section of a save record is
// written and read by the module that owns it through a us_serial_t, so `save` frames, checksums and
// stores the record without depending on any subsystem. Little-endian, like every format of the package.
// A writer or reader that runs out of room fails once and stays failed: later calls do nothing (a get
// returns zero) and us_serial_status reports the first failure, so a section is written or read without
// checking each call. Only the main thread saves and loads.

#ifndef US_SERIAL_H
#define US_SERIAL_H

#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"

// A cursor over one record's bytes, writing (us_serial_writer) or reading (us_serial_reader).
typedef struct us_serial_t {
    uint8_t *out;      // the writer's destination, NULL for a reader
    const uint8_t *in; // the reader's source, NULL for a writer
    uint32_t size;     // the capacity (writer) or the length (reader)
    uint32_t pos;      // bytes written or read so far
    us_err_t err;      // the first failure: US_E_SAVE_FAILED (no room to write), US_E_SAVE_CORRUPT (read past the end)
} us_serial_t;

// Starts a writer over `capacity` bytes at `out` (the record buffer `save` owns).
US_THREADS(main)
void us_serial_writer(us_serial_t *s, uint8_t *out, uint32_t capacity);

// Starts a reader over the `size` bytes at `in` (a record whose frame `save` has checked).
US_THREADS(main)
void us_serial_reader(us_serial_t *s, const uint8_t *in, uint32_t size);

// Writes one value, little-endian; past the capacity the writer fails with US_E_SAVE_FAILED.
US_THREADS(main)
void us_serial_put_u8(us_serial_t *s, uint8_t v);

// Writes a u16, little-endian (as us_serial_put_u8).
US_THREADS(main)
void us_serial_put_u16(us_serial_t *s, uint16_t v);

// Writes a u32, little-endian (as us_serial_put_u8).
US_THREADS(main)
void us_serial_put_u32(us_serial_t *s, uint32_t v);

// Writes a u64, little-endian (as us_serial_put_u8): keys and the session clock.
US_THREADS(main)
void us_serial_put_u64(us_serial_t *s, uint64_t v);

// Writes an i32 as its two's-complement u32 (as us_serial_put_u8).
US_THREADS(main)
void us_serial_put_i32(us_serial_t *s, int32_t v);

// Writes `bytes` bytes as they are (a key's bytes, a bitset); all of them or, past the capacity, none.
US_THREADS(main)
void us_serial_put_bytes(us_serial_t *s, const void *data, uint32_t bytes);

// Reads one value; past the end the reader fails with US_E_SAVE_CORRUPT and every read returns 0.
US_THREADS(main)
uint8_t us_serial_get_u8(us_serial_t *s);

// Reads a u16 (as us_serial_get_u8).
US_THREADS(main)
uint16_t us_serial_get_u16(us_serial_t *s);

// Reads a u32 (as us_serial_get_u8).
US_THREADS(main)
uint32_t us_serial_get_u32(us_serial_t *s);

// Reads a u64 (as us_serial_get_u8).
US_THREADS(main)
uint64_t us_serial_get_u64(us_serial_t *s);

// Reads an i32 written by us_serial_put_i32 (as us_serial_get_u8).
US_THREADS(main)
int32_t us_serial_get_i32(us_serial_t *s);

// Reads `bytes` bytes into `data`; past the end the reader fails and `data` is zero-filled.
US_THREADS(main)
void us_serial_get_bytes(us_serial_t *s, void *data, uint32_t bytes);

// US_OK, or the cursor's first failure (US_E_SAVE_FAILED for a writer, US_E_SAVE_CORRUPT for a reader).
US_THREADS(main)
US_MUST_CHECK us_err_t us_serial_status(const us_serial_t *s);

#endif // US_SERIAL_H
