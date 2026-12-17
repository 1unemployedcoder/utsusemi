// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// MSG on the virtual clock (script.md section 6; analysis note A-15, rulings W3-R20, W3-R46, W3-R59; the converter's
// `ir.messages` and `ir.textpoll` state the same rules): in ADV a message with its plate's bit first presents its name
// plate's frame; the typing primitive is polled once per pass, its first poll at the next vblank when the step
// presents, a poll that draws presents (the next at the next vblank), one that draws nothing comes the idle sleep
// later, and the typing ends at the poll after the one that shows the last glyph (`text` types; play times the polls).
// A waiting message in auto mode then waits for the first poll at or after its voice's end, the auto delay, and returns
// at the poll after the one that finds it run out; without auto mode the player's confirm ends it. A line end pushes
// the backlog entry and in ADV clears the page by a form feed. In skip mode the page shows at once for
// skip_frames_per_page frame yields. A message over several pages (MSG's `pages`, rulings LR-17, LR-87; text.md
// section 5) types each page and waits at each page's end but the last: in auto mode until the one cadence over all
// its pages starts the next page's first node plus the shares of the auto delay waited so far (each page's share its
// typing nodes over the message's), without auto mode for the player's confirm; then the next page shows and types on.
// Its last page's advance counts from the one cadence's typing end, so it returns where one page would have. Its one
// voice runs on across its pages; skip mode shows its last page at once. The shares are of its reading unit's auto
// wait (play_unit.c, ruling LR-94): a message without wait borrows the next waiting message's, whose advance gives the
// time back. Every turn also holds the page, once typed, for its own text's auto delay (ruling LR-98): the time that
// adds beyond the share's turn (all of it where no auto wait follows before the player's wait) is added time, which
// no advance gives back. The player's modes reach the message where it stands (script.md section 6): auto mode
// switched on while it waits for the player gives it the auto advance (or turn) its typing's end would have had, at
// once where that time has passed, switched off it waits for the player again; the player's input, and skip mode
// where skip-read lets it, completes the typing and ends the wait at the typing's end, the auto wait too (analysis
// note A-15 section 3.3).

#include "base/us_assert.h"
#include "play/play_int.h"

#define CURSOR_US ((int64_t)US_BUDGET_PLAY_CURSOR_INTERVAL_MS * 1000)
#define IDLE_US   ((int64_t)US_BUDGET_PLAY_IDLE_SLEEP_MS * 1000)

// The MSG procedure's stages: its start, its typing, the player's confirm at its end, its end reached, done; at the end
// of a page it runs on from, the auto wait for the next page and the player's confirm (ruling LR-87); at a waiting
// message's end in auto mode, the auto advance's polls (advance_poll), then the wait for the return they found (or the
// time the player's input gave). At each of these waits `op.b` holds the typing's end it follows, and at a page's
// `op.m` the nodes read since the reading unit's last turn (the turn's weight).
enum {
    S_START = 0,
    S_TYPING = 1,
    S_INPUT = 2,
    S_END = 3,
    S_DONE = 4,
    S_TURN = 5,
    S_PAGE_INPUT = 6,
    S_AUTO = 7,
    S_RETURN = 8,
};

// The one cadence's typing end (cadence's node).
#define END_NODE UINT32_MAX

static uint32_t s_advance_polls; // us_play_advance_polls

uint32_t us_play_advance_polls(void) {
    return s_advance_polls;
}

static bool line_end(const us_op_msg_t *o) {
    return (o->flags & (uint32_t)US_MSG_FLAGS_LINE_END) != 0u;
}

// The runtime's backlog line at a MSG's start, while the backlog records: the line keeps the voice the message took
// after its earlier messages' (the original's backlog keeps every message's and replays them in turn, census
// 3bff02683e192e35:100-116; INV-TXT-1); the MSG joins the line, its line end opening a new one after it.
static void joined(us_play_t *p, const us_op_msg_t *o) {
    if (p->led->modes[US_MODE_BACKLOG_OFF] == 0u) {
        us_text_line_voice(&p->text, &p->block, o->voice);
        p->led->joined = !line_end(o);
    }
}

