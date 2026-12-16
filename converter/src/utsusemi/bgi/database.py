# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: OpenBGI docs/dev/formats/archives.md ("The generator", "SDC and DCFS: save data", "The global
# database"); observed: the JP copy's database decoded.
"""The original's global database (the copy's file of the name hash FILE) as the seen state a trace of the reference
starts with (ruling W3-R31; `docs/design/testing.md` T-TRACE).

The original registers each scenario file's seen flags in the global database by the file's name when it loads the
file (census 4897ebd94be774b3:43, `gflag_register`) and keeps them across sessions. The reference runs
every trace in a fresh data folder of its own (`player`), so a trace starts with the database of the copy's folder.
The database is SDC-encoded (the format documentation: a 32-byte header with the generator's key, the payload's and
the original's sizes and the payload's 16-bit sum and xor; each payload byte is an LZ byte plus one output of the
generator; LZ tokens `0xxxxxxx` a literal run of x + 1 bytes, `1LLLLDDD dddddddd` a copy of L + 2 bytes from
(D:d) + 2 back). Its layout ("BURIKO GDB 3.00": sized sections, names and flag groups) is not detailed there;
observed in the copy's database: a flag group is its file's name (NUL-terminated), a u32 of the bits it holds (the
size the original registers: the file's code and strings, 4897ebd94be774b3:16-43) and those bits, one per byte offset of
the file, the first in a byte's top bit (the copy's one group, the boot logo's, is set for exactly its code's bytes).
`seen_at_start` reads a scenario file's group where the database has one and checks its size; a group of another
size is refused (`DatabaseError`) rather than guessed."""

from __future__ import annotations

import struct
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path

from ..common import ConverterError
from .assets import named

FILE = "8905c1a7f1e4afb8"  # the database's file in the copy's folder, by the hash of its name (ruling LR-77)
MAGIC = b"SDC FORMAT 1.00\0"
LAYOUT = b"BURIKO GDB 3.00\0"
HEADER = 32


class DatabaseError(ConverterError):
    """A global database that does not decode, or one whose seen flags the converter does not read."""


def generator(key: int) -> Iterator[int]:
    """The scrambling generator of the format documentation, seeded with `key`: one output per byte."""
    while True:
        lo = 20021 * (key & 0xFFFF)
        hi = 20021 * (key >> 16) + 346 * key
        hi = (hi + (lo >> 16)) & 0xFFFF
        key = ((hi << 16) + (lo & 0xFFFF) + 1) & 0xFFFFFFFF
        yield hi & 0x7FFF


def decode(data: bytes) -> bytes:
    """An SDC file's original data (see the module text): the header's sizes, sum and xor checked."""
    if len(data) < HEADER or not data.startswith(MAGIC):
        raise DatabaseError("not an SDC file")
    key, n, size = struct.unpack_from("<III", data, 16)
    total, xor = struct.unpack_from("<HH", data, 28)
    payload = data[HEADER : HEADER + n]
    if len(payload) != n:
        raise DatabaseError(f"the payload holds {len(payload)} bytes, the header says {n}")
    x = 0
    for b in payload:
        x ^= b
    if sum(payload) & 0xFFFF != total or x != xor:
        raise DatabaseError("the payload's sum or xor differs from the header's")
    out = bytearray()
    gen = generator(key)
    lz = bytes((b - next(gen)) & 0xFF for b in payload)
    k = 0
    while k < len(lz) and len(out) < size:
        t = lz[k]
        if t < 0x80:
            out += lz[k + 1 : k + 2 + t]
            k += 2 + t
            continue
        if k + 1 >= len(lz):
            raise DatabaseError("a back reference cut off at the payload's end")
        length, back = ((t >> 3) & 0xF) + 2, ((t & 7) << 8 | lz[k + 1]) + 2
        if back > len(out):
            raise DatabaseError("a back reference before the data's start")
        for _ in range(length):
            out.append(out[-back])
        k += 2
    if len(out) != size:
        raise DatabaseError(f"{len(out)} bytes decoded, the header says {size}")
    return bytes(out)


def seen_at_start(copy: Path, files: Mapping[str, tuple[int, Iterable[int]]]) -> frozenset[tuple[str, int]]:
    """The seen flags (file, site) a trace of the reference starts with: per scenario file (`files`: its registered
    size and the sites of its seen units), the sites whose bit its flag group in the copy's database sets (see the
    module text; none without a database or a group)."""
    path = named(copy, FILE)
    if path is None or not path.is_file():
        return frozenset()
    data = decode(path.read_bytes())
    if not data.startswith(LAYOUT):
        raise DatabaseError(f"{path} is not a BURIKO GDB 3.00 database")
    low = data.lower()
    out: set[tuple[str, int]] = set()
    for name, (size, sites) in files.items():
        raw = name.lower().encode("cp932") + b"\0"
        k = low.find(raw)
        while k > 0 and low[k - 1] != 0:  # the end of a longer string
            k = low.find(raw, k + 1)
        if k < 0:
            continue
        at = k + len(raw)
        (n,) = struct.unpack_from("<I", data, at) if at + 4 <= len(data) else (-1,)
        bits = data[at + 4 : at + 4 + (n + 7) // 8]
        if n != size or len(bits) != (n + 7) // 8:
            raise DatabaseError(f"{path}: a flag group of {n} bits for a scenario file of {size} bytes")
        out.update((name, x) for x in sites if 0 <= x < n and bits[x >> 3] & 0x80 >> (x & 7))
    return frozenset(out)
