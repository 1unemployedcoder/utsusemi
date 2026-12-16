// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The debug channel's writer (us_test_hwlink.h; engine/tests/psp/perf, its README): a thread of the channel's own,
// below every runtime thread, appends the blocks of telemetry rows main hands over (hl_hand, hl_flush) with firmware
// calls, so main never waits for the card or the link (lane CPUFRAME: the build's own writes, made on main at a frame's
// end, took it 4 to 18 ms in the frames they fell in); each append is told as an `io` row; at the run's end main stops
// it and writes the last rows itself. Its errands keep every other file and link call off main while a session plays
// (lane PERFIO: an open of dump.req main made over PSPLink's host0 every second waited behind the writer's appends, the
// worst frames of a PSP session window): it looks for the dump request (hl_poll), appends the files main hands
// over (the frame dump's picture, made from the frame buffer main holds on screen meanwhile, and the recorder's text:
// hl_job_hand) and puts the stdout lines main queues (hl_say). The writer's steps (hl_write, hl_errands) are also what
// test_hwlink.c runs in place of the thread.

#ifndef US_TEST_HLWRITE_H
#define US_TEST_HLWRITE_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "base/us_compiler.h"
#include "gen/us_tests.h"
#include "gen/us_vram.h"
#include "io/io.h"
#include "mem/us_dma.h"
#include "sys/sys.h"
#include "us_test_hwlink.h"

// The dump request's looks (hl_poll; spec/tests.toml check.T-HW-PERF): every this many of main's frames with the GE
// idle, or this many more with it drawing.
enum {
    HL_POLL_FRAMES = US_TESTS_T_HW_PERF_DUMP_POLL_FRAMES,
    HL_POLL_LATE_FRAMES = US_TESTS_T_HW_PERF_DUMP_POLL_LATE_FRAMES,
};

// Whether the writer may start an append at `now_us` (the low 32 bits of the system time): before the moment main last
// gave (hl_idle), the GE idle until the vblank after it.
static inline bool hl_room(const hl_t *h, uint32_t now_us) {
    return (int32_t)(US_LOAD_ACQ(&h->room_until) - now_us) >= 0;
}

// The writer's step at `now_us`: the oldest block handed over appended to the telemetry file by firmware calls
// (us_io_append; no libc off main, C-THR-4), then freed; false when none waits, or when it waits for room (hl_room):
// it is appended without room only `anyway` (the run's end) or once main has been refused a hand-over since the last
// such append (counted in `forced`: the GE may have been drawing). The writer thread (hl_writer), or a test.
static inline bool hl_write(hl_t *h, uint32_t now_us, bool anyway) {
    const uint32_t k = US_LOAD_ACQ(&h->freed);
    if (k == US_LOAD_ACQ(&h->handed)) {
        return false;
    }
    const uint16_t refused = US_LOAD_ACQ(&h->refused);
    if (!anyway && !hl_room(h, now_us)) {
        if (refused == h->forced_seen) {
            return false; // the GE may be drawing: the block waits for main's next idle word
        }
        h->forced = (uint16_t)(h->forced + 1u);
    }
    h->forced_seen = refused;
    const uint32_t b = k % HL_BLOCKS;
    const uint32_t n = h->bytes[b];
    const us_dma_buf_t src = {.ptr = h->buf[b], .bytes = HL_BLOCK};
    const uint64_t t0 = us_sys_time_us();
    const bool ok = us_io_append(h->tele, &src, n);
    const uint64_t took = us_sys_time_us() - t0;
    h->written += ok ? n : 0u;
    h->last_bytes = ok ? n : 0u;
    h->last_us = took > UINT32_MAX ? UINT32_MAX : (uint32_t)took;
    US_STORE_REL(&h->writes, h->writes + 1u);
    US_STORE_REL(&h->freed, k + 1u);
    return true;
}

// Whether the writer takes main's errands (main): it runs and has not been asked to stop. When it does not, main makes
// its file and link calls itself (the boot, the run's end).
static inline bool hl_taking(const hl_t *h) {
    return h->running && h->stop == 0u;
}

