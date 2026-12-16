// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The player's configuration (ADR-0082, ui.md sections 2 and 4, script.md sections 5-7): the copy's config rows but
// its display mode, which the PSP has none of (ruling LR-286 (c); the copy's settings 0c1564e2cb5ec77f:162-411 and
// :484, their first boot's values :421-444): the message window's transparency (the original's option of
// runtime.text.params.window_transparency_steps steps, ruling LR-126), text speed and auto wait (an index of the script
// directory's speed table and auto table), skip unread, skip and auto after a choice (the copy's first button: the mode
// the choice suspended goes on; its second: the choice leaves it off, b566d4fa0f3a2c1c:263-311), screen effects (on at
// first boot), voice stop (advancing past a line stops its voice; off at first boot: voices play to their end,
// a99abe5292620a89:287-305), the master volume and those of music, SE and voice (each played at its own level less what
// the master takes away: max(0, own + master - full), the copy's mix 1e8e670b4402f093:48-92), a voice switch per
// speaker of the voice mute table (the copy's nine buttons, each greyed until its global flag is set: :133-136,
// :415-419), and the button layout (only the default of ui.md section 1 until the owner's review, so the screen has no
// row for it). The first boot's settings are the copy's own defaults (runtime.play.params text_speed_default,
// auto_wait_default, runtime.text.params window_transparency_default; volumes full).
// The config screen is drawn from the copy's art where the package holds it (ui_menuart.c; ruling LR-261): its
// background and its widgets showing the settings (a choice of two its chosen button, a slider its squares on up to the
// value, a speaker's button on, off or greyed), its rows selected in the copy's order under a band of
// runtime.ui.params.art cursor, the speakers' row a button at a time (left and right move along it, Confirm switches
// it). Else it is a list of ui_list.c's buttons, one row each in the same order, its label left and its value at
// value_x (the ON or OFF text, or a bar of its steps). Left and right step the value, every change handed over at once
// (US_UI_REQ_CONFIG). The system record's `config` section ([save.system], owner ui) stores the settings, a muted
// speaker by its key, never by its index (formats.toml [script.character]): layout version 3, u32 text speed, u32 auto
// wait, u8 music, SE and voice steps, u8 flags (bit 0 skip unread, bit 1 effects, bit 2 voice stop, bit 3 a choice
// stops skip, bit 4 a choice stops auto), u8 layout, u8 window transparency, u8 master steps, a byte of zero, u32 muted
// speakers, then each one's u64 key. Layout 2, the one before it, is read too: its byte where 3 keeps the master was
// zero, its flags the first two, its muted keys named voice prefixes (dropped: the table now names speakers).

#include "audio/audio.h"
#include "base/us_assert.h"
#include "ui/ui_int.h"

// The section's layout version, and the oldest it reads.
#define VERSION 3u
#define OLDEST  2u
// The flags byte's bits.
#define FLAG_SKIP_UNREAD 1u
#define FLAG_EFFECTS     2u
#define FLAG_VOICE_STOP  4u
#define FLAG_STOPS_SKIP  8u
#define FLAG_STOPS_AUTO  16u
#define FLAGS            (FLAG_SKIP_UNREAD | FLAG_EFFECTS | FLAG_VOICE_STOP | FLAG_STOPS_SKIP | FLAG_STOPS_AUTO)
#define FLAGS_2          (FLAG_SKIP_UNREAD | FLAG_EFFECTS)
#define STEPS            US_BUDGET_UI_CONFIG_VOLUME_STEPS
#define AUTOS            US_FORMATS_SCRIPT_HEADER_AUTO_TABLE_ENTRIES
#define WINDOWS          US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS
#define SPEAKERS_MAX     32u // the speakers the frame's bits name
_Static_assert(STEPS >= 1u && STEPS <= 255u, "a volume's steps fit its byte");
_Static_assert(WINDOWS >= 2u && WINDOWS <= 256u && US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT < WINDOWS,
               "the window's transparency fits its byte, its first boot's setting among its steps");
_Static_assert(US_BUDGET_PLAY_AUTO_WAIT_DEFAULT < AUTOS, "the first boot's auto wait is in the auto table");

