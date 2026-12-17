// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host test of a choice end to end (C-TEST-1; ui.md section 3, ADR-0068, the bytecode spec's CHOICE; ruling LR-28):
// a synthetic package of one unit (a CHOICE of two option pages, then END) and a synthetic font, played by the session
// with ui's hooks registered and the pad going through ui as `app` will hand it over. ui gets the options at the
// CHOICE's start with the options window's times, shows them fading in, opens them for input at play's first poll
// (the open procedure's end), takes the player's down and Confirm; play's wait wakes on the answer at that vblank,
// stores it, logs the option in the backlog and runs the close, during which ui's overlay fades out and closes; the
// session then ends; with the screen effects off the choice has no fades. Synthetic data only (G-DATA-1).

#include "base/us_assert.h"
#include "save/save.h"
#include "ui/ui_int.h"
#include "us_test_pack.h"
#include "us_test_play.h"
#include "us_test_text.h"

#define OPT_FADE_MS 100u        // the options window's fade, each way
#define DST         0x30000000u // the variable the answer goes to: lwork 0 (bytecode type var, kind lwork)
#define FRAMES      400u

static uint32_t s_code[64];
static uint32_t s_words;
static uint8_t s_dir_image[1024];
static uint8_t s_block_image[1024];
static uint8_t s_font_table[FONT_GLYPHS * sizeof(us_font_glyph_t)];
static uint8_t s_font_page[PAGE_ASSET_BYTES];
static char s_pkg_dir[256];
static uint8_t s_ui_region[US_BUDGET_UI_BYTES] US_ALIGNED(64);
static uint8_t s_save_region[US_BUDGET_SAVE_BYTES] US_ALIGNED(64);
static uint64_t s_choice_start;
static uint64_t s_shown; // the scene time the last frame showed (ui's facts)
static uint64_t s_choice_end;
// the ui class (CHOICE_PICTURE's pictures; ruling LR-261): an empty layout, then one picture of three states
static uint8_t s_ui_layout[sizeof(us_ui_layout_t)];
static uint8_t s_ui_pic[3u * 65536u + 8192u];
static us_test_asset_t s_ui[2];
static uint32_t s_ui_count;

static void record(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx, (void)unit, (void)pc;
    if (op->code == US_OP_CHOICE) {
        s_choice_start = start_us;
        s_choice_end = end_us;
    }
}

static void emit(uint32_t code, const uint32_t *operands, uint32_t n) {
    s_code[s_words++] = code | n << 8u;
    for (uint32_t i = 0; i < n; i++) {
        s_code[s_words++] = operands[i];
    }
}

// The unit's block: the code, then (no sites, no seen rows) two choice option pages of one record each (glyphs 1 and
// 2), each section 64-byte aligned (formats.toml [unit.block]); its bytes.
static uint32_t block_image(void) {
    us_test_fill(s_block_image, 0, sizeof s_block_image);
    us_test_put32(s_block_image + 0, s_words); // code_words
    us_test_put32(s_block_image + 8, 2);       // pages
    us_test_put32(s_block_image + 12, 2);      // glyphs
    for (uint32_t i = 0; i < s_words; i++) {
        us_test_put32(s_block_image + 64u + (size_t)4u * i, s_code[i]);
    }
    uint32_t at = (64u + 4u * s_words + 63u) / 64u * 64u;
    for (uint32_t i = 0; i < 2u; i++, at += 16u) {
        us_test_put32(s_block_image + at, i);
        us_test_put16(s_block_image + at + 4u, 1);
        s_block_image[at + 6u] = US_UI_STYLE_CHOICE;
        s_block_image[at + 7u] = 0xFF;
    }
    at = (at + 63u) / 64u * 64u;
    for (uint32_t i = 0; i < 2u; i++, at += 8u) {
        us_test_put16(s_block_image + at, 1u + i);
        us_test_put16(s_block_image + at + 2u, 4);
        us_test_put16(s_block_image + at + 4u, 14);
    }
    return (at + 63u) / 64u * 64u;
}

