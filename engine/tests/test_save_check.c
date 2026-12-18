// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module save, its checks: a record's frame (magic, format version, size, CRC32, flags) and its
// section frames (an older build's layout, a section unknown or missing, frames that do not tile, an id twice), a key
// the package lacks, an owner that reads too little or too much, each refused before any section is applied
// (INV-SYS-8); a pair whose two saves both fail; ICON0's PNG checked against the standards with checksums of the
// test's own; and the misuses that stop the program. Requests and round trips: test_save.c.

#include "diag/diag.h"
#include "save/save_int.h" // ICON0's seal, checked directly
#include "us_test_death.h"
#include "us_test_save.h"

// The quick save setup() leaves on the card: a 28-byte game header, save's own `slot` section (a 12-byte frame: id,
// version, pad, bytes; a 40-byte body: the time and the info), then three sections of 4 values, each a 12-byte frame
// and a 28-byte body (key u64, count u32, 4 x u32).
#define REC_BYTES 200u
#define FRAME_A   80u
#define FRAME_B   120u
#define FRAME_C   160u

static owner_t s_a;
static owner_t s_b;
static owner_t s_c;

static void owners_register(void) {
    ts_register(US_SAVE_GAME, &s_a);
    ts_register(US_SAVE_GAME, &s_b);
    ts_register(US_SAVE_GAME, &s_c);
}

// A fresh card holding one quick save (QA; QB has none) of three sections, read into s_ts.card; then a reboot with
// the same owners ("scene" read at layout version `b_version`) and every count zero.
static void setup(uint16_t b_version) {
    ts_boot(true);
    s_a = ts_owner("position", 4, 1);
    s_b = ts_owner("scene", 4, 2);
    s_c = ts_owner("text", 4, 3);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 1u).err == US_OK);
    US_TEST_CHECK(ts_card_get("QA") && s_ts.card_bytes == REC_BYTES);
    ts_boot(false);
    s_b.version = b_version;
    owners_register();
    ts_counts_zero(&s_a);
    ts_counts_zero(&s_b);
    ts_counts_zero(&s_c);
}

// Loads QA as planted (its first `bytes` bytes) and expects `want`, with no section applied.
static void expect(uint32_t bytes, us_err_t want) {
    US_TEST_CHECK(ts_card_put("QA", bytes));
    const us_save_outcome_t o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == want);
    US_TEST_CHECK(s_a.applies == 0u && s_b.applies == 0u && s_c.applies == 0u);
}

// A frame that fails is refused before any section is read.
static void expect_unread(uint32_t bytes, us_err_t want) {
    expect(bytes, want);
    US_TEST_CHECK(s_a.checks == 0u && s_b.checks == 0u && s_c.checks == 0u);
}

// Whether diag's log holds a line `<what> <err> 0x<raw>` (us_diag_log_text): a refused load names its check, so the
// PSP's diag.txt says which one refused a save (the owner's pass of 2026-12-18 had only the message).
static bool logged(const char *what, us_err_t err, uint32_t raw) {
    static char text[US_BUDGET_DIAG_BYTES];
    char line[160];
    size_t n = 0;
    const char *parts[3] = {" ", what, " "};
    for (uint32_t k = 0; k < 3u; k++) {
        for (const char *c = parts[k]; *c != '\0' && n + 1u < sizeof line; c++) {
            line[n++] = *c;
        }
    }
    for (const char *c = us_err_name(err); *c != '\0' && n + 1u < sizeof line; c++) {
        line[n++] = *c;
    }
    static const char HEX[] = "0123456789abcdef";
    const char head[3] = {' ', '0', 'x'};
    for (uint32_t k = 0; k < 3u; k++) {
        line[n++] = head[k];
    }
    for (int32_t shift = 28; shift >= 0; shift -= 4) {
        line[n++] = HEX[(raw >> (uint32_t)shift) & 0xFu];
    }
    line[n++] = '\n';
    line[n] = '\0';
    (void)us_diag_log_text(text, (uint32_t)sizeof text);
    return strstr(text, line) != NULL;
}

// FNV-1a 32 of `name`: a section's id (spec/formats.toml [save] section_frame).
static uint32_t section_id(const char *name) {
    uint32_t h = 2166136261u;
    for (const char *p = name; *p != '\0'; p++) {
        h = (h ^ (uint8_t)*p) * 16777619u;
    }
    return h;
}