// The rows of the settings, numbered as formats.toml ui.art.settings names them; then one per speaker.
enum {
    ROW_SPEED,
    ROW_AUTO,
    ROW_WINDOW,
    ROW_SKIP_UNREAD,
    ROW_EFFECTS,
    ROW_MUSIC,
    ROW_SE,
    ROW_VOICE,
    ROW_VOICE_STOP,
    ROW_SKIP_AFTER,
    ROW_AUTO_AFTER,
    ROW_MASTER,
    ROWS_FIXED
};
_Static_assert(US_FORMATS_UI_ART_SETTINGS_TEXT_SPEED == ROW_SPEED && US_FORMATS_UI_ART_SETTINGS_AUTO_WAIT == ROW_AUTO &&
                   US_FORMATS_UI_ART_SETTINGS_WINDOW == ROW_WINDOW &&
                   US_FORMATS_UI_ART_SETTINGS_SKIP_UNREAD == ROW_SKIP_UNREAD &&
                   US_FORMATS_UI_ART_SETTINGS_EFFECTS == ROW_EFFECTS && US_FORMATS_UI_ART_SETTINGS_MUSIC == ROW_MUSIC &&
                   US_FORMATS_UI_ART_SETTINGS_SE == ROW_SE && US_FORMATS_UI_ART_SETTINGS_VOICE == ROW_VOICE &&
                   US_FORMATS_UI_ART_SETTINGS_VOICE_STOP == ROW_VOICE_STOP &&
                   US_FORMATS_UI_ART_SETTINGS_SKIP_AFTER_CHOICE == ROW_SKIP_AFTER &&
                   US_FORMATS_UI_ART_SETTINGS_AUTO_AFTER_CHOICE == ROW_AUTO_AFTER &&
                   US_FORMATS_UI_ART_SETTINGS_MASTER == ROW_MASTER,
               "the art's settings are the config's rows");

// The rows in the copy's order, top to bottom (the speakers after them).
static const uint32_t k_order[ROWS_FIXED] = {ROW_WINDOW,     ROW_SPEED,      ROW_AUTO,    ROW_SKIP_UNREAD,
                                             ROW_SKIP_AFTER, ROW_AUTO_AFTER, ROW_EFFECTS, ROW_VOICE_STOP,
                                             ROW_MASTER,     ROW_MUSIC,      ROW_SE,      ROW_VOICE};
#define ART_ROWS   (ROWS_FIXED + 1u) // the art screen's rows: the settings', then the speakers' row
#define ART_SPEEDS 5u         // the copy's speed and auto wait sliders: their table's first five (its own values)
#define NO_ROW     UINT32_MAX // no row's value changes

typedef struct state_t {
    us_ui_config_t cfg;
    uint32_t vol[4];      // music, SE, voice, master in steps
    uint8_t *mutes;       // a bit per speaker of the table: muted
    const uint8_t *chars; // the table's records
    uint32_t chars_n;
    uint32_t speeds;
    uint32_t speakers; // bit k: speaker k may be switched (us_ui_frame_t speakers)
    us_ui_list_t list;
    uint32_t art_row;     // the art screen's selected row (an index of k_order, ROWS_FIXED the speakers')
    uint32_t art_speaker; // the art screen's selected speaker on its row
} state_t;

static state_t s;

// A volume's level from its steps.
static uint32_t level(uint32_t steps) {
    return steps * US_AUDIO_LEVEL_FULL / STEPS;
}

// The levels audio plays at: each volume's less what the master takes away (the copy's mix).
static void levels(void) {
    const uint32_t master = level(s.vol[3]);
    uint32_t *out[3] = {&s.cfg.music, &s.cfg.se, &s.cfg.voice};
    for (uint32_t i = 0; i < 3u; i++) {
        const uint32_t own = level(s.vol[i]);
        *out[i] = own + master > US_AUDIO_LEVEL_FULL ? own + master - US_AUDIO_LEVEL_FULL : 0u;
    }
}

static bool muted(uint32_t i) {
    return (((uint32_t)s.mutes[i / 8u] >> (i % 8u)) & 1u) != 0u;
}

