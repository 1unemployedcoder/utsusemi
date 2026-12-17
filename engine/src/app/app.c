// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The boot (architecture.md section 8), the threads (section 5, C-THR-1), the paths, the product's loop and the hooks
// app registers with base, gpu and play. The arenas are carved before the cache's pool, the planned pool taken from
// the largest block left (INV-MEM-4, ruling LR-301), and diag and gpu come up first, so a boot that falls short of RAM
// still writes its crash record and shows its error. video and fx's particles share the media arena (spec/modules.toml
// [meta.shared]: particles never run during a movie), so a movie's start keeps fx's effects section and its end gives
// it back: the fields restart from their parameters, as after a load (ADR-0050).

#include "app/app.h"

#include "app/app_int.h"
#include "audio/audio.h"
#include "base/us_assert.h"
#include "cache/cache.h"
#include "diag/diag.h"
#include "dlg/dlg.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gpu/gpu.h"
#include "io/io.h"
#include "loader/loader.h"
#include "pack/pack.h"
#include "pad/pad.h"
#include "render/render.h"
#include "save/save.h"
#include "snd/snd.h"
#include "sys/sys.h"
#include "ui/ui.h"
#include "video/video.h"

// The manifest's sizes are the PSP's, whose pointers are 4 bytes; a 64-bit host's records grow up to twice (play's host
// harness gives its session the same room), so the host build carves each arena that many times larger.
#define ARENA_SCALE ((uint32_t)(sizeof(void *) / 4u))
// The crash record's and the end records' file names in the package's folder (system.md section 6).
#define CRASH_NAME "crash.txt"
#define END_NAME   "perf.txt"
_Static_assert(sizeof END_NAME <= sizeof CRASH_NAME, "the room left for the crash record's name fits the end file's");

// ui's "no answer" is play's (ui cannot include play.h; app registers the one as the other's hook).
_Static_assert(US_UI_NO_ANSWER == US_PLAY_NO_ANSWER, "ui's and play's no-answer values differ");

static us_app_t s;

// Each arena's size (spec/modules.toml ram_bytes, gen/us_budget.h); vm's comes from the package header.
static const uint32_t k_arena_bytes[US_APP_ARENAS] = {
    [US_APP_ARENA_DIAG] = US_BUDGET_DIAG_BYTES,          [US_APP_ARENA_GPU] = US_BUDGET_GPU_BYTES,
    [US_APP_ARENA_PACK] = US_BUDGET_PACK_BYTES,          [US_APP_ARENA_LOADER] = US_BUDGET_LOADER_BYTES,
    [US_APP_ARENA_CACHE] = US_BUDGET_CACHE_BYTES,        [US_APP_ARENA_SND] = US_BUDGET_SND_BYTES,
    [US_APP_ARENA_AUDIO] = US_BUDGET_AUDIO_BYTES,        [US_APP_ARENA_SCENE] = US_BUDGET_SCENE_BYTES,
    [US_APP_ARENA_TEXT] = US_BUDGET_TEXT_BYTES,          [US_APP_ARENA_SAVE] = US_BUDGET_SAVE_BYTES,
    [US_APP_ARENA_PLAY] = US_BUDGET_PLAY_BYTES,          [US_APP_ARENA_UI] = US_BUDGET_UI_BYTES,
    [US_APP_ARENA_MEDIA] = US_BUDGET_SHARED_MEDIA_BYTES, [US_APP_ARENA_VM] = 0u,
};

us_app_t *us_app_self(void) {
    return &s;
}

// ---- paths -------------------------------------------------------------------------------------------------------

void us_app_paths(const char *argv0, us_app_env_t *env) {
    uint32_t len = 0;
    uint32_t cut = 0; // the folder's length, its last '/' included
    while (argv0 != NULL && len < US_APP_PATH_BYTES && argv0[len] != '\0') {
        cut = argv0[len] == '/' ? len + 1u : cut;
        len++;
    }
    if (len == US_APP_PATH_BYTES || cut + (uint32_t)sizeof CRASH_NAME > US_APP_PATH_BYTES) {
        cut = 0; // no terminator within the room, or no room for the record's name: the current folder
    }
    for (uint32_t i = 0; i < cut; i++) {
        env->root[i] = argv0[i];
        env->crash[i] = argv0[i];
        env->end[i] = argv0[i];
    }
    env->root[cut] = '\0';
    for (uint32_t i = 0; i < (uint32_t)sizeof CRASH_NAME; i++) {
        env->crash[cut + i] = CRASH_NAME[i];
    }
    for (uint32_t i = 0; i < (uint32_t)sizeof END_NAME; i++) {
        env->end[cut + i] = END_NAME[i];
    }
}

