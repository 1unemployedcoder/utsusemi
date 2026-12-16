// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The reading session's internals shared by play's sources: the virtual clock's grid arithmetic, the ledger of the
// waits (what each op started and when it ends, the running effects' present requests, the original's own threads),
// the deferred visual changes, and the handlers' entry points (script.md sections 5-9; analysis note A-16). Times are
// signed microseconds of the session's virtual clock (US_PLAY_ENDLESS: an effect that ends at no fixed time).

#ifndef US_PLAY_INT_H
#define US_PLAY_INT_H

#include <stdbool.h>
#include <stdint.h>

#include "play/play.h"
#include "save/save.h"

// What an op's residency stall waits for (us_play_op_t m): a picture, a sound's or movie's header, a small asset, a
// clip's load (play_sound.c).
enum { US_PLAY_STALL_PICTURE = 0, US_PLAY_STALL_HEAD = 1, US_PLAY_STALL_SMALL = 2, US_PLAY_STALL_CLIP = 3 };

// An effect that runs until an op ends it (a shake without a count, a sway, a looping track).
#define US_PLAY_ENDLESS ((int64_t)-1)
// An absent optional time.
#define US_PLAY_NONE INT64_MIN
// The top of the `level` type: full opacity or strength.
#define US_PLAY_FULL 256
// The eased factor's unit (analysis note A-8 section 3.5).
#define US_PLAY_F_ONE 65536

// The properties of an object in the ledger: tween_props' five, its picture, its shake or sway.
#define US_PLAY_P_X       0u
#define US_PLAY_P_Y       1u
#define US_PLAY_P_SCALE   2u
#define US_PLAY_P_ANGLE   3u
#define US_PLAY_P_OPACITY 4u
#define US_PLAY_P_PICTURE 5u
#define US_PLAY_P_SHAKE   6u
#define US_PLAY_OBJ_PROPS 7u

// The layer targets (spec/bytecode.toml enums target) by index, and the properties of a layer: its own change (a
// background change, a transition, the quake, an effect layer's fade), its shake, its darkness and its transform.
#define US_PLAY_L_BACKGROUND 0u
#define US_PLAY_L_SCENE      1u
#define US_PLAY_L_WINDOW     2u
#define US_PLAY_L_SCREEN     3u
#define US_PLAY_L_FILTER     4u // ... US_PLAY_L_RAIN: the effect layers in target order
#define US_PLAY_L_BLUR       5u
#define US_PLAY_L_MAGNIFY    6u
#define US_PLAY_L_DIFFUSION  7u
#define US_PLAY_L_PARTICLES  8u
#define US_PLAY_L_RAIN       9u
#define US_PLAY_LAYERS       10u
#define US_PLAY_LP_OWN       0u
#define US_PLAY_LP_SHAKE     1u
#define US_PLAY_LP_TINT      2u
#define US_PLAY_LP_XFORM     3u
#define US_PLAY_LAYER_PROPS  4u
// Every (target, property) of the ledger.
#define US_PLAY_KEYS     (US_LIMIT_OBJECTS * US_PLAY_OBJ_PROPS + US_PLAY_LAYERS * US_PLAY_LAYER_PROPS)
#define US_PLAY_RQ_WORDS ((US_PLAY_KEYS + 31u) / 32u) // the presents rule's index of keys, a bit each
// The targets with a shake's tick grid: the objects and the layers.
#define US_PLAY_TARGETS (US_LIMIT_OBJECTS + US_PLAY_LAYERS)

// A running effect's requester kind (analysis note A-16): an integer level that requests where it changes, a change
// that requests every pass from its first step through its end step, a shake's ticks.
enum { US_PLAY_RQ_STEPS = 1, US_PLAY_RQ_EVERY = 2, US_PLAY_RQ_TICKS = 3 };

// A requester: its kind, start and natural end, for STEPS its level change in the original's units, its curve and
// its time in ms; whether it is a commit's change and whether its runner presents in the pass after its end step.
typedef struct us_play_rq_t {
    int64_t start;
    int64_t natural;
    int32_t delta;
    uint32_t total;
    uint8_t kind;
    uint8_t curve;
    uint8_t staged;
    uint8_t after;
} us_play_rq_t;

