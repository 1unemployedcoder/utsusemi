# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The owner's choices between the two copies' pictures (ADR-0088): per picture of the game profile's pictures.json, by
the hashes of its lookup group and label, the copy he took on the picture-review page (`utsusemi picture-review`). They
live in that table itself, beside the classifier's class and review reason, as rows `decided` by `owner`; `utsusemi
align`, the table's one writer, reads them back (`read`) and keeps them over what it classifies
(`picture_sources.chosen`), so the page changes nothing but its rows' `source` and `decided` (`write`: validated first,
atomic, every other row as it was). A choice reaches a package through hints.json, whose row names the copy the port
takes the picture from: `utsusemi align --shown` makes it again, and align fails while it is behind
(`hints.behind`)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from ..common import ConverterError, JsonObject, JsonValue
from . import profile
from .picture_sources import OWNER
from .profile_schema import PICTURE_COLUMNS, PICTURE_REVIEW_PAGE, decider, picture_source, validate_pictures

TABLE = "pictures.json"
Label = tuple[str, str]  # the hashes of a picture's lookup group and label (`picture_sources.Source.label`)
GROUP, NAME, CATEGORY, CLASS, SOURCE, REVIEW, DECIDED = range(len(PICTURE_COLUMNS))  # a row's columns


class ChoicesError(ConverterError):
    """A picture table that is not one, or a choice it cannot hold."""


def own() -> None:
    """The profile's declared writers (profile_schema.TABLES): the owner's decisions in pictures.json are the
    picture-review page's to write."""
    if decider(TABLE) != PICTURE_REVIEW_PAGE:
        raise ChoicesError(f"{TABLE}: its decisions are declared {decider(TABLE) or 'nobody'}'s to write")


def rows(root: Path = profile.PROFILE_DIR) -> tuple[JsonObject, list[list[JsonValue]]]:
    """The table in the profile folder `root`, validated, and its rows."""
    p = root / TABLE
    if not p.is_file():
        raise ChoicesError(f"the profile has no {TABLE} (run `utsusemi align`)")
    doc = json.loads(p.read_text(encoding="ascii"))
    bad = validate_pictures(doc)
    if bad:
        raise ChoicesError(f"{TABLE} is not a table of picture sources: {bad[:3]}")
    return doc, doc["rows"]


def read(root: Path = profile.PROFILE_DIR) -> dict[Label, str]:
    """The owner's choices: the copy ("jp", "en") by label."""
    return {(str(r[GROUP]), str(r[NAME])): str(r[SOURCE]) for r in rows(root)[1] if r[DECIDED] == OWNER}


def write(root: Path, choices: Mapping[Label, str | None]) -> int:
    """The owner's choices merged into the table in `root` (None takes one back: the class's source again) and written
    atomically; refused whole when one names no picture of the table or one it cannot hold. The rows changed."""
    doc, table = rows(root)
    by_label = {(str(r[GROUP]), str(r[NAME])): r for r in table}
    unknown = set(choices) - set(by_label)
    if unknown:
        raise ChoicesError(f"{TABLE}: a choice names no picture of the table ({len(unknown)} of {len(choices)})")
    changed = 0
    for label, copy in choices.items():
        r = by_label[label]
        review = r[REVIEW]
        was = (r[SOURCE], r[DECIDED])
        by_class = picture_source(str(r[CLASS]), None if review is None else str(review))
        r[SOURCE], r[DECIDED] = (by_class, None) if copy is None else (copy, OWNER)
        changed += (r[SOURCE], r[DECIDED]) != was
    bad = validate_pictures(doc)
    if bad:
        raise ChoicesError(f"{TABLE}: refused, {bad[:3]}")
    part = root / f"{TABLE}.part"
    part.write_text(profile.dumps(doc), encoding="ascii")
    part.replace(root / TABLE)
    return changed
