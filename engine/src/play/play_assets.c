// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The session's residency (script.md sections 2 and 8, resources.md section 6; ADR-0022, ADR-0085, ADR-0087): PRELOAD
// routes each asset to its holder (a unit block to the VM's blocks read ahead, a picture to the cache, a keyframe
// track, a menu definition and the header of a sound or a movie to play's own small slots, LR-14) with its deadline and
// pin; a CALL whose block is not resident, and an op whose facts (a picture's size, rate or flipbook, a track, a
// sound's or a movie's length) are not, is a residency stall: the read goes out as needed now and the op waits for it
// at its own virtual time, the clocks held (INV-SCR-9).

#include "base/us_assert.h"
#include "pack/pack.h"
#include "play/play_int.h"

// What an op's residency stall waits for (play_int.h).
enum { STALL_PICTURE = US_PLAY_STALL_PICTURE, STALL_HEAD = US_PLAY_STALL_HEAD, STALL_SMALL = US_PLAY_STALL_SMALL };
// A small slot's states.
enum { SLOT_FREE = 0, SLOT_WANTED = 1, SLOT_LOADING = 2, SLOT_READY = 3 };
// The tags of play's loads: a small slot's index, the unit block's, a load prepare's block (play_load.c).
#define TAG_BLOCK 0xFFFFu
#define TAG_PREP  0xFFFEu
#define TAG_LOG   0xFFFDu  // a loaded backlog's block (play_backlog.c)
#define TAG_AHEAD 0x20000u // a block read ahead: TAG_AHEAD | its read's id (us_vm_prefetch)
#define REPLIES   64u
// A sound's or movie's header: the first granule of the asset.
#define HEAD_BYTES US_DMA_ALIGN

us_err_t us_play_assets_init(us_play_t *p, us_mem_arena_t *arena) {
    const uint32_t bytes = US_PLAY_HEAD_SLOTS * HEAD_BYTES + US_PLAY_SMALL_SLOTS * US_PLAY_SMALL_BYTES;
    us_err_t err = us_mem_arena_take_dma(arena, bytes, &p->small_buf);
    void *ring = NULL;
    if (err == US_OK) {
        err = us_mem_arena_take(arena, REPLIES * (uint32_t)sizeof(us_loader_done_t), 8u, &ring);
    }
    if (err == US_OK) {
        us_mem_ring_init(&p->replies, ring, (uint32_t)sizeof(us_loader_done_t), REPLIES);
    }
    return err;
}

// Slot `i`'s buffer: the heads first, then the small assets'.
static us_dma_buf_t slot_buf(const us_play_t *p, uint32_t i) {
    uint8_t *base = p->small_buf.ptr;
    if (i < US_PLAY_HEAD_SLOTS) {
        return (us_dma_buf_t){base + (size_t)i * HEAD_BYTES, HEAD_BYTES};
    }
    const size_t at = (size_t)US_PLAY_HEAD_SLOTS * HEAD_BYTES + (size_t)(i - US_PLAY_HEAD_SLOTS) * US_PLAY_SMALL_BYTES;
    return (us_dma_buf_t){base + at, US_PLAY_SMALL_BYTES};
}

static us_loader_reply_t reply(us_play_t *p) {
    return (us_loader_reply_t){.ring = &p->replies, .landed = NULL};
}

// Posts slot `i`'s read; false when the loader's ring is full (tried again next step).
static bool post(us_play_t *p, uint32_t i, us_loader_class_t cls, uint64_t deadline_us) {
    us_play_small_t *s = &p->small[i];
    us_pack_asset_t a;
    if (us_pack_locate(s->asset, &a) != US_OK) {
        return false;
    }
    const us_dma_buf_t dst = slot_buf(p, i);
    const uint32_t n = a.size < dst.bytes ? a.size : dst.bytes;
    const us_loader_req_t r = {.asset = a,
                               .bytes = n,
                               .dst = dst,
                               .head = n,
                               .deadline_us = deadline_us,
                               .cls = cls,
                               .tag = i,
                               .reply = reply(p)};
    if (!us_loader_submit(&r)) {
        return false;
    }
    s->bytes = n;
    s->state = SLOT_LOADING;
    return true;
}

