// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: Stage 0 path A's player (bench/src/videotest.c, own; ruling LR-1: path A may be reused), which played
// both Stage 0 movies on the PSP without a lost frame and A/V within a frame (video.md sections 1 and 2): the first
// picture decoded before the clock starts, so frame 0 is not late; frame p shown at the vblank nearest p / fps on the
// audio clock; a frame whose slot has gone passed over.
// The movie player of video.h: its part of the shared media arena; the movie's reads and the ring's feed
// (video_feed.c); the decoder opened over the PSMF header of the first read, which is kept; the track played on the
// movie channel from the (re)start's frame and the movie clock started at the clock sample its first sample sounded
// at (audio's answer, ruling LR-42), so picture and sound start together however late the track's reads land; the
// schedule on the movie clock (video_sched.c); the frames drawn as RAM textures into the back buffer; a sleep's
// restart from the last pack group at or before the frame drawn (system.md section 3); the end, skip and error paths,
// which release everything before the arena is fx's again; and the statistics (each decode timed, each frame's A/V
// offset measured).

#include "video/video.h"

#include <stddef.h>

#include "audio/audio.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "mem/mem.h"
#include "mpeg/mpeg.h"
#include "pack/pack.h"
#include "sys/sys.h"
#include "video/video_int.h"

#define FRAMES   US_BUDGET_VIDEO_DECODED_FRAMES
#define STAGED   US_BUDGET_VIDEO_STAGED_CHUNKS
#define PACKET   US_MPEG_PACKET_BYTES
#define NONE     UINT32_MAX
#define MEASURES 4u // frames drawn and not yet shown: one per vblank of the latency, and room
#define BLACK    0xFF000000u
// A decoded frame as the GE samples it: the VRAM stride wide, the next power of two at least the screen's height tall.
#define TEX_LOG2_W 9u
#define TEX_LOG2_H 9u

_Static_assert(FRAMES == 2u, "the frame the GE copies and the one being decoded");
_Static_assert(US_BUDGET_VIDEO_HEADER_BYTES == US_MPEG_HEADER_BYTES, "the PSMF header kept for a restart");
_Static_assert((1u << TEX_LOG2_W) == US_VRAM_STRIDE_PX && (1u << TEX_LOG2_H) >= US_VRAM_SCREEN_H, "the texture's size");
_Static_assert(US_BUDGET_VIDEO_DECODED_FRAME_BYTES == US_VRAM_STRIDE_PX * US_VRAM_SCREEN_H * US_VRAM_PIXEL_BYTES,
               "a decoded frame is a screen at the VRAM stride");

// The phases of a movie: its headers read; its (re)start's first picture decoded; the picture waiting for its track's
// first sample; playing; a firmware error held for a frame (a sleep may have cut the call); suspended; restarting
// after the resume; releasing what it used.
enum {
    P_IDLE = 0,
    P_OPENING = 1,
    P_PRIMING = 2,
    P_SYNCING = 3,
    P_PLAYING = 4,
    P_FAULT = 5,
    P_SUSPENDED = 6,
    P_RESUMING = 7,
    P_CLOSING = 8,
};

// A frame drawn and not yet on screen: the step it was drawn in, its time, whether it is the (re)start's first.
typedef struct measure_t {
    uint32_t step;
    int64_t due;
    bool first;
} measure_t;

