// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The pictures' residency in RAM (ADR-0022, ADR-0057, ADR-0087; resources.md section 4): every picture asset
// the scene draws lives in the block pool, one tile per 64 KiB block (formats.toml meta.block), its head (the
// header, a T8's palette, the opaque-tile mask: the asset's bytes before its first tile) in a slot of the
// cache's own table. A picture is pinned while the scene state needs it (this frame or the one before), while
// a PRELOAD pins it until its next need, and while it is being read; the others are evicted least recently
// needed first, and only once the GE has completed the last display list that sampled them (INV-GPU-9). A
// need for a picture not resident yet requests it at once and is a residency stall, counted (diag
// US_DIAG_STALLS); nothing is ever drawn from a missing picture (script.md section 8). Main thread only.

#ifndef US_CACHE_H
#define US_CACHE_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "gen/us_formats.h"
#include "mem/mem.h"
#include "mem/us_dma.h"

// A resident picture as render draws it: valid from the us_cache_need that returned it until the next
// us_cache_frame_begin (a picture needed in a frame is not evicted before then).
typedef struct us_cache_pic_t {
    uint32_t asset;          // its asset id
    us_asset_picture_t head; // its header (formats.toml asset.picture), checked against its index entry
    us_dma_buf_t head_buf;   // its head as read (one sector, coherent): the palette of a T8 at
                             // head.palette_offset, the opaque-tile mask at head.opaque_mask_offset
    uint32_t tiles;          // head.tiles_x * head.tiles_y * head.frames, frame-major then row-major
} us_cache_pic_t;

// A picture's place in its variant chain (formats.toml pack.index_entry meta; render.md section 10): its stored scale
// and how many smaller variants follow it at the next ids, each half the scale of the one before.
typedef struct us_cache_chain_t {
    uint32_t scale;   // its header's stored_scale (16.16 of canvas scale)
    uint32_t smaller; // the levels after it: asset + 1 .. asset + smaller
} us_cache_chain_t;

// What the cache knows of a picture now (us_cache_held).
typedef enum us_cache_held_t {
    US_CACHE_ABSENT = 0,   // neither resident nor being read
    US_CACHE_PENDING = 1,  // its read is posted or waiting to be
    US_CACHE_RESIDENT = 2, // read and checked
} us_cache_held_t;

// What the cache holds now (the boot log, the tests).
typedef struct us_cache_stats_t {
    uint32_t blocks;      // the pool's blocks
    uint32_t blocks_free; // blocks holding no picture
    uint32_t pictures;    // pictures resident
    uint32_t loading;     // pictures being read or waiting to be
    uint32_t blocks_held; // blocks of the pictures pinned (the scene state's, a PRELOAD's) or being read: what the
                          // pool must hold now, the working set and the reads in flight pass 9 bounds (INV-MEM-3)
} us_cache_stats_t;

// Starts the cache at boot: takes its table (spec/modules.toml runtime.cache: runtime.cache.params.pictures_max
// entries with a head slot of formats.toml meta.sector bytes each, the block links, its completion ring) from
// `arena`, and cuts the `pool_bytes` at `pool` (app's: the planned pool from the largest partition block left after
// every arena, us_sys_mem_max_free; US_DMA_ALIGN-aligned) into blocks. Errors: US_E_MEM_BUDGET when the pool holds
// fewer blocks than `floor_blocks` (the script header's pool_floor_blocks, the figure the converter's working-set check
// used; INV-MEM-4), us_mem_arena_take's. Boot, main, once, after us_loader_init.
US_THREADS(main)
US_MUST_CHECK us_err_t us_cache_init(us_mem_arena_t *arena, void *pool, uint32_t pool_bytes, uint32_t floor_blocks);

