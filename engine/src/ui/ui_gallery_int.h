// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// ui's internal interface of the gallery (ui_gallery.c: its pages and viewer; ui_music.c: its music room and the
// glue ui.c calls), included by ui_int.h after the types it uses. Not a public header: only ui's own files, its host
// tests and its smoke include it (through ui_int.h).

#ifndef US_UI_GALLERY_INT_H
#define US_UI_GALLERY_INT_H

#include "ui/ui_int.h"

// ---- the gallery (ui_gallery.c, ui_music.c; ui.md section 2 Gallery)
// ----------------------------------------------------------

// What the gallery's screens' input asks of ui.
typedef enum us_ui_gallery_act_t {
    US_UI_GALLERY_NONE = 0,
    US_UI_GALLERY_BACK = 1,   // back to the title's second column (Cancel)
    US_UI_GALLERY_VIEW = 2,   // the selected CG entry's viewer opens
    US_UI_GALLERY_REPLAY = 3, // the selected scene replay starts (us_ui_gallery_unit)
    US_UI_GALLERY_CLOSED = 4, // the viewer has closed (its fade out run): back to the page
} us_ui_gallery_act_t;

// Keeps the gallery's definition `def` of `bytes` bytes (formats.toml [ui.gallery], resident; NULL: none). Errors:
// US_E_VM_BAD_HEADER for bytes that are not its head and records, a record off its runs, pages or screen, or an entry
// of more pictures than runtime.ui.params.gallery.contents_max (none kept then). Main, at boot.
US_THREADS(main)
US_MUST_CHECK us_err_t us_ui_gallery_set(const uint8_t *def, uint32_t bytes);

// Whether the title shows its Extra button under frame `f` (a definition, the gallery's or the music room's global flag
// set: 01b1723b5f91e89c:395 of the JP census), whether the second column shows CG and the scene replay (the gallery's
// flag: :430-447) and whether it shows the music room (either of its flags: :454). Main.
US_THREADS(main)
bool us_ui_gallery_offered(const us_ui_frame_t *f);
US_THREADS(main)
bool us_ui_gallery_pictures(const us_ui_frame_t *f);
US_THREADS(main)
bool us_ui_gallery_music(const us_ui_frame_t *f);

// Opens the CG pages, or the scene replay's where `replay`, on their first page, the first entry that may be taken
// selected; again on the page and entry it left when `resume` (back from the viewer or from a replay). Main.
US_THREADS(main)
void us_ui_gallery_open(bool replay, bool resume);

// Whether the open pages are the scene replay's. Main.
US_THREADS(main)
bool us_ui_gallery_replaying(void);

// The pages' input of a frame under `f`'s unlocks: up, down, left and right move between the entries that may be
// taken (a CG entry any of whose pictures was seen, a replay whose global flag is set), L and R turn the page, Confirm
// takes the selected entry, Cancel goes back. Main.
US_THREADS(main)
us_ui_gallery_act_t us_ui_gallery_input(const us_ui_keys_t *k, const us_ui_frame_t *f);

// The unit of the replay US_UI_GALLERY_REPLAY took. Main.
US_THREADS(main)
uint32_t us_ui_gallery_unit(void);

// Opens the viewer on the selected CG entry's seen pictures under `f`, the gallery fading out first, the first picture
// fading in from black (8ba14d69f5ae208f:89-101, :146-168). Main.
US_THREADS(main)
void us_ui_viewer_open(const us_ui_frame_t *f);

// The viewer's input of a frame: Confirm completes a fade, else shows the next picture (crossfading from this one) or,
// after the last, fades out and closes; Cancel fades out and closes; the D-pad pans over the rows (or columns) the
// screen cuts off (the copy's mouse drag, 8ba14d69f5ae208f:233-280), stopping an oversize picture's own pan. Main.
US_THREADS(main)
us_ui_gallery_act_t us_ui_viewer_input(const us_ui_keys_t *k);

// A frame of the gallery's screens (frame phase ui, before the draw): the open page's thumbnail sheet, or the viewer's
// pictures (the shown, the one it crossfades from, the next), each preloaded pinned when first wanted and needed every
// frame drawn; the viewer's clock (its fades with `effects`, else at once; an oversize picture's own pan). Main.
US_THREADS(main)
void us_ui_gallery_frame(us_ui_screen_t screen, bool effects);

// Lays the open pages out into `l` under `f`: from their art items when `art` (all resident) and the page's sheet is,
// else the provisional list's backdrop and texts: the background, the page tabs (the page shown in its second state),
// every entry of the page (one that may be taken its thumbnail, in its second state under the cursor; one locked its
// frame alone, as the copy's: 8ba14d69f5ae208f:433-437), the PSP buttons' hint. Main.
US_THREADS(main)
void us_ui_gallery_prims(us_ui_prims_t *l, bool art, const us_ui_frame_t *f);

// Lays the viewer out into `l` (black under it; the gallery under its fade out). Main.
US_THREADS(main)
void us_ui_viewer_prims(us_ui_prims_t *l, bool art, const us_ui_frame_t *f);

// One frame's input of the gallery's screen `*screen` (the pages, the viewer, the music room) under `f`'s unlocks: the
// gallery moves between its own screens (the viewer from a page and back), *screen set to the one shown after; what
// else it asks of ui is returned (back to the title's second column with *back's button selected, a replay). Main.
US_THREADS(main)
us_ui_gallery_act_t us_ui_gallery_step(us_ui_screen_t *screen, const us_ui_keys_t *k, const us_ui_frame_t *f,
                                       us_ui_act_t *back);

// Lays the gallery's screen `screen` out into `l` (us_ui_gallery_prims, us_ui_viewer_prims, us_ui_music_prims). Main.
US_THREADS(main)
void us_ui_gallery_lay(us_ui_screen_t screen, us_ui_prims_t *l, bool art, const us_ui_frame_t *f);

// The definition's music room tracks (none without a definition). Main.
US_THREADS(main)
uint32_t us_ui_gallery_tracks(void);

// The definition's track `k` (below us_ui_gallery_tracks, asserted). Main.
US_THREADS(main)
us_ui_gallery_track_t us_ui_gallery_track(uint32_t k);

// Opens the music room (4b401a0b439fd476) on its first track the package holds, nothing playing. Main.
US_THREADS(main)
void us_ui_music_open(void);

// The music room's input of a frame: up and down move along a column, left and right to the other column's button
// nearest in height, Confirm plays the selected track on the music channel the last did not use from its start, the
// other fading out over the copy's 500 ms (4b401a0b439fd476:67-78), Cancel fades both out and goes back. Main.
US_THREADS(main)
us_ui_gallery_act_t us_ui_music_input(const us_ui_keys_t *k);

// The track the music room plays now (UINT32_MAX: none). Main.
US_THREADS(main)
uint32_t us_ui_music_playing(void);

// Lays the music room out into `l` from its art when `art` (the background, each track's button in its list's
// picture, the selected one in its second state, one the package lacks dimmed, the PSP buttons' hint), else the
// provisional backdrop and a fill per button. Main.
US_THREADS(main)
void us_ui_music_prims(us_ui_prims_t *l, bool art);

// Draws prim `p` (US_UI_PRIM_GALLERY) at `level` (0 ... US_TEXT_OPAQUE): nothing while its picture is not resident this
// frame. Main.
US_THREADS(main)
void us_ui_gallery_draw(const us_ui_prim_t *p, uint32_t level);

#endif // US_UI_GALLERY_INT_H
