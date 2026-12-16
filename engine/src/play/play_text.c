// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The window, the text, the choices and the timers on the virtual clock (script.md sections 5-6; the bytecode spec's
// WINDOW_*, PAGE, BACKLOG_ADD, TEXT_SPEED, CHOICE, MENU, WAIT_CLICK, WAIT, PAUSE, TIMER_BASE, WAIT_UNTIL docs; the
// converter's `ir.timeline` and `ir.messages` state the same rules): a window op holds its lead, fade and tail only
// when it changes the window (rulings W3-R16, W3-R23, W3-R28, W3-R34); a page break holds the form feed of a shown page
// no feed has cleared (ruling W3-R59); a choice holds its open yields, the window's fades, its options window's and its
// close (ruling W3-R57); the player's input resumes the script at the vblank of the input.

#include "base/us_assert.h"
#include "play/play_int.h"

// ---- the window (timeline.window_op)
// ----------------------------------------------------------------------------------

static int64_t timed(const us_play_t *p, uint32_t ms) {
    return p->skipping ? 0 : us_play_us(ms);
}

// The end of a fade the original runs with the engine's layer fade from `t` for `fade` us: its time, and no sooner
// than the first vblank after its start, where it presents its end state (ruling W3-R34); drawn there.
int64_t us_play_layer_fade(us_play_t *p, int64_t t, int64_t fade) {
    t = us_play_max(t + fade, us_play_yields(p, t, 1u));
    p->led->drawn = us_play_max(p->led->drawn, t);
    return t;
}

// A window show's or hide's end: its lead yields, the fade polled by frame yields, its tail yields; with no time for
// the fade (skip mode) one tick, a hand-off yield, after a hide of a shown ADV window presents its cleared page.
int64_t us_play_window_fade(us_play_t *p, int64_t now, uint32_t lead, int64_t fade, uint32_t tail, bool clears) {
    us_play_ledger_t *s = p->led;
    int64_t t = us_play_yields(p, now, lead);
    if (!p->skipping) {
        t = us_play_polled(p, t, t + fade);
    } else {
        s->drawn = clears ? us_play_max(s->drawn, t) : s->drawn;
        t = us_play_handoff(p, t, 1u);
    }
    s->drawn = us_play_max(s->drawn, t); // the fade's last step drawn, then the tail
    return us_play_yields(p, t, tail);
}

static void window_visual(us_play_t *p, int64_t at, bool shown, uint32_t style, int64_t fade_end) {
    us_play_visual(
        p, &(us_play_visual_t){.t = at, .t2 = fade_end, .kind = US_PLAY_V_WINDOW, .a = shown ? 1u : 0u, .b = style});
}

static int64_t window_bar(us_play_t *p, const us_op_window_bar_t *o, int64_t now) {
    us_play_ledger_t *s = p->led;
    const uint32_t on = o->on != 0u ? 1u : 0u;
    if (on == s->bar) {
        return now;
    }
    s->bar = on;
    const int64_t fade = s->window && p->config.effects ? us_play_us(o->fade) : 0; // skip mode does not shorten it
    const int64_t t = us_play_layer_fade(p, now + timed(p, o->lead), fade);
    return t + timed(p, o->tail);
}

static int64_t window_style(us_play_t *p, const us_op_window_style_t *o, int64_t now) {
    us_play_ledger_t *s = p->led;
    if (o->style == s->style) {
        return now;
    }
    const bool adv = s->style == US_WINDOW_ADV;
    int64_t t = now;
    if (s->window) {
        const int64_t lead_end = us_play_yields(p, now, o->lead);
        t = us_play_window_fade(p, now, o->lead, us_play_us(o->fade), o->tail, adv);
        window_visual(p, lead_end, false, o->style, lead_end + us_play_gate(p, us_play_us(o->fade)));
        if (adv) {
            us_play_visual(p, &(us_play_visual_t){.t = lead_end, .kind = US_PLAY_V_CLEAR});
        }
    } else {
        window_visual(p, now, false, o->style, now);
    }
    s->fed = s->fed || (s->window && adv); // the hide clears an ADV page
    s->window = false;
    s->style = o->style;
    return us_play_yields(p, t, o->hold);
}