static void set_muted(uint32_t i, bool on) {
    const uint32_t bit = 1u << (i % 8u);
    const uint32_t byte = s.mutes[i / 8u];
    s.mutes[i / 8u] = (uint8_t)(on ? byte | bit : byte & ~bit);
}

// Speaker i's key.
static uint64_t key_of(uint32_t i) {
    us_script_character_t c;
    us_script_character_read(s.chars + (size_t)i * sizeof(us_script_character_t), &c);
    return c.key;
}

// The index of the speaker with `key`; false when the table has none.
static bool find(uint64_t key, uint32_t *i) {
    for (uint32_t k = 0; k < s.chars_n; k++) {
        if (key_of(k) == key) {
            *i = k;
            return true;
        }
    }
    return false;
}

// Whether speaker `k` may be switched now.
static bool speaker_able(uint32_t k) {
    return k < SPEAKERS_MAX && ((s.speakers >> k) & 1u) != 0u;
}

us_err_t us_ui_config_init(const us_ui_setup_t *setup, us_mem_arena_t *arena) {
    US_ASSERT(setup->speeds >= 1u && setup->character_count <= SPEAKERS_MAX);
    s = (state_t){.chars = setup->characters, .chars_n = setup->character_count, .speeds = setup->speeds};
    void *bits = NULL;
    const uint32_t bytes = (setup->character_count + 7u) / 8u;
    if (bytes > 0u) {
        const us_err_t err = us_mem_arena_take(arena, bytes, 1u, &bits);
        if (err != US_OK) {
            return err;
        }
    }
    s.mutes = bits;
    for (uint32_t i = 0; i < bytes; i++) {
        s.mutes[i] = 0;
    }
    const uint32_t speed = US_BUDGET_PLAY_TEXT_SPEED_DEFAULT;
    s.cfg = (us_ui_config_t){.text_speed = speed < s.speeds ? speed : s.speeds - 1u,
                             .auto_wait = US_BUDGET_PLAY_AUTO_WAIT_DEFAULT,
                             .window = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT,
                             .effects = true};
    s.vol[0] = s.vol[1] = s.vol[2] = s.vol[3] = STEPS;
    levels();
    const us_save_section_t section = {.name = "config",
                                       .version = VERSION,
                                       .oldest = OLDEST,
                                       .write = us_ui_config_write,
                                       .read = us_ui_config_read,
                                       .ctx = NULL};
    us_save_register(US_SAVE_SYSTEM, &section);
    return US_OK;
}

const us_ui_config_t *us_ui_config(void) {
    return &s.cfg;
}

bool us_ui_voice_muted(uint32_t character) {
    return character < s.chars_n && muted(character);
}

uint32_t us_ui_speaker_flag(uint32_t k) {
    for (uint32_t i = 0; i < us_ui_menuart_count(); i++) {
        const us_ui_art_t *it = us_ui_menuart_item(i);
        if (it->role == US_FORMATS_UI_ART_ROLES_CONFIG_VOICE && it->arg0 == k) {
            return it->arg1;
        }
    }
    return UINT32_MAX;
}

void us_ui_config_speakers(uint32_t speakers) {
    s.speakers = speakers;
}

void us_ui_config_write(us_serial_t *w, void *ctx) {
    (void)ctx;
    us_serial_put_u32(w, s.cfg.text_speed);
    us_serial_put_u32(w, s.cfg.auto_wait);
    for (uint32_t i = 0; i < 3u; i++) {
        us_serial_put_u8(w, (uint8_t)s.vol[i]);
    }
    const uint32_t flags = (s.cfg.skip_unread ? FLAG_SKIP_UNREAD : 0u) | (s.cfg.effects ? FLAG_EFFECTS : 0u) |
                           (s.cfg.voice_stop ? FLAG_VOICE_STOP : 0u) |
                           (s.cfg.choice_stops_skip ? FLAG_STOPS_SKIP : 0u) |
                           (s.cfg.choice_stops_auto ? FLAG_STOPS_AUTO : 0u);
    us_serial_put_u8(w, (uint8_t)flags);
    us_serial_put_u8(w, (uint8_t)s.cfg.layout);
    us_serial_put_u8(w, (uint8_t)s.cfg.window);
    us_serial_put_u8(w, (uint8_t)s.vol[3]);
    us_serial_put_u8(w, 0);
    uint32_t n = 0;
    for (uint32_t i = 0; i < s.chars_n; i++) {
        n += muted(i) ? 1u : 0u;
    }
    us_serial_put_u32(w, n);
    for (uint32_t i = 0; i < s.chars_n; i++) {
        if (muted(i)) {
            us_serial_put_u64(w, key_of(i));
        }
    }
}

