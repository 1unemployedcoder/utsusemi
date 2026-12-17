# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The Steam mode's tables of the game profile (ruling LR-336; `utsusemi.bgi.copyset`, `utsusemi.bgi.steammap`), made
from both copies by the one who holds them; the Steam mode's conversion then needs the EN copy alone.

    steamprofile.py shots --game COPY --census-dir DIR --inventory CSV [--align DIR] --out DIR [--json]
    steamprofile.py write --hd DIR --steam DIR --jp JP --en EN --jp-inventory CSV --en-inventory CSV [--check] [--json]
    steamprofile.py identify --game EN [--inventory DIR] [--json]

`shots` runs passes 1-3 and pass 5 over one copy as the conversion runs them (the HD mode's JP copy with its alignment
folder, or the Steam mode's EN copy alone, told by `copyset`) and writes outside the repository what pass 5 found:
shots.json, shot-pictures.json (what each shot shows) and shown.json (the pictures the IR shows). `write` carries the
owner's cameras (framing.json) from the HD run's shots to the Steam run's (`steammap.carry`: by site through the token
streams aligned, then by content: each JP picture mapped to the EN picture of the same content - equal bytes, or the
same size and a thumbnail measure within THUMB_LIMIT), the movies' aspects to the EN copy's movies, and gives every
picture the Steam run shows that hints.json holds no row of a row of its own (the JP row of the same content where one
exists, its text regions included, else the face detector on the EN picture): framing-steam.json and hints-steam.json,
through the profile's validating writer. With `--check` it writes nothing and fails when a table differs from the
profile's: the one check of the two tables, declared its own (`profile_schema.TABLES`, ruling LR-366; align neither
compares nor removes them). `identify` (data-check.sh's Steam mode) refuses a copy that is not the EN copy the profile
knows (its scenario files, `copyset.identify`) and, with its inventory folder, an inventory whose pictures are not that
copy's (`copyset.check_decode`) or whose failures are other than the copy's own broken voices (`steam.BROKEN_VOICES`:
the inventory fails on them, the Steam mode leaves their lines silent). `write`'s report counts the shots carried and
those left to the default rule by reason, with their names (hashes and offsets only: a shot name is a unit's file hash
and an offset). Nothing printed names game data. Exit 0 ok, 1 a check failed, 2 usage, 3 a missing input."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from utsusemi import common
from utsusemi.bgi import census, copyset, decisions, hints, profile, profile_schema, scenario, steammap
from utsusemi.bgi.assets import KEY
from utsusemi.bgi.profiles.subahibi import steam
from utsusemi.ir.plan import Aspect

THUMB = (32, 24)  # the thumbnail's columns and rows (grey levels): the shot's composition, not its details
# the largest mean grey difference of two thumbnails of one content: a caption's text or a mosaic changes a small area
# (measured 2026-12-17 on the pictures both copies' shots show; the report lists each pair's distance above it)
THUMB_LIMIT = 6.0
STEAM_HINTS = "hints-steam.json"
STEAM_FRAMING = "framing-steam.json"


class FailedError(Exception):
    """A check that failed (exit 1)."""


def _shots(a: argparse.Namespace) -> dict[str, Any]:
    from utsusemi.cli import framing, textlayout
    from utsusemi.cli.ir import lowered
    from utsusemi.psp import target

    game_dir = common.existing(a.game, "game copy", folder=True)
    out = common.outside_repo(a.out)
    out.mkdir(parents=True, exist_ok=True)
    game, resolver = lowered(game_dir, Path(a.census_dir), common.existing(a.inventory, "inventory entries"))
    align = common.existing(a.align, "alignment folder", folder=True) if a.align else None
    if (game.copy == "en") != (align is None):
        raise SystemExit("steamprofile shots: --align with the JP copy only")
    texts, _, _ = textlayout.run_text(game, align)
    layouts, _, _ = textlayout.run_layout(game, texts, Path(a.fonts))
    _, facts, bad = framing.run(game, layouts, resolver, target.psp_target(Path(a.fonts)), out)
    hints.write_shown(out / "shown.json", hints.shown({n: ul.unit for n, ul in layouts.items()}, resolver))
    return {"copy": game.copy, "shots": facts.get("shots"), "out": str(out), "findings": len(bad)}


@dataclass(frozen=True)
class Row:
    archive: str
    index: int
    group: str
    name: str
    category: str
    width: int
    height: int
    content: str
    key: str


def _rows(path: Path) -> dict[str, Row]:
    out: dict[str, Row] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("key"):
                out[r["key"]] = Row(
                    r["archive"],
                    int(r["index"]),
                    r["group"],
                    r["name"].lower(),
                    r["category"],
                    int(r["width"] or 0),
                    int(r["height"] or 0),
                    r["content_sha256"],
                    r["key"],
                )
    return out


def _thumb(game: Path, row: Row) -> Any:
    import numpy as np

    img = hints._decode(game, (row.archive, row.index)).astype(np.float64)
    grey = img[..., :3].mean(axis=2) * (img[..., 3] / 255.0 if img.shape[2] == 4 else 1.0)
    cols, rows = THUMB
    h, w = grey.shape[0] // rows * rows, grey.shape[1] // cols * cols
    return grey[:h, :w].reshape(rows, h // rows, cols, w // cols).mean(axis=(1, 3))


class Pictures:
    """JP source keys -> the EN key of the same content (see the module text), measured as asked."""

    def __init__(self, jp: Path, en: Path, jp_rows: Mapping[str, Row], en_rows: Mapping[str, Row]) -> None:
        self.jp, self.en = jp, en
        self.jp_rows = jp_rows
        self.en_by_name = {(r.group, r.name): r for r in en_rows.values()}
        self.memo: dict[str, str | None] = {}
        self.distances: dict[str, float] = {}  # key hash of the JP picture -> thumbnail distance (pairs measured)

    def key(self, k: str) -> str | None:
        if k in self.memo:
            return self.memo[k]
        j = self.jp_rows.get(k)
        e = self.en_by_name.get((j.group, j.name)) if j is not None else None
        got: str | None = None
        if j is not None and e is not None and j.width == e.width and j.height == e.height:
            if j.content == e.content:
                got = e.key
            elif j.width and j.height:
                import numpy as np

                d = float(np.abs(_thumb(self.jp, j) - _thumb(self.en, e)).mean())
                self.distances[common.key_hash(k)] = round(d, 3)
                got = e.key if d <= THUMB_LIMIT else None
        self.memo[k] = got
        return got

    def identity(self, ident: str) -> str | None:
        """A JP asset identity (a source key, or a derived key naming source keys) with its keys mapped (None: one has
        no EN picture of the same content)."""
        out = ident
        for k in hints.source_keys(ident):
            en = self.key(k)
            if en is None:
                return None
            out = out.replace(k, en)
        return out

    def seen(self, s: str) -> str | None:
        v = json.loads(s)
        ident = self.identity(v[0])
        if ident is None:
            return None
        v[0] = ident
        return json.dumps(v, separators=(",", ":"))


def _read_seen(folder: Path) -> dict[str, frozenset[str]]:
    doc = json.loads((folder / "shot-pictures.json").read_text(encoding="utf-8"))
    return {n: frozenset(v) for n, v in doc["shots"].items()}


def _units(jp: Path, en: Path) -> dict[str, dict[int, int]]:
    a = {common.name_hash(n): scenario.parse(p) for _, n, p in census.scenario_entries(jp)}
    b = {common.name_hash(n): scenario.parse(p) for _, n, p in census.scenario_entries(en)}
    return {u: steammap.offsets(a[u], b[u]) for u in sorted(set(a) & set(b))}


def _movies(jp_rows: Mapping[str, Row], en_rows: Mapping[str, Row]) -> dict[str, Aspect]:
    """The owner's movie aspects carried to the EN movies: by the archive a movie's load names (its own name, or the
    EN copy's archive steam.MOVIE_ALIASES sends it to)."""
    aspects = decisions.read_movies(profile.PROFILE_DIR)
    en_by_archive = {common.name_hash(r.archive): r for r in en_rows.values() if r.category == "movie"}
    out: dict[str, Aspect] = {}
    for r in jp_rows.values():
        if r.category != "movie" or common.key_hash(r.key) not in aspects:
            continue
        arch = common.name_hash(r.archive)
        e = en_by_archive.get(steam.MOVIE_ALIASES.get(arch, arch))
        if e is not None:
            out[common.key_hash(e.key)] = aspects[common.key_hash(r.key)]
    return out


def _write(a: argparse.Namespace) -> dict[str, Any]:
    from utsusemi.ir.framing import Camera

    owned = profile_schema.owned(profile_schema.STEAMPROFILE, (STEAM_FRAMING, STEAM_HINTS))
    if owned:  # the profile's declared writers (ruling LR-366): this check covers exactly the tables declared its own
        raise FailedError(f"the profile's declared writers: {owned}")
    jp, en = (common.existing(p, "copy", folder=True) for p in (a.jp, a.en))
    if copyset.mode(jp, en) is not copyset.Mode.HD:
        raise SystemExit("steamprofile write: --jp the JP copy, --en the EN copy")
    hd, st = (common.existing(p, "shots folder", folder=True) for p in (a.hd, a.steam))
    jp_rows = _rows(common.existing(a.jp_inventory, "JP inventory entries"))
    en_rows = _rows(common.existing(a.en_inventory, "EN inventory entries"))
    pics = Pictures(jp, en, jp_rows, en_rows)
    full = decisions.read_full(profile.PROFILE_DIR)
    if full is None:
        raise FailedError("framing.json: no decisions to carry")
    decided, alone = full
    jp_seen, en_seen = _read_seen(hd), _read_seen(st)
    carried = steammap.carry(jp_seen, en_seen, _units(jp, en), pics.seen, decided.get)
    cams: dict[str, Camera] = {n: decided[j] for n, j in carried.taken.items() if j in decided}
    lone = frozenset(n for n, j in carried.taken.items() if j in alone)
    framing_doc = decisions.document(cams, lone, _movies(jp_rows, en_rows))
    hints_doc, hint_counts = _hints(pics, en, en_rows, hints.read_shown(st / "shown.json"))
    problems: list[str] = []
    for rel, doc in ((STEAM_FRAMING, framing_doc), (STEAM_HINTS, hints_doc)):
        if a.check:
            p = profile.PROFILE_DIR / rel
            if not p.is_file() or p.read_text(encoding="ascii") != profile.dumps(doc):
                problems.append(f"{rel} differs from what both copies give (steamprofile.py write)")
        else:
            profile.write(rel, doc)
    reasons: dict[str, int] = {}
    for why in carried.default.values():
        reasons[why] = reasons.get(why, 0) + 1
    over = {k: d for k, d in sorted(pics.distances.items()) if d > THUMB_LIMIT}
    result = {
        "shots": {"hd": len(jp_seen), "steam": len(en_seen)},
        "carried": len(cams),
        "carried_by_content_alone": len(carried.by_content),
        "default": {"total": len(carried.default), "by_reason": reasons, "shots": sorted(carried.default)},
        "dropped_hd_decisions": len(carried.dropped),
        "movies": len(_movies(jp_rows, en_rows)),
        "hints": hint_counts,
        "thumbnails": {"measured": len(pics.distances), "limit": THUMB_LIMIT, "over": over},
        "check": bool(a.check),
        "problems": problems,
    }
    if problems:
        raise FailedError(json.dumps(result))
    return result


def _hints(pics: Pictures, en: Path, en_rows: Mapping[str, Row], shown: tuple[str, ...]) -> tuple[Any, dict[str, int]]:
    """hints-steam.json: a row for every picture the Steam run shows that hints.json holds none of (see the module
    text), and its counts by how it was made."""
    table = json.loads((profile.PROFILE_DIR / hints.TABLE).read_text(encoding="ascii"))
    have = {r[0]: r for r in table["rows"]}
    rows: dict[str, list[Any]] = {}
    jobs: list[hints.Job] = []
    counts = {"shown": len(shown), "in_hints_json": 0, "from_jp_row": 0, "detected": 0}
    en_to_jp: dict[str, str] = {}
    for k, en_key in pics.memo.items():
        if en_key is not None:
            en_to_jp.setdefault(en_key, k)
    for k in shown:
        h = common.key_hash(k)
        if h in have:
            counts["in_hints_json"] += 1
            continue
        jk = en_to_jp.get(k)
        jrow = have.get(common.key_hash(jk)) if jk is not None else None
        if jrow is not None:
            rows[h] = [h, "en", *jrow[2:]]
            counts["from_jp_row"] += 1
            continue
        r = en_rows.get(k)
        if r is None or not KEY.fullmatch(k):
            raise FailedError(f"a shown picture {h} is no picture of the EN copy")
        jobs.append(hints.Job(k, r.category, "en", (r.archive, r.index), None))
    for got in hints.run(jobs, en, en):
        rows[got.key] = list(got.as_json()) if isinstance(got.as_json(), list) else []  # type: ignore[arg-type]
        counts["detected"] += 1
    doc = hints.document([_row_of(v) for _, v in sorted(rows.items())])
    return doc, counts


def _row_of(v: list[Any]) -> hints.Row:
    faces = tuple((b[0], b[1], b[2], b[3]) for b in v[4])
    text = tuple((b[0], b[1], b[2], b[3]) for b in v[5])
    return hints.Row(v[0], v[1], v[2], v[3], faces, text)


def _identify(a: argparse.Namespace) -> dict[str, Any]:
    game = common.existing(a.game, "game copy", folder=True)
    try:
        label = copyset.identify(game)
        if label != "en":
            raise copyset.CopyError(f"{game} is the JP copy: the Steam mode takes the EN copy alone")
        if a.inventory is None:
            return {"copy": label}
        inv = common.existing(a.inventory, "inventory folder", folder=True)
    except copyset.CopyError as e:
        raise FailedError(str(e)) from e
    if problems := copyset.steam_inventory_problems(inv):
        raise FailedError("; ".join(problems))
    broken = sorted(common.key_hash(r.key) for r in _failed(inv / "entries.csv"))
    return {"copy": label, "decode": "the profile's", "known_broken": broken}


def _failed(path: Path) -> list[Row]:
    with path.open(encoding="utf-8", newline="") as f:
        return [Row("", 0, "", "", "", 0, 0, "", r["key"]) for r in csv.DictReader(f) if r["status"] == "error"]


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="steamprofile.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("shots")
    s.add_argument("--game", required=True)
    s.add_argument("--census-dir", required=True)
    s.add_argument("--inventory", required=True)
    s.add_argument("--align")
    s.add_argument("--fonts", default=str(common.REPO_ROOT / ".tools" / "fonts"))
    s.add_argument("--out", required=True)
    s.add_argument("--json", action="store_true")
    w = sub.add_parser("write")
    for opt in ("--hd", "--steam", "--jp", "--en", "--jp-inventory", "--en-inventory"):
        w.add_argument(opt, required=True)
    w.add_argument("--check", action="store_true")
    w.add_argument("--json", action="store_true")
    i = sub.add_parser("identify")
    i.add_argument("--game", required=True)
    i.add_argument("--inventory")
    i.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        result = {"shots": _shots, "write": _write, "identify": _identify}[a.cmd](a)
        code = 0
    except FailedError as e:
        result, code = {"failed": str(e)}, 1
    except common.MissingInput as e:  # type: ignore[attr-defined]
        result, code = {"missing_input": str(e)}, 3
    doc = {"command": f"steamprofile {a.cmd}", "ok": code == 0, "exit": code, "result": result}
    print(json.dumps(doc, sort_keys=True, indent=None if a.json else 1))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
