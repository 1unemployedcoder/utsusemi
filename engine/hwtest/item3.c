// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: formats.toml [unit.pair] (the box in blocks of the pair's common frame) and [asset.picture];
// the frames file's lines (stage_frames.py; README.md "Item 3's frames file").
// Check 3 item 3 (check3.md): the worst frames, each drawn 600 times for the GE's time (the list waited for, frame by
// frame) and 600 times paced by the display as the runtime runs (its dropped vblanks), beside the real load:
// - the five most expensive real frames of the converter's `ir.cost`, from c3frames.txt beside the EBOOT, drawn by
//   render through a scene of the package's pictures (each key resolved through the units' key tables): the
//   background, every object at the scale that covers its priced pixels, spread over the screen; each cross-fade on
//   an object of its own with its pair's class in the scene's pair table (class C's box sized to its priced pixels);
//   each moving masked sprite under the package's canvas mask; the passes by name (the filter, the blur at the path's
//   width, the magnifier, the warp); the geometry is the frame's numbers, not its placements (cost.json carries none);
// - the synthetic stack (item 4's frame, hw_stack_draw) at full scale and at the minification cases' draw scales;
// - the particle stack: fx's lights at the densest site's birth interval (1 ms, the game's group maximum as the bound;
//   ruling W4-R17) over a background, the light a synthetic soft disc (PARTICLES carries no picture yet: ruling LR-40).
// The real frames select the branch: GE p99 within the budget and no dropped vblank (3A), else 3B. A real frame's first
// draw waits for its pictures to come from the card while the cache keeps landing them: the first frame's are all cold
// (about ten MiB beside the real load's reader), far longer than the tries of stalled frames the scene's helper gives,
// each of which draws nothing (Check 3's fifth PSP run skipped its first frame so).

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "base/us_compiler.h"
#include "cache/cache.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gen/us_tests.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "io/io.h"
#include "pack/pack.h"
#include "sys/sys.h"

#define W                 US_VRAM_SCREEN_W
#define H                 US_VRAM_SCREEN_H
#define SUB               16
#define ONE               65536u
#define FULL              256u
#define FRAMES_MAX        5u
#define LAYERS_MAX        24u
#define FADES_MAX         8u
#define MASKED_MAX        4u
#define PASSES_MAX        8u
#define TEXT_MAX          16384u
#define LONG_MS           600000u // the cross-fades of a replay: running through its frames
#define BUDGET_US         ((uint32_t)(US_TESTS_CHECK3_ITEM3_GE_P99_MS * 1000.0f + 0.5f))
#define BOX_W             US_BUDGET_RENDER_CROSSFADE_BOX_W_PX
#define BOX_H             US_BUDGET_RENDER_CROSSFADE_BOX_H_PX
#define BLUR_NARROW_L     8u  // a half-width (source px) whose box is the narrow path's widest (7 canvas px)
#define BLUR_WIDE_L       99u // one whose box is the synthetic stack's width (75 canvas px)
#define LIGHT_PX          16u // the synthetic light's side, texels at canvas scale
#define LIGHT_INTERVAL_MS 1u
#define STILL_US          5000000u // a first draw gives up after this long with no picture landing (pkg.c's slow read)
// ... and after this long in all: a frame whose pictures cannot all be resident at once makes the cache evict and read
// them again for ever (a pool's worth of pictures takes a few seconds at the card's measured speed)
#define DRAW_MAX_US 60000000u

typedef struct layer_t {
    char kind; // 'b' background, 'o' object, 'f' fading
    uint64_t key;
    uint32_t px, bound, draws;
    uint32_t id;
} layer_t;

typedef struct fade_t {
    uint64_t old, now;
    char cls; // 'G', 'C', 'X'
    uint32_t px, bound, box;
    uint32_t o, n;
} fade_t;

typedef struct masked_t {
    uint64_t key;
    uint32_t px;
    uint32_t id;
} masked_t;

typedef struct frame_t {
    uint32_t ge_us; // as priced
    uint64_t file;
    uint32_t src;
    layer_t l[LAYERS_MAX];
    uint32_t nl;
    fade_t f[FADES_MAX];
    uint32_t nf;
    masked_t m[MASKED_MAX];
    uint32_t nm;
    char pass[PASSES_MAX][16];
    uint32_t pass_us[PASSES_MAX];
    uint32_t np;
    uint32_t lights, streaks;
} frame_t;

