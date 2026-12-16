# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Inventory of one game copy: every archive, every entry decoded (or the
failure recorded with its reason), classified and summed up.

A copy the port takes only part of is checked only for that part: with
`skip_audio` (a reason) every BW sound is identified by its header magic and
listed as not consumed, without decoding it - the EN copy, from which the port
takes text (and later pictures) but no sound, which comes from the JP copy.

Every entry gets its lookup groups, the SHA-256 of its decoded content and, unless it is shadowed, its
source asset key (utsusemi.bgi.assets, ADR-0090): the engine looks a name up only in the archives of
what its command names (an archive pattern, or one archive), in name order, the first entry counting;
an entry no load reaches first is shadowed (`shadowed_by` names the copy loaded instead) and gets no key.
A non-ASCII entry name is labelled in its key by its hash under the profile's key (utsusemi.bgi.profile:
derived from the JP copy's scenario files, whichever copy is inventoried; its check value is recorded).

The decode pass of the inventory also gives the copy's decode digest (utsusemi.bgi.decode_digest,
INV-CONV-5): a CompressedBG picture's content hash is its item, a BF_Movie's record lists its frames'
items (`frame_sha256`); inventory.json `decode` holds the digest, its counts per kind and the build of
the extension that decoded it, which `utsusemi align` records in the game profile or checks against it.

The records are the entries of inventory.json, a JSON document at the output boundary (`JsonObject`);
the command line reads the typed totals (`Inventory`).

Outputs (all in `out`, never in the repository):
  inventory.json  everything: files, archives, per-entry records, summary
  entries.csv     one row per entry
  failures.csv    the entries that did not decode (empty file = none)
  summary.md      the tables for reading (utsusemi.bgi.inventory_md)
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import struct
import zlib
from collections import Counter, defaultdict
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from ..common import ConverterError, JsonObject, JsonValue, as_json, as_json_object, name_hash
from . import assets, bfmovie, decode_digest, inventory_md, movie, picture, scenario, sound
from .arc import Archive, ArchiveError, Entry, sniff
from .layers import unwrap
from .profile import ProfileKey
from .profiles.subahibi import archives as rule

# ---- classification -------------------------------------------------------------------------

_SPRITE = re.compile(r"^([a-z]{2,3})(\d{4})([a-z]?)(_l)?$")
_EV = re.compile(r"^(ev\d{4})(.*)$")
_BG = re.compile(r"^(bg\d{4})(.*)$")
_SCREEN = re.compile(r"^(\d+(-\d+)?_.*|logo\d*|warning\d*|ed\d.*|black.*|white|.*_select-\d+)$")
_VOICE = re.compile(r"^([a-z]+)_\d{6}")


def _cg_class(n: str) -> tuple[str, str] | None:
    """Backgrounds, event CGs and special CGs, with their large `_l` versions."""
    if m := _BG.match(n):
        return "background", "large" if m.group(2).endswith("_l") else "base"
    if _EV.match(n):
        return "event_cg", "large" if n.endswith("_l") else "variant"
    if re.match(r"^sp\d{3,4}", n):
        return "special_cg", "large" if n.endswith("_l") else "variant"
    return None


def classify_picture(name: str, archive: str, bpp: int) -> tuple[str, str]:
    n = name.lower()
    if bpp == 8:
        return "rule_mask", "transition_map" if re.match(r"^map\d", n) else "mask"
    if name_hash(archive) == rule.SYSTEM_PICTURES or n.startswith("sg"):
        return "ui", "system"
    if cg := _cg_class(n):
        return cg
    if n.startswith("day"):
        return "date_card", ""
    if re.fullmatch(r"scene\d+|tum\d+-\d+", n):
        return "caption", ""
    if (m := _SPRITE.match(n)) and m.group(1) not in ("bg", "ev", "sp", "map"):
        return "sprite", "large" if m.group(4) else "base"
    if _SCREEN.match(n):
        return "screen", ""
    return "effect", ""