// Whether a small slot's track is one the scene still runs or has staged (it must stay where it is).
static bool scene_uses(const us_play_t *p, uint32_t i) {
    const uint8_t *lo = slot_buf(p, i).ptr;
    const uint8_t *hi = lo + US_PLAY_SMALL_BYTES;
    for (uint32_t o = 0; o < US_LIMIT_OBJECTS; o++) {
        for (uint32_t k = 0; k < US_SCENE_OBJ_FX; k++) {
            const uint8_t *t = p->scene.obj[o].fx[k].track;
            if (t != NULL && t >= lo && t < hi) {
                return true;
            }
        }
    }
    for (uint32_t b = 0; b < p->scene.batch_count; b++) {
        const uint8_t *t = p->scene.batch[b].facts.track;
        if (t != NULL && t >= lo && t < hi) {
            return true;
        }
    }
    return false;
}

// The slot holding `asset` (from `first` below `last`), or the one to read it into: a free one, else the least recently
// needed that nothing pins (with `pins`, a pinned one too) and the running scene does not use; UINT32_MAX when none is.
// *found tells which.
static uint32_t slot_for(us_play_t *p, uint32_t asset, uint32_t first, uint32_t last, bool pins, bool *found) {
    uint32_t pick = UINT32_MAX;
    *found = false;
    for (uint32_t i = first; i < last; i++) {
        const us_play_small_t *s = &p->small[i];
        if (s->state != SLOT_FREE && s->asset == asset) {
            *found = true;
            return i;
        }
        const bool spare = s->state == SLOT_FREE || (s->state == SLOT_READY && (pins || s->pinned == 0u) &&
                                                     (i < US_PLAY_HEAD_SLOTS || !scene_uses(p, i)));
        if (spare && (pick == UINT32_MAX || p->small[pick].state != SLOT_FREE) &&
            (pick == UINT32_MAX || s->state == SLOT_FREE || s->used < p->small[pick].used)) {
            pick = i;
        }
    }
    return pick;
}

// Starts reading `asset` into a slot of the range (or finds it there): the slot, UINT32_MAX when none is spare.
static uint32_t load(us_play_t *p, uint32_t asset, bool small, us_loader_class_t cls, uint64_t deadline_us) {
    const uint32_t first = small ? US_PLAY_HEAD_SLOTS : 0u;
    const uint32_t last = small ? US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS : US_PLAY_HEAD_SLOTS;
    bool found = false;
    uint32_t i = slot_for(p, asset, first, last, false, &found);
    if (i == UINT32_MAX && cls == US_LOADER_NOW) {         // the plan pinned more than the slots hold (head_slots,
        i = slot_for(p, asset, first, last, true, &found); // small_slots): a stall takes a pinned preload's slot,
    } // whose own use then reads it again
    if (i >= US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS) {
        return UINT32_MAX;
    }
    if (found) {
        if (cls == US_LOADER_NOW && p->small[i].state == SLOT_LOADING) {
            (void)us_loader_promote(i, reply(p)); // a preload became a stall
        }
        return i;
    }
    p->small[i] = (us_play_small_t){.asset = asset, .state = SLOT_WANTED, .used = p->steps};
    if (!post(p, i, cls, deadline_us)) {
        p->small[i].tag = (uint32_t)cls; // posted again by us_play_assets_step
    }
    return i;
}

// Whether a slot of the range is being read into (it comes free once read).
static bool reading(const us_play_t *p, uint32_t first, uint32_t last) {
    for (uint32_t i = first; i < last; i++) {
        if (p->small[i].state == SLOT_WANTED || p->small[i].state == SLOT_LOADING) {
            return true;
        }
    }
    return false;
}

