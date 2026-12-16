# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The PSP's EBOOT container as `utsusemi make-psp` checks it before copying it to the card: a PBP (magic `\\0PBP`,
a version word, then eight little-endian offsets of its parts, PARAM.SFO first) whose PARAM.SFO (magic `\\0PSF`, a
key table and a data table, 16-byte index entries: key offset, format, length, maximum length, data offset) names the
program. The card gets the runtime's product build, whose title is PRODUCT_TITLE (engine/Makefile `US_PSP_TITLE`);
the frame-counter build the tools' fast package uses (engine/tests/psp/perf) carries another title and is refused."""

from __future__ import annotations

import struct
from pathlib import Path

from ..common import ConverterError

PRODUCT_TITLE = "Utsusemi"  # engine/Makefile US_PSP_TITLE
UTF8 = 0x0204  # an SFO entry's format: UTF-8 text
UINT32 = 0x0404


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


def param_sfo(pbp: Path) -> dict[str, str | int]:
    """The PARAM.SFO entries of the PBP file `pbp`."""
    data = pbp.read_bytes()
    if len(data) < 40 or data[:4] != b"\x00PBP":
        raise PbpError(f"{pbp}: not a PBP file")
    offsets = struct.unpack_from("<8I", data, 8)
    start, end = offsets[0], offsets[1]
    if not 40 <= start <= end <= len(data):
        raise PbpError(f"{pbp}: its PARAM.SFO lies outside the file")
    return sfo_entries(data[start:end])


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