static struct {
    bool ready; // the decoder started at boot
    us_dma_buf_t ring;
    us_dma_buf_t memory;
    us_dma_buf_t frame[FRAMES];
    us_dma_buf_t psmf; // the PSMF header, kept from the first read for a restart
    us_video_reads_t reads;
    uint32_t phase;
    uint32_t movies; // movies started: each one's loader tag
    // the movie
    us_pack_asset_t track;
    us_asset_movie_t head;
    bool has_track;
    bool track_playing;
    bool skippable;
    bool skip;
    bool cancelled;   // the loads' cancel posted
    bool stream_done; // every pack in the ring and no picture left
    uint32_t pic_w;   // the picture's size (the PSMF header's)
    uint32_t pic_h;
    uint32_t track_plays;     // plays started on the movie channel since boot (the last is the movie's)
    uint64_t track_posted_us; // when the last was posted
    us_video_group_t base;    // the (re)start's pack group: where its frames begin
    us_video_clock_t clock;
    uint32_t next;             // the next picture to decode
    uint32_t pending;          // the decoded frame not drawn yet (NONE)
    uint32_t pending_buf;      // its frame buffer
    uint32_t drawn;            // the last frame drawn since the (re)start (NONE)
    uint32_t buf_list[FRAMES]; // the display list that last sampled each frame buffer (0: none)
    uint32_t last_list;
    uint32_t steps;
    measure_t measure[MEASURES];
    uint32_t measures;
    us_err_t fault; // the firmware error held for a frame (P_FAULT), and its raw code
    int32_t fault_raw;
    us_video_stats_t st;
    us_video_hist_t decode_us; // the statistics' distributions: each picture's decode time
    us_video_hist_t sync_us;   // each measured frame's |display time - time|
} s;

// ---- boot ---------------------------------------------------------------------------------------------------------

us_err_t us_video_init(const us_dma_buf_t *media) {
    US_ASSERT(media->ptr != NULL && (uintptr_t)media->ptr % US_DMA_ALIGN == 0u);
    us_mem_arena_t a;
    us_mem_arena_init(&a, media->ptr, media->bytes);
    us_err_t err = us_mem_arena_take_dma(&a, US_BUDGET_VIDEO_RING_BYTES, &s.ring);
    if (err == US_OK) {
        err = us_mem_arena_take_dma(&a, US_BUDGET_VIDEO_MPEG_MEM_BYTES, &s.memory);
    }
    for (uint32_t i = 0; i < FRAMES && err == US_OK; i++) {
        err = us_mem_arena_take_dma(&a, US_BUDGET_VIDEO_DECODED_FRAME_BYTES, &s.frame[i]);
    }
    for (uint32_t i = 0; i < STAGED && err == US_OK; i++) {
        err = us_mem_arena_take_dma(&a, US_BUDGET_IO_CHUNK_BYTES, &s.reads.chunk[i]);
    }
    if (err == US_OK) {
        err = us_mem_arena_take_dma(&a, US_BUDGET_VIDEO_HEADER_BYTES, &s.psmf);
    }
    if (err != US_OK) {
        return err;
    }
    err = us_mpeg_init();
    if (err == US_OK && (us_mpeg_ring_bytes(US_BUDGET_VIDEO_RING_PACKETS) > s.ring.bytes ||
                         us_mpeg_memory_bytes() > s.memory.bytes || us_mpeg_memory_bytes() == 0u)) {
        err = US_E_MEM_BUDGET; // the firmware asks for more than the measured budget: no movie plays
    }
    s.ready = err == US_OK;
    if (!s.ready) {
        us_diag_log("video: no decoder", err, us_mpeg_last_firmware_code());
    }
    return US_OK;
}

// ---- the movie's end and its faults ---------------------------------------------------------------------------------

// Ends the movie from this step: the error kept and logged (the first), the track stopped, the decoder closed; the
// loads and the GE are waited for in the closing phase.
static void end_movie(us_err_t err, int32_t raw) {
    if (err != US_OK && s.st.err == US_OK) {
        s.st.err = err;
        s.st.raw = raw;
        us_diag_log("video: movie ended", err, raw);
    }
    if (s.track_playing) {
        us_audio_stop(US_AUDIO_MOVIE, 0, 0);
        s.track_playing = false;
    }
    us_mpeg_close();
    s.phase = P_CLOSING;
}

