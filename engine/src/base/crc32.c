// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// CRC-32 (base.h us_base_crc32): the reflected polynomial 0xEDB88320 a nibble at a time, with a 16-entry
// table instead of 256 entries: a megabyte of pack index checks at boot costs milliseconds, and the table
// stays one cache line.

#include "base/base.h"

// The CRC of each nibble value: entry i is i shifted through the polynomial four times. The host tests
// recompute it bit by bit (engine/tests/test_base.c).
static const uint32_t s_nibble[16] = {
    0x00000000u, 0x1DB71064u, 0x3B6E20C8u, 0x26D930ACu, 0x76DC4190u, 0x6B6B51F4u, 0x4DB26158u, 0x5005713Cu,
    0xEDB88320u, 0xF00F9344u, 0xD6D6A3E8u, 0xCB61B38Cu, 0x9B64C2B0u, 0x86D3D2D4u, 0xA00AE278u, 0xBDBDF21Cu,
};

uint32_t us_base_crc32(uint32_t crc, const void *data, uint32_t bytes) {
    const uint8_t *p = data;
    uint32_t c = ~crc;
    for (uint32_t i = 0; i < bytes; i++) {
        c ^= p[i];
        c = (c >> 4u) ^ s_nibble[c & 0xFu];
        c = (c >> 4u) ^ s_nibble[c & 0xFu];
    }
    return ~c;
}