// A stdout line (`text`, a newline added; cut at HL_SAY_BYTES) queued for the writer (main): true when queued, or
// dropped for want of room (counted in `dropped` with the rows); false when the writer takes no errands (main then
// puts it itself).
static inline bool hl_say(hl_t *h, const char *text) {
    if (!hl_taking(h) || h->speak == NULL) {
        return false;
    }
    if (h->said - US_LOAD_ACQ(&h->spoken) >= (uint32_t)HL_SAYS) {
        h->dropped++;
        return true;
    }
    char *line = h->say[h->said % HL_SAYS];
    size_t used = 0;
    hl_cat(line, HL_SAY_BYTES - 1u, &used, text);
    line[used] = '\n';
    line[used + 1u] = '\0';
    US_STORE_REL(&h->said, h->said + 1u);
    return true;
}

// The lines main queued put on stdout in order (the writer).
static inline void hl_speak(hl_t *h) {
    while (h->spoken != US_LOAD_ACQ(&h->said)) {
        const char *line = h->say[h->spoken % HL_SAYS];
        uint32_t n = 0;
        while (line[n] != '\0') {
            n++;
        }
        h->speak(h->io_ctx, line, n);
        US_STORE_REL(&h->spoken, h->spoken + 1u);
    }
}

// The dump request looked for (the writer, `room`: hl_room): once HL_POLL_FRAMES of main's frames (`frame_now`) have
// passed since it last looked (at once the first time) while the GE is idle, or HL_POLL_LATE_FRAMES more with it
// drawing; a dump.req there is removed and counted in `asks`, which main sees at its next frame (hl_asked). Whether it
// looked.
static inline bool hl_poll(hl_t *h, bool room) {
    const uint32_t frame = US_LOAD_ACQ(&h->frame_now);
    const uint32_t since = frame - h->polled_at;
    if (h->take == NULL ||
        (h->polls > 0u && (since < (uint32_t)HL_POLL_FRAMES ||
                           (!room && since < (uint32_t)HL_POLL_FRAMES + (uint32_t)HL_POLL_LATE_FRAMES)))) {
        return false;
    }
    h->polled_at = frame;
    h->polls++;
    char req[HL_PATH];
    hl_path(h, req, sizeof req, "dump.req");
    if (h->take(h->io_ctx, req)) {
        US_STORE_REL(&h->asks, h->asks + 1u);
    }
    return true;
}

// Whether the writer found a dump request since main last asked (main, at a frame's end).
static inline bool hl_asked(hl_t *h) {
    const uint32_t asks = US_LOAD_ACQ(&h->asks);
    const bool asked = asks != h->asks_seen;
    h->asks_seen = asks;
    return asked;
}

// A BMP row's bytes: three a pixel, padded to a multiple of four.
static inline uint32_t hl_bmp_stride(uint32_t w) {
    return (w * 3u + 3u) & ~3u;
}

// The BMP header of a w x h picture of 24-bit rows, stored bottom-up (the format's own order).
static inline void hl_bmp_head(uint8_t *out, uint32_t w, uint32_t h) {
    const uint32_t row = hl_bmp_stride(w);
    const uint32_t v[] = {HL_BMP_HEAD + row * h, 0u, HL_BMP_HEAD, 40u, w, h};
    for (size_t i = 0; i < HL_BMP_HEAD; i++) {
        out[i] = 0u;
    }
    out[0] = 'B';
    out[1] = 'M';
    for (uint32_t i = 0; i < 6u; i++) {
        for (uint32_t b = 0; b < 4u; b++) {
            out[2u + 4u * i + b] = (uint8_t)(v[i] >> (8u * b));
        }
    }
    out[26] = 1u;  // planes
    out[28] = 24u; // bits per pixel
    for (uint32_t b = 0; b < 4u; b++) {
        out[34u + b] = (uint8_t)((row * h) >> (8u * b));
    }
}

