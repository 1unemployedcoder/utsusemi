// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of app's wiring of ui and video (C-TEST-1; synthetic data only, G-DATA-1) over the real modules on the
// host platform (us_test_app.h): the Memory Stick's retry through ui's retry screen and its retry request (INV-SYS-3),
// ui's in-game menu holding the session, ui's error screen and its quit request (system.md section 6), a movie through
// video in place of render with fx's particles restarted after it (video.md section 2, ADR-0050) and the player's skip,
// the product's title and its new game, the interface text block handed to ui, the player's modes and settings, the
// system record's save at a safe point while the session plays on and END's save waiting for it (system.md section
// 1). Each scenario boots in a child process of its own; the loader thread is not started, the test pumps it.

#include "ui/ui_int.h"
#include "us_test_app.h"
#include "us_test_still.h"
#include "us_test_text.h"

// INV-SYS-3 at the loop: a card removed while the session's first unit block is read raises ui's retry screen, the
// clocks held; the player's confirm with the card back (the pad through ui, its retry request) reopens, and the session
// runs as it would have.
// Up to `n` frames with the confirm pressed every other frame, until `done` holds (NULL: never).
static void confirming(uint32_t n, bool (*done)(void)) {
    for (uint32_t i = 0; i < n && (done == NULL || !done()); i++) {
        s_h.held = i % 2u == 0u ? US_PAD_CONFIRM : 0u;
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    s_h.held = 0;
}

static bool in_title(void) {
    return us_app_view().state == US_APP_TITLE;
}

static bool retry_up(void) {
    return (us_app_view().overlays & (uint32_t)US_APP_RETRY) != 0u && us_ui_screen() == US_UI_SCREEN_ERROR;
}

static void check_retry(void) {
    s_words = 0;
    OP(US_OP_WAIT, 120, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_title, 200);
    us_io_host_medium(false);
    (void)frames_until(never, 6);
    US_TEST_CHECK(retry_up() && s_h.last.vblanks == 0u); // ui's retry screen, the clocks held
    confirming(4, NULL);                                 // the confirm with no card: the screen stays
    US_TEST_CHECK(retry_up());
    us_io_host_medium(true);
    confirming(20, in_play);
    US_TEST_CHECK(in_play() && us_ui_screen() == US_UI_SCREEN_NONE);
    (void)frames_until(never, FRAMES_MAX);
    US_TEST_CHECK(s_h.ops == 2u && s_h.ends[0] == 120000u);
}

// ui's in-game menu (START) pauses the reading: no VM step, the clocks held while it is open (us_ui_pauses_session);
// Cancel closes it and the session goes on where it was: its trace is the unpaused one's.
static void check_menu(void) {
    s_words = 0;
    OP(US_OP_WAIT, 300, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    for (uint32_t i = 0; i < 3u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    s_h.held = US_PAD_START;
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    s_h.held = 0;
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU);
    const uint64_t at = s_h.last.scene_us;
    const uint32_t held0 = us_app_stats().held;
    for (uint32_t i = 0; i < 10u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
        US_TEST_CHECK(s_h.last.vblanks == 0u && s_h.last.scene_us == at && s_h.last.drawn); // drawn, held
    }
    US_TEST_CHECK(us_app_stats().held - held0 == 10u && us_ui_screen() == US_UI_SCREEN_MENU);
    s_h.held = US_PAD_CANCEL;
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    s_h.held = 0;
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE);
    (void)frames_until(never, FRAMES_MAX);
    US_TEST_CHECK(s_h.ops == 2u && s_h.ends[0] == 300000u);
}

// Whether ui's frame shows interface text `id` (a glyph run of it among the frame's primitives).
static bool ui_shows(uint32_t id) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_TEXT && l->p[i].index == id) {
            return true;
        }
    }
    return false;
}

