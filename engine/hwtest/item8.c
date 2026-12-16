// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Check 3 item 8 (check3.md): 64 KiB tile reads from a 1 GiB pack file through io, the engine's reader (whole
// chunks into device buffers, the power lock held, each chunk's cache lines written back and dropped), beside
// the mixer. The pack file is the program's own, c3pack.bin beside the EBOOT, written once (its write speed
// recorded) and kept for later runs; every 2048-byte sector starts with its own index and its complement, so
// every chunk read is checked too: the regression probe of card-read coherence (record 193). Also measured: what
// the write-back and drop of one 64 KiB chunk costs, clean and dirty (the same record).

#include <stdio.h>
#include <string.h>

#include "gen/us_formats.h"
#include "gen/us_tests.h"
#include "hw.h"
#include "io/io.h"
#include "sys/sys.h"

#define SECTOR   US_FORMATS_META_SECTOR
#define CHUNK    US_IO_CHUNK_BYTES
#define WRITE    (1u << 20) // the bytes of one write while the file is made
#define PATH     192u
#define RUNS_MAX 250u
// The preload plan's figure item 8 passes against, and the throughput below which the working-set and preload
// checks are re-run, both in thousandths of a MiB/s (the unit the measurement is in).
#define PLAN_MILLI_MIB_S        ((uint32_t)(US_TESTS_CHECK3_ITEM8_PLAN_MIB_S * 1000.0f + 0.5f))
#define RERUN_BELOW_MILLI_MIB_S (US_TESTS_CHECK3_ITEM8_RERUN_BELOW_MIB_S * 1000u)

static struct {
    us_dma_buf_t buf;
    uint32_t t[US_TESTS_CHECK3_ITEM8_READS];
    char path[PATH];
} s;

static uint64_t milli_mib_s(uint64_t bytes, uint64_t us) {
    return us == 0u ? 0u : bytes * 1000000u / us * 1000u / (1024u * 1024u);
}

// The size of the file at s.path, 0 when there is none.
static uint32_t file_size(void) {
    FILE *f = fopen(s.path, "rb");
    if (f == NULL) {
        return 0;
    }
    (void)fseek(f, 0, SEEK_END);
    const long n = ftell(f);
    (void)fclose(f);
    return n > 0 ? (uint32_t)n : 0u;
}

// Writes the pack file of `bytes`: each sector its index and the index's complement, then a fixed fill.
static bool make_file(uint32_t bytes) {
    hw_stage("item8 write the pack file");
    const us_dma_buf_t w = hw_take(WRITE);
    uint32_t *wp = w.ptr;
    for (uint32_t i = 0; i < WRITE / 4u; i++) {
        wp[i] = 0x5A5AA5A5u;
    }
    FILE *f = fopen(s.path, "wb");
    if (f == NULL) {
        return false;
    }
    const uint64_t t0 = hw_now_us();
    bool ok = true;
    for (uint32_t done = 0; done < bytes && ok; done += WRITE) {
        for (uint32_t k = 0; k < WRITE / SECTOR; k++) {
            const uint32_t sector = done / SECTOR + k;
            wp[k * SECTOR / 4u] = sector;
            wp[k * SECTOR / 4u + 1u] = ~sector;
        }
        ok = fwrite(w.ptr, 1, WRITE, f) == WRITE;
        if (done % (64u << 20) == 0u) {
            char line[32];
            (void)snprintf(line, sizeof line, "%lu of %lu MiB written", (unsigned long)(done >> 20),
                           (unsigned long)(bytes >> 20));
            const char *lines[] = {"Preparing the card's test", "file (once, ~3 min):", line};
            hw_page(HW_TONE_AUTO, "NOW: item 8 - wait", lines, 3, "do nothing");
        }
        hw_tick();
    }
    ok = fclose(f) == 0 && ok;
    hw_put_u("c3.item8.write_milli_mib_s", (uint32_t)milli_mib_s(bytes, hw_now_us() - t0));
    return ok;
}

// Whether the chunk read from byte `offset` holds its sectors.
static bool chunk_ok(uint32_t offset) {
    const uint32_t *p = s.buf.ptr;
    for (uint32_t k = 0; k < CHUNK / SECTOR; k++) {
        const uint32_t sector = offset / SECTOR + k;
        if (p[k * SECTOR / 4u] != sector || p[k * SECTOR / 4u + 1u] != ~sector) {
            return false;
        }
    }
    return true;
}

// Fills the buffer with what no sector holds and writes it back, as io's contract wants before a read.
static void poison(void) {
    uint32_t *p = s.buf.ptr;
    for (uint32_t i = 0; i < CHUNK / 4u; i++) {
        p[i] = 0xDEADBEEFu;
    }
    us_sys_dma_to_device(&s.buf, 0, CHUNK);
}

// One timed read into the buffer; *bad counts a failed read or a chunk that does not hold its sectors.
static uint32_t timed_read(us_io_file_t f, uint32_t offset, uint32_t *bad) {
    poison();
    const uint64_t t0 = hw_now_us();
    const us_err_t err = us_io_read(f, offset, &s.buf, 0, CHUNK);
    const uint32_t us = (uint32_t)(hw_now_us() - t0);
    *bad += err != US_OK || !chunk_ok(offset) ? 1u : 0u;
    hw_tick();
    return us;
}

