# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The pixel oracle's comparison (T-PIX, docs/design/testing.md section 4): each frame the slice's test EBOOT dumped
(engine/tests/us_test_slice.h's dumps.bin) against the reference's frame at the same point (its run's frames and
manifest.jsonl, keyed by the points file's line).

The reference (1280 x 960 RGB) is downscaled 3/8 with the converter's resampler (`psp.resample`: the stored-scale
lattice at canvas scale, premultiplied Lanczos) and cropped by the camera the dump records (its y; a frame whose camera
scales is its own class, not compared). Both sides' message windows are masked: the rows from the higher of the two
window tops down (the port's ADV window and its name plate, the original's ADV window placed at canvas row
ORIGINAL_ADV_TOP by its window program, census `d280d81e18d7f219`, less the resampler's reach above it: a downscaled row
mixes the source rows `resample_lobes` rows around it); an NVL page covers the frame and is excluded. Then
the frames testing.md names are excluded by name: a luminance filter (the in-place filter differs in PPSSPP),
diffusion (the port's seeded map is not the reference's RNG), the screen quake or a shake running (their seeded
paths are not the reference's RNG either; ruling LR-66), a picture from the EN copy, a mask on a picture without
alpha. Per frame: the mean absolute error per channel value, the 99th percentile of each pixel's largest channel error,
the share of pixels off by more than the threshold; pass: static frames by mean and p99, mid-transition frames (a
mid-duration point, or a frame the dump says a change runs in) by mean within one frame of timing (the point's own
frame or a neighbour a vblank either side, which the dumps carry; the exclusions that run for a time, the quake, a
shake, the luminance filter and the diffusion, hold within it too, and for a transition's frames when they ran at its
snapshot's frame or the one before it: the snapshot shows them); a transition's frame whose batch moved the camera is
excluded by name (the snapshot holds the old shot in its own
camera's view, render.md section 3.1, where the reference has one canvas cropped by the new camera); a static frame
that drew a layer minified (a variant above its drawn scale, the GE's bilinear: render.md section 10; the dump names
them) is its own class, its mean bound derived from the measured error of the variant chain's model against the
reference (`variant_model`, `minified_errors`; ruling LR-67), and a mid-transition frame that drew one takes the same
extension of its bound (ruling LR-69).
Nothing read is printed: numbers, units by hash, sites as (hash, offset)."""

from __future__ import annotations

import struct
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt
from utsusemi.gen import ops as g
from utsusemi.gen import params
from utsusemi.gen import tests as gt

W, H = 480, 272  # the screen
CANVAS_H = 360  # the canvas's rows at canvas scale (960 x 3 / 8)
HEAD = 192  # a dump record's head (us_test_slice.h SLICE_DUMP_HEAD)
MINIFIED = 4  # the minified layers it names at most (SLICE_DUMP_MINIFIED)
ORIGINAL_ADV_TOP = 628  # the original ADV window's top canvas row (1280 x 960; census d280d81e18d7f219)
REACH = params.CONVERTER_PSP_PARAMS_RESAMPLE_LOBES  # the rows above a source row its downscale reaches (psp.resample)
PORT_WINDOW_TOP = 176  # the port's name plate's top (runtime.text.params window: nameplate_text_y), above its panel
NVL = 1  # the shown page's style: text's ADV 0, NVL 1 (the bytecode's window styles)
LUMA = int(g.Filter.LUMA)  # the colour filter kind the in-place luminance filter draws
UNIT_SCALE = 1 << 16
TIMED = ("quake", "shake", "luminance-filter", "diffusion")  # the exclusions that run for a time (the dump's bits)
OFF = gt.CHECK_T_PIX_PIXEL_OFF_THRESHOLD

Image = npt.NDArray[np.uint8]


@dataclass(frozen=True)
class Dump:
    """A dumped frame's head (us_test_slice.h) and its RGB pixels (None: the host's run, no pixels)."""

    line: int
    scene_us: int
    frame: int
    camera_y: int
    camera_scale: int
    window: int
    style: int
    page: bool
    filter_level: int
    filter_kind: int
    diffusion: int
    motion: int  # bit 0 the screen quake runs, bit 1 a shake runs on a shown picture
    pictures: tuple[int, ...]
    rgb: Image | None
    minified: int = 0  # the layers the frame drew minified
    densities: tuple[int, ...] = ()  # the first MINIFIED of them: texels per screen pixel, 16.16
    change: int = 0  # bit 0 a transition composites the snapshot, bit 1 a change runs
    snap_y: int = 0  # the camera at the snapshot's frame: y (subpixels), scale (16.16)
    snap_scale: int = 0
    snap_excluded: int = 0  # what ran at that frame or the one before it: TIMED's bits


def _dump(head: bytes, px: bytes) -> Dump:
    w = struct.unpack(f"<4x{(HEAD - 4) // 4}I", head)
    line, lo, hi, frame, size, cy, cs, win, sty, flv, fkd, dif, n, motion, minified = w[:15]
    change, sy, ss, sx = w[15 + 2 * MINIFIED : 19 + 2 * MINIFIED]
    first = 19 + 2 * MINIFIED
    rgb = np.frombuffer(px, np.uint8).reshape(H, W, 4)[..., :3] if size else None
    y, snap_y = (v - (1 << 32) if v >= 1 << 31 else v for v in (cy, sy))
    return Dump(
        line,
        lo | hi << 32,
        frame,
        y,
        cs,
        win,
        sty & 0xFF,
        bool(sty >> 8 & 1),
        flv,
        fkd,
        dif,
        motion,
        w[first : first + n],
        rgb,
        minified,
        tuple(w[16 + 2 * i] for i in range(min(minified, MINIFIED))),
        change,
        snap_y,
        ss,
        sx,
    )


def dump_offsets(path: Path) -> list[tuple[int, int]]:
    """Each dump record's (points line, offset in the file), in the file's order."""
    out = []
    at = 0
    with path.open("rb") as f:
        while head := f.read(HEAD):
            if len(head) < HEAD or head[:4] != b"USDP":
                raise ValueError(f"{path}: a damaged dump record at {at}")
            line, size = struct.unpack_from("<I", head, 4)[0], struct.unpack_from("<I", head, 20)[0]
            out.append((line, at))
            f.seek(size, 1)
            at += HEAD + size
    return out


def read_dump(path: Path, at: int) -> Dump:
    with path.open("rb") as f:
        f.seek(at)
        head = f.read(HEAD)
        return _dump(head, f.read(struct.unpack_from("<I", head, 20)[0]))


# ---- PNG (the reference player's frames: 8-bit RGB or RGBA, not interlaced) ------------------------------------------


def read_png(path: Path) -> Image:
    """A PNG's pixels as (h, w, channels) uint8."""
    data = path.read_bytes()
    at, idat, ihdr = 8, bytearray(), b""
    while at < len(data):
        n, tag = struct.unpack(">I4s", data[at : at + 8])
        body = data[at + 8 : at + 8 + n]
        ihdr = body if tag == b"IHDR" else ihdr
        idat += body if tag == b"IDAT" else b""
        at += 12 + n
    w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", ihdr)
    if depth != 8 or ctype not in (2, 6) or interlace:
        raise ValueError(f"{path}: PNG colour type {ctype}, depth {depth}, interlace {interlace}")
    bpp = 3 if ctype == 2 else 4
    raw = zlib.decompress(bytes(idat))
    stride = w * bpp
    out = bytearray(h * stride)
    prev = bytearray(stride)
    for y in range(h):
        kind = raw[y * (stride + 1)]
        row = bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        _unfilter(kind, row, prev, bpp)
        out[y * stride : (y + 1) * stride] = row
        prev = row
    return np.frombuffer(bytes(out), np.uint8).reshape(h, w, bpp)


def _unfilter(kind: int, row: bytearray, prev: bytearray, bpp: int) -> None:
    n = len(row)
    if kind == 1:
        for i in range(bpp, n):
            row[i] = (row[i] + row[i - bpp]) & 0xFF
    elif kind == 2:
        for i in range(n):
            row[i] = (row[i] + prev[i]) & 0xFF
    elif kind == 3:
        for i in range(n):
            row[i] = (row[i] + ((row[i - bpp] if i >= bpp else 0) + prev[i]) // 2) & 0xFF
    elif kind == 4:
        for i in range(n):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
    elif kind != 0:
        raise ValueError(f"PNG row filter {kind}")


# ---- the comparison -------------------------------------------------------------------------------------------------


def resampled(rgb: Image, scale: Fraction) -> Image:
    """The reference at `scale` times canvas scale (3/8) by the converter's resampler: the stored-scale lattice of a
    picture drawn from its top-left corner, premultiplied Lanczos (opaque: alpha 255)."""
    from utsusemi.psp import resample as rs

    h, w = rgb.shape[:2]
    rgba = np.concatenate([rgb[..., :3], np.full((h, w, 1), 255, np.uint8)], axis=2)
    rows, cols = rs.lattice(h, 0, scale).axis, rs.lattice(w, 0, scale).axis
    return rs.quantised(rs.resample(rs.premultiplied(rgba), rows, cols))[..., :3]


def downscale(rgb: Image) -> Image:
    """The reference at canvas scale, as T-PIX compares it."""
    return resampled(rgb, Fraction(1))


def ge_minified(tex: Image, r: Fraction) -> Image:
    """`tex`, a picture at r times canvas scale (r > 1), drawn at canvas scale by the GE's bilinear filter (render.md
    section 10): screen pixel p samples texel coordinate (p + 1/2) r - 1/2, in sixteenths of a texel rounded down, the
    four texels' weights in sixteenths and their sum shifted right by 8, edges clamped."""
    t = tex.astype(np.int64)

    def taps(n: int, lim: int) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.int64], npt.NDArray[np.int64]]:
        c = (np.arange(n, dtype=np.int64) * 32 + 16) * r.numerator // (2 * r.denominator) - 8
        i0 = c // 16
        return np.clip(i0, 0, lim - 1), np.clip(i0 + 1, 0, lim - 1), c - i0 * 16

    y0, y1, fy = taps(CANVAS_H, t.shape[0])
    x0, x1, fx = taps(W, t.shape[1])
    wy, wx = fy[:, None, None], fx[None, :, None]
    top = t[y0][:, x0] * (16 - wx) + t[y0][:, x1] * wx
    bottom = t[y1][:, x0] * (16 - wx) + t[y1][:, x1] * wx
    acc: npt.NDArray[np.int64] = (top * (16 - wy) + bottom * wy).astype(np.int64)
    out: Image = np.right_shift(acc, 8).astype(np.uint8)
    return out


def variant_model(src: Image, density: int) -> Image:
    """The reference drawn as the variant chain draws a picture whose texel density on the screen is `density` (16.16
    texels per screen pixel): resampled to that many times canvas scale (the variant), then minified by the GE."""
    r = Fraction(density, UNIT_SCALE)
    return ge_minified(resampled(src, r), r)


@dataclass(frozen=True)
class Verdict:
    line: int
    cls: str  # "compared", or the exclusion's name
    mean: float = 0.0
    p99: float = 0.0
    off: float = 0.0
    passed: bool = True
    minified: int = 0  # the layers the frame drew minified (a static one: the minified class)
    transition: bool = False  # judged as a mid-transition frame


def exclusion(d: Dump, en: frozenset[int], no_alpha: frozenset[int]) -> str:
    """The class of a frame testing.md section 4 excludes by name ("" for none): the first that holds, in order."""
    classes = (
        ("nvl-window", d.page and d.window > 0 and d.style == NVL),
        ("camera-scaled", d.camera_scale not in (0, UNIT_SCALE)),
        ("camera-moved-transition", bool(d.change & 1) and (d.snap_y, d.snap_scale) != (d.camera_y, d.camera_scale)),
        *((name, bool(d.change & 1 and d.snap_excluded >> b & 1)) for b, name in enumerate(TIMED)),
        ("luminance-filter", d.filter_level > 0 and d.filter_kind == LUMA),
        ("diffusion", d.diffusion > 0),
        ("quake", bool(d.motion & 1)),
        ("shake", bool(d.motion & 2)),
        ("en-picture", any((p & 0x7FFFFFFF) in en for p in d.pictures)),
        ("mask-without-alpha", any(p >> 31 and (p & 0x7FFFFFFF) in no_alpha for p in d.pictures)),
    )
    return next((name for name, holds in classes if holds), "")


def screen(d: Dump) -> tuple[int, int]:
    """The canvas row the frame's screen starts at (its camera's y) and the screen rows compared: from the higher of
    the two windows' tops up, while a window shows."""
    y = max(0, min(CANVAS_H - H, d.camera_y // int(g.CANVAS["subpixels"])))  # the camera's y is in subpixels
    rows = H
    if d.window > 0:  # both windows: from the higher top down
        rows = max(0, min(PORT_WINDOW_TOP, (ORIGINAL_ADV_TOP * 3) // 8 - REACH - y))
    return y, rows


def errors(a: Image, b: Image) -> tuple[float, float, float]:
    """Two frames' mean absolute error per channel value, the 99th percentile of each pixel's largest channel error
    and the share of pixels off by more than the threshold."""
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    worst = diff.max(axis=2)
    return float(diff.mean()), float(np.percentile(worst, 99)), float((worst > OFF).mean())


def compare(d: Dump, ref360: Image, transition: bool) -> tuple[Verdict, Image]:
    """The frame against the reference at canvas scale: the verdict and the reference's crop (the screen)."""
    assert d.rgb is not None
    y, rows = screen(d)
    crop = ref360[y : y + H]
    if rows == 0:
        return Verdict(d.line, "window-covers"), crop
    mean, p99, off = errors(d.rgb[:rows], crop[:rows])
    if transition:
        ok = mean <= (gt.CHECK_T_PIX_MINIFIED_TRANSITION_MEAN_MAX if d.minified else gt.CHECK_T_PIX_TRANSITION_MEAN_MAX)
    elif d.minified:
        ok = mean <= gt.CHECK_T_PIX_MINIFIED_STATIC_MEAN_MAX and p99 <= gt.CHECK_T_PIX_MINIFIED_STATIC_P99_MAX
    else:
        ok = mean <= gt.CHECK_T_PIX_STATIC_MEAN_MAX and p99 <= gt.CHECK_T_PIX_STATIC_P99_MAX
    return Verdict(d.line, "compared", round(mean, 3), round(p99, 1), round(off, 4), ok, d.minified, transition), crop


def minified_errors(d: Dump, src: Image) -> tuple[float, float]:
    """The variant chain's model against the reference on a frame that drew minified layers (the T-PIX class's
    measured error): for each density the dump names, the reference drawn through `variant_model` against the reference
    at canvas scale, over the rows T-PIX compares; the largest mean and p99."""
    y, rows = screen(d)
    ref = downscale(src)[y : y + rows]
    found = [errors(variant_model(src, k)[y : y + rows], ref)[:2] for k in sorted(set(d.densities))]
    return max(m for m, _ in found), max(p for _, p in found)


def side_by_side(ours: Image, ref: Image) -> bytes:
    """The two frames side by side as a PNG (for the owner; never opened by an agent)."""
    from utsusemi.bgi.picture import png_bytes

    both = np.concatenate([ours, ref], axis=1)
    return png_bytes(np.concatenate([both, np.full((*both.shape[:2], 1), 255, np.uint8)], axis=2))


def manifest(path: Path) -> dict[int, Mapping[str, object]]:
    """The reference run's pictures by the points file's line (its manifest.jsonl's shots)."""
    import json

    out: dict[int, Mapping[str, object]] = {}
    for x in path.read_text(encoding="utf-8").splitlines():
        e = json.loads(x)
        if e.get("ev") == "shot" and e.get("png"):
            out[int(e["line"])] = e
    return out


@dataclass(frozen=True)
class Job:
    """One point's comparison: the dumps, its own record's offset and its neighbours' (a vblank before and after;
    none from a run that dumped none), the reference's picture, whether the point is mid-duration, where a failure's
    picture goes."""

    dumps: Path
    at: int
    ref: Path
    transition: bool
    failures: Path
    en: frozenset[int]
    no_alpha: frozenset[int]
    neighbours: tuple[int, ...] = ()


def judge(job: Job) -> Verdict:
    """A point's verdict (a worker's task): its own frame's, or for a mid-transition frame the best of it and its
    neighbours' within the timing tolerance; a failure's side-by-side (its own frame) written to `job.failures`."""
    d = read_dump(job.dumps, job.at)
    if d.rgb is None:
        return Verdict(d.line, "no-pixels", passed=False)
    near = [read_dump(job.dumps, at) for at in job.neighbours]
    # what runs for a time is excluded within the timing tolerance too: a frame after its end on our clock can still
    # show it on the reference's
    timed = (exclusion(n, job.en, job.no_alpha) for n in near)
    why = exclusion(d, job.en, job.no_alpha) or next((w for w in timed if w in TIMED), "")
    if why:
        return Verdict(d.line, why)
    ref = downscale(read_png(job.ref))
    transition = job.transition or bool(d.change)
    v, crop = compare(d, ref, transition)
    if transition and not v.passed:
        for n in near:
            if n.rgb is not None and not exclusion(n, job.en, job.no_alpha):
                w = compare(n, ref, True)[0]
                v = w if w.passed or w.mean < v.mean else v
    if not v.passed:
        job.failures.mkdir(parents=True, exist_ok=True)
        (job.failures / f"{d.line:06d}.png").write_bytes(side_by_side(d.rgb, crop))
    return v