static int64_t window_op(us_play_t *p, const us_op_t *op, int64_t now) {
    us_play_ledger_t *s = p->led;
    if (op->code == US_OP_WINDOW_BAR) {
        return window_bar(p, &op->u.window_bar, now);
    }
    if (op->code == US_OP_WINDOW_STYLE) {
        return window_style(p, &op->u.window_style, now);
    }
    const bool show = op->code == US_OP_WINDOW_SHOW;
    if (show && s->window && s->faded) { // the fade back of a window a CHOICE faded (a99abe5292620a89:603-608)
        const us_op_window_show_t *o = &op->u.window_show;
        s->faded = false; // skip mode ends the two waits at once, not the fade
        const int64_t at = now + timed(p, o->unfade_lead);
        const int64_t t = us_play_layer_fade(p, at, us_play_us(o->unfade));
        window_visual(p, at, true, s->style, at + us_play_us(o->unfade));
        return t + timed(p, o->unfade_tail);
    }
    if (s->window == show) {
        return now;
    }
    const uint32_t lead = show ? op->u.window_show.lead : op->u.window_hide.lead;
    const uint32_t tail = show ? op->u.window_show.tail : op->u.window_hide.tail;
    const int64_t fade = us_play_us(show ? op->u.window_show.fade : op->u.window_hide.fade);
    const bool clears = !show && s->style == US_WINDOW_ADV;
    s->window = show;
    s->faded = s->faded && !show; // a hidden window's show makes it opaque at once
    s->fed = s->fed || clears;    // an ADV hide clears the page
    const int64_t lead_end = us_play_yields(p, now, lead);
    window_visual(p, lead_end, show, s->style, lead_end + us_play_gate(p, fade));
    if (clears) {
        us_play_visual(p, &(us_play_visual_t){.t = lead_end, .kind = US_PLAY_V_CLEAR});
    }
    return us_play_window_fade(p, now, lead, fade, tail, clears);
}

// ---- the timers (timeline._timer)
// --------------------------------------------------------------------------------------

static int64_t timer_op(us_play_t *p, const us_op_t *op, int64_t now) {
    us_play_ledger_t *s = p->led;
    switch ((uint32_t)op->code) {
    case US_OP_TIMER_BASE: {
        const int64_t adv = us_play_value(p, op->u.timer_base.advance);
        s->timer = adv != 0 ? s->timer + us_play_us(adv) : now;
        return now;
    }
    case US_OP_WAIT_UNTIL:
        us_vm_store(&p->vm, op->u.wait_until.dst, 1);
        return p->skipping ? now : us_play_max(now, s->timer + us_play_us(op->u.wait_until.time));
    case US_OP_WAIT: // skip mode: a clickable one (the original's key-watching wait) yields once first
        if (p->skipping) {
            return (op->u.wait.flags & (uint32_t)US_WAIT_FLAGS_CLICKABLE) != 0u ? us_play_handoff(p, now, 1u) : now;
        }
        return now + us_play_us(op->u.wait.time);
    default: { // PAUSE
        const us_op_pause_t *o = &op->u.pause;
        if (p->skipping && (o->flags & (uint32_t)US_PAUSE_FLAGS_GATED) != 0u) { // a fixed wait of an effect: none
            return now;
        }
        const int64_t t = (o->flags & (uint32_t)US_PAUSE_FLAGS_HANDOFF) != 0u ? us_play_handoff(p, now, o->yields)
                                                                              : us_play_yields(p, now, o->yields);
        return t + us_play_us(o->time);
    }
    }
}

// ---- the text ops (messages._page, _backlog, _text_speed)
// -------------------------------------------------------------

us_script_speed_t us_play_speed(const us_play_t *p) {
    const us_play_ledger_t *s = p->led;
    const int32_t speed = s->scene_speed >= 0 ? s->scene_speed
                          : s->speed >= 0     ? s->speed
                                              : (int32_t)p->config.text_speed;
    us_script_speed_t got = {0};
    if (speed >= 0 && (uint32_t)speed < p->speeds_count) {
        us_script_speed_read(p->dir.speeds + (size_t)speed * sizeof(us_script_speed_t), &got);
    }
    return got;
}

// The end of a form feed from `t` at the speed in force: a yield loop to the first vblank at or after `t` plus its
// time, at least one; without that time a hand-off yield (`handoff`, a page break's) or a frame yield.
int64_t us_play_form_feed(us_play_t *p, int64_t t, bool handoff) {
    const uint32_t ff = us_play_speed(p).form_feed_us;
    const int64_t ms = (int64_t)ff / 1000;
    if (ms > 0) {
        us_play_visual(p, &(us_play_visual_t){.t = t, .kind = US_PLAY_V_FEED, .a = ff});
        return us_play_polled(p, t, t + us_play_us(ms));
    }
    us_play_visual(p, &(us_play_visual_t){.t = t, .kind = US_PLAY_V_FEED, .a = 0});
    return handoff ? us_play_handoff(p, t, 1u) : us_play_yields(p, t, 1u);
}

void us_play_take_voice(us_play_t *p) {
    if (p->led->modes[US_MODE_BACKLOG_OFF] == 0u) {
        p->led->voice_next_on = false;
    }
}

void us_play_logged(us_play_t *p) {
    if (p->led->modes[US_MODE_BACKLOG_OFF] == 0u) {
        p->led->joined = false;
    }
}

