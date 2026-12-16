// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// loader.h: the request rings (one per producer), the deadline-ordered queue, chunk reads into a buffer or a
// chain of blocks, completions on each requester's ring, and the suspend and resume the main thread asks for
// through a single-writer word (not a ring, so a full ring can never hold a resume back).

#include "loader/loader.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "io/io.h"
#include "sys/sys.h"

#define QUEUE   US_BUDGET_LOADER_QUEUE
#define POLL_US (US_BUDGET_LOADER_IDLE_POLL_MS * 1000u)

// What a ring record asks.
typedef enum op_t {
    OP_READ = 0,
    OP_CANCEL = 1,  // req.tag and req.reply name the requests
    OP_PROMOTE = 2, // as OP_CANCEL
} op_t;

typedef struct msg_t {
    uint32_t op;
    us_loader_req_t req;
} msg_t;

// A request in the queue.
typedef struct entry_t {
    us_loader_req_t req;
    uint32_t seq;       // arrival order: the last tie-break
    uint32_t read;      // bytes read so far
    uint32_t block;     // the block the next bytes past the head land in
    uint32_t used;      // the slot holds a request
    uint32_t ended;     // all read or cancelled: its completion is due
    uint32_t cancelled; // ended by a cancel with bytes left
} entry_t;

// The rings: [0] main's, [1] audio's.
enum { FROM_MAIN = 0, FROM_AUDIO = 1, RINGS = 2 };

// The queue and `seq` are the loader thread's (us_loader_init sets them before it starts). `acked`, `phase`
// and `err` are written by the loader thread (and by us_loader_init before it starts) and read by main.
// The priority it reads at (lane CPUFRAME, ruling LR-269): `low` while it reads a PRELOAD with time left, `due_ms` the
// session time by which it must read at its own priority (UINT32_MAX: no PRELOAD waits), `self` its thread's id once
// it has read (-1 before), `seen_main` and `seen_audio` the raises it has taken in: the loader thread's (and
// us_loader_init's before it starts). Main tells the session clock (`now_ms`) and raises it once that time has come;
// main (`raised_main`) and audio (`raised_audio`, audio's and us_loader_init's) raise it when they post a read that is
// not a PRELOAD, each counting its raises, so the loader knows its priority is its own again.
static struct {
    us_mem_ring_t ring[RINGS];
    entry_t *queue;
    uint32_t seq;
    uint32_t ask; // owner: main
    uint32_t acked;
    uint32_t phase;
    int32_t err;
    uint32_t now_ms;      // owner: main
    uint32_t raised_main; // owner: main
    uint32_t raised_audio;
    uint32_t due_ms;
    uint32_t low;
    uint32_t seen_main;
    uint32_t seen_audio;
    int32_t self;
} s;

us_err_t us_loader_init(us_mem_arena_t *arena) {
    static const uint32_t slots[RINGS] = {US_BUDGET_LOADER_MAIN_RING, US_BUDGET_LOADER_AUDIO_RING};
    void *mem[RINGS] = {NULL, NULL};
    void *queue = NULL;
    us_err_t err = US_OK;
    for (uint32_t r = 0; r < RINGS && err == US_OK; r++) {
        err = us_mem_arena_take(arena, slots[r] * (uint32_t)sizeof(msg_t), 8u, &mem[r]);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, QUEUE * (uint32_t)sizeof(entry_t), 8u, &queue);
    }
    if (err != US_OK) {
        return err;
    }
    for (uint32_t r = 0; r < RINGS; r++) {
        us_mem_ring_init(&s.ring[r], mem[r], (uint32_t)sizeof(msg_t), slots[r]);
    }
    s.queue = queue;
    for (uint32_t i = 0; i < QUEUE; i++) {
        s.queue[i].used = 0;
    }
    s.seq = 0;
    US_STORE_REL(&s.ask, 0u);
    US_STORE_REL(&s.err, (int32_t)US_OK);
    US_STORE_REL(&s.phase, (uint32_t)US_LOADER_RUNNING);
    US_STORE_REL(&s.acked, 0u);
    US_STORE_REL(&s.now_ms, 0u);
    US_STORE_REL(&s.due_ms, UINT32_MAX);
    US_STORE_REL(&s.low, 0u);
    US_STORE_REL(&s.self, -1);
    s.raised_main = 0;
    s.raised_audio = 0;
    s.seen_main = 0;
    s.seen_audio = 0;
    return US_OK;
}

