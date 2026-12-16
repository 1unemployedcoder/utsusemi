// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The single owner of sceGu*, sceGe*, sceDisplay* and pspDebugScreen* (ADR-0016, ADR-0041; C-MOD-2): GE init
// with dither off (INV-GPU-3), the two display lists of a frame pipeline with one frame of latency, the
// frame-buffer swap at the vblank, the vblank count scene time is made of, the completion fence that frees
// cache blocks, texture binding with the flush or sync its origin needs (INV-GPU-4), the draws, copies and
// targets the passes are made of, and the last-resort debug text screen. Two implementations behind this
// header: gpu/psp/ (the firmware) and gpu/host/ (macOS: a recorder of every call, gpu/host/gpu_host.h);
// the logic both share is gpu.c. Coordinates are pixels of the surface drawn into; colours are 0xAABBGGRR
// (the GE's 8888 order); every surface is 8888, a texture 8888 or indexed (us_gpu_format_t).

#ifndef US_GPU_H
#define US_GPU_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "mem/mem.h"
#include "mem/us_dma.h"

// ---- boot ------------------------------------------------------------------------------------------

// Starts the GE (render.md section 3.3, ADR-0016): takes the display lists (spec/modules.toml
// runtime.gpu.params: display_lists of display_list_bytes) from `arena`, gpu's boot arena; sets up the two
// frame buffers of spec/vram.toml (FB0, FB1) with every GE state the passes do not set off, dither
// included and never turned on (INV-GPU-3); clears both frame buffers to black and shows one. Errors:
// US_E_MEM_SEALED after us_mem_seal, US_E_MEM_BUDGET when the arena is short; nothing is started then.
// A GE that refuses to start, or reports less eDRAM than the VRAM map needs (ADR-0084), is a failed
// US_ASSERT. Boot, main, once.
US_THREADS(main)
US_MUST_CHECK us_err_t us_gpu_init(us_mem_arena_t *arena);

// ---- the frame (architecture.md section 6, phases 6 and 7; ADR-0041) -------------------------------

// Starts building the next display list (phase 6): its number is us_gpu_list_number() from now until
// us_gpu_frame_end, it draws into the back buffer (us_gpu_back_buffer, already the target) and starts
// from the base state of us_gpu_init with no texture bound. The list's memory was last read by the GE two
// lists ago, which the previous us_gpu_frame_end completed (asserted: architecture.md section 7). Calling
// it while a list is being built is a failed US_ASSERT. Main.
US_THREADS(main)
void us_gpu_frame_begin(void);

// Ends the frame (phase 7): finishes the list and writes it back for the GE (INV-GPU-4), waits until the GE
// has completed the previous list (the completion fence), shows the frame buffer that list drew at the
// next vblank, waits for that vblank and hands this list to the GE, which draws it while the CPU builds the
// next one. A frame whose previous list is late shows the frame before once more (render.md section 6).
// Only after us_gpu_frame_begin (asserted). Main.
US_THREADS(main)
void us_gpu_frame_end(void);

// Ends a frame that draws nothing, keeping the last frame drawn whole on screen (a residency stall, script.md
// section 8: no swap): the list is finished and dropped, never handed to the GE; the list before it, the last
// one handed over, is completed and its frame buffer shown from the next vblank (as us_gpu_frame_end would),
// and that vblank is waited for. The next us_gpu_frame_begin builds a list of the same number into the same
// back buffer, still off screen. Only after us_gpu_frame_begin (asserted). Main.
US_THREADS(main)
void us_gpu_frame_hold(void);

// What draws over a frame between the fence and the swap (ruling LR-32): the system dialog's update, which the utility
// draws over the frame once its display list has completed and before it is shown (dlg.h us_dlg_update; system.md
// section 2). Called with the VRAM offset of that frame buffer.
typedef void (*us_gpu_overlay_t)(uint32_t fb);

// Makes `overlay` (NULL: none, the boot state) run in us_gpu_frame_end and us_gpu_frame_hold after the fence (the list
// that drew the frame about to be shown has completed, the list being finished is not handed over yet, so the GE is
// idle) and before that frame buffer is shown: once per frame buffer a list drew, so a frame shown again after a hold
// is not drawn over twice. Main.
US_THREADS(main)
void us_gpu_set_overlay(us_gpu_overlay_t overlay);