// The resident bytes of a small asset or a header, or NULL: its read requested as needed now and the op's stall set.
// When every slot holds a track the running scene uses, the read can never be had: US_E_MEM_POOL, fatal (the package
// runs more tracks at once than small_slots).
static const uint8_t *need(us_play_t *p, uint32_t asset, bool small, uint32_t *bytes) {
    const uint32_t i = load(p, asset, small, US_LOADER_NOW, 0u);
    const uint32_t first = small ? US_PLAY_HEAD_SLOTS : 0u;
    if (i == UINT32_MAX && !reading(p, first, small ? first + US_PLAY_SMALL_SLOTS : US_PLAY_HEAD_SLOTS) &&
        p->failed == US_OK) {
        p->failed = US_E_MEM_POOL;
    }
    if (i != UINT32_MAX && p->small[i].state == SLOT_READY) {
        p->small[i].used = p->steps;
        p->small[i].pinned = 0; // its use came
        *bytes = p->small[i].bytes;
        return slot_buf(p, i).ptr;
    }
    p->op.stall = asset;
    p->op.m = small ? STALL_SMALL : STALL_HEAD;
    return NULL;
}

us_err_t us_play_need_small(us_play_t *p, uint32_t asset, const uint8_t **out, uint32_t *bytes, bool *ready) {
    *out = need(p, asset, true, bytes);
    *ready = *out != NULL;
    if (!*ready && !p->op.event) {
        p->op.event = true;
        us_vm_wait_event(&p->vm);
    }
    return US_OK;
}

// ---- the facts an op needs (us_play_facts)
// -----------------------------------------------------------------------------

// The facts of picture `asset` (its frame at canvas scale, a sequence's frames and rate, a flipbook's interval) from
// whichever level of its variant chain the cache holds: every level carries them alike (formats.toml asset.picture
// src_w), so play reads no level its draws do not take (ruling LR-83). A level being read is waited for, as needed now;
// with none held the smallest is read (the fewest blocks: the converter's PRELOADs bring the level a frame draws ahead
// of its op, so this is an unplanned use).
static us_err_t picture_facts(us_play_t *p, uint32_t asset, us_play_facts_t *f, bool *ready) {
    us_cache_chain_t chain;
    us_err_t err = us_cache_chain(asset, &chain);
    const us_cache_pic_t *pic = NULL;
    uint32_t wait = asset + chain.smaller;
    bool pending = false;
    for (uint32_t k = 0; err == US_OK && k <= chain.smaller && pic == NULL; k++) {
        if (us_cache_held(asset + k, &pic) == US_CACHE_PENDING && !pending) {
            wait = asset + k;
            pending = true;
        }
    }
    if (err == US_OK && pic == NULL) {
        err = us_cache_need(wait, &pic);
    }
    if (err != US_OK || pic == NULL) {
        p->op.stall = asset;
        p->op.m = STALL_PICTURE;
        *ready = false;
        return err;
    }
    const us_asset_picture_t *h = &pic->head;
    f->scene.w_px = (int32_t)((uint32_t)h->src_w * US_CANVAS_SUBPIXELS * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN);
    f->scene.h_px = (int32_t)((uint32_t)h->src_h * US_CANVAS_SUBPIXELS * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN);
    f->scene.seq_frames = h->frames;
    f->scene.seq_fps = h->seq_fps;
    f->flip_frames = h->frames;
    f->flip_us = (int64_t)h->frame_ms * 1000;
    return US_OK;
}

// The play length of a sound (a clip's or a stream's duration_us, the timeline's: ruling LR-66) or a movie (its
// duration_us, the timeline's too, not its frames / fps: ruling LR-87), from its header.
static int64_t length_of(uint32_t asset, const uint8_t *h) {
    const uint32_t cls = US_PACK_CLASS(asset);
    if (cls == US_ASSET_CLASS_MOVIE) {
        us_asset_movie_t m;
        us_asset_movie_read(h, &m);
        return (int64_t)m.duration_us;
    }
    us_pack_asset_t a;
    if (us_pack_locate(asset, &a) == US_OK && a.meta != 0u) { // a clip's meta is its granules (a stream's zero)
        us_asset_clip_t c;
        us_asset_clip_read(h, &c);
        return (int64_t)c.duration_us;
    }
    us_asset_stream_t s;
    us_asset_stream_read(h, &s);
    return (int64_t)s.duration_us;
}