// One BMP row (blue, green, red per pixel, then the padding zeroed) of `w` pixels of the frame buffer's 8888 words
// (red in the low byte).
static inline void hl_bmp_row(uint8_t *out, const uint32_t *px, uint32_t w) {
    for (size_t i = (size_t)w * 3u; i < hl_bmp_stride(w); i++) {
        out[i] = 0u;
    }
    for (size_t x = 0; x < w; x++) {
        out[x * 3u] = (uint8_t)(px[x] >> 16u);
        out[x * 3u + 1u] = (uint8_t)(px[x] >> 8u);
        out[x * 3u + 2u] = (uint8_t)px[x];
    }
}

// Job `j`'s file written (the writer's errand; main's own once the writer has stopped), the old file removed first when
// fresh: a text appended whole; a picture made from the frame buffer on screen, its BMP header, then its rows
// bottom-up as many at a time as the staging buffer holds, each converted (hl_bmp_row) and appended, until main cuts
// its hold short. Whether every byte was written.
static inline bool hl_job_do(const hl_t *h, hl_job_t *j) {
    if (j->fresh && h->take != NULL) {
        (void)h->take(h->io_ctx, j->path);
    }
    const us_dma_buf_t src = {.ptr = j->src, .bytes = j->room};
    if (j->px == NULL) {
        return us_io_append(j->path, &src, j->bytes);
    }
    uint8_t *buf = j->src;
    const uint32_t stride = hl_bmp_stride(US_VRAM_SCREEN_W);
    const uint32_t rows = j->room / stride;
    hl_bmp_head(buf, US_VRAM_SCREEN_W, US_VRAM_SCREEN_H);
    bool ok = rows > 0u && us_io_append(j->path, &src, HL_BMP_HEAD);
    for (uint32_t y = US_VRAM_SCREEN_H; ok && y > 0u;) {
        if (US_LOAD_ACQ(&j->cut)) {
            return false;
        }
        uint32_t n = 0;
        for (; n < rows && y > 0u; n++) {
            y--;
            hl_bmp_row(buf + (size_t)n * stride, j->px + (size_t)y * US_VRAM_STRIDE_PX, US_VRAM_SCREEN_W);
        }
        ok = us_io_append(j->path, &src, n * stride);
    }
    return ok;
}

// Whether job `k` is free for main to fill (the writer has done the last one handed over).
static inline bool hl_job_free(const hl_t *h, hl_job_kind_t k) {
    return US_LOAD_ACQ(&h->job[k].done) == h->job[k].handed;
}

// Hands job `k` over (main, once it is free): a text's `bytes`, or a picture (its `px` set, `bytes` unused), the old
// file removed first with `fresh`.
static inline void hl_job_hand(hl_t *h, hl_job_kind_t k, uint32_t bytes, bool fresh) {
    hl_job_t *j = &h->job[k];
    j->bytes = bytes;
    j->fresh = fresh;
    j->cut = false;
    US_STORE_REL(&j->handed, j->handed + 1u);
}

// Waits for job `k` to be free (main, HL_DRAIN_US at most): at a session's or the run's end (no session plays), and
// the frame dump's hold, during which the frame buffer the writer reads stays on screen. Whether it is free.
static inline bool hl_job_wait(const hl_t *h, hl_job_kind_t k) {
    for (uint32_t waited = 0; !hl_job_free(h, k) && waited < HL_DRAIN_US; waited += HL_WRITER_POLL_US) {
        us_sys_sleep_us(HL_WRITER_POLL_US);
    }
    return hl_job_free(h, k);
}

// The writer's errands, each a firmware call on its thread: the stdout lines, the dump request when due (not
// `ending`), and each file main handed over (hl_job_do; a picture is made while main holds the frame, not held for the
// GE's idle time: a dump is the owner's ask, and its `dump` row marks the frame held).
static inline void hl_errands(hl_t *h, bool room, bool ending) {
    if (h->speak != NULL) {
        hl_speak(h);
    }
    if (!ending) {
        (void)hl_poll(h, room);
    }
    for (uint32_t k = 0; k < (uint32_t)HL_JOBS; k++) {
        hl_job_t *j = &h->job[k];
        if (US_LOAD_ACQ(&j->handed) == j->done) {
            continue;
        }
        j->failed += hl_job_do(h, j) ? 0u : 1u;
        US_STORE_REL(&j->done, j->done + 1u);
    }
}

