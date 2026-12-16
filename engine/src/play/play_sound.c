// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md sections 3, 5, 6 and 7 (routing by format; the clip region, the loop pool, a clip's
// buffer allocated from its PRELOAD and given back once its play is done), resources.md section 6 (a clip's use is
// its play; PRELOAD pins until it, `release` undoes the pin), converter/src/utsusemi/ir/mixer.py (the clip plan the
// converter simulates over every timeline with first fit: which load a play takes, a PRELOAD that keeps the buffer
// of a play, when a buffer is allocated and when it is freed), spec/bytecode.toml (the audio ops and PRELOAD),
// script.md section 7 (audio collapsed in skip mode), spec/formats.toml [asset.clip].
// The session's sounds on the VM's clock: each clip load (a header granule, then its blocks in the clip region or
// the loop pool), the plan of loads and plays the converter simulated (a play takes its PRELOAD's load; a clip's
// buffer is shared by the plays sounding it, a one-shot's too, ruling LR-97; a PRELOAD of a clip a play holds keeps
// that buffer past it; a release, the last play's end, a replacement or a stop lets a buffer go), and the hand-off of
// every audio op to `audio`. The
// allocations and frees run in the order the ops made them (a journal), each when it can: an allocation once its
// clip's header has landed (the header says the clip's region and channels), a free once the mixer no longer reads
// the buffer (us_audio_clip_readers) and its reads have ended. So the first fit sees the sequence the converter's
// capacity check saw. A play whose clip is not resident stalls the session until it is (a residency stall, counted
// in diag US_DIAG_CLIP_MISSES: none on the plan, INV-IO-1).

#include "base/us_assert.h"
#include "diag/diag.h"
#include "pack/pack.h"
#include "play/play_sound_int.h"

#define CLIP_HEAD    ((uint32_t)sizeof(us_asset_clip_t))
#define BLOCK        US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES
#define NO_LOOP      UINT32_MAX
#define J_FREE       0x8000u  // a journal record frees its entry (else it allocates it)
#define TAG_SOUND    0x10000u // play's tags for the sounds' reads: TAG_SOUND | entry << 2 | what
#define TAG_ENTRY(t) (((t) - TAG_SOUND) >> 2u)

_Static_assert(CLIP_HEAD <= US_DMA_ALIGN, "a clip's header fits its header granule");
_Static_assert(ENTRIES < J_FREE, "an entry's index fits a journal record");

// ---- channels ----------------------------------------------------------------------------------------

uint32_t us_play_snd_chan(us_audio_family_t family, uint32_t ch) {
    return family == US_AUDIO_MUSIC ? ch : family == US_AUDIO_SE ? MUSIC_N + ch : MUSIC_N + SE_N + ch;
}

us_audio_family_t us_play_snd_family(uint32_t ci, uint32_t *ch) {
    *ch = ci < MUSIC_N ? ci : ci < MUSIC_N + SE_N ? ci - MUSIC_N : ci - MUSIC_N - SE_N;
    return ci < MUSIC_N ? US_AUDIO_MUSIC : ci < MUSIC_N + SE_N ? US_AUDIO_SE : US_AUDIO_VOICE;
}

// ---- the journal of allocations and frees ----------------------------------------------------------

static void journal(us_play_snd_t *s, uint32_t record) {
    US_ASSERT(s->j_count < JOURNAL); // each entry has at most one allocation and one free in it
    s->journal[(s->j_head + s->j_count) % JOURNAL] = (uint16_t)record;
    s->j_count++;
}

// Lets entry `e` go (a release, its play's end, a session's end): its free joins the journal.
void us_play_snd_let_go(us_play_snd_t *s, uint32_t e) {
    us_play_clip_t *c = &s->clip[e];
    if (c->freeing == 0u) {
        c->freeing = 1;
        c->pending = 0;
        c->keep = 0;
        journal(s, J_FREE | e);
    }
}

static bool post(us_play_t *p, uint32_t e, uint32_t what);

// A new entry for `asset`, its header's read posted (or posted again by the step while the loader's ring is full)
// and its allocation in the journal; ENTRIES when every entry is taken (logged: the clip then plays as missing).
uint32_t us_play_snd_entry(us_play_t *p, uint32_t asset, uint64_t deadline_us, bool now) {
    us_play_snd_t *s = p->snd;
    for (uint32_t e = 0; e < ENTRIES; e++) {
        us_play_clip_t *c = &s->clip[e];
        if (c->asset == 0u) {
            *c = (us_play_clip_t){.asset = asset, .state = E_HEAD, .deadline_us = deadline_us, .now = now ? 1u : 0u};
            journal(s, e);
            s->stats.loads++;
            c->posted = post(p, e, R_HEAD) ? 1u : 0u;
            return e;
        }
    }
    us_diag_log("play: clip entries full", US_E_MEM_POOL, (int32_t)asset);
    return ENTRIES;
}

