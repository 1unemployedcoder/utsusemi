// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The session's saves (system.md sections 1 and 3; ADR-0050, ADR-0017; script.md sections 3, 5 and 8; text.md section
// 6): a save taken while a resumable op waits stores the state as of that op's start and resumes by running the op
// again (spec/bytecode.toml `resumable`), so the session captures its sections at each resumable op's start (the VM's
// position, the scene with the session's timing state of it, the info) and a save copies the capture. A load's
// sections are checked by their owners as `save` reads them, then staged; the resume then reads the call stack's
// blocks in through the loader with the clocks held (a residency stall, script.md section 8), looks every key up in
// those blocks, reads the tracks the scene runs in, restores the scene and the session's state, rebuilds the window's
// page from the ops before the resume op (text.md section 6) and lets the op run again at its virtual start. The ids
// a build assigns never reach a record: play maps them to keys through the unit blocks' key tables
// (spec/formats.toml [unit.asset_key]) and the script directory's curve tables.

#include "base/us_assert.h"
#include "play/play_int.h"
#include "save/save.h"

// The capture's regions: the position (a site key, the call stack's return points, the variables), the info (two
// site keys and the date), the scene and the session's timing state (the rest).
#define KEY_BYTES  ((uint32_t)sizeof(us_key_site_t))
#define POS_ROOM   (KEY_BYTES * (US_LIMIT_CALL_DEPTH + 1u) + 1u + US_LIMIT_LFLAG / 8u + US_LIMIT_LWORK * 4u + 17u)
#define INFO_ROOM  (2u * KEY_BYTES + 4u)
#define SCENE_AT   (POS_ROOM + INFO_ROOM)
#define SCENE_ROOM (US_PLAY_CAPTURE_BYTES - SCENE_AT)
_Static_assert(US_PLAY_CAPTURE_BYTES > SCENE_AT + 4096u, "the capture leaves the scene too little room");

// The sections play writes in the game record, in its capture's order.
enum { C_POSITION = 0, C_SCENE = 1, C_INFO = 2, C_ALL = 7 };
static const uint32_t C_AT[3] = {0u, SCENE_AT, POS_ROOM};

void us_play_capture_init(us_play_t *p, uint8_t *buf) {
    p->cap = (us_play_capture_t){.buf = buf};
    for (uint32_t i = 0; i < 3u; i++) {
        p->cap.at[i] = C_AT[i];
    }
}
static const uint32_t C_ROOM[3] = {POS_ROOM, SCENE_ROOM, INFO_ROOM};

// The layout versions of play's sections (spec/formats.toml save.section_frame): the layouts these files write.
#define V_POSITION 1u
#define V_SCENE                                                                                                        \
    4u // 2: the lights' system picture by its asset key (ruling LR-45); 3: the reading unit (LR-94);
       // 4: the animation queue's entries with the messages each stands for (lane SKIPFIX)
#define V_INFO    1u
#define V_FLAGS   1u
#define V_SEEN    1u
#define V_BACKLOG US_TEXT_BACKLOG_LAYOUT // 2: every voice of an entry (the owner's decision of 2026-12-13); 1 read too

// The resume's stages.
enum { R_NONE = 0, R_BLOCKS = 1, R_KEYS = 2 };

// ---- ids and keys (us_scene_keys_t) ---------------------------------------------------------------------------------

// The call stack's levels whose blocks key the assets: a load prepare's while it looks keys up (play_load.c), else
// the running session's.
static uint32_t key_levels(const us_play_t *p) {
    return p->cap.prep == US_PLAY_PREP_READ ? us_vm_prepared_levels(&p->vm) : us_vm_depth(&p->vm) + 1u;
}

static uint32_t s_key_parses; // us_play_key_parses

uint32_t us_play_key_parses(void) {
    return s_key_parses;
}

// The asset key table of level `level`'s block (key_levels), into *b; false when the level has no block.
static bool level_keys(const us_play_t *p, uint32_t level, us_text_block_t *b) {
    s_key_parses++;
    uint32_t bytes = 0;
    const uint8_t *block = p->cap.prep == US_PLAY_PREP_READ ? us_vm_prepared_block(&p->vm, level, &bytes)
                                                            : us_vm_level_block(&p->vm, level, &bytes);
    return block != NULL && us_text_block(block, bytes, b) == US_OK;
}

