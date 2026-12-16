# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The decode digest of a game copy (INV-CONV-5; docs/design/testing.md T-DECODE-ID, profile.md): one SHA-256
over every output of the extension's CompressedBG / BF_Movie decoder on the copy. The game profile records
it per copy (decode.json, utsusemi.bgi.profile_schema DECODE) and every data-check compares it with the
current decoder's, so that a change which alters one decoded byte cannot pass unseen.

The items, in the copy's archive order - its ARC20 / PackFile archives (`*.arc`) in name order, each one's
entries in index order, shadowed entries included; a placeholder file, an entry stored as a plain movie and
one whose storage layers do not unwrap hold none:
- every CompressedBG picture (version 1 or 2, its storage layers removed): SHA-256 of `cbg_decode`'s output
  (the raw picture: its 0x10 header and its rows), of kind `cbg2` (version word 2) or `cbg1` (any other);
- every frame of every BF_Movie, in order, decoded over the buffer of the frames before (bfmovie.buffers):
  SHA-256(SHA-256(the whole padded buffer after the frame) || SHA-256(its rows cropped to the movie's size)),
  of kind `bf_movie_frames`.
The digest is the SHA-256 of the item hashes concatenated (32 bytes each), lowercase hex, given with the
count of each kind. Only that digest and its counts enter the profile (the data rule: the copy's digest is
a hash, publishable); the per-item hashes stay in the inventory's outputs, outside the repository.

Where it is computed: the inventory's decode pass of a copy (`of_records`: a decoded CompressedBG record's
`content_sha256` is its item, assets.digest of the same output; a BF_Movie record carries its frames'
items in `frame_sha256`) records it in inventory.json with the build of the extension that decoded it
(`decoder_sha256`); `utsusemi align` takes it from the JP and EN inventories (`from_inventory`: an inventory of
that copy's folder, without failures, decoded by the extension loaded now) into decode.json, or with
--check compares it with decode.json (`differences`); a digest that differs from the one decode.json
already records is re-recorded only with --accept-decode-change (the decoder's output changed on purpose),
so that regenerating the profile cannot turn a silent change green. tools/decode_id.py (T-DECODE-ID) computes the same
items with these functions over each decoder it compares; its "decoder" digest is this digest.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..common import ConverterError, JsonObject, JsonValue
from . import _native, bfmovie
from .profile_schema import DECODE_COPIES, DECODE_FORMAT, DECODE_KINDS, SHA256


class DecodeDigestError(ConverterError):
    """An inventory the decode digest cannot be taken from: of another folder, with entries that did not
    decode, decoded by another build of the extension, or without the digest."""


class Decoder(bfmovie.FrameDecoder, Protocol):
    """The decoder whose outputs the items hash: the extension `_native`, or a build of it loaded by path."""

    def cbg_decode(self, data: bytes, /) -> bytes: ...


def picture_kind(data: bytes) -> str:
    """A CompressedBG picture's kind: `cbg2` when its version word (offset 0x2E) is 2, `cbg1` otherwise."""
    return "cbg2" if int.from_bytes(data[0x2E:0x30], "little") == 2 else "cbg1"


def picture_item(raw: bytes) -> bytes:
    """A picture's item: the SHA-256 of what the decoder made of it (the raw picture)."""
    return hashlib.sha256(raw).digest()


def frame_item(buf: bytes, width: int, height: int) -> bytes:
    """A BF_Movie frame's item: SHA-256 of the SHA-256 of the whole padded buffer after the frame and the
    SHA-256 of its rows cropped to width x height (the padding is part of the item: a later frame decodes
    over it)."""
    stride, row = ((width + 7) & ~7) * 4, width * 4
    crop = b"".join(buf[y * stride : y * stride + row] for y in range(height))
    return hashlib.sha256(hashlib.sha256(buf).digest() + hashlib.sha256(crop).digest()).digest()


def frame_items(data: bytes, dec: bfmovie.FrameDecoder = _native) -> Iterator[bytes]:
    """The items of a BF_Movie's frames, in order (bfmovie.BfMovieError at the first that fails)."""
    h = bfmovie.parse(data)
    for buf in bfmovie.buffers(data, dec):
        yield frame_item(buf, h.width, h.height)


def fold(items: Iterable[bytes]) -> str:
    """The digest of a copy's items in their order: SHA-256 of their concatenation, lowercase hex."""
    h = hashlib.sha256()
    for item in items:
        h.update(item)
    return h.hexdigest()


@dataclass(frozen=True)
class CopyDigest:
    """A copy's decode digest and the count of its items of each kind (DECODE_KINDS)."""

    counts: Mapping[str, int]
    sha256: str

    def as_json(self) -> JsonObject:
        """The copy's entry of decode.json (and of inventory.json's `decode`)."""
        return {"counts": {k: self.counts[k] for k in DECODE_KINDS}, "sha256": self.sha256}

    def text(self) -> str:
        """The digest and its counts, for a line of prose or a problem."""
        return f"sha256 {self.sha256} (" + ", ".join(f"{k} {self.counts[k]}" for k in DECODE_KINDS) + ")"


def _hexes(r: JsonObject, field: str) -> list[str]:
    v = r.get(field)
    values = v if isinstance(v, list) else [v]
    if not all(isinstance(x, str) and SHA256.match(x) for x in values):
        raise DecodeDigestError(f"inventory record {r.get('archive')}#{r.get('index')}: {field} is not SHA-256 hex")
    return [x for x in values if isinstance(x, str)]


def of_records(records: Iterable[JsonObject]) -> CopyDigest:
    """The digest of a copy from its inventory's entry records in their order (utsusemi.bgi.inventory): every
    decoded CompressedBG picture's item is its `content_sha256`, every decoded BF_Movie's items are its
    `frame_sha256`; a record that did not decode holds none (the inventory lists it as a failure)."""
    counts = dict.fromkeys(DECODE_KINDS, 0)
    items: list[bytes] = []
    for r in records:
        fmt = r.get("format")
        if r.get("status") != "ok" or not isinstance(fmt, str):
            continue
        if fmt.startswith("cbg"):  # the inventory's cbg1 / cbg2 (version word 2), as picture_kind
            kind, hexes = ("cbg2" if fmt == "cbg2" else "cbg1"), _hexes(r, "content_sha256")
        elif fmt == "bf_movie":
            kind, hexes = "bf_movie_frames", _hexes(r, "frame_sha256")
        else:
            continue
        counts[kind] += len(hexes)
        items += [bytes.fromhex(x) for x in hexes]
    return CopyDigest(counts, fold(items))


def decoder_sha256() -> str:
    """The SHA-256 of the extension file loaded now: which build of the decoder made a digest."""
    path = _native.__file__
    if path is None:
        raise DecodeDigestError("the extension utsusemi.bgi._native has no file")
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inventory_entry(digest: CopyDigest) -> JsonObject:
    """inventory.json's `decode`: the copy's digest and the build of the extension that decoded it."""
    return digest.as_json() | {"decoder": decoder_sha256()}


def _counts(v: JsonValue) -> dict[str, int]:
    if not (isinstance(v, dict) and set(v) == set(DECODE_KINDS)):
        raise DecodeDigestError(f"decode counts {v!r:.80} are not one count per kind {list(DECODE_KINDS)}")
    out = {k: x for k, x in v.items() if isinstance(x, int) and not isinstance(x, bool) and x >= 0}
    if len(out) != len(DECODE_KINDS):
        raise DecodeDigestError(f"decode counts {v!r:.80} are not counts")
    return out


def from_inventory(path: Path, game: Path) -> CopyDigest:
    """The decode digest an inventory.json recorded for the copy in the folder `game`: refused when the
    inventory is of another folder, when an entry did not decode (the digest would leave it out), when
    another build of the extension decoded it (it would not be the current decoder's) or when it has none."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise DecodeDigestError(f"{path}: not an inventory")
    of = doc.get("game")
    if not (isinstance(of, str) and Path(of).resolve() == Path(game).resolve()):
        raise DecodeDigestError(f"{path}: an inventory of {of!r:.200}, not of {game}")
    failures = doc.get("failures")
    if not isinstance(failures, list) or failures:
        n = len(failures) if isinstance(failures, list) else "?"
        raise DecodeDigestError(f"{path}: {n} failures (entries that did not decode): its decode digest is incomplete")
    d = doc.get("decode")
    if not isinstance(d, dict):
        raise DecodeDigestError(f"{path}: no decode digest (made before it existed): run `utsusemi inventory` again")
    if d.get("decoder") != (now := decoder_sha256()):
        raise DecodeDigestError(
            f"{path}: decoded by the extension build {d.get('decoder')!r:.80}, not the one loaded now ({now}): "
            "run `utsusemi inventory` again"
        )
    sha = d.get("sha256")
    if not (isinstance(sha, str) and SHA256.match(sha)):
        raise DecodeDigestError(f"{path}: the decode digest is not SHA-256 hex")
    return CopyDigest(_counts(d.get("counts")), sha)


def document(copies: Mapping[str, CopyDigest]) -> JsonObject:
    """decode.json: the decode digest of every copy (DECODE_COPIES)."""
    return {"format": DECODE_FORMAT, "copies": {c: copies[c].as_json() for c in DECODE_COPIES}}


def _recorded(doc: object, copy: str) -> CopyDigest | None:
    """The digest decode.json `doc` records for `copy`, if it holds one of the right form."""
    copies = doc.get("copies") if isinstance(doc, dict) else None
    entry = copies.get(copy) if isinstance(copies, dict) else None
    sha = entry.get("sha256") if isinstance(entry, dict) else None
    if not (isinstance(entry, dict) and isinstance(sha, str)):
        return None
    try:
        return CopyDigest(_counts(entry.get("counts")), sha)
    except DecodeDigestError:
        return None


def differences(recorded: object, current: Mapping[str, CopyDigest]) -> list[str]:
    """One problem per copy whose digest (or counts) differs from what decode.json `recorded` holds, with
    both values (`align --check`, INV-CONV-5)."""
    out = []
    for c in DECODE_COPIES:
        have = _recorded(recorded, c)
        if have is None:
            out.append(f"decode.json holds no decode digest of the {c} copy; this decoder gives {current[c].text()}")
        elif have != current[c]:
            out.append(
                f"decode.json: the {c} copy decodes to {current[c].text()} with this decoder, the profile records "
                f"{have.text()}: the decoder's output changed (INV-CONV-5), or this is another copy"
            )
    return out