static struct {
    frame_t fr[FRAMES_MAX];
    uint32_t n;
    uint32_t mask;
    uint32_t *t;
    US_ALIGNED(64) uint8_t block[64u + FADES_MAX * 20u];
    bool effects_up;
    us_dma_buf_t light; // the synthetic light: one swizzled 8888 tile, its payload from texel (1, 1)
} s;

// ---- the card's pace in the emulator -----------------------------------------------------------------------

// The Makefile links io's us_io_read through this wrapper (the GNU linker's --wrap=<symbol>: every undefined reference
// goes to __wrap_<symbol>, __real_<symbol> reaches the definition): while item 3's real frames run, a read first waits
// the seed c3.item3.read_delay_us (none by default), so the emulator's instant card reads at the PSP's pace (item 8's
// random 64 KiB reads take about 6 ms) and a frame's cold pictures land as late as there. Stored by main around the
// real frames, read by the loader's and the load reader's threads (acquire).
static uint32_t s_read_delay_us;

us_err_t __real_us_io_read(us_io_file_t file, uint32_t offset, const us_dma_buf_t *dst, uint32_t dst_offset,
                           uint32_t bytes);
us_err_t __wrap_us_io_read(us_io_file_t file, uint32_t offset, const us_dma_buf_t *dst, uint32_t dst_offset,
                           uint32_t bytes);

us_err_t __wrap_us_io_read(us_io_file_t file, uint32_t offset, const us_dma_buf_t *dst, uint32_t dst_offset,
                           uint32_t bytes) {
    const uint32_t delay = US_LOAD_ACQ(&s_read_delay_us);
    if (delay != 0u) {
        us_sys_sleep_us(delay);
    }
    return __real_us_io_read(file, offset, dst, dst_offset, bytes);
}

// ---- the frames file -------------------------------------------------------------------------------------

// The next line of the text at *at (its newline cut), *at moved past it; NULL at the end.
static char *next_line(char **at) {
    char *line = *at;
    if (*line == '\0') {
        return NULL;
    }
    char *nl = strchr(line, '\n');
    if (nl != NULL) {
        *nl = '\0';
        *at = nl + 1;
    } else {
        *at = line + strlen(line);
    }
    return line;
}

static bool parse(char *text) {
    char *at = text;
    char *line = next_line(&at);
    if (line == NULL || strcmp(line, "utsusemi-c3frames/1") != 0) {
        return false;
    }
    frame_t *f = NULL;
    while ((line = next_line(&at)) != NULL) {
        unsigned long long k0 = 0;
        unsigned long long k1 = 0;
        unsigned a = 0;
        unsigned b = 0;
        unsigned c = 0;
        char ch = 0;
        char name[16];
        if (sscanf(line, "frame %u %llx %x", &a, &k0, &b) == 3 && s.n < FRAMES_MAX) {
            f = &s.fr[s.n++];
            memset(f, 0, sizeof *f);
            *f = (frame_t){.ge_us = a, .file = k0, .src = b};
        } else if (f == NULL) {
            return false;
        } else if (sscanf(line, "L %c %llx %u %u %u", &ch, &k0, &a, &b, &c) == 5 && f->nl < LAYERS_MAX) {
            f->l[f->nl++] = (layer_t){.kind = ch, .key = k0, .px = a, .bound = b, .draws = c};
        } else if (sscanf(line, "F %llx %llx %c %u %u %u", &k0, &k1, &ch, &a, &b, &c) == 6 && f->nf < FADES_MAX) {
            f->f[f->nf++] = (fade_t){.old = k0, .now = k1, .cls = ch, .px = a, .bound = b, .box = c};
        } else if (sscanf(line, "M %llx %u", &k0, &a) == 2 && f->nm < MASKED_MAX) {
            f->m[f->nm++] = (masked_t){.key = k0, .px = a};
        } else if (sscanf(line, "P %15s %u", name, &a) == 2 && f->np < PASSES_MAX) {
            (void)snprintf(f->pass[f->np], sizeof f->pass[0], "%s", name);
            f->pass_us[f->np++] = a;
        } else if (sscanf(line, "E %u %u", &a, &b) == 2) {
            f->lights = a;
            f->streaks = b;
        } else if (strcmp(line, "end") != 0) {
            return false; // a line that does not parse, or a frame with more records than the replay holds
        }
    }
    return s.n > 0u;
}

// ---- the keys --------------------------------------------------------------------------------------------