// The key of asset `asset` in the call stack's blocks. The cache remembers an id's key (an id names one asset in the
// package), but a key counts only while a block of the stack keys it (a callee that keyed it may have returned: a
// load could not find it), so a cached key is confirmed by the tables' search by key.
static bool asset_key(void *ctx, uint32_t asset, uint64_t *key) {
    us_play_t *p = ctx;
    us_play_akey_t *c = &p->akeys[asset % US_PLAY_KEY_CACHE];
    uint32_t id = 0;
    if (c->asset == asset && asset != 0u) {
        *key = c->key;
        return us_play_asset_id(p, c->key, &id) && id == asset;
    }
    const uint32_t levels = key_levels(p);
    for (uint32_t level = 0; level < levels; level++) { // an id names one asset in the package
        us_text_block_t b;
        if (!level_keys(p, level, &b)) { // its table parsed once, its keys scanned (lane HWRUN3)
            continue;
        }
        for (uint32_t i = 0; i < b.key_count; i++) {
            us_unit_asset_key_t k;
            us_unit_asset_key_read(b.keys + (size_t)i * sizeof(us_unit_asset_key_t), &k);
            if (k.asset == asset) {
                *c = (us_play_akey_t){.key = k.key, .asset = asset};
                *key = k.key;
                return true;
            }
        }
    }
    return false; // the converter keys every asset a resumable op can meet in the blocks of its call stack
}

bool us_play_asset_id(void *ctx, uint64_t key, uint32_t *asset) {
    const us_play_t *p = ctx;
    const uint32_t levels = key_levels(p);
    for (uint32_t level = 0; level < levels; level++) { // each level's table parsed once, searched by key
        us_text_block_t b;
        if (level_keys(p, level, &b) && us_text_asset_id(&b, key, asset)) {
            return true;
        }
    }
    return false;
}

static uint64_t curve_key_of(const us_play_t *p, uint32_t curve) {
    return us_le64(p->dir.curve_recs + (size_t)(curve - 1u) * sizeof(us_script_curve_t));
}

static bool curve_key(void *ctx, uint32_t curve, uint64_t *key) {
    const us_play_t *p = ctx;
    if (curve == 0u || curve > p->dir.header->curves) {
        *key = 0;
        return curve == 0u; // the linear curve has no table and no key
    }
    *key = curve_key_of(p, curve);
    return true;
}

static bool curve_index(void *ctx, uint64_t key, uint32_t *curve) {
    const us_play_t *p = ctx;
    for (uint32_t c = 1; c <= p->dir.header->curves; c++) {
        if (curve_key_of(p, c) == key) {
            *curve = c;
            return true;
        }
    }
    return false;
}

static bool track_asset(void *ctx, const uint8_t *track, uint32_t *asset) {
    return us_play_small_asset(ctx, track, asset);
}

static bool track_bytes(void *ctx, uint32_t asset, const uint8_t **track, uint32_t *bytes) {
    us_play_t *p = ctx;
    *track = us_play_small_bytes(p, asset, bytes); // NULL while its read goes on: the resume waits for it
    p->cap.resume = *track == NULL ? (uint8_t)(p->cap.resume | 0x80u) : p->cap.resume;
    return true;
}

// A track looked up, not read (a prepare's lookups: the resume reads it).
static bool track_known(void *ctx, uint32_t asset, const uint8_t **track, uint32_t *bytes) {
    (void)ctx;
    (void)asset;
    *track = NULL;
    *bytes = 0;
    return true;
}

us_scene_keys_t us_play_keys_lookup(us_play_t *p) {
    return (us_scene_keys_t){.asset_key = asset_key,
                             .asset_id = us_play_asset_id,
                             .curve_key = curve_key,
                             .curve_index = curve_index,
                             .track_asset = track_asset,
                             .track_bytes = track_known,
                             .ctx = p};
}

static us_scene_keys_t keys_of(us_play_t *p) {
    return (us_scene_keys_t){.asset_key = asset_key,
                             .asset_id = us_play_asset_id,
                             .curve_key = curve_key,
                             .curve_index = curve_index,
                             .track_asset = track_asset,
                             .track_bytes = track_bytes,
                             .ctx = p};
}

