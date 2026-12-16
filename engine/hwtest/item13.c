// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: snd.c's linear envelope, which moves by its rate once per sample (a release of n samples has the rate
// (full height - 1) / n + 1, a release at once the full height: silence in its first sample); the SAS refreshes the
// end flags in each mix (snd.h).
// Check 3 item 13 (check3.md; ruling LR-188): whether the PSP's SAS raises a looping voice's end flag after a key-off
// at once, the mixer's stop of a channel (audio.c stop_now: us_snd_voice_stop(voice, 0)), which the host's end-flag
// model assumes (snd_host.h us_snd_host_model): the mixer frees a stopped clip's voices and buffer by their flags, and
// play's journal waits for that free. snd is driven from the main thread, the mixer parked (or not started) and the SAS
// re-initialised, as the regression probes drive it: a stereo looping clip (two voices, as a looping SE clip plays)
// keyed on and mixed a few grains (a keyed loop's flags stay clear), keyed off at once and mixed grain by grain until
// both flags are up or the window ends; the pair keyed on again and mixed a grain (a key-on clears a flag); the pair
// keyed on again, mixed and stopped over T-HW-REG's release; a one-shot to its own end (reg_snd.c's tone). Each flag's
// grain is checked against its release's computed end.

#include <stdio.h>
#include <string.h>

#include "audio/audio.h"
#include "base/base.h"
#include "gen/us_budget.h"
#include "gen/us_tests.h"
#include "hw.h"
#include "snd/snd.h"

#define GRAIN      US_BUDGET_AUDIO_GRAIN_SAMPLES
#define KEYED      US_TESTS_CHECK3_ITEM13_KEYED_GRAINS
#define WINDOW     US_TESTS_CHECK3_ITEM13_WINDOW_GRAINS
#define RELEASE    US_TESTS_CHECK3_ITEM13_RELEASE_SAMPLES
#define OFF_MAX    US_TESTS_CHECK3_ITEM13_END_GRAINS_MAX
#define LOOP_BLKS  10u // the looping clip: one sine period a block, looping over all of them
#define VOLUME     (US_SND_VOLUME_MAX / 4u)
#define PAIR       0x3u // voices 0 and 1: the clip's left and right
#define SIDE_NAMES "lr"

// A looping pair stopped once: the flags seen while it was keyed on and each voice's grain of its flag after the
// key-off (1: the first grain after it; 0: not within the window).
typedef struct stop_t {
    bool ok;            // every snd call succeeded
    const char *failed; // else the first that failed (snd's raw code in `raw`)
    int32_t raw;
    uint32_t keyed_flags;
    uint32_t grain[2];
} stop_t;

static us_dma_buf_t s_loop;

// The grain after a key-off in which a release over `samples` reaches silence: its rate as snd sets it, the full
// height fallen at that rate once a sample.
static uint32_t release_grain(uint32_t samples) {
    const uint64_t rate = samples <= 1u ? US_SND_ENVELOPE_MAX : (US_SND_ENVELOPE_MAX - 1u) / samples + 1u;
    const uint64_t to_silence = (US_SND_ENVELOPE_MAX + rate - 1u) / rate;
    return (uint32_t)((to_silence + GRAIN - 1u) / GRAIN);
}

// Notes a call's result in `r`: the first failure's call and snd's raw code are kept for the results.
static void note(stop_t *r, bool ok, const char *what) {
    if (!ok && r->failed == NULL) {
        r->failed = what;
        r->raw = us_snd_last_firmware_code();
    }
    r->ok = r->ok && ok;
}

// Keys the pair on (both voices from the clip's first block, as the mixer starts a stereo clip).
static void pair_start(stop_t *r) {
    const us_snd_voice_t v = {s_loop, s_loop.bytes, true, VOLUME, VOLUME, 0u};
    note(r, us_snd_voice_start(0u, &v) == US_OK, "voice start");
    note(r, us_snd_voice_start(1u, &v) == US_OK, "voice start");
}