// Resolves the frame's keys still 0 through unit block `b`.
static void resolve_in(frame_t *f, const uint8_t *b, uint32_t bytes) {
    for (uint32_t i = 0; i < f->nl; i++) {
        f->l[i].id = f->l[i].id != 0u ? f->l[i].id : hw_pkg_unit_key(b, bytes, f->l[i].key);
    }
    for (uint32_t i = 0; i < f->nf; i++) {
        f->f[i].o = f->f[i].o != 0u ? f->f[i].o : hw_pkg_unit_key(b, bytes, f->f[i].old);
        f->f[i].n = f->f[i].n != 0u ? f->f[i].n : hw_pkg_unit_key(b, bytes, f->f[i].now);
    }
    for (uint32_t i = 0; i < f->nm; i++) {
        f->m[i].id = f->m[i].id != 0u ? f->m[i].id : hw_pkg_unit_key(b, bytes, f->m[i].key);
    }
}

static uint32_t unresolved(const frame_t *f) {
    uint32_t n = 0;
    for (uint32_t i = 0; i < f->nl; i++) {
        n += f->l[i].id == 0u ? 1u : 0u;
    }
    for (uint32_t i = 0; i < f->nf; i++) {
        n += (f->f[i].o == 0u ? 1u : 0u) + (f->f[i].n == 0u ? 1u : 0u);
    }
    for (uint32_t i = 0; i < f->nm; i++) {
        n += f->m[i].id == 0u ? 1u : 0u;
    }
    return n;
}

// Every frame's keys: through its own unit's table first, then through every unit's until none is left.
static void resolve(void) {
    hw_stage("item3 resolve keys");
    const uint8_t *b = NULL;
    uint32_t bytes = 0;
    uint32_t left = 0;
    for (uint32_t i = 0; i < s.n; i++) {
        const uint32_t u = hw_pkg_file_unit(s.fr[i].file);
        if (u != UINT32_MAX && hw_pkg_unit(u, &b, &bytes)) {
            resolve_in(&s.fr[i], b, bytes);
        }
        left += unresolved(&s.fr[i]);
    }
    for (uint32_t u = 0; u < hw_pkg_units() && left > 0u; u++) {
        if (!hw_pkg_unit(u, &b, &bytes)) {
            break;
        }
        left = 0;
        for (uint32_t i = 0; i < s.n; i++) {
            resolve_in(&s.fr[i], b, bytes);
            left += unresolved(&s.fr[i]);
        }
        hw_tick();
    }
    hw_put_u("c3.item3.keys_unresolved", left);
}

// ---- a real frame's scene --------------------------------------------------------------------------------

typedef struct place_t {
    us_asset_picture_t h;
    uint32_t scale;  // Q16 of canvas scale
    int32_t w, h_px; // its full frame on the screen at that scale
} place_t;

// The scale at which picture `id`'s full frame covers `px` screen pixels (its stored scale taken out), and its size.
static bool place_of(uint32_t id, uint32_t px, place_t *p) {
    if (id == 0u || !hw_pic_head(id, &p->h) || p->h.full_w == 0u || p->h.full_h == 0u) {
        return false;
    }
    const float stored = (float)p->h.stored_scale / (float)ONE;
    const float area = (float)p->h.full_w * (float)p->h.full_h / (stored * stored); // canvas px at scale one
    float sc = px > 0u ? (float)px / area : 1.0f;
    // the square root by Newton's steps (no libm in the engine's flag set's spirit: few, exact enough)
    float r = sc > 1.0f ? sc : 1.0f;
    for (uint32_t i = 0; i < 24u; i++) {
        r = 0.5f * (r + sc / r);
    }
    r = r < 0.125f ? 0.125f : (r > 8.0f ? 8.0f : r);
    p->scale = (uint32_t)(r * (float)ONE);
    p->w = (int32_t)((float)p->h.full_w / stored * r);
    p->h_px = (int32_t)((float)p->h.full_h / stored * r);
    return true;
}

static bool obj_set(uint32_t obj, uint32_t id, const place_t *p, int32_t cx, uint32_t key) {
    const int32_t x = cx - p->w / 2;
    const int32_t y = hw_scene_camera_y() + ((int32_t)H - p->h_px) / 2;
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = obj,
                                     .asset = id,
                                     .x = x * SUB,
                                     .y = y * SUB,
                                     .scale = p->scale,
                                     .opacity = FULL,
                                     .key = key,
                                     .blend = US_BLEND_ALPHA};
    return hw_scene_op(&op);
}

