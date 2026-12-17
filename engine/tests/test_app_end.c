// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of app's end record (system.md section 6; C-TEST-1; synthetic data only, G-DATA-1): every way a session
// or the program ends gives one record, to the end hook and to us_app_end, saying why (END, the root level's return,
// the in-game menu's title, HOME's quit, a fatal error with its error), where (the session's root, its last op's unit
// and word, that unit's file) and when (the scene time); the session's start and end go to diag's log; and the
// product's line reaches the end file through diag's watchdog thread before the exit path lets HOME's quit end the
// program (C-THR-3: main writes no file); the product's New game starts the header's entry, and a header whose entry
// names no unit is refused at boot (ruling LR-134); on the product's path a scenario with text passes a choice with
// auto mode on and Confirm, and a menu with no button offered waits for back (ruling LR-135); the frame-counter build's
// pad script of the opening (us_test_hwlink.h HL_OPENING_RULES, through the build's own wait predicate and anchors)
// answers a choice with its top option (the owner's rule, ruling LR-153), and without its wait rule nothing does; the
// build's direct start (`session <root>`, ruling LR-199) runs the same session as New game, op for op and time for
// time, with ui's title never shown, and stores its `var` lines after the start and before the first step (without them
// the scenario's menu waits), the session hook asked once the session's end and its save are done. Each scenario boots
// in a child process of its own (us_test_app.h).

#include <string.h>

#include "ui/ui_int.h"
#include "us_test_app.h"
#include "us_test_hwlink.h"
#include "us_test_text.h"

static char s_dir[256];
static char s_end_file[300];
static char s_file_text[4096];

// The end file's text ("" when there is none).
static const char *end_file(void) {
    s_file_text[0] = '\0';
    FILE *f = fopen(s_end_file, "rb");
    if (f == NULL) {
        return s_file_text;
    }
    const size_t n = fread(s_file_text, 1, sizeof s_file_text - 1u, f);
    s_file_text[n] = '\0';
    (void)fclose(f);
    return s_file_text;
}

static bool reason_is(const us_diag_end_t *e, const char *reason) {
    return e->reason != NULL && strcmp(e->reason, reason) == 0;
}

// One frame with `buttons` held, then one with none (a press, as ui takes it).
static void press(uint32_t buttons) {
    s_h.held = buttons;
    (void)frame();
    s_h.held = 0;
    (void)frame();
}

static bool written(void) {
    return us_diag_end_written();
}

// A session that runs to END: the record says END, its root, the END's unit and word and the unit's file (the test
// package's file hash is 0), its scene time; diag's log holds the start and the end; the end file gets the line.
static void check_end(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0); // word 3
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.end_path = s_end_file;
    US_TEST_CHECK(boot(true) == US_OK);
    (void)frames_until(never, 400); // the session, then no further one: the test EBOOT quits
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(s_h.end_calls == 1u && reason_is(e, "END") && reason_is(&s_h.end_rec, "END"));
    US_TEST_CHECK(e->err == US_OK && e->session == 1u && e->root == 0u && e->unit == 0u && e->word == 3u);
    US_TEST_CHECK(e->file == 0u && e->scene_us >= 100000u && e->suspends == 0u);
    char log[2048];
    (void)us_diag_log_text(log, sizeof log);
    US_TEST_CHECK(strstr(log, " main app: session start US_OK 0x00000000\n") != NULL);
    US_TEST_CHECK(strstr(log, " main app: session end US_OK 0x00000001\n") != NULL); // END is reason 1
    for (uint32_t n = 0; n < 2000u && !us_diag_end_written(); n++) {
        (void)usleep(100); // the watchdog thread's turn
    }
    const char *t = end_file();
    static const char WANT[] =
        "end=END error=US_OK raw=0x00000000 session=1 root=0 unit=0 file=0000000000000000 word=3 ";
    US_TEST_CHECK(strncmp(t, WANT, sizeof WANT - 1u) == 0);
    US_TEST_CHECK(t[0] != '\0' && strchr(t, '\n') == t + strlen(t) - 1u); // one line
}

// A root level that returns: the record says `return`, at the RET's word.
static void check_return(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_RET, NULL, 0); // word 3
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(true) == US_OK);
    (void)frames_until(never, 400);
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(s_h.end_calls == 1u && reason_is(e, "return") && e->unit == 0u && e->word == 3u);
}

// A fatal error: the record says `fatal` with the error the stop hook got; no op ended, so no unit.
static void check_fatal(void) {
    s_words = 0;
    emit(0xEEu, NULL, 0); // no such op
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(true) == US_OK);
    (void)frames_until(never, 200);
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(s_h.stops == 1u && s_h.end_calls == 1u && reason_is(e, "fatal") && e->err == s_h.stop_err);
    US_TEST_CHECK(e->err != US_OK && e->session == 1u && e->root == 0u && e->unit == UINT32_MAX);
}