static uint32_t granules(uint32_t bytes) {
    return (bytes + US_DMA_ALIGN - 1u) & ~(US_DMA_ALIGN - 1u);
}

// The checks a request must pass, on the requester's thread where the loader can see them.
static void check_req(const us_loader_req_t *r) {
    US_ASSERT((uint32_t)r->cls < US_LOADER_CLASSES && (r->reply.ring == NULL) != (r->reply.landed == NULL));
    US_ASSERT(r->offset <= r->asset.size && r->bytes <= r->asset.size - r->offset && r->head <= r->bytes);
    US_ASSERT(r->pool != NULL || r->head == r->bytes);
    if (r->head != 0u) {
        US_ASSERT(r->dst.ptr != NULL && r->dst_offset % US_DMA_ALIGN == 0u && r->dst_offset <= r->dst.bytes);
        US_ASSERT(granules(r->head) <= r->dst.bytes - r->dst_offset);
    }
    if (r->pool != NULL && r->head < r->bytes) {
        // the chain holds a block for every block's worth of the rest
        const uint32_t blocks = (r->bytes - r->head + r->pool->block_bytes - 1u) / r->pool->block_bytes;
        uint32_t b = r->first_block;
        for (uint32_t i = 0; i < blocks; i++) {
            US_ASSERT(r->chain != NULL && b < r->pool->blocks);
            b = i + 1u < blocks ? r->chain[b] : b;
        }
    }
}

static bool post(uint32_t ring, uint32_t op, const us_loader_req_t *req) {
    msg_t *m = us_mem_ring_claim(&s.ring[ring]);
    if (m == NULL) {
        return false;
    }
    m->op = op;
    m->req = *req;
    us_mem_ring_publish(&s.ring[ring]);
    return true;
}

// A control record names its requests by tag and reply only: the loader reads nothing else of it (written
// into the slot field by field: a zeroed request would be a memset, the C library, on the audio thread;
// C-THR-4).
static bool post_control(uint32_t ring, uint32_t op, uint32_t tag, us_loader_reply_t reply) {
    msg_t *m = us_mem_ring_claim(&s.ring[ring]);
    if (m == NULL) {
        return false;
    }
    m->op = op;
    m->req.tag = tag;
    m->req.reply = reply;
    us_mem_ring_publish(&s.ring[ring]);
    return true;
}

// The loader at its own priority (meta.threads.us_loader) while it reads below main: a read that cannot wait was posted
// (a stream refill waits one chunk at most, INV-TIME-2), or a PRELOAD's time has come; once it has a thread.
static bool raise_now(void) {
    const int32_t self = US_LOAD_ACQ(&s.self);
    if (US_LOAD_ACQ(&s.low) == 0u || self < 0) {
        return false;
    }
    us_sys_thread_priority((us_sys_thread_t){.id = self}, US_BUDGET_THREAD_US_LOADER_PRIORITY);
    return true;
}

static void raise_main(void) {
    if (raise_now()) {
        US_STORE_REL(&s.raised_main, s.raised_main + 1u);
    }
}

// The session time (us) by which a PRELOAD of `bytes` due at `deadline_us` must be read at the loader's own priority:
// its bytes at the preload plan's throughput and the margin before its deadline (negative: already).
static int64_t start_by_us(uint64_t deadline_us, uint64_t bytes) {
    return (int64_t)deadline_us - (int64_t)(bytes * 1000u / US_BUDGET_LOADER_PRELOAD_BYTES_PER_MS) -
           (int64_t)US_BUDGET_LOADER_PRELOAD_DUE_MARGIN_US;
}

bool us_loader_submit(const us_loader_req_t *req) {
    check_req(req);
    const bool posted = post(FROM_MAIN, OP_READ, req);
    const bool due = req->cls != US_LOADER_PRELOAD ||
                     start_by_us(req->deadline_us, req->bytes) / 1000 <= (int64_t)US_LOAD_ACQ(&s.now_ms);
    if (posted && due) {
        raise_main(); // a read that cannot wait, or a PRELOAD posted already due
    }
    return posted;
}

