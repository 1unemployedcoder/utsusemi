// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The scene band of a frame as layers (render.md sections 2, 3.3 passes 3-4, 5, 6, 9, 10): the background (a change's
// two pictures: a fade's under the new one, a rule's new one first and the old one through the rule alpha), then the
// objects by sort key, an object's outgoing layer beneath every object of its key (ADR-0043); a cross-fade as the
// unit's pair table classes it (one composite layer of class G or C, ruling W4-R23; class X, the old picture over the
// new one or in the pair's other order the new over the old, for the listed approximation and a pair the converter did
// not foresee, which is logged), a masked object
// as one layer of its picture and its mask; each picture's variant chosen by its drawn scale and made resident (the
// culling grid over them: render_cull.c).

#include "base/base.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "render/render_int.h"

// The pair table's methods (formats.toml [unit.pair] method).
enum { METHOD_G = 0, METHOD_C = 1, METHOD_X_NEW = 3 };

// An object's draw entries: its outgoing layer sorts beneath its key's objects; fx's lights and rain above them
// (spec/bytecode.toml PARTICLES, RAIN: the layer draws above the objects of an equal key).
enum { ENTRY_OUT = 0, ENTRY_OBJ = 1, ENTRY_FX = 2 };

// Where a layer of fx keeps its sort key among its parameters (scene.h us_scene_layer_fx_t p[]): PARTICLES', RAIN's
// (their pictures: render_effect.c).
#define FX_LIGHTS_KEY 3u
#define FX_RAIN_KEY   5u

// One entry of the objects' order: sort key, then outgoing before objects, then the object's index.
typedef struct entry_t {
    uint32_t key;
    uint32_t kind;
    uint32_t idx;
} entry_t;

// A picture to place: its asset, frame, origin (px), the map from its picture point to the canvas per axis, its
// angle about the anchor (an object's: the bytecode's centidegrees, clockwise), sway, scroll (px, before wrapping),
// opacity, darkness and blend; `canvas` when it is fixed to the canvas (a diffused variant: drawn through the camera
// alone, its transforms in its pixels, render.md section 8.1).
typedef struct place_t {
    uint32_t asset;
    uint32_t frame;
    int32_t origin[2];
    us_render_map_t map[2];
    int32_t angle;
    us_render_sway_t sway;
    int32_t scroll;
    uint32_t level;
    uint32_t tint;
    us_render_blend_t blend;
    bool canvas;
} place_t;

static int64_t px_of(int32_t v) {
    return (int64_t)v * US_RENDER_SUB;
}

// Two darknesses at once.
static uint32_t tint_of(uint32_t a, uint32_t b) {
    const uint32_t full = US_SCENE_LEVEL_FULL;
    return full - (full - a) * (full - b) / full;
}

// a / d rounded down, d > 0.
static int64_t floor_div(int64_t a, int64_t d) {
    const int64_t q = a / d;
    return (a % d != 0 && a < 0) ? q - 1 : q;
}

// The scale of level `k` of a chain whose first level is stored at `scale` (16.16): each level halves the one before
// (formats.toml asset.picture stored_scale, rounded up as the converter writes a level's).
static uint32_t level_scale(uint32_t scale, uint32_t k) {
    return (uint32_t)(((uint64_t)scale + ((1ull << k) - 1u)) >> k);
}

// The level of `asset`'s variant chain a draw at `drawn` (16.16 of canvas scale) takes (render.md section 10): the
// smallest variant whose scale is at or above it, the stored one for a draw beyond it; its id into *id and its
// halvings from the first level into *k, from the chain's index entries alone: no level above it is read (ruling
// LR-83). Errors: us_cache_chain's; US_E_PACK_ASSET when the level found does not stand where its chain says (the
// package is damaged).
static us_err_t level_of(uint32_t asset, uint32_t drawn, uint32_t *id, uint32_t *k) {
    us_cache_chain_t c;
    us_err_t err = us_cache_chain(asset, &c);
    *k = 0;
    while (err == US_OK && *k < c.smaller && level_scale(c.scale, *k + 1u) >= drawn) {
        (*k)++;
    }
    if (err == US_OK && *k != 0u) {
        us_cache_chain_t at;
        err = us_cache_chain(asset + *k, &at);
        err = err == US_OK && at.smaller != c.smaller - *k ? US_E_PACK_ASSET : err;
    }
    *id = asset + *k;
    return err;
}

us_err_t us_render_need(uint32_t asset, uint32_t drawn, const us_cache_pic_t **out, bool *missing) {
    *out = NULL;
    uint32_t id = 0;
    uint32_t k = 0;
    us_err_t err = level_of(asset, drawn, &id, &k);
    if (err == US_OK) {
        err = us_cache_need(id, out);
    }
    *missing = *missing || (err == US_OK && *out == NULL);
    return err;
}

