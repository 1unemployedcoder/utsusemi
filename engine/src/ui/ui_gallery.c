// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: the copy's gallery as its system programs show it (census 8ba14d69f5ae208f, 01b1723b5f91e89c,
// cited below), ui.md section 2 Gallery, ADR-0075, ADR-0076.
// The gallery (ui.md section 2 Gallery): the CG pages and the scene replay's pages of the converter's definition
// (formats.toml [ui.gallery]), and a CG entry's viewer. A CG entry may be taken once any of its pictures was seen: any
// original command that shows the picture has run (its bits in the seen registry, ADR-0075), as the original's registry
// of seen names is filled by those commands' picture loads (7984b8d75d0e287d:429-445); a replay once its global flag is
// set (the list's 0x13a, 7984b8d75d0e287d:390-413). A page shows its background and tabs (the copy's art items), every
// entry it holds, one that may be taken as its thumbnail (its second state under the cursor), a locked one as its frame
// alone (8ba14d69f5ae208f:433-437). The viewer shows the entry's seen pictures in order at the game's scale, the
// screen's band of each centred (the owner's rule: the game scale with centre crop, 3/8), the D-pad panning over what
// the screen cuts off as the copy's mouse drag does (8ba14d69f5ae208f:233-280), a picture wider or taller than the
// copy's screen panning by itself first (:172-204: 10 ms a source px); each picture crossfades from the one before
// (from black for the first), the gallery fading out before it and in after it (:40-42, :89-101, :146-218), all of them
// at once with screen effects off (sub_184a). The pictures come through the cache: preloaded pinned when first wanted,
// needed every frame they are drawn, released when no longer wanted.

#include "base/us_assert.h"
#include "cache/cache.h"
#include "gen/us_ops.h"
#include "pack/pack.h"
#include "ui/ui_int.h"

#define HEAD     ((uint32_t)sizeof(us_ui_gallery_t))
#define ENTRY    ((uint32_t)sizeof(us_ui_gallery_entry_t))
#define REPLAY   ((uint32_t)sizeof(us_ui_gallery_replay_t))
#define CONTENT  ((uint32_t)sizeof(us_ui_gallery_content_t))
#define TRACK    ((uint32_t)sizeof(us_ui_gallery_track_t))
#define CONTENTS US_BUDGET_UI_GALLERY_CONTENTS_MAX
#define SCREEN_W ((int32_t)US_VRAM_SCREEN_W)
#define SCREEN_H ((int32_t)US_VRAM_SCREEN_H)
#define WANTS    3u // the viewer's pictures at once: the shown, the one it crossfades from, the next
#define SHEETS   4u // the thumbnail sheets of one page, at most
#define BLACK    0xFF000000u
#define DIRS     (US_PAD_UP | US_PAD_DOWN | US_PAD_LEFT | US_PAD_RIGHT)

// The viewer's phases: the gallery fading out, the pictures shown, the last fading out.
enum { OUT = 0, SHOW = 1, CLOSE = 2 };

typedef struct state_t {
    const uint8_t *def; // NULL: no gallery
    us_ui_gallery_t head;
    uint32_t at_replays, at_contents, at_tracks, at_bits; // the runs' offsets
    // the pages
    bool replay;
    uint32_t page;
    int32_t sel; // the selected entry's (or replay's) record, -1: none may be taken on the page
    uint32_t unit;
    uint32_t sheet[SHEETS];
    const us_cache_pic_t *sheet_pic[SHEETS];
    uint32_t sheets;
    bool sheets_refused; // the cache refused a sheet of the open page: its provisional draw until it opens again
    uint32_t fade_in;    // frames of the gallery's fade in after the viewer (counted down)
    // the viewer
    uint32_t list[CONTENTS]; // the entry's seen pictures' records, in order
    uint32_t count;
    uint32_t at;
    uint32_t phase;
    uint32_t frames; // frames in the phase (in SHOW: since the shown picture began fading in)
    uint32_t from;   // the picture the shown one crossfades from (0: black)
    int32_t from_x;  // and where it was panned
    int32_t from_y;
    int32_t pan_x; // the shown picture's top-left of the screen's rectangle in its frame
    int32_t pan_y;
    bool placed; // its pan set (its size known: resident)
    bool auto_x; // its own pan runs along x (else y)
    bool auto_on;
    int32_t auto_from;
    int32_t auto_to;
    uint32_t auto_frames;
    uint32_t auto_done;
    uint32_t want[WANTS];
    const us_cache_pic_t *pic[WANTS];
    bool refused[WANTS]; // the cache refused that picture: the viewer closes rather than wait for it
    bool done;           // the viewer's close has run (us_ui_viewer_input says so once)
} state_t;