static void writeback_cost(void) {
    const uint32_t n = hw_smoke() ? 8u : 200u;
    for (uint32_t pass = 0; pass < 2u; pass++) {
        for (uint32_t i = 0; i < n; i++) {
            if (pass == 1u) {
                memset(s.buf.ptr, (int)(i & 0xFFu), CHUNK); // dirty every line first
            }
            const uint64_t t0 = hw_now_us();
            us_sys_dma_to_device(&s.buf, 0, CHUNK);
            us_sys_dma_from_device(&s.buf, 0, CHUNK);
            s.t[i] = (uint32_t)(hw_now_us() - t0);
        }
        const hw_stats_t st = hw_stats(s.t, n);
        hw_put_stats(pass == 0u ? "reg.io.writeback_drop_64k_us.clean" : "reg.io.writeback_drop_64k_us.dirty", &st);
    }
}

void hw_item8(void) {
    if (!hw_load_can_mix(8u)) {
        return;
    }
    (void)snprintf(s.path, sizeof s.path, "%s/c3pack.bin", hw_data_dir());
    const uint32_t size = hw_smoke() ? (64u << 20) : US_TESTS_CHECK3_ITEM8_PACK_FILE_BYTES;
    hw_load_reader_stop(); // the card alone: no reads beside the file's writing or the measured reads
    if (file_size() != size && !make_file(size)) {
        hw_skip("c3.item8", "the pack file could not be written (card full?)");
        return;
    }
    hw_load_start(true, false);
    if (s.buf.ptr == NULL) {
        s.buf = hw_take(CHUNK);
    }
    writeback_cost();
    us_io_file_t f;
    hw_stage("item8 open");
    if (us_io_open_held(s.path, &f) != US_OK) { // main reads it beside the loader: never one of the packs' descriptors
        hw_skip("c3.item8", "the pack file did not open");
        return;
    }
    const uint32_t sectors = size / SECTOR - CHUNK / SECTOR;
    const uint32_t reads = hw_smoke() ? 64u : US_TESTS_CHECK3_ITEM8_READS;
    uint32_t seed = 0x8A11CE5u;
    uint32_t bad = 0;
    uint64_t total = 0;
    hw_stage("item8 random reads");
    for (uint32_t i = 0; i < reads; i++) {
        s.t[i] = timed_read(f, (hw_rand(&seed) % sectors) * SECTOR, &bad);
        total += s.t[i];
    }
    const hw_stats_t rs = hw_stats(s.t, reads);
    hw_put_stats("c3.item8.random.read_us", &rs);
    const uint32_t runs = hw_smoke() ? 8u : RUNS_MAX;
    uint64_t run_total = 0;
    hw_stage("item8 runs of tiles");
    for (uint32_t r = 0; r < runs; r++) {
        const uint32_t first = hw_rand(&seed) % (sectors - US_TESTS_CHECK3_ITEM8_RUN_TILES * (CHUNK / SECTOR));
        uint32_t t = 0;
        for (uint32_t k = 0; k < US_TESTS_CHECK3_ITEM8_RUN_TILES; k++) {
            t += timed_read(f, first * SECTOR + k * CHUNK, &bad);
        }
        s.t[r] = t;
        run_total += t;
    }
    us_io_close(f);
    const hw_stats_t ru = hw_stats(s.t, runs);
    hw_put_stats("c3.item8.run.run_us", &ru);
    hw_put_u("c3.item8.run.milli_mib_s",
             (uint32_t)milli_mib_s((uint64_t)runs * US_TESTS_CHECK3_ITEM8_RUN_TILES * CHUNK, run_total));
    const uint32_t bad_chunks = hw_measure("reg.io.read_coherence.bad_chunks", bad);
    hw_verdict("reg.io.read_coherence", bad_chunks == 0u, "a chunk read did not hold its own sectors");
    const uint32_t mibs =
        hw_measure("c3.item8.random.milli_mib_s", (uint32_t)milli_mib_s((uint64_t)reads * CHUNK, total));
    char rerun[80] = "";
    if (mibs < RERUN_BELOW_MILLI_MIB_S) {
        (void)snprintf(rerun, sizeof rerun, "; below %lu: re-run the working-set and preload checks",
                       (unsigned long)US_TESTS_CHECK3_ITEM8_RERUN_BELOW_MIB_S);
    }
    char why[160];
    (void)snprintf(why, sizeof why, "random 64 KiB reads at %lu.%03lu MiB/s < %lu.%03lu%s",
                   (unsigned long)(mibs / 1000u), (unsigned long)(mibs % 1000u),
                   (unsigned long)(PLAN_MILLI_MIB_S / 1000u), (unsigned long)(PLAN_MILLI_MIB_S % 1000u), rerun);
    const bool pass = mibs >= PLAN_MILLI_MIB_S;
    hw_verdict("c3.item8.throughput", pass, why);
    hw_branch(8, pass ? "8A" : "8B", pass ? "the preload plan as designed" : why);
}
