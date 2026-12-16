// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: loader.h (a cancel names a tag and a reply; reads on one landing word land in the order posted).
// The reads one requester of the audio thread posts on one landing word (audio_int.h us_audio_reads_t): the tags whose
// reads a stop or a start left behind, cancelled in order as the loader's audio ring has room, so no cancel is lost
// to a full ring or overwritten by the next stop or start (a stream slot's, the backlog replay's).

#include "audio/audio_int.h"
#include "loader/loader.h"

void us_audio_reads_leave(us_audio_reads_t *r) {
    if (r->cancel == 0u) {
        r->old = r->tag;
    }
    r->upto = r->tag;
    r->cancel = r->posted != US_LOAD_ACQ(r->landed) ? 1u : 0u;
}

void us_audio_reads_cancel(us_audio_reads_t *r) {
    const us_loader_reply_t reply = {NULL, r->landed};
    while (r->cancel != 0u && us_loader_cancel_audio(r->old, reply)) {
        r->cancel = r->old != r->upto ? 1u : 0u;
        r->old++;
    }
}
