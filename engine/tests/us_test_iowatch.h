// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame-counter build's watch on main's file and link calls (lane PERFIO; engine/tests/psp/perf, its README): while
// a session plays, main makes none, so no frame waits for the card or the link (a PSP session window lost its worst
// frames to an open of dump.req main made over PSPLink's host0 behind the channel's writer's appends). The build links
// every firmware file call through a wrapper of its own (`-Wl,--wrap`, engine/tests/psp/perf/iowatch.c), which tells
// this watch of each call the main thread makes; one made in a session's window is counted with its site (the call and
// its file's name in the channel's folder, digits as '#'), and perf.txt carries them (`hwlink_main_io`,
// `hwlink_main_io_frame`, `hwlink_main_io_sites`: tools/slice.py hwcheck fails a run with any). A session's window
// opens when app's view is PLAY and closes at its end record (the entry's end hook) or the run's end (QUIT, FAULT, the
// fatal path), whose files main writes itself; it opens again once the view has left PLAY. Shared by the build and its
// host test (test_hwlink.c), which runs the watch's logic on stand-in calls.

#ifndef US_TEST_IOWATCH_H
#define US_TEST_IOWATCH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum {
    IW_SITES = 12, // the sites kept (a call of another site is counted only)
    IW_NAME = 32,  // a site's text
};

// The firmware calls the watch is told of (iowatch.c wraps each; IW_NAMES holds their words).
typedef enum iw_call_t {
    IW_OPEN,
    IW_CLOSE,
    IW_READ,
    IW_WRITE,
    IW_LSEEK,
    IW_REMOVE,
    IW_MKDIR,
    IW_CHDIR,
    IW_GETSTAT,
    IW_DOPEN,
    IW_DREAD,
    IW_DCLOSE,
    IW_DEVCTL,
    IW_CALLS,
} iw_call_t;

typedef struct iw_site_t {
    char text[IW_NAME]; // `<call> <name>`
    uint32_t n;         // its calls
} iw_site_t;

// The watch: main alone writes it (the wrappers note only main's calls).
typedef struct iw_t {
    const char *dir; // the channel's folder: a path in it is named from there, any other `-`
    bool ended;      // the session's end record is made: the window is closed until the view leaves PLAY
    bool over;       // the run's end began: closed for good
    uint32_t frame;  // the last frame row's frame (the entry's frame hook)
    uint32_t calls;  // main's calls in a window
    uint32_t first;  // the frame after which the first was made
    uint32_t sites;  // the sites kept
    iw_site_t site[IW_SITES];
} iw_t;

// Appends `text` at *used in buf[size] (cut at its room, terminated); digits as '#' with `hash`.
static inline void iw_cat(char *buf, uint32_t size, uint32_t *used, const char *text, bool hash) {
    for (; *text != '\0' && *used + 1u < size; text++) {
        buf[(*used)++] = hash && *text >= '0' && *text <= '9' ? '#' : *text;
    }
    buf[*used] = '\0';
}

// Whether a session's window is open: main's call while app's view is PLAY (`playing`) and neither the session's end
// record nor the run's end has come.
static inline bool iw_open(const iw_t *w, bool on_main, bool playing) {
    return on_main && playing && !w->ended && !w->over;
}

// A call main made (`on_main`), app's view PLAY or not (`playing`), on `path` (NULL for a descriptor's call; `fd_name`
// then names the descriptor, "stdout" for the standard output): counted with its site when a window is open.
static inline void iw_note(iw_t *w, bool on_main, bool playing, iw_call_t call, const char *path, const char *fd_name) {
    static const char *const IW_NAMES[IW_CALLS] = {"open",  "close", "read",  "write", "lseek",  "remove", "mkdir",
                                                   "chdir", "stat",  "dopen", "dread", "dclose", "devctl"};
    if (!iw_open(w, on_main, playing)) {
        return;
    }
    w->first = w->calls == 0u ? w->frame : w->first;
    w->calls++;
    char text[IW_NAME];
    uint32_t used = 0;
    iw_cat(text, sizeof text, &used, IW_NAMES[(uint32_t)call < (uint32_t)IW_CALLS ? call : 0], false);
    iw_cat(text, sizeof text, &used, " ", false);
    uint32_t cut = 0;
    while (path != NULL && w->dir != NULL && w->dir[cut] != '\0' && path[cut] == w->dir[cut]) {
        cut++;
    }
    const bool inside = path != NULL && w->dir != NULL && w->dir[cut] == '\0';
    iw_cat(text, sizeof text, &used,
           path == NULL ? (fd_name != NULL ? fd_name : "fd")
           : inside     ? path + cut
                        : "-",
           true);
    for (uint32_t i = 0; i < w->sites; i++) {
        uint32_t k = 0;
        while (k < used && w->site[i].text[k] == text[k]) {
            k++;
        }
        if (k == used && w->site[i].text[k] == '\0') {
            w->site[i].n++;
            return;
        }
    }
    if (w->sites < (uint32_t)IW_SITES) {
        iw_site_t *s = &w->site[w->sites++];
        uint32_t n = 0;
        iw_cat(s->text, sizeof s->text, &n, text, false);
        s->n = 1u;
    }
}

// The entry's frame hook (main) after frame `frame`, app's view PLAY or not: a session's end record closed the window
// until the view has left PLAY.
static inline void iw_frame(iw_t *w, uint32_t frame, bool playing) {
    w->frame = frame;
    w->ended = w->ended && playing;
}

// A session's end record (`over` false) or the run's end (true): the window closed before main writes its files.
static inline void iw_end(iw_t *w, bool over) {
    w->ended = true;
    w->over = w->over || over;
}

#endif // US_TEST_IOWATCH_H
