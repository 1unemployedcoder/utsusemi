// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The host model of what a frame shows (system.md section 1, ruling LR-296: a still frame is proved on the host, never
// assumed), shared by the host tests and hostrun: a frame's capture, a 64-bit hash of everything that decides its
// pixels on the host. It takes the scene as render draws it at the frame's time (each object's view, the background's
// current and previous pictures, the scene band, the camera, every full-screen effect's level and parameters, the
// quake, the window band, the transition), the GE calls of the frame's display list as gpu's host recorder kept them
// (frame buffers by role, the list's own or the other one, never by place: the two lists alternate them; a palette by
// its entries, not by where in the list's memory it lies), and the window's text sprites (the host's plan run draws no
// glyph pictures: text's sprites are what the PSP's draw would put on screen). Two frames with the same capture show
// the same picture; a texture's place in RAM is kept as it is, so a picture read anew into another block counts as a
// change (the model errs towards a change, never towards a still frame).

#ifndef US_TEST_STILL_H
#define US_TEST_STILL_H

#include <stdint.h>

#include "gen/us_vram.h"
#include "gpu/host/gpu_host.h"
#include "scene/scene.h"
#include "text/text.h"

// FNV-1a over `n` bytes at `p`, continuing from `h`.
static inline uint64_t us_test_fnv(uint64_t h, const void *p, uint32_t n) {
    const uint8_t *b = p;
    for (uint32_t i = 0; i < n; i++) {
        h = (h ^ b[i]) * 0x100000001B3ull;
    }
    return h;
}

static inline uint64_t us_test_fnv32(uint64_t h, uint32_t v) {
    return us_test_fnv(h, &v, sizeof v);
}

// A VRAM offset by role: inside the frame buffer the list draws (`back`) or the other one, the offset from that frame
// buffer's start tagged with its role; elsewhere the offset itself.
static inline uint32_t us_test_place(uint32_t offset, uint32_t back) {
    const uint32_t fbs[2] = {US_VRAM_FB0_OFFSET, US_VRAM_FB1_OFFSET};
    const uint32_t bytes[2] = {US_VRAM_FB0_BYTES, US_VRAM_FB1_BYTES};
    for (uint32_t i = 0; i < 2u; i++) {
        if (offset >= fbs[i] && offset - fbs[i] < bytes[i]) {
            return (fbs[i] == back ? 0x80000000u : 0xC0000000u) | (offset - fbs[i]);
        }
    }
    return offset;
}

static inline uint64_t us_test_surface(uint64_t h, const us_gpu_surface_t *sf, uint32_t back) {
    h = us_test_fnv32(h, us_test_place(sf->offset, back));
    h = us_test_fnv32(h, sf->stride_px);
    h = us_test_fnv32(h, sf->w);
    return us_test_fnv32(h, sf->h);
}

static inline uint64_t us_test_rect(uint64_t h, const us_gpu_rect_t *r) {
    const int32_t v[4] = {r->x0, r->y0, r->x1, r->y1};
    return us_test_fnv(h, v, sizeof v);
}

// One recorded GE call of the frame's list into the hash, its arguments that decide pixels by value or role.
static inline uint64_t us_test_event(uint64_t h, const us_gpu_host_event_t *e, uint32_t back) {
    h = us_test_fnv32(h, (uint32_t)e->kind);
    switch (e->kind) {
    case US_GPU_HOST_LIST_START:
    case US_GPU_HOST_LIST_MEMORY:
        return h; // the list's memory and the frame buffer it draws alternate between the two lists
    case US_GPU_HOST_TARGET:
    case US_GPU_HOST_ALIAS16:
        return us_test_surface(h, &e->surface, back);
    case US_GPU_HOST_COPY:
        h = us_test_surface(h, &e->surface, back);
        h = us_test_surface(h, &e->dst, back);
        h = us_test_rect(h, &e->r);
        h = us_test_fnv32(h, e->a);
        return us_test_fnv32(h, e->b);
    case US_GPU_HOST_TEX: {
        const uintptr_t p = (uintptr_t)e->ptr;
        const uintptr_t vram = (uintptr_t)us_gpu_host_vram();
        const bool in_vram = p >= vram && p < vram + US_VRAM_TOTAL_BYTES;
        const uint64_t where = in_vram ? us_test_place((uint32_t)(p - vram), back) : (uint64_t)p;
        h = us_test_fnv(h, &where, sizeof where);
        const uint32_t t[5] = {e->tex.stride_px, e->tex.log2_w, e->tex.log2_h, (uint32_t)e->tex.format,
                               (e->tex.swizzled ? 1u : 0u) | (e->tex.linear ? 2u : 0u)};
        return us_test_fnv(h, t, sizeof t);
    }
    case US_GPU_HOST_CLUT: {
        const uint32_t entry = e->a == (uint32_t)US_GPU_CLUT_8888 ? 4u : 2u;
        h = us_test_fnv(h, e->ptr, e->c * entry); // the entries, wherever the list's memory holds them
        h = us_test_fnv32(h, e->a);
        h = us_test_fnv32(h, e->b);
        return us_test_fnv32(h, e->c);
    }
    case US_GPU_HOST_SPRITE: {
        const int32_t q[8] = {e->q.x0, e->q.y0, e->q.x1, e->q.y1, e->q.u0, e->q.v0, e->q.u1, e->q.v1};
        return us_test_fnv(h, q, sizeof q);
    }
    case US_GPU_HOST_FAN: {
        h = us_test_fnv32(h, e->c);
        for (uint32_t i = 0; i < e->c && i < US_GPU_FAN_MAX; i++) {
            const int32_t v[4] = {e->fan[i].x, e->fan[i].y, e->fan[i].u, e->fan[i].v};
            h = us_test_fnv(h, v, sizeof v);
        }
        return h;
    }
    case US_GPU_HOST_FILL:
    case US_GPU_HOST_SCISSOR:
        h = us_test_rect(h, &e->r);
        return us_test_fnv32(h, e->a);
    case US_GPU_HOST_BLEND: {
        const uint32_t b[5] = {(uint32_t)e->blend.op, (uint32_t)e->blend.src, (uint32_t)e->blend.dst, e->blend.src_fix,
                               e->blend.dst_fix};
        return us_test_fnv(h, b, sizeof b);
    }
    case US_GPU_HOST_INIT:
    case US_GPU_HOST_INIT_END:
    case US_GPU_HOST_LIST_FINISH:
    case US_GPU_HOST_KICK:
    case US_GPU_HOST_WAIT_IDLE:
    case US_GPU_HOST_DISPLAY:
    case US_GPU_HOST_VBLANK:
    case US_GPU_HOST_SET:
    case US_GPU_HOST_CLEAR:
    case US_GPU_HOST_TEX_SYNC:
    case US_GPU_HOST_TEX_FLUSH:
    case US_GPU_HOST_DEBUG_TEXT:
    case US_GPU_HOST_LOGIC:
    case US_GPU_HOST_MODULATE:
    case US_GPU_HOST_TEX_ADD:
    case US_GPU_HOST_NONE:
    default: // their numbers (inside a list only the finish, the states, the clear and the colours come)
        h = us_test_fnv32(h, e->a);
        h = us_test_fnv32(h, e->b);
        return us_test_fnv32(h, e->c);
    }
}

