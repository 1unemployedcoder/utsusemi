// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// gpu's private seam between the logic both platforms share (gpu.c) and the platform itself: every function
// here is implemented twice, by gpu/psp/gpu_psp.c on the firmware and by gpu/host/gpu_host.c on macOS, which
// records each call for the host tests. gpu.c decides what to emit and validates it; a port only emits.
// Results are the firmware's raw codes (negative: an error). Not a public header: only gpu includes it.

#ifndef US_GPU_PORT_H
#define US_GPU_PORT_H

#include "gen/us_budget.h"
#include "gpu/gpu.h"

// The GE's on/off states gpu.c sets by name, so that the base state of every list is decided in one place
// both platforms run (INV-GPU-3: dither is one of them and gpu.c never turns it on).
typedef enum us_gpu_port_cap_t {
    US_GPU_PORT_CAP_ALPHA_TEST = 0,
    US_GPU_PORT_CAP_DEPTH_TEST = 1,
    US_GPU_PORT_CAP_SCISSOR_TEST = 2,
    US_GPU_PORT_CAP_STENCIL_TEST = 3,
    US_GPU_PORT_CAP_BLEND = 4,
    US_GPU_PORT_CAP_CULL_FACE = 5,
    US_GPU_PORT_CAP_DITHER = 6,
    US_GPU_PORT_CAP_FOG = 7,
    US_GPU_PORT_CAP_TEXTURE = 8,
    US_GPU_PORT_CAP_LIGHTING = 9,
    US_GPU_PORT_CAP_COLOR_TEST = 10,
    US_GPU_PORT_CAP_LOGIC_OP = 11,
    US_GPU_PORT_CAP_COUNT = 12, // the number of states above
} us_gpu_port_cap_t;

// The display-list bytes each port call adds at most are spec/modules.toml runtime.gpu.params.port_bytes
// (gen/us_budget.h US_BUDGET_GPU_PORT_BYTES_*: measured on the pinned PSPSDK's libgu, the measurement stated there).
// Both ports use them: the PSP port checks the room before a call and asserts after it that the call added no more; the
// host recorder sums them as the size of the list it models, an upper bound of what the PSP's list holds (the display
// list's room, ruling LR-24). The calls whose bytes grow with their argument: us_gpu_port_list_memory(bytes): the jump,
// the bytes and the 64-byte alignment's slack
#define US_GPU_PORT_BYTES_LIST_MEMORY(bytes)                                                                           \
    (US_BUDGET_GPU_PORT_BYTES_JUMP + (bytes) + US_BUDGET_GPU_PORT_BYTES_LIST_MEMORY_ALIGN)
// us_gpu_port_batch(count): the jump and `count` sprites' whole-pixel vertices
#define US_GPU_PORT_BYTES_BATCH(count) (US_BUDGET_GPU_PORT_BYTES_JUMP + (count) * US_BUDGET_GPU_PORT_BYTES_SPRITE)
// us_gpu_port_fan(count): the jump, the draw and `count` sub-pixel vertices of 20 bytes (a sub-pixel sprite's half)
#define US_GPU_PORT_BYTES_FAN(count)                                                                                   \
    (US_BUDGET_GPU_PORT_BYTES_JUMP + US_BUDGET_GPU_PORT_BYTES_DRAW +                                                   \
     (count) * (US_BUDGET_GPU_PORT_BYTES_SPRITE_FINE / 2u))

// Starts the GE with a list at `scratch` (`scratch_bytes`, free until the first frame): frame buffers at
// `fb_draw` (drawn first) and `fb_shown` (shown), the screen's offset, viewport and scissor, the fixed
// state of us_gpu_port_list_start; clears both frame buffers to black and turns the display on showing
// `fb_shown`. Its result code. The base state's on/off states follow in the same list (us_gpu_port_set).
US_THREADS(main)
int32_t us_gpu_port_init_begin(void *scratch, uint32_t scratch_bytes, uint32_t fb_draw, uint32_t fb_shown);

// Ends the init list of us_gpu_port_init_begin, runs it to completion and turns the display on; its
// result code.
US_THREADS(main)
int32_t us_gpu_port_init_end(void);

// The bytes of eDRAM the GE reports.
US_THREADS(main)
uint32_t us_gpu_port_edram_bytes(void);