uint32_t us_render_drawn_scale(const us_render_view_t *v, const us_render_map_t pm[2]) {
    int64_t best = 0;
    for (uint32_t i = 0; i < 2u; i++) {
        us_render_axis_t a = {.at = 0, .step = US_RENDER_PX};
        a = us_render_axis_map(us_render_axis_map(us_render_axis_map(a, &pm[i]), &v->band[i]), &v->camera[i]);
        best = a.step > best ? a.step : best;
    }
    const int64_t q16 = best / (US_RENDER_PX / US_RENDER_ONE);
    return q16 > (int64_t)UINT32_MAX ? UINT32_MAX : (uint32_t)q16;
}

// The scale `pl`'s picture is drawn at (Q16 of canvas scale): a variant's the camera's (it is fixed to the canvas).
static uint32_t place_scale(const us_render_view_t *v, const place_t *pl) {
    if (pl->canvas) {
        const int64_t camera = v->camera[0].scale;
        return camera > (int64_t)UINT32_MAX ? UINT32_MAX : (uint32_t)camera;
    }
    return us_render_drawn_scale(v, pl->map);
}

// Whether a resident picture can be drawn as `blend` takes it (render.md section 10: 8888 or T8; hard light two
// frames of 8888 terms, which its passes sample with no palette: the converter stores them so, rulings LR-74, LR-87)
// at `frame`.
static bool drawable(const us_cache_pic_t *pic, us_render_blend_t blend, uint32_t frame) {
    const uint32_t f = pic->head.format;
    if (blend == US_RENDER_HARD_LIGHT) {
        return f == US_RENDER_FORMAT_8888 && pic->head.frames >= 2u && frame == 0u;
    }
    return (f == US_RENDER_FORMAT_8888 || f == US_RENDER_FORMAT_T8) && frame < pic->head.frames;
}

// Logs once (until another one) a picture drawn otherwise than its state asks: `what`, the picture.
static void log_once(const char *what, uint32_t asset) {
    static const char *s_what;
    static uint32_t s_asset;
    if (s_what != what || s_asset != asset) {
        s_what = what;
        s_asset = asset;
        us_diag_log(what, US_OK, (int32_t)asset);
    }
}

// A scroll's move of a picture (OBJ_SCROLL's doc): `scroll` px wrapped by the picture's width less the canvas's (the
// original keeps the offset within that difference, census 76c05c2cc51479f7 0x30c: a picture no wider than the canvas
// does not scroll), the picture moved left by it (px); its width at canvas scale from its frame in source pixels.
static int64_t scroll_of(const place_t *pl, const us_cache_pic_t *pic) {
    const int64_t width = (int64_t)pic->head.src_w * US_CANVAS_SUBPIXELS * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN;
    const int64_t wrap = width - (int64_t)US_SCENE_CANVAS_W_PX;
    if (pl->scroll == 0 || wrap <= 0) {
        return 0;
    }
    return (pl->scroll % wrap + wrap) % wrap;
}

// A vector `d` (US_RENDER_PX) carried through the scale of map `m`.
static int64_t scaled(int64_t d, const us_render_map_t *m) {
    return floor_div(d * m->scale, US_RENDER_ONE);
}