def classify_audio(name: str, archive: str) -> tuple[str, str]:
    a = archive.lower()
    if a.startswith("data031"):
        return "system_voice", ""
    if a.startswith("data040"):
        m = _VOICE.match(name.lower())
        return "voice", m.group(1) if m else ""
    if a.startswith("data0500"):
        return "bgm", ""
    if a.startswith("data038") or a.startswith("data0501"):
        return "se", ""
    n = name.lower()
    if n.startswith("bgm"):
        return "bgm", ""
    if n.startswith("se"):
        return "se", ""
    if m := _VOICE.match(n):
        return "voice", m.group(1)
    return "audio_other", ""


# ---- one entry ---------------------------------------------------------------------------------


def _alpha_stats(raw: bytes, w: int, h: int, bpp: int) -> JsonObject:
    if bpp != 32:
        return {}
    a = np.frombuffer(raw, dtype=np.uint8, offset=picture.RAW_HEADER).reshape(h, w, 4)[..., 3]
    total = a.size
    opaque = int(np.count_nonzero(a == 255))
    clear = int(np.count_nonzero(a == 0))
    out: JsonObject = {
        "alpha_min": int(a.min()),
        "alpha_max": int(a.max()),
        "opaque_frac": round(opaque / total, 4),
        "transparent_frac": round(clear / total, 4),
    }
    if clear < total:
        rows = np.flatnonzero(a.any(axis=1))
        cols = np.flatnonzero(a.any(axis=0))
        out["bbox"] = [int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1]
    return out


class InventoryError(ConverterError):
    """An entry no decoder identifies, a copy whose source keys break INV-DATA-7, or a record without the
    field the summary reads."""


def _field(r: JsonObject, k: str) -> JsonValue:
    if k not in r:
        raise InventoryError(f"inventory record without {k!r}: {r.get('archive')}#{r.get('index')}")
    return r[k]


def _str(r: JsonObject, k: str) -> str:
    v = _field(r, k)
    if not isinstance(v, str):
        raise InventoryError(f"inventory field {k!r} is not a string: {v!r:.40}")
    return v


def _int(r: JsonObject, k: str) -> int:
    v = _field(r, k)
    if isinstance(v, bool) or not isinstance(v, int):
        raise InventoryError(f"inventory field {k!r} is not an integer: {v!r:.40}")
    return v


def _num(r: JsonObject, k: str) -> float:
    v = _field(r, k)
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise InventoryError(f"inventory field {k!r} is not a number: {v!r:.40}")
    return float(v)


def _obj(v: JsonValue) -> JsonObject:
    if not isinstance(v, dict):
        raise InventoryError(f"inventory value is not an object: {v!r:.40}")
    return v


def _objs(v: JsonValue) -> list[JsonObject]:
    return [_obj(x) for x in v] if isinstance(v, list) else []


# what decoding malformed game data raises: our decoders' errors (all ValueError), struct and index
# errors of short data, missing keys, and the file and zlib layers; anything else is a bug and stops
DECODE_ERRORS = (ValueError, struct.error, IndexError, KeyError, OSError, zlib.error)


def _picture_rec(rec: JsonObject, data: bytes, entry: Entry, arc: Archive) -> None:
    if data.startswith(picture.CBG_MAGIC):
        info = picture.cbg_header(data)
        if info is None:
            raise picture.PictureError("CompressedBG header too short")
        rec["format"] = f"cbg{info.version or 1}"
    else:
        rec["format"] = "raw-picture"
    raw = picture.decode_raw_bytes(data)
    hdr = picture.raw_header(raw)
    if hdr is None:
        raise picture.PictureError("decoded picture has an inconsistent size")
    w, h, bpp, e0, e1 = hdr
    rec.update(width=w, height=h, bpp=bpp, extra0=e0, extra1=e1, pixel_bytes=len(raw) - picture.RAW_HEADER)
    rec["content_sha256"] = assets.digest(raw)  # a picture's decoded content: its pixels with their header
    rec.update(_alpha_stats(raw, w, h, bpp))
    rec["category"], rec["subcategory"] = classify_picture(entry.name, arc.path.name, bpp)