// The entry of `asset` loaded by a PRELOAD and not taken yet (ENTRIES: none).
static uint32_t pending_of(const us_play_snd_t *s, uint32_t asset) {
    for (uint32_t e = 0; e < ENTRIES; e++) {
        if (s->clip[e].asset == asset && s->clip[e].pending != 0u && s->clip[e].freeing == 0u) {
            return e;
        }
    }
    return ENTRIES;
}

// The entry of `asset` a channel plays (ENTRIES: none).
static uint32_t playing_of(const us_play_snd_t *s, uint32_t asset) {
    for (uint32_t e = 0; e < ENTRIES; e++) {
        if (s->clip[e].asset == asset && s->clip[e].users != 0u) {
            return e;
        }
    }
    return ENTRIES;
}

// ---- the plan (ir.mixer's clip part) -----------------------------------------------------------------

// The channel's play is removed from the plan: a clip's buffers go when its last play does (a one-shot's and a
// looping clip's are shared by their plays, ruling LR-97), a one-shot's staying as its asset's load when a PRELOAD
// keeps them, and none goes while the play the op's facts bound to it (a replacement on its own channel) takes it.
void us_play_snd_remove(us_play_snd_t *s, us_play_chan_t *ch) {
    if (ch->clip != 0u) {
        const uint32_t e = ch->clip - 1u;
        us_play_clip_t *c = &s->clip[e];
        c->users--;
        if (c->users == 0u && s->bound != e + 1u) {
            if (c->loops == 0u && c->keep != 0u && pending_of(s, c->asset) == ENTRIES) {
                c->keep = 0;
                c->pending = 1; // kept: the next play takes it, nothing is read
            } else {
                us_play_snd_let_go(s, e);
            }
        }
    }
    *ch = (us_play_chan_t){.end = US_PLAY_ENDLESS};
}

// The plays whose virtual end has come by `now` leave the plan (ir.mixer `_expire`, at every audio op).
void us_play_snd_expire(us_play_snd_t *s, int64_t now) {
    for (uint32_t i = 0; i < CHANS; i++) {
        us_play_chan_t *ch = &s->chan[i];
        if (ch->asset != 0u && ch->end != US_PLAY_ENDLESS && ch->end <= now) {
            us_play_snd_remove(s, ch);
        }
    }
}

// Whether the channel's sound still plays: a clip until its virtual end; a stream, whose length main does not read,
// until the mixer finishes it.
static bool plays_on(const us_play_chan_t *ch, uint32_t ci, int64_t now) {
    if (ch->asset == 0u) {
        return false;
    }
    if (ch->clip != 0u) {
        return ch->end == US_PLAY_ENDLESS || ch->end > now;
    }
    uint32_t idx = 0;
    const us_audio_family_t f = us_play_snd_family(ci, &idx);
    return (int32_t)(us_audio_finished(f, idx) - ch->play) < 0;
}

bool us_play_sound_is_clip(uint32_t asset) {
    us_pack_asset_t a;
    return asset != 0u && us_pack_locate(asset, &a) == US_OK && a.meta != 0u; // a clip's meta: its granules
}

// ---- reads ---------------------------------------------------------------------------------------------

static us_loader_reply_t reply(us_play_t *p) {
    return (us_loader_reply_t){.ring = &p->replies, .landed = NULL};
}

static uint32_t tag_of(uint32_t e, uint32_t what) {
    return TAG_SOUND | e << 2u | what;
}

// Posts read `what` of entry `e`; false when the loader's ring is full (posted again next step).
static bool post(us_play_t *p, uint32_t e, uint32_t what) {
    us_play_snd_t *s = p->snd;
    us_play_clip_t *c = &s->clip[e];
    us_pack_asset_t a;
    if (us_pack_locate(what == R_RIGHT ? c->partner : c->asset, &a) != US_OK) {
        return false;
    }
    us_loader_req_t r = {.asset = a,
                         .deadline_us = c->deadline_us,
                         .cls = c->now != 0u ? US_LOADER_NOW : US_LOADER_PRELOAD,
                         .tag = tag_of(e, what),
                         .reply = reply(p)};
    if (what == R_HEAD) {
        r.bytes = CLIP_HEAD;
        r.dst = s->heads;
        r.dst_offset = e * US_DMA_ALIGN;
    } else {
        r.offset = CLIP_HEAD;
        r.bytes = c->blocks * BLOCK;
        r.dst = c->buf[what == R_LEFT ? 0 : 1];
    }
    r.head = r.bytes;
    return us_loader_submit(&r);
}