// HOME's quit in a session: the record says HOME; the exit path ends only once the watchdog thread has appended the
// line to the end file.
static void check_home(void) {
    s_words = 0;
    OP(US_OP_WAIT, 5000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.end_path = s_end_file;
    US_TEST_CHECK(boot(true) == US_OK);
    (void)frames_until(in_play, 200);
    (void)frames_until(never, 10);
    us_sys_host_raise(US_SYS_HOST_EXIT);
    uint32_t n = 0;
    while (n < 600u && frame() == US_APP_CONTINUE) {
        n++;
        (void)usleep(1000); // the watchdog thread's turn: the host's frames are not paced, and a busy Mac may not
                            // run it within 600 of them
    }
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(n < 600u && s_h.end_calls == 1u && reason_is(e, "HOME") && e->session == 1u && e->root == 0u);
    US_TEST_CHECK(us_diag_end_written() && strncmp(end_file(), "end=HOME error=US_OK ", 21) == 0);
}

// The in-game menu's title (START, the button before the last, Confirm): the record says `title`.
static void check_title(void) {
    s_words = 0;
    OP(US_OP_WAIT, 5000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    press(US_PAD_START);
    press(US_PAD_UP); // from the first button round to the last (exit), then the title before it
    press(US_PAD_UP);
    press(US_PAD_CONFIRM);
    press(US_PAD_LEFT); // the question (ruling LR-286 (a)): from No to Yes
    press(US_PAD_CONFIRM);
    (void)frames_until(never, 600);
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(s_h.end_calls == 1u && reason_is(e, "title") && e->session == 1u && e->root == 0u);
}

// The in-game menu's exit (ruling LR-261: the copy's last button): the game ends as HOME's quit ends it, the record
// says `exit`.
static void check_menu_exit(void) {
    s_words = 0;
    OP(US_OP_WAIT, 5000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    press(US_PAD_START);
    press(US_PAD_UP); // from the first button round to the last: exit
    press(US_PAD_CONFIRM);
    press(US_PAD_LEFT); // the question (ruling LR-286 (a)): from No to Yes
    press(US_PAD_CONFIRM);
    uint32_t n = 0;
    while (n < 600u && frame() == US_APP_CONTINUE) {
        n++;
    }
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(n < 600u && reason_is(e, "exit") && e->session == 1u && "the menu's exit ends the game");
}

// The end file is diag's to write: with none given, nothing waits for it and nothing is written.
static void check_no_file(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(true) == US_OK);
    (void)frames_until(never, 400);
    US_TEST_CHECK(reason_is(us_app_end(), "END") && written() && end_file()[0] == '\0');
}

static bool in_title(void) {
    return us_app_view().state == US_APP_TITLE && us_ui_screen() == US_UI_SCREEN_TITLE;
}

static bool ended(void) {
    return us_app_end()->reason != NULL;
}

// The product's path to a session (ruling LR-134): app booted as the product (no test mode, no hook), ui's title, its
// New game confirmed on pad's own sample: the session starts at the header's entry, not at the first unit. The package
// has two units; the entry is the second, whose run is told from the first's by its own END.
static void check_new_game_entry(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    s_words_b = 0;
    s_code_b[s_words_b++] = (uint32_t)US_OP_WAIT | 2u << 8u;
    s_code_b[s_words_b++] = 200;
    s_code_b[s_words_b++] = 0;
    s_code_b[s_words_b++] = (uint32_t)US_OP_END; // word 3
    s_entry = 1;
    US_TEST_CHECK(package());
    s_h.product = true;
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(in_title, 300);
    US_TEST_CHECK(in_title());
    us_pad_host_set(US_PAD_CONFIRM, 128, 128); // New game: the title's first button
    (void)frame();
    us_pad_host_set(0, 128, 128);
    (void)frame();
    US_TEST_CHECK(us_app_view().state == US_APP_PLAY);
    US_TEST_CHECK(us_app_self()->root == 1u); // the entry, not the first unit
    (void)frames_until(ended, 600);
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(reason_is(e, "END"));
    US_TEST_CHECK(e->root == 1u && e->unit == 1u && e->word == 3u && e->file == 1u);
}

// The entry unit of the product's scenario with text: the window shown, a CHOICE of two option pages, the window shown
// again, a MENU whose two buttons wait for global flags no session has set (only back is offered), a WAIT, END; its
// block holds the two pages (one glyph record each) after the code, each section 64-byte aligned ([unit.block]).
static uint8_t s_scenario[1024];
static uint8_t s_font_table[FONT_GLYPHS * sizeof(us_font_glyph_t)];
static uint8_t s_font_page[PAGE_ASSET_BYTES];
static uint8_t s_menu[16u + 2u * 16u];

static uint32_t scenario_block(void) {
    static const uint32_t window[6] = {20, 1, 1, 0, 0, 0};
    static const uint32_t choice[16] = {0x30000000u, 0, 0, 0, 0, 0, 0, 0, 50, 0, 0, 0, 0, 2, 0, 1}; // into lwork 0
    uint32_t code[64];
    uint32_t n = 0;
    code[n++] = (uint32_t)US_OP_WINDOW_SHOW | 6u << 8u;
    for (uint32_t i = 0; i < 6u; i++) {
        code[n++] = window[i];
    }
    code[n++] = (uint32_t)US_OP_CHOICE | 16u << 8u;
    for (uint32_t i = 0; i < 16u; i++) {
        code[n++] = choice[i];
    }
    code[n++] = (uint32_t)US_OP_WINDOW_SHOW | 6u << 8u;
    for (uint32_t i = 0; i < 6u; i++) {
        code[n++] = window[i];
    }
    code[n++] = (uint32_t)US_OP_MENU | 2u << 8u;
    code[n++] = US_PACK_ID(US_ASSET_CLASS_UI, 1u); // after the interface layout (formats.toml [ui.layout])
    code[n++] = 0x30000001u;                       // into lwork 1
    code[n++] = (uint32_t)US_OP_WAIT | 2u << 8u;
    code[n++] = 100;
    code[n++] = 0;
    code[n++] = (uint32_t)US_OP_END;
    us_test_fill(s_scenario, 0, sizeof s_scenario);
    us_test_put32(s_scenario + 0, n);  // code_words
    us_test_put32(s_scenario + 8, 2);  // pages
    us_test_put32(s_scenario + 12, 2); // glyphs
    for (uint32_t i = 0; i < n; i++) {
        us_test_put32(s_scenario + 64u + (size_t)4u * i, code[i]);
    }
    uint32_t at = (64u + 4u * n + 63u) / 64u * 64u;
    for (uint32_t i = 0; i < 2u; i++, at += 16u) { // [text.page]: first glyph, glyphs, style, plate none
        us_test_put32(s_scenario + at, i);
        us_test_put16(s_scenario + at + 4u, 1);
        s_scenario[at + 6u] = US_UI_STYLE_CHOICE;
        s_scenario[at + 7u] = 0xFF;
    }
    at = (at + 63u) / 64u * 64u;
    for (uint32_t i = 0; i < 2u; i++, at += 8u) { // [text.glyph]: glyph id, x, y
        us_test_put16(s_scenario + at, 1u + i);
        us_test_put16(s_scenario + at + 2u, 4);
        us_test_put16(s_scenario + at + 4u, 14);
    }
    return (at + 63u) / 64u * 64u;
}

// The package's font (a glyph table and one atlas page, us_test_text.h) and the menu ([asset.menu]: two buttons, each
// enabled by a global flag, 1 and 2).
static void scenario_assets(void) {
    for (uint32_t i = 0; i < FONT_GLYPHS; i++) {
        const us_font_glyph_t g = font_glyph_on(i, 1);
        write_font_glyph(s_font_table + (size_t)i * sizeof(us_font_glyph_t), &g);
    }
    write_page_header(s_font_page, 2, TILE_OFFSET);
    us_test_fill(s_menu, 0, sizeof s_menu);
    us_test_put16(s_menu, 2);
    for (uint32_t i = 0; i < 2u; i++) {
        us_test_put32(s_menu + 16u + (size_t)16u * i, 100u + i); // its label's text id
        us_test_put16(s_menu + 16u + (size_t)16u * i + 4u, 1u + i);
    }
}

static bool menu_up(void) {
    return us_ui_script_state()->count > 0u;
}

// The scenario's package: the entry runs the scenario with text (unit 1), with its font and its menu.
static void scenario_package(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    s_words_b = 0;
    s_block_b_raw_bytes = scenario_block();
    s_block_b_raw = s_scenario;
    scenario_assets();
    static const us_test_asset_t font[2] = {{s_font_table, sizeof s_font_table, 0},
                                            {s_font_page, sizeof s_font_page, 0}};
    static const uint8_t layout[sizeof(us_ui_layout_t)] = {0}; // the interface layout of no pieces: ui's asset 0
    static const us_test_asset_t ui[2] = {{layout, sizeof layout, 0}, {s_menu, sizeof s_menu, 0}};
    s_font_assets = font;
    s_font_count = 2;
    s_ui_assets = ui;
    s_ui_count = 2;
    s_entry = 1;
    US_TEST_CHECK(package());
}

// The title's extra chapter (ruling LR-210, the JP copy's title): a package naming an extra root and its global flag
// offers a title button after Load once that flag is set; it starts a session at that root, which runs from its first
// op to its END. Without the flag the title has no such button: the same presses reach Config, no session starts.
static bool extra_session(bool flag) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    s_words_b = 0;
    s_code_b[s_words_b++] = (uint32_t)US_OP_WAIT | 2u << 8u;
    s_code_b[s_words_b++] = 200;
    s_code_b[s_words_b++] = 0;
    s_code_b[s_words_b++] = (uint32_t)US_OP_END; // word 3
    s_entry = 0;
    s_extra = 1;
    s_extra_flag = 37;
    US_TEST_CHECK(package());
    s_h.product = true;
    US_TEST_CHECK(boot(false) == US_OK);
    if (flag) {
        us_app_self()->play.vm.gflag[37u / 32u] |= 1u << (37u % 32u);
    }
    (void)frames_until(in_title, 300);
    US_TEST_CHECK(in_title());
    for (uint32_t k = 0; k < 3u; k++) { // New game, Continue, Load, then the extra chapter (or, without it, Config)
        us_pad_host_set(US_PAD_DOWN, 128, 128);
        (void)frame();
        us_pad_host_set(0, 128, 128);
        (void)frame();
    }
    us_pad_host_set(US_PAD_CONFIRM, 128, 128);
    (void)frame();
    us_pad_host_set(0, 128, 128);
    (void)frame();
    return us_app_view().state == US_APP_PLAY;
}

static void check_extra_entry_shown(void) {
    US_TEST_CHECK(extra_session(true) && "the flag set: the title's extra button starts a session");
    US_TEST_CHECK(us_app_self()->root == 1u && "at the extra root");
    (void)frames_until(ended, 600);
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(reason_is(e, "END") && e->root == 1u && e->unit == 1u && e->word == 3u);
}

static void check_extra_entry_hidden(void) {
    US_TEST_CHECK(!extra_session(false) && "no flag: no extra button, the presses start no session");
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_CONFIG && "the third press past Load reaches Config");
}

