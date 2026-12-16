// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work, after the Stage 0 bench pattern (bench/README.md: results as key=value, breadcrumbs, the watchdog,
// verdicts computed on the PSP, owner pages in big letters).
// The Check 3 program's frame (check3.md, ADR-0036): what its items share. One EBOOT runs the engine's own modules
// (gpu, fx, vram, snd, audio, io, pad, dlg, diag, sys) on the PSP and writes one result file per run,
// results/check3_<date>_<time>.txt beside the EBOOT: a key=value line per measurement, pass or fail per verdict,
// the branch each item selects with its reason, a stage= breadcrumb before every risky call (the file closed after
// it, so a freeze leaves the last stage on the card), check3.done=1 as the last line of a complete run. A watchdog
// thread (diag's) returns to the system menu after a stall and writes diag's crash record beside the results. On
// PPSSPP the program runs in smoke mode: reduced counts, the owner's steps skipped with the reason recorded; a
// seed.txt beside the EBOOT replaces named measurements before their verdicts (each recorded as seeded.<key>), so
// every verdict path can be exercised off the PSP.

#ifndef HW_H
#define HW_H

#include <stdbool.h>
#include <stdint.h>

#include "gen/us_formats.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "scene/scene.h"

// ---- results ---------------------------------------------------------------------------------------

// Appends `key=value` to the pending lines (written at the next hw_flush, breadcrumb or verdict).
void hw_put(const char *key, const char *value);
// Appends an unsigned, a signed and a hexadecimal value.
void hw_put_u(const char *key, uint32_t value);
void hw_put_i(const char *key, int32_t value);
void hw_put_x(const char *key, uint32_t value);
// Writes the pending lines to the result file and closes it.
void hw_flush(void);
// The result file's name in results/ (check3_<date>_<time>.txt).
const char *hw_result_name(void);
// A breadcrumb before a risky call: stage=<count>:<name> written and the file closed, diag's breadcrumb (progress
// for the watchdog). `name` is a static string.
void hw_stage(const char *name);
// The value a verdict uses for the measurement `key`: `measured`, or the value seed.txt gives for `key` (then
// seeded.<key>=1 is written too). Writes key=value either way.
uint32_t hw_measure(const char *key, uint32_t measured);
// `value`, or the value seed.txt gives for `key` (then seeded.<key>=<value> is written); nothing else is written. The
// owner's pages take their keys and their replay through it, so a seeded run proves the scripted checks fail.
uint32_t hw_seed(const char *key, uint32_t value);
// A verdict: key=pass or key=fail, and with a failure key.why=<why>; flushed.
void hw_verdict(const char *key, bool pass, const char *why);
// The branch an item selects (check3.md's table): c3.item<n>.branch=<branch> and c3.item<n>.why=<why>; flushed.
void hw_branch(uint32_t item, const char *branch, const char *why);
// Records that an item or a part of one did not run: key=skipped: <why>.
void hw_skip(const char *key, const char *why);

// ---- the run ---------------------------------------------------------------------------------------

