// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis note A-17 (the colour filters' arithmetic, the rule ramp, the moving transitions; observed,
// no code).
// The full-frame GE passes of render.md section 3.3 and the hard-light object draw of section 2, as a library
// with explicit inputs: each call draws one pass into the display list being built (gpu), on the back buffer
// and the VRAM map's allocations (vram), from the textures and values its caller gives; nothing is kept
// between calls, and each pass leaves the base draw state of gpu.h behind it (the back buffer the target, no
// blend, no logic operation, texels unmodulated). Pass 1 the rule alpha through the 16-bit alias, pass 6 the
// transition composites and moving transitions, then the magnify and the blur, then the colour filter (A-17
// section 3.1: the filter colours what the geometric effects made; ruling LR-19). Levels are the bytecode's
// (0 .. US_FX_LEVEL_FULL), colours 0xAABBGGRR. No pass samples the buffer it renders into but branch A of the
// palette filter (INV-GPU-7, ADR-0029). Beside the passes, fx keeps the floating lights' and the rain's simulations
// between frames (ADR-0065; analysis notes A-14 and A-18): advanced in phase 5, drawn in pass 4 at their layers'
// places in the scene band's sort order.
#ifndef US_FX_H
#define US_FX_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "base/us_serial.h"
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gpu/gpu.h"
#include "mem/mem.h"
#include "scene/scene.h"
#include "vram/vram.h"

// A level at full strength or opacity (spec/bytecode.toml types.level).
#define US_FX_LEVEL_FULL 256u

// Transition progress at its end: Q16 one.
#define US_FX_T_ONE 65536u

// The largest rule softness: A-17 section 5.3's ramp parameter, 0 the softest threshold ramp (each pixel over
// half the transition) .. 7 a hard edge, 8 .. 15 banded ramps (spec/bytecode.toml types.soft, whose range the
// decoder enforces, ruling LR-19 item 1; the game passes 0 everywhere): scene's top of the type.
#define US_FX_SOFT_MAX US_SCENE_SOFT_MAX

// The widest blur box at canvas scale the passes draw: its reduced box's taps at the smallest wide factor (2) fit
// fx_blur.c's weights, and every factor divides the screen's width (render.md section 7; the game's widest is 193).
#define US_FX_BLUR_W_MAX 255u

// ---- pass 1: the rule alpha (ADR-0011, render.md section 3.3) ----------------------------------------

// Starts the rule alpha of a rule transition at progress `progress` (A-17's P = 256 - L, 0 .. US_FX_LEVEL_FULL)
// with softness `soft` (0 .. US_FX_SOFT_MAX): loads the ramp palette, whose entry m is the alpha a mask level m
// (the mask picture's byte) gets, the new scene's weight of A-17 section 5.3 as the GE's blend factor (the weight
// x / 256 as x - 1, within 1 LSB of A-17's mix), and makes the back buffer the target through the 16-bit alias.
// Progress 0 gives every level 0 (the old scene), 256 gives 255 (the new). The mask tiles follow
// (us_fx_rule_alpha_draw), then us_fx_rule_alpha_end. The first pass of a rule frame: the alias clobbers the
// colour (INV-GPU-2 is render's). Only while a list is being built. Main.
US_THREADS(main)
void us_fx_rule_alpha_begin(uint32_t progress, uint32_t soft);

// Writes the alpha of the back buffer's pixels q->x/y (sixteenths of an 8888 pixel) from the mask texels
// q->u/v: `mask` an 8-bit index texture (US_GPU_FORMAT_T8: a rule mask's I8 tile, sampled nearest), bound
// with `origin`. Between us_fx_rule_alpha_begin and us_fx_rule_alpha_end (asserted). Main.
US_THREADS(main)
void us_fx_rule_alpha_draw(const us_gpu_tex_t *mask, us_gpu_origin_t origin, const us_gpu_quad_t *q);

// Ends the rule alpha: the back buffer's 8888 view is the target again. Main.
US_THREADS(main)
void us_fx_rule_alpha_end(void);

// ---- pass 6: the transition composites (render.md section 3.3) ---------------------------------------

