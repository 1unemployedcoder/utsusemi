// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The session: its start, the VM step of each frame with the player's input and the residency stalls, the handler
// table the VM dispatches to (spec/modules.toml [meta.callbacks] vm_handlers), each op's procedure state across its
// waits, and the deferred changes the procedures make to the scene and the text at later virtual times (script.md
// sections 4-8).

#include "base/us_assert.h"
#include "diag/diag.h"
#include "play/play_int.h"

#define VISUALS US_PLAY_VISUALS

// ---- the op's procedure
// -----------------------------------------------------------------------------------------------

// The op's start, at its first entry: the procedure's state, the deferred changes up to now, the threads' passes
// while the script waited (threads.catch_up); at a resumable op, the capture a save taken in its wait stores
// (play_save.c: the state as of this start, ruling W3-R47).
static void begin(us_play_t *p, const us_op_t *op) {
    if (us_vm_phase(&p->vm) != 0u) {
        return;
    }
    const int64_t now = (int64_t)us_vm_now(&p->vm);
    p->op = (us_play_op_t){
        .now = now, .t0 = now, .end = now, .a = US_PLAY_NONE, .b = US_PLAY_NONE, .code = (uint32_t)op->code};
    us_play_visuals_flush(p, now);
    us_text_settle(&p->text, (uint64_t)now); // a form feed run its time is off the page (what a load rebuilds)
    us_play_catch_up(p, now);
    const uint32_t kind = us_vm_site_kind((uint32_t)op->code);
    if (kind != 0u && kind != US_VM_SITE_SAVE_INFO && p->visual_count == 0u) { // nothing deferred is left by then
        us_play_capture(p);
    }
    if (op->code == US_OP_CHOICE && p->cap.registered) { // "back to the last choice" (system.md section 1, LR-38)
        us_play_last_choice(p);
    }
}

bool us_play_until(us_play_t *p, int64_t t) {
    if (t > (int64_t)us_vm_now(&p->vm)) {
        us_vm_wait_until(&p->vm, (uint64_t)t);
        return true;
    }
    return false;
}

// The procedure has computed its end `end`: it waits until then and is done when entered again.
static us_err_t done_at(us_play_t *p, int64_t end) {
    p->op.stage = UINT32_MAX;
    p->op.end = end;
    (void)us_play_until(p, end);
    return US_OK;
}

static bool finished(const us_play_t *p) {
    return p->op.stage == UINT32_MAX;
}

// ---- the deferred changes
// ---------------------------------------------------------------------------------------------

void us_play_visual(us_play_t *p, const us_play_visual_t *v) {
    US_ASSERT(p->visual_count < VISUALS);
    uint32_t at = p->visual_count;
    while (at > 0u && p->visuals[at - 1u].t > v->t) { // in time order, equal times in the order made
        p->visuals[at] = p->visuals[at - 1u];
        at--;
    }
    p->visuals[at] = *v;
    p->visual_count++;
}

void us_play_visual_op(us_play_t *p, int64_t t, const us_op_t *op, bool gated, const us_scene_facts_t *facts) {
    us_play_visual_t v = {.t = t, .op = *op, .kind = US_PLAY_V_OP, .gated = gated ? 1u : 0u};
    if (facts != NULL) {
        v.facts = *facts;
    }
    us_play_visual(p, &v);
}