// The player's modes and settings through the product's loop: L through ui switches the session's auto mode while
// the script holds the player's control (MODE player_control 0: the toggle is the player's setting), and ui shows it
// in the reading's corner from the session's facts; the config's skip unread and window transparency reach play and
// text with the settings (US_UI_REQ_CONFIG).
static void check_modes(void) {
    s_words = 0;
    OP(US_OP_MODE, US_MODE_PLAYER_CONTROL, 0, 0);
    OP(US_OP_WAIT, 2000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    for (uint32_t i = 0; i < 5u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    const us_play_t *p = &us_app_self()->play;
    US_TEST_CHECK(!us_play_auto_mode(p) && !ui_shows(US_UI_TEXT_AUTO));
    s_h.held = US_PAD_L;
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    s_h.held = 0;
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    US_TEST_CHECK(us_play_auto_mode(p) && ui_shows(US_UI_TEXT_AUTO));
    uint8_t buf[32];
    us_serial_t w;
    us_serial_writer(&w, buf, sizeof buf);
    us_serial_put_u32(&w, 0); // text speed, auto wait
    us_serial_put_u32(&w, 0);
    // volumes, skip unread and voice stop, layout, window transparency 7, master, pad
    const uint8_t bytes[8] = {1, 1, 1, 1u | 4u, 0, 7, 10, 0};
    for (uint32_t i = 0; i < 8u; i++) {
        us_serial_put_u8(&w, bytes[i]);
    }
    us_serial_put_u32(&w, 0); // no mutes
    us_serial_t r;
    us_serial_reader(&r, buf, w.pos);
    US_TEST_CHECK(us_ui_config_read_layout(&r, true, 3u) == US_OK);
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    US_TEST_CHECK(p->config.skip_unread && p->config.window == 7u && p->text.transparency == 7u &&
                  p->config.voice_stop);
}

// A fatal error in the product (system.md section 6): ui's error screen over the screens' empty scene, frames drawn
// until the player's confirm (ui's quit request) ends the loop; never gpu's debug text once ui is up.
static void check_error_screen(void) {
    s_words = 0;
    emit(0xEEu, NULL, 0); // no such op
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(false, false) == US_OK);
    uint32_t n = 0;
    while (n < 200u && (us_app_view().overlays & (uint32_t)US_APP_ERROR) == 0u && frame() == US_APP_CONTINUE) {
        n++;
    }
    US_TEST_CHECK(s_h.stops == 1u && us_ui_screen() == US_UI_SCREEN_ERROR);
    const uint32_t lists = us_gpu_vblank_count();
    for (uint32_t i = 0; i < 5u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE); // the screen stays until the confirm
    }
    US_TEST_CHECK(us_gpu_vblank_count() == lists + 5u && !us_app_self()->screen);
    s_h.held = US_PAD_CONFIRM;
    US_TEST_CHECK(frame() == US_APP_CONTINUE); // ui takes the confirm; the loop quits at the next frame
    US_TEST_CHECK(frame() == US_APP_QUIT);
}

// A movie through the real wiring (video.md section 2): play's MOVIE hands it to video through app's hook, video draws
// the frames in place of render while it plays, the session waits for its end; fx's particles, whose memory the movie
// took, do not run meanwhile and restart from their parameters once it has ended (ADR-0050's restart).
static bool lights_started(void) {
    return s_h.ops >= 1u;
}