static state_t s;

// ---- the definition ------------------------------------------------------------------------------------------------

static us_ui_gallery_entry_t entry_at(uint32_t k) {
    us_ui_gallery_entry_t e;
    us_ui_gallery_entry_read(s.def + HEAD + (size_t)k * ENTRY, &e);
    return e;
}

static us_ui_gallery_replay_t replay_at(uint32_t k) {
    us_ui_gallery_replay_t r;
    us_ui_gallery_replay_read(s.def + s.at_replays + (size_t)k * REPLAY, &r);
    return r;
}

static us_ui_gallery_content_t content_at(uint32_t k) {
    us_ui_gallery_content_t c;
    us_ui_gallery_content_read(s.def + s.at_contents + (size_t)k * CONTENT, &c);
    return c;
}

static uint32_t bit_at(uint32_t k) {
    const uint8_t *p = s.def + s.at_bits + (size_t)4u * k;
    return (uint32_t)p[0] | (uint32_t)p[1] << 8u | (uint32_t)p[2] << 16u | (uint32_t)p[3] << 24u;
}

// Whether a record's place on the screen holds its w x h.
static bool on_screen(int32_t x, int32_t y, uint32_t w, uint32_t h) {
    return x >= 0 && y >= 0 && x + (int32_t)w <= SCREEN_W && y + (int32_t)h <= SCREEN_H;
}

// Whether every record of the definition lies in its runs, pages and the screen.
static bool valid(void) {
    const us_ui_gallery_t *h = &s.head;
    for (uint32_t k = 0; k < h->entries; k++) {
        const us_ui_gallery_entry_t e = entry_at(k);
        if (e.page >= h->pages || e.first + e.contents > h->contents || e.contents > CONTENTS ||
            !on_screen(e.x, e.y, h->thumb_w, h->thumb_h)) {
            return false;
        }
    }
    for (uint32_t k = 0; k < h->replays; k++) {
        const us_ui_gallery_replay_t r = replay_at(k);
        if (r.page >= h->replay_pages || r.gflag >= US_LIMIT_GFLAG || !on_screen(r.x, r.y, h->replay_w, h->replay_h)) {
            return false;
        }
    }
    for (uint32_t k = 0; k < h->contents; k++) {
        const us_ui_gallery_content_t c = content_at(k);
        if (c.first_bit + c.bit_count > h->bits || c.picture == 0u) {
            return false;
        }
    }
    return h->open_flag < US_LIMIT_GFLAG && h->music_flag < US_LIMIT_GFLAG && h->music_flag2 < US_LIMIT_GFLAG;
}

us_err_t us_ui_gallery_set(const uint8_t *def, uint32_t bytes) {
    s = (state_t){.sel = -1};
    if (def == NULL) {
        return US_OK;
    }
    if (bytes < HEAD) {
        return US_E_VM_BAD_HEADER;
    }
    us_ui_gallery_read(def, &s.head);
    const us_ui_gallery_t *h = &s.head;
    s.at_replays = HEAD + h->entries * ENTRY;
    s.at_contents = s.at_replays + h->replays * REPLAY;
    s.at_tracks = s.at_contents + h->contents * CONTENT;
    s.at_bits = s.at_tracks + h->tracks * TRACK;
    if (bytes != s.at_bits + 4u * h->bits) {
        return US_E_VM_BAD_HEADER;
    }
    s.def = def;
    if (!valid()) {
        s.def = NULL;
        return US_E_VM_BAD_HEADER;
    }
    return US_OK;
}

// ---- the unlocks ---------------------------------------------------------------------------------------------------

static bool flag_set(const us_ui_frame_t *f, uint32_t n) {
    return f->gflags != NULL && n < US_LIMIT_GFLAG && ((f->gflags[n / 32u] >> (n % 32u)) & 1u) != 0u;
}

static bool bit_set(const us_ui_frame_t *f, uint32_t b) {
    return f->seen != NULL && b < f->seen_bits && ((f->seen[b / 32u] >> (b % 32u)) & 1u) != 0u;
}

// Whether picture record `k` was seen: any command that shows it has run.
static bool content_seen(const us_ui_frame_t *f, uint32_t k) {
    const us_ui_gallery_content_t c = content_at(k);
    for (uint32_t i = 0; i < c.bit_count; i++) {
        if (bit_set(f, bit_at(c.first_bit + i))) {
            return true;
        }
    }
    return false;
}