us_err_t us_ui_config_read(us_serial_t *r, bool apply, void *ctx) {
    (void)ctx;
    return us_ui_config_read_layout(r, apply, us_save_read_version());
}

// A section's settings before the muted speakers, as read.
typedef struct fixed_t {
    uint32_t speed;
    uint32_t wait;
    uint32_t vol[4];
    uint32_t flags;
    uint32_t layout;
    uint32_t window;
} fixed_t;

// Reads the settings before the muted speakers of layout `now` (this build's) or the one before it; false where one is
// out of its range (or the reader ran out).
static bool read_fixed(us_serial_t *r, bool now, fixed_t *f) {
    f->speed = us_serial_get_u32(r);
    f->wait = us_serial_get_u32(r);
    bool loud = true;
    for (uint32_t i = 0; i < 3u; i++) {
        f->vol[i] = us_serial_get_u8(r);
        loud = loud && f->vol[i] <= STEPS;
    }
    f->flags = us_serial_get_u8(r);
    f->layout = us_serial_get_u8(r);
    f->window = us_serial_get_u8(r);
    const uint32_t master = us_serial_get_u8(r); // the layout before: a byte of zero
    const uint32_t zero = us_serial_get_u8(r);
    f->vol[3] = now ? master : STEPS;
    return r->err == US_OK && f->speed < s.speeds && f->wait < AUTOS && loud && f->vol[3] <= STEPS &&
           (f->flags & ~(now ? FLAGS : FLAGS_2)) == 0u && f->layout == 0u && f->window < WINDOWS &&
           (now || master == 0u) && zero == 0u;
}

// Reads the `n` muted speakers' keys (of the layout before: voice prefixes, dropped), muting each with `apply`.
static us_err_t read_mutes(us_serial_t *r, bool apply, bool now, uint32_t n) {
    for (uint32_t k = 0; k < n; k++) {
        const uint64_t key = us_serial_get_u64(r);
        uint32_t i = 0;
        if (r->err != US_OK) {
            return US_E_SAVE_CORRUPT;
        }
        if (!now) {
            continue; // the layout before named voice prefixes: dropped
        }
        if (!find(key, &i)) {
            US_ASSERT(!apply); // a section that passed its check holds only keys of the table
            return US_E_SAVE_REVISION;
        }
        if (apply) {
            set_muted(i, true);
        }
    }
    return US_OK;
}

us_err_t us_ui_config_read_layout(us_serial_t *r, bool apply, uint32_t version) {
    US_ASSERT(version >= OLDEST && version <= VERSION);
    const bool now = version == VERSION;
    fixed_t f;
    const bool good = read_fixed(r, now, &f);
    const uint32_t n = us_serial_get_u32(r);
    if (!good || r->err != US_OK || n > s.chars_n) {
        return US_E_SAVE_CORRUPT;
    }
    for (uint32_t i = 0; apply && i < s.chars_n; i++) {
        set_muted(i, false);
    }
    const us_err_t err = read_mutes(r, apply, now, n);
    if (err != US_OK || !apply) {
        return err;
    }
    s.cfg.text_speed = f.speed;
    s.cfg.auto_wait = f.wait;
    s.cfg.skip_unread = (f.flags & FLAG_SKIP_UNREAD) != 0u;
    s.cfg.effects = (f.flags & FLAG_EFFECTS) != 0u;
    s.cfg.voice_stop = (f.flags & FLAG_VOICE_STOP) != 0u;
    s.cfg.choice_stops_skip = (f.flags & FLAG_STOPS_SKIP) != 0u;
    s.cfg.choice_stops_auto = (f.flags & FLAG_STOPS_AUTO) != 0u;
    s.cfg.layout = f.layout;
    s.cfg.window = f.window;
    for (uint32_t i = 0; i < 4u; i++) {
        s.vol[i] = f.vol[i];
    }
    levels();
    us_ui_request(US_UI_REQ_CONFIG);
    return US_OK;
}

