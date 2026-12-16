# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the runtime's emission per frame, read from our own engine code (gpu.c, gpu_psp.c, render.c,
# render_plan.c, render_draw.c, render_cover.c, fx.c, fx_blur.c, fx_warp.c, fx_lights.c, fx_rain.c; cited per term),
# the bytes per GE call (`psp.listbytes`), rulings LR-39, LR-40, LR-41, LR-54.
"""The per-frame display-list check (rulings LR-39, LR-54): every frame of every path the cost pass meets (`ir.cost`'s
op-ordered stacks over the whole-game replay) priced in the display-list bytes the runtime's frame writes at most, plus
the text it may draw beside it (`psp.textlist`'s pages), against one display list
(`runtime.gpu.params.display_list_bytes`); and the list-memory spans it takes against gpu's 64. A frame over either
stops the runtime on an assert (gpu_psp.c's room check), so a frame over fails the build.

`Listed` is the cost pass's replay observer that also prices each frame's list (`render`), keeping per unit the most
bytes and spans of a frame with the message window shown and of any frame (`Unit`). `check` adds per unit the text:
with the window shown its largest window page; on any frame the lists ui draws over the scene, its largest choice's
option lines and its MENU screen's buttons, each as many as a ui list shows at once (`uitext.list_rows`, ui_list.c:
the rest scroll), a notice's interface text and the mark of the mode that runs (ui.c mode_prims).

Render's bytes of a frame, each term an upper bound of what the runtime writes:
- every frame: the list's start with the base state (eleven states off and the scissor's), texturing turned on, the
  finish (gpu.c set_base_state, us_gpu_frame_begin/end), and the clear (render.c: drawn unless opaque tiles cover every
  culling cell, which this bound does not prove);
- a picture drawn (a layer, either side of a class-X fade, diffusion option A's variant; per object at most one
  outgoing picture and for the background one it fades from, as the scene holds them): its modulation and blend on
  and off, a T8 palette's first load (list memory and `CLUT`; charged to every draw, which bounds the palette cache's
  misses), per tile in view a bind and its pieces: one piece an unrotated, unswaying tile, its strips of
  `runtime.render.params.strip_px` sub-pixel sprites in one call; a rotated tile a fan of eight vertices, every tile of
  its variant that can meet the screen; a swaying tile a sub-pixel sprite per run of screen rows its skew moves alike,
  at most one per sway row on screen (`SWAY`'s unit at the draw scale) plus one, sixteen a draw (render_draw.c, gpu.c
  us_gpu_sprites_fine: ruling LR-67; hard light's pieces each their own draw). Tiles in view: the drawn
  variant's (`ir.scale.level` of its chain; tiles as 8888, the larger count) that the screen box of the picture at its
  larger draw scale can meet;
- hard light: per piece both passes' binds, blends and modulations (fx.c us_fx_hard_light);
- a cross-fade by its pair's class before the remedies, class X when its picture sways (X two pictures; G two tile
  passes, C eight of the outgoing picture's and three of the incoming's with the coverage band's two bands:
  render_cover.c), a moving masked sprite's
  coverage composite (two bands, the picture's tiles and pieces twice more, the mask's tiles twice: render_cover.c);
- the passes: the snapshot's copy, a transition's composite (the costliest kind: a mosaic's five bands), a rule's
  alpha pass with its mask over the screen, the colour filter by kind (luminance and a partial negative: the colour
  tables and the in-place tiles), the magnifier, the blur (its costliest width), the warp (its cells at the smallest
  cell over the screen in five bands), the lights (their palette, a slot per band a drawn light's copy spans, at most
  four, and the band passes per weight) and the rain (a fill per streak, per run of mask rows when masked)."""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction

from ..gen import formats as gf
from ..gen import ops as g
from ..gen import params
from ..gen import vram as gv
from ..ir import cost as ic
from ..ir import cull
from ..ir import draws as dr
from ..ir import model as ir
from ..ir.residency import SOURCE_OF_CANVAS, Frames, Pins, Sizes, State
from ..ir.scale import level
from ..ir.target import Costs
from . import listbytes as lb
from . import textlist, uitext

