// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The save and load requests, the notices and the error screen (system.md sections 1, 2 and 6; ADR-0050, ADR-0051,
// ADR-0053). A request runs through `save` (the save screen's manual slots, quick saves, quick loads, Continue, the
// last choice and the system record, none with a dialog of the system's) over frames, the clocks held meanwhile, but
// for the system record's save at a safe point, which runs with no screen while the session plays on (system.md
// section 1). A save's metadata is
// the game's title, the scene's name, the detail and ICON0, the frame on screen when the menu opened box-filtered down
// to 144 x 80. The scene's name and the comment are the save list's strings (formats.toml [text.strings], ruling LR-74)
// of the SAVE_INFO ops whose site keys play's info names (`app` hands them over each frame); the detail is the
// comment, the in-game date and the play time, a line each (our words, provisional until the owner's look at the
// Stage 3 slice). A request without a dialog shows the notice Saving or Loading while it runs; a recover error
// shows its message as the notice for runtime.ui.params.notice.frames frames. The error screen (a fatal error, or a
// retry one) shows the error's message, its code and the site key in hex digits, and the line that says Confirm quits
// or retries; a text that names a button is drawn in the layout of the system's confirm button. Its geometry and
// colours are runtime.ui.params.notice and .error, provisional until the owner's look at the Stage 3 slice.

#include "base/us_assert.h"
#include "diag/diag.h"
#include "ui/ui_int.h"

// The room of a save's own title (the utility's savedataTitle field: dlg_psp.c) and of its detail (inside the
// utility's detail field: the comment, the date and the play time).
#define SUBTITLE_BYTES 128u
#define DETAIL_BYTES   256u
// The codes' and site keys' hex digits.
#define CODE_DIGITS   4u
#define FILE_DIGITS   16u
#define OFFSET_DIGITS 8u

typedef struct state_t {
    const char *title;
    const uint8_t *strings; // the save list's strings (NULL: none) and their entries
    uint32_t string_count;
    char subtitle[SUBTITLE_BYTES];
    char detail[DETAIL_BYTES];
    uint8_t info[US_SAVE_SLOT_INFO_BYTES]; // a manual save's info for the slot index (us_ui_save_info)
    bool icon;                             // ICON0 filled since boot
    bool running;                          // a request runs
    bool background; // ... the system record's save at a safe point: no screen, the session plays on
    us_save_op_t op;
    us_ui_screen_t from;
    uint32_t notice;        // the notice's text
    uint32_t notice_frames; // its frames left
    us_err_t err;           // the error screen's error
    us_key_site_t site;
    bool has_site;
} state_t;

static state_t s;

// Whether `bytes` at `p` are the save list's strings (formats.toml [text.strings]): the entries inside, in ascending
// order of (file, src), each string after the entries and inside; their count in *count.
static bool strings_valid(const uint8_t *p, uint32_t bytes, uint32_t *count) {
    if (bytes < sizeof(us_text_strings_t)) {
        return false;
    }
    us_text_strings_t h;
    us_text_strings_read(p, &h);
    const uint64_t end = sizeof h + (uint64_t)h.count * sizeof(us_text_string_t);
    if (end > bytes) {
        return false;
    }
    us_text_string_t last = {0};
    for (uint32_t i = 0; i < h.count; i++) {
        us_text_string_t e;
        us_text_string_read(p + sizeof h + (size_t)i * sizeof e, &e);
        const bool above = i == 0u || e.file > last.file || (e.file == last.file && e.src > last.src);
        if (!above || e.offset < end || (uint64_t)e.offset + e.size > bytes) {
            return false;
        }
        last = e;
    }
    *count = h.count;
    return true;
}

us_err_t us_ui_sys_init(const char *game_title, const uint8_t *strings, uint32_t bytes) {
    s = (state_t){.title = game_title != NULL ? game_title : ""};
    if (strings != NULL && !strings_valid(strings, bytes, &s.string_count)) {
        return US_E_PACK_ASSET;
    }
    s.strings = strings;
    return US_OK;
}

// ---- the requests --------------------------------------------------------------------------------------------------

