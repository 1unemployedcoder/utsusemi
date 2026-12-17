// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// INV-SCR-13
// Host tests of the gallery (C-TEST-1; ui.md section 2 Gallery, formats.toml [ui.gallery], ADR-0075, ADR-0076) in the
// app's frames over a hand-made package (synthetic data only, G-DATA-1): the title's Extra button only once its global
// flag is set, after load; the column it opens with the music room only once one of its flags is; a CG entry taken only
// once one of its pictures was seen (a bit of one of the commands showing it set in the seen registry), a locked one
// drawn as its frame alone; the cursor and the pages; the viewer showing only the seen pictures, centred, the D-pad's
// pan, a wide picture's own pan, the crossfade, the close back to the page; a scene replay taken only once its flag is
// set, its session from its unit offering no save, its end back to the replay's page; a definition that is not one.

#include "ui/ui_int.h"
#include "us_test_app.h"

enum {
    TX = 2, // the art sheet's tiles across
    W = 30, // a thumbnail's width and height on the screen
    H = 20,
    ROW_W = 40, // an art item's rectangle
    ROW_H = 10,
    COL_X = 100, // the title's column
    COL_Y = 60,
    STEP = 14,
    GAL_FLAG = 220,
    MUSIC_FLAG = 222,
    REPLAY_FLAG = 150,
    BITS = 64,
};

#define R(r) US_FORMATS_UI_ART_ROLES_##r
#define FADE (US_BUDGET_UI_GALLERY_FADE_MS * US_BUDGET_APP_FRAME_RATE_FPS / 1000u)

static uint8_t s_sheet[64u * 1024u * 3u];
static uint8_t s_normal[64u * 1024u * 13u]; // 4 x 3 tiles: a 480 x 360 picture (the copy's screen at 3/8)
static uint8_t s_wide[64u * 1024u * 16u];   // 5 x 3 tiles: a 542 x 360 one (wider than the copy's screen)
static uint8_t s_layout[sizeof(us_ui_layout_t) + (size_t)24u * 64u];
static uint8_t s_def[512];
static uint32_t s_def_bytes;

static uint32_t item(uint32_t at, uint32_t role, uint32_t state, int32_t x, int32_t y, uint32_t sx, uint32_t a0) {
    uint8_t *p = s_layout + sizeof(us_ui_layout_t) + (size_t)24u * at;
    p[0] = (uint8_t)role;
    p[1] = (uint8_t)state;
    us_test_put16(p + 2, 1u); // the art sheet: the ui class's asset 1
    us_test_put16(p + 4, (uint32_t)x);
    us_test_put16(p + 6, (uint32_t)y);
    us_test_put16(p + 8, sx);
    us_test_put16(p + 10, 0u);
    us_test_put16(p + 12, ROW_W);
    us_test_put16(p + 14, ROW_H);
    us_test_put32(p + 16, a0);
    us_test_put32(p + 20, 0u);
    return at + 1u;
}

