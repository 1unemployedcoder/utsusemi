// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The virtual clock's grid, the presents rule and the original's own threads (script.md section 5; analysis note
// A-16; rulings W3-R24, W3-R25, W3-R34, W3-R40, W3-R45, W3-R59): a pass of the threads presents when something was
// drawn since the vblank before it, a running effect requests it, a scroll runs, the particle layer is shown, the
// rain redraws, a flipbook's pattern or a frame sequence's frame falls due; a screen quake holds every present to its
// end. The animation queue takes one message per pass, a removal's record frees its object after its fade, a hand-off
// yield is one pass that crosses a vblank only when it presents. The converter's planning run (`ir.threads`) states
// the same rules; T-HOSTRUN holds the two to the same trace.

#include "base/us_assert.h"
#include "play/play_int.h"

// ---- the grid: the VM's arithmetic (us_vm_grid_*) on the session's grid -----------------------------------------

int64_t us_play_floordiv(int64_t a, int64_t b) {
    int64_t q = a / b;
    return (a % b != 0 && (a < 0) != (b < 0)) ? q - 1 : q;
}

int64_t us_play_max(int64_t a, int64_t b) {
    return a > b ? a : b;
}

int64_t us_play_time(const us_play_t *p, int64_t k) {
    return us_vm_grid_time(p->vm.grid, k);
}

int64_t us_play_frame(const us_play_t *p, int64_t t) {
    return us_vm_grid_frame(p->vm.grid, t);
}

int64_t us_play_at(const us_play_t *p, int64_t t) {
    return us_vm_grid_at(p->vm.grid, t);
}

int64_t us_play_yields(const us_play_t *p, int64_t t, uint32_t n) {
    return us_vm_grid_yields(p->vm.grid, t, n);
}

int64_t us_play_polled(const us_play_t *p, int64_t t, int64_t cond) {
    return us_play_max(us_play_yields(p, t, 1u), us_play_at(p, cond));
}

static uint32_t s_engine_ms_calls; // us_play_engine_ms_calls

uint32_t us_play_engine_ms_calls(void) {
    return s_engine_ms_calls;
}

int64_t us_play_engine_ms(int64_t t) {
    s_engine_ms_calls++;
    return -us_play_floordiv(-t, 1000);
}

int64_t us_play_us(int64_t ms) {
    return ms > 0 ? ms * 1000 : 0;
}

// ---- the presents rule
// ------------------------------------------------------------------------------------------------

static uint32_t s_rq_looked; // us_play_rq_looked

uint32_t us_play_rq_looked(void) {
    return s_rq_looked;
}

// The first key from `k` on in the presents rule's index (rq_keys), US_PLAY_KEYS when none: the keys whose requester
// may run, in key order, so a pass looks at a few entries and not at every key's (an auto wait polls the rule at
// every vblank of a voice within one frame: lane HWRUN3).
static uint32_t rq_next(const us_play_ledger_t *s, uint32_t k) {
    while (k < US_PLAY_KEYS) {
        const uint32_t bits = s->rq_keys[k / 32u] >> (k % 32u);
        if (bits == 0u) {
            k = (k / 32u + 1u) * 32u;
        } else if ((bits & 1u) != 0u) {
            return k;
        } else {
            k++;
        }
    }
    return US_PLAY_KEYS;
}

// Whether key `k`'s requester may run, its bit in the index cleared when it no longer does.
static bool rq_live(us_play_ledger_t *s, uint32_t k) {
    if (s->fx[k].has_rq) {
        return true;
    }
    s->rq_keys[k / 32u] &= ~(1u << (k % 32u));
    return false;
}

// The look of the requester of effect `f` in a pass over `k`'s times (us_play_look_t): the pass's engine ms worked out
// at its first requester that steps by them (*timed), the requester's start and last step.
static void look_at(const us_play_fx_t *f, us_play_look_t *k, bool *timed) {
    if (f->rq.kind != US_PLAY_RQ_TICKS && !*timed) {
        k->t_ms = us_play_engine_ms(k->t);
        k->lo_ms = k->lo == k->t ? k->t_ms : us_play_engine_ms(k->lo);
        *timed = true;
    }
    us_play_rq_look(&f->rq, f->end, k);
}