// ---- the fatal path of a failed assertion (us_panic) -------------------------------------------------------------

void us_app_panic(const us_panic_t *p) {
    if (s.env.hooks.stop != NULL) {
        s.env.hooks.stop(s.env.hooks.ctx, p->err, p->file, p->line);
    }
    us_diag_crash(p->err, p->file, p->line);
    us_sys_exit();
}

// ---- boot --------------------------------------------------------------------------------------------------------

// Carves arena `which` of `bytes` (a partition block, architecture.md section 8).
static us_err_t carve(us_app_arena_t which, uint32_t bytes) {
    void *base = NULL;
    const uint32_t size = bytes * ARENA_SCALE;
    const us_err_t err = us_sys_mem_alloc(size, &base);
    if (err == US_OK) {
        us_mem_arena_init(&s.arena[which], base, size);
    }
    return err;
}

// Reads asset `id` whole into `dst` at boot, one chunk at a time (pack's reads; io allows the main thread until the
// seal). Errors: us_pack_locate's, US_E_MEM_BUDGET when it does not fit, us_pack_read's.
static us_err_t read_whole(uint32_t id, const us_dma_buf_t *dst, uint32_t *bytes) {
    us_pack_asset_t a;
    us_err_t err = us_pack_locate(id, &a);
    if (err == US_OK && a.size > dst->bytes) {
        err = US_E_MEM_BUDGET;
    }
    for (uint32_t at = 0; err == US_OK && at < a.size; at += US_IO_CHUNK_BYTES) {
        const uint32_t n = a.size - at < US_IO_CHUNK_BYTES ? a.size - at : US_IO_CHUNK_BYTES;
        err = us_pack_read(&a, at, dst, at, n);
    }
    *bytes = a.size;
    return err;
}

// The script directory (the script class's asset 0, resident from boot; ruling LR-4) in a block of its own size: no
// manifest row budgets it yet (the report's design gap). Errors: the carve's and the read's, the directory's.
static us_err_t directory(void) {
    us_pack_asset_t a;
    us_err_t err = us_pack_locate(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 0u), &a);
    void *base = NULL;
    const uint32_t room = (a.size + US_DMA_ALIGN - 1u) & ~(US_DMA_ALIGN - 1u);
    if (err == US_OK) {
        err = us_sys_mem_alloc(room, &base);
    }
    const us_dma_buf_t buf = {base, room};
    uint32_t bytes = 0;
    if (err == US_OK) {
        err = read_whole(a.id, &buf, &bytes);
    }
    if (err == US_OK) {
        err = us_play_directory_read(base, bytes, &s.header, s.curves, &s.dir);
    }
    return err;
}

// Every arena after diag's, gpu's and pack's: the rest of the manifest, then the script arena of the header's
// arena_floor. Errors: US_E_MEM_BUDGET (INV-MEM-4).
static us_err_t carve_rest(void) {
    us_err_t err = US_OK;
    for (uint32_t i = US_APP_ARENA_LOADER; i < US_APP_ARENA_VM && err == US_OK; i++) {
        err = carve((us_app_arena_t)i, k_arena_bytes[i]);
    }
    return err == US_OK ? carve(US_APP_ARENA_VM, s.header.arena_floor) : err;
}