void us_ui_sys_icon(void) {
    const uint32_t *px = us_gpu_vram_view(us_gpu_display_offset());
    for (uint32_t y = 0; y < US_SAVE_ICON_H; y++) {
        uint8_t *row = us_save_icon_row(y);
        const uint32_t y0 = y * US_VRAM_SCREEN_H / US_SAVE_ICON_H;
        const uint32_t y1 = (y + 1u) * US_VRAM_SCREEN_H / US_SAVE_ICON_H;
        for (uint32_t x = 0; x < US_SAVE_ICON_W; x++) {
            const uint32_t x0 = x * US_VRAM_SCREEN_W / US_SAVE_ICON_W;
            const uint32_t x1 = (x + 1u) * US_VRAM_SCREEN_W / US_SAVE_ICON_W;
            uint32_t sum[3] = {0, 0, 0};
            for (uint32_t v = y0; v < y1; v++) {
                for (uint32_t u = x0; u < x1; u++) {
                    const uint32_t c = px[(size_t)v * US_VRAM_STRIDE_PX + u];
                    for (uint32_t ch = 0; ch < 3u; ch++) {
                        sum[ch] += (c >> (8u * ch)) & 0xFFu;
                    }
                }
            }
            const uint32_t n = (x1 - x0) * (y1 - y0);
            for (uint32_t ch = 0; ch < 3u; ch++) {
                row[3u * x + ch] = (uint8_t)((sum[ch] + n / 2u) / n);
            }
        }
    }
    s.icon = true;
}

// ---- a save's subtitle and detail (system.md section 1) -------------------------------------------------------------

// The months of the in-game date: our words, provisional (see the file's text).
static const char *const k_months[12] = {"January", "February", "March",     "April",   "May",      "June",
                                         "July",    "August",   "September", "October", "November", "December"};

bool us_ui_sys_string_index(uint64_t file, uint32_t src, uint32_t *index) {
    uint32_t lo = 0;
    uint32_t hi = s.strings != NULL ? s.string_count : 0u;
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2u;
        us_text_string_t e;
        us_text_string_read(s.strings + sizeof(us_text_strings_t) + (size_t)mid * sizeof e, &e);
        if (e.file == file && e.src == src) {
            *index = mid;
            return true;
        }
        if (e.file < file || (e.file == file && e.src < src)) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return false;
}

// The string of the SAVE_INFO whose site key is `k` (by its file and src, a binary search over the entries) into
// *text and *n; false when there is none (no key, no strings, or no string at that site).
static bool string_of(const us_key_site_t *k, const char **text, uint32_t *n) {
    uint32_t i = 0;
    if (k->kind == 0u || !us_ui_sys_string_index(k->file, k->src, &i)) {
        return false;
    }
    us_text_string_t e;
    us_text_string_read(s.strings + sizeof(us_text_strings_t) + (size_t)i * sizeof e, &e);
    *text = (const char *)s.strings + e.offset;
    *n = e.size;
    return true;
}

// A string being built in `buf` of `room` bytes, `len` of them used before its terminator.
typedef struct line_t {
    char *buf;
    uint32_t room;
    uint32_t len;
} line_t;

// Appends the `n` bytes at `from` (UTF-8), cut before the first character that does not fit whole.
static void append(line_t *l, const char *from, uint32_t n) {
    const uint32_t left = l->room - 1u - l->len;
    uint32_t k = n < left ? n : left;
    while (k < n && k > 0u && ((uint8_t)from[k] & 0xC0u) == 0x80u) { // inside a character: back to its first byte
        k--;
    }
    for (uint32_t i = 0; i < k; i++) {
        l->buf[l->len + i] = from[i];
    }
    l->len += k;
    l->buf[l->len] = '\0';
}

// Appends a string literal.
static void append_text(line_t *l, const char *text) {
    uint32_t n = 0;
    while (text[n] != '\0') {
        n++;
    }
    append(l, text, n);
}

// Appends `v` in decimal, at least `width` digits.
static void append_number(line_t *l, uint64_t v, uint32_t width) {
    char d[20];
    uint32_t n = 0;
    do {
        d[sizeof d - 1u - n] = (char)('0' + (int)(v % 10u));
        v /= 10u;
        n++;
    } while ((v != 0u || n < width) && n < sizeof d);
    append(l, d + sizeof d - n, n);
}

// Starts a new line of `l` unless it is empty.
static void next_line(line_t *l) {
    if (l->len != 0u) {
        append_text(l, "\n");
    }
}