// INV-SYS-8: the record's frame.
static void test_frame(void) {
    setup(1);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_OK && s_a.applies == 1u); // as saved, it loads
    setup(1);
    s_ts.card[50] ^= 0x10u; // a bit of a section's body: the CRC32 fails
    expect_unread(REC_BYTES, US_E_SAVE_CORRUPT);
    setup(1);
    s_ts.card[0] = 'X';
    ts_card_reseal(REC_BYTES);
    expect_unread(REC_BYTES, US_E_SAVE_CORRUPT);
    setup(1);
    s_ts.card[4] = 2; // a record of another format version: refused although its CRC32 holds
    ts_card_reseal(REC_BYTES);
    expect_unread(REC_BYTES, US_E_SAVE_REVISION);
    US_TEST_CHECK(logged("save: record frame refused", US_E_SAVE_REVISION, 2u << 16u) && "its version and flags");
    setup(1);
    s_ts.card[6] = 1; // a flag this build does not know
    ts_card_reseal(REC_BYTES);
    expect_unread(REC_BYTES, US_E_SAVE_REVISION);
    setup(1);
    expect_unread(REC_BYTES - 1u, US_E_SAVE_CORRUPT); // fewer bytes than its size says
    setup(1);
    expect_unread(20, US_E_SAVE_CORRUPT); // less than a header
    setup(1);
    ts_put_le32(s_ts.card + 12, 20); // a size below its header
    ts_card_reseal(20);
    expect_unread(REC_BYTES, US_E_SAVE_CORRUPT);
    setup(1);
    for (uint32_t i = REC_BYTES; i < REC_BYTES + 64u; i++) {
        s_ts.card[i] = 0xEEu; // the utility delivers more than the record: its size says where it ends
    }
    US_TEST_CHECK(ts_card_put("QA", REC_BYTES + 64u));
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_OK && s_c.applies == 1u);
}

// INV-SYS-8, the system record's frame (ruling LR-16): it carries its own size, so a load reads it by that, whatever
// length the utility reports: fewer bytes than it says are a torn record, more are ignored.
static void test_system_size(void) {
    ts_boot(true);
    s_a = ts_owner("flags", 4, 7);
    ts_register(US_SAVE_SYSTEM, &s_a);
    const us_save_outcome_t o = ts_run(US_SAVE_SYSTEM_SAVE, 0);
    US_TEST_CHECK(o.err == US_OK && ts_card_get(o.slot));
    const uint32_t bytes = s_ts.card_bytes;
    US_TEST_CHECK(ts_le32(s_ts.card + 12) == bytes); // the size after the CRC field
    US_TEST_CHECK(ts_card_put(o.slot, bytes - 1u));
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_CORRUPT && s_a.applies == 0u);
    for (uint32_t i = bytes; i < bytes + 64u; i++) {
        s_ts.card[i] = 0xEEu;
    }
    US_TEST_CHECK(ts_card_put(o.slot, bytes + 64u));
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_OK && s_a.applies == 1u);
}

// INV-SYS-8: the section frames, read before any section is.
static void test_sections(void) {
    setup(2); // the build reads another layout of "scene": an older build's section
    expect_unread(REC_BYTES, US_E_SAVE_REVISION);
    US_TEST_CHECK(logged("save: section refused", US_E_SAVE_REVISION, section_id("scene")) &&
                  logged("save: section layout", US_E_SAVE_REVISION, 1u) && "the refused section and its layout");
    ts_boot(false); // a build without "text": the record holds a section it does not know
    s_a = ts_owner("position", 0, 0);
    s_b = ts_owner("scene", 0, 0);
    ts_register(US_SAVE_GAME, &s_a);
    ts_register(US_SAVE_GAME, &s_b);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_E_SAVE_REVISION);
    US_TEST_CHECK(s_a.checks == 0u && s_b.checks == 0u);
    ts_boot(false); // a build with a fourth section the record lacks
    owner_t d = ts_owner("audio", 0, 0);
    owners_register();
    ts_register(US_SAVE_GAME, &d);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_E_SAVE_REVISION);
    US_TEST_CHECK(s_a.checks == 0u && d.checks == 0u);
    setup(1);
    ts_put_le32(s_ts.card + FRAME_C + 8u, 29); // the last section claims a byte past the record
    ts_card_reseal(REC_BYTES);
    expect_unread(REC_BYTES, US_E_SAVE_CORRUPT);
    setup(1);
    ts_put_le32(s_ts.card + FRAME_C + 8u, 27); // a byte left over after the last frame
    ts_card_reseal(REC_BYTES);
    expect_unread(REC_BYTES, US_E_SAVE_CORRUPT);
    setup(1);
    s_ts.card[FRAME_A + 6u] = 1; // a frame's pad
    ts_card_reseal(REC_BYTES);
    expect_unread(REC_BYTES, US_E_SAVE_CORRUPT);
    setup(1);
    for (uint32_t i = 0; i < 4u; i++) {
        s_ts.card[FRAME_B + i] = s_ts.card[FRAME_A + i]; // "position" twice
    }
    ts_card_reseal(REC_BYTES);
    expect_unread(REC_BYTES, US_E_SAVE_CORRUPT);
}