// Cross-fades from SNAP: over the back buffer, which holds the new scene, SNAP at weight 1 - t and the new
// scene at t, per channel the GE's blend of the two (t at its end draws nothing). Main.
US_THREADS(main)
void us_fx_composite_fade(uint32_t t);

// Composites SNAP through the rule alpha: SNAP x (1 - alpha) + new scene x alpha per pixel, alpha the byte pass 1
// wrote; exact [r:bench:b4.333.exact=130560]. Main.
US_THREADS(main)
void us_fx_composite_rule(void);

// The moving transitions of COMMIT_MOVE (A-17 section 6, ADR-0080): the old scene is SNAP; the new scene is the
// caller's draw on the back buffer.

// slide_h (A-17 section 6.2): a rigid push to the right by `k` whole pixels (0 .. the screen's width): SNAP's
// columns [0, W - k) drawn 1:1 at [k, W), replacing; the caller has drawn the new scene shifted left by W - k, so
// its columns [W - k, W) show at [0, k). Main.
US_THREADS(main)
void us_fx_slide(uint32_t k);

// zoom_through (A-17 section 6.3): SNAP magnified by `scale` (Q16, at least one) about the fixed point (cx, cy)
// (sixteenths of a screen pixel: the screen place of the centre of canvas pixel (640, 480) in source units, whose
// sample stays put), sampled bilinearly, replacing the back buffer: screen point x shows SNAP at
// cx + (x - cx) / scale. Scale one is a copy. The first half's (the old scene); from the turn render draws the new
// scene magnified itself (render.md section 3.3's table). Main.
US_THREADS(main)
void us_fx_zoom(int32_t cx, int32_t cy, uint32_t scale);

// A mosaic dissolve's frame (A-17 section 6.4; enums.move page_flip).
typedef struct us_fx_mosaic_t {
    uint32_t level;     // L, US_FX_LEVEL_FULL (all old) .. 0 (all new)
    uint32_t old_block; // the old scene's square blocks, sixteenths of a screen pixel (A-17's 257 - L source px)
    uint32_t new_block; // the new scene's blocks (A-17's L + 1 source px)
    int32_t ox;         // the blocks' grid origin on the screen (the canvas origin), sixteenths of a pixel
    int32_t oy;
} us_fx_mosaic_t;

// Draws a mosaic dissolve's frame: the old scene (SNAP) as a mosaic of `old_block` blocks, then the new scene (the
// back buffer) as a mosaic of `new_block` blocks over it at weight (256 - L) / 256, each block the colour of the
// pixel at its top-left corner, the grid anchored at (ox, oy); per byte C = new + floor((old - new) L / 256) within
// 1 LSB. A block of at most one pixel leaves its picture as it is (one frame at each end of a dissolve: blocks of
// one or two source pixels). Band by band from the bottom up through the blur bands (a block's corner lies above
// or in its rows, so the new scene's pixels are read before they are drawn over). Main.
US_THREADS(main)
void us_fx_mosaic(const us_fx_mosaic_t *m);

// ---- the colour filter (ADR-0029, render.md section 8, A-17 section 4) ---------------------------------

// Applies the colour filter of `kind` with the filter colour `abgr` (its colour bytes; A-17's c per channel) at
// strength `level` (A-17's L) to every pixel of the back buffer, as A-17 section 4 states each kind: US_FILTER_BLEND
// floor(s (256 - L) / 256) + floor(c L / 256), one blended quad, within 1 LSB; US_FILTER_ADD min(255, s +
// floor(c L / 256)), one quad, exact; US_FILTER_NEGATIVE s + floor(((s XOR c) - s) floor(L / 2) / 128), exact: at
// full strength one XOR with the colour, between through palette passes; US_FILTER_LUMA the 7-bit luminance tint
// floor(s (256 - L) / 256) + 2 floor(min((l + 1) L, 32767) c / 65536), l = floor((77 R + 151 G + 28 B) / 512),
// through palette passes within 4 LSB. Palette passes run in `branch` (us_vram_filter_branch()):
// US_VRAM_FILTER_IN_PLACE in tiles of the back buffer itself (exact on the PSP alone: its texture cache keeps a
// tile's texels across the three passes; branch 4A), US_VRAM_FILTER_BANDED band by band through the filter band
// (4B). Level 0 draws nothing. The last pass of the scene band, after the magnify and the blur (A-17 section 3.1).
// Main.
US_THREADS(main)
void us_fx_filter(us_filter_t kind, uint32_t abgr, uint32_t level, us_vram_filter_t branch);

