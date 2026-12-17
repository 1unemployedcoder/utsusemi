# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: ui.md section 2 (the menus' art), the owner's decisions of 2026-12-12 (ruling LR-261: the title's
# extra chapter with our English label, the START menu's quick save, quick load and last choice added); FreeType's
# documented interface (the pinned freetype-py wheel).
"""Buttons the copy does not have, made in the style of the ones it has (ruling LR-261): our label drawn on the plate
the copy's sibling buttons share.

- `plate`: the button with no label: per pixel the median over the siblings (buttons of one size and one look, each with
  its own label), so a pixel any label covers in fewer than half of them takes the plate's own value; nobody views a
  picture, the measure is the pixels'.
- `ink`: the labels' look, measured on the siblings against that plate: their text colour (the median of the pixels
  that differ most from the plate: by CORE_FROM, or by three quarters of the labels' usual contrast where it is less)
  and the colour of the edge around it (the median of the pixels next to those that differ less), and the height of
  their letters (the median of each sibling's rows of difference).
- `relabel`: a label of a picture (its box) replaced by ours in its own ink (ruling LR-330: the JP copy's art,
  English where it carries Japanese): the label lifted out (`unlabelled`), its ink measured against what is left.
- `button`: our label on the plate: rendered by FreeType from the pinned latin face at the pixel size whose capitals
  are that height (the face's own metrics), centred as the siblings' labels are on average (from their common left edge
  where they are flush left and the caller asks: the JP copy's buttons), its coverage in the text
  colour over a one-pixel edge in the edge colour, all in straight RGBA of the plate's size."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import freetype  # type: ignore[import-untyped]
import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..ir.target import Face
from . import target as tg

Bytes = npt.NDArray[np.uint8]
INK_FROM = 48  # a pixel is a label's where its colour differs from the plate's by more than this (0..255, any channel)
ALIGN_PX = 8  # labels are flush left where their left edges lie within this and their centres do not, px
CORE_FROM = 128  # and its letters' core where by more than this


class UiLabelError(ConverterError):
    """Siblings too few or unlike to give a plate, or a label that does not fit it."""


@dataclass(frozen=True)
class Ink:
    """The siblings' labels: text colour, edge colour (straight RGBA), letter height and centre (px of the plate), and
    their common left edge where they share one (labels flush left: `ALIGN_PX`), else None."""

    colour: tuple[int, int, int, int]
    edge: tuple[int, int, int, int]
    height: int
    centre: tuple[float, float]
    left: float | None = None


def plate(siblings: Sequence[Bytes]) -> Bytes:
    """The siblings' common plate (see the module text), straight RGBA."""
    if len(siblings) < 3 or len({s.shape for s in siblings}) != 1:
        raise UiLabelError(f"{len(siblings)} siblings of {len({s.shape for s in siblings})} sizes: no plate")
    return np.median(np.stack(siblings).astype(np.float64), axis=0).round().astype(np.uint8)


def _diff(s: Bytes, p: Bytes) -> npt.NDArray[np.float64]:
    a = s.astype(np.float64)
    b = p.astype(np.float64)
    return np.abs(a - b).max(axis=2)