static us_err_t apply(us_play_t *p, const us_play_visual_t *v) {
    const uint64_t t = (uint64_t)v->t;
    switch (v->kind) {
    case US_PLAY_V_OP:
        return us_scene_apply(&p->scene, &v->op, t, v->gated != 0u, &v->facts);
    case US_PLAY_V_FREE:
        us_scene_obj_free(&p->scene, v->a, t);
        return US_OK;
    case US_PLAY_V_FLIP:
        us_scene_obj_flipbook(&p->scene, v->a, t, v->c, v->b);
        return US_OK;
    case US_PLAY_V_TSTART:
        us_scene_transition_start(&p->scene, (uint64_t)v->t2);
        return US_OK;
    case US_PLAY_V_WINDOW: {
        const int64_t dur = v->t2 > v->t ? v->t2 - v->t : 0;
        if (v->a != 0u) {
            us_scene_window_set(&p->scene, true, v->b);
        }
        us_scene_window_fade(&p->scene, v->a != 0u ? US_SCENE_LEVEL_FULL : 0u, t, (uint32_t)dur);
        if (v->a == 0u && dur == 0) {
            us_scene_window_set(&p->scene, false, v->b);
        }
        return US_OK;
    }
    case US_PLAY_V_CLEAR:
        us_text_clear(&p->text);
        return US_OK;
    case US_PLAY_V_FEED:
        us_text_feed(&p->text, t, v->a);
        return US_OK;
    case US_PLAY_V_PAGE:
        return us_text_page(&p->text, &p->block, v->a);
    default:
        return US_OK;
    }
}

// Applies the deferred changes due at or before `t`. An error is kept for the step to return (fatal).
void us_play_visuals_flush(us_play_t *p, int64_t t) {
    uint32_t n = 0;
    while (n < p->visual_count && p->visuals[n].t <= t) {
        us_err_t err = apply(p, &p->visuals[n]);
        if (err != US_OK && p->failed == US_OK) {
            p->failed = err;
        }
        n++;
    }
    for (uint32_t i = n; i < p->visual_count; i++) {
        p->visuals[i - n] = p->visuals[i];
    }
    p->visual_count -= n;
}

// ---- the handlers
// -------------------------------------------------------------------------------------------------------

static us_err_t h_timer(void *ctx, const us_op_t *op) {
    us_play_t *p = ctx;
    begin(p, op);
    if (finished(p)) {
        return US_OK;
    }
    const bool clickable = (op->code == US_OP_WAIT && (op->u.wait.flags & (uint32_t)US_WAIT_FLAGS_CLICKABLE) != 0u) ||
                           (op->code == US_OP_WAIT_UNTIL && p->led->modes[US_MODE_TIMER_CLICKABLE] != 0u);
    p->op.mask = clickable ? US_PLAY_ENDS_CLICK : 0u;
    p->op.arg = op->code == US_OP_WAIT_UNTIL ? op->u.wait_until.dst : 0u;
    return done_at(p, us_play_timer_op(p, op, p->op.now));
}

static us_err_t h_window(void *ctx, const us_op_t *op) {
    us_play_t *p = ctx;
    begin(p, op);
    if (finished(p)) {
        return US_OK;
    }
    return done_at(p, us_play_window_op(p, op, p->op.now));
}

static us_err_t h_text(void *ctx, const us_op_t *op) {
    us_play_t *p = ctx;
    begin(p, op);
    if (finished(p)) {
        return US_OK;
    }
    int64_t now = p->op.now;
    if (op->code == US_OP_PAGE) { // the page break holds the script before the PAGE starts
        now = us_play_page_break(p, now);
        p->op.t0 = now;
    }
    const int64_t end = us_play_text_op(p, op, now);
    us_err_t err = US_OK;
    if (op->code == US_OP_PAGE && p->led->has_page) {
        us_play_visual(p, &(us_play_visual_t){.t = now, .kind = US_PLAY_V_PAGE, .a = p->led->page});
    } else if (op->code == US_OP_BACKLOG_ADD) {
        err = us_play_backlog_add(p, op->u.backlog_add.page);
    } else if (op->code == US_OP_PRELOAD) {
        err = us_play_preload(p, &op->u.preload, now);
    } else if (op->code == US_OP_PRELOAD_FOR) {
        err = us_play_preload_for(p, &op->u.preload_for, now);
    } else if (op->code == US_OP_SAVE_INFO) {
        const uint32_t kind = op->u.save_info.kind;
        if (kind < 2u) { // a slot names the scene and the comment by the op's site key (formats.toml save info)
            (void)us_vm_site_key(&p->vm, US_VM_SITE_SAVE_INFO, &p->info_key[kind]);
        } else {
            p->info_date = op->u.save_info.value;
        }
    }
    return err != US_OK ? err : done_at(p, end);
}