// Whether the MSG presents its name plate's frame before its typing (ADV, its plate bit or plate_open on a new line).
static bool plate(const us_play_t *p, const us_op_msg_t *o) {
    const bool bit = (o->flags & (uint32_t)US_MSG_FLAGS_PLATE) != 0u ||
                     ((o->flags & (uint32_t)US_MSG_FLAGS_PLATE_OPEN) != 0u && !p->led->joined);
    return p->led->style == US_WINDOW_ADV && bit;
}

// The delay per byte of the auto advance (us): the scene override's auto-wait setting, else the player's.
static int64_t delay_per_byte(const us_play_t *p) {
    const us_play_ledger_t *s = p->led;
    const uint32_t w = s->scene_speed >= 0 ? s->scene_wait : p->config.auto_wait;
    if (w >= US_FORMATS_SCRIPT_HEADER_AUTO_TABLE_ENTRIES) {
        return 0;
    }
    return (int64_t)us_le32(p->dir.auto_table + (size_t)w * 4u);
}

// The cursor at poll `t` (textpoll.advance): its first picture at the first poll at or after the voice's end (`*x`
// set; where the voice ended before the typing's end `end`, the delay and the pictures count from the later of `since`
// and the voice's end), the next each cursor interval; whether the poll draws.
static bool cursor(int64_t t, int64_t end, int64_t voice, int64_t since, int64_t *x, int64_t *pictures) {
    if (*x == US_PLAY_NONE && (voice == US_PLAY_NONE || t >= voice)) {
        *x = voice != US_PLAY_NONE && voice > end ? t : us_play_max(since, voice == US_PLAY_NONE ? since : voice);
        *pictures = *x + CURSOR_US;
        while (*pictures <= t) {
            *pictures += CURSOR_US;
        }
        return true;
    }
    if (*x != US_PLAY_NONE && t >= *pictures) {
        while (*pictures <= t) {
            *pictures += CURSOR_US;
        }
        return true;
    }
    return false;
}

// One poll at `op.end` of a waiting message's auto advance from its typing's end `op.b` (textpoll.advance): the
// cursor's first picture at the first poll at or after the voice's end (`op.a`), the advance due the auto delay later,
// found at the first poll at or after it, the call returning at the next poll; a poll after a presenting pass at the
// next vblank, else at once. Its polls are taken as the clock reaches each (S_AUTO), so a step takes those due by its
// vblank and none of the wait's later ones: in a scene that presents at every pass a wait of seconds is a poll each
// vblank, and the step that took them all at the typing's end took the PSP 15 to 29 ms (lane CPUFRAME). Between polls
// `op.end` is the next one's time, `op.c` the cursor's first picture (US_PLAY_NONE before it), `op.e` before that
// picture the time its delay and pictures count from at the earliest (the one cadence's typing end of a message over
// several pages, the typing's end for one page) and after it the cursor's next picture, `op.f` the auto delay; once
// the return is found, `op.end` holds it (S_RETURN).
static void advance_poll(us_play_t *p) {
    s_advance_polls++;
    const int64_t t = p->op.end;
    const int64_t voice = p->op.a;
    const int64_t delay = p->op.f;
    int64_t x = p->op.c;
    const int64_t since = x == US_PLAY_NONE ? p->op.e : 0;
    int64_t pictures = x == US_PLAY_NONE ? 0 : p->op.e;
    const bool drew = cursor(t, p->op.b, voice, since, &x, &pictures);
    const bool pres = us_play_passes(p, t); // every poll is a pass of the other sources too
    p->op.c = x;
    p->op.e = x == US_PLAY_NONE ? since : pictures;
    if (x != US_PLAY_NONE && t >= x + delay) {
        p->op.end = drew || pres ? us_play_yields(p, t, 1u) : t;
        p->op.stage = S_RETURN;
    } else if (drew || pres) {
        p->op.end = us_play_yields(p, t, 1u);
    } else {
        const int64_t target = x == US_PLAY_NONE ? voice : (x + delay < pictures ? x + delay : pictures);
        const int64_t due = us_play_next_present(p, t);
        p->op.end = due != US_PLAY_NONE && due < target ? due : target;
    }
}

