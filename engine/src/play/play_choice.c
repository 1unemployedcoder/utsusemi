// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The player's waits (script.md section 5; the bytecode spec's CHOICE, MENU, WAIT_CLICK and BACKLOG_ADD docs; ui.md
// section 3): a choice's open procedure, its options handed to `ui` at its start with the options window's fade times
// (ui draws the window's fade in, the options up for input, the fade out after the answer), its close; a menu's
// buttons by their enabling flags; a wait for a click; each resumes at the vblank of the player's input, the earliest
// the vblank after the wait began: ui's answer, polled once a step before the step's ops (us_play_choice_wake), wakes
// the wait at the step's vblank. In auto mode with no ui a choice takes its first option and a menu its first button
// offered, at that earliest vblank (the trace oracle's host run). Choices and BACKLOG_ADD log their page in the
// backlog.

#include "base/us_assert.h"
#include "play/play_int.h"

enum { S_START = 0, S_UP = 1, S_ANSWER = 2, S_DONE = 3 };

// The text page record `page` of the running unit's block into *out; false when the block has no such page.
static bool page_of(const us_play_t *p, uint32_t page, us_text_page_t *out) {
    if (page >= p->block.page_count) {
        return false;
    }
    us_text_page_read(p->block.pages + (size_t)page * sizeof(us_text_page_t), out);
    return true;
}

// Logs page `page` of the running unit in the backlog with the voice the text takes (BACKLOG_ADD, a choice's log).
static us_err_t log_page(us_play_t *p, uint32_t page, uint32_t kind, uint32_t voice) {
    us_text_page_t rec;
    if (p->led->modes[US_MODE_BACKLOG_OFF] != 0u) {
        return US_OK;
    }
    if (!page_of(p, page, &rec)) {
        return US_E_VM_BAD_OP;
    }
    us_key_site_t site;
    (void)us_vm_site_key(&p->vm, kind, &site);
    return us_text_backlog_page(&p->text, &p->block, page, 0u, rec.glyphs, &site, voice);
}

us_err_t us_play_backlog_add(us_play_t *p, uint32_t page) {
    const us_play_ledger_t *s = p->led;
    const uint32_t voice = s->voice_next_on ? s->voice[s->voice_next_ch].asset : 0u;
    us_play_take_voice(p);
    us_play_logged(p);
    return log_page(p, page, US_VM_SITE_MSG, voice);
}

// A menu's buttons the player may take (MENU's doc): each whose enabling global flag is set (an index beyond the
// flags: always), and back (-1) when none is.
static int32_t first_offered(const us_play_t *p, const uint8_t *menu, uint32_t bytes, bool *offered) {
    us_asset_menu_t m;
    us_asset_menu_read(menu, &m);
    int32_t first = -1;
    for (uint32_t i = 0; i < m.buttons && i < US_LIMIT_CHOICE_OPTIONS; i++) {
        const size_t at = sizeof(us_asset_menu_t) + (size_t)i * sizeof(us_asset_menu_item_t);
        offered[i] = false;
        if (at + sizeof(us_asset_menu_item_t) > bytes) {
            break;
        }
        us_asset_menu_item_t it;
        us_asset_menu_item_read(menu + at, &it);
        const uint32_t flag = it.enable_gflag;
        offered[i] = flag >= US_LIMIT_GFLAG || ((p->vm.gflag[flag / 32u] >> (flag % 32u)) & 1u) != 0u;
        first = first < 0 && offered[i] ? (int32_t)i : first;
    }
    return first;
}

// The options are up at `now`: handed to ui, or answered at once with no ui (the earliest vblank after `now`).
static us_err_t up(us_play_t *p, const us_op_t *op, int64_t now) {
    p->skipping = false; // a choice, a menu and a wait for a click stop skip
    p->skip_latched = true;
    if (op->code == US_OP_MENU) {
        const uint8_t *menu = NULL;
        uint32_t bytes = 0;
        bool ready = true;
        us_err_t err = us_play_need_small(p, op->u.menu.menu, &menu, &bytes, &ready);
        if (err != US_OK || !ready) {
            return err; // a residency stall at the menu's start (us_play_need_small waits)
        }
        bool offered[US_LIMIT_CHOICE_OPTIONS];
        p->op.n = (uint32_t)first_offered(p, menu, bytes, offered);
        if (p->hooks.menu_open != NULL) {
            p->hooks.menu_open(p->hooks.ctx, menu, bytes, offered);
        }
    } else if (op->code == US_OP_CHOICE) {
        p->op.n = 0; // the options were handed to ui at the CHOICE's start (opened)
    }
    p->op.stage = S_ANSWER;
    const bool hooked = op->code == US_OP_WAIT_CLICK || p->hooks.choice_take != NULL;
    if (hooked) {
        p->op.event = true;
        us_vm_wait_event(&p->vm);
        return US_OK;
    }
    (void)us_play_until(p, us_play_yields(p, now, 1u));
    return US_OK;
}

