// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module pack (C-TEST-1) on synthetic packages written from spec/formats.toml's layouts
// (us_test_pack.h) into a temporary directory: boot's validation of every header and index and what each
// fault returns, asset lookup and its range (INV-DATA-2's runtime half), classes split into parts, chunk
// reads, the script directory's header, and the check after a reopen (a card with another package).

#include <stdio.h>
#include <string.h>

#include "base/us_compiler.h"
#include "gen/us_formats.h"
#include "io/host/io_host.h"
#include "io/io.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_pack.h"

static char s_dir[256];
static US_ALIGNED(64) uint8_t s_region[1u << 16u];
static US_ALIGNED(64) uint8_t s_dst_mem[2u * US_TEST_BLOCK];
static uint8_t s_asset[8][3u * US_TEST_SECTOR];
static us_test_asset_t s_list[US_TEST_CLASSES][8];
static us_test_package_t s_pkg;

// Asset `i` of class `cls`: `size` bytes that say which they are.
static us_test_asset_t make_asset(uint32_t slot, uint32_t cls, uint32_t i, uint32_t size, uint32_t meta) {
    for (uint32_t b = 0; b < size; b++) {
        s_asset[slot][b] = (uint8_t)(cls * 17u + i * 5u + b);
    }
    return (us_test_asset_t){.bytes = s_asset[slot], .size = size, .meta = meta};
}

// The package most tests start from: bg holds three assets, cg one, the script class its directory.
static void base_package(void) {
    s_pkg = (us_test_package_t){0};
    for (uint32_t i = 0; i < 16u; i++) {
        s_pkg.id[i] = (uint8_t)(0xA0u + i);
    }
    s_list[US_ASSET_CLASS_BG][0] = make_asset(0, US_ASSET_CLASS_BG, 0, 100, 0);
    s_list[US_ASSET_CLASS_BG][1] = make_asset(1, US_ASSET_CLASS_BG, 1, 2 * US_TEST_SECTOR + 5, 1);
    s_list[US_ASSET_CLASS_BG][2] = make_asset(2, US_ASSET_CLASS_BG, 2, 1, 3);
    s_list[US_ASSET_CLASS_CG][0] = make_asset(3, US_ASSET_CLASS_CG, 0, 64, 0x77);
    // the directory's header: units 2, files 3, ..., arena_floor 4096, pool_floor_blocks 200
    us_test_fill(s_asset[4], 0, 200);
    us_test_put32(s_asset[4] + 0, 2);
    us_test_put32(s_asset[4] + 4, 3);
    us_test_put32(s_asset[4] + 20, 4096);
    us_test_put32(s_asset[4] + 24, 200);
    s_list[US_ASSET_CLASS_SCRIPT][0] = (us_test_asset_t){.bytes = s_asset[4], .size = 200, .meta = 0};
    s_pkg.assets[US_ASSET_CLASS_BG] = s_list[US_ASSET_CLASS_BG];
    s_pkg.count[US_ASSET_CLASS_BG] = 3;
    s_pkg.assets[US_ASSET_CLASS_CG] = s_list[US_ASSET_CLASS_CG];
    s_pkg.count[US_ASSET_CLASS_CG] = 1;
    s_pkg.assets[US_ASSET_CLASS_SCRIPT] = s_list[US_ASSET_CLASS_SCRIPT];
    s_pkg.count[US_ASSET_CLASS_SCRIPT] = 1;
}

// Closes what an earlier boot opened and boots pack again on a fresh arena of `room` bytes.
static us_err_t boot(uint32_t room) {
    static bool booted;
    if (booted) {
        us_io_close_all();
    }
    booted = true;
    us_sys_host_reset();
    us_io_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_region, room);
    char root[300];
    us_test_join(root, sizeof root, s_dir, "/");
    return us_pack_init(&a, root);
}

static bool write_base(void) {
    base_package();
    return us_test_package_write(s_dir, &s_pkg);
}