// The layout: the title's two columns, the CG pages' and the replay's art; the gallery's definition the ui class's
// asset 2.
static uint32_t layout(void) {
    static const uint32_t title[] = {R(TITLE_NEW_GAME), R(TITLE_CONTINUE), R(TITLE_LOAD), R(TITLE_EXTRA),
                                     R(TITLE_GALLERY),  R(TITLE_CONFIG),   R(TITLE_EXIT)};
    static const uint32_t extra[] = {R(TITLE_CG), R(TITLE_REPLAY), R(TITLE_MUSIC), R(TITLE_BACK)};
    uint32_t n = item(0, R(TITLE_BG), 0, 0, 0, 0, 0);
    for (uint32_t i = 0; i < sizeof title / sizeof title[0]; i++) {
        for (uint32_t st = 0; st < 2u; st++) {
            n = item(n, title[i], st, COL_X, COL_Y + STEP * (int32_t)i, st * ROW_W, 0);
        }
    }
    for (uint32_t i = 0; i < sizeof extra / sizeof extra[0]; i++) {
        for (uint32_t st = 0; st < 2u; st++) {
            n = item(n, extra[i], st, COL_X, COL_Y + STEP * (int32_t)i, st * ROW_W, 0);
        }
    }
    n = item(n, R(GALLERY_BG), 0, 0, 0, 0, 0);
    for (uint32_t page = 0; page < 2u; page++) {
        for (uint32_t st = 0; st < 2u; st++) {
            n = item(n, R(GALLERY_TAB), st, 300 + 14 * (int32_t)page, 2, st * ROW_W, page);
        }
    }
    n = item(n, R(GALLERY_FRAME), 0, -1, -1, 0, 0); // its place: the offset from a thumbnail's
    n = item(n, R(REPLAY_BG), 0, 0, 0, 0, 0);
    for (uint32_t st = 0; st < 2u; st++) {
        n = item(n, R(REPLAY_TAB), st, 300, 2, st * ROW_W, 0);
    }
    n = item(n, R(REPLAY_FRAME), 0, -1, -1, 0, 0);
    n = item(n, R(MUSIC_BG), 0, 0, 0, 0, 0);
    for (uint32_t st = 0; st < 2u; st++) { // the buttons' list: as shown, under the cursor
        n = item(n, R(MUSIC_LIST), st, 10, 20, st * ROW_W, 0);
    }
    us_test_put16(s_layout, 0u);
    us_test_put16(s_layout + 2, n);
    us_test_put16(s_layout + 4, 2u); // the gallery's definition
    us_test_put16(s_layout + 6, 0u);
    return n;
}

static uint32_t put_entry(uint32_t at, uint32_t page, uint32_t slot, uint32_t contents, uint32_t first, uint32_t sy,
                          int32_t x, int32_t y) {
    uint8_t *p = s_def + at;
    p[0] = (uint8_t)page;
    p[1] = (uint8_t)slot;
    us_test_put16(p + 2, contents);
    us_test_put16(p + 4, first);
    us_test_put16(p + 6, 1u); // the art sheet
    us_test_put16(p + 8, 100u);
    us_test_put16(p + 10, sy);
    us_test_put16(p + 12, (uint32_t)x);
    us_test_put16(p + 14, (uint32_t)y);
    return at + 16u;
}

static uint32_t put_content(uint32_t at, uint32_t picture, uint32_t first_bit, uint32_t bits) {
    us_test_put32(s_def + at, US_PACK_ID(US_ASSET_CLASS_UI, picture));
    us_test_put32(s_def + at + 4u, first_bit);
    us_test_put16(s_def + at + 8u, bits);
    us_test_put16(s_def + at + 10u, 0u);
    return at + 12u;
}