// The advance's polls due by `now`; with `all` every one up to its return, as the typing's end took them before the
// polls were spread over the steps: the player's confirm and auto mode switched off meet the advance with every pass
// of its polls taken (the threads' passes they took ahead), so whatever follows finds the state it found then.
// Whether its return is found.
static bool advance_to(us_play_t *p, int64_t now, bool all) {
    while (p->op.stage == S_AUTO && (all || p->op.end <= now)) {
        advance_poll(p);
    }
    return p->op.stage == S_RETURN;
}

// The MSG's start: the page's glyphs it reveals, the plate, the backlog line, the voice it paces by, the typing begun;
// in skip mode its whole procedure. The time of its first poll, or its end (*done).
static int64_t msg_start(us_play_t *p, const us_op_msg_t *o, int64_t now, bool *done) {
    us_play_ledger_t *s = p->led;
    const int32_t reveal = (int32_t)us_play_value(p, o->reveal_end);
    s->revealed = reveal > (int32_t)s->revealed ? (uint32_t)reveal : s->revealed;
    const bool wait = (o->flags & (uint32_t)US_MSG_FLAGS_WAIT) != 0u;
    if (p->skipping) { // the page at once, then skip_frames_per_page frame yields; no voice paces it
        joined(p, o);
        us_play_take_voice(p);
        s->carried = US_PLAY_NONE;
        us_play_unit_end(p); // skip mode holds no turn
        s->fed = line_end(o) && s->style == US_WINDOW_ADV;
        const int64_t end = us_play_yields(p, now, p->dir.header->skip_frames_per_page);
        s->drawn = us_play_max(s->drawn, s->fed ? end : now);
        *done = true;
        return end;
    }
    if (plate(p, o)) { // the name plate's frame, presented before the typing
        s->drawn = us_play_max(s->drawn, now);
    }
    joined(p, o);
    const int64_t own = s->voice_next_on ? s->voice_next_end : US_PLAY_NONE;
    const bool carried = s->carried != US_PLAY_NONE;
    const int64_t voice = carried ? s->carried : own;                    // the carried voice first
    const int64_t hold = carried ? s->carried_hold : s->voice_next_hold; // the unit's hold when it was played
    if (voice != US_PLAY_NONE && wait) { // a waiting message ends the carry, one without wait carries
        s->carried = US_PLAY_NONE;
    } else if (voice != US_PLAY_NONE && own != US_PLAY_NONE) {
        s->carried = own;
        s->carried_hold = s->voice_next_hold;
    }
    p->op.a = voice != US_PLAY_NONE ? voice - hold : US_PLAY_NONE; // its end as the original's (ruling LR-94)
    us_play_take_voice(p);
    s->fed = false;
    p->op.presented = us_play_passes(p, now);
    *done = false;
    return p->op.presented ? us_play_yields(p, now, 1u) : now;
}

// After the typing's end at `end` and the advance or the player's input at `ready`: a line end's backlog entry and an
// ADV page's form feed; the time the MSG returns.
static int64_t msg_finish(us_play_t *p, const us_op_msg_t *o, int64_t ready) {
    us_play_ledger_t *s = p->led;
    if (s->style == US_WINDOW_ADV && line_end(o)) { // ADV: a line end clears the page after the advance
        s->fed = true;
        ready = us_play_form_feed(p, ready, false);
    }
    if ((o->flags & (uint32_t)US_MSG_FLAGS_WAIT) != 0u) {
        us_play_unit_end(p); // its auto wait ends the reading unit (ruling LR-94)
    }
    s->drawn = us_play_max(s->drawn, ready); // drawn at the poll it returns at, the page's clear after it
    return ready;
}