// A test build's word that the GE is idle (the frame-counter build's debug channel writes to the link only then, so its
// USB transfers never share the memory bus with the GE's draws: lane CPUFRAME). Called with `ctx` and the display's
// scanline (0 unless us_gpu_record is on) in us_gpu_frame_end and us_gpu_frame_hold once the fence has returned and the
// overlay has drawn, before the frame buffer is shown and the vblank waited for: every list handed over is complete and
// the one being finished is handed over only after that vblank (a system dialog's own GE work, the overlay's, aside).
typedef void (*us_gpu_idle_t)(void *ctx, uint32_t line);

// Makes `idle` (NULL: none, the boot state and the product's) run with `ctx` where us_gpu_idle_t says. Main.
US_THREADS(main)
void us_gpu_set_idle(us_gpu_idle_t idle, void *ctx);

// Waits until the GE has completed every list handed to it: before a suspend (system.md section 3) and
// the exit, and before the CPU reads what the last list drew. Not while a list is being built (asserted).
// Main.
US_THREADS(main)
void us_gpu_drain(void);

// No report of the display (us_gpu_facts_t seen): recording is off, or it reports no frame buffer inside VRAM.
#define US_GPU_SEEN_NONE UINT32_MAX

// What the last us_gpu_frame_end or us_gpu_frame_hold did (render.md section 11's display fence), for the frame
// recorder (app.h us_app_rec_t): the list it handed to the GE and the frame buffer that list draws, the frame buffer
// it asked the display to show from the vblank, the copies of the frame's list, and, while us_gpu_record is on, the
// display's own side: the frame buffers it reported at the hand-over, in effect and for the next frame (the GE must
// never draw the one it scans out, and after the vblank asked for both should be the one asked for), and the
// scanlines and vblank at the frame's end, after the completion fence and at the hand-over.
typedef struct us_gpu_facts_t {
    uint32_t list;        // the list handed to the GE after the vblank (0: a hold, none)
    uint32_t drawn;       // the frame buffer that list draws, a VRAM offset (a hold: the one its dropped list drew)
    uint32_t shown;       // the frame buffer the display was asked to show from the vblank, a VRAM offset
    uint32_t seen;        // the frame buffer the display reported in effect after the vblank (US_GPU_SEEN_NONE: not
                          // recording)
    uint32_t seen_next;   // and the one it reported for the next frame (a frame buffer asked for and not yet taken)
    uint32_t copies;      // the frame's copies: bit 5 x the source's region + the destination's (us_gpu_region)
    uint32_t done_vcount; // the vblank counter once the list before was complete (recording)
    uint32_t end_vcount;  // and as the frame's end began (recording): the CPU at the fence
    uint16_t end_line;    // the display's scanline as the frame's end began (recording)
    uint16_t done_line;   // and once the list before was complete
    uint16_t kick_line;   // and at the hand-over, after the vblank (a hold: after the vblank)
    uint16_t pad;
} us_gpu_facts_t;

// The region of the VRAM map (spec/vram.toml, in its order) that holds `offset`: 0 FB0, 1 FB1, 2 R1 (SNAP), 3 R2,
// 4 R3. Pure; any thread.
US_THREADS(any)
uint32_t us_gpu_region(uint32_t offset);

// Turns the display's reports and scanlines of us_gpu_facts_t on or off (the boot state: off; the frame-counter
// build's recorder turns them on): seven firmware calls a frame. Turning them on measures them: the nanoseconds the
// calls of one frame take, averaged over a few rounds (0 when turned off). Main.
US_THREADS(main)
uint32_t us_gpu_record(bool on);

// What the last frame end or hold did (all zero before the first). Main.
US_THREADS(main)
us_gpu_facts_t us_gpu_facts(void);

// The display's vblank counter (sceDisplayGetVcount; the host's virtual vblanks): scene time advances by
// its difference between two frames (render.md section 2, INV-TIME-3), each vblank
// spec/modules.toml runtime.gpu.params.vblank_ms. It wraps. Main.
US_THREADS(main)
uint32_t us_gpu_vblank_count(void);