// Smoke mode: the program runs in PPSSPP (reduced counts, no owner steps).
bool hw_smoke(void);
// The frames a timing measurement runs: spec/tests.toml check3.frames, or a few in smoke mode.
uint32_t hw_frames(void);
// Once per iteration of every loop: the watchdog's heartbeat, the power tick, the HOME exit (the run stops with
// its results written).
void hw_tick(void);
// The suspends and resumes the system reported since boot (hw_tick takes the events).
void hw_sleep_counts(uint32_t *suspends, uint32_t *resumes);
// Microseconds since boot.
uint64_t hw_now_us(void);
// Milliseconds of wall-clock time (the real-time clock, which runs through a sleep).
uint64_t hw_wall_ms(void);
// The run's own folder, without a trailing slash: the EBOOT's ("ms0:/PSP/GAME/<folder>"), or in a link run the Mac's
// folder (host0:/<run>/package): link.txt, seed.txt, pad.txt and results/.
const char *hw_dir(void);
// The card's data folder, without a trailing slash: the run's own folder, or in a link run the card's Check 3 folder
// (or link.txt's `data <folder>`): the converted package in package/, c3pack.bin, c3fill.bin, the media and the frames
// file, so a link run's measurements read the card beside the real load (ruling LR-169).
const char *hw_data_dir(void);
// The program's own memory: `bytes` (a multiple of US_DMA_ALIGN after rounding up) of its work arena, asserted.
us_dma_buf_t hw_take(uint32_t bytes);
// The work arena's fill level, and its release back to a level taken earlier: the buffers an item takes for its run
// only (hw_take after the mark) are given back when it ends.
uint32_t hw_mark(void);
void hw_release(uint32_t mark);
// The arenas reserved at boot for snd and audio (their spec/modules.toml ram_bytes) and the shared media arena that
// video and fx's lights take in turn ([meta.shared] media).
us_mem_arena_t *hw_arena_snd(void);
us_mem_arena_t *hw_arena_audio(void);
us_dma_buf_t hw_media(void);
// A fresh xorshift32 step.
uint32_t hw_rand(uint32_t *state);
// Reads the file `name` of the data folder (else of the run's own folder: a link run's media from the Mac) into a new
// buffer of the work arena (written back for devices): false when it is missing or short.
bool hw_file_load(const char *name, us_dma_buf_t *out, uint32_t *bytes);

// The length of the MPEG-1 Layer III frame whose header is at `h` (its padding byte included), or 0 when `h` holds
// no such header (item10.c).
uint32_t hw_mp3_frame_len(const uint8_t *h);

// ---- statistics ------------------------------------------------------------------------------------

// The order statistics of a sample.
typedef struct hw_stats_t {
    uint32_t n;   // the samples
    uint32_t min; // the smallest
    uint32_t p50; // the median
    uint32_t p99; // the 99th percentile (nearest rank)
    uint32_t max; // the largest
} hw_stats_t;
// Sorts `v` (n values) and takes its statistics.
hw_stats_t hw_stats(uint32_t *v, uint32_t n);
// Writes key.n, .min, .p50, .p99 and .max.
void hw_put_stats(const char *key, const hw_stats_t *s);

// ---- pages and buttons -----------------------------------------------------------------------------

// A page's background colour (dark blue, 0xAABBGGRR): never a scene pixel (sense.c).
#define HW_PAGE_BG 0xFF401808u
// The colour of a page's title: an automatic step (green), the owner's turn (yellow), a result (white).
typedef enum hw_tone_t {
    HW_TONE_AUTO = 0,
    HW_TONE_TURN = 1,
    HW_TONE_DONE = 2,
} hw_tone_t;
// Shows a page in big letters (30 columns, 17 rows): the title, up to 15 lines, the footer; it stays on screen until
// the next frame is drawn. Every page is also written to the results as page=<title>.
void hw_page(hw_tone_t tone, const char *title, const char *const *lines, uint32_t n, const char *footer);
// The same with `para` word-wrapped to the page's width first, then a blank line and `lines` (15 lines in all).
void hw_page_para(hw_tone_t tone, const char *title, const char *para, const char *const *lines, uint32_t n,
                  const char *footer);
// Draws the last page into the back buffer of the frame being built (for frames that must keep it on screen).
void hw_page_draw(void);
// hw_wait_button's `timeout_ms` for a wait only a press ends (HOME still stops the run).
#define HW_FOREVER UINT32_MAX
// Waits up to `timeout_ms` (HW_FOREVER: no limit) for a press of one of the US_PAD_* buttons of `mask`: the button,
// or 0. In smoke mode with pad.txt beside the EBOOT the presses come from that script instead of the controller,
// each line one press of a named button on the page of a named title; a press the page does not take, a page the
// script does not expect and a page left waiting when the script has ended are recorded (c3.pad.*), and the last
// two end the wait with 0, so a scripted run never hangs.
uint32_t hw_wait_button(uint32_t mask, uint32_t timeout_ms);
// Whether the owner's pages wait for presses: on the PSP, or in smoke mode when pad.txt scripts them.
bool hw_interactive(void);
// Whether pad.txt scripts the presses (smoke mode).
bool hw_pad_scripted(void);
// Counts a package read made while the last page shown has been answered and no page followed it yet: the answered
// page would stay on screen while the program works, and a press then seems ignored (c3.stale_page_reads).
void hw_page_work(void);
// The name of the system's confirm and cancel buttons ("X" or "O").
const char *hw_confirm_name(void);
const char *hw_cancel_name(void);
// A US_PAD_* button's name on a page: "O" or "X" for the confirm and cancel buttons, else "SQUARE", "LEFT" and so on.
const char *hw_button_name(uint32_t button);

