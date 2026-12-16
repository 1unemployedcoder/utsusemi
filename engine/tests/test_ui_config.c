// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of ui's config (C-TEST-1; ui.md section 2, ADR-0082; the copy's rows, ruling LR-286 (c)): its rows and
// values in the copy's order with no display mode, the master volume's mix, the speakers' switches, its section's round
// trip through the system record and its checks (this build's layout and the one before it, migrated), and the modes a
// choice suspends. Synthetic data only (us_test_ui.h).

#include "audio/audio.h"
#include "us_test_dlg.h"
#include "us_test_ui.h"

// ---- the config ----------------------------------------------------------------------------------------------------

// Opens the config from the in-game menu.
static void config_open(void) {
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_CONFIG));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_CONFIG && selected_label() == US_UI_TEXT_WINDOW);
}

// The text speed row's bar: its filled part to `speed` of the speeds' steps at value_x, its empty part to bar_w.
static bool speed_bar(uint32_t speed) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    const uint32_t i = prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_TEXT_SPEED);
    if (i == UINT32_MAX || i + 2u >= l->n) {
        return false;
    }
    const us_gpu_rect_t b = us_ui_list_button(&(us_ui_list_t){.count = 10}, 0);
    const int32_t vx = b.x0 + (int32_t)US_BUDGET_UI_CONFIG_VALUE_X;
    const int32_t full = (int32_t)(US_BUDGET_UI_CONFIG_BAR_W * speed / (SPEEDS - 1u));
    const us_ui_prim_t *on = &l->p[i + 1u];
    const us_ui_prim_t *off = &l->p[i + 2u];
    return on->kind == US_UI_PRIM_FILL && on->abgr == US_BUDGET_UI_CONFIG_BAR_COLOUR && on->r.x0 == vx &&
           on->r.x1 == vx + full && off->r.x0 == vx + full && off->r.x1 == vx + (int32_t)US_BUDGET_UI_CONFIG_BAR_W &&
           off->abgr == US_BUDGET_UI_CONFIG_BAR_BACK;
}

// The first boot's settings; the text speed's row (its label, then a bar of its steps); right and left step it
// within its range and hand it over.
static void test_config_screen(void) {
    start();
    const us_ui_config_t *c = us_ui_config();
    const uint32_t speed = US_BUDGET_PLAY_TEXT_SPEED_DEFAULT < SPEEDS ? US_BUDGET_PLAY_TEXT_SPEED_DEFAULT : SPEEDS - 1u;
    US_TEST_CHECK(c->text_speed == speed && c->auto_wait == US_BUDGET_PLAY_AUTO_WAIT_DEFAULT && c->effects &&
                  !c->skip_unread && c->music == US_AUDIO_LEVEL_FULL && c->voice == US_AUDIO_LEVEL_FULL &&
                  c->layout == 0u && c->window == US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT);
    US_TEST_CHECK(!c->voice_stop && !c->choice_stops_skip && !c->choice_stops_auto && "the copy's first boot");
    (void)us_ui_requests();
    config_open();
    (void)tap(US_PAD_DOWN); // the copy's order: the window's transparency, then the text speed
    US_TEST_CHECK(speed_bar(speed));
    (void)tap(US_PAD_LEFT);
    US_TEST_CHECK(c->text_speed == speed - 1u && us_ui_requests() == US_UI_REQ_CONFIG && speed_bar(speed - 1u));
    for (uint32_t k = 0; k < SPEEDS + 2u; k++) {
        (void)tap(US_PAD_RIGHT);
    }
    US_TEST_CHECK(c->text_speed == SPEEDS - 1u);
}

// The value shown on row `label` (a switch's ON or OFF text id; UINT32_MAX: none).
static uint32_t row_value(uint32_t label) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    const uint32_t i = prim_find(US_UI_PRIM_TEXT, label);
    return i == UINT32_MAX || i + 1u >= l->n || l->p[i + 1u].kind != US_UI_PRIM_TEXT ? UINT32_MAX : l->p[i + 1u].index;
}