// Starts building a display list in `list` (`bytes` long, 16-aligned), drawing into the frame buffer at
// VRAM offset `fb` with the scissor at the screen and the fixed state (no depth writes, every colour bit
// written, texels replace the fragment, clamped, flat white); its result code.
US_THREADS(main)
int32_t us_gpu_port_list_start(void *list, uint32_t bytes, uint32_t fb);

// Ends the list being built; the bytes it holds (negative: an error).
US_THREADS(main)
int32_t us_gpu_port_list_finish(void);

// Hands the finished list at `list` to the GE, after every list handed before; its result code.
US_THREADS(main)
int32_t us_gpu_port_list_kick(const void *list);

// Waits until the GE has completed every list handed to it; its result code.
US_THREADS(main)
int32_t us_gpu_port_wait_idle(void);

// Shows the frame buffer at VRAM offset `fb` from the next vblank on; its result code.
US_THREADS(main)
int32_t us_gpu_port_display(uint32_t fb);

// Waits for the start of the next vblank; its result code.
US_THREADS(main)
int32_t us_gpu_port_wait_vblank(void);

// The display's vblank counter.
US_THREADS(main)
uint32_t us_gpu_port_vblank_count(void);

// The VRAM offset of the frame buffer the display reports in effect now (`next` false) or for the next frame (`next`:
// one asked for and not yet taken, else the same), as the display itself reports it (not gpu.c's record of what it
// asked for), or US_GPU_SEEN_NONE when it reports none inside VRAM. A query: nothing recorded.
US_THREADS(main)
uint32_t us_gpu_port_display_now(bool next);

// The display's scanline now (its horizontal sync count within the frame). A query: nothing recorded.
US_THREADS(main)
uint32_t us_gpu_port_scanline(void);

// Turns `cap` on or off in the list being built.
US_THREADS(main)
void us_gpu_port_set(us_gpu_port_cap_t cap, bool on);

// Makes `surface` (validated) the draw buffer, with the scissor at its size.
US_THREADS(main)
void us_gpu_port_target(const us_gpu_surface_t *surface);

// Sets the scissor to `r` (validated, inside the target) until the next target.
US_THREADS(main)
void us_gpu_port_scissor(const us_gpu_rect_t *r);

// Clears the target to `abgr`'s colour, colour only.
US_THREADS(main)
void us_gpu_port_clear(uint32_t abgr);

// Fills `r` (not empty) with `abgr`, untextured.
US_THREADS(main)
void us_gpu_port_fill(const us_gpu_rect_t *r, uint32_t abgr);

// Sets the texture at `addr` (the GE's address: VRAM through us_gpu_port_vram_addr, RAM as it is) with the
// layout and filter of `tex`, without flushing or syncing.
US_THREADS(main)
void us_gpu_port_tex(const us_gpu_tex_t *tex, const void *addr);

// Makes the GE wait for its transfers before it reads textures (TEXSYNC).
US_THREADS(main)
void us_gpu_port_tex_sync(void);

// Flushes the GE's texture cache (TEXFLUSH).
US_THREADS(main)
void us_gpu_port_tex_flush(void);

// The most sprites one us_gpu_port_sprites call draws.
#define US_GPU_PORT_SPRITES_MAX 16u

// Draws `count` (1..US_GPU_PORT_SPRITES_MAX) sprites of the texture set last at the positions of `quads`
// (gpu.h us_gpu_quad_t), with the draw state set last: one vertex array, whole-pixel vertices when every
// coordinate is whole and fits them (US_BUDGET_GPU_PORT_BYTES_SPRITE a sprite), sub-pixel ones otherwise
// (US_BUDGET_GPU_PORT_BYTES_SPRITE_FINE), plus the jump and the draw.
US_THREADS(main)
void us_gpu_port_sprites(const us_gpu_quad_t *quads, uint32_t count);

// Reserves list memory for the whole-pixel vertices of `count` sprites (gpu.h us_gpu_batch): their address in the
// port's own layout, or NULL when sceGu refuses (US_GPU_PORT_BYTES_BATCH).
US_THREADS(main)
void *us_gpu_port_batch(uint32_t count);