static void check_movie(void) {
    s_words = 0;
    OP(US_OP_PARTICLES, US_PARTICLES_LIGHTS, 40, 0, 50, 0, 0); // no picture: the lights run, none drawn
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_MOVIE, US_PACK_ID(US_ASSET_CLASS_MOVIE, 0u), US_MOVIE_SKIP_NEVER, 0, 0);
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    s_with_movie = true;
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.clock_step = US_VM_VBLANK_US; // a movie without a track runs on the system clock
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(lights_started, 200); // the WAIT runs on
    US_TEST_CHECK(frame() == US_APP_CONTINUE && !us_video_active());
    const us_fx_lights_t *l = us_fx_effects_lights();
    US_TEST_CHECK(l->running && l->count > 0u);
    uint32_t before = l->frame;
    while (!us_video_active() && frame() == US_APP_CONTINUE) {
        before = us_video_active() ? before : l->frame;
    }
    US_TEST_CHECK(l->frame == before); // the frame the movie started in: fx gave its memory up already
    for (uint32_t n = 0; n < 200u && us_video_active() && frame() == US_APP_CONTINUE; n++) { // 1.2 s: 72 frames
        US_TEST_CHECK(l->frame == before); // fx does not run during the movie
    }
    US_TEST_CHECK(us_video_stats().shown == MOVIE_FRAMES && us_video_stats().err == US_OK && s_h.movie_seen);
    US_TEST_CHECK(frame() == US_APP_CONTINUE && frame() == US_APP_CONTINUE);
    US_TEST_CHECK(l->running && l->count > 0u && l->frame <= 2u); // restarted from its parameters after the movie
    (void)frames_until(never, FRAMES_MAX);
    US_TEST_CHECK(s_h.ops == 5u && s_h.codes[2] == US_OP_MOVIE);
    US_TEST_CHECK(s_h.ends[2] - s_h.starts[2] >= (uint64_t)MOVIE_FRAMES * 40000u); // waited for the movie's frames
}

