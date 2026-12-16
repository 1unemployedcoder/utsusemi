// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the PSPSDK debug font (libpspdebug's `msx`, BSD: 8 bytes per glyph, the high bit the left pixel), drawn
// doubled as the Stage 0 bench's pages are (bench/README.md "Run Check 2").
// The owner's pages in big letters (hw.h): the CPU writes the page into an 8888 texture in RAM, and gpu draws it as
// one sprite, so the program has one display owner (gpu). The buttons through pad, or in smoke mode from pad.txt: the
// scripted presses that drive the owner's pages in the gate (smoke.sh), each delivered to the page it names.

#include <stdio.h>
#include <string.h>

#include "base/us_assert.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "hw_int.h"
#include "pad/pad.h"
#include "sys/sys.h"

extern unsigned char msx[];

#define SCALE      2u
#define COLS       (US_VRAM_SCREEN_W / (8u * SCALE))
#define ROWS       (US_VRAM_SCREEN_H / (8u * SCALE))
#define STRIDE     512u
#define BG         HW_PAGE_BG
#define FG         0xFFFFFFFFu
#define FG_AUTO    0xFF60FF60u // green
#define FG_TURN    0xFF00FFFFu // yellow
#define FG_FOOT    0xFFFFFF80u // light cyan
#define TITLE      32u         // a title's bytes, its terminator included
#define SCRIPT_MAX 64u         // scripted presses at most
#define LINE_BYTES 64u

// A button's name in pad.txt and on a page (the confirm and cancel buttons' page names are the system's).
typedef struct button_t {
    uint32_t bit;
    const char *name;
} button_t;

static const button_t k_buttons[] = {
    {US_PAD_CONFIRM, "CONFIRM"}, {US_PAD_CANCEL, "CANCEL"}, {US_PAD_TRIANGLE, "TRIANGLE"},
    {US_PAD_SQUARE, "SQUARE"},   {US_PAD_START, "START"},   {US_PAD_UP, "UP"},
    {US_PAD_DOWN, "DOWN"},       {US_PAD_LEFT, "LEFT"},     {US_PAD_RIGHT, "RIGHT"},
};
#define BUTTONS (sizeof k_buttons / sizeof k_buttons[0])

static struct {
    us_dma_buf_t tex;
    bool ready;
    uint32_t held;
    char title[TITLE]; // the page on screen
    uint32_t serial;   // pages shown so far
    bool answered;     // a press ended a wait on the page on screen
    uint32_t stale_reads;
    // the script (pad.txt): press i is button[i] on the page titled page[i]
    bool scripted;
    uint32_t presses;
    uint32_t at; // the next press
    uint32_t button[SCRIPT_MAX];
    char page[SCRIPT_MAX][TITLE];
    uint32_t ignored;
    uint32_t mismatched;
    uint32_t exhausted;
    uint32_t noted_serial; // the page whose mismatch or end is counted already
} s;

// pad.txt: one press per line, "<BUTTON> <page title>"; empty lines and lines from '#' on are skipped.
static void script_load(void) {
    char path[192];
    (void)snprintf(path, sizeof path, "%s/pad.txt", hw_dir());
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return;
    }
    char line[LINE_BYTES];
    while (s.presses < SCRIPT_MAX && fgets(line, sizeof line, f) != NULL) {
        line[strcspn(line, "#\r\n")] = '\0';
        const char *sp = strchr(line, ' ');
        if (sp == NULL) {
            continue;
        }
        for (uint32_t b = 0; b < BUTTONS; b++) {
            if (strlen(k_buttons[b].name) == (size_t)(sp - line) &&
                strncmp(line, k_buttons[b].name, (size_t)(sp - line)) == 0) {
                s.button[s.presses] = k_buttons[b].bit;
                (void)snprintf(s.page[s.presses], TITLE, "%s", sp + 1);
                s.presses++;
            }
        }
    }
    (void)fclose(f);
    s.scripted = true;
    hw_put_u("c3.pad.script", s.presses);
}

void hw_page_init(void) {
    s.tex = hw_take(STRIDE * US_VRAM_SCREEN_H * 4u);
    (void)us_pad_init();
    s.held = us_pad_sample().held; // buttons held at start are no presses
    s.ready = true;
    if (hw_smoke()) {
        script_load();
    }
}

bool hw_pad_scripted(void) {
    return s.scripted;
}

bool hw_interactive(void) {
    return !hw_smoke() || s.scripted;
}

static void text_row(uint32_t row, uint32_t fg, const char *text) {
    uint32_t *px = s.tex.ptr;
    const size_t len = text != NULL ? strlen(text) : 0u;
    for (uint32_t col = 0; col < COLS; col++) {
        const uint8_t ch = (uint8_t)(col < len ? text[col] : ' ');
        const uint8_t *g = msx + (size_t)ch * 8u;
        for (uint32_t r = 0; r < 8u * SCALE; r++) {
            uint32_t *line = px + (size_t)(row * 8u * SCALE + r) * STRIDE + col * 8u * SCALE;
            const uint32_t bits = g[r / SCALE];
            for (uint32_t c = 0; c < 8u * SCALE; c++) {
                line[c] = (bits & (0x80u >> (c / SCALE))) != 0u ? fg : BG;
            }
        }
    }
}

void hw_page_draw(void) {
    const us_gpu_tex_t t = {.ram = &s.tex, .stride_px = STRIDE, .log2_w = 9u, .log2_h = 9u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = (int16_t)US_VRAM_SCREEN_W, .y1 = (int16_t)US_VRAM_SCREEN_H};
    us_gpu_sprite(&r, &r);
}