// The number of the display list being built (1 for the first list of the session, one more per frame):
// what a cache block that the list samples is stamped with (render.md section 11). Only between
// us_gpu_frame_begin and us_gpu_frame_end (asserted). Main.
US_THREADS(main)
uint32_t us_gpu_list_number(void);

// Whether the GE has completed display list `list` (a number us_gpu_list_number gave), so that nothing it
// sampled is still read: the fence the cache waits for before it hands a block to the loader (render.md
// section 11). Completion is learnt when gpu waits for it (us_gpu_frame_end, us_gpu_drain). Wrap-safe for
// lists within 2^31 of each other. Main.
US_THREADS(main)
bool us_gpu_list_done(uint32_t list);

// `bytes` (a multiple of 16) of the display list being built, 64-byte aligned, for data the GE reads when it
// runs the list: a palette written for this frame (us_gpu_clut). It lives exactly as long as the list and is
// written back with it (INV-GPU-4), so it needs no buffer, fence or write-back of its own; what the CPU
// writes into it after the call is what the GE reads. The list's room bounds it (asserted). Only while a
// list is being built (asserted). Main.
US_THREADS(main)
void *us_gpu_list_memory(uint32_t bytes);

// ---- surfaces, targets and the CPU's view of VRAM --------------------------------------------------

// A rectangle of VRAM in 8888 pixels: a frame buffer, or an allocation of the VRAM map (vram.h).
typedef struct us_gpu_surface_t {
    uint32_t offset;    // its first pixel: bytes from the start of VRAM, a multiple of 16
    uint32_t stride_px; // pixels per row in memory
    uint32_t w;         // its width in pixels, at most stride_px
    uint32_t h;         // its height in pixels
} us_gpu_surface_t;

// The frame buffer the list being built draws into (480x272 at stride 512, spec/vram.toml FB0 or FB1).
// Only while a list is being built (asserted). Main.
US_THREADS(main)
us_gpu_surface_t us_gpu_back_buffer(void);

// Makes `surface` the target of the draws and clears that follow (the GE's draw buffer, with the scissor
// at the surface's size): the back buffer, or an allocation of the VRAM map that a pass renders into. A
// surface not inside VRAM, or not starting on 16 bytes, is a failed US_ASSERT. Only while a list is being
// built (asserted). Main.
US_THREADS(main)
void us_gpu_target(const us_gpu_surface_t *surface);

// Makes `surface` (validated as us_gpu_target) the target viewed as 16-bit 5650 pixels, two per 8888 pixel, so
// that its rows are 2 * w pixels wide: the high byte of every second 16-bit pixel is the 8888 pixel's alpha
// byte, which a draw from a 5650 palette whose entries are `a << 8` writes exactly (render.md section 3.3
// pass 1, ADR-0011; the rule alpha's 16-bit alias). A draw through it clobbers the 8888 colour too.
// us_gpu_target returns to the 8888 view. Only while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_target_alias16(const us_gpu_surface_t *surface);

// The VRAM offset of the frame buffer on screen (the save icon reads the scene there, system.md section 1).
// Main.
US_THREADS(main)
uint32_t us_gpu_display_offset(void);

// The CPU's view of VRAM at `offset` (inside VRAM, asserted): through the uncached mirror, the only way the
// CPU reads VRAM (C-MEM-2). What the GE draws is there once the list that draws it is done
// (us_gpu_list_done). Main.
US_THREADS(main)
const void *us_gpu_vram_view(uint32_t offset);

// ---- textures (render.md section 11, C-MEM-2, INV-GPU-4) -------------------------------------------

// Where a texture's texels come from, which decides what the GE must do before it samples them.
typedef enum us_gpu_origin_t {
    // RAM: written back by its writer (us_sys_dma_to_device) or read from the card; the GE's texture cache
    // is flushed, so no texel of an earlier texture at the same address is sampled
    US_GPU_ORIGIN_RAM = 0,
    // VRAM written by us_gpu_copy: the GE waits for the copy to land (TEXSYNC), then flushes its cache
    US_GPU_ORIGIN_VRAM_COPY = 1,
    // VRAM the GE rendered into (us_gpu_target): the texture cache is flushed (TEXFLUSH)
    US_GPU_ORIGIN_VRAM_TARGET = 2,
} us_gpu_origin_t;