// Whether record `k` of the open pages may be taken.
static bool open_entry(const us_ui_frame_t *f, uint32_t k) {
    if (s.replay) {
        return flag_set(f, replay_at(k).gflag);
    }
    const us_ui_gallery_entry_t e = entry_at(k);
    for (uint32_t i = 0; i < e.contents; i++) {
        if (content_seen(f, e.first + i)) {
            return true;
        }
    }
    return false;
}

bool us_ui_gallery_offered(const us_ui_frame_t *f) {
    return us_ui_gallery_pictures(f) || us_ui_gallery_music(f);
}

bool us_ui_gallery_pictures(const us_ui_frame_t *f) {
    return s.def != NULL && flag_set(f, s.head.open_flag);
}

bool us_ui_gallery_music(const us_ui_frame_t *f) {
    return s.def != NULL && s.head.tracks > 0u && (flag_set(f, s.head.music_flag) || flag_set(f, s.head.music_flag2));
}

// ---- the pages -----------------------------------------------------------------------------------------------------

// A record of the open pages: its page, place and size.
typedef struct cell_t {
    uint32_t page;
    int32_t x;
    int32_t y;
} cell_t;

static uint32_t records(void) {
    return s.replay ? s.head.replays : s.head.entries;
}

static uint32_t pages(void) {
    return s.replay ? s.head.replay_pages : s.head.pages;
}

static cell_t cell(uint32_t k) {
    if (s.replay) {
        const us_ui_gallery_replay_t r = replay_at(k);
        return (cell_t){r.page, r.x, r.y};
    }
    const us_ui_gallery_entry_t e = entry_at(k);
    return (cell_t){e.page, e.x, e.y};
}

// The first record of the open page that may be taken, -1 when none.
static int32_t first_open(const us_ui_frame_t *f) {
    for (uint32_t k = 0; k < records(); k++) {
        if (cell(k).page == s.page && open_entry(f, k)) {
            return (int32_t)k;
        }
    }
    return -1;
}

void us_ui_gallery_open(bool replay, bool resume) {
    if (!resume || s.replay != replay) {
        s.replay = replay;
        s.page = 0;
        s.sel = -2; // chosen at the first input (the frame's unlocks are known there)
    }
    s.sheets = 0;
}

bool us_ui_gallery_replaying(void) {
    return s.replay;
}

uint32_t us_ui_gallery_unit(void) {
    return s.unit;
}

// The record that may be taken nearest the selected one in direction `dir`, on its row for left and right (wrapping
// round the row), on the nearest row above or below for up and down (wrapping round the page), nearest by x; the
// selected one when there is none.
static int32_t step(const us_ui_frame_t *f, uint32_t dir) {
    const cell_t at = cell((uint32_t)s.sel);
    const bool across = (dir & (US_PAD_LEFT | US_PAD_RIGHT)) != 0u;
    const int32_t sign = (dir & (US_PAD_RIGHT | US_PAD_DOWN)) != 0u ? 1 : -1;
    int32_t best = s.sel;
    int64_t best_key = INT64_MAX;
    for (uint32_t k = 0; k < records(); k++) {
        const cell_t c = cell(k);
        if ((int32_t)k == s.sel || c.page != s.page || !open_entry(f, k) || (across && c.y != at.y) ||
            (!across && c.y == at.y)) {
            continue;
        }
        const int32_t main_d = across ? c.x - at.x : c.y - at.y;
        const int64_t ahead = (int64_t)((main_d * sign + 4096) % 4096); // wrapping: behind it counts from the far end
        const int64_t side = across ? 0 : (int64_t)(c.x > at.x ? c.x - at.x : at.x - c.x);
        const int64_t key = ahead * 8192 + side;
        if (key < best_key) {
            best_key = key;
            best = (int32_t)k;
        }
    }
    return best;
}

