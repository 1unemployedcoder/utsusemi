// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of ui's interface pieces (C-TEST-1; ui.md section 2, formats.toml [ui.layout] and [asset.picture]):
// us_ui_art turns the layout and its pieces' pictures into the window's panel pictures by window style, at the
// layout's place plus the picture's crop, and refuses every layout and picture the format does not allow. Synthetic
// layouts and picture headers only.

#include <stdint.h>

#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "ui/ui.h"
#include "us_test.h"

#define TILE   (128u * 128u * 4u)
#define OFFSET 2048u
#define NATIVE ((US_CANVAS_SCALE_DEN << 16u) / US_CANVAS_SCALE_NUM)

static uint8_t s_pic[2][OFFSET + 12u * TILE] US_ALIGNED(64);
static uint8_t s_layout[sizeof(us_ui_layout_t) + (size_t)16u * 3u];

static void put16(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8u);
}

static void put32(uint8_t *p, uint32_t v) {
    put16(p, v);
    put16(p + 2, v >> 16u);
}

// A picture's header fields the tests vary (formats.toml [asset.picture]).
typedef struct pic_t {
    uint32_t w, h;   // stored pixels
    int32_t cx, cy;  // the crop
    uint32_t tx, ty; // tiles across and down
    uint32_t format, frames, scale;
} pic_t;

// Picture header `q` at `p`, its tiles from OFFSET.
static void picture(uint8_t *p, pic_t q) {
    us_test_fill(p, 0, 48);
    put16(p, q.w);
    put16(p + 2, q.h);
    put32(p + 4, q.scale);
    put16(p + 8, (uint32_t)q.cx);
    put16(p + 10, (uint32_t)q.cy);
    put16(p + 12, q.w + (uint32_t)q.cx);
    put16(p + 14, q.h + (uint32_t)q.cy);
    p[16] = (uint8_t)q.format;
    p[17] = (uint8_t)q.tx;
    p[18] = (uint8_t)q.ty;
    p[19] = (uint8_t)q.frames;
    put32(p + 28, OFFSET);
}

// The layout of `count` items (piece, x, y).
static uint32_t layout(uint32_t count, const uint32_t (*items)[3]) {
    put16(s_layout, count);
    put16(s_layout + 2, 0);
    put16(s_layout + 4, 0); // no gallery
    put16(s_layout + 6, 0);
    for (uint32_t k = 0; k < count; k++) {
        uint8_t *at = s_layout + sizeof(us_ui_layout_t) + (size_t)16u * k;
        put16(at, items[k][0]);
        put16(at + 2, 0);
        put16(at + 4, items[k][1]);
        put16(at + 6, items[k][2]);
        put32(at + 8, 0xFF000000u + k); // the window's text over it: colour, shadow
        put32(at + 12, 0xFFFFFF00u + k);
    }
    return (uint32_t)sizeof(us_ui_layout_t) + 16u * count;
}

static us_dma_buf_t s_buf[2];
static uint32_t s_bytes[2];

static void reset(void) {
    for (uint32_t k = 0; k < 2u; k++) {
        s_buf[k] = (us_dma_buf_t){s_pic[k], (uint32_t)sizeof s_pic[k]};
        s_bytes[k] = (uint32_t)sizeof s_pic[k];
    }
    picture(s_pic[0], (pic_t){472, 84, 0, 0, 4, 1, 0, 1, NATIVE});
    picture(s_pic[1], (pic_t){464, 252, 2, 3, 4, 3, 0, 1, NATIVE});
}

static us_err_t art(uint32_t bytes, uint32_t count, us_text_panel_t *out, uint32_t *set) {
    return us_ui_art(s_layout, bytes, s_buf, s_bytes, count, out, set);
}