// ---- the screen ----------------------------------------------------------------------------------------------------

// The setting row (or ROWS_FIXED + speaker) shown in place `i` of the provisional list.
static uint32_t list_row(uint32_t i) {
    return i < ROWS_FIXED ? k_order[i] : i;
}

// Whether the provisional list's places may be taken (a speaker whose flag is not set may not), into `out`.
static void list_able(bool *out) {
    for (uint32_t i = 0; i < ROWS_FIXED + s.chars_n; i++) {
        out[i] = i < ROWS_FIXED || speaker_able(i - ROWS_FIXED);
    }
}

void us_ui_config_open(void) {
    us_ui_list_start(&s.list, ROWS_FIXED + s.chars_n, NULL);
    s.art_row = 0;
    s.art_speaker = 0;
}

// The value of row `row` as the copy keeps it (a choice: its button's index), its greatest value in *max (a switch:
// 1).
static uint32_t value(uint32_t row, uint32_t *max) {
    *max = 1u;
    switch (row) {
    case ROW_SPEED:
        *max = s.speeds - 1u;
        return s.cfg.text_speed;
    case ROW_AUTO:
        *max = AUTOS - 1u;
        return s.cfg.auto_wait;
    case ROW_WINDOW:
        *max = WINDOWS - 1u;
        return s.cfg.window;
    case ROW_SKIP_UNREAD:
        return s.cfg.skip_unread ? 1u : 0u;
    case ROW_EFFECTS:
        return s.cfg.effects ? 1u : 0u;
    case ROW_VOICE_STOP:
        return s.cfg.voice_stop ? 1u : 0u;
    case ROW_SKIP_AFTER:
        return s.cfg.choice_stops_skip ? 1u : 0u;
    case ROW_AUTO_AFTER:
        return s.cfg.choice_stops_auto ? 1u : 0u;
    case ROW_MUSIC:
    case ROW_SE:
    case ROW_VOICE:
        *max = STEPS;
        return s.vol[row - ROW_MUSIC];
    case ROW_MASTER:
        *max = STEPS;
        return s.vol[3];
    default:
        return muted(row - ROWS_FIXED) ? 0u : 1u; // a speaker's voice: on unless muted
    }
}

// Sets row `row` to `v` (within its range).
static void set(uint32_t row, uint32_t v) {
    switch (row) {
    case ROW_SPEED:
        s.cfg.text_speed = v;
        break;
    case ROW_AUTO:
        s.cfg.auto_wait = v;
        break;
    case ROW_WINDOW:
        s.cfg.window = v;
        break;
    case ROW_SKIP_UNREAD:
        s.cfg.skip_unread = v != 0u;
        break;
    case ROW_EFFECTS:
        s.cfg.effects = v != 0u;
        break;
    case ROW_VOICE_STOP:
        s.cfg.voice_stop = v != 0u;
        break;
    case ROW_SKIP_AFTER:
        s.cfg.choice_stops_skip = v != 0u;
        break;
    case ROW_AUTO_AFTER:
        s.cfg.choice_stops_auto = v != 0u;
        break;
    case ROW_MUSIC:
    case ROW_SE:
    case ROW_VOICE:
        s.vol[row - ROW_MUSIC] = v;
        levels();
        break;
    case ROW_MASTER:
        s.vol[3] = v;
        levels();
        break;
    default:
        set_muted(row - ROWS_FIXED, v == 0u);
        break;
    }
}

// Whether row `row` is a switch (ON or OFF).
static bool is_switch(uint32_t row) {
    return row == ROW_SKIP_UNREAD || row == ROW_EFFECTS || row == ROW_VOICE_STOP || row == ROW_SKIP_AFTER ||
           row == ROW_AUTO_AFTER || row >= ROWS_FIXED;
}