// Writes the package (the script directory as test_play.c's, the block, the synthetic font) and boots the session
// with ui's hooks, then save and ui on its text.
static bool boot(void) {
    const uint32_t block = block_image();
    us_test_fill(s_dir_image, 0, sizeof s_dir_image);
    const uint32_t files = 64u, units = 128u, autos = 192u, speeds = 256u;
    us_test_put32(s_dir_image + 0, 1);      // units
    us_test_put32(s_dir_image + 4, 1);      // files
    us_test_put32(s_dir_image + 20, 4096);  // arena_floor
    us_test_put32(s_dir_image + 28, autos); // auto_table_offset
    us_test_put32(s_dir_image + 32, speeds);
    us_test_put32(s_dir_image + 36, 2); // skip_frames_per_page
    us_test_put32(s_dir_image + 40, 1); // speeds
    us_test_put32(s_dir_image + files + 16, 0);
    us_test_put32(s_dir_image + units + 4, US_PACK_ID(US_ASSET_CLASS_SCRIPT, 1u));
    us_test_put32(s_dir_image + units + 8, block);
    for (uint32_t w = 0; w < 8u; w++) {
        us_test_put32(s_dir_image + autos + (size_t)4u * w, 9000u);
    }
    for (uint32_t i = 0; i < FONT_GLYPHS; i++) {
        const us_font_glyph_t g = font_glyph_on(i, 1);
        write_font_glyph(s_font_table + (size_t)i * sizeof(us_font_glyph_t), &g);
    }
    write_page_header(s_font_page, 2, TILE_OFFSET);
    const us_test_asset_t script[2] = {{s_dir_image, speeds + 12u, 0}, {s_block_image, block, 1}};
    const us_test_asset_t font[2] = {{s_font_table, sizeof s_font_table, 0}, {s_font_page, sizeof s_font_page, 0}};
    us_test_package_t pkg = {0};
    us_test_fill(pkg.id, 0x5A, sizeof pkg.id);
    pkg.assets[US_ASSET_CLASS_SCRIPT] = script;
    pkg.count[US_ASSET_CLASS_SCRIPT] = 2;
    pkg.assets[US_ASSET_CLASS_FONT] = font;
    pkg.count[US_ASSET_CLASS_FONT] = 2;
    pkg.assets[US_ASSET_CLASS_UI] = s_ui;
    pkg.count[US_ASSET_CLASS_UI] = s_ui_count;
    const us_play_hooks_t hooks = {.choice_open = us_ui_choice_open,
                                   .choice_pictures = us_ui_choice_pictures,
                                   .choice_take = us_ui_choice_take,
                                   .menu_open = us_ui_menu_open,
                                   .trace = record};
    if (!us_test_tmpdir(s_pkg_dir, sizeof s_pkg_dir, "uiplay") || !us_test_package_write(s_pkg_dir, &pkg) ||
        !pt_boot(s_pkg_dir, &hooks)) {
        return false;
    }
    us_mem_arena_t sa;
    us_mem_arena_init(&sa, s_save_region, sizeof s_save_region);
    us_mem_arena_t ua;
    us_mem_arena_init(&ua, s_ui_region, sizeof s_ui_region);
    const us_ui_setup_t setup = {.text = &s_pt_play.text, .speeds = 1};
    return us_save_init(&sa) == US_OK && us_ui_init(&setup, &ua) == US_OK;
}

// One frame of `app`'s loop with the pad holding `held`: ui maps it, the session takes it, the loader's reads, the
// VM step, ui's facts at the scene time the frame shows, the clock's advance (held while ui pauses the session).
static bool s_hold_loads; // the loader's reads held back (a picture still on its way)

static us_err_t frame(uint32_t held) {
    const us_pad_t pad = {.held = held};
    const us_ui_reading_t r = us_ui_input(&pad);
    const us_play_input_t in = {
        .confirm = r.confirm, .skip = r.skip, .auto_toggle = r.auto_toggle, .blocked = r.blocked};
    us_play_input(&s_pt_play, &in);
    if (!s_hold_loads) {
        pt_pump();
    }
    us_err_t err = us_cache_frame_begin(s_pt_frame + 2u, s_pt_frame + 1u);
    const bool paused = us_ui_pauses_session();
    if (err == US_OK && !paused) {
        err = us_play_step(&s_pt_play);
    }
    s_shown = us_play_scene_time(&s_pt_play);
    const us_ui_frame_t f = {.scene_us = s_shown, .session = true};
    us_ui_frame(&f);
    us_play_advance(&s_pt_play, paused || us_play_stalled(&s_pt_play) ? 0u : 1u);
    s_pt_frame++;
    return err;
}

