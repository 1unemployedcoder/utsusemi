# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The framing hints of the pictures the timeline shows (decisions D2 and D3 of wave 4, ruling W4-R4): the game
profile's table `hints.json`, written by `utsusemi align --shown` from the list of shown pictures `utsusemi lower`
writes, and checked by `align --check --shown` (the detector run again must give the table back: two runs equal).

Per picture (by the FNV-1a 64 of its source key, the asset key of formats.toml `[key.asset]`): the copy whose picture
the port shows (pictures.json's decision), that picture's size, its face boxes (`faces`, on that picture) and its
text regions (only where the decision takes the EN picture for its text: `picture_sources.text_regions`, the
regions where its text differs from the JP picture's), every box `[x, y, width, height]` in that picture's own
pixels. Numbers and hashes only (docs/design/profile.md section 1); nobody views a picture. The pictures are decoded
and scanned in worker processes, the rows reassembled in key order."""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..common import ConverterError, JsonObject, JsonValue, lifetime
from ..common import key_hash as key_hash  # the hints table's key (re-exported: its callers name it hints.key_hash)
from ..ir import framing
from ..ir import model as ir
from . import cascade, faces, picture, picture_sources
from .arc import Archive
from .assets import KEY
from .layers import unwrap
from .profile import ProfileKey
from .profile_schema import HINTS_COLUMNS, HINTS_FORMAT, PICTURE_CATEGORIES, validate_hints
from .resolve import Resolver
from .ui import Pictures, safe_name

TABLE = "hints.json"
STEAM_TABLE = "hints-steam.json"  # the Steam mode's rows beside hints.json (`bgi.copyset`, tools/steamprofile.py)
SHOWN_FORMAT = "utsusemi-shown/1"  # `utsusemi lower`'s list of the pictures the IR shows
SHOWN_CATEGORIES = frozenset(PICTURE_CATEGORIES) - {"rule_mask"}
CLASS_COUNTS = ("pictures", "no_face", "faces", "text_pictures")


class HintsError(ConverterError):
    """A shown picture the copies do not hold, a shown list or a hints table that is not one."""


@dataclass(frozen=True)
class Job:
    """One shown picture to scan: its source key and category, the copy the port shows it from and that copy's
    entry (archive, index), and for a text decision the JP entry its text regions are measured against."""

    key: str
    category: str
    source: str  # "jp" | "en"
    entry: tuple[str, int]
    jp_entry: tuple[str, int] | None


@dataclass(frozen=True)
class Row:
    """One picture's hints (see the module text)."""

    key: str  # FNV-1a 64 of the source key, 16 hex digits
    source: str
    width: int
    height: int
    faces: tuple[cascade.Box, ...]
    text: tuple[cascade.Box, ...]

    def as_json(self) -> JsonValue:
        return [
            self.key,
            self.source,
            self.width,
            self.height,
            [list(b) for b in self.faces],
            [list(b) for b in self.text],
        ]


# a source key inside an asset identity (a derived key names its sources: formats.toml [key.asset])
_SOURCE_KEY = re.compile(KEY.pattern.removeprefix("^").removesuffix("$"))


def source_keys(identity: str) -> list[str]:
    """The source keys an asset identity names (itself, or the sources of a derived asset)."""
    return _SOURCE_KEY.findall(identity)


def shown(units: Mapping[str, ir.Unit], resolver: Resolver) -> tuple[str, ...]:
    """The pictures the IR shows: every source picture (a still picture's category: not a frame sequence or a
    movie) an op's asset operand names, itself or as a source of a derived asset, but the rule masks (transition
    maps, not shown pictures), the lights' picture (`PARTICLES`: the particle layer's texture, never a shot's
    picture; ruling LR-40) and a choice's option pictures (`CHOICE_PICTURE`: the interface's, drawn 1:1 at their
    place over the scene, never a shot's; ruling LR-261); sorted. The whole-game replay reaches every source op
    (pass 4), so these are the pictures the timeline shows."""
    found: set[str] = set()
    for u in units.values():
        for o in u.ops():
            if o.name in ("PARTICLES", "CHOICE_PICTURE"):
                continue
            for a in o.symbols():
                if isinstance(a, ir.AssetRef):
                    found.update(source_keys(a.identity))
    return tuple(
        sorted(k for k in found if (e := resolver.by_key.get(k)) is not None and e.category in SHOWN_CATEGORIES)
    )


def write_shown(path: Path, keys: Sequence[str]) -> None:
    """`utsusemi lower`'s shown.json (outside the repository: it names the pictures)."""
    from ..common import json_dump

    with path.open("w", encoding="utf-8") as f:
        json_dump({"format": SHOWN_FORMAT, "pictures": list[JsonValue](keys)}, f)


def read_shown(path: Path) -> tuple[str, ...]:
    """The source keys of `utsusemi lower`'s shown.json."""
    import json

    doc = json.loads(path.read_text(encoding="utf-8"))
    keys = doc.get("pictures") if isinstance(doc, dict) and doc.get("format") == SHOWN_FORMAT else None
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise HintsError(f"{path} is not a {SHOWN_FORMAT} document")
    return tuple(keys)


def jobs(
    shown: Sequence[str], jp: Pictures, en: Pictures, sources: Sequence[picture_sources.Source], key: ProfileKey
) -> tuple[Job, ...]:
    """A job per shown picture: the JP copy's loaded picture of that key, and the EN copy's picture of its name
    where pictures.json's decision takes the EN one."""
    by_key = {p.key: p for p in jp.by_name.values()}
    decided = {(s.group, s.name): s for s in sources}
    out = []
    for k in sorted(set(shown)):
        j = by_key.get(k)
        if j is None:
            raise HintsError(f"a shown picture {key_hash(k)} is no picture the JP copy loads")
        s = decided.get((j.entry.group, safe_name(j.entry.name, key)))
        if s is None or s.source == "jp":
            out.append(Job(k, j.category, "jp", (j.entry.archive, j.entry.index), None))
            continue
        e = en.by_name.get((j.entry.group, j.entry.name.lower()))
        if e is None:
            raise HintsError(f"a shown picture {key_hash(k)} takes the EN picture, which the EN copy does not load")
        text = (j.entry.archive, j.entry.index) if s.cls == "text" else None
        out.append(Job(k, j.category, "en", (e.entry.archive, e.entry.index), text))
    return tuple(out)


_CASCADE: list[cascade.Cascade] = []  # the worker's cascade, loaded once by `_init`


def _init(folder: Path) -> None:
    _CASCADE[:] = [faces.load(folder)]


def _decode(game: Path, entry: tuple[str, int]) -> picture_sources.Image:
    with Archive(game / entry[0]) as a:
        data, _, _ = unwrap(a.read(a.entries[entry[1]]))
    return picture.decode(data).rgba


def _row(job: tuple[Job, Path, Path]) -> Row:
    j, jp_game, en_game = job
    img = _decode(en_game if j.source == "en" else jp_game, j.entry)
    text = picture_sources.text_regions(_decode(jp_game, j.jp_entry), img) if j.jp_entry else ()
    return Row(key_hash(j.key), j.source, int(img.shape[1]), int(img.shape[0]), faces.detect(_CASCADE[0], img), text)


def run(todo: Sequence[Job], jp_game: Path, en_game: Path, folder: Path = faces.FACES_DIR) -> tuple[Row, ...]:
    """Every job's row, in key-hash order (the cascade loaded and checked against its pin in each worker)."""
    faces.load(folder)  # refused here, once, before any worker starts
    with lifetime.pool(max(1, min(len(todo), os.cpu_count() or 8)), _init, (folder,)) as ex:
        rows = list(ex.map(_row, [(j, jp_game, en_game) for j in todo], chunksize=4))
    return tuple(sorted(rows, key=lambda r: r.key))


def read_table(root: Path, name: str = TABLE) -> dict[str, framing.Hints] | None:
    """The profile's hints.json (or `name`, the Steam mode's table) by key hash (None: no table), validated against its
    schema."""
    import json

    p = root / name
    if not p.is_file():
        return None
    doc = json.loads(p.read_text(encoding="ascii"))
    bad = validate_hints(doc)
    if bad:
        raise HintsError(f"{name} is not a hints table: {bad[:3]}")
    out: dict[str, framing.Hints] = {}
    for r in doc["rows"]:
        out[r[0]] = framing.Hints(r[2], r[3], tuple(_box(b) for b in r[4]), tuple(_box(b) for b in r[5]))
    return out


def _box(b: list[int]) -> cascade.Box:
    return b[0], b[1], b[2], b[3]


def coverage(table: Mapping[str, framing.Hints] | None, shown_keys: Sequence[str]) -> list[str]:
    """The hints table against the pictures the IR shows: a shown picture without a row, or a row of no shown
    picture, means the table is not this IR's (`utsusemi align --shown` writes it again)."""
    if table is None:
        return [f"{TABLE}: no hints table in the profile (run `utsusemi align --shown` with lower's shown.json)"]
    want = {key_hash(k) for k in shown_keys}
    missing, stale = sorted(want - set(table)), sorted(set(table) - want)
    fix = "(run `utsusemi align --shown` with lower's shown.json)"
    return [f"{TABLE}: shown picture {h} has no row {fix}" for h in missing[:10]] + [
        f"{TABLE}: row {h} is no shown picture {fix}" for h in stale[:10]
    ]


def steam_coverage(
    table: Mapping[str, framing.Hints] | None, steam: Mapping[str, framing.Hints] | None, shown_keys: Sequence[str]
) -> list[str]:
    """The Steam mode's hints (`bgi.copyset`) against the pictures its IR shows: each shown picture has a row in
    hints.json (the same picture both copies hold) or in hints-steam.json, and every row of hints-steam.json is a shown
    picture's (hints.json keeps the HD mode's rows, which it does not show)."""
    fix = "(run tools/steamprofile.py write with both copies)"
    if steam is None:
        return [f"{STEAM_TABLE}: no Steam hints table in the profile {fix}"]
    want = {key_hash(k) for k in shown_keys}
    missing = sorted(want - set(table or {}) - set(steam))
    stale = sorted(set(steam) - want)
    return [f"{STEAM_TABLE}: shown picture {h} has no row {fix}" for h in missing[:10]] + [
        f"{STEAM_TABLE}: row {h} is no shown picture {fix}" for h in stale[:10]
    ]


def behind(doc: JsonObject, jp: Pictures, sources: Sequence[picture_sources.Source], key: ProfileKey) -> list[str]:
    """The hints table `doc` against pictures.json's decisions (`sources`): its rows name the copy a package takes each
    shown picture from, so a row behind a decision - the owner's choice made since the table was - would show the other
    picture. A row of no picture the JP copy loads is the coverage check's (`coverage`)."""
    decided = {(s.group, s.name): s.source for s in sources}
    want = {
        key_hash(p.key): decided.get((p.entry.group, safe_name(p.entry.name, key)), "jp") for p in jp.by_name.values()
    }
    table = doc["rows"]
    assert isinstance(table, list)
    late = [str(r[0]) for r in table if isinstance(r, list) and want.get(str(r[0]), r[1]) != r[1]]
    if not late:
        return []
    return [
        f"{TABLE}: {len(late)} shown pictures come from another copy than pictures.json decides "
        f"(the first: {late[0]}); the package would show the other picture: run `utsusemi align "
        "--shown` with lower's shown.json"
    ]


SAME_FRAME = frozenset({"bake-mask"})  # converter-made pictures drawn in their first source picture's frame
FLIPBOOK = (
    "flipbook"  # `flipbook:<patterns>,<interval>:<picture key>`: the picture cut into equal patterns side by side
)
OTHER_CLASS = "other_class"  # a source picture outside the still classes (a frame sequence's, a movie's): no row


def shown_hints(identity: str, table: Mapping[str, framing.Hints]) -> framing.Hints | str:
    """The hints of a picture a shot shows (an asset identity), or the kind of picture that has none (the facts name
    it): a source picture's own row (`OTHER_CLASS` without one: the table holds the still pictures); a converter-made
    picture's first source picture's row carried through its kind's geometry (ruling W4-R13) - a baked masked sprite
    (`bake-mask`) keeps its picture's frame (the lowering places the bake with the picture's own size and origin,
    `lower_objects._sprite`), a flipbook shows each of its patterns in turn in a frame one pattern wide (`_flipbook`,
    `_sprite_body`), so its boxes are the source's boxes clipped to each pattern's rectangle, moved into the pattern's
    frame; every other kind (`frames`, a frame sequence) keeps no hint."""
    if KEY.fullmatch(identity):
        return table.get(key_hash(identity)) or OTHER_CLASS
    kind, params, _ = identity.split(":", 2)
    sources = source_keys(identity)
    src = table.get(key_hash(sources[0])) if sources else None
    if src is None or kind not in SAME_FRAME | {FLIPBOOK}:
        return kind
    if kind in SAME_FRAME:
        return src
    n = int(params.split(",", 1)[0])
    if n < 1 or src.width % n:
        return kind  # a picture its pattern count does not divide (the lowering refuses one)
    w = src.width // n
    return framing.Hints(w, src.height, _patterns(src.faces, w, n), _patterns(src.text, w, n))


def _patterns(boxes: Sequence[cascade.Box], w: int, n: int) -> tuple[cascade.Box, ...]:
    """Boxes of a picture cut into `n` patterns `w` wide, clipped to each pattern and moved into its frame (sorted,
    each once)."""
    out: set[cascade.Box] = set()
    for x, y, bw, bh in boxes:
        for k in range(n):
            x0, x1 = max(x, k * w), min(x + bw, (k + 1) * w)
            if x1 > x0:
                out.add((x0 - k * w, y, x1 - x0, bh))
    return tuple(sorted(out))


def document(rows: Sequence[Row]) -> JsonObject:
    """profiles/subahibi/hints.json (see the module text)."""
    keys = [r.key for r in rows]
    if len(set(keys)) != len(keys):
        raise HintsError("two shown pictures with one key hash")
    return {
        "format": HINTS_FORMAT,
        "detector": faces.DETECTOR,
        "columns": list[JsonValue](HINTS_COLUMNS),
        "rows": [r.as_json() for r in sorted(rows, key=lambda r: r.key)],
    }


def counts(rows: Sequence[Row], categories: Mapping[str, str]) -> JsonObject:
    """Per picture category (`categories`: key hash -> category): pictures, those with no face found, faces, those
    with text regions."""
    c: dict[str, Counter[str]] = {}
    for r in rows:
        n = c.setdefault(categories[r.key], Counter())
        n["pictures"] += 1
        n["no_face"] += not r.faces
        n["faces"] += len(r.faces)
        n["text_pictures"] += bool(r.text)
    return {k: {f: v[f] for f in CLASS_COUNTS} for k, v in sorted(c.items())}