// ---- the owner's questions (ask.c) -----------------------------------------------------------------

// What a sample asks of the owner while it runs.
typedef enum hw_sample_t {
    HW_LISTEN = 0, // a sound: no buttons
    HW_WATCH = 1,  // pictures: no buttons
    HW_DIALOG = 2, // the system's save list, which the owner closes ("LOOK")
} hw_sample_t;
// An answer: its button, its value in the results, its words on the page (at most 21 characters).
typedef struct hw_option_t {
    uint32_t button;
    uint32_t value;
    const char *words;
} hw_option_t;
// A question: its sample and its answers.
typedef struct hw_question_t hw_question_t;
struct hw_question_t {
    const char *key;   // the result key: the answer's value (hw_measure), and key.replays, key.plays
    const char *name;  // in the titles, e.g. "LOOP SEAM (b)"
    const char *judge; // what to listen or look for, what good and bad are: one or two short sentences
    hw_sample_t kind;
    uint32_t seconds;                     // how long the sample lasts
    bool (*play)(const hw_question_t *q); // the sample; false when it could not be shown (it records why)
    const hw_option_t *options;
    uint32_t n;
};
// hw_ask's answer with no owner, and when the sample could not be shown (the question is not asked).
#define HW_UNANSWERED 9u
#define HW_SKIPPED    8u
// Asks question `q`: its sample, then its answer page until an answer key; SQUARE plays the sample again. The answer
// (HW_UNANSWERED with no owner, HW_SKIPPED when the sample could not be shown); seed.txt may replace the answer, the
// page's keys (key.keys, a US_PAD_* mask), switch the replay off (key.replay=0) and run the sample before its page
// (key.page_first=0): the scripted runs' checks are proven to fail by them.
uint32_t hw_ask(const hw_question_t *q);
// The page shown while `q`'s sample runs (a picture sample's stays a few seconds first), and the page naming its
// version `v` of `n` (a picture sample's held a second before the pictures replace it).
void hw_sample_page(const hw_question_t *q);
void hw_step_page(const hw_question_t *q, uint32_t v, uint32_t n);
// Waits `ms` (a twentieth in smoke mode: the samples run short), ticking.
void hw_wait_ms(uint32_t ms);

// ---- what the owner hears and sees (sense.c) -------------------------------------------------------

// A listening window: the tap's counts at its opening (every grain output, the mixer's or the program's own) and the
// mixer's decode errors and unusable streams then.
typedef struct hw_ear_t {
    uint32_t grains;
    uint32_t loud;
    uint32_t energy;
    uint32_t decode_errors;
    uint32_t bad_streams;
} hw_ear_t;
// Opens a window on the output.
hw_ear_t hw_ear_open(void);
// Closes it: `key`.grains (output in the window), `key`.loud_grains (those of an audible RMS: fewer when the sound
// started late or stopped early), `key`.rms (the output's RMS over the window, LSB; seed.txt may replace it), the
// verdict `key`.heard (pass when the RMS reaches an audible level) and, with the mixer running, the decode errors and
// unusable streams it counted in the window, `key`.decode_errors and `key`.bad_streams (why a stream fell silent);
// the RMS.
uint32_t hw_ear_close(const char *key, hw_ear_t at);
// A screen rectangle: [x0, x1) x [y0, y1).
typedef struct hw_rect_t {
    uint32_t x0;
    uint32_t y0;
    uint32_t x1;
    uint32_t y1;
} hw_rect_t;
// A frame `px` (the one on screen, hw_screen_px, or one captured; stride US_VRAM_STRIDE_PX) against the screen
// rectangle `r` a picture should cover: `key`.cover, the share (per mille) of scene pixels (neither black nor the
// page's colour) in the least covered quarter of the rectangle (seed.txt may replace it), and the verdict `key`.seen
// (pass from half); the share.
uint32_t hw_eye(const char *key, const uint32_t *px, const hw_rect_t *r);
// The motion seen on screen: a frame's colours on a grid of every HW_GRID_PX-th pixel of every HW_GRID_PX-th row.
#define HW_GRID_PX 8u
#define HW_GRID_N  ((US_VRAM_SCREEN_W / HW_GRID_PX) * (US_VRAM_SCREEN_H / HW_GRID_PX))
// Frame `px` (stride US_VRAM_STRIDE_PX) on the grid into out[0 .. HW_GRID_N).
void hw_grid(const uint32_t *px, uint32_t *out);
// Of the grid points inside screen rectangle `r` where frames `from` and `to` differ visibly, the share (per mille)
// that frame `at` shows as `to` (all but invisibly: a point on the way, mixed, is not there yet); *differ (not NULL)
// gets the number of those points, *points (not NULL) the grid points inside `r`.
uint32_t hw_grid_share(const uint32_t *from, const uint32_t *to, const uint32_t *at, const hw_rect_t *r,
                       uint32_t *differ, uint32_t *points);