// Where the stored texels of `pic`, placed as `pl` says, land on the screen (render.md sections 1, 2, 10): its lattice
// where its header anchors it (whatever origin the draw gives it), the picture's map, turned about the anchor by its
// angle (clockwise: the picture point `origin` at the anchor, scaled and
// turned about it, as analysis note A-10 section 3.3 places a picture), then the band and the camera; a variant through
// the camera alone. A rotated picture keeps no sway (logged; none is known: drawing it needs strips of rotated quads).
static void place_geo(const us_render_view_t *v, const place_t *pl, const us_cache_pic_t *pic, us_render_geo_t *g) {
    *g = (us_render_geo_t){.sway = pl->sway};
    const int32_t crop[2] = {pic->head.crop_x, pic->head.crop_y};
    const int32_t anchor[2] = {pic->head.anchor_x, pic->head.anchor_y};
    const uint32_t stored = pic->head.stored_scale;
    if (pl->canvas) {
        for (uint32_t i = 0; i < 2u; i++) {
            g->ax[i] = us_render_axis(crop[i], anchor[i], 0, stored, &v->camera[i]);
        }
        return;
    }
    us_render_map_t map[2] = {pl->map[0], pl->map[1]};
    map[0].off -= scroll_of(pl, pic) * US_RENDER_SUB;
    us_render_axis_t a[2];
    for (uint32_t i = 0; i < 2u; i++) {
        a[i] = us_render_axis(crop[i], anchor[i], pl->origin[i], stored, &map[i]);
    }
    const uint32_t turn = us_base_turn_of_centideg(pl->angle);
    if (turn == 0u) {
        for (uint32_t i = 0; i < 2u; i++) {
            g->ax[i] = us_render_axis_map(us_render_axis_map(a[i], &v->band[i]), &v->camera[i]);
        }
        return;
    }
    // texel (j, i)'s corner on the canvas: anchor + R (rel + (j step_x, i step_y)), R clockwise on the y-down canvas
    const int64_t c = us_base_cos(turn);
    const int64_t sn = us_base_sin(turn);
    const int64_t rel[2] = {a[0].at - map[0].off, a[1].at - map[1].off};
    const int64_t o[2] = {map[0].off + floor_div(c * rel[0] - sn * rel[1], US_RENDER_ONE),
                          map[1].off + floor_div(sn * rel[0] + c * rel[1], US_RENDER_ONE)};
    const int64_t col[2] = {floor_div(c * a[0].step, US_RENDER_ONE), floor_div(sn * a[0].step, US_RENDER_ONE)};
    const int64_t row[2] = {floor_div(-sn * a[1].step, US_RENDER_ONE), floor_div(c * a[1].step, US_RENDER_ONE)};
    for (uint32_t i = 0; i < 2u; i++) {
        g->ax[i].at = us_render_map(us_render_map(o[i], &v->band[i]), &v->camera[i]);
    }
    g->ax[0].step = scaled(scaled(col[0], &v->band[0]), &v->camera[0]);
    g->cross[1] = scaled(scaled(col[1], &v->band[1]), &v->camera[1]);
    g->ax[1].step = scaled(scaled(row[1], &v->band[1]), &v->camera[1]);
    g->cross[0] = scaled(scaled(row[0], &v->band[0]), &v->camera[0]);
    g->turned = true;
    if (g->sway.amp != 0) {
        g->sway.amp = 0;
        log_once("render: a rotated picture drawn without its sway", pl->asset);
    }
}

// Appends a plain layer of `pl` drawing `pic`.
static us_render_layer_t *append(us_render_plan_t *p, const us_render_view_t *v, const place_t *pl,
                                 const us_cache_pic_t *pic) {
    US_ASSERT(p->count < US_RENDER_LAYERS_MAX);
    us_render_layer_t *l = &p->layer[p->count++];
    *l = (us_render_layer_t){.pic = pic,
                             .frame = pl->frame,
                             .level = pl->level,
                             .tint = tint_of(pl->tint, v->band_tint),
                             .blend = pl->blend,
                             .kind = US_RENDER_PLAIN};
    place_geo(v, pl, pic, &l->geo);
    return l;
}

// Appends the layer of `pl`, its picture resident (into *out when not NULL; NULL when no layer was appended); nothing
// at no opacity or with no picture.
static us_err_t add_layer(us_render_plan_t *p, const us_render_view_t *v, const place_t *pl, us_render_layer_t **out) {
    *out = NULL;
    if (pl->asset == 0u || pl->level == 0u) {
        return US_OK;
    }
    const us_cache_pic_t *pic = NULL;
    const us_err_t err = us_render_need(pl->asset, place_scale(v, pl), &pic, &p->missing);
    if (err != US_OK || pic == NULL) {
        return err;
    }
    if (!drawable(pic, pl->blend, pl->frame)) {
        return US_E_PACK_ASSET;
    }
    *out = append(p, v, pl, pic);
    return US_OK;
}

static us_err_t add(us_render_plan_t *p, const us_render_view_t *v, const place_t *pl) {
    us_render_layer_t *l = NULL;
    return add_layer(p, v, pl, &l);
}

// A background picture placed as its layer view says (XFORM: the picture point at the canvas centre, two scales;
// its shake; ADR-0078), drawn from its top-left corner (origin zero, render.md section 10).
static place_t background(const us_scene_layer_view_t *b, uint32_t level, us_render_blend_t blend) {
    const int64_t cx = px_of(US_SCENE_CANVAS_W_PX / 2);
    const int64_t cy = px_of(US_SCENE_CANVAS_H_PX / 2);
    return (place_t){.asset = b->asset,
                     .frame = b->frame,
                     .map = {{.off = cx + px_of(b->shake_x), .from = px_of(b->x), .scale = b->scale_x},
                             {.off = cy + px_of(b->shake_y), .from = px_of(b->y), .scale = b->scale_y}},
                     .level = level,
                     .tint = b->tint,
                     .blend = blend};
}

bool us_render_bg_rule(const us_scene_t *s, uint32_t *mask, uint32_t *soft) {
    // scene has no view of the change's kind, mask and softness yet: its fields, read here alone
    if (s->bg.kind != (uint8_t)US_OP_BG_RULE) {
        return false;
    }
    *mask = s->bg.mask;
    *soft = s->bg.soft;
    return true;
}

