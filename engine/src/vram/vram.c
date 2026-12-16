// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The allocations of the static VRAM map from gen/us_vram.h, with the lifetime render.md section 4 gives each
// (INV-GPU-8), and the Check 3 branches of spec/modules.toml runtime.vram.params.

#include "vram/vram.h"

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"

// Only SNAP lives across frames, from the commit frame to the end of the transition; every other allocation is
// written and read within one frame (render.md section 4, spec/vram.toml `lives`).
static const us_vram_alloc_t k_allocs[US_VRAM_IDS] = {
    [US_VRAM_SNAP] = {.offset = US_VRAM_SNAP_OFFSET, .bytes = US_VRAM_SNAP_BYTES, .across_frames = true},
    [US_VRAM_BLUR_BAND_A] = {.offset = US_VRAM_BLUR_BAND_A_OFFSET, .bytes = US_VRAM_BLUR_BAND_A_BYTES},
    [US_VRAM_BLUR_BAND_B] = {.offset = US_VRAM_BLUR_BAND_B_OFFSET, .bytes = US_VRAM_BLUR_BAND_B_BYTES},
    [US_VRAM_MAGNIFY] = {.offset = US_VRAM_MAGNIFY_OFFSET, .bytes = US_VRAM_MAGNIFY_BYTES},
    [US_VRAM_FILTER_BAND] = {.offset = US_VRAM_FILTER_BAND_OFFSET, .bytes = US_VRAM_FILTER_BAND_BYTES},
};

us_vram_alloc_t us_vram_alloc(us_vram_id_t id) {
    US_ASSERT((uint32_t)id < (uint32_t)US_VRAM_IDS);
    return k_allocs[id];
}

us_vram_filter_t us_vram_filter_branch(void) {
    return US_BUDGET_VRAM_FILTER_BANDED != 0u ? US_VRAM_FILTER_BANDED : US_VRAM_FILTER_IN_PLACE;
}

bool us_vram_snap_survives_suspend(void) {
    return US_BUDGET_VRAM_SNAP_SURVIVES_SUSPEND != 0u;
}
