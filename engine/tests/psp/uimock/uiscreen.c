// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The interface mock-ups' ui screens (main.c's SEC_UI; ui.md section 2): the runtime's own ui booted from the package
// as app boots it (its interface texts, the save list's strings, its layout with the menus' art items, the script
// directory's speakers and speeds; the cache over the loader, pumped on this thread, serving the art's and the
// choices' pictures), brought to a screen through ui's public calls only - the frame's facts, the title, a choice
// opened as play opens one, pad presses - each followed by frames until the cache has read what ui asked for and ui's
// requests have ended, and drawn by us_ui_draw over a backdrop as the scene, in a frame ordered as app orders one. ui's
// save and load requests run as app runs them (dlg and save booted, us_ui_dialogs in gpu's overlay), on the
// emulator's memory stick, which the driver keeps outside the repository.

#include <stdio.h>

#include "cache/cache.h"
#include "dlg/dlg.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "loader/loader.h"
#include "pad/pad.h"
#include "save/save.h"
#include "sys/sys.h"
#include "ui/ui.h"
#include "uimock.h"

#define GAME_TITLE "Utsusemi ui mock-ups" // the save dialogs' title ui keeps (none is opened here)
#define SETTLE_MAX                                                                                                     \
    6000u            // the frames a command waits for the cache and ui's requests, at most (the slot scan's 64 loads)
#define SETTLED   2u // the frames in a row with nothing being read or requested that settle it
#define SITE_ARGS 4u // a site's arguments: its kind (formats.toml key.site kind; 0: none), file low, file high, src
#define ARGS_MAX  (2u + 3u * US_LIMIT_CHOICE_OPTIONS) // the longest command's arguments: a choice's

// A ui screen's commands, in order: each a head word (its kind | its argument words << 8) and its arguments. After the
// last the frame is drawn once more and dumped.
enum {
    UI_BACKDROP = 1, // [k]: backdrop k as the scene under ui's draw from now on
    UI_FRAME = 2,    // [facts, speakers(, scene site, comment site)]: the frame's facts from now on (us_ui_frame_t:
                     // FACT_* bits, its speakers, the SAVE_INFO sites of a save's lines, SITE_ARGS words each),
                     // handed to ui by frames until it settles
    UI_TITLE = 3,    // []: the title shown (us_ui_title)
    UI_CHOICE = 4,   // [unit, n, pages[n], pictures[n], places[n]]: unit's choice opened as play opens one (choice_open
                     // with its option pages, choice_pictures where pictures[0] is not 0, the first choice_take)
    UI_PRESS = 5,    // [buttons]: a frame with the US_PAD_* buttons held, then frames with none until ui settles
    UI_EXPECT = 6,   // [screen]: the screen that takes the pad now must be `screen` (us_ui_screen_t)
    UI_SLOTS = 7,    // []: the slot index into uimock.txt: each manual slot that holds a save, its state and when it
                     // was written (uimock.slot.<k>, uimock.slot_date.<k> YYYYMMDD, uimock.slot_time.<k> hhmmss)
};

// UI_FRAME's facts, bits (us_ui_frame_t's fields of those names).
enum {
    FACT_SESSION = 1u << 0u,
    FACT_SAVE_OK = 1u << 1u,
    FACT_LOAD_OK = 1u << 2u,
    FACT_EXTRA = 1u << 3u,
    FACT_AUTO = 1u << 4u,
    FACT_SKIPPING = 1u << 5u,
};

static bool s_up; // ui booted (at the first ui screen)
static us_text_block_t s_texts;
static us_ui_frame_t s_facts;
static const uint8_t *s_scene;
static us_text_block_t s_choice; // the open choice's block (in the unit block buffer while it is up)

// Asset `index` of class `cls` read whole into a buffer `a` takes, its bytes in *bytes (as app's ui_asset).
static bool resident(us_mem_arena_t *a, uint32_t cls, uint32_t index, us_dma_buf_t *dst, uint32_t *bytes) {
    us_pack_asset_t pa;
    if (us_pack_locate(US_PACK_ID(cls, index), &pa) != US_OK || us_mem_arena_take_dma(a, pa.size, dst) != US_OK ||
        !uimock_read_asset(&pa, dst)) {
        return false;
    }
    *bytes = pa.size;
    return true;
}