// The cache's pool: the planned pool, the budget's (US_BUDGET_POOL_BLOCKS, which the converter's preload and
// working-set checks plan for), taken from the largest block left; fewer whole cache blocks only where that block holds
// fewer (one block less while the kernel refuses that much), at least the header's pool_floor_blocks (INV-MEM-4,
// us_cache_init's check). Ruling LR-301: blocks beyond the plan are only cache hits the plan never made, which set the
// product and the frame-counter build (whose image is larger) apart from the plan and from each other. Errors:
// US_E_MEM_BUDGET.
static us_err_t pool(void) {
    const uint32_t left = us_sys_mem_max_free() / US_FORMATS_META_BLOCK;
    uint32_t blocks = left < US_BUDGET_POOL_BLOCKS ? left : US_BUDGET_POOL_BLOCKS;
    void *base = NULL;
    us_err_t err = US_E_MEM_BUDGET;
    while (blocks > 0u && err != US_OK) {
        err = us_sys_mem_alloc(blocks * US_FORMATS_META_BLOCK, &base);
        blocks = err == US_OK ? blocks : blocks - 1u;
    }
    if (err == US_OK) {
        err = us_cache_init(&s.arena[US_APP_ARENA_CACHE], base, blocks * US_FORMATS_META_BLOCK,
                            s.header.pool_floor_blocks);
    }
    return err;
}

// The session with its text, VM and scene, play's hooks into ui and video (none for the trace oracle), and the font
// read into the text's atlas region. Errors: us_play_init's, the font's.
static us_err_t session(void) {
    us_play_hooks_t hooks = {
        .trace = us_app_op_done,
        .clock_us = s.env.test ? NULL : us_app_clock_us,
        .play_ms = us_app_play_ms,
        .ctx = &s,
    };
    if (!(s.env.test && s.env.oracle)) {
        hooks.choice_open = us_ui_choice_open;
        hooks.choice_pictures = us_ui_choice_pictures;
        hooks.choice_take = us_ui_choice_take;
        hooks.menu_open = us_ui_menu_open;
        hooks.movie_play = us_app_movie_play;
        hooks.movie_done = us_app_movie_done;
        hooks.voice_muted = us_app_voice_muted;
    }
    const us_vm_grid_t grid = {US_VM_VBLANK_US, 1u};
    us_err_t err = us_play_init(&s.play, &s.arena[US_APP_ARENA_PLAY], &s.arena[US_APP_ARENA_VM],
                                &s.arena[US_APP_ARENA_TEXT], &s.dir, grid, &hooks);
    const uint32_t fonts = us_pack_count(US_ASSET_CLASS_FONT);
    for (uint32_t i = 0; i < fonts && err == US_OK; i++) {
        us_pack_asset_t fa;
        us_dma_buf_t dst;
        uint32_t bytes = 0;
        err = us_pack_locate(US_PACK_ID(US_ASSET_CLASS_FONT, i), &fa);
        err = err == US_OK ? us_text_font_dst(&s.play.text, i, fa.size, &dst) : err;
        err = err == US_OK ? read_whole(fa.id, &dst, &bytes) : err;
    }
    return err == US_OK && fonts > 0u ? us_text_font_ready(&s.play.text) : err;
}

// The shared media arena's two users (spec/modules.toml [meta.shared] media): video's player over all of it, fx's
// particles' state from its start; and the screens' empty scene from the scene arena. Errors: us_video_init's,
// us_fx_effects_init's, the scene arena's (US_E_MEM_BUDGET).
static us_err_t media(void) {
    us_mem_arena_t *m = &s.arena[US_APP_ARENA_MEDIA];
    const us_dma_buf_t whole = {m->base, m->size};
    us_err_t err = us_video_init(&whole);
    err = err == US_OK ? us_fx_effects_init(m) : err;
    void *blank = NULL;
    err = err == US_OK ? us_mem_arena_take(&s.arena[US_APP_ARENA_SCENE], (uint32_t)sizeof(us_scene_t),
                                           (uint32_t)_Alignof(us_scene_t), &blank)
                       : err;
    s.blank = blank;
    return err == US_OK ? us_scene_init(s.blank, NULL, 0u) : err;
}

// The save sections (system.md section 1; spec/formats.toml [save.game], [save.system]) in the records' order: play's
// (position, scene, info; flags, seen), audio's (its writer is play's), fx's effects; ui registers its config.
static void sections(void) {
    us_play_save_register(&s.play);
    const us_save_section_t audio = {
        .name = "audio", .version = 1u, .write = us_play_audio_save, .read = us_play_audio_load, .ctx = &s.play};
    us_save_register(US_SAVE_GAME, &audio);
    const us_save_section_t effects = {.name = "effects",
                                       .version = us_fx_effects_version(),
                                       .write = us_fx_effects_write,
                                       .read = us_fx_effects_read,
                                       .ctx = NULL};
    us_save_register(US_SAVE_GAME, &effects);
}

