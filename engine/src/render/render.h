// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Behaviour: analysis note A-17 (the effects' order, the rule mask's and the moving transitions' geometry;
// observed, no code).
// The scene drawn with the GE (render.md sections 1, 3, 5, 6, 10, 11; ADR-0004, ADR-0011, ADR-0012, ADR-0041): each
// frame, the pictures the scene's state draws are made resident through `cache` (a missing one holds the last frame
// on screen: script.md section 8), then the passes are built into gpu's display list in their fixed order, the
// colour filter after the magnify and the blur (A-17 section 3.1; ruling LR-19): the rule alpha through the 16-bit
// alias (only for the destination-alpha owner, COMMIT_RULE or BG_RULE), the clear unless opaque pictures cover the
// screen, the background and the objects by sort key through the camera in 32-pixel strips per tile with
// opaque-cell culling, the snapshot of the scene band into SNAP in a commit frame, the transition composite or move,
// the magnify, the blur, the colour filter, then the window band (text's glyphs, ui's draw). Full-frame passes are
// fx's; render decides which run, with what, and where the pictures land. Main thread only.

#ifndef US_RENDER_H
#define US_RENDER_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "scene/scene.h"
#include "text/text.h"

// The parts of us_render_draw a test build's clock is told the end of (us_render_hooks_t part; lane CPUFRAME, the PSP's
// draw split): the plan with its residency and culling, the scene band's layers, the snapshot and the composite of a
// transition, fx's effects, the window band (text's and ui's draws).
typedef enum us_render_part_t {
    US_RENDER_PART_PLAN = 0,
    US_RENDER_PART_LAYERS = 1,
    US_RENDER_PART_COMPOSITE = 2,
    US_RENDER_PART_EFFECTS = 3,
    US_RENDER_PART_WINDOW = 4,
    US_RENDER_PARTS = 5,
} us_render_part_t;

// The window band's draws other modules own, registered by `app` at boot (render.md section 3.3 pass 10;
// spec/modules.toml [meta.callbacks]); a NULL member draws nothing.
typedef struct us_render_hooks_t {
    // text's glyph draw (us_text_draw, text.h): draws the sprites of `f`, a frame us_text_frame started with the
    // screen quake added to its runs' origins, by us_text_sprite_next until it gives none, into the display list
    // being built, over the target; the base draw state of gpu.h before and after.
    void (*text_draw)(const us_text_t *t, us_text_frame_t *f);
    // ui's draw (us_ui_draw): the choice overlay and the ui screens over everything else; the base draw state
    // before and after.
    void (*ui_draw)(void);
    // a test build's clock of the draw's parts (app's us_app_frame_t draw_us): called as each us_render_part_t of a
    // drawn frame ends; NULL in the product.
    void (*part)(uint32_t part);
} us_render_hooks_t;

// Starts render at boot with the window band's hooks (copied). Boot, main, once, after us_gpu_init and
// us_cache_init.
US_THREADS(main)
void us_render_init(const us_render_hooks_t *hooks);

// Starts a frame (architecture.md section 6, phase 2): starts gpu's display list and the cache's frame with that
// list's number and the newest list the GE has completed (the one before it if done, else the one before that:
// ruling LR-14), so a picture is handed to the loader only once no list that samples it can still run. Errors:
// us_cache_frame_begin's (US_E_PACK_ASSET: the package is damaged). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_render_frame_begin(void);

// Draws scene `s` at its scene time `now_us` and text `t`'s window into the frame's list (phase 6): makes every
// picture the state draws resident (the variant each draw takes, the rule mask; us_cache_need), and when one is
// missing draws nothing (a residency stall: us_render_stalled; the cache counts it). Errors: us_cache_need's
// (US_E_PACK_ASSET, US_E_MEM_POOL; fatal); US_E_PACK_ASSET for a picture whose format the draw cannot take (a
// rule mask not I8, a scene picture not 8888 or T8, a hard-light picture without its two terms). Only between
// us_render_frame_begin and us_render_frame_end, once (asserted). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_render_draw(const us_scene_t *s, const us_text_t *t, uint64_t now_us);

// Whether the frame's us_render_draw found a picture missing (the clocks are held until one draws). Main.
US_THREADS(main)
bool us_render_stalled(void);

// Draws nothing this frame, in us_render_draw's place: the last frame drawn stays on screen (ui's screen whose art is
// still being read: ui.h us_ui_holds_frame). Not a residency stall (us_render_stalled stays false). Only between
// us_render_frame_begin and us_render_frame_end, once, instead of us_render_draw (asserted). Main.
US_THREADS(main)
void us_render_hold(void);

// The layers of the last frame us_render_draw drew whose texels are smaller than a screen pixel: a variant above the
// scale it is drawn at, minified by the GE's bilinear (render.md section 10; a cross-fade's two pictures each count,
// fx's layers and a mask do not). Returns their count and writes the first `max` of them, back to front: the drawn
// variant's asset id into assets[] and its texel density on the screen (16.16 texels per screen pixel, along its
// denser texel axis) into densities[]. For the slice's T-PIX dumps (engine/tests/us_test_slice.h). Main.
US_THREADS(main)
uint32_t us_render_minified(uint32_t *assets, uint32_t *densities, uint32_t max);

// Ends the frame (phase 7): a drawn frame is handed to the GE and shown at the vblank after the next
// (us_gpu_frame_end); a stalled or held one (us_render_hold) is dropped and the last drawn frame stays on screen
// (us_gpu_frame_hold).
// Only after us_render_frame_begin (asserted). Main.
US_THREADS(main)
void us_render_frame_end(void);

#endif // US_RENDER_H