// A firmware call failed: held for a frame, since a sleep that cut the call makes it fail too (the app's suspend
// comes at the next frame boundary and restarts the movie); otherwise the next frame ends the movie with it.
static void fault(us_err_t err, int32_t raw) {
    s.fault = err;
    s.fault_raw = raw;
    s.phase = P_FAULT;
}

// The closing phase: the loads cancelled and ended, the track's play finished, the GE done with the frames. Only then
// is the arena fx's again (and the movie inactive).
static void closing_step(void) {
    if (!s.cancelled) {
        s.cancelled = us_video_reads_cancel(&s.reads);
    }
    const bool loads = us_video_reads_landed(&s.reads) == s.reads.posted;
    const bool sound = us_audio_finished(US_AUDIO_MOVIE, 0) >= s.track_plays;
    const bool ge = s.last_list == 0u || us_gpu_list_done(s.last_list);
    if (s.cancelled && loads && sound && ge) {
        s.phase = P_IDLE;
    }
}

// Moves what has landed into the ring and posts the next reads; false when the decoder failed (held: fault).
static bool feed_ring(void) {
    const uint32_t room = us_mpeg_ring_free();
    const uint32_t staged = us_video_reads_staged(&s.reads);
    uint32_t put = 0;
    const us_err_t err = us_mpeg_put(staged < room ? staged : room, &put);
    if (err != US_OK) {
        fault(err, us_mpeg_last_firmware_code());
        return false;
    }
    us_video_reads_post(&s.reads);
    return true;
}

static int64_t due(uint32_t k) {
    return us_video_due_us(k, s.head.fps_num, s.head.fps_den);
}

// The frames from the (re)start's group: its first is decoded next.
static void begin_frames(void) {
    s.next = s.base.frame;
    s.pending = NONE;
    s.drawn = NONE;
    s.stream_done = false;
    s.measures = 0;
}

// ---- opening: the headers, the decoder ------------------------------------------------------------------------------

// Opens the decoder over the kept PSMF header; false (the movie ended) when it fails or puts the stream outside the
// PSMF the movie's header gives, or, at a restart, elsewhere than the first open did.
static bool open_decoder(void) {
    const us_asset_movie_t *h = &s.head;
    const us_mpeg_setup_t setup = us_video_reads_setup(&s.reads, s.ring, s.memory);
    us_mpeg_stream_t st = {0};
    const us_err_t err = us_mpeg_open(&setup, s.psmf.ptr, &st);
    const uint64_t end = (uint64_t)h->psmf_offset + st.offset + st.size;
    bool fits =
        err == US_OK && st.offset % PACKET == 0u && st.size != 0u && end <= (uint64_t)h->psmf_offset + h->psmf_size;
    fits = fits && (s.reads.start == 0u || (h->psmf_offset + st.offset == s.reads.start && end == s.reads.end));
    if (!fits) {
        end_movie(err != US_OK ? err : US_E_VIDEO_DECODE, us_mpeg_last_firmware_code());
        return false;
    }
    if (s.reads.start == 0u) {
        us_video_reads_stream(&s.reads, h->psmf_offset + st.offset, (uint32_t)end, due(h->frames));
    }
    return true;
}