static void put16(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v) {
    put16(p, v);
    put16(p + 2, v >> 16);
}

// The frame's pair table, sorted by (from, to): each cross-fade with its class, class C's box over the full width of
// the pair's common frame and as many rows of blocks as its priced pixels take at the pair's scale.
static bool pairs(const frame_t *f, const place_t *po, const place_t *pn) {
    uint32_t order[FADES_MAX];
    uint32_t n = 0;
    for (uint32_t i = 0; i < f->nf; i++) {
        if (f->f[i].o != 0u && f->f[i].n != 0u) {
            uint32_t j = n++;
            const uint64_t k = (uint64_t)f->f[i].o << 32 | f->f[i].n;
            while (j > 0u && ((uint64_t)f->f[order[j - 1u]].o << 32 | f->f[order[j - 1u]].n) > k) {
                order[j] = order[j - 1u];
                j--;
            }
            order[j] = i;
        }
    }
    memset(s.block, 0, sizeof s.block);
    put32(s.block + 20, n);
    for (uint32_t j = 0; j < n; j++) {
        const fade_t *e = &f->f[order[j]];
        const place_t *a = &po[order[j]];
        const place_t *b = &pn[order[j]];
        uint8_t *r = s.block + 64 + 20 * j;
        put32(r, e->o);
        put32(r + 4, e->n);
        r[8] = (uint8_t)(e->cls == 'G' ? 0u : (e->cls == 'C' ? 1u : 2u));
        if (e->cls == 'C') {
            const int32_t fw = a->h.w > b->h.w ? (int32_t)a->h.w : (int32_t)b->h.w;
            const int32_t fh = a->h.h > b->h.h ? (int32_t)a->h.h : (int32_t)b->h.h;
            const float per = (float)b->scale / (float)b->h.stored_scale; // screen px per stored px
            const float rows = (float)e->box / ((float)fw * per * per);   // stored rows the box spans
            const int32_t by = (int32_t)(rows / (float)BOX_H) + 1;
            put16(r + 10, 0u);
            put16(r + 12, 0u);
            put16(r + 14, (uint32_t)((fw + (int32_t)BOX_W - 1) / (int32_t)BOX_W));
            put16(r + 16, (uint32_t)(by < (fh + (int32_t)BOX_H - 1) / (int32_t)BOX_H
                                         ? by
                                         : (fh + (int32_t)BOX_H - 1) / (int32_t)BOX_H));
        }
    }
    return us_scene_unit(hw_scene(), s.block, 64u + 20u * (n > 0u ? n : 1u)) == US_OK;
}

static bool drawn_by_fade(const frame_t *f, uint32_t id) {
    for (uint32_t i = 0; i < f->nf; i++) {
        if (f->f[i].o == id || f->f[i].n == id) {
            return true;
        }
    }
    for (uint32_t i = 0; i < f->nm; i++) {
        if (f->m[i].id == id) {
            return true;
        }
    }
    return false;
}

// The pass named `name` as a scene op: true when the replay draws it.
static bool pass_op(const char *name) {
    us_op_t op = {.code = US_OP_FILTER};
    bool have = true;
    if (strcmp(name, "filter") == 0) {
        op.code = US_OP_FILTER;
        op.u.filter = (us_op_filter_t){.kind = US_FILTER_LUMA, .color = 0xFFE0C0A0u, .strength = FULL};
    } else if (strcmp(name, "blur_narrow") == 0 || strcmp(name, "blur_wide") == 0) {
        op.code = US_OP_BLUR;
        op.u.blur = (us_op_blur_t){.level = name[5] == 'n' ? BLUR_NARROW_L : BLUR_WIDE_L};
    } else if (strcmp(name, "magnify") == 0) {
        op.code = US_OP_MAGNIFY;
        op.u.magnify = (us_op_magnify_t){.x = 140 * SUB, .y = 100 * SUB, .w = 200 * SUB, .h = 150 * SUB, .level = FULL};
    } else if (strcmp(name, "warp") == 0) {
        op.code = US_OP_DIFFUSE;
        op.u.diffuse = (us_op_diffuse_t){.level = FULL, .strength = 128u, .flags = US_DIFFUSE_FLAGS_WARP};
    } else {
        have = false;
    }
    return have && hw_scene_op(&op);
}

