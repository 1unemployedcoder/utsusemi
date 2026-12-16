// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The running unit's tables as the scene holds them for `render` (render.md sections 8.1 and 9): the unit block's
// cross-fade pair table and diffusion variant table, found by the block's section order (formats.toml [unit.block]),
// and the pair lookup by (old picture, new picture).

#include "scene/scene_int.h"

static uint64_t align_up(uint64_t v) {
    const uint64_t a = US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES;
    return (v + (a - 1u)) & ~(a - 1u);
}

us_err_t us_scene_unit(us_scene_t *s, const uint8_t *block, uint32_t bytes) {
    s->pairs = NULL;
    s->variants = NULL;
    s->pair_count = 0;
    s->variant_count = 0;
    if (block == NULL) {
        return US_OK;
    }
    if (bytes < sizeof(us_unit_block_t)) {
        return US_E_VM_BAD_HEADER;
    }
    us_unit_block_t h;
    us_unit_block_read(block, &h);
    // formats.toml [unit.block] order: header, code, sites, seen, pages, glyphs, runs, asset keys, pairs, variants,
    // each section aligned
    uint64_t at = align_up(sizeof(us_unit_block_t));
    at = align_up(at + (uint64_t)h.code_words * 4u);
    at = align_up(at + (uint64_t)h.site_count * sizeof(us_unit_site_t));
    at = align_up(at + (uint64_t)h.seen * sizeof(us_unit_seen_t));
    at = align_up(at + (uint64_t)h.pages * sizeof(us_text_page_t));
    at = align_up(at + (uint64_t)h.glyphs * sizeof(us_text_glyph_t));
    at = align_up(at + (uint64_t)h.runs * sizeof(us_text_run_t));
    at = align_up(at + (uint64_t)h.asset_keys * sizeof(us_unit_asset_key_t));
    const uint64_t pairs = at;
    const uint64_t pairs_end = at + (uint64_t)h.pairs * sizeof(us_unit_pair_t);
    const uint64_t variants = align_up(pairs_end);
    // the block ends with its last section's records (an empty last section needs no room)
    const uint64_t end = h.variants > 0u ? variants + (uint64_t)h.variants * sizeof(us_unit_variant_t) : pairs_end;
    if (end > bytes) {
        return US_E_VM_BAD_HEADER;
    }
    s->pairs = h.pairs > 0u ? block + pairs : NULL;
    s->pair_count = h.pairs;
    s->variants = h.variants > 0u ? block + variants : NULL;
    s->variant_count = h.variants;
    return US_OK;
}

bool us_scene_pair(const us_scene_t *s, uint32_t from, uint32_t to, us_unit_pair_t *out) {
    // sorted by (from, to) (formats.toml [unit.pair])
    uint32_t lo = 0;
    uint32_t hi = s->pair_count;
    const uint64_t key = (uint64_t)from << 32u | to;
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2u;
        us_unit_pair_t p;
        us_unit_pair_read(s->pairs + (size_t)mid * sizeof(us_unit_pair_t), &p);
        const uint64_t k = (uint64_t)p.from << 32u | p.to;
        if (k == key) {
            *out = p;
            return true;
        }
        if (k < key) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return false;
}

bool us_scene_variant(const us_scene_t *s, uint32_t asset, uint32_t step, uint32_t *variant) {
    // sorted by (asset, step) (formats.toml [unit.variant])
    uint32_t lo = 0;
    uint32_t hi = s->variant_count;
    const uint64_t key = (uint64_t)asset << 32u | step;
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2u;
        us_unit_variant_t v;
        us_unit_variant_read(s->variants + (size_t)mid * sizeof(us_unit_variant_t), &v);
        const uint64_t k = (uint64_t)v.asset << 32u | v.step;
        if (k == key) {
            *variant = v.variant;
            return true;
        }
        if (k < key) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return false;
}