static us_err_t h_media(void *ctx, const us_op_t *op) {
    us_play_t *p = ctx;
    begin(p, op);
    if (finished(p)) {
        return US_OK;
    }
    if (!us_play_target_ok(op)) {
        return US_E_VM_BAD_OP; // the package is broken: an object op on a layer
    }
    us_play_facts_t f = {.track_ms = 0, .length_us = 0};
    bool ready = true;
    us_err_t err = us_play_facts(p, op, &f, &ready);
    if (err != US_OK || !ready) { // a residency stall: the step's clocks are held until the asset arrives
        if (err == US_OK && !p->op.event) {
            p->op.event = true;
            us_vm_wait_event(&p->vm);
        }
        return err;
    }
    p->op.event = false;
    const uint32_t code = (uint32_t)op->code;
    const bool clickable =
        (code == US_OP_WAIT_FX && (op->u.wait_fx.flags & (uint32_t)US_WAIT_FLAGS_CLICKABLE) != 0u) ||
        (code == US_OP_VOICE_WAIT && (op->u.voice_wait.flags & (uint32_t)US_WAIT_FLAGS_CLICKABLE) != 0u) ||
        (code == US_OP_MUS_STOP && (op->u.mus_stop.flags & (uint32_t)US_STOP_FLAGS_WAIT) != 0u) ||
        (code == US_OP_COMMIT_NOW && (op->u.commit_now.flags & (uint32_t)US_COMMIT_FLAGS_WAIT) != 0u);
    // skip mode entered during the wait ends a wait on effects (WAIT_FX's but a record's loop) and a waiting commit's
    // changes, as at their start (the original's waits on changes check its skip each pass); one begun in skip mode
    // already took its skip mode's time
    const bool skippable =
        !p->skipping && ((code == US_OP_WAIT_FX && (op->u.wait_fx.flags & (uint32_t)US_WAIT_FLAGS_RECORD) == 0u) ||
                         (code == US_OP_COMMIT_NOW && (op->u.commit_now.flags & (uint32_t)US_COMMIT_FLAGS_WAIT) != 0u));
    p->op.mask = (clickable ? US_PLAY_ENDS_CLICK : 0u) | (skippable ? US_PLAY_ENDS_SKIP : 0u);
    p->op.arg = code == US_OP_WAIT_FX ? op->u.wait_fx.target : 0u;
    return done_at(p, us_play_media(p, op, p->op.now, &f));
}

// MOVIE: with a player the movie's own procedure (play_movie.c); without (the trace oracle's host run) the media
// procedure times it by its header's length.
static us_err_t h_movie(void *ctx, const us_op_t *op) {
    us_play_t *p = ctx;
    if (p->hooks.movie_play == NULL) {
        return h_media(ctx, op);
    }
    begin(p, op);
    return us_play_h_movie(p, op);
}

static us_err_t h_msg(void *ctx, const us_op_t *op) {
    begin(ctx, op);
    return us_play_h_msg(ctx, op);
}

static us_err_t h_choice(void *ctx, const us_op_t *op) {
    begin(ctx, op);
    return us_play_h_choice(ctx, op);
}

// The VM's done hook: the op's trace (its start as the procedure shows it: a PAGE after its page break).
static void done(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    us_play_t *p = ctx;
    const bool vm_op = op->code <= US_OP_CLOCK;
    us_play_sound_done(p, op, (int64_t)end_us); // a wait's sound side at its end (VOICE_WAIT, SE_WAIT)
    if (p->hooks.trace != NULL) {
        p->hooks.trace(p->hooks.ctx, unit, pc, op, vm_op ? start_us : (uint64_t)p->op.t0, end_us);
    }
    p->op.mask = 0;      // no click ends a wait between ops (a seen read's hand-off, a CALL's stall)
    p->op.event = false; // nor does a confirm: the op waits for no player any more
    p->cap.ok = false;   // a save is taken only in the op that was captured
}