// A package whose ui class's asset 0 is not an interface layout (here a menu, as packages had it before [ui.layout]):
// the boot ends with the layout's error (us_ui_art: US_E_VM_BAD_HEADER) and the frames after it end, nothing waits
// for a loader the failed boot never started (record 454: the test spun there).
static void check_malformed_ui_layout(void) {
    scenario_package();
    static const uint8_t layout[sizeof(us_ui_layout_t)] = {0};
    static const us_test_asset_t ui[2] = {{s_menu, sizeof s_menu, 0}, {layout, sizeof layout, 0}};
    s_ui_assets = ui;
    US_TEST_CHECK(package());
    s_h.product = true;
    const us_err_t err = boot(false);
    US_TEST_CHECK(err == US_E_VM_BAD_HEADER && "the boot ends with the layout's error");
    US_TEST_CHECK(frames_until(never, 20) <= 20u && "the frames after a failed boot end");
}

// The frame-counter build's debug channel as its entry wires it (engine/tests/psp/perf/main.c): the pad script's
// buttons joined to the player's pad at each sample, its anchors run after each frame on the build's own facts, the
// script's session started directly between frames (hl_start) with the session hook keeping ui's title away; each op
// as it ends kept (unit, word, op, virtual start and end), whether ui's title was ever shown, the session hook's calls.
static hl_t s_hl;
enum { TRACED_MAX = 64 };
typedef struct traced_t {
    uint32_t n;
    uint32_t row[TRACED_MAX][3];
    uint64_t times[TRACED_MAX][2];
    bool title_seen;         // ui's title screen was up after some frame
    bool changed_at_start;   // the VM's system record marked changed right after the direct start
    uint32_t hook_calls;     // the session hook's calls
    bool quiet_at_hook;      // no request of app's or ui's ran at the hook's first call
    uint32_t started_frames; // frames run before the direct start
    uint32_t r_frames;       // frames whose sample held R (the skip key)
} traced_t;
static traced_t s_run;