static us_err_t sound_facts(us_play_t *p, uint32_t asset, us_play_facts_t *f, bool *ready) {
    uint32_t bytes = 0;
    const uint8_t *h = asset != 0u ? need(p, asset, false, &bytes) : NULL;
    if (asset != 0u && h == NULL) {
        *ready = false;
        return US_OK;
    }
    f->length_us = h != NULL ? length_of(asset, h) : 0;
    return US_OK;
}

// The track's facts: its bytes for the scene and its length (its last keyframe's time; looping: none).
static us_err_t track_facts(us_play_t *p, uint32_t asset, us_play_facts_t *f, bool *ready) {
    uint32_t bytes = 0;
    const uint8_t *t = need(p, asset, true, &bytes);
    if (t == NULL) {
        *ready = false;
        return US_OK;
    }
    us_asset_track_t h;
    us_asset_track_read(t, &h);
    f->scene.track = t;
    f->scene.track_bytes = bytes;
    f->track_ms = 0;
    const size_t last = sizeof(us_asset_track_t) + ((size_t)h.count - 1u) * sizeof(us_asset_track_item_t);
    if ((h.style & 1u) != 0u) {
        f->track_ms = US_PLAY_NONE;
    } else if (h.count > 0u && last + sizeof(us_asset_track_item_t) <= bytes) {
        us_asset_track_item_t it;
        us_asset_track_item_read(t + last, &it);
        f->track_ms = (int64_t)it.time_ms;
    }
    return US_OK;
}

us_err_t us_play_facts(us_play_t *p, const us_op_t *op, us_play_facts_t *f, bool *ready) {
    *ready = true;
    p->op.stall = 0;
    switch ((uint32_t)op->code) {
    case US_OP_BG_SET:
        return picture_facts(p, op->u.bg_set.asset, f, ready);
    case US_OP_BG_FADE:
        return picture_facts(p, op->u.bg_fade.asset, f, ready);
    case US_OP_BG_RULE:
        return picture_facts(p, op->u.bg_rule.asset, f, ready);
    case US_OP_BG_SEQ:
        return picture_facts(p, op->u.bg_seq.asset, f, ready);
    case US_OP_OBJ_SET:
        return op->u.obj_set.start != 0u ? picture_facts(p, op->u.obj_set.asset, f, ready) : US_OK;
    case US_OP_OBJ_TRACK:
        return track_facts(p, op->u.obj_track.track, f, ready);
    case US_OP_OBJ_TWEEN:
        f->scene.val = (int32_t)us_play_value(p, op->u.obj_tween.time);
        return US_OK;
    case US_OP_SHAKE:
        f->scene.val = (int32_t)us_play_value(p, op->u.shake.segment);
        return US_OK;
    case US_OP_VOICE_PLAY: // a clip's load is play_sound.c's; a stream's header is a small slot's
        return us_play_voice_silent(p, &op->u.voice_play)      ? US_OK
               : us_play_sound_is_clip(op->u.voice_play.asset) ? us_play_sound_facts(p, op, f, ready)
                                                               : sound_facts(p, op->u.voice_play.asset, f, ready);
    case US_OP_SE_PLAY:
        return p->skipping && (op->u.se_play.flags & (uint32_t)US_SE_FLAGS_SILENT_IN_SKIP) != 0u ? US_OK
               : us_play_sound_is_clip(op->u.se_play.asset) ? us_play_sound_facts(p, op, f, ready)
                                                            : sound_facts(p, op->u.se_play.asset, f, ready);
    case US_OP_MUS_PLAY: // a short loop on a SAS clip must be resident at its play; a stream reads itself
        return us_play_sound_is_clip(op->u.mus_play.asset) ? us_play_sound_facts(p, op, f, ready) : US_OK;
    case US_OP_MOVIE:
        return us_play_movie_skipped(p, &op->u.movie) ? US_OK : sound_facts(p, op->u.movie.asset, f, ready);
    default:
        return US_OK;
    }
}

// ---- PRELOAD (resources.md section 6, ruling W4-R16)
// ------------------------------------------------------------------

// The unit whose block is asset `asset` (the directory's unit table), UINT32_MAX for none.
static uint32_t unit_of_block(const us_play_t *p, uint32_t asset) {
    for (uint32_t u = 0; u < p->dir.header->units; u++) {
        us_script_unit_t rec;
        us_script_unit_read(p->dir.units + (size_t)u * sizeof(us_script_unit_t), &rec);
        if (rec.block == asset) {
            return u;
        }
    }
    return UINT32_MAX;
}