def _bw_rec(rec: JsonObject, data: bytes, audio_class: tuple[str, str], deep_audio: bool) -> None:
    rec["format"] = "bw"
    a = sound.analyse(data)
    rec.update(
        codec=a["codec_name"],
        rate=a["rate"],
        channels=a["channels"],
        frames=a["frames"],
        duration_s=a["duration_s"],
        loop_flag=a["loop_flag"],
        loop_start=a["loop_start"],
        ogg_pages=a["ogg_pages"],
        ogg_bytes=len(data) - sound.BW_HEADER,
    )
    rec["category"], rec["subcategory"] = audio_class  # (after the header checks: a failure is undecoded)
    if deep_audio:
        err = movie.decode_ogg_clean(data[sound.BW_HEADER :])
        if err:
            raise sound.SoundError(f"Vorbis decode: {err}")
        rec["pcm_decode"] = "clean"


def _bfmovie_rec(rec: JsonObject, data: bytes) -> None:
    rec["format"] = "bf_movie"
    h = bfmovie.parse(data)
    items: list[JsonValue] = [item.hex() for item in decode_digest.frame_items(data)]  # every frame decoded
    n = len(items)
    rec["frame_sha256"] = items  # the decode digest's items (utsusemi.bgi.decode_digest)
    rec.update(
        width=h.width,
        height=h.height,
        bpp=h.bpp,
        bfm_type=hex(h.type),
        fps=h.fps,
        frames=h.frames,
        keyframe_interval=h.keyframe_interval,
        frames_decoded=n,
    )
    rec["category"] = "frame_sequence"


def _payload_rec(rec: JsonObject, data: bytes, entry: Entry, arc: Archive, opts: tuple[bool, str | None]) -> None:
    """The record of a payload with its layers removed, by its format."""
    deep_audio, skip_audio = opts
    if data.startswith(picture.CBG_MAGIC) or picture.raw_header(data) is not None:
        _picture_rec(rec, data, entry, arc)
        return
    rec["content_sha256"] = assets.digest(data)  # any other payload: its storage layers removed
    if sound.is_bw(data) and skip_audio:
        rec["format"] = "bw"
        rec["status"] = "not-consumed"
        rec["reason"] = skip_audio
        rec["category"], rec["subcategory"] = classify_audio(entry.name, arc.path.name)
    elif sound.is_bw(data):
        _bw_rec(rec, data, classify_audio(entry.name, arc.path.name), deep_audio)
    elif bfmovie.is_bfmovie(data):
        _bfmovie_rec(rec, data)
    elif scenario.is_scenario(data):
        rec["format"] = "scenario"
        f = scenario.parse(data)
        rec.update(tokens=len(f.tokens), imports=len(f.imports), exports=len(f.exports), strings_bytes=len(f.strings))
        rec["category"] = "scenario"
    elif entry.name.lower().endswith("._bp"):
        rec["format"] = "program"
        rec.update(as_json_object(scenario.parse_program(data)))
        rec["category"] = "program"
    else:
        raise InventoryError(f"{arc.path.name}#{entry.index}: unidentified payload (first bytes {data[:16].hex()})")