static void hl_pad_hook(void *ctx, us_pad_t *p) {
    (void)ctx;
    *p = us_pad_sample();
    p->held |= hl_pad(&s_hl) | hl_skip_key(&s_hl, us_app_self());
    s_run.r_frames += (p->held & US_PAD_R) != 0u ? 1u : 0u;
}

static void hl_frame_hook(void *ctx, const us_app_frame_t *f) {
    (void)ctx;
    const hl_facts_t facts = hl_app_facts(f, hl_waits(us_app_self()));
    hl_frame(&s_hl, &facts);
    s_run.title_seen = s_run.title_seen || us_ui_screen() == US_UI_SCREEN_TITLE;
}

static void hl_trace_hook(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us,
                          uint64_t end_us) {
    (void)ctx;
    if (s_run.n < TRACED_MAX) {
        s_run.row[s_run.n][0] = unit;
        s_run.row[s_run.n][1] = pc;
        s_run.row[s_run.n][2] = (uint32_t)op->code;
        s_run.times[s_run.n][0] = start_us;
        s_run.times[s_run.n][1] = end_us;
        s_run.n++;
    }
}

// The title's call once a direct session has ended and app's requests are done (the build quits there): counted.
static bool hl_session_hook(void *ctx, uint32_t *unit) {
    (void)ctx, (void)unit;
    s_run.quiet_at_hook = s_run.hook_calls == 0u ? !us_app_request_running(us_app_self()) : s_run.quiet_at_hook;
    s_run.hook_calls++;
    return false;
}