static uint32_t clock_us(void *ctx) {
    const us_play_t *p = ctx;
    return p->hooks.clock_us(p->hooks.ctx);
}

static void register_handlers(us_play_t *p) {
    us_vm_handlers_t *h = &p->handlers;
    *h = (us_vm_handlers_t){.ctx = p, .done = done, .clock_us = p->hooks.clock_us != NULL ? clock_us : NULL};
    for (uint32_t c = 0; c < 256u; c++) {
        h->op[c] = us_play_scene_op(c) || c == US_OP_WAIT_FX || (c >= US_OP_MUS_PLAY && c <= US_OP_VOICE_WAIT) ||
                           c == US_OP_MOVIE || c == US_OP_MODE
                       ? h_media
                       : NULL;
    }
    h->op[US_OP_MOVIE] = h_movie;
    h->op[US_OP_WAIT] = h_timer;
    h->op[US_OP_PAUSE] = h_timer;
    h->op[US_OP_TIMER_BASE] = h_timer;
    h->op[US_OP_WAIT_UNTIL] = h_timer;
    h->op[US_OP_WINDOW_STYLE] = h_window;
    h->op[US_OP_WINDOW_SHOW] = h_window;
    h->op[US_OP_WINDOW_HIDE] = h_window;
    h->op[US_OP_WINDOW_BAR] = h_window;
    h->op[US_OP_PAGE] = h_text;
    h->op[US_OP_BACKLOG_ADD] = h_text;
    h->op[US_OP_TEXT_SPEED] = h_text;
    h->op[US_OP_SAVE_INFO] = h_text;
    h->op[US_OP_PRELOAD] = h_text;
    h->op[US_OP_PRELOAD_FOR] = h_text;
    h->op[US_OP_MSG] = h_msg;
    h->op[US_OP_CHOICE] = h_choice;
    h->op[US_OP_CHOICE_PICTURE] = h_text;
    h->op[US_OP_MENU] = h_choice;
    h->op[US_OP_WAIT_CLICK] = h_choice;
}

// ---- the session
// ----------------------------------------------------------------------------------------------------------

us_err_t us_play_init(us_play_t *p, us_mem_arena_t *arena, us_mem_arena_t *vm_arena, us_mem_arena_t *text_arena,
                      const us_play_directory_t *dir, us_vm_grid_t grid, const us_play_hooks_t *hooks) {
    US_ASSERT((hooks->movie_play == NULL) == (hooks->movie_done == NULL));
    p->dir = *dir;
    p->hooks = *hooks;
    p->seen_movie = 0;
    p->speeds_count = dir->header->speeds;
    p->visual_count = 0;
    p->block_at = NULL;
    p->block_loading = false;
    p->bl = (us_play_backlog_t){.unit = UINT32_MAX, .reload = UINT32_MAX};
    p->failed = US_OK;
    for (uint32_t i = 0; i < US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS; i++) {
        p->small[i] = (us_play_small_t){0};
    }
    void *led = NULL;
    us_err_t err = us_mem_arena_take(arena, (uint32_t)sizeof(us_play_ledger_t), 8u, &led);
    void *vis = NULL;
    if (err == US_OK) {
        err = us_mem_arena_take(arena, (uint32_t)(sizeof(us_play_visual_t) * VISUALS), 8u, &vis);
    }
    if (err == US_OK) {
        err = us_play_assets_init(p, arena);
    }
    void *cap = NULL;
    if (err == US_OK) {
        err = us_play_sound_init(p, arena);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, US_PLAY_CAPTURE_BYTES, 8u, &cap);
    }
    if (err == US_OK) {
        err = us_vm_init(&p->vm, vm_arena, dir->header, dir->units, dir->files, grid);
    }
    if (err == US_OK) {
        err = us_scene_init(&p->scene, dir->curves, dir->header->curves + 1u);
    }
    if (err == US_OK) {
        err = us_text_init(&p->text, text_arena);
    }
    if (err == US_OK) {
        err = us_play_seen_init(p, arena);
    }
    p->led = led;
    p->visuals = vis;
    us_play_capture_init(p, cap);
    p->seen_reset = false;
    p->seen_movie = 0;
    for (uint32_t i = 0; i < US_PLAY_KEY_CACHE; i++) {
        p->akeys[i] = (us_play_akey_t){0};
    }
    register_handlers(p);
    return err;
}