void hw_page(hw_tone_t tone, const char *title, const char *const *lines, uint32_t n, const char *footer) {
    US_ASSERT(s.ready);
    hw_put("page", title);
    (void)snprintf(s.title, sizeof s.title, "%s", title);
    s.serial++;
    s.answered = false;
    const uint32_t fg = tone == HW_TONE_TURN ? FG_TURN : (tone == HW_TONE_AUTO ? FG_AUTO : FG);
    text_row(0, fg, title);
    for (uint32_t row = 1; row + 1u < ROWS; row++) {
        text_row(row, FG, row - 1u < n ? lines[row - 1u] : "");
    }
    text_row(ROWS - 1u, FG_FOOT, footer);
    us_sys_dma_to_device(&s.tex, 0, s.tex.bytes);
    // drawn, then shown: a frame is on screen once the frame after it is handed over or held
    us_gpu_frame_begin();
    hw_page_draw();
    us_gpu_frame_end();
    us_gpu_frame_begin();
    us_gpu_frame_hold();
    hw_tick();
}

void hw_page_para(hw_tone_t tone, const char *title, const char *para, const char *const *lines, uint32_t n,
                  const char *footer) {
    static char text[ROWS - 2u][COLS + 1u];
    const char *rows[ROWS - 2u];
    uint32_t r = 0;
    const char *p = para;
    while (*p != '\0' && r < ROWS - 2u) {
        while (*p == ' ') {
            p++;
        }
        // the longest run of whole words that fits a row (a word longer than a row is cut)
        size_t take = strlen(p) <= COLS ? strlen(p) : 0u;
        for (size_t i = 0; take == 0u && i <= COLS; i++) {
            take = p[COLS - i] == ' ' ? COLS - i : 0u;
        }
        take = take == 0u ? COLS : take;
        (void)snprintf(text[r], sizeof text[r], "%.*s", (int)take, p);
        rows[r] = text[r];
        r++;
        p += take;
    }
    if (r > 0u && r < ROWS - 2u) {
        rows[r++] = "";
    }
    for (uint32_t i = 0; i < n && r < ROWS - 2u; i++) {
        rows[r++] = lines[i];
    }
    hw_page(tone, title, rows, r, footer);
}

void hw_page_work(void) {
    s.stale_reads += s.answered ? 1u : 0u;
}

static const char *script_name(uint32_t bit) {
    for (uint32_t b = 0; b < BUTTONS; b++) {
        if (k_buttons[b].bit == bit) {
            return k_buttons[b].name;
        }
    }
    return "?";
}

// The next scripted press for the page on screen and `mask`: delivered when the script names this page and a button
// of `mask`; a button the page does not take is recorded and the page waits on (as on the PSP, nothing happens); a
// script at its end or naming another page is recorded once per page and ends the wait with 0.
static uint32_t scripted_press(uint32_t mask) {
    for (;;) {
        hw_tick();
        const bool end = s.at == s.presses;
        if (end || strcmp(s.page[s.at], s.title) != 0) {
            if (s.noted_serial != s.serial) {
                s.noted_serial = s.serial;
                char v[96];
                (void)snprintf(v, sizeof v, "%s (script: %s)", s.title, end ? "ended" : s.page[s.at]);
                hw_put(end ? "c3.pad.unscripted" : "c3.pad.mismatch", v);
                s.exhausted += end ? 1u : 0u;
                s.mismatched += end ? 0u : 1u;
            }
            return 0u;
        }
        const uint32_t b = s.button[s.at++];
        if ((b & mask) != 0u) {
            return b;
        }
        if (s.ignored++ == 0u) {
            char v[96];
            (void)snprintf(v, sizeof v, "%s on %s", script_name(b), s.title);
            hw_put("c3.pad.ignored_first", v);
        }
    }
}

uint32_t hw_wait_button(uint32_t mask, uint32_t timeout_ms) {
    if (s.scripted) {
        const uint32_t b = scripted_press(mask);
        s.answered = s.answered || b != 0u;
        const uint64_t t0 = hw_now_us();
        while (b == 0u && timeout_ms != HW_FOREVER && hw_now_us() - t0 < (uint64_t)timeout_ms * 1000u) {
            hw_tick(); // a timed wait with no press keeps its time, as on the PSP
            us_sys_sleep_us(20000u);
        }
        return b;
    }
    const uint64_t t0 = hw_now_us();
    while (timeout_ms == HW_FOREVER || hw_now_us() - t0 < (uint64_t)timeout_ms * 1000u) {
        const uint32_t held = us_pad_sample().held;
        const uint32_t pressed = held & ~s.held & mask;
        s.held = held;
        if (pressed != 0u) {
            s.answered = true;
            return pressed & (~pressed + 1u); // the lowest of them
        }
        hw_tick();
        us_sys_sleep_us(20000u);
    }
    return 0u;
}

void hw_page_report(void) {
    hw_put_u("c3.stale_page_reads", s.stale_reads);
    if (!s.scripted) {
        return;
    }
    hw_put_u("c3.pad.used", s.at);
    hw_put_u("c3.pad.left", s.presses - s.at);
    hw_put_u("c3.pad.ignored", s.ignored);
    hw_put_u("c3.pad.mismatched", s.mismatched);
    hw_put_u("c3.pad.unscripted_pages", s.exhausted);
}

const char *hw_confirm_name(void) {
    return us_pad_cross_confirms() ? "X" : "O";
}

const char *hw_cancel_name(void) {
    return us_pad_cross_confirms() ? "O" : "X";
}

const char *hw_button_name(uint32_t button) {
    if (button == US_PAD_CONFIRM) {
        return hw_confirm_name();
    }
    if (button == US_PAD_CANCEL) {
        return hw_cancel_name();
    }
    return script_name(button);
}