// Asset `index` of class `cls` read whole into ui's arena (spec/formats.toml [text.ui]: the text class's asset 0, the
// interface text block; [text.strings]: its asset 1, the save list's strings; [ui.layout]: the ui class's asset 0 and
// its pieces' pictures after it; all resident from boot): its buffer in *dst, its bytes in *bytes. Errors:
// us_pack_locate's, the arena's (US_E_MEM_BUDGET), the read's.
static us_err_t ui_asset(uint32_t cls, uint32_t index, us_dma_buf_t *dst, uint32_t *bytes) {
    us_pack_asset_t a;
    us_err_t err = us_pack_locate(US_PACK_ID(cls, index), &a);
    err = err == US_OK ? us_mem_arena_take_dma(&s.arena[US_APP_ARENA_UI], a.size, dst) : err;
    return err == US_OK ? read_whole(a.id, dst, bytes) : err;
}

// Text asset `index` read whole into ui's arena (ui_asset).
static us_err_t text_asset(uint32_t index, us_dma_buf_t *dst, uint32_t *bytes) {
    return ui_asset(US_ASSET_CLASS_TEXT, index, dst, bytes);
}

// The interface pieces (ui.md section 2): the ui class's asset 0, the layout, and its pieces' pictures (its assets 1
// to the layout's count) read into ui's arena and set as the window's panel pictures (us_ui_art, us_text_set_panel);
// nothing when the package's ui class holds no asset (a test package); then the gallery's definition the layout names,
// read into ui's arena too. Errors: ui_asset's; US_E_VM_BAD_HEADER for an asset 0 that is no layout (its bytes not its
// head and its count's items, a count past formats ui.layout.pieces_max), found before any piece is read; us_ui_art's
// (US_E_VM_BAD_HEADER).
static us_err_t art(void) {
    s.layout = NULL;
    s.layout_bytes = 0;
    s.gallery = NULL;
    s.gallery_bytes = 0;
    if (us_pack_count(US_ASSET_CLASS_UI) == 0u) {
        return US_OK;
    }
    us_dma_buf_t layout = {NULL, 0};
    uint32_t bytes = 0;
    us_err_t err = ui_asset(US_ASSET_CLASS_UI, 0u, &layout, &bytes);
    us_ui_layout_t head = {0};
    if (err == US_OK && bytes >= (uint32_t)sizeof head) {
        us_ui_layout_read(layout.ptr, &head);
    }
    if (err == US_OK && (head.count > US_FORMATS_UI_LAYOUT_PIECES_MAX || head.art > US_FORMATS_UI_ART_MAX ||
                         bytes != (uint32_t)sizeof head + head.count * (uint32_t)sizeof(us_ui_layout_item_t) +
                                      head.art * (uint32_t)sizeof(us_ui_art_t))) {
        err = US_E_VM_BAD_HEADER; // not a layout (record 454: a menu at asset 0 read its pieces from beyond the class)
    }
    const uint32_t count = err == US_OK ? head.count : 0u;
    for (uint32_t k = 0; err == US_OK && k < count; k++) {
        err = ui_asset(US_ASSET_CLASS_UI, 1u + k, &s.art[k], &s.art_bytes[k]);
    }
    us_text_panel_t panel[US_TEXT_PANELS];
    uint32_t set = 0;
    err = err == US_OK ? us_ui_art(layout.ptr, bytes, s.art, s.art_bytes, head.count, panel, &set) : err;
    for (uint32_t style = 0; err == US_OK && style < US_TEXT_PANELS; style++) {
        us_text_set_panel(&s.play.text, style, (set & (1u << style)) != 0u ? &panel[style] : NULL);
    }
    if (err == US_OK) { // its menus' art items: ui keeps them (us_ui_setup_t layout)
        s.layout = (const uint8_t *)layout.ptr;
        s.layout_bytes = bytes;
    }
    if (err == US_OK && head.gallery != 0u) { // the gallery's definition, resident (us_ui_setup_t gallery)
        us_dma_buf_t gallery = {NULL, 0};
        err = ui_asset(US_ASSET_CLASS_UI, head.gallery, &gallery, &s.gallery_bytes);
        s.gallery = err == US_OK ? (const uint8_t *)gallery.ptr : NULL;
    }
    return err;
}

