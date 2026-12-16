// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: formats.toml [asset.clip] (the header, then the VAG blocks) and [asset.stream] (its loop).
// Check 3 item 7 (check3.md): by ear and by eye, the owner's answers on real content of the converted package, each
// question asked by ask.c (its sample's page, its answer page, replays). Where two versions are compared they play as
// the first and the second in a random order, unblinded in the results. Everything the questions read from the
// package is found before the first one, behind a page of its own, so an answered page never stays on screen while the
// program works. The item starts the mixer on a fresh snd itself and places every background as the runtime does (its
// facts), so it gives the same samples alone or after other items; each sound sample's output RMS and each picture's
// cover of its place on screen are measured (sense.c). (a) needs MP3 renderings of the voices (not in the package); (b)
// the loop seam of a looping music stream (the engine's loop path: Stage 0's rawloop question), the mix of two streams
// and two clips (mp3libloop: the engine does not use the MP3 library); (c) a clip's fade-in in the mixer's per-grain
// steps against the SAS envelope's attack (the mixer parked, the SAS run grain by grain from this thread), and four
// looping clips lowered at once; (d) a rule transition's soft edge with the package's grey mask; (e) the save icon in
// the save list (cancelled); (f) diffusion: option A, B and A at half level, and the warp's cells at 8, 12 and 16
// pixels (ruling LR-41). In smoke mode the samples run short and no answer is waited for (seed.txt may give one),
// unless pad.txt scripts the presses; the save list needs the owner's own buttons and is skipped there.

#include "item7.h"

#include <stdio.h>
#include <string.h>

#include "audio/audio.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "pack/pack.h"
#include "pad/pad.h"
#include "save/save.h"
#include "snd/snd.h"
#include "sys/sys.h"

#define W         US_VRAM_SCREEN_W
#define H         US_VRAM_SCREEN_H
#define STRIDE    US_VRAM_STRIDE_PX
#define FULL      256u
#define NO_LOOP   0xFFFFFFFFu
#define CLIPS     4u
#define ATTACK_MS 1500u
#define SEAM_S    3u // the loop seam this many seconds after the play starts

// The answers: 0 clean / no difference / fine / the first choice; 1 an artefact / the second choice; 2 the third.
enum { A_CLEAN = 0, A_ARTEFACT = 1, A_THIRD = 2 };

static struct {
    uint32_t seed;
    us_audio_sound_t clip[CLIPS]; // looping clips of the package, loaded once
    uint32_t clips;
    us_audio_sound_t stream; // a looping music stream
    us_asset_stream_t stream_head;
    bool found;          // the sounds and pictures were looked for
    bool first_envelope; // the fade-in's blind order: the SAS attack plays first
    uint32_t branch_bits;
    uint32_t unanswered;
} s;

uint32_t hw_item7_ask(const hw_question_t *q) {
    const uint32_t a = hw_ask(q);
    s.unanswered += a == HW_UNANSWERED ? 1u : 0u;
    return a;
}

static const hw_option_t k_seam[] = {{US_PAD_CONFIRM, A_CLEAN, "it went on smoothly"},
                                     {US_PAD_CANCEL, A_ARTEFACT, "click, gap or jolt"}};
static const hw_option_t k_mix[] = {{US_PAD_CONFIRM, A_CLEAN, "clean"},
                                    {US_PAD_CANCEL, A_ARTEFACT, "crackle, buzz, harsh"}};
// the fade-in's answer: 0 no difference, 1 the first smoother, 2 the second smoother
static const hw_option_t k_fade[] = {
    {US_PAD_LEFT, 1u, "1st was smoother"}, {US_PAD_RIGHT, 2u, "2nd was smoother"}, {US_PAD_UP, 0u, "no difference"}};
static const hw_option_t k_drop[] = {{US_PAD_CONFIRM, A_CLEAN, "just quieter"},
                                     {US_PAD_CANCEL, A_ARTEFACT, "a click or pop"}};

// ---- finding the package's sounds and pictures, before the first question ----------------------------------