// One poll of the typing at `t` (S_TYPING): the poll before it presented by its draw, so its pass is evaluated only
// now, when this poll shows that it was not the one that showed the last glyph (`op.b`, US_PLAY_NONE: none pending).
static bool poll(us_play_t *p, int64_t t, int64_t *next) {
    const us_text_poll_t r = us_text_msg_poll(&p->text, (uint64_t)t);
    if (r.ended) {
        return true;
    }
    if (p->op.b != US_PLAY_NONE) {
        (void)us_play_passes(p, p->op.b);
        p->op.b = US_PLAY_NONE;
    }
    if (r.drew) {
        p->op.b = t;
        *next = us_play_yields(p, t, 1u);
    } else {
        *next = us_play_passes(p, t) ? us_play_yields(p, t, 1u) : t + IDLE_US;
    }
    return false;
}

static bool auto_advance(const us_play_t *p) {
    return p->auto_mode || p->led->scene_speed >= 0;
}

// The one cadence of a message over several pages (textpoll.cadence, ruling LR-87): its typing of all its `op.n` nodes
// as one call at its start, polled on the typing's own draws only (for every speed whose glyph interval is at most its
// fade each such poll draws, so they are the polls whatever else presents); the time of its first poll whose step
// count reaches node `node`'s delay (where that node starts), or with END_NODE its typing's end.
static int64_t cadence(const us_play_t *p, uint32_t node) {
    us_text_typing_t ty = us_text_msg_cadence(&p->text, p->op.n, (uint64_t)p->op.t0);
    const uint32_t mark = node == END_NODE ? UINT32_MAX : us_text_typing_delay(&ty, node);
    int64_t t = p->op.presented ? us_play_yields(p, p->op.t0, 1u) : p->op.t0;
    for (;;) {
        const us_text_poll_t r = us_text_typing_poll(&ty, (uint64_t)t);
        if (r.ended || (node != END_NODE && ty.count >= mark)) {
            return t;
        }
        t = r.drew ? us_play_yields(p, t, 1u) : t + IDLE_US;
    }
}

// The typing ended at `end` on a page the MSG runs on from: its internal wait (rulings LR-87, LR-94, LR-98). In auto
// mode the next page shows where the one cadence starts its first node plus how far this message's turns put it behind
// plus the page's share, not before `end`, and not before the page has shown its own text's auto delay from `end` (the
// nodes read since the unit's last turn x the delay per byte); a share is the reading unit's auto wait the shares have
// not yet taken (`op.c` less `op.d`, the time the own holds added) over the nodes still to read, times the nodes read
// since the unit's last turn (the earlier messages' text on this page, then this page's), rounded down; with no auto
// wait ahead (a message without wait before the player's wait) nothing. Without auto mode at the player's confirm.
static void turn_time(us_play_t *p, const us_op_msg_t *o);

static void page_end(us_play_t *p, const us_op_msg_t *o, int64_t end) {
    us_play_ledger_t *s = p->led;
    const uint32_t typed = us_text_msg_page_nodes(&p->text);
    p->op.m = s->unit_typed + typed;
    s->unit_typed = 0;
    p->op.k += typed; // the nodes of the pages typed so far: the next page's first node's index
    p->op.b = end;
    if (auto_advance(p)) {
        turn_time(p, o);
    } else {
        p->op.stage = S_PAGE_INPUT;
    }
}