// A section whose owner reads older layouts too (`oldest`, ruling LR-286 (c): the config's layout 2 read by the build
// of layout 3): a record holding such a layout is read and applied, its owner told which layout it reads
// (us_save_read_version), the other owners theirs; one older than the owner's oldest is still refused before any
// section is read (INV-SYS-8).
static void test_section_migration(void) {
    setup(1);
    ts_boot(false);
    s_b.version = 3;
    s_b.oldest = 1;
    owners_register();
    const us_save_outcome_t o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && s_b.applies == 1u && s_b.read_version == 1u && s_a.read_version == 1u &&
                  "an older layout the owner takes is read");
    ts_boot(false);
    s_b.version = 3;
    s_b.oldest = 2;
    owners_register();
    ts_counts_zero(&s_a);
    ts_counts_zero(&s_b);
    ts_counts_zero(&s_c);
    expect(REC_BYTES, US_E_SAVE_REVISION);
    US_TEST_CHECK(s_a.checks == 0u && "refused before any section is read");
}

// INV-SYS-8: every section is checked before any is applied.
static void test_section_checks(void) {
    setup(1);
    s_ts.package[2] = 0x2002u; // a package of another revision: "scene"'s key is gone
    expect(REC_BYTES, US_E_SAVE_REVISION);
    US_TEST_CHECK(s_a.checks == 1u && s_b.checks == 1u && s_c.checks == 0u);
    setup(1);
    s_b.over_bytes = 1; // an owner that reads past its section
    expect(REC_BYTES, US_E_SAVE_CORRUPT);
    US_TEST_CHECK(s_b.checks == 1u && s_c.checks == 0u);
    ts_boot(true); // an owner that leaves bytes of its section unread
    s_a = ts_owner("position", 4, 1);
    s_b = ts_owner("scene", 4, 2);
    s_c = ts_owner("text", 4, 3);
    s_c.pad_bytes = 2;
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 1u).err == US_OK);
    ts_counts_zero(&s_a);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_E_SAVE_CORRUPT && s_a.checks == 1u && s_a.applies == 0u);
}

// A pair's load when its saves fail: one failed read leaves the other loadable; none valid gives the first of
// REVISION, CORRUPT, FAILED, NO_DATA.
static void test_pair_errors(void) {
    setup(1);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_OK);  // QB has none
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 2u).err == US_OK); // QB
    us_dlg_host_result((int32_t)0x80110301u);                   // reading QA fails
    us_save_outcome_t o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QB") == 0);
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_E_SAVE_NO_DATA);
    us_dlg_host_result((int32_t)0x80110301u);
    o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_E_SAVE_FAILED); // QA failed, QB none
    setup(1);
    s_ts.card[4] = 2;
    ts_card_reseal(REC_BYTES);
    US_TEST_CHECK(ts_card_put("QA", REC_BYTES));
    s_ts.card[4] = 1;
    s_ts.card[40] ^= 1u;
    US_TEST_CHECK(ts_card_put("QB", REC_BYTES));
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_E_SAVE_REVISION); // QA another version, QB torn
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_NO_DATA);
    US_TEST_CHECK(ts_card_put("SYSA", REC_BYTES)); // a game record where the system record belongs
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_CORRUPT);
}

static uint32_t be32(const uint8_t *p) {
    return (uint32_t)p[0] << 24u | (uint32_t)p[1] << 16u | (uint32_t)p[2] << 8u | (uint32_t)p[3];
}