// The config's rows in the copy's order with no display mode (ruling LR-286 (c)): a switch flips (Confirm, right) and
// shows ON or OFF (skip and auto after a choice ON while the choice leaves the mode on, the copy's first button).
static void test_config_values(void) {
    start();
    const us_ui_config_t *c = us_ui_config();
    config_open();
    US_TEST_CHECK(c->window == US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT);
    (void)us_ui_requests();
    (void)tap(US_PAD_RIGHT); // the window's transparency: a step up, handed over
    US_TEST_CHECK(c->window == US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT + 1u && us_ui_requests() == US_UI_REQ_CONFIG);
    for (uint32_t k = 0; k < US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS + 2u; k++) {
        (void)tap(US_PAD_RIGHT);
    }
    US_TEST_CHECK(c->window == US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS - 1u);
    static const uint32_t order[] = {US_UI_TEXT_WINDOW,
                                     US_UI_TEXT_TEXT_SPEED,
                                     US_UI_TEXT_AUTO_WAIT,
                                     US_UI_TEXT_SKIP_UNREAD,
                                     US_UI_TEXT_SKIP_AFTER_CHOICE,
                                     US_UI_TEXT_AUTO_AFTER_CHOICE,
                                     US_UI_TEXT_EFFECTS,
                                     US_UI_TEXT_VOICE_STOP,
                                     US_UI_TEXT_MASTER,
                                     US_UI_TEXT_MUSIC,
                                     US_UI_TEXT_SE,
                                     US_UI_TEXT_VOICE,
                                     US_UI_TEXT_CHARACTERS};
    for (uint32_t k = 1; k < sizeof order / sizeof order[0]; k++) {
        (void)tap(US_PAD_DOWN);
        US_TEST_CHECK(selected_label() == order[k] && "the copy's order");
    }
    US_TEST_CHECK(select_label(US_UI_TEXT_SKIP_UNREAD));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(c->skip_unread && row_value(US_UI_TEXT_SKIP_UNREAD) == US_UI_TEXT_ON);
    (void)tap(US_PAD_DOWN); // skip after a choice: ON at first (the mode goes on), then OFF
    US_TEST_CHECK(row_value(US_UI_TEXT_SKIP_AFTER_CHOICE) == US_UI_TEXT_ON);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(c->choice_stops_skip && row_value(US_UI_TEXT_SKIP_AFTER_CHOICE) == US_UI_TEXT_OFF);
    (void)tap(US_PAD_DOWN); // auto after a choice
    (void)tap(US_PAD_RIGHT);
    US_TEST_CHECK(c->choice_stops_auto && !c->choice_stops_skip == false);
    (void)tap(US_PAD_DOWN); // effects
    (void)tap(US_PAD_RIGHT);
    US_TEST_CHECK(!c->effects);
    (void)tap(US_PAD_DOWN); // voice stop: OFF at first
    US_TEST_CHECK(row_value(US_UI_TEXT_VOICE_STOP) == US_UI_TEXT_OFF);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(c->voice_stop && row_value(US_UI_TEXT_VOICE_STOP) == US_UI_TEXT_ON);
}