// `n` rounded up to a whole section of the script directory (each 64-aligned, as a unit block's).
static uint32_t section_aligned(uint32_t n) {
    const uint32_t a = US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES;
    return (n + a - 1u) / a * a;
}

// The script directory (the script class's asset 0) into a block of its own size: its header in *h and its speakers'
// records ([script.character], after the files, units and curves, each section 64-aligned) in *chars.
static bool directory(us_script_header_t *h, const uint8_t **chars) {
    us_pack_asset_t a;
    void *base = NULL;
    if (us_pack_locate(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 0u), &a) != US_OK || a.size < sizeof(us_script_header_t) ||
        us_sys_mem_alloc(section_aligned(a.size), &base) != US_OK) {
        return false;
    }
    const us_dma_buf_t buf = {base, section_aligned(a.size)};
    if (!uimock_read_asset(&a, &buf)) {
        return false;
    }
    us_script_header_read(base, h);
    const uint32_t at = section_aligned((uint32_t)sizeof(us_script_header_t)) +
                        section_aligned(h->files * (uint32_t)sizeof(us_script_file_t)) +
                        section_aligned(h->units * (uint32_t)sizeof(us_script_unit_t)) +
                        section_aligned(h->curves * (uint32_t)sizeof(us_script_curve_t));
    *chars = (const uint8_t *)base + at;
    return h->speeds > 0u && at + h->characters * (uint32_t)sizeof(us_script_character_t) <= a.size;
}

// gpu's overlay (us_gpu_set_overlay): ui's running request driven one frame, as app's overlay drives it.
static void overlay(uint32_t fb) {
    (void)fb;
    us_ui_dialogs();
}

// ui booted as app boots it (app.c modules): the loader and the cache's table, save, the interface texts and the save
// list's strings (the text class's assets 0 and 1), the layout (the ui class's asset 0: its menus' art items; the
// window's pieces are not read, no ui screen draws the window), the directory's speakers and speeds, the circle as the
// confirm button over `text`, then the cache's pool from the largest block left (as app's pool, no floor).
static bool boot(us_text_t *text) {
    us_mem_arena_t loader;
    us_mem_arena_t cache;
    us_mem_arena_t save;
    us_mem_arena_t ui;
    us_script_header_t h;
    const uint8_t *chars = NULL;
    us_dma_buf_t texts = {NULL, 0};
    us_dma_buf_t strings = {NULL, 0};
    us_dma_buf_t layout = {NULL, 0};
    uint32_t texts_bytes = 0;
    uint32_t strings_bytes = 0;
    uint32_t layout_bytes = 0;
    if (!uimock_arena(US_BUDGET_LOADER_BYTES, &loader) || !uimock_arena(US_BUDGET_CACHE_BYTES, &cache) ||
        !uimock_arena(US_BUDGET_SAVE_BYTES, &save) || !uimock_arena(US_BUDGET_UI_BYTES, &ui) ||
        us_loader_init(&loader) != US_OK || us_save_init(&save) != US_OK || !directory(&h, &chars) ||
        !resident(&ui, US_ASSET_CLASS_TEXT, 0u, &texts, &texts_bytes) ||
        us_text_block(texts.ptr, texts_bytes, &s_texts) != US_OK ||
        (us_pack_count(US_ASSET_CLASS_TEXT) > 1u &&
         !resident(&ui, US_ASSET_CLASS_TEXT, 1u, &strings, &strings_bytes)) ||
        !resident(&ui, US_ASSET_CLASS_UI, 0u, &layout, &layout_bytes)) {
        return false;
    }
    const us_ui_setup_t setup = {.text = text,
                                 .texts = &s_texts,
                                 .characters = chars,
                                 .character_count = h.characters,
                                 .speeds = h.speeds,
                                 .game_title = GAME_TITLE,
                                 .strings = strings_bytes != 0u ? (const uint8_t *)strings.ptr : NULL,
                                 .strings_bytes = strings_bytes,
                                 .cross_confirms = false,
                                 .layout = layout.ptr,
                                 .layout_bytes = layout_bytes};
    us_dlg_init(); // the system's settings every request hands the utility (app's boot)
    if (us_ui_init(&setup, &ui) != US_OK) {
        return false;
    }
    us_gpu_set_overlay(overlay); // ui's requests driven after each frame's list, before its swap (app's overlay)
    uint32_t blocks = us_sys_mem_max_free() / US_FORMATS_META_BLOCK;
    void *pool = NULL;
    while (blocks > 0u && us_sys_mem_alloc(blocks * US_FORMATS_META_BLOCK, &pool) != US_OK) {
        blocks--;
    }
    uimock_put("uimock.pool_blocks", blocks);
    return blocks > 0u && us_cache_init(&cache, pool, blocks * US_FORMATS_META_BLOCK, 0u) == US_OK;
}