// One (target, property) of the ledger: the effect's end with a commit's busy tail (`effect`), the change's own end
// (`end`), its requester and the time a wait took its steps up to (`taken`, US_PLAY_NONE: none).
typedef struct us_play_fx_t {
    int64_t effect;
    int64_t end;
    int64_t taken;
    us_play_rq_t rq;
    uint8_t on;
    uint8_t has_rq;
    uint8_t pad[6];
} us_play_fx_t;

// A change a staged op leaves for its commit.
typedef struct us_play_staged_t {
    int64_t dur;
    us_play_rq_t rq;
    uint16_t key;
    uint8_t has_rq;
    uint8_t set; // an OBJ_SET's (a transition's clear keeps it)
    uint8_t pad[4];
} us_play_staged_t;

// A staged object op's effect on the committed scene: the object, whether it shows a picture after, OBJ_SET's key.
typedef struct us_play_pending_t {
    uint32_t key;
    uint32_t asset; // OBJ_SET's picture (0: none)
    uint8_t obj;
    uint8_t shows;
    uint8_t set; // an OBJ_SET
    uint8_t pad;
} us_play_pending_t;

// A shake's ticks on the motion manager's grid: the first and the spacing (us).
typedef struct us_play_ticks_t {
    int64_t first;
    int64_t step;
} us_play_ticks_t;

// The animation queue's message kinds.
enum { US_PLAY_Q_FREE = 0, US_PLAY_Q_START = 1 };
// The animation queue's entries (play_clock.c queue_push): a free of each object, the one start the script holds on,
// a free of its object after it, and the two entries that can lead a run of frees that free nothing (at the queue's
// head and after the start) at most, however many messages they stand for.
#define US_PLAY_QUEUE   128u
#define US_PLAY_SEQS    8u
#define US_PLAY_STAGED  (US_LIMIT_STAGED_BATCH * (US_PLAY_OBJ_PROPS - 1u)) // an OBJ_SET's six changes per staged op
#define US_PLAY_VISUALS 32u

// An entry of the animation queue: its message, and with it the frees after it that free nothing (`count` the messages
// it stands for, each taking a pass: play_clock.c queue_push).
typedef struct us_play_msg_t {
    int64_t interval;
    uint32_t count;
    uint8_t kind;
    uint8_t obj;
    uint8_t pad[2];
} us_play_msg_t;

// A removal's record (OBJ_REMOVE with `free`).
typedef struct us_play_removal_t {
    int64_t fade_end;
    uint8_t on;
    uint8_t taken;
    uint8_t posted;
    uint8_t pad[5];
} us_play_removal_t;

// A running flipbook: the pass that started it and its pattern interval.
typedef struct us_play_anim_t {
    int64_t start;
    int64_t interval;
    uint8_t on;
    uint8_t pad[7];
} us_play_anim_t;

// A background frame sequence: its anchor, rate and end (US_PLAY_ENDLESS while it runs).
typedef struct us_play_seq_t {
    int64_t anchor;
    int64_t until;
    uint32_t fps;
    uint32_t pad;
} us_play_seq_t;

// A sound with its start and end (voices, sound effects).
typedef struct us_play_sound_t {
    int64_t start;
    int64_t end;
    uint32_t asset;
    uint8_t on;
    uint8_t pad[3];
} us_play_sound_t;