// Whether the requester of effect `f` requests a present in the pass `look` looks at, stepped from where a wait took
// its steps up to when that is later.
static bool requests(const us_play_t *p, const us_play_fx_t *f, const us_play_look_t *look) {
    us_play_look_t from = *look;
    if (f->taken != US_PLAY_NONE && f->taken > look->lo) {
        from.lo = f->taken;
        from.lo_ms = f->rq.kind != US_PLAY_RQ_TICKS ? us_play_engine_ms(f->taken) : from.lo_ms;
    }
    return us_play_rq_requested(p, &f->rq, &from, f->end);
}

// Whether a running effect requests a present in the pass at `t` (threads.requested): each by its own rule, stepped
// since the threads' previous pass, at most a frame before `t`, or since `held` where a quake held them; with
// `commit` the requesters step here and those that request no more are dropped (without: the state is only read).
static bool requested(us_play_t *p, int64_t t, int64_t held, bool commit) {
    us_play_ledger_t *s = p->led;
    int64_t lo = us_play_max(s->stepped, us_play_time(p, us_play_frame(p, t - 1)) - 1);
    const int64_t h = us_play_max(s->stepped, held - 1);
    lo = lo < h ? lo : h;
    s->stepped = commit ? us_play_max(s->stepped, t) : s->stepped;
    bool out = false;
    us_play_look_t look = {.lo = lo, .t = t};
    bool timed = false;
    for (uint32_t k = rq_next(s, 0u); k < US_PLAY_KEYS; k = rq_next(s, k + 1u)) {
        us_play_fx_t *f = &s->fx[k];
        s_rq_looked++;
        if (!rq_live(s, k)) {
            continue;
        }
        const int64_t end = f->end;
        if (f->on) {
            look_at(f, &look, &timed);
        }
        const int64_t after = f->on ? us_play_after_end_look(p, &f->rq, &look, end) : US_PLAY_NONE;
        if (!f->on || (us_play_rq_over(&f->rq, &look, end) && (after == US_PLAY_NONE || lo >= after))) {
            if (commit) { // its effect was cleared, or it has taken its last step (and its runner's present)
                f->has_rq = 0;
                f->taken = US_PLAY_NONE;
            }
        } else if (!out && lo < t) {
            out = requests(p, f, &look) || (after != US_PLAY_NONE && lo < after && after <= t);
        }
    }
    return out;
}

// A flipbook's pattern fell due since the vblank `since` up to `t`.
static bool flipped(const us_play_ledger_t *s, int64_t since, int64_t t) {
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        const us_play_anim_t *a = &s->anim[i];
        if (!a->on || t < a->start) {
            continue;
        }
        const int64_t due = a->start + (a->interval > 0 ? (t - a->start) / a->interval * a->interval : 0);
        if (due >= since) {
            return true;
        }
    }
    return false;
}

// The time of the latest frame of sequence `q` due at or before `t`, frame k at its anchor plus floor(k x 1000 / fps)
// ms, k from 1, before its end; US_PLAY_NONE.
static int64_t seq_due(const us_play_seq_t *q, int64_t t) {
    if (t < q->anchor || q->fps == 0u) {
        return US_PLAY_NONE;
    }
    const int64_t fps = (int64_t)q->fps;
    const int64_t ms = (t - q->anchor) / 1000;
    const int64_t k = -us_play_floordiv(-fps * (ms + 1), 1000) - 1;
    const int64_t due = q->anchor + 1000 * k / fps * 1000;
    return k >= 1 && (q->until == US_PLAY_ENDLESS || due < q->until) ? due : US_PLAY_NONE;
}

// The time of the first frame of sequence `q` due after `t`; US_PLAY_NONE.
static int64_t seq_next(const us_play_seq_t *q, int64_t t) {
    if (q->fps == 0u) {
        return US_PLAY_NONE;
    }
    const int64_t fps = (int64_t)q->fps;
    const int64_t ms = us_play_max(t - q->anchor, 0) / 1000;
    int64_t k = us_play_max(1, -us_play_floordiv(-fps * (ms + 1), 1000));
    int64_t due = q->anchor + 1000 * k / fps * 1000;
    while (due <= t) {
        k++;
        due = q->anchor + 1000 * k / fps * 1000;
    }
    return q->until == US_PLAY_ENDLESS || due < q->until ? due : US_PLAY_NONE;
}

