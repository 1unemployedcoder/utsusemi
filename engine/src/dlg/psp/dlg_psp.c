// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Format facts: the PSPSDK headers psputility.h and psputility_savedata.h (BSD); the parameters Stage 0
// proved on the PSP (system.md section 1, the bench's save dialog bench/src/systest.c: secure version 0
// with a game key, the parameter block's newest layout, the file name, the parental level, the list's focus
// on the latest save); written from them, no code copied.
// dlg on the firmware (dlg_port.h): the savedata utility's parameter block (its threads at the priorities dlg.c
// chose), its status, update and shutdown.

#include <stddef.h>

#include <psputility.h>
#include <psputility_savedata.h>

#include "dlg/dlg_port.h"
#include "gen/us_budget.h"

// The record's file in the save directory.
#define FILE_NAME "DATA.BIN"
// The parental level of the save's PARAM.SFO (the Stage 0 saves').
#define PARENTAL_LEVEL 1u

// The game key every save is encrypted with (secure version 0 needs one: without it every save failed on
// the PSP, system.md section 1). It never changes: a save made with one key does not load with another.
static const char KEY[US_BUDGET_DLG_GAME_KEY_BYTES] = {'U', 't', 's', 'u', 's', 'e', 'm', 'i',
                                                       '-', 'S', 'a', 'v', 'e', '-', 'K', '1'};

static const PspUtilitySavedataMode MODES[] = {
    [US_DLG_AUTOSAVE] = PSP_UTILITY_SAVEDATA_AUTOSAVE,
    [US_DLG_AUTOLOAD] = PSP_UTILITY_SAVEDATA_AUTOLOAD,
    [US_DLG_LISTSAVE] = PSP_UTILITY_SAVEDATA_LISTSAVE,
    [US_DLG_LISTLOAD] = PSP_UTILITY_SAVEDATA_LISTLOAD,
};

// The block the utility reads and writes while it runs, and the list of slots it points to (an empty name
// ends the list).
static struct {
    SceUtilitySavedataParam p;
    char list[US_BUDGET_DLG_LIST_SLOTS_MAX + 1u][US_DLG_NAME_BYTES];
} s;

// Copies `src` into the `room` bytes at `dst`, cut to fit, terminated.
static void copy(char *dst, size_t room, const char *src) {
    size_t i = 0;
    for (; i + 1u < room && src[i] != '\0'; i++) {
        dst[i] = src[i];
    }
    dst[i] = '\0';
}

int32_t us_dlg_port_start(const us_dlg_save_t *req, const us_dlg_port_priorities_t *priorities, int32_t language,
                          bool cross_confirms) {
    _Static_assert(PSP_UTILITY_DIALOG_NONE == US_DLG_PORT_NONE && PSP_UTILITY_DIALOG_INIT == US_DLG_PORT_INIT &&
                       PSP_UTILITY_DIALOG_VISIBLE == US_DLG_PORT_VISIBLE &&
                       PSP_UTILITY_DIALOG_QUIT == US_DLG_PORT_QUIT &&
                       PSP_UTILITY_DIALOG_FINISHED == US_DLG_PORT_FINISHED,
                   "dlg_port.h numbers the utility's status as the firmware does");
    // The block of the firmware 2.00 and later (secure version and key), the newest of the layouts the
    // firmware takes, as the Stage 0 saves used it.
    _Static_assert(sizeof(SceUtilitySavedataParam) == 1536u, "the savedata parameter block of firmware 2.00 and later");
    _Static_assert(sizeof(((SceUtilitySavedataParam *)0)->key) == US_BUDGET_DLG_GAME_KEY_BYTES,
                   "the game key's length (spec/modules.toml runtime.dlg.params.game_key_bytes)");
    _Static_assert(sizeof(((SceUtilitySavedataParam *)0)->saveName) == US_DLG_NAME_BYTES &&
                       sizeof(((SceUtilitySavedataParam *)0)->gameName) == US_DLG_GAME_BYTES,
                   "dlg.h's name rooms are the utility's fields");
    SceUtilitySavedataParam *p = &s.p;
    *p = (SceUtilitySavedataParam){0};
    p->base.size = sizeof *p;
    p->base.language = (int)language;
    p->base.buttonSwap = cross_confirms ? PSP_UTILITY_ACCEPT_CROSS : PSP_UTILITY_ACCEPT_CIRCLE;
    p->base.graphicsThread = (int)priorities->graphics;
    p->base.accessThread = (int)priorities->access;
    p->base.fontThread = (int)priorities->font;
    p->base.soundThread = (int)priorities->sound;
    p->mode = MODES[req->mode];
    p->overwrite = 1;
    copy(p->gameName, sizeof p->gameName, req->game);
    copy(p->saveName, sizeof p->saveName, req->name);
    if (req->mode == US_DLG_LISTSAVE || req->mode == US_DLG_LISTLOAD) {
        for (uint32_t i = 0; i < req->slot_count; i++) {
            copy(s.list[i], US_DLG_NAME_BYTES, req->slots[i]);
        }
        s.list[req->slot_count][0] = '\0';
        p->saveNameList = s.list;
        p->focus = PSP_UTILITY_SAVEDATA_FOCUS_LATEST;
    }
    copy(p->fileName, sizeof p->fileName, FILE_NAME);
    p->dataBuf = req->data;
    p->dataBufSize = (SceSize)req->data_bytes;
    p->dataSize = (SceSize)req->data_bytes;
    if (req->mode == US_DLG_AUTOSAVE || req->mode == US_DLG_LISTSAVE) {
        copy(p->sfoParam.title, sizeof p->sfoParam.title, req->title);
        copy(p->sfoParam.savedataTitle, sizeof p->sfoParam.savedataTitle, req->subtitle);
        copy(p->sfoParam.detail, sizeof p->sfoParam.detail, req->detail);
        p->sfoParam.parentalLevel = PARENTAL_LEVEL;
        // the utility only reads ICON0; its field is not const
        p->icon0FileData.buf = (void *)req->icon;
        p->icon0FileData.bufSize = (SceSize)req->icon_bytes;
        p->icon0FileData.size = (SceSize)req->icon_bytes;
    } else if (req->mode == US_DLG_AUTOLOAD && req->icon_out != NULL) {
        // the save screen's snapshot: the utility reads the save's ICON0 here too (UNVERIFIED on the PSP: the
        // savedata parameter block's icon0 buffer in the automatic load mode)
        p->icon0FileData.buf = req->icon_out;
        p->icon0FileData.bufSize = (SceSize)req->icon_room;
    }
    for (size_t i = 0; i < sizeof p->key; i++) {
        p->key[i] = KEY[i];
    }
    p->secureVersion = 0;
    return sceUtilitySavedataInitStart(p);
}

int32_t us_dlg_port_status(void) {
    return sceUtilitySavedataGetStatus();
}

void us_dlg_port_update(void) {
    sceUtilitySavedataUpdate(1); // the PSPSDK's documented argument
}

int32_t us_dlg_port_shutdown(void) {
    return sceUtilitySavedataShutdownStart();
}

void us_dlg_port_outcome(int32_t *result, uint32_t *bytes, uint32_t *icon_bytes, char name[US_DLG_NAME_BYTES]) {
    *result = s.p.base.result;
    *bytes = s.p.dataSize;
    *icon_bytes =
        s.p.icon0FileData.buf != NULL && s.p.mode == PSP_UTILITY_SAVEDATA_AUTOLOAD ? s.p.icon0FileData.size : 0u;
    copy(name, US_DLG_NAME_BYTES, s.p.saveName);
}
