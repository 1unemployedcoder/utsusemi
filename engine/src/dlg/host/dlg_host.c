// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// dlg on macOS (dlg_port.h; ADR-0063): the savedata utility as a state machine over an in-memory card, so
// that save and load round trips run in host tests and the trace oracle (dlg_host.h).

#include "dlg/host/dlg_host.h"

#include <string.h>

#include "dlg/dlg_port.h"
#include "sys/sys.h"

// The card's room: every save directory the game names (system.md section 1) and more, each at most a
// record of spec/formats.toml save.*'s size and then some.
#define CARD_SAVES  80u
#define CARD_RECORD 65536u
#define CARD_ICON   36864u // a save's ICON0 room (a PNG of 144x80 RGB pixels and then some)
// The utility's result for a load of no data (the firmware's, as dlg.c reads it) and for a record larger
// than the room given to load it (any other failure).
#define RESULT_NO_DATA   ((int32_t)0x80110307u)
#define RESULT_TOO_LARGE ((int32_t)0x80110300u)
#define RESULT_CANCELLED 1

typedef struct save_t {
    bool used;
    char game[US_DLG_GAME_BYTES];
    char name[US_DLG_NAME_BYTES];
    uint32_t bytes;
    uint8_t data[CARD_RECORD];
    uint32_t icon_bytes; // 0: none
    uint8_t icon[CARD_ICON];
} save_t;

static save_t s_card[CARD_SAVES];

static struct {
    us_dlg_save_t req;
    int32_t status;
    int32_t result;
    uint32_t bytes;
    uint32_t icon_bytes;
    char name[US_DLG_NAME_BYTES];
    int32_t fail_start;
    int32_t forced;
    int32_t pick;
    uint32_t start_frames; // the status polls a started utility stays starting (us_dlg_host_start_frames)
    uint32_t starting;     // those left for the running one
    us_dlg_host_seen_t seen;
} s = {.status = US_DLG_PORT_NONE, .pick = US_DLG_HOST_FOCUS};

void us_dlg_host_reset(void) {
    for (uint32_t i = 0; i < CARD_SAVES; i++) {
        s_card[i].used = false;
    }
    s.status = US_DLG_PORT_NONE;
    s.fail_start = 0;
    s.forced = 0;
    s.pick = US_DLG_HOST_FOCUS;
    s.start_frames = 0;
    s.starting = 0;
    s.seen = (us_dlg_host_seen_t){.starts = 0};
}

void us_dlg_host_start_frames(uint32_t n) {
    s.start_frames = n;
}

void us_dlg_host_fail_start(int32_t code) {
    s.fail_start = code;
}

void us_dlg_host_result(int32_t raw) {
    s.forced = raw;
}

void us_dlg_host_pick(int32_t pick) {
    s.pick = pick;
}

us_dlg_host_seen_t us_dlg_host_seen(void) {
    return s.seen;
}

uint32_t us_dlg_host_starts(void) {
    return s.seen.starts;
}

// Copies `src` into the `room` bytes at `dst`, cut to fit, terminated.
static void copy_text(char *dst, size_t room, const char *src) {
    size_t i = 0;
    for (; i + 1u < room && src[i] != '\0'; i++) {
        dst[i] = src[i];
    }
    dst[i] = '\0';
}

static void copy_bytes(uint8_t *dst, const uint8_t *src, uint32_t bytes) {
    for (uint32_t i = 0; i < bytes; i++) {
        dst[i] = src[i];
    }
}

static save_t *find(const char *game, const char *name, bool make) {
    save_t *free_save = NULL;
    for (uint32_t i = 0; i < CARD_SAVES; i++) {
        save_t *v = &s_card[i];
        if (v->used && strcmp(v->game, game) == 0 && strcmp(v->name, name) == 0) {
            return v;
        }
        if (!v->used && free_save == NULL) {
            free_save = v;
        }
    }
    if (!make || free_save == NULL) {
        return NULL;
    }
    copy_text(free_save->game, sizeof free_save->game, game);
    copy_text(free_save->name, sizeof free_save->name, name);
    return free_save;
}