// The overlay's opacity in the frame ui lays out now (its first option's run; 0 when none is drawn).
static uint32_t overlay_level(void) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_OPTION) {
            return l->p[i].opacity;
        }
    }
    return 0;
}

static bool overlay_full(void) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_CHOICE) {
            return l->p[i].opacity == US_UI_FULL;
        }
    }
    return false;
}

// Runs frames with Confirm pressed every other frame until play's first poll opens the options for input (the presses
// before reach nothing); whether a frame showed the overlay between transparent and full meanwhile.
static bool run_until_up(void) {
    const us_ui_choice_t *c = us_ui_choice_state();
    bool faded_in = false;
    for (uint32_t f = 0; f < FRAMES && !c->up; f++) {
        US_TEST_CHECK(frame(US_PAD_CONFIRM * (f % 2u)) == US_OK);
        const uint32_t level = overlay_level();
        faded_in = faded_in || (level > 0u && level < US_UI_FULL);
    }
    return faded_in;
}

// The choice from its start to the session's end, through ui.
static void test_choice_through_ui(void) {
    s_words = 0;
    const uint32_t choice[] = {DST, 0, 0, 0, 0, 0, 0, 0, OPT_FADE_MS, 0, 0, 0, 0, 2, 0, 1};
    emit(US_OP_CHOICE, choice, (uint32_t)(sizeof choice / sizeof choice[0]));
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(boot());
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    const us_ui_choice_t *c = us_ui_choice_state();
    const bool faded_in = run_until_up();
    US_TEST_CHECK(c->count == 2u && c->up && c->fade_us == OPT_FADE_MS * 1000u && faded_in);
    US_TEST_CHECK(c->list.selected == 0u && c->answer == US_UI_NO_ANSWER && !us_play_ended(&s_pt_play));
    US_TEST_CHECK(overlay_level() == US_UI_FULL);
    US_TEST_CHECK(frame(US_PAD_DOWN) == US_OK && frame(0) == US_OK && c->list.selected == 1u);
    const uint64_t answered = s_shown; // the vblank of the next step: the frame shown last
    US_TEST_CHECK(frame(US_PAD_CONFIRM) == US_OK);
    US_TEST_CHECK(c->closing && s_pt_play.vm.lwork[0] == 1 && us_text_backlog_count(&s_pt_play.text) == 1u);
    for (uint32_t f = 0; f < FRAMES && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(frame(0) == US_OK);
    }
    const uint64_t fade = (uint64_t)OPT_FADE_MS * 1000u;
    US_TEST_CHECK(us_play_ended(&s_pt_play) && c->count == 0u && us_ui_error() == US_OK);
    US_TEST_CHECK(s_choice_end >= answered + fade && s_choice_end < answered + 2u * fade && s_choice_start == 0u);
}

// The same choice with the config's screen effects off (the CHOICE's doc: that switch alone zeroes its three fades):
// ui gets no fade, never shows the overlay half faded, and the close after the answer holds no fade either. The session
// of test_choice_through_ui started again on its boot.
static void test_choice_without_effects(void) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = false};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    const us_ui_choice_t *c = us_ui_choice_state();
    bool faded_in = false;
    for (uint32_t f = 0; f < FRAMES && !(c->count > 0u && c->up); f++) { // the presses reach nothing before
        US_TEST_CHECK(frame(US_PAD_CONFIRM * (f % 2u)) == US_OK);
        const uint32_t level = overlay_level();
        faded_in = faded_in || (level > 0u && level < US_UI_FULL);
    }
    US_TEST_CHECK(c->count == 2u && c->up && c->fade_us == 0u && !faded_in && overlay_level() == US_UI_FULL);
    US_TEST_CHECK(frame(0) == US_OK);
    const uint64_t answered = s_shown; // the vblank of the next step: the frame shown last
    US_TEST_CHECK(frame(US_PAD_CONFIRM) == US_OK && c->closing);
    for (uint32_t f = 0; f < FRAMES && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(frame(0) == US_OK);
    }
    // the answer's vblank, then the ADV clear's frame yield: no options fade out
    US_TEST_CHECK(us_play_ended(&s_pt_play) && s_choice_end <= answered + (uint64_t)2u * US_VM_VBLANK_US);
}