// The share (per mille) of the grid points inside screen rectangle `r` where frames `a` and `b` differ visibly.
uint32_t hw_grid_changed(const uint32_t *a, const uint32_t *b, const hw_rect_t *r);
// Of those points, the ones that frame `at` shows visibly nearer to `from` than the earlier frame `prev` did: steps
// back towards the old picture (a flicker between the frame buffers, or a change that runs backwards).
uint32_t hw_grid_back(const uint32_t *from, const uint32_t *to, const uint32_t *prev, const uint32_t *at,
                      const hw_rect_t *r);
// A change from one picture to another sampled at n (at least 3) evenly spaced times of its length, shares[i] its
// grid share at the i-th (the first at its start, the last at its end) over the `points` grid points both pictures
// cover: `key`.shares (the shares, spaced), `key`.differ_permille (of those points, the ones where the two pictures
// differ visibly; seed.txt may replace it) and the verdict `key`.moved: the pictures differ visibly, the change starts
// from the old one, reaches the new one and shows in between (a share strictly between 5 and 95 per cent at a third
// of the times inside), not as a cut; `ended` false when the change did not reach its end (stalled frames, its
// wall-time limit). `back` is the grid points that stepped back between consecutive samples (hw_grid_back):
// `key`.back_steps (seed.txt may replace it) and the verdict `key`.monotone, pass with none (a change that never goes
// back towards the old picture: the game's rule ramp, A-17 section 5.3). Whether both verdicts pass.
bool hw_motion(const char *key, const uint32_t *shares, uint32_t n, uint32_t differ, uint32_t points, uint32_t back,
               bool ended);
// The frame buffer on screen now (the GE completed it before it was shown).
const uint32_t *hw_screen_px(void);

// ---- the GE ----------------------------------------------------------------------------------------

// Draws a frame's content into the display list being built.
typedef void (*hw_draw_t)(void *arg);
// One frame of gpu's pipeline drawn by `draw`, waited for: the GE's time from the hand-over to completion, in
// microseconds. The frame's pixels stay readable through hw_frame_px until the next frame but one.
uint32_t hw_ge_us(hw_draw_t draw, void *arg);
// One frame timed on two clocks (item 12, lane BENCH2): the GE's own, its signal at the list's head and its finish
// each stamped in the GE's interrupt (no thread's scheduling in it), and the main thread's as hw_ge_us times it.
typedef struct hw_ge_time_t {
    uint32_t cpu_us; // the main thread's: after the hand-over to after its wait
    uint32_t ge_us;  // the GE's: its signal to its finish (0 when !ge_ok)
    bool ge_ok;      // both stamps came, once each, and are plausible
} hw_ge_time_t;
// Installs (on) or takes off (off) the GE stamps' callbacks (pspgu's signal and finish), around hw_ge_time's frames.
void hw_ge_clock(bool on);
hw_ge_time_t hw_ge_time(hw_draw_t draw, void *arg);
// The pixels of the last frame hw_ge_us drew (stride US_VRAM_STRIDE_PX), and of the one before it.
const uint32_t *hw_frame_px(void);
const uint32_t *hw_prev_frame_px(void);
// The CRC-32 of `bytes` of VRAM at `offset`, read through the uncached view.
uint32_t hw_crc_vram(uint32_t offset, uint32_t bytes);

