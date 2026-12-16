// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame-counter build's debug channel (us_test_hwlink.h; C-TEST-1) on the host: the pad script's lines (each
// anchor and action, the direct start's root and entry state, and every malformed line refused), the anchors' timing (a
// press held for its frames from the next sample, a release frame before the next press, the standing wait rule firing
// again, one-shots once), the telemetry rows and their writes (the block policy, a full buffer's rows counted, not
// torn), the channel opened on a folder (its pad script read, its telemetry file begun) and the frame dump's BMP header
// and rows; the way a program PSPLink starts ends (psp/linkend.h, shared with the Check 3 program); and the writer's
// errands that keep main's file and link calls out of a session (the dump request, the stdout lines, the files main
// hands over whole) with the watch on main's calls (us_test_iowatch.h; lane PERFIO).

#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

#include "psp/linkend.h"
#include "us_test.h"
#include "us_test_hlwrite.h"
#include "us_test_hwlink.h"
#include "us_test_iowatch.h"

static hl_t s_h;

static void reset(void) {
    us_test_fill(&s_h, 0, sizeof s_h);
    s_h.released = true;
}

static void check_lines(void) {
    reset();
    US_TEST_CHECK(hl_parse(&s_h, "", 1u) && hl_parse(&s_h, "utsusemi-pad/1", 1u) && s_h.presses == 0u);
    US_TEST_CHECK(hl_parse(&s_h, "title 30 CONFIRM", 2u));
    US_TEST_CHECK(hl_parse(&s_h, "session 0 L", 3u));
    US_TEST_CHECK(hl_parse(&s_h, "  wait 2   CONFIRM+R 3", 4u));
    US_TEST_CHECK(hl_parse(&s_h, "op 120 DUMP", 5u) && hl_parse(&s_h, "frame 9000 QUIT", 6u));
    US_TEST_CHECK(hl_parse(&s_h, "title 60 FAULT", 7u) && s_h.press[5].action == HL_DO_FAULT);
    US_TEST_CHECK(!s_h.first_boot && hl_parse(&s_h, " boot  first ", 8u) && s_h.first_boot); // a statement, no press
    US_TEST_CHECK(s_h.presses == 6u);
    const hl_press_t *w = &s_h.press[2];
    US_TEST_CHECK(w->anchor == HL_AT_WAIT && w->n == 2u && w->buttons == (US_PAD_CONFIRM | US_PAD_R) && w->hold == 3u);
    US_TEST_CHECK(w->line == 4u && s_h.press[3].action == HL_DO_DUMP && s_h.press[4].action == HL_DO_QUIT);
    // the seeds: each malformed line is refused and keeps nothing
    static const char *const bad[] = {
        "later 3 CONFIRM",
        "title x CONFIRM",
        "title 3 PUNCH",
        "title 3 CONFIRM+",
        "title 3 CONFIRM 0",
        "title 3 CONFIRM 601",
        "title 3 CONFIRM 2 extra",
        "op 5 DUMP 2",
        "title",
        "title 3",
        "utsusemi-pad/1 x",
        "title 3 FAULT 2",
        "boot",
        "boot second",
        "boot first 1",
    };
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        US_TEST_CHECK(!hl_parse(&s_h, bad[i], 9u));
    }
    US_TEST_CHECK(s_h.presses == 6u);
}

// A `var` line of the variable of kind `kind`, index `i` and value `v` (`tail` after it) into `out`.
static const char *var_into(char *out, size_t room, uint32_t kind, uint32_t i, int64_t v, const char *tail) {
    size_t used = 0;
    out[0] = '\0';
    hl_cat(out, room, &used, "var");
    hl_num(out, room, &used, kind << 28u | i, false);
    hl_cat(out, room, &used, v < 0 ? " -" : " ");
    hl_num(out, room, &used, (uint64_t)(v < 0 ? -v : v), true);
    hl_cat(out, room, &used, tail);
    return out;
}

static const char *var_line(uint32_t kind, uint32_t i, int64_t v) {
    static char line[96];
    return var_into(line, sizeof line, kind, i, v, "");
}