// The definition: four CG entries (three on page 0 at slots 0, 1 and 5; one on page 1), their five pictures (entry 0's
// the normal one, seen by bit 3, and the wide one, seen by bit 4 or 5; entry 1's by bit 7; entry 2's by none; entry 3's
// by bit 9), one scene replay (its flag REPLAY_FLAG, unit 1), three tracks (the second one the package lacks; the
// third in the second column).
static uint32_t definition(void) {
    us_test_fill(s_def, 0, sizeof s_def);
    us_test_put16(s_def + 0, 4u); // entries
    us_test_put16(s_def + 2, 1u); // replays
    us_test_put16(s_def + 4, 5u); // contents
    us_test_put16(s_def + 6, 3u); // tracks
    us_test_put32(s_def + 8, 5u); // bits
    s_def[12] = 2;                // pages
    s_def[13] = 1;                // replay pages
    s_def[14] = W;                // thumb_w, thumb_h, replay_w, replay_h
    s_def[15] = H;
    s_def[16] = W;
    s_def[17] = H;
    us_test_put16(s_def + 18, GAL_FLAG);
    us_test_put16(s_def + 20, 221u);
    us_test_put16(s_def + 22, MUSIC_FLAG);
    uint32_t at = 32u;
    at = put_entry(at, 0, 0, 2, 0, 0, 20, 40);
    at = put_entry(at, 0, 1, 1, 2, 30, 60, 40);
    at = put_entry(at, 0, 5, 1, 3, 60, 20, 80);
    at = put_entry(at, 1, 0, 1, 4, 90, 20, 40);
    uint8_t *r = s_def + at; // the replay
    r[0] = 0;
    r[1] = 0;
    us_test_put16(r + 2, REPLAY_FLAG);
    us_test_put16(r + 4, 1u);
    us_test_put16(r + 6, 1u);
    us_test_put16(r + 8, 170u);
    us_test_put16(r + 10, 0u);
    us_test_put16(r + 12, 20u);
    us_test_put16(r + 14, 40u);
    at += 16u;
    at = put_content(at, 3, 0, 1);
    at = put_content(at, 4, 1, 2);
    at = put_content(at, 3, 3, 1);
    at = put_content(at, 3, 4, 0);
    at = put_content(at, 3, 4, 1);
    static const uint32_t tracks[3][5] = {{3, 0, 0, 20, 4}, {0, 0, 4, 20, 4}, {4, 21, 0, 19, 4}}; // stream, rect
    for (uint32_t k = 0; k < 3u; k++, at += 12u) {
        us_test_put32(s_def + at, tracks[k][0] != 0u ? US_PACK_ID(US_ASSET_CLASS_UI, tracks[k][0]) : 0u);
        for (uint32_t f = 0; f < 4u; f++) {
            us_test_put16(s_def + at + 4u + (size_t)2u * f, tracks[k][1 + f]);
        }
    }
    static const uint32_t bits[5] = {3, 4, 5, 7, 9};
    for (uint32_t i = 0; i < 5u; i++, at += 4u) {
        us_test_put32(s_def + at, bits[i]);
    }
    return at;
}

// A picture of `tx` x `ty` tiles whose frame is w x h (its payload's top-left part).
static uint32_t viewer_picture(uint8_t *out, uint32_t room, uint32_t tx, uint32_t ty, uint32_t w, uint32_t h) {
    const uint32_t bytes = us_test_picture(out, room, 0, tx, ty, 1, 3);
    us_test_put16(out + 0, w);
    us_test_put16(out + 2, h);
    us_test_put16(out + 12, w);
    us_test_put16(out + 14, h);
    return bytes;
}

// The package: the layout, the art sheet, the definition, the two viewer pictures; unit 0 waits (the title's), unit 1
// (the replay's) ends at once.
static void gallery_package(void) {
    const uint32_t items = layout();
    s_def_bytes = definition();
    static us_test_asset_t ui[5];
    const uint32_t sheet = us_test_picture(s_sheet, sizeof s_sheet, 0, TX, 1, 1, 7);
    const uint32_t normal = viewer_picture(s_normal, sizeof s_normal, 4, 3, 480, 360);
    const uint32_t wide = viewer_picture(s_wide, sizeof s_wide, 5, 3, 542, 360);
    ui[0] = (us_test_asset_t){s_layout, (uint32_t)sizeof(us_ui_layout_t) + 24u * items, 0};
    ui[1] = (us_test_asset_t){s_sheet, sheet, us_test_picture_meta(s_sheet, 0)};
    ui[2] = (us_test_asset_t){s_def, s_def_bytes, 0};
    ui[3] = (us_test_asset_t){s_normal, normal, us_test_picture_meta(s_normal, 0)};
    ui[4] = (us_test_asset_t){s_wide, wide, us_test_picture_meta(s_wide, 0)};
    s_ui_assets = ui;
    s_ui_count = 5;
    s_seen_bits = BITS;
    s_words = 0;
    OP(US_OP_WAIT, 5000, 0);
    emit(US_OP_END, NULL, 0);
    s_words_b = 0;
    s_code_b[s_words_b++] = US_OP_END;
    US_TEST_CHECK(package());
}