us_ui_gallery_act_t us_ui_gallery_input(const us_ui_keys_t *k, const us_ui_frame_t *f) {
    if (s.def == NULL) {
        return US_UI_GALLERY_BACK;
    }
    if (s.sel < 0 || !open_entry(f, (uint32_t)s.sel)) { // none yet, or one opened or locked since
        s.sel = first_open(f);
    }
    if ((k->pressed & US_PAD_CANCEL) != 0u) {
        return US_UI_GALLERY_BACK;
    }
    if ((k->fired & (US_PAD_L | US_PAD_R)) != 0u && pages() > 1u) { // the copy's tabs: a page before or after
        s.page = (k->fired & US_PAD_R) != 0u ? (s.page + 1u) % pages() : (s.page + pages() - 1u) % pages();
        s.sel = first_open(f);
        s.sheets = 0;
        return US_UI_GALLERY_NONE;
    }
    if (s.sel < 0) {
        return US_UI_GALLERY_NONE;
    }
    const uint32_t dir = k->fired & DIRS;
    if (dir != 0u) {
        s.sel = step(f, dir & (uint32_t)(-(int32_t)dir)); // the lowest direction bit fired
    }
    if ((k->pressed & US_PAD_CONFIRM) != 0u) {
        if (s.replay) {
            s.unit = replay_at((uint32_t)s.sel).unit;
            return US_UI_GALLERY_REPLAY;
        }
        return US_UI_GALLERY_VIEW;
    }
    return US_UI_GALLERY_NONE;
}

// ---- pictures through the cache ------------------------------------------------------------------------------------

// This frame's picture `asset` (NULL while not resident): asked for again when it is not, *refused set when the cache
// refuses it (it stays absent: its screen's provisional draw, as the menus' art: ui_menuart.c).
static const us_cache_pic_t *needed(uint32_t asset, bool *refused) {
    const us_cache_pic_t *pic = NULL;
    if (us_cache_held(asset, &pic) != US_CACHE_RESIDENT) {
        *refused = *refused || us_cache_preload(asset, 0u, true) != US_OK; // an evicted one comes back
        return NULL;
    }
    if (us_cache_need(asset, &pic) != US_OK || pic == NULL) {
        return NULL;
    }
    const us_asset_picture_t *h = &pic->head;
    return h->format == 0u && h->frames == 1u ? pic : NULL; // 8888, one frame: the definition's (psp.reread)
}

// The open page's sheets: each record's of the page, once.
static void page_sheets(void) {
    s.sheets = 0;
    s.sheets_refused = false;
    for (uint32_t k = 0; k < records() && s.sheets < SHEETS; k++) {
        if (cell(k).page != s.page) {
            continue;
        }
        const uint32_t id = US_PACK_ID(US_ASSET_CLASS_UI, s.replay ? replay_at(k).sheet : entry_at(k).sheet);
        bool known = false;
        for (uint32_t i = 0; i < s.sheets; i++) {
            known = known || s.sheet[i] == id;
        }
        if (!known) {
            s.sheet[s.sheets++] = id;
            s.sheets_refused = s.sheets_refused || us_cache_preload(id, 0u, true) != US_OK;
        }
    }
}

// Sets the viewer's wanted pictures to `w` (0: none), releasing those it no longer wants: a new one is preloaded
// pinned (its refusal kept), one kept keeps its refusal.
static void want(const uint32_t w[WANTS]) {
    for (uint32_t i = 0; i < WANTS; i++) {
        bool kept = s.want[i] == 0u;
        for (uint32_t j = 0; j < WANTS; j++) {
            kept = kept || s.want[i] == w[j];
        }
        if (!kept) {
            us_cache_release(s.want[i]);
        }
    }
    bool refused[WANTS];
    for (uint32_t i = 0; i < WANTS; i++) {
        bool had = w[i] == 0u;
        refused[i] = false;
        for (uint32_t j = 0; j < WANTS && w[i] != 0u; j++) {
            if (s.want[j] == w[i]) {
                had = true;
                refused[i] = s.refused[j];
            }
        }
        if (!had) {
            refused[i] = us_cache_preload(w[i], 0u, true) != US_OK;
        }
    }
    for (uint32_t i = 0; i < WANTS; i++) {
        s.want[i] = w[i];
        s.pic[i] = NULL;
        s.refused[i] = refused[i];
    }
}

static uint32_t picture_of(uint32_t at) {
    return at < s.count ? content_at(s.list[at]).picture : 0u;
}

// ---- the viewer ----------------------------------------------------------------------------------------------------

// The frames of a fade (none with screen effects off).
static uint32_t fade_frames(bool effects) {
    return effects ? US_BUDGET_UI_GALLERY_FADE_MS * US_BUDGET_APP_FRAME_RATE_FPS / 1000u : 0u;
}

void us_ui_viewer_open(const us_ui_frame_t *f) {
    s.count = 0;
    if (s.sel >= 0 && !s.replay) {
        const us_ui_gallery_entry_t e = entry_at((uint32_t)s.sel);
        for (uint32_t i = 0; i < e.contents && s.count < CONTENTS; i++) {
            if (content_seen(f, e.first + i)) {
                s.list[s.count++] = e.first + i;
            }
        }
    }
    s.at = 0;
    s.phase = OUT;
    s.frames = 0;
    s.from = 0;
    s.placed = false;
    s.auto_on = false;
    s.done = false;
    const uint32_t w[WANTS] = {picture_of(0), 0u, picture_of(1)};
    want(w);
}