// The texel formats of a texture.
typedef enum us_gpu_format_t {
    US_GPU_FORMAT_8888 = 0, // 32-bit colour, 0xAABBGGRR (a descriptor's zero value)
    US_GPU_FORMAT_T8 = 1,   // 8-bit indices into the palette loaded last (us_gpu_clut): rule masks, T8 pictures
    US_GPU_FORMAT_T32 = 2,  // 32-bit indices into it, one byte of each texel chosen by the palette's shift: an
                            // 8888 surface read channel by channel (the luminance filter, render.md section 8)
    US_GPU_FORMAT_T4 = 3,   // 4-bit indices into the palette loaded last, two texels a byte, the left one in the
                            // low nibble (the converter's order, psp.atlas): the glyph atlases (ADR-0047)
} us_gpu_format_t;

// A texture, linear or swizzled, sampled clamped at its edges (the edge texel repeats beyond them).
typedef struct us_gpu_tex_t {
    const us_dma_buf_t *ram; // US_GPU_ORIGIN_RAM: the device buffer holding the texels; NULL for VRAM
    uint32_t offset;         // the first texel: bytes into *ram (RAM), or from the start of VRAM; 16-aligned
    uint32_t stride_px;      // texels per row in memory (the GE's buffer width)
    uint8_t log2_w;          // the texture's width is 2^log2_w texels
    uint8_t log2_h;          // the texture's height is 2^log2_h texels
    us_gpu_format_t format;  // its texels
    bool swizzled;           // stored in the GE's swizzled blocks of 16 bytes by 8 rows (the converter's tiles and
                             // atlas pages are), so a row is whole blocks (asserted)
    bool linear;             // sampled bilinearly (scaled and sub-pixel draws); nearest otherwise
} us_gpu_tex_t;

// The entries of a palette that T8 and T32 textures index (a byte of the texel).
#define US_GPU_CLUT_ENTRIES 256u
// The entries of a palette that T4 textures index (a nibble): a glyph palette, one per text colour
// (text.md section 4).
#define US_GPU_CLUT_ENTRIES_T4 16u

// The format of a palette's entries.
typedef enum us_gpu_clut_format_t {
    US_GPU_CLUT_5650 = 0, // 16-bit 5650 colours (the rule ramp through the 16-bit alias)
    US_GPU_CLUT_8888 = 1, // 32-bit 8888 colours, 0xAABBGGRR
} us_gpu_clut_format_t;

// Loads the palette of the indexed textures that follow: `count` entries (US_GPU_CLUT_ENTRIES or
// US_GPU_CLUT_ENTRIES_T4, asserted) of `format` at `entries`, memory of this list (us_gpu_list_memory,
// asserted), written before the list ends. A texel's index is (texel >> shift) & (count - 1): `shift` 0, 8, 16
// or 24 picks a byte of a T32 texel (asserted); 0 for T8, T4 and every 16-entry palette (asserted). A sprite
// samples an indexed texture only after a palette of its list holds every index it has: 16 entries for T4, 256
// for T8 and T32 (asserted at the sprite; each list starts with none). Only while a list is being built
// (asserted). Main.
US_THREADS(main)
void us_gpu_clut(const void *entries, us_gpu_clut_format_t format, uint32_t count, uint32_t shift);

// Binds `tex` for the sprites that follow, with what its origin needs before the GE samples it: TEXFLUSH
// for RAM and a VRAM target, TEXSYNC then TEXFLUSH for a VRAM copy. The texels must be where `origin` says
// (a RAM texture inside its buffer, a VRAM texture inside VRAM, both 16-aligned; asserted), and a RAM
// texture the CPU wrote must have been written back (C-MEM-2). The only way a texture reaches the GE. Only
// while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_tex_bind(const us_gpu_tex_t *tex, us_gpu_origin_t origin);

// ---- draws and copies ------------------------------------------------------------------------------

// A rectangle of pixels or texels: [x0, x1) x [y0, y1), so x1 - x0 is its width.
typedef struct us_gpu_rect_t {
    int16_t x0; // the left column
    int16_t y0; // the top row
    int16_t x1; // one past the right column
    int16_t y1; // one past the bottom row
} us_gpu_rect_t;