// `pl` as a diffusion at full level with variants draws it (render.md section 8.1): its picture's diffused variant of
// the frame's step from the unit's variant table, fixed to the canvas in its picture's place, with the layer's opacity,
// darkness, blend and sort key; as it is when the diffusion draws no variants, and when the table has none for it
// (logged: the converter's check says every picture shown has one).
static place_t varied(const us_scene_t *s, const us_render_view_t *v, const place_t *pl) {
    uint32_t variant = 0;
    if (!v->diffused || pl->asset == 0u) {
        return *pl;
    }
    if (!us_scene_variant(s, pl->asset, v->step, &variant)) {
        log_once("render: a picture under the diffusion has no variant", pl->asset);
        return *pl;
    }
    place_t out = *pl;
    out.asset = variant;
    out.canvas = true;
    out.frame = 0;
    return out;
}

static us_err_t backgrounds(const us_scene_t *s, const us_render_view_t *v, us_render_plan_t *p) {
    us_scene_layer_view_t cur;
    us_scene_layer_view_t prev;
    const uint32_t progress = us_scene_bg_view(s, false, &cur);
    (void)us_scene_bg_view(s, true, &prev);
    const uint32_t full = US_SCENE_LEVEL_FULL;
    if (prev.asset == 0u || progress >= US_SCENE_ONE) {
        const place_t only = background(&cur, full, US_RENDER_OVER);
        const place_t shown = varied(s, v, &only);
        return add(p, v, &shown);
    }
    uint32_t mask = 0;
    uint32_t soft = 0;
    if (us_render_bg_rule(s, &mask, &soft)) {
        // BG_RULE (render.md section 3.3 pass 3): the new picture opaque, then the old one through the rule alpha
        const place_t now = background(&cur, full, US_RENDER_OVER);
        const place_t old = background(&prev, full, US_RENDER_UNDER_ALPHA);
        const us_err_t err = add(p, v, &now);
        return err != US_OK ? err : add(p, v, &old);
    }
    // a fade (BG_FADE, BG_SEQ): the new picture over the old at the change's progress (under a diffusion their
    // variants: displacement commutes with the mix, render.md section 8.1)
    const place_t old_bg = background(&prev, full, US_RENDER_OVER);
    const place_t now_bg = background(&cur, (uint32_t)(((uint64_t)progress * full) >> 16u), US_RENDER_OVER);
    const place_t old = varied(s, v, &old_bg);
    const place_t now = varied(s, v, &now_bg);
    const us_err_t err = add(p, v, &old);
    return err != US_OK ? err : add(p, v, &now);
}

static us_render_blend_t blend_of(uint32_t blend) {
    if (blend == US_BLEND_ADD) {
        return US_RENDER_ADD;
    }
    return blend == US_BLEND_HARD_LIGHT ? US_RENDER_HARD_LIGHT : US_RENDER_OVER;
}

// An object's picture at its anchor (x, y), its picture point `origin` there, scaled about it (render.md section 2;
// its angle, sway and scroll the caller's).
static place_t object(uint32_t asset, int32_t x, int32_t y, uint32_t scale, int32_t ox, int32_t oy, uint32_t level,
                      uint32_t blend) {
    return (place_t){
        .asset = asset,
        .origin = {ox, oy},
        .map = {{.off = px_of(x), .from = 0, .scale = scale}, {.off = px_of(y), .from = 0, .scale = scale}},
        .level = level,
        .blend = blend_of(blend)};
}

// A picture's sway of `phase` and `amp` with the object's period and row size (its rows from the picture's top: its
// header's anchor places them); none without a period or a row size.
static us_render_sway_t sway_of(const us_scene_obj_view_t *o, uint32_t phase, int32_t amp) {
    const bool on = o->sway_period != 0u && o->sway_unit != 0;
    return (us_render_sway_t){.phase = phase, .amp = on ? amp : 0, .period = o->sway_period, .unit = o->sway_unit};
}

// ---- cross-fades and masks (render.md sections 5 and 9, ruling W4-R23) ----------------------------------------

// The cross-fade last logged as drawn by approximation though no table foresaw it (main thread only): a running fade
// is logged once.
static uint32_t s_logged[2];

// Logs a cross-fade from `from` to `to` that is drawn as class X though the pair table does not say so (render.md
// section 9: a pair the converter did not foresee uses class X and is logged, never a wrong box).
static void log_pair(uint32_t from, uint32_t to) {
    if (s_logged[0] != from || s_logged[1] != to) {
        s_logged[0] = from;
        s_logged[1] = to;
        us_diag_log("render: cross-fade drawn by approximation, not in the pair table", US_OK, (int32_t)to);
    }
}