// Its reads are needed now: a play waits for it.
static void promote(us_play_t *p, uint32_t e) {
    us_play_clip_t *c = &p->snd->clip[e];
    if (c->now != 0u) {
        return;
    }
    c->now = 1;
    for (uint32_t w = R_HEAD; w <= R_RIGHT; w++) {
        (void)us_loader_promote(tag_of(e, w), reply(p)); // a read not queued yet goes out as needed now
    }
}

// The landed header of entry `e` (formats asset.clip): its blocks, loop, partner and length; a header that does not
// match its asset's index entry (rate, blocks within the asset and its granules, a partner of the same blocks) is a
// damaged package.
static void take_header(us_play_snd_t *s, uint32_t e) {
    us_play_clip_t *c = &s->clip[e];
    us_asset_clip_t h;
    us_asset_clip_read((const uint8_t *)s->heads.ptr + (size_t)e * US_DMA_ALIGN, &h);
    us_pack_asset_t a;
    us_pack_asset_t b;
    const uint64_t bytes = (uint64_t)h.blocks * BLOCK;
    bool ok = us_pack_locate(c->asset, &a) == US_OK && h.rate == US_BUDGET_AUDIO_MIX_RATE_HZ && h.blocks != 0u &&
              CLIP_HEAD + bytes <= a.size && bytes <= (uint64_t)a.meta * US_DMA_ALIGN;
    ok = ok && (h.partner == 0u || (us_pack_locate(h.partner, &b) == US_OK && CLIP_HEAD + bytes <= b.size));
    c->state = ok ? E_HEADED : E_BAD;
    c->blocks = h.blocks;
    c->loops = h.loop_start_block != NO_LOOP ? 1u : 0u;
    c->partner = h.partner;
    c->duration_us = h.duration_us;
    if (c->keep_asked != 0u) { // a PRELOAD while a play held it: it keeps a one-shot's buffer
        c->keep = c->loops == 0u ? 1u : 0u;
        c->keep_asked = 0;
    }
    if (!ok) {
        us_diag_log("play: clip header", US_E_PACK_ASSET, (int32_t)c->asset);
    }
}

bool us_play_sound_reply(us_play_t *p, uint32_t tag, bool cancelled) {
    if (tag < TAG_SOUND || TAG_ENTRY(tag) >= ENTRIES) {
        return false;
    }
    us_play_snd_t *s = p->snd;
    const uint32_t e = TAG_ENTRY(tag);
    us_play_clip_t *c = &s->clip[e];
    if ((tag & 3u) == R_HEAD) {
        take_header(s, e);
        return true;
    }
    US_ASSERT(c->reads != 0u);
    c->reads--;
    if (c->reads == 0u && c->want == 0u && c->state == E_READING && c->cancelled == 0u && !cancelled) {
        c->state = E_READY;
    }
    return true;
}

// ---- the journal's head ----------------------------------------------------------------------------

// Allocates entry `e`'s buffers in its region by first fit; false when no run holds them (none on the plan).
static bool allocate(us_play_clip_t *c) {
    const uint32_t bytes = c->blocks * BLOCK;
    const uint32_t n = c->partner != 0u ? 2u : 1u;
    for (uint32_t i = 0; i < n; i++) {
        const bool got =
            c->loops != 0u ? us_audio_loop_alloc(bytes, &c->buf[i]) : us_audio_clip_alloc(bytes, &c->buf[i]);
        if (!got) {
            if (i == 1u) {
                if (c->loops != 0u) {
                    us_audio_loop_free(&c->buf[0]);
                } else {
                    us_audio_clip_free(&c->buf[0]);
                }
            }
            c->buf[0] = (us_dma_buf_t){NULL, 0};
            return false;
        }
    }
    return true;
}

static void give_back(us_play_clip_t *c) {
    for (uint32_t i = 0; i < 2u; i++) {
        if (c->buf[i].ptr != NULL) {
            if (c->loops != 0u) {
                us_audio_loop_free(&c->buf[i]);
            } else {
                us_audio_clip_free(&c->buf[i]);
            }
        }
    }
}