// The auto mode turn of the page whose typing ended at `op.b` with weight `op.m` (page_end's rules): its time into
// `op.end`, the procedure's S_TURN.
static void turn_time(us_play_t *p, const us_op_msg_t *o) {
    us_play_ledger_t *s = p->led;
    const int64_t end = p->op.b;
    const uint32_t seg = p->op.m;
    uint32_t rest = p->op.n - p->op.k; // the message's nodes after this turn
    uint32_t bytes = o->auto_bytes;
    bool unit = (o->flags & (uint32_t)US_MSG_FLAGS_WAIT) != 0u;
    if (!unit) { // the unit after this message, from its last page's text on
        const uint32_t page = p->text.shown_page + p->text.typing.pages_on;
        const uint32_t last = us_text_block_nodes(&p->block, page, 0u, p->text.typing.reveal);
        uint32_t after = 0;
        unit = us_play_unit_ahead(p, last, &after, &bytes);
        rest = rest - last + after;
    }
    int64_t share = 0; // no auto wait ahead: nothing to borrow
    if (unit) {        // the wait the unit's shares have not yet taken (`op.c`: how far behind the one cadence its
                       // turns put this message, `op.d` of it the own holds' added time)
        const int64_t left = us_play_max(0, (int64_t)bytes * delay_per_byte(p) - s->unit_hold - (p->op.c - p->op.d));
        share = seg + rest > 0u ? left * (int64_t)seg / (int64_t)(seg + rest) : 0;
    }
    const int64_t mark = cadence(p, p->op.k);
    const int64_t lent = us_play_max(end, mark + p->op.c + share);         // the share's turn
    p->op.end = us_play_max(lent, end + (int64_t)seg * delay_per_byte(p)); // its own text's delay once typed (LR-98)
    p->op.d += p->op.end - lent;                                           // added time, not given back
    p->op.c = p->op.end - mark;
    p->op.stage = S_TURN;
}

// The next page shown at `t` (a draw, so the pass there presents) and typed on: its first poll at the next vblank.
static us_err_t turn(us_play_t *p, int64_t t) {
    p->led->drawn = us_play_max(p->led->drawn, t);
    const bool presented = us_play_passes(p, t);
    p->op.b = US_PLAY_NONE;
    p->op.end = presented ? us_play_yields(p, t, 1u) : t;
    p->op.stage = S_TYPING;
    return us_text_msg_continue(&p->text, &p->block, (uint64_t)t);
}

// A message without wait ends at `end`: the reading unit's text since its last turn (this message's on its last page,
// or added to the earlier's on a page it did not turn) and, for one over several pages with an auto wait ahead in auto
// mode, the time its turns put it behind its one cadence less the time its pages' own holds added (`op.d`), which that
// wait gives back (rulings LR-94, LR-98).
static void unit_text(us_play_t *p, const us_op_msg_t *o, int64_t end) {
    us_play_ledger_t *s = p->led;
    const uint32_t typed = us_text_msg_page_nodes(&p->text);
    if (o->pages <= 1u) {
        s->unit_typed += typed;
        return;
    }
    uint32_t after = 0;
    uint32_t bytes = 0;
    if (auto_advance(p) && us_play_unit_ahead(p, typed, &after, &bytes)) {
        s->unit_hold += end - cadence(p, END_NODE) - p->op.d;
    }
    s->unit_typed = typed;
}

// A page's internal wait at `now` (S_TURN: until the next page's time; S_PAGE_INPUT: the player's confirm), then the
// next page and its first poll: whether the procedure waits now (or failed: *err).
static bool page_wait(us_play_t *p, int64_t now, us_err_t *err) {
    if (p->op.stage == S_PAGE_INPUT) {
        if (!p->op.event) {
            p->op.event = true;
            us_vm_wait_event(&p->vm);
            return true;
        }
        p->op.event = false; // the confirm came: a confirm during the next page's typing completes it
        p->op.end = now;
    } else if (us_play_until(p, p->op.end)) {
        return true;
    }
    *err = turn(p, now);
    return *err != US_OK || us_play_until(p, p->op.end);
}

// The auto advance of a waiting message whose typing ended at `op.b` begun (S_AUTO, its first poll there): the unit's
// end, timed as the original's: its typing's end and its voice's (`op.a`) less the time the unit's shares put them
// behind (ruling LR-94), its own holds' added time kept (`op.d`, ruling LR-98).
static void auto_begin(us_play_t *p, const us_op_msg_t *o) {
    const int64_t end = p->op.b;
    p->op.f = (int64_t)o->auto_bytes * delay_per_byte(p);
    p->op.e = (o->pages > 1u ? cadence(p, END_NODE) : end) + p->op.d - p->led->unit_hold;
    p->op.c = US_PLAY_NONE;
    p->op.end = end;
    p->op.stage = S_AUTO;
}