// The direct start's statements: `session <root>` (two words: a statement; with an action it is the anchor) and the
// entry state's `var <word> <value>` lines (a writable variable's operand word, a signed 32-bit value), in order; the
// seeds refused: a second root, a word no store takes (an immediate, a system value, an index past its kind's limit),
// a value beyond 32 bits, a line too short or too long, a var past the table.
static void check_session_lines(void) {
    reset();
    US_TEST_CHECK(!s_h.direct && hl_parse(&s_h, "session 7", 1u) && s_h.direct && s_h.root == 7u && s_h.presses == 0u);
    US_TEST_CHECK(hl_parse(&s_h, "session 0 L", 2u) && s_h.presses == 1u && s_h.press[0].anchor == HL_AT_SESSION);
    US_TEST_CHECK(hl_parse(&s_h, var_line(US_VAL_KIND_GWORK, 3u, -12), 3u));
    US_TEST_CHECK(hl_parse(&s_h, var_line(US_VAL_KIND_LFLAG, US_LIMIT_LFLAG - 1u, 1), 4u));
    US_TEST_CHECK(hl_parse(&s_h, var_line(US_VAL_KIND_REG, US_LIMIT_REGS - 1u, INT32_MAX), 5u));
    US_TEST_CHECK(hl_parse(&s_h, var_line(US_VAL_KIND_LWORK, 0u, INT32_MIN), 6u));
    US_TEST_CHECK(hl_parse(&s_h, var_line(US_VAL_KIND_GFLAG, US_LIMIT_GFLAG - 1u, 0), 7u));
    US_TEST_CHECK(s_h.vars == 5u && s_h.var_words[0] == ((uint32_t)US_VAL_KIND_GWORK << 28u | 3u));
    US_TEST_CHECK(s_h.var_values[0] == -12 && s_h.var_values[2] == INT32_MAX && s_h.var_values[3] == INT32_MIN);
    static const char *const fixed[] = {"session 3",        "session x",       "var", "var 805306368", "var x 1",
                                        "var 805306368 1x", "var 4294967296 1"};
    char bad[16][96];
    size_t n = 0;
    for (; n < sizeof fixed / sizeof fixed[0]; n++) {
        size_t used = 0;
        hl_cat(bad[n], sizeof bad[n], &used, fixed[n]);
    }
    (void)var_into(bad[n++], 96, US_VAL_KIND_IMM, 1u, 1, "");
    (void)var_into(bad[n++], 96, US_VAL_KIND_SYS, 0u, 1, "");
    (void)var_into(bad[n++], 96, US_VAL_KIND_LFLAG, US_LIMIT_LFLAG, 1, "");
    (void)var_into(bad[n++], 96, US_VAL_KIND_GWORK, US_LIMIT_GWORK, 1, "");
    (void)var_into(bad[n++], 96, US_VAL_KIND_REG, US_LIMIT_REGS, 1, "");
    (void)var_into(bad[n++], 96, US_VAL_KIND_LWORK, 0u, (int64_t)INT32_MAX + 1, "");
    (void)var_into(bad[n++], 96, US_VAL_KIND_LWORK, 0u, (int64_t)INT32_MIN - 1, "");
    (void)var_into(bad[n++], 96, US_VAL_KIND_LWORK, 0u, 1, " 2");
    for (size_t i = 0; i < n; i++) {
        US_TEST_CHECK(!hl_parse(&s_h, bad[i], 8u));
    }
    US_TEST_CHECK(s_h.root == 7u && s_h.vars == 5u && s_h.presses == 1u);
    for (uint32_t i = s_h.vars; i < HL_VARS_MAX; i++) {
        US_TEST_CHECK(hl_parse(&s_h, var_line(US_VAL_KIND_LWORK, i, 1), 9u));
    }
    US_TEST_CHECK(!hl_parse(&s_h, var_line(US_VAL_KIND_LWORK, 1u, 1), 10u) && s_h.vars == HL_VARS_MAX);
}

// The skip check's key (`skip <held|first|onoff>`, us_test_skip.h): a statement, no press; the seeds refused: no mode,
// an unknown one, a word more.
static void check_skip_lines(void) {
    reset();
    US_TEST_CHECK(!s_h.skip && hl_parse(&s_h, "skip onoff", 1u) && s_h.skip && s_h.presses == 0u);
    US_TEST_CHECK(!hl_parse(&s_h, "skip", 2u) && !hl_parse(&s_h, "skip sideways", 3u));
    US_TEST_CHECK(s_h.skip_until == 0u && !hl_parse(&s_h, "skip held 2", 4u) && s_h.presses == 0u); // a second key
    reset();
    US_TEST_CHECK(hl_parse(&s_h, "skip held 2154", 1u) && s_h.skip && s_h.skip_until == 2154u); // held until op 2154
    reset();
    US_TEST_CHECK(!hl_parse(&s_h, "skip held x", 1u) && !hl_parse(&s_h, "skip held 1 2", 2u) && !s_h.skip);
}

// Runs frame `n` with the given facts after its sample (the pad hook's call at phase 1, then the frame hook's); the
// sample's scripted buttons.
static uint32_t run_frame(uint32_t n, bool title, bool session, bool waiting, uint32_t ops) {
    const uint32_t sampled = hl_pad(&s_h);
    const hl_facts_t f = {.frame = n, .ops = ops, .title = title, .session = session, .waiting = waiting};
    hl_frame(&s_h, &f);
    return sampled;
}