// The shown picture's pan once its size is known: centred (the owner's rule), an oversize picture's own pan from one
// end (left; the bottom) to the other (8ba14d69f5ae208f:172-204).
static void place(const us_cache_pic_t *pic) {
    const int32_t w = pic->head.full_w;
    const int32_t h = pic->head.full_h;
    const int32_t room_x = w > SCREEN_W ? w - SCREEN_W : 0;
    const int32_t room_y = h > SCREEN_H ? h - SCREEN_H : 0;
    s.pan_x = room_x / 2;
    s.pan_y = room_y / 2;
    s.placed = true;
    const int32_t canvas_w = (int32_t)US_CANVAS_WIDTH;
    const int32_t canvas_h = (int32_t)US_CANVAS_HEIGHT;
    s.auto_on = w > canvas_w || h > canvas_h; // wider or taller than the copy's screen at the game's scale
    if (!s.auto_on) {
        return;
    }
    s.auto_x = w > canvas_w;
    s.auto_from = s.auto_x ? 0 : room_y;
    s.auto_to = s.auto_x ? room_x : 0;
    const uint32_t px = (uint32_t)(s.auto_x ? room_x : room_y);
    // 10 ms a source px (the copy's, :180, :197): a screen px is canvas.scale_den / scale_num source px
    const uint32_t ms = px * US_BUDGET_UI_GALLERY_PAN_MS_PER_PX * US_CANVAS_SCALE_DEN / US_CANVAS_SCALE_NUM;
    s.auto_frames = ms * US_BUDGET_APP_FRAME_RATE_FPS / 1000u;
    s.auto_done = 0;
    if (s.auto_x) {
        s.pan_x = s.auto_from;
    } else {
        s.pan_y = s.auto_from;
    }
}

// The shown picture's room to pan: its frame less the screen.
static void room(int32_t *rx, int32_t *ry) {
    const us_cache_pic_t *pic = s.pic[0];
    *rx = pic != NULL && pic->head.full_w > SCREEN_W ? pic->head.full_w - SCREEN_W : 0;
    *ry = pic != NULL && pic->head.full_h > SCREEN_H ? pic->head.full_h - SCREEN_H : 0;
}

// The next picture, crossfading from the shown one; after the last, the close.
static void advance(void) {
    if (s.at + 1u >= s.count) {
        s.phase = CLOSE;
        s.frames = 0;
        return;
    }
    s.from = picture_of(s.at);
    s.from_x = s.pan_x;
    s.from_y = s.pan_y;
    s.at++;
    s.frames = 0;
    s.placed = false;
    s.auto_on = false;
    const uint32_t w[WANTS] = {picture_of(s.at), s.from, picture_of(s.at + 1u)};
    want(w);
}

// The D-pad held (`held`) pans the shown picture within its room, stopping its own pan: the copy's mouse drag.
static void pan(uint32_t held) {
    int32_t rx = 0;
    int32_t ry = 0;
    room(&rx, &ry);
    const int32_t d = (int32_t)US_BUDGET_UI_GALLERY_PAN_PX;
    s.auto_on = false; // the player takes over
    s.pan_x += (held & US_PAD_RIGHT) != 0u ? d : (held & US_PAD_LEFT) != 0u ? -d : 0;
    s.pan_y += (held & US_PAD_DOWN) != 0u ? d : (held & US_PAD_UP) != 0u ? -d : 0;
    s.pan_x = s.pan_x < 0 ? 0 : s.pan_x > rx ? rx : s.pan_x;
    s.pan_y = s.pan_y < 0 ? 0 : s.pan_y > ry ? ry : s.pan_y;
}

us_ui_gallery_act_t us_ui_viewer_input(const us_ui_keys_t *k) {
    if (s.done || s.count == 0u) {
        s.done = false;
        const uint32_t none[WANTS] = {0u, 0u, 0u};
        want(none);
        s.fade_in = s.count == 0u ? 0u : s.fade_in;
        return US_UI_GALLERY_CLOSED;
    }
    if (s.phase != SHOW) {
        return US_UI_GALLERY_NONE;
    }
    if ((k->pressed & US_PAD_CANCEL) != 0u) {
        s.phase = CLOSE;
        s.frames = 0;
        return US_UI_GALLERY_NONE;
    }
    if ((k->pressed & US_PAD_CONFIRM) != 0u) {
        if (s.from != 0u) { // a crossfade still running ends first
            s.from = 0;
        } else if (s.placed) {
            advance();
        }
        return US_UI_GALLERY_NONE;
    }
    if ((k->held & DIRS) != 0u && s.placed) {
        pan(k->held & DIRS);
    }
    return US_UI_GALLERY_NONE;
}