// Starts a frame's residency (frame phase 2, "install completed loads"): `list` is the number of the display
// list this frame's draws go into (gpu's numbering, from 1) and `done_list` the newest list the GE has
// completed, so a picture last sampled by a list not done yet is never handed to the loader (INV-GPU-9).
// Installs the pictures the loader delivered, retries the loads the loader's ring had no room for, and ends
// the pins of pictures the frame before last needed. Errors: US_E_PACK_ASSET when a delivered head does not
// match its asset (fatal: the package is damaged; INV-DATA-2). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_cache_frame_begin(uint32_t list, uint32_t done_list);

// A PRELOAD of picture `asset` (op PRELOAD; resources.md section 6): reads it unless resident or under way,
// class US_LOADER_PRELOAD by `deadline_us` (the op's deadline on the session clock); with `pin` it stays
// pinned until its next us_cache_need (pin_until_used). A resident picture reads nothing. Errors:
// US_E_PACK_ASSET when `asset` is not a picture of the package (classes ui, bg, cg, obj, fx); US_E_MEM_POOL
// when a pinned picture finds no block or entry the pins leave (INV-MEM-3 says it cannot happen); an unpinned
// preload with no room reads nothing. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_cache_preload(uint32_t asset, uint64_t deadline_us, bool pin);

// The release of a PRELOAD (ruling W4-R16): ends the pin us_cache_preload gave `asset`, and when nothing
// else pins it cancels what of its read is still to come (a picture cut short is dropped; one read whole
// stays, unpinned). An asset the cache does not hold is ignored. Main.
US_THREADS(main)
void us_cache_release(uint32_t asset);

// The scene state of this frame needs picture `asset` (frame phase 6, for every picture the end-of-step state
// draws: the staged batch, SNAP's sources and every variant included; resources.md section 4): it is pinned
// for this frame and the next and its PRELOAD pin ends. `*out` is the resident picture, or NULL when it is
// not resident: then it is requested at once as needed now (US_LOADER_NOW, a stalled preload promoted), and
// the frame is a residency stall (the first of a run counted in US_DIAG_STALLS while us_cache_count_stalls has the
// count on). Errors: US_E_PACK_ASSET when
// `asset` is not a picture of the package; US_E_MEM_POOL when the pins leave it no block (fatal, INV-MEM-3).
// Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_cache_need(uint32_t asset, const us_cache_pic_t **out);

// The variant chain of picture `asset` from its index entry, read without reading the picture (the runtime reaches
// the level a draw takes directly, ruling LR-83). Errors: US_E_PACK_ASSET when `asset` is not a picture of the
// package. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_cache_chain(uint32_t asset, us_cache_chain_t *out);

// Whether picture `asset` is resident (`*out` the picture, valid until the cache next loads or evicts; NULL
// otherwise), being read, or neither. Nothing changes: no pin, no read, no stall (play takes a picture's facts from
// whichever level of its chain is at hand, ruling LR-83). Main.
US_THREADS(main)
us_cache_held_t us_cache_held(uint32_t asset, const us_cache_pic_t **out);

// Tile `k` (below pic->tiles, asserted) of a picture us_cache_need returned this frame: its block, one
// meta.block bytes of texels (formats.toml tile_8888 or tile_t8). Constant time when called for k, k + 1, ...
// in order (the cache remembers where the last call stopped), linear in k otherwise. Main.
US_THREADS(main)
us_dma_buf_t us_cache_tile(const us_cache_pic_t *pic, uint32_t k);

// Whether the residency stalls of the frames from now on count in US_DIAG_STALLS (on from boot): play turns the
// count off for a session's load phase, from its start or a load's resume to its first present (resources.md
// section 6, ruling W4-R16 S4: the start's reads, before anything of the session is shown). Main.
US_THREADS(main)
void us_cache_count_stalls(bool on);

// Whether a need of the frame before the one us_cache_frame_begin started found its picture missing (the frame was
// not drawn whole). Main.
US_THREADS(main)
bool us_cache_missed_last(void);

// What the cache holds now. Main.
US_THREADS(main)
us_cache_stats_t us_cache_stats(void);

#endif // US_CACHE_H
