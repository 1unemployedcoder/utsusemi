// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The menus' art (ui.md section 2; formats.toml [ui.art]; ruling LR-261): the art items the layout holds after its
// pieces, kept from boot, and their pictures, which the cache loads when a screen of them is open: each is preloaded
// (pinned) as the screen opens and, once resident, needed every frame it is drawn (us_cache_need: pinned for the frame
// and the next), so a screen whose pictures are not all resident yet is not drawn from them: ui holds the last frame on
// screen meanwhile (us_ui_holds_frame, a bounded wait), then its provisional list. An item is drawn as the rectangle of
// its picture's full frame it names, 1:1, a sprite per tile it meets.

#include "base/us_assert.h"
#include "cache/cache.h"
#include "gen/us_vram.h"
#include "pack/pack.h"
#include "ui/ui_int.h"

#define ITEM_BYTES  16u
#define ART_BYTES   24u
#define LAYOUT_HEAD ((uint32_t)sizeof(us_ui_layout_t))
#define TILE_PX     US_FORMATS_META_TILE_8888_BLOCK_PX
#define TILE_GUTTER ((int32_t)US_FORMATS_META_TILE_8888_GUTTER_PX)
#define TILE_LOAD   US_FORMATS_META_TILE_8888_PAYLOAD_PX
#define TILE_LOG2   7u
#define GREY4       0x01010101u
#define NATIVE16    ((US_CANVAS_SCALE_DEN << 16u) / US_CANVAS_SCALE_NUM)
#define CANVAS16    (1u << 16u)
#define ASSETS      16u // the pictures one screen's items name, at most
_Static_assert((1u << TILE_LOG2) == TILE_PX, "a tile's side as the GE's power of two");

typedef struct state_t {
    us_ui_art_t item[US_FORMATS_UI_ART_MAX];
    uint32_t count;
    // the open art screen's pictures: their asset ids and, while resident this frame, the cache's pictures
    us_ui_screen_t screen;
    uint32_t asset[ASSETS];
    const us_cache_pic_t *pic[ASSETS];
    uint32_t assets;
    bool ready;
    bool refused; // the cache refused a picture of the open screen: its provisional list until it opens again
    // this frame holds the last one on screen (us_ui_holds_frame), for `wait` frames in a row so far (at most
    // runtime.ui.params.art.wait_frames); the openings that showed their provisional list past that bound
    bool hold;
    uint32_t wait;
    uint32_t late;
} state_t;

static state_t s;

// The screen whose items role `role` belongs to.
static us_ui_screen_t screen_of(uint32_t role) {
    if (role <= US_FORMATS_UI_ART_ROLES_TITLE_EXIT ||
        (role >= US_FORMATS_UI_ART_ROLES_TITLE_GALLERY && role <= US_FORMATS_UI_ART_ROLES_TITLE_BACK)) {
        return US_UI_SCREEN_TITLE; // its first column and the second, which its Extra button opens
    }
    if (role <= US_FORMATS_UI_ART_ROLES_MENU_EXIT) {
        return US_UI_SCREEN_MENU;
    }
    if (role <= US_FORMATS_UI_ART_ROLES_CONFIG_VOICE) {
        return US_UI_SCREEN_CONFIG;
    }
    if (role >= US_FORMATS_UI_ART_ROLES_MUSIC_BG) {
        return US_UI_SCREEN_MUSIC;
    }
    if (role >= US_FORMATS_UI_ART_ROLES_GALLERY_BG) {
        return US_UI_SCREEN_GALLERY; // the CG pages' and the scene replay's (the viewer draws over the first)
    }
    if (role >= US_FORMATS_UI_ART_ROLES_CONFIRM_YES) {
        return US_UI_SCREEN_CONFIRM; // the question's buttons: loaded with the screens it is asked on
    }
    if (role >= US_FORMATS_UI_ART_ROLES_SAVE_BG) {
        return US_UI_SCREEN_SAVE;
    }
    return US_UI_SCREEN_NONE; // the backlog's (not drawn from the copy's art yet)
}

// Whether item `it` is drawn on screen `screen`: its own, or the question's on the title, the in-game menu and the save
// screen, where it is asked (ruling LR-286 (a); the save screen's before a save over a slot that holds one).
static bool on_screen(const us_ui_art_t *it, us_ui_screen_t screen) {
    const us_ui_screen_t own = screen_of(it->role);
    return own == screen ||
           (own == US_UI_SCREEN_CONFIRM &&
            (screen == US_UI_SCREEN_TITLE || screen == US_UI_SCREEN_MENU || screen == US_UI_SCREEN_SAVE));
}