// One frame of the viewer's clock.
static void viewer_tick(bool effects) {
    const uint32_t fade = fade_frames(effects);
    const uint32_t w[WANTS] = {s.want[0], s.want[1], s.want[2]};
    for (uint32_t i = 0; i < WANTS; i++) {
        s.pic[i] = w[i] != 0u ? needed(w[i], &s.refused[i]) : NULL;
    }
    if (s.phase == OUT) {
        s.frames++;
        if (s.frames >= fade) {
            s.phase = SHOW;
            s.frames = 0;
        }
        return;
    }
    if (s.phase == CLOSE) {
        s.frames++;
        if (s.frames >= fade) {
            s.done = true;
            s.fade_in = fade;
        }
        return;
    }
    if (s.pic[0] == NULL && s.refused[0]) { // the cache refused it: the viewer closes rather than wait forever
        s.phase = CLOSE;
        s.frames = 0;
        return;
    }
    if (s.pic[0] == NULL) {
        return; // the shown picture waits for its read: its fade starts once it is resident
    }
    if (!s.placed) {
        place(s.pic[0]);
    }
    s.frames++;
    if (s.from != 0u && s.frames >= fade) {
        s.from = 0; // the crossfade has run: the picture before is no longer drawn
    }
    if (s.from == 0u && s.auto_on && s.frames >= fade) {
        s.auto_done++;
        const int64_t v = s.auto_from + (int64_t)(s.auto_to - s.auto_from) * (int64_t)s.auto_done /
                                            (int64_t)(s.auto_frames > 0u ? s.auto_frames : 1u);
        if (s.auto_x) {
            s.pan_x = (int32_t)v;
        } else {
            s.pan_y = (int32_t)v;
        }
        s.auto_on = s.auto_done < s.auto_frames;
    }
}

void us_ui_gallery_frame(us_ui_screen_t screen, bool effects) {
    if (s.def == NULL) {
        return;
    }
    if (screen == US_UI_SCREEN_VIEWER) {
        viewer_tick(effects);
        if (s.phase == OUT) { // the page under the fade out
            for (uint32_t i = 0; i < s.sheets; i++) {
                s.sheet_pic[i] = needed(s.sheet[i], &s.sheets_refused);
            }
        }
        return;
    }
    if (screen != US_UI_SCREEN_GALLERY) {
        s.sheets = 0;
        return;
    }
    if (s.sheets == 0u) {
        page_sheets();
    }
    for (uint32_t i = 0; i < s.sheets; i++) {
        s.sheet_pic[i] = needed(s.sheet[i], &s.sheets_refused);
    }
    if (s.fade_in > 0u) {
        s.fade_in--;
    }
}

// ---- the draw ------------------------------------------------------------------------------------------------------

// The art item of role `role`, state `state` and argument `arg0`, -1 when none.
static int32_t item(uint32_t role, uint32_t state, uint32_t arg0) {
    for (uint32_t k = 0; k < us_ui_menuart_count(); k++) {
        const us_ui_art_t *a = us_ui_menuart_item(k);
        if (a->role == role && a->state == state && a->arg0 == arg0) {
            return (int32_t)k;
        }
    }
    return -1;
}

// Adds the rectangle `r` (x0, y0, x1, y1 of its full frame) of the gallery's picture `asset` at (x, y) to `l`.
static void picture(us_ui_prims_t *l, uint32_t asset, us_gpu_rect_t r, int32_t x, int32_t y, uint32_t opacity) {
    US_ASSERT(l->n < US_UI_PRIMS);
    l->p[l->n++] =
        (us_ui_prim_t){.kind = US_UI_PRIM_GALLERY, .r = r, .x = x, .y = y, .index = asset, .opacity = opacity};
}

// The rectangle of width w and height h from (x, y).
static us_gpu_rect_t rect(int32_t x, int32_t y, int32_t w, int32_t h) {
    return (us_gpu_rect_t){(int16_t)x, (int16_t)y, (int16_t)(x + w), (int16_t)(y + h)};
}