// The volumes (the master volume taking from each, the copy's mix: max(0, own + master - full)) and the speakers' rows
// (a row mutes its voices, one whose flag is not set is dimmed and passed over); leaving saves the system record
// (Saving shown, the window's text not drawn), then the menu is back.
static void test_config_volumes(void) {
    start();
    const us_ui_config_t *c = us_ui_config();
    config_open();
    US_TEST_CHECK(select_label(US_UI_TEXT_VOICE_STOP));
    (void)us_ui_requests();
    const uint32_t full = US_AUDIO_LEVEL_FULL;
    const uint32_t step = US_AUDIO_LEVEL_FULL / US_BUDGET_UI_CONFIG_VOLUME_STEPS;
    (void)tap(US_PAD_DOWN); // master: a step down takes a step from each
    (void)tap(US_PAD_LEFT);
    const uint32_t less = (US_BUDGET_UI_CONFIG_VOLUME_STEPS - 1u) * full / US_BUDGET_UI_CONFIG_VOLUME_STEPS;
    US_TEST_CHECK(c->music == less && c->se == less && c->voice == less && us_ui_requests() == US_UI_REQ_CONFIG);
    (void)tap(US_PAD_DOWN); // music: another step down, two steps from full
    (void)tap(US_PAD_RIGHT);
    (void)tap(US_PAD_LEFT);
    US_TEST_CHECK(c->music == less + less - full && c->se == less && step > 0u);
    US_TEST_CHECK(select_label(US_UI_TEXT_CHARACTERS + 1u) && !us_ui_voice_muted(1));
    (void)tap(US_PAD_LEFT);
    US_TEST_CHECK(us_ui_voice_muted(1) && !us_ui_voice_muted(0) && !us_ui_voice_muted(CHARS));
    s_frame.speakers = 1u << 2u; // only speaker 2's flag set: 0 and 1 dimmed and passed over
    facts();
    US_TEST_CHECK(text_level(US_UI_TEXT_CHARACTERS) == US_BUDGET_UI_MENU_DISABLED_LEVEL &&
                  text_level(US_UI_TEXT_CHARACTERS + 1u) == US_BUDGET_UI_MENU_DISABLED_LEVEL);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(selected_label() == US_UI_TEXT_CHARACTERS + 2u);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(selected_label() == US_UI_TEXT_WINDOW && "past the speakers that may not be switched");
    s_frame.speakers = (1u << CHARS) - 1u;
    facts();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_SAVING) != UINT32_MAX);
    US_TEST_CHECK(us_ui_window_hidden() && us_ui_pauses_session());
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU);
}

// The section through the system record: saved, the settings changed, loaded back: every setting and mute restored
// and handed over.
static void test_config_roundtrip(void) {
    start();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_CONFIG));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(select_label(US_UI_TEXT_TEXT_SPEED));
    (void)tap(US_PAD_LEFT); // text speed down
    US_TEST_CHECK(select_label(US_UI_TEXT_WINDOW));
    (void)tap(US_PAD_LEFT); // the window's transparency down
    US_TEST_CHECK(select_label(US_UI_TEXT_CHARACTERS + 2u));
    (void)tap(US_PAD_LEFT); // character 2 muted
    const us_ui_config_t saved = *us_ui_config();
    (void)tap(US_PAD_CANCEL);
    (void)run_request();
    ui_restart(); // the first boot's settings again
    US_TEST_CHECK(us_ui_config()->text_speed != saved.text_speed && us_ui_config()->window != saved.window &&
                  !us_ui_voice_muted(2));
    (void)us_ui_requests();
    us_save_start(US_SAVE_SYSTEM_LOAD, NULL);
    us_save_outcome_t out;
    for (uint32_t f = 0; f < FRAMES && us_save_update(&out); f++) {
    }
    US_TEST_CHECK(out.err == US_OK && us_ui_requests() == US_UI_REQ_CONFIG);
    const us_ui_config_t *c = us_ui_config();
    US_TEST_CHECK(c->text_speed == saved.text_speed && c->auto_wait == saved.auto_wait && c->music == saved.music &&
                  c->effects == saved.effects && c->window == saved.window && us_ui_voice_muted(2) &&
                  !us_ui_voice_muted(1));
}

// A config section's fields as a test writes them.
typedef struct section_t {
    uint32_t speed;
    uint32_t wait;
    uint32_t vol;
    uint32_t flags;
    uint32_t layout;
    uint32_t window;
    uint32_t master; // layout 3's master volume, layout 2's first byte of zero
    uint32_t zero;
    uint32_t mutes;
    uint64_t key;     // every muted character's
    uint32_t cut;     // bytes cut off its end
    uint32_t version; // its layout (0: this build's, 3)
} section_t;