static void test_pieces_become_panels(void) {
    const uint32_t items[2][3] = {{US_FORMATS_UI_LAYOUT_PIECES_NVL_FRAME, 6, 7},
                                  {US_FORMATS_UI_LAYOUT_PIECES_ADV_FRAME, 4, 184}};
    // the layout's order is the pictures' (ids 1, 2): here the backdrop first
    reset();
    picture(s_pic[0], (pic_t){464, 252, 2, 3, 4, 3, 0, 1, NATIVE});
    picture(s_pic[1], (pic_t){472, 84, 0, 0, 4, 1, 0, 1, NATIVE});
    us_text_panel_t out[US_TEXT_PANELS] = {0};
    uint32_t set = 0;
    US_TEST_CHECK(art(layout(2, items), 2, out, &set) == US_OK && set == 3u);
    const us_text_panel_t *nvl = &out[US_WINDOW_NVL];
    US_TEST_CHECK(nvl->buf == &s_buf[0] && nvl->x == 8 && nvl->y == 10 && nvl->w == 464 && nvl->h == 252 &&
                  "the layout's place plus the crop");
    US_TEST_CHECK(nvl->tiles_x == 4u && nvl->tiles_y == 3u && nvl->tile_offset == OFFSET);
    US_TEST_CHECK(nvl->colour == 0xFF000000u && nvl->shadow == 0xFFFFFF00u && "the item's text colours");
    const us_text_panel_t *adv = &out[US_WINDOW_ADV];
    US_TEST_CHECK(adv->buf == &s_buf[1] && adv->x == 4 && adv->y == 184 && adv->w == 472 && adv->h == 84);
    US_TEST_CHECK(art(layout(0, items), 0, out, &set) == US_OK && set == 0u && "no pieces: the fills");
}

static void test_bad_layouts(void) {
    us_text_panel_t out[US_TEXT_PANELS] = {0};
    uint32_t set = 7;
    const uint32_t two[2][3] = {{0, 4, 184}, {0, 8, 10}};
    reset();
    US_TEST_CHECK(art(layout(2, two), 2, out, &set) == US_E_VM_BAD_HEADER && set == 0u && "a piece twice");
    const uint32_t unknown[1][3] = {{US_FORMATS_UI_LAYOUT_PIECES_MAX, 4, 184}};
    US_TEST_CHECK(art(layout(1, unknown), 1, out, &set) == US_E_VM_BAD_HEADER && "an unknown piece");
    const uint32_t one[1][3] = {{0, 4, 184}};
    US_TEST_CHECK(art(layout(1, one), 2, out, &set) == US_E_VM_BAD_HEADER && "a count other than the pictures'");
    US_TEST_CHECK(art(layout(1, one) - 1u, 1, out, &set) == US_E_VM_BAD_HEADER && "a short layout");
    US_TEST_CHECK(us_ui_art(NULL, 0, s_buf, s_bytes, 0, out, &set) == US_E_VM_BAD_HEADER && "no layout");
}

static void test_bad_pictures(void) {
    us_text_panel_t out[US_TEXT_PANELS] = {0};
    uint32_t set = 0;
    const uint32_t one[1][3] = {{0, 4, 184}};
    const uint32_t bytes = layout(1, one);
    reset();
    US_TEST_CHECK(art(bytes, 1, out, &set) == US_OK && set == 1u && "the control");
    picture(s_pic[0], (pic_t){472, 84, 0, 0, 4, 1, 1, 1, NATIVE});
    US_TEST_CHECK(art(bytes, 1, out, &set) == US_E_VM_BAD_HEADER && set == 0u && "a T8 picture");
    picture(s_pic[0], (pic_t){472, 84, 0, 0, 4, 1, 0, 2, NATIVE});
    US_TEST_CHECK(art(bytes, 1, out, &set) == US_E_VM_BAD_HEADER && "two frames");
    picture(s_pic[0], (pic_t){472, 84, 0, 0, 4, 1, 0, 1, 1u << 16u});
    US_TEST_CHECK(art(bytes, 1, out, &set) == US_E_VM_BAD_HEADER && "at canvas scale, not native");
    picture(s_pic[0], (pic_t){472, 84, 0, 0, 3, 1, 0, 1, NATIVE});
    US_TEST_CHECK(art(bytes, 1, out, &set) == US_E_VM_BAD_HEADER && "tiles short of the rectangle");
    reset();
    s_bytes[0] = OFFSET + 3u * TILE;
    US_TEST_CHECK(art(bytes, 1, out, &set) == US_E_VM_BAD_HEADER && "tiles past the bytes");
    reset();
    const uint32_t low[1][3] = {{0, 4, 189}};
    US_TEST_CHECK(art(layout(1, low), 1, out, &set) == US_E_VM_BAD_HEADER && "off the screen's bottom");
}

int main(void) {
    test_pieces_become_panels();
    test_bad_layouts();
    test_bad_pictures();
    return us_test_result("test_ui_art");
}
