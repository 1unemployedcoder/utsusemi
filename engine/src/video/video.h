// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The movie player (ADR-0074, ADR-0010, ADR-0035; video.md section 2): a movie asset (formats.toml [asset.movie]: its
// header, then a PSMF of H.264 at screen size whose 4:3 to 16:9 crop or fit the converter has already made) played on
// the main thread while the scene is hidden. The loader reads the movie in chunks the ring buffer takes from; `mpeg`
// decodes each picture into one of two frames in the shared media arena (never the picture cache's, so the scene is
// still resident afterwards); each frame is drawn into the back buffer at the vblank nearest its time on the audio
// clock (the samples of the movie's track played, from the clock sample its first sample sounded at; a movie without
// a track runs on the system clock), a late frame passed over. A sleep restarts the movie from the last IDR at or
// before the frame drawn, its track played again from that frame's time (system.md section 3, resume step 6). The
// player may skip a movie its rule lets him; a decode error ends the movie, logged, and the script goes on (video.md
// section 3: a movie is never fatal). The app calls us_video_frame once per vblank instead of render while a movie is
// active.

#ifndef US_VIDEO_H
#define US_VIDEO_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "mem/us_dma.h"

// What the last movie did, for the logs and the tests: Check 3 item 5 reads its frames, its decode times and its A/V
// offsets (check3.md: decode time per frame p99, |A/V offset| p99), measured as the movie plays beside the real load.
// A 99th percentile is by nearest rank and bounded from above within spec/modules.toml runtime.video.params
// stats_bin_us (video_int.h us_video_hist_t).
typedef struct us_video_stats_t {
    uint32_t asset;         // the movie asset
    uint32_t frames;        // its header's frame count
    uint32_t decoded;       // pictures decoded
    uint32_t decode_timed;  // pictures whose decode was timed (each us_mpeg_decode call that gave one, on the system
                            // clock): all of them
    uint32_t decode_p99_us; // their decode time's 99th percentile
    uint32_t decode_max_us; // ... and its largest
    uint32_t shown;         // frames drawn
    uint32_t dropped;       // frames decoded and passed over: their slot had gone (late)
    uint32_t synced;        // frames whose display time was measured
    int32_t sync_min_us;    // each measured frame's display time minus its time on the movie clock: the smallest
    int32_t sync_max_us;    // ... and the largest (positive: shown late)
    int64_t sync_abs_us;    // ... and the sum of their magnitudes (the mean is this over `synced`)
    uint32_t sync_p99_us;   // ... and their magnitudes' 99th percentile (the A/V offset's on a track's clock)
    int32_t start_us;       // the start error: the first frame shown after the last (re)start, its display time minus
                            // its time on the movie clock (on a track: after its first sample sounded; positive: later)
    uint32_t track_wait_us; // from the last (re)start's track play to its first sample sounding, as main saw it
    uint32_t restarts;      // restarts from an IDR after a sleep
    bool track;             // it played on its track's audio clock (else the system clock)
    bool skipped;           // the player skipped it
    us_err_t err;           // US_OK, or what ended it early (US_E_VIDEO_DECODE, US_E_PACK_ASSET), logged
    int32_t raw;            // the firmware's raw code beside `err` (0: none)
} us_video_stats_t;

// Starts the player at boot: carves its part of the shared media arena `media` (spec/modules.toml [meta.shared]
// media: the ring buffer, the decoder's memory, the two decoded frames, the staged chunks; params.arena_need_bytes)
// and starts `mpeg`. A decoder that does not start is logged and leaves every movie ending at once (video.md section
// 3). Errors: US_E_MEM_BUDGET when `media` is short of params.arena_need_bytes (not 64-byte aligned: asserted). Boot,
// main, once, after diag, gpu, pack, the loader and audio.
US_THREADS(main)
US_MUST_CHECK us_err_t us_video_init(const us_dma_buf_t *media);

// Plays movie asset `asset` from now (play's MOVIE handler, through app's hook): its header and the start of its
// PSMF are read, the decoder opened, the first picture decoded, then its track played and the clock started where
// the track's first sample sounded (audio's us_audio_sounded), when the first picture is drawn. `skippable`:
// whether us_video_skip ends it (MOVIE.skip: always, or if_seen for a movie seen before). An asset that is not a
// movie, or a player whose decoder did not start, ends at once (logged). A movie already active is a failed
// US_ASSERT. Main.
US_THREADS(main)
void us_video_play(uint32_t asset, bool skippable);

// Whether a movie is active: from us_video_play until it has ended and released everything it used (its loads, its
// track, the decoder, the GE's last read of its frames), after which the media arena is fx's again. Main.
US_THREADS(main)
bool us_video_active(void);

// One vblank of the active movie (architecture.md section 6 while the scene is hidden): starts the frame, feeds the
// ring from the loader's chunks, decodes and draws the frame due at the next vblank but one (or passes over a late
// one), and ends the frame (us_gpu_frame_end), or keeps the frame on screen when none is due (us_gpu_frame_hold). A
// firmware error ends the movie one frame later, unless a suspend came between. Only while us_video_active
// (asserted). Main.
US_THREADS(main)
void us_video_frame(void);

// A suspend (system.md section 3, at the frame boundary after the system's suspend event): a movie that has decoded
// keeps the last pack group at or before the frame it drew (each begins with an IDR picture), closes its decoder
// (the Media Engine loses its state in sleep) and cancels its reads; its frame stays on screen and its track is
// left to audio's suspend. A firmware error of the frame before (a decode the sleep cut) is dropped. Anything else
// (no movie, its headers still being read, its end) goes on after the resume as it was. Main.
US_THREADS(main)
void us_video_suspend(void);

// The resume (system.md section 3, resume step 6): a suspended movie restarts from the group us_video_suspend kept,
// in the frames that follow: once its old reads have ended and audio has resumed, the decoder is created again over
// the PSMF header kept from its first read, the stream is read from the group's first pack, its IDR picture decoded,
// and the track played again from that frame's time; the picture starts with the track's first sample, as a movie
// does. Nothing for a movie that was not suspended. Main.
US_THREADS(main)
void us_video_resume(void);

// The player asks to skip (ui's mapping of the pad during a movie): a skippable movie ends from the next frame;
// otherwise nothing. Main.
US_THREADS(main)
void us_video_skip(void);

// The last movie's statistics (zero before the first). Main.
US_THREADS(main)
us_video_stats_t us_video_stats(void);

#endif // US_VIDEO_H