// Clears the whole target to `abgr`'s colour; the alpha byte of the target is left as it is (a colour-only
// clear; render.md section 3.3, ADR-0011). Only while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_clear(uint32_t abgr);

// Fills `r` of the target with `abgr`, replacing the colour there. An empty rectangle draws nothing. Only
// while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_fill(const us_gpu_rect_t *r, uint32_t abgr);

// Restricts the draws and fills that follow to the pixels `r` of the target (the GE's scissor; inside the target and
// not empty, asserted): a sprite is cut there exactly, its texture coordinates as they are (render.md section 9's
// coverage band and the box around it, ruling W4-R23). us_gpu_target and us_gpu_target_alias16 make the whole target
// the scissor again. Only while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_scissor(const us_gpu_rect_t *r);

// Draws the bound texture's texels `uv` onto the pixels `r` of the target (1:1 when the two have one size;
// scaled otherwise), as one sprite: the texels, modulated (us_gpu_modulate), replace the target's colour or
// blend with it (us_gpu_blend). An empty `r` draws nothing; `uv`'s texels are not negative (asserted). It is a
// batch of one (us_gpu_batch). Only after us_gpu_tex_bind in this list, and an indexed texture after a palette
// that holds its indices (us_gpu_clut; asserted). Main.
US_THREADS(main)
void us_gpu_sprite(const us_gpu_rect_t *r, const us_gpu_rect_t *uv);

// A vertex array of whole-pixel sprites in the display list being built (ruling LR-24): room for its sprites is
// reserved at once, each sprite is written into its slot (one at a time, or many in one call), and any run of written
// slots is drawn with one draw call, so a sprite costs its two vertices in the list (20 bytes) and a run one call.
// Its fields are gpu's.
typedef struct us_gpu_batch_t {
    void *at;      // the vertices, in the list (the platform's layout)
    uint32_t list; // the list it belongs to (us_gpu_list_number)
    uint32_t room; // the sprites it has room for
} us_gpu_batch_t;

// One sprite us_gpu_batch_put writes: the pixels it draws and the slot of the batch it goes to.
typedef struct us_gpu_sprite_t {
    us_gpu_rect_t r;
    uint32_t slot;
} us_gpu_sprite_t;

// Reserves room for `room` (at least 1) sprites in the list being built; the slots hold nothing until written.
// The list's room bounds it (asserted). Only while a list is being built (asserted). Main.
US_THREADS(main)
us_gpu_batch_t us_gpu_batch(uint32_t room);

// Writes slot `i` of `b` (below its room, asserted): the texels `uv` onto the pixels `r`, as us_gpu_sprite draws
// them; `r` not empty, `uv`'s texels not negative (asserted). Only in the list `b` belongs to (asserted). Main.
US_THREADS(main)
void us_gpu_batch_set(const us_gpu_batch_t *b, uint32_t i, const us_gpu_rect_t *r, const us_gpu_rect_t *uv);

// Writes `n` sprites into `b` in one call, each into its own slot (below the room, asserted), in any order: the texels
// `uv` (not negative, asserted) onto its pixels (not empty, asserted), as us_gpu_batch_set writes one. Only in the
// list `b` belongs to (asserted). Main.
US_THREADS(main)
void us_gpu_batch_put(const us_gpu_batch_t *b, const us_gpu_sprite_t *sprites, uint32_t n, const us_gpu_rect_t *uv);

// A run of a batch's slots and the colour its texels are modulated by (us_gpu_batch_draw_runs).
typedef struct us_gpu_run_t {
    uint32_t first;
    uint32_t count; // at least 1
    uint32_t abgr;  // as us_gpu_modulate takes it
} us_gpu_run_t;

// Draws `n` runs of `b` in one call, each as us_gpu_modulate(run's colour) and then us_gpu_batch_draw(b, its first,
// its count) would (the same bytes in the list); the last run's modulation holds after it. Each run inside the room,
// not empty (asserted); the conditions of us_gpu_batch_draw hold. Main.
US_THREADS(main)
void us_gpu_batch_draw_runs(const us_gpu_batch_t *b, const us_gpu_run_t *runs, uint32_t n);

