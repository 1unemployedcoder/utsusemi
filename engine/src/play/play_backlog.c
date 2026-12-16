// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The backlog across a load (text.md section 6, ADR-0049, ruling LR-35; formats.toml [save.game] backlog): a game save
// keeps each entry's site key and voice key only (INV-DATA-3: a re-laid-out build shows the same lines), so a load's
// entries hold no glyphs; when the backlog view opens they are found again, newest first, in their units' blocks (one
// on the call stack, or read into the free space between the arena's ends, the running level's blocks read ahead read
// again after): an entry ended by a MSG is its line, as the ops before the MSG shaped it (the page bound, each
// message's reveal, the pages a message ran on, a line end or a choice's log starting the next line); a choice's log is
// the option the choice's variable holds; BACKLOG_ADD's is its page. Its voice is found by its key in the same block.

#include "base/us_assert.h"
#include "diag/diag.h"
#include "play/play_int.h"

// The page parts one line runs over that are kept (a longer line keeps its first ones: none is known).
#define PARTS 8u
// Entries found again per call (the view waits meanwhile; a unit's walk decodes its ops up to the entry's).
#define PER_CALL 16u
// No page bound.
#define NO_PAGE UINT32_MAX

// ---- the section ----------------------------------------------------------------------------------------------------

void us_play_backlog_write(us_serial_t *w, void *ctx) {
    const us_play_t *p = ctx;
    const us_err_t err = us_text_backlog_save(&p->text, w);
    (void)err; // its failure is the writer's, which fails the save
}

// A site key the section holds names a file of this package at its revision.
static bool known(void *ctx, const us_key_site_t *site) {
    const us_play_t *p = ctx;
    return us_vm_key_known(&p->vm, site);
}

us_err_t us_play_backlog_read(us_serial_t *r, bool apply, void *ctx) {
    us_play_t *p = ctx;
    return us_text_backlog_load(&p->text, r, apply, known, p);
}

// ---- a line found again ---------------------------------------------------------------------------------------------

// The line as the ops shape it (text_backlog.c's open line): the parts taken, the page bound and its glyphs, how far
// its messages revealed it, and where the line goes on on it.
typedef struct walk_t {
    us_text_part_t part[PARTS];
    uint32_t n;
    uint32_t page;
    uint32_t glyphs;
    uint32_t revealed;
    uint32_t from;
} walk_t;

// The glyphs revealed since the line last took them become its part on the page bound.
static void take(walk_t *w) {
    if (w->page != NO_PAGE && w->revealed > w->from && w->n < PARTS) {
        w->part[w->n++] = (us_text_part_t){.page = w->page, .from = w->from, .to = w->revealed};
    }
    w->from = w->revealed;
}

// Page `page` of block `b` bound (PAGE, a message running on; not `bind`, which the analyzer takes for the socket
// call): the line leaves the page before.
static void enter_page(walk_t *w, const us_text_block_t *b, uint32_t page) {
    take(w);
    us_text_page_t rec = {.glyphs = 0};
    if (page < b->page_count) {
        us_text_page_read(b->pages + (size_t)page * sizeof(us_text_page_t), &rec);
    }
    w->page = page;
    w->glyphs = rec.glyphs;
    w->revealed = 0;
    w->from = 0;
}

// A MSG's reveal: up to its reveal end on its last page, the pages before it whole.
static void reveal(const us_play_t *p, walk_t *w, const us_text_block_t *b, const us_op_msg_t *o) {
    const int32_t end = (int32_t)us_play_value(p, o->reveal_end);
    const uint32_t last = end > 0 ? (uint32_t)end : 0u;
    uint32_t on = o->pages > 0u ? o->pages - 1u : 0u; // the later pages it runs on (LR-17)
    w->revealed = on > 0u ? w->glyphs : last;
    while (on > 0u) {
        enter_page(w, b, w->page + 1u);
        on--;
        w->revealed = on > 0u ? w->glyphs : last;
    }
}

// The line the MSG at word `site` of `code` ended: the ops from the unit's start up to it, in their order (a loop that
// runs a message again on a page without its PAGE is not followed, as at a page's restore: text.md section 6).
static void line_of(const us_play_t *p, const uint32_t *code, uint32_t words, uint32_t site, const us_text_block_t *b,
                    walk_t *w) {
    *w = (walk_t){.page = NO_PAGE};
    us_op_t op;
    for (uint32_t pc = 0, next = 0; pc <= site && us_ops_decode(code, words, pc, &op, &next) == US_OK; pc = next) {
        if (op.code == US_OP_PAGE && op.u.page.page != 0xFFFFFFFFu) {
            enter_page(w, b, op.u.page.page + (uint32_t)us_play_value(p, op.u.page.select));
        } else if (op.code == US_OP_MSG) {
            reveal(p, w, b, &op.u.msg);
            if (pc == site || (op.u.msg.flags & (uint32_t)US_MSG_FLAGS_LINE_END) != 0u) {
                take(w);
                if (pc == site) {
                    if (w->n == 0u && w->page != NO_PAGE) { // a line of no glyph: its page's style, no plate
                        w->part[w->n++] = (us_text_part_t){.page = w->page, .from = w->from, .to = w->from};
                    }
                    return;
                }
                w->n = 0; // a line end: the next line starts where this one's glyphs end
            }
        } else if (op.code == US_OP_CHOICE || op.code == US_OP_BACKLOG_ADD) {
            w->n = 0; // their log drops the open line (us_text_backlog_page)
            w->from = w->revealed;
        }
    }
    w->n = 0; // the site is not where its op says: nothing found
}