// Whether switch row `row` at value `v` shows ON: skip and auto after a choice while the mode goes on (the copy's
// first button), every other while set.
static bool shows_on(uint32_t row, uint32_t v) {
    return row == ROW_SKIP_AFTER || row == ROW_AUTO_AFTER ? v == 0u : v != 0u;
}

// The art screen's speakers' row: the selected speaker moved by `dir` (-1, +1) to the next one that may be switched;
// false when none may.
static bool speaker_move(int32_t dir) {
    for (uint32_t n = 1; n <= s.chars_n; n++) {
        const uint32_t k = (uint32_t)((int32_t)s.art_speaker + dir * (int32_t)n + (int32_t)s.chars_n * 2) % s.chars_n;
        if (speaker_able(k)) {
            s.art_speaker = k;
            return true;
        }
    }
    return false;
}

// The art screen's input: up and down move among its rows (the speakers' row only while one may be switched), left and
// right along the speakers' row; the row whose value changes, NO_ROW for none.
static uint32_t art_input(const us_ui_keys_t *k) {
    const bool speakers = s.chars_n > 0u && (speaker_able(s.art_speaker) || speaker_move(1));
    if ((k->fired & US_PAD_UP) != 0u && s.art_row > 0u) {
        s.art_row--;
    } else if ((k->fired & US_PAD_DOWN) != 0u && s.art_row + 1u < (speakers ? ART_ROWS : ROWS_FIXED)) {
        s.art_row++;
    }
    if (s.art_row < ROWS_FIXED) {
        return k_order[s.art_row];
    }
    if ((k->fired & US_PAD_LEFT) != 0u) {
        (void)speaker_move(-1);
    } else if ((k->fired & US_PAD_RIGHT) != 0u) {
        (void)speaker_move(1);
    }
    return (k->pressed & US_PAD_CONFIRM) != 0u ? ROWS_FIXED + s.art_speaker : NO_ROW;
}

bool us_ui_config_input(const us_ui_keys_t *k, bool art) {
    if ((k->pressed & US_PAD_CANCEL) != 0u) {
        return true;
    }
    uint32_t row = 0;
    bool flip = false; // a switch flips at Confirm, left or right
    if (art) {
        row = art_input(k);
        if (row == NO_ROW) {
            return false;
        }
        flip =
            row >= ROWS_FIXED || (k->fired & (US_PAD_LEFT | US_PAD_RIGHT)) != 0u || (k->pressed & US_PAD_CONFIRM) != 0u;
    } else {
        bool ok[ROWS_FIXED + SPEAKERS_MAX];
        list_able(ok);
        us_ui_list_input(&s.list, k, ok);
        row = list_row(s.list.selected);
        flip = (k->fired & (US_PAD_LEFT | US_PAD_RIGHT)) != 0u || (k->pressed & US_PAD_CONFIRM) != 0u;
    }
    uint32_t max = 0;
    const uint32_t v = value(row, &max);
    if (art && (row == ROW_SPEED || row == ROW_AUTO)) {
        max = ART_SPEEDS - 1u; // the copy's sliders: its config's own values
    }
    uint32_t to = v;
    if (is_switch(row)) {
        to = flip ? 1u - v : v;
    } else if ((k->fired & US_PAD_LEFT) != 0u && v > 0u) {
        to = v - 1u;
    } else if ((k->fired & US_PAD_RIGHT) != 0u && v < max) {
        to = v + 1u;
    }
    if (to != v) {
        set(row, to);
        us_ui_request(US_UI_REQ_CONFIG);
    }
    return false;
}