// The interface text block, its sections in s.texts, and the save list's strings in s.strings when the package holds
// them; *out NULL when the package's text class holds no asset (a test package without a text side: ui then draws no
// texts). Errors: text_asset's, us_text_block's (US_E_VM_BAD_HEADER).
static us_err_t texts(const us_text_block_t **out) {
    *out = NULL;
    s.strings = (us_dma_buf_t){NULL, 0};
    s.strings_bytes = 0;
    if (us_pack_count(US_ASSET_CLASS_TEXT) == 0u) {
        return US_OK;
    }
    us_dma_buf_t dst = {NULL, 0};
    uint32_t bytes = 0;
    us_err_t err = text_asset(0u, &dst, &bytes);
    err = err == US_OK ? us_text_block(dst.ptr, bytes, &s.texts) : err;
    *out = err == US_OK ? &s.texts : NULL;
    if (err == US_OK && us_pack_count(US_ASSET_CLASS_TEXT) > 1u) {
        err = text_asset(1u, &s.strings, &s.strings_bytes);
    }
    return err;
}

// ui over the session's text: the interface texts and the save list's strings, the interface pieces (art), the script
// directory's voice mute table and speeds, the game's title, the confirm button. Errors: texts', art's, us_ui_init's.
static us_err_t ui(void) {
    const us_text_block_t *t = NULL;
    us_err_t err = texts(&t);
    err = err == US_OK ? art() : err;
    if (err != US_OK) {
        return err;
    }
    const us_ui_setup_t setup = {.text = &s.play.text,
                                 .texts = t,
                                 .characters = s.dir.characters,
                                 .character_count = s.header.characters,
                                 .speeds = s.header.speeds,
                                 .game_title = US_APP_GAME_TITLE,
                                 .strings = s.strings_bytes != 0u ? (const uint8_t *)s.strings.ptr : NULL,
                                 .strings_bytes = s.strings_bytes,
                                 .cross_confirms = us_pad_cross_confirms(),
                                 .layout = s.layout,
                                 .layout_bytes = s.layout_bytes,
                                 .gallery = s.gallery,
                                 .gallery_bytes = s.gallery_bytes};
    err = us_ui_init(&setup, &s.arena[US_APP_ARENA_UI]);
    s.ui_up = err == US_OK;
    return err;
}

// The modules after the platform's first ones: the packs and the directory, the arenas, the loader, the pool, the
// audio firmware and the mixer, video and fx, save, the session with its font, the save sections, ui. Errors: the
// first failing module's.
static us_err_t modules(void) {
    us_diag_breadcrumb("app", "packs", NULL); // system.md section 7: the boot's risky steps leave their crumbs
    us_err_t err = carve(US_APP_ARENA_PACK, k_arena_bytes[US_APP_ARENA_PACK]);
    err = err == US_OK ? us_pack_init(&s.arena[US_APP_ARENA_PACK], s.env.root) : err;
    err = err == US_OK ? us_pack_script_header(&s.header) : err;
    err = err == US_OK ? carve_rest() : err;
    us_diag_breadcrumb("app", "directory", NULL);
    err = err == US_OK ? directory() : err;
    err = err == US_OK ? us_loader_init(&s.arena[US_APP_ARENA_LOADER]) : err;
    err = err == US_OK ? pool() : err;
    err = err == US_OK ? us_snd_init(&s.arena[US_APP_ARENA_SND]) : err;
    err = err == US_OK ? us_audio_init(&s.arena[US_APP_ARENA_AUDIO]) : err;
    us_diag_breadcrumb("app", "media", NULL);
    err = err == US_OK ? media() : err;
    err = err == US_OK ? us_save_init(&s.arena[US_APP_ARENA_SAVE]) : err;
    us_diag_breadcrumb("app", "session and font", NULL);
    err = err == US_OK ? session() : err;
    if (err == US_OK) {
        sections();
    }
    return err == US_OK ? ui() : err;
}

// ---- threads -----------------------------------------------------------------------------------------------------