static void check_anchors(void) {
    reset();
    US_TEST_CHECK(hl_parse(&s_h, "title 2 CONFIRM 2", 1u) && hl_parse(&s_h, "session 0 L", 2u));
    US_TEST_CHECK(hl_parse(&s_h, "op 3 DUMP", 3u) && hl_parse(&s_h, "frame 20 QUIT", 4u));
    uint32_t got[12] = {0};
    for (uint32_t n = 0; n < 4u; n++) { // the title: its third frame presses CONFIRM for two samples
        got[n] = run_frame(n, true, false, false, 0u);
    }
    US_TEST_CHECK(got[0] == 0u && got[1] == 0u && got[2] == 0u && got[3] == US_PAD_CONFIRM);
    // the session starts while CONFIRM is still held: L waits for CONFIRM's release, then a frame without
    got[4] = run_frame(4u, false, true, false, 0u);
    got[5] = run_frame(5u, false, true, false, 1u);
    got[6] = run_frame(6u, false, true, false, 3u);
    got[7] = run_frame(7u, false, true, false, 3u);
    US_TEST_CHECK(got[4] == US_PAD_CONFIRM && got[5] == 0u && got[6] == US_PAD_L && got[7] == 0u);
    US_TEST_CHECK(s_h.dump_due && !s_h.quit_due && s_h.pressed == 2u);
    s_h.dump_due = false;
    for (uint32_t n = 8u; n < 21u; n++) {
        (void)run_frame(n, false, true, false, 3u);
    }
    US_TEST_CHECK(!s_h.dump_due && s_h.quit_due); // the op anchor fired once; the frame anchor at frame 20
    // the rows the presses wrote: the frame each began in, its buttons, its line
    char want[96];
    size_t n = 0;
    hl_cat(want, sizeof want, &n, "press 2 1 1\npress 5 16 2\n");
    US_TEST_CHECK(s_h.used == n && memcmp(s_h.buf, want, n) == 0);
}

// The held reading (`hold <ops> <frames>`, ruling LR-281): once that many ops have run, the standing wait rule fires
// only after that many frames of waiting; before them, at its own count. The seeds refused.
static void check_hold(void) {
    reset();
    US_TEST_CHECK(hl_parse(&s_h, "wait 0 CONFIRM", 1u) && hl_parse(&s_h, "hold 10 5", 2u) && s_h.presses == 1u);
    US_TEST_CHECK(s_h.hold_ops == 10u && s_h.hold_frames == 5u);
    US_TEST_CHECK(!hl_parse(&s_h, "hold 10", 3u) && !hl_parse(&s_h, "hold x 5", 4u) &&
                  !hl_parse(&s_h, "hold 1 2 3", 5u));
    US_TEST_CHECK(!hl_parse(&s_h, "hold 20 5", 6u)); // a second hold
    uint32_t first = 0;
    for (uint32_t n = 0; n < 4u && first == 0u; n++) { // before op 10: the rule fires after a frame of waiting
        first = run_frame(n, false, true, true, 9u) != 0u ? n : 0u;
    }
    US_TEST_CHECK(first == 1u);
    (void)run_frame(4u, false, true, false, 9u); // the press released, the wait over
    uint32_t held = 0;
    for (uint32_t n = 5u; n < 20u && held == 0u; n++) { // from op 10 on: only after five frames of waiting
        held = run_frame(n, false, true, true, 10u) != 0u ? n : 0u;
    }
    US_TEST_CHECK(held == 11u); // waited in frames 5..10 (six: past five), sampled in frame 11
}

static void check_wait_rule(void) {
    reset();
    US_TEST_CHECK(hl_parse(&s_h, "wait 1 CONFIRM", 1u));
    uint32_t presses = 0;
    for (uint32_t n = 0; n < 12u; n++) { // waiting all along: the rule fires in frames 1, 3, ..., 11, each sampled next
        presses += run_frame(n, false, true, true, 0u) != 0u ? 1u : 0u;
    }
    US_TEST_CHECK(presses == 5u && s_h.pressed == 6u); // the sixth begun in frame 11 is sampled in frame 12
    const uint32_t before = s_h.pressed;
    for (uint32_t n = 12u; n < 20u; n++) { // not waiting: nothing more
        (void)run_frame(n, false, true, false, 0u);
    }
    US_TEST_CHECK(s_h.pressed == before);
}