// The subtitle and detail of a save started on frame `f` (see the file's text).
static void meta_strings(const us_ui_frame_t *f) {
    line_t sub = {.buf = s.subtitle, .room = SUBTITLE_BYTES, .len = 0};
    line_t det = {.buf = s.detail, .room = DETAIL_BYTES, .len = 0};
    s.subtitle[0] = '\0';
    s.detail[0] = '\0';
    const char *text = NULL;
    uint32_t n = 0;
    if (string_of(&f->scene, &text, &n)) {
        append(&sub, text, n);
    }
    if (string_of(&f->comment, &text, &n)) {
        append(&det, text, n);
    }
    const uint32_t month = f->date >> 8u;
    const uint32_t day = f->date & 0xFFu;
    if (month >= 1u && month <= 12u && day >= 1u && day <= 31u) {
        next_line(&det);
        append_text(&det, k_months[month - 1u]);
        append_text(&det, " ");
        append_number(&det, day, 1u);
    }
    next_line(&det);
    append_text(&det, "Play time ");
    append_number(&det, f->play_ms / 3600000u, 1u);
    append_text(&det, ":");
    append_number(&det, f->play_ms / 60000u % 60u, 2u);
}

static bool is_save(us_save_op_t op) {
    return op == US_SAVE_SYSTEM_SAVE || op == US_SAVE_QUICK_SAVE || op == US_SAVE_MANUAL_SAVE;
}

// Starts request `op` (of manual slot `slot`: us_save_start_slot) from screen `from`; `background`: the system record's
// save at a safe point, which plays on (its utility in the session's idle time: save.h us_save_meta_t background).
static void start(us_save_op_t op, uint32_t slot, us_ui_screen_t from, const us_ui_frame_t *f, bool background) {
    US_ASSERT(!s.running);
    const bool system = op == US_SAVE_SYSTEM_SAVE;
    if (system) {
        s.subtitle[0] = '\0';
        s.detail[0] = '\0';
    } else {
        meta_strings(f);
    }
    us_ui_save_info(f, s.info);
    const us_save_meta_t meta = {.title = s.title,
                                 .subtitle = s.subtitle,
                                 .detail = s.detail,
                                 .play_ms = f->play_ms,
                                 .icon = s.icon && !system,
                                 .info = s.info,
                                 .background = background};
    s.running = true;
    s.background = background;
    s.op = op;
    s.from = from;
    if (op == US_SAVE_MANUAL_SAVE || op == US_SAVE_MANUAL_LOAD) {
        us_save_start_slot(op, slot, is_save(op) ? &meta : NULL);
    } else {
        us_save_start(op, is_save(op) ? &meta : NULL);
    }
}

void us_ui_sys_start(us_save_op_t op, us_ui_screen_t from, const us_ui_frame_t *f) {
    US_ASSERT(op != US_SAVE_MANUAL_SAVE && op != US_SAVE_MANUAL_LOAD);
    start(op, 0, from, f, false);
}

void us_ui_sys_start_slot(us_save_op_t op, uint32_t slot, us_ui_screen_t from, const us_ui_frame_t *f) {
    US_ASSERT(op == US_SAVE_MANUAL_SAVE || op == US_SAVE_MANUAL_LOAD);
    start(op, slot, from, f, false);
}

void us_ui_sys_autosave(const us_ui_frame_t *f) {
    start(US_SAVE_SYSTEM_SAVE, 0, US_UI_SCREEN_NONE, f, true);
}

bool us_ui_sys_running(void) {
    return s.running;
}

bool us_ui_sys_background(void) {
    return s.running && s.background;
}

us_ui_screen_t us_ui_sys_from(void) {
    return s.from;
}

void us_ui_sys_return(us_ui_screen_t from) {
    s.from = from;
}

bool us_ui_sys_update(us_save_outcome_t *out, us_save_op_t *op, us_ui_screen_t *from) {
    if (!s.running || us_save_update(out)) {
        return false;
    }
    s.running = false;
    *op = s.op;
    *from = s.from;
    if (out->err != US_OK) {
        us_diag_log("ui: save request", out->err, out->raw);
    }
    return true;
}

// ---- the notice ----------------------------------------------------------------------------------------------------

void us_ui_notice(uint32_t text) {
    s.notice = text;
    s.notice_frames = US_BUDGET_UI_NOTICE_FRAMES;
}