// Starts the thread of [meta.threads] row (name, priority, stack) on `entry` and registers it with diag as `which`.
static us_err_t start(const char *name, uint32_t priority, uint32_t stack, us_sys_entry_t entry,
                      us_diag_thread_t which) {
    const us_sys_thread_desc_t desc = {.name = name, .priority = priority, .stack_bytes = stack};
    us_sys_thread_t th;
    const us_err_t err = us_sys_thread_start(&desc, entry, NULL, &th);
    if (err == US_OK) {
        us_diag_thread_add(which, th);
    }
    return err;
}

us_err_t us_app_boot(const us_app_env_t *env) {
    US_ASSERT(!s.booted);
    s.env = *env;
    s.view = (us_app_view_t){.state = US_APP_BOOT};
    us_panic_set_hook(us_app_panic);
    us_err_t err = us_sys_init();
    const us_sys_clock_t clock = us_sys_clock_assert(); // ADR-0006: not as requested is a notice, never an error
    err = err == US_OK ? carve(US_APP_ARENA_DIAG, k_arena_bytes[US_APP_ARENA_DIAG]) : err;
    err = err == US_OK ? us_diag_init(&s.arena[US_APP_ARENA_DIAG], s.env.crash) : err;
    if (err == US_OK) {
        us_diag_end_file(s.env.end); // the end records' file, which the watchdog thread appends to
        us_diag_thread_add(US_DIAG_MAIN, us_sys_thread_self());
        // the watchdog watches the boot too (system.md section 7: its longest step is the script directory's load)
        err = start(US_BUDGET_THREAD_US_WDOG_NAME, US_BUDGET_THREAD_US_WDOG_PRIORITY,
                    US_BUDGET_THREAD_US_WDOG_STACK_BYTES, us_diag_wdog_thread, US_DIAG_WDOG);
    }
    if (!clock.as_requested) {
        us_diag_log("app: clock not as requested", US_OK, (int32_t)clock.cpu_mhz);
    }
    err = err == US_OK ? carve(US_APP_ARENA_GPU, k_arena_bytes[US_APP_ARENA_GPU]) : err;
    err = err == US_OK ? us_gpu_init(&s.arena[US_APP_ARENA_GPU]) : err;
    s.gpu_up = err == US_OK;
    if (err == US_OK && !us_pad_init()) {
        us_diag_log("app: pad set-up", US_OK, us_pad_last_firmware_code());
    }
    us_dlg_init(); // the system's settings every save hands the utility, asked once (each takes most of a frame)
    err = err == US_OK ? modules() : err;
    if (err != US_OK) {
        return err;
    }
    const us_render_hooks_t draw = {
        .text_draw = us_text_draw, .ui_draw = us_ui_draw, .part = s.env.hooks.frame != NULL ? us_app_draw_part : NULL};
    us_render_init(&draw);
    us_gpu_set_overlay(us_app_overlay);
    us_gpu_set_idle(s.env.hooks.idle != NULL ? us_app_idle : NULL, NULL);
    if (s.env.rec != NULL) { // the frame recorder: the display's own reports with gpu's facts, their cost measured
        s.env.rec->gpu_ns = us_gpu_record(true);
    }
    s.vcount = us_gpu_vblank_count();
    s.now_us = us_sys_time_us();
    s.tick_us = s.now_us;
    s.booted = true;
    // the system record's load (system.md section 1, at boot) runs over the first frames, a dialog with the clocks
    // held; a first boot by the entry's choice (env first_boot) reads nothing and ends at the first frame's end as a
    // first boot's load ends, the record found on no card
    if (s.env.first_boot) {
        s.view = us_app_transition(s.view, US_APP_EV_DIALOG_BEGIN);
        s.save_op = US_SAVE_SYSTEM_LOAD;
        s.outcome = (us_save_outcome_t){.err = US_E_SAVE_NO_DATA};
        s.save_ended = true;
    } else {
        us_app_request(&s, US_SAVE_SYSTEM_LOAD);
    }
    return US_OK;
}

