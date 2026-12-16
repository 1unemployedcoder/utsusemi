# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/formats.toml `[text.strings]`, `[text.string]`, `[key.site]`; system.md section 1 (a save's
# subtitle and detail), ruling LR-74.
"""The save list's strings (formats.toml `[text.strings]`; system.md section 1; ruling LR-74): the text a `SAVE_INFO`
sets as a save's scene name or comment, which the system's save dialog shows (a page's glyph records name no code
point, so the runtime cannot turn a page into text). The text-class pack's asset 1 (`pack`): a header, one entry per
string keyed by its op's site (the unit's file hash and the op's source offset, `[key.site]`'s file and src), sorted
by key, then the strings as UTF-8 with no terminator, in the entries' order. `ui` finds a save's subtitle and detail
in it by the site keys of play's info.

`block` encodes the strings of every unit (`ir.plan.UnitPlan.strings`); `read` decodes an asset back, refusing one
whose entries are out of order, overlap the header and entries or each other, pass its end, or hold no UTF-8 (the
pack's re-read and the tests)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ..common import ConverterError
from ..gen import formats as gf

STRINGS = "strings:text:"  # the asset's identity: the text class's asset 1 (`pack`)
HEAD = gf.TextStrings.FORMAT.size
ENTRY = gf.TextString.FORMAT.size

Key = tuple[int, int]  # a SAVE_INFO op's site: the unit's file hash, the op's source offset


class SaveStringsError(ConverterError):
    """Two strings of one site, or an asset that is not the format's."""


def _by_site(units: Iterable[tuple[int, Iterable[tuple[int, str]]]]) -> dict[Key, str]:
    strings: dict[Key, str] = {}
    for file, rows in units:
        for src, text in rows:
            if (file, src) in strings:
                raise SaveStringsError(f"two save strings at site {file:016x}:{src:#x}")
            strings[(file, src)] = text
    return strings


def ordered(units: Iterable[tuple[int, Iterable[tuple[int, str]]]]) -> list[str]:
    """Every unit's strings in the asset's entry order (`block`): the save screen's panel lines (`uitext`) follow it."""
    strings = _by_site(units)
    return [strings[k] for k in sorted(strings)]


def block(units: Iterable[tuple[int, Iterable[tuple[int, str]]]]) -> bytes:
    """The asset of every unit's strings (`units`: its file hash and its strings by source offset)."""
    strings = {k: v.encode("utf-8") for k, v in _by_site(units).items()}
    keys = sorted(strings)
    at = HEAD + ENTRY * len(keys)
    entries = bytearray()
    for file, src in keys:
        data = strings[(file, src)]
        entries += gf.TextString(file=file, src=src, offset=at, size=len(data)).pack()
        at += len(data)
    return gf.TextStrings(count=len(keys)).pack() + bytes(entries) + b"".join(strings[k] for k in keys)


def read(blob: bytes) -> Mapping[Key, str]:
    """The strings of an asset by key (see the module text)."""
    if len(blob) < HEAD:
        raise SaveStringsError(f"a save strings asset of {len(blob)} bytes")
    count = gf.TextStrings.unpack(blob).count
    end = HEAD + ENTRY * count
    if end > len(blob):
        raise SaveStringsError(f"{count} save string entries pass the asset's {len(blob)} bytes")
    out: dict[Key, str] = {}
    last: Key | None = None
    at = end
    for i in range(count):
        e = gf.TextString.unpack(blob, HEAD + ENTRY * i)
        key = (e.file, e.src)
        if last is not None and key <= last:
            raise SaveStringsError(f"save string {i}: its key is not above the one before")
        if e.offset < at or e.offset + e.size > len(blob):
            raise SaveStringsError(f"save string {i}: its bytes overlap another's or pass the asset's end")
        try:
            out[key] = bytes(blob[e.offset : e.offset + e.size]).decode("utf-8")
        except UnicodeDecodeError as err:
            raise SaveStringsError(f"save string {i}: not UTF-8") from err
        last, at = key, e.offset + e.size
    return out
