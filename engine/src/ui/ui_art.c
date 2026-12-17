// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The interface pieces (ui.md section 2; formats.toml [ui.layout] and [asset.picture]): the layout the converter wrote
// as the ui class's asset 0 checked item by item, and each piece's picture checked as one 8888 frame at native scale
// whose tiles lie in its bytes and cover its rectangle, which lies on the screen; the ADV frame and the NVL backdrop
// become the window's panel pictures text draws 1:1 (us_text_set_panel), at the layout's place plus the picture's crop.

#include "gen/us_vram.h"
#include "ui/ui_int.h"

// The 16.16 stored scale of a picture at native scale (the source's own pixels): the converter's, rounded down
// (psp.resample scale16).
#define NATIVE16    ((US_CANVAS_SCALE_DEN << 16u) / US_CANVAS_SCALE_NUM)
#define TILE_BYTES  (US_FORMATS_META_TILE_8888_BLOCK_PX * US_FORMATS_META_TILE_8888_BLOCK_PX * 4u)
#define ITEM_BYTES  16u
#define ART_BYTES   24u // a [ui.art] item
#define LAYOUT_HEAD ((uint32_t)sizeof(us_ui_layout_t))
_Static_assert(US_FORMATS_UI_LAYOUT_PIECES_ADV_FRAME == US_WINDOW_ADV &&
                   US_FORMATS_UI_LAYOUT_PIECES_NVL_FRAME == US_WINDOW_NVL &&
                   US_FORMATS_UI_LAYOUT_PIECES_MAX == US_TEXT_PANELS,
               "a piece's number is the window style whose panel it is");

// Piece `buf` of `bytes` bytes placed by `item` as a panel picture into *out, with the item's text colours; false when
// the picture is not one the runtime draws 1:1 or its rectangle leaves the screen.
static bool picture(const us_dma_buf_t *buf, uint32_t bytes, const us_ui_layout_item_t *item, us_text_panel_t *out) {
    const int32_t x = item->x;
    const int32_t y = item->y;
    if (buf == NULL || buf->ptr == NULL || bytes < (uint32_t)sizeof(us_asset_picture_t) || bytes > buf->bytes) {
        return false;
    }
    us_asset_picture_t h;
    us_asset_picture_read(buf->ptr, &h);
    const uint32_t payload = US_FORMATS_META_TILE_8888_PAYLOAD_PX;
    const uint64_t tiles = (uint64_t)h.tiles_x * h.tiles_y;
    if (h.format != 0u || h.frames != 1u || h.stored_scale != NATIVE16 || h.w == 0u || h.h == 0u ||
        (uint32_t)h.tiles_x * payload < h.w || (uint32_t)h.tiles_y * payload < h.h || h.tile_offset % 16u != 0u ||
        h.tile_offset + tiles * (uint64_t)(TILE_BYTES) > bytes || h.crop_x < 0 || h.crop_y < 0) {
        return false;
    }
    const int32_t x0 = x + h.crop_x;
    const int32_t y0 = y + h.crop_y;
    if (x0 < 0 || y0 < 0 || x0 + (int32_t)h.w > (int32_t)US_VRAM_SCREEN_W ||
        y0 + (int32_t)h.h > (int32_t)US_VRAM_SCREEN_H) {
        return false;
    }
    *out = (us_text_panel_t){.buf = buf,
                             .tile_offset = h.tile_offset,
                             .x = (int16_t)x0,
                             .y = (int16_t)y0,
                             .w = h.w,
                             .h = h.h,
                             .tiles_x = h.tiles_x,
                             .tiles_y = h.tiles_y,
                             .colour = item->colour,
                             .shadow = item->shadow};
    return true;
}

us_err_t us_ui_art(const uint8_t *layout, uint32_t bytes, const us_dma_buf_t *pieces, const uint32_t *piece_bytes,
                   uint32_t count, us_text_panel_t out[US_TEXT_PANELS], uint32_t *set) {
    *set = 0;
    if (layout == NULL || bytes < LAYOUT_HEAD) {
        return US_E_VM_BAD_HEADER;
    }
    us_ui_layout_t head;
    us_ui_layout_read(layout, &head);
    if (head.count != count || count > US_FORMATS_UI_LAYOUT_PIECES_MAX || head.art > US_FORMATS_UI_ART_MAX ||
        bytes != LAYOUT_HEAD + ITEM_BYTES * count + ART_BYTES * head.art) { // the menus' art items after the pieces'
        return US_E_VM_BAD_HEADER;
    }
    uint32_t seen = 0;
    for (uint32_t k = 0; k < count; k++) {
        us_ui_layout_item_t item;
        us_ui_layout_item_read(layout + LAYOUT_HEAD + (size_t)ITEM_BYTES * k, &item);
        if (item.piece >= US_FORMATS_UI_LAYOUT_PIECES_MAX || (seen & (1u << item.piece)) != 0u ||
            !picture(&pieces[k], piece_bytes[k], &item, &out[item.piece])) {
            return US_E_VM_BAD_HEADER;
        }
        seen |= 1u << item.piece;
    }
    *set = seen;
    return US_OK;
}