// ---- the capture ----------------------------------------------------------------------------------------------------

bool us_play_mode_allows(const us_play_t *p, uint32_t mode) {
    return (p->led->modes_set & (1u << mode)) == 0u || p->led->modes[mode] != 0u;
}

// The position's mode word: a bit per mode's value, and from bit 16 a bit per mode a MODE op has set.
static uint32_t modes_word(const us_play_t *p) {
    uint32_t w = 0;
    for (uint32_t m = 0; m <= US_MODE_CHOICE_FADES_WINDOW; m++) {
        w |= p->led->modes[m] != 0u ? 1u << m : 0u;
    }
    return w | (p->led->modes_set & 0xFFFFu) << 16u;
}

static void put_key(us_serial_t *w, const us_key_site_t *k) {
    us_serial_put_u64(w, k->file);
    us_serial_put_bytes(w, k->revision, 8u);
    us_serial_put_u32(w, k->src);
    us_serial_put_u8(w, k->kind);
    us_serial_put_bytes(w, (const uint8_t[3]){0, 0, 0}, 3u);
}

static bool get_key(us_serial_t *r, us_key_site_t *k) {
    *k = (us_key_site_t){.file = us_serial_get_u64(r)};
    us_serial_get_bytes(r, k->revision, 8u);
    k->src = us_serial_get_u32(r);
    k->kind = us_serial_get_u8(r);
    uint8_t pad[3];
    us_serial_get_bytes(r, pad, 3u);
    const bool none = k->file == 0u && k->src == 0u; // no SAVE_INFO has run
    const bool zero = pad[0] == 0u && pad[1] == 0u && pad[2] == 0u;
    return zero && (k->kind == US_VM_SITE_SAVE_INFO || (none && k->kind == 0u));
}

void us_play_capture(us_play_t *p) {
    us_play_capture_t *c = &p->cap;
    const us_scene_keys_t keys = keys_of(p);
    us_serial_t w;
    us_serial_writer(&w, c->buf + C_AT[C_POSITION], C_ROOM[C_POSITION]);
    const uint8_t presented = us_play_presents_peek(p, (int64_t)us_vm_now(&p->vm)) ? 1u : 0u;
    us_err_t err = us_vm_position_write(&p->vm, &w, modes_word(p), presented);
    c->len[C_POSITION] = w.pos;
    us_serial_writer(&w, c->buf + C_AT[C_SCENE], C_ROOM[C_SCENE]);
    err = err == US_OK ? us_scene_save(&p->scene, &w, &keys) : err;
    err = err == US_OK ? us_play_ledger_save(p, &w, &keys) : err;
    c->len[C_SCENE] = w.pos;
    us_serial_writer(&w, c->buf + C_AT[C_INFO], C_ROOM[C_INFO]);
    put_key(&w, &p->info_key[0]);
    put_key(&w, &p->info_key[1]);
    us_serial_put_u32(&w, p->info_date);
    c->len[C_INFO] = w.pos;
    err = err == US_OK ? us_serial_status(&w) : err;
    c->ok = err == US_OK; // otherwise no save is taken at this op
    c->taken++;
    c->err = err;
}

bool us_play_save_allowed(const us_play_t *p) {
    return p->cap.ok && p->cap.staged == 0u && !p->stalled && us_play_mode_allows(p, US_MODE_SAVE_ALLOWED);
}

bool us_play_load_allowed(const us_play_t *p) {
    return us_play_mode_allows(p, US_MODE_LOAD_ALLOWED);
}

void us_play_info(const us_play_t *p, us_key_site_t *scene_name, us_key_site_t *comment, uint32_t *date) {
    *scene_name = p->info_key[0];
    *comment = p->info_key[1];
    *date = p->info_date;
}

// ---- the sections `save` calls (spec/modules.toml [meta.callbacks] save_sections) --------------------------------

// A capture section into the record; with no capture of the running op the write fails (no room is left), and so
// does the save (us_play_save_allowed tells ui beforehand).
static void put_capture(us_serial_t *w, const us_play_t *p, uint32_t part) {
    if (!p->cap.ok) {
        us_serial_put_bytes(w, NULL, w->size - w->pos + 1u);
        return;
    }
    us_serial_put_bytes(w, p->cap.buf + C_AT[part], p->cap.len[part]);
}