SCREEN = (gv.SCREEN[0], gv.SCREEN[1])
STRIP = params.RUNTIME_RENDER_PARAMS_STRIP_PX
PAYLOAD = gf.META_TILE_8888_PAYLOAD_PX  # a picture tile's texels across (8888: more tiles than T8's)
MASK_PAYLOAD = gf.META_TILE_T8_PAYLOAD_PX  # a mask's (I8) tile
SPANS = 64  # the list-memory spans one list may hand out (gpu.c LIST_SPANS)
BASE_STATES = 11  # us_gpu_port_cap_t's twelve states but the scissor, turned off at every list's start (gpu.c)

BIND = lb.TEX + lb.TEX_FLUSH  # a texture in RAM or a render target (gpu.c us_gpu_tex_bind)
BIND_COPY = lb.TEX_SYNC + BIND  # a copy's texture: the transfers waited for first
BLEND_ON, BLEND_OFF = lb.BLEND + lb.SET, lb.SET
PALETTE = lb.list_memory(256 * 4) + lb.CLUT  # a T8 picture's palette loaded (render_draw.c)
FRAME = lb.LIST_START + BASE_STATES * lb.SET + lb.SET_SCISSOR + lb.SET + lb.FINISH + lb.CLEAR
LAYER = 2 * lb.MODULATE + BLEND_ON + BLEND_OFF  # a picture drawn (render_draw.c draw_layer)
HARD = lb.SET + lb.MODULATE  # hard light's base state after its pieces
HARD_PIECE = 2 * lb.MODULATE + 2 * BIND + 2 * BLEND_ON + lb.SET  # its two passes per piece, besides the pieces
FADE_G = 116  # class G's state around its two tile passes (render_cover.c; its third pass's before lane HITCHGE)
FADE_C = 152 + 5 * lb.SCISSOR + lb.TARGET  # class C's, with the rectangles around the box and the box (render_cover.c)
FADE_C_BAND = 268 + lb.JUMP + lb.DRAW  # a coverage band's passes and its box sprites' call (render_cover.c)
MASKED_ONCE = lb.list_memory(256 * 4)  # the masks' grey palette, once per list (render_cover.c)
MASKED_BAND = 468 + 2 * lb.CLUT + 2 * lb.SCISSOR  # a masked composite's band: T8 palettes, a rotated picture's scissors
BANDS = 2  # the coverage band's bands over the screen (render_cover.c: 136 rows each)
FAN = lb.fan(8)  # a rotated tile cut to the screen: a fan of at most eight vertices (gpu.c us_gpu_quad4)
SWAY_RUN = 16  # a swaying tile's row strips a draw (render_draw.c SWAY_RUN: gpu_port.h US_GPU_PORT_SPRITES_MAX)
PASSES = {
    "copy": lb.COPY,  # the snapshot (render.c)
    "composite": 5 * 684,  # a transition's composite, the costliest kind: the mosaic's five bands (fx.c page_flip)
    # the rule's ramp, the alpha alias and its mask's tiles over the screen in the alias's strips (render.c, fx.c)
    "rule": lb.list_memory(512)
    + lb.CLUT
    + lb.ALIAS16
    + lb.TARGET
    + 9 * (BIND + lb.JUMP + lb.DRAW)
    + 54 * lb.SPRITE_FINE,
    "magnify": lb.COPY + BIND_COPY + BLEND_ON + lb.SPRITE_FINE + lb.JUMP + lb.DRAW + lb.SET,  # fx.c
    "blur narrow": 4 * (248 + 360 * 4),  # four bands at the narrow path's widest (w = 7: fx_blur.c)
    "blur wide": 4 * (248 + 360 * 4),  # the wide path is cheaper at every width (fx_blur.c): the narrow bound
    "warp": 5 * (lb.COPY + BIND_COPY + lb.JUMP + lb.DRAW) + 61 * 35 * lb.SPRITE + lb.SET,  # 8 px cells (fx_warp.c)
    "window": 0,  # the window band draws no panel: its text is the page's (render.c, text_draw.c)
    "clear": 0,  # in FRAME
}
FILTER_FILL = BLEND_ON + lb.FILL + lb.SET + 2 * lb.SET  # a blended or added fill (fx.c)
FILTER_TABLES = lb.list_memory(3 * 256 * 4) + 75 * 256  # the colour tables and branch A's in-place tiles (fx.c)
LIGHTS = lb.list_memory(256 * 4) + lb.CLUT + lb.JUMP + lb.SET + 4 * 572  # palette, batch, four bands (fx_lights.c)
LIGHT_SLOTS = 4  # a drawn light's copy spans at most four bands (fx_lights.c)
LIGHT_SLOTS_MAX = 4096  # the slots gpu batches at most (fx.h)
LIGHT_WEIGHTS = 512  # distinct weights: at most 128 per band, four bands
RAIN = BLEND_ON + lb.SET + 2 * lb.SET  # the rain's state around its fills (fx_rain.c)
RAIN_RUNS = -(-SCREEN[1] // 2)  # a masked streak's fills: at most a run per two rows
TEXT_RUN = BLEND_ON + lb.SET + 2 * lb.SET + lb.FILL  # a ui line's fill around its text (ui_draw.c)


def _up(a: Fraction | int) -> int:
    return -(-a.numerator // a.denominator) if isinstance(a, Fraction) else a


@dataclass(frozen=True)
class Box:
    """A picture as a frame draws it: its screen box (px, clipped), a tile's payload on the screen (px) and its drawn
    variant's tiles across and down."""

    w: int
    h: int
    tile: Fraction
    cols: int
    rows: int

    def tiles(self) -> tuple[int, int]:
        """The tiles across and down the box can meet."""
        return min(self.cols, _up(self.w / self.tile) + 1), min(self.rows, _up(self.h / self.tile) + 1)


def piece(width: int | Fraction) -> int:
    """One piece of `width` screen px: its strips' sub-pixel sprites, sixteen a call (gpu.c us_gpu_sprite_fine)."""
    strips = _up(Fraction(16 * width + 1, 16 * STRIP))
    return _up(Fraction(strips, 16)) * (lb.JUMP + lb.DRAW) + strips * lb.SPRITE_FINE


def tiles(b: Box, sway: Fraction | None = None, turned: bool = False, batched: bool = True) -> tuple[int, int]:
    """The tile passes of a picture: its bytes (per tile a bind and its pieces, see the module text) and its pieces;
    `sway` the screen px of one sway row (a swaying picture: its row strips gathered per tile, `SWAY_RUN` sprites a
    draw, unless not `batched`: hard light's pieces, each its own draw), `turned` a rotated one."""
    if turned:  # the tiles whose rotated square meets the screen, each a bind and a fan (render_draw.c)
        n = min(b.cols * b.rows, turned_tiles(b.tile))
        return n * (BIND + FAN), n
    tx, ty = b.tiles()
    if sway is None:  # a row of tiles: its strips across the box, a strip more per tile edge
        strips = ty * (_up(Fraction(b.w, STRIP)) + tx)
        return tx * ty * (BIND + lb.JUMP + lb.DRAW) + strips * lb.SPRITE_FINE, tx * ty
    rows = b.tile if b.tile < b.h else Fraction(b.h)
    runs = min(_up(rows), _up(rows / sway) + 1)
    if batched:  # render_draw.c draw_tile, gpu.c us_gpu_sprites_fine (ruling LR-67)
        per = BIND + _up(Fraction(runs, SWAY_RUN)) * (lb.JUMP + lb.DRAW) + runs * lb.SPRITE_FINE
    else:
        per = BIND + runs * piece(b.tile if b.tile < b.w else b.w)
    return b.cols * ty * per, b.cols * ty * runs


def turned_tiles(tile: Fraction) -> int:
    """The tiles of side `tile` (screen px) of a rotated picture that can meet the screen: their centres lie on a
    square lattice of that pitch within the screen grown by half a tile's diagonal, a convex region, which holds at most
    its area plus half its perimeter plus one lattice points (in the lattice's units; Bokowski, Hadwiger and Wills)."""
    r = float(tile) * math.sqrt(2) / 2
    w, h = SCREEN
    area = w * h + 2 * r * (w + h) + math.pi * r * r
    perimeter = 2 * (w + h) + 2 * math.pi * r
    return math.ceil(area / float(tile) ** 2 + perimeter / (2 * float(tile)) + 1)


def pieces(b: Box) -> int:
    """An unrotated picture's pieces in view without their binds."""
    got, n = tiles(b)
    return got - n * BIND


@dataclass
class Unit:
    """A unit's frames as the list check keeps them: per kind (`window`: the message window shown, `any`) the most
    render bytes and spans and a site that draws it (source offset)."""

    window: tuple[int, int, int] = (0, 0, -1)
    any: tuple[int, int, int] = (0, 0, -1)


Key = tuple[State, ic.Fx, str, tuple[tuple[str, float], ...]]  # `ir.cost`'s frame: scene, effects, unit, extra passes


@dataclass(frozen=True)
class Seen:
    """A stack's first frame as the observer met it: its key, its geometry, the swaying objects (object, sway row in
    canvas px) and the running lights' birth interval (ms; None: none)."""

    key: Key
    geo: tuple[dr.State | None, cull.Pose | None]
    sways: tuple[tuple[int, int], ...]
    interval: int | None


class Listed(ic.Cost):
    """The cost pass's observer (`ir.cost.Cost`, its arguments) that also prices every frame's display list (see the
    module text) into `lists` and keeps each stack's first frame (`seen`, the placements `cost.json` reports); its
    state carries beside the cost's the objects that sway (object, sway row in canvas px) and the lights' interval."""

    def __init__(
        self,
        units: Mapping[str, ir.Unit],
        pins: Pins,
        sized: tuple[Frames, Sizes],
        warp: frozenset[tuple[str, int]],
        costs: Costs,
        culling: tuple[dr.Draws, cull.Culler] | None = None,
    ) -> None:
        super().__init__(units, pins, sized, warp, costs, culling)
        self.lists: dict[str, Unit] = {}
        self.seen: dict[ic.Stack, Seen] = {}
        self._sways: dict[int, int] = {}
        self._interval: int | None = None
        self._memo: dict[tuple[Hashable, ...], tuple[int, int]] = {}

    def start(self) -> Hashable:
        return (super().start(), (), None)

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        assert isinstance(state, tuple)
        base, sways, interval = state
        self._sways, self._interval = dict(sways), interval
        new = super().after(base, unit, index)
        if index < 0:
            return (new, sways, interval)
        it = self.units[unit].body[index]
        for o in it.ops() if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else []:
            if o.name == "SWAY" and isinstance(k := ic._int(o, "obj"), int) and k < g.LIMITS["objects"]:
                self._sways[k] = ic._int(o, "unit")
            elif o.name == "PARTICLES":
                self._interval = ic._int(o, "interval")
        assert isinstance(new, tuple)
        pose = new[3]
        assert isinstance(pose, cull.Pose)
        # a sway ends where the culling's pose stops following it (a set-up anew, a free, a clear)
        kept = tuple(sorted((k, u) for k, u in self._sways.items() if self.culling is None or k in pose.wobble))
        return (new, kept, self._interval)

    def _frame(self, site: ic.Site, key: Key, geo: tuple[dr.State | None, cull.Pose | None]) -> None:
        super()._frame(site, key, geo)
        pose = geo[1] if geo[1] is not None else cull.Pose()
        st = self._stacks[key]
        objs = {x.obj for x in st.layers} | {f.obj for f in st.fades}
        sways = tuple(sorted((k, u) for k, u in self._sways.items() if k in objs))
        if st not in self.seen:
            self.seen[st] = Seen(key, geo, sways, self._interval if st.lights else None)
        memo = (key, sways, pose.turned & objs)
        got = self._memo.get(memo)
        if got is None:
            got = self._memo[memo] = self.render(key, st, dict(sways), pose.turned)
        u = self.lists.setdefault(site[0], Unit())
        row = (got[0], got[1], site[1])
        if key[1].window[0] and row[:2] > u.window[:2]:
            u.window = row
        if row[:2] > u.any[:2]:
            u.any = row

    # ---- the model --------------------------------------------------------------------------------------------------

    def box(self, picture: str, scale: Fraction) -> Box:
        """A picture at a draw scale (see the module text); one the pass cannot size at the screen."""
        f = self.frames.get(picture)
        if f is None:
            return Box(SCREEN[0], SCREEN[1], Fraction(PAYLOAD, 2), 1 << 16, 1 << 16)
        chain = self.sizes.chain(picture)
        v = chain[level(chain, scale)]
        k, kv = SOURCE_OF_CANVAS * scale, SOURCE_OF_CANVAS * v
        w, h = _up(f.width * k), _up(f.height * k)
        return Box(
            min(w, SCREEN[0]), min(h, SCREEN[1]), PAYLOAD * scale / v, _up(f.width * kv / PAYLOAD),
            _up(f.height * kv / PAYLOAD),
        )  # fmt: skip

    def scales(self, s: State) -> dict[tuple[int | None, str], Fraction]:
        """The draw scale of each picture a state draws, by (object or None, picture), as `ir.cost` prices it."""
        out: dict[tuple[int | None, str], Fraction] = {}
        if s.bg is not None:
            out[(None, s.bg)] = self.pins.span(s)[1]
        out.update({(None, p): v for p, v in s.bg_old})
        for o in s.objects:
            out.update({(o.obj, p): v for p, v in o.old})
            if o.picture is not None:
                out[(o.obj, o.picture)] = self.pins.span(s, o)[1]
        return out

    def render(self, key: Key, st: ic.Stack, sways: Mapping[int, int], turned: frozenset[int]) -> tuple[int, int]:
        """A frame's render bytes and list-memory spans (see the module text)."""
        s, fx, unit, _ = key
        scale = self.scales(s)
        total, spans = FRAME, 0

        def drawn(obj: int | None, picture: str) -> tuple[Box, Fraction | None, bool]:
            v = scale.get((obj, picture), Fraction(1))
            row = None if obj is None or obj not in sways else Fraction(sways[obj]) * v
            return self.box(picture, v), row, obj is not None and obj in turned

        # the scene draws per object its picture and at most one outgoing layer (scene.h us_scene_out_t, ADR-0043), and
        # the background its picture and the one a change fades from (scene.h's background layer): of the pictures
        # `ir.cost` keeps drawing until a wait (its working set's bound), the costliest outgoing one per object and
        # previous background
        kept: dict[tuple[str, int | None] | int, tuple[int, int]] = {}
        for i, x in enumerate(st.layers):
            b, row, rot = drawn(x.obj, x.picture)
            got, n = tiles(b, row, rot, batched=x.draws != 2)
            # hard light: both passes per piece, no palette (fx.c us_fx_hard_light)
            cost = (HARD + n * HARD_PIECE + 2 * got, 0) if x.draws == 2 else (LAYER + PALETTE + got, 1)
            slot: tuple[str, int | None] | int = ("old", x.obj) if not x.followed else i
            kept[slot] = max(kept.get(slot, (0, 0)), cost)
        total += sum(n for n, _ in kept.values())
        spans += sum(k for _, k in kept.values())
        pairs = self.pairs.get(unit, {})
        for f in st.fades:
            old, new = drawn(f.obj, f.old), drawn(f.obj, f.new)
            p = pairs.get((f.old, f.new))
            # a swaying picture's cross-fade draws as class X whatever its pair (render_plan.c composite_pair)
            method = p.method if p is not None and new[1] is None else ic.X
            t_old, t_new = tiles(*old)[0], tiles(*new)[0]
            if method == ic.G:
                total += FADE_G + t_old + t_new + 2 * PALETTE
            elif method == ic.C:
                band = FADE_C_BAND + lb.SPRITE * _up(Fraction(SCREEN[0], STRIP))
                total += FADE_C + 8 * t_old + 3 * t_new + BANDS * band + 2 * PALETTE + 9 * lb.CLUT
            else:
                total += 2 * (LAYER + PALETTE) + t_old + t_new
            spans += 2
        if st.masked:
            total += MASKED_ONCE
            spans += 1
        for picture, obj, _, _ in st.masked:
            b, _, _ = drawn(obj, picture)
            mask = Box(b.w, b.h, Fraction(MASK_PAYLOAD, 2), 1 << 16, 1 << 16)
            total += LAYER + BANDS * (MASKED_BAND + 2 * tiles(b)[0] + 2 * pieces(b) + 2 * tiles(mask)[0])
        for name, _ in st.passes:
            total += PASSES.get(name, 0)
            spans += name == "rule"
        if fx.filter is not None:
            heavy = fx.filter in (g.Filter.LUMA, g.Filter.NEGATIVE)
            total += FILTER_TABLES if heavy else FILTER_FILL
            spans += heavy
        if st.lights:
            slots = min(LIGHT_SLOTS_MAX, LIGHT_SLOTS * _up(Fraction(st.lights) * Fraction(self.costs.lights_drawn)))
            total += LIGHTS + slots * lb.SPRITE + 2 * (lb.MODULATE + lb.DRAW) * min(slots, LIGHT_WEIGHTS)
            spans += 1
        if st.streaks:
            masked = s.rain is not None and bool(s.rain[0])  # the rain's mask (`ir.residency.State.rain`)
            fills = min(st.streaks, params.RUNTIME_FX_PARAMS_RAIN_STREAKS_MAX) * (RAIN_RUNS if masked else 1)
            total += RAIN + fills * lb.FILL
        return total, spans


@dataclass(frozen=True)
class Checked:
    """The check's result: the most bytes and spans of a frame with its text, and the units whose worst frame is over
    (unit, site, bytes, spans)."""

    most: int
    spans: int
    over: tuple[tuple[str, int, int, int], ...]


Lists = Mapping[str, tuple[int, int]]  # per unit the choice's option lines and MENU's buttons shown (`list_lines`)


def ui_text(unit: str, pages: textlist.Pages, lists: Lists) -> tuple[int, int]:
    """What ui may draw over any frame of `unit`, and its spans: its lists (`lists[unit]`: the choice's option lines,
    each its largest option page, and MENU's buttons, each the largest interface text), a notice's interface text and
    the mode mark's (auto or skip), each line or button a ui fill around its text (ui_choice.c, ui_draw.c, ui.c)."""
    options, buttons = lists.get(unit, (0, 0))
    option = pages.units.get(unit, {}).get("choice", 0)
    return (
        options * (option + TEXT_RUN) + (buttons + 2) * (pages.interface + TEXT_RUN),
        options + buttons + 2,
    )


def text(unit: str, pages: textlist.Pages, lists: Lists) -> tuple[int, int]:
    """The text a frame of `unit` with the window shown may draw beside render's, and its spans: the largest window
    page and what ui may draw over it (`ui_text`)."""
    styles = pages.units.get(unit, {})
    window = max((n for st, n in styles.items() if st in ("adv", "nvl")), default=0)
    words, spans = ui_text(unit, pages, lists)
    return window + words, int(window > 0) + spans


Row = tuple[int, int, int]  # render's bytes, spans and a site's source offset (`Unit`)


def check(frames: Mapping[str, tuple[Row, Row]], pages: textlist.Pages, lists: Lists) -> Checked:
    """Every unit's worst frames (`Unit`'s window and any, by unit) with their text (see the module text) against one
    display list and gpu's spans."""
    most = spans = 0
    over: list[tuple[str, int, int, int]] = []
    for unit, (window, any_) in sorted(frames.items()):
        words, wspans = text(unit, pages, lists)
        ui, uspans = ui_text(unit, pages, lists)  # ui's lists and a notice may show over any frame
        rows = [(window[0] + words, window[1] + wspans, window[2]), (any_[0] + ui, any_[1] + uspans, any_[2])]
        for n, k, src in rows:
            most, spans = max(most, n), max(spans, k)
            if n > lb.LIST or k > SPANS:
                over.append((unit, src, n, k))
                break
    return Checked(most, spans, tuple(over))


def failures(c: Checked, name: str = "unit") -> list[str]:
    """A failure line per unit whose worst frame is over (the unit by the FNV-1a 64 of its name)."""
    from ..common import fnv1a64

    return [
        f"display list: {name} {fnv1a64(u.encode()):016x} site {src:#x}: a frame takes {n} bytes and {k} list-memory "
        f"spans, above one display list of {lb.LIST} bytes (runtime.gpu.params.display_list_bytes) or {SPANS} spans "
        f"(rulings LR-39, LR-54)"
        for u, src, n, k in c.over
    ]


def list_lines(units: Iterable[ir.Unit]) -> dict[str, tuple[int, int]]:
    """Per unit the most option lines one of its `CHOICE`s shows and the most buttons its `MENU` screen shows: a ui
    list shows at most `uitext.list_rows()` and scrolls the rest (ui_list.c us_ui_list_shown); a menu's buttons are its
    definition's, which a ui list bounds (ui_choice.c us_ui_script_prims)."""
    rows = uitext.list_rows()
    out: dict[str, tuple[int, int]] = {}
    for u in units:
        options = max((ic._int(o, "count") for o in u.ops() if o.name == "CHOICE"), default=0)
        buttons = rows if any(o.name == "MENU" for o in u.ops()) else 0
        if options or buttons:
            out[u.name] = (min(options, rows), buttons)
    return out
