# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-DECODE-ID (docs/design/testing.md; INV-CONV-5; reconciliation.md R-1): the DCT codec of the extension
`bgi._native` compared with an oracle build of the extension, item by item, over the owner's copies.

    decode_id.py --oracle ORACLE_SO [--decoder DECODER_SO] [--workers N] [--json] LABEL=COPY_DIR ...

DECODER_SO defaults to the installed extension (`utsusemi.bgi._native`); both are loaded by path as black
boxes through their Python entry points. The items (ruling N-4) and their hashes are those of the decode
digest, whose one definition is the converter's (`utsusemi.bgi.decode_digest`): every CompressedBG version 2
and version 1 picture entry of every archive of each copy, shadowed entries included, through `cbg_decode`;
every frame of every BF_Movie entry through `dct_frame`, each movie's frames in order over the buffer of the
frames before, an item hashing the whole padded buffer after the frame and its cropped rows. Per copy and
kind the report counts entries, distinct payloads, equal, differ and errors (either decoder raising); per
copy and decoder it prints the decode digest (`decode_digest.fold` over the items in archive order, an item
whose decoder raised standing as the bytes `error`): the "decoder" one of the current extension is what the
game profile's decode.json records and every data-check compares (INV-CONV-5). An item is named by its
copy, archive index (the copy's archives in name order) and entry index, never by a name (the data rule).

Exit 0 when every item is equal and none failed, 1 otherwise, 2 on usage, 3 when a copy folder or a
module file is missing.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

from utsusemi.bgi import bfmovie, decode_digest, movie, picture
from utsusemi.bgi.arc import Archive, ArchiveError, sniff
from utsusemi.bgi.decode_digest import Decoder
from utsusemi.bgi.layers import LayerError, unwrap
from utsusemi.bgi.profile_schema import DECODE_KINDS

KINDS = DECODE_KINDS
EXAMPLES = 20  # differing or failing items listed in the report
ERROR_MARK = b"error"  # an item's place in the digest when its decoder raised


def load(path: Path, tag: str) -> ModuleType:
    """The extension module in the file `path`, loaded under its own name (`<tag>._native`)."""
    name = f"{tag}._native"  # the init function's name comes from the last component
    loader = importlib.machinery.ExtensionFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, str(path), loader=loader)
    if spec is None:
        raise ImportError(f"no extension module in {path}")
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@dataclass(frozen=True)
class Outcome:
    """One item's comparison: its output digests (or the error) per decoder."""

    kind: str
    archive: int
    entry: int
    frame: int  # -1 for a picture
    payload: str  # SHA-256 of the payload the decoders got
    decoder: bytes  # SHA-256 of the decoder's output, or ERROR_MARK
    oracle: bytes
    decoder_error: str = ""
    oracle_error: str = ""

    @property
    def status(self) -> str:
        if self.decoder_error or self.oracle_error:
            return "errors"
        return "equal" if self.decoder == self.oracle else "differ"

    def where(self, copy: str) -> dict[str, str | int]:
        return {"copy": copy, "kind": self.kind, "archive": self.archive, "entry": self.entry, "frame": self.frame}


def _picture(dec: Decoder, data: bytes) -> tuple[bytes, str]:
    try:
        return decode_digest.picture_item(dec.cbg_decode(data)), ""
    except ValueError as exc:
        return ERROR_MARK, str(exc)


def compare_picture(dec: Decoder, orc: Decoder, data: bytes, where: tuple[int, int]) -> list[Outcome]:
    (a, ea), (b, eb) = _picture(dec, data), _picture(orc, data)
    kind = decode_digest.picture_kind(data)
    return [Outcome(kind, where[0], where[1], -1, hashlib.sha256(data).hexdigest(), a, b, ea, eb)]


class _Frames:
    """One decoder's frame items over a movie (decode_digest.frame_items); from the frame whose decode
    raised on, every item is ERROR_MARK."""

    def __init__(self, dec: Decoder, data: bytes) -> None:
        self.items = decode_digest.frame_items(data, dec)
        self.error = ""

    def item(self) -> bytes:
        if self.error:
            return ERROR_MARK
        try:
            return next(self.items)
        except bfmovie.BfMovieError as exc:
            self.error = str(exc)
            return ERROR_MARK


def compare_movie(dec: Decoder, orc: Decoder, data: bytes, where: tuple[int, int]) -> list[Outcome]:
    head = bfmovie.parse(data)
    payload = hashlib.sha256(data).hexdigest()
    a, b = _Frames(dec, data), _Frames(orc, data)
    out = []
    for i in range(head.frames):
        da, db = a.item(), b.item()
        out.append(Outcome("bf_movie_frames", where[0], where[1], i, payload, da, db, a.error, b.error))
    return out


@dataclass(frozen=True)
class Job:
    archive: Archive
    index: int  # the archive's place in the copy's name order
    entry: int


def _jobs(folder: Path) -> Iterator[Job]:
    for i, path in enumerate(sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".arc")):
        if sniff(path) not in ("ARC20", "PackFile"):
            continue  # a zero-filled placeholder or no archive: nothing to decode (the inventory reports them)
        arc = Archive(path)
        for e in arc.entries:
            yield Job(arc, i, e.index)