// Boots the scenario as the product with the channel's hooks and the pad script `script` (lines of us_test_hwlink.h's
// format; its `boot first` the boot's, as the frame-counter build's entry gives it; its `session <root>` the session
// hook's), then runs frames, the direct start between them, until `until` holds or `max` frames have run.
static void scripted_until(const char *script, uint32_t max, bool (*until)(void)) {
    us_test_fill(&s_hl, 0, sizeof s_hl);
    us_test_fill(&s_run, 0, sizeof s_run);
    s_hl.released = true;
    uint32_t line = 0;
    for (const char *p = script; *p != '\0'; line++) {
        char text[96];
        size_t n = 0;
        while (*p != '\0' && *p != '\n' && n + 1u < sizeof text) {
            text[n++] = *p++;
        }
        text[n] = '\0';
        p += *p == '\n' ? 1 : 0;
        US_TEST_CHECK(hl_parse(&s_hl, text, line + 1u));
    }
    scenario_package();
    static us_app_hooks_t hooks;
    hooks = (us_app_hooks_t){.pad = hl_pad_hook,
                             .frame = hl_frame_hook,
                             .trace = hl_trace_hook,
                             .session = s_hl.direct ? hl_session_hook : NULL};
    s_h.first_boot = s_hl.first_boot;
    s_h.product = true;
    s_h.product_hooks = &hooks;
    US_TEST_CHECK(boot(false) == US_OK);
    for (uint32_t f = 0; f < max && !until(); f++) {
        (void)frame();
        us_gpu_host_forget(); // the host's GE record holds a frame's calls, not a session's
        if (hl_start(&s_hl, us_app_self())) {
            s_run.changed_at_start = us_app_self()->play.vm.system_changed;
            s_run.started_frames = f + 1u;
        }
    }
}

static bool menu_or_end(void) {
    return menu_up() || ended();
}

static void scripted(const char *script, uint32_t max) {
    scripted_until(script, max, menu_or_end);
}

// The opening's pad script on the product's path (ruling LR-153: the owner's rule, a choice's top option): New game
// from the title, auto mode, and the standing wait rule's Confirm answers the CHOICE once its options are up, with its
// top option, where ui's cursor starts (0 into lwork 0); auto mode stays on and the session goes on to the MENU.
static void check_scripted_choice(void) {
    scripted(HL_OPENING_RULES, 1200);
    us_app_t *a = us_app_self();
    US_TEST_CHECK(menu_up() && a->play.vm.op.code == US_OP_MENU && a->play.vm.lwork[0] == 0);
    US_TEST_CHECK(us_play_auto_mode(&a->play) && a->root == 1u && s_hl.pressed >= 3u && s_hl.bad_lines == 0u);
    US_TEST_CHECK(s_hl.first_boot && us_app_stats().system_load == US_E_SAVE_NO_DATA); // the timeline's start
}

// The seed: the opening's script without its wait rule leaves the CHOICE unanswered (its options up, the session
// waiting on them, lwork 0 never stored).
static void check_unscripted_choice(void) {
    scripted("title 60 CONFIRM\nsession 0 L\n", 1200);
    us_app_t *a = us_app_self();
    US_TEST_CHECK(!menu_up() && a->play.vm.op.code == US_OP_CHOICE && hl_waits(a) && s_hl.pressed == 2u);
}

// ---- the frame-counter build's direct start (pad script `session <root>` and `var` lines; ruling LR-199) ----------

static char s_trace_file[300];

// The New game run of the scenario's session by the opening's script, its ops up to the MENU kept in a file for the
// direct start's child.
static void check_new_game_trace(void) {
    scripted(HL_OPENING_RULES, 1200);
    US_TEST_CHECK(menu_up() && s_run.n > 2u && s_run.n < TRACED_MAX && s_run.title_seen);
    FILE *f = fopen(s_trace_file, "wb");
    US_TEST_CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    US_TEST_CHECK(fwrite(&s_run, sizeof s_run, 1, f) == 1u); // the ops as kept (s_run: n, rows, times)
    (void)fclose(f);
}