// Whether every sheet of the open page is resident this frame.
static bool sheets_ready(void) {
    bool all = s.sheets > 0u && !s.sheets_refused;
    for (uint32_t i = 0; i < s.sheets; i++) {
        all = all && s.sheet_pic[i] != NULL;
    }
    return all;
}

// The open page's tabs from their art items (the page shown in its second state); false where one lacks its item.
static bool page_tabs(us_ui_prims_t *l, uint32_t tab_role) {
    for (uint32_t p = 0; p < pages(); p++) {
        const int32_t t = item(tab_role, p == s.page ? 1u : 0u, p);
        if (t < 0) {
            return false;
        }
        const us_ui_art_t *a = us_ui_menuart_item((uint32_t)t);
        us_ui_prims_art(l, (uint32_t)t, a->x, a->y, US_UI_FULL);
    }
    return true;
}

// The open page's entries: one that may be taken its thumbnail from its sheet (its second state under the cursor), a
// locked one the frame item `frame` alone, as the copy's (8ba14d69f5ae208f:433-437).
static void page_entries(us_ui_prims_t *l, const us_ui_frame_t *f, uint32_t frame) {
    const int32_t w = s.replay ? s.head.replay_w : s.head.thumb_w;
    const int32_t h = s.replay ? s.head.replay_h : s.head.thumb_h;
    const us_ui_art_t *fr = us_ui_menuart_item(frame);
    for (uint32_t k = 0; k < records(); k++) {
        const cell_t c = cell(k);
        if (c.page != s.page) {
            continue;
        }
        if (!open_entry(f, k)) {
            us_ui_prims_art(l, frame, c.x + fr->x, c.y + fr->y, US_UI_FULL);
            continue;
        }
        const uint32_t sheet = s.replay ? replay_at(k).sheet : entry_at(k).sheet;
        const int32_t sx = s.replay ? replay_at(k).sx : entry_at(k).sx;
        const int32_t sy = s.replay ? replay_at(k).sy : entry_at(k).sy;
        const int32_t state = (int32_t)k == s.sel ? 1 : 0;
        picture(l, US_PACK_ID(US_ASSET_CLASS_UI, sheet), rect(sx + state * (w + 1), sy, w, h), c.x, c.y, US_UI_FULL);
    }
}

// The open page from its art; false where an item lacks its art.
static bool page_art(us_ui_prims_t *l, const us_ui_frame_t *f) {
    const uint32_t bg_role = s.replay ? US_FORMATS_UI_ART_ROLES_REPLAY_BG : US_FORMATS_UI_ART_ROLES_GALLERY_BG;
    const uint32_t tab_role = s.replay ? US_FORMATS_UI_ART_ROLES_REPLAY_TAB : US_FORMATS_UI_ART_ROLES_GALLERY_TAB;
    const uint32_t frame_role = s.replay ? US_FORMATS_UI_ART_ROLES_REPLAY_FRAME : US_FORMATS_UI_ART_ROLES_GALLERY_FRAME;
    const int32_t bg = us_ui_menuart_find(bg_role, 0u);
    const int32_t frame = us_ui_menuart_find(frame_role, 0u);
    if (bg < 0 || frame < 0 || !sheets_ready()) {
        return false;
    }
    const us_ui_art_t *b = us_ui_menuart_item((uint32_t)bg);
    us_ui_prims_art(l, (uint32_t)bg, b->x, b->y, US_UI_FULL);
    if (!page_tabs(l, tab_role)) {
        return false;
    }
    page_entries(l, f, (uint32_t)frame);
    const uint32_t hint = (s.replay ? US_UI_TEXT_HINT_REPLAY : US_UI_TEXT_HINT_GALLERY) + (us_ui_cross() ? 1u : 0u);
    if (s.replay) { // at the bottom right, as the menus' (ruling LR-261)
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, hint, US_BUDGET_UI_ART_HINT_X, US_BUDGET_UI_ART_HINT_Y, US_UI_FULL);
    } else { // the grid fills the screen's height: at its top left, where the tabs leave room
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, hint, (int32_t)US_BUDGET_UI_GALLERY_HINT_X,
                              (int32_t)US_BUDGET_UI_GALLERY_HINT_Y, US_UI_FULL);
    }
    return true;
}