// Draws the scene until it draws whole: hw_scene_drawn's tries again while the cache lands pictures (resident or being
// read change), until STILL_US pass with none landing or DRAW_MAX_US in all. True when it drew.
static bool resident(void) {
    const uint64_t t0 = hw_now_us();
    uint64_t moved = t0;
    us_cache_stats_t last = us_cache_stats();
    while (!hw_scene_drawn()) {
        const us_cache_stats_t now = us_cache_stats();
        const uint64_t at = hw_now_us();
        if (now.pictures != last.pictures || now.loading != last.loading || now.blocks_free != last.blocks_free) {
            moved = at;
            last = now;
        }
        if (at - moved > STILL_US || at - t0 > DRAW_MAX_US) {
            return false;
        }
    }
    return true;
}

// Builds frame `f`'s scene and draws it once: NULL, or why it could not.
static const char *build(const frame_t *f, uint32_t k) {
    hw_scene_reset();
    place_t po[FADES_MAX];
    place_t pn[FADES_MAX];
    uint32_t objs = 0;
    uint32_t spread = 0;
    for (uint32_t i = 0; i < f->nl; i++) {
        spread += f->l[i].kind != 'b' && !drawn_by_fade(f, f->l[i].id) ? 1u : 0u;
    }
    spread += f->nf + f->nm;
    uint32_t slot = 0;
    bool ok = true;
    char key[48];
    for (uint32_t i = 0; i < f->nf && ok; i++) {
        ok = place_of(f->f[i].o, f->f[i].bound, &po[i]) && place_of(f->f[i].n, f->f[i].bound, &pn[i]);
    }
    ok = ok && pairs(f, po, pn);
    for (uint32_t i = 0; i < f->nl && ok; i++) {
        const layer_t *l = &f->l[i];
        if (l->kind == 'b') {
            ok = hw_scene_background(l->id);
            continue;
        }
        if (drawn_by_fade(f, l->id)) {
            continue;
        }
        place_t p;
        ok = place_of(l->id, l->bound, &p);
        const int32_t cx = (int32_t)((slot++ * 2u + 1u) * W / (2u * (spread > 0u ? spread : 1u)));
        for (uint32_t d = 0; d < (l->draws > 0u ? l->draws : 1u) && ok && objs < US_LIMIT_OBJECTS; d++) {
            ok = obj_set(objs, l->id, &p, cx, 10u + objs);
            objs++;
        }
    }
    bool landed = true;
    for (uint32_t i = 0; i < f->nf && ok && landed && objs < US_LIMIT_OBJECTS; i++) {
        const int32_t cx = (int32_t)((slot++ * 2u + 1u) * W / (2u * spread));
        ok = obj_set(objs, f->f[i].o, &po[i], cx, 10u + objs);
        us_op_t op = {.code = US_OP_OBJ_XFADE};
        op.u.obj_xfade = (us_op_obj_xfade_t){.obj = objs, .asset = f->f[i].n, .time = LONG_MS};
        landed = !ok || resident();
        ok = ok && landed && hw_scene_op(&op);
        objs++;
    }
    for (uint32_t i = 0; i < f->nm && ok && objs < US_LIMIT_OBJECTS; i++) {
        place_t p;
        const int32_t cx = (int32_t)((slot++ * 2u + 1u) * W / (2u * spread));
        ok = place_of(f->m[i].id, f->m[i].px, &p) && obj_set(objs, f->m[i].id, &p, cx, 10u + objs);
        if (ok && s.mask != 0u) {
            us_op_t op = {.code = US_OP_OBJ_MASK};
            op.u.obj_mask = (us_op_obj_mask_t){.obj = objs, .mask = s.mask};
            ok = hw_scene_op(&op);
        }
        objs++;
    }
    char not_drawn[64] = "";
    for (uint32_t i = 0; i < f->np && ok; i++) {
        if (!pass_op(f->pass[i])) {
            const size_t len = strlen(not_drawn);
            (void)snprintf(not_drawn + len, sizeof not_drawn - len, "%s%s", len > 0u ? "," : "", f->pass[i]);
        }
    }
    if (f->lights > 0u) {
        (void)snprintf(key, sizeof key, "c3.item3.f%lu.lights", (unsigned long)k);
        hw_put(key, "PARTICLES on, updated by fx; render draws no light until PARTICLES carries its picture (LR-40)");
        us_op_t op = {.code = US_OP_PARTICLES};
        op.u.particles = (us_op_particles_t){.kind = US_PARTICLES_LIGHTS, .interval = LIGHT_INTERVAL_MS, .key = 30u};
        ok = ok && hw_scene_op(&op);
    }
    (void)snprintf(key, sizeof key, "c3.item3.f%lu.passes_not_drawn", (unsigned long)k);
    hw_put(key, not_drawn[0] != '\0' ? not_drawn : "none");
    (void)snprintf(key, sizeof key, "c3.item3.f%lu.objects", (unsigned long)k);
    hw_put_u(key, objs);
    if (!ok) {
        return landed ? "a picture of the frame is not in the package, or the scene refused one of its ops"
                      : "its pictures stopped landing before it drew";
    }
    // its first draw: its pictures from the card (the first frame's all cold), as long as they keep landing
    const uint64_t t0 = hw_now_us();
    landed = resident();
    (void)snprintf(key, sizeof key, "c3.item3.f%lu.first_draw_ms", (unsigned long)k);
    hw_put_u(key, (uint32_t)((hw_now_us() - t0) / 1000u));
    const us_cache_stats_t cs = us_cache_stats();
    (void)snprintf(key, sizeof key, "c3.item3.f%lu.pool_blocks_used", (unsigned long)k);
    hw_put_u(key, cs.blocks - cs.blocks_free);
    return landed ? NULL : "its pictures stopped landing before it drew";
}