// ---- the frames ----------------------------------------------------------------------------------------------------

static void flag(uint32_t n) {
    us_app_self()->play.vm.gflag[n / 32u] |= 1u << (n % 32u);
}

static void seen(uint32_t bit) {
    us_app_self()->play.seen[bit / 32u] |= 1u << (bit % 32u);
}

static void frames(uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
}

static void press(uint32_t buttons) {
    s_h.held = buttons;
    frames(1);
    s_h.held = 0;
    frames(1);
}

static bool title_up(void) {
    return us_app_view().state == US_APP_TITLE && us_ui_screen() == US_UI_SCREEN_TITLE;
}

// Boots the package to the title, its art resident.
static void boot_title(void) {
    gallery_package();
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(title_up, 300);
    frames(10);
    US_TEST_CHECK(title_up());
}

// The roles of the frame's art prims in order into out; their count.
static uint32_t roles(uint32_t *out, uint32_t room) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n && n < room; i++) {
        if (l->p[i].kind == US_UI_PRIM_ART) {
            out[n++] = us_ui_menuart_item(l->p[i].index)->role;
        }
    }
    return n;
}

static bool shows_role(uint32_t role) {
    uint32_t r[64];
    const uint32_t n = roles(r, 64);
    for (uint32_t i = 0; i < n; i++) {
        if (r[i] == role) {
            return true;
        }
    }
    return false;
}

// The role of the frame's button art in its second state (under the cursor); UINT32_MAX: none.
static uint32_t selected_role(void) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_ART && us_ui_menuart_item(l->p[i].index)->state == 1u &&
            us_ui_menuart_item(l->p[i].index)->role != R(GALLERY_TAB)) {
            return us_ui_menuart_item(l->p[i].index)->role;
        }
    }
    return UINT32_MAX;
}

static bool select_role(uint32_t role) {
    for (uint32_t k = 0; k < 16u && selected_role() != role; k++) {
        press(US_PAD_DOWN);
    }
    return selected_role() == role;
}

// The frame's gallery prims: count; the `k`th's prim into *out.
static uint32_t gallery_prims(uint32_t k, us_ui_prim_t *out) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_GALLERY) {
            if (n == k && out != NULL) {
                *out = l->p[i];
            }
            n++;
        }
    }
    return n;
}

// The frames' art prims of role GALLERY_FRAME (the locked entries) and their places.
static uint32_t frames_at(int32_t *xs, int32_t *ys, uint32_t room) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n && n < room; i++) {
        if (l->p[i].kind == US_UI_PRIM_ART && us_ui_menuart_item(l->p[i].index)->role == R(GALLERY_FRAME)) {
            xs[n] = l->p[i].x;
            ys[n++] = l->p[i].y;
        }
    }
    return n;
}

// Whether the in-game menu's provisional list (the test layout has no menu art) shows its selected button with label
// `label`: the selected button's frame is followed by its label's run.
static bool selected_label_is(uint32_t label) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i + 1u < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_FILL && l->p[i].abgr == US_BUDGET_UI_CHOICE_COLOUR_SELECTED &&
            l->p[i + 1u].kind == US_UI_PRIM_TEXT) {
            return l->p[i + 1u].index == label;
        }
    }
    return false;
}

// From the title to the CG pages (the gallery's flag set first).
static void open_cg(void) {
    flag(GAL_FLAG);
    frames(2);
    US_TEST_CHECK(select_role(R(TITLE_GALLERY)) && "the Extra button to select");
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(select_role(R(TITLE_CG)));
    press(US_PAD_CONFIRM);
    frames(10);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_GALLERY);
}

// ---- the checks ----------------------------------------------------------------------------------------------------