// Loads a looping clip of class `cls` (its blocks after the 32-byte header) into the mixer's loop pool.
static bool load_clip(uint32_t id, us_audio_sound_t *out) {
    us_dma_buf_t head = hw_take(US_FORMATS_META_SECTOR);
    us_asset_clip_t h;
    if (hw_pkg_meta(id) == 0u || !hw_pkg_read(id, 0, &head, sizeof h)) {
        return false;
    }
    us_asset_clip_read(head.ptr, &h);
    const uint32_t bytes = h.blocks * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES;
    us_dma_buf_t buf;
    if (h.loop_start_block == NO_LOOP || h.partner != 0u || bytes == 0u || !us_audio_loop_alloc(bytes, &buf)) {
        return false;
    }
    us_dma_buf_t tmp = hw_take(bytes);
    if (!hw_pkg_read(id, (uint32_t)sizeof h, &tmp, bytes)) {
        us_audio_loop_free(&buf);
        return false;
    }
    memcpy(buf.ptr, tmp.ptr, bytes);
    us_sys_dma_to_device(&buf, 0, buf.bytes);
    *out = (us_audio_sound_t){.asset = id, .clip = {.left = buf, .blocks = h.blocks, .loop = true}};
    return true;
}

static void load_sounds(void) {
    const uint32_t mark = hw_mark();
    const uint32_t classes[3] = {US_ASSET_CLASS_SE, US_ASSET_CLASS_MUSIC, US_ASSET_CLASS_VOICE};
    for (uint32_t c = 0; c < 3u && s.clips < CLIPS; c++) {
        for (uint32_t i = 0; i < us_pack_count(classes[c]) && s.clips < CLIPS && i < 256u; i++) {
            const uint32_t m = hw_mark();
            if (!load_clip(US_PACK_ID(classes[c], i), &s.clip[s.clips])) {
                hw_release(m);
                continue;
            }
            s.clips++;
        }
    }
    for (uint32_t i = 0; i < us_pack_count(US_ASSET_CLASS_MUSIC) && s.stream.asset == 0u; i++) {
        const uint32_t id = US_PACK_ID(US_ASSET_CLASS_MUSIC, i);
        us_pack_asset_t at;
        if (hw_pkg_stream(id, &s.stream_head) && s.stream_head.loop_start != NO_LOOP &&
            us_pack_locate(id, &at) == US_OK) {
            s.stream = (us_audio_sound_t){.asset = id, .stream = true, .mp3 = {.asset = at}};
        }
    }
    hw_release(mark); // the clips' blocks live in the loop pool
}

// Everything the questions read from the package, once, behind its own page.
static void prepare(void) {
    if (s.found) {
        return;
    }
    const char *lines[] = {"Finding the sounds and", "pictures for your questions.", "", "Just wait - no buttons.",
                           "About 10 s."};
    hw_page(HW_TONE_AUTO, "GETTING READY (item 7)", lines, 5, "no buttons now");
    const uint64_t t0 = hw_now_us();
    hw_stage("item7 find the sounds and pictures");
    load_sounds();
    hw_item7_find_pictures();
    s.found = true;
    hw_put_u("c3.item7.clips", s.clips);
    hw_put("c3.item7.stream", s.stream.asset != 0u ? "a looping music stream" : "none");
    hw_put_u("c3.item7.find_ms", (uint32_t)((hw_now_us() - t0) / 1000u));
    hw_flush();
}

// ---- (b) the loop seam and the mix -------------------------------------------------------------------------

static bool play_seam(const hw_question_t *q) {
    const us_asset_stream_t *h = &s.stream_head;
    us_audio_sound_t snd = s.stream;
    const uint32_t back = SEAM_S * h->rate;
    snd.mp3.start_sample = h->loop_end > back + h->loop_start ? h->loop_end - back : h->loop_start;
    const hw_ear_t ear = hw_ear_open();
    us_audio_play(US_AUDIO_MUSIC, 0, &snd, FULL, 0, 0);
    hw_wait_ms(SEAM_S * 1000u + 3000u);
    (void)hw_ear_close(q->key, ear);
    us_audio_stop(US_AUDIO_MUSIC, 0, 200u);
    return true;
}

static bool play_mix(const hw_question_t *q) {
    us_audio_sound_t snd = s.stream;
    const hw_ear_t ear = hw_ear_open();
    us_audio_play(US_AUDIO_MUSIC, 0, &snd, FULL, 0, -128);
    us_audio_play(US_AUDIO_MUSIC, 1, &snd, FULL, 0, 128);
    us_audio_play(US_AUDIO_SE, 0, &s.clip[0], FULL, 0, -256);
    us_audio_play(US_AUDIO_SE, 1, &s.clip[1], FULL, 0, 256);
    hw_wait_ms(6000u);
    (void)hw_ear_close(q->key, ear);
    us_audio_stop_all();
    return true;
}