// The newest unresolved entry `e` found again in unit `unit`'s block at arena offset `at`, or dropped.
static void resolve(us_play_t *p, const us_text_entry_t *e, uint32_t unit, uint32_t at) {
    uint32_t bytes = 0;
    const uint8_t *block = us_vm_arena_block(&p->vm, at, unit, &bytes);
    us_text_block_t b;
    const uint32_t *code = NULL;
    uint32_t words = 0;
    uint32_t pc = 0;
    us_op_t op;
    uint32_t next = 0;
    walk_t w = {.n = 0};
    if (us_text_block(block, bytes, &b) == US_OK &&
        us_vm_arena_site(&p->vm, at, unit, e->site.src, &pc, &code, &words) &&
        us_ops_decode(code, words, pc, &op, &next) == US_OK) {
        if (op.code == US_OP_MSG && e->site.kind == US_VM_SITE_MSG) {
            line_of(p, code, words, pc, &b, &w);
        } else if (op.code == US_OP_BACKLOG_ADD && e->site.kind == US_VM_SITE_MSG) {
            enter_page(&w, &b, op.u.backlog_add.page);
            w = (walk_t){.part = {{.page = op.u.backlog_add.page, .from = 0, .to = w.glyphs}}, .n = 1};
        } else if (op.code == US_OP_CHOICE && e->site.kind == US_VM_SITE_CHOICE) {
            const int32_t got = us_vm_value(&p->vm, op.u.choice.dst); // the answer it stored (if none changed it)
            if (got >= 0 && (uint32_t)got < op.list_count) {
                enter_page(&w, &b, op.list[got]);
                w = (walk_t){.part = {{.page = op.list[got], .from = 0, .to = w.glyphs}}, .n = 1};
            }
        }
    }
    uint32_t voice = 0;
    if (w.n > 0u && e->voice_key != 0u && !us_text_asset_id(&b, e->voice_key, &voice)) {
        us_diag_log("play: a loaded backlog voice not in its unit", US_E_SAVE_REVISION, (int32_t)e->site.src);
        voice = 0; // its line shows; no voice replays (the unit no longer keys it)
    }
    if (w.n == 0u || us_text_backlog_resolve(&p->text, &b, w.part, w.n, voice) != US_OK) {
        us_diag_log("play: a loaded backlog entry not found again", US_E_SAVE_REVISION, (int32_t)e->site.src);
        us_text_backlog_drop_unresolved(&p->text);
    }
}

// Where unit `unit`'s block is for the lookups.
enum { B_WAIT = 0, B_HERE = 1, B_NONE = 2 };

// The block of unit `unit` for the lookups: on the call stack, or read into the slot's space (B_HERE and *at once
// there; B_WAIT while it is read; B_NONE when it does not fit there, which a package's arena floor rules out).
static uint32_t block_for(us_play_t *p, uint32_t unit, uint32_t *at) {
    us_play_backlog_t *bl = &p->bl;
    if (us_vm_resident(&p->vm, unit, at)) {
        return B_HERE;
    }
    if (bl->unit == unit && !bl->reading) {
        *at = bl->at;
        return B_HERE;
    }
    us_dma_buf_t dst = {.ptr = NULL, .bytes = 0};
    if (bl->reading) {
        return B_WAIT;
    }
    if (!us_vm_scratch(&p->vm, unit, &dst, &bl->at)) {
        return B_NONE;
    }
    if (us_play_log_post(p, unit, dst)) { // else the loader's ring is full: again next call
        bl->unit = unit;
        bl->reading = true;
    }
    return B_WAIT;
}

us_err_t us_play_backlog_step(us_play_t *p, bool *done) {
    us_play_backlog_t *bl = &p->bl;
    us_text_entry_t e;
    *done = false;
    us_play_replies(p);
    if (!bl->on) {
        if (!us_text_backlog_unresolved(&p->text, &e)) {
            *done = true;
            return US_OK;
        }
        if (p->block_loading || us_vm_prefetch_busy(&p->vm)) {
            return US_OK; // a block's read is out: it lands first
        }
        *bl = (us_play_backlog_t){.unit = UINT32_MAX, .reload = us_vm_slot_forget(&p->vm), .on = true};
        bl->aheads = us_vm_prefetch_forget(&p->vm, bl->ahead, bl->ahead_for, US_BUDGET_VM_PREFETCH_BLOCKS_MAX);
    }
    for (uint32_t n = 0; n < PER_CALL && us_text_backlog_unresolved(&p->text, &e); n++) {
        uint32_t unit = 0;
        uint32_t at = 0;
        if ((e.site.file == 0u && e.site.src == 0u) || !us_vm_key_unit(&p->vm, &e.site, &unit)) {
            us_text_backlog_drop_unresolved(&p->text); // no site: BACKLOG_ADD's in a build that keys none there
            continue;
        }
        const uint32_t where = block_for(p, unit, &at);
        if (where == B_WAIT) {
            return p->failed; // its block is being read
        }
        if (where == B_NONE) {
            us_text_backlog_drop_unresolved(&p->text);
            continue;
        }
        resolve(p, &e, unit, at);
    }
    if (us_text_backlog_unresolved(&p->text, &e) || bl->reading) {
        return p->failed;
    }
    bl->on = false;
    *done = true;
    us_err_t err = bl->reload != UINT32_MAX ? us_play_block_reread(p, bl->reload) : US_OK;
    for (uint32_t i = 0; err == US_OK && i < bl->aheads; i++) { // read ahead again, in the order they were
        err = us_play_block_ahead(p, bl->ahead[i], bl->ahead_for[i], US_LOADER_PRELOAD, 0u);
    }
    bl->aheads = 0;
    return err;
}