void us_play_ledger_start(us_play_ledger_t *s) {
    *s = (us_play_ledger_t){.drawn = -1,
                            .stepped = -1,
                            .carried = US_PLAY_NONE,
                            .speed = -1,
                            .scene_speed = -1,
                            .style = US_WINDOW_ADV,
                            .bar = 1};
    s->modes[US_MODE_PLAYER_CONTROL] = 1; // the player can act when a session starts
    for (uint32_t k = 0; k < US_PLAY_KEYS; k++) {
        s->fx[k].taken = US_PLAY_NONE;
    }
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        s->moved[i] = US_PLAY_NONE;
    }
    for (uint32_t l = 0; l < US_PLAY_LAYERS; l++) {
        s->presented[l] = US_PLAY_NONE;
    }
}

us_err_t us_play_start(us_play_t *p, uint32_t unit, uint32_t seed, const us_play_config_t *config) {
    us_err_t err = us_vm_start(&p->vm, unit, seed);
    if (err != US_OK) {
        return err;
    }
    us_play_ledger_start(p->led);
    us_play_set_config(p, config);
    p->visual_count = 0;
    p->op = (us_play_op_t){0};
    p->block_at = NULL;
    p->auto_mode = false;
    p->skipping = false;
    p->skip_latched = false;
    p->stalled = false;
    p->stall_run = false;
    p->presented = false;
    p->failed = US_OK;
    p->info_date = 0;
    p->info_key[0] = (us_key_site_t){.kind = 0};
    p->info_key[1] = (us_key_site_t){.kind = 0};
    p->cap.ok = false;
    p->cap.staged = 0;
    p->cap.resume = 0;
    us_text_backlog_clear(&p->text);
    us_play_sound_session(p); // the last session's sounds stop and its clip loads go
    return us_scene_init(&p->scene, p->dir.curves, p->dir.header->curves + 1u);
}

void us_play_set_config(us_play_t *p, const us_play_config_t *config) {
    p->config = *config;
    us_text_window_transparency(&p->text, config->window);
}

bool us_play_stalled(const us_play_t *p) {
    return p->stalled;
}

bool us_play_ended(const us_play_t *p) {
    return us_vm_ended(&p->vm);
}

uint64_t us_play_scene_time(const us_play_t *p) {
    return (uint64_t)us_play_time(p, us_play_frame(p, (int64_t)us_vm_vblank_us(&p->vm)) + 1);
}

us_err_t us_play_transition_finish(us_play_t *p) {
    return us_scene_transition_finish(&p->scene);
}

void us_play_advance(us_play_t *p, uint32_t vblanks) {
    us_vm_advance(&p->vm, vblanks);
}

us_err_t us_play_block_sections(us_play_t *p) {
    uint32_t bytes = 0;
    const uint8_t *b = us_vm_block(&p->vm, &bytes);
    const uint32_t unit = us_vm_unit(&p->vm);
    if ((b == p->block_at && unit == p->sections_unit) || b == NULL) {
        return US_OK;
    }
    p->block_at = b;
    p->sections_unit = unit;
    const us_err_t err = us_text_block(b, bytes, &p->block);
    return err == US_OK ? us_scene_unit(&p->scene, b, bytes) : err; // the cross-fades' pairs, the variants
}

