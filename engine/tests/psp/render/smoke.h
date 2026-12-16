// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What the render smoke's driver (main.c) gives its cases (cases.c): the synthetic package's pictures as the CPU
// model holds them, the scene the cases build, the frames render draws through the real cache, and the comparison
// with the model and the result lines.

#ifndef RENDER_SMOKE_H
#define RENDER_SMOKE_H

#include <stdbool.h>
#include <stdint.h>

#include "../fx/model.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "scene/scene.h"

// A picture of the package as the model holds it: its id, its header and its stored texels (premultiplied
// 0xAABBGGRR, w x h, one row after the other).
typedef struct smoke_pic_t {
    uint32_t id;
    us_asset_picture_t head;
    const uint32_t *px;
} smoke_pic_t;

// The pictures the cases draw, found in the package by their shape, every one 8888 at stored scale one: a background
// with a variant chain and an even full size, so its centre lies on whole pixels (`bg`), and two object pictures
// (`a`, `b`).
typedef struct smoke_pics_t {
    smoke_pic_t bg;
    smoke_pic_t a;
    smoke_pic_t b;
} smoke_pics_t;

// The pictures, once found (smoke_find).
const smoke_pics_t *smoke_pics(void);

// A drawable picture (8888, stored scale one, one frame) other than `not` whose alpha differs from `like`'s somewhere
// (another size or crop, or another alpha byte), into *out; false when there is none.
bool smoke_other_alpha(const smoke_pic_t *like, uint32_t not, smoke_pic_t *out);

// A drawable picture wider than the screen (the package's for a scroll, OBJ_SCROLL) into *out; false when none.
bool smoke_wide(smoke_pic_t *out);

// The package's grey mask of the canvas's size (OBJ_MASK's: I8, SMOKE_MASK_W x SMOKE_MASK_H at stored scale one), its
// id in *id and its texels row after row; NULL when the package has none.
#define SMOKE_MASK_W 480u
#define SMOKE_MASK_H 360u
const uint8_t *smoke_mask(uint32_t *id);

// The scene the cases build and render draws.
us_scene_t *smoke_scene(void);

// The scene time of the next frame (us).
uint64_t smoke_now(void);

// Applies `op` to the scene at the next frame's time with `facts` (NULL for none); false on an error.
bool smoke_apply(const us_op_t *op, const us_scene_facts_t *facts);

// Draws frames until one is drawn whole (the pictures it needs arrive; a stalled frame holds the clocks): true when
// one was, and the GE has finished it.
bool smoke_drawn(void);

// The last frame drawn whole, as the GE drew it (stride US_VRAM_STRIDE_PX).
const uint32_t *smoke_frame(void);

// The pixels of the last frame drawn whose colour differs from `want`'s.
uint32_t smoke_bad(const model_img_t *want);

// Result lines: `key=value`, an unsigned value, a verdict (pass or fail).
void smoke_put(const char *key, const char *value);
void smoke_put_u(const char *key, uint32_t value);
void smoke_verdict(const char *key, bool ok);

// The cases (cases.c) and the composites' (composite.c, render.md sections 5 and 9 with ruling W4-R23) over the first
// scene, through the camera's offset `camera_y`; they leave the first scene as they found it.
void cases_run(void);
bool composite_run(int32_t camera_y);

// The placements' cases (geo.c: render.md sections 2, 3.3 and 8.1): a rotated object, a sway, a scroll, the diffusion's
// variants and its warp over the first scene through the camera's offset `camera_y`; they leave the first scene as they
// found it.
bool geo_run(int32_t camera_y);

#endif // RENDER_SMOKE_H