void us_ui_notice_tick(void) {
    s.notice_frames -= s.notice_frames > 0u ? 1u : 0u;
}

void us_ui_notice_prims(us_ui_prims_t *l) {
    uint32_t text = s.notice;
    if (s.running) {
        text = is_save(s.op) ? US_UI_TEXT_SAVING : US_UI_TEXT_LOADING; // no dialog of the system's: ours
    } else if (s.running || s.notice_frames == 0u) {
        return;
    }
    const int32_t x = (int32_t)US_BUDGET_UI_NOTICE_X;
    const int32_t y = (int32_t)US_BUDGET_UI_NOTICE_Y;
    const int32_t w = (int32_t)(US_BUDGET_UI_ERROR_TEXT_W + 2u * US_BUDGET_UI_NOTICE_PAD_X);
    us_ui_prims_fill(
        l, (us_gpu_rect_t){(int16_t)x, (int16_t)y, (int16_t)(x + w), (int16_t)(y + (int32_t)US_BUDGET_UI_NOTICE_H)},
        US_BUDGET_UI_NOTICE_COLOUR);
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, text, x + (int32_t)US_BUDGET_UI_NOTICE_PAD_X,
                          y + (int32_t)US_BUDGET_UI_NOTICE_PAD_Y, US_UI_FULL);
}

// ---- the error screen ----------------------------------------------------------------------------------------------

uint32_t us_ui_text_button(uint32_t id) {
    return id + (us_ui_cross() ? 1u : 0u);
}

uint32_t us_ui_error_text(us_err_t err) {
    const uint32_t code = (uint32_t)(-(int32_t)err);
    const uint32_t f = code >> 8u;
    const uint32_t n = code & 0xFFu;
    if (err >= US_OK || f >= 16u || n >= 16u) {
        return UINT32_MAX; // no such text: nothing drawn
    }
    return us_ui_text_button(US_UI_TEXT_ERRORS + 2u * (16u * f + n));
}

void us_ui_error_open(us_err_t err, const us_key_site_t *site) {
    s.err = err;
    s.has_site = site != NULL;
    s.site = site != NULL ? *site : (us_key_site_t){0};
}

uint32_t us_ui_error_input(const us_ui_keys_t *k) {
    if ((k->pressed & US_PAD_CONFIRM) == 0u) {
        return 0;
    }
    return us_err_severity(s.err) == US_ERR_SEVERITY_RETRY ? US_UI_REQ_RETRY : US_UI_REQ_QUIT;
}

void us_ui_error_prims(us_ui_prims_t *l) {
    const us_gpu_rect_t screen = {0, 0, (int16_t)US_VRAM_SCREEN_W, (int16_t)US_VRAM_SCREEN_H};
    us_ui_prims_fill(l, screen, US_BUDGET_UI_ERROR_BACKDROP);
    const int32_t x = (int32_t)US_BUDGET_UI_ERROR_TEXT_X;
    const int32_t digits = x + (int32_t)US_BUDGET_UI_ERROR_LABEL_W;
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, us_ui_error_text(s.err), x, (int32_t)US_BUDGET_UI_ERROR_TEXT_Y,
                          US_UI_FULL);
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, US_UI_TEXT_CODE, x, (int32_t)US_BUDGET_UI_ERROR_CODE_Y, US_UI_FULL);
    us_ui_prims_hex(l, (uint32_t)(-(int32_t)s.err), CODE_DIGITS, digits, (int32_t)US_BUDGET_UI_ERROR_CODE_Y);
    if (s.has_site) {
        const int32_t y = (int32_t)US_BUDGET_UI_ERROR_SITE_Y;
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, US_UI_TEXT_SITE, x, y, US_UI_FULL);
        us_ui_prims_hex(l, s.site.file, FILE_DIGITS, digits, y);
        us_ui_prims_hex(l, s.site.src, OFFSET_DIGITS,
                        digits + (int32_t)((FILE_DIGITS + 1u) * US_BUDGET_UI_ERROR_DIGIT_PITCH), y);
    }
    const uint32_t prompt = us_err_severity(s.err) == US_ERR_SEVERITY_RETRY ? US_UI_TEXT_RETRY : US_UI_TEXT_QUIT;
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, us_ui_text_button(prompt), x, (int32_t)US_BUDGET_UI_ERROR_PROMPT_Y,
                          US_UI_FULL);
}