// Keys the pair off over `release` samples in one grain, as the mixer stops a channel.
static void pair_off(stop_t *r, uint32_t release) {
    note(r, us_snd_voice_stop(0u, release) == US_OK, "voice stop");
    note(r, us_snd_voice_stop(1u, release) == US_OK, "voice stop");
}

// The pair keyed on and mixed KEYED grains, keyed off over `release` samples, and mixed grain by grain until both
// flags are up or WINDOW grains have passed.
static stop_t pair_stop(uint32_t release) {
    stop_t r = {true, NULL, 0, 0u, {0u, 0u}};
    pair_start(&r);
    for (uint32_t g = 0; g < KEYED; g++) {
        note(&r, hw_snd_grain(), "grain (mix or output)");
        r.keyed_flags |= us_snd_voice_ended() & PAIR;
        hw_tick();
    }
    pair_off(&r, release);
    for (uint32_t g = 1; g <= WINDOW && (r.grain[0] == 0u || r.grain[1] == 0u); g++) {
        note(&r, hw_snd_grain(), "grain (mix or output)");
        const uint32_t flags = us_snd_voice_ended();
        for (uint32_t i = 0; i < 2u; i++) {
            r.grain[i] = r.grain[i] == 0u && (flags >> i & 1u) != 0u ? g : r.grain[i];
        }
        hw_tick();
    }
    return r;
}

// Writes the first failed call of `part`, if one did, with snd's raw code.
static void put_failed(const char *part, const stop_t *r) {
    if (r->failed != NULL) {
        char k[48];
        char v[64];
        (void)snprintf(k, sizeof k, "c3.item13.%s.failed", part);
        (void)snprintf(v, sizeof v, "%s 0x%08lx", r->failed, (unsigned long)(uint32_t)r->raw);
        hw_put(k, v);
    }
}

// Writes `part`'s grains (each through hw_measure: seed.txt may replace them) and the computed one, and its verdict:
// pass when every call succeeded and both flags came within OFF_MAX grains of `want`.
static bool flag_verdict(const char *part, const stop_t *r, uint32_t want) {
    put_failed(part, r);
    char k[48];
    bool pass = r->ok;
    uint32_t got[2];
    for (uint32_t i = 0; i < 2u; i++) {
        (void)snprintf(k, sizeof k, "c3.item13.%s.%c.grain", part, SIDE_NAMES[i]);
        got[i] = hw_measure(k, r->grain[i]);
        const uint32_t off = got[i] > want ? got[i] - want : want - got[i];
        pass = pass && got[i] != 0u && off <= OFF_MAX;
    }
    (void)snprintf(k, sizeof k, "c3.item13.%s.computed_grain", part);
    hw_put_u(k, want);
    char why[160];
    (void)snprintf(why, sizeof why,
                   "the end flags came in grains %lu and %lu after the key-off (0: not within %lu), not within %lu of "
                   "grain %lu%s",
                   (unsigned long)got[0], (unsigned long)got[1], (unsigned long)WINDOW, (unsigned long)OFF_MAX,
                   (unsigned long)want, r->ok ? "" : " (or an snd call failed)");
    (void)snprintf(k, sizeof k, "c3.item13.%s", part);
    hw_verdict(k, pass, why);
    return pass;
}

// The pair keyed on again after its flags rose (the mixer reuses a voice whose flag it has read): the flags right
// after the key-on (recorded) and after a mix, which must have cleared them; the pair keyed off at once again.
static bool rekey(void) {
    stop_t r = {true, NULL, 0, 0u, {0u, 0u}};
    pair_start(&r);
    hw_put_x("c3.item13.rekey.flags_at_key_on", us_snd_voice_ended() & PAIR);
    note(&r, hw_snd_grain(), "grain (mix or output)");
    const uint32_t flags = hw_measure("c3.item13.rekey.flags", us_snd_voice_ended() & PAIR);
    pair_off(&r, 0u);
    for (uint32_t g = 0; g < WINDOW; g++) { // the next part starts on silent voices
        note(&r, hw_snd_grain(), "grain (mix or output)");
        hw_tick();
    }
    put_failed("rekey", &r);
    hw_verdict("c3.item13.rekey", r.ok && flags == 0u,
               "a key-on and a mix left an end flag up (or an snd call failed): a reused voice would end at once");
    return r.ok && flags == 0u;
}