// The writer thread's body (hl_writer_start): every HL_WRITER_POLL_US the sampler (told whether there is room to
// write), the errands, and the blocks main hands over appended in order while there is room (hl_write); asked to stop
// (hl_drain), it does the errands left, appends the blocks left and ends.
static inline void hl_writer(void *arg) {
    hl_t *h = arg;
    for (;;) {
        const uint32_t now = (uint32_t)us_sys_time_us();
        const bool room = hl_room(h, now);
        if (h->sample != NULL) {
            h->sample(h->sample_ctx, room);
        }
        hl_errands(h, room, false);
        if (hl_write(h, now, false)) {
            continue;
        }
        if (US_LOAD_ACQ(&h->stop) != 0u) {
            hl_errands(h, true, true);
            while (hl_write(h, now, true)) {
            }
            US_STORE_REL(&h->ended, 1u);
            return;
        }
        us_sys_sleep_us(HL_WRITER_POLL_US);
    }
}

// Starts the writer thread (main, once the program's own threads run).
static inline us_err_t hl_writer_start(hl_t *h) {
    static const us_sys_thread_desc_t DESC = {
        .name = "hl_writer", .priority = HL_WRITER_PRIORITY, .stack_bytes = HL_WRITER_STACK};
    us_sys_thread_t t;
    const us_err_t err = us_sys_thread_start(&DESC, hl_writer, h, &t);
    h->running = err == US_OK;
    return err;
}

// An `io` row for the writer's last append when it made one since the last told (main, after a frame row): its bytes
// and microseconds.
static inline void hl_tell(hl_t *h, uint32_t frame) {
    const uint32_t w = US_LOAD_ACQ(&h->writes);
    if (w == h->told) {
        return;
    }
    h->told = w;
    const uint32_t m[2] = {h->last_bytes, h->last_us};
    hl_event(h, "io", frame, m, 2u);
}

// The writer stopped (main, at the run's end, before anything is given back): the block main fills handed over, the
// writer asked to end once it has appended every block, and waited for, HL_DRAIN_US at most; then main writes alone
// (hl_finish). True when the writer has ended or never ran.
static inline bool hl_drain(hl_t *h) {
    (void)hl_hand(h);
    US_STORE_REL(&h->stop, 1u);
    for (uint32_t waited = 0; h->running && US_LOAD_ACQ(&h->ended) == 0u && waited < HL_DRAIN_US;
         waited += HL_WRITER_POLL_US) {
        us_sys_sleep_us(HL_WRITER_POLL_US);
    }
    return !h->running || US_LOAD_ACQ(&h->ended) != 0u;
}

// The rows left written by main once it writes alone (hl_drain true: the writer has ended or never ran): the blocks
// handed over and not yet appended, then the one main fills; the bytes written. A writer that has not ended keeps its
// blocks (none is written twice) and the rows after them are dropped (counted).
static inline uint32_t hl_finish(hl_t *h) {
    if (h->running && US_LOAD_ACQ(&h->ended) == 0u) {
        h->dropped += h->used > 0u ? 1u : 0u;
        h->used = 0;
        return 0u;
    }
    FILE *f = fopen(h->tele, "a");
    uint32_t n = 0;
    for (; h->freed != h->handed; h->freed++) {
        const uint32_t b = h->freed % HL_BLOCKS;
        n += f != NULL && fwrite(h->buf[b], 1, h->bytes[b], f) == h->bytes[b] ? h->bytes[b] : 0u;
    }
    const uint32_t b = h->handed % HL_BLOCKS;
    n += f != NULL && h->used > 0u && fwrite(h->buf[b], 1, h->used, f) == h->used ? h->used : 0u;
    h->used = 0;
    if (f != NULL) {
        (void)fclose(f);
    }
    h->written += n;
    return n;
}

#endif // US_TEST_HLWRITE_H