// The title's Extra button: none until its flag is set (01b1723b5f91e89c:355-366), then after load (the extra
// chapter's place when it is not offered), the buttons below it a step further down.
static void check_title_button(void) {
    boot_title();
    US_TEST_CHECK(!shows_role(R(TITLE_GALLERY)) && "no Extra button before its flag");
    flag(GAL_FLAG);
    frames(2);
    uint32_t r[16];
    const uint32_t n = roles(r, 16);
    US_TEST_CHECK(n == 7u && r[0] == R(TITLE_BG) && r[3] == R(TITLE_LOAD) && r[4] == R(TITLE_GALLERY) &&
                  r[5] == R(TITLE_CONFIG) && "the Extra button after load, config after it");
}

// The column Extra opens: CG, scene replay, back; the music room once one of its flags is set; Cancel back to the
// title with Extra selected.
static void check_extra_column(void) {
    boot_title();
    flag(GAL_FLAG);
    frames(2);
    US_TEST_CHECK(select_role(R(TITLE_GALLERY)));
    press(US_PAD_CONFIRM);
    uint32_t r[16];
    uint32_t n = roles(r, 16);
    US_TEST_CHECK(n == 4u && r[1] == R(TITLE_CG) && r[2] == R(TITLE_REPLAY) && r[3] == R(TITLE_BACK) &&
                  "the second column without the music room");
    flag(MUSIC_FLAG);
    frames(2);
    n = roles(r, 16);
    US_TEST_CHECK(n == 5u && r[3] == R(TITLE_MUSIC) && "the music room once one of its flags is set");
    press(US_PAD_CANCEL);
    US_TEST_CHECK(title_up() && selected_role() == R(TITLE_GALLERY) && "Cancel: the title, Extra selected");
}

// The JP copy's rule (01b1723b5f91e89c:395, :430-459 of its census): Extra once either flag is set, CG and the scene
// replay with the gallery's flag, the music room with its own.
static void check_flags(void) {
    boot_title();
    flag(MUSIC_FLAG);
    frames(2);
    US_TEST_CHECK(select_role(R(TITLE_GALLERY)) && "Extra once the music room's flag alone is set");
    press(US_PAD_CONFIRM);
    uint32_t r[16];
    const uint32_t n = roles(r, 16);
    US_TEST_CHECK(n == 3u && r[1] == R(TITLE_MUSIC) && r[2] == R(TITLE_BACK) &&
                  "no CG or scene replay before the gallery's flag");
}

// The CG pages: an entry is taken once one of its pictures was seen; the locked ones are their frames; the cursor
// moves between the open ones; L and R the pages.
static void check_pages(void) {
    boot_title();
    seen(5); // entry 0's wide picture
    open_cg();
    us_ui_prim_t p;
    US_TEST_CHECK(gallery_prims(0, &p) == 1u && p.index == US_PACK_ID(US_ASSET_CLASS_UI, 1u) && p.x == 20 &&
                  p.y == 40 && p.r.x0 == 100 + W + 1 && p.r.y0 == 0 && "entry 0 open, under the cursor");
    int32_t xs[4];
    int32_t ys[4];
    US_TEST_CHECK(frames_at(xs, ys, 4) == 2u && xs[0] == 59 && ys[0] == 39 && xs[1] == 19 && ys[1] == 79 &&
                  "entries 1 and 2 locked: their frames at the frame item's offset");
    seen(7); // entry 1's
    frames(1);
    press(US_PAD_RIGHT);
    US_TEST_CHECK(gallery_prims(1, &p) == 2u && p.x == 60 && p.r.x0 == 100 + W + 1 && "the cursor on entry 1");
    press(US_PAD_R);
    US_TEST_CHECK(gallery_prims(0, NULL) == 0u && frames_at(xs, ys, 4) == 1u && "page 1: entry 3 locked");
    press(US_PAD_L);
    US_TEST_CHECK(gallery_prims(0, NULL) == 2u && "page 0 again");
    press(US_PAD_CANCEL);
    US_TEST_CHECK(title_up() && selected_role() == R(TITLE_CG) && "Cancel: the second column, CG selected");
}