// Applies the journal's records in order while each can be: false when the head waits.
static bool journal_step(us_play_t *p) {
    us_play_snd_t *s = p->snd;
    const uint32_t record = s->journal[s->j_head];
    const uint32_t e = record & ~J_FREE;
    us_play_clip_t *c = &s->clip[e];
    if ((record & J_FREE) == 0u) {
        if (c->state == E_HEAD) {
            return false; // its header has not landed: its region and channels are not known yet
        }
        if (c->state == E_HEADED && !allocate(c)) {
            c->state = E_NO_ROOM;
            s->stats.no_room++;
            us_diag_log("play: clip region full", US_E_MEM_POOL, (int32_t)c->asset);
        } else if (c->state == E_HEADED) {
            c->state = E_READING;
            c->want = c->partner != 0u ? 3u : 1u;
        }
    } else {
        c->want = 0; // what is not posted yet is not read
        if (c->reads != 0u || c->state == E_HEAD) {
            if (c->cancelled == 0u && c->reads != 0u && us_loader_cancel(tag_of(e, R_LEFT), reply(p)) &&
                us_loader_cancel(tag_of(e, R_RIGHT), reply(p))) {
                c->cancelled = 1;
            }
            return false;
        }
        if (us_audio_clip_readers(e + 1u)) {
            return false; // a play of it may still be read by the SAS
        }
        give_back(c);
        *c = (us_play_clip_t){0};
        s->stats.frees++;
    }
    s->j_head = (s->j_head + 1u) % JOURNAL;
    s->j_count--;
    return true;
}

us_err_t us_play_sound_step(us_play_t *p) {
    us_play_snd_t *s = p->snd;
    while (s->j_count != 0u && journal_step(p)) {
    }
    us_play_sound_restore(p);
    for (uint32_t e = 0; e < ENTRIES; e++) {
        us_play_clip_t *c = &s->clip[e];
        if (c->state == E_HEAD && c->posted == 0u && post(p, e, R_HEAD)) {
            c->posted = 1;
        }
        for (uint32_t w = R_LEFT; w <= R_RIGHT; w++) {
            const uint8_t bit = (uint8_t)(1u << (w - 1u)); // want: bit 1 left, bit 2 right
            if ((c->want & bit) != 0u && post(p, e, w)) {
                c->want = (uint8_t)(c->want & ~(uint32_t)bit);
                c->reads++;
            }
        }
    }
    return US_OK;
}

// ---- PRELOAD and the facts of a play --------------------------------------------------------------

void us_play_sound_preload(us_play_t *p, uint32_t asset, bool release, int64_t now, uint64_t deadline_us) {
    us_play_snd_t *s = p->snd;
    us_play_snd_expire(s, now);
    if (release) { // the load its play has not taken goes; a keep is dropped (ruling W4-R16)
        for (uint32_t e = 0; e < ENTRIES; e++) {
            us_play_clip_t *c = &s->clip[e];
            if (c->asset == asset && c->pending != 0u) {
                us_play_snd_let_go(s, e);
            }
            c->keep = c->asset == asset ? 0u : c->keep;
            c->keep_asked = c->asset == asset ? 0u : c->keep_asked;
        }
        return;
    }
    if (p->skipping || pending_of(s, asset) != ENTRIES) {
        return; // skip mode loads no clip ahead (ir.mixer's skip run); one load per asset
    }
    const uint32_t held = playing_of(s, asset);
    if (held != ENTRIES) { // a play holds it: a looping clip's buffer is shared, a one-shot's is kept
        us_play_clip_t *c = &s->clip[held];
        c->keep = c->state == E_HEAD || c->loops != 0u ? c->keep : 1u;
        c->keep_asked = c->state == E_HEAD ? 1u : 0u;
        return;
    }
    const uint32_t e = us_play_snd_entry(p, asset, deadline_us, false);
    if (e != ENTRIES) {
        s->clip[e].pending = 1;
    }
}

// Whether the running op's MUS_PLAY only ramps the asset already playing on its channel (the op's doc).
bool us_play_snd_same_music(const us_play_t *p, const us_op_mus_play_t *o, int64_t now) {
    const us_play_chan_t *ch = &p->snd->chan[o->ch];
    return ch->asset == o->asset && ch->tail == 0u && plays_on(ch, o->ch, now);
}