def ink(siblings: Sequence[Bytes], p: Bytes, flush: bool = False) -> Ink:
    """The siblings' labels against plate `p` (see the module text); with `flush` their common left edge where they
    are flush left (the JP copy's buttons: ruling LR-330; the EN copy's labels are centred as ever: ruling LR-336)."""
    cores, edges, heights, centres, lefts = [], [], [], [], []
    diffs = [_diff(s, p) for s in siblings]
    # the letters' core: CORE_FROM, or three quarters of the labels' usual contrast where they stand out less (a pressed
    # button's labels a shade off its plate)
    core_from = min(CORE_FROM, 3 * float(np.median([d.max() for d in diffs])) / 4)
    for s, d in zip(siblings, diffs, strict=True):
        core = d > core_from
        label = d > min(INK_FROM, core_from / 2)
        if not core.any():
            continue
        grown = np.zeros_like(core)
        grown[1:, :] |= core[:-1, :]
        grown[:-1, :] |= core[1:, :]
        grown[:, 1:] |= core[:, :-1]
        grown[:, :-1] |= core[:, 1:]
        cores.append(s[core])
        edge = label & grown & ~core
        if edge.any():
            edges.append(s[edge])
        rows = np.nonzero(label.any(axis=1))[0]
        cols = np.nonzero(label.any(axis=0))[0]
        heights.append(int(rows[-1] - rows[0] + 1))
        centres.append(((cols[0] + cols[-1] + 1) / 2, (rows[0] + rows[-1] + 1) / 2))
        lefts.append(float(cols[0]))
    if not cores:
        raise UiLabelError("no sibling holds a label the plate does not")
    colour = tuple(int(v) for v in np.median(np.concatenate(cores), axis=0))
    edge_c = tuple(int(v) for v in np.median(np.concatenate(edges), axis=0)) if edges else colour
    return Ink(
        (colour[0], colour[1], colour[2], 255),
        (edge_c[0], edge_c[1], edge_c[2], 255),
        int(np.median(heights)),
        (float(np.median([c[0] for c in centres])), float(np.median([c[1] for c in centres]))),
        float(np.median(lefts)) if flush and _flush_left(lefts, [c[0] for c in centres]) else None,
    )


def _flush_left(lefts: Sequence[float], centres: Sequence[float]) -> bool:
    """Labels flush left: their left edges within ALIGN_PX of each other, their centres not."""
    return len(lefts) > 1 and max(lefts) - min(lefts) <= ALIGN_PX < max(centres) - min(centres)