// The label of row `row`.
static uint32_t label(uint32_t row) {
    static const uint32_t fixed[ROWS_FIXED] = {US_UI_TEXT_TEXT_SPEED,
                                               US_UI_TEXT_AUTO_WAIT,
                                               US_UI_TEXT_WINDOW,
                                               US_UI_TEXT_SKIP_UNREAD,
                                               US_UI_TEXT_EFFECTS,
                                               US_UI_TEXT_MUSIC,
                                               US_UI_TEXT_SE,
                                               US_UI_TEXT_VOICE,
                                               US_UI_TEXT_VOICE_STOP,
                                               US_UI_TEXT_SKIP_AFTER_CHOICE,
                                               US_UI_TEXT_AUTO_AFTER_CHOICE,
                                               US_UI_TEXT_MASTER};
    return row < ROWS_FIXED ? fixed[row] : (uint32_t)US_UI_TEXT_CHARACTERS + (row - ROWS_FIXED);
}

// The value item `it` of the art shows: a choice's button chosen, a slider's squares on (the window, the speeds: up to
// and with the value's; a volume: below its steps).
static bool art_on(const us_ui_art_t *it, uint32_t *squares) {
    uint32_t max = 0;
    const uint32_t v = value(it->arg0, &max);
    *squares = 0;
    if (it->role == US_FORMATS_UI_ART_ROLES_CONFIG_CHOICE) {
        return v == it->arg1;
    }
    const bool volume = (it->arg0 >= ROW_MUSIC && it->arg0 <= ROW_VOICE) || it->arg0 == ROW_MASTER;
    *squares = volume ? v : v + 1u;
    return true;
}

// The band of runtime.ui.params.art cursor under item `it` (the selected row's first widget: across the screen; the
// selected speaker: around its button).
static void art_cursor(us_ui_prims_t *l, const us_ui_art_t *it, bool across) {
    const int32_t x0 = across ? 4 : it->x - 2;
    const int32_t x1 = across ? (int32_t)US_VRAM_SCREEN_W - 4 : it->x + (int32_t)it->w + 2;
    us_ui_prims_fill(
        l, (us_gpu_rect_t){(int16_t)x0, (int16_t)(it->y - 2), (int16_t)x1, (int16_t)(it->y + (int32_t)it->h + 2)},
        US_BUDGET_UI_ART_CURSOR);
}

// The cursor's bands: the selected row's across the screen under its widgets, or the selected speaker's around its
// button.
static void art_cursors(us_ui_prims_t *l) {
    const bool on_speakers = s.art_row >= ROWS_FIXED;
    const uint32_t selected = on_speakers ? NO_ROW : k_order[s.art_row];
    for (uint32_t k = 0; k < us_ui_menuart_count(); k++) {
        const us_ui_art_t *it = us_ui_menuart_item(k);
        const bool first = it->state == 0u && (it->role == US_FORMATS_UI_ART_ROLES_CONFIG_SLIDER ||
                                               (it->role == US_FORMATS_UI_ART_ROLES_CONFIG_CHOICE && it->arg1 == 0u));
        if (first && it->arg0 == selected) {
            art_cursor(l, it, true);
        }
        if (on_speakers && it->role == US_FORMATS_UI_ART_ROLES_CONFIG_VOICE && it->state == 0u &&
            it->arg0 == s.art_speaker) {
            art_cursor(l, it, false);
        }
    }
}

// Item `k` (`it`) as the settings show it: a speaker's button on, off, or greyed until its flag is set; a choice's
// button in its state; a slider's squares on up to its value (this item the square off, state 0, or on, state 1).
static void art_widget(us_ui_prims_t *l, uint32_t k, const us_ui_art_t *it) {
    if (it->role == US_FORMATS_UI_ART_ROLES_CONFIG_VOICE) {
        const uint32_t st = !speaker_able(it->arg0) ? 2u : us_ui_voice_muted(it->arg0) ? 0u : 1u;
        if (it->state == st) {
            us_ui_prims_art(l, k, it->x, it->y, US_UI_FULL);
        }
        return;
    }
    uint32_t squares = 0;
    const bool on = art_on(it, &squares);
    if (it->role == US_FORMATS_UI_ART_ROLES_CONFIG_CHOICE) {
        if (it->state == (on ? 1u : 0u)) {
            us_ui_prims_art(l, k, it->x, it->y, US_UI_FULL);
        }
        return;
    }
    const uint32_t n = it->arg1 & 0xFFu;
    const int32_t step = (int32_t)(it->arg1 >> 8u);
    for (uint32_t i = 0; i < n; i++) {
        if ((i < squares) == (it->state == 1u)) {
            us_ui_prims_art(l, k, it->x + step * (int32_t)i, it->y, US_UI_FULL);
        }
    }
}