us_err_t us_play_sound_facts(us_play_t *p, const us_op_t *op, us_play_facts_t *f, bool *ready) {
    us_play_snd_t *s = p->snd;
    const uint32_t asset = op->code == US_OP_VOICE_PLAY ? op->u.voice_play.asset
                           : op->code == US_OP_SE_PLAY  ? op->u.se_play.asset
                                                        : op->u.mus_play.asset;
    const int64_t now = p->op.now;
    if (op->code == US_OP_MUS_PLAY && us_play_snd_same_music(p, &op->u.mus_play, now)) {
        return US_OK;
    }
    if (s->bound == 0u) { // the load the play takes (ir.mixer `_allocate`): its PRELOAD's, a looping one playing
        us_play_snd_expire(s, now);
        uint32_t e = pending_of(s, asset);
        const uint32_t held = playing_of(s, asset);
        if (e == ENTRIES && held != ENTRIES) {
            e = held; // a playing clip's buffer is shared by its plays, a one-shot's too (ruling LR-97)
        }
        s->bound = (e == ENTRIES ? us_play_snd_entry(p, asset, 0, true) : e) + 1u;
    }
    if (s->bound > ENTRIES) {
        s->bound = 0;
        return US_OK; // no entry: the play sounds nothing (logged)
    }
    us_play_clip_t *c = &s->clip[s->bound - 1u];
    if (c->state == E_BAD) {
        return US_E_PACK_ASSET;
    }
    if (c->state != E_READY && c->state != E_NO_ROOM) { // a residency stall until it lands (INV-IO-1's release)
        if (!s->missed) {
            s->missed = true;
            s->stats.misses++;
            us_diag_count(US_DIAG_CLIP_MISSES, 1);
            us_diag_log("play: clip not resident at its play", US_OK, (int32_t)asset);
        }
        promote(p, s->bound - 1u);
        p->op.stall = asset;
        p->op.m = US_PLAY_STALL_CLIP;
        *ready = false;
        return US_OK;
    }
    f->length_us = (int64_t)c->duration_us;
    return US_OK;
}

bool us_play_sound_ready(const us_play_t *p) {
    const us_play_snd_t *s = p->snd;
    if (s->bound == 0u) {
        return true;
    }
    const uint8_t st = s->clip[s->bound - 1u].state;
    return st == E_READY || st == E_NO_ROOM || st == E_BAD;
}

// ---- the session -----------------------------------------------------------------------------------------

us_err_t us_play_sound_init(us_play_t *p, us_mem_arena_t *arena) {
    void *mem = NULL;
    us_err_t err = us_mem_arena_take(arena, (uint32_t)sizeof(us_play_snd_t), 8u, &mem);
    us_dma_buf_t heads = {NULL, 0};
    if (err == US_OK) {
        err = us_mem_arena_take_dma(arena, ENTRIES * US_DMA_ALIGN, &heads);
    }
    if (err != US_OK) {
        return err;
    }
    us_play_snd_t *s = mem;
    p->snd = s;
    for (uint32_t e = 0; e < ENTRIES; e++) { // entry by entry: the whole table at once would be a stack temporary
        s->clip[e] = (us_play_clip_t){0};
    }
    for (uint32_t i = 0; i < CHANS; i++) {
        s->chan[i] = (us_play_chan_t){.end = US_PLAY_ENDLESS};
        s->plays[i] = 0;
    }
    s->heads = heads;
    s->j_head = 0;
    s->j_count = 0;
    s->bound = 0;
    s->missed = false;
    s->stats = (us_play_sound_stats_t){0};
    return US_OK;
}

void us_play_sound_session(us_play_t *p) {
    us_play_snd_t *s = p->snd;
    us_audio_stop_all();
    for (uint32_t i = 0; i < CHANS; i++) {
        if (s->chan[i].asset != 0u) {
            us_play_snd_remove(s, &s->chan[i]);
        }
    }
    for (uint32_t e = 0; e < ENTRIES; e++) {
        if (s->clip[e].asset != 0u && s->clip[e].users == 0u) {
            us_play_snd_let_go(s, e); // the loads the session did not use
        }
    }
    s->bound = 0;
    s->missed = false;
}

us_play_sound_stats_t us_play_sound_stats(const us_play_t *p) {
    us_play_sound_stats_t st = p->snd->stats;
    st.resident = 0;
    for (uint32_t e = 0; e < ENTRIES; e++) {
        st.resident += p->snd->clip[e].state == E_READY ? 1u : 0u;
    }
    return st;
}
