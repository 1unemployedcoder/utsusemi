// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md sections 3, 6 and 7 (routing by format, volumes and ramps, voices), spec/bytecode.toml
// (the audio ops' docs: MUS_PLAY's same-asset ramp, the stops' fades, SE_WAIT's and VOICE_WAIT's ends), script.md
// sections 7 and 10 (audio collapsed in skip mode; a load resumes the channels by asset and position),
// converter/src/utsusemi/ir/mixer.py (when a play enters and leaves the plan), spec/formats.toml [save.game] audio.
// The session's channels: each audio op handed to `audio` at its virtual start (a clip from the load its facts bound,
// a stream from the package), the plan's view of each channel (what plays from when, its level ramp, its end), the
// ends of SE_WAIT and VOICE_WAIT, and the save's audio section with the restore of a load's channels.

#include "base/us_assert.h"
#include "diag/diag.h"
#include "pack/pack.h"
#include "play/play_sound_int.h"

#define SAME_RAMP US_BUDGET_AUDIO_SAME_ASSET_RAMP_MS

// The channel's level at virtual time t (the save's volume).
static int32_t level_at(const us_play_chan_t *c, int64_t t) {
    if (t >= c->ramp_t1 || c->ramp_t1 <= c->ramp_t0) {
        return c->to;
    }
    if (t <= c->ramp_t0) {
        return c->from;
    }
    return c->from + (int32_t)((int64_t)(c->to - c->from) * (t - c->ramp_t0) / (c->ramp_t1 - c->ramp_t0));
}

static void ramp(us_play_chan_t *c, int64_t now, int32_t to, int64_t time_us) {
    c->from = level_at(c, now);
    c->to = to;
    c->ramp_t0 = now;
    c->ramp_t1 = now + time_us;
}

// The asset key of asset `id` in the running unit's key table (0 when it holds none).
static uint64_t key_of(const us_play_t *p, uint32_t id) {
    for (uint32_t i = 0; i < p->block.key_count; i++) {
        us_unit_asset_key_t k;
        us_unit_asset_key_read(p->block.keys + (size_t)i * sizeof(us_unit_asset_key_t), &k);
        if (k.asset == id) {
            return k.key;
        }
    }
    return 0;
}

// ---- the ops -------------------------------------------------------------------------------------------

// Starts `asset` on channel `ci` (its family's channel `idx`): a clip from the load the op's facts bound, a stream
// from the package; level from silence over `fade_ms`.
static void start_at(us_play_t *p, uint32_t ci, uint32_t asset, uint32_t level, uint32_t fade_ms, int32_t pan,
                     int64_t now, uint32_t pos) {
    us_play_snd_t *s = p->snd;
    uint32_t idx = 0;
    const us_audio_family_t family = us_play_snd_family(ci, &idx);
    us_audio_sound_t snd = {.asset = asset};
    us_play_chan_t ch = {.asset = asset, .key = key_of(p, asset), .start = now, .end = US_PLAY_ENDLESS};
    if (us_play_sound_is_clip(asset)) {
        const uint32_t e = s->bound - 1u;
        s->bound = 0;
        s->missed = false;
        if (e >= ENTRIES || s->clip[e].state != E_READY) { // no room on the plan, or no entry (logged)
            if (e < ENTRIES && s->clip[e].users == 0u) {
                us_play_snd_let_go(s, e);
            }
            us_audio_stop(family, idx, 0); // the play sounds nothing, and what the channel played stops as replaced
            return;
        }
        us_play_clip_t *c = &s->clip[e];
        c->pending = 0;
        c->keep = 0; // the play a PRELOAD kept the buffer for is this one (a shared one too, ruling LR-97)
        c->keep_asked = 0;
        c->users++;
        snd.clip = (us_audio_clip_t){.left = c->buf[0],
                                     .right = c->partner != 0u ? c->buf[1] : (us_dma_buf_t){NULL, 0},
                                     .blocks = c->blocks,
                                     .loop = c->loops != 0u,
                                     .tag = e + 1u,
                                     .start_block = pos / US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_SAMPLES};
        ch.clip = (uint8_t)(e + 1u);
        ch.loops = c->loops;
        ch.end = c->loops != 0u ? US_PLAY_ENDLESS : now + (int64_t)c->duration_us;
    } else {
        snd.stream = true;
        snd.mp3.start_sample = pos;
        if (us_pack_locate(asset, &snd.mp3.asset) != US_OK) { // the decoder refused the id: not reached
            us_audio_stop(family, idx, 0);
            return;
        }
    }
    ch.start_at = pos;
    us_audio_play(family, idx, &snd, level, fade_ms, pan);
    ch.play = ++s->plays[ci];
    ch.from = fade_ms != 0u ? 0 : (int32_t)level;
    ch.to = (int32_t)level;
    ch.ramp_t0 = now;
    ch.ramp_t1 = now + (int64_t)fade_ms * 1000;
    s->chan[ci] = ch;
}

