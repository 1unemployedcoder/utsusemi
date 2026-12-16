# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The face detector of the face hints (decision D2 of wave 4, ruling W4-R4): the pinned anime-face cascade
(`tools/versions.toml` `[face_cascade]`, MIT, fetched by `tools/setup.sh --install` into `.tools/faces/`) read by
the converter's own evaluator (`cascade`), run once per picture on its decoded pixels.

A picture is prepared the same way every time (`gray`): its pixels composited over mid grey (`BACKGROUND`, the
transparency of a bust-shot taken as neither black nor white: composited over white the equalised picture hides the
faces of about a third of the bust-shots, measured at STOP A-1), its BT.601 luma in 14-bit fixed point, then its
histogram equalised; all in integers, rounded half up. The cascade scans it at scale steps of `SCALE` with windows of
at least `MIN_SIZE` pixels, keeping the groups of more than `NEIGHBOURS` hits (the cascade author's settings).
`DETECTOR` names the cascade's commit and these settings: the hints table records it, so a table made by another
detector is refused, not mixed.

A cascade file whose SHA-256 differs from the pin is refused (`FacesError`); a missing one is a missing input
(`tools/setup.sh --install` fetches it)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..common import REPO_ROOT, ConverterError, MissingInputError, sha256_file
from . import cascade

VERSIONS = REPO_ROOT / "tools" / "versions.toml"
FACES_DIR = REPO_ROOT / ".tools" / "faces"
PIN = "face_cascade"
BACKGROUND = 128  # the grey behind a picture's transparency
SCALE = Fraction(11, 10)
NEIGHBOURS = 5
MIN_SIZE = 24
# the cascade's commit (short), the background, the scale step (tenths), the neighbours and the smallest window
DETECTOR = "lbp-animeface-4433ab1-g128-s11-n5-m24"

Rgba = npt.NDArray[np.uint8]


class FacesError(ConverterError):
    """A cascade file that is not the pinned one, or a picture the detector cannot take."""


@dataclass(frozen=True)
class Pin:
    """The pinned cascade: its file name in the faces folder, its release (the commit) and its SHA-256."""

    file: str
    release: str
    sha256: str


def pin(versions: Path = VERSIONS) -> Pin:
    doc = tomllib.loads(versions.read_text(encoding="utf-8"))
    p = doc.get(PIN)
    if not isinstance(p, dict) or not all(isinstance(p.get(k), str) for k in ("file", "release", "sha256")):
        raise FacesError(f"{versions}: [{PIN}] does not pin the face cascade (file, release, sha256)")
    if not DETECTOR.split("-")[2] == p["release"][:7]:
        raise FacesError(f"{versions}: [{PIN}] pins another commit than the detector {DETECTOR} names")
    return Pin(p["file"], p["release"], p["sha256"])


def load(folder: Path = FACES_DIR, versions: Path = VERSIONS) -> cascade.Cascade:
    """The pinned cascade from `folder`, refused when its SHA-256 differs from the pin."""
    p = pin(versions)
    path = folder / p.file
    if not path.is_file():
        raise MissingInputError(f"the face cascade {p.file} is not in {folder} (tools/setup.sh --install fetches it)")
    have = sha256_file(path)
    if have != p.sha256:
        raise FacesError(f"{path.name}: SHA-256 {have}, the pin says {p.sha256} (tools/versions.toml [{PIN}])")
    return cascade.parse(path)


def gray(rgba: Rgba) -> cascade.Gray:
    """The prepared picture (see the module text)."""
    if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.dtype != np.uint8:
        raise FacesError(f"not an RGBA picture: shape {rgba.shape}, {rgba.dtype}")
    a = rgba[..., 3:4].astype(np.int64)
    rgb = (rgba[..., :3].astype(np.int64) * a + BACKGROUND * (255 - a) + 127) // 255
    luma = (rgb[..., 0] * 4899 + rgb[..., 1] * 9617 + rgb[..., 2] * 1868 + 8192) >> 14
    return equalise(luma.astype(np.uint8))


def equalise(img: cascade.Gray) -> cascade.Gray:
    """The histogram equalised: each value mapped to its share of the pixels at or below it, the darkest value
    present to 0 and the whole range to 255, rounded half up; a picture of one value stays as it is."""
    hist = np.bincount(img.ravel(), minlength=256).astype(np.int64)
    cdf = np.cumsum(hist)
    first = int(cdf[np.flatnonzero(hist)[0]])
    rest = img.size - first
    if rest == 0:
        return img.copy()
    lut = np.clip((2 * (cdf - first) * 255 + rest) // (2 * rest), 0, 255).astype(np.uint8)
    return lut[img]


def detect(c: cascade.Cascade, rgba: Rgba) -> tuple[cascade.Box, ...]:
    """The face boxes (x, y, width, height) of a decoded picture, in its own pixels, sorted."""
    return cascade.detect(c, gray(rgba), SCALE, NEIGHBOURS, MIN_SIZE)