// A residency stall of play's own, a header's or a small asset's read or a CALL's unit block, counts one in diag's
// US_DIAG_STALLS at the first step of its run (INV-SCR-9, T-HW-PERF; the cache counts the pictures', play_sound.c the
// clips' misses in their own counter; the session's first block and a load's blocks are a start's reads), after the
// session's load phase (load_phase).
static void count_stall(us_play_t *p) {
    const uint32_t m = p->op.m;
    const bool asset = p->op.event && p->op.stall != 0u && (m == US_PLAY_STALL_HEAD || m == US_PLAY_STALL_SMALL);
    const bool own = asset || (us_vm_stalled(&p->vm) && p->vm.entered);
    if (own && !p->stall_run && p->presented) {
        us_diag_count(US_DIAG_STALLS, 1u);
    }
    p->stall_run = own;
}

// Whether the scene or the window shows anything of the session: a background, an object's picture, a page.
static bool shows(const us_play_t *p) {
    bool any = p->scene.bg.cur.asset != 0u || p->text.has_page != 0u;
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS && !any; i++) {
        any = p->scene.obj[i].asset != 0u;
    }
    return any;
}

// The session's load phase (resources.md section 6, ruling W4-R16 S4): a session's start, and a load's resume, read
// what its first frames show before anything of the session is presented; the phase ends with the first frame that
// showed something of the session and was drawn whole (no residency stall of play's, no picture the cache missed),
// and only the stalls after it count (the cache's too).
static void load_phase(us_play_t *p) {
    if (!p->presented && shows(p) && !p->stalled && !us_cache_missed_last()) {
        p->presented = true;
    }
    us_cache_count_stalls(p->presented);
}

us_err_t us_play_step(us_play_t *p) {
    p->steps++;
    load_phase(p);
    if (p->cap.staged == 7u) {         // a load's sections: the session resumes from them (play_save.c)
        return us_play_resume_step(p); // its block's sections, the scene's unit tables too, taken at its keys
    }
    us_err_t err = us_play_assets_step(p);
    if (err == US_OK) {
        err = us_play_block_sections(p);
    }
    if (err == US_OK) {         // a waiting op goes on only once its wait ends: a stall's holds the clocks itself
        us_play_choice_wake(p); // the player's answer to a choice or a menu
        const bool skip = p->skipping;
        us_vm_set_sys(&p->vm, US_SYS_VAL_SKIPPING, skip ? 1 : 0);
        us_vm_set_sys(&p->vm, US_SYS_VAL_AUTO, p->auto_mode && !skip ? 1 : 0);
        const uint32_t budget = skip ? US_BUDGET_PLAY_STEP_BUDGET_SKIP_US : US_BUDGET_PLAY_STEP_BUDGET_US;
        us_play_movie_poll(p); // a movie that has ended ends its wait at this step's vblank
        err = us_vm_run(&p->vm, &p->handlers, US_BUDGET_VM_OP_CAP_PER_FRAME, budget);
    }
    if (err == US_OK) {
        err = us_play_block_sections(p);
    }
    if (us_vm_system_changed(&p->vm)) {
        us_play_system_dirty(p); // gflags, gworks, seen bits: the system record is due later (LR-52)
    }
    p->stalled = us_vm_stalled(&p->vm) || (p->op.event && p->op.stall != 0u);
    count_stall(p);
    if (err == US_OK && p->failed != US_OK) {
        err = p->failed;
    }
    if (err == US_OK && !p->stalled) {
        const int64_t next = (int64_t)us_play_scene_time(p);
        us_play_visuals_flush(p, next - 1);
        err = us_scene_advance(&p->scene, (uint64_t)next);
    }
    return err != US_OK ? err : p->failed;
}

// ---- the player's input (INV-SCR-8)
// ---------------------------------------------------------------------------------------

bool us_play_awaits_input(const us_play_t *p) {
    const uint32_t code = p->op.code;
    return p->op.event && p->op.stall == 0u && (code == US_OP_WAIT_CLICK || code == US_OP_MSG);
}

bool us_play_msg_wait(const us_play_t *p) {
    return p->vm.in_op && p->vm.op.code == US_OP_MSG && !p->stalled;
}