// Reads unit `unit`'s block ahead for the running level (us_vm_prefetch), or for the level its CALL of unit `next` will
// enter (us_vm_prefetch_for), due at `deadline_us`: nothing when it is held already; a read the loader's ring cannot
// take is given up (the CALL reads it then).
us_err_t us_play_block_ahead(us_play_t *p, uint32_t unit, uint32_t next, us_loader_class_t cls, uint64_t deadline_us) {
    us_dma_buf_t dst = {0};
    uint32_t id = 0;
    us_err_t err = next == US_VM_NONE ? us_vm_prefetch(&p->vm, unit, &dst, &id)
                                      : us_vm_prefetch_for(&p->vm, unit, next, &dst, &id);
    if (err != US_OK || dst.ptr == NULL) {
        return err;
    }
    us_script_unit_t rec;
    us_script_unit_read(p->dir.units + (size_t)unit * sizeof(us_script_unit_t), &rec);
    us_pack_asset_t a;
    err = us_pack_locate(rec.block, &a);
    if (err != US_OK) {
        us_vm_prefetch_landed(&p->vm, id, true);
        return err;
    }
    const us_loader_req_t r = {.asset = a,
                               .bytes = a.size,
                               .dst = dst,
                               .head = a.size,
                               .deadline_us = deadline_us,
                               .cls = cls,
                               .tag = TAG_AHEAD | id,
                               .reply = reply(p)};
    if (!us_loader_submit(&r)) {
        us_vm_prefetch_landed(&p->vm, id, true); // never read: its space is free again
    }
    return US_OK;
}

// Posts the read of unit `unit`'s block into the VM's slot; false while the slot is still being read into.
static us_err_t block_load(us_play_t *p, uint32_t unit, us_loader_class_t cls, uint64_t deadline_us, bool *posted) {
    us_dma_buf_t dst = {0};
    *posted = false;
    us_err_t err = us_vm_block_slot(&p->vm, unit, &dst);
    if (err != US_OK || dst.ptr == NULL) {
        return err;
    }
    us_script_unit_t rec;
    us_script_unit_read(p->dir.units + (size_t)unit * sizeof(us_script_unit_t), &rec);
    us_pack_asset_t a;
    err = us_pack_locate(rec.block, &a);
    if (err != US_OK) {
        return err;
    }
    const us_loader_req_t r = {.asset = a,
                               .bytes = a.size,
                               .dst = dst,
                               .head = a.size,
                               .deadline_us = deadline_us,
                               .cls = cls,
                               .tag = TAG_BLOCK,
                               .reply = reply(p)};
    if (us_loader_submit(&r)) {
        p->block_unit = unit;
        p->block_loading = true;
        *posted = true;
    }
    return US_OK;
}

bool us_play_prepare_post(us_play_t *p, uint32_t unit, us_dma_buf_t dst) {
    return us_play_block_post(p, unit, dst, TAG_PREP);
}

us_err_t us_play_block_reread(us_play_t *p, uint32_t unit) {
    bool posted = false;
    return block_load(p, unit, US_LOADER_PRELOAD, 0u, &posted); // a full ring: the CALL reads it then
}

bool us_play_log_post(us_play_t *p, uint32_t unit, us_dma_buf_t dst) {
    return us_play_block_post(p, unit, dst, TAG_LOG);
}

bool us_play_block_post(us_play_t *p, uint32_t unit, us_dma_buf_t dst, uint32_t tag) {
    us_script_unit_t rec;
    us_script_unit_read(p->dir.units + (size_t)unit * sizeof(us_script_unit_t), &rec);
    us_pack_asset_t a;
    if (us_pack_locate(rec.block, &a) != US_OK) {
        if (p->failed == US_OK) {
            p->failed = US_E_PACK_ASSET; // the directory names a block the pack lacks: a broken package, fatal
        }
        return false;
    }
    const us_loader_req_t r = {.asset = a,
                               .bytes = a.size,
                               .dst = dst,
                               .head = a.size,
                               .deadline_us = 0,
                               .cls = US_LOADER_NOW,
                               .tag = tag,
                               .reply = reply(p)};
    return us_loader_submit(&r);
}

