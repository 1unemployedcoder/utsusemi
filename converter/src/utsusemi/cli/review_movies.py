# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The frame-review page's movies (ADR-0035, ruling LR-144: the owner's decision of 2026-12-07, PLAN.md): every movie of
the JP copy (its inventory's movie rows) by the hash of its source key (`common.key_hash`, as the profile names it),
its frame at the moment the owner picks (`bgi.movie.frame_png`: the whole 4:3 frame at 3/8 of its size, the scale the
screen shows a crop band at), and the owner's aspect per movie - the crop of the band from the row he picks (the frame's
middle until he picks), a stretch of the whole frame, or a fit with bars - which the review writes into the profile's
framing.json beside the cameras (`bgi.decisions`; the package plan reads it, `cli.plan`). Frames exist only in memory
and in the responses."""

from __future__ import annotations

import csv
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..common import ConverterError, JsonObject, JsonValue, key_hash
from ..gen import ops as g
from ..gen import params
from ..gen.vram import SCREEN
from ..ir.plan import BAND_MAX, Aspect

SOURCE = (g.CANVAS["source_width"], g.CANVAS["source_height"])  # a movie's frame (video.md section 1)
PREVIEW = (SOURCE[0] * 3 // 8, SOURCE[1] * 3 // 8)  # the preview: the frame at the screen's scale of a crop band
CROP_ROWS = params.CONVERTER_PSP_PARAMS_MOVIE_CROP_ROWS
MIDDLE = ((SOURCE[1] - CROP_ROWS) // 2) & ~1  # the band ffmpeg crops for the middle (`bgi.sources.movie_filter`)


class MovieReviewError(ConverterError):
    """A movie decision the page sent that the table refuses."""


@dataclass(frozen=True)
class MovieView:
    """One movie as the page lists it: its key's hash, where its bytes lie in the JP copy, its length."""

    id: str
    archive: Path
    offset: int
    size: int
    duration_ms: int


def read(jp: Path, inventory: Path) -> list[MovieView]:
    """The JP copy's movies (its inventory's rows of category `movie` with a key), in their keys' hashes' order."""
    out = []
    with inventory.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("category") == "movie" and r.get("key"):
                ms = round(float(r.get("duration_s") or 0) * 1000)
                out.append(
                    MovieView(key_hash(r["key"]), jp / r["archive"], int(r["offset"]), int(r["stored_size"]), ms)
                )
    return sorted(out, key=lambda m: m.id)


def grab(m: MovieView, at_ms: int) -> bytes:
    """The movie's preview frame at `at_ms` (PNG)."""
    from ..bgi.movie import frame_png

    return frame_png(m.archive, m.offset, m.size, min(max(0, at_ms), m.duration_ms), *PREVIEW)


def listing(movies: list[MovieView], chosen: Mapping[str, Aspect]) -> JsonObject:
    """The page's movies with the owner's aspect of each (None: not chosen, the middle band's crop) and the geometry
    the page draws with (source px; the preview at 3/8)."""
    rows: list[JsonValue] = []
    for m in movies:
        a = chosen.get(m.id)
        rows.append(
            {
                "id": m.id,
                "duration_ms": m.duration_ms,
                "decision": None if a is None else {"mode": a.mode, "band": a.band},
            }
        )
    return {
        "movies": rows,
        "source": list[JsonValue](SOURCE),
        "preview": list[JsonValue](PREVIEW),
        "screen": [SCREEN[0], SCREEN[1]],
        "crop_rows": CROP_ROWS,
        "fit_width": params.CONVERTER_PSP_PARAMS_MOVIE_FIT_WIDTH,
        "band_max": BAND_MAX,
        "middle": MIDDLE,
        "done": sum(1 for m in movies if m.id in chosen),
    }


def decision(body: object, known: Mapping[str, MovieView]) -> tuple[str, Aspect]:
    """A POST's movie decision: the movie (one this review lists) and its aspect, which the encoder can make."""
    if not isinstance(body, dict):
        raise MovieReviewError("a decision that is not an object")
    movie, mode, band = body.get("movie"), body.get("mode"), body.get("band")
    if not isinstance(movie, str) or movie not in known:
        raise MovieReviewError("a decision for a movie this review does not list")
    if not isinstance(mode, str) or not (band is None or type(band) is int):
        raise MovieReviewError("a decision whose aspect is not a mode and a whole row")
    aspect = Aspect(mode, band)
    if (why := aspect.problem()) is not None:
        raise MovieReviewError(f"refused: {why}")
    return movie, aspect
