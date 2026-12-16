// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the scene's view of the running unit's tables (render.md sections 8.1 and 9; scene.h us_scene_unit,
// us_scene_pair): the pair and variant tables found past every other section of a unit block by its section order
// (formats.toml [unit.block], each section aligned), a pair looked up by (old picture, new picture) in the sorted
// table, a block too short for its sections refused and the tables forgotten, us_scene_init forgetting them.
// Synthetic numbers only.

#include <stdint.h>

#include "gen/us_formats.h"
#include "scene/scene.h"
#include "us_test.h"

enum { ALIGN = 64, PAIRS = 5 };

static US_ALIGNED(64) uint8_t s_block[4096];
static us_scene_t s_scene;

static void put32(uint8_t *p, uint32_t v) {
    for (uint32_t i = 0; i < 4u; i++) {
        p[i] = (uint8_t)(v >> (8u * i));
    }
}

static uint32_t align_up(uint32_t v) {
    return (v + ALIGN - 1u) / ALIGN * ALIGN;
}

// A block with `n` of each of the sections before the pairs, PAIRS pairs (from 10 + i to 20 + 2 i, method i % 3, box
// x0 = i) and one variant; its length.
static uint32_t block(uint32_t n) {
    us_test_fill(s_block, 0xAB, sizeof s_block);
    const uint32_t counts[9] = {n, n, n, n, n, PAIRS, 1u, n, n}; // [unit.block] fields in order
    for (uint32_t i = 0; i < 9u; i++) {
        put32(s_block + (size_t)4 * i, counts[i]);
    }
    uint32_t at = align_up(sizeof(us_unit_block_t));
    const uint32_t sizes[8] = {4u,
                               sizeof(us_unit_site_t),
                               sizeof(us_unit_seen_t),
                               sizeof(us_text_page_t),
                               sizeof(us_text_glyph_t),
                               sizeof(us_text_run_t),
                               sizeof(us_unit_asset_key_t),
                               0u};
    for (uint32_t i = 0; i < 7u; i++) {
        at = align_up(at + n * sizes[i]);
    }
    for (uint32_t i = 0; i < PAIRS; i++) {
        uint8_t *e = s_block + at + i * sizeof(us_unit_pair_t);
        put32(e, 10u + i);
        put32(e + 4, 20u + 2u * i);
        e[8] = (uint8_t)(i % 3u);
        e[10] = (uint8_t)i;
        e[11] = 0;
    }
    at = align_up(at + PAIRS * sizeof(us_unit_pair_t));
    put32(s_block + at, 77u);
    return at + (uint32_t)sizeof(us_unit_variant_t);
}

static void test_tables(void) {
    US_TEST_CHECK(us_scene_init(&s_scene, NULL, 0) == US_OK);
    const uint32_t bytes = block(3u);
    US_TEST_CHECK(us_scene_unit(&s_scene, s_block, bytes) == US_OK);
    US_TEST_CHECK(s_scene.pair_count == PAIRS && s_scene.variant_count == 1u);
    US_TEST_CHECK(s_scene.variants != NULL && s_scene.variants[0] == 77u);
    us_unit_pair_t p;
    for (uint32_t i = 0; i < PAIRS; i++) {
        US_TEST_CHECK(us_scene_pair(&s_scene, 10u + i, 20u + 2u * i, &p) && p.method == i % 3u &&
                      p.box_x0 == (int16_t)i);
    }
    US_TEST_CHECK(!us_scene_pair(&s_scene, 10u, 21u, &p) && !us_scene_pair(&s_scene, 9u, 20u, &p));
    US_TEST_CHECK(!us_scene_pair(&s_scene, 15u, 30u, &p));
    // a block one byte too short for its variants: refused, the tables forgotten
    US_TEST_CHECK(us_scene_unit(&s_scene, s_block, bytes - 1u) == US_E_VM_BAD_HEADER);
    US_TEST_CHECK(s_scene.pair_count == 0u && !us_scene_pair(&s_scene, 10u, 20u, &p));
    US_TEST_CHECK(us_scene_unit(&s_scene, s_block, 8u) == US_E_VM_BAD_HEADER);
    US_TEST_CHECK(us_scene_unit(&s_scene, s_block, block(0u)) == US_OK && us_scene_pair(&s_scene, 12u, 24u, &p));
    US_TEST_CHECK(us_scene_init(&s_scene, NULL, 0) == US_OK && !us_scene_pair(&s_scene, 12u, 24u, &p));
    US_TEST_CHECK(us_scene_unit(&s_scene, s_block, bytes) == US_OK && us_scene_unit(&s_scene, NULL, 0) == US_OK);
    US_TEST_CHECK(s_scene.pairs == NULL && s_scene.variants == NULL);
}

int main(void) {
    test_tables();
    return us_test_result("test_scene_unit");
}