// The movie's header and its PSMF header, from the first chunk (the PSMF header kept): the decoder opened over them,
// the track located; false (the movie ended) when they do not hold.
static bool open_movie(void) {
    const uint8_t *c0 = s.reads.chunk[0].ptr;
    const uint32_t have = s.reads.asset.size < US_BUDGET_IO_CHUNK_BYTES ? s.reads.asset.size : US_BUDGET_IO_CHUNK_BYTES;
    us_asset_movie_read(c0, &s.head);
    s.st.frames = s.head.frames;
    const us_asset_movie_t *h = &s.head;
    const bool fits = h->psmf_offset % PACKET == 0u && (uint64_t)h->psmf_offset + US_MPEG_HEADER_BYTES <= have &&
                      (uint64_t)h->psmf_offset + h->psmf_size <= s.reads.asset.size;
    if (!fits || h->frames == 0u || h->fps_num == 0u || h->fps_den == 0u ||
        !us_video_psmf_size(c0 + h->psmf_offset, &s.pic_w, &s.pic_h)) {
        end_movie(US_E_PACK_ASSET, (int32_t)s.reads.asset.id);
        return false;
    }
    uint8_t *kept = s.psmf.ptr;
    for (uint32_t i = 0; i < US_MPEG_HEADER_BYTES; i++) {
        kept[i] = c0[h->psmf_offset + i];
    }
    if (!open_decoder()) {
        return false;
    }
    for (uint32_t i = 0; i < FRAMES; i++) { // nothing the arena's other user left may be written back over a picture
        us_sys_dma_from_device(&s.frame[i], 0, s.frame[i].bytes);
    }
    // the track: an MP3 stream audio reads itself (its header, frame index and frames through the loader)
    s.has_track = h->audio != 0u && us_pack_locate(h->audio, &s.track) == US_OK &&
                  s.track.size >= (uint32_t)sizeof(us_asset_stream_t);
    if (!s.has_track && h->audio != 0u) {
        us_diag_log("video: no track", US_E_PACK_ASSET, (int32_t)h->audio);
    }
    s.base = (us_video_group_t){0, 0};
    begin_frames();
    return true;
}

// ---- decoding and drawing -----------------------------------------------------------------------------------------

// Decodes the next picture into frame buffer `b`: true when one landed (it is pending). At the stream's end (every
// pack in, no picture left), or past the header's frames, there is none: stream_done.
static bool decode_into(uint32_t b) {
    if (s.next >= s.head.frames) {
        s.stream_done = true;
        return false;
    }
    bool picture = false;
    const uint64_t t0 = us_sys_time_us();
    const us_err_t err = us_mpeg_decode(&s.frame[b], &picture);
    const uint64_t took = us_sys_time_us() - t0;
    if (err != US_OK) {
        fault(err, us_mpeg_last_firmware_code());
        return false;
    }
    if (!picture) {
        s.stream_done = us_video_reads_all_fed(&s.reads);
        return false;
    }
    s.pending = s.next++;
    s.pending_buf = b;
    s.st.decoded++;
    us_video_hist_add(&s.decode_us, took < UINT32_MAX ? (uint32_t)took : UINT32_MAX);
    return true;
}

// A frame buffer the next picture may be decoded into: not the pending frame's, and no display list still to sample
// it (the GE has copied what it drew from it); NONE when neither is free yet.
static uint32_t free_buffer(void) {
    for (uint32_t b = 0; b < FRAMES; b++) {
        const bool held = s.pending != NONE && s.pending_buf == b;
        if (!held && (s.buf_list[b] == 0u || us_gpu_list_done(s.buf_list[b]))) {
            return b;
        }
    }
    return NONE;
}

// Draws frame buffer `b` into the back buffer: the picture centred, black around a picture smaller than the screen.
static void draw(uint32_t b) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    if (s.pic_w < back.w || s.pic_h < back.h) {
        us_gpu_clear(BLACK);
    }
    const us_gpu_tex_t tex = {.ram = &s.frame[b],
                              .offset = 0,
                              .stride_px = US_VRAM_STRIDE_PX,
                              .log2_w = TEX_LOG2_W,
                              .log2_h = TEX_LOG2_H,
                              .format = US_GPU_FORMAT_8888,
                              .swizzled = false,
                              .linear = false};
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
    const int32_t x0 = (int32_t)(back.w - s.pic_w) / 2;
    const int32_t y0 = (int32_t)(back.h - s.pic_h) / 2;
    const int32_t w = (int32_t)s.pic_w;
    const int32_t h = (int32_t)s.pic_h;
    const us_gpu_quad_t q = {.x0 = x0 * US_GPU_SUB,
                             .y0 = y0 * US_GPU_SUB,
                             .x1 = (x0 + w) * US_GPU_SUB,
                             .y1 = (y0 + h) * US_GPU_SUB,
                             .u0 = 0,
                             .v0 = 0,
                             .u1 = w * US_GPU_SUB,
                             .v1 = h * US_GPU_SUB};
    us_gpu_sprite_fine(&q, US_BUDGET_VIDEO_STRIP_PX);
    s.buf_list[b] = us_gpu_list_number();
    s.last_list = s.buf_list[b];
}