// Rewrites the pack of class `cls` (part 0) from s_pkg, then lets `edit` change its image.
static bool rewrite(uint32_t cls, void (*edit)(uint8_t *image)) {
    const uint32_t n = us_test_pack_build(s_test_pack_image, (uint32_t)sizeof s_test_pack_image, cls, 0, 0,
                                          s_pkg.assets[cls], s_pkg.count[cls], s_pkg.id);
    if (edit != NULL) {
        edit(s_test_pack_image);
    }
    char path[300];
    us_test_pack_path(path, sizeof path, s_dir, cls, 0);
    return n != 0u && us_test_file_write(path, s_test_pack_image, n);
}

static bool read_same(const us_pack_asset_t *a, uint32_t offset, uint32_t bytes, const uint8_t *want) {
    const us_dma_buf_t dst = {.ptr = s_dst_mem, .bytes = sizeof s_dst_mem};
    us_test_fill(s_dst_mem, 0xEE, sizeof s_dst_mem);
    return us_pack_read(a, offset, &dst, 0, bytes) == US_OK && memcmp(s_dst_mem, want + offset, bytes) == 0;
}

// Every asset by its id: file, offset, size, meta, and its bytes; the range is checked by class.
static void test_locate(void) {
    US_TEST_CHECK(write_base() && boot(sizeof s_region) == US_OK);
    US_TEST_CHECK(us_pack_count(US_ASSET_CLASS_BG) == 3u && us_pack_count(US_ASSET_CLASS_CG) == 1u);
    US_TEST_CHECK(us_pack_count(US_ASSET_CLASS_VOICE) == 0u && us_pack_count(0) == 0u && us_pack_count(99) == 0u);
    us_pack_asset_t a;
    for (uint32_t i = 0; i < 3u; i++) {
        const us_test_asset_t *w = &s_list[US_ASSET_CLASS_BG][i];
        US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_BG, i), &a) == US_OK);
        US_TEST_CHECK(a.id == US_PACK_ID(US_ASSET_CLASS_BG, i) && a.size == w->size && a.meta == w->meta);
        US_TEST_CHECK(a.offset % US_TEST_SECTOR == 0u && read_same(&a, 0, w->size, w->bytes));
    }
    // a read inside an asset, at an odd offset: the granule's tail is the file's next bytes, no error
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_BG, 1), &a) == US_OK);
    US_TEST_CHECK(read_same(&a, 2001, 2000, s_list[US_ASSET_CLASS_BG][1].bytes));
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_CG, 0), &a) == US_OK && a.meta == 0x77u);
    // INV-DATA-2 (the runtime's range half): no class, an unknown class, an index past the class's assets
    US_TEST_CHECK(us_pack_locate(0, &a) == US_E_PACK_ASSET && a.size == 0u);
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_BG, 3), &a) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_VOICE, 0), &a) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(13, 0), &a) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(31, 0), &a) == US_E_PACK_ASSET);
}