// Whether the viewer shows one of its pictures (not the page under its fade out) past its fade.
static bool viewer_shows(void) {
    us_ui_prim_t p;
    return us_ui_screen() == US_UI_SCREEN_VIEWER && gallery_prims(0, &p) == 1u && p.opacity == US_UI_FULL &&
           p.index != US_PACK_ID(US_ASSET_CLASS_UI, 1u);
}

// The viewer: only the seen pictures; centred; the D-pad's pan; the crossfade; the close.
static void check_viewer(void) {
    boot_title();
    seen(3); // entry 0: both pictures seen (the normal by bit 3, the wide by bit 4)
    seen(4);
    open_cg();
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_VIEWER);
    (void)frames_until(viewer_shows, 200);
    us_ui_prim_t p;
    US_TEST_CHECK(viewer_shows() && gallery_prims(0, &p) == 1u && p.index == US_PACK_ID(US_ASSET_CLASS_UI, 3u) &&
                  p.r.x0 == 0 && p.r.y0 == (360 - 272) / 2 && p.r.x1 == 480 && "the first picture, centred");
    s_h.held = US_PAD_DOWN;
    frames(10);
    s_h.held = 0;
    frames(1);
    (void)gallery_prims(0, &p);
    US_TEST_CHECK(p.r.y0 == 44 + 10 * (int32_t)US_BUDGET_UI_GALLERY_PAN_PX && "the D-pad pans the rows cut off");
    s_h.held = US_PAD_DOWN;
    frames(40);
    s_h.held = 0;
    frames(1);
    (void)gallery_prims(0, &p);
    US_TEST_CHECK(p.r.y0 == 360 - 272 && "to the picture's last row, no further");
    press(US_PAD_CONFIRM);
    for (uint32_t k = 0; k < 100u && gallery_prims(0, NULL) != 2u; k++) { // the next one's read landing
        frames(1);
    }
    us_ui_prim_t a;
    us_ui_prim_t b;
    US_TEST_CHECK(gallery_prims(0, &a) == 2u && gallery_prims(1, &b) == 2u && a.opacity == US_UI_FULL &&
                  a.index == US_PACK_ID(US_ASSET_CLASS_UI, 3u) && b.index == US_PACK_ID(US_ASSET_CLASS_UI, 4u) &&
                  b.opacity < US_UI_FULL && "the crossfade: the one before at full, the next rising over it");
    press(US_PAD_CANCEL);
    frames(FADE + 2u);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_GALLERY && "Cancel: the close, back to the page");
}

// A picture wider than the copy's screen pans by itself from its left to its right edge, 10 ms a source px
// (8ba14d69f5ae208f:197); an unseen picture of the entry is not shown.
static void check_wide(void) {
    boot_title();
    seen(5); // only the wide picture of entry 0
    open_cg();
    press(US_PAD_CONFIRM);
    (void)frames_until(viewer_shows, 200);
    us_ui_prim_t p;
    US_TEST_CHECK(gallery_prims(0, &p) == 1u && p.index == US_PACK_ID(US_ASSET_CLASS_UI, 4u) && p.r.x0 <= 1 &&
                  "the seen picture only, from its left edge");
    const uint32_t ms = 62u * US_BUDGET_UI_GALLERY_PAN_MS_PER_PX * US_CANVAS_SCALE_DEN / US_CANVAS_SCALE_NUM;
    frames(ms * US_BUDGET_APP_FRAME_RATE_FPS / 2000u);
    (void)gallery_prims(0, &p);
    US_TEST_CHECK(p.r.x0 > 20 && p.r.x0 < 42 && "half way after half its time");
    frames(ms * US_BUDGET_APP_FRAME_RATE_FPS / 2000u + 4u);
    (void)gallery_prims(0, &p);
    US_TEST_CHECK(p.r.x0 == 542 - 480 && "its right edge at the end");
    press(US_PAD_CONFIRM); // the last: the close
    frames(FADE + 2u);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_GALLERY && "after the last picture, back to the page");
}