// Draws slots [first, first + count) of `b` (inside its room, asserted; each written, which the host recorder
// checks) from the texture bound last
// with the draw state set last, in slot order, as one draw call; a count of 0 draws nothing. A batch may be drawn
// in parts and a part more than once. The texture and palette conditions of us_gpu_sprite hold (asserted). Only in
// the list `b` belongs to (asserted). Main.
US_THREADS(main)
void us_gpu_batch_draw(const us_gpu_batch_t *b, uint32_t first, uint32_t count);

// Sixteenths: the unit of a us_gpu_quad_t's coordinates.
#define US_GPU_SUB 16

// A sprite at sub-pixel and sub-texel positions, in sixteenths of a pixel and of a texel. A pixel samples the
// texture at its centre mapped linearly onto [u0, u1) x [v0, v1); a texel's centre is its index plus a half,
// so a sample half a texel off a centre averages two texels when the texture is linear (render.md section 7's
// taps).
typedef struct us_gpu_quad_t {
    int32_t x0; // the left edge, in sixteenths of the target's pixels
    int32_t y0; // the top edge
    int32_t x1; // the right edge, past the last pixel
    int32_t y1; // the bottom edge
    int32_t u0; // the texture coordinate at the left edge, in sixteenths of a texel
    int32_t v0; // at the top edge
    int32_t u1; // at the right edge
    int32_t v1; // at the bottom edge
} us_gpu_quad_t;

// Draws the bound texture onto the target as us_gpu_sprite does, at the positions of `q`, in vertical strips
// `strip_px` target pixels wide (0: one sprite), each sampling its share of [u0, u1): strips keep a wide
// texture's rows in the GE's texture cache (render.md section 10's 32-px strips; the Stage 0 alias pass in
// strips of 64 [r:bench:b3.333.d.strip64.us.p99=813]). An empty quad draws nothing. Only after us_gpu_tex_bind
// in this list, and an indexed texture after its palette (us_gpu_clut; asserted). Main.
US_THREADS(main)
void us_gpu_sprite_fine(const us_gpu_quad_t *q, uint32_t strip_px);

// Draws the bound texture at the positions of `count` quads, each one sprite as us_gpu_sprite_fine with no strips
// draws it, in as few draw calls as the port allows (a vertex array of up to 16 sprites): a sway's row strips, a few
// rows tall each (render.md section 8: one strip per row band), which strips of their own and a call each would
// multiply in the display list. Empty quads draw nothing. As us_gpu_sprite_fine, only after us_gpu_tex_bind in this
// list, and an indexed texture after its palette (asserted). Main.
US_THREADS(main)
void us_gpu_sprites_fine(const us_gpu_quad_t *quads, uint32_t count);

// A corner of a textured polygon: its position in sixteenths of the target's pixels and its texture coordinate in
// sixteenths of a texel (us_gpu_quad_t's units).
typedef struct us_gpu_vertex_t {
    int32_t x;
    int32_t y;
    int32_t u;
    int32_t v;
} us_gpu_vertex_t;

// The most corners a quad keeps once clipped to the target (four edges cut a convex quad into at most eight).
#define US_GPU_FAN_MAX 8u

// Draws the bound texture onto the parallelogram v[0], v[1], v[2], v[3] (its corners in order around it, v[0] + v[2]
// = v[1] + v[3]: a rotated or sheared rectangle, render.md section 3.3 pass 4's rotated quad), its texels mapped
// affinely (a pixel samples at its centre; the edge texel repeats beyond the texture, us_gpu_tex_t), modulated and
// blended as us_gpu_sprite draws. The quad is cut to the target on the CPU, so no corner off the target reaches the
// GE, and drawn as one triangle fan of at most US_GPU_FAN_MAX corners; nothing when no part of it is on the target.
// Only after us_gpu_tex_bind in this list, and an indexed texture after its palette (us_gpu_clut; asserted). Main.
US_THREADS(main)
void us_gpu_quad4(const us_gpu_vertex_t v[4]);

// A blend equation's operation.
typedef enum us_gpu_blend_op_t {
    US_GPU_BLEND_ADD = 0,              // source term + destination term
    US_GPU_BLEND_SUBTRACT = 1,         // source term - destination term
    US_GPU_BLEND_REVERSE_SUBTRACT = 2, // destination term - source term (a coverage band's decrements, render.md
                                       // section 9 with ruling W4-R23)
} us_gpu_blend_op_t;