static void check_rows(void) {
    reset();
    hl_row_op(&s_h, 3u, 1234u, "MSG", 1000u, 2500u);
    const hl_frame_row_t r = {.scene_us = 16683u,
                              .frame = 7u,
                              .elapsed = 1u,
                              .ops = 42u,
                              .stalls = 1u,
                              .clip_misses = 2u,
                              .underruns = 0u,
                              .kick = 274u,
                              .vbl = 0u,
                              .done = 120u,
                              .flags = HL_F_SESSION | HL_F_DRAWN,
                              .end_vbl = 0u,
                              .end = 98u,
                              .phase_us = {10u, 20u, 30u, 40u, 50u, 60u},
                              .run_us = {700u, 80u, 90u}};
    hl_row_frame(&s_h, &r);
    // the CPU's line at the fence and the frame's phases and threads after the GE's (lane HITCHGE)
    const char *want =
        "op 3 1234 MSG 1000 2500\nframe 7 1 16683 42 3 1234 1 2 0 274 0 120 5 0 98 10 20 30 40 50 60 700 80 90\n";
    US_TEST_CHECK(s_h.used == strlen(want) && memcmp(s_h.buf[0], want, s_h.used) == 0);
    // the seed: a full block is handed over and the rows go on in the other; while the writer has not yet appended the
    // first, a row that finds no room is dropped whole and counted
    for (uint32_t k = 0; k < 2u * HL_BLOCK / 38u && (s_h.handed == 0u || s_h.used + 40u < HL_BLOCK); k++) {
        hl_row(&s_h, "0123456789012345678901234567890123456");
    }
    const uint32_t used = s_h.used;
    hl_row(&s_h, "0123456789012345678901234567890123456789012345");
    US_TEST_CHECK(s_h.handed == 1u && s_h.bytes[0] > HL_BLOCK - 40u && s_h.bytes[0] <= HL_BLOCK);
    US_TEST_CHECK(s_h.used == used && s_h.dropped == 1u && s_h.buf[1][used - 1u] == '\n');
}

// The channel's writes, its file at `path` begun (hl_open) and the header row handed over: main's frame-end call writes
// nothing to the card or the link (lane CPUFRAME: its writes took main 4 to 18 ms); the writer's step appends what main
// handed over, in order, each append told once in an `io` row; at the run's end, with no writer, main writes the rest.
static void check_writer(const char *path) {
    struct stat st;
    US_TEST_CHECK(stat(path, &st) == 0 && st.st_size == 0 && "main's frame-end call wrote the rows itself");
    US_TEST_CHECK(hl_write(&s_h, 0u, true) && !hl_write(&s_h, 0u, true) && s_h.written == 18u);
    hl_row(&s_h, "end 9");
    US_TEST_CHECK(hl_flush(&s_h, true) == 6u && hl_write(&s_h, 0u, true) && s_h.written == 24u && s_h.writes == 2u);
    hl_tell(&s_h, 7u);
    hl_tell(&s_h, 8u); // told once
    US_TEST_CHECK(hl_drain(&s_h) && hl_finish(&s_h) > 0u && s_h.used == 0u);
    FILE *f = fopen(path, "r");
    char text[64] = {0};
    US_TEST_CHECK(f != NULL);
    if (f != NULL) {
        US_TEST_CHECK(fread(text, 1, sizeof text - 1u, f) > 24u);
        (void)fclose(f);
    }
    const size_t len = strlen(text);
    US_TEST_CHECK(strncmp(text, "utsusemi-hwlink/2\nend 9\nio 7 6 ", 30) == 0 && len > 30u && text[len - 1u] == '\n');
    US_TEST_CHECK(strchr(text + 30, '\n') == text + len - 1u);
}

// Lane CPUFRAME: the writer appends only while the GE is idle (on the PSP the link's USB transfers slowed the GE's
// draws they overlapped): until HL_WRITE_ROOM_US before the vblank of gpu's last idle word (hl_idle), none when less
// was left then; a hand-over main was refused has the oldest block appended at once, counted; the run's end appends the
// rest.
static void check_room(void) {
    char tele[HL_PATH];
    for (size_t i = 0; i < sizeof tele; i++) {
        tele[i] = s_h.tele[i];
    }
    reset();
    for (size_t i = 0; i < sizeof tele; i++) {
        s_h.tele[i] = tele[i];
    }
    hl_row(&s_h, "a");
    US_TEST_CHECK(hl_flush(&s_h, true) == 2u);
    US_TEST_CHECK(!hl_write(&s_h, 1000u, false) && s_h.written == 0u && "appended before any idle word");
    hl_idle(&s_h, 250u, 1000u); // 36 lines (2099 us) left: under the room
    US_TEST_CHECK(!hl_write(&s_h, 1000u, false) && s_h.written == 0u && "appended with no room before the vblank");
    hl_idle(&s_h, 200u, 1000u); // 86 lines (5015 us) left: the room until 3515
    US_TEST_CHECK(!hl_write(&s_h, 3516u, false) && s_h.written == 0u && "appended once the room had passed");
    US_TEST_CHECK(hl_write(&s_h, 3515u, false) && s_h.written == 2u && s_h.forced == 0u);
    hl_row(&s_h, "b");
    US_TEST_CHECK(hl_flush(&s_h, true) == 2u); // waits for room
    hl_row(&s_h, "c");
    US_TEST_CHECK(hl_flush(&s_h, true) == 0u && s_h.refused == 1u); // both blocks taken: refused
    US_TEST_CHECK(hl_write(&s_h, 9000u, false) && s_h.written == 4u && s_h.forced == 1u);
    US_TEST_CHECK(hl_flush(&s_h, true) == 2u && !hl_write(&s_h, 9000u, false) && s_h.written == 4u);
    US_TEST_CHECK(hl_write(&s_h, 9000u, true) && s_h.written == 6u && s_h.forced == 1u);
}

