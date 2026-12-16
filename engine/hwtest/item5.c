// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: formats.toml [asset.movie] (the PSMF at psmf_offset, its track, frames, rate and crop);
// analysis note A-7 section 3.2 (the PSMF header's 2048 bytes, the stream's whole 2048-byte packs).
// Check 3 item 5 (check3.md): the converted movies on the PSP, each played whole by video (its frames on the audio
// clock of its MP3 track through audio's movie channel, beside the real load). The play gives what the item measures,
// video's statistics (video.h us_video_stats): the frames shown and passed over (late), every picture's decode time
// and every frame's A/V offset, with their 99th percentiles. Each movie's crop (the framing review's 16:9 band, or
// the fit) and its stream's rate are recorded.

#include <stdio.h>
#include <string.h>

#include "gen/us_formats.h"
#include "gen/us_tests.h"
#include "hw.h"
#include "mpeg/mpeg.h"
#include "pack/pack.h"
#include "video/video.h"

#define MOVIES_MAX   8u
#define PLAY_SLACK_S 30u // seconds a play may run past its frames' time before it is stopped

static struct {
    bool video_up;
    us_err_t video_err;
} s;

// The header of movie asset `id`, if it is one (a stream of the class has another header).
static bool movie_head(uint32_t id, us_asset_movie_t *m) {
    const uint32_t size = hw_pkg_size(id);
    if (size < US_FORMATS_META_SECTOR) {
        return false;
    }
    const uint32_t mark = hw_mark();
    const us_dma_buf_t b = hw_take(US_FORMATS_META_SECTOR);
    const bool ok = hw_pkg_read(id, 0, &b, sizeof(us_asset_movie_t));
    if (ok) {
        us_asset_movie_read(b.ptr, m);
    }
    hw_release(mark);
    return ok && m->frames > 0u && m->fps_num > 0u && m->fps_den > 0u && m->psmf_size >= US_MPEG_HEADER_BYTES &&
           (uint64_t)m->psmf_offset + m->psmf_size <= size && US_PACK_CLASS(m->audio) == US_ASSET_CLASS_MOVIE;
}

// ---- the play --------------------------------------------------------------------------------------------

typedef struct played_t {
    uint32_t late;       // frames passed over or never shown
    uint32_t decode_p99; // the decode time's 99th percentile (us), UINT32_MAX when a picture failed or is missing
    uint32_t av_p99;     // the |A/V offset|'s 99th percentile (us), UINT32_MAX without the track's clock
} played_t;

static played_t play(uint32_t k, uint32_t id, const us_asset_movie_t *m) {
    char key[64];
    const uint32_t fps_milli = m->fps_num * 1000u / m->fps_den;
    const uint32_t seconds = m->frames * 1000u / (fps_milli != 0u ? fps_milli : 1u) + PLAY_SLACK_S;
    hw_stage("item5 play");
    us_video_play(id, true);
    const uint64_t t0 = hw_now_us();
    bool stopped = false;
    while (us_video_active()) {
        us_video_frame();
        hw_tick();
        if (!stopped && hw_now_us() - t0 > (uint64_t)seconds * 1000000u) {
            us_video_skip();
            stopped = true;
        }
    }
    const us_video_stats_t st = us_video_stats();
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.frames", (unsigned long)k);
    hw_put_u(key, st.frames);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.shown", (unsigned long)k);
    hw_put_u(key, st.shown);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.track", (unsigned long)k);
    hw_put_u(key, st.track ? 1u : 0u);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.end", (unsigned long)k);
    hw_put(key, stopped ? "stopped: it ran past its frames' time" : us_err_name(st.err));
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.end_raw", (unsigned long)k);
    hw_put_x(key, (uint32_t)st.raw);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.decoded", (unsigned long)k);
    hw_put_u(key, st.decoded);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.decode_max_us", (unsigned long)k);
    hw_put_u(key, st.decode_max_us);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.sync_min_us", (unsigned long)k);
    hw_put_i(key, st.sync_min_us);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.sync_max_us", (unsigned long)k);
    hw_put_i(key, st.sync_max_us);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.sync_mean_abs_us", (unsigned long)k);
    hw_put_u(key, st.synced != 0u ? (uint32_t)(st.sync_abs_us / st.synced) : 0u);
    // late: passed over, or never shown (an early end)
    const uint32_t lost = st.dropped + (st.frames > st.shown + st.dropped ? st.frames - st.shown - st.dropped : 0u);
    played_t out;
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.late_frames", (unsigned long)k);
    out.late = hw_measure(key, lost);
    // every picture of the movie decoded and timed, none failing
    const bool whole = st.err == US_OK && !stopped && st.decoded == st.frames && st.decode_timed == st.decoded;
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.decode_p99_us", (unsigned long)k);
    out.decode_p99 = hw_measure(key, whole ? st.decode_p99_us : UINT32_MAX);
    (void)snprintf(key, sizeof key, "c3.item5.m%lu.av_p99_us", (unsigned long)k);
    out.av_p99 = hw_measure(key, st.synced != 0u && st.track ? st.sync_p99_us : UINT32_MAX);
    return out;
}

