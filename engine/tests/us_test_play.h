// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The play module's host harness (C-TEST-1; synthetic packages only, G-DATA-1), shared by test_play.c's checks and its
// `hostrun` command: boots io, pack, the loader, diag, the cache and the session on a package directory (the script
// directory and the font read at boot, as the application will), with snd's null audio and the mixer
// (us_test_sound.h), and runs frames as the application's loop does: the player's input, the loader's reads, the
// cache's frame, the VM step, a grain of the mixer, the clock's advance (held on a stall).

#ifndef US_TEST_PLAY_H
#define US_TEST_PLAY_H

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "cache/cache.h"
#include "diag/diag.h"
#include "dlg/dlg.h"
#include "io/host/io_host.h"
#include "io/io.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "play/play.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_pack.h"
#include "us_test_sound.h"

// The regions are the PSP's budgets (spec/modules.toml), so the converter's real package boots here as on the PSP
// (T-HOSTRUN on the real data, tools/slice.py): the pack's index, the loader's, the cache's tables and the pool (the
// header's pool_floor_blocks); the VM takes its script arena of the header's arena_floor from its region, as app
// carves it (runtime.vm.ram_bytes; the region holds four times the estimate).
enum {
    PT_POOL_BLOCKS = US_BUDGET_POOL_BLOCKS,
    PT_DIR_BYTES = 64u << 10u,
};

static US_ALIGNED(64) uint8_t s_pt_region[US_BUDGET_PACK_BYTES + US_BUDGET_LOADER_BYTES];
static US_ALIGNED(64) uint8_t s_pt_cache_region[400u << 10u];
static US_ALIGNED(64) uint8_t s_pt_diag_region[32u << 10u];
static US_ALIGNED(64) uint8_t s_pt_pool[PT_POOL_BLOCKS * 65536u];
static US_ALIGNED(64) uint8_t s_pt_play_region[2u * (US_BUDGET_PLAY_SESSION_BYTES + US_BUDGET_PLAY_SOUND_BYTES)];
static US_ALIGNED(64) uint8_t s_pt_vm_region[4u * US_BUDGET_VM_BYTES];
static US_ALIGNED(64) uint8_t s_pt_text_region[US_BUDGET_TEXT_BYTES];
static US_ALIGNED(64) uint8_t s_pt_dir[PT_DIR_BYTES];
static us_script_header_t s_pt_header;
static const uint16_t *s_pt_curves[US_LIMIT_CURVES];
static us_play_t s_pt_play;
static uint32_t s_pt_frame;
static uint32_t s_pt_pump_every; // the loader reads only every this many frames (1: every frame; a stall test more)
static const char *s_pt_why;     // the boot's step that failed
static uint8_t s_pt_dir_image[1024];
static uint8_t s_pt_block_image[4096];
static char s_pt_pkg_dir[256];
// The site table pt_package gives its unit (formats.toml [unit.site]: each a word and its source offset, sorted by
// word): none by default (a capture then has no site and fails).
static uint32_t s_pt_sites[4][2];
static uint32_t s_pt_site_count;
// The asset key table pt_package gives its unit (formats.toml [unit.asset_key], sorted by key): none by default.
static uint64_t s_pt_keys[8];
static uint32_t s_pt_key_ids[8];
static uint32_t s_pt_key_count;
// The cross-fade pairs pt_package gives its unit (formats.toml [unit.pair], sorted by (from, to), method 0): none by
// default.
static uint32_t s_pt_pairs[4][2];
static uint32_t s_pt_pair_count;
// The unit's block given whole (its code and its text sections: a scenario with a page) in place of the one pt_package
// assembles from the code, the sites, the keys and the pairs above; NULL: assembled.
static const uint8_t *s_pt_block_raw;
static uint32_t s_pt_block_raw_bytes;

// Lets the loader read what it has (instant reads on the host).
static inline void pt_pump(void) {
    for (uint32_t n = 0; us_loader_step() && n < 100000u; n++) {
    }
}

// Reads asset `id` whole into `dst` (boot's reads, chunk by chunk); its size, 0 on a failure.
static inline uint32_t pt_read(uint32_t id, const us_dma_buf_t *dst) {
    us_pack_asset_t a;
    if (us_pack_locate(id, &a) != US_OK || a.size > dst->bytes) {
        return 0;
    }
    for (uint32_t at = 0; at < a.size; at += US_IO_CHUNK_BYTES) {
        const uint32_t n = a.size - at < US_IO_CHUNK_BYTES ? a.size - at : US_IO_CHUNK_BYTES;
        if (us_pack_read(&a, at, dst, at, n) != US_OK) {
            return 0;
        }
    }
    return a.size;
}

