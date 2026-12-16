# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: GARbro ArcBGI.cs (MIT); OpenBGI format documentation.
"""BGI archives: `BURIKO ARC20` (1.573 on) and the older `PackFile    `.

Layout (docs/dev/formats/archives.md in OpenBGI; GARbro ArcBGI.cs): a
12-byte magic, a u32 entry count, the index, then the data. Each index
record holds a NUL-padded Shift-JIS name, a data offset counted from the
end of the index and a size. All numbers are little-endian.
"""

from __future__ import annotations

import hashlib
import mmap
import os
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from ..common import ConverterError

ARC20_MAGIC = b"BURIKO ARC20"
PACKFILE_MAGIC = b"PackFile    "

# kind: (record size, name field size)
_LAYOUT = {
    "ARC20": (0x80, 0x60),
    "PackFile": (0x20, 0x10),
}


class ArchiveError(ConverterError):
    pass


@dataclass(frozen=True)
class Entry:
    index: int
    name: str  # Shift-JIS (cp932) decoded
    raw_name: bytes
    offset: int  # absolute offset in the archive file
    size: int


def sniff(path: str | os.PathLike[str]) -> str:
    """'ARC20', 'PackFile', 'zero-dummy' (every byte 0x00) or 'unknown'."""
    p = Path(path)
    with p.open("rb") as f:
        head = f.read(12)
        if head == ARC20_MAGIC:
            return "ARC20"
        if head == PACKFILE_MAGIC:
            return "PackFile"
        f.seek(0)
        size = p.stat().st_size
        if size == 0:
            return "unknown"
        while chunk := f.read(1 << 20):
            if chunk.count(0) != len(chunk):
                return "unknown"
        return "zero-dummy"


class Archive:
    """A read-only view of one archive; entries are validated on open."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self._file: BinaryIO | None = self.path.open("rb")
        size = self.path.stat().st_size
        self.size = size
        try:
            if size < 16:
                raise ArchiveError("shorter than an archive header")
            self._map: mmap.mmap | bytes = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)
        except Exception:
            self._file.close()
            raise
        try:
            self._index()
        except ArchiveError:
            self.close()
            raise

    @classmethod
    def from_bytes(cls, data: bytes, name: str = "memory.arc") -> Archive:
        """An archive image held in memory, validated exactly as on open (X-FUZZ-1 feeds mutated images
        through the index checks without a file per mutation)."""
        a = cls.__new__(cls)
        a.path, a._file, a._map, a.size = Path(name), None, data, len(data)
        if a.size < 16:
            raise ArchiveError("shorter than an archive header")
        a._index()
        return a

    def _index(self) -> None:
        size = self.size
        magic = bytes(self._map[:12])
        if magic == ARC20_MAGIC:
            self.kind = "ARC20"
        elif magic == PACKFILE_MAGIC:
            self.kind = "PackFile"
        else:
            raise ArchiveError(f"unknown magic {magic!r}")
        rec, name_len = _LAYOUT[self.kind]
        (count,) = struct.unpack_from("<I", self._map, 12)
        if 16 + count * rec > size:
            raise ArchiveError(f"index of {count} entries runs past the end")
        self.data_base = 16 + count * rec
        entries: list[Entry] = []
        for i in range(count):
            r = 16 + i * rec
            raw = bytes(self._map[r : r + name_len]).split(b"\0", 1)[0]
            off, length = struct.unpack_from("<II", self._map, r + name_len)
            start = self.data_base + off
            if start + length > size:
                raise ArchiveError(f"entry {i} ({raw!r}) runs past the end of the file")
            try:
                name = raw.decode("cp932")
            except UnicodeDecodeError as exc:
                raise ArchiveError(f"entry {i}: name is not Shift-JIS: {raw!r}") from exc
            entries.append(Entry(i, name, raw, start, length))
        self.entries = entries

    def read(self, entry: Entry) -> bytes:
        return bytes(self._map[entry.offset : entry.offset + entry.size])

    def sha256(self, entry: Entry) -> str:
        """SHA-256 (lowercase hex) of an entry's stored bytes, read in place (a movie is not copied)."""
        with memoryview(self._map) as whole, whole[entry.offset : entry.offset + entry.size] as part:
            return hashlib.sha256(part).hexdigest()

    def head(self, entry: Entry, n: int) -> bytes:
        return bytes(self._map[entry.offset : entry.offset + min(n, entry.size)])

    def layout_report(self) -> dict[str, int]:
        """Overlaps, gaps and trailing bytes of the data area (facts, not errors)."""
        spans = sorted((e.offset, e.offset + e.size, e.index) for e in self.entries)
        overlaps = 0
        gap_bytes = 0
        pos = self.data_base
        for start, end, _ in spans:
            if start < pos:
                overlaps += 1
            else:
                gap_bytes += start - pos
            pos = max(pos, end)
        return {
            "data_base": self.data_base,
            "overlapping_entries": overlaps,
            "gap_bytes": gap_bytes,
            "trailing_bytes": self.size - pos,
        }

    def close(self) -> None:
        m = getattr(self, "_map", None)  # absent when the map could not be made
        if isinstance(m, mmap.mmap) and not m.closed:
            m.close()
        if self._file is not None:
            self._file.close()

    def __enter__(self) -> Archive:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def build_archive(items: Sequence[tuple[str | bytes, bytes]], kind: str = "ARC20") -> bytes:
    """An archive image of (name, data) pairs, data packed in order (tests, repacking)."""
    rec, name_len = _LAYOUT[kind]
    magic = ARC20_MAGIC if kind == "ARC20" else PACKFILE_MAGIC
    index = bytearray()
    data = bytearray()
    for name, blob in items:
        raw = name.encode("cp932") if isinstance(name, str) else name
        if len(raw) >= name_len:
            raise ArchiveError(f"name too long for {kind}: {raw!r}")
        r = bytearray(rec)
        r[: len(raw)] = raw
        struct.pack_into("<II", r, name_len, len(data), len(blob))
        index += r
        data += blob
    return magic + struct.pack("<I", len(items)) + bytes(index) + bytes(data)