// A class split into parts: indices continue across them; the next part is probed until one is missing.
static void test_parts(void) {
    US_TEST_CHECK(write_base());
    us_test_asset_t p0[2] = {make_asset(5, US_ASSET_CLASS_VOICE, 0, 300, 9), make_asset(6, 9, 1, 40, 9)};
    us_test_asset_t p1[1] = {make_asset(7, US_ASSET_CLASS_VOICE, 2, 5000, 10)};
    char path[300];
    uint32_t n = us_test_pack_build(s_test_pack_image, (uint32_t)sizeof s_test_pack_image, US_ASSET_CLASS_VOICE, 0, 0,
                                    p0, 2, s_pkg.id);
    us_test_pack_path(path, sizeof path, s_dir, US_ASSET_CLASS_VOICE, 0);
    US_TEST_CHECK(n != 0u && us_test_file_write(path, s_test_pack_image, n));
    n = us_test_pack_build(s_test_pack_image, (uint32_t)sizeof s_test_pack_image, US_ASSET_CLASS_VOICE, 1, 2, p1, 1,
                           s_pkg.id);
    us_test_pack_path(path, sizeof path, s_dir, US_ASSET_CLASS_VOICE, 1);
    US_TEST_CHECK(n != 0u && us_test_file_write(path, s_test_pack_image, n));
    US_TEST_CHECK(boot(sizeof s_region) == US_OK && us_pack_count(US_ASSET_CLASS_VOICE) == 3u);
    us_pack_asset_t a;
    us_pack_asset_t b;
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_VOICE, 1), &a) == US_OK &&
                  read_same(&a, 0, 40, p0[1].bytes));
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_VOICE, 2), &b) == US_OK && b.file != a.file);
    US_TEST_CHECK(b.meta == 10u && read_same(&b, 0, 5000, p1[0].bytes));
    // part 1 that claims to start at another index does not hold
    n = us_test_pack_build(s_test_pack_image, (uint32_t)sizeof s_test_pack_image, US_ASSET_CLASS_VOICE, 1, 1, p1, 1,
                           s_pkg.id);
    US_TEST_CHECK(n != 0u && us_test_file_write(path, s_test_pack_image, n));
    US_TEST_CHECK(boot(sizeof s_region) == US_E_PACK_MAGIC);
    US_TEST_CHECK(remove(path) == 0);
}

// The script directory's header: asset 0 of the script class (ruling LR-4).
static void test_script_header(void) {
    US_TEST_CHECK(write_base() && boot(sizeof s_region) == US_OK);
    us_script_header_t h;
    US_TEST_CHECK(us_pack_script_header(&h) == US_OK);
    US_TEST_CHECK(h.units == 2u && h.files == 3u && h.arena_floor == 4096u && h.pool_floor_blocks == 200u);
    s_list[US_ASSET_CLASS_SCRIPT][0].size = 63; // shorter than the header
    US_TEST_CHECK(rewrite(US_ASSET_CLASS_SCRIPT, NULL) && boot(sizeof s_region) == US_OK);
    US_TEST_CHECK(us_pack_script_header(&h) == US_E_PACK_ASSET);
    s_pkg.count[US_ASSET_CLASS_SCRIPT] = 0; // no directory at all
    US_TEST_CHECK(rewrite(US_ASSET_CLASS_SCRIPT, NULL) && boot(sizeof s_region) == US_OK);
    US_TEST_CHECK(us_pack_script_header(&h) == US_E_PACK_ASSET);
}

// The faults a header or an index can have, each with a correct CRC unless the CRC is the fault.
static void bad_magic(uint8_t *p) {
    p[3] = 'X';
    us_test_pack_restamp(p);
}
static void bad_version(uint8_t *p) {
    us_test_put16(p + 4, 2);
    us_test_pack_restamp(p);
}
static void bad_class(uint8_t *p) {
    p[6] = US_ASSET_CLASS_CG;
    us_test_pack_restamp(p);
}
static void bad_part(uint8_t *p) {
    p[7] = 1;
    us_test_pack_restamp(p);
}
static void bad_header_crc(uint8_t *p) {
    p[US_TEST_CRC_AT] ^= 1u;
}
static void bad_pad(uint8_t *p) {
    p[US_TEST_HEADER - 1] = 1;
    us_test_pack_restamp(p);
}
static void bad_index_crc(uint8_t *p) {
    p[US_TEST_HEADER + 4] ^= 0x10u; // the first entry's size
    us_test_pack_restamp(p);
}
static void bad_data_offset(uint8_t *p) {
    us_test_put32(p + 20, US_TEST_SECTOR + 64u);
    us_test_pack_restamp(p);
}
static void bad_index_offset(uint8_t *p) {
    us_test_put32(p + 16, 64);
    us_test_pack_restamp(p);
}
static void index_into_data(uint8_t *p) {
    us_test_put32(p + 16, US_TEST_SECTOR - 8u); // three entries reach past the data's start
    us_test_pack_restamp(p);
}
static void entry_past_fat32(uint8_t *p) {
    us_test_put32(p + US_TEST_HEADER + 4, 0xFFFFFF00u); // the first entry's size
    us_test_put32(p + 40, us_base_crc32(0, p + US_TEST_HEADER, 3 * US_TEST_ENTRY));
    us_test_pack_restamp(p);
}
static void other_package(uint8_t *p) {
    p[24 + 15] ^= 0xFFu;
    us_test_pack_restamp(p);
}