// Boots everything on the package in `dir` with `hooks`; false on a failure.
static inline bool pt_boot(const char *dir, const us_play_hooks_t *hooks) {
    us_sys_host_reset();
    us_io_host_reset();
    us_dlg_init(); // the system's settings its saves hand the utility, as the boot reads them
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_pt_region, sizeof s_pt_region);
    char root[300];
    us_test_join(root, sizeof root, dir, "/");
    s_pt_why = "pack";
    if (us_pack_init(&a, root) != US_OK || us_loader_init(&a) != US_OK) {
        return false;
    }
    us_mem_arena_t d;
    us_mem_arena_init(&d, s_pt_diag_region, sizeof s_pt_diag_region);
    us_mem_arena_t c;
    us_mem_arena_init(&c, s_pt_cache_region, sizeof s_pt_cache_region);
    s_pt_why = "cache";
    if (us_diag_init(&d, "/dev/null") != US_OK || us_cache_init(&c, s_pt_pool, sizeof s_pt_pool, 0) != US_OK) {
        return false;
    }
    s_pt_why = "audio";
    if (!us_test_sound_boot()) {
        return false;
    }
    s_pt_why = "directory";
    const us_dma_buf_t dbuf = {s_pt_dir, sizeof s_pt_dir};
    const uint32_t dir_bytes = pt_read(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 0u), &dbuf);
    us_play_directory_t pd;
    if (dir_bytes == 0u || us_play_directory_read(s_pt_dir, dir_bytes, &s_pt_header, s_pt_curves, &pd) != US_OK) {
        return false;
    }
    us_mem_arena_t pa;
    us_mem_arena_t va;
    us_mem_arena_t ta;
    us_mem_arena_init(&pa, s_pt_play_region, sizeof s_pt_play_region);
    us_mem_arena_init(&va, s_pt_vm_region, sizeof s_pt_vm_region);
    us_mem_arena_init(&ta, s_pt_text_region, sizeof s_pt_text_region);
    const us_vm_grid_t grid = {US_VM_VBLANK_US, 1u};
    s_pt_why = "play";
    if (us_play_init(&s_pt_play, &pa, &va, &ta, &pd, grid, hooks) != US_OK) {
        return false;
    }
    s_pt_why = "font";
    const uint32_t fonts = us_pack_count(US_ASSET_CLASS_FONT);
    for (uint32_t i = 0; i < fonts; i++) {
        us_pack_asset_t fa;
        us_dma_buf_t dst;
        if (us_pack_locate(US_PACK_ID(US_ASSET_CLASS_FONT, i), &fa) != US_OK ||
            us_text_font_dst(&s_pt_play.text, i, fa.size, &dst) != US_OK ||
            pt_read(US_PACK_ID(US_ASSET_CLASS_FONT, i), &dst) == 0u) {
            return false;
        }
    }
    s_pt_frame = 0;
    s_pt_pump_every = 1;
    return fonts == 0u || us_text_font_ready(&s_pt_play.text) == US_OK;
}

// One frame of the application's loop with `in` (confirm given while the session waits for the player when
// `confirm_when_asked`): the error of the step.
static inline us_err_t pt_frame(us_play_input_t in, bool confirm_when_asked) {
    in.confirm = in.confirm || (confirm_when_asked && us_play_awaits_input(&s_pt_play));
    us_play_input(&s_pt_play, &in);
    if (s_pt_frame % s_pt_pump_every == 0u) {
        pt_pump();
    }
    us_err_t err = us_cache_frame_begin(s_pt_frame + 2u, s_pt_frame + 1u);
    if (err == US_OK) {
        err = us_play_step(&s_pt_play);
    }
    us_test_sound_grain();
    us_play_advance(&s_pt_play, us_play_stalled(&s_pt_play) ? 0u : 1u);
    s_pt_frame++;
    return err;
}

// Runs the session to its end (at most `frames` frames): the step's first error.
static inline us_err_t pt_run(us_play_input_t in, bool confirm_when_asked, uint32_t frames) {
    for (uint32_t f = 0; f < frames && !us_play_ended(&s_pt_play); f++) {
        us_err_t err = pt_frame(in, confirm_when_asked);
        if (err != US_OK) {
            return err;
        }
    }
    return us_play_ended(&s_pt_play) ? US_OK : US_E_WATCHDOG;
}