// A picture: the class groups the asset operand's `picture` names; a small fx or ui asset (a track, a menu) is one
// whose bytes hold no tile (a picture holds at least one block of tiles).
static bool is_picture(uint32_t asset) {
    const uint32_t cls = US_PACK_CLASS(asset);
    us_pack_asset_t a;
    if (cls == US_ASSET_CLASS_FX || cls == US_ASSET_CLASS_UI) {
        return us_pack_locate(asset, &a) == US_OK && a.size > US_FORMATS_META_BLOCK;
    }
    return cls == US_ASSET_CLASS_BG || cls == US_ASSET_CLASS_CG || cls == US_ASSET_CLASS_OBJ;
}

static void small_release(us_play_t *p, uint32_t asset) {
    for (uint32_t i = 0; i < US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS; i++) {
        us_play_small_t *s = &p->small[i];
        if (s->state != SLOT_FREE && s->asset == asset) {
            s->pinned = 0;
            if (s->state == SLOT_LOADING) {
                (void)us_loader_cancel(i, reply(p));
            }
        }
    }
}

us_err_t us_play_preload_for(us_play_t *p, const us_op_preload_for_t *o, int64_t now) {
    const uint32_t unit = unit_of_block(p, o->asset);
    if (unit == UINT32_MAX || o->unit >= p->dir.header->units) {
        return US_OK; // no unit's block (the decoder checked its class): nothing to read
    }
    return us_play_block_ahead(p, unit, o->unit, US_LOADER_PRELOAD, (uint64_t)now + (uint64_t)o->deadline * 1000u);
}

us_err_t us_play_preload(us_play_t *p, const us_op_preload_t *o, int64_t now) {
    const uint32_t cls = US_PACK_CLASS(o->asset);
    const bool release = (o->flags & (uint32_t)US_PRELOAD_FLAGS_RELEASE) != 0u;
    // Skip mode pins nothing: the preload plan bounds the pins at its own pacing (INV-MEM-3), a pin ending at its
    // picture's draw, while in skip mode the uses may never come (the game's own tests of skip mode jump over them) and
    // the reads fall behind; it reads ahead unpinned, its residency stalls keeping it correct (resources.md section 6;
    // the whole game's skip check of 2026-12-12: 308 of 733 sessions ended in US_E_MEM_POOL).
    const bool pin = (o->flags & (uint32_t)US_PRELOAD_FLAGS_PIN_UNTIL_USED) != 0u && !p->skipping;
    const uint64_t deadline = (uint64_t)now + (uint64_t)o->deadline * 1000u;
    if (cls == US_ASSET_CLASS_SCRIPT) {
        const uint32_t unit = unit_of_block(p, o->asset);
        if (release || unit == UINT32_MAX) {
            return US_OK; // the blocks read ahead are the VM's: a level's return drops what it holds
        }
        return us_play_block_ahead(p, unit, US_VM_NONE, US_LOADER_PRELOAD, deadline);
    }
    if (cls == US_ASSET_CLASS_TEXT || cls == US_ASSET_CLASS_FONT) {
        return US_OK; // resident from boot
    }
    if (is_picture(o->asset)) {
        if (release) {
            us_cache_release(o->asset);
            return US_OK;
        }
        return us_cache_preload(o->asset, deadline, pin);
    }
    if (us_play_sound_is_clip(o->asset)) { // a clip's load: the clip region's or the loop pool's (play_sound.c)
        us_play_sound_preload(p, o->asset, release, now, deadline);
        return US_OK;
    }
    if (release) {
        small_release(p, o->asset);
        return US_OK;
    }
    const bool small = cls == US_ASSET_CLASS_FX || cls == US_ASSET_CLASS_UI;
    const uint32_t i = load(p, o->asset, small, US_LOADER_PRELOAD, deadline);
    if (i != UINT32_MAX && pin) {
        p->small[i].pinned = 1;
    }
    return US_OK;
}