static bool seq_frames(const us_play_ledger_t *s, int64_t since, int64_t t) {
    for (uint32_t i = 0; i < s->seqs; i++) {
        const int64_t due = seq_due(&s->seq[i], t);
        if (due != US_PLAY_NONE && due >= since) {
            return true;
        }
    }
    return false;
}

// The rain redrew since the vblank `since` up to `t`: at the latest multiple of its interval, while it exists.
static bool rain_redraws(const us_play_ledger_t *s, int64_t since, int64_t t) {
    if (!s->rain || s->rain_interval <= 0) {
        return false;
    }
    const int64_t due = t / s->rain_interval * s->rain_interval;
    return due >= us_play_max(since, s->rain_start) && (s->rain_until == US_PLAY_ENDLESS || due < s->rain_until);
}

// A screen quake holds every present from its start to its end; one asked meanwhile presents at the first pass after
// (with `commit` the hold is recorded and released).
static bool quake_hold(us_play_ledger_t *s, int64_t t, bool out, bool commit) {
    if (!s->quake || t < s->quake_start) {
        return out;
    }
    if (t < s->quake_end) {
        s->quake_held = commit ? s->quake_held || out : s->quake_held;
        return false;
    }
    out = out || s->quake_held;
    if (commit) {
        s->quake_held = false;
        s->quake = false;
    }
    return out;
}

// Whether a pass of the threads at `t` presents, the presents rule's state stepped with `commit` and only read
// without.
static bool presents_at(us_play_t *p, int64_t t, bool commit) {
    us_play_ledger_t *s = p->led;
    int64_t since = us_play_time(p, us_play_frame(p, t));
    if (s->quake && t >= s->quake_end && s->quake_start < since) {
        since = s->quake_start; // the first pass after a quake: what it held
    }
    bool out = requested(p, t, since, commit);
    out = out || s->drawn >= since || s->scrolls != 0u || (s->layers & (1u << US_PLAY_L_PARTICLES)) != 0u;
    out = out || rain_redraws(s, since, t) || flipped(s, since, t) || seq_frames(s, since, t);
    return quake_hold(s, t, out, commit);
}

bool us_play_presents(us_play_t *p, int64_t t) {
    return presents_at(p, t, true);
}

bool us_play_presents_peek(us_play_t *p, int64_t t) {
    return presents_at(p, t, false);
}

// A wait that ends at `t` in a primitive's end step returns in the pass after it, which took the running effects'
// steps up to `t` (threads.take).
void us_play_take(us_play_t *p, int64_t t) {
    us_play_ledger_t *s = p->led;
    if (s->quake) {
        return;
    }
    for (uint32_t k = rq_next(s, 0u); k < US_PLAY_KEYS; k = rq_next(s, k + 1u)) {
        us_play_fx_t *f = &s->fx[k];
        if (!rq_live(s, k)) {
            continue;
        }
        const bool ended = f->on && f->end != US_PLAY_ENDLESS && f->end <= t;
        const int64_t after = ended ? us_play_after_end(p, &f->rq, f->end) : US_PLAY_NONE;
        if (f->rq.kind == US_PLAY_RQ_STEPS || (after != US_PLAY_NONE && after > t)) {
            f->taken = f->taken != US_PLAY_NONE && f->taken > t ? f->taken : t;
        } else if (ended) {
            f->has_rq = 0;
            f->taken = US_PLAY_NONE;
        }
    }
}

static int64_t min_of(int64_t best, int64_t v) {
    return v != US_PLAY_NONE && (best == US_PLAY_NONE || v < best) ? v : best;
}