// The ledger: the session's state of the waits (script.md sections 5-7), the converter's `ir.timeline` session.
typedef struct us_play_ledger_t {
    us_play_fx_t fx[US_PLAY_KEYS];
    // the keys whose requester may run, a bit each (every key with has_rq set; a bit whose has_rq was cleared is
    // cleared at the presents rule's next look): what the presents rule looks at (lane HWRUN3)
    uint32_t rq_keys[US_PLAY_RQ_WORDS];
    us_play_staged_t staged[US_PLAY_STAGED];
    us_play_pending_t pending[US_LIMIT_STAGED_BATCH];
    us_play_ticks_t shakes[US_PLAY_TARGETS];
    int64_t moved[US_LIMIT_OBJECTS];
    int64_t presented[US_PLAY_LAYERS];
    int32_t opacity[US_LIMIT_OBJECTS]; // the levels the requesters start from
    int32_t level[US_PLAY_LAYERS];
    uint32_t keys[US_LIMIT_OBJECTS]; // sort keys in the committed scene
    uint64_t shown;                  // objects that show a picture (bit per object)
    uint64_t committed;
    uint64_t idle;
    uint64_t scrolls;
    uint64_t has_opacity;
    uint32_t layers; // shown layers (bit per layer index)
    uint32_t staged_count;
    uint32_t pending_count;
    bool bg_shown;
    // the clock of the presents rule
    int64_t drawn;
    int64_t stepped;
    int64_t threads_at;
    int64_t quake_start;
    int64_t quake_end;
    bool quake;
    bool quake_held;
    // the original's threads
    us_play_msg_t queue[US_PLAY_QUEUE]; // a ring of entries from queue_head
    uint32_t queue_head;
    uint32_t queue_entries;
    uint32_t queue_count; // the messages the entries stand for
    bool freeing;
    uint64_t started;
    us_play_anim_t anim[US_LIMIT_OBJECTS];
    us_play_removal_t removal[US_LIMIT_OBJECTS];
    uint8_t rem_order[US_LIMIT_OBJECTS]; // the objects with a record, in the order the records were made
    uint32_t rem_count;
    bool rain;
    int64_t rain_start;
    int64_t rain_interval;
    int64_t rain_until;
    us_play_seq_t seq[US_PLAY_SEQS];
    uint32_t seqs;
    uint32_t modes_set; // a bit per mode a MODE op has set (skip, save and load are allowed until one forbids them)
    // sounds
    us_play_sound_t voice[US_LIMIT_VOICE_CHANNELS];
    us_play_sound_t se[US_LIMIT_SE_CHANNELS];
    uint32_t music[US_LIMIT_MUSIC_CHANNELS]; // the asset playing, 0 none
    bool voice_next_on;
    uint32_t voice_next_ch;
    int64_t voice_next_end;
    int64_t carried; // US_PLAY_NONE: none
    int64_t timer;
    // the window and the text
    bool window;
    bool faded;
    bool joined;
    bool fed;
    uint32_t style;
    uint32_t bar;
    bool has_page;
    uint32_t page;
    uint32_t revealed;
    // the reading unit (ruling LR-94): the time its turns' shares put it behind so far, to come out of its auto wait
    // (not the time the pages' own holds added, ruling LR-98), and the typing nodes it typed since its last turn on the
    // page shown
    int64_t unit_hold;
    uint32_t unit_typed;
    int64_t voice_next_hold; // the unit's hold when the voice the next text takes was played
    int64_t carried_hold;    // ... and when the voice carried was
    // modes and the scene's typing overrides
    uint32_t modes[US_MODE_CHOICE_FADES_WINDOW + 1u];
    int32_t speed;       // TEXT_SPEED without an auto-wait setting, -1 none
    int32_t scene_speed; // with its own, -1 none
    uint32_t scene_wait;
} us_play_ledger_t;

// A deferred visual change: what the session shows changes at a virtual time the op's procedure reaches later
// than its own start (the original's threads, an op held by its stop's or frees' passes, a window's fade).
enum {
    US_PLAY_V_OP = 1,     // us_scene_apply(op) at t
    US_PLAY_V_FREE = 2,   // a removal frees its object
    US_PLAY_V_FLIP = 3,   // a flipbook starts
    US_PLAY_V_WINDOW = 4, // the window shown or hidden, style
    US_PLAY_V_WFADE = 5,  // the window's level fades
    US_PLAY_V_CLEAR = 6,  // the page cleared
    US_PLAY_V_FEED = 7,   // a form feed
    US_PLAY_V_TSTART = 8, // a transition's tween starts at t2 (after its frees' passes and its lead)
    US_PLAY_V_PAGE = 9,   // the window shows page a of the running unit
};
typedef struct us_play_visual_t {
    int64_t t;
    int64_t t2;
    us_op_t op;
    us_scene_facts_t facts;
    uint32_t a;
    uint32_t b;
    uint32_t c;
    uint8_t kind;
    uint8_t gated;
    uint8_t pad[6];
} us_play_visual_t;

// What an op's procedure needs beside the ledger: the asset facts its residency stage found.
typedef struct us_play_facts_t {
    us_scene_facts_t scene;
    int64_t length_us; // a sound's or movie's length
    int64_t track_ms;  // OBJ_TRACK's length (US_PLAY_NONE: looping)
    int64_t flip_us;   // OBJ_SET start's flipbook interval
    uint32_t flip_frames;
    uint32_t pad;
} us_play_facts_t;

