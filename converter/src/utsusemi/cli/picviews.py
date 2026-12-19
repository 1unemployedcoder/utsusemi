# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md section 1 (the camera's window on the canvas), ADR-0088 (what the classifier measures).
"""How the picture-review page shows a pair of pictures (`cli.picreview`): each copy's picture alone where a shot of the
game puts it (its placement, the background's and the scene's transforms, as pass 5 wrote them: `shot-pictures.json`),
resampled as the package's pictures are (`psp.derived.layer_frame`, `psp.resample`), under the owner's camera of that
shot - the rows of the canvas the PSP shows -, over one grey where it is transparent. Of the shots that show a picture,
the one where the copies differ most stands for it.

What is measured there, on those 8-bit pixels (`measure`): how many of the screen's pixels differ by more than CHANGED
levels of 255 in any channel, the largest difference, and whether a difference exists only on the rows the camera cuts.
A pair whose largest difference is at most UNSEEN levels looks the same on the PSP (`Measured.same`). The class the
classifier's nominal thresholds alone give (`picture_sources.base_class`, before its stability rule) is what the page's
suggestion rests on.

Variants of one illustration (another expression, another line) differ between the copies in one place, so the owner
decides them once: `series` groups the pictures of one category whose JP pictures look alike (the mean difference of
their thumbnails at most ALIKE levels) and whose changed cells overlap (at least OVERLAP of their union). Thresholds of
the page only: they order and group what the owner sees, and no source follows from them without his action.

Everything stays in memory: no picture, crop or difference image is written anywhere."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..bgi import picture, picture_sources
from ..gen import ops as g
from ..gen.vram import SCREEN
from ..psp import derived
from ..psp import resample as rs

Rgb = npt.NDArray[np.uint8]
W, H = g.CANVAS["width"], g.CANVAS["height"]
ONE = 1 << 16
GREY = 96  # what a transparent pixel is shown over
CHANGED = 24  # levels of 255: a screen pixel counted as different
UNSEEN = 16  # levels of 255: no pixel differs by more: the two pictures look the same on the PSP
CELL = 8  # the changed-cell map's cell, canvas px
MIN_CHANGED = 2  # a cell is changed when it holds at least this many pixels that differ by more than UNSEEN
THUMB = 20  # a thumbnail's cell, canvas px
ALIKE = 6.0  # levels of 255: two JP thumbnails of one illustration differ by at most this on average
OVERLAP = Fraction(1, 2)  # the changed cells two pictures of a series share, of those either has

Xform = tuple[int | None, int | None, int, int]
PLAIN: Xform = (None, None, ONE, ONE)


@dataclass(frozen=True)
class View:
    """Where a shot shows a picture: its placement (`ir.placement.Place`'s fields; None: the background, at `bg`), the
    scene's transform, the canvas rows the camera shows (`top`, `rows`) and a flipbook's count of patterns."""

    place: tuple[int, int, int, int, int, int] | None = None
    bg: Xform = PLAIN
    scene: Xform = PLAIN
    top: int = (H - SCREEN[1]) // 2
    rows: int = SCREEN[1]
    patterns: int = 1


def _layer(view: View, w: int, h: int) -> derived.Layer:
    """The view's layer for a picture of `w` x `h` source pixels (a point not set: the picture's centre for the
    background, the canvas's for the scene; a rotation is left out, as the frame-review page leaves it out)."""
    per = rs.PX_PER_SOURCE
    x, y, sx, sy = view.bg
    bg = (int(w * per / 2) if x is None else x, int(h * per / 2) if y is None else y, sx, sy)
    x, y, sx, sy = view.scene
    scene = (W * rs.SUB // 2 if x is None else x, H * rs.SUB // 2 if y is None else y, sx, sy)
    place = view.place
    at = None if place is None else derived.Place(place[0], place[1], place[2], 0, place[4], place[5])
    return derived.Layer(at, None if at is not None else bg, scene)


def on_canvas(rgba: Rgb, view: View, pattern: int = 0) -> Rgb:
    """The picture (or a flipbook's pattern) alone on the canvas as the view puts it, RGB over GREY."""
    if view.patterns > 1:
        rgba = derived.flipbook_frames(rgba, view.patterns)[pattern]
    frame = derived.layer_frame(rgba, _layer(view, rgba.shape[1], rgba.shape[0])).astype(np.float64)
    rows, cols = (rs.lattice(n, 0, Fraction(1)).axis for n in frame.shape[:2])
    small = rs.quantised(rs.resample(frame, rows, cols)).astype(np.int32)
    out: Rgb = np.minimum(small[..., :3] + GREY * (255 - small[..., 3:4]) // 255, 255).astype(np.uint8)
    return out


def _rgba(rgb: Rgb) -> Rgb:
    return np.concatenate([rgb, np.full((*rgb.shape[:2], 1), 255, np.uint8)], axis=2)


def difference(jp: Rgb, en: Rgb) -> Rgb:
    """Where two pictures of one size differ: the JP one dimmed and grey, the differing pixels red by how much."""
    d = np.abs(jp.astype(np.int32) - en.astype(np.int32)).max(axis=2)
    base = jp.astype(np.int32).mean(axis=2) * 0.35
    out = np.repeat(base[..., None], 3, axis=2)
    seen = d > UNSEEN
    out[seen] = np.stack([np.minimum(120 + 2 * d[seen], 255), base[seen] * 0.3, base[seen] * 0.3], axis=1)
    return out.astype(np.uint8)


@dataclass(frozen=True)
class Measured:
    """What the page knows of a pair (see the module text): the nominal class, the differing screen pixels, the largest
    difference on the screen and on the canvas, the JP thumbnail and the changed cells of the canvas (packed), and the
    three views as PNG (the JP picture, the EN one, their difference)."""

    nominal: str
    changed: int
    peak: int
    canvas_peak: int
    thumb: bytes
    cells: bytes
    png: tuple[bytes, bytes, bytes]

    @property
    def same(self) -> bool:
        return self.peak <= UNSEEN

    @property
    def cut(self) -> bool:
        """Whether the copies differ only on rows the camera never shows."""
        return self.same and self.canvas_peak > UNSEEN


def measure(jp: Rgb, en: Rgb, views: Sequence[View]) -> Measured:
    """The pair of decoded pictures (straight RGBA) measured at the view where they differ most (see the module
    text)."""
    best: tuple[tuple[int, int], View, Rgb, Rgb, npt.NDArray[np.int32]] | None = None
    for v in views:
        for k in range(v.patterns):
            a, b = on_canvas(jp, v, k), on_canvas(en, v, k)
            d = np.abs(a.astype(np.int32) - b.astype(np.int32)).max(axis=2)
            w = d[v.top : v.top + v.rows]
            score = int((w > CHANGED).sum()), int(w.max())
            if best is None or score > best[0]:
                best = score, v, a, b, d
    assert best is not None, "a pair with no view"
    (changed, peak), view, a, b, d = best
    pair = (jp, en) if jp.shape == en.shape else picture_sources.overlaps(jp, en)[0]
    nominal, _ = picture_sources.base_class(picture_sources.measure(*pair))
    cells = (d > UNSEEN).reshape(H // CELL, CELL, W // CELL, CELL).sum(axis=(1, 3)) >= MIN_CHANGED
    thumb = a.astype(np.float64).mean(axis=2).reshape(H // THUMB, THUMB, W // THUMB, THUMB).mean(axis=(1, 3))
    rows = slice(view.top, view.top + view.rows)
    shown = (a[rows], b[rows], difference(a[rows], b[rows]))
    return Measured(
        nominal,
        changed,
        peak,
        int(d.max()),
        np.rint(thumb).astype(np.uint8).tobytes(),
        np.packbits(cells).tobytes(),
        (picture.png_bytes(_rgba(shown[0])), picture.png_bytes(_rgba(shown[1])), picture.png_bytes(_rgba(shown[2]))),
    )


@dataclass(frozen=True)
class Job:
    """A pair to decode and measure in a worker: each copy's folder with the entry (archive, index), and the views."""

    jp: tuple[Path, str, int]
    en: tuple[Path, str, int]
    views: tuple[View, ...]


def decode(where: tuple[Path, str, int]) -> Rgb:
    """A copy's picture, straight RGBA."""
    from ..bgi.arc import Archive
    from ..bgi.layers import unwrap

    folder, archive, index = where
    with Archive(folder / archive) as a:
        data, _, _ = unwrap(a.read(a.entries[index]))
    return picture.decode(data).rgba


def run(job: Job) -> Measured:
    return measure(decode(job.jp), decode(job.en), job.views)


def alike(a: Measured, b: Measured) -> bool:
    """Whether two pairs are variants of one illustration that differ in the same place (see the module text)."""
    ta, tb = (np.frombuffer(m.thumb, np.uint8).astype(np.float64) for m in (a, b))
    if float(np.abs(ta - tb).mean()) > ALIKE:
        return False
    ca, cb = (np.unpackbits(np.frombuffer(m.cells, np.uint8)) for m in (a, b))
    union = int((ca | cb).sum())
    return union == 0 or Fraction(int((ca & cb).sum()), union) >= OVERLAP


def series(pairs: Sequence[tuple[str, str, Measured]]) -> list[list[str]]:
    """The pictures (id, category, measured) in series, each in the order given: a picture joins the first series of
    its category whose first picture it is like, and that looks the same on the PSP exactly when it does."""
    out: list[list[tuple[str, str, Measured]]] = []
    for p in pairs:
        home = next((s for s in out if s[0][1] == p[1] and s[0][2].same is p[2].same and alike(s[0][2], p[2])), None)
        if home is None:
            out.append([p])
        else:
            home.append(p)
    return [[i for i, _, _ in s] for s in out]