// a / d rounded up, d > 0.
static int64_t ceil_div(int64_t a, int64_t d) {
    return -floor_div(-a, d);
}

// The pixels a rectangle of N's texels [t0[0], t1[0]) x [t0[1], t1[1]) (relative to its drawn crop) covers through N's
// geometry `g`, outward to whole pixels and within the screen: a rotated one's bounding box.
static void texel_box(const us_render_geo_t *g, const int64_t t0[2], const int64_t t1[2], int32_t box[4]) {
    const int64_t limit[2] = {US_VRAM_SCREEN_W, US_VRAM_SCREEN_H};
    int64_t lo[2] = {INT64_MAX, INT64_MAX};
    int64_t hi[2] = {INT64_MIN, INT64_MIN};
    for (uint32_t k = 0; k < 4u; k++) {
        const int64_t j = (k & 1u) != 0u ? t1[0] : t0[0];
        const int64_t i = (k & 2u) != 0u ? t1[1] : t0[1];
        const int64_t c[2] = {g->ax[0].at + j * g->ax[0].step + i * g->cross[0],
                              g->ax[1].at + i * g->ax[1].step + j * g->cross[1]};
        for (uint32_t a = 0; a < 2u; a++) {
            lo[a] = c[a] < lo[a] ? c[a] : lo[a];
            hi[a] = c[a] > hi[a] ? c[a] : hi[a];
        }
    }
    for (uint32_t a = 0; a < 2u; a++) {
        const int64_t x0 = floor_div(lo[a], US_RENDER_PX);
        const int64_t x1 = ceil_div(hi[a], US_RENDER_PX);
        box[a] = (int32_t)(x0 < 0 ? 0 : (x0 > limit[a] ? limit[a] : x0));
        box[a + 2u] = (int32_t)(x1 < 0 ? 0 : (x1 > limit[a] ? limit[a] : x1));
    }
}

// Class C's difference box on the screen (render.md section 9; formats.toml [unit.pair]): its blocks of the pair's
// lattice at the pair's scale P (counted from the lattice's column 0, where N's anchor lies), halved outward to the
// level drawn (`halvings` below P) and widened by the stored-scale resampler's reach per halving; through N's geometry
// `g` (its drawn level `now_v`), outward to whole pixels, within the screen (a rotated box's bounding box: the
// composite is exact in any box that holds the difference).
static void box_of(const us_unit_pair_t *pair, uint32_t halvings, const us_cache_pic_t *now_v, const us_render_geo_t *g,
                   int32_t box[4]) {
    const int64_t unit[2] = {US_BUDGET_RENDER_CROSSFADE_BOX_W_PX, US_BUDGET_RENDER_CROSSFADE_BOX_H_PX};
    const int64_t b0[2] = {pair->box_x0, pair->box_y0};
    const int64_t b1[2] = {pair->box_x1, pair->box_y1};
    const int64_t crop[2] = {now_v->head.crop_x, now_v->head.crop_y};
    const int32_t anchor[2] = {now_v->head.anchor_x, now_v->head.anchor_y};
    const int64_t reach = (int64_t)US_BUDGET_RENDER_CROSSFADE_REACH_PX * halvings;
    const int64_t halving = (int64_t)((uint64_t)1 << halvings);
    int64_t t0[2];
    int64_t t1[2];
    for (uint32_t i = 0; i < 2u; i++) {
        // the drawn level's lattice nests in P's (both from the anchor): its column m holds P's [m 2^k, (m + 1) 2^k);
        // its stored texel j lies at column crop + j - c
        const int64_t lo = floor_div(b0[i] * unit[i], halving) - reach;
        const int64_t hi = ceil_div(b1[i] * unit[i], halving) + reach;
        const int64_t first = crop[i] + us_render_frame_col(anchor[i], now_v->head.stored_scale);
        t0[i] = lo - first;
        t1[i] = hi - first;
    }
    texel_box(g, t0, t1, box);
}

// The pixels the stored rectangles of two pictures cover through their geometries, together (a box that holds the
// whole of both: class C of two diffused variants, whose difference the pair table's box does not describe).
static void union_box(const us_cache_pic_t *a, const us_render_geo_t *ga, const us_cache_pic_t *b,
                      const us_render_geo_t *gb, int32_t box[4]) {
    const int64_t zero[2] = {0, 0};
    const int64_t sa[2] = {a->head.w, a->head.h};
    const int64_t sb[2] = {b->head.w, b->head.h};
    int32_t other[4];
    texel_box(ga, zero, sa, box);
    texel_box(gb, zero, sb, other);
    for (uint32_t i = 0; i < 2u; i++) {
        box[i] = other[i] < box[i] ? other[i] : box[i];
        box[i + 2u] = other[i + 2u] > box[i + 2u] ? other[i + 2u] : box[i + 2u];
    }
}

