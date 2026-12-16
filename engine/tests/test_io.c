// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module io (its shared logic, io.c, over the host platform and its switches,
// io/host/io_host.h, on synthetic files in a temporary directory): chunked reads into device buffers and
// their cache maintenance (INV-GPU-4), the power lock, retries and the medium's check, the reopen after a
// suspend, the append, the misuses that stop the program, and the main thread's file IO after boot
// (INV-TIME-1). What only the firmware shows (a real card, a removal mid-read) is T-HW-SYS's.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "base/us_compiler.h"
#include "io/host/io_host.h"
#include "io/io.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "sys/host/sys_host.h"
#include "sys/sys.h"
#include "us_test.h"
#include "us_test_death.h"

// The synthetic file: not a whole number of granules, longer than three chunks.
enum { FILE_BYTES = 3 * 65536 + 1000 + 37 };

static char s_dir[256];
static char s_path[300];
static uint8_t s_want[FILE_BYTES];
static US_ALIGNED(64) uint8_t s_region[2 * 65536 + 4096];
static us_dma_buf_t s_dst;

static uint8_t pattern(uint32_t i) {
    return (uint8_t)(i * 7u + (i >> 8u) + 3u);
}

// Makes the temporary directory and the synthetic file, and the destination buffer.
static bool setup(void) {
    const char *tmp = getenv("TMPDIR");
    us_test_join(s_dir, sizeof s_dir, tmp != NULL ? tmp : "/tmp", "/us_test_io_XXXXXX");
    if (mkdtemp(s_dir) == NULL) {
        return false;
    }
    us_test_join(s_path, sizeof s_path, s_dir, "/pack.usp");
    for (uint32_t i = 0; i < FILE_BYTES; i++) {
        s_want[i] = pattern(i);
    }
    FILE *f = fopen(s_path, "wb");
    if (f == NULL) {
        return false;
    }
    const size_t n = fwrite(s_want, 1, FILE_BYTES, f);
    if (fclose(f) != 0 || n != FILE_BYTES) {
        return false;
    }
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_region, sizeof s_region);
    return us_mem_arena_take_dma(&a, 65536u + 1024u, &s_dst) == US_OK;
}

static void fresh(void) {
    us_sys_host_reset();
    us_io_host_reset();
    us_io_init();
    us_test_fill(s_dst.ptr, 0xA5, s_dst.bytes);
}

static bool same(uint32_t dst_offset, uint32_t file_offset, uint32_t bytes) {
    return memcmp((const uint8_t *)s_dst.ptr + dst_offset, s_want + file_offset, bytes) == 0;
}

// A chunk lands in the buffer, holding the power lock, and leaves the range coherent: written back, then
// dropped, over exactly the read's granules (INV-GPU-4, the half the host shows).
static void test_read(void) {
    fresh();
    us_io_file_t f;
    US_TEST_CHECK(us_io_open(s_path, &f) == US_OK);
    US_TEST_CHECK(us_io_read(f, 65536, &s_dst, 0, US_IO_CHUNK_BYTES) == US_OK && same(0, 65536, 65536));
    us_sys_host_dma_t d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks == 1u && d.invalidates == 1u && d.last_writeback == 0u);
    US_TEST_CHECK(d.last_ptr == s_dst.ptr && d.last_bytes == 65536u);
    US_TEST_CHECK(us_sys_host_power_locks() == 0u && us_io_host_calls().reads == 1u);
    // an odd offset and length: the read spans whole granules, the bytes past the asked ones are the file's
    us_test_fill(s_dst.ptr, 0xA5, s_dst.bytes);
    US_TEST_CHECK(us_io_read(f, 1001, &s_dst, 64, 100) == US_OK && same(64, 1001, 128));
    US_TEST_CHECK(((const uint8_t *)s_dst.ptr)[63] == 0xA5u && ((const uint8_t *)s_dst.ptr)[192] == 0xA5u);
    d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks == 2u && d.last_ptr == (const uint8_t *)s_dst.ptr + 64 && d.last_bytes == 128u);
    // the file's last bytes: the granule's tail is past the end, which is no error
    US_TEST_CHECK(us_io_read(f, FILE_BYTES - 37, &s_dst, 0, 37) == US_OK && same(0, FILE_BYTES - 37, 37));
    // a power lock the firmware refuses: the read goes on, and nothing is unlocked
    us_sys_host_fail(US_SYS_HOST_POWER_LOCK, -7);
    US_TEST_CHECK(us_io_read(f, 0, &s_dst, 0, 640) == US_OK && same(0, 0, 640));
    US_TEST_CHECK(us_sys_host_power_locks() == 0u && us_sys_last_firmware_code() == -7);
    us_io_close(f);
    US_TEST_CHECK(us_io_host_calls().closes == 1u);
}

