// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The interface mock-ups' EBOOT between its files: main.c's helpers (uimock.txt's lines, memory, the package's reads,
// a backdrop's draw, a frame's dump) and uiscreen.c's ui screens (main.c's SEC_UI sections).

#ifndef UIMOCK_H
#define UIMOCK_H

#include <stdbool.h>
#include <stdint.h>

#include "mem/mem.h"
#include "pack/pack.h"
#include "text/text.h"

// The backdrops uimock.bin holds at most (its pictures and its font's assets as many).
#define UIMOCK_SLOTS 64u

// What a ui screen takes of main.c's: the package's text with its font (ui's, as the session's text is app's), the
// buffer the unit blocks are read into, and uimock.bin's backdrops by index (UIMOCK_SLOTS of them, NULL: none).
typedef struct uimock_ui_t {
    us_text_t *text;
    const us_dma_buf_t *block;
    const uint8_t *const *backdrops;
} uimock_ui_t;

// Appends the line `key`=`v` to uimock.txt.
void uimock_put(const char *key, uint32_t v);

// An arena of `bytes` of the system's memory into *a; false when the system has no block that large.
bool uimock_arena(uint32_t bytes, us_mem_arena_t *a);

// Asset `a` read whole into `dst`, a chunk at a time (pack.h: main, at boot).
bool uimock_read_asset(const us_pack_asset_t *a, const us_dma_buf_t *dst);

// Backdrop `b` (the screen's size, straight RGBA, opaque) drawn over the whole frame being built, replacing it.
void uimock_backdrop(const uint8_t *b);

// The frame drawn so far into back buffer `back` (gpu's offset), finished by the GE, into file `name` beside the
// EBOOT (the screen's RGBA rows).
bool uimock_dump(uint32_t back, const char *name);

// Ui screen `k` (uiscreen.c): ui booted from the package at the first, the screen's commands (`bytes` of SEC_UI's
// body, little-endian words) played, then its frame drawn once more into uimock_s<k>.raw. False when ui does not
// boot, a command fails (ui does not show the screen it expects, the cache does not settle) or the dump fails.
bool uimock_ui_run(const uimock_ui_t *ui, uint32_t k, const uint8_t *body, uint32_t bytes);

#endif // UIMOCK_H