// The prims of kind `kind` in the frame ui lays out now.
static uint32_t prims_of(us_ui_prim_kind_t kind) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        n += l->p[i].kind == kind ? 1u : 0u;
    }
    return n;
}

// A choice whose CHOICE_PICTUREs name option 0's picture and, when `both`, option 1's (the same picture; the ui
// class's asset 1, three states of 84 x 126 canvas px side by side) at their places: (20, 30) and (20, 140), or with
// `above` (20, -30) and (20, 80).
static bool s_above;

static void choice_with_pictures(bool both) {
    s_words = 0;
    const uint32_t choice[] = {DST, 0, 0, 0, 0, 0, 0, 0, OPT_FADE_MS, 0, 0, 0, 0, 2, 0, 1};
    emit(US_OP_CHOICE, choice, (uint32_t)(sizeof choice / sizeof choice[0]));
    const uint32_t pic = US_PACK_ID(US_ASSET_CLASS_UI, 1u);
    const uint32_t first[] = {0, pic, 20u | (s_above ? (uint32_t)(uint16_t)-30 : 30u) << 16u};
    emit(US_OP_CHOICE_PICTURE, first, 3);
    if (both) {
        const uint32_t second[] = {1, pic, 20u | (s_above ? 80u : 140u) << 16u};
        emit(US_OP_CHOICE_PICTURE, second, 3);
    }
    emit(US_OP_END, NULL, 0);
    us_test_fill(s_ui_layout, 0, sizeof s_ui_layout);
    const uint32_t bytes = us_test_picture(s_ui_pic, (uint32_t)sizeof s_ui_pic, 0, 2, 1, 1, 9);
    s_ui[0] = (us_test_asset_t){s_ui_layout, sizeof s_ui_layout, 0};
    s_ui[1] = (us_test_asset_t){s_ui_pic, bytes, us_test_picture_meta(s_ui_pic, 0)};
    s_ui_count = 2;
}

// The Steam version's choice pictures (ruling LR-261; INV-SCR-12): the CHOICE_PICTUREs after a CHOICE reach ui through
// play's hook at the CHOICE's start; until both pictures are resident nothing is drawn and no press is taken (the
// presses of run_until_up reach nothing); then each option is its picture at its place, the selected one in its
// second state, with the PSP buttons' hint and no text button; the answer is the option the cursor is on.
// The choice's session started on a fresh boot and run until ui has the CHOICE's options.
static const us_ui_choice_t *choice_opened(void) {
    US_TEST_CHECK(boot());
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    const us_ui_choice_t *c = us_ui_choice_state();
    for (uint32_t f = 0; f < FRAMES && c->count == 0u; f++) {
        US_TEST_CHECK(frame(0) == US_OK);
    }
    return c;
}

// With the loader's reads held, the choice up and its pictures on their way: a press taken by nothing, nothing drawn.
static bool takes_nothing_while_pending(const us_ui_choice_t *c) {
    s_hold_loads = true;
    for (uint32_t f = 0; f < FRAMES && !c->up; f++) {
        US_TEST_CHECK(frame(0) == US_OK);
    }
    const bool pressed = c->up && c->pending && frame(US_PAD_CONFIRM) == US_OK && frame(0) == US_OK;
    s_hold_loads = false;
    return pressed && c->pending && c->answer == US_UI_NO_ANSWER && !c->closing &&
           prims_of(US_UI_PRIM_OPTION) + prims_of(US_UI_PRIM_CHOICE) == 0u;
}

// Frames (Confirm every other one) until the pictures are shown at full; whether a pending frame drew an option.
static bool shown_after_pending(const us_ui_choice_t *c) {
    bool blind = false;
    for (uint32_t f = 0; f < FRAMES && !(c->up && c->art && overlay_full()); f++) {
        US_TEST_CHECK(frame(US_PAD_CONFIRM * (f % 2u)) == US_OK);
        blind = blind || (c->pending && prims_of(US_UI_PRIM_OPTION) + prims_of(US_UI_PRIM_CHOICE) != 0u);
    }
    return c->up && c->art && !blind && c->answer == US_UI_NO_ANSWER;
}

// Whether every option's picture is drawn at its place (option 0 at (20, 30), option 1 at (20, 140)).
static bool at_their_places(void) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    bool ok = true;
    for (uint32_t i = 0; i < l->n; i++) {
        const us_ui_prim_t *p = &l->p[i];
        ok = ok && (p->kind != US_UI_PRIM_CHOICE || (p->x == 20 && p->y == (p->index == 0u ? 30 : 140)));
    }
    return ok;
}