def examine(
    arc: Archive, entry: Entry, deep_audio: bool, full_movie: bool, skip_audio: str | None = None
) -> JsonObject:
    rec: JsonObject = {
        "archive": arc.path.name,
        "index": entry.index,
        "name": entry.name,
        "offset": entry.offset,
        "stored_size": entry.size,
        "layers": "",
        "format": "",
        "category": "",
        "subcategory": "",
        "status": "ok",
        "error": "",
    }
    try:
        head = arc.head(entry, 64)
        mk = movie.kind(head)
        if mk:  # big plain entries: probed in place, never copied
            rec["format"] = mk
            rec["category"] = "movie"
            rec["movie"] = as_json(movie.probe(arc.path, entry.offset, entry.size, full_decode=full_movie))
            rec["content_sha256"] = arc.sha256(entry)  # a plain entry: its content is what is stored
            return rec
        data, layers, linfo = unwrap(arc.read(entry))
        rec["layers"] = "+".join(layers)
        if linfo is not None:
            rec["layer_info"] = {"bse": linfo.as_json()}
        rec["decoded_size"] = len(data)
        _payload_rec(rec, data, entry, arc, (deep_audio, skip_audio))
    except DECODE_ERRORS as exc:  # every failure of the data is recorded with its reason
        rec["status"] = "error"
        rec["error"] = f"{type(exc).__name__}: {exc}"
        if not rec["category"]:
            rec["category"] = "undecoded"
    return rec


# ---- the copy ---------------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    return h.hexdigest()


def _other_kind(path: Path) -> str:
    with path.open("rb") as f:
        head = f.read(16)
    if head.startswith(b"MZ"):
        return "windows-executable (never run)"
    if head.startswith(b"SDC FORMAT 1.00"):
        return "SDC data (BGI global database)"
    if path.suffix.lower() in (".txt", ".lst"):
        return "text"
    return "unknown"


@dataclass(frozen=True)
class Failure:
    """An entry (or an archive) that did not decode, with the decoder's reason."""

    archive: str
    name: str
    error: str


@dataclass(frozen=True)
class Totals:
    """The counts of a copy's inventory (inventory.json `totals`)."""

    archives: int
    entries: int
    decoded: int
    failures: int
    not_consumed: int
    stored_bytes: int
    shadowed_entries: int
    shadowed_same_content: int
    duplicate_names_inside_archives: Mapping[str, int]
    names_in_several_groups: int
    keys: int
    profile_key_check: str


@dataclass(frozen=True)
class Inventory:
    """A copy's inventory: the document written (inventory.json), its totals, its failures, the files that
    are no archives (zero-filled dummies), with --skip-audio the counts not consumed by category, and the
    copy's decode digest (utsusemi.bgi.decode_digest, INV-CONV-5)."""

    doc: JsonObject
    totals: Totals
    failures: tuple[Failure, ...]
    skipped_files: tuple[str, ...]
    not_consumed: Mapping[str, int] | None
    decode: decode_digest.CopyDigest


def _files(game: Path) -> tuple[list[Archive], JsonObject]:
    """The copy's archives opened, and the document parts about its files: other files, skipped dummies,
    archives that failed to open, failures."""
    archives: list[Archive] = []
    archive_info: list[JsonValue] = []
    skipped: list[JsonValue] = []
    other: list[JsonValue] = []
    failures: list[JsonValue] = []
    for p in sorted(game.iterdir()):
        if p.is_dir():
            other.append({"name": p.name + "/", "kind": "directory", "entries": sum(1 for _ in p.iterdir())})
            continue
        if p.suffix.lower() != ".arc":
            other.append({"name": p.name, "size": p.stat().st_size, "kind": _other_kind(p)})
            continue
        kind = sniff(p)
        size = p.stat().st_size
        if kind == "zero-dummy":
            reason = f"every one of its {size} bytes is 0x00: a placeholder, not an archive"
            skipped.append({"name": p.name, "size": size, "reason": reason})
        elif kind == "unknown":
            failures.append({"archive": p.name, "name": "", "error": "not a BGI archive (unknown magic)"})
            archive_info.append({"name": p.name, "size": size, "kind": "unknown"})
        else:
            try:
                archives.append(Archive(p))
            except ArchiveError as exc:
                failures.append({"archive": p.name, "name": "", "error": f"ArchiveError: {exc}"})
                archive_info.append({"name": p.name, "size": size, "kind": kind, "error": str(exc)})
    return archives, {"archives": archive_info, "skipped_files": skipped, "other_files": other, "failures": failures}