static void w_position(us_serial_t *w, void *ctx) {
    put_capture(w, ctx, C_POSITION);
}

static void w_scene(us_serial_t *w, void *ctx) {
    put_capture(w, ctx, C_SCENE);
}

static void w_info(us_serial_t *w, void *ctx) {
    put_capture(w, ctx, C_INFO);
}

// A checked section staged for the resume (the record's buffer is save's: its bytes are copied).
static us_err_t stage(us_play_t *p, us_serial_t *r, uint32_t part) {
    const uint32_t n = r->size - r->pos;
    US_ASSERT(n <= C_ROOM[part]); // the check pass refused a longer one
    us_serial_get_bytes(r, p->cap.buf + C_AT[part], n);
    p->cap.len[part] = n;
    p->cap.ok = false; // the capture is the record's now: no save until the next resumable op
    p->cap.staged |= (uint8_t)(1u << part);
    return US_OK;
}

static us_err_t r_position(us_serial_t *r, bool apply, void *ctx) {
    us_play_t *p = ctx;
    if (apply) {
        return stage(p, r, C_POSITION);
    }
    uint32_t modes = 0;
    uint8_t flags = 0;
    const uint32_t n = r->size - r->pos;
    const us_err_t err = us_vm_position_read(&p->vm, r, false, &modes, &flags);
    return err == US_OK && n > C_ROOM[C_POSITION] ? US_E_SAVE_CORRUPT : err;
}

static us_err_t r_scene(us_serial_t *r, bool apply, void *ctx) {
    us_play_t *p = ctx;
    if (apply) {
        return stage(p, r, C_SCENE);
    }
    if (r->size - r->pos > C_ROOM[C_SCENE]) {
        return US_E_SAVE_CORRUPT;
    }
    const us_err_t err = us_scene_load(&p->scene, r, NULL, false);      // the keys are looked up as the resume has the
    return err == US_OK ? us_play_ledger_load(p, r, NULL, false) : err; // stack's blocks (us_play_resume_step)
}

static us_err_t r_info(us_serial_t *r, bool apply, void *ctx) {
    us_play_t *p = ctx;
    if (apply) {
        return stage(p, r, C_INFO);
    }
    us_key_site_t k[2];
    const bool keys = get_key(r, &k[0]) && get_key(r, &k[1]);
    (void)us_serial_get_u32(r);
    if (!keys || us_serial_status(r) != US_OK) {
        return US_E_SAVE_CORRUPT;
    }
    for (uint32_t i = 0; i < 2u; i++) {
        if (k[i].kind != 0u && !us_vm_key_known(&p->vm, &k[i])) {
            return US_E_SAVE_REVISION; // a file this package lacks, or of another revision (ADR-0017)
        }
    }
    return US_OK;
}

us_err_t us_play_info_lookup(us_play_t *p, us_serial_t *r) {
    for (uint32_t i = 0; i < 2u; i++) {
        us_key_site_t k;
        us_op_t op;
        bool on_stack = false;
        (void)get_key(r, &k);
        const bool found = k.kind != 0u && us_vm_prepared_find(&p->vm, &k, &op, &on_stack);
        if (on_stack && (!found || op.code != US_OP_SAVE_INFO)) {
            return US_E_SAVE_REVISION; // its unit is on the stack without its SAVE_INFO
        }
    }
    return US_OK;
}

static void w_flags(us_serial_t *w, void *ctx) {
    const us_play_t *p = ctx;
    const us_err_t err = us_vm_flags_write(&p->vm, w);
    (void)err; // its failure is the writer's, which fails the save
}

static us_err_t r_flags(us_serial_t *r, bool apply, void *ctx) {
    us_play_t *p = ctx;
    return us_vm_flags_read(&p->vm, r, apply) == US_OK ? US_OK : US_E_SAVE_CORRUPT;
}

static void w_seen(us_serial_t *w, void *ctx) {
    const us_err_t err = us_play_seen_write(ctx, w);
    (void)err; // as w_flags
}