// ---- the measurements ------------------------------------------------------------------------------------

typedef uint32_t (*frame_fn)(bool drain, uint32_t f);

// `frames` frames waited for (GE times into s.t) and as many paced by the display: their statistics under `name`,
// the p99 and the dropped vblanks.
static void measure(const char *name, frame_fn draw, uint32_t frames, uint32_t *p99, uint32_t *dropped) {
    char k[64];
    for (uint32_t f = 0; f < frames; f++) {
        s.t[f] = draw(true, f);
    }
    const hw_stats_t st = hw_stats(s.t, frames);
    (void)snprintf(k, sizeof k, "%s.ge_us", name);
    hw_put_stats(k, &st);
    uint32_t drops = 0;
    uint32_t v = us_gpu_vblank_count();
    for (uint32_t f = 0; f < frames; f++) {
        (void)draw(false, f);
        const uint32_t now = us_gpu_vblank_count();
        drops += now - v > 1u && f > 0u ? now - v - 1u : 0u;
        v = now;
    }
    us_gpu_drain();
    (void)snprintf(k, sizeof k, "%s.ge_p99_us", name);
    *p99 = hw_measure(k, st.p99);
    (void)snprintf(k, sizeof k, "%s.dropped_vblanks", name);
    *dropped = hw_measure(k, drops);
}

static uint32_t real_frame(bool drain, uint32_t f) {
    (void)f;
    if (hw_pkg_up() && s.effects_up) {
        us_fx_effects_update(hw_scene(), hw_scene_now());
    }
    uint32_t us = hw_scene_frame(drain);
    for (uint32_t i = 0; i < 4u && hw_scene_stalled(); i++) { // a picture that left the pool comes back
        us = hw_scene_frame(drain);
    }
    return us;
}

static uint32_t s_scale;
static uint32_t stack_frame(bool drain, uint32_t f) {
    hw_stack_t fr = {.f = f, .frames = hw_frames(), .filter = US_VRAM_FILTER_IN_PLACE, .scale = s_scale};
    if (drain) {
        return hw_ge_us(hw_stack_draw, &fr);
    }
    us_gpu_frame_begin();
    hw_stack_draw(&fr);
    us_gpu_frame_end();
    hw_tick();
    return 0;
}

// ---- the particle stack ----------------------------------------------------------------------------------

static void make_light(void) {
    s.light = hw_take(US_FORMATS_META_BLOCK); // one 128 x 128 swizzled 8888 tile
    memset(s.light.ptr, 0, s.light.bytes);
    uint8_t *b = s.light.ptr;
    for (uint32_t v = 0; v < LIGHT_PX; v++) {
        for (uint32_t u = 0; u < LIGHT_PX; u++) {
            const int32_t dx = 2 * (int32_t)u + 1 - (int32_t)LIGHT_PX;
            const int32_t dy = 2 * (int32_t)v + 1 - (int32_t)LIGHT_PX;
            const int32_t r2 = dx * dx + dy * dy;
            const int32_t a =
                r2 >= (int32_t)(LIGHT_PX * LIGHT_PX) ? 0 : 255 - r2 * 255 / (int32_t)(LIGHT_PX * LIGHT_PX);
            const uint32_t c = (uint32_t)a << 24 | (uint32_t)(a * 7 / 8) << 16 | (uint32_t)a << 8 | (uint32_t)a;
            const uint32_t tu = u + 1u;
            const uint32_t tv = v + 1u;
            memcpy(b + ((tv / 8u) * 32u + tu / 4u) * 128u + (tv % 8u) * 16u + (tu % 4u) * 4u, &c, sizeof c);
        }
    }
    us_sys_dma_to_device(&s.light, 0, s.light.bytes);
}