// ---- the grid (script.md section 5): the VM's arithmetic on the session's grid (us_vm_grid_*) ------------------

int64_t us_play_time(const us_play_t *p, int64_t k);
int64_t us_play_frame(const us_play_t *p, int64_t t);
int64_t us_play_at(const us_play_t *p, int64_t t);
int64_t us_play_yields(const us_play_t *p, int64_t t, uint32_t n);
int64_t us_play_polled(const us_play_t *p, int64_t t, int64_t cond);
int64_t us_play_max(int64_t a, int64_t b);
int64_t us_play_floordiv(int64_t a, int64_t b);
int64_t us_play_engine_ms(int64_t t);
int64_t us_play_us(int64_t ms);
// The engine ms worked out since boot (us_play_engine_ms: a 64-bit division, a library call on the PSP), for tests
// (test_play_commit.c: the presents rule's pass works each out once; lane HWRUN3). Main.
uint32_t us_play_engine_ms_calls(void);

// ---- the ledger ---------------------------------------------------------------------------------------------------

uint32_t us_play_key(uint32_t target, uint32_t prop);
uint32_t us_play_key_target(uint32_t key);
// A target's record in the per-target tables (the ticks of shakes): an object's index, a layer's after the objects'.
uint32_t us_play_target_index(uint32_t target);
uint32_t us_play_layer(uint32_t target);
bool us_play_is_object(uint32_t target);
bool us_play_gated(const us_play_t *p);
int64_t us_play_gate(const us_play_t *p, int64_t t);
void us_play_fx_start(us_play_t *p, uint32_t key, int64_t at, int64_t dur, int64_t own, const us_play_rq_t *rq);
int64_t us_play_value(const us_play_t *p, uint32_t val);

// ---- the presents rule and the original's threads (play_clock.c)
// --------------------------------------------------

// A running effect's requester looked at between the times `lo` and `t` (us) of a pass, with their engine ms (`lo_ms`,
// `t_ms`: worked out once a pass for all its requesters, and only for a requester that steps by the engine's ms), the
// requester's start in engine ms and its last step's engine ms after its start (`stop`, US_PLAY_NONE: endless; both
// worked out once a look, us_play_rq_look): each a 64-bit division on the PSP, where its rules divided again for each
// (lane HWRUN3).
typedef struct us_play_look_t {
    int64_t lo;
    int64_t lo_ms;
    int64_t t;
    int64_t t_ms;
    int64_t start_ms;
    int64_t stop;
} us_play_look_t;
// The requester's start and last step into *k for a look up to its effect's end `end` (a shake's ticks need neither).
void us_play_rq_look(const us_play_rq_t *r, int64_t end, us_play_look_t *k);
// Whether the requester has taken its last step by k->lo (its effect's end `end`).
bool us_play_rq_over(const us_play_rq_t *r, const us_play_look_t *k, int64_t end);
// The present its runner asks in the pass after its end step (US_PLAY_NONE: none), us_play_rq_look done for `end`.
int64_t us_play_after_end_look(const us_play_t *p, const us_play_rq_t *r, const us_play_look_t *k, int64_t end);
// us_play_after_end_look with its own look.
int64_t us_play_after_end(const us_play_t *p, const us_play_rq_t *r, int64_t end);
bool us_play_presents(us_play_t *p, int64_t t);
void us_play_take(us_play_t *p, int64_t t);
int64_t us_play_next_present(us_play_t *p, int64_t t);
int64_t us_play_pass_yield(us_play_t *p, int64_t t);
int64_t us_play_loop_yield(us_play_t *p, int64_t t);
int64_t us_play_handoff(us_play_t *p, int64_t t, uint32_t n);
void us_play_catch_up(us_play_t *p, int64_t t);
int64_t us_play_stop_removal(us_play_t *p, uint32_t obj, int64_t t, uint32_t untaken);
void us_play_removal_add(us_play_t *p, uint32_t obj, int64_t fade_end);
// Frees of the animations of `objs` (`n` objects, `each` frees of each) handed to the animation queue at `t`: one
// hand-off yield, then hand-off yields while one of them runs (OBJ_SET's `free`, the transitions' `frees`); the time
// the script goes on at.
int64_t us_play_free_animations(us_play_t *p, const uint8_t *objs, uint32_t n, uint32_t each, int64_t t);
int64_t us_play_start_animation(us_play_t *p, uint32_t obj, int64_t interval, uint32_t frames, int64_t t);
void us_play_seq_start(us_play_t *p, uint32_t fps, int64_t t);
void us_play_seq_end(us_play_t *p, int64_t t);
bool us_play_passes(us_play_t *p, int64_t t);
// Marks key `k` in the presents rule's index (us_play_ledger_t rq_keys): its requester may run.
static inline void us_play_rq_mark(us_play_ledger_t *s, uint32_t k) {
    s->rq_keys[k / 32u] |= 1u << (k % 32u);
}
// The effects' entries the presents rule has looked at since boot (test_play.c: a pass looks at those whose requester
// may run, not at every key; lane HWRUN3). Main.
uint32_t us_play_rq_looked(void);