bool us_loader_submit_audio(const us_loader_req_t *req) {
    check_req(req);
    const bool posted = post(FROM_AUDIO, OP_READ, req);
    if (posted && req->cls != US_LOADER_PRELOAD && raise_now()) {
        US_STORE_REL(&s.raised_audio, s.raised_audio + 1u);
    }
    return posted;
}

void us_loader_clock(uint64_t session_us) {
    const uint64_t ms = session_us / 1000u;
    const uint32_t now = ms > UINT32_MAX ? UINT32_MAX : (uint32_t)ms;
    US_STORE_REL(&s.now_ms, now);
    if (now >= US_LOAD_ACQ(&s.due_ms)) {
        raise_main();
    }
}

bool us_loader_cancel(uint32_t tag, us_loader_reply_t reply) {
    return post_control(FROM_MAIN, OP_CANCEL, tag, reply);
}

bool us_loader_cancel_audio(uint32_t tag, us_loader_reply_t reply) {
    return post_control(FROM_AUDIO, OP_CANCEL, tag, reply);
}

bool us_loader_promote(uint32_t tag, us_loader_reply_t reply) {
    const bool posted = post_control(FROM_MAIN, OP_PROMOTE, tag, reply);
    if (posted) {
        raise_main(); // needed now
    }
    return posted;
}

// The next ask: its count goes up by one, its low bit says resume (1) or suspend (0).
static void ask(uint32_t resume) {
    const uint32_t next = ((s.ask >> 1u) + 1u) << 1u | resume;
    US_STORE_REL(&s.ask, next);
}

void us_loader_suspend(void) {
    ask(0u);
}

void us_loader_resume(void) {
    ask(1u);
}

us_loader_state_t us_loader_state(void) {
    const uint32_t acked = US_LOAD_ACQ(&s.acked);
    return (us_loader_state_t){.phase = (us_loader_phase_t)US_LOAD_ACQ(&s.phase),
                               .err = (us_err_t)US_LOAD_ACQ(&s.err),
                               .settled = acked == s.ask};
}

// ---- the loader thread ---------------------------------------------------------------------------------

static void set_state(us_loader_phase_t phase, us_err_t err) {
    US_STORE_REL(&s.err, (int32_t)err);
    US_STORE_REL(&s.phase, (uint32_t)phase);
}

// Applies a cancel or a promote to the queued requests it names.
static void apply(uint32_t op, const us_loader_req_t *who) {
    for (uint32_t i = 0; i < QUEUE; i++) {
        entry_t *e = &s.queue[i];
        if (e->used == 0u || e->ended != 0u || e->req.tag != who->tag || e->req.reply.ring != who->reply.ring ||
            e->req.reply.landed != who->reply.landed) {
            continue;
        }
        if (op == OP_CANCEL) {
            e->ended = 1;
            e->cancelled = e->read < e->req.bytes ? 1u : 0u;
        } else if (e->req.cls > US_LOADER_NOW) {
            e->req.cls = US_LOADER_NOW;
        }
    }
}

// Moves the ring's records into the queue while it has room; true when it took any.
static bool drain(uint32_t ring) {
    bool took = false;
    uint32_t free_at = 0;
    for (const msg_t *m = us_mem_ring_peek(&s.ring[ring]); m != NULL; m = us_mem_ring_peek(&s.ring[ring])) {
        if (m->op == OP_READ) {
            while (free_at < QUEUE && s.queue[free_at].used != 0u) {
                free_at++;
            }
            if (free_at == QUEUE) {
                break; // no room: the record waits on its ring
            }
            entry_t *e = &s.queue[free_at];
            e->req = m->req;
            e->seq = s.seq++;
            e->read = 0;
            e->block = m->req.first_block;
            e->used = 1;
            e->ended = m->req.bytes == 0u ? 1u : 0u;
            e->cancelled = 0;
        } else {
            apply(m->op, &m->req);
        }
        us_mem_ring_release(&s.ring[ring]);
        took = true;
    }
    return took;
}

