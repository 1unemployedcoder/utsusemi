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
  that differ most from the plate) and the colour of the edge around it (the median of the pixels next to those that
  differ less), and the height of their letters (the median of each sibling's rows of difference).
- `button`: our label on the plate: rendered by FreeType from the pinned latin face at the pixel size whose capitals
  are that height (the face's own metrics), centred as the siblings' labels are on average, its coverage in the text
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
CORE_FROM = 128  # and its letters' core where by more than this


class UiLabelError(ConverterError):
    """Siblings too few or unlike to give a plate, or a label that does not fit it."""


@dataclass(frozen=True)
class Ink:
    """The siblings' labels: text colour, edge colour (straight RGBA), letter height and centre (px of the plate)."""

    colour: tuple[int, int, int, int]
    edge: tuple[int, int, int, int]
    height: int
    centre: tuple[float, float]


def plate(siblings: Sequence[Bytes]) -> Bytes:
    """The siblings' common plate (see the module text), straight RGBA."""
    if len(siblings) < 3 or len({s.shape for s in siblings}) != 1:
        raise UiLabelError(f"{len(siblings)} siblings of {len({s.shape for s in siblings})} sizes: no plate")
    return np.median(np.stack(siblings).astype(np.float64), axis=0).round().astype(np.uint8)


def _diff(s: Bytes, p: Bytes) -> npt.NDArray[np.float64]:
    a = s.astype(np.float64)
    b = p.astype(np.float64)
    return np.abs(a - b).max(axis=2)


def ink(siblings: Sequence[Bytes], p: Bytes) -> Ink:
    """The siblings' labels against plate `p` (see the module text)."""
    cores, edges, heights, centres = [], [], [], []
    for s in siblings:
        d = _diff(s, p)
        core = d > CORE_FROM
        label = d > INK_FROM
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
    if not cores:
        raise UiLabelError("no sibling holds a label the plate does not")
    colour = tuple(int(v) for v in np.median(np.concatenate(cores), axis=0))
    edge_c = tuple(int(v) for v in np.median(np.concatenate(edges), axis=0)) if edges else colour
    return Ink(
        (colour[0], colour[1], colour[2], 255),
        (edge_c[0], edge_c[1], edge_c[2], 255),
        int(np.median(heights)),
        (float(np.median([c[0] for c in centres])), float(np.median([c[1] for c in centres]))),
    )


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
    x0 = round(look.centre[0] - w / 2)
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


def commonest(shapes: Sequence[tuple[int, ...]]) -> tuple[int, ...]:
    """The commonest of the siblings' shapes (rows, columns, channels; ties: the smallest): the size of the strip
    `strip` makes of them (the placement check sizes a plate option by it before any pixel is made)."""
    return max(sorted(set(shapes)), key=list(shapes).count)


def strip(text: str, siblings: Sequence[Bytes], states: int, fonts: Mapping[Face, Path]) -> Bytes:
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
        out.append(button(text, p, ink(cut, p), fonts))
    return np.concatenate(out, axis=1)