static void start(us_play_t *p, uint32_t ci, uint32_t asset, uint32_t level, uint32_t fade_ms, int32_t pan,
                  int64_t now) {
    start_at(p, ci, asset, level, fade_ms, pan, now, 0);
}

// Fades the channel out over `fade_ms` to its stop (0: at once), in the plan too (a fade tail).
static void stop(us_play_t *p, uint32_t ci, uint32_t fade_ms, int64_t now) {
    us_play_snd_t *s = p->snd;
    us_play_chan_t *ch = &s->chan[ci];
    if (ch->asset == 0u || ch->tail != 0u) {
        return;
    }
    uint32_t idx = 0;
    us_audio_stop(us_play_snd_family(ci, &idx), idx, fade_ms);
    if (fade_ms == 0u) {
        us_play_snd_remove(s, ch);
        return;
    }
    ch->tail = 1;
    ch->end = now + (int64_t)fade_ms * 1000;
    ramp(ch, now, 0, (int64_t)fade_ms * 1000);
}

// A new play on a channel replaces what it plays (in the mixer at once, in the plan now).
static void replace(us_play_snd_t *s, uint32_t ci) {
    if (s->chan[ci].asset != 0u) {
        us_play_snd_remove(s, &s->chan[ci]);
    }
}

// The music ops: MUS_PLAY (the asset already playing only ramps its volume), MUS_STOP, MUS_VOLUME.
static void music_op(us_play_t *p, const us_op_t *op, int64_t now, bool skip) {
    us_play_snd_t *s = p->snd;
    if (op->code == US_OP_MUS_PLAY) {
        const us_op_mus_play_t *o = &op->u.mus_play;
        if (us_play_snd_same_music(p, o, now)) {
            us_audio_volume(US_AUDIO_MUSIC, o->ch, o->volume, skip ? 0u : SAME_RAMP);
            ramp(&s->chan[o->ch], now, (int32_t)o->volume, skip ? 0 : (int64_t)SAME_RAMP * 1000);
            return;
        }
        replace(s, o->ch);
        start(p, o->ch, o->asset, o->volume, skip ? 0u : o->fade, 0, now);
    } else if (op->code == US_OP_MUS_STOP) {
        stop(p, op->u.mus_stop.ch, skip ? 0u : op->u.mus_stop.fade, now);
    } else {
        const us_op_mus_volume_t *o = &op->u.mus_volume;
        us_play_chan_t *ch = &s->chan[o->ch];
        if (ch->asset != 0u && ch->tail == 0u) {
            us_audio_volume(US_AUDIO_MUSIC, o->ch, o->volume, skip ? 0u : o->time);
            ramp(ch, now, (int32_t)o->volume, skip ? 0 : (int64_t)o->time * 1000);
        }
    }
}

// The sound effect ops: SE_PLAY (none in skip mode when silent in it), SE_STOP; SE_WAIT acts at its end.
static void se_op(us_play_t *p, const us_op_t *op, int64_t now, bool skip) {
    if (op->code == US_OP_SE_PLAY) {
        const us_op_se_play_t *o = &op->u.se_play;
        if (o->asset != 0u && !(skip && (o->flags & (uint32_t)US_SE_FLAGS_SILENT_IN_SKIP) != 0u)) {
            const uint32_t ci = us_play_snd_chan(US_AUDIO_SE, o->ch);
            replace(p->snd, ci);
            start(p, ci, o->asset, o->volume, 0, o->pan, now);
        }
    } else if (op->code == US_OP_SE_STOP) {
        stop(p, us_play_snd_chan(US_AUDIO_SE, op->u.se_stop.ch), skip ? 0u : op->u.se_stop.fade, now);
    }
}