static us_err_t r_seen(us_serial_t *r, bool apply, void *ctx) {
    return us_play_seen_read(ctx, r, apply);
}

void us_play_save_register(us_play_t *p) {
    const us_save_section_t game[3] = {
        {.name = "position", .version = V_POSITION, .write = w_position, .read = r_position, .ctx = p},
        {.name = "scene", .version = V_SCENE, .write = w_scene, .read = r_scene, .ctx = p},
        {.name = "info", .version = V_INFO, .write = w_info, .read = r_info, .ctx = p},
    };
    for (uint32_t i = 0; i < 3u; i++) {
        us_save_register(US_SAVE_GAME, &game[i]);
    }
    us_save_register(
        US_SAVE_SYSTEM,
        &(us_save_section_t){.name = "flags", .version = V_FLAGS, .write = w_flags, .read = r_flags, .ctx = p});
    us_save_register(US_SAVE_SYSTEM, &(us_save_section_t){
                                         .name = "seen", .version = V_SEEN, .write = w_seen, .read = r_seen, .ctx = p});
    us_save_register(US_SAVE_GAME, &(us_save_section_t){.name = "backlog",
                                                        .version = V_BACKLOG,
                                                        .oldest = US_TEXT_BACKLOG_LAYOUT_OLD,
                                                        .write = us_play_backlog_write,
                                                        .read = us_play_backlog_read,
                                                        .ctx = p});
    us_save_register_prepare(us_play_prepare, p);
    p->cap.registered = true;
}

void us_play_system_dirty(us_play_t *p) {
    if (p->cap.registered) {
        us_save_system_dirty();
    }
}

void us_play_last_choice(us_play_t *p) {
    if (!p->cap.ok) {
        us_save_last_choice_clear(); // no state to go back to at this CHOICE: none at all, not an older one
        return;
    }
    const uint64_t ms = p->hooks.play_ms != NULL ? p->hooks.play_ms(p->hooks.ctx) : 0u;
    if (us_save_last_choice_take(ms) != US_OK) {
        us_save_last_choice_clear(); // save logged it: the record did not fit
    }
}

// ---- the resume -----------------------------------------------------------------------------------------------------

// A reader over a staged section.
static us_serial_t staged_reader(const us_play_t *p, uint32_t part) {
    us_serial_t r;
    us_serial_reader(&r, p->cap.buf + C_AT[part], p->cap.len[part]);
    return r;
}

// The resume's start: the session's own state cleared as a session's start clears it (the system save's state,
// the backlog and the player's settings kept), and the VM's restore of the position begun.
static us_err_t resume_begin(us_play_t *p) {
    us_play_ledger_start(p->led);
    p->presented = false; // a load point's load phase (play.c load_phase)
    p->visual_count = 0;
    p->op = (us_play_op_t){0};
    p->block_at = NULL;
    p->skipping = false;
    p->skip_latched = false;
    p->failed = US_OK;
    p->cap.shift = 0;
    us_play_small_unpin(p);
    us_play_sound_session(p); // the replaced session's sounds stop (the record's are restored at its first steps)
    us_err_t err = us_scene_init(&p->scene, p->dir.curves, p->dir.header->curves + 1u);
    us_serial_t r = staged_reader(p, C_POSITION);
    uint8_t flags = 0; // step_presented: the restored presents state (its draw time, its requesters) gives it again
    if (err == US_OK) {
        err = us_vm_position_read(&p->vm, &r, true, &p->cap.modes, &flags);
    }
    p->cap.resume = R_BLOCKS;
    return err;
}

// The line's voice restarts from its beginning at a load (ADR-0050): the voice carried to the resume op, else the
// one it takes; its timing moves by the time from its play to the resume op's start, so an auto advance waits for it.
static void restart_voice(us_play_t *p, int64_t at) {
    us_play_ledger_t *s = p->led;
    for (uint32_t ch = 0; ch < US_LIMIT_VOICE_CHANNELS; ch++) {
        us_play_sound_t *v = &s->voice[ch];
        const bool line =
            s->carried != US_PLAY_NONE ? v->end == s->carried : s->voice_next_on && s->voice_next_ch == ch;
        if (v->on == 0u || !line || at <= v->start) {
            continue;
        }
        const int64_t shift = at - v->start;
        s->carried = s->carried == v->end ? s->carried + shift : s->carried;
        s->voice_next_end += s->voice_next_on && s->voice_next_ch == ch ? shift : 0;
        v->start += shift;
        v->end += shift;
        p->cap.shift = shift;
        return;
    }
}