// The GE calls of the last display list the recorder holds (from its LIST_START to its LIST_FINISH) into the hash.
static inline uint64_t us_test_list(uint64_t h) {
    uint32_t n = 0;
    const us_gpu_host_event_t *ev = us_gpu_host_events(&n);
    uint32_t first = n;
    while (first > 0u && ev[first - 1u].kind != US_GPU_HOST_LIST_START) {
        first--;
    }
    if (first == 0u) {
        return us_test_fnv32(h, 0xFFFFFFFFu); // no list
    }
    const uint32_t back = ev[first - 1u].b;
    for (uint32_t i = first - 1u; i < n; i++) {
        h = us_test_event(h, &ev[i], back);
        if (ev[i].kind == US_GPU_HOST_LIST_FINISH) {
            break;
        }
    }
    return h;
}

// The scene as render draws it at its time (its views) into the hash. Every view is whole 32-bit fields: no padding.
static inline uint64_t us_test_scene(uint64_t h, const us_scene_t *s) {
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        us_scene_obj_view_t v;
        us_scene_obj_view(s, i, &v);
        h = us_test_fnv(h, &v, sizeof v);
    }
    for (uint32_t prev = 0; prev < 2u; prev++) {
        us_scene_layer_view_t v;
        h = us_test_fnv32(h, us_scene_bg_view(s, prev != 0u, &v));
        h = us_test_fnv(h, &v, sizeof v);
    }
    us_scene_layer_view_t band;
    us_scene_band_view(s, &band);
    h = us_test_fnv(h, &band, sizeof band);
    int32_t cam[3] = {0, 0, 0};
    uint32_t scale = 0;
    us_scene_camera_view(s, &cam[0], &scale);
    us_scene_quake_view(s, &cam[1], &cam[2]);
    h = us_test_fnv(h, cam, sizeof cam);
    h = us_test_fnv32(h, scale);
    for (uint32_t t = US_TARGET_FILTER; t <= US_TARGET_RAIN; t++) {
        bool shown = false;
        const uint32_t *params = NULL;
        h = us_test_fnv32(h, us_scene_effect_view(s, t, &shown, &params));
        h = us_test_fnv32(h, shown ? 1u : 0u);
        if (params != NULL) {
            h = us_test_fnv(h, params, 8u * sizeof params[0]);
        }
    }
    int32_t shake[2] = {0, 0};
    h = us_test_fnv32(h, us_scene_window_view(s, &shake[0], &shake[1]));
    h = us_test_fnv(h, shake, sizeof shake);
    us_scene_transition_view_t tr;
    us_scene_transition_view(s, &tr);
    return us_test_fnv(h, &tr, sizeof tr);
}

// The window's text sprites at `now_us` (us_text_frame, us_text_sprite_next) into the hash: each sprite's numbers.
static inline uint64_t us_test_text(uint64_t h, const us_text_t *t, const us_scene_t *s, uint64_t now_us) {
    us_text_frame_t f;
    us_text_frame(t, s, now_us, &f);
    const int32_t head[6] = {
        f.panel.x0, f.panel.y0, f.panel.x1, f.panel.y1, (int32_t)f.panel_abgr, (int32_t)f.picture_level};
    h = us_test_fnv(h, head, sizeof head);
    us_text_sprite_t sp;
    while (us_text_sprite_next(t, &f, &sp)) {
        h = us_test_rect(h, &sp.r);
        h = us_test_rect(h, &sp.uv);
        const uint32_t v[3] = {sp.page, sp.clut, sp.level};
        h = us_test_fnv(h, v, sizeof v);
    }
    return h;
}

// The capture of a frame drawn at `now_us` (the scene's views, the recorder's last list, the window's text).
static inline uint64_t us_test_capture(const us_scene_t *s, const us_text_t *t, uint64_t now_us) {
    uint64_t h = 0xCBF29CE484222325ull;
    h = us_test_scene(h, s);
    h = us_test_list(h);
    return us_test_text(h, t, s, now_us);
}

#endif // US_TEST_STILL_H
