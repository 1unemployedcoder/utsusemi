// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The ops of the scene, the effects, the sounds, the movie and the meta ops as one procedure each (script.md sections
// 5-9; the converter's `ir.timeline` media procedure states the same rules): an immediate object op's stop and its
// animation's frees first, a transition's sweep and lead, a layer removal's lead, then the op's effects from that time
// (the scene changes then), its own wait, its draw for the presents rule and a flipbook's start. The ledger computes
// the whole procedure at the op's start (nothing else runs meanwhile, so the passes of the original's threads it
// takes at later times are the ones the clock reaches); the scene's changes the procedure makes later wait in the
// deferred changes until the clock reaches them.

#include "base/us_assert.h"
#include "play/play_int.h"

// ---- what an op is
// -------------------------------------------------------------------------------------------------------

// The op's `staged` (spec/bytecode.toml): always (BG_SET), or by its flag.
static bool staged_op(const us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_BG_SET:
        return true;
    case US_OP_OBJ_SET:
        return (op->u.obj_set.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0u;
    case US_OP_OBJ_TWEEN:
        return (op->u.obj_tween.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0u;
    case US_OP_OBJ_XFADE:
        return (op->u.obj_xfade.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0u;
    case US_OP_OBJ_REMOVE:
        return (op->u.obj_remove.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0u;
    case US_OP_OBJ_TRACK:
        return (op->u.obj_track.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0u;
    case US_OP_CAMERA:
        return (op->u.camera.flags & (uint32_t)US_CAMERA_FLAGS_STAGED) != 0u;
    case US_OP_OBJ_MASK:
        return (op->u.obj_mask.flags & (uint32_t)US_MASK_FLAGS_STAGED) != 0u;
    case US_OP_PARTICLES_OFF:
        return (op->u.particles_off.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0u;
    case US_OP_RAIN:
        return (op->u.rain.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0u;
    default:
        return false;
    }
}

static bool transition_op(uint32_t code) {
    return code == US_OP_COMMIT_FADE || code == US_OP_COMMIT_RULE || code == US_OP_COMMIT_MOVE;
}

// The scene ops us_scene_apply takes.
static bool scene_op(uint32_t code) {
    return (code >= US_OP_BG_SET && code <= US_OP_OBJ_MASK && code != US_OP_WAIT_FX) || transition_op(code) ||
           (code >= US_OP_FILTER && code <= US_OP_SWAY);
}

// The ops whose draw the media procedure books by the spec's `draws` (all but never; the self-drawn ones apart).
static uint8_t draws_of(uint32_t code) {
    enum { NEVER = 0, OP = 1, CHANGE = 2, END = 3, DEFERRED = 4 };
    switch (code) {
    case US_OP_BG_SET:
    case US_OP_OBJ_SET:
    case US_OP_OBJ_TWEEN:
    case US_OP_OBJ_XFADE:
    case US_OP_OBJ_TRACK:
    case US_OP_OBJ_SCROLL:
    case US_OP_SHAKE:
    case US_OP_SHAKE_STOP:
    case US_OP_XFORM:
    case US_OP_TINT:
    case US_OP_COMMIT_FADE:
    case US_OP_COMMIT_RULE:
    case US_OP_COMMIT_MOVE:
    case US_OP_SWAY:
        return OP;
    case US_OP_OBJ_REMOVE:
        return DEFERRED;
    case US_OP_MOVIE:
        return END;
    default:
        return code >= US_OP_BG_FADE && code <= US_OP_BG_SEQ ? CHANGE
               : code >= US_OP_FILTER && code <= US_OP_RAIN  ? CHANGE
                                                             : NEVER;
    }
}

// ---- the background change's frame sequences (timeline.frames)
// ------------------------------------------------------------

static void frames(us_play_t *p, const us_op_t *op, int64_t now, uint32_t fps) {
    const uint32_t time = op->code == US_OP_BG_FADE   ? op->u.bg_fade.time
                          : op->code == US_OP_BG_RULE ? op->u.bg_rule.time
                                                      : op->u.bg_seq.time;
    us_play_seq_end(p, now + us_play_gate(p, us_play_us(time)));
    if (op->code == US_OP_BG_SEQ) { // it starts before its fixed wait (W3-R60)
        us_play_seq_start(p, fps, now - us_play_gate(p, us_play_us(op->u.bg_seq.lead)));
    }
}

// ---- the sounds and the movie (timeline._se, _music, messages._voice, _movie)
// ---------------------------------------------

static int64_t voice_op(us_play_t *p, const us_op_t *op, int64_t now, int64_t length_us) {
    us_play_ledger_t *s = p->led;
    if (op->code == US_OP_VOICE_PLAY) {
        const uint32_t ch = op->u.voice_play.ch;
        // skip mode and a muted character play no voice, and an earlier line's is not this line's: the channel is
        // cleared (rulings LR-45, LR-74; a voice the player muted is not one to replay at a load)
        if (us_play_voice_silent(p, &op->u.voice_play)) {
            s->voice[ch] = (us_play_sound_t){0};
            return now;
        }
        s->voice[ch] =
            (us_play_sound_t){.start = now, .end = now + length_us, .asset = op->u.voice_play.asset, .on = 1};
        s->voice_next_on = true;
        s->voice_next_ch = ch;
        s->voice_next_end = now + length_us;
        s->voice_next_hold = s->unit_hold; // the time the reading unit's turns had put it behind (ruling LR-94)
        return now;
    }
    const uint32_t ch = op->code == US_OP_VOICE_STOP ? op->u.voice_stop.ch : op->u.voice_wait.ch;
    us_play_sound_t *v = &s->voice[ch];
    if (!v->on) {
        return now;
    }
    v->on = 0;
    if (op->code == US_OP_VOICE_STOP) {
        return now;
    }
    if (s->voice_next_on && s->voice_next_ch == ch) { // VOICE_WAIT clears the voice not yet taken
        s->voice_next_on = false;
    }
    return p->skipping ? now : us_play_max(now, v->end);
}

static int64_t se_op(us_play_t *p, const us_op_t *op, int64_t now, int64_t length_us) {
    us_play_ledger_t *s = p->led;
    if (op->code == US_OP_SE_PLAY) {
        const bool silent = p->skipping && (op->u.se_play.flags & (uint32_t)US_SE_FLAGS_SILENT_IN_SKIP) != 0u;
        if (op->u.se_play.asset != 0u && !silent) {
            s->se[op->u.se_play.ch] = (us_play_sound_t){.end = now + length_us, .asset = op->u.se_play.asset, .on = 1};
        }
        return now;
    }
    if (op->code == US_OP_SE_STOP) {
        s->se[op->u.se_stop.ch].on = 0;
        return now;
    }
    const us_play_sound_t *e = &s->se[op->u.se_wait.ch];
    return e->on && !p->skipping ? us_play_max(now, e->end) : now; // SE_WAIT; skip mode ends it at once
}

static int64_t music_op(us_play_t *p, const us_op_t *op, int64_t now) {
    us_play_ledger_t *s = p->led;
    if (op->code == US_OP_MUS_PLAY) {
        s->music[op->u.mus_play.ch] = op->u.mus_play.asset;
        return now;
    }
    if (op->code != US_OP_MUS_STOP) {
        return now;
    }
    const us_op_mus_stop_t *o = &op->u.mus_stop;
    const bool playing = s->music[o->ch] != 0u;
    s->music[o->ch] = 0;
    if ((o->flags & (uint32_t)US_STOP_FLAGS_WAIT) != 0u) { // skip mode completes the fade at once
        return now + (p->skipping ? 0 : us_play_us(o->fade));
    }
    return playing ? us_play_handoff(p, now, o->hold) : now; // the hand-off to the music monitor (W3-R24)
}

// Without a player (play.c's h_movie hands the movie to play_movie.c when there is one): its header's length.
static int64_t movie_op(us_play_t *p, const us_op_t *op, int64_t now, int64_t length_us) {
    const us_op_movie_t *o = &op->u.movie;
    if (us_play_movie_skipped(p, o)) {
        return now;
    }
    return now + us_play_us(o->lead) + length_us + us_play_us(o->tail);
}

static int64_t mode_op(us_play_t *p, const us_op_mode_t *o, int64_t now) {
    us_play_ledger_t *s = p->led;
    const bool changed = s->modes[o->mode] != o->value;
    s->modes[o->mode] = o->value;
    if (o->mode == US_MODE_STOP_SKIP && o->value != 0u) {
        p->skipping = false; // a pulse: skip mode ends now and the input is flushed
        p->skip_latched = true;
    }
    if (o->mode == US_MODE_SKIP_ALLOWED) {
        p->led->modes_set |= 1u << o->mode;
    }
    return us_play_yields(p, now, changed ? o->hold : 0u);
}

// ---- the op's own part (timeline._MEDIA)
// -----------------------------------------------------------------------------------

static int64_t own_part(us_play_t *p, const us_op_t *op, int64_t now, bool staged, int64_t length_us) {
    if (op->code >= US_OP_MUS_PLAY && op->code <= US_OP_VOICE_WAIT) {
        us_play_sound_op(p, op, now); // the sound's hand-off to the mixer and the clip plan (play_sound.c)
    }
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
    case US_OP_OBJ_XFADE:
    case US_OP_OBJ_REMOVE:
    case US_OP_BG_SET:
    case US_OP_BG_FADE:
    case US_OP_BG_RULE:
    case US_OP_BG_SEQ:
        us_play_shown_op(p, op, now, staged);
        return now;
    case US_OP_COMMIT_NOW:
    case US_OP_COMMIT_FADE:
    case US_OP_COMMIT_RULE:
    case US_OP_COMMIT_MOVE:
        return us_play_commit(p, op, now);
    case US_OP_VOICE_PLAY:
    case US_OP_VOICE_STOP:
    case US_OP_VOICE_WAIT:
        return voice_op(p, op, now, length_us);
    case US_OP_SE_PLAY:
    case US_OP_SE_STOP:
    case US_OP_SE_WAIT:
        return se_op(p, op, now, length_us);
    case US_OP_MUS_PLAY:
    case US_OP_MUS_STOP:
        return music_op(p, op, now);
    case US_OP_MOVIE:
        return movie_op(p, op, now, length_us);
    case US_OP_MODE:
        return mode_op(p, &op->u.mode, now);
    case US_OP_WAIT_FX:
        return us_play_wait_fx(p, op->u.wait_fx.target, op->u.wait_fx.flags, now);
    default:
        return now;
    }
}

// ---- the procedure
// -----------------------------------------------------------------------------------------------------------

// The holds before the op's effects (timeline.media's start): an object's stop, its animation's frees, a transition's
// sweep and lead, a background change's frame sequences. The time the effects start at.
static int64_t holds(us_play_t *p, const us_op_t *op, int64_t now, bool staged, const us_play_facts_t *f) {
    const uint32_t code = (uint32_t)op->code;
    if (!staged) {
        now = us_play_stop_motion(p, op, now);
    }
    if (code == US_OP_OBJ_SET && op->u.obj_set.free != 0u && !staged) { // then its animation's frees (W3-R34)
        const uint8_t obj = (uint8_t)op->u.obj_set.obj;
        now = us_play_free_animations(p, &obj, 1u, op->u.obj_set.free, now);
    } else if (transition_op(code)) { // its snapshot frees the frame sequence first, then its stops and frees
        us_play_seq_end(p, now);
        const uint32_t lead = code == US_OP_COMMIT_FADE   ? op->u.commit_fade.lead
                              : code == US_OP_COMMIT_RULE ? op->u.commit_rule.lead
                                                          : op->u.commit_move.lead;
        now = us_play_sweep(p, op, now) + us_play_gate(p, us_play_us(lead));
    } else if (code == US_OP_BG_FADE || code == US_OP_BG_RULE || code == US_OP_BG_SEQ) {
        frames(p, op, now, f->scene.seq_fps);
    }
    return now;
}

// The scene's change of the op: staged or a transition's snapshot at the op's start; COMMIT_NOW's batch where its wait
// for the running changes ends (play_commit.c); the others where its holds end.
static void scene_change(us_play_t *p, const us_op_t *op, int64_t t0, int64_t at, bool staged,
                         const us_play_facts_t *f) {
    const uint32_t code = (uint32_t)op->code;
    if (!scene_op(code) || code == US_OP_COMMIT_NOW) {
        return;
    }
    const bool gated = us_play_gated(p);
    if (staged || transition_op(code)) {
        us_play_visual_op(p, t0, op, gated, &f->scene);
        if (transition_op(code)) {
            us_play_visual(p, &(us_play_visual_t){.t = t0, .t2 = at, .kind = US_PLAY_V_TSTART});
        }
        return;
    }
    us_play_visual_op(p, at, op, gated, &f->scene);
}

// Whether an op's object or target is one it may name (the decoder admits a layer for any `target` operand; an object
// op takes an object, a shake an object, the window, the background or the scene): the ledger indexes by it.
bool us_play_target_ok(const us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
        return op->u.obj_set.obj < US_LIMIT_OBJECTS;
    case US_OP_OBJ_TWEEN:
        return op->u.obj_tween.obj < US_LIMIT_OBJECTS;
    case US_OP_OBJ_XFADE:
        return op->u.obj_xfade.obj < US_LIMIT_OBJECTS;
    case US_OP_OBJ_REMOVE:
        return op->u.obj_remove.obj < US_LIMIT_OBJECTS;
    case US_OP_OBJ_TRACK:
        return op->u.obj_track.obj < US_LIMIT_OBJECTS;
    case US_OP_OBJ_SCROLL:
        return op->u.obj_scroll.obj < US_LIMIT_OBJECTS;
    case US_OP_OBJ_MASK:
        return op->u.obj_mask.obj < US_LIMIT_OBJECTS;
    case US_OP_SWAY:
        return op->u.sway.obj < US_LIMIT_OBJECTS;
    case US_OP_SHAKE:
    case US_OP_SHAKE_STOP: {
        const uint32_t t = op->code == US_OP_SHAKE ? op->u.shake.target : op->u.shake_stop.target;
        return t < US_LIMIT_OBJECTS || t == US_TARGET_WINDOW || t == US_TARGET_BACKGROUND || t == US_TARGET_SCENE;
    }
    case US_OP_XFORM:
        return op->u.xform.target == US_TARGET_BACKGROUND || op->u.xform.target == US_TARGET_SCENE;
    case US_OP_TINT:
        return op->u.tint.target == US_TARGET_BACKGROUND || op->u.tint.target == US_TARGET_SCENE;
    default:
        return true;
    }
}

bool us_play_scene_op(uint32_t code) {
    return scene_op(code);
}

int64_t us_play_media(us_play_t *p, const us_op_t *op, int64_t t0, const us_play_facts_t *f) {
    us_play_ledger_t *s = p->led;
    const uint32_t code = (uint32_t)op->code;
    const bool staged = staged_op(op);
    us_play_committed(p, op, staged);
    int64_t now = holds(p, op, t0, staged, f);
    const int64_t held = us_play_held_lead(p, op, now); // a removal's fade after its lead, on a shown layer (W3-R61)
    now = held == US_PLAY_NONE ? now : held;
    const bool acted = us_play_effects_start(p, op, now, staged, f->track_ms);
    scene_change(p, op, t0, now, staged, f);
    const bool empty = code == US_OP_OBJ_REMOVE && !us_play_obj_shown(p, op->u.obj_remove.obj);
    int64_t end = own_part(p, op, now, staged, f->length_us);
    if (us_play_held_op(code) && held != US_PLAY_NONE) {
        end = us_play_held_end(p, op, held); // a held removal is its own wait: its fade, then its tail
    }
    const uint8_t draws = draws_of(code);
    const bool deferred = draws == 4u && (op->u.obj_remove.free != 0u || empty);
    if (!staged && draws != 0u && acted && !deferred) { // what is shown changes (the original presents it)
        s->drawn = us_play_max(s->drawn, draws == 3u ? end : now);
    }
    if (code == US_OP_OBJ_SET && op->u.obj_set.start != 0u && !staged) { // its flipbook's start (W3-R34)
        end = us_play_start_animation(p, op->u.obj_set.obj, f->flip_us, f->flip_frames, end);
    }
    return end;
}