// Adler-32 (RFC 1950), the test's own.
static uint32_t adler(const uint8_t *p, uint32_t n) {
    uint32_t a = 1;
    uint32_t b = 0;
    for (uint32_t i = 0; i < n; i++) {
        a = (a + p[i]) % 65521u;
        b = (b + a) % 65521u;
    }
    return b << 16u | a;
}

// A PNG chunk at `at` of type `type` and body length `body`, its CRC-32 over type and body.
static bool chunk_ok(const uint8_t *png, uint32_t at, const char *type, uint32_t body) {
    return be32(png + at) == body && memcmp(png + at + 4, type, 4) == 0 &&
           be32(png + at + 8 + body) == us_base_crc32(0, png + at + 4, 4 + body);
}

// ICON0: a PNG of US_SAVE_ICON_W x US_SAVE_ICON_H RGB pixels in one stored deflate block, the rows as filled.
static void test_icon(void) {
    const uint8_t word[] = {'W', 'i', 'k', 'i', 'p', 'e', 'd', 'i', 'a'};
    US_TEST_CHECK(adler(word, sizeof word) == 0x11E60398u); // RFC 1950's checksum's known value
    ts_boot(true);
    for (uint32_t y = 0; y < US_SAVE_ICON_H; y++) {
        uint8_t *row = us_save_icon_row(y);
        for (uint32_t x = 0; x < US_SAVE_ICON_W * 3u; x++) {
            row[x] = (uint8_t)(x * 7u + y * 13u);
        }
    }
    const uint8_t *png = us_save_icon_seal();
    static const uint8_t SIG[8] = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1A, '\n'};
    US_TEST_CHECK(memcmp(png, SIG, 8) == 0);
    US_TEST_CHECK(chunk_ok(png, 8, "IHDR", 13) && be32(png + 16) == US_SAVE_ICON_W && be32(png + 20) == US_SAVE_ICON_H);
    US_TEST_CHECK(png[24] == 8 && png[25] == 2 && png[26] == 0 && png[27] == 0 && png[28] == 0);
    const uint32_t row_bytes = 1u + US_SAVE_ICON_W * 3u;
    const uint32_t raw = row_bytes * US_SAVE_ICON_H;
    US_TEST_CHECK(chunk_ok(png, 33, "IDAT", 2u + 5u + raw + 4u));
    US_TEST_CHECK(png[41] == 0x78 && (png[41] * 256u + png[42]) % 31u == 0u && (png[42] & 0x20u) == 0u);
    US_TEST_CHECK(png[43] == 0x01 && ((uint32_t)png[44] | (uint32_t)png[45] << 8u) == raw);
    US_TEST_CHECK(((uint32_t)png[46] | (uint32_t)png[47] << 8u) == (~raw & 0xFFFFu));
    bool rows = true;
    for (uint32_t y = 0; y < US_SAVE_ICON_H; y++) {
        const uint32_t at = 48u + y * row_bytes;
        const uint8_t *row = png + at;
        rows = rows && row[0] == 0u;
        for (uint32_t x = 0; x < US_SAVE_ICON_W * 3u; x++) {
            rows = rows && row[1 + x] == (uint8_t)(x * 7u + y * 13u);
        }
    }
    US_TEST_CHECK(rows);
    US_TEST_CHECK(be32(png + 48 + raw) == adler(png + 48, raw));
    US_TEST_CHECK(chunk_ok(png, 33 + 12 + 2 + 5 + raw + 4, "IEND", 0));
    US_TEST_CHECK(33u + 12u + 2u + 5u + raw + 4u + 12u == US_BUDGET_SAVE_ICON0_BYTES);
    US_TEST_CHECK(be32(png + 33 + 12 + 2 + 5 + raw + 4 + 8) == 0xAE426082u); // IEND's well-known CRC
}

static void start_twice(void) {
    ts_boot(true);
    us_save_start(US_SAVE_QUICK_LOAD, NULL);
    us_save_start(US_SAVE_QUICK_LOAD, NULL);
}

static void update_idle(void) {
    ts_boot(true);
    us_save_outcome_t o;
    (void)us_save_update(&o);
}

static void save_without_meta(void) {
    ts_boot(true);
    us_save_start(US_SAVE_QUICK_SAVE, NULL);
}

static void load_with_meta(void) {
    ts_boot(true);
    us_save_start(US_SAVE_QUICK_LOAD, &TS_META);
}