// Writes a package of one unit of `words` words of code and boots it with `hooks`: the script directory
// (formats.toml [script.header], one file, one unit, no curve, the auto table, one speed), the unit's block (or
// s_pt_block_raw's), and the assets of `extra`'s other classes (NULL: none); true when booted.
static inline bool pt_package(const uint32_t *code, uint32_t words, const us_test_package_t *extra,
                              const us_play_hooks_t *hooks) {
    us_test_fill(s_pt_block_image, 0, sizeof s_pt_block_image);
    us_test_put32(s_pt_block_image, words); // [unit.block] code_words; the code from the section alignment on
    for (uint32_t i = 0; i < words; i++) {
        us_test_put32(s_pt_block_image + 64u + (size_t)4u * i, code[i]);
    }
    const uint32_t code_end = (64u + 4u * words + 63u) / 64u * 64u; // the sections after the code: aligned
    us_test_put32(s_pt_block_image + 4, s_pt_site_count);           // [unit.block] site_count, after the code
    for (uint32_t k = 0; k < s_pt_site_count; k++) {
        us_test_put32(s_pt_block_image + code_end + (size_t)8u * k, s_pt_sites[k][0]);
        us_test_put32(s_pt_block_image + code_end + (size_t)8u * k + 4u, s_pt_sites[k][1]);
    }
    const uint32_t keys = (code_end + 8u * s_pt_site_count + 63u) / 64u * 64u; // empty seen, pages, glyphs, runs
    us_test_put32(s_pt_block_image + 16, s_pt_key_count);                      // [unit.block] asset_keys
    for (uint32_t k = 0; k < s_pt_key_count; k++) {
        uint8_t *rec = s_pt_block_image + keys + (size_t)16u * k;
        us_test_put32(rec, (uint32_t)s_pt_keys[k]);
        us_test_put32(rec + 4, (uint32_t)(s_pt_keys[k] >> 32u));
        us_test_put32(rec + 8, s_pt_key_ids[k]);
    }
    const uint32_t pairs = (keys + 16u * s_pt_key_count + 63u) / 64u * 64u; // after the keys
    us_test_put32(s_pt_block_image + 20, s_pt_pair_count);                  // [unit.block] pairs
    for (uint32_t k = 0; k < s_pt_pair_count; k++) {
        us_test_put32(s_pt_block_image + pairs + (size_t)20u * k, s_pt_pairs[k][0]);
        us_test_put32(s_pt_block_image + pairs + (size_t)20u * k + 4u, s_pt_pairs[k][1]);
    }
    const uint32_t block = (pairs + 20u * s_pt_pair_count + 63u) / 64u * 64u; // every section padded, as converted
    us_test_fill(s_pt_dir_image, 0, sizeof s_pt_dir_image);
    const uint32_t files = 64u, units = 128u, autos = 192u, speeds = 256u;
    us_test_put32(s_pt_dir_image + 0, 1);          // units
    us_test_put32(s_pt_dir_image + 4, 1);          // files
    us_test_put32(s_pt_dir_image + 20, 4096);      // arena_floor
    us_test_put32(s_pt_dir_image + 28, autos);     // auto_table_offset
    us_test_put32(s_pt_dir_image + 32, speeds);    // speed_table_offset
    us_test_put32(s_pt_dir_image + 36, 2);         // skip_frames_per_page
    us_test_put32(s_pt_dir_image + 40, 1);         // speeds
    us_test_put32(s_pt_dir_image + files + 16, 0); // the file's unit
    const bool raw = s_pt_block_raw != NULL;
    us_test_put32(s_pt_dir_image + units + 4, US_PACK_ID(US_ASSET_CLASS_SCRIPT, 1u));
    us_test_put32(s_pt_dir_image + units + 8, raw ? s_pt_block_raw_bytes : block);
    for (uint32_t w = 0; w < 8u; w++) {
        us_test_put32(s_pt_dir_image + autos + (size_t)4u * w, 9000u);
    }
    const us_test_asset_t script[2] = {
        {s_pt_dir_image, speeds + 12u, 0},
        {raw ? s_pt_block_raw : s_pt_block_image, raw ? s_pt_block_raw_bytes : block, 1}};
    us_test_package_t pkg = {0};
    if (extra != NULL) {
        pkg = *extra;
    }
    us_test_fill(pkg.id, 0x5A, sizeof pkg.id);
    pkg.assets[US_ASSET_CLASS_SCRIPT] = script;
    pkg.count[US_ASSET_CLASS_SCRIPT] = 2;
    return us_test_tmpdir(s_pt_pkg_dir, sizeof s_pt_pkg_dir, "play") && us_test_package_write(s_pt_pkg_dir, &pkg) &&
           pt_boot(s_pt_pkg_dir, hooks);
}

#endif // US_TEST_PLAY_H
