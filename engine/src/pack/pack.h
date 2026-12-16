// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The package's pack files (ADR-0025, ADR-0056; resources.md section 2): one pack per asset class, split into
// parts, each a validated header (spec/formats.toml pack.header), a dense index (pack.index_entry) and
// sector-aligned data. pack opens and validates every pack at boot, keeps the indices, and turns an asset id
// (class << key.asset.index_bits | index) into its file, offset, size and meta in constant time; it reads at
// most one chunk of an asset into a device buffer (the loader's reads, and boot's), reads the script
// directory's header at boot, and checks after a reopen that the card still holds the same package.

#ifndef US_PACK_H
#define US_PACK_H

#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "gen/us_formats.h"
#include "mem/mem.h"
#include "mem/us_dma.h"

// An asset id's class (spec/formats.toml pack.classes, key.asset.class_bits).
#define US_PACK_CLASS(id) ((uint32_t)(id) >> US_FORMATS_KEY_ASSET_INDEX_BITS)
// An asset id's index within its class (key.asset.index_bits).
#define US_PACK_INDEX(id) ((uint32_t)(id) & ((1u << US_FORMATS_KEY_ASSET_INDEX_BITS) - 1u))
// The id of asset `index` of class `cls`.
#define US_PACK_ID(cls, index) ((uint32_t)(cls) << US_FORMATS_KEY_ASSET_INDEX_BITS | (uint32_t)(index))

// Where an asset lives: what us_pack_locate gives and us_pack_read takes. Plain data any thread may pass on.
typedef struct us_pack_asset_t {
    uint32_t id;     // the asset id
    uint32_t file;   // pack's file (a part of the asset's class)
    uint32_t offset; // the asset's first byte in that file
    uint32_t size;   // the asset's bytes
    uint32_t meta;   // the index entry's class-specific facts (formats.toml pack.index_entry meta)
} us_pack_asset_t;

// Starts io (us_io_init: the package's first file IO is pack's, C-THR-3), then opens and validates the package
// at boot: for every class of formats.toml pack.classes, the file
// `<root><class><part>.usp` (pack.file_name; `root` a directory ending in '/') of part 0 and every following
// part, until a part does not open; reads each index into `arena` (pack's, spec/modules.toml
// runtime.pack.ram_bytes) and checks it. A pack's header must carry the magic and version of
// formats.toml, its own class and part, the asset_first its earlier parts give, a header CRC (with the field
// zeroed) and an index CRC that hold, zero padding, an index before the sector-aligned data, and entries that
// stay inside a FAT32 file. Errors: US_E_IO_OPEN when a part 0 is missing, US_E_IO_MS_REMOVED (io's),
// US_E_IO_READ, US_E_PACK_MAGIC for a header or index that does not hold, US_E_PACK_MISMATCH when two packs
// carry different package ids, us_mem_arena_take's (US_E_MEM_BUDGET when the indices exceed the arena).
// Paths fit io.h US_IO_PATH_BYTES (asserted). Boot, main, once.
US_THREADS(main)
US_MUST_CHECK us_err_t us_pack_init(us_mem_arena_t *arena, const char *root);

// The assets of class `cls` in the package (0 for a class it has none of, or no class). Main, loader.
US_THREADS(main, loader)
uint32_t us_pack_count(uint32_t cls);

// Locates asset `id` into `*out`. Errors: US_E_PACK_ASSET when its class is not one of the package's or its
// index is past the class's assets (INV-DATA-2's runtime half: the range); `*out` is then zero. Main,
// loader.
US_THREADS(main, loader)
US_MUST_CHECK us_err_t us_pack_locate(uint32_t id, us_pack_asset_t *out);

// Reads `bytes` (1 .. io.h US_IO_CHUNK_BYTES) at `offset` of asset `a` (inside it, asserted) into `dst` at
// `dst_offset`, as us_io_read does: whole granules, so `bytes` rounded up to US_DMA_ALIGN must fit `dst`
// after `dst_offset` (the bytes past `bytes` in the last granule are the file's next ones), the range
// coherent afterwards (INV-GPU-4). Errors: io's (US_E_IO_MS_REMOVED, US_E_IO_READ). Main at boot, loader.
US_THREADS(main, loader)
US_MUST_CHECK us_err_t us_pack_read(const us_pack_asset_t *a, uint32_t offset, const us_dma_buf_t *dst,
                                    uint32_t dst_offset, uint32_t bytes);

// Reads the script directory's header (the script class's asset 0, ruling LR-4) into `*out`: what boot needs
// before the script arena and the cache pool (its arena_floor, pool_floor_blocks; architecture.md section
// 8). Its fields are the VM's to check. Errors: US_E_PACK_ASSET when the script class has no asset 0 or it
// is shorter than the header, io's. Boot, main, after us_pack_init.
US_THREADS(main)
US_MUST_CHECK us_err_t us_pack_script_header(us_script_header_t *out);

// After io reopened the files (a resume, or the player's retry with a card back; system.md sections 3 and
// 4): reads every pack's header again and checks that it holds and is the one boot validated (the same
// package id and header). Errors: US_E_PACK_MISMATCH when a pack carries another package id (another card
// or build: fatal), US_E_PACK_MAGIC when a header no longer holds or differs, io's (US_E_IO_MS_REMOVED,
// US_E_IO_READ). Loader.
US_THREADS(loader)
US_MUST_CHECK us_err_t us_pack_recheck(void);

#endif // US_PACK_H