// ---- the blur (ADR-0013, render.md section 7) -------------------------------------------------

// Blurs the back buffer horizontally with a box of width `w` (odd, at most US_FX_BLUR_W_MAX; asserted), the
// width this frame's half-width gives: each pixel the mean of the w pixels centred on it in its row, the
// row's edge pixels repeated beyond it. Band by band through the blur bands. The reduction factor f is the
// width's own (one up to 7, from 9 the largest power of two at most w / 4) times two to `factor_shift` (BLUR's
// operand, render.md section 7), kept between one and blur.f_max; a factor of one past the narrow path's margin
// (the band's columns beyond the screen: w above 65) is drawn as two. At f = 1 the box is exact up to the blend's
// rounding; at f >= 2 (a narrow width with a shift of one included) the band is reduced by f, boxed there and
// interpolated back (render.md section 7's error). w = 1 draws nothing. Main.
US_THREADS(main)
void us_fx_blur(uint32_t w, int32_t factor_shift);

// ---- the magnify (ADR-0081) -------------------------------------------------------------------

// A rectangle of the back buffer in sixteenths of a pixel, x1 and y1 exclusive.
typedef struct us_fx_rect_t {
    int32_t x0; // the left edge
    int32_t y0; // the top edge
    int32_t x1; // the right edge
    int32_t y1; // the bottom edge
} us_fx_rect_t;

// Magnifies `src` (inside the screen, not empty; its pixels fit the magnify allocation: asserted) onto the
// whole back buffer at `level`: a copy of its pixels in the magnify allocation drawn scaled, bilinearly, over
// the scene at `level`'s opacity. Main.
US_THREADS(main)
void us_fx_magnify(const us_fx_rect_t *src, uint32_t level);

// ---- pass 4: the diffusion's warp (option B; ADR-0013, render.md section 8.1) -----------------------------

// A warp of the scene band.
typedef struct us_fx_warp_t {
    uint32_t strength; // the displacement field's amplitude A (0 .. US_FX_LEVEL_FULL, 1/16 source pixel: analysis note
                       // A-4 section 3.1)
    uint32_t level;    // the diffusion's level, which scales the displacement (0 .. US_FX_LEVEL_FULL; A-4 section 3.2)
    uint32_t scale;    // screen pixels per canvas pixel (Q16: the camera's scale)
    uint32_t cell_px;  // the side of a cell of the field (spec/modules.toml runtime.render.params.warp_cell_px)
    int32_t ox;        // the screen pixel the canvas's origin falls on: the field is fixed to the canvas
    int32_t oy;
} us_fx_warp_t;

// Warps the back buffer (the scene band, drawn): it is cut into cells of cell_px pixels from (ox, oy) on, and every
// pixel of a cell takes the pixel its cell's displacement points at, the cell's displacement (dx, dy) whole screen
// pixels: each component v uniform in [-A, A] from a generator seeded by the strength (counter n = 2 (row << 24 |
// column) + axis of the cell, the mix of splitmix64 at A + (n + 1) x 0x9E3779B97F4A7C15, v = A - (high word mod
// (2A + 1))), applied as A-4 section 3.3 at the level, h = floor(v x level / 512) eighths of a source pixel, on the
// screen round(h x 3 x scale / (64 x 65536)) half up; a cell is kept inside the screen by clamping its displacement
// there. Band by band through the two blur bands, each band's rows and their margin copied first (the next band's
// before this one is drawn over), every cell one sprite of a batch, sampled nearest: an exact copy of the pixels it
// points at. Level or strength 0 draws nothing. Main.
US_THREADS(main)
void us_fx_warp(const us_fx_warp_t *w);

// ---- pass 4: hard light (render.md section 2) ---------------------------------------------------------