// The typing ended at `end`: a page's internal wait, or at its last page the auto advance's wait, or the player's
// input, or none without wait.
static void typed(us_play_t *p, const us_op_msg_t *o, int64_t end) {
    if (us_text_msg_runs_on(&p->text)) {
        page_end(p, o, end);
        return;
    }
    if ((o->flags & (uint32_t)US_MSG_FLAGS_WAIT) == 0u) {
        unit_text(p, o, end);
        p->op.end = msg_finish(p, o, end);
        p->op.stage = S_END;
        return;
    }
    p->op.b = end;
    if (auto_advance(p)) {
        auto_begin(p, o);
        return;
    }
    p->op.stage = S_INPUT; // the player's confirm
}

// The MSG's text: its typing begun on the shown page at the speed in force, the nodes it types over all its pages
// counted (`op.n`); in skip mode every page shown at once.
static us_err_t text_begin(us_play_t *p, const us_op_msg_t *o, int64_t now) {
    const us_script_speed_t speed = us_play_speed(p);
    const bool instant = (o->flags & (uint32_t)US_MSG_FLAGS_INSTANT) != 0u || p->skipping;
    const int32_t reveal = (int32_t)us_play_value(p, o->reveal_end);
    const uint32_t pages_on = o->pages > 0u ? o->pages - 1u : 0u; // the later pages it runs on (MSG's `pages`, LR-17)
    us_err_t err =
        us_text_msg_begin(&p->text, reveal > 0 ? (uint32_t)reveal : 0u, pages_on, &speed, instant, (uint64_t)now);
    p->op.n = err == US_OK && pages_on > 0u ? us_text_msg_nodes(&p->text, &p->block) : 0u;
    if (err == US_OK && p->skipping) { // every page at once, its last shown
        err = us_text_msg_show_all(&p->text, &p->block, (uint64_t)now);
    }
    return err;
}

// The MSG's end: a line end pushes the backlog line (unless backlog_off), and the procedure waits for `op.end`.
static us_err_t finish(us_play_t *p, const us_op_msg_t *o) {
    if (line_end(o)) {
        us_key_site_t site;
        (void)us_vm_site_key(&p->vm, US_VM_SITE_MSG, &site);
        us_text_line_end(&p->text, &site, p->led->modes[US_MODE_BACKLOG_OFF] == 0u);
    }
    p->op.stage = S_DONE;
    (void)us_play_until(p, p->op.end);
    return US_OK;
}

bool us_play_msg_confirm(us_play_t *p, int64_t v) {
    if (p->op.code != US_OP_MSG) {
        return false;
    }
    if (p->op.stage == S_TYPING) {
        us_text_msg_finish(&p->text); // the next poll ends the typing
        return true;
    }
    if (p->op.stage == S_AUTO || p->op.stage == S_RETURN || p->op.stage == S_TURN) {
        (void)advance_to(p, 0, true);
        p->op.stage = p->op.stage == S_TURN ? S_TURN : S_RETURN;
        p->op.end = v; // the input ends the auto wait now
        return true;
    }
    return false;
}

void us_play_msg_mode(us_play_t *p) {
    if (p->op.code != US_OP_MSG || !p->vm.in_op || us_vm_stalled(&p->vm) || us_vm_ended(&p->vm)) {
        return;
    }
    const us_op_msg_t *o = &p->vm.op.u.msg;
    const bool on = auto_advance(p);
    const uint32_t stage = p->op.stage;
    if (on && p->op.event && stage == S_INPUT) {
        auto_begin(p, o); // its polls up to the step's vblank taken at its entry
    } else if (on && p->op.event && stage == S_PAGE_INPUT) {
        turn_time(p, o);
    } else if (!on && (stage == S_AUTO || stage == S_RETURN || stage == S_TURN)) {
        (void)advance_to(p, 0, true);
        p->op.stage = stage == S_TURN ? S_PAGE_INPUT : S_INPUT; // its entry waits for the player
    } else {
        return;
    }
    p->op.event = false;
    us_vm_wake(&p->vm, us_vm_vblank_us(&p->vm));
}