us_err_t us_ui_menuart_set(const uint8_t *layout, uint32_t bytes) {
    s = (state_t){.screen = US_UI_SCREEN_NONE};
    if (layout == NULL || bytes < LAYOUT_HEAD) {
        return US_OK; // a package without a layout: the provisional lists
    }
    us_ui_layout_t head;
    us_ui_layout_read(layout, &head);
    if (head.art > US_FORMATS_UI_ART_MAX || bytes != LAYOUT_HEAD + ITEM_BYTES * head.count + ART_BYTES * head.art) {
        return US_E_VM_BAD_HEADER;
    }
    for (uint32_t k = 0; k < head.art; k++) {
        us_ui_art_t it;
        us_ui_art_read(layout + LAYOUT_HEAD + (size_t)ITEM_BYTES * head.count + (size_t)ART_BYTES * k, &it);
        if (it.role > US_FORMATS_UI_ART_ROLES_MUSIC_LIST || it.state > 2u || it.w == 0u || it.h == 0u) {
            s.count = 0;
            return US_E_VM_BAD_HEADER;
        }
        s.item[k] = it;
    }
    s.count = head.art;
    return US_OK;
}

int32_t us_ui_menuart_find(uint32_t role, uint32_t state) {
    for (uint32_t k = 0; k < s.count; k++) {
        if (s.item[k].role == role && s.item[k].state == state) {
            return (int32_t)k;
        }
    }
    return -1;
}

const us_ui_art_t *us_ui_menuart_item(uint32_t k) {
    US_ASSERT(k < s.count);
    return &s.item[k];
}

uint32_t us_ui_menuart_count(void) {
    return s.count;
}

bool us_ui_menuart_has(us_ui_screen_t screen) {
    for (uint32_t k = 0; k < s.count; k++) {
        if (screen_of(s.item[k].role) == screen) {
            return true;
        }
    }
    return false;
}

// The asset id of item `it`'s picture.
static uint32_t asset_of(const us_ui_art_t *it) {
    return US_PACK_ID(US_ASSET_CLASS_UI, (uint32_t)it->asset);
}

// Opens screen `screen`'s pictures: each preloaded and pinned (one the cache refuses leaves the screen to the
// provisional list until it opens again).
static void open(us_ui_screen_t screen) {
    s.screen = screen;
    s.assets = 0;
    s.ready = false;
    s.refused = false;
    for (uint32_t k = 0; k < s.count; k++) {
        if (!on_screen(&s.item[k], screen)) {
            continue;
        }
        const uint32_t id = asset_of(&s.item[k]);
        bool known = false;
        for (uint32_t i = 0; i < s.assets; i++) {
            known = known || s.asset[i] == id;
        }
        if (!known && s.assets < ASSETS) {
            s.asset[s.assets++] = id;
            s.refused = s.refused || us_cache_preload(id, 0u, true) != US_OK;
        }
    }
}

bool us_ui_menuart_frame(us_ui_screen_t screen) {
    if (screen != s.screen) {
        if (!us_ui_menuart_has(screen)) {
            s.screen = US_UI_SCREEN_NONE;
            s.assets = 0;
            s.ready = false;
            return false;
        }
        open(screen);
    }
    bool all = s.assets > 0u && !s.refused;
    for (uint32_t i = 0; i < s.assets && !s.refused; i++) {
        const us_cache_pic_t *pic = NULL;
        s.pic[i] = NULL;
        if (us_cache_held(s.asset[i], &pic) != US_CACHE_RESIDENT) {
            all = false;
            s.refused = us_cache_preload(s.asset[i], 0u, true) != US_OK; // asked again: an evicted one comes back
            continue;
        }
        if (us_cache_need(s.asset[i], &pic) != US_OK || pic == NULL) {
            all = false;
            continue;
        }
        const us_asset_picture_t *h = &pic->head;
        all = all && h->format == 0u && h->frames == 1u && (h->stored_scale == NATIVE16 || h->stored_scale == CANVAS16);
        s.pic[i] = pic;
    }
    s.ready = all;
    return all;
}

void us_ui_menuart_close(void) {
    s.screen = US_UI_SCREEN_NONE;
    s.assets = 0;
    s.ready = false;
}

void us_ui_menuart_hold(bool missing) {
    // a screen whose art is being read never shows its provisional list meanwhile (the owner's pass of 2026-12-18):
    // the last frame stays on screen, at most the bound's frames in a row; past them the list shows, counted once
    const bool coming = missing && s.screen != US_UI_SCREEN_NONE && s.assets > 0u && !s.refused && !s.ready;
    const uint32_t bound = US_BUDGET_UI_ART_WAIT_FRAMES;
    s.hold = coming && s.wait < bound;
    s.late += coming && s.wait == bound ? 1u : 0u;
    s.wait = coming ? (s.wait <= bound ? s.wait + 1u : s.wait) : 0u;
}