// Draws a hard-light picture's piece in two passes from its two derived textures, bound with `origin`, at the
// texels q->u/v onto the back buffer's pixels q->x/y in 32-pixel strips, or with `corners` (not NULL) onto that
// rotated quad (gpu.h us_gpu_quad4) instead, both modulated by `level` (the object's opacity): `multiply` (the term
// T_m) scales the target by 1 - T_m, then `screen` (T_s) adds T_s x (1 - target). Main.
US_THREADS(main)
void us_fx_hard_light(const us_gpu_tex_t *multiply, const us_gpu_tex_t *screen, us_gpu_origin_t origin,
                      const us_gpu_quad_t *q, const us_gpu_vertex_t *corners, uint32_t level);

// ---- pass 4: the floating lights and the rain (ADR-0065; analysis notes A-14, A-18) ----------------------------

// The bytes of one light's state (its update phase takes one more; fx_effects_int.h's records).
#define US_FX_LIGHT_BYTES 36u
// The bytes of one drawn light of a frame.
#define US_FX_DRAWN_BYTES 8u
// The bytes of one rain drop, and of one streak of an image.
#define US_FX_DROP_BYTES 8u
// The bytes of one slot of a frame's drawn lights in the bands.
#define US_FX_SLOT_BYTES 12u
// The slots of drawn lights one frame's draw takes at most: a drawn light takes one per band its copy touches, and A-18
// section 3.3 measured at most 2757 lights drawn at the densest steady state (the 1 ms site after a 20 s dwell); it
// bounds the lights' share of the display list at 4096 x 20 bytes of vertices (gpu_port.h).
#define US_FX_LIGHT_SLOTS_MAX 4096u
// The bytes us_fx_effects_init takes: the lights' state, their update phases and this frame's drawn lights for
// spec/modules.toml runtime.fx.params.particles_max lights, the draw's slots, the drops and an image's streaks for
// rain_streaks_max.
#define US_FX_EFFECTS_BYTES                                                                                            \
    (US_BUDGET_FX_PARTICLES_MAX * (US_FX_LIGHT_BYTES + 1u + US_FX_DRAWN_BYTES) +                                       \
     US_FX_LIGHT_SLOTS_MAX * US_FX_SLOT_BYTES + US_BUDGET_FX_RAIN_STREAKS_MAX * 2u * US_FX_DROP_BYTES)

// Takes the lights' and the rain's state (US_FX_EFFECTS_BYTES, from the shared media arena: particles never run
// during a movie) from `arena`; nothing runs. Errors: us_mem_arena_take's (US_E_MEM_SEALED, US_E_MEM_BUDGET). Boot,
// main, once.
US_THREADS(main)
US_MUST_CHECK us_err_t us_fx_effects_init(us_mem_arena_t *arena);

// Phase 5 (architecture.md section 6), after the scene has advanced to `now_us`: follows the scene's particle and rain
// layers and advances their simulations. A layer the scene shows that fx does not run yet (or one created anew)
// starts its simulation: the lights already at their steady state (A-14 section 3.1's 20 s pre-run as its result:
// each light born on the birth interval's grid within the last 20 s and alive now, at its age along its own motion),
// the rain empty; a PARTICLES that changed the running layer's birth interval re-arms it, the lights alive carrying
// on (A-18 section 3.1); a layer deleted (PARTICLES_OFF's or RAIN's end, a full-screen transition's batch) stops at
// once. The lights tick every 8 ms of the scene clock from their start and each pass bears the births due on the
// interval's grid (up to runtime.fx.params.particles_max); then the lights in front of the camera and on the canvas
// with a visible weight become this frame's drawn lights. The rain runs its 16 ms stages up to the latest multiple of
// its redraw interval on the session clock and makes that image's streaks, once per multiple. Each simulation's seed
// comes from its layer's creation. Main.
US_THREADS(main)
void us_fx_effects_update(const us_scene_t *s, uint64_t now_us);

// Where the original's 1280 x 960 source pixels land on the screen, per axis (x, y): screen position in Q16 pixels =
// off + source pixel x scale (render's band transform and camera through the canvas scale).
typedef struct us_fx_place_t {
    int32_t off[2];   // the screen position of source pixel 0, Q16 pixels
    int32_t scale[2]; // screen pixels per source pixel, Q16
} us_fx_place_t;