// The voice ops: VOICE_PLAY (none in skip mode or for a muted character), VOICE_STOP, VOICE_WAIT (its wait ends at
// the voice's end, at once in skip mode, then the voice stops).
static void voice_op(us_play_t *p, const us_op_t *op, int64_t now, bool skip) {
    us_play_snd_t *s = p->snd;
    if (op->code == US_OP_VOICE_PLAY) {
        const us_op_voice_play_t *o = &op->u.voice_play;
        if (!us_play_voice_silent(p, o)) {
            const uint32_t ci = us_play_snd_chan(US_AUDIO_VOICE, o->ch);
            replace(s, ci);
            start(p, ci, o->asset, o->volume, 0, 0, now);
        }
    } else if (op->code == US_OP_VOICE_STOP) {
        stop(p, us_play_snd_chan(US_AUDIO_VOICE, op->u.voice_stop.ch), 0, now);
    } else if (op->code == US_OP_VOICE_WAIT) {
        const uint32_t ci = us_play_snd_chan(US_AUDIO_VOICE, op->u.voice_wait.ch);
        us_play_chan_t *ch = &s->chan[ci];
        const int64_t end = skip || ch->end == US_PLAY_ENDLESS ? now : us_play_max(now, ch->end);
        if (ch->asset != 0u && end <= now) {
            stop(p, ci, 0, now);
        } else if (ch->asset != 0u) {
            ch->end = end;
        }
    }
}

void us_play_sound_op(us_play_t *p, const us_op_t *op, int64_t now) {
    const bool skip = p->skipping; // skip mode collapses fades (script.md section 7)
    us_play_snd_expire(p->snd, now);
    if (op->code >= US_OP_MUS_PLAY && op->code <= US_OP_MUS_VOLUME) {
        music_op(p, op, now, skip);
    } else if (op->code >= US_OP_SE_PLAY && op->code <= US_OP_SE_WAIT) {
        se_op(p, op, now, skip);
    } else {
        voice_op(p, op, now, skip);
    }
}

void us_play_sound_done(us_play_t *p, const us_op_t *op, int64_t end) {
    us_play_snd_t *s = p->snd;
    s->bound = 0;
    s->missed = false;
    if (op->code == US_OP_VOICE_WAIT) { // a click may end it before the voice: the voice stops there
        const uint32_t ci = us_play_snd_chan(US_AUDIO_VOICE, op->u.voice_wait.ch);
        if (s->chan[ci].asset != 0u && s->chan[ci].end > end) {
            stop(p, ci, 0, end);
        }
    } else if (op->code == US_OP_MSG && (op->u.msg.flags & (uint32_t)US_MSG_FLAGS_WAIT) != 0u && p->config.voice_stop) {
        // the copy's voice stop (ruling LR-286 (c); a99abe5292620a89:287-305): a line's click wait ending stops every
        // voice still sounding
        for (uint32_t ch = 0; ch < US_LIMIT_VOICE_CHANNELS; ch++) {
            const uint32_t ci = us_play_snd_chan(US_AUDIO_VOICE, ch);
            if (s->chan[ci].asset != 0u && s->chan[ci].end > end) {
                stop(p, ci, 0, end);
            }
        }
    } else if (op->code == US_OP_SE_WAIT) { // then the effect fades out (the plan keeps its end, as ir.mixer does)
        const uint32_t ci = us_play_snd_chan(US_AUDIO_SE, op->u.se_wait.ch);
        if (s->chan[ci].asset != 0u && s->chan[ci].tail == 0u) {
            us_audio_stop(US_AUDIO_SE, op->u.se_wait.ch, p->skipping ? 0u : op->u.se_wait.fade);
        }
    }
}

// ---- the save's audio section (formats save.game audio) --------------------------------------------------------

// Layout 1: u32 the music channels (limits.music_channels), each u64 key (0: silent), u16 volume, u16 the running
// ramp's target, u32 its ms left, u32 its sample position; u32 the SE channels (limits.se_channels), each u64 key
// (0: none, or a sound that does not loop), u16 volume, u32 its block position; u64 the line's voice key (restarted
// from its start); u64 the timer base (TIMER_BASE's, two's complement). Positions run on the session's clock from
// each play's virtual start to the frame of the save: a load resumes where the uninterrupted run would be (script.md
// section 10).