static void check_channel(void) {
    char dir[256];
    const char *tmp = getenv("TMPDIR");
    us_test_join(dir, sizeof dir, tmp != NULL ? tmp : "/tmp", "/us_test_hwlink_XXXXXX");
    US_TEST_CHECK(mkdtemp(dir) != NULL);
    char root[260];
    us_test_join(root, sizeof root, dir, "/");
    char path[300];
    us_test_join(path, sizeof path, root, "pad.txt");
    FILE *f = fopen(path, "w");
    US_TEST_CHECK(f != NULL);
    if (f != NULL) {
        (void)fputs("utsusemi-pad/1\n# the opening\ntitle 30 CONFIRM\nsession 0 L # auto\nwait 0 PUNCH\n", f);
        (void)fclose(f);
    }
    reset();
    hl_open(&s_h, root);
    US_TEST_CHECK(s_h.script && s_h.presses == 2u && s_h.bad_lines == 1u && s_h.tele[0] != '\0');
    US_TEST_CHECK(s_h.press[1].line == 4u && s_h.press[1].buttons == US_PAD_L);
    // the block policy: nothing written before HL_FLUSH_FRAMES frames, then all of it
    uint32_t wrote = 0;
    for (uint32_t n = 1; n < HL_FLUSH_FRAMES; n++) {
        wrote += hl_flush(&s_h, false);
    }
    US_TEST_CHECK(wrote == 0u && hl_flush(&s_h, false) == (uint32_t)strlen("utsusemi-hwlink/2\n"));
    us_test_join(path, sizeof path, root, "hwlink/telemetry.txt");
    check_writer(path);
    check_room();
    (void)remove(path);
    us_test_join(path, sizeof path, root, "hwlink");
    (void)rmdir(path);
    us_test_join(path, sizeof path, root, "pad.txt");
    (void)remove(path);
    (void)rmdir(dir);
}

static void check_bmp(void) {
    uint8_t head[HL_BMP_HEAD];
    hl_bmp_head(head, 480u, 272u);
    const uint32_t size = HL_BMP_HEAD + 480u * 3u * 272u;
    US_TEST_CHECK(head[0] == 'B' && head[1] == 'M' && head[10] == HL_BMP_HEAD && head[14] == 40u);
    US_TEST_CHECK(head[2] == (uint8_t)size && head[3] == (uint8_t)(size >> 8u) && head[4] == (uint8_t)(size >> 16u));
    US_TEST_CHECK(head[18] == (uint8_t)480u && head[19] == (uint8_t)(480u >> 8u) && head[22] == (uint8_t)272u);
    US_TEST_CHECK(head[23] == (uint8_t)(272u >> 8u) && head[26] == 1u && head[28] == 24u && head[30] == 0u);
    // a row of three pixels (red, green, blue; the frame buffer's words hold red in the low byte) padded to 12 bytes
    const uint32_t px[3] = {0xFF0000FFu, 0xFF00FF00u, 0xFFFF0000u};
    uint8_t row[12];
    us_test_fill(row, 0xAA, sizeof row);
    US_TEST_CHECK(hl_bmp_stride(3u) == 12u && hl_bmp_stride(480u) == 1440u);
    hl_bmp_row(row, px, 3u);
    static const uint8_t want[12] = {0, 0, 255, 0, 255, 0, 255, 0, 0, 0, 0, 0};
    US_TEST_CHECK(memcmp(row, want, sizeof want) == 0);
}

// INV-SYS-10, ruling LR-257: a link run (PSPLink's `ld` started it) never exits, which PSPLink would turn into its
// reset: it unloads itself once its threads stopped and none of its module but the caller is left, and parks otherwise
// (a thread that did not stop, one left after sys's sweep, or the kernel unable to tell); only a program started from
// the XMB exits to the system menu.
static void check_link_end(void) {
    US_TEST_CHECK(le_way(true, true, 0u) == LE_UNLOAD);
    US_TEST_CHECK(le_way(true, false, 0u) == LE_PARK && le_way(true, true, 1u) == LE_PARK);
    US_TEST_CHECK(le_way(true, true, UINT32_MAX) == LE_PARK);
    US_TEST_CHECK(le_way(false, true, 0u) == LE_EXIT && le_way(false, false, 3u) == LE_EXIT);
}

