// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Memory Stick throughput and latency: write a test file, read it back sequentially with
// two chunk sizes (sync and async), random reads of 64-512 KiB, open/seek latency, then
// delete the file. Offsets and sizes of random reads are 2 KiB aligned, as the engine's
// pack file will be.
#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include <pspiofilemgr.h>

#include "bench.h"

#define CHUNK_MAX  (1024 * 1024)
#define ALIGN_RAND 2048

static char g_path[256];
static SceUID g_fd = -1;

static void ms_cleanup(void) {
    if (g_fd >= 0) {
        sceIoClose(g_fd);
        g_fd = -1;
    }
    sceIoRemove(g_path);
}

static long long mibps_milli(uint64_t bytes, uint64_t us) {
    if (us == 0) {
        return 0;
    }
    // MiB/s in thousandths: bytes / us * 1e6 / 2^20 * 1000
    return (long long)((bytes * 1000000ull / us) * 1000ull / 1048576ull);
}

static int ms_write(uint8_t *buf, uint32_t file_bytes) {
    const uint64_t t0 = now_us();
    g_fd = sceIoOpen(g_path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    if (g_fd < 0) {
        res_hex("write.open_rc", (uint32_t)g_fd);
        return -1;
    }
    for (uint32_t off = 0; off < file_bytes; off += CHUNK_MAX) {
        // Stamp the chunk index so reads can be verified; the rest is fixed noise.
        ((uint32_t *)buf)[0] = off / CHUNK_MAX;
        const int w = sceIoWrite(g_fd, buf, CHUNK_MAX);
        if (w != CHUNK_MAX) {
            res_hex("write.short_rc", (uint32_t)w);
            sceIoClose(g_fd);
            g_fd = -1;
            return -1;
        }
        exit_checkpoint();
    }
    sceIoClose(g_fd);
    g_fd = -1;
    const uint64_t us = now_us() - t0;
    res_int("write.bytes", file_bytes);
    res_int("write.us", (long long)us);
    res_milli("write.mibps", mibps_milli(file_bytes, us));
    return 0;
}

static void ms_seq(uint8_t *buf, uint32_t file_bytes, int chunk, int async, const char *tag) {
    char k[64];
    uint32_t verify_err = 0, short_reads = 0;
    const uint64_t t0 = now_us();
    g_fd = sceIoOpen(g_path, PSP_O_RDONLY, 0);
    if (g_fd < 0) {
        snprintf(k, sizeof(k), "%s.open_rc", tag);
        res_hex(k, (uint32_t)g_fd);
        return;
    }
    for (uint32_t off = 0; off < file_bytes; off += (uint32_t)chunk) {
        long long got;
        if (async) {
            SceInt64 res = 0;
            sceIoReadAsync(g_fd, buf, (SceSize)chunk);
            sceIoWaitAsync(g_fd, &res);
            got = res;
        } else {
            got = sceIoRead(g_fd, buf, (SceSize)chunk);
        }
        if (got != chunk) {
            short_reads++;
        }
        if ((off % CHUNK_MAX) == 0 && ((uint32_t *)buf)[0] != off / CHUNK_MAX) {
            verify_err++;
        }
        exit_checkpoint();
    }
    sceIoClose(g_fd);
    g_fd = -1;
    const uint64_t us = now_us() - t0;
    snprintf(k, sizeof(k), "%s.us", tag);
    res_int(k, (long long)us);
    snprintf(k, sizeof(k), "%s.mibps", tag);
    res_milli(k, mibps_milli(file_bytes, us));
    snprintf(k, sizeof(k), "%s.short_reads", tag);
    res_int(k, short_reads);
    snprintf(k, sizeof(k), "%s.verify_errors", tag);
    res_int(k, verify_err);
}

static void ms_random(uint8_t *buf, uint32_t file_bytes, int count, int async, uint32_t *lat, const char *tag) {
    char k[64];
    uint32_t seed = 0xC0FFEE11u; // same sequence for sync and async
    uint64_t bytes = 0, total_us = 0;
    uint32_t errors = 0;
    g_fd = sceIoOpen(g_path, PSP_O_RDONLY, 0);
    if (g_fd < 0) {
        snprintf(k, sizeof(k), "%s.open_rc", tag);
        res_hex(k, (uint32_t)g_fd);
        return;
    }
    for (int i = 0; i < count; i++) {
        const uint32_t size = (64 * 1024) + (xs32(&seed) % ((448 * 1024) / ALIGN_RAND + 1)) * ALIGN_RAND;
        const uint32_t max_off = (file_bytes - size) / ALIGN_RAND;
        const uint32_t off = (xs32(&seed) % (max_off + 1)) * ALIGN_RAND;
        const uint64_t t0 = now_us();
        sceIoLseek(g_fd, off, PSP_SEEK_SET);
        long long got;
        if (async) {
            SceInt64 res = 0;
            sceIoReadAsync(g_fd, buf, size);
            sceIoWaitAsync(g_fd, &res);
            got = res;
        } else {
            got = sceIoRead(g_fd, buf, size);
        }
        const uint32_t us = (uint32_t)(now_us() - t0);
        if (got != (long long)size) {
            errors++;
        }
        lat[i] = us;
        bytes += size;
        total_us += us;
        if ((i & 15) == 0) {
            exit_checkpoint();
        }
    }
    sceIoClose(g_fd);
    g_fd = -1;
    snprintf(k, sizeof(k), "%s.bytes", tag);
    res_int(k, (long long)bytes);
    snprintf(k, sizeof(k), "%s.mibps", tag);
    res_milli(k, mibps_milli(bytes, total_us));
    snprintf(k, sizeof(k), "%s.errors", tag);
    res_int(k, errors);
    snprintf(k, sizeof(k), "%s.lat_us", tag);
    res_summary(k, lat, count, NULL);
}

static void ms_open_seek(uint8_t *buf, uint32_t file_bytes, int count, uint32_t *a, uint32_t *b, uint32_t *c) {
    uint32_t seed = 0xBADC0DE5u;
    for (int i = 0; i < count; i++) {
        const uint64_t t0 = now_us();
        const SceUID fd = sceIoOpen(g_path, PSP_O_RDONLY, 0);
        const uint64_t t1 = now_us();
        if (fd < 0) {
            res_hex("open.rc", (uint32_t)fd);
            return;
        }
        const uint32_t off = (xs32(&seed) % (file_bytes / ALIGN_RAND)) * ALIGN_RAND;
        sceIoLseek(fd, off, PSP_SEEK_SET);
        const uint64_t t2 = now_us();
        sceIoRead(fd, buf, ALIGN_RAND);
        const uint64_t t3 = now_us();
        sceIoClose(fd);
        a[i] = (uint32_t)(t1 - t0);
        b[i] = (uint32_t)(t2 - t1);
        c[i] = (uint32_t)(t3 - t2);
    }
    res_summary("open.open_us", a, count, NULL);
    res_summary("open.seek_us", b, count, NULL);
    res_summary("open.read2k_us", c, count, NULL);
}

void ms_suite(const Clock *c) {
    const uint32_t file_bytes = (g_env.smoke ? 4u : 64u) * 1024 * 1024;
    const int random_count = g_env.smoke ? 50 : 1000;
    const int open_count = g_env.smoke ? 10 : 100;

    ui_status("MS @%s: write %u MiB", c->tag, (unsigned)(file_bytes >> 20));
    res_prefix("ms.%s.", c->tag);
    snprintf(g_path, sizeof(g_path), "%smstest.bin", g_env.dir);
    uint8_t *buf = (uint8_t *)memalign(64, CHUNK_MAX);
    uint32_t *lat = (uint32_t *)memalign(64, (size_t)random_count * 3 * sizeof(uint32_t));
    if (!buf || !lat) {
        res_str("error", "out of memory");
        free(buf);
        free(lat);
        return;
    }
    uint32_t seed = 0x1234567u;
    for (int i = 0; i < CHUNK_MAX / 4; i++) {
        ((uint32_t *)buf)[i] = xs32(&seed);
    }
    exit_set_cleanup(ms_cleanup);

    if (ms_write(buf, file_bytes) == 0) {
        res_flush();
        ui_status("MS @%s: sequential reads", c->tag);
        ms_seq(buf, file_bytes, 256 * 1024, 0, "seq256k.sync");
        ms_seq(buf, file_bytes, 256 * 1024, 1, "seq256k.async");
        ms_seq(buf, file_bytes, 1024 * 1024, 0, "seq1m.sync");
        ms_seq(buf, file_bytes, 1024 * 1024, 1, "seq1m.async");
        res_flush();
        ui_status("MS @%s: %d random reads x2", c->tag, random_count);
        ms_random(buf, file_bytes, random_count, 0, lat, "rand.sync");
        ms_random(buf, file_bytes, random_count, 1, lat, "rand.async");
        res_flush();
        ms_open_seek(buf, file_bytes, open_count, lat, lat + random_count, lat + 2 * random_count);
    }
    ms_cleanup();
    exit_set_cleanup(NULL);
    SceIoStat st;
    res_int("file_removed", sceIoGetstat(g_path, &st) < 0);
    free(lat);
    free(buf);
    res_flush();
}
