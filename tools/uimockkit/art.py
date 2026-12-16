# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The copies' pictures by the FNV-1a 64 of their names (the profile's and the census's form; never a name), cut into
their states and resampled as the converter resamples (`utsusemi.psp.resample`: premultiplied Lanczos), and the string
literals of the copies' system programs as their census decompiles them (read, never printed)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt
from utsusemi.bgi import picture
from utsusemi.bgi.arc import Archive, sniff
from utsusemi.bgi.layers import unwrap
from utsusemi.common import name_hash
from utsusemi.psp import resample as rs
from utsusemi.psp import texture

Bytes = npt.NDArray[np.uint8]


class ArtError(Exception):
    """A picture or a census line the driver needs that the copy does not hold."""


def index(game: Path, cache: Path) -> dict[str, list[str | int]]:
    """Per entry-name hash the archive's path and the entry's number in it, every archive of the copy's folder (cached
    in `cache`, which lives with the mock-ups outside the repository)."""
    if cache.is_file():
        doc: dict[str, list[str | int]] = json.loads(cache.read_text())
        return doc
    out: dict[str, list[str | int]] = {}
    for p in sorted(game.rglob("*")):
        if not p.is_file() or p.suffix.lower() != ".arc" or sniff(p) not in ("ARC20", "PackFile"):
            continue
        with Archive(p) as a:
            for i, e in enumerate(a.entries):
                out.setdefault(name_hash(e.name), [str(p), i])  # the first entry of a name counts
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out))
    return out


class Pictures:
    """The pictures of the copies by (copy, name hash), decoded once."""

    def __init__(self, copies: dict[str, dict[str, list[str | int]]]) -> None:
        self.copies = copies
        self.seen: dict[tuple[str, str], Bytes] = {}

    def __call__(self, h: str, copy: str = "en") -> Bytes:
        if (copy, h) not in self.seen:
            at = self.copies[copy].get(h)
            if at is None:
                raise ArtError(f"the {copy} copy holds no picture {h}")
            with Archive(Path(str(at[0]))) as a:
                data, _, _ = unwrap(a.read(a.entries[int(at[1])]))
            self.seen[(copy, h)] = picture.decode(data).rgba
        return self.seen[(copy, h)]


def states(rgba: Bytes, n: int) -> list[Bytes]:
    """A strip of `n` states side by side (the copy's loader splits a picture's width so), left to right."""
    w = rgba.shape[1] // n
    if w * n != rgba.shape[1]:
        raise ArtError(f"a strip {rgba.shape[1]} wide is not {n} states")
    return [rgba[:, k * w : (k + 1) * w] for k in range(n)]


def scaled(rgba: Bytes, w: int, h: int) -> Bytes:
    """Straight RGBA resampled to w x h (the converter's resampler), premultiplied."""
    rows, cols = rgba.shape[:2]
    src = rs.premultiplied(rgba)
    out = rs.resample(src, rs.Axis(h, Fraction(0), Fraction(rows, h)), rs.Axis(w, Fraction(0), Fraction(cols, w)))
    return rs.quantised(out)


def by(rgba: Bytes, s: Fraction) -> Bytes:
    """Straight RGBA at scale `s`, premultiplied."""
    rows, cols = rgba.shape[:2]
    return scaled(rgba, max(1, round(cols * s)), max(1, round(rows * s)))


def encode(prem: Bytes) -> bytes:
    """A premultiplied picture as the picture asset the runtime draws 1:1 (8888 tiles at native scale)."""
    placed = texture.place([prem], rs.NATIVE, premultiplied=True)
    return texture.encode(placed, indexed=False).blob()


def program(census: Path, h: str) -> Path:
    """The census's decompiled program whose file name hashes to `h` (its stem with `._bp`, the census's form)."""
    for p in sorted(census.glob("*.bpsrc")):
        if name_hash(p.name[: -len(".bpsrc")] + "._bp") == h:
            return p
    raise ArtError(f"the census holds no program {h}")


def literal(census: Path, prog: str, line: int, k: int = 0) -> str:
    """String literal `k` of line `line` of program `prog` (by its name's hash)."""
    text = program(census, prog).read_text(encoding="utf-8", errors="replace").splitlines()[line - 1]
    found = re.findall(r'"((?:[^"\\]|\\.)*)"', text)
    if len(found) <= k:
        raise ArtError(f"program {prog} line {line} holds {len(found)} string literals")
    return str(found[k])


def printf(fmt: str, v: int) -> str:
    """The copy's sprintf of one integer into a picture's name (C's integer conversions are Python's `%`'s)."""
    if fmt.count("%") != 1:
        raise ArtError("a picture name's format that is not one integer's")
    return fmt % v


Lookup = Callable[[str, str], Bytes]