// A scene replay: locked until its flag is set; then its session from its unit, no save offered; its end back to the
// replay's page.
static void check_replay(void) {
    boot_title();
    flag(GAL_FLAG);
    frames(2);
    US_TEST_CHECK(select_role(R(TITLE_GALLERY)));
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(select_role(R(TITLE_REPLAY)));
    press(US_PAD_CONFIRM);
    frames(10);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_GALLERY && gallery_prims(0, NULL) == 0u && "locked before its flag");
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(us_app_view().state == US_APP_TITLE && "a locked replay does nothing");
    flag(REPLAY_FLAG);
    frames(2);
    US_TEST_CHECK(gallery_prims(0, NULL) == 1u && "open once its flag is set");
    US_TEST_CHECK(us_app_stats().sessions == 0u && "no session before");
    press(US_PAD_CONFIRM);
    (void)frames_until(in_play, 50);
    frames(60);
    US_TEST_CHECK(us_app_view().state == US_APP_TITLE && us_ui_screen() == US_UI_SCREEN_GALLERY &&
                  us_ui_gallery_replaying() && "its end: back to the replay's page");
    US_TEST_CHECK(us_app_stats().sessions == 1u && "the replay's session ran");
}

// The in-game menu's Title during a scene replay: the title, not the replay's page (the original's return to the title
// ends the gallery as well: 8ba14d69f5ae208f:114-117).
static void check_replay_title(void) {
    gallery_package();
    s_words_b = 0; // the replay's unit waits a long time before its end
    s_code_b[s_words_b++] = (uint32_t)US_OP_WAIT | 2u << 8u;
    s_code_b[s_words_b++] = 60000;
    s_code_b[s_words_b++] = 0;
    s_code_b[s_words_b++] = (uint32_t)US_OP_END;
    US_TEST_CHECK(package());
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(title_up, 300);
    flag(GAL_FLAG);
    flag(REPLAY_FLAG);
    frames(2);
    US_TEST_CHECK(select_role(R(TITLE_GALLERY)));
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(select_role(R(TITLE_REPLAY)));
    press(US_PAD_CONFIRM);
    frames(4);
    press(US_PAD_CONFIRM); // the replay
    (void)frames_until(in_play, 60);
    US_TEST_CHECK(in_play() && "the replay's session runs");
    press(US_PAD_START);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU);
    for (uint32_t k = 0; k < 16u && selected_label_is(US_UI_TEXT_TITLE) == false; k++) {
        press(US_PAD_DOWN);
    }
    press(US_PAD_CONFIRM); // the question
    press(US_PAD_UP);      // Yes
    press(US_PAD_CONFIRM);
    frames(60);
    US_TEST_CHECK(us_app_view().state == US_APP_TITLE && us_ui_screen() == US_UI_SCREEN_TITLE &&
                  "the replay's Title: the title");
}

// A definition that is not one: its bytes short of its records, an entry off its pictures' run.
static void check_bad_definition(void) {
    s_def_bytes = definition();
    US_TEST_CHECK(us_ui_gallery_set(s_def, s_def_bytes) == US_OK && "the control");
    US_TEST_CHECK(us_ui_gallery_set(s_def, s_def_bytes - 1u) == US_E_VM_BAD_HEADER && "short bytes");
    us_test_put16(s_def + 32u + 4u, 5u); // entry 0's first picture past the run
    US_TEST_CHECK(us_ui_gallery_set(s_def, s_def_bytes) == US_E_VM_BAD_HEADER && "an entry off its run");
    US_TEST_CHECK(us_ui_gallery_set(NULL, 0) == US_OK && "no gallery");
}

