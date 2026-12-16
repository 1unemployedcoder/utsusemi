# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The game's dispatch facts in the profile (dispatch.json; lane PUBLISH, the owner's decisions of 2026-12-17: a
player converts his own copies without the reference tools): per copy, every command token with its module (the
FNV-1a 64 of the module's name, as the repository names a game file: ruling LR-77), the values its handler pops and
the values it pushes. Those are what the census's walker and the lowering read (`census.simulate`,
`lower.signatures`), so `utsusemi make-psp` takes them from here and needs no reference tool.

`utsusemi align` writes the table from the reference's dispatch table of each copy (`openbgi.scan`, on the owner's
Mac) and `align --check` compares it like every other table, so a copy whose engine dispatches differently is a drift.
Nothing else of the scan is kept: no handler address, no parameter names and no handler label (L-CR-1: the profile
holds facts in our own words, nothing named after the reference's code). A row read back is a `Command` whose label
is empty and whose address is 0."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from ..common import JsonObject, JsonValue, MissingInputError, name_hash
from .openbgi import Command
from .profile_schema import DISPATCH_COLUMNS as COLUMNS
from .profile_schema import DISPATCH_FORMAT as FORMAT

FILE = "dispatch.json"
COPIES = ("jp", "en")


def document(tables: Mapping[str, Mapping[int, Command]]) -> JsonObject:
    """dispatch.json from each copy's scanned table: rows of token, module hash, args, result, by token."""
    doc: JsonObject = {"format": FORMAT, "columns": list[JsonValue](COLUMNS)}
    for c in COPIES:
        rows: list[JsonValue] = [
            [t, name_hash(cmd.module), cmd.args, cmd.result] for t, cmd in sorted(tables[c].items())
        ]
        doc[c] = rows
    return doc


def table(copy: str, root: Path) -> dict[int, Command]:
    """A copy's dispatch facts from the profile folder `root` (its dispatch.json), as the walkers read them."""
    if copy not in COPIES:
        raise ValueError(f"dispatch: no copy {copy!r} (one of {', '.join(COPIES)})")
    p = root / FILE
    if not p.is_file():
        raise MissingInputError(f"{p}: no dispatch facts (utsusemi align writes them from the copies)")
    doc = json.loads(p.read_text(encoding="ascii"))
    if doc.get("format") != FORMAT:
        raise MissingInputError(f"{p}: format {doc.get('format')!r}, not {FORMAT}")
    return {int(t): Command(int(t), str(m), "", int(a), int(r), 0, ()) for t, m, a, r in doc[copy]}
