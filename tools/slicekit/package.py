# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A converted package's script directory (spec/formats.toml [script.header], [script.file], [script.unit]), read from
its script pack: each unit's index by its file's name hash, each unit block's bytes in the script arena (whole
sectors: what the packer's unit-block PRELOAD placement was given at its fixed point, `psp.pack._blocks`) and its asset
index in the script pack."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from utsusemi.gen import formats as gf
from utsusemi.psp import bytecode as bc

SECTOR = gf.META_SECTOR  # the pack data's and the script arena's unit (psp.pack.SECTOR)
SCRIPT_PACK = "script00.usp"


class PackageError(Exception):
    """The package's script pack cannot be read."""


@dataclass(frozen=True)
class Directory:
    """The script directory: per file name hash its unit's index, per unit index its block's bytes and its block's
    asset index in the script pack, the header."""

    units: dict[int, int]  # name hash -> unit index
    block_bytes: tuple[int, ...]  # per unit index
    header: gf.ScriptHeader
    blocks: tuple[int, ...] = ()  # per unit index: its block's asset index (formats.toml [key.asset] index bits)

    def arena_bytes(self, index: int) -> int:
        """The unit block's bytes in the script arena: whole sectors."""
        return -(-self.block_bytes[index] // SECTOR) * SECTOR


def asset_zero(pack: bytes) -> bytes:
    """Asset 0 of a pack file (its index's first entry)."""
    h = gf.PackHeader.unpack(pack)
    if h.asset_count == 0:
        raise PackageError("the script pack holds no asset")
    e = gf.PackIndexEntry.unpack(pack, h.index_offset)
    at = h.data_offset + e.sector * SECTOR
    return pack[at : at + e.size]


def directory(package: Path) -> Directory:
    """The script directory of the package in `package` (its script pack's asset 0)."""
    path = package / SCRIPT_PACK
    if not path.is_file():
        raise PackageError(f"{path}: no script pack")
    with path.open("rb") as f:
        head = f.read(1 << 20)
    h0 = gf.PackHeader.unpack(head)
    e = gf.PackIndexEntry.unpack(head, h0.index_offset)
    end = h0.data_offset + e.sector * SECTOR + e.size
    if end > len(head):
        with path.open("rb") as f:
            head = f.read(end)
    b = asset_zero(head)
    h = gf.ScriptHeader.unpack(b)
    at = -(-gf.ScriptHeader.FORMAT.size // bc.ALIGN) * bc.ALIGN
    files_at = at
    at += gf.ScriptFile.FORMAT.size * h.files + (-(gf.ScriptFile.FORMAT.size * h.files) % bc.ALIGN)
    units_at = at
    files = [gf.ScriptFile.unpack(b, files_at + gf.ScriptFile.FORMAT.size * i) for i in range(h.files)]
    units = [gf.ScriptUnit.unpack(b, units_at + gf.ScriptUnit.FORMAT.size * i) for i in range(h.units)]
    index = (1 << gf.KEY_ASSET_INDEX_BITS) - 1
    blocks = tuple(u.block & index for u in units)
    return Directory({f.name_hash: f.unit for f in files}, tuple(u.block_bytes for u in units), h, blocks)