static void test_bad_packs(void) {
    static void (*const magic[])(uint8_t *) = {bad_magic,        bad_version,     bad_class,       bad_part,
                                               bad_header_crc,   bad_pad,         bad_index_crc,   bad_data_offset,
                                               bad_index_offset, index_into_data, entry_past_fat32};
    for (uint32_t i = 0; i < sizeof magic / sizeof magic[0]; i++) {
        US_TEST_CHECK(write_base() && rewrite(US_ASSET_CLASS_BG, magic[i]));
        const us_err_t err = boot(sizeof s_region);
        US_TEST_CHECK(err == US_E_PACK_MAGIC);
        if (err != US_E_PACK_MAGIC) {
            (void)printf("  fault %u gave %s\n", (unsigned)i, us_err_name(err));
        }
    }
    // the packs of one card come from one build
    US_TEST_CHECK(write_base() && rewrite(US_ASSET_CLASS_BG, other_package) &&
                  boot(sizeof s_region) == US_E_PACK_MISMATCH);
    // a missing pack: an open the medium is there for
    char path[300];
    US_TEST_CHECK(write_base());
    us_test_pack_path(path, sizeof path, s_dir, US_ASSET_CLASS_MOVIE, 0);
    US_TEST_CHECK(remove(path) == 0 && boot(sizeof s_region) == US_E_IO_OPEN);
    // no medium
    US_TEST_CHECK(write_base());
    us_io_close_all();
    us_io_host_reset();
    us_io_host_medium(false);
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_region, sizeof s_region);
    char root[300];
    us_test_join(root, sizeof root, s_dir, "/");
    US_TEST_CHECK(us_pack_init(&a, root) == US_E_IO_MS_REMOVED);
    us_io_host_medium(true);
    // indices larger than the arena: the header's scratch fits, bg's index of three entries does not
    US_TEST_CHECK(boot(US_TEST_HEADER + 64u) == US_E_MEM_BUDGET);
    US_TEST_CHECK(boot(sizeof s_region) == US_OK);
}

// After a reopen (a resume or a card put back) the same package passes; another build's is a mismatch, a
// changed header a damaged package (system.md sections 3, 4; INV-SYS-3's package half).
static void test_recheck(void) {
    US_TEST_CHECK(write_base() && boot(sizeof s_region) == US_OK);
    us_io_close_all();
    US_TEST_CHECK(us_io_reopen_all() == US_OK && us_pack_recheck() == US_OK);
    US_TEST_CHECK(rewrite(US_ASSET_CLASS_CG, other_package));
    us_io_close_all();
    US_TEST_CHECK(us_io_reopen_all() == US_OK && us_pack_recheck() == US_E_PACK_MISMATCH);
    // the same id with another asset count
    s_list[US_ASSET_CLASS_CG][1] = make_asset(5, US_ASSET_CLASS_CG, 1, 10, 0);
    s_pkg.count[US_ASSET_CLASS_CG] = 2;
    US_TEST_CHECK(rewrite(US_ASSET_CLASS_CG, NULL));
    us_io_close_all();
    US_TEST_CHECK(us_io_reopen_all() == US_OK && us_pack_recheck() == US_E_PACK_MAGIC);
    // a medium gone at the reopen is io's error
    us_io_close_all();
    us_io_host_medium(false);
    US_TEST_CHECK(us_io_reopen_all() == US_E_IO_MS_REMOVED);
    us_io_host_medium(true);
}

// One asset per pack of the real package's layout, and one more for voice's second part.
static uint8_t s_one_bytes[US_TEST_CLASSES + 1u][300];
static us_test_asset_t s_one[US_TEST_CLASSES + 1u];