// The first time after `t` at which a source falls due that makes a pass of the threads present or a removal's record
// has work (threads.next_present); US_PLAY_NONE when none.
static int64_t next_due(us_play_t *p, int64_t t) {
    us_play_ledger_t *s = p->led;
    int64_t out = US_PLAY_NONE;
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        if (s->removal[i].on && s->removal[i].fade_end > t) {
            out = min_of(out, s->removal[i].fade_end);
        }
        const us_play_anim_t *a = &s->anim[i];
        if (a->on && a->interval > 0) {
            out = min_of(out, t < a->start ? a->start : a->start + ((t - a->start) / a->interval + 1) * a->interval);
        }
    }
    us_play_look_t look = {.lo = t, .t = t};
    bool timed = false;
    for (uint32_t k = rq_next(s, 0u); k < US_PLAY_KEYS; k = rq_next(s, k + 1u)) {
        const us_play_fx_t *f = &s->fx[k];
        if (f->has_rq && f->on) {
            look_at(f, &look, &timed);
            out = min_of(out, us_play_rq_next(p, &f->rq, &look, k, f->end));
            const int64_t after = us_play_after_end_look(p, &f->rq, &look, f->end);
            out = min_of(out, after != US_PLAY_NONE && after > t ? after : US_PLAY_NONE);
        }
    }
    if (s->rain && s->rain_interval > 0) {
        int64_t due = us_play_max(s->rain_start, (t / s->rain_interval + 1) * s->rain_interval);
        due = -us_play_floordiv(-due, s->rain_interval) * s->rain_interval;
        out = min_of(out, s->rain_until == US_PLAY_ENDLESS || due < s->rain_until ? due : US_PLAY_NONE);
    }
    for (uint32_t i = 0; i < s->seqs; i++) {
        out = min_of(out, seq_next(&s->seq[i], t));
    }
    return out;
}

int64_t us_play_next_present(us_play_t *p, int64_t t) {
    us_play_ledger_t *s = p->led;
    int64_t out = next_due(p, t);
    if (s->quake && s->quake_start <= t && t < s->quake_end) { // held to its end
        out = out != US_PLAY_NONE && out < s->quake_end ? s->quake_end : out;
        out = s->quake_held ? min_of(out, s->quake_end) : out;
    }
    return out;
}

// ---- the original's threads
// -------------------------------------------------------------------------------------------

// The animation queue (the original's animation manager) takes one message per pass, whatever it holds: in skip mode,
// where the clock does not move between them, each transition leaves it the frees its one pass did not take, without
// bound (the crash of 2026-12-12). So it is held as entries, each its message and the frees after it that free
// nothing: a free of an object frees nothing when the queue's last message of that object is a free, or when it holds
// none and the object's animation does not run, since only a start the queue takes starts one; such a free only takes
// its pass, and it joins the last entry when that is a free, as one more of its object's frees, which frees nothing
// either. A new entry is then a free that may free something (one per object, and one after the start of its object),
// a start (one at a time: the script holds on its start until the queue takes it) or a free that leads such a run (at
// the queue's head, after the start): US_LIMIT_OBJECTS + 4 entries at most, the messages counted apart.
_Static_assert(US_PLAY_QUEUE >= US_LIMIT_OBJECTS + 4u, "the animation queue's entries at most (queue_push)");

static us_play_msg_t *queue_at(us_play_ledger_t *s, uint32_t i) {
    return &s->queue[(s->queue_head + i) % US_PLAY_QUEUE];
}

// Whether a free of `obj` handed to the queue now frees nothing when the queue takes it.
static bool frees_nothing(us_play_ledger_t *s, uint32_t obj) {
    for (uint32_t i = s->queue_entries; i-- > 0u;) {
        const us_play_msg_t *m = queue_at(s, i);
        if (m->obj == obj) {
            return m->kind == US_PLAY_Q_FREE;
        }
    }
    return s->anim[obj].on == 0u;
}

// Hands the queue `n` messages of `kind` for `obj` (a start's `interval`): after the first, a free frees nothing.
static void queue_push(us_play_ledger_t *s, uint8_t kind, uint32_t obj, int64_t interval, uint32_t n) {
    US_ASSERT(n > 0u && (kind == US_PLAY_Q_FREE || n == 1u) && n <= UINT32_MAX - s->queue_count);
    s->queue_count += n;
    us_play_msg_t *last = s->queue_entries > 0u ? queue_at(s, s->queue_entries - 1u) : NULL;
    if (kind == US_PLAY_Q_FREE && last != NULL && last->kind == US_PLAY_Q_FREE && frees_nothing(s, obj)) {
        last->count += n;
        return;
    }
    US_ASSERT(s->queue_entries < US_PLAY_QUEUE);
    *queue_at(s, s->queue_entries) =
        (us_play_msg_t){.interval = interval, .count = n, .kind = kind, .obj = (uint8_t)obj};
    s->queue_entries++;
}