int64_t us_play_msg_held_until(const us_play_t *p) {
    if (p->op.code != US_OP_MSG || !p->vm.in_op) {
        return US_PLAY_NONE;
    }
    switch (p->op.stage) {
    case S_AUTO: {
        // the cursor's first picture once found, else the earliest it can come (the voice's end, else the time its
        // delay counts from: cursor's rule), plus the auto delay: advance_poll finds the return no earlier
        const int64_t x = p->op.c != US_PLAY_NONE ? p->op.c : (p->op.a != US_PLAY_NONE ? p->op.a : p->op.e);
        return x + p->op.f;
    }
    case S_RETURN:
    case S_TURN:
        return p->op.end; // the return found, the next page's time
    case S_INPUT:
    case S_PAGE_INPUT:
        return INT64_MAX; // the player's confirm
    default:
        return US_PLAY_NONE; // typing, or a page turning
    }
}

bool us_play_msg_skip(us_play_t *p) {
    const uint32_t stage = p->op.stage;
    const bool waits = stage == S_TYPING || stage == S_INPUT || stage == S_AUTO || stage == S_RETURN ||
                       stage == S_TURN || stage == S_PAGE_INPUT;
    if (p->op.code != US_OP_MSG || !p->vm.in_op || !waits) {
        return false;
    }
    if (!p->config.skip_unread && !us_vm_seen_last(&p->vm)) {
        p->skipping = false; // skip-read stops at a line not seen (script.md section 7): anew on the key
        p->skip_latched = true;
        return false;
    }
    return true;
}

// The waiting message's end (S_AUTO: the auto advance's polls due now, then its next poll; S_RETURN: until the
// return they found, or the time a mode change or the player's input gave; S_INPUT: the player's confirm), then its
// finish: whether it waits now.
static bool end_wait(us_play_t *p, const us_op_msg_t *o) {
    if (p->op.stage == S_AUTO && !advance_to(p, (int64_t)us_vm_now(&p->vm), false)) {
        (void)us_play_until(p, p->op.end); // the next poll, after now
        return true;
    }
    if (p->op.stage == S_RETURN) {
        if (us_play_until(p, p->op.end)) {
            return true;
        }
        p->op.end = msg_finish(p, o, (int64_t)us_vm_now(&p->vm));
    } else if (p->op.stage == S_INPUT) {
        if (!p->op.event) {
            p->op.event = true;
            us_vm_wait_event(&p->vm);
            return true;
        }
        p->op.end = msg_finish(p, o, (int64_t)us_vm_now(&p->vm));
    }
    return false;
}

us_err_t us_play_h_msg(void *ctx, const us_op_t *op) {
    us_play_t *p = ctx;
    const us_op_msg_t *o = &op->u.msg;
    if (p->op.stage == S_DONE) {
        return US_OK; // re-entered after its last wait
    }
    if (p->op.stage == S_START) {
        const int64_t now = (int64_t)us_vm_now(&p->vm);
        if (p->skipping && !p->config.skip_unread && !us_vm_seen_last(&p->vm)) {
            p->skipping = false; // skip-read stops at a line not seen (script.md section 7): anew on the key
            p->skip_latched = true;
        }
        bool done = false;
        const int64_t first = msg_start(p, o, now, &done);
        us_err_t err = text_begin(p, o, now);
        if (err != US_OK) {
            return err;
        }
        p->op.b = US_PLAY_NONE;
        p->op.end = first;
        if (done) {
            return finish(p, o);
        }
        p->op.stage = S_TYPING;
        if (us_play_until(p, first)) {
            return US_OK;
        }
    }
    while (p->op.stage == S_TYPING || p->op.stage == S_TURN || p->op.stage == S_PAGE_INPUT) {
        const int64_t now = (int64_t)us_vm_now(&p->vm);
        int64_t next = now;
        if (p->op.stage != S_TYPING) {
            us_err_t err = US_OK;
            if (page_wait(p, now, &err)) {
                return err;
            }
        } else if (poll(p, now, &next)) {
            typed(p, o, now);
        } else if (us_play_until(p, next)) {
            return US_OK;
        }
    }
    return end_wait(p, o) ? US_OK : finish(p, o);
}
