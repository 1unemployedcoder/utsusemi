// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The static VRAM map (ADR-0042, spec/vram.toml, render.md section 4) and its Check 3 branches: every effect
// has an allocation of its own, so any combination of effects fits at once (INV-MEM-2), and only the
// transition snapshot holds content a later frame reads (INV-GPU-8). Nothing is allocated at run time: the
// map is constants of gen/us_vram.h. The frame buffers FB0 and FB1 are gpu's (gpu.h us_gpu_back_buffer).

#ifndef US_VRAM_MAP_H
#define US_VRAM_MAP_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"

// The allocations of spec/vram.toml besides the frame buffers.
typedef enum us_vram_id_t {
    US_VRAM_SNAP = 0,        // R1: the transition snapshot (pass 5 writes it, pass 6 reads it)
    US_VRAM_BLUR_BAND_A = 1, // R2: the blur's first band buffer (render.md section 7)
    US_VRAM_BLUR_BAND_B = 2, // R2: the blur's second band buffer
    US_VRAM_MAGNIFY = 3,     // R3: the magnified sub-rectangle (ADR-0081)
    US_VRAM_FILTER_BAND = 4, // R3: the colour filter's band in branch 4B (ADR-0029)
    US_VRAM_IDS = 5,         // the number of allocations above
} us_vram_id_t;

// Where an allocation lies and how long its content lives.
typedef struct us_vram_alloc_t {
    uint32_t offset;    // bytes from the start of VRAM (a multiple of 16: the GE's alignment)
    uint32_t bytes;     // its size
    bool across_frames; // a later frame reads what a frame wrote there (only SNAP, during a transition)
} us_vram_alloc_t;

// The allocation `id` (below US_VRAM_IDS, asserted). Main.
US_THREADS(main)
us_vram_alloc_t us_vram_alloc(us_vram_id_t id);

// The colour filter's Check 3 branch (check3.md item 4, ADR-0029).
typedef enum us_vram_filter_t {
    US_VRAM_FILTER_IN_PLACE = 0, // 4A: in place in tiles of the back buffer; the filter band stays unused
    US_VRAM_FILTER_BANDED = 1,   // 4B: band by band through US_VRAM_FILTER_BAND
} us_vram_filter_t;

// The branch the filters take (spec/modules.toml runtime.vram.params.filter_banded). Main.
US_THREADS(main)
us_vram_filter_t us_vram_filter_branch(void);

// Whether SNAP's content survives a suspend (check3.md item 6, its VRAM half;
// spec/modules.toml runtime.vram.params.snap_survives_suspend): true is branch 6A, a transition running at the
// suspend continues after the resume; false is 6B, it jumps to its end (system.md section 3). Main.
US_THREADS(main)
bool us_vram_snap_survives_suspend(void);

#endif // US_VRAM_MAP_H
