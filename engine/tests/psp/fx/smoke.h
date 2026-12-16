// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What the fx smoke's driver (main.c) gives its cases (cases.c, blur.c, particles.c): the synthetic contents and
// textures, the frame a case draws in, the comparison with the model and the result lines.

#ifndef FX_SMOKE_H
#define FX_SMOKE_H

#include <stdbool.h>
#include <stdint.h>

#include "gpu/gpu.h"
#include "model.h"

// The synthetic contents, each a screen-sized image on the CPU and an 8888 texture in RAM.
typedef enum smoke_content_t {
    CONTENT_SCENE = 0, // noise: the new scene
    CONTENT_OLD = 1,   // other noise: the old scene, copied into SNAP
    CONTENT_EDGE = 2,  // black and white stripes: full-contrast edges
    CONTENT_GRAD = 3,  // smooth gradients
    CONTENTS = 4,
} smoke_content_t;

// The CPU image of a content.
const model_img_t *smoke_img(smoke_content_t c);

// The rule mask on the CPU, one level per screen pixel (the canvas at camera offset zero).
uint8_t smoke_mask(uint32_t x, uint32_t y);

// The mask's T8 tiles as the converter lays them out (254-pixel payloads, a 1-pixel gutter): tile `i` (row-major,
// two across) as a texture.
us_gpu_tex_t smoke_mask_tile(uint32_t i);

// The number of mask tiles.
#define SMOKE_MASK_TILES 4u

// Hard light's two derived terms of a 64 x 64 picture, as textures, and their texels on the CPU.
us_gpu_tex_t smoke_hard_light_tex(bool screen);
uint32_t smoke_hard_light_texel(bool screen, uint32_t u, uint32_t v);

// The side of the hard-light picture.
#define SMOKE_HL_SIDE 64u

// Starts a case's frame; with `snap`, CONTENT_OLD is drawn on the back buffer and copied into SNAP, as pass 5
// copies the old scene.
void smoke_begin(bool snap);

// Draws content `c` 1:1 over the whole back buffer (its colour; the alpha byte stays, ADR-0011).
void smoke_draw(smoke_content_t c);

// Ends the case's frame and waits until the GE has drawn it.
void smoke_end(void);

// The pixels of the case's frame whose colour (and alpha too, with `alpha`) differs from `want`.
uint32_t smoke_bad(const model_img_t *want, bool alpha);

// The largest channel difference of the case's frame from `want`'s colour.
uint32_t smoke_max_diff(const model_img_t *want);

// The case's frame as the GE drew it.
const uint32_t *smoke_frame(void);

// A scratch image a case computes its model in.
model_img_t *smoke_want(void);

// Result lines: `key=value`, an unsigned value, and a verdict (pass or fail).
void smoke_put(const char *key, const char *value);
void smoke_put_u(const char *key, uint32_t value);
void smoke_verdict(const char *key, bool ok);

// The cases (cases.c, blur.c, particles.c).
void cases_rule(void);
void cases_composite(void);
void cases_move(void);
void cases_filter(void);
void cases_magnify(void);
void cases_hard_light(void);
void cases_blur(void);
void cases_particles(void); // particles.c: the lights and the rain

#endif // FX_SMOKE_H