// A removal frees its object at `t` (a present): its picture goes, its endless motions with it.
static void deleted(us_play_t *p, uint32_t obj, int64_t t) {
    us_play_ledger_t *s = p->led;
    s->shown &= ~(1ull << obj);
    s->scrolls &= ~(1ull << obj);
    for (uint32_t q = 0; q < US_PLAY_OBJ_PROPS; q++) {
        us_play_fx_t *f = &s->fx[us_play_key(obj, q)];
        if (f->on && f->end == US_PLAY_ENDLESS) {
            f->end = t;
            f->effect = t;
        }
    }
    s->drawn = us_play_max(s->drawn, t);
    us_play_visual(p, &(us_play_visual_t){.t = t, .kind = US_PLAY_V_FREE, .a = obj});
}

// Ends object `obj`'s removal record, keeping the others' order.
static void removal_drop(us_play_ledger_t *s, uint32_t obj) {
    s->removal[obj].on = 0;
    uint32_t w = 0;
    for (uint32_t i = 0; i < s->rem_count; i++) {
        if (s->rem_order[i] != obj) {
            s->rem_order[w++] = s->rem_order[i];
        }
    }
    s->rem_count = w;
}

void us_play_removal_add(us_play_t *p, uint32_t obj, int64_t fade_end) {
    us_play_ledger_t *s = p->led;
    if (!s->removal[obj].on) { // a record made again keeps its place
        s->rem_order[s->rem_count++] = (uint8_t)obj;
    }
    s->removal[obj] = (us_play_removal_t){.fade_end = fade_end, .on = 1};
}

// The animation queue's message at the head, taken by the pass at `t`.
static void queue_take(us_play_t *p, int64_t t) {
    us_play_ledger_t *s = p->led;
    us_play_msg_t *h = queue_at(s, 0u);
    const us_play_msg_t m = *h;
    if (m.kind == US_PLAY_Q_FREE && s->anim[m.obj].on && !s->freeing) {
        s->freeing = true; // the first of a running animation's two passes
        return;
    }
    if (--h->count == 0u) {
        s->queue_head = (s->queue_head + 1u) % US_PLAY_QUEUE;
        s->queue_entries--;
    }
    s->queue_count--;
    s->freeing = false;
    if (m.kind == US_PLAY_Q_FREE) {
        s->anim[m.obj].on = 0;
    } else {
        s->anim[m.obj] = (us_play_anim_t){.start = t, .interval = m.interval, .on = 1};
        s->started |= 1ull << m.obj;
        us_play_visual(
            p, &(us_play_visual_t){.t = t, .kind = US_PLAY_V_FLIP, .a = m.obj, .b = (uint32_t)(m.interval / 1000)});
    }
}

// One pass of the original's threads at `t` (threads.thread_pass): the queue's message, the removal records; whether
// it presents, and in *changed whether it changed anything.
static bool thread_pass(us_play_t *p, int64_t t, bool *changed) {
    us_play_ledger_t *s = p->led;
    *changed = false;
    if (s->queue_count > 0u) {
        queue_take(p, t);
        *changed = true;
    }
    uint8_t order[US_LIMIT_OBJECTS];
    const uint32_t n = s->rem_count;
    for (uint32_t i = 0; i < n; i++) {
        order[i] = s->rem_order[i]; // the records as the pass began
    }
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t obj = order[i];
        us_play_removal_t *r = &s->removal[obj];
        if (!r->on) {
            continue;
        }
        if (!r->taken) {
            r->taken = 1;
            *changed = true;
        }
        if (r->fade_end > t) {
            continue;
        }
        if (!r->posted) { // its thread runs on past its fade, in the pass after the fade's end step's
            queue_push(s, US_PLAY_Q_FREE, obj, 0, 1u);
            us_play_take(p, t);
            r->posted = 1;
            *changed = true;
        } else if (!s->anim[obj].on) {
            deleted(p, obj, t);
            removal_drop(s, obj);
            *changed = true;
        }
    }
    return us_play_presents(p, t);
}

int64_t us_play_pass_yield(us_play_t *p, int64_t t) {
    bool changed = false;
    if (thread_pass(p, t, &changed)) {
        t = us_play_yields(p, t, 1u);
    }
    p->led->threads_at = t;
    return t;
}