// ---- lane PERFIO: main makes no file or link call while a session plays -----------------------------------------

// The writer's file calls in the host test: a file removed when there (`take`), the lines it puts (`speak`).
static struct {
    uint32_t takes;
    char spoken[256];
    uint32_t spoken_len;
} s_io;

static bool take_file(void *ctx, const char *path) {
    (void)ctx;
    s_io.takes++;
    return remove(path) == 0;
}

static void speak_line(void *ctx, const char *text, uint32_t len) {
    (void)ctx;
    for (uint32_t i = 0; i < len && s_io.spoken_len + 1u < sizeof s_io.spoken; i++) {
        s_io.spoken[s_io.spoken_len++] = text[i];
    }
    s_io.spoken[s_io.spoken_len] = '\0';
}

// Makes an empty file at `path`.
static void touch(const char *path) {
    FILE *f = fopen(path, "w");
    US_TEST_CHECK(f != NULL);
    if (f != NULL) {
        (void)fclose(f);
    }
}

// The size of the file at `path`, -1 when there is none.
static long file_size(const char *path) {
    struct stat st;
    return stat(path, &st) == 0 ? (long)st.st_size : -1L;
}

// The dump request (us_test_hlwrite.h hl_poll; spec/tests.toml check.T-HW-PERF dump_poll_frames and
// dump_poll_late_frames): the writer looks at once, then once HL_POLL_FRAMES of main's frames have passed with the GE
// idle, or HL_POLL_LATE_FRAMES more with it drawing; a request found is removed and main sees it once, at its next
// frame. The seeds: a look before its time, a request seen twice, one left on the card.
static void check_poll(const char *root) {
    reset();
    size_t used = 0;
    hl_cat(s_h.dir, sizeof s_h.dir, &used, root);
    char req[HL_PATH];
    hl_path(&s_h, req, sizeof req, "dump.req");
    s_h.take = take_file;
    US_TEST_CHECK(hl_poll(&s_h, false) && !hl_asked(&s_h) && "the first look is at once");
    touch(req);
    uint32_t looked = 0;
    for (uint32_t f = 1; f < HL_POLL_FRAMES; f++) {
        US_STORE_REL(&s_h.frame_now, f);
        looked += hl_poll(&s_h, true) ? 1u : 0u;
    }
    US_TEST_CHECK(looked == 0u && !hl_asked(&s_h) && file_size(req) == 0 && "looked before its time");
    US_STORE_REL(&s_h.frame_now, (uint32_t)HL_POLL_FRAMES);
    US_TEST_CHECK(!hl_poll(&s_h, false) && "looked with the GE drawing before the late bound");
    US_TEST_CHECK(hl_poll(&s_h, true) && file_size(req) < 0 && hl_asked(&s_h) && !hl_asked(&s_h));
    touch(req); // the next request, the GE drawing all along: seen at the late bound, no later
    const uint32_t from = (uint32_t)HL_POLL_FRAMES;
    uint32_t seen = 0;
    for (uint32_t f = from + 1u; f <= from + HL_POLL_FRAMES + HL_POLL_LATE_FRAMES && seen == 0u; f++) {
        US_STORE_REL(&s_h.frame_now, f);
        seen = hl_poll(&s_h, false) && hl_asked(&s_h) ? f : 0u;
    }
    US_TEST_CHECK(seen == from + HL_POLL_FRAMES + HL_POLL_LATE_FRAMES && file_size(req) < 0);
}

// The stdout lines main queues (hl_say): none before the writer runs or once it is asked to stop (main puts them),
// in order between, a full queue's line dropped and counted.
static void check_say(void) {
    reset();
    s_io.spoken_len = 0;
    s_io.spoken[0] = '\0';
    s_h.speak = speak_line;
    US_TEST_CHECK(!hl_say(&s_h, "hwlink: boot 0") && "queued before the writer runs");
    s_h.running = true;
    US_TEST_CHECK(hl_say(&s_h, "hwlink: start 7") && hl_say(&s_h, "hwlink: session 1") && s_io.spoken_len == 0u);
    hl_errands(&s_h, false, false);
    US_TEST_CHECK(strcmp(s_io.spoken, "hwlink: start 7\nhwlink: session 1\n") == 0);
    for (uint32_t i = 0; i < HL_SAYS; i++) {
        US_TEST_CHECK(hl_say(&s_h, "x"));
    }
    US_TEST_CHECK(s_h.dropped == 0u && hl_say(&s_h, "y") && s_h.dropped == 1u);
    s_h.stop = 1u;
    US_TEST_CHECK(!hl_say(&s_h, "hwlink: end 9") && "queued once the writer was asked to stop");
}