// The loader's work done on this thread (its thread's body, us_loader_step, until it has none).
static void pump(void) {
    for (uint32_t n = 0; n < 100000u && us_loader_step(); n++) {
    }
}

// A frame of a ui screen as app's frame orders it (app_frame.c): the pad's sample `held` to ui, the cache's frame
// begun, ui's facts, the scene (its backdrop, else black) and ui's draw, the list finished by the GE, then the
// loader's reads of what ui asked for. Its back buffer in *back; false on the cache's or ui's error.
static bool frame(uint32_t held, uint32_t *back) {
    const us_pad_t pad = {.held = held};
    (void)us_ui_input(&pad);
    (void)us_ui_requests(); // none acted on: the screen is what ui shows
    us_gpu_frame_begin();
    *back = us_gpu_back_buffer().offset;
    const uint32_t list = us_gpu_list_number();
    const us_err_t err = us_cache_frame_begin(list, us_gpu_list_done(list - 1u) ? list - 1u : list - 2u);
    us_ui_frame(&s_facts);
    const us_gpu_rect_t all = {0, 0, (int16_t)US_VRAM_SCREEN_W, (int16_t)US_VRAM_SCREEN_H};
    us_gpu_fill(&all, 0xFF000000u);
    if (s_scene != NULL) {
        uimock_backdrop(s_scene);
    }
    us_ui_draw();
    us_gpu_frame_end();
    us_gpu_drain();
    pump();
    return err == US_OK && us_ui_error() == US_OK;
}

// Frames with no button held until, for SETTLED frames in a row, the cache reads nothing (ui's pictures resident and
// drawn) and no request of ui's runs or waits, at most SETTLE_MAX; false when it does not settle or a frame fails.
static bool settle(uint32_t *back) {
    uint32_t quiet = 0;
    for (uint32_t n = 0; n < SETTLE_MAX && quiet < SETTLED; n++) {
        if (!frame(0u, back)) {
            return false;
        }
        quiet = us_cache_stats().loading == 0u && !us_ui_request_running() ? quiet + 1u : 0u;
    }
    return quiet >= SETTLED;
}

// UI_CHOICE's arguments `a` (`n` words): the unit's block read into `block`, its choice opened with its option pages
// as play's CHOICE opens one (choice_open; no fade), its pictures handed over (choice_pictures) and the options up for
// input (the first choice_take).
static bool choice(const us_dma_buf_t *block, const uint32_t *a, uint32_t n) {
    us_pack_asset_t pa;
    const uint32_t count = n >= 2u ? a[1] : 0u;
    if (count == 0u || count > US_LIMIT_CHOICE_OPTIONS || n != 2u + 3u * count ||
        us_pack_locate(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 1u + a[0]), &pa) != US_OK || pa.size > block->bytes ||
        !uimock_read_asset(&pa, block) || us_text_block(block->ptr, pa.size, &s_choice) != US_OK) {
        return false;
    }
    us_ui_choice_open(NULL, &s_choice, a + 2u, count, 0u, 0u, 0u);
    if (a[2u + count] != 0u) {
        us_ui_choice_pictures(NULL, a + 2u + count, a + 2u + 2u * count, count);
    }
    (void)us_ui_choice_take(NULL);
    return us_ui_error() == US_OK;
}

// A site key from its SITE_ARGS arguments `a` (kind, file low, file high, src).
static void site(const uint32_t *a, us_key_site_t *out) {
    *out = (us_key_site_t){.file = (uint64_t)a[2] << 32u | a[1], .src = a[3], .kind = (uint8_t)a[0]};
}