// ---- effects and commits (play_fx.c, play_commit.c)
// ---------------------------------------------------------------

bool us_play_presents_op(uint32_t code);
bool us_play_held_op(uint32_t code);
bool us_play_effects_start(us_play_t *p, const us_op_t *op, int64_t now, bool staged, int64_t track_ms);
int64_t us_play_stop_motion(us_play_t *p, const us_op_t *op, int64_t now);
void us_play_consumed(us_play_t *p, uint32_t key, int64_t end);
// A wait on `target` that a click or skip mode ends at `t` (WAIT_FX's, a waiting COMMIT_NOW's for each of its
// objects): the changes it waits for end there, but a shake (it runs on) and an endless change.
void us_play_wait_end(us_play_t *p, uint32_t target, int64_t t);
// The vblank at or after `t` no sooner than which a wait on `target` ends: its layers' end states' presents, the first
// vblank after the op that started each layer fade or filter (WAIT_FX's doc, ruling W3-R34).
int64_t us_play_wait_shown(const us_play_t *p, uint32_t target, int64_t t);
int64_t us_play_held_lead(us_play_t *p, const us_op_t *op, int64_t now);
int64_t us_play_held_end(us_play_t *p, const us_op_t *op, int64_t at);
void us_play_shown_op(us_play_t *p, const us_op_t *op, int64_t now, bool staged);
bool us_play_obj_shown(const us_play_t *p, uint32_t obj);
uint32_t us_play_shake_key(uint32_t target);
bool us_play_is_shake_key(uint32_t key);
void us_play_committed(us_play_t *p, const us_op_t *op, bool staged);
int64_t us_play_sweep(us_play_t *p, const us_op_t *op, int64_t now);
int64_t us_play_commit(us_play_t *p, const us_op_t *op, int64_t now);
bool us_play_commit_click(us_play_t *p, int64_t t);
int64_t us_play_media(us_play_t *p, const us_op_t *op, int64_t t0, const us_play_facts_t *f);
bool us_play_scene_op(uint32_t code);
bool us_play_target_ok(const us_op_t *op);

// ---- the requesters (play_rq.c)
// ------------------------------------------------------------------------------------

bool us_play_rq_of(const us_play_t *p, const us_op_t *op, uint32_t key, us_play_rq_t *out);
void us_play_rq_track(us_play_t *p, const us_op_t *op, uint32_t target);
// Whether the requester steps and requests a present after k->lo up to k->t (us_play_rq_look done for `end`).
bool us_play_rq_requested(const us_play_t *p, const us_play_rq_t *r, const us_play_look_t *k, int64_t end);
// The first time after k->t at which the requester of `key` requests a present (US_PLAY_NONE: none; us_play_rq_look
// done for `end`).
int64_t us_play_rq_next(const us_play_t *p, const us_play_rq_t *r, const us_play_look_t *k, uint32_t key, int64_t end);
// us_play_rq_next after `t` with its own look.
int64_t us_play_rq_next_at(const us_play_t *p, const us_play_rq_t *r, uint32_t key, int64_t t, int64_t end);

// ---- deferred visuals and the op's procedure (play.c) -------------------------------------------------------------