// A page break before a PAGE over a shown page no form feed has cleared (messages.page_break, feed): its form feed,
// the page cleared, drawn at its end. The time the PAGE starts at.
static int64_t page_break(us_play_t *p, int64_t now) {
    us_play_ledger_t *s = p->led;
    if (!s->has_page) {
        return now;
    }
    const bool held = s->window && !s->fed && !p->skipping; // skip mode clears the page without typing
    s->fed = true;
    if (!held) {
        us_play_visual(p, &(us_play_visual_t){.t = now, .kind = US_PLAY_V_CLEAR});
        return now;
    }
    const int64_t t = us_play_form_feed(p, now, true);
    s->drawn = us_play_max(s->drawn, t);
    return t;
}

int64_t us_play_text_op(us_play_t *p, const us_op_t *op, int64_t now) {
    us_play_ledger_t *s = p->led;
    switch ((uint32_t)op->code) {
    case US_OP_PAGE:
        s->has_page = op->u.page.page != 0xFFFFFFFFu;
        s->page = op->u.page.page + (uint32_t)us_play_value(p, op->u.page.select);
        s->revealed = 0;
        s->unit_typed = 0; // the text on a page a page break ends is on no page a turn ends (ruling LR-94)
        return now;
    case US_OP_BACKLOG_ADD:
        us_play_take_voice(p);
        us_play_logged(p);
        return now;
    case US_OP_CHOICE_PICTURE: // read by the CHOICE before it as it opens (play_choice.c): nothing of its own
        return now;
    case US_OP_TEXT_SPEED: {
        const us_op_text_speed_t *o = &op->u.text_speed;
        if (o->auto_wait == 0xFFFFFFFFu) {
            s->speed = o->override != 0u ? (int32_t)o->speed : -1;
        } else {
            s->scene_speed = o->override != 0u ? (int32_t)o->speed : -1;
            s->scene_wait = o->auto_wait;
        }
        return now;
    }
    default:
        return now;
    }
}

int64_t us_play_page_break(us_play_t *p, int64_t now) {
    return page_break(p, now);
}

int64_t us_play_window_op(us_play_t *p, const us_op_t *op, int64_t now) {
    return window_op(p, op, now);
}

int64_t us_play_timer_op(us_play_t *p, const us_op_t *op, int64_t now) {
    return timer_op(p, op, now);
}

// ---- the choice (timeline.choice_open, choice_close)
// -------------------------------------------------------------------

int64_t us_play_choice_fade(const us_play_t *p, int64_t ms) {
    return p->config.effects ? us_play_us(ms) : 0;
}

// A CHOICE before the player's input: its open yields, the window's fade out while choice_fades_window is on, a
// hidden window's show, the options window's lead, fade in and tail; held in skip mode too, the fades zeroed by the
// screen effects switch.
int64_t us_play_choice_open(us_play_t *p, const us_op_choice_t *o, int64_t now) {
    us_play_ledger_t *s = p->led;
    int64_t t = us_play_handoff(p, now, o->open_yields);
    if (s->modes[US_MODE_CHOICE_FADES_WINDOW] != 0u) {
        const int64_t fade = s->window ? us_play_choice_fade(p, o->fade) : 0;
        const int64_t at = t + us_play_us(o->lead);
        window_visual(p, at, s->window, s->style, at + fade);
        t = us_play_layer_fade(p, at, fade) + us_play_us(o->tail);
        s->faded = true;
    }
    if (!s->window) {
        s->window = true;
        const int64_t lead_end = us_play_yields(p, t, o->show_lead);
        window_visual(p, lead_end, true, s->style, lead_end + us_play_gate(p, us_play_us(o->show_fade)));
        t = us_play_window_fade(p, t, o->show_lead, us_play_us(o->show_fade), o->show_tail, false);
    }
    t = us_play_layer_fade(p, t + us_play_us(o->options_lead), us_play_choice_fade(p, o->options_fade));
    return t + us_play_us(o->options_tail);
}

// A CHOICE after the player's input at `t`: its hold, the options window's fade out, the page and plate cleared (in
// ADV a frame yield where the plate's clear presents), its close yields.
int64_t us_play_choice_close(us_play_t *p, const us_op_choice_t *o, int64_t t) {
    us_play_ledger_t *s = p->led;
    t += us_play_us(o->close_hold) + us_play_us(o->options_lead);
    t = us_play_layer_fade(p, t, us_play_choice_fade(p, o->options_fade)) + us_play_us(o->options_tail);
    s->fed = true;
    us_play_visual(p, &(us_play_visual_t){.t = t, .kind = US_PLAY_V_CLEAR});
    us_play_logged(p);
    if (s->style == US_WINDOW_ADV) {
        s->drawn = us_play_max(s->drawn, t);
        t = us_play_yields(p, t, 1u);
    }
    return us_play_yields(p, t, o->close_tail);
}