// The frames drawn two steps ago are on screen now: their display time against their time (the statistics; the
// (re)start's first frame's is the start error).
static void measure(int64_t now) {
    uint32_t kept = 0;
    for (uint32_t i = 0; i < s.measures; i++) {
        const measure_t m = s.measure[i];
        if (s.steps < m.step + 2u) {
            s.measure[kept++] = m;
            continue;
        }
        const int64_t d = now - m.due;
        const int32_t e = d > INT32_MAX ? INT32_MAX : d < -INT32_MAX ? -INT32_MAX : (int32_t)d;
        s.st.sync_min_us = s.st.synced == 0u || e < s.st.sync_min_us ? e : s.st.sync_min_us;
        s.st.sync_max_us = s.st.synced == 0u || e > s.st.sync_max_us ? e : s.st.sync_max_us;
        const int64_t mag = e < 0 ? -(int64_t)e : (int64_t)e;
        s.st.sync_abs_us += mag;
        s.st.synced++;
        us_video_hist_add(&s.sync_us, (uint32_t)mag);
        s.st.start_us = m.first ? e : s.st.start_us;
    }
    s.measures = kept;
}

// ---- the clock: the track's first sample ----------------------------------------------------------------------------

// The (re)start's first frame shown on the system clock: drawn now, it shows at its time.
static void system_clock(uint64_t now) {
    us_video_clock_system(&s.clock, (int64_t)now + US_VIDEO_LATENCY_US - due(s.base.frame));
}