// The channel's sample position at virtual time `now`.
static uint32_t position(const us_play_chan_t *ch, int64_t now) {
    const int64_t elapsed = now > ch->start ? now - ch->start : 0;
    return ch->start_at + (uint32_t)(elapsed * (int64_t)US_BUDGET_AUDIO_MIX_RATE_HZ / 1000000);
}

static void put_channel(us_serial_t *w, const us_play_chan_t *ch, int64_t now, bool block) {
    us_serial_put_u64(w, ch->asset != 0u && ch->tail == 0u ? ch->key : 0u);
    us_serial_put_u16(w, (uint16_t)level_at(ch, now));
    if (!block) {
        us_serial_put_u16(w, (uint16_t)ch->to);
        us_serial_put_u32(w, now < ch->ramp_t1 ? (uint32_t)((ch->ramp_t1 - now) / 1000) : 0u);
        us_serial_put_u32(w, position(ch, now));
    } else {
        us_serial_put_u32(w, position(ch, now) / US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_SAMPLES);
    }
}

void us_play_audio_save(us_serial_t *w, void *ctx) {
    const us_play_t *p = ctx;
    const us_play_snd_t *s = p->snd;
    const int64_t now = (int64_t)us_vm_vblank_us(&p->vm); // the frame the save is taken at
    us_serial_put_u32(w, MUSIC_N);
    for (uint32_t c = 0; c < MUSIC_N; c++) {
        put_channel(w, &s->chan[c], now, false);
    }
    us_serial_put_u32(w, SE_N);
    for (uint32_t c = 0; c < SE_N; c++) {
        const us_play_chan_t *ch = &s->chan[MUSIC_N + c];
        const us_play_chan_t none = {.end = US_PLAY_ENDLESS};
        put_channel(w, ch->loops != 0u ? ch : &none, now, true);
    }
    // the line's voice is the one the ledger holds on its channel: an earlier line's voice that plays on past a
    // skipped or muted line's VOICE_PLAY (it clears the channel) is not the line's, and no key table names it
    // (ir.saves; rulings LR-45, LR-74)
    const uint32_t vc = US_BUDGET_AUDIO_BACKLOG_VOICE_CHANNEL;
    const us_play_chan_t *voice = &s->chan[us_play_snd_chan(US_AUDIO_VOICE, vc)];
    const us_play_sound_t *line = &p->led->voice[vc];
    const bool own = voice->asset != 0u && line->on != 0u && line->asset == voice->asset;
    us_serial_put_u64(w, own ? voice->key : 0u);
    us_serial_put_u64(w, (uint64_t)p->led->timer);
}

// Reads the audio section into `got` (SAVED channels) and *timer: false for bytes that are not the section.
static bool audio_read(us_serial_t *r, us_play_saved_t got[SAVED], int64_t *timer) {
    const uint32_t music = us_serial_get_u32(r);
    bool ok = music == MUSIC_N;
    for (uint32_t c = 0; ok && c < MUSIC_N + SE_N; c++) {
        got[c] = (us_play_saved_t){.key = us_serial_get_u64(r), .volume = us_serial_get_u16(r)};
        if (c < MUSIC_N) {
            got[c].target = us_serial_get_u16(r);
            got[c].ramp_ms = us_serial_get_u32(r);
            got[c].pos = us_serial_get_u32(r);
        } else {
            got[c].target = got[c].volume;
            got[c].pos = us_serial_get_u32(r) * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_SAMPLES;
        }
        ok = got[c].volume <= US_AUDIO_LEVEL_FULL && got[c].target <= US_AUDIO_LEVEL_FULL;
        ok = ok && (c + 1u != MUSIC_N || us_serial_get_u32(r) == SE_N);
    }
    if (ok) {
        got[SAVED - 1u] = (us_play_saved_t){.key = us_serial_get_u64(r), .volume = US_AUDIO_LEVEL_FULL};
        got[SAVED - 1u].target = US_AUDIO_LEVEL_FULL;
    }
    *timer = (int64_t)us_serial_get_u64(r);
    return ok && us_serial_status(r) == US_OK;
}