static void draw_lights(void *arg) {
    (void)arg;
    hw_image_draw(HW_IMG_GRADIENT);
    const int32_t sc = (int32_t)(ONE * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN); // a source pixel on the screen
    const us_fx_place_t place = {.off = {0, -hw_scene_camera_y() * (int32_t)ONE}, .scale = {sc, sc}};
    const us_fx_light_pic_t pic = {
        .tex = {.ram = &s.light, .stride_px = 128u, .log2_w = 7u, .log2_h = 7u, .swizzled = true, .linear = true},
        .w = LIGHT_PX,
        .h = LIGHT_PX,
        .src_w = (uint16_t)(LIGHT_PX * US_CANVAS_SCALE_DEN / US_CANVAS_SCALE_NUM),
        .src_h = (uint16_t)(LIGHT_PX * US_CANVAS_SCALE_DEN / US_CANVAS_SCALE_NUM)};
    us_fx_lights_draw(&place, &pic, US_FX_LEVEL_FULL);
}

static uint32_t lights_frame(bool drain, uint32_t f) {
    (void)f;
    hw_scene_tick();
    us_fx_effects_update(hw_scene(), hw_scene_now());
    if (drain) {
        return hw_ge_us(draw_lights, NULL);
    }
    us_gpu_frame_begin();
    draw_lights(NULL);
    us_gpu_frame_end();
    hw_tick();
    return 0;
}

static void particle_stack(uint32_t frames) {
    hw_stage("item3 particle stack");
    if (!s.effects_up) {
        us_mem_arena_t a;
        const us_dma_buf_t media = hw_media();
        us_mem_arena_init(&a, media.ptr, media.bytes);
        s.effects_up = us_fx_effects_init(&a) == US_OK;
    }
    if (!s.effects_up) {
        hw_skip("c3.item3.lights", "fx's lights state does not fit the media arena");
        return;
    }
    hw_scene_reset();
    us_op_t op = {.code = US_OP_PARTICLES};
    op.u.particles = (us_op_particles_t){.kind = US_PARTICLES_LIGHTS, .interval = LIGHT_INTERVAL_MS, .key = 30u};
    if (!hw_scene_op(&op)) {
        hw_skip("c3.item3.lights", "the scene refused PARTICLES");
        return;
    }
    uint32_t p99 = 0;
    uint32_t dropped = 0;
    measure("c3.item3.lights", lights_frame, frames, &p99, &dropped);
    hw_put_u("c3.item3.lights.interval_ms", LIGHT_INTERVAL_MS);
    hw_put_u("c3.item3.lights.bound", US_BUDGET_FX_PARTICLES_MAX);
    hw_put("c3.item3.lights.picture", "synthetic soft disc of 16 canvas px: PARTICLES carries no picture yet (LR-40)");
    hw_put("c3.item3.lights.note", "the owner's choice (ruling W4-R17) reads these numbers; no branch of item 3");
    // the scene's lights layer ends with the next reset: fx stops its simulation at the next update
    hw_scene_reset();
    us_fx_effects_update(hw_scene(), hw_scene_now());
}

// ---- the item --------------------------------------------------------------------------------------------

static void synthetic(uint32_t frames) {
    hw_stack_ready();
    static const float k_scales[] = US_TESTS_CHECK3_ITEM3_MINIFICATION_SCALES;
    for (uint32_t i = 0; i <= US_TESTS_CHECK3_ITEM3_MINIFICATION_SCALES_COUNT; i++) {
        s_scale = i == 0u ? ONE : (uint32_t)(k_scales[i - 1u] * (float)ONE);
        char name[48];
        (void)snprintf(name, sizeof name, "c3.item3.synthetic.s%lu", (unsigned long)(s_scale * 100u / ONE));
        hw_stage("item3 synthetic stack");
        uint32_t p99 = 0;
        uint32_t dropped = 0;
        measure(name, stack_frame, frames, &p99, &dropped);
    }
}