// Acts on the last suspend or resume main asked for.
static void control(void) {
    const uint32_t asked = US_LOAD_ACQ(&s.ask);
    if (asked == US_LOAD_ACQ(&s.acked)) {
        return;
    }
    if (US_LOAD_ACQ(&s.low) != 0u) { // the files closed and reopened at its own priority (main holds the clocks)
        us_sys_thread_priority(us_sys_thread_self(), US_BUDGET_THREAD_US_LOADER_PRIORITY);
        US_STORE_REL(&s.low, 0u);
    }
    us_io_close_all();
    if ((asked & 1u) == 0u) {
        set_state(US_LOADER_SUSPENDED, US_OK);
    } else {
        us_err_t err = us_io_reopen_all();
        if (err == US_OK) {
            err = us_pack_recheck();
        }
        set_state(err == US_OK ? US_LOADER_RUNNING : US_LOADER_STOPPED, err);
    }
    US_STORE_REL(&s.acked, asked);
}

// Whether a request posted before `e` on the same landing word is still in the queue (`unread`: still to be
// read), so `e` waits: requests on one word are read and counted in the order posted.
static bool behind(const entry_t *e, bool unread) {
    if (e->req.reply.landed == NULL) {
        return false;
    }
    for (uint32_t i = 0; i < QUEUE; i++) {
        const entry_t *f = &s.queue[i];
        if (f->used != 0u && (!unread || f->ended == 0u) && f->req.reply.landed == e->req.reply.landed &&
            (int32_t)(f->seq - e->seq) < 0) {
            return true;
        }
    }
    return false;
}

// Tells one ended request's end: false when its ring is full (it stays for a later pass).
static bool tell(const entry_t *e) {
    if (e->req.reply.landed != NULL) {
        US_STORE_REL(e->req.reply.landed, US_LOAD_ACQ(e->req.reply.landed) + 1u);
        return true;
    }
    us_loader_done_t *d = us_mem_ring_claim(e->req.reply.ring);
    if (d == NULL) {
        return false;
    }
    d->tag = e->req.tag;
    d->cancelled = e->cancelled;
    us_mem_ring_publish(e->req.reply.ring);
    return true;
}

// Tells the ends due; a landing word's in posting order, each once the requests posted before it have ended.
static bool post_ended(void) {
    bool posted = false;
    for (bool again = true; again;) {
        again = false;
        for (uint32_t i = 0; i < QUEUE; i++) {
            entry_t *e = &s.queue[i];
            if (e->used == 0u || e->ended == 0u || behind(e, false) || !tell(e)) {
                continue;
            }
            e->used = 0;
            posted = true;
            again = again || e->req.reply.landed != NULL; // a later one on its word may be due now
        }
    }
    return posted;
}

// Whether `a` goes before `b`: class, then deadline, then arrival.
static bool before(const entry_t *a, const entry_t *b) {
    if (a->req.cls != b->req.cls) {
        return a->req.cls < b->req.cls;
    }
    if (a->req.deadline_us != b->req.deadline_us) {
        return a->req.deadline_us < b->req.deadline_us;
    }
    return (int32_t)(a->seq - b->seq) < 0;
}

// Reads the next chunk of `e`: up to one chunk of the head into dst, then one block's chunk at a time.
static us_err_t read_chunk(entry_t *e) {
    const us_loader_req_t *r = &e->req;
    us_dma_buf_t dst;
    uint32_t at = 0;
    uint32_t n = 0;
    if (e->read < r->head) {
        n = r->head - e->read < US_IO_CHUNK_BYTES ? r->head - e->read : US_IO_CHUNK_BYTES;
        dst = r->dst;
        at = r->dst_offset + e->read;
    } else {
        const uint32_t in_block = (e->read - r->head) % r->pool->block_bytes;
        n = r->bytes - e->read;
        n = n < US_IO_CHUNK_BYTES ? n : US_IO_CHUNK_BYTES;
        n = n < r->pool->block_bytes - in_block ? n : r->pool->block_bytes - in_block;
        dst = us_mem_pool_block(r->pool, e->block);
        at = in_block;
    }
    const us_err_t err = us_pack_read(&r->asset, r->offset + e->read, &dst, at, n);
    if (err != US_OK) {
        return err;
    }
    e->read += n;
    if (r->pool != NULL && e->read > r->head && e->read < r->bytes &&
        (e->read - r->head) % r->pool->block_bytes == 0u) {
        e->block = r->chain[e->block];
    }
    if (e->read == r->bytes) {
        e->ended = 1;
    }
    return US_OK;
}