void us_play_visual(us_play_t *p, const us_play_visual_t *v);
void us_play_visual_op(us_play_t *p, int64_t t, const us_op_t *op, bool gated, const us_scene_facts_t *facts);
void us_play_visuals_flush(us_play_t *p, int64_t t);
bool us_play_until(us_play_t *p, int64_t t);

// ---- the reading unit (play_unit.c, ruling LR-94)
// ---------------------------------------------------------------------------------

// The reading unit ahead of the MSG running: from the op after it on the straight path (an unconditional JUMP
// followed), the typing nodes the unit still types on a page a turn will end or on the page it ends on (*rest), up to
// and with the next MSG with wait, and that MSG's auto_bytes; false where a player's wait, the end or a flow the scan
// cannot follow comes first. `pending`: the nodes the running MSG types on its last page, which a page break before
// any turn drops.
bool us_play_unit_ahead(const us_play_t *p, uint32_t pending, uint32_t *rest, uint32_t *auto_bytes);
// The reading unit ends (its auto wait, skip mode, the player's wait): nothing held, nothing typed.
void us_play_unit_end(us_play_t *p);

// ---- residency (play_assets.c)
// ---------------------------------------------------------------------------------------

US_MUST_CHECK us_err_t us_play_assets_init(us_play_t *p, us_mem_arena_t *arena);
US_MUST_CHECK us_err_t us_play_assets_step(us_play_t *p);
US_MUST_CHECK us_err_t us_play_facts(us_play_t *p, const us_op_t *op, us_play_facts_t *f, bool *ready);
US_MUST_CHECK us_err_t us_play_need_small(us_play_t *p, uint32_t asset, const uint8_t **out, uint32_t *bytes,
                                          bool *ready);
// PRELOAD_FOR (spec/bytecode.toml): unit block `asset` read ahead for the level the running one enters by its CALL of
// `unit` (us_play_block_ahead). Errors: us_play_block_ahead's.
US_MUST_CHECK us_err_t us_play_preload_for(us_play_t *p, const us_op_preload_for_t *o, int64_t now);
US_MUST_CHECK us_err_t us_play_preload(us_play_t *p, const us_op_preload_t *o, int64_t now);
US_MUST_CHECK us_err_t us_play_backlog_add(us_play_t *p, uint32_t page);

// ---- the session's sounds (play_sound.c) ----------------------------------------------------------------------------

US_MUST_CHECK us_err_t us_play_sound_init(us_play_t *p, us_mem_arena_t *arena);
void us_play_sound_session(us_play_t *p);
bool us_play_sound_is_clip(uint32_t asset);
void us_play_sound_preload(us_play_t *p, uint32_t asset, bool release, int64_t now, uint64_t deadline_us);
US_MUST_CHECK us_err_t us_play_sound_facts(us_play_t *p, const us_op_t *op, us_play_facts_t *f, bool *ready);
bool us_play_sound_ready(const us_play_t *p);
bool us_play_sound_reply(us_play_t *p, uint32_t tag, bool cancelled);
US_MUST_CHECK us_err_t us_play_sound_step(us_play_t *p);
void us_play_sound_op(us_play_t *p, const us_op_t *op, int64_t now);
void us_play_sound_done(us_play_t *p, const us_op_t *op, int64_t end);
void us_play_sound_restore(us_play_t *p);

// ---- saves (play_save.c, play_ledger.c, play_seen.c) ---------------------------------------------------------------

// A load prepare's stages (us_play_capture_t prep): none; reading the record's blocks and looking its keys up; reading
// the running session's blocks back after a refusal.
enum { US_PLAY_PREP_NONE = 0, US_PLAY_PREP_READ = 1, US_PLAY_PREP_BACK = 2 };