// The (re)start's first picture is decoded: the track played from that frame's time, the picture waiting for its
// first sample (P_SYNCING); without a track the system clock starts now (P_PLAYING).
static void start_track(uint64_t now) {
    if (!s.has_track) {
        system_clock(now);
        s.phase = P_PLAYING;
        return;
    }
    const uint32_t at = us_video_sample_of(s.base.frame, s.head.fps_num, s.head.fps_den);
    const us_audio_sound_t snd = {.asset = s.head.audio, .stream = true, .mp3 = {.asset = s.track, .start_sample = at}};
    us_audio_play(US_AUDIO_MOVIE, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    s.track_plays++;
    s.track_playing = true;
    s.st.track = true;
    s.track_posted_us = now;
    s.phase = P_SYNCING;
}

static bool playing_step(uint64_t now);

// The picture waits for its track: once audio says at which clock sample the track's first sample sounded (however
// late its reads landed), the movie clock starts there and the (re)start's first frame is drawn; a track that ended
// unheard (a header audio could not use, the degrade rule) leaves the movie on the system clock from now.
static bool syncing_step(uint64_t now) {
    if (!feed_ring()) {
        return false;
    }
    const uint64_t at = us_audio_sounded(US_AUDIO_MOVIE, 0, s.track_plays);
    if (at != UINT64_MAX) {
        // movie sample 0 is where the (re)start's sample sounded, less that sample (modulo 2^64: only differences
        // count)
        const uint64_t zero = at - us_video_sample_of(s.base.frame, s.head.fps_num, s.head.fps_den);
        us_video_clock_audio(&s.clock, zero, us_audio_clock_samples(), now);
        const uint64_t waited = now - s.track_posted_us;
        s.st.track_wait_us = waited > UINT32_MAX ? UINT32_MAX : (uint32_t)waited;
    } else if (us_audio_finished(US_AUDIO_MOVIE, 0) >= s.track_plays) {
        us_diag_log("video: track never sounded", US_E_AUDIO_DECODE, (int32_t)s.head.audio);
        s.track_playing = false;
        s.st.track = false;
        system_clock(now);
    } else {
        return false;
    }
    s.phase = P_PLAYING;
    return playing_step(now);
}

// ---- the phases ---------------------------------------------------------------------------------------------------

static void opening_step(void) {
    if (us_video_reads_landed(&s.reads) == 0u) {
        return;
    }
    if (open_movie()) {
        s.phase = P_PRIMING;
        (void)feed_ring();
    }
}

// One vblank of playing: the frame due at the next vblank but one drawn (true), a late one passed over, the next
// picture decoded ahead; the end once the last frame has had its time.
static bool playing_step(uint64_t now) {
    if (!feed_ring()) {
        return false;
    }
    const int64_t t = us_video_clock_us(&s.clock, us_audio_clock_samples(), now);
    measure(t);
    const int64_t flip = t + US_VIDEO_LATENCY_US;
    uint32_t decodes = 0;
    const uint32_t b = s.pending == NONE ? free_buffer() : NONE;
    if (b != NONE) {
        decodes += decode_into(b) ? 1u : 0u;
    }
    // the (re)start's first frame is drawn as the clock starts, never passed over (it waited for the track's sound)
    const bool first = s.drawn == NONE;
    while (!first && s.pending != NONE && s.next < s.head.frames && us_video_due(flip, due(s.pending + 1u)) &&
           decodes < US_BUDGET_VIDEO_DECODES_PER_VBLANK_MAX && s.phase == P_PLAYING) {
        const uint32_t late = s.pending_buf; // its slot has gone: passed over, never drawn
        s.pending = NONE;
        s.st.dropped++;
        decodes += decode_into(late) ? 1u : 0u;
    }
    bool drew = false;
    if (s.pending != NONE && s.phase == P_PLAYING && (first || us_video_due(flip, due(s.pending)))) {
        draw(s.pending_buf);
        drew = true;
        s.st.shown++;
        if (s.measures < MEASURES) {
            s.measure[s.measures++] = (measure_t){.step = s.steps, .due = due(s.pending), .first = first};
        }
        s.drawn = s.pending;
        us_video_groups_prune(&s.reads, s.drawn);
        s.pending = NONE;
        const uint32_t ahead = free_buffer();
        if (ahead != NONE && decodes < US_BUDGET_VIDEO_DECODES_PER_VBLANK_MAX) {
            (void)decode_into(ahead);
        }
    }
    const bool none_left = s.next >= s.head.frames || s.stream_done;
    if (s.phase == P_PLAYING && s.pending == NONE && none_left && t >= due(s.next)) {
        end_movie(US_OK, 0);
    }
    return drew;
}

// The (re)start's first picture decoded before the clock starts.
static bool priming_step(uint64_t now) {
    if (!feed_ring()) {
        return false;
    }
    const uint32_t b = s.pending == NONE ? free_buffer() : NONE;
    if (b != NONE && !decode_into(b) && s.phase == P_PRIMING && s.stream_done) {
        end_movie(US_E_VIDEO_DECODE, 0); // a stream without a picture
        return false;
    }
    if (s.pending == NONE || s.phase != P_PRIMING) {
        return false;
    }
    start_track(now);
    return s.phase == P_PLAYING && playing_step(now); // without a track the first frame is drawn at once: it is due
}

// After the resume: once audio has resumed, the old track stops at once (audio's resume re-seeked it to where it was,
// and it would sound there until the restart's play; stopped only after the re-seek's grain, audio cancels the reads
// of both in their order); once the movie's reads from before the sleep have ended too (they land on the word the
// restart's will), the decoder is created again over the kept header and the stream read from the group.
static void resuming_step(void) {
    if (!s.cancelled) {
        s.cancelled = us_video_reads_cancel(&s.reads);
    }
    if (us_audio_parked()) {
        return;
    }
    if (s.track_playing) {
        us_audio_stop(US_AUDIO_MOVIE, 0, 0);
        s.track_playing = false;
    }
    if (!s.cancelled || us_video_reads_landed(&s.reads) != s.reads.posted) {
        return;
    }
    if (!open_decoder()) {
        return;
    }
    s.cancelled = false;
    us_video_reads_restart(&s.reads, s.base);
    begin_frames();
    s.st.restarts++;
    s.phase = P_PRIMING;
    (void)feed_ring();
}

// ---- the player's calls -------------------------------------------------------------------------------------------

void us_video_play(uint32_t asset, bool skippable) {
    US_ASSERT(s.phase == P_IDLE);
    s.st = (us_video_stats_t){.asset = asset};
    s.decode_us = (us_video_hist_t){.n = 0};
    s.sync_us = (us_video_hist_t){.n = 0};
    us_pack_asset_t a = {0};
    us_err_t err = s.ready ? US_OK : US_E_VIDEO_DECODE;
    if (err == US_OK && (US_PACK_CLASS(asset) != US_ASSET_CLASS_MOVIE || us_pack_locate(asset, &a) != US_OK)) {
        err = US_E_PACK_ASSET;
    }
    if (err != US_OK) {
        s.st.err = err;
        us_diag_log("video: not played", err, (int32_t)asset);
        return;
    }
    s.movies++;
    s.head = (us_asset_movie_t){0};
    s.has_track = s.track_playing = s.cancelled = s.stream_done = s.skip = false;
    s.skippable = skippable;
    s.fault = US_OK;
    s.phase = P_OPENING;
    us_video_reads_begin(&s.reads, a, s.movies);
}

bool us_video_active(void) {
    return s.phase != P_IDLE;
}

void us_video_frame(void) {
    US_ASSERT(s.phase != P_IDLE);
    s.steps++;
    us_gpu_frame_begin();
    const uint64_t now = us_sys_time_us();
    if (s.phase == P_FAULT) { // no suspend came since the error: it was the decoder's own
        end_movie(s.fault, s.fault_raw);
    }
    if (s.skip && s.phase != P_CLOSING) {
        s.st.skipped = true;
        end_movie(US_OK, 0);
    }
    bool drew = false;
    switch (s.phase) {
    case P_OPENING:
        opening_step();
        break;
    case P_PRIMING:
        drew = priming_step(now);
        break;
    case P_SYNCING:
        drew = syncing_step(now);
        break;
    case P_PLAYING:
        drew = playing_step(now);
        break;
    case P_RESUMING:
        resuming_step();
        break;
    case P_SUSPENDED:
        break;
    default:
        closing_step();
        break;
    }
    if (drew) {
        us_gpu_frame_end();
    } else {
        us_gpu_frame_hold();
    }
}

void us_video_suspend(void) {
    const uint32_t p = s.phase;
    if (p != P_PRIMING && p != P_SYNCING && p != P_PLAYING && p != P_FAULT) {
        return;
    }
    if (s.drawn != NONE) { // nothing drawn since the (re)start: it restarts where it began
        s.base = us_video_groups_restart(&s.reads, s.drawn, s.base);
    }
    us_mpeg_close();
    s.fault = US_OK;
    s.cancelled = us_video_reads_cancel(&s.reads);
    s.phase = P_SUSPENDED;
}

void us_video_resume(void) {
    if (s.phase == P_SUSPENDED) {
        s.phase = P_RESUMING;
    }
}

void us_video_skip(void) {
    if (s.phase != P_IDLE && s.skippable) {
        s.skip = true;
    }
}

us_video_stats_t us_video_stats(void) {
    us_video_stats_t st = s.st;
    st.decode_timed = s.decode_us.n;
    st.decode_p99_us = us_video_hist_p99(&s.decode_us);
    st.decode_max_us = s.decode_us.max;
    st.sync_p99_us = us_video_hist_p99(&s.sync_us);
    return st;
}