void hw_item3(void) {
    if (!hw_load_can_mix(3u)) {
        return;
    }
    if (s.light.ptr == NULL) {
        make_light(); // kept for the run (the work arena's)
    }
    const uint32_t mark = hw_mark();
    const uint32_t frames = hw_frames();
    s.t = hw_take(frames * 4u).ptr;
    hw_load_start(true, true);
    synthetic(frames);
    particle_stack(frames);
    // the real frames
    us_dma_buf_t file;
    uint32_t bytes = 0;
    if (!hw_pkg_need("c3.item3.frames")) {
        hw_branch(3, "open", "no converted package on the card: the real frames not measured");
        hw_release(mark);
        return;
    }
    if (!hw_file_load("c3frames.txt", &file, &bytes) || bytes >= TEXT_MAX) {
        hw_skip("c3.item3.frames", "no c3frames.txt beside the EBOOT (the owner's staging step)");
        hw_branch(3, "open", "the frames file is missing: the real frames not measured");
        hw_release(mark);
        return;
    }
    char *text = hw_take(bytes + 1u).ptr;
    memcpy(text, file.ptr, bytes);
    text[bytes] = '\0';
    s.n = 0;
    if (!parse(text)) {
        hw_skip("c3.item3.frames", "c3frames.txt is not utsusemi-c3frames/1 (a line does not parse)");
        hw_branch(3, "open", "the frames file does not parse");
        hw_release(mark);
        return;
    }
    hw_put_u("c3.item3.frames", s.n);
    resolve();
    s.mask = hw_pkg_canvas_mask(512u);
    hw_put("c3.item3.mask", s.mask != 0u ? "the package's canvas mask" : "none: masked sprites drawn plain");
    US_STORE_REL(&s_read_delay_us, hw_seed("c3.item3.read_delay_us", 0u));
    uint32_t failing = 0;
    uint32_t measured = 0;
    char why[128] = "";
    for (uint32_t i = 0; i < s.n; i++) {
        char name[32];
        (void)snprintf(name, sizeof name, "c3.item3.f%lu", (unsigned long)i);
        char key[64];
        (void)snprintf(key, sizeof key, "%s.priced_us", name);
        hw_put_u(key, s.fr[i].ge_us);
        hw_stage("item3 real frame");
        const char *why_not =
            unresolved(&s.fr[i]) > 0u ? "a key of the frame resolves to no asset of the package" : build(&s.fr[i], i);
        if (why_not != NULL) {
            hw_skip(name, why_not);
            continue;
        }
        uint32_t p99 = 0;
        uint32_t dropped = 0;
        measure(name, real_frame, frames, &p99, &dropped);
        measured++;
        (void)snprintf(key, sizeof key, "%s.measured_over_priced_milli", name);
        hw_put_u(key, s.fr[i].ge_us != 0u ? (uint32_t)((uint64_t)p99 * 1000u / s.fr[i].ge_us) : 0u);
        char v[96];
        (void)snprintf(v, sizeof v, "GE p99 %lu us (budget %lu), %lu dropped vblanks", (unsigned long)p99,
                       (unsigned long)BUDGET_US, (unsigned long)dropped);
        const bool ok = p99 <= BUDGET_US && dropped <= US_TESTS_CHECK3_ITEM3_DROPPED_VBLANKS_MAX;
        hw_verdict(name, ok, v);
        if (!ok) {
            failing++;
            const size_t len = strlen(why);
            (void)snprintf(why + len, sizeof why - len, "%s%lu", failing == 1u ? "" : ",", (unsigned long)i);
        }
    }
    US_STORE_REL(&s_read_delay_us, 0u);
    hw_scene_reset();
    (void)hw_scene_drawn();
    if (measured < s.n) {
        hw_branch(3, "open", "a real frame did not draw (c3.item3.f<i>=skipped): its branch waits for it");
    } else if (failing == 0u) {
        hw_branch(3, "3A", "every real frame within the GE budget, no dropped vblank: these become the cost constants");
    } else {
        char b[160];
        (void)snprintf(b, sizeof b, "frames %s over: the remedies with the measured constants, per site", why);
        hw_branch(3, "3B", b);
    }
    hw_release(mark);
}
