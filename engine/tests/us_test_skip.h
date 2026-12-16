// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The skip key of the whole game's skip check (tools/wholegame.py `--mode`; the crash of 2026-12-12: New game, skip
// pressed after the session's start), the same in the host run (test_play.c `hostrun`'s mode argument) and in the
// whole game's EBOOT (us_test_slice.h, the plan's `mode` line), so the two traces can be compared: each frame's key
// follows from the session's own state, never from a count of frames (a residency stall repeats a frame in one run and
// not the other). Skip unread is on (every line skipped, as the reference's forced skip); the session's auto mode and
// the player's confirm when it waits for him are the runs' own. `held`: the key held from the session's first frame;
// `first`: pressed at the session's first message (its first wait in a MSG) and held from then on; `onoff`: held
// through the even SK_ONOFF_US periods of the session's virtual clock and released through the odd ones. Whenever
// skip mode is stopped while the key is held (a choice, a MODE stop_skip pulse, skip-read: play's skip_latched), the
// key is released for a frame and pressed again, as a player presses it anew. A frame that repeats the vblank before it
// (the frame before was held: a residency stall, a draw that missed a picture) repeats that frame's key, so the key
// changes only at the vblanks both runs step through, whatever their stalls.

#ifndef US_TEST_SKIP_H
#define US_TEST_SKIP_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "play/play.h"
#include "vm/vm.h"

// `onoff`'s half period (us of the session's virtual clock): about sixty skipped messages, then a line or two read.
#define SK_ONOFF_US 2000000u

enum { SK_NONE = 0, SK_HELD = 1, SK_FIRST = 2, SK_ONOFF = 3 };

static struct {
    uint32_t kind;   // SK_*
    bool met;        // `first`: the session's first message was met
    bool down;       // the key at the last vblank
    bool stepped;    // a vblank has had its key
    uint64_t vblank; // that vblank's time (us)
} s_sk;

// Reads mode `mode`: whether it is one of these (`held`, `first`, `onoff`).
static inline bool sk_parse(const char *mode) {
    s_sk.met = false;
    s_sk.stepped = false;
    s_sk.kind = strcmp(mode, "held") == 0    ? SK_HELD
                : strcmp(mode, "first") == 0 ? SK_FIRST
                : strcmp(mode, "onoff") == 0 ? SK_ONOFF
                                             : SK_NONE;
    return s_sk.kind != SK_NONE;
}

// The skip key of this frame of session `p` into in->skip (none of these modes: in->skip as it is).
static inline void sk_input(const us_play_t *p, us_play_input_t *in) {
    if (s_sk.kind == SK_NONE) {
        return;
    }
    const uint64_t v = us_vm_vblank_us(&p->vm);
    if (s_sk.stepped && v == s_sk.vblank) {
        in->skip = s_sk.down; // a held frame's repeat
        return;
    }
    s_sk.met = s_sk.met || us_play_msg_wait(p);
    bool down = true;
    if (s_sk.kind == SK_FIRST) {
        down = s_sk.met;
    } else if (s_sk.kind == SK_ONOFF) {
        down = (v / SK_ONOFF_US) % 2u == 0u;
    }
    in->skip = down && !p->skip_latched;
    s_sk.down = in->skip;
    s_sk.stepped = true;
    s_sk.vblank = v;
}

#endif // US_TEST_SKIP_H