// Whether `d` px at stored scale `scale` (16.16) is a whole number of stored pixels: within what the scale's rounding
// (under one unit) moves it.
static bool whole_texels(int64_t d, uint32_t scale) {
    const int64_t unit = US_RENDER_PX; // a stored pixel at scale one, in px times 2^16
    int64_t r = (d * (int64_t)scale) % unit;
    r = r < 0 ? r + unit : r;
    const int64_t slack = d < 0 ? -d : d;
    return r <= slack || unit - r <= slack;
}

// Whether two drawn pictures, placed as `pa` and `pb` say, lie on one lattice on the screen (render.md section 9): one
// stored scale (each level's written rounded from its exact scale: within one unit) and their anchors, each from the
// origin it is drawn with (a variant fixed to the canvas: from the canvas's corner), a whole number of stored pixels
// apart.
static bool one_lattice(const us_cache_pic_t *a, const place_t *pa, const us_cache_pic_t *b, const place_t *pb) {
    const int64_t ds = (int64_t)a->head.stored_scale - (int64_t)b->head.stored_scale;
    const int64_t da[2] = {(int64_t)a->head.anchor_x - (pa->canvas ? 0 : pa->origin[0]),
                           (int64_t)a->head.anchor_y - (pa->canvas ? 0 : pa->origin[1])};
    const int64_t db[2] = {(int64_t)b->head.anchor_x - (pb->canvas ? 0 : pb->origin[0]),
                           (int64_t)b->head.anchor_y - (pb->canvas ? 0 : pb->origin[1])};
    const uint32_t scale = b->head.stored_scale;
    return ds >= -1 && ds <= 1 && whole_texels(da[0] - db[0], scale) && whole_texels(da[1] - db[1], scale);
}

// Whether the cross-fade from `old` to `now` is drawn as a composite (render.md section 9): its pair in the unit's
// table (into *pair) of class G or C, the pictures as drawn into *now_v, *old_v; false for class X: a hard-light
// picture, a swaying one (each picture's rows skew by their own count and width: identical alpha no longer holds;
// logged), a pair the table lacks (logged), the listed approximation (ir.cost's GE remedy). Under a diffusion both
// pictures draw as their variants (render.md section 8.1: displacement commutes with the mix), which keep a class-G
// pair's identical alpha; with one variant missing (logged) the pair is drawn by approximation.
static bool composite_pair(const us_scene_t *s, const us_render_view_t *v, const place_t *now, const place_t *old,
                           us_unit_pair_t *pair, place_t *now_v, place_t *old_v) {
    if (now->blend == US_RENDER_HARD_LIGHT || now->level == 0u) {
        return false;
    }
    if (now->sway.amp != 0) {
        log_once("render: a swaying cross-fade drawn by approximation", now->asset);
        return false;
    }
    if (!us_scene_pair(s, old->asset, now->asset, pair)) {
        log_pair(old->asset, now->asset);
        return false;
    }
    *now_v = varied(s, v, now);
    *old_v = varied(s, v, old);
    if (now_v->canvas != old_v->canvas) {
        log_pair(old->asset, now->asset);
        return false;
    }
    return pair->method == METHOD_G || pair->method == METHOD_C;
}