void hw_item13(void) {
    if (!hw_snd_start()) {
        hw_skip("c3.item13", "snd init failed (c3.load.snd_init)");
        hw_branch(13, "open", "no snd (its init failed: c3.load.snd_init)");
        return;
    }
    const bool hushed = hw_audio_running(); // the mixer drives the SAS: parked while this thread does
    if (hushed) {
        hw_load_hush();
        if (!us_audio_parked()) {
            hw_skip("c3.item13", "the mixer did not park: the SAS is its");
            hw_branch(13, "open", "the mixer did not park (c3.load.hushed)");
            return;
        }
    }
    if (s_loop.ptr == NULL) {
        s_loop = hw_snd_clip(LOOP_BLKS, true); // kept for the run, as reg_snd.c's clips
    }
    hw_stage("item13 sas re-init");
    // every voice keyed off at once and a grain mixed before the re-init: a sound the parked mixer left keyed stayed
    // keyed through the re-init in PPSSPP (its voice then refused its set-up) until a key-off ended it
    uint32_t refused = 0;
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        refused += us_snd_voice_stop(v, 0u) == US_OK ? 0u : 1u;
    }
    refused += hw_snd_grain() ? 0u : 1u;
    hw_put_u("c3.item13.silence_refusals", refused);          // a voice never set up may refuse its key-off (recorded)
    hw_put("c3.item13.reinit", us_err_name(us_snd_resume())); // every voice silent, as boot leaves the SAS
    hw_put_x("c3.item13.init_flags", us_snd_voice_ended());   // what voices never keyed on report (recorded)
    hw_stage("item13 key-off at once");
    const stop_t at_once = pair_stop(0u);
    const bool a = flag_verdict("at_once", &at_once, release_grain(0u));
    hw_stage("item13 key-on again");
    const bool k = rekey();
    hw_stage("item13 release");
    const stop_t released = pair_stop(RELEASE);
    const bool r = flag_verdict("release", &released, release_grain(RELEASE));
    const uint32_t keyed = hw_measure("c3.item13.keyed.flags", at_once.keyed_flags | released.keyed_flags);
    hw_verdict("c3.item13.keyed", keyed == 0u, "a looping voice's end flag was up while it was keyed on");
    hw_stage("item13 one-shot");
    const bool o = hw_snd_tone_check("c3.item13.oneshot");
    if (hushed) {
        hw_load_unhush(); // snd re-created under the parked mixer, which goes on
    }
    // 13B's selections (check3.md), one per failed part
    const char *const failed[] = {
        a ? NULL : "no end flag in time after a key-off at once: the mixer ends such a voice at its computed end",
        keyed == 0u && k ? NULL
                         : "a flag up while keyed on or after a key-on: flags read from the grain after a key-on",
        r ? NULL : "the release's flag off its grain: the host model takes the measured grain",
        o ? NULL : "the one-shot's flag off its grain: the host model takes the measured grain"};
    char why[400] = "every end flag as the host's model has it: the mixer's and the journal's frees by flags stand";
    const bool pass = a && keyed == 0u && k && r && o;
    if (!pass) {
        why[0] = '\0';
        for (uint32_t i = 0; i < sizeof failed / sizeof failed[0]; i++) {
            const size_t n = strlen(why);
            if (failed[i] != NULL) {
                (void)snprintf(why + n, sizeof why - n, "%s%s", n > 0u ? "; " : "", failed[i]);
            }
        }
    }
    hw_branch(13, pass ? "13A" : "13B", why);
}
