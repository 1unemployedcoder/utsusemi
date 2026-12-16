// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The player's modes as test_play.c's `hostrun` drives them in its mode argument beyond auto, skip, read and click
// (synthetic packages only, G-DATA-1; converter/tests/test_play_hostrun.py): `toggle` switches auto mode on in the
// frame where the session first waits for the player; `o<n>` runs in auto mode and switches it off at frame n; `x<n>`
// runs in auto mode and confirms once at frame n; `k<n>` holds skip, skip unread on, from frame n; the skip check's
// keys (us_test_skip.h: `held`, `first`, `onoff`) run in auto mode with that key; `h<n1>:<n2>:<f>`, the held reading
// (tools/window.py's, ruling LR-281: the lights' CPU only bites while the reader stays on one line), holds the skip
// check's `held` key until n1 ops have run (skip unread on), auto mode off, and answers each wait for the player at
// once until n2 ops have run, only after f frames of waiting from then on (the ops counted as the frame-counter
// build's pad script counts them: every op, md_op_done; its `skip held <n1>` and `hold <n2> <f>`). The player answers a
// wait for it only from MD_ANSWER frames after the mode's own input (after frame 0 in `x<n>`; at once with a skip
// check's key), so a wait that the mode's input does not end shows as the answer's time, not as a session waiting for
// ever.

#ifndef US_TEST_MODES_H
#define US_TEST_MODES_H

#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>

#include "play/play.h"
#include "us_test_skip.h"

// The frames from a mode's input to the player's first answer (10 s at 60 fps: past every auto wait of the scenes).
#define MD_ANSWER 600u

static struct {
    char kind;       // 0: none of these modes; 's': a skip check's key
    uint32_t n;      // its frame; `h`: the ops the skip key is held for
    uint32_t done;   // `toggle`: the frame it switched in + 1 (0: not yet)
    uint32_t hold;   // `h`: the ops after which a wait is held
    uint32_t frames; // `h`: the frames a wait is held
    uint32_t ops;    // the ops run (md_op_done)
    uint32_t waited; // `h`: the frames the session has waited for the player in a row
} s_md;

// An op has ended (the host run's trace hook): counted for `h`.
static inline void md_op_done(void) {
    s_md.ops++;
}

// Reads mode argument `mode`: whether it is one of these.
static inline bool md_parse(const char *mode) {
    const char k = sk_parse(mode) ? 's' : mode[0];
    s_md.kind = k == 't' || k == 'o' || k == 'x' || k == 'k' || k == 's' || k == 'h' ? k : 0;
    char *end = NULL;
    s_md.n = s_md.kind != 0 && k != 't' ? (uint32_t)strtoul(mode + 1, &end, 10) : 0u;
    s_md.done = 0;
    s_md.ops = 0;
    s_md.waited = 0;
    if (k == 'h') { // `h<n1>:<n2>:<f>`
        s_md.hold = end != NULL && *end == ':' ? (uint32_t)strtoul(end + 1, &end, 10) : 0u;
        s_md.frames = end != NULL && *end == ':' ? (uint32_t)strtoul(end + 1, NULL, 10) : 0u;
        (void)sk_parse("held");
    }
    return s_md.kind != 0;
}

// The mode's input for frame `f` of session `p` into `in` (its auto toggle, confirm and skip) and whether the player
// answers a wait for it there (s_pt_ask's value).
static inline bool md_input(const us_play_t *p, uint32_t f, us_play_input_t *in) {
    switch (s_md.kind) {
    case 't':
        in->auto_toggle = s_md.done == 0u && us_play_awaits_input(p);
        s_md.done = in->auto_toggle ? f + 1u : s_md.done;
        return s_md.done != 0u && f >= s_md.done + MD_ANSWER;
    case 'o':
        in->auto_toggle = f == 0u || f == s_md.n;
        return f >= s_md.n + MD_ANSWER;
    case 'x':
        in->auto_toggle = f == 0u;
        in->confirm = f == s_md.n;
        return f >= MD_ANSWER;
    case 'k':
        in->skip = f >= s_md.n;
        return f >= s_md.n + MD_ANSWER;
    case 's':
        in->auto_toggle = f == 0u;
        sk_input(p, in);
        return true;
    case 'h':
        in->skip = false; // the key released once its ops have run (the run's input persists frame to frame)
        if (s_md.ops < s_md.n) {
            sk_input(p, in);
        }
        s_md.waited = us_play_awaits_input(p) ? s_md.waited + 1u : 0u;
        return s_md.ops < s_md.hold || s_md.waited > s_md.frames;
    default:
        return true;
    }
}

#endif // US_TEST_MODES_H
