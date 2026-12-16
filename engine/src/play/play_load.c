// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// A game load's prepare (system.md section 1, ruling LR-35; script.md section 8): every section of the record has
// passed its owner's check (its structure, each site key's file and revision); before any is applied, the record's
// call stack is read into the script arena over the running session's blocks (the VM names each block, play reads it
// through the loader, the clocks held: no step runs while a load's request does) and every key of the position, the
// scene with the session's timing state, the info and the audio sections is looked up in those blocks. All found:
// `save` applies every section and the resume finds its blocks in place. One missing: the load is refused with
// US_E_SAVE_REVISION once the running session's blocks are read back where they were, and that session runs on as if
// no load had been tried (INV-SYS-8: never read in part). The scene forgets the running unit's tables while the arena
// holds the record's blocks and takes them again after a refusal.

#include "base/us_assert.h"
#include "play/play_int.h"

// Every key of play's sections in the record's blocks (the prepare holds them): the VM's sites first.
static us_err_t lookups(us_play_t *p, const us_save_sections_t *sections) {
    const us_scene_keys_t keys = us_play_keys_lookup(p);
    us_serial_t r;
    us_err_t err = us_vm_prepared(&p->vm);
    if (err == US_OK && us_save_section(sections, "scene", &r)) {
        err = us_scene_load(&p->scene, &r, &keys, false);
        err = err == US_OK ? us_play_ledger_load(p, &r, &keys, false) : err;
    }
    if (err == US_OK && us_save_section(sections, "info", &r)) {
        err = us_play_info_lookup(p, &r);
    }
    if (err == US_OK && us_save_section(sections, "audio", &r)) {
        err = us_play_audio_keys(p, &r);
    }
    return err;
}

// The prepare's start: the record's call stack to read; nothing changed when it fails.
static us_err_t begin(us_play_t *p, const us_save_sections_t *sections) {
    us_serial_t r;
    const bool found = us_save_section(sections, "position", &r);
    US_ASSERT(found); // every registered section is in a record whose sections passed
    const us_err_t err = us_vm_prepare(&p->vm, &r);
    if (err != US_OK) {
        return err;
    }
    p->cap.prep_tables = p->scene.pairs != NULL || p->scene.variants != NULL;
    const us_err_t forgot = us_scene_unit(&p->scene, NULL, 0); // the running unit's block is not there meanwhile
    US_ASSERT(forgot == US_OK);
    p->cap.prep = US_PLAY_PREP_READ;
    p->cap.prep_reading = false;
    return US_OK;
}

// The running session's blocks are back: the scene takes the running unit's tables again if it held them.
static void back(us_play_t *p) {
    uint32_t bytes = 0;
    const uint8_t *block = us_vm_block(&p->vm, &bytes);
    if (p->cap.prep_tables && block != NULL) {
        const us_err_t err = us_scene_unit(&p->scene, block, bytes);
        US_ASSERT(err == US_OK); // the block it held before, read back byte for byte
    }
    p->cap.prep = US_PLAY_PREP_NONE;
}

us_err_t us_play_prepare(const us_save_sections_t *sections, bool *done, void *ctx) {
    us_play_t *p = ctx;
    us_play_capture_t *c = &p->cap;
    *done = false;
    if (c->prep == US_PLAY_PREP_NONE) {
        const us_err_t err = begin(p, sections);
        if (err != US_OK) {
            *done = true;
            return err;
        }
    }
    us_play_replies(p); // a block read lands (the session's other reads land as they would)
    uint32_t unit = 0;
    us_dma_buf_t dst = {.ptr = NULL, .bytes = 0};
    if (!c->prep_reading && us_vm_prepare_next(&p->vm, &unit, &dst)) {
        c->prep_reading = us_play_prepare_post(p, unit, dst);
    }
    if (p->failed != US_OK && !c->prep_reading) {
        *done = true; // a broken package (us_play_prepare_post): fatal, the next step returns it
        c->prep = US_PLAY_PREP_NONE;
        return US_E_PACK_ASSET;
    }
    if (c->prep == US_PLAY_PREP_READ && us_vm_prepare_state(&p->vm) == US_VM_PREP_HELD) {
        const us_err_t err = lookups(p, sections);
        if (err == US_OK) {
            c->prep = US_PLAY_PREP_NONE; // the record's blocks stay where its restore enters them
            *done = true;
            return US_OK;
        }
        c->prep_err = err;
        c->prep = US_PLAY_PREP_BACK;
        us_vm_prepare_abandon(&p->vm);
    }
    if (c->prep == US_PLAY_PREP_BACK && us_vm_prepare_state(&p->vm) == US_VM_PREP_NONE) {
        back(p);
        *done = true;
        return c->prep_err;
    }
    return US_OK;
}