// The synthetic screen images (generated on the PSP from fixed seeds), each an 8888 texture in RAM 512 texels wide.
typedef enum hw_image_t {
    HW_IMG_GRADIENT = 0,  // a smooth photographic-like gradient
    HW_IMG_EDGES = 1,     // text-like black strokes on white
    HW_IMG_NOISE = 2,     // noise
    HW_IMG_COMPOSITE = 3, // the three combined, with flat shapes
    HW_IMAGES = 4,
} hw_image_t;
// Makes the images (once).
void hw_images_make(void);
// Draws image `i` 1:1 over the back buffer.
void hw_image_draw(hw_image_t i);
// The same in vertical strips of render's strip width, as render draws a layer (render.md section 10): the GE's
// texture cache keeps a strip's rows, so the frame costs what a real layer costs, not the one wide sprite's
// several times more.
void hw_image_draw_strips(hw_image_t i);
// Image `i`'s pixel (x, y) on the CPU.
uint32_t hw_image_px(hw_image_t i, uint32_t x, uint32_t y);
// Copies image `i` into SNAP (a frame of its own).
void hw_image_to_snap(hw_image_t i);

// ---- the package (pkg.c): the converted package on the card ----------------------------------------------

// The folder beside the EBOOT that holds the converted package (the converter's *.usp files, copied by the owner).
#define HW_PKG_DIR "package"
// Whether the package opened at boot (pack, the loader and its thread, the cache's pool, render, the scene).
bool hw_pkg_up(void);
// True when the package is up; else records `key`=skipped with the reason.
bool hw_pkg_need(const char *key);
// Reads `bytes` at `offset` of asset `id` into `dst` from its start (through the loader, waited for): false when the
// asset is not there or the read failed.
bool hw_pkg_read(uint32_t id, uint32_t offset, const us_dma_buf_t *dst, uint32_t bytes);
// An asset's bytes and its index entry's meta (0 when it is not there).
uint32_t hw_pkg_size(uint32_t id);
uint32_t hw_pkg_meta(uint32_t id);
// The script directory's units; the unit of the scenario file whose name hashes to `name_hash` (key.site.file), or
// UINT32_MAX; unit `i`'s block, read into a buffer that stays valid until the next call.
uint32_t hw_pkg_units(void);
uint32_t hw_pkg_file_unit(uint64_t name_hash);
bool hw_pkg_unit(uint32_t i, const uint8_t **block, uint32_t *bytes);
// The asset id unit block `block` keys as `key` (its [unit.asset_key] table), or 0.
uint32_t hw_pkg_unit_key(const uint8_t *block, uint32_t bytes, uint64_t key);
// Unit block `block`'s cross-fade pair table ([unit.pair] records): its first record and *count.
const uint8_t *hw_pkg_unit_pairs(const uint8_t *block, uint32_t bytes, uint32_t *count);
// Unit block `block`'s diffused-variant table ([unit.variant] records): its first record and *count.
const uint8_t *hw_pkg_unit_variants(const uint8_t *block, uint32_t bytes, uint32_t *count);
// A stream asset's header (formats.toml asset.stream): false when `id` is no stream.
bool hw_pkg_stream(uint32_t id, us_asset_stream_t *out);