// The files main hands over whole (hl_job_hand): appended by the writer's errands, a fresh one replacing the old file,
// the job free again once done; main fills a job only when it is free.
static void check_jobs(const char *root) {
    reset();
    static US_ALIGNED(64) char pic[128];
    static US_ALIGNED(64) char text[64];
    s_h.take = take_file;
    s_h.running = true;
    hl_job_t *p = &s_h.job[HL_JOB_PICTURE];
    hl_job_t *t = &s_h.job[HL_JOB_FLASH];
    p->src = pic;
    p->room = sizeof pic;
    t->src = text;
    t->room = sizeof text;
    us_test_join(p->path, sizeof p->path, root, "dump_9.bmp");
    us_test_join(t->path, sizeof t->path, root, "flash.log");
    FILE *f = fopen(p->path, "w"); // an old picture of the same name
    US_TEST_CHECK(f != NULL);
    if (f != NULL) {
        (void)fputs("an older run's picture, longer than the new one", f);
        (void)fclose(f);
    }
    us_test_fill(pic, 'P', sizeof pic);
    us_test_fill(text, 'T', sizeof text);
    US_TEST_CHECK(hl_job_free(&s_h, HL_JOB_PICTURE) && hl_job_free(&s_h, HL_JOB_FLASH));
    hl_job_hand(&s_h, HL_JOB_PICTURE, 20u, true);
    hl_job_hand(&s_h, HL_JOB_FLASH, 10u, true);
    US_TEST_CHECK(!hl_job_free(&s_h, HL_JOB_PICTURE) && file_size(t->path) < 0 && "main wrote a handed file itself");
    s_io.takes = 0;
    hl_errands(&s_h, false, true);
    US_TEST_CHECK(hl_job_free(&s_h, HL_JOB_PICTURE) && hl_job_free(&s_h, HL_JOB_FLASH) && s_io.takes == 2u);
    US_TEST_CHECK(file_size(p->path) == 20 && file_size(t->path) == 10 && p->failed == 0u && t->failed == 0u);
    hl_job_hand(&s_h, HL_JOB_FLASH, 4u, false); // the recorder's next text: appended
    hl_errands(&s_h, false, true);
    US_TEST_CHECK(file_size(t->path) == 14 && s_io.takes == 2u);
    (void)remove(p->path);
    (void)remove(t->path);
}

// The frame dump's picture (hl_job_do, lane PERFIO, ruling LR-299: no picture buffer of the build's own): made from
// the frame buffer on screen while main holds it there, the BMP header then the rows bottom-up a staging buffer's worth
// at a time, the file equal to the header and every row as hl_bmp_row makes it from that frame; a hold cut short stops
// it at its next rows (the seed: a cut picture is short and reported so).
static void check_picture(const char *root) {
    reset();
    static uint32_t fb[US_VRAM_STRIDE_PX * US_VRAM_SCREEN_H];
    static US_ALIGNED(64) uint8_t rows[4u * 1440u]; // four rows at a time (whole DMA granules)
    static uint8_t want[HL_BMP_HEAD + 1440u * US_VRAM_SCREEN_H];
    static uint8_t got[sizeof want + 1u];
    for (uint32_t i = 0; i < US_VRAM_STRIDE_PX * US_VRAM_SCREEN_H; i++) {
        fb[i] = 0xFF000000u | (i * 2654435761u >> 8u);
    }
    hl_bmp_head(want, US_VRAM_SCREEN_W, US_VRAM_SCREEN_H);
    for (uint32_t y = 0; y < US_VRAM_SCREEN_H; y++) {
        hl_bmp_row(want + HL_BMP_HEAD + (size_t)y * 1440u, fb + (size_t)(US_VRAM_SCREEN_H - 1u - y) * US_VRAM_STRIDE_PX,
                   US_VRAM_SCREEN_W);
    }
    s_h.take = take_file;
    s_h.running = true;
    hl_job_t *j = &s_h.job[HL_JOB_PICTURE];
    j->src = rows;
    j->room = sizeof rows;
    j->px = fb;
    us_test_join(j->path, sizeof j->path, root, "dump_7.bmp");
    touch(j->path); // an older run's of the same name
    hl_job_hand(&s_h, HL_JOB_PICTURE, 0u, true);
    hl_errands(&s_h, false, true);
    US_TEST_CHECK(hl_job_free(&s_h, HL_JOB_PICTURE) && j->failed == 0u);
    FILE *f = fopen(j->path, "rb");
    size_t n = 0;
    if (f != NULL) {
        n = fread(got, 1, sizeof got, f);
        (void)fclose(f);
    }
    US_TEST_CHECK(n == sizeof want && memcmp(got, want, sizeof want) == 0 && "the picture is not the frame shown");
    hl_job_hand(&s_h, HL_JOB_PICTURE, 0u, true);
    j->cut = true; // the hold's bound passed before the writer began
    hl_errands(&s_h, false, true);
    US_TEST_CHECK(hl_job_free(&s_h, HL_JOB_PICTURE) && j->failed == 1u && file_size(j->path) == HL_BMP_HEAD);
    (void)remove(j->path);
}