static void part_b(void) {
    hw_skip("c3.item7.b.mp3libloop", "the engine loops streams through the codec itself (the rawloop path): no "
                                     "MP3 library loop to judge");
    if (s.stream.asset != 0u) {
        static const hw_question_t q = {"c3.item7.b.loop_seam",
                                        "LOOP SEAM (b)",
                                        "Music plays; about 3 s in, it jumps back to the start of its loop. Good: it "
                                        "just goes on. Bad: a click, a gap or a jolt at the jump.",
                                        HW_LISTEN,
                                        6u,
                                        play_seam,
                                        k_seam,
                                        2u};
        hw_stage("item7 b loop seam");
        s.branch_bits |= hw_item7_ask(&q) == A_ARTEFACT ? 1u : 0u;
    } else {
        hw_skip("c3.item7.b.loop_seam", "the package has no looping music stream");
    }
    if (s.stream.asset != 0u && s.clips >= 2u) {
        static const hw_question_t q = {"c3.item7.b.mix",
                                        "THE MIX (b)",
                                        "Two pieces of music and two sound effects play together at full volume. Good: "
                                        "clean sound. Bad: crackling, buzzing or harsh distortion.",
                                        HW_LISTEN,
                                        6u,
                                        play_mix,
                                        k_mix,
                                        2u};
        hw_stage("item7 b mix");
        s.branch_bits |= hw_item7_ask(&q) == A_ARTEFACT ? 2u : 0u;
    } else {
        hw_skip("c3.item7.b.mix", "the package lacks a looping stream or two looping clips");
    }
}

// ---- (c) fade-ins and steep volume changes -------------------------------------------------------------------

// One version of the fade-in: the mixer's per-grain steps (`envelope` false) or the SAS attack: the mixer parked (it
// mixes nothing then) and this thread running the SAS grain by grain with snd's voice 0 started with the attack;
// the voice's envelope height after the attack says whether it rose (it stays 0 when the SAS was not run).
static void fade_in(bool envelope) {
    const us_audio_clip_t *c = &s.clip[0].clip;
    if (!envelope) {
        us_audio_play(US_AUDIO_SE, 0, &s.clip[0], FULL, ATTACK_MS, 0);
        hw_wait_ms(ATTACK_MS + 1500u);
        us_audio_stop(US_AUDIO_SE, 0, 0);
        return;
    }
    us_audio_suspend();
    while (!us_audio_parked()) {
        hw_tick();
        us_sys_sleep_us(5000u);
    }
    const us_snd_voice_t v = {.adpcm = c->left,
                              .bytes = c->blocks * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES,
                              .loop = true,
                              .left = US_SND_VOLUME_MAX,
                              .right = US_SND_VOLUME_MAX,
                              .attack_samples = ATTACK_MS * US_BUDGET_AUDIO_MIX_RATE_HZ / 1000u};
    const bool on = us_snd_voice_start(0u, &v) == US_OK;
    bool mixed = on;
    const bool run_sas = hw_seed("c3.item7.c.attack_mixed", 1u) != 0u; // 0: the SAS left unrun (the smoke's seed)
    const uint64_t t0 = hw_now_us();
    while (on && hw_now_us() - t0 < (uint64_t)(ATTACK_MS + (hw_smoke() ? 100u : 1500u)) * 1000u) {
        if (run_sas) {
            mixed = hw_snd_grain() && mixed; // paced by the output, one grain at a time
        } else {
            us_sys_sleep_us(5000u);
        }
        hw_tick();
    }
    uint32_t height = 0;
    height = on && us_snd_voice_envelope(0u, &height) == US_OK ? height : 0u;
    const us_err_t off = on ? us_snd_voice_stop(0u, 0u) : US_OK;
    hw_put("c3.item7.c.attack_voice", on && off == US_OK && mixed ? "played" : "failed");
    hw_put_x("c3.item7.c.attack_height", height);
    hw_put_u("c3.item7.c.attack_rose", height == US_SND_ENVELOPE_MAX ? 1u : 0u);
    us_audio_resume();
}

static bool play_fades(const hw_question_t *q) {
    char k[64];
    for (uint32_t v = 1; v <= 2u; v++) {
        hw_step_page(q, v, 2u);
        const hw_ear_t ear = hw_ear_open();
        fade_in(v == 1u ? s.first_envelope : !s.first_envelope);
        (void)snprintf(k, sizeof k, "%s.v%lu", q->key, (unsigned long)v);
        (void)hw_ear_close(k, ear);
        if (v == 1u) {
            hw_wait_ms(1000u);
        }
    }
    return true;
}