// Writes sprite `i` of the vertices at `at` (us_gpu_port_batch): the texels `uv` onto the pixels `r`, both whole and
// within the 16-bit vertex (texels unsigned; validated). Adds nothing to the list.
US_THREADS(main)
void us_gpu_port_batch_set(void *at, uint32_t i, const us_gpu_rect_t *r, const us_gpu_rect_t *uv);

// Writes `n` sprites into their slots of the vertices at `at` (us_gpu_port_batch, `room` slots) as
// us_gpu_port_batch_set does, each sampling `uv` (validated); false when a sprite's slot is past the room (it is not
// written) or its pixels are empty. Adds nothing to the list.
US_THREADS(main)
bool us_gpu_port_batch_put(void *at, uint32_t room, const us_gpu_sprite_t *sprites, uint32_t n,
                           const us_gpu_rect_t *uv);

// Draws sprites [first, first + count) of the vertices at `at` (all written) with the texture and the draw state set
// last: one vertex array (US_BUDGET_GPU_PORT_BYTES_DRAW).
US_THREADS(main)
void us_gpu_port_batch_draw(const void *at, uint32_t first, uint32_t count);

// Draws `n` runs of the vertices at `at` (all written), each as us_gpu_port_modulate(its colour) and then
// us_gpu_port_batch_draw(at, its first, its count) would: their bytes (US_BUDGET_GPU_PORT_BYTES_MODULATE plus
// US_BUDGET_GPU_PORT_BYTES_DRAW a run), the room checked once for all.
US_THREADS(main)
void us_gpu_port_batch_runs(const void *at, const us_gpu_run_t *runs, uint32_t n);

// Draws a triangle fan of `count` (3..US_GPU_FAN_MAX) sub-pixel vertices `v` (inside the target, validated) of the
// texture set last with the draw state set last: one vertex array (US_GPU_PORT_BYTES_FAN).
US_THREADS(main)
void us_gpu_port_fan(const us_gpu_vertex_t *v, uint32_t count);

// Makes `surface` the draw buffer viewed as 5650 at twice its stride, with the scissor at twice its width.
US_THREADS(main)
void us_gpu_port_target_alias16(const us_gpu_surface_t *surface);

// `bytes` of the list being built, 64-byte aligned (gpu.h us_gpu_list_memory).
US_THREADS(main)
void *us_gpu_port_list_memory(uint32_t bytes);

// Loads the palette of `count` entries (16 or 256) of `format` at `entries`, the index
// (texel >> shift) & (count - 1).
US_THREADS(main)
void us_gpu_port_clut(const void *entries, us_gpu_clut_format_t format, uint32_t count, uint32_t shift);

// Sets the blend equation (blending itself is the state US_GPU_PORT_CAP_BLEND).
US_THREADS(main)
void us_gpu_port_blend_func(const us_gpu_blend_t *blend);

// Sets the logic operation (applied while US_GPU_PORT_CAP_LOGIC_OP is on).
US_THREADS(main)
void us_gpu_port_logic_op(us_gpu_logic_t op);

// Makes the texels of the sprites that follow modulated by `abgr` (0xFFFFFFFF: replacing, as the fixed state).
US_THREADS(main)
void us_gpu_port_modulate(uint32_t abgr);

// Makes the texels of the sprites that follow added to `abgr`'s colour, their alpha multiplied by its alpha (TFX_ADD).
US_THREADS(main)
void us_gpu_port_tex_add(uint32_t abgr);

// Copies `w` x `h` 8888 pixels from (sx, sy) of `src` to (dx, dy) of `dst` with the transfer engine.
US_THREADS(main)
void us_gpu_port_copy(const us_gpu_surface_t *src, uint32_t sx, uint32_t sy, uint32_t w, uint32_t h,
                      const us_gpu_surface_t *dst, uint32_t dx, uint32_t dy);

// The GE's address of VRAM offset `offset` (for the texture and transfer registers).
US_THREADS(main)
const void *us_gpu_port_vram_addr(uint32_t offset);

// The CPU's uncached view of VRAM offset `offset`.
US_THREADS(main)
const void *us_gpu_port_vram_view(uint32_t offset);

// Shows `text` on a cleared frame buffer at VRAM offset `fb`, drawn by the CPU, and waits until the display
// shows it.
US_THREADS(main)
void us_gpu_port_debug_text(uint32_t fb, const char *text);

#endif // US_GPU_PORT_H