bool us_play_still(const us_play_t *p, uint64_t span_us) {
    if (!us_play_msg_wait(p) || p->skipping || p->visual_count != 0u) {
        return false;
    }
    const uint64_t now = us_play_scene_time(p);
    const int64_t held = us_play_msg_held_until(p);
    return held != US_PLAY_NONE && held > (int64_t)(now + span_us) && us_scene_still(&p->scene, now) &&
           us_text_still(&p->text, now);
}

bool us_play_voice_silent(const us_play_t *p, const us_op_voice_play_t *o) {
    return p->skipping || (p->hooks.voice_muted != NULL && p->hooks.voice_muted(p->hooks.ctx, o->character));
}

// Whether skip mode may run (MODE skip_allowed 0 forbids it).
static bool skip_allowed(const us_play_t *p) {
    return us_play_mode_allows(p, US_MODE_SKIP_ALLOWED);
}

// Ends the current op's wait at vblank `v` (a click or skip mode): WAIT_UNTIL's variable 0, WAIT_FX's effects at their
// end state in the scene and the ledger, a waiting COMMIT_NOW's changes at theirs once its batch has started (else the
// wait goes on: before its batch's start, its wait for the running changes).
static void end_wait(us_play_t *p, uint64_t v) {
    if (p->op.code == US_OP_WAIT_UNTIL) {
        us_vm_store(&p->vm, p->op.arg, 0);
    } else if (p->op.code == US_OP_WAIT_FX) {
        us_scene_finish(&p->scene, p->op.arg, v);
        us_play_wait_end(p, p->op.arg, (int64_t)v);
        v = (uint64_t)us_play_wait_shown(p, p->op.arg, (int64_t)v); // no sooner than its layers' end states
    } else if (p->op.code == US_OP_COMMIT_NOW && !us_play_commit_click(p, (int64_t)v)) {
        return;
    }
    p->op.mask = 0;
    us_vm_wake(&p->vm, v);
}

// A confirm while the session waits: the player's wait ends at this step's vblank, a clickable wait too (WAIT_FX's
// effects at their end state, WAIT_UNTIL's variable 0, a waiting COMMIT_NOW's changes at their end state once its batch
// has started), a message's typing completes, its auto wait ends; else it is discarded.
static void confirm(us_play_t *p) {
    const uint64_t v = us_vm_vblank_us(&p->vm);
    if (p->op.event && p->op.stall == 0u && us_play_awaits_input(p)) {
        us_vm_wake(&p->vm, v);
        return;
    }
    if (us_vm_stalled(&p->vm) || us_vm_ended(&p->vm) || p->op.event) {
        return;
    }
    if (us_play_msg_confirm(p, (int64_t)v)) { // a message's typing completes (its next poll, now), its auto wait ends
        us_vm_wake(&p->vm, v);
        return;
    }
    if ((p->op.mask & US_PLAY_ENDS_CLICK) == 0u) {
        return; // a wait that is not clickable: the confirm is discarded
    }
    end_wait(p, v);
}

// Skip mode during a wait it ends (WAIT_FX's but on an object whose removal's record runs, which loops with no skip
// check, a waiting COMMIT_NOW's changes): its changes at their end state at this step's vblank, as a click ends them.
static void skip_wait(us_play_t *p) {
    if (us_vm_stalled(&p->vm) || us_vm_ended(&p->vm) || p->op.event) {
        return;
    }
    if (p->op.code == US_OP_WAIT_FX && us_play_is_object(p->op.arg) && p->led->removal[p->op.arg].on) {
        return;
    }
    end_wait(p, us_vm_vblank_us(&p->vm));
}

