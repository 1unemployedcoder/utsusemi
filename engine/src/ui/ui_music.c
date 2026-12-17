// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: the copy's music room as its system program shows it (census 4b401a0b439fd476, cited below),
// ui.md section 2 Gallery.
// The gallery's music room (ui.md section 2 Gallery): the definition's tracks (formats.toml [ui.gallery_track]), each a
// button of the copy's list (the music_list art items, as shown and under the cursor) and its music; a press plays it
// on the music channel the last did not use, the other fading out, as the copy's does; leaving fades both out. And the
// gallery's screens as ui takes them: one call for their input and one for their draw.

#include "audio/audio.h"
#include "base/us_assert.h"
#include "pack/pack.h"
#include "ui/ui_int.h"

#define SCREEN_W ((int32_t)US_VRAM_SCREEN_W)
#define SCREEN_H ((int32_t)US_VRAM_SCREEN_H)
#define DIRS     (US_PAD_UP | US_PAD_DOWN | US_PAD_LEFT | US_PAD_RIGHT)

// The music room's state: the selected track, the channel the next play takes, the track playing.
static struct {
    uint32_t sel;
    uint32_t channel;
    uint32_t playing;
} s_music;

void us_ui_music_open(void) {
    s_music.sel = 0;
    s_music.channel = 0;
    s_music.playing = UINT32_MAX;
    for (uint32_t k = 0; k < us_ui_gallery_tracks(); k++) {
        if (us_ui_gallery_track(k).stream != 0u) {
            s_music.sel = k;
            break;
        }
    }
}

uint32_t us_ui_music_playing(void) {
    return s_music.playing;
}

// The fade the copy gives the music leaving (4b401a0b439fd476:77, :81): its 500 ms, the gallery's fade.
#define MUSIC_FADE_MS US_BUDGET_UI_GALLERY_FADE_MS

// The track nearest the selected one in direction `dir`: up and down the previous or next in its column (the tracks
// of one column share their x), left and right the other column's nearest in height; the selected one when none.
static uint32_t music_step(uint32_t dir) {
    const us_ui_gallery_track_t at = us_ui_gallery_track(s_music.sel);
    const bool across = (dir & (US_PAD_LEFT | US_PAD_RIGHT)) != 0u;
    const int32_t sign = (dir & (US_PAD_DOWN | US_PAD_RIGHT)) != 0u ? 1 : -1;
    uint32_t best = s_music.sel;
    int64_t best_key = INT64_MAX;
    for (uint32_t k = 0; k < us_ui_gallery_tracks(); k++) {
        const us_ui_gallery_track_t t = us_ui_gallery_track(k);
        if (k == s_music.sel || t.stream == 0u || (across ? t.sx == at.sx : t.sx != at.sx)) {
            continue;
        }
        const int32_t dx = (int32_t)t.sx - (int32_t)at.sx;
        const int32_t dy = (int32_t)t.sy - (int32_t)at.sy;
        if ((across ? dx : dy) * sign <= 0) {
            continue;
        }
        const int64_t key = (int64_t)(dy < 0 ? -dy : dy); // nearest in height, along a column or across
        if (key < best_key) {
            best_key = key;
            best = k;
        }
    }
    return best;
}