// The cross-fade of an object from `old` to `now` (its picture; `old` placed at `now`'s opacity) at the new picture's
// weight `weight`: one composite layer when the unit's pair table classes the pair G or C and both pictures draw from
// one lattice (render.md section 9), *done then true; *done false when the caller draws class X (the listed
// approximation, a pair not foreseen or off one lattice, logged, or a hard-light picture, which the converter
// refuses in a fade). *done is true on a stall too (a picture not resident: nothing is drawn). Each picture's drawn
// level is reached directly: no level above it is read (ruling LR-83).
static us_err_t xfade(const us_scene_t *s, const us_render_view_t *v, us_render_plan_t *p, const place_t *now_in,
                      const place_t *old_in, uint32_t weight, bool *done) {
    *done = false;
    us_unit_pair_t pair;
    place_t now_v;
    place_t old_v;
    if (!composite_pair(s, v, now_in, old_in, &pair, &now_v, &old_v)) {
        return US_OK;
    }
    const place_t *now = &now_v;
    const place_t *old = &old_v;
    const uint32_t drawn = place_scale(v, now);
    us_cache_chain_t chain_o;
    us_cache_chain_t chain_n;
    uint32_t id_o = 0;
    uint32_t id_n = 0;
    uint32_t k_o = 0;
    uint32_t k_n = 0;
    us_err_t err = us_cache_chain(old->asset, &chain_o);
    err = err == US_OK ? us_cache_chain(now->asset, &chain_n) : err;
    err = err == US_OK ? level_of(old->asset, drawn, &id_o, &k_o) : err;
    err = err == US_OK ? level_of(now->asset, drawn, &id_n, &k_n) : err;
    const us_cache_pic_t *pic_o = NULL;
    const us_cache_pic_t *pic_n = NULL;
    err = err == US_OK ? us_cache_need(id_o, &pic_o) : err;
    err = err == US_OK ? us_cache_need(id_n, &pic_n) : err;
    if (err != US_OK || pic_o == NULL || pic_n == NULL) {
        p->missing = p->missing || err == US_OK;
        *done = true;
        return err;
    }
    if (!drawable(pic_o, US_RENDER_OVER, 0u) || !drawable(pic_n, US_RENDER_OVER, now->frame)) {
        return US_E_PACK_ASSET;
    }
    if (!one_lattice(pic_o, old, pic_n, now)) {
        log_pair(old->asset, now->asset);
        return US_OK;
    }
    // the pair's scale P is the smaller first level's (render.md section 9): the halvings to the level drawn are that
    // picture's
    const uint32_t halvings = chain_o.scale <= chain_n.scale ? k_o : k_n;
    int32_t box[4] = {0};
    us_render_geo_t geo_n;
    us_render_geo_t geo_o;
    place_geo(v, now, pic_n, &geo_n);
    place_geo(v, old, pic_o, &geo_o);
    if (pair.method == METHOD_C) {
        if (now->canvas) {
            union_box(pic_o, &geo_o, pic_n, &geo_n, box);
        } else {
            box_of(&pair, halvings, pic_n, &geo_n, box);
        }
    }
    us_render_layer_t *l = append(p, v, now, pic_n);
    l->kind = pair.method == METHOD_C && box[2] > box[0] && box[3] > box[1] ? US_RENDER_XFADE_C : US_RENDER_XFADE_G;
    l->other = pic_o;
    l->other_geo = geo_o;
    l->weight = weight;
    for (uint32_t i = 0; i < 4u; i++) {
        l->box[i] = box[i];
    }
    *done = true;
    return US_OK;
}

// Appends the layer of `pl` under mask `mask` (OBJ_MASK: a grey picture fixed to the canvas, seen through the camera;
// render.md section 5, ruling W4-R23). A hard-light picture is drawn as it is (the converter refuses a mask on it).
static us_err_t masked(us_render_plan_t *p, const us_render_view_t *v, const place_t *pl, uint32_t mask) {
    us_render_layer_t *l = NULL;
    us_err_t err = add_layer(p, v, pl, &l);
    if (err != US_OK || l == NULL || pl->blend == US_RENDER_HARD_LIGHT) {
        return err;
    }
    const us_cache_pic_t *m = NULL;
    const int64_t camera = v->camera[0].scale;
    err = us_render_need(mask, camera > (int64_t)UINT32_MAX ? UINT32_MAX : (uint32_t)camera, &m, &p->missing);
    if (err != US_OK || m == NULL) {
        return err;
    }
    if (m->head.format != US_RENDER_FORMAT_I8) {
        return US_E_PACK_ASSET;
    }
    l->kind = US_RENDER_MASKED;
    l->other = m;
    const int32_t crop[2] = {m->head.crop_x, m->head.crop_y};
    const int32_t anchor[2] = {m->head.anchor_x, m->head.anchor_y};
    l->other_geo = (us_render_geo_t){0};
    for (uint32_t i = 0; i < 2u; i++) {
        l->other_geo.ax[i] = us_render_axis(crop[i], anchor[i], 0, m->head.stored_scale, &v->camera[i]);
    }
    return US_OK;
}