def run_inventory(
    game: Path,
    out: Path,
    key: ProfileKey,
    deep_audio: bool = True,
    full_movie: bool = True,
    workers: int | None = None,
    skip_audio: str | None = None,
) -> Inventory:
    """The inventory of a copy into `out` (see the module text); `key` labels non-ASCII entry names."""
    game = Path(game)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    movie.require_tools()
    workers = workers or max(4, (os.cpu_count() or 8))
    archives, parts = _files(game)
    with ThreadPoolExecutor(workers) as ex:
        hashes = dict(zip([a.path.name for a in archives], ex.map(_sha256, [a.path for a in archives]), strict=True))
        jobs = [(a, e) for a in archives for e in a.entries]
        records = list(ex.map(lambda ae: examine(ae[0], ae[1], deep_audio, full_movie, skip_audio), jobs, chunksize=8))
    listings = [assets.listing(a) for a in archives]
    archive_info = _objs(parts["archives"])
    for a in archives:
        info: JsonObject = {
            "name": a.path.name,
            "size": a.size,
            "kind": a.kind,
            "entries": len(a.entries),
            "sha256": hashes[a.path.name],
        }
        archive_info.append(info | as_json_object(a.layout_report()))
        a.close()
    archive_info.sort(key=lambda d: _str(d, "name"))
    shadow = _keys(listings, records, key)
    failures = [*_objs(parts["failures"])]
    failures += [
        {"archive": r["archive"], "name": r["name"], "error": r["error"]} for r in records if r["status"] == "error"
    ]
    skipped_kinds = Counter(_str(r, "category") for r in records if r["status"] == "not-consumed")
    totals = Totals(
        len(archives),
        len(records),
        sum(1 for r in records if r["status"] == "ok"),
        len(failures),
        sum(skipped_kinds.values()),
        sum(_int(r, "stored_size") for r in records),
        shadow.shadowed,
        shadow.same_content,
        shadow.inside,
        shadow.several_groups,
        shadow.keys,
        key.check_value(),
    )
    not_consumed = dict(sorted(skipped_kinds.items())) if skip_audio else None
    decode = decode_digest.of_records(records)  # the records are in the copy's archive order
    doc = as_json_object(
        {
            "game": str(game),
            "options": {"deep_audio": deep_audio, "full_movie_decode": full_movie, "skip_audio": skip_audio},
            "archives": archive_info,
            "skipped_files": parts["skipped_files"],
            "other_files": parts["other_files"],
            "totals": asdict(totals),
            "decode": decode_digest.inventory_entry(decode),
            "summary": summarize(records),
            "failures": failures,
            "not_consumed": {"reason": skip_audio, "by_category": not_consumed} if skip_audio else None,
            "entries": records,
        }
    )
    write_outputs(out, doc)
    return Inventory(
        doc,
        totals,
        tuple(Failure(_str(f, "archive"), _str(f, "name"), _str(f, "error")) for f in failures),
        tuple(_str(x, "name") for x in _objs(parts["skipped_files"])),
        not_consumed,
        decode,
    )


@dataclass(frozen=True)
class Shadowing:
    """The copy's lookup by group (utsusemi.bgi.assets): shadowed copies, how many equal the copy loaded
    instead, duplicate names inside one archive, names held by several groups, source keys given."""

    shadowed: int
    same_content: int
    inside: Mapping[str, int]
    several_groups: int
    keys: int