def examine(dec: Decoder, orc: Decoder, job: Job) -> list[Outcome]:
    """The item(s) of one archive entry: none when it is no CompressedBG picture or BF_Movie."""
    entry = job.archive.entries[job.entry]
    if movie.kind(job.archive.head(entry, 64)):
        return []  # a big plain movie: no picture codec inside
    try:
        data, _, _ = unwrap(job.archive.read(entry))
    except LayerError:
        return []  # not readable as an entry; the inventory reports it
    if data.startswith(picture.CBG_MAGIC):
        return compare_picture(dec, orc, data, (job.index, job.entry))
    if bfmovie.is_bfmovie(data):
        return compare_movie(dec, orc, data, (job.index, job.entry))
    return []


@dataclass
class Tally:
    entries: int = 0
    equal: int = 0
    differ: int = 0
    errors: int = 0
    payloads: set[str] = field(default_factory=set)
    distinct: int = 0

    def add(self, o: Outcome, distinct_frames: Callable[[str], int]) -> None:
        self.entries += 1
        setattr(self, o.status, getattr(self, o.status) + 1)
        if o.payload not in self.payloads:
            self.payloads.add(o.payload)
            self.distinct += 1 if o.frame < 0 else distinct_frames(o.payload)


def compare_copy(dec: Decoder, orc: Decoder, folder: Path, workers: int) -> tuple[dict[str, Tally], list[Outcome]]:
    """Every item of one copy, in archive order."""
    jobs = list(_jobs(folder))
    with ThreadPoolExecutor(workers) as ex:  # the decoders release the GIL while decoding
        outcomes = [o for part in ex.map(lambda j: examine(dec, orc, j), jobs) for o in part]
    for a in {j.archive for j in jobs}:
        a.close()
    frames: dict[str, int] = {}
    for o in outcomes:
        if o.frame >= 0:
            frames[o.payload] = max(frames.get(o.payload, 0), o.frame + 1)
    tallies = {k: Tally() for k in KINDS}
    for o in outcomes:
        tallies[o.kind].add(o, frames.__getitem__)
    return tallies, outcomes


def report(
    dec_path: str, orc_path: str, copies: dict[str, tuple[dict[str, Tally], list[Outcome]]]
) -> dict[str, object]:
    doc_copies: dict[str, object] = {}
    differences: list[dict[str, str | int]] = []
    failures: list[dict[str, str | int]] = []
    ok = True
    for label, (tallies, outcomes) in copies.items():
        kinds = {
            k: {"entries": t.entries, "distinct": t.distinct, "equal": t.equal, "differ": t.differ, "errors": t.errors}
            for k, t in tallies.items()
        }
        digest = {
            "decoder": decode_digest.fold(o.decoder for o in outcomes),
            "oracle": decode_digest.fold(o.oracle for o in outcomes),
        }
        doc_copies[label] = {**kinds, "digest": digest}
        for o in outcomes:
            if o.status == "differ":
                differences.append(o.where(label))
            elif o.status == "errors":
                failures.append({**o.where(label), "decoder_error": o.decoder_error, "oracle_error": o.oracle_error})
        ok = ok and all(t.differ == 0 and t.errors == 0 for t in tallies.values()) and bool(outcomes)
    return {
        "ok": ok,
        "decoder": dec_path,
        "oracle": orc_path,
        "copies": doc_copies,
        "differences": differences[:EXAMPLES],
        "differences_total": len(differences),
        "errors": failures[:EXAMPLES],
        "errors_total": len(failures),
    }


def _text(doc: dict[str, object]) -> str:
    lines = [f"decoder {doc['decoder']}", f"oracle  {doc['oracle']}"]
    copies = doc["copies"]
    assert isinstance(copies, dict)
    for label, c in copies.items():
        for k in KINDS:
            t = c[k]
            lines.append(
                f"{label} {k}: entries {t['entries']}, distinct {t['distinct']}, equal {t['equal']}, "
                f"differ {t['differ']}, errors {t['errors']}"
            )
        lines.append(f"{label} digest: decoder {c['digest']['decoder']}, oracle {c['digest']['oracle']}")
    lines.append(f"decode_id: {'ok' if doc['ok'] else 'FAILED'}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="decode_id.py", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument("--oracle", required=True, type=Path)
    ap.add_argument("--decoder", type=Path)
    ap.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("copies", nargs="+", metavar="LABEL=COPY_DIR")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    folders: dict[str, Path] = {}
    for spec in args.copies:
        label, sep, path = spec.partition("=")
        if not sep or not label or label in folders:
            print(f"decode_id: bad copy {spec!r} (LABEL=COPY_DIR, labels distinct)", file=sys.stderr)
            return 2
        folders[label] = Path(path)
    missing = [str(p) for p in [args.oracle, args.decoder, *folders.values()] if p is not None and not p.exists()]
    if missing:
        print(f"decode_id: missing: {', '.join(missing)}", file=sys.stderr)
        return 3
    from utsusemi.bgi import _native

    dec: Decoder = load(args.decoder, "decoder") if args.decoder else _native
    orc: Decoder = load(args.oracle, "oracle")
    try:
        results = {label: compare_copy(dec, orc, folder, args.workers) for label, folder in folders.items()}
    except (ArchiveError, bfmovie.BfMovieError) as exc:
        print(f"decode_id: {exc}", file=sys.stderr)
        return 1
    doc = report(str(args.decoder or _native.__file__), str(args.oracle), results)
    print(json.dumps(doc, sort_keys=True, separators=(",", ":")) if args.json else _text(doc))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