// The scene's and the session's state from the staged scene section: its keys looked up (`apply` false), then
// restored.
static us_err_t scene_read(us_play_t *p, bool apply) {
    const us_scene_keys_t keys = keys_of(p);
    us_serial_t r = staged_reader(p, C_SCENE);
    us_err_t err = us_scene_load(&p->scene, &r, &keys, apply);
    return err == US_OK ? us_play_ledger_load(p, &r, &keys, apply) : err;
}

// The info restored: the SAVE_INFO ops' keys (their text is found by them: us_play_info) and the date.
static void info_apply(us_play_t *p) {
    us_serial_t r = staged_reader(p, C_INFO);
    (void)get_key(&r, &p->info_key[0]);
    (void)get_key(&r, &p->info_key[1]);
    p->info_date = us_serial_get_u32(&r);
}

// One MSG before the resume op on the rebuilt page: its glyphs revealed at once (over the pages it runs on, its last
// shown) and, while the backlog records, its voice kept by the open backlog line, as at its start; a line end drops the
// open backlog line (its entry was the record's backlog's to keep) and in the ADV style clears the page, as its form
// feed did.
static us_err_t reveal_msg(us_play_t *p, const us_op_msg_t *o, const us_text_block_t *b, int64_t now) {
    us_play_ledger_t *s = p->led;
    if (s->modes[US_MODE_BACKLOG_OFF] == 0u) {
        us_text_line_voice(&p->text, b, o->voice);
    }
    const int32_t reveal = (int32_t)us_play_value(p, o->reveal_end);
    const uint32_t end = reveal > 0 ? (uint32_t)reveal : 0u;
    s->revealed = end > s->revealed ? end : s->revealed;
    const us_script_speed_t speed = us_play_speed(p);
    us_err_t err = us_text_msg_begin(&p->text, end, o->pages > 0u ? o->pages - 1u : 0u, &speed, true, (uint64_t)now);
    err = err == US_OK ? us_text_msg_show_all(&p->text, b, (uint64_t)now) : err; // its last page shown (LR-87)
    if (err == US_OK && (o->flags & (uint32_t)US_MSG_FLAGS_LINE_END) != 0u) {
        const us_key_site_t none = {.kind = 0};
        us_text_line_end(&p->text, &none, false);
        if (s->style == US_WINDOW_ADV) {
            us_text_clear(&p->text);
        }
    }
    return err;
}

// The word of the last PAGE op before call stack level `level`'s word (UINT32_MAX: none) and the level's text
// sections into *b.
static uint32_t last_page(const us_play_t *p, uint32_t level, us_text_block_t *b) {
    uint32_t words = 0;
    uint32_t at = 0;
    uint32_t bytes = 0;
    const uint32_t *code = us_vm_level_code(&p->vm, level, &words, &at);
    const uint8_t *block = us_vm_level_block(&p->vm, level, &bytes);
    if (code == NULL || us_text_block(block, bytes, b) != US_OK) {
        return UINT32_MAX;
    }
    uint32_t page = UINT32_MAX;
    us_op_t op;
    for (uint32_t pc = 0, next = 0; pc < at && us_ops_decode(code, words, pc, &op, &next) == US_OK; pc = next) {
        page = op.code == US_OP_PAGE ? pc : page;
    }
    return page;
}

// The ops of call stack level `level` from word `from` up to the level's word, as they shaped the page: each MSG
// revealed, each CHOICE clearing it at its close.
static us_err_t replay(us_play_t *p, uint32_t level, uint32_t from, const us_text_block_t *b) {
    uint32_t words = 0;
    uint32_t at = 0;
    const uint32_t *code = us_vm_level_code(&p->vm, level, &words, &at);
    const int64_t now = (int64_t)us_vm_now(&p->vm);
    us_err_t err = US_OK;
    us_op_t op;
    for (uint32_t pc = from, next = 0; err == US_OK && pc < at && us_ops_decode(code, words, pc, &op, &next) == US_OK;
         pc = next) {
        if (op.code == US_OP_MSG) {
            err = reveal_msg(p, &op.u.msg, b, now);
        } else if (op.code == US_OP_CHOICE) {
            us_text_clear(&p->text);
        }
    }
    return err;
}