// A failed read asks for the medium: gone is US_E_IO_MS_REMOVED at once (the loader's retry screen comes
// from it); present, the read is retried read_retries times, then US_E_IO_READ with the raw code kept.
static void test_retries(void) {
    fresh();
    us_io_file_t f;
    US_TEST_CHECK(us_io_open(s_path, &f) == US_OK);
    us_io_host_fail_reads(2, 0); // two short reads, then the card answers
    US_TEST_CHECK(us_io_read(f, 4096, &s_dst, 0, 4096) == US_OK && same(0, 4096, 4096));
    US_TEST_CHECK(us_io_host_calls().reads == 3u && us_io_host_calls().queries == 2u);
    us_io_host_reset();
    us_io_host_fail_reads(100, -0x123);
    US_TEST_CHECK(us_io_read(f, 0, &s_dst, 0, 64) == US_E_IO_READ);
    US_TEST_CHECK(us_io_host_calls().reads == 1u + US_BUDGET_IO_READ_RETRIES && us_io_last_firmware_code() == -0x123);
    US_TEST_CHECK(us_sys_host_power_locks() == 0u);
    us_io_host_reset();
    US_TEST_CHECK(us_io_read(f, FILE_BYTES - 10, &s_dst, 0, 37) == US_E_IO_READ); // past the end: short
    us_io_host_reset();
    us_io_host_medium(false);
    US_TEST_CHECK(us_io_read(f, 0, &s_dst, 0, 64) == US_E_IO_MS_REMOVED && us_io_host_calls().reads == 1u);
    US_TEST_CHECK(!us_io_medium_present());
    us_io_host_medium(true);
    us_io_host_medium_fail(-0x55);
    US_TEST_CHECK(us_io_medium_present() && us_io_last_firmware_code() == -0x55); // cannot tell: present
    us_io_close(f);
}

// Opens: a missing file, a missing medium, a refused open; the suspend's close and the resume's reopen.
static void test_open_and_reopen(void) {
    fresh();
    char missing[320];
    us_test_join(missing, sizeof missing, s_dir, "/none.usp");
    us_io_file_t f;
    US_TEST_CHECK(us_io_open(missing, &f) == US_E_IO_OPEN && f.slot == US_BUDGET_IO_FILES_MAX);
    us_io_host_medium(false);
    US_TEST_CHECK(us_io_open(s_path, &f) == US_E_IO_MS_REMOVED);
    us_io_host_medium(true);
    us_io_file_t g = {.slot = 0};
    US_TEST_CHECK(us_io_open(s_path, &f) == US_OK);
    US_TEST_CHECK(us_io_open(s_path, &g) == US_OK && f.slot != g.slot);
    us_io_close_all();
    US_TEST_CHECK(us_io_host_calls().closes == 2u);
    us_io_host_medium(false);
    US_TEST_CHECK(us_io_reopen_all() == US_E_IO_MS_REMOVED);
    us_io_host_medium(true);
    us_io_host_fail_opens(-0x99);
    US_TEST_CHECK(us_io_reopen_all() == US_E_IO_OPEN && us_io_last_firmware_code() == -0x99);
    us_io_host_fail_opens(0);
    US_TEST_CHECK(us_io_reopen_all() == US_OK);
    US_TEST_CHECK(us_io_read(g, 190000, &s_dst, 0, 512) == US_OK && same(0, 190000, 512));
    US_TEST_CHECK(us_io_reopen_all() == US_OK); // nothing closed: nothing reopened
    us_io_close(f);
    us_io_close(g);
}

enum { OPEN_MAX = US_BUDGET_IO_OPEN_FILES_MAX, RESERVE = US_BUDGET_IO_OPEN_FILES_RESERVE, SPARE = 3 };

// The firmware's result for an open past its descriptors (resources.md section 1).
#define TOO_MANY_FILES ((int32_t)0x80020320u)

// The files of the three descriptor tests below, which run in turn on one start of io.
static us_io_file_t s_f[OPEN_MAX + SPARE];
static us_io_file_t s_h[RESERVE];