// Writes config section `f` and checks it against ui's reader: `want` from its check, and no setting changed by it.
static void read_check(section_t f, us_err_t want) {
    uint8_t buf[64];
    us_serial_t w;
    us_serial_writer(&w, buf, sizeof buf);
    us_serial_put_u32(&w, f.speed);
    us_serial_put_u32(&w, f.wait);
    const uint32_t bytes[8] = {f.vol, f.vol, f.vol, f.flags, f.layout, f.window, f.master, f.zero};
    for (uint32_t i = 0; i < 8u; i++) {
        us_serial_put_u8(&w, (uint8_t)bytes[i]);
    }
    us_serial_put_u32(&w, f.mutes);
    for (uint32_t i = 0; i < f.mutes; i++) {
        us_serial_put_u64(&w, f.key);
    }
    const us_ui_config_t before = *us_ui_config();
    us_serial_t r;
    us_serial_reader(&r, buf, w.pos - f.cut);
    US_TEST_CHECK(us_ui_config_read_layout(&r, false, f.version != 0u ? f.version : 3u) == want);
    US_TEST_CHECK(us_ui_config()->text_speed == before.text_speed && us_ui_config()->music == before.music);
}

// The reader's checks: a speed or auto setting beyond its table, a volume (the master's too) or the window's
// transparency beyond its steps, an unknown flag or layout, a non-zero pad, more mutes than characters, a short section
// (US_E_SAVE_CORRUPT); a key the table lacks (US_E_SAVE_REVISION); a good section passes. Layout 2, the one before the
// copy's rows (ruling LR-286 (c)), is read: its pad byte where layout 3 keeps the master volume, its flags only the
// first two, its muted keys (voice prefixes then) dropped whatever they are; applied, the new rows take their first
// boot's values.
static void test_config_read(void) {
    start();
    const uint32_t v = US_BUDGET_UI_CONFIG_VOLUME_STEPS;
    read_check(
        (section_t){.speed = SPEEDS - 1u, .wait = 7, .vol = v, .flags = 31, .master = v, .mutes = 1, .key = 0xC1},
        US_OK);
    read_check((section_t){.vol = v, .flags = 32, .master = v}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .master = v + 1u}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .mutes = 2, .key = 0xBF, .version = 2}, US_OK);
    read_check((section_t){.vol = v, .flags = 4, .version = 2}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .master = 1, .version = 2}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .flags = 3, .mutes = CHARS + 1u, .key = 0xBF, .version = 2}, US_E_SAVE_CORRUPT);
    uint8_t buf[64];
    us_serial_t w;
    us_serial_writer(&w, buf, sizeof buf);
    us_serial_put_u32(&w, 1);
    us_serial_put_u32(&w, 2);
    const uint8_t old[8] = {(uint8_t)(v - 1u), (uint8_t)v, (uint8_t)v, 2u, 0, 1, 0, 0}; // music a step down, effects
    for (uint32_t i = 0; i < 8u; i++) {
        us_serial_put_u8(&w, old[i]);
    }
    us_serial_put_u32(&w, 1);
    us_serial_put_u64(&w, 0x5151u); // a voice prefix's key of layout 2
    us_serial_t r;
    us_serial_reader(&r, buf, w.pos);
    US_TEST_CHECK(us_ui_config_read_layout(&r, true, 2u) == US_OK && r.pos == w.pos);
    const us_ui_config_t *c = us_ui_config();
    US_TEST_CHECK(c->text_speed == 1u && c->auto_wait == 2u && c->effects && c->window == 1u && !c->voice_stop &&
                  !c->choice_stops_skip && !c->choice_stops_auto && c->music == (v - 1u) * US_AUDIO_LEVEL_FULL / v &&
                  c->se == US_AUDIO_LEVEL_FULL && !us_ui_voice_muted(0) &&
                  "layout 2 migrated: the master full, the new rows their first boot's");
    read_check((section_t){.speed = SPEEDS, .vol = v}, US_E_SAVE_CORRUPT);
    read_check((section_t){.wait = US_FORMATS_SCRIPT_HEADER_AUTO_TABLE_ENTRIES, .vol = v}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v + 1u}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .flags = 0x80}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .layout = 1}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .window = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS - 1u}, US_OK);
    read_check((section_t){.vol = v, .window = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .master = v, .zero = 1}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .mutes = CHARS + 1u, .key = 0xC0}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .mutes = 1, .key = 0xC0, .cut = 1}, US_E_SAVE_CORRUPT);
    read_check((section_t){.vol = v, .mutes = 1, .key = 0xBF}, US_E_SAVE_REVISION);
}