// Appends an object's layers: its picture, as the composite its cross-fade's class or its mask makes it, or as class
// X, the picture a cross-fade fades from drawn over it at the share left, or under it in the pair's other order
// (render.md section 9). A masked object that cross-fades draws both pictures masked, class X.
static us_err_t object_layers(const us_scene_t *s, const us_render_view_t *v, us_render_plan_t *p, const entry_t *e) {
    if (e->kind == ENTRY_FX) {
        return us_render_effect_layer(s, v, p, e->idx);
    }
    us_scene_obj_view_t o;
    us_scene_obj_view(s, e->idx, &o);
    // its sway (SWAY's doc): the period and row size are the object's, the phase and amplitude the picture's
    if (e->kind == ENTRY_OUT) {
        place_t out = object(o.out_asset, o.out_x, o.out_y, o.out_scale, o.out_origin_x, o.out_origin_y, o.out_opacity,
                             o.out_blend);
        out.angle = o.out_angle;
        out.sway = sway_of(&o, o.out_sway_phase, o.out_sway_amp);
        const place_t shown = varied(s, v, &out);
        return add(p, v, &shown);
    }
    place_t now = object(o.asset, o.x, o.y, o.scale, o.origin_x, o.origin_y, o.opacity, o.blend);
    now.frame = o.frame;
    now.angle = o.angle;
    now.sway = sway_of(&o, o.sway_phase, o.sway_amp);
    now.scroll = o.scroll;
    const bool fading = o.xfade_asset != 0u;
    const uint32_t left = (uint32_t)(((uint64_t)o.opacity * (US_SCENE_ONE - o.xfade_progress)) >> 16u);
    place_t old = object(o.xfade_asset, o.x, o.y, o.scale, o.xfade_origin_x, o.xfade_origin_y, o.opacity, o.blend);
    old.angle = o.angle;
    old.sway = sway_of(&o, o.sway_phase, o.sway_amp);
    old.scroll = o.scroll;
    if (fading && o.mask == 0u) {
        // the new picture's weight in 1/256: A-2 section 3.4's 256 - r, the progress rounded up
        const uint32_t weight = (o.xfade_progress + 255u) >> 8u;
        bool done = false;
        const us_err_t err = xfade(s, v, p, &now, &old, weight, &done);
        if (err != US_OK || done) {
            return err;
        }
    }
    // class X: the old picture over the new one at the share left, or, for a pair the converter gave the other order
    // (method 3: the new picture covers more beyond the old one than the old does beyond it), the new one over the old
    // at its share
    us_unit_pair_t pair;
    const bool new_over = fading && us_scene_pair(s, o.xfade_asset, o.asset, &pair) && pair.method == METHOD_X_NEW;
    if (new_over) {
        now.level = (uint32_t)(((uint64_t)o.opacity * o.xfade_progress) >> 16u);
    } else {
        old.level = left;
    }
    now = varied(s, v, &now);
    old = varied(s, v, &old);
    const place_t *under = new_over ? &old : &now;
    const place_t *over = new_over ? &now : &old;
    us_err_t err = o.mask != 0u ? masked(p, v, under, o.mask) : add(p, v, under);
    if (err != US_OK || !fading) {
        return err;
    }
    return o.mask != 0u ? masked(p, v, over, o.mask) : add(p, v, over);
}

static bool before(const entry_t *a, const entry_t *b) {
    if (a->key != b->key) {
        return a->key < b->key;
    }
    return a->kind != b->kind ? a->kind < b->kind : a->idx < b->idx;
}

// The objects' draw entries of the frame and fx's two (main thread only; too large for a stack frame, C-VLA-1).
static entry_t s_entries[2u * US_LIMIT_OBJECTS + 2u];

static us_err_t objects(const us_scene_t *s, const us_render_view_t *v, us_render_plan_t *p) {
    entry_t *e = s_entries;
    uint32_t n = 0;
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        us_scene_obj_view_t o;
        us_scene_obj_view(s, i, &o);
        if (o.out_asset != 0u) {
            e[n++] = (entry_t){.key = o.out_key, .kind = ENTRY_OUT, .idx = i};
        }
        if (o.asset != 0u) {
            e[n++] = (entry_t){.key = o.key, .kind = ENTRY_OBJ, .idx = i};
        }
    }
    for (uint32_t t = US_TARGET_PARTICLES; t <= (uint32_t)US_TARGET_RAIN; t++) {
        bool shown = false;
        const uint32_t *prm = NULL;
        (void)us_scene_effect_view(s, t, &shown, &prm);
        if (shown) {
            e[n++] = (entry_t){
                .key = prm[t == US_TARGET_PARTICLES ? FX_LIGHTS_KEY : FX_RAIN_KEY], .kind = ENTRY_FX, .idx = t};
        }
    }
    for (uint32_t i = 1; i < n; i++) { // insertion sort: at most 128 entries, nearly in order
        const entry_t x = e[i];
        uint32_t j = i;
        for (; j > 0 && before(&x, &e[j - 1u]); j--) {
            e[j] = e[j - 1u];
        }
        e[j] = x;
    }
    for (uint32_t i = 0; i < n; i++) {
        const us_err_t err = object_layers(s, v, p, &e[i]);
        if (err != US_OK) {
            return err;
        }
    }
    return US_OK;
}

us_err_t us_render_plan(const us_scene_t *s, const us_render_view_t *v, us_render_plan_t *p) {
    p->count = 0;
    p->missing = false;
    us_err_t err = backgrounds(s, v, p);
    if (err == US_OK) {
        err = objects(s, v, p);
    }
    if (err == US_OK) {
        us_render_cull(p);
    }
    return err;
}