static void test_choice_pictures(void) {
    choice_with_pictures(true);
    const us_ui_choice_t *c = choice_opened();
    US_TEST_CHECK(c->count == 2u && c->picture[1] == US_PACK_ID(US_ASSET_CLASS_UI, 1u));
    US_TEST_CHECK(c->place[1] == (20u | 140u << 16u) && !c->texts && "play handed ui the pictures");
    US_TEST_CHECK(takes_nothing_while_pending(c) && "a choice not shown yet takes no press");
    US_TEST_CHECK(shown_after_pending(c) && "shown once resident, nothing before");
    US_TEST_CHECK(prims_of(US_UI_PRIM_CHOICE) == 2u && prims_of(US_UI_PRIM_OPTION) == 0u &&
                  prims_of(US_UI_PRIM_TEXT) == 1u && "the pictures and the hint, no text button");
    US_TEST_CHECK(at_their_places() && "at its place");
    US_TEST_CHECK(frame(US_PAD_DOWN) == US_OK && frame(0) == US_OK && c->list.selected == 1u);
    US_TEST_CHECK(frame(US_PAD_CONFIRM) == US_OK && c->closing && s_pt_play.vm.lwork[0] == 1);
    s_ui_count = 0;
}

// With option 0 cut by the screen's top and option 1 wholly on it: the cursor on 1 from the first frame shown, Down and
// Up leaving it there, Confirm taking it.
static void cursor_on_the_shown_one(const us_ui_choice_t *c) {
    US_TEST_CHECK(c->list.selected == 1u && "the cursor on the option wholly on the screen");
    US_TEST_CHECK(frame(US_PAD_DOWN) == US_OK && frame(0) == US_OK && c->list.selected == 1u && "Down passes it");
    US_TEST_CHECK(frame(US_PAD_UP) == US_OK && frame(0) == US_OK && c->list.selected == 1u && "Up passes it");
    US_TEST_CHECK(frame(US_PAD_CONFIRM) == US_OK && c->closing && s_pt_play.vm.lwork[0] == 1);
}

// ui draws each option picture at the place it is given, signed: the converter moves a choice's options together
// into the screen (cli.placement.choice_places, ui.md section 3), so a place above the screen is not moved again; a
// choice the owner had cropped keeps options off the screen, and the cursor rests only on those wholly on it: here the
// second (the first, at y -30, is cut), from the first frame shown, Down and Up leaving it there, Confirm taking it.
static void test_choice_pictures_at_given_places(void) {
    s_above = true;
    choice_with_pictures(true);
    s_above = false;
    US_TEST_CHECK(boot());
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    const us_ui_choice_t *c = us_ui_choice_state();
    for (uint32_t f = 0; f < FRAMES && !(c->up && c->art && overlay_full()); f++) {
        US_TEST_CHECK(frame(0) == US_OK);
    }
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t seen = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_CHOICE) {
            seen++;
            US_TEST_CHECK(l->p[i].x == 20 && l->p[i].y == (l->p[i].index == 0u ? -30 : 80) && "as given");
        }
    }
    US_TEST_CHECK(seen == 2u);
    cursor_on_the_shown_one(c);
    s_ui_count = 0;
}

// One option with a picture, the other without (INV-SCR-12): the options are their texts, from the first frames.
static void test_choice_pictures_partial(void) {
    choice_with_pictures(false);
    US_TEST_CHECK(boot());
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    const us_ui_choice_t *c = us_ui_choice_state();
    (void)run_until_up();
    US_TEST_CHECK(c->up && c->texts && !c->art && !c->pending && prims_of(US_UI_PRIM_OPTION) > 0u &&
                  prims_of(US_UI_PRIM_CHOICE) == 0u && "a choice not all pictures is its texts");
    US_TEST_CHECK(frame(US_PAD_CONFIRM) == US_OK && c->closing && s_pt_play.vm.lwork[0] == 0);
    s_ui_count = 0;
}

int main(void) {
    test_choice_through_ui();
    test_choice_without_effects();
    test_choice_pictures();
    test_choice_pictures_at_given_places();
    test_choice_pictures_partial();
    return us_test_result("test_ui_play");
}