us_err_t us_play_audio_keys(us_play_t *p, us_serial_t *r) {
    us_play_saved_t got[SAVED] = {{.key = 0}};
    int64_t timer = 0;
    if (!audio_read(r, got, &timer)) {
        return US_E_SAVE_CORRUPT;
    }
    for (uint32_t c = 0; c < SAVED; c++) {
        uint32_t asset = 0;
        if (got[c].key != 0u && !us_play_asset_id(p, got[c].key, &asset)) {
            return US_E_SAVE_REVISION; // a sound no block of the stack keys
        }
    }
    return US_OK;
}

us_err_t us_play_audio_load(us_serial_t *r, bool apply, void *ctx) {
    us_play_t *p = ctx;
    us_play_snd_t *s = p->snd;
    us_play_saved_t got[SAVED];
    int64_t timer = 0;
    if (!audio_read(r, got, &timer)) {
        return US_E_SAVE_CORRUPT;
    }
    if (apply) { // the keys, looked up by the load's prepare, give ids once the stack's blocks are in (sound step)
        for (uint32_t c = 0; c < SAVED; c++) {
            s->saved[c] = got[c];
        }
        s->restoring = true;
        p->led->timer = timer;
    }
    return US_OK;
}

// The save's channel slot `k` as a channel of the plan.
static uint32_t saved_chan(uint32_t k) {
    return k < MUSIC_N + SE_N ? k : us_play_snd_chan(US_AUDIO_VOICE, US_BUDGET_AUDIO_BACKLOG_VOICE_CHANNEL);
}

// Restores a load's channels at the resumed session's steps: each key found in the call stack's blocks (the load's
// prepare found it there; a load with no prepare logs one missing and leaves it silent), a stream at its position at
// once, a clip once its load is resident (a looping one from its first block: README "Resume"), each at its level
// with its ramp's rest.
// Restores saved channel `k` at `now`; false while its clip's load is still being read.
static bool restore_one(us_play_t *p, uint32_t k, int64_t now) {
    us_play_snd_t *s = p->snd;
    us_play_saved_t *v = &s->saved[k];
    if (v->asset == 0u && !us_play_asset_id(p, v->key, &v->asset)) { // a load with no prepare (a host test's)
        us_diag_log("play: saved sound key not in the stack's blocks", US_E_SAVE_REVISION, (int32_t)k);
        v->key = 0;
        return true;
    }
    const uint32_t ci = saved_chan(k);
    if (us_play_sound_is_clip(v->asset)) {
        if (v->entry == 0u) { // its load, read now (the session's load phase, resources.md section 6)
            const uint32_t e = us_play_snd_entry(p, v->asset, 0, true);
            if (e < ENTRIES) {
                s->clip[e].pending = 1;
                v->entry = e + 1u;
            }
        }
        const uint8_t st = v->entry != 0u ? s->clip[v->entry - 1u].state : (uint8_t)E_NO_ROOM;
        if (st == E_HEAD || st == E_HEADED || st == E_READING) {
            return false;
        }
        s->bound = v->entry;
    }
    uint32_t idx = 0;
    const us_audio_family_t family = us_play_snd_family(ci, &idx);
    replace(s, ci);
    start_at(p, ci, v->asset, v->volume, 0, 0, now, k == SAVED - 1u ? 0u : v->pos);
    if (v->ramp_ms != 0u && s->chan[ci].asset != 0u) {
        us_audio_volume(family, idx, v->target, v->ramp_ms);
        ramp(&s->chan[ci], now, (int32_t)v->target, (int64_t)v->ramp_ms * 1000);
    }
    v->key = 0;
    return true;
}

void us_play_sound_restore(us_play_t *p) {
    us_play_snd_t *s = p->snd;
    if (!s->restoring || p->block_at == NULL) {
        return;
    }
    const int64_t now = (int64_t)us_vm_vblank_us(&p->vm); // the resumed session's frame (its clock held until here)
    bool waiting = false;
    for (uint32_t k = 0; k < SAVED; k++) {
        waiting = (s->saved[k].key != 0u && !restore_one(p, k, now)) || waiting;
    }
    s->restoring = waiting;
}