// The save or load itself, at the shown utility's first frame.
static void run(void) {
    const us_dlg_save_t *r = &s.req;
    if (s.forced != 0) {
        s.result = s.forced;
        s.forced = 0;
        return;
    }
    if (r->mode == US_DLG_LISTSAVE || r->mode == US_DLG_LISTLOAD) {
        if (s.pick == US_DLG_HOST_CANCEL) {
            s.result = RESULT_CANCELLED;
            return;
        }
        if (s.pick >= 0 && (uint32_t)s.pick < r->slot_count) {
            copy_text(s.name, sizeof s.name, r->slots[s.pick]);
        }
    }
    const bool save = r->mode == US_DLG_AUTOSAVE || r->mode == US_DLG_LISTSAVE;
    save_t *v = find(r->game, s.name, save);
    if (save) {
        if (v == NULL || r->data_bytes > CARD_RECORD) {
            s.result = RESULT_TOO_LARGE;
            return;
        }
        copy_bytes(v->data, r->data, r->data_bytes);
        v->bytes = r->data_bytes;
        v->icon_bytes = r->icon != NULL && r->icon_bytes <= CARD_ICON ? r->icon_bytes : 0u;
        if (v->icon_bytes != 0u) {
            copy_bytes(v->icon, r->icon, v->icon_bytes);
        }
        v->used = true;
        s.bytes = r->data_bytes;
        s.result = 0;
        return;
    }
    if (v == NULL) {
        s.result = RESULT_NO_DATA;
        return;
    }
    if (v->bytes > r->data_bytes) {
        s.result = RESULT_TOO_LARGE;
        return;
    }
    if (r->icon_out != NULL && v->icon_bytes > r->icon_room) {
        s.result = RESULT_TOO_LARGE;
        return;
    }
    copy_bytes(r->data, v->data, v->bytes);
    s.bytes = v->bytes;
    if (r->icon_out != NULL) {
        copy_bytes(r->icon_out, v->icon, v->icon_bytes);
        s.icon_bytes = v->icon_bytes;
    }
    s.result = 0;
}

int32_t us_dlg_port_start(const us_dlg_save_t *req, const us_dlg_port_priorities_t *priorities, int32_t language,
                          bool cross_confirms) {
    if (s.seen.starts < US_DLG_HOST_STARTS_KEPT) {
        s.seen.priority[s.seen.starts] = (us_dlg_host_priorities_t){
            .graphics = priorities->graphics,
            .access = priorities->access,
            .font = priorities->font,
            .sound = priorities->sound,
        };
    }
    s.seen.starts++;
    s.seen.volatile_held += us_sys_volatile_held() ? 1u : 0u;
    s.seen.language = language;
    s.seen.cross_confirms = cross_confirms;
    const bool save = req->mode == US_DLG_AUTOSAVE || req->mode == US_DLG_LISTSAVE;
    copy_text(s.seen.title, sizeof s.seen.title, req->title != NULL ? req->title : "");
    copy_text(s.seen.subtitle, sizeof s.seen.subtitle, save ? req->subtitle : "");
    copy_text(s.seen.detail, sizeof s.seen.detail, save ? req->detail : "");
    if (s.fail_start < 0) {
        return s.fail_start;
    }
    s.req = *req;
    s.result = 0;
    s.bytes = req->data_bytes;
    s.icon_bytes = 0;
    copy_text(s.name, sizeof s.name, req->name);
    s.status = US_DLG_PORT_INIT;
    s.starting = s.start_frames;
    return 0;
}

int32_t us_dlg_port_status(void) {
    const int32_t now = s.status;
    if (now == US_DLG_PORT_INIT && s.starting > 0u) {
        s.starting--; // still starting up (us_dlg_host_start_frames)
    } else if (now == US_DLG_PORT_INIT) {
        s.status = US_DLG_PORT_VISIBLE; // the firmware's threads start the utility between two frames
    } else if (now == US_DLG_PORT_FINISHED) {
        s.status = US_DLG_PORT_NONE;
    }
    return now;
}

void us_dlg_port_update(void) {
    s.seen.updates++;
    s.seen.volatile_held += us_sys_volatile_held() ? 1u : 0u;
    if (s.status == US_DLG_PORT_VISIBLE) {
        run();
        s.status = US_DLG_PORT_QUIT;
    }
}

int32_t us_dlg_port_shutdown(void) {
    s.status = US_DLG_PORT_FINISHED;
    return 0;
}

void us_dlg_port_outcome(int32_t *result, uint32_t *bytes, uint32_t *icon_bytes, char name[US_DLG_NAME_BYTES]) {
    *result = s.result;
    *bytes = s.bytes;
    *icon_bytes = s.icon_bytes;
    copy_text(name, US_DLG_NAME_BYTES, s.name);
}