bool us_ui_holds_frame(void) {
    return s.hold;
}

uint32_t us_ui_art_late(void) {
    return s.late;
}

// The picture of item `it` this frame (NULL: not resident).
static const us_cache_pic_t *pic_of(const us_ui_art_t *it) {
    const uint32_t id = asset_of(it);
    for (uint32_t i = 0; i < s.assets; i++) {
        if (s.asset[i] == id) {
            return s.pic[i];
        }
    }
    return NULL;
}

void us_ui_picture_rect(const us_cache_pic_t *pic, int32_t sx, int32_t sy, int32_t w, int32_t h, int32_t x, int32_t y,
                        uint32_t level) {
    const us_asset_picture_t *ph = &pic->head;
    us_gpu_modulate(level * GREY4);
    uint32_t k = 0;
    for (uint32_t ty = 0; ty < ph->tiles_y; ty++) {
        for (uint32_t tx = 0; tx < ph->tiles_x; tx++, k++) {
            // the tile's stored pixels in the full frame's coordinates
            const int32_t fx0 = ph->crop_x + (int32_t)(tx * TILE_LOAD);
            const int32_t fy0 = ph->crop_y + (int32_t)(ty * TILE_LOAD);
            const int32_t fx1 =
                ph->crop_x + (int32_t)(tx * TILE_LOAD + TILE_LOAD < ph->w ? tx * TILE_LOAD + TILE_LOAD : ph->w);
            const int32_t fy1 =
                ph->crop_y + (int32_t)(ty * TILE_LOAD + TILE_LOAD < ph->h ? ty * TILE_LOAD + TILE_LOAD : ph->h);
            const int32_t ax0 = fx0 > sx ? fx0 : sx;
            const int32_t ay0 = fy0 > sy ? fy0 : sy;
            const int32_t ax1 = fx1 < sx + w ? fx1 : sx + w;
            const int32_t ay1 = fy1 < sy + h ? fy1 : sy + h;
            if (ax1 <= ax0 || ay1 <= ay0) {
                continue;
            }
            const us_dma_buf_t block = us_cache_tile(pic, k);
            const us_gpu_tex_t tex = {.ram = &block,
                                      .offset = 0,
                                      .stride_px = TILE_PX,
                                      .log2_w = TILE_LOG2,
                                      .log2_h = TILE_LOG2,
                                      .format = US_GPU_FORMAT_8888,
                                      .swizzled = true,
                                      .linear = false};
            us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
            const us_gpu_rect_t r = {(int16_t)(x + ax0 - sx), (int16_t)(y + ay0 - sy), (int16_t)(x + ax1 - sx),
                                     (int16_t)(y + ay1 - sy)};
            const us_gpu_rect_t uv = {(int16_t)(TILE_GUTTER + ax0 - fx0), (int16_t)(TILE_GUTTER + ay0 - fy0),
                                      (int16_t)(TILE_GUTTER + ax1 - fx0), (int16_t)(TILE_GUTTER + ay1 - fy0)};
            us_gpu_sprite(&r, &uv);
        }
    }
}

void us_ui_menuart_draw_part(uint32_t item, const us_gpu_rect_t *part, int32_t x, int32_t y, uint32_t level) {
    US_ASSERT(item < s.count);
    const us_ui_art_t *it = &s.item[item];
    const us_cache_pic_t *pic = pic_of(it);
    const int32_t w = part->x1 < (int32_t)it->w ? part->x1 - part->x0 : (int32_t)it->w - part->x0;
    const int32_t h = part->y1 < (int32_t)it->h ? part->y1 - part->y0 : (int32_t)it->h - part->y0;
    if (pic == NULL || level == 0u || w <= 0 || h <= 0) {
        return;
    }
    us_ui_picture_rect(pic, it->sx + part->x0, it->sy + part->y0, w, h, x, y, level);
}

void us_ui_menuart_draw(uint32_t item, int32_t x, int32_t y, uint32_t level) {
    US_ASSERT(item < s.count);
    const us_ui_art_t *it = &s.item[item];
    const us_cache_pic_t *pic = pic_of(it);
    if (pic == NULL || level == 0u) {
        return;
    }
    us_ui_picture_rect(pic, it->sx, it->sy, it->w, it->h, x, y, level);
}