us_err_t us_app_threads(void) {
    US_ASSERT(s.booted && !s.threads);
    us_err_t err = start(US_BUDGET_THREAD_US_LOADER_NAME, US_BUDGET_THREAD_US_LOADER_PRIORITY,
                         US_BUDGET_THREAD_US_LOADER_STACK_BYTES, us_loader_thread, US_DIAG_LOADER);
    err = err == US_OK ? start(US_BUDGET_THREAD_US_AUDIO_NAME, US_BUDGET_THREAD_US_AUDIO_PRIORITY,
                               US_BUDGET_THREAD_US_AUDIO_STACK_BYTES, us_audio_thread, US_DIAG_AUDIO)
                       : err;
    s.threads = err == US_OK;
    s.audio_running = err == US_OK;
    return err;
}

// ---- the product's loop ------------------------------------------------------------------------------------------

void us_app_run(const us_app_env_t *env) {
    us_err_t err = us_app_boot(env);
    err = err == US_OK ? us_app_threads() : err;
    if (err != US_OK) {
        us_app_fatal(&s, err, NULL, 0u);
    }
    while (us_app_frame() == US_APP_CONTINUE) {
    }
    us_diag_wdog_disarm();
    us_sys_exit();
}

// ---- the hooks app registers with gpu and play --------------------------------------------------------------------

// This frame's word for a background save's next utility run (save.h us_save_still; system.md section 1, ruling
// LR-296): still when the session's picture stays as drawn through the start's horizon (play's word; a session shown
// with no overlay of app's, no screen of ui's, no movie), urged when a request waits behind it (the player's, app's
// own) or the program exits.
static void save_word(void) {
    const bool shown = s.view.state == US_APP_PLAY && s.view.overlays == 0u && !s.movie && !us_video_active() &&
                       (!s.ui_up || us_ui_screen() == US_UI_SCREEN_NONE);
    const uint64_t horizon_us = (uint64_t)US_BUDGET_SAVE_STILL_HORIZON_FRAMES * US_VM_VBLANK_US;
    const bool still = shown && us_play_still(&s.play, horizon_us);
    const bool urged = (s.saving && s.save_waits) || (s.ui_up && us_ui_request_waiting()) ||
                       (s.view.overlays & (uint32_t)US_APP_EXITING) != 0u;
    us_save_still(still, urged);
}

void us_app_overlay(uint32_t fb) {
    (void)fb;
    save_word();
    if (s.saving && !s.save_waits) {
        s.saving = us_save_update(&s.outcome);
        s.save_ended = !s.saving;
    } else if (s.ui_up) {
        us_ui_dialogs(); // ui's request, which app's own may wait for
    }
}

void us_app_idle(void *ctx, uint32_t line) {
    (void)ctx;
    s.env.hooks.idle(s.env.hooks.ctx, line);
}

void us_app_movie_play(void *ctx, uint32_t asset, bool skippable) {
    us_app_t *a = ctx;
    us_serial_t w;
    us_serial_writer(&w, a->fx_keep, US_APP_FX_KEEP_BYTES);
    us_fx_effects_write(&w, NULL);
    US_ASSERT(us_serial_status(&w) == US_OK); // the section's fixed size fits its room
    a->fx_kept = w.pos;
    a->movie = true;
    us_video_play(asset, skippable);
}

bool us_app_movie_done(void *ctx) {
    (void)ctx;
    return !us_video_active();
}

uint64_t us_app_play_ms(void *ctx) {
    const us_app_t *a = ctx;
    return a->play_ms;
}

bool us_app_voice_muted(void *ctx, uint32_t character) {
    (void)ctx;
    return us_ui_voice_muted(character);
}

void us_app_op_done(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    us_app_t *a = ctx;
    us_diag_count(US_DIAG_OPS, 1u);
    a->last_unit = unit; // the end record's last op: END tells the script's end from the root level's return
    a->last_pc = pc;
    a->last_code = (uint32_t)op->code;
    if (a->env.hooks.trace != NULL) {
        a->env.hooks.trace(a->env.hooks.ctx, unit, pc, op, start_us, end_us);
    }
}

uint32_t us_app_clock_us(void *ctx) {
    (void)ctx;
    return (uint32_t)us_sys_time_us();
}

// ---- views -------------------------------------------------------------------------------------------------------

us_app_stats_t us_app_stats(void) {
    return s.stats;
}

us_app_view_t us_app_view(void) {
    return s.view;
}

const us_diag_end_t *us_app_end(void) {
    return &s.end;
}