def _coverage(text: str, px: int, path: Path) -> Bytes:
    """`text` rendered at `px` pixels a line: its coverage (rows, cols), the pen from 0, the baseline at the ascent."""
    face = freetype.Face(str(path))
    face.set_pixel_sizes(0, px)
    ascent = -(-face.size.ascender // 64)
    descent = -face.size.descender // 64 + 1
    pen = 0
    glyphs = []
    for ch in text:
        face.load_char(ch, tg.LOAD_FLAGS | freetype.FT_LOAD_RENDER)
        g = face.glyph
        bm = g.bitmap
        rows, width, pitch = int(bm.rows), int(bm.width), int(bm.pitch)
        cov = np.array(bm.buffer, np.uint8).reshape(rows, pitch)[:, :width] if rows and width else np.zeros((0, 0))
        glyphs.append((pen // 64 + int(g.bitmap_left), ascent - int(g.bitmap_top), cov))
        pen += int(g.advance.x)
    width = max([pen // 64] + [x + c.shape[1] for x, _, c in glyphs]) + 1
    out = np.zeros((ascent + descent, width), np.float64)
    for x, y, c in glyphs:
        if c.size:
            out[y : y + c.shape[0], x : x + c.shape[1]] = np.maximum(out[y : y + c.shape[0], x : x + c.shape[1]], c)
    ys = np.nonzero(out.any(axis=1))[0]
    xs = np.nonzero(out.any(axis=0))[0]
    return out[ys[0] : ys[-1] + 1, xs[0] : xs[-1] + 1].astype(np.uint8)


def button(text: str, p: Bytes, look: Ink, fonts: Mapping[Face, Path]) -> Bytes:
    """Our `text` on plate `p` in the siblings' look (see the module text): straight RGBA of the plate's size."""
    path = fonts["latin"]
    px = max(6, look.height)
    cov = _coverage(text, px, path)
    while cov.shape[0] > look.height and px > 6:  # the letters as tall as the siblings' (capitals and descenders)
        px -= 1
        cov = _coverage(text, px, path)
    h, w = cov.shape
    ph, pw = p.shape[:2]
    if w + 2 > pw or h + 2 > ph:
        raise UiLabelError(f"a label {w} x {h} px on a plate {pw} x {ph}")
    x0 = round(look.centre[0] - w / 2) if look.left is None else round(look.left)
    y0 = round(look.centre[1] - h / 2)
    x0, y0 = min(max(x0, 1), pw - w - 1), min(max(y0, 1), ph - h - 1)
    a = np.zeros((ph, pw), np.float64)
    a[y0 : y0 + h, x0 : x0 + w] = cov / 255.0
    edge = a.copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            edge = np.maximum(edge, np.roll(np.roll(a, dy, axis=0), dx, axis=1))
    out = p.astype(np.float64)
    for alpha, colour in ((edge, look.edge), (a, look.colour)):  # the edge, then the letters over it
        c = np.array(colour, np.float64)
        al = alpha[..., None]
        out[..., :3] = c[:3] * al + out[..., :3] * (1 - al)
        out[..., 3:] = 255 * al + out[..., 3:] * (1 - al)
    return out.round().clip(0, 255).astype(np.uint8)


def text_width(text: str, height: int, fonts: Mapping[Face, Path]) -> int:
    """The width of our `text` whose letters are at most `height` tall (an upper bound of what `relabel` draws in a
    label of that height), px."""
    return int(_coverage(text, max(6, height), fonts["latin"]).shape[1])


def _box_sums(a: npt.NDArray[np.float64], r: int) -> npt.NDArray[np.float64]:
    """Per pixel the sum of `a` over the (2r + 1)-square around it, the picture's edge rows and columns repeated."""
    p = np.pad(a, ((r + 1, r), (r + 1, r)) + ((0, 0),) * (a.ndim - 2), mode="edge")
    c = p.cumsum(axis=0).cumsum(axis=1)
    n = 2 * r + 1
    return c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]


def unlabelled(pic: Bytes, box: tuple[int, int, int, int]) -> tuple[Bytes, Bytes]:
    """`pic` with the label in `box` (x, y, w, h, its pixels) lifted out, and the label's own pixels (a mask): each
    pixel of the box and its margin the mean of the pixels around it that no letter covers (the letters: where the
    picture departs from its local mean by more than INK_FROM, grown by two pixels; the window reaches past them from
    any row of the label), so the plate keeps the colours around the label with none of its strokes; the margin fades
    into the picture."""
    x, y, w, h = box
    r = max(4, h // 2 + 4)  # the local means' window: from any row of the label it reaches past its grown letters
    m = r + 4  # the box's margin: the strokes' edge and the fade
    rows, cols = pic.shape[:2]
    y0, y1, x0, x1 = max(0, y - m), min(rows, y + h + m), max(0, x - m), min(cols, x + w + m)
    if y0 >= y1 or x0 >= x1:
        raise UiLabelError(f"a label's box {box} outside its {cols} x {rows} picture")
    reg = pic[max(0, y0 - r) : min(rows, y1 + r), max(0, x0 - r) : min(cols, x1 + r)].astype(np.float64)
    oy, ox = y0 - max(0, y0 - r), x0 - max(0, x0 - r)
    local = _box_sums(reg, r) / (2 * r + 1) ** 2
    ink_px = np.abs(reg - local).max(axis=2) > INK_FROM
    inbox = np.zeros(ink_px.shape, bool)
    inbox[oy + (y - y0) : oy + (y - y0) + h, ox + (x - x0) : ox + (x - x0) + w] = True
    grown = _box_sums((ink_px & inbox).astype(np.float64), 2) > 0
    keep = (~grown).astype(np.float64)
    weight = _box_sums(keep, r)
    mean = _box_sums(reg * keep[..., None], r) / np.maximum(weight, 1)[..., None]
    mean = np.where((weight > 0)[..., None], mean, local)
    # the fade: 1 over the box and its first two margin pixels, to 0 at the margin's edge
    yy, xx = np.mgrid[y0:y1, x0:x1]
    dist = np.maximum(np.maximum(x - xx, xx - (x + w - 1)), np.maximum(y - yy, yy - (y + h - 1)))
    fade = np.clip((m - np.maximum(dist, 2)) / (m - 2), 0, 1)[..., None]
    win = (slice(oy, oy + (y1 - y0)), slice(ox, ox + (x1 - x0)))
    out = pic.copy()
    out[y0:y1, x0:x1] = (mean[win] * fade + reg[win] * (1 - fade)).round().clip(0, 255).astype(np.uint8)
    letters = np.zeros(pic.shape[:2], bool)
    letters[y0:y1, x0:x1] = grown[win] & (fade[..., 0] > 0)
    return out, letters


def relabel(
    pic: Bytes,
    box: tuple[int, int, int, int],
    text: str | None,
    fonts: Mapping[Face, Path],
    centred: bool = False,
    vertical: bool = False,
) -> Bytes:
    """`pic` (straight RGBA) with the label in `box` replaced by our `text` in the label's own look (ruling LR-330: the
    JP copy's art, English where its picture carries Japanese): the label lifted out (`unlabelled`), its ink (colour,
    edge, letter height) measured against what is left, our text drawn there in that ink, from the box's left (or
    centred in it; `vertical`: read upwards along the box, as the copy's upright labels stand); `text` None leaves the
    place empty. Our text may run past the box's right end, never past the picture's."""
    plain, _ = unlabelled(pic, box)
    if text is None:
        return plain
    x, y, w, h = box
    if vertical:  # the box's column laid on its side: our label drawn along it, turned back upright
        turned = relabel(
            np.ascontiguousarray(np.rot90(pic, -1)),
            (pic.shape[0] - y - h, x, h, w),
            text,
            fonts,
            centred,
        )
        return np.ascontiguousarray(np.rot90(turned, 1))
    look = ink([pic[y : y + h, x : x + w]], plain[y : y + h, x : x + w])
    look = Ink(look.colour, look.edge, min(look.height, pic.shape[0] - 4), look.centre)  # room for the edge
    cov = _coverage(text, max(6, look.height), fonts["latin"])
    px = max(6, look.height)
    while cov.shape[0] > look.height and px > 6:
        px -= 1
        cov = _coverage(text, px, fonts["latin"])
    ch, cw = cov.shape
    room = pic.shape[1] - x - 1 if not centred else w
    if cw + 2 > room or ch + 2 > pic.shape[0]:
        raise UiLabelError(f"a label {cw} x {ch} px does not fit its place at {box}")
    cx = x + (w - cw) // 2 if centred else x + 1
    cy = y + (h - ch) // 2
    sx = max(0, min(cx - 2, pic.shape[1] - (cw + 4)))
    sy = max(0, min(cy - 2, pic.shape[0] - (ch + 4)))
    at = Ink(look.colour, look.edge, look.height, (cx - sx + cw / 2, cy - sy + ch / 2))  # `button` sizes as above
    out = plain.copy()
    out[sy : sy + ch + 4, sx : sx + cw + 4] = button(text, plain[sy : sy + ch + 4, sx : sx + cw + 4], at, fonts)
    return out


def commonest(shapes: Sequence[tuple[int, ...]]) -> tuple[int, ...]:
    """The commonest of the siblings' shapes (rows, columns, channels; ties: the smallest): the size of the strip
    `strip` makes of them (the placement check sizes a plate option by it before any pixel is made)."""
    return max(sorted(set(shapes)), key=list(shapes).count)


def strip(text: str, siblings: Sequence[Bytes], states: int, fonts: Mapping[Face, Path], flush: bool = False) -> Bytes:
    """Our `text` as a strip of `states` states side by side in the siblings' look (ruling LR-286 (d): KoHD's options
    as the copy's option pictures): of the siblings (strips of `states` states each) those of the commonest size, per
    state their plate and their labels' ink, our label on each plate."""
    common = commonest([s.shape for s in siblings])
    same = [s for s in siblings if s.shape == common]
    w = common[1] // states
    if w * states != common[1]:
        raise UiLabelError(f"siblings {common[1]} wide are not {states} states")
    out = []
    for k in range(states):
        cut = [np.ascontiguousarray(s[:, k * w : (k + 1) * w]) for s in same]
        p = plate(cut)
        out.append(button(text, p, ink(cut, p, flush), fonts))
    return np.concatenate(out, axis=1)