// ---- the item --------------------------------------------------------------------------------------------

void hw_item5(void) {
    if (!hw_load_can_mix(5u)) {
        return;
    }
    if (!hw_pkg_need("c3.item5")) {
        hw_branch(5, "open", "no converted package on the card: nothing measured");
        return;
    }
    if (!s.video_up) {
        s.video_up = true;
        const us_dma_buf_t media = hw_media();
        s.video_err = us_video_init(&media);
    }
    hw_put("c3.item5.video_init", us_err_name(s.video_err));
    if (s.video_err != US_OK) {
        hw_branch(5, "open", "the player did not start (c3.item5.video_init)");
        return;
    }
    hw_load_start(true, true);
    const uint32_t count = us_pack_count(US_ASSET_CLASS_MOVIE);
    uint32_t movies = 0;
    uint32_t failing = 0;
    char why[128] = "";
    const uint32_t decode_max = US_TESTS_CHECK3_ITEM5_DECODE_MS_MAX * 1000u;
    const uint32_t av_max = US_TESTS_CHECK3_ITEM5_AV_OFFSET_MS_MAX * 1000u;
    for (uint32_t i = 0; i < count && movies < MOVIES_MAX; i++) {
        const uint32_t id = US_PACK_ID(US_ASSET_CLASS_MOVIE, i);
        us_asset_movie_t m;
        if (!movie_head(id, &m)) {
            continue;
        }
        const uint32_t k = movies++;
        char key[64];
        const char *lines[] = {"Movie playing: watch it if", "you like, do nothing."};
        hw_page(HW_TONE_AUTO, "NOW: Check 3 item 5", lines, 2, "HOME = stop (results kept)");
        (void)snprintf(key, sizeof key, "c3.item5.m%lu.crop", (unsigned long)k);
        hw_put(key, m.crop == 0u ? "16:9 band (crop)" : "fit with bars");
        (void)snprintf(key, sizeof key, "c3.item5.m%lu.kbit_s", (unsigned long)k);
        hw_put_u(key, (uint32_t)((uint64_t)m.psmf_size * 8u * m.fps_num / ((uint64_t)m.frames * m.fps_den * 1000u)));
        const played_t pl = play(k, id, &m);
        char v[96];
        (void)snprintf(key, sizeof key, "c3.item5.m%lu.late", (unsigned long)k);
        (void)snprintf(v, sizeof v, "%lu frames passed over or not shown", (unsigned long)pl.late);
        const bool ok_late = pl.late <= US_TESTS_CHECK3_ITEM5_DROPPED_FRAMES_MAX;
        hw_verdict(key, ok_late, v);
        (void)snprintf(key, sizeof key, "c3.item5.m%lu.decode", (unsigned long)k);
        (void)snprintf(v, sizeof v, "decode p99 %lu us > %lu us (or a picture failed or is missing)",
                       (unsigned long)pl.decode_p99, (unsigned long)decode_max);
        const bool ok_decode = pl.decode_p99 <= decode_max;
        hw_verdict(key, ok_decode, v);
        (void)snprintf(key, sizeof key, "c3.item5.m%lu.av", (unsigned long)k);
        (void)snprintf(v, sizeof v, "|A/V offset| p99 %lu us > %lu us (or no track clock)", (unsigned long)pl.av_p99,
                       (unsigned long)av_max);
        const bool ok_av = pl.av_p99 <= av_max;
        hw_verdict(key, ok_av, v);
        if (!(ok_late && ok_decode && ok_av)) {
            failing++;
            const size_t len = strlen(why);
            (void)snprintf(why + len, sizeof why - len, "%s%lu", failing == 1u ? "" : ",", (unsigned long)k);
        }
    }
    hw_put_u("c3.item5.movies", movies);
    if (movies == 0u) {
        hw_branch(5, "open", "the package holds no movie");
    } else if (failing == 0u) {
        hw_branch(5, "5A", "every movie without a late frame, decode and A/V within bounds: its rate as converted");
    } else {
        char b[160];
        (void)snprintf(b, sizeof b, "movies %s: a lower rate or other x264 settings, re-measured", why);
        hw_branch(5, "5B", b);
    }
}