// The direct start of the same session (`session 1`, the header's entry, with the opening's other rules): ui's title
// is never shown, the session starts right after the boot's first frame, and its ops up to the MENU are the New game
// run's, each by unit, word, op and virtual start and end (a session's clock starts at its start); the CHOICE took its
// top option. The session hook is not asked while the session plays.
static void check_direct_equals_new_game(void) {
    scripted("boot first\nsession 1\nsession 0 L\nwait 0 CONFIRM\n", 1200);
    const us_app_t *a = us_app_self();
    US_TEST_CHECK(s_hl.started && a->root == 1u && menu_up() && a->play.vm.lwork[0] == 0 && !s_run.title_seen);
    US_TEST_CHECK(s_run.started_frames == 1u && s_run.hook_calls == 0u && us_app_stats().sessions == 1u);
    static traced_t s_new; // the New game run's
    FILE *f = fopen(s_trace_file, "rb");
    US_TEST_CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    US_TEST_CHECK(fread(&s_new, sizeof s_new, 1, f) == 1u);
    (void)fclose(f);
    US_TEST_CHECK(s_new.n == s_run.n && s_run.n > 2u);
    for (uint32_t i = 0; i < s_run.n && i < s_new.n; i++) {
        US_TEST_CHECK(memcmp(s_run.row[i], s_new.row[i], sizeof s_run.row[i]) == 0);
        US_TEST_CHECK(s_run.times[i][0] == s_new.times[i][0] && s_run.times[i][1] == s_new.times[i][1]);
    }
}

// The direct start's entry state, stored once the session has started and before its first step (test_play.c's plan:
// a session variable the start zeroes survives): global flag 1 offers the MENU's first button, which the wait rule's
// Confirm takes into lwork 1, so the session runs to its END; lwork 5 and gwork 3 hold their values; the system record
// is not marked changed by them (the state stands for the record a boot loaded). Once the END's system save is done,
// the title asks the session hook once (the frame-counter build writes its end there).
static void check_direct_state(void) {
    char script[256];
    size_t used = 0;
    script[0] = '\0';
    hl_cat(script, sizeof script, &used, "boot first\nsession 1\nvar");
    hl_num(script, sizeof script, &used, (uint32_t)US_VAL_KIND_GFLAG << 28u | 1u, false);
    hl_cat(script, sizeof script, &used, " 1\nvar");
    hl_num(script, sizeof script, &used, (uint32_t)US_VAL_KIND_LWORK << 28u | 5u, false);
    hl_cat(script, sizeof script, &used, " 77\nvar");
    hl_num(script, sizeof script, &used, (uint32_t)US_VAL_KIND_GWORK << 28u | 3u, false);
    hl_cat(script, sizeof script, &used, " -4\nsession 0 L\nwait 0 CONFIRM\n");
    scripted_until(script, 1200, ended);
    const us_app_t *a = us_app_self();
    US_TEST_CHECK(ended() && reason_is(us_app_end(), "END") && a->play.vm.lwork[1] == 0);
    US_TEST_CHECK(a->play.vm.lwork[5] == 77 && a->play.vm.gwork[3] == -4 && !s_run.changed_at_start);
    for (uint32_t f = 0; f < 600u && s_run.hook_calls == 0u; f++) {
        (void)frame();
        us_gpu_host_forget();
    }
    US_TEST_CHECK(s_run.hook_calls >= 1u && s_run.quiet_at_hook && !s_run.title_seen);
}

// The seed: the same direct start without its entry state: the MENU offers no button, the wait rule's Confirm takes
// none, the session never reaches its END; lwork 5 stays zero.
static void check_direct_without_state(void) {
    scripted_until("boot first\nsession 1\nsession 0 L\nwait 0 CONFIRM\n", 900, ended);
    const us_app_t *a = us_app_self();
    US_TEST_CHECK(s_hl.started && !ended() && menu_up() && a->play.vm.lwork[5] == 0 && s_run.hook_calls == 0u);
}

// The skip check's key on the product's path (`skip held`, us_test_skip.h; the crash of 2026-12-12: New game, skip
// held): once the session plays, each sample holds R, the product's skip key, and the session's skip unread is on (the
// check's forced skip); none before the session. The seed: the same script without the statement holds no R.
static void check_skip_key(void) {
    scripted_until("boot first\ntitle 60 CONFIRM\nskip held\nwait 0 CONFIRM\n", 300, menu_up);
    const us_app_t *a = us_app_self();
    US_TEST_CHECK(s_hl.skip && a->view.state == US_APP_PLAY && a->play.config.skip_unread && s_run.r_frames > 2u);
}