// The modes a choice suspends (ruling LR-286 (c); b566d4fa0f3a2c1c:263-311): skip mode the menu started stops while
// the choice is up and, its answer taken, goes on unless the config says a choice stops skip; auto mode stays as it
// is unless the config says a choice stops auto, which then switches it off as the choice opens.
static void test_choice_modes(void) {
    start();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_SKIP));
    (void)tap(US_PAD_CONFIRM);
    choice_up(2);
    US_TEST_CHECK(!frame(NONE_P).skip && "no skip while the choice is up");
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_choice_take(NULL) == 0);
    US_TEST_CHECK(frame(NONE_P).skip && "skip goes on after the answer");
    (void)frame(US_PAD_CONFIRM); // a press ends skip mode
    s_frame.auto_mode = true;
    facts();
    choice_up(2);
    US_TEST_CHECK(!frame(NONE_P).auto_toggle && "auto mode stays on over a choice");
    (void)tap(US_PAD_CONFIRM);
    (void)us_ui_choice_take(NULL);
    start();
    us_serial_t r;
    uint8_t buf[64];
    us_serial_t w;
    us_serial_writer(&w, buf, sizeof buf);
    us_serial_put_u32(&w, 0);
    us_serial_put_u32(&w, 0);
    const uint8_t b[8] = {1, 1, 1, 2u | 8u | 16u, 0, 0, 1, 0}; // effects, a choice stops skip and auto
    for (uint32_t i = 0; i < 8u; i++) {
        us_serial_put_u8(&w, b[i]);
    }
    us_serial_put_u32(&w, 0);
    us_serial_reader(&r, buf, w.pos);
    US_TEST_CHECK(us_ui_config_read_layout(&r, true, 3u) == US_OK && us_ui_config()->choice_stops_skip &&
                  us_ui_config()->choice_stops_auto);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_SKIP));
    (void)tap(US_PAD_CONFIRM);
    choice_up(2);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_choice_take(NULL) == 0);
    US_TEST_CHECK(!frame(NONE_P).skip && "a choice stops skip");
    s_frame.auto_mode = true;
    facts();
    choice_up(2);
    US_TEST_CHECK(frame(NONE_P).auto_toggle && "a choice switches auto mode off");
    s_frame.auto_mode = false;
    facts();
    US_TEST_CHECK(!frame(NONE_P).auto_toggle);
    (void)tap(US_PAD_CONFIRM);
    (void)us_ui_choice_take(NULL);
}

// The tests, called through this table: one by one (each its own frame, not inlined into one).
static void (*const k_tests[])(void) = {
    test_choice_modes,   test_config_screen,    test_config_values,
    test_config_volumes, test_config_roundtrip, test_config_read,
};

int main(void) {
    ge_start();
    us_gpu_frame_end();
    for (size_t i = 0; i < sizeof k_tests / sizeof k_tests[0]; i++) {
        k_tests[i]();
    }
    return us_test_result("test_ui_config");
}