// The player skips a skippable movie (video.md section 2): the confirm during it goes to video (us_video_skip), which
// ends it from the next frame; the session goes on at once.
static void check_movie_skip(void) {
    s_words = 0;
    OP(US_OP_MOVIE, US_PACK_ID(US_ASSET_CLASS_MOVIE, 0u), US_MOVIE_SKIP_ALWAYS, 0, 0);
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    s_with_movie = true;
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.clock_step = US_VM_VBLANK_US;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    while (!us_video_active() && frame() == US_APP_CONTINUE) {
    }
    for (uint32_t i = 0; i < 5u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    s_h.held = US_PAD_CONFIRM;
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    s_h.held = 0;
    (void)frames_until(never, FRAMES_MAX);
    const us_video_stats_t v = us_video_stats();
    US_TEST_CHECK(v.skipped && v.shown < MOVIE_FRAMES && s_h.ops == 3u && s_h.codes[0] == US_OP_MOVIE);
}

// The product's title (no session hook): ui's title shows once the boot's load has ended, its new game (the first
// button, the player's confirm: ui's request) starts a session at the package's entry, whose END brings the title back.
static void check_title(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    for (uint32_t n = 0; n < 200u && us_app_view().state != US_APP_TITLE; n++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(us_app_view().state == US_APP_TITLE && us_ui_screen() == US_UI_SCREEN_TITLE);
    s_h.held = US_PAD_CONFIRM;
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    s_h.held = 0;
    US_TEST_CHECK(us_app_view().state == US_APP_PLAY && us_app_stats().sessions == 1u);
    for (uint32_t n = 0; n < 400u && s_h.ops < 2u; n++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    for (uint32_t n = 0; n < 60u && us_app_view().overlays != 0u; n++) { // END's system save
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(s_h.ends[0] == 100000u && us_app_view().state == US_APP_TITLE && us_app_view().overlays == 0u);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE && us_app_stats().system_save == US_OK);
}

static bool asleep(void) {
    return (us_app_view().overlays & (uint32_t)US_APP_SUSPENDED) != 0u &&
           us_loader_state().phase == US_LOADER_SUSPENDED && us_loader_state().settled;
}

// A sleep in the middle of a movie (video.md section 2, system.md section 3; ruling LR-44): app's suspend has video
// keep its last pack group and close its decoder beside the mixer's park, and its resume restarts the movie from that
// group after the mixer's wake: the movie restarts once, ends without an error, and the session goes on.
static void check_movie_sleep(void) {
    s_words = 0;
    OP(US_OP_MOVIE, US_PACK_ID(US_ASSET_CLASS_MOVIE, 0u), US_MOVIE_SKIP_NEVER, 0, 0);
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    s_with_movie = true;
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.clock_step = US_VM_VBLANK_US;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    while (!us_video_active() && frame() == US_APP_CONTINUE) {
    }
    for (uint32_t i = 0; i < 10u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(us_video_stats().shown > 0u);
    us_sys_host_raise(US_SYS_HOST_SUSPEND);
    (void)frames_until(asleep, 40);
    US_TEST_CHECK(asleep());
    us_sys_host_raise(US_SYS_HOST_RESUME);
    (void)frames_until(never, FRAMES_MAX);
    const us_video_stats_t v = us_video_stats();
    US_TEST_CHECK(v.restarts == 1u && v.err == US_OK && us_app_stats().resumes == 1u);
    US_TEST_CHECK(s_h.ops == 3u && s_h.codes[0] == US_OP_MOVIE);
}

// The last choice's play time (system.md section 1): app registers play's play_ms hook, which gives the session's
// play time app counts.
static void check_play_ms(void) {
    s_words = 0;
    OP(US_OP_WAIT, 5000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    for (uint32_t i = 0; i < 60u; i++) { // a second of reading
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    us_app_t *a = us_app_self();
    const us_play_hooks_t *h = &a->play.hooks;
    US_TEST_CHECK(a->play_ms > 0u && h->play_ms != NULL && h->play_ms(h->ctx) == a->play_ms);
}

// A loaded backlog's lines are found again while the backlog view is open (text.md section 6, ruling LR-35): app runs
// play's us_play_backlog_step each frame the view is open. Here one entry as a load leaves it, unresolved; its key
// names no site (the zero key), so finding it again drops it: the view's wait ends with none left.
static void check_backlog_found(void) {
    s_words = 0;
    OP(US_OP_WAIT, 2000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    static uint8_t section[64]; // the backlog section: one entry, its site key zero and no voice
    us_test_fill(section, 0, sizeof section);
    us_test_put32(section, 1u);
    us_serial_t r;
    us_serial_reader(&r, section, sizeof section);
    us_text_t *text = &us_app_self()->play.text;
    US_TEST_CHECK(us_text_backlog_load(text, &r, US_TEXT_BACKLOG_LAYOUT, true, NULL, NULL) == US_OK);
    us_text_entry_t e;
    US_TEST_CHECK(us_text_backlog_unresolved(text, &e) && us_text_backlog_count(text) == 1u);
    s_h.held = US_PAD_SQUARE; // the backlog view
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    s_h.held = 0;
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BACKLOG);
    for (uint32_t i = 0; i < 5u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(!us_text_backlog_unresolved(text, &e) && us_text_backlog_count(text) == 0u);
}

// ---- the system record's save at a safe point (system.md section 1) ------------------------------------------------

// The entry unit of a scenario with text: the window shown, an ADV page, a MSG with `msg_flags`, END; its block holds
// the page (one glyph record) after the code, each section 64-byte aligned ([unit.block]).
static uint8_t s_msg_block[512];
static uint8_t s_font_table[FONT_GLYPHS * sizeof(us_font_glyph_t)];
static uint8_t s_font_page[PAGE_ASSET_BYTES];

static void msg_package(uint32_t msg_flags, uint32_t filter_ms) {
    const uint32_t code[] = {(uint32_t)US_OP_FILTER | 5u << 8u, // a colour filter fading in over `filter_ms`, no wait
                             0,
                             0x80FF0000u,
                             200,
                             filter_ms,
                             0,
                             (uint32_t)US_OP_WINDOW_SHOW | 6u << 8u,
                             20,
                             1,
                             1,
                             0,
                             0,
                             0,
                             (uint32_t)US_OP_PAGE | 2u << 8u,
                             0,
                             0,
                             (uint32_t)US_OP_MSG | 5u << 8u,
                             1,
                             0,
                             1,
                             msg_flags,
                             1,
                             (uint32_t)US_OP_END};
    const uint32_t n = (uint32_t)(sizeof code / sizeof code[0]);
    us_test_fill(s_msg_block, 0, sizeof s_msg_block);
    us_test_put32(s_msg_block + 0, n);  // code_words
    us_test_put32(s_msg_block + 8, 1);  // pages
    us_test_put32(s_msg_block + 12, 1); // glyphs
    for (uint32_t i = 0; i < n; i++) {
        us_test_put32(s_msg_block + 64u + (size_t)4u * i, code[i]);
    }
    uint32_t at = (64u + 4u * n + 63u) / 64u * 64u; // [text.page]: first glyph 0, one glyph, style ADV, no plate
    us_test_put16(s_msg_block + at + 4u, 1);
    s_msg_block[at + 6u] = 0;
    s_msg_block[at + 7u] = 0xFF;
    at = (at + 16u + 63u) / 64u * 64u; // [text.glyph]: glyph id 1 at (4, 14)
    us_test_put16(s_msg_block + at, 1);
    us_test_put16(s_msg_block + at + 2u, 4);
    us_test_put16(s_msg_block + at + 4u, 14);
    for (uint32_t i = 0; i < FONT_GLYPHS; i++) {
        const us_font_glyph_t g = font_glyph_on(i, 1);
        write_font_glyph(s_font_table + (size_t)i * sizeof(us_font_glyph_t), &g);
    }
    write_page_header(s_font_page, 2, TILE_OFFSET);
    static const us_test_asset_t font[2] = {{s_font_table, sizeof s_font_table, 0},
                                            {s_font_page, sizeof s_font_page, 0}};
    s_font_assets = font;
    s_font_count = 2;
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    s_block_b_raw = s_msg_block;
    s_block_b_raw_bytes = (at + 8u + 63u) / 64u * 64u;
    s_entry = 1;
    US_TEST_CHECK(package());
}

static bool autosaving(void) {
    return us_ui_sys_running();
}

// Boots the scenario as the product's title does (ui's new game at the entry), its system record due at the first
// safe point (dirty, the battery low), and runs frames until that save starts.
static void msg_session(uint32_t msg_flags, uint32_t filter_ms) {
    msg_package(msg_flags, filter_ms);
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_title, 200);
    US_TEST_CHECK(in_title() && us_ui_screen() == US_UI_SCREEN_TITLE);
    s_h.held = US_PAD_CONFIRM; // New game
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    s_h.held = 0;
    us_save_system_dirty();
    us_app_self()->battery_low = true;
    (void)frames_until(autosaving, 200);
    US_TEST_CHECK(autosaving() && us_app_self()->play.vm.op.code == US_OP_MSG);
}

// The save at the MSG's wait writes while the reading goes on: no screen of ui opens, every frame moves the session's
// clock (none held), the window stays drawn; once it has ended the record is clean and the reading goes on.
static void check_autosave_reading(void) {
    msg_session((uint32_t)US_MSG_FLAGS_WAIT, 0);
    const uint32_t held0 = us_app_stats().held;
    const uint64_t at = s_h.last.scene_us;
    uint32_t n = 0;
    for (; n < 60u && autosaving(); n++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
        US_TEST_CHECK(s_h.last.vblanks == 1u && s_h.last.drawn && us_ui_screen() == US_UI_SCREEN_NONE);
        US_TEST_CHECK(!us_ui_window_hidden());
    }
    US_TEST_CHECK(n >= 2u && !autosaving() && us_app_stats().held == held0);
    US_TEST_CHECK(s_h.last.scene_us == at + (uint64_t)n * US_VM_VBLANK_US && !us_save_system_due(true));
    US_TEST_CHECK(in_play() && us_app_self()->play.vm.op.code == US_OP_MSG);
}

// The session's END while that save writes: END's own system save waits for it (one request at a time), then runs;
// the title shows, and both saves end well.
static void check_autosave_end(void) {
    msg_session((uint32_t)US_MSG_FLAGS_WAIT | (uint32_t)US_MSG_FLAGS_INSTANT, 0);
    for (uint32_t k = 0; k < 3u; k++) { // the clicks that complete the typing and end the message: END comes then
        s_h.held = k % 2u == 0u ? US_PAD_CONFIRM : 0u;
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    s_h.held = 0;
    US_TEST_CHECK(us_app_view().state == US_APP_TITLE && autosaving() && us_app_self()->saving); // END's save waits
    (void)frames_until(never, 60);
    US_TEST_CHECK(!autosaving() && !us_app_self()->saving && us_app_view().overlays == 0u);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE && us_app_stats().system_save == US_OK);
    US_TEST_CHECK(!us_save_system_due(true) && s_h.stops == 0u);
}

// HOME's quit while END's save waits for that one (INV-SYS-4): the exit lets the save in flight end and never starts
// the one that waits; the program then quits.
static void check_autosave_home(void) {
    msg_session((uint32_t)US_MSG_FLAGS_WAIT | (uint32_t)US_MSG_FLAGS_INSTANT, 0);
    for (uint32_t k = 0; k < 3u; k++) {
        s_h.held = k % 2u == 0u ? US_PAD_CONFIRM : 0u;
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    s_h.held = 0;
    US_TEST_CHECK(us_app_view().state == US_APP_TITLE && autosaving() && us_app_self()->saving);
    const uint32_t starts = us_dlg_host_seen().starts;
    us_sys_host_raise(US_SYS_HOST_EXIT);
    uint32_t n = 0;
    while (n < 200u && frame() == US_APP_CONTINUE) {
        n++;
    }
    US_TEST_CHECK(n < 200u && !autosaving() && us_dlg_host_seen().starts == starts);
}

// The picture of the frame the app just ended (us_test_still.h: the host model of what it shows), the recorder's GE
// calls forgotten after it.
static uint64_t shown(void) {
    const us_play_t *p = &us_app_self()->play;
    const uint64_t c = us_test_capture(&p->scene, &p->text, p->scene.now_us);
    us_gpu_host_forget();
    return c;
}

// INV-SYS-11 at the loop (system.md section 1, ruling LR-296): the safe point's save starts its utility only on a still
// frame. Its MSG waits while a colour filter still fades in (1.5 s): the utility waits for the fade's end, and the
// frame it starts in and the still_horizon_frames frames after it show one picture (the host model's capture; the
// utility kept starting up across them, as the PSP's does, so its notice stays), the start counted as a still one.
static void check_autosave_still(void) {
    msg_session((uint32_t)US_MSG_FLAGS_WAIT, 1500u);
    us_dlg_host_start_frames(US_BUDGET_SAVE_STILL_HORIZON_FRAMES + 4u); // its notice stays up across the horizon
    const uint32_t starts = us_dlg_host_starts();
    US_TEST_CHECK(starts == us_dlg_host_starts() &&
                  us_scene_busy(&us_app_self()->play.scene, US_TARGET_FILTER, us_app_self()->play.scene.now_us));
    enum { N = 200, H = US_BUDGET_SAVE_STILL_HORIZON_FRAMES };
    static uint64_t pictures[N];
    uint32_t at = N; // the frame the utility started in
    bool fading = false;
    for (uint32_t k = 0; k < N; k++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
        pictures[k] = shown();
        if (at == N && us_dlg_host_starts() > starts) {
            at = k;
            fading = us_scene_busy(&us_app_self()->play.scene, US_TARGET_FILTER, us_app_self()->play.scene.now_us);
        }
    }
    US_TEST_CHECK(at < N - H && !fading);
    uint32_t same = 0;
    for (uint32_t k = at; k < N && k <= at + H; k++) {
        same += pictures[k] == pictures[at] ? 1u : 0u;
    }
    US_TEST_CHECK(same == H + 1u);
    US_TEST_CHECK(at > 0u && pictures[at - 1u] != pictures[at - 2u]); // the fade moved the picture until just before
    US_TEST_CHECK(us_save_starts().still == 1u && us_save_starts().bound == 0u && us_save_starts().urged == 0u);
}

// An interface text block (formats.toml [text.ui]: [unit.block]'s layout with pages and glyphs only) of `pages` pages
// of no glyph, page i's style byte i (the harness has no font: no record could name a glyph), into `out`; its bytes.
// With `broken` its header claims more pages than its bytes hold.
static uint32_t texts_block(uint8_t *out, uint32_t room, uint32_t pages, bool broken) {
    const uint32_t bytes = 64u + (16u * pages + 63u) / 64u * 64u;
    US_TEST_CHECK(bytes <= room);
    us_test_fill(out, 0, room);
    us_test_put32(out + 8, broken ? pages + 64u : pages); // [unit.block] page_count; no glyph
    for (uint32_t i = 0; i < pages; i++) {
        out[64u + 16u * i + 6u] = (uint8_t)i; // the page's style
        out[64u + 16u * i + 7u] = 0xFFu;      // no name plate
    }
    return bytes;
}

static uint8_t s_texts_image[256];

static void texts_boot(uint32_t pages, bool broken, us_err_t want) {
    s_words = 0;
    OP(US_OP_WAIT, 120, 0);
    emit(US_OP_END, NULL, 0);
    s_texts = pages > 0u ? s_texts_image : NULL;
    s_texts_bytes = pages > 0u ? texts_block(s_texts_image, sizeof s_texts_image, pages, broken) : 0u;
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == want);
}

// The interface texts (ui.md section 2, ruling LR-54): app reads the text class's one asset whole into ui's arena and
// hands its sections to ui, which holds that block's pages (ui's ids are its page numbers).
static void check_texts(void) {
    texts_boot(5, false, US_OK);
    const us_text_block_t *t = us_ui_texts();
    const us_mem_arena_t *ui = &us_app_self()->arena[US_APP_ARENA_UI];
    US_TEST_CHECK(t != NULL && t->page_count == 5u && t->glyph_count == 0u);
    US_TEST_CHECK(t != NULL && t->pages >= (const uint8_t *)ui->base &&
                  t->pages < (const uint8_t *)ui->base + ui->size);
    for (uint32_t i = 0; t != NULL && i < t->page_count; i++) {
        us_text_page_t p;
        us_text_page_read(t->pages + (size_t)i * sizeof(us_text_page_t), &p);
        US_TEST_CHECK(p.style == i && p.glyphs == 0u);
    }
}

// A package whose text class holds no asset gives ui no interface texts (it draws none).
static void check_texts_none(void) {
    texts_boot(0, false, US_OK);
    US_TEST_CHECK(us_ui_texts() == NULL);
}

// An interface text block whose sections leave its bytes fails the boot (us_text_block's error): never a block read
// past its end.
static void check_texts_broken(void) {
    texts_boot(3, true, US_E_VM_BAD_HEADER);
}

int main(void) {
    child(check_texts, "texts");
    child(check_texts_none, "no texts");
    child(check_texts_broken, "broken texts");
    child(check_retry, "retry");
    child(check_menu, "menu");
    child(check_error_screen, "error screen");
    child(check_movie, "movie");
    child(check_movie_skip, "movie skip");
    child(check_title, "title");
    child(check_movie_sleep, "movie sleep");
    child(check_play_ms, "play time");
    child(check_backlog_found, "backlog found");
    child(check_modes, "modes");
    child(check_autosave_reading, "autosave reading");
    child(check_autosave_end, "autosave end");
    child(check_autosave_home, "autosave home");
    child(check_autosave_still, "autosave still");
    return us_test_result("test_app_ui");
}