int64_t us_play_loop_yield(us_play_t *p, int64_t t) {
    bool changed = false;
    if (thread_pass(p, t, &changed)) {
        t = us_play_yields(p, t, 1u);
    } else if (!changed) {
        const int64_t nxt = us_play_next_present(p, t);
        t = nxt == US_PLAY_NONE ? us_play_yields(p, t, 1u) : nxt;
    }
    p->led->threads_at = t;
    return t;
}

int64_t us_play_handoff(us_play_t *p, int64_t t, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        t = us_play_pass_yield(p, t);
    }
    return t;
}

void us_play_catch_up(us_play_t *p, int64_t t) {
    us_play_ledger_t *s = p->led;
    int64_t x = s->threads_at;
    while (x < t && (s->queue_count > 0u || s->rem_count > 0u)) {
        bool changed = false;
        if (thread_pass(p, x, &changed)) {
            x = us_play_yields(p, x, 1u);
        } else if (!changed) {
            int64_t nx = t;
            for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
                if (s->removal[i].on && s->removal[i].fade_end > x && s->removal[i].fade_end < nx) {
                    nx = s->removal[i].fade_end;
                }
            }
            x = nx;
        }
    }
    s->threads_at = t;
}

bool us_play_passes(us_play_t *p, int64_t t) {
    us_play_catch_up(p, t);
    return us_play_presents(p, t);
}

int64_t us_play_stop_removal(us_play_t *p, uint32_t obj, int64_t t, uint32_t untaken) {
    us_play_removal_t *r = &p->led->removal[obj];
    if (!r->on) {
        return t;
    }
    if (!r->taken) {
        removal_drop(p->led, obj);
        return us_play_handoff(p, t, untaken);
    }
    while (r->on) {
        t = us_play_loop_yield(p, t);
    }
    return t;
}

static bool any_running(const us_play_ledger_t *s, const uint8_t *objs, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        if (s->anim[objs[i]].on) {
            return true;
        }
    }
    return false;
}

int64_t us_play_free_animations(us_play_t *p, const uint8_t *objs, uint32_t n, uint32_t each, int64_t t) {
    for (uint32_t i = 0; i < n; i++) {
        queue_push(p->led, US_PLAY_Q_FREE, objs[i], 0, each);
    }
    t = us_play_pass_yield(p, t);
    while (any_running(p->led, objs, n)) {
        t = us_play_loop_yield(p, t);
    }
    return t;
}

int64_t us_play_start_animation(us_play_t *p, uint32_t obj, int64_t interval, uint32_t frames, int64_t t) {
    us_play_ledger_t *s = p->led;
    (void)frames;
    queue_push(s, US_PLAY_Q_START, obj, interval, 1u);
    t = us_play_pass_yield(p, t);
    while ((s->started & (1ull << obj)) == 0u) {
        const us_play_msg_t *h = queue_at(s, 0u);
        if (s->queue_count > 0u && h->kind == US_PLAY_Q_START && h->obj == obj && h->interval == interval &&
            !s->freeing) {
            bool changed = false;
            (void)thread_pass(p, t, &changed);
            s->threads_at = t;
            break;
        }
        t = us_play_loop_yield(p, t);
    }
    s->started &= ~(1ull << obj);
    return t;
}

void us_play_seq_start(us_play_t *p, uint32_t fps, int64_t t) {
    us_play_ledger_t *s = p->led;
    if (s->seqs == US_PLAY_SEQS) { // the ended ones no pass from here on can see fall due
        const int64_t since = s->quake ? s->quake_start : us_play_time(p, us_play_frame(p, t));
        uint32_t w = 0;
        for (uint32_t i = 0; i < s->seqs; i++) {
            if (s->seq[i].until == US_PLAY_ENDLESS || s->seq[i].until > since) {
                s->seq[w++] = s->seq[i];
            }
        }
        s->seqs = w;
    }
    US_ASSERT(s->seqs < US_PLAY_SEQS);
    s->seq[s->seqs++] = (us_play_seq_t){.anchor = t, .until = US_PLAY_ENDLESS, .fps = fps};
}

void us_play_seq_end(us_play_t *p, int64_t t) {
    us_play_ledger_t *s = p->led;
    for (uint32_t i = 0; i < s->seqs; i++) {
        if (s->seq[i].until == US_PLAY_ENDLESS || s->seq[i].until > t) {
            s->seq[i].until = t;
        }
    }
}