static void check_no_skip_key(void) {
    scripted_until("boot first\ntitle 60 CONFIRM\nwait 0 CONFIRM\n", 300, menu_up);
    US_TEST_CHECK(!s_hl.skip && s_run.r_frames == 0u && !us_app_self()->play.config.skip_unread);
}

// The product's path through a scenario with text (lane HWLINK, ruling LR-135): New game at the entry, auto mode on
// (L), Confirm pressed every other frame. The session passes the window's show, the CHOICE (Confirm takes its first
// option) and the window's show again, and reaches the MENU; there neither auto mode nor Confirm ends the wait, since
// none of its buttons is offered (their global flags are unset): only back is, Cancel's (MENU's doc, ui's script menu);
// with Cancel the menu answers back (-1) and the session runs to its END.
static void check_new_game_scenario(void) {
    scenario_package();
    s_h.product = true;
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(in_title, 300);
    us_pad_host_set(US_PAD_CONFIRM, 128, 128); // New game
    (void)frame();
    us_pad_host_set(0, 128, 128);
    (void)frame();
    us_pad_host_set(US_PAD_L, 128, 128); // auto mode
    (void)frame();
    us_app_t *a = us_app_self();
    US_TEST_CHECK(a->view.state == US_APP_PLAY && a->root == 1u && us_play_auto_mode(&a->play));
    for (uint32_t f = 0; f < 900u && !menu_up() && !ended(); f++) {
        us_pad_host_set(f % 2u == 0u ? US_PAD_CONFIRM : 0u, 128, 128);
        (void)frame();
    }
    US_TEST_CHECK(menu_up() && a->play.vm.op.code == US_OP_MENU && a->play.vm.lwork[0] == 0); // past the CHOICE
    for (uint32_t f = 0; f < 300u; f++) { // auto mode and Confirm: the menu waits
        us_pad_host_set(f % 2u == 0u ? US_PAD_CONFIRM : 0u, 128, 128);
        (void)frame();
    }
    US_TEST_CHECK(menu_up() && !ended() && us_play_auto_mode(&a->play));
    us_pad_host_set(US_PAD_CANCEL, 128, 128); // back
    (void)frame();
    us_pad_host_set(0, 128, 128);
    (void)frames_until(ended, 600);
    const us_diag_end_t *e = us_app_end();
    US_TEST_CHECK(reason_is(e, "END") && e->root == 1u && e->unit == 1u && a->play.vm.lwork[1] == -1);
}

// A header whose entry is not below its units is refused at boot (US_E_VM_BAD_HEADER): no session could start.
static void check_entry_refused(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    s_entry = 1; // one unit
    US_TEST_CHECK(package());
    US_TEST_CHECK(boot(true) == US_E_VM_BAD_HEADER);
}

// The title's extra root is one of the units (ruling LR-210): a header naming one past them is refused at boot, as a
// flag past limits gflag is; none named (extra_none) boots.
static void check_extra_refused(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    s_entry = 0;
    s_extra = 1; // one unit
    US_TEST_CHECK(package());
    US_TEST_CHECK(boot(true) == US_E_VM_BAD_HEADER && "an extra root past the units boots");
}

static void check_extra_flag_refused(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    s_entry = 0;
    s_extra = 0;
    s_extra_flag = US_LIMIT_GFLAG;
    US_TEST_CHECK(package());
    US_TEST_CHECK(boot(true) == US_E_VM_BAD_HEADER && "an extra flag past the global flags boots");
}

// The end file's path: perf.txt beside the EBOOT, as the crash record's crash.txt.
static void check_paths(void) {
    us_app_env_t env = {0};
    us_app_paths("ms0:/PSP/GAME/UTSUSEMI/EBOOT.PBP", &env);
    US_TEST_CHECK(strcmp(env.end, "ms0:/PSP/GAME/UTSUSEMI/perf.txt") == 0);
    us_app_paths(NULL, &env);
    US_TEST_CHECK(strcmp(env.end, "perf.txt") == 0);
}

// ---- the product's path over a converter's package (ruling LR-142) --------------------------------------------------

// `product DIR`: the package in DIR (converter/tests/test_product_path.py writes the synthetic one) booted as the
// product, its New game at the header's entry, auto mode on (L), Confirm every other frame and, while a menu offers no
// button for a while, Cancel (ruling LR-135), until the session ends or PRODUCT_FRAMES frames. It prints the end record
// (`end <reason> <error> <root> <unit> <word>`: a refusal is a fatal error's), where the session stands (`at <unit>
// <word> <op> ...`, `stuck` when its op has not moved in STUCK_FRAMES frames: it is cut there) and diag's log (`log
// ...`).
enum { PRODUCT_FRAMES = 30000, MENU_WAIT = 120, STUCK_FRAMES = 1200 };
static char s_log[4096];