static bool play_drop(const hw_question_t *q) {
    const hw_ear_t ear = hw_ear_open();
    for (uint32_t i = 0; i < s.clips; i++) {
        us_audio_play(US_AUDIO_SE, i, &s.clip[i], FULL, 0, (int32_t)(i * 160u) - 240);
    }
    hw_wait_ms(3000u);
    for (uint32_t i = 0; i < s.clips; i++) {
        us_audio_volume(US_AUDIO_SE, i, FULL / 8u, 0u);
    }
    hw_wait_ms(2000u);
    (void)hw_ear_close(q->key, ear);
    us_audio_stop_all();
    return true;
}

static void part_c(void) {
    if (s.clips == 0u) {
        hw_skip("c3.item7.c", "the package has no looping clip");
        return;
    }
    s.first_envelope = (hw_rand(&s.seed) & 1u) != 0u;
    hw_put("c3.item7.c.fade_order",
           s.first_envelope ? "1 = the SAS attack, 2 = per-grain steps" : "1 = per-grain steps, 2 = the SAS attack");
    static const hw_question_t fade = {"c3.item7.c.fade_answer",
                                       "FADE-IN (c)",
                                       "One sound fades in twice, made two different ways. Good: a smooth swell. Bad: "
                                       "steps, crackle or a click while it gets louder.",
                                       HW_LISTEN,
                                       7u,
                                       play_fades,
                                       k_fade,
                                       3u};
    hw_stage("item7 c fade-in");
    const uint32_t a = hw_item7_ask(&fade);
    // the attack preferred selects (c)
    const bool envelope_better = (a == 1u && s.first_envelope) || (a == 2u && !s.first_envelope);
    hw_put("c3.item7.c.fade",
           a == HW_UNANSWERED ? "unanswered"
                              : (a == 0u ? "no difference" : (envelope_better ? "the SAS attack" : "per-grain steps")));
    s.branch_bits |= envelope_better ? 4u : 0u;
    static const hw_question_t drop = {"c3.item7.c.steep",
                                       "VOLUME DROP (c)",
                                       "Four sounds loop together; after 3 s all four get much quieter at the same "
                                       "moment. Good: just quieter. Bad: a click or pop then.",
                                       HW_LISTEN,
                                       5u,
                                       play_drop,
                                       k_drop,
                                       2u};
    hw_stage("item7 c volume drop");
    s.branch_bits |= hw_item7_ask(&drop) == A_ARTEFACT ? 8u : 0u;
}

// ---- the item --------------------------------------------------------------------------------------------

void hw_item7(void) {
    if (!hw_load_can_mix(7u)) {
        return;
    }
    if (!hw_pkg_need("c3.item7")) {
        hw_branch(7, "open", "no converted package on the card: nothing shown");
        return;
    }
    s.seed = (uint32_t)hw_now_us() | 1u;
    s.branch_bits = 0;
    s.unanswered = 0;
    hw_skip("c3.item7.a", "needs the converter's voice A/B set: 20 voice clips also as MP3 streams in the package and "
                          "c3voices.txt (README, item 7(a))");
    hw_load_reader_stop(); // no reads beside the owner's samples
    hw_load_fresh();       // the mixer up on a fresh snd, the load's sounds off: the samples alone, in any order
    const bool mute = hw_seed("c3.item7.mute", 0u) != 0u; // 1: a silent output (the smoke's seed)
    if (mute) {
        us_audio_masters(0u, 0u, 0u);
    }
    prepare();
    part_b();
    part_c();
    s.branch_bits |= hw_item7_part_d() ? 16u : 0u;
    s.branch_bits |= hw_item7_part_e() ? 32u : 0u;
    hw_item7_part_f();
    if (mute) {
        us_audio_masters(FULL, FULL, FULL);
    }
    hw_scene_reset();
    (void)hw_scene_drawn();
    static const char *const k_fail[6] = {"(b) loop seam click: that loop path is fixed before Stage 3",
                                          "(b) mix distorted",
                                          "(c) fade-ins move to the SAS attack",
                                          "(c) steep volume click: ramps over grains",
                                          "(d) dithering in the ramp CLUT",
                                          "(e) icon layout changed"};
    char why[160] = "";
    for (uint32_t i = 0; i < 6u; i++) {
        if ((s.branch_bits & (1u << i)) != 0u) {
            const size_t len = strlen(why);
            (void)snprintf(why + len, sizeof why - len, "%s%s", len > 0u ? "; " : "", k_fail[i]);
        }
    }
    if (s.unanswered > 0u) {
        hw_put_u("c3.item7.unanswered", s.unanswered);
        hw_branch(7, "open",
                  "a question went unanswered (its key holds 9): its part stays as designed until asked again");
    } else {
        hw_branch(7, s.branch_bits == 0u ? "designed" : "changed",
                  s.branch_bits == 0u ? "every answer kept the design" : why);
    }
}