// The config from the copy's art (see the module text); false where an item lacks its art.
static bool art_prims(us_ui_prims_t *l) {
    const int32_t bg = us_ui_menuart_find(US_FORMATS_UI_ART_ROLES_CONFIG_BG, 0u);
    if (bg < 0) {
        return false;
    }
    const us_ui_art_t *b = us_ui_menuart_item((uint32_t)bg);
    us_ui_prims_art(l, (uint32_t)bg, b->x, b->y, US_UI_FULL);
    art_cursors(l);
    for (uint32_t k = 0; k < us_ui_menuart_count(); k++) {
        const us_ui_art_t *it = us_ui_menuart_item(k);
        if (it->role == US_FORMATS_UI_ART_ROLES_CONFIG_VOICE || it->role == US_FORMATS_UI_ART_ROLES_CONFIG_CHOICE ||
            it->role == US_FORMATS_UI_ART_ROLES_CONFIG_SLIDER) {
            art_widget(l, k, it);
        }
    }
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, US_UI_TEXT_HINT_CONFIG + (us_ui_cross() ? 1u : 0u),
                          US_BUDGET_UI_ART_HINT_X, US_BUDGET_UI_ART_HINT_Y, US_UI_FULL);
    return true;
}

void us_ui_config_prims(us_ui_prims_t *l, bool art) {
    const uint32_t mark = l->n;
    if (art && art_prims(l)) {
        return;
    }
    l->n = mark;
    const us_gpu_rect_t screen = {0, 0, (int16_t)US_VRAM_SCREEN_W, (int16_t)US_VRAM_SCREEN_H};
    us_ui_prims_fill(l, screen, US_BUDGET_UI_MENU_DIM);
    bool ok[ROWS_FIXED + SPEAKERS_MAX];
    list_able(ok);
    const uint32_t shown = us_ui_list_shown(&s.list);
    for (uint32_t i = 0; i < shown; i++) {
        const uint32_t place = s.list.first + i;
        const uint32_t row = list_row(place);
        const uint32_t level = ok[place] ? US_UI_FULL : US_BUDGET_UI_MENU_DISABLED_LEVEL;
        int32_t x = 0;
        int32_t y = 0;
        us_ui_list_frame(&s.list, i, US_UI_FULL, l, &x, &y);
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, label(row), x, y, level);
        const us_gpu_rect_t b = us_ui_list_button(&s.list, i);
        const int32_t vx = b.x0 + (int32_t)US_BUDGET_UI_CONFIG_VALUE_X;
        uint32_t max = 0;
        const uint32_t v = value(row, &max);
        if (is_switch(row)) {
            (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, shows_on(row, v) ? US_UI_TEXT_ON : US_UI_TEXT_OFF, vx, y, level);
            continue;
        }
        const int32_t top = b.y0 + (b.y1 - b.y0 - (int32_t)US_BUDGET_UI_CONFIG_BAR_H) / 2;
        const int32_t bottom = top + (int32_t)US_BUDGET_UI_CONFIG_BAR_H;
        const int32_t full =
            max > 0u ? (int32_t)(US_BUDGET_UI_CONFIG_BAR_W * v / max) : (int32_t)US_BUDGET_UI_CONFIG_BAR_W;
        us_ui_prims_fill(l, (us_gpu_rect_t){(int16_t)vx, (int16_t)top, (int16_t)(vx + full), (int16_t)bottom},
                         US_BUDGET_UI_CONFIG_BAR_COLOUR);
        us_ui_prims_fill(l,
                         (us_gpu_rect_t){(int16_t)(vx + full), (int16_t)top,
                                         (int16_t)(vx + (int32_t)US_BUDGET_UI_CONFIG_BAR_W), (int16_t)bottom},
                         US_BUDGET_UI_CONFIG_BAR_BACK);
    }
}
