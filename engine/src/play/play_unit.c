// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The reading unit (ruling LR-94, text.md section 5; the converter's `ir.messages.Messages.ahead` states the same
// rules): the messages from one auto wait to the next. The page turns of a message our layout split over pages hold
// for shares of the unit's auto wait (its own, or for a message without wait the next waiting message's), and the time
// the shares of the unit's messages without wait put it behind comes out of that wait, so the unit ends when the
// original's would (later only by the time the pages' own holds added beyond their shares, ruling LR-98: play_msg.c).
// The look-ahead follows the straight path from the op after the running MSG (an unconditional JUMP followed)
// up to and with the next MSG with wait; an op that waits for the player, the end, or a flow it cannot follow ends it
// without one.

#include "play/play_int.h"

// The ops that end the scan without an auto wait: the player's waits and the end, and the flow a straight scan cannot
// follow (messages.UNIT_STOPS).
static bool stop(uint32_t code) {
    return code == US_OP_CHOICE || code == US_OP_MENU || code == US_OP_WAIT_CLICK || code == US_OP_END ||
           code == US_OP_JUMP_IF || code == US_OP_CALL || code == US_OP_RET;
}

// The look-ahead's state: the page shown and the records revealed on it, the nodes on pages a turn will end, and the
// nodes on the page shown that no turn has ended yet (a page break drops them).
typedef struct scan_t {
    uint32_t page;
    uint32_t revealed;
    uint32_t acc;
    uint32_t pending;
} scan_t;

// A MSG on the look-ahead: the nodes it types on each of its pages (each page but its last one its own turn ends).
static void scan_msg(const us_play_t *p, scan_t *s, const us_op_msg_t *m) {
    const uint32_t n = m->pages > 0u ? m->pages : 1u;
    const int32_t value = (int32_t)us_play_value(p, m->reveal_end);
    const uint32_t reveal = value > 0 ? (uint32_t)value : 0u;
    for (uint32_t j = 0; j < n; j++) {
        const uint32_t first = j > 0u ? 0u : s->revealed;
        const uint32_t got = us_text_block_nodes(&p->block, s->page + j, first, j + 1u == n ? reveal : UINT32_MAX);
        if (j + 1u < n) {
            s->acc += s->pending + got;
            s->pending = 0;
        } else {
            s->pending += got;
        }
    }
    s->page += n - 1u;
    s->revealed = n > 1u || reveal > s->revealed ? reveal : s->revealed;
}

bool us_play_unit_ahead(const us_play_t *p, uint32_t pending, uint32_t *rest, uint32_t *auto_bytes) {
    uint32_t words = 0;
    uint32_t pc = 0;
    const uint32_t *code = us_vm_level_code(&p->vm, us_vm_depth(&p->vm), &words, &pc);
    us_op_t op;
    uint32_t next = 0;
    if (code == NULL || us_ops_decode(code, words, pc, &op, &next) != US_OK) {
        return false;
    }
    // from the page the running MSG ends on
    scan_t s = {.page = p->text.shown_page + p->text.typing.pages_on,
                .revealed = p->text.typing.reveal,
                .acc = 0,
                .pending = pending};
    for (uint32_t hops = 0; next < words && hops <= words;) {
        if (us_ops_decode(code, words, next, &op, &next) != US_OK) {
            return false;
        }
        const uint32_t c = (uint32_t)op.code;
        if (c == US_OP_JUMP) {
            next = (uint32_t)((int64_t)next + op.u.jump.target);
            hops++;
        } else if (stop(c) || (c == US_OP_PAGE && op.u.page.page == 0xFFFFFFFFu)) {
            return false;             // the player's wait, the end, a flow not followed, or no page to read
        } else if (c == US_OP_PAGE) { // a page break ends the page before any turn: its text is on no turn's page
            s = (scan_t){.page = op.u.page.page + (uint32_t)us_play_value(p, op.u.page.select), .acc = s.acc};
        } else if (c == US_OP_MSG) {
            scan_msg(p, &s, &op.u.msg);
            if ((op.u.msg.flags & (uint32_t)US_MSG_FLAGS_WAIT) != 0u) {
                *rest = s.acc + s.pending;
                *auto_bytes = op.u.msg.auto_bytes;
                return true;
            }
        }
    }
    return false;
}

void us_play_unit_end(us_play_t *p) {
    p->led->unit_hold = 0;
    p->led->unit_typed = 0;
}