def _keys(listings: list[assets.Listing], records: list[JsonObject], key: ProfileKey) -> Shadowing:
    """Groups, shadowing and source key of every record (in place); the key table must hold (INV-DATA-7:
    a duplicate key or a key of a shadowed entry fails the inventory)."""
    catalog = assets.Catalog.build(listings)
    at = {(e.archive, e.index): e for e in catalog.entries}
    rec_of = {(_str(r, "archive"), _int(r, "index")): r for r in records}
    keys: dict[assets.Located, str] = {}
    same = 0
    inside: Counter[str] = Counter()
    for r in records:
        e = at[(_str(r, "archive"), _int(r, "index"))]
        r["group"] = "+".join(e.groups)
        content = r.get("content_sha256")
        if e in catalog.shadowed:
            first = catalog.shadowed[e]
            r["shadowed_by"] = first.ref
            same += isinstance(content, str) and content == rec_of[(first.archive, first.index)].get("content_sha256")
            inside[e.archive] += first.archive == e.archive
        elif isinstance(content, str):
            keys[e] = assets.source_key(e, content, key.text_hash(e.name))
            r["key"] = keys[e]
    try:
        assets.KeyTable.build(catalog, keys)
    except assets.AssetError as exc:
        raise InventoryError(f"source keys: {exc}") from exc
    groups: dict[str, set[str]] = defaultdict(set)
    for e in catalog.entries:
        groups[e.name.lower()].add(e.group)
    return Shadowing(
        len(catalog.shadowed),
        same,
        {k: v for k, v in sorted(inside.items()) if v},
        sum(1 for g in groups.values() if len(g) > 1),
        len(keys),
    )


# ---- summary -----------------------------------------------------------------------------------


def _categories(ok: list[JsonObject]) -> JsonObject:
    """Per category: entries, stored bytes, decoded pixel bytes, pixels, duration, Ogg bytes."""
    cats: dict[str, dict[str, float]] = {}
    for r in ok:
        c = cats.setdefault(
            _str(r, "category"),
            {"entries": 0, "stored_bytes": 0, "pixel_bytes": 0, "pixels": 0, "duration_s": 0.0, "ogg_bytes": 0},
        )
        c["entries"] += 1
        c["stored_bytes"] += _int(r, "stored_size")
        if "pixel_bytes" in r:
            c["pixel_bytes"] += _int(r, "pixel_bytes")
            c["pixels"] += _int(r, "width") * _int(r, "height")
        if "duration_s" in r:
            c["duration_s"] = round(c["duration_s"] + _num(r, "duration_s"), 3)
            c["ogg_bytes"] += _int(r, "ogg_bytes")
        if r["category"] == "movie":
            d = _obj(r["movie"]).get("duration_s")
            c["duration_s"] = round(c["duration_s"] + (float(d) if isinstance(d, int | float) else 0.0), 3)
    return {k: {f: (v if f == "duration_s" else int(v)) for f, v in c.items()} for k, c in sorted(cats.items())}


def _voices(ok: list[JsonObject]) -> JsonObject:
    voices = [r for r in ok if r["category"] == "voice"]
    files: Counter[str] = Counter()
    seconds: dict[str, float] = defaultdict(float)
    for r in voices:
        who = _str(r, "subcategory") or "?"
        files[who] += 1
        seconds[who] += _num(r, "duration_s")
    return {
        "files": len(voices),
        "duration_s": round(sum(_num(r, "duration_s") for r in voices), 3),
        "by_character": {
            k: {"files": files[k], "duration_s": round(seconds[k], 1)}
            for k in sorted(seconds, key=lambda k: -seconds[k])
        },
    }


def _bgm(r: JsonObject) -> JsonObject:
    return {
        "name": r["name"],
        "archive": r["archive"],
        "duration_s": round(_num(r, "duration_s"), 3),
        "loop": r["loop_flag"],
        "loop_start_frames": r["loop_start"],
        "loop_start_s": round(_num(r, "loop_start") / _num(r, "rate"), 3),
        "rate": r["rate"],
        "channels": r["channels"],
    }


def _sequence(r: JsonObject) -> JsonObject:
    keys = ("name", "archive", "width", "height", "bpp")
    return {k: r[k] for k in keys} | {"type": r["bfm_type"], "fps": r["fps"], "frames": r["frames"]}


