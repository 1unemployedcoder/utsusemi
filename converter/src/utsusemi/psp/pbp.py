# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The PSP's EBOOT container as `utsusemi make-psp` checks it before copying it to the card: a PBP (magic `\\0PBP`,
a version word, then eight little-endian offsets of its parts, PARAM.SFO first) whose PARAM.SFO (magic `\\0PSF`, a
key table and a data table, 16-byte index entries: key offset, format, length, maximum length, data offset) names the
program. The card gets the runtime's product build, whose title is PRODUCT_TITLE (engine/Makefile `US_PSP_TITLE`);
the frame-counter build the tools' fast package uses (engine/tests/psp/perf) carries another title and is refused.
`repacked` writes a PBP again under another title and with other pictures (`psp.xmb`), its other parts as they are."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from itertools import pairwise
from pathlib import Path

from ..common import ConverterError

PRODUCT_TITLE = "Utsusemi"  # engine/Makefile US_PSP_TITLE
UTF8 = 0x0204  # an SFO entry's format: UTF-8 text
UINT32 = 0x0404
TITLE_ROOM = 128  # the firmware's room for a title, its end included
PARTS = ("PARAM.SFO", "ICON0.PNG", "ICON1.PMF", "PIC0.PNG", "PIC1.PNG", "SND0.AT3", "DATA.PSP", "DATA.PSAR")
HEADER = 40  # the magic, the version and the offsets of PARTS
PROGRAM_ALIGN = 16  # DATA.PSP's offset in a PBP written here


class PbpError(ConverterError):
    """Not a PBP, or its PARAM.SFO cannot be read."""


def sfo_entries(sfo: bytes) -> dict[str, str | int]:
    """The entries of a PARAM.SFO: text as text, a 32-bit word as a number."""
    if len(sfo) < 20 or sfo[:4] != b"\x00PSF":
        raise PbpError("PARAM.SFO: not a PSF file")
    _, key_start, data_start, count = struct.unpack_from("<IIII", sfo, 4)
    out: dict[str, str | int] = {}
    for i in range(count):
        at = 20 + 16 * i
        if at + 16 > len(sfo):
            raise PbpError("PARAM.SFO: its index runs past the file")
        key_off, fmt, length, _, data_off = struct.unpack_from("<HHIII", sfo, at)
        k0 = key_start + key_off
        end = sfo.find(b"\x00", k0)
        if end < 0:
            raise PbpError("PARAM.SFO: a key without its end")
        raw = sfo[data_start + data_off : data_start + data_off + length]
        key = sfo[k0:end].decode("ascii", "replace")
        out[key] = (
            struct.unpack("<I", raw[:4])[0]
            if fmt == UINT32 and len(raw) >= 4
            else raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
        )
    return out


def with_title(sfo: bytes, title: str) -> bytes:
    """The PARAM.SFO `sfo` with its TITLE replaced, every other entry (its key, format, room and bytes) as it is."""
    old = sfo_entries(sfo)
    if not isinstance(old.get("TITLE"), str):
        raise PbpError("PARAM.SFO: no TITLE")
    raw = title.encode("utf-8") + b"\x00"
    if len(raw) > TITLE_ROOM:
        raise PbpError(f"the title takes {len(raw)} bytes, the PSP has room for {TITLE_ROOM}")
    version, key_start, data_start, count = struct.unpack_from("<4I", sfo, 4)
    index, data = b"", b""
    for i, key in enumerate(old):
        key_off, fmt, length, room, at = struct.unpack_from("<HHIII", sfo, 20 + 16 * i)
        value = sfo[data_start + at : data_start + at + length]
        if key == "TITLE":
            value, length = raw, len(raw)
            room = -(-length // 4) * 4
        index += struct.pack("<HHIII", key_off, fmt, length, room, len(data))
        data += value.ljust(room, b"\x00")
        data += bytes(-len(data) % 4)
    return (
        b"\x00PSF"
        + struct.pack("<4I", version, key_start, data_start, count)
        + index
        + sfo[key_start:data_start]
        + data
    )


def parts(data: bytes) -> dict[str, bytes]:
    """The parts of a PBP's bytes by their names, an absent one empty."""
    if len(data) < HEADER or data[:4] != b"\x00PBP":
        raise PbpError("not a PBP file")
    ends = [*struct.unpack_from("<8I", data, 8), len(data)]
    if ends[0] < HEADER or any(a > b for a, b in pairwise(ends)):
        raise PbpError("a PBP whose parts lie outside the file")
    return {name: data[ends[i] : ends[i + 1]] for i, name in enumerate(PARTS)}


def repacked(data: bytes, title: str, pictures: Mapping[str, bytes]) -> bytes:
    """The PBP `data` under `title` with `pictures` (some of PARTS) in place of its own, every other part byte for byte.
    The program starts on a PROGRAM_ALIGN boundary: the PARAM.SFO, whose index says where its values end, is followed
    by that many zeros."""
    new = parts(data) | dict(pictures)
    new["PARAM.SFO"] = with_title(new["PARAM.SFO"], title)
    before = HEADER + sum(len(new[p]) for p in PARTS[: PARTS.index("DATA.PSP")])
    new["PARAM.SFO"] += bytes(-before % PROGRAM_ALIGN)
    offsets, at = [], HEADER
    for p in PARTS:
        offsets.append(at)
        at += len(new[p])
    return data[:8] + struct.pack("<8I", *offsets) + b"".join(new[p] for p in PARTS)


def param_sfo(pbp: Path) -> dict[str, str | int]:
    """The PARAM.SFO entries of the PBP file `pbp`."""
    try:
        return sfo_entries(parts(pbp.read_bytes())["PARAM.SFO"])
    except PbpError as exc:
        raise PbpError(f"{pbp}: {exc}") from exc


def check_product(pbp: Path) -> str | None:
    """Why `pbp` is not the runtime's product build (None: it is)."""
    try:
        title = param_sfo(pbp).get("TITLE")
    except (OSError, PbpError) as exc:
        return str(exc)
    if title != PRODUCT_TITLE:
        return (
            f"{pbp}: the program titled {title!r}, not the runtime's product build ({PRODUCT_TITLE!r}: make -C engine)"
        )
    return None