// A picture of the package as the CPU model holds it: its id, its header and its stored texels, w x h row after
// row: premultiplied 0xAABBGGRR (8888, or T8 through its palette) in px, or grey bytes (I8) in grey.
typedef struct hw_pic_t {
    uint32_t id;
    us_asset_picture_t head;
    uint32_t *px;
    uint8_t *grey;
} hw_pic_t;
// Reads a picture's header alone.
bool hw_pic_head(uint32_t id, us_asset_picture_t *out);
// The levels of picture `id`'s variant chain: 1 and the smaller variants that follow it at the next ids (formats.toml
// pack.index_entry meta), each the same picture at half the scale of the one before: a walk over a class's pictures
// steps by it, or it takes one picture again at another scale (the first PSP runs' identical backdrops).
uint32_t hw_pic_levels(uint32_t id);
// The step from picture `id` to the next picture of its class: its levels (seed.txt's c3.pkg.chain_walk=0: 1).
uint32_t hw_pic_step(uint32_t id);
// Makes picture `id` resident through frames of the scene and copies its stored texels (frame 0) into the work arena.
bool hw_pic_read(uint32_t id, hw_pic_t *out);
// The first grey picture of the canvas's size (I8 at stored scale one, uncropped: a soft mask fixed to the canvas)
// among the first `scan_max` pictures of the fx, obj, cg, bg and ui classes, or 0.
uint32_t hw_pkg_canvas_mask(uint32_t scan_max);

// The scene the items build through scene's ops and render draws: canvas y = screen y + hw_scene_camera_y().
us_scene_t *hw_scene(void);
// A fresh scene (us_scene_init) with the camera centring the canvas on the screen; scene time carries on.
void hw_scene_reset(void);
int32_t hw_scene_camera_y(void);
// The scene time of the next frame (us).
uint64_t hw_scene_now(void);
// Applies `op` at the next frame's scene time: false on an error.
bool hw_scene_op(const us_op_t *op);
// Applies background op `op` (BG_FADE, BG_RULE) of picture `id` at the next frame's scene time with the facts the
// runtime gives it (play: its source frame at canvas scale, which centres it on the canvas): false on an error.
bool hw_scene_bg_op(const us_op_t *op, uint32_t id);
// Shows picture `id` as the background from the next frame (BG_FADE with no time, through hw_scene_bg_op).
bool hw_scene_background(uint32_t id);
// Where a background of header `h` shows on screen through the items' camera (centred on the canvas, its source frame
// at canvas scale): *r, and its pixels (0 when none shows).
uint32_t hw_scene_bg_rect(const us_asset_picture_t *h, hw_rect_t *r);
// One frame of render (begin, the scene advanced, the reader, the draw, the end; the scene time moves on a vblank
// when it drew): with `drain` the GE's time from the hand-over to completion (us), else 0 (the pipeline keeps
// running, paced by the display).
uint32_t hw_scene_frame(bool drain);
// Advances the scene to its time and moves that time on a vblank, without drawing (frames drawn by other means).
void hw_scene_tick(void);
// Whether that frame stalled on a picture not resident yet.
bool hw_scene_stalled(void);
// Frames until one is drawn whole (the pictures it needs arrive): false when none was.
bool hw_scene_drawn(void);
// The pixels of the last frame drawn whole (stride US_VRAM_STRIDE_PX).
const uint32_t *hw_scene_px(void);
// A function each frame calls before its draw (NULL: none).
void hw_scene_reader(bool (*reader)(void *ctx), void *ctx);

// ---- the background load (the real load of check3.md's timing items) -------------------------------