void us_play_ledger_start(us_play_ledger_t *s);
bool us_play_presents_peek(us_play_t *p, int64_t t);
bool us_play_mode_allows(const us_play_t *p, uint32_t mode);
void us_play_capture(us_play_t *p);
void us_play_capture_init(us_play_t *p, uint8_t *buf);
// The system save's state changed (a seen movie; the VM's gflags, gworks and seen bits after a step: LR-52): save's
// autosave schedule learns of it, once the sections are registered.
void us_play_system_dirty(us_play_t *p);
// A CHOICE's start: the last choice taken from its capture (none when it has none).
void us_play_last_choice(us_play_t *p);
US_MUST_CHECK us_err_t us_play_resume_step(us_play_t *p);
US_MUST_CHECK us_err_t us_play_ledger_save(us_play_t *p, us_serial_t *w, const us_scene_keys_t *keys);
US_MUST_CHECK us_err_t us_play_ledger_load(us_play_t *p, us_serial_t *r, const us_scene_keys_t *keys, bool apply);
US_MUST_CHECK us_err_t us_play_seen_init(us_play_t *p, us_mem_arena_t *arena);
US_MUST_CHECK us_err_t us_play_seen_write(us_play_t *p, us_serial_t *w);
US_MUST_CHECK us_err_t us_play_seen_read(us_play_t *p, us_serial_t *r, bool apply);
bool us_play_small_asset(const us_play_t *p, const uint8_t *bytes, uint32_t *asset);
// The loader's replies to play's reads (a load prepare's block landing too).
void us_play_replies(us_play_t *p);
// Posts a load prepare's read of unit `unit`'s block into `dst`; false when the loader's ring is full (again next
// frame) or the pack lacks it (fatal: `failed`).
bool us_play_prepare_post(us_play_t *p, uint32_t unit, us_dma_buf_t dst);
// Posts the read of unit `unit`'s block into `dst` with reply tag `tag` (as us_play_prepare_post).
bool us_play_block_post(us_play_t *p, uint32_t unit, us_dma_buf_t dst, uint32_t tag);
// Posts a loaded backlog's block read (as us_play_prepare_post; the reply clears bl.reading).
bool us_play_log_post(us_play_t *p, uint32_t unit, us_dma_buf_t dst);
// Reads unit `unit`'s block into the VM's slot again, as a stall's read did. Errors: us_vm_block_slot's.
US_MUST_CHECK us_err_t us_play_block_reread(us_play_t *p, uint32_t unit);
// A PRELOAD's read of unit `unit`'s block ahead for the running level (us_vm_prefetch; with `next` not US_VM_NONE, a
// PRELOAD_FOR's for the level its CALL of `next` enters: us_vm_prefetch_for), loader class `cls`, due at `deadline_us`;
// a read the loader's ring cannot take is given up (its CALL reads it then). Errors: us_vm_prefetch's,
// us_pack_locate's.
US_MUST_CHECK us_err_t us_play_block_ahead(us_play_t *p, uint32_t unit, uint32_t next, us_loader_class_t cls,
                                           uint64_t deadline_us);
// The game record's backlog section (formats.toml [save.game] backlog; play_backlog.c).
void us_play_backlog_write(us_serial_t *w, void *ctx);
US_MUST_CHECK us_err_t us_play_backlog_read(us_serial_t *r, bool apply, void *ctx);
// The game record's load prepare (save.h us_save_prepare_t; play_load.c).
US_MUST_CHECK us_err_t us_play_prepare(const us_save_sections_t *sections, bool *done, void *ctx);
// The asset id of key `key` in the call stack's blocks (a held load prepare's while it looks keys up); false when
// none keys it (scene's us_scene_keys_t asset_id).
bool us_play_asset_id(void *ctx, uint64_t key, uint32_t *asset);
// The scene's keys for a prepare's lookups: ids from keys in the prepared blocks, tracks not read.
us_scene_keys_t us_play_keys_lookup(us_play_t *p);
// The unit blocks' key tables the key lookups have parsed since boot, for tests (test_play_commit.c: a lookup parses
// each level's table once, wherever its key sits in it; lane HWRUN3: the capture at each message's start parsed it
// again for each key it scanned). Main.
uint32_t us_play_key_parses(void);
// Looks the info section's SAVE_INFO keys up in a held prepare's stack: US_E_SAVE_REVISION for one whose unit is on
// it without its site.
US_MUST_CHECK us_err_t us_play_info_lookup(us_play_t *p, us_serial_t *r);
// Looks the audio section's asset keys up in a held prepare's stack: US_E_SAVE_REVISION for one none keys,
// US_E_SAVE_CORRUPT for bytes that are not the section.
US_MUST_CHECK us_err_t us_play_audio_keys(us_play_t *p, us_serial_t *r);
const uint8_t *us_play_small_bytes(us_play_t *p, uint32_t asset, uint32_t *bytes);
void us_play_small_unpin(us_play_t *p);