void us_play_input(us_play_t *p, const us_play_input_t *in) {
    if (in->blocked) {
        return; // no input reaches the session
    }
    if (in->auto_toggle) { // the player's setting, whoever has control: a message waiting now follows it
        p->auto_mode = !p->auto_mode;
        us_play_msg_mode(p);
    }
    if (p->led->modes[US_MODE_PLAYER_CONTROL] == 0u) {
        return; // the script holds the player's control: no confirm or skip reaches the session
    }
    p->skip_latched = p->skip_latched && in->skip;
    p->skipping = in->skip && !p->skip_latched && skip_allowed(p);
    if (p->skipping && (p->op.mask & US_PLAY_ENDS_SKIP) != 0u) {
        skip_wait(p);
    }
    const bool skipped = p->skipping && us_play_msg_skip(p); // skip mode is the input on a message's typing and wait
    if (in->confirm || skipped) {
        confirm(p);
    }
}

bool us_play_auto_mode(const us_play_t *p) {
    return p->auto_mode;
}

bool us_play_gflag(const us_play_t *p, uint32_t flag) {
    return flag < US_LIMIT_GFLAG && ((p->vm.gflag[flag / 32u] >> (flag % 32u)) & 1u) != 0u;
}

const uint32_t *us_play_gflags(const us_play_t *p) {
    return p->vm.gflag;
}

const uint32_t *us_play_seen_words(const us_play_t *p, uint32_t *bits) {
    *bits = p->seen != NULL ? p->dir.header->seen_bits : 0u;
    return p->seen;
}

bool us_play_skipping(const us_play_t *p) {
    return p->skipping;
}

// ---- the script directory
// -------------------------------------------------------------------------------------------------

static uint32_t aligned(uint32_t n) {
    const uint32_t a = US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES;
    return (n + a - 1u) / a * a;
}

us_err_t us_play_directory_read(const uint8_t *dir, uint32_t bytes, us_script_header_t *header,
                                const uint16_t *curves[US_LIMIT_CURVES], us_play_directory_t *out) {
    if (bytes < sizeof(us_script_header_t)) {
        return US_E_VM_BAD_HEADER;
    }
    us_script_header_read(dir, header);
    const us_script_header_t *h = header;
    const uint64_t files = aligned((uint32_t)sizeof(us_script_header_t));
    const uint64_t units = files + aligned(h->files * (uint32_t)sizeof(us_script_file_t));
    const uint64_t curve_at = units + aligned(h->units * (uint32_t)sizeof(us_script_unit_t));
    const uint64_t chars = curve_at + aligned(h->curves * (uint32_t)sizeof(us_script_curve_t));
    const uint64_t end = chars + aligned(h->characters * (uint32_t)sizeof(us_script_character_t));
    const uint64_t autos = (uint64_t)h->auto_table_offset + (uint64_t)US_FORMATS_SCRIPT_HEADER_AUTO_TABLE_ENTRIES * 4u;
    const uint64_t speeds = (uint64_t)h->speed_table_offset + (uint64_t)h->speeds * sizeof(us_script_speed_t);
    if (end > bytes || autos > bytes || speeds > bytes || h->curves >= US_LIMIT_CURVES || h->speeds == 0u ||
        h->units == 0u || h->entry >= h->units || // a new game's unit is one of the units (ruling LR-134)
        (h->extra_entry != US_FORMATS_SCRIPT_HEADER_EXTRA_NONE && // the title's extra root too (ruling LR-210)
         (h->extra_entry >= h->units || h->extra_flag >= US_LIMIT_GFLAG))) {
        return US_E_VM_BAD_HEADER;
    }
    curves[0] = NULL;                          // index 0 is the linear curve, which has no table
    for (uint32_t i = 0; i < h->curves; i++) { // the samples after each table's key (formats.toml [script.curve])
        const uint8_t *c = dir + curve_at + (size_t)i * sizeof(us_script_curve_t) + sizeof(uint64_t);
        curves[i + 1u] = (const uint16_t *)(const void *)c;
    }
    *out = (us_play_directory_t){.header = header,
                                 .units = dir + units,
                                 .files = dir + files,
                                 .auto_table = dir + h->auto_table_offset,
                                 .speeds = dir + h->speed_table_offset,
                                 .curves = curves,
                                 .curve_recs = dir + curve_at,
                                 .characters = dir + chars};
    return US_OK;
}