// The open page without its art: the provisional backdrop, the page's number and its entries as texts.
static void page_text(us_ui_prims_t *l, const us_ui_frame_t *f) {
    const us_gpu_rect_t screen = {0, 0, (int16_t)SCREEN_W, (int16_t)SCREEN_H};
    us_ui_prims_fill(l, screen, US_BUDGET_UI_MENU_BACKDROP);
    us_ui_prims_hex(l, s.page + 1u, 1u, 8, 8);
    const int32_t w = s.replay ? s.head.replay_w : s.head.thumb_w;
    const int32_t h = s.replay ? s.head.replay_h : s.head.thumb_h;
    for (uint32_t k = 0; k < records(); k++) {
        const cell_t c = cell(k);
        if (c.page != s.page) {
            continue;
        }
        const uint32_t colour = !open_entry(f, k)     ? US_BUDGET_UI_MENU_DIM
                                : (int32_t)k == s.sel ? US_BUDGET_UI_ART_CURSOR
                                                      : US_BUDGET_UI_ART_MENU_DIM;
        us_ui_prims_fill(l, (us_gpu_rect_t){(int16_t)c.x, (int16_t)c.y, (int16_t)(c.x + w), (int16_t)(c.y + h)},
                         colour);
    }
}

void us_ui_gallery_prims(us_ui_prims_t *l, bool art, const us_ui_frame_t *f) {
    const uint32_t mark = l->n;
    if (s.def == NULL) {
        return;
    }
    if (!(art && page_art(l, f))) {
        l->n = mark;
        page_text(l, f);
    }
    const uint32_t fade = fade_frames(true);
    if (s.fade_in > 0u && fade > 0u) { // back from the viewer: the page fades in from black
        const us_gpu_rect_t screen = {0, 0, (int16_t)SCREEN_W, (int16_t)SCREEN_H};
        us_ui_prims_fill(l, screen, us_ui_scale(BLACK, US_UI_FULL * s.fade_in / fade));
    }
}

// The shown picture (`level` of US_UI_FULL) at its pan, the screen's rectangle of its frame.
static void shown(us_ui_prims_t *l, uint32_t asset, int32_t px, int32_t py, uint32_t level) {
    if (asset != 0u) {
        picture(l, asset, rect(px, py, SCREEN_W, SCREEN_H), 0, 0, level);
    }
}

void us_ui_viewer_prims(us_ui_prims_t *l, bool art, const us_ui_frame_t *f) {
    const us_gpu_rect_t screen = {0, 0, (int16_t)SCREEN_W, (int16_t)SCREEN_H};
    const uint32_t fade = fade_frames(us_ui_config()->effects);
    const uint32_t t = fade > 0u ? (s.frames < fade ? US_UI_FULL * s.frames / fade : US_UI_FULL) : US_UI_FULL;
    if (s.phase == OUT) { // the page under a black rising over it
        us_ui_gallery_prims(l, art, f);
        us_ui_prims_fill(l, screen, us_ui_scale(BLACK, t));
        return;
    }
    us_ui_prims_fill(l, screen, BLACK);
    if (s.phase == CLOSE) { // the shown picture under a black rising over it
        shown(l, picture_of(s.at), s.pan_x, s.pan_y, US_UI_FULL);
        us_ui_prims_fill(l, screen, us_ui_scale(BLACK, t));
        return;
    }
    if (s.pic[0] == NULL || !s.placed) {
        return; // its read has not landed: black meanwhile
    }
    if (s.from != 0u) { // the crossfade: the picture before at full, the shown one rising over it
        shown(l, s.from, s.from_x, s.from_y, US_UI_FULL);
    }
    shown(l, picture_of(s.at), s.pan_x, s.pan_y, t);
}

void us_ui_gallery_draw(const us_ui_prim_t *p, uint32_t level) {
    const us_cache_pic_t *pic = NULL;
    for (uint32_t i = 0; i < s.sheets && pic == NULL; i++) {
        pic = s.sheet[i] == p->index ? s.sheet_pic[i] : NULL;
    }
    for (uint32_t i = 0; i < WANTS && pic == NULL; i++) {
        pic = s.want[i] == p->index ? s.pic[i] : NULL;
    }
    if (pic == NULL || level == 0u) {
        return;
    }
    us_ui_picture_rect(pic, p->r.x0, p->r.y0, p->r.x1 - p->r.x0, p->r.y1 - p->r.y0, p->x, p->y, level);
}

uint32_t us_ui_gallery_tracks(void) {
    return s.def != NULL ? s.head.tracks : 0u;
}

us_ui_gallery_track_t us_ui_gallery_track(uint32_t k) {
    US_ASSERT(s.def != NULL && k < s.head.tracks);
    us_ui_gallery_track_t t;
    us_ui_gallery_track_read(s.def + s.at_tracks + (size_t)k * TRACK, &t);
    return t;
}