// More files than open_files_max share that many descriptors: an open past them closes the least recently used, a
// read of a file without one reopens it the same way, the data stays the file's.
static void test_descriptors_shared(void) {
    fresh();
    us_io_file_t *f = s_f;
    for (uint32_t i = 0; i < OPEN_MAX + SPARE; i++) {
        US_TEST_CHECK(us_io_open(s_path, &f[i]) == US_OK);
        US_TEST_CHECK(us_io_stats().descriptors == (i < OPEN_MAX ? i + 1u : OPEN_MAX));
    }
    US_TEST_CHECK(us_io_stats().evictions == SPARE && us_io_host_calls().closes == SPARE);
    US_TEST_CHECK(us_io_host_calls().open_max == OPEN_MAX && us_io_host_calls().refused == 0u);
    // the first file lost its descriptor first: reading it reopens it and closes the next oldest, f[SPARE]
    us_io_host_calls_t before = us_io_host_calls();
    US_TEST_CHECK(us_io_read(f[0], 4096, &s_dst, 0, 640) == US_OK && same(0, 4096, 640));
    US_TEST_CHECK(us_io_host_calls().opens == before.opens + 1u && us_io_host_calls().closes == before.closes + 1u);
    before = us_io_host_calls();
    US_TEST_CHECK(us_io_read(f[SPARE + 1u], 128, &s_dst, 0, 64) == US_OK && same(0, 128, 64)); // still open
    US_TEST_CHECK(us_io_host_calls().opens == before.opens && us_io_stats().evictions == SPARE + 1u);
    US_TEST_CHECK(us_io_read(f[SPARE], 65536, &s_dst, 0, 65536) == US_OK && same(0, 65536, 65536)); // reopened
}

// A held file keeps its descriptor while every other file is read in turn, is not counted among them and takes one
// of the reserve; at the firmware's limit (the host's too) an open or an append fails with its code.
static void test_descriptors_held(void) {
    us_io_file_t *f = s_f;
    us_io_file_t *h = s_h;
    US_TEST_CHECK(us_io_open_held(s_path, &h[0]) == US_OK && us_io_stats().descriptors == OPEN_MAX);
    for (uint32_t i = 0; i < OPEN_MAX + SPARE; i++) {
        US_TEST_CHECK(us_io_read(f[i], 0, &s_dst, 0, 64) == US_OK);
    }
    const us_io_host_calls_t before = us_io_host_calls();
    US_TEST_CHECK(us_io_read(h[0], 2048, &s_dst, 0, 2048) == US_OK && same(0, 2048, 2048));
    US_TEST_CHECK(us_io_host_calls().opens == before.opens && us_io_host_calls().open_max == OPEN_MAX + 1u);
    // the reserve held: the firmware has no descriptor left for an append, nor for another open
    for (uint32_t i = 1; i < RESERVE; i++) {
        US_TEST_CHECK(us_io_open_held(s_path, &h[i]) == US_OK);
    }
    US_TEST_CHECK(us_io_host_calls().open_max == US_BUDGET_IO_FIRMWARE_OPEN_FILES);
    char out[320];
    us_test_join(out, sizeof out, s_dir, "/limit.txt");
    US_TEST_CHECK(!us_io_append(out, &s_dst, 64) && us_io_last_firmware_code() == TOO_MANY_FILES);
    us_io_file_t g;
    US_TEST_CHECK(us_io_open_held(s_path, &g) == US_E_IO_OPEN && us_io_last_firmware_code() == TOO_MANY_FILES);
    US_TEST_CHECK(us_io_host_calls().refused == 2u);
    us_io_close(h[RESERVE - 1u]);
    US_TEST_CHECK(us_io_append(out, &s_dst, 64) && remove(out) == 0);
}

// A suspend closes every descriptor; the resume reopens those, the others at their next read.
static void test_descriptors_suspend(void) {
    us_io_file_t *f = s_f;
    us_io_file_t *h = s_h;
    us_io_close_all();
    US_TEST_CHECK(us_io_stats().descriptors == 0u);
    const us_io_host_calls_t before = us_io_host_calls();
    US_TEST_CHECK(us_io_reopen_all() == US_OK && us_io_stats().descriptors == OPEN_MAX);
    US_TEST_CHECK(us_io_host_calls().opens == before.opens + OPEN_MAX + RESERVE - 1u);
    US_TEST_CHECK(us_io_read(h[0], 0, &s_dst, 0, 64) == US_OK && us_io_read(f[0], 0, &s_dst, 0, 64) == US_OK);
    for (uint32_t i = 0; i < OPEN_MAX + SPARE; i++) {
        us_io_close(f[i]);
    }
    for (uint32_t i = 0; i + 1u < RESERVE; i++) {
        us_io_close(h[i]);
    }
    US_TEST_CHECK(us_io_stats().descriptors == 0u);
}