// Only the safe point's save of the system record plays on (system.md section 1): a quick save the player waits for
// asked to run in the background.
static void quick_save_background(void) {
    ts_boot(true);
    us_save_meta_t meta = TS_META;
    meta.background = true;
    us_save_start(US_SAVE_QUICK_SAVE, &meta);
}

static void name_twice(void) {
    ts_boot(true);
    s_a = ts_owner("scene", 0, 0);
    s_b = ts_owner("scene", 0, 0);
    ts_register(US_SAVE_GAME, &s_a);
    ts_register(US_SAVE_GAME, &s_b);
}

static void too_many_sections(void) {
    static const char *const NAMES[] = {"a", "b", "c", "d", "e", "f", "g", "h"};
    static owner_t many[8];
    ts_boot(true);
    for (uint32_t i = 0; i < 8u; i++) {
        many[i] = ts_owner(NAMES[i], 0, 0);
        ts_register(US_SAVE_SYSTEM, &many[i]);
    }
}

static void no_name(void) {
    ts_boot(true);
    s_a = ts_owner("", 0, 0);
    ts_register(US_SAVE_GAME, &s_a);
}

static void icon_row_past(void) {
    ts_boot(true);
    (void)us_save_icon_row(US_SAVE_ICON_H);
}

static void icon_row_running(void) {
    ts_boot(true);
    us_save_start(US_SAVE_QUICK_LOAD, NULL);
    (void)us_save_icon_row(0);
}

static void last_choice_running(void) {
    ts_boot(true);
    us_save_start(US_SAVE_QUICK_LOAD, NULL);
    (void)us_save_last_choice_take(0);
}

// While the system record's save at a safe point writes, the session plays on (system.md section 1): a CHOICE takes
// the last choice and the in-game menu fills ICON0, neither buffer the system record's.
static void last_choice_system_running(void) {
    ts_boot(true);
    s_a = ts_owner("position", 2, 1);
    ts_register(US_SAVE_GAME, &s_a);
    us_save_start(US_SAVE_SYSTEM_SAVE, &TS_META);
    (void)us_save_icon_row(0);
    US_ASSERT(us_save_last_choice_take(0) == US_OK);
    us_save_outcome_t o = {.err = US_E_ASSERT};
    for (uint32_t n = 0; us_save_update(&o) && n < 1000u; n++) {
    }
    US_ASSERT(o.err == US_OK && ts_run(US_SAVE_CHOICE_LOAD, 0).err == US_OK);
}

// An owner whose apply fails on bytes its check passed: the session would be half restored.
static void apply_fails(void) {
    ts_boot(true);
    s_a = ts_owner("position", 2, 1);
    s_a.fail_apply = true;
    ts_register(US_SAVE_GAME, &s_a);
    (void)us_save_last_choice_take(0);
    (void)ts_run(US_SAVE_CHOICE_LOAD, 0);
}

static void expect_assert(void (*fn)(void), const char *file) {
    const us_test_death_t d = us_test_death(fn, true, false);
    US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, file) == 0 && !d.returned);
}

static void test_misuse(void) {
    expect_assert(start_twice, "save.c");
    expect_assert(update_idle, "save.c");
    expect_assert(save_without_meta, "save.c");
    expect_assert(load_with_meta, "save.c");
    expect_assert(quick_save_background, "save.c");
    expect_assert(name_twice, "save_record.c");
    expect_assert(too_many_sections, "save_record.c");
    expect_assert(no_name, "save_record.c");
    expect_assert(icon_row_past, "save_icon.c");
    expect_assert(icon_row_running, "save.c");
    expect_assert(last_choice_running, "save.c");
    expect_assert(apply_fails, "save_record.c");
    const us_test_death_t d = us_test_death(last_choice_system_running, true, false);
    US_TEST_CHECK(d.hook_calls == 0 && d.returned); // allowed: no assertion stops it
}

int main(void) {
    static uint8_t diag_region[US_BUDGET_DIAG_BYTES + 4096u];
    us_mem_arena_t d;
    us_mem_arena_init(&d, diag_region, sizeof diag_region);
    US_TEST_CHECK(us_diag_init(&d, "/dev/null") == US_OK); // the refusals' lines (logged)
    us_diag_thread_add(US_DIAG_MAIN, us_sys_thread_self());
    test_frame();
    test_system_size();
    test_sections();
    test_section_checks();
    test_section_migration();
    test_pair_errors();
    test_icon();
    test_misuse();
    return us_test_result("test_save_check");
}