// One frame of the product, the host's GE record forgotten after it (it holds a frame's calls, not a session's).
static us_app_next_t product_frame(void) {
    const us_app_next_t next = frame();
    us_gpu_host_forget();
    return next;
}

static int run_product(const char *dir) {
    us_test_join(s_pkg_dir, sizeof s_pkg_dir, dir, "/");
    s_h.product = true;
    s_h.threads = true; // the product's own loader and mixer threads (us_app_threads)
    const us_err_t err = boot(false);
    if (err != US_OK) {
        (void)printf("end boot %s 0 0 0\n", us_err_name(err));
        return 1;
    }
    for (uint32_t f = 0; f < 300u && !in_title(); f++) {
        (void)product_frame();
    }
    us_pad_host_set(US_PAD_CONFIRM, 128, 128); // New game
    (void)product_frame();
    us_pad_host_set(0, 128, 128);
    (void)product_frame();
    us_pad_host_set(US_PAD_L, 128, 128); // auto mode
    (void)product_frame();
    uint32_t menu = 0;
    uint32_t still = 0;
    uint64_t where = UINT64_MAX;
    for (uint32_t f = 0; f < PRODUCT_FRAMES && !ended() && still < STUCK_FRAMES; f++) {
        const us_vm_t *vm = &us_app_self()->play.vm;
        const uint64_t here = ((uint64_t)vm->op_unit << 32u) | (uint64_t)vm->op_pc;
        still = here == where ? still + 1u : 0u;
        where = here;
        menu = menu_up() ? menu + 1u : 0u;
        const uint32_t press = menu > MENU_WAIT ? US_PAD_CANCEL : US_PAD_CONFIRM;
        us_pad_host_set(f % 2u == 0u ? press : 0u, 128, 128);
        (void)product_frame();
    }
    const us_diag_end_t *e = us_app_end();
    (void)printf("end %s %s %u %u %u\n", e->reason != NULL ? e->reason : "none", us_err_name(e->err), (unsigned)e->root,
                 (unsigned)e->unit, (unsigned)e->word);
    const us_app_t *a = us_app_self();
    (void)printf("at %u %u %s view %u screen %u%s\n", (unsigned)a->play.vm.op_unit, (unsigned)a->play.vm.op_pc,
                 us_ops_name(a->play.vm.op.code), (unsigned)a->view.state, (unsigned)us_ui_screen(),
                 still >= STUCK_FRAMES ? " stuck" : "");
    (void)us_diag_log_text(s_log, sizeof s_log);
    (void)fputs(s_log, stdout);
    return 0;
}

int main(int argc, char **argv) {
    if (argc == 3 && strcmp(argv[1], "product") == 0) {
        return run_product(argv[2]);
    }
    check_paths();
    const char *tmp = getenv("TMPDIR");
    us_test_join(s_dir, sizeof s_dir, tmp != NULL ? tmp : "/tmp", "/us_test_app_end_XXXXXX");
    US_TEST_CHECK(mkdtemp(s_dir) != NULL);
    us_test_join(s_end_file, sizeof s_end_file, s_dir, "/perf.txt");
    child(check_end, "end");
    (void)remove(s_end_file);
    child(check_return, "return");
    child(check_fatal, "fatal");
    child(check_home, "home");
    (void)remove(s_end_file);
    child(check_title, "title");
    child(check_menu_exit, "the in-game menu's exit");
    child(check_no_file, "no end file");
    child(check_new_game_entry, "new game at the entry");
    child(check_entry_refused, "entry refused");
    child(check_extra_refused, "extra root refused");
    child(check_extra_flag_refused, "extra flag refused");
    child(check_extra_entry_shown, "the title's extra chapter once its flag is set");
    child(check_extra_entry_hidden, "no extra chapter button without its flag");
    child(check_new_game_scenario, "new game through a choice and a menu");
    child(check_malformed_ui_layout, "a ui asset 0 that is no layout ends the boot with its error");
    child(check_scripted_choice, "the opening's pad script answers a choice with its top option");
    child(check_unscripted_choice, "no wait rule, no answer");
    us_test_join(s_trace_file, sizeof s_trace_file, s_dir, "/trace_new.txt");
    child(check_new_game_trace, "the scenario's session from New game, its ops kept");
    child(check_direct_equals_new_game, "the session started directly equals it from New game");
    (void)remove(s_trace_file);
    child(check_direct_state, "the direct start's entry state, stored before the first step");
    child(check_direct_without_state, "no entry state, the menu waits");
    child(check_skip_key, "the skip check's key held on the product's path");
    child(check_no_skip_key, "no skip statement, no skip key");
    (void)remove(s_end_file);
    (void)rmdir(s_dir);
    return us_test_result("test_app_end");
}