us_ui_gallery_act_t us_ui_music_input(const us_ui_keys_t *k) {
    if (us_ui_gallery_tracks() == 0u || (k->pressed & US_PAD_CANCEL) != 0u) {
        us_audio_stop(US_AUDIO_MUSIC, 0, MUSIC_FADE_MS); // leaving fades both out (4b401a0b439fd476:58-59)
        us_audio_stop(US_AUDIO_MUSIC, 1, MUSIC_FADE_MS);
        s_music.playing = UINT32_MAX;
        return US_UI_GALLERY_BACK;
    }
    const uint32_t dir = k->fired & DIRS;
    if (dir != 0u) {
        s_music.sel = music_step(dir & (uint32_t)(-(int32_t)dir));
    }
    const us_ui_gallery_track_t t = us_ui_gallery_track(s_music.sel);
    if ((k->pressed & US_PAD_CONFIRM) != 0u && t.stream != 0u) {
        us_audio_sound_t snd = {.asset = t.stream, .stream = true};
        if (us_pack_locate(t.stream, &snd.mp3.asset) == US_OK) {
            us_audio_play(US_AUDIO_MUSIC, s_music.channel, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
            us_audio_stop(US_AUDIO_MUSIC, s_music.channel ^ 1u, MUSIC_FADE_MS); // the other fades out (:77)
            s_music.channel ^= 1u;
            s_music.playing = s_music.sel;
        }
    }
    return US_UI_GALLERY_NONE;
}

void us_ui_music_prims(us_ui_prims_t *l, bool art) {
    const us_gpu_rect_t screen = {0, 0, (int16_t)SCREEN_W, (int16_t)SCREEN_H};
    const int32_t bg = us_ui_menuart_find(US_FORMATS_UI_ART_ROLES_MUSIC_BG, 0u);
    const int32_t list[2] = {us_ui_menuart_find(US_FORMATS_UI_ART_ROLES_MUSIC_LIST, 0u),
                             us_ui_menuart_find(US_FORMATS_UI_ART_ROLES_MUSIC_LIST, 1u)};
    if (!art || bg < 0 || list[0] < 0 || list[1] < 0) { // the provisional backdrop: a fill per button
        us_ui_prims_fill(l, screen, US_BUDGET_UI_MENU_BACKDROP);
        for (uint32_t k = 0; k < us_ui_gallery_tracks() && k + 2u < US_UI_PRIMS; k++) {
            const us_ui_gallery_track_t t = us_ui_gallery_track(k);
            const uint32_t colour = k == s_music.sel ? US_BUDGET_UI_ART_CURSOR : US_BUDGET_UI_ART_MENU_DIM;
            us_ui_prims_fill(
                l, (us_gpu_rect_t){(int16_t)t.sx, (int16_t)t.sy, (int16_t)(t.sx + t.w), (int16_t)(t.sy + t.h)}, colour);
        }
        return;
    }
    const us_ui_art_t *b = us_ui_menuart_item((uint32_t)bg);
    us_ui_prims_art(l, (uint32_t)bg, b->x, b->y, US_UI_FULL);
    for (uint32_t k = 0; k < us_ui_gallery_tracks() && l->n + 2u < US_UI_PRIMS; k++) {
        const us_ui_gallery_track_t t = us_ui_gallery_track(k);
        const int32_t it = list[k == s_music.sel ? 1 : 0];
        const us_ui_art_t *a = us_ui_menuart_item((uint32_t)it);
        const us_gpu_rect_t part = {(int16_t)t.sx, (int16_t)t.sy, (int16_t)(t.sx + t.w), (int16_t)(t.sy + t.h)};
        us_ui_prims_art_part(l, (uint32_t)it, part, a->x + (int32_t)t.sx, a->y + (int32_t)t.sy,
                             t.stream != 0u ? US_UI_FULL : US_BUDGET_UI_MENU_DISABLED_LEVEL);
    }
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, US_UI_TEXT_HINT_MUSIC + (us_ui_cross() ? 1u : 0u),
                          US_BUDGET_UI_ART_HINT_X, US_BUDGET_UI_ART_HINT_Y, US_UI_FULL);
}

// ---- the gallery's screens as ui's ----------------------------------------------------------------------------------

us_ui_gallery_act_t us_ui_gallery_step(us_ui_screen_t *screen, const us_ui_keys_t *k, const us_ui_frame_t *f,
                                       us_ui_act_t *back) {
    us_ui_gallery_act_t a = US_UI_GALLERY_NONE;
    if (*screen == US_UI_SCREEN_VIEWER) {
        if (us_ui_viewer_input(k) == US_UI_GALLERY_CLOSED) { // back to the page it opened from
            us_ui_gallery_open(false, true);
            *screen = US_UI_SCREEN_GALLERY;
        }
        return US_UI_GALLERY_NONE;
    }
    if (*screen == US_UI_SCREEN_MUSIC) {
        a = us_ui_music_input(k);
        *back = US_UI_ACT_MUSIC;
        return a;
    }
    a = us_ui_gallery_input(k, f);
    *back = us_ui_gallery_replaying() ? US_UI_ACT_REPLAY : US_UI_ACT_CG;
    if (a == US_UI_GALLERY_VIEW) {
        us_ui_viewer_open(f);
        *screen = US_UI_SCREEN_VIEWER;
    }
    return a;
}

void us_ui_gallery_lay(us_ui_screen_t screen, us_ui_prims_t *l, bool art, const us_ui_frame_t *f) {
    if (screen == US_UI_SCREEN_VIEWER) {
        us_ui_viewer_prims(l, art, f);
    } else if (screen == US_UI_SCREEN_MUSIC) {
        us_ui_music_prims(l, art);
    } else {
        us_ui_gallery_prims(l, art, f);
    }
}

uint32_t us_ui_replay_unit(void) {
    return us_ui_gallery_unit();
}