// The frame's buttons of the music room's list: their count, the first's state into *first, the dimmed ones into *dim;
// each at its place (the list's plus its rectangle's).
static uint32_t music_parts(uint32_t *first, uint32_t *dim) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t parts = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        const us_ui_prim_t *p = &l->p[i];
        if (p->kind != US_UI_PRIM_ART || us_ui_menuart_item(p->index)->role != R(MUSIC_LIST)) {
            continue;
        }
        *first = parts == 0u ? us_ui_menuart_item(p->index)->state : *first;
        *dim += p->opacity < US_UI_FULL ? 1u : 0u;
        US_TEST_CHECK(p->x == 10 + p->r.x0 && p->y == 20 + p->r.y0 && "a button at its place");
        parts++;
    }
    return parts;
}

// The music room: each track's button in its list's picture, the selected one in its second state, one the package
// lacks dimmed and passed over; left and right between the columns; Confirm plays; Cancel back to the column.
static void check_music(void) {
    boot_title();
    flag(GAL_FLAG);
    flag(MUSIC_FLAG);
    frames(2);
    US_TEST_CHECK(select_role(R(TITLE_GALLERY)));
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(select_role(R(TITLE_MUSIC)));
    press(US_PAD_CONFIRM);
    frames(4);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MUSIC && shows_role(R(MUSIC_BG)));
    uint32_t sel_state = 9;
    uint32_t dim = 0;
    const uint32_t parts = music_parts(&sel_state, &dim);
    US_TEST_CHECK(parts == 3u && sel_state == 1u && dim == 1u && "three buttons, the first selected, one dimmed");
    press(US_PAD_DOWN); // the track below is not held: passed over
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_music_playing() == 0u && "the first track plays");
    press(US_PAD_RIGHT);
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_music_playing() == 2u && "the second column's track plays");
    press(US_PAD_CANCEL);
    US_TEST_CHECK(title_up() && selected_role() == R(TITLE_MUSIC) && us_ui_music_playing() == UINT32_MAX &&
                  "Cancel: the column, the music room selected, nothing playing");
}

// A page whose sheet the cache refuses (its entries naming a ui asset the package lacks): its provisional draw, frame
// after frame, as the menus' art does (INV-SCR-12); a viewer picture refused: the viewer closes rather than wait.
static void check_refused(void) {
    gallery_package();
    for (uint32_t k = 0; k < 4u; k++) {
        us_test_put16(s_def + 32u + (size_t)16u * k + 6u, 9u); // entry k's sheet: asset 9 of the ui class, none
    }
    const size_t picture1 = 32u + 16u * 4u + 16u + 12u; // the header, four entries, one replay, picture 0
    us_test_put32(s_def + picture1, US_PACK_ID(US_ASSET_CLASS_UI, 9u)); // picture 1's: none either
    US_TEST_CHECK(package());
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(title_up, 300);
    frames(10);
    seen(5); // entry 0's second picture, the one refused
    open_cg();
    frames(10);
    US_TEST_CHECK(gallery_prims(0, NULL) == 0u && !shows_role(R(GALLERY_BG)) && "the provisional draw, no art");
    press(US_PAD_CONFIRM);
    frames(3u * FADE + 10u);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_GALLERY && "a refused picture: the viewer closed");
}

int main(void) {
    child(check_title_button, "the title's Extra button");
    child(check_extra_column, "the column Extra opens");
    child(check_flags, "the JP copy's flags of Extra and its column");
    child(check_pages, "the CG pages");
    child(check_viewer, "the viewer");
    child(check_wide, "a wide picture's own pan");
    child(check_replay, "a scene replay");
    child(check_music, "the music room");
    child(check_replay_title, "a replay's Title");
    child(check_refused, "pictures the cache refuses");
    child(check_bad_definition, "a definition that is not one");
    return us_test_result("test_ui_gallery");
}
