# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The owner's framing decisions (decisions D4 and D5 of wave 4, ruling W4-R5; ADR-0035, ruling LR-144): the game
profile's table `framing.json`, written by the frame-review page (`utsusemi frame-review`: a review group, one shot, a
selection or a movie at a time) and read by the framing pass (`utsusemi lower --traces`) and the package plan
(`cli.plan`). Per shot (its stable name, `ir.framing.names`): the camera's mode and the window's top on the canvas
(canvas px), with a pan's end and its tween's length, and whether the owner decided it for that shot alone (`override`:
a later decision of its group leaves it as it is); per movie (the hash of its source key, `common.key_hash`): how its
4:3 frame fills the screen (`ir.plan.Aspect`: a band's crop from the row he chose, a stretch, a fit with bars); numbers
and ids only (docs/design/profile.md). A write is validated first and atomic (a temporary file beside the table,
renamed over it), so the page never leaves half a table."""

from __future__ import annotations

import json
from collections.abc import Mapping, Set
from pathlib import Path
from typing import Any

from ..common import ConverterError, JsonObject, JsonValue
from ..ir.framing import Camera
from ..ir.plan import Aspect
from . import profile
from .profile_schema import FRAMING_COLUMNS, FRAMING_FORMAT, MOVIE_COLUMNS, validate_framing

TABLE = "framing.json"
STEAM_TABLE = "framing-steam.json"  # the owner's cameras carried to the Steam mode's shots (tools/steamprofile.py)


class DecisionsError(ConverterError):
    """A framing table that is not one, or a decision the schema refuses."""


def _table(root: Path, name: str = TABLE) -> dict[str, Any] | None:
    p = root / name
    if not p.is_file():
        return None
    doc = json.loads(p.read_text(encoding="ascii"))
    bad = validate_framing(doc)
    if bad:
        raise DecisionsError(f"{name} is not a framing table: {bad[:3]}")
    assert isinstance(doc, dict)
    return doc


def read_full(root: Path = profile.PROFILE_DIR, name: str = TABLE) -> tuple[dict[str, Camera], frozenset[str]] | None:
    """The decisions by shot name and the shots decided alone (None: no table yet); `name` the table (framing.json, or
    the Steam mode's framing-steam.json)."""
    doc = _table(root, name)
    if doc is None:
        return None
    rows = doc["rows"]
    assert isinstance(rows, list)
    return {r[0]: Camera(r[1], r[2], r[3], r[4]) for r in rows}, frozenset(r[0] for r in rows if r[5])


def read_movies(root: Path = profile.PROFILE_DIR, name: str = TABLE) -> dict[str, Aspect]:
    """The owner's aspect per movie by its key's hash (empty: none chosen, or no table yet)."""
    doc = _table(root, name)
    movies = doc.get("movies") if doc is not None else None
    rows = movies["rows"] if isinstance(movies, dict) else []
    assert isinstance(rows, list)
    return {r[0]: Aspect(r[1], r[2]) for r in rows}


def read(root: Path = profile.PROFILE_DIR, name: str = TABLE) -> dict[str, Camera] | None:
    """The decisions by shot name (None: no table yet)."""
    full = read_full(root, name)
    return None if full is None else full[0]


def document(
    decisions: Mapping[str, Camera], alone: Set[str] = frozenset(), movies: Mapping[str, Aspect] | None = None
) -> JsonObject:
    rows: list[JsonValue] = [[n, c.mode, c.y, c.y2, c.time, n in alone] for n, c in sorted(decisions.items())]
    doc: JsonObject = {"format": FRAMING_FORMAT, "columns": list[JsonValue](FRAMING_COLUMNS), "rows": rows}
    if movies:
        chosen: list[JsonValue] = [[m, a.mode, a.band] for m, a in sorted(movies.items())]
        doc["movies"] = {"columns": list[JsonValue](MOVIE_COLUMNS), "rows": chosen}
    return doc


def write(
    decisions: Mapping[str, Camera],
    root: Path = profile.PROFILE_DIR,
    alone: Set[str] = frozenset(),
    movies: Mapping[str, Aspect] | None = None,
) -> None:
    """The table, validated, written atomically; `alone`: the shots decided alone; `movies`: the aspect chosen per
    movie (the whole table is written: the caller passes what it read with what changed)."""
    doc = document(decisions, alone, movies)
    bad = validate_framing(doc)
    if bad:
        raise DecisionsError(f"{TABLE}: refused, {bad[:3]}")
    p = root / TABLE
    part = p.with_name(TABLE + ".part")
    part.write_text(profile.dumps(doc), encoding="ascii")
    part.replace(p)