// ---- the handlers ---------------------------------------------------------------------------------------------------

US_MUST_CHECK us_err_t us_play_h_choice(void *ctx, const us_op_t *op);
US_MUST_CHECK us_err_t us_play_h_movie(us_play_t *p, const us_op_t *op);
void us_play_movie_poll(us_play_t *p);
bool us_play_movie_seen(const us_play_t *p, uint32_t asset);
bool us_play_movie_skipped(const us_play_t *p, const us_op_movie_t *o);
// Before the step's ops: a CHOICE or MENU waiting for the player takes ui's answer (choice_take), which ends the wait
// at the step's vblank.
void us_play_choice_wake(us_play_t *p);
US_MUST_CHECK us_err_t us_play_h_msg(void *ctx, const us_op_t *op);
// The player's input at vblank `v` reaching a MSG (play_msg.c): its typing completes at its next poll, or its auto
// advance's wait or an auto page turn's ends at `v`; false when the MSG stands in none of these (the caller wakes it).
bool us_play_msg_confirm(us_play_t *p, int64_t v);
// Auto mode switched (the player's toggle) while a MSG waits: a wait for the player becomes the auto advance's wait
// (or the auto page turn's) its typing's end would have had, ending at once where that has passed; the auto wait
// becomes the wait for the player again (script.md section 6).
void us_play_msg_mode(us_play_t *p);
// Whether skip mode acts as the player's input on the MSG now (its typing or one of its waits; analysis note A-15
// section 3.3): skip-read stops at a line not seen instead (skip mode off until the key is pressed anew).
bool us_play_msg_skip(us_play_t *p);
// The virtual time until which the MSG's wait holds the session where it stands (us_play_still): its auto advance's
// earliest return (its cursor's first picture, or the earliest that picture can come, plus the auto delay; the return
// once found), an auto page turn's time, INT64_MAX while it waits for the player's confirm; US_PLAY_NONE while it
// types, turns a page or ends, or when no MSG runs.
int64_t us_play_msg_held_until(const us_play_t *p);
// The auto advance's polls a waiting message has evaluated since boot, each a pass of the threads (test_play_msg.c:
// a step evaluates only those due by its vblank, not the whole wait's; lane CPUFRAME). Main.
uint32_t us_play_advance_polls(void);
int64_t us_play_text_op(us_play_t *p, const us_op_t *op, int64_t now);
int64_t us_play_wait_fx(us_play_t *p, uint32_t target, uint32_t flags, int64_t now);
int64_t us_play_form_feed(us_play_t *p, int64_t t, bool handoff);
int64_t us_play_layer_fade(us_play_t *p, int64_t t, int64_t fade);
int64_t us_play_window_fade(us_play_t *p, int64_t now, uint32_t lead, int64_t fade, uint32_t tail, bool clears);
void us_play_take_voice(us_play_t *p);
void us_play_logged(us_play_t *p);
us_script_speed_t us_play_speed(const us_play_t *p);
int64_t us_play_page_break(us_play_t *p, int64_t now);
int64_t us_play_window_op(us_play_t *p, const us_op_t *op, int64_t now);
int64_t us_play_timer_op(us_play_t *p, const us_op_t *op, int64_t now);
int64_t us_play_choice_open(us_play_t *p, const us_op_choice_t *o, int64_t now);
int64_t us_play_choice_close(us_play_t *p, const us_op_choice_t *o, int64_t t);
// One of a CHOICE's three fades (the message window's, the options window's in and out), `ms` long: zero while the
// config's screen effects switch is off (the op's doc: that switch alone zeroes them; skip mode holds them).
int64_t us_play_choice_fade(const us_play_t *p, int64_t ms);
// The running unit's text sections and the scene's view of its tables (us_scene_unit), read again when the VM runs
// another block (the step reads them around its run; a CHOICE that is the first op of a block it has just entered reads
// them at its start). Errors: us_text_block's and us_scene_unit's (US_E_VM_BAD_HEADER).
US_MUST_CHECK us_err_t us_play_block_sections(us_play_t *p);
// Whether VOICE_PLAY `o` sounds nothing: skip mode, or the config mutes its character (the voice_muted hook).
bool us_play_voice_silent(const us_play_t *p, const us_op_voice_play_t *o);

#endif // US_PLAY_INT_H