// The slot index into uimock.txt (UI_SLOTS).
static void slots(void) {
    uimock_put("uimock.slots_known", us_save_slots_known() ? 1u : 0u);
    for (uint32_t k = 0; k < US_SAVE_SLOTS; k++) {
        const us_save_slot_t *e = us_save_slot(k);
        if (e->state == US_SAVE_SLOT_EMPTY) {
            continue;
        }
        const us_save_date_t *d = &e->written;
        char key[40];
        (void)snprintf(key, sizeof key, "uimock.slot.%u", (unsigned)k);
        uimock_put(key, (uint32_t)e->state);
        (void)snprintf(key, sizeof key, "uimock.slot_date.%u", (unsigned)k);
        uimock_put(key, (uint32_t)d->year * 10000u + (uint32_t)d->month * 100u + d->day);
        (void)snprintf(key, sizeof key, "uimock.slot_time.%u", (unsigned)k);
        uimock_put(key, (uint32_t)d->hour * 10000u + (uint32_t)d->minute * 100u + d->second);
    }
}

// Command `kind` with its `n` arguments `a`; false for one that fails (UI_EXPECT's screen put beside it).
static bool command(const uimock_ui_t *ui, uint32_t kind, const uint32_t *a, uint32_t n, uint32_t *back) {
    switch (kind) {
    case UI_BACKDROP:
        s_scene = n == 1u && a[0] < UIMOCK_SLOTS ? ui->backdrops[a[0]] : NULL;
        return s_scene != NULL;
    case UI_FRAME:
        if (n != 2u && n != 2u + 2u * SITE_ARGS) {
            return false;
        }
        s_facts = (us_ui_frame_t){.session = (a[0] & FACT_SESSION) != 0u,
                                  .save_ok = (a[0] & FACT_SAVE_OK) != 0u,
                                  .load_ok = (a[0] & FACT_LOAD_OK) != 0u,
                                  .extra = (a[0] & FACT_EXTRA) != 0u,
                                  .auto_mode = (a[0] & FACT_AUTO) != 0u,
                                  .skipping = (a[0] & FACT_SKIPPING) != 0u,
                                  .speakers = a[1]};
        if (n > 2u) {
            site(a + 2u, &s_facts.scene);
            site(a + 2u + SITE_ARGS, &s_facts.comment);
        }
        return settle(back); // ui takes the facts at its next frame, as app hands them over each frame
    case UI_TITLE:
        us_ui_title();
        return n == 0u && settle(back);
    case UI_CHOICE:
        return choice(ui->block, a, n) && settle(back);
    case UI_PRESS:
        return n == 1u && frame(a[0], back) && settle(back);
    case UI_EXPECT:
        uimock_put("uimock.ui_screen", (uint32_t)us_ui_screen());
        return n == 1u && (uint32_t)us_ui_screen() == a[0];
    case UI_SLOTS:
        slots();
        return n == 0u;
    default:
        return false;
    }
}

bool uimock_ui_run(const uimock_ui_t *ui, uint32_t k, const uint8_t *body, uint32_t bytes) {
    if (!s_up) {
        s_up = boot(ui->text);
        uimock_put("uimock.ui_boot", s_up ? 1u : 0u);
        if (!s_up) {
            return false;
        }
    }
    uint32_t back = 0;
    for (uint32_t i = 0; i + 4u <= bytes;) {
        const uint32_t head = us_le32(body + i);
        const uint32_t n = head >> 8u;
        uint32_t a[ARGS_MAX];
        if (n > ARGS_MAX || i + 4u * (1u + n) > bytes) {
            uimock_put("uimock.screen_failed", k);
            return false;
        }
        for (uint32_t w = 0; w < n; w++) {
            a[w] = us_le32(body + i + 4u * (1u + w));
        }
        if (!command(ui, head & 0xFFu, a, n, &back)) {
            uimock_put("uimock.screen_failed", k);
            uimock_put("uimock.screen_item", i / 4u);
            return false;
        }
        i += 4u * (1u + n);
    }
    if (!frame(0u, &back)) {
        uimock_put("uimock.screen_failed", k);
        return false;
    }
    char name[32];
    (void)snprintf(name, sizeof name, "uimock_s%u.raw", (unsigned)k);
    uimock_put("uimock.screen", k);
    return uimock_dump(back, name);
}