// The session time by which the loader must read at its own priority for every PRELOAD waiting to land by its deadline
// (UINT32_MAX: none waits): in deadline order, each one's deadline less the time the bytes left of it and of those
// before it take at the preload plan's throughput, less the margin (a vblank, main raising it once a frame, and the
// longest card read, a chunk in flight); the earliest of these.
static uint32_t due_ms(void) {
    int64_t due = INT64_MAX;
    for (uint32_t i = 0; i < QUEUE; i++) {
        const entry_t *e = &s.queue[i];
        if (e->used == 0u || e->ended != 0u || e->req.cls != US_LOADER_PRELOAD) {
            continue;
        }
        uint64_t bytes = 0;
        for (uint32_t j = 0; j < QUEUE; j++) {
            const entry_t *f = &s.queue[j];
            if (f->used != 0u && f->ended == 0u && f->req.cls == US_LOADER_PRELOAD && (f == e || before(f, e))) {
                bytes += (uint64_t)(f->req.bytes - f->read);
            }
        }
        const int64_t at_us = start_by_us(e->req.deadline_us, bytes);
        due = at_us < due ? at_us : due;
    }
    if (due == INT64_MAX) {
        return UINT32_MAX;
    }
    return due < 0 ? 0u : (due / 1000 > (int64_t)UINT32_MAX ? UINT32_MAX : (uint32_t)(due / 1000));
}

// The priority the loader reads `best` at: below main for a PRELOAD before its due time, its own otherwise; set only
// when it changes (or a poster raised it since: then the kernel's is its own already).
static void read_at(const entry_t *best) {
    if (US_LOAD_ACQ(&s.self) < 0) {
        US_STORE_REL(&s.self, us_sys_thread_self().id);
    }
    const uint32_t due = due_ms();
    US_STORE_REL(&s.due_ms, due);
    const bool low = best->req.cls == US_LOADER_PRELOAD && US_LOAD_ACQ(&s.now_ms) < due;
    const uint32_t rm = US_LOAD_ACQ(&s.raised_main);
    const uint32_t ra = US_LOAD_ACQ(&s.raised_audio);
    const bool raised = rm != s.seen_main || ra != s.seen_audio;
    s.seen_main = rm;
    s.seen_audio = ra;
    const uint32_t was = US_LOAD_ACQ(&s.low);
    if ((low ? 1u : 0u) == was && !(raised && low)) {
        return;
    }
    us_sys_thread_priority(us_sys_thread_self(),
                           low ? US_BUDGET_LOADER_PRELOAD_PRIORITY : US_BUDGET_THREAD_US_LOADER_PRIORITY);
    US_STORE_REL(&s.low, low ? 1u : 0u);
}

// Reads one chunk of the best request at the priority it is read at; true when there was one.
static bool read_next(void) {
    entry_t *best = NULL;
    for (uint32_t i = 0; i < QUEUE; i++) {
        entry_t *e = &s.queue[i];
        if (e->used != 0u && e->ended == 0u && (best == NULL || before(e, best)) && !behind(e, true)) {
            best = e;
        }
    }
    if (best == NULL) {
        return false;
    }
    read_at(best);
    const us_err_t err = read_chunk(best);
    if (err != US_OK) {
        set_state(US_LOADER_STOPPED, err); // read again after us_loader_resume (INV-SYS-3)
    }
    return true;
}

bool us_loader_step(void) {
    bool worked = drain(FROM_MAIN);
    worked = drain(FROM_AUDIO) || worked;
    control();
    if (US_LOAD_ACQ(&s.phase) == (uint32_t)US_LOADER_RUNNING) {
        worked = read_next() || worked;
    }
    return post_ended() || worked;
}

void us_loader_thread(void *arg) {
    (void)arg;
    for (;;) {
        if (!us_loader_step()) {
            us_sys_sleep_us(POLL_US);
        }
    }
}