// The light's picture as render made it resident: one tile (its 8888 premultiplied payload from texel (1, 1) inside
// the gutter, swizzled in RAM, sampled bilinearly), its payload's size in texels and its full size in the original's
// source pixels (the 32 copies are fractions of it).
typedef struct us_fx_light_pic_t {
    us_gpu_tex_t tex;
    uint16_t w;     // payload texels across
    uint16_t h;     // and down
    uint16_t src_w; // the picture's width in source pixels
    uint16_t src_h; // and its height
} us_fx_light_pic_t;

// Draws this frame's lights onto the back buffer at the particle layer's place in the scene band's sort order, at
// the layer's level `level` (0 .. US_FX_LEVEL_FULL): each light the picture's copy its depth picks (copy k is
// (32 - k) / 32 of the picture, A-18 section 3.6), centred on its projected place; the glow additive with the
// brightness A-18 section 3.5 measured: per channel the frame gains C x A, C the lights' summed premultiplied colour
// and A their summed alpha, each light at its visible weight w / 256 and each sum saturating, so the picture's alpha
// and the fade both enter squared and coincident lights brighten super-linearly. On the GE within its blend modes,
// in bands of the blur bands' rows over the drawn lights' box: the alpha sum (the picture's alpha byte read as a
// T32 index through a grey palette) into blur band B and the colour sum into band A, both additive, weight by weight
// as the vertex colour; band A times band B (times the level) through the destination factor; band A added to the
// frame. No pass samples the buffer it renders into (INV-GPU-7); the bands live within the pass (INV-GPU-8). Nothing
// when no light is drawn. Main.
US_THREADS(main)
void us_fx_lights_draw(const us_fx_place_t *place, const us_fx_light_pic_t *pic, uint32_t level);

// The rain layer's mask as render reads it on the CPU: at(ctx, x, y) the mask value of canvas pixel (x, y) at canvas
// scale (the mask fixed to the canvas, as a sprite mask is: render.md section 5), 0 where it lets no rain through.
typedef struct us_fx_mask_t {
    uint32_t (*at)(const void *ctx, int32_t x, int32_t y);
    const void *ctx;
} us_fx_mask_t;

// Draws the rain's current image onto the back buffer at the rain layer's place in the sort order, at the layer's
// level `level`: each streak a one-pixel vertical line of the original's source pixels from its upper to its lower
// end (A-14 section 3.6), the frame moving toward the streak colour by floor(alpha / 2) / 128 (A-18 section 3.8) times
// the share of a screen pixel a source pixel covers (the canvas drawn at its scale) times the level; with `mask` (NULL:
// none) only the runs of rows whose canvas pixels the mask lets through (render.md section 5: culled on the CPU). One
// blended fill per run. Main.
US_THREADS(main)
void us_fx_rain_draw(const us_fx_place_t *place, uint32_t level, const us_fx_mask_t *mask);

// The effects section's layout version (spec/formats.toml [save.game] effects), its registration's (save.h).
US_THREADS(main)
uint16_t us_fx_effects_version(void);

// Writes the effects section of a game save through `w` (save.h us_save_write_t; `ctx` unused): per simulation, the
// lights then the rain, whether it runs (u8), its layer's creation stamp and its seed (u32 each), then its parameters:
// the lights' birth interval (u32 ms); the rain's drops per stage, stage and redraw (u32 ms) and colour (u32
// 0xAARRGGBB). Main.
US_THREADS(main)
void us_fx_effects_write(us_serial_t *w, void *ctx);

// Reads an effects section us_fx_effects_write wrote (save.h us_save_read_t; `ctx` unused): checks it, and with
// `apply` makes each simulation that ran restart from its parameters and seed at the next update that finds its layer
// (restored by the scene's section) with the same stamp: the lights' pre-run, the rain empty (ADR-0050; A-14 section
// 3.6). Errors: US_E_SAVE_CORRUPT for a short section or values a converted package cannot hold (a flag above 1, a
// birth interval above 65535 ms, a running rain without a stage or redraw time, more drops than
// runtime.fx.params.rain_streaks_max). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_fx_effects_read(us_serial_t *r, bool apply, void *ctx);

#endif // US_FX_H