// ---- each step ------------------------------------------------------------------------------------------------------

void us_play_replies(us_play_t *p) {
    for (const us_loader_done_t *d = us_mem_ring_peek(&p->replies); d != NULL; d = us_mem_ring_peek(&p->replies)) {
        const us_loader_done_t done = *d;
        us_mem_ring_release(&p->replies);
        if ((done.tag & ~0xFFFFu) == TAG_AHEAD) {
            us_vm_prefetch_landed(&p->vm, done.tag & 0xFFFFu, done.cancelled != 0u);
            continue;
        }
        if (done.tag == TAG_LOG) {
            p->bl.reading = false;
            continue;
        }
        if (done.tag == TAG_PREP) {
            p->cap.prep_reading = false;
            us_vm_prepare_landed(&p->vm);
            continue;
        }
        if (done.tag == TAG_BLOCK) {
            p->block_loading = false;
            us_vm_block_ready(&p->vm, p->block_unit);
            continue;
        }
        if (us_play_sound_reply(p, done.tag, done.cancelled != 0u)) {
            continue;
        }
        US_ASSERT(done.tag < US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS);
        us_play_small_t *s = &p->small[done.tag];
        s->state = done.cancelled != 0u ? SLOT_FREE : SLOT_READY;
    }
    uint32_t id = 0;
    while (us_vm_prefetch_dropped(&p->vm, &id) && us_loader_cancel(TAG_AHEAD | id, reply(p))) {
        us_vm_prefetch_cancelling(&p->vm, id); // a dropped block's read: its space comes free once the cancel lands
    }
}

us_err_t us_play_assets_step(us_play_t *p) {
    us_loader_clock(us_vm_vblank_us(&p->vm)); // the PRELOAD deadlines' clock: their reads below main while time is left
    us_play_replies(p);
    us_err_t err = us_play_sound_step(p);
    for (uint32_t i = 0; err == US_OK && i < US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS; i++) {
        if (p->small[i].state == SLOT_WANTED) { // the loader's ring was full
            (void)post(p, i, (us_loader_class_t)p->small[i].tag, 0u);
        }
    }
    uint32_t unit = 0;
    if (err == US_OK && !p->block_loading && us_vm_block_wanted(&p->vm, &unit)) { // a CALL's residency stall
        bool posted = false;
        err = block_load(p, unit, US_LOADER_NOW, 0u, &posted);
    }
    if (err == US_OK && p->op.event && p->op.stall != 0u) { // an op waits for its asset: read again next step
        us_play_facts_t f = {0};
        bool ready = true;
        const uint32_t asset = p->op.stall;
        uint32_t bytes = 0;
        if (p->op.m == STALL_PICTURE) {
            err = picture_facts(p, asset, &f, &ready);
        } else if (p->op.m == US_PLAY_STALL_CLIP) {
            ready = us_play_sound_ready(p);
        } else {
            ready = need(p, asset, p->op.m == STALL_SMALL, &bytes) != NULL;
        }
        if (err == US_OK && ready) {
            p->op.stall = 0;
            us_vm_wake(&p->vm, (uint64_t)p->op.now);
        }
    }
    return err;
}

// ---- a load's tracks (play_save.c)
// -----------------------------------------------------------------------------------

bool us_play_small_asset(const us_play_t *p, const uint8_t *bytes, uint32_t *asset) {
    for (uint32_t i = US_PLAY_HEAD_SLOTS; i < US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS; i++) {
        const uint8_t *lo = slot_buf(p, i).ptr;
        if (p->small[i].state == SLOT_READY && bytes >= lo && bytes < lo + US_PLAY_SMALL_BYTES) {
            *asset = p->small[i].asset;
            return true;
        }
    }
    return false;
}

const uint8_t *us_play_small_bytes(us_play_t *p, uint32_t asset, uint32_t *bytes) {
    return need(p, asset, true, bytes);
}

void us_play_small_unpin(us_play_t *p) {
    for (uint32_t i = 0; i < US_PLAY_HEAD_SLOTS + US_PLAY_SMALL_SLOTS; i++) {
        p->small[i].pinned = 0;
    }
}