// Starts what the timing items run beside: with `mixer` the audio mixer (snd, audio, the us_audio thread) playing two
// looping SAS clips and, with the package, two looping music streams through the loader; with `reader` a thread with
// the loader's identity reading 64 KiB chunks back to back. Idempotent; the reader stops with hw_load_reader_stop. A
// mixer halted earlier in the run is not restarted (recorded).
void hw_load_start(bool mixer, bool reader);
// Stops the reader thread (item 8 measures the card alone).
void hw_load_reader_stop(void);
// Whether snd is up (its decoders are open) and the mixer thread runs.
bool hw_snd_up(void);
bool hw_audio_running(void);
// Brings snd up without the mixer (the regression probes drive it from main); false when its init failed (a previous
// program's modules or SRC channel still held: ruling LR-178), recorded once (c3.load.snd_init, its raw codes, snd's
// and sys's) with what it took given back, and never tried again in the run.
bool hw_snd_start(void);
// Whether the mixer item `item`'s load needs can run (snd up, or brought up now); false once snd's init failed, the
// item then recorded skipped (c3.item<n>, its branch open).
bool hw_load_can_mix(uint32_t item);
// The end of a link run, before the program gives back what it holds (unload.c): the mixer halted, the reader stopped
// and the loader's files closed, each waited for at most `wait_ms`, each result recorded (c3.link.stop.*); false when
// a thread did not stop (it may still be inside the firmware: the program then parks instead of unloading).
bool hw_load_stop(uint32_t wait_ms);
// No load beside item 12's quiet rounds: the reader stopped and the mixer parked (if it runs), recorded
// (c3.load.hushed); hw_load_unhush lets the parked mixer go on (snd re-created under it, as hw_load_fresh does), and
// the next hw_load_start starts the reader again.
void hw_load_hush(void);
void hw_load_unhush(void);
// Stops the mixer thread (the snd probes drive snd from main); snd stays up. A halted mixer is not restarted.
void hw_audio_halt(void);
// The mixer up (started if it was not) with the load's sounds off: the owner listens to item 7's samples alone; the
// next hw_load_start with the mixer turns them on again.
void hw_load_quiet(void);
// hw_load_quiet, then snd re-created under the parked mixer (us_snd_resume: the decoders reopened, the SAS
// re-initialised, as a resume does): an owner item's sounds start from the state boot leaves, whatever ran before
// (item 10's own decoders, the regression probes' decodes and voices); c3.load.fresh its result.
void hw_load_fresh(void);
// hw_wait_button(mask, HW_FOREVER) with a sound cue: the load's clip at full level for a moment every few seconds
// (with the mixer running) until a press; with pad.txt, one round of the cue.
uint32_t hw_wait_cued(uint32_t mask);
// The runtime's suspend steps before a sleep (system.md section 3): the mixer parked (each sound's position kept),
// then the loader suspended (every file closed). And its resume steps: the loader resumed (the files opened again),
// snd re-created unless `snd_resumed` says the caller did it, the mixer resumed: the loader's error, else snd's.
void hw_load_suspend(void);
US_MUST_CHECK us_err_t hw_load_resume(bool snd_resumed);
// The mixer's counts (c3.load.audio.*) at the run's end, unless written when it halted.
void hw_load_report(void);

// ---- item 3's synthetic stack (item4.c) --------------------------------------------------------------

// A frame of item 3's synthetic stack (the rule alpha, a background, six bust shots and eight small sprites, the
// composite from SNAP, the blur at item 3's width, a filter, the window's panel), moving with its number.
#define HW_STACK_NO_FILTER 2u
typedef struct hw_stack_t {
    uint32_t f;      // the frame's number: its motion and the transition's progress
    uint32_t frames; // the run's frames
    uint32_t filter; // US_VRAM_FILTER_IN_PLACE, US_VRAM_FILTER_BANDED or HW_STACK_NO_FILTER
    uint32_t scale;  // the bust shots' draw scale (Q16; below one: minified)
} hw_stack_t;
// Makes its textures (once) and puts the composite image into SNAP.
void hw_stack_ready(void);
// Draws frame *(const hw_stack_t *)arg (an hw_draw_t).
void hw_stack_draw(void *arg);

// ---- the items (check3.md) and the regression probes (testing.md T-HW-REG) --------------------------

void hw_item1(void);
void hw_item2(void);
void hw_item3(void);
void hw_item5(void);
void hw_item7(void);
void hw_item4(void);
void hw_item6(void);
void hw_item8(void);
void hw_item9(void);
void hw_item10(void);
void hw_item11(void);
void hw_item12(void);
void hw_item13(void);
void hw_reg_ge(void);
void hw_reg_ge2(void);
void hw_reg_snd(void);
void hw_reg_mp3(void);
void hw_reg_sys(void);
// A synthetic ADPCM clip of `blocks` blocks in the work arena (one sine period a block), looping over all of them with
// `loop` (the loop flags of the converter's looping clips), else a one-shot (reg_snd.c).
us_dma_buf_t hw_snd_clip(uint32_t blocks, bool loop);
// A one-shot SAS tone through snd on the main thread (the mixer halted): `key`=pass when its end flag comes within
// a grain of its computed end; whether it passed.
bool hw_snd_tone_check(const char *key);
// One grain of the SAS mixed and played by the calling thread (the mixer halted or parked): false on an error.
bool hw_snd_grain(void);

#endif // HW_H