// The window's page at a load (text.md section 6): the PAGE op nearest before the resume op (in its unit, else in the
// callers' before their CALLs, the innermost first) bound, every MSG after it up to the resume op re-revealed (a
// CHOICE between them cleared the page at its close), the page cleared when a form feed, a hide or a choice had
// cleared it since its last message (the session's `fed`).
static us_err_t page_rebuild(us_play_t *p) {
    us_play_ledger_t *s = p->led;
    s->has_page = false;
    s->revealed = 0;
    us_text_block_t b;
    uint32_t level = us_vm_depth(&p->vm) + 1u;
    uint32_t page_pc = UINT32_MAX;
    while (level > 0u && page_pc == UINT32_MAX) {
        page_pc = last_page(p, --level, &b);
    }
    uint32_t words = 0;
    uint32_t at = 0;
    const uint32_t *code = us_vm_level_code(&p->vm, level, &words, &at);
    uint32_t next = 0;
    us_op_t op;
    if (page_pc == UINT32_MAX || us_ops_decode(code, words, page_pc, &op, &next) != US_OK ||
        op.u.page.page == 0xFFFFFFFFu) {
        return US_OK; // no page before the op: the window shows none
    }
    s->page = op.u.page.page + (uint32_t)us_play_value(p, op.u.page.select);
    us_err_t err = us_text_page(&p->text, &b, s->page);
    s->has_page = err == US_OK;
    err = err == US_OK ? replay(p, level, next, &b) : err;
    for (uint32_t l = level + 1u; err == US_OK && l <= us_vm_depth(&p->vm); l++) {
        us_text_block_t lb;
        uint32_t bytes = 0;
        const uint8_t *block = us_vm_level_block(&p->vm, l, &bytes);
        err = us_text_block(block, bytes, &lb);
        err = err == US_OK ? replay(p, l, 0, &lb) : err;
    }
    if (s->fed) {
        us_text_clear(&p->text);
    }
    return err;
}

// The resume once the call stack's blocks are in: every key looked up (the tracks read in meanwhile), then the state
// restored and the page rebuilt.
static us_err_t resume_keys(us_play_t *p) {
    p->block_at = NULL; // the resumed block's sections: its text and the scene's unit tables (the prepare forgot them)
    us_err_t err = us_play_block_sections(p);
    p->cap.resume = R_KEYS;
    err = err == US_OK ? scene_read(p, false) : err;
    if (err != US_OK || (p->cap.resume & 0x80u) != 0u) {
        p->cap.resume = R_KEYS;
        return err; // a track still being read: looked up again next step
    }
    err = scene_read(p, true);
    US_ASSERT(err == US_OK); // the same bytes looked up a moment ago
    for (uint32_t m = 0; m <= US_MODE_CHOICE_FADES_WINDOW; m++) {
        p->led->modes[m] = (p->cap.modes >> m) & 1u;
    }
    p->led->modes_set = p->cap.modes >> 16u;
    restart_voice(p, (int64_t)us_vm_now(&p->vm));
    info_apply(p);
    err = page_rebuild(p);
    p->cap.resume = R_NONE;
    p->cap.staged = 0;
    return err;
}

us_err_t us_play_resume_step(us_play_t *p) {
    us_err_t err = US_OK;
    if (p->cap.resume == R_NONE) {
        err = resume_begin(p);
    }
    err = err == US_OK ? us_play_assets_step(p) : err; // the replaced session's waits are gone by now
    if (err == US_OK && p->cap.resume == R_BLOCKS && us_vm_restoring(&p->vm)) {
        err = us_vm_run(&p->vm, &p->handlers, US_BUDGET_VM_OP_CAP_PER_FRAME, US_BUDGET_PLAY_STEP_BUDGET_US);
    }
    if (err == US_OK && !us_vm_restoring(&p->vm)) {
        err = resume_keys(p);
    }
    p->stalled = true; // the clocks are held until the resume op runs (script.md section 8)
    return err;
}