// The crash record's append: written back first, appended, created when missing.
static void test_append(void) {
    fresh();
    char out[320];
    us_test_join(out, sizeof out, s_dir, "/crash.txt");
    us_test_copy(s_dst.ptr, "first\n", 6);
    US_TEST_CHECK(us_io_append(out, &s_dst, 6));
    us_sys_host_dma_t d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks == 1u && d.last_writeback == 1u && d.last_bytes == 64u);
    us_test_copy(s_dst.ptr, "second\n", 7);
    US_TEST_CHECK(us_io_append(out, &s_dst, 7) && us_io_append(out, &s_dst, 0));
    US_TEST_CHECK(us_io_host_calls().appends == 2u);
    char back[32] = {0};
    FILE *f = fopen(out, "rb");
    const size_t n = f != NULL ? fread(back, 1, sizeof back - 1u, f) : 0u;
    US_TEST_CHECK(f != NULL && fclose(f) == 0 && n == 13u && strcmp(back, "first\nsecond\n") == 0);
    us_io_host_medium(false);
    US_TEST_CHECK(!us_io_append(out, &s_dst, 7));
}

static us_io_file_t s_file;

static void read_too_much(void) {
    (void)us_io_read(s_file, 0, &s_dst, 0, US_IO_CHUNK_BYTES + 1u);
}

static void read_odd_destination(void) {
    (void)us_io_read(s_file, 0, &s_dst, 32, 64);
}

static void read_past_buffer(void) {
    (void)us_io_read(s_file, 0, &s_dst, s_dst.bytes - 64u, 65);
}

static void read_after_close_all(void) {
    us_io_close_all();
    (void)us_io_read(s_file, 0, &s_dst, 0, 64);
}

static void open_too_many(void) {
    us_io_file_t f;
    for (uint32_t i = 0; i <= US_BUDGET_IO_FILES_MAX; i++) {
        (void)us_io_open(s_path, &f);
    }
}

static void open_long_path(void) {
    char p[US_IO_PATH_BYTES + 1];
    us_test_fill(p, 'a', sizeof p - 1u);
    p[sizeof p - 1u] = '\0';
    us_io_file_t f;
    (void)us_io_open(p, &f);
}

static void expect_io_assert(void (*fn)(void)) {
    const us_test_death_t d = us_test_death(fn, true, false);
    US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, "io.c") == 0 && !d.returned);
}

static void test_misuse(void) {
    fresh();
    US_TEST_CHECK(us_io_open(s_path, &s_file) == US_OK);
    expect_io_assert(read_too_much);
    expect_io_assert(read_odd_destination);
    expect_io_assert(read_past_buffer);
    expect_io_assert(read_after_close_all);
    expect_io_assert(open_long_path);
    us_io_close(s_file);
    expect_io_assert(open_too_many);
}

typedef struct loader_probe_t {
    us_err_t err;
    uint32_t done;
} loader_probe_t;

static void loader_body(void *arg) {
    loader_probe_t *p = arg;
    p->err = us_io_read(s_file, 128, &s_dst, 0, 256);
    US_STORE_REL(&p->done, 1u);
}

// After the seal another thread (the loader) still reads, the main thread does not: its read stops the
// program; a failure of the loader's read is reported as a panic of another error.
static void main_reads_after_boot(void) {
    us_io_init();
    if (us_io_open(s_path, &s_file) != US_OK) {
        us_panic(US_E_IO_OPEN, "open", 1u);
    }
    us_mem_seal();
    loader_probe_t probe = {.err = US_E_ASSERT, .done = 0};
    us_sys_thread_t t;
    const us_sys_thread_desc_t desc = {"us_loader", 0x18, 65536};
    if (us_sys_thread_start(&desc, loader_body, &probe, &t) != US_OK) {
        us_panic(US_E_THREAD, "start", 1u);
    }
    while (US_LOAD_ACQ(&probe.done) == 0u) {
        us_sys_sleep_us(1000);
    }
    if (probe.err != US_OK || !same(0, 128, 256)) {
        us_panic(US_E_IO_READ, "loader", 1u);
    }
    (void)us_io_read(s_file, 0, &s_dst, 0, 64);
}

// INV-TIME-1 (io's runtime half): no file IO on us_main after boot (the seal); the loader's IO goes on.
static void test_main_after_boot(void) {
    fresh();
    const us_test_death_t d = us_test_death(main_reads_after_boot, true, false);
    US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, "io.c") == 0 && !d.returned);
}

static void cleanup(void) {
    char p[320];
    us_test_join(p, sizeof p, s_dir, "/crash.txt");
    (void)remove(p);
    (void)remove(s_path);
    (void)remove(s_dir);
}

int main(void) {
    US_TEST_CHECK(setup());
    test_read();
    test_retries();
    test_open_and_reopen();
    test_descriptors_shared();
    test_descriptors_held();
    test_descriptors_suspend();
    test_append();
    test_misuse();
    test_main_after_boot();
    cleanup();
    return us_test_result("test_io");
}