def summarize(records: list[JsonObject]) -> JsonObject:
    ok = [r for r in records if r["status"] == "ok"]

    def dims(cat: str) -> list[JsonValue]:
        cnt = Counter(
            (_int(r, "width"), _int(r, "height"), _int(r, "bpp")) for r in ok if r["category"] == cat and "width" in r
        )
        return [[w, h, b, n] for (w, h, b), n in cnt.most_common(8)]

    ev = [r for r in ok if r["category"] == "event_cg"]
    sprites = [r for r in ok if r["category"] == "sprite"]
    spr_chars = Counter(_base(_SPRITE, _str(r, "name")) for r in sprites)
    audio_formats = Counter((_int(r, "rate"), _int(r, "channels")) for r in ok if r.get("format") == "bw")
    movies = [
        {"name": r["name"], "archive": r["archive"], "stored_size": r["stored_size"]} | _obj(r["movie"])
        for r in ok
        if r["category"] == "movie"
    ]
    pictures = [r for r in ok if "width" in r]
    bgm: list[JsonValue] = [_bgm(r) for r in sorted(ok, key=lambda r: str(r["name"])) if r["category"] == "bgm"]
    largest = sorted(pictures, key=lambda r: -(_int(r, "width") * _int(r, "height")))[:10]
    return {
        "categories": _categories(ok),
        "picture_dims": {c: dims(c) for c in sorted({_str(r, "category") for r in pictures})},
        "event_cg": {
            "pictures": len(ev),
            "bases": len({_base(_EV, _str(r, "name")) for r in ev}),
            "large": sum(1 for r in ev if r["subcategory"] == "large"),
        },
        "sprites": {
            "pictures": len(sprites),
            "large": sum(1 for r in sprites if r["subcategory"] == "large"),
            "characters": dict(spr_chars.most_common()),
        },
        "voices": _voices(ok),
        "bgm": bgm,
        "se_looping": sum(1 for r in ok if r["category"] == "se" and r.get("loop_flag")),
        "audio_formats": [[rate, ch, n] for (rate, ch), n in audio_formats.most_common()],
        "movies": list(movies),
        "frame_sequences": [_sequence(r) for r in ok if r["category"] == "frame_sequence"],
        "pictures_with_nonzero_extra_words": sum(1 for r in ok if r.get("extra0") or r.get("extra1")),
        "largest_pictures": [[r["archive"], r["name"], r["width"], r["height"], r["bpp"]] for r in largest],
    }


def _base(rx: re.Pattern[str], name: str) -> str:
    """The first group of the pattern a record was classified by."""
    m = rx.match(name.lower())
    assert m is not None  # the category was given by this pattern
    return m.group(1)


CSV_FIELDS = [
    "archive",
    "index",
    "name",
    "offset",
    "stored_size",
    "layers",
    "format",
    "category",
    "subcategory",
    "status",
    "error",
    "decoded_size",
    "width",
    "height",
    "bpp",
    "extra0",
    "extra1",
    "alpha_min",
    "alpha_max",
    "opaque_frac",
    "transparent_frac",
    "bbox",
    "codec",
    "rate",
    "channels",
    "frames",
    "fps",
    "duration_s",
    "loop_flag",
    "loop_start",
    "ogg_bytes",
    "tokens",
    "group",
    "content_sha256",
    "key",
    "shadowed_by",
    "reason",
]


def _csv_row(r: JsonObject) -> JsonObject:
    """An entry's CSV row: a movie's play length (the pinned ffprobe's container duration) in `duration_s`, as a
    sound's, so the timeline knows how long a MOVIE runs (ruling W3-R13)."""
    if r.get("category") == "movie" and "duration_s" not in r:
        d = _obj(r["movie"]).get("duration_s")
        if isinstance(d, int | float):
            return {**r, "duration_s": d}
    return r


def write_outputs(out: Path, result: JsonObject) -> None:
    (out / "inventory.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    with (out / "entries.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in _objs(result["entries"]):
            w.writerow(_csv_row(r))
    with (out / "failures.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["archive", "name", "error"])
        w.writeheader()
        for r in _objs(result["failures"]):
            w.writerow(r)
    (out / "summary.md").write_text(inventory_md.render_markdown(result), encoding="utf-8")