// The watch (us_test_iowatch.h): main's calls are counted only while a session's window is open, from app's view
// PLAY to the session's end record (or the run's end), by site; the seeds: a call before the session, one on another
// thread, one after the end record while the view is still PLAY, one after the run's end, are each not counted; one
// in the window is, named in the channel's folder with its digits as '#', or by its descriptor.
static void check_watch(void) {
    static iw_t w;
    us_test_fill(&w, 0, sizeof w);
    w.dir = "host0:/run/";
    iw_frame(&w, 3u, false);
    iw_note(&w, true, false, IW_OPEN, "host0:/run/dump.req", NULL); // the title: no session
    iw_frame(&w, 4u, true);
    iw_note(&w, false, true, IW_OPEN, "host0:/run/hwlink/telemetry.txt", NULL); // the writer's
    US_TEST_CHECK(w.calls == 0u && "a call outside a session's window, or another thread's, was counted");
    iw_note(&w, true, true, IW_OPEN, "host0:/run/dump.req", NULL);
    iw_frame(&w, 5u, true);
    iw_note(&w, true, true, IW_OPEN, "host0:/run/hwlink/dump_40.bmp", NULL);
    iw_note(&w, true, true, IW_OPEN, "host0:/run/hwlink/dump_85.bmp", NULL);
    iw_note(&w, true, true, IW_WRITE, NULL, "stdout");
    iw_note(&w, true, true, IW_CLOSE, NULL, NULL);
    iw_note(&w, true, true, IW_READ, "ms0:/PSP/GAME/x/pack.usp", NULL);
    US_TEST_CHECK(w.calls == 6u && w.first == 4u && w.sites == 5u);
    US_TEST_CHECK(strcmp(w.site[0].text, "open dump.req") == 0 && w.site[0].n == 1u);
    US_TEST_CHECK(strcmp(w.site[1].text, "open hwlink/dump_##.bmp") == 0 && w.site[1].n == 2u);
    US_TEST_CHECK(strcmp(w.site[2].text, "write stdout") == 0 && strcmp(w.site[3].text, "close fd") == 0);
    US_TEST_CHECK(strcmp(w.site[4].text, "read -") == 0 && "a file outside the channel is named `-`");
    iw_end(&w, false); // the session's end record: main writes perf.txt while the view is still PLAY
    iw_note(&w, true, true, IW_OPEN, "host0:/run/perf.txt", NULL);
    iw_frame(&w, 9u, true);
    iw_note(&w, true, true, IW_OPEN, "host0:/run/perf.txt", NULL);
    US_TEST_CHECK(w.calls == 6u && "a call after the session's end record was counted");
    iw_frame(&w, 10u, false); // the title; the next session's window opens with it
    iw_frame(&w, 11u, true);
    iw_note(&w, true, true, IW_REMOVE, "host0:/run/dump.req", NULL);
    US_TEST_CHECK(w.calls == 7u && w.sites == 6u);
    iw_end(&w, true); // QUIT: closed for good, the view PLAY or not
    iw_frame(&w, 12u, false);
    iw_frame(&w, 13u, true);
    iw_note(&w, true, true, IW_OPEN, "host0:/run/perf.txt", NULL);
    US_TEST_CHECK(w.calls == 7u && "a call after the run's end was counted");
    w.over = false; // a table full: a call of a new site is counted, the site not kept
    w.ended = false;
    for (uint32_t c = 0; c < (uint32_t)IW_CALLS; c++) {
        iw_note(&w, true, true, (iw_call_t)c, "host0:/run/other.txt", NULL);
    }
    US_TEST_CHECK(w.sites == IW_SITES && w.calls == 7u + IW_CALLS && w.site[IW_SITES - 1u].n == 1u);
}

static void check_errands(void) {
    char dir[256];
    const char *tmp = getenv("TMPDIR");
    us_test_join(dir, sizeof dir, tmp != NULL ? tmp : "/tmp", "/us_test_hlerrands_XXXXXX");
    US_TEST_CHECK(mkdtemp(dir) != NULL);
    char root[260];
    us_test_join(root, sizeof root, dir, "/");
    check_poll(root);
    check_say();
    check_jobs(root);
    check_picture(root);
    check_watch();
    (void)rmdir(dir);
}

int main(void) {
    check_lines();
    check_session_lines();
    check_skip_lines();
    check_hold();
    check_anchors();
    check_wait_rule();
    check_rows();
    check_channel();
    check_bmp();
    check_link_end();
    check_errands();
    return us_test_result("test_hwlink");
}