// The player's answer at `t` (the vblank of the input): the variable, the log, the close.
static us_err_t answered(us_play_t *p, const us_op_t *op, int64_t t) {
    us_play_ledger_t *s = p->led;
    p->op.event = false;
    if (op->code == US_OP_WAIT_CLICK) {
        p->op.stage = S_DONE;
        return US_OK;
    }
    const int32_t got = (int32_t)p->op.n;
    s->drawn = us_play_max(s->drawn, t); // the options drawn, then taken down at the input
    if (op->code == US_OP_MENU) {
        us_vm_store(&p->vm, op->u.menu.dst, got);
        us_play_logged(p);
        p->op.stage = S_DONE;
        return US_OK;
    }
    const us_op_choice_t *o = &op->u.choice;
    us_vm_store(&p->vm, o->dst, got);
    us_err_t err = US_OK;
    if (got >= 0 && (uint32_t)got < op->list_count) {
        err = log_page(p, op->list[got], US_VM_SITE_CHOICE, 0u);
    }
    const int64_t end = us_play_choice_close(p, o, t);
    p->op.stage = S_DONE;
    if (err == US_OK) {
        (void)us_play_until(p, end);
    }
    return err;
}

// A CHOICE's start at `now`: its open procedure, whose end the wait reaches, and its options handed to ui with the
// options window's times: the fade in from the procedure's end less its options tail and fade (the layer fade's
// lead), the fade out from the answer's vblank plus the close's hold and options lead (us_play_choice_close).
// The CHOICE_PICTURE ops right after the CHOICE at the VM's op (ruling LR-261): each its option's picture and place
// into `pictures` and `places` (zero where none names the option, the option then shown as its text); whether any.
static bool pictures_after(const us_play_t *p, uint32_t count, uint32_t *pictures, uint32_t *places) {
    us_op_t next;
    uint32_t pc = 0;
    if (us_ops_decode(p->vm.code, p->vm.code_words, p->vm.op_pc, &next, &pc) != US_OK) {
        return false;
    }
    bool any = false;
    for (uint32_t k = 0; k < US_LIMIT_CHOICE_OPTIONS; k++) {
        uint32_t after = 0;
        if (us_ops_decode(p->vm.code, p->vm.code_words, pc, &next, &after) != US_OK ||
            next.code != US_OP_CHOICE_PICTURE) {
            break;
        }
        const us_op_choice_picture_t *c = &next.u.choice_picture;
        if (c->option < count) {
            pictures[c->option] = c->picture;
            places[c->option] = c->place;
            any = true;
        }
        pc = after;
    }
    return any;
}

static int64_t opened(us_play_t *p, const us_op_t *op, int64_t now) {
    const us_op_choice_t *o = &op->u.choice;
    const int64_t end = us_play_choice_open(p, o, now);
    const us_err_t err = us_play_block_sections(p); // a CHOICE can be the first op of a block the run just entered
    if (err != US_OK && p->failed == US_OK) {
        p->failed = err; // fatal: the step returns it
    }
    if (p->hooks.choice_open != NULL && err == US_OK) {
        const int64_t fade = us_play_choice_fade(p, o->options_fade);
        const int64_t in = us_play_max(now, end - us_play_us(o->options_tail) - fade);
        const int64_t out = us_play_us(o->close_hold) + us_play_us(o->options_lead);
        p->hooks.choice_open(p->hooks.ctx, &p->block, op->list, op->list_count, (uint64_t)in, (uint32_t)fade,
                             (uint32_t)out);
        uint32_t pictures[US_LIMIT_CHOICE_OPTIONS] = {0};
        uint32_t places[US_LIMIT_CHOICE_OPTIONS] = {0};
        if (p->hooks.choice_pictures != NULL && op->list_count <= US_LIMIT_CHOICE_OPTIONS &&
            pictures_after(p, op->list_count, pictures, places)) {
            p->hooks.choice_pictures(p->hooks.ctx, pictures, places, op->list_count);
        }
    }
    return end;
}

void us_play_choice_wake(us_play_t *p) {
    const uint32_t code = p->op.code;
    if (!p->op.event || p->op.stall != 0u || p->op.stage != S_ANSWER || p->hooks.choice_take == NULL ||
        (code != US_OP_CHOICE && code != US_OP_MENU)) {
        return;
    }
    const int32_t got = p->hooks.choice_take(p->hooks.ctx);
    if (got != US_PLAY_NO_ANSWER) {
        p->op.n = (uint32_t)got;
        us_vm_wake(&p->vm, us_vm_vblank_us(&p->vm));
    }
}

us_err_t us_play_h_choice(void *ctx, const us_op_t *op) {
    us_play_t *p = ctx;
    const int64_t now = (int64_t)us_vm_now(&p->vm);
    switch (p->op.stage) {
    case S_START:
        p->op.code = (uint32_t)op->code;
        p->op.stage = S_UP;
        us_play_unit_end(p); // the player's wait ends the reading unit (ruling LR-94)
        if (op->code == US_OP_CHOICE && us_play_until(p, opened(p, op, now))) {
            return US_OK;
        }
        return up(p, op, (int64_t)us_vm_now(&p->vm));
    case S_UP:
        return up(p, op, now);
    case S_ANSWER:
        return answered(p, op, now);
    default:
        return US_OK;
    }
}