// Writes the real package's layout, more files than the firmware lets a program hold open: every class's pack with
// one asset, voice in two parts (the second part's path into `path`); true when every file was written.
static bool write_layout(char *path, size_t room) {
    s_pkg = (us_test_package_t){0};
    for (uint32_t c = 0; c <= US_TEST_CLASSES; c++) {
        for (uint32_t b = 0; b < sizeof s_one_bytes[c]; b++) {
            s_one_bytes[c][b] = (uint8_t)(c * 29u + b);
        }
        s_one[c] = (us_test_asset_t){.bytes = s_one_bytes[c], .size = 100u + c, .meta = c};
    }
    for (uint32_t c = 1; c < US_TEST_CLASSES; c++) {
        s_pkg.assets[c] = &s_one[c];
        s_pkg.count[c] = 1;
    }
    us_test_pack_path(path, room, s_dir, US_ASSET_CLASS_VOICE, 1);
    if (!us_test_package_write(s_dir, &s_pkg)) {
        return false;
    }
    const uint32_t n = us_test_pack_build(s_test_pack_image, (uint32_t)sizeof s_test_pack_image, US_ASSET_CLASS_VOICE,
                                          1, 1, &s_one[US_TEST_CLASSES], 1, s_pkg.id);
    return n != 0u && us_test_file_write(path, s_test_pack_image, n);
}

// Reads every asset of the layout, the files taken in turn: true when each holds its bytes.
static bool read_layout(void) {
    bool ok = us_pack_count(US_ASSET_CLASS_VOICE) == 2u;
    for (uint32_t c = 1; c < US_TEST_CLASSES; c++) {
        for (uint32_t i = 0; i < us_pack_count(c); i++) {
            const us_test_asset_t *w = c == US_ASSET_CLASS_VOICE && i == 1u ? &s_one[US_TEST_CLASSES] : &s_one[c];
            us_pack_asset_t a;
            ok = ok && us_pack_locate(US_PACK_ID(c, i), &a) == US_OK && read_same(&a, 0, w->size, w->bytes);
        }
    }
    return ok;
}

// The real package's layout: boot validates every pack and every asset of every file reads, the files taken in turn
// twice, while io's files never hold more than runtime.io.params.open_files_max descriptors and the firmware refuses
// no open (its limit is the host's too, io_host.h); the crash record's append still finds a descriptor (resources.md
// section 3).
static void test_descriptors(void) {
    char path[300];
    US_TEST_CHECK(write_layout(path, sizeof path));
    const us_err_t err = boot(sizeof s_region);
    US_TEST_CHECK(err == US_OK);
    if (err != US_OK) {
        (void)printf("  13 pack files: boot gave %s, raw 0x%08x, %u opens refused\n", us_err_name(err),
                     (unsigned)us_io_last_firmware_code(), (unsigned)us_io_host_calls().refused);
        US_TEST_CHECK(remove(path) == 0);
        return;
    }
    US_TEST_CHECK(read_layout() && read_layout());
    us_io_host_calls_t calls = us_io_host_calls();
    US_TEST_CHECK(calls.open_max <= US_BUDGET_IO_OPEN_FILES_MAX && calls.refused == 0u);
    char crash[300];
    us_test_join(crash, sizeof crash, s_dir, "/crash.txt");
    const us_dma_buf_t src = {.ptr = s_dst_mem, .bytes = sizeof s_dst_mem};
    US_TEST_CHECK(us_io_append(crash, &src, 64));
    calls = us_io_host_calls();
    US_TEST_CHECK(calls.open_max <= US_BUDGET_IO_OPEN_FILES_MAX + 1u && calls.refused == 0u);
    US_TEST_CHECK(remove(crash) == 0 && remove(path) == 0);
}

int main(void) {
    if (!us_test_tmpdir(s_dir, sizeof s_dir, "pack")) {
        (void)printf("test_pack: no temporary directory\n");
        return 1;
    }
    test_locate();
    test_parts();
    test_script_header();
    test_bad_packs();
    test_recheck();
    test_descriptors();
    return us_test_result("test_pack");
}
