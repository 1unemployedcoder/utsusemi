// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The owner's questions (hw.h, "the owner's questions"): every question is one page that says in plain words what to
// listen or look for and what good and bad are, shown while the sample plays ("just listen / watch - no buttons", how
// long), then the same words with the answer keys named and SQUARE to play the sample again, as often as wanted; the
// answer page waits without a limit. In smoke mode the samples run short and no answer is waited for (seed.txt may
// give one), unless pad.txt scripts the presses.

#include <stdio.h>

#include "hw.h"
#include "pad/pad.h"
#include "sys/sys.h"

#define LEAD_MS 3000u // a picture sample's page stays this long before the pictures replace it
#define STEP_MS 1000u // the page that names the next version of a picture sample

void hw_wait_ms(uint32_t ms) {
    const uint64_t t0 = hw_now_us();
    const uint64_t span = (uint64_t)(hw_smoke() ? ms / 20u : ms) * 1000u;
    while (hw_now_us() - t0 < span) {
        hw_tick();
        us_sys_sleep_us(20000u);
    }
}

// The page shown while the sample runs: what to judge, and that no button is needed (or how to close the list).
void hw_sample_page(const hw_question_t *q) {
    char title[32];
    char l1[32];
    char l2[32];
    static const char *const k_verb[3] = {"LISTEN", "WATCH", "LOOK"};
    (void)snprintf(title, sizeof title, "%s: %s", k_verb[q->kind], q->name);
    if (q->kind == HW_DIALOG) {
        (void)snprintf(l1, sizeof l1, "Close the list with %s.", hw_cancel_name());
        (void)snprintf(l2, sizeof l2, "Do not save.");
    } else {
        (void)snprintf(l1, sizeof l1, "Just %s - no buttons.", q->kind == HW_LISTEN ? "listen" : "watch");
        (void)snprintf(l2, sizeof l2, q->kind == HW_LISTEN ? "About %lu s." : "Pictures in 3 s, for %lu s.",
                       (unsigned long)q->seconds);
    }
    const char *lines[] = {l1, l2};
    hw_page_para(q->kind == HW_DIALOG ? HW_TONE_TURN : HW_TONE_AUTO, title, q->judge, lines, 2,
                 q->kind == HW_DIALOG ? "" : "no buttons now");
    if (q->kind == HW_WATCH) {
        hw_wait_ms(LEAD_MS);
    }
}

// Version `v` of `n` of a sample that compares versions: its page (held STEP_MS before pictures replace it).
void hw_step_page(const hw_question_t *q, uint32_t v, uint32_t n) {
    char title[32];
    char l1[32];
    (void)snprintf(title, sizeof title, "%s: %s", q->kind == HW_LISTEN ? "LISTEN" : "WATCH", q->name);
    (void)snprintf(l1, sizeof l1, "Now: the %s of %lu.", v == 1u ? "1st" : (v == 2u ? "2nd" : "3rd"), (unsigned long)n);
    const char *lines[] = {l1, "", q->kind == HW_LISTEN ? "Just listen - no buttons." : "Just watch - no buttons."};
    hw_page(HW_TONE_AUTO, title, lines, 3, "no buttons now");
    if (q->kind == HW_WATCH) {
        hw_wait_ms(STEP_MS);
    }
}

// The answer page: the same words, each answer's key, SQUARE to play the sample again; no time limit.
static void answer_page(const hw_question_t *q) {
    static char text[5][32];
    const char *lines[5];
    uint32_t k = 0;
    for (; k < q->n && k < 4u; k++) {
        (void)snprintf(text[k], sizeof text[k], "%-6s = %s", hw_button_name(q->options[k].button), q->options[k].words);
        lines[k] = text[k];
    }
    (void)snprintf(text[k], sizeof text[k], "SQUARE = %s it again", q->kind == HW_LISTEN ? "play" : "show");
    lines[k] = text[k];
    char title[32];
    (void)snprintf(title, sizeof title, "YOUR TURN: %s", q->name);
    hw_page_para(HW_TONE_TURN, title, q->judge, lines, k + 1u, "no time limit");
}

uint32_t hw_ask(const hw_question_t *q) {
    char k[64];
    uint32_t keys = US_PAD_SQUARE;
    for (uint32_t i = 0; i < q->n; i++) {
        keys |= q->options[i].button;
    }
    (void)snprintf(k, sizeof k, "%s.keys", q->key);
    keys = hw_seed(k, keys);
    (void)snprintf(k, sizeof k, "%s.replay", q->key);
    const bool replay = hw_seed(k, 1u) != 0u;
    (void)snprintf(k, sizeof k, "%s.page_first", q->key);
    const bool page_first = hw_seed(k, 1u) != 0u;
    uint32_t answer = HW_UNANSWERED;
    uint32_t plays = 0;
    uint32_t replays = 0;
    for (bool play = true;;) {
        if (play) {
            if (page_first) {
                hw_sample_page(q);
            }
            if (!q->play(q)) {
                return HW_SKIPPED;
            }
            plays++;
        }
        if (!hw_interactive()) {
            break;
        }
        answer_page(q);
        const uint32_t b = hw_wait_button(keys, HW_FOREVER);
        if (b == US_PAD_SQUARE) {
            replays++;
            play = replay;
            continue;
        }
        for (uint32_t i = 0; i < q->n; i++) {
            answer = b == q->options[i].button ? q->options[i].value : answer;
        }
        break; // an answer, or no press (a scripted run whose script has another page)
    }
    answer = hw_measure(q->key, answer);
    (void)snprintf(k, sizeof k, "%s.replays", q->key);
    hw_put_u(k, replays);
    (void)snprintf(k, sizeof k, "%s.plays", q->key);
    hw_put_u(k, plays);
    return answer;
}