// A blend factor: the GE's own numbering.
typedef enum us_gpu_factor_t {
    US_GPU_FACTOR_OTHER = 0,               // the other operand's colour (the destination's for the source term)
    US_GPU_FACTOR_ONE_MINUS_OTHER = 1,     // its complement
    US_GPU_FACTOR_SRC_ALPHA = 2,           // the source's alpha
    US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA = 3, // its complement
    US_GPU_FACTOR_DST_ALPHA = 4,           // the target's alpha byte
    US_GPU_FACTOR_ONE_MINUS_DST_ALPHA = 5, // its complement
    US_GPU_FACTOR_FIX = 10,                // the term's fixed colour
} us_gpu_factor_t;

// How the draws that follow combine with the target: per colour channel op(src x src factor, dst x dst
// factor), each product the GE's ((2c + 1)(2f + 1)) >> 10 of two bytes (provenance.md PF-13), the result
// saturated to [0, 255]. The alpha byte of the target is never written by a colour draw (ADR-0011).
typedef struct us_gpu_blend_t {
    us_gpu_blend_op_t op;
    us_gpu_factor_t src; // the source term's factor
    us_gpu_factor_t dst; // the destination term's factor
    uint32_t src_fix;    // US_GPU_FACTOR_FIX: the source term's colour, 0x00BBGGRR
    uint32_t dst_fix;    // US_GPU_FACTOR_FIX: the destination term's colour, 0x00BBGGRR
} us_gpu_blend_t;

// Blends the draws that follow with `blend`; NULL draws without blending (the base state of every list).
// Only while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_blend(const us_gpu_blend_t *blend);

// A logic operation of the draws on the target's colour.
typedef enum us_gpu_logic_t {
    US_GPU_LOGIC_OFF = 0, // none: the base state of every list
    US_GPU_LOGIC_XOR = 1, // the target's colour XOR the draw's: a white fill inverts the colour (the negative
                          // filter, render.md section 8); a logic draw keeps the alpha byte
                          // [r:bench:b2.333.logic_xor.alpha_unchanged=130560]
} us_gpu_logic_t;

// Applies `op` to the draws that follow (instead of a blend). Only while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_logic(us_gpu_logic_t op);

// Multiplies the texels of the sprites that follow by `abgr`, channel by channel: an object's opacity as its
// vertex colour (render.md section 10, section 2's hard light). 0xFFFFFFFF, the base state of every list, takes
// the texels as they are. Only while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_modulate(uint32_t abgr);

// Adds the texels of the sprites that follow to `abgr`'s colour, channel by channel and saturated, and multiplies their
// alpha by its alpha (the GE's TFX_ADD; PSPSDK pspgu.h sceGuTexFunc): with a white colour a sprite's colour is white
// and its alpha the texel's times the vertex alpha, so a blend by the source alpha writes a picture's coverage as a
// grey (render.md section 9's coverage band, ruling W4-R23). us_gpu_modulate returns to modulation. Only while a list
// is being built (asserted). Main.
US_THREADS(main)
void us_gpu_tex_add(uint32_t abgr);

// Copies the pixels `r` of `src` to `dst` at (dx, dy) with the GE's transfer engine (VRAM to VRAM, 8888):
// the snapshot of the scene band and the band copies of the passes. Both rectangles must lie inside their
// surfaces (asserted). A texture read from the destination is bound with US_GPU_ORIGIN_VRAM_COPY. Only
// while a list is being built (asserted). Main.
US_THREADS(main)
void us_gpu_copy(const us_gpu_surface_t *src, const us_gpu_rect_t *r, const us_gpu_surface_t *dst, uint32_t dx,
                 uint32_t dy);

// ---- the last-resort debug text screen -------------------------------------------------------------

// Shows `text` (ASCII; '\n' starts a line) from the top left of a black screen, drawn by the CPU: the
// fatal path's screen when the font pack cannot be read (system.md section 6). Waits for the GE first and
// returns once the screen is shown (a vblank later); a list being built is abandoned, and no frame follows.
// Main.
US_THREADS(main)
void us_gpu_debug_text(const char *text);

#endif // US_GPU_H
