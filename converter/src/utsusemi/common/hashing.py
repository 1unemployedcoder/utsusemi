# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Content hashes the converter records (asset identity, build inputs, tool stamps): SHA-256 as
lowercase hex, files read in fixed-size blocks; and FNV-1a 64, the hash of the keys that outlive a build
(spec/formats.toml `[key.site]`, `[key.asset]`, `[key.curve]`)."""

from __future__ import annotations

import hashlib
from pathlib import Path

BLOCK = 1 << 20
FNV64_OFFSET = 0xCBF29CE484222325  # the FNV-1a 64 offset basis
FNV64_PRIME = 0x100000001B3  # the FNV 64-bit prime


def sha256_hex(data: bytes) -> str:
    """SHA-256 of `data`, lowercase hex."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """SHA-256 of the file at `path`, lowercase hex."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(BLOCK):
            h.update(block)
    return h.hexdigest()


def fnv1a64(data: bytes) -> int:
    """FNV-1a 64 of `data` (each byte XORed in, then a multiplication by the prime, modulo 2^64)."""
    h = FNV64_OFFSET
    for b in data:
        h = ((h ^ b) * FNV64_PRIME) & 0xFFFFFFFFFFFFFFFF
    return h


def name_hash(name: str) -> str:
    """A game file or asset name as everything outside the copies writes it (ruling LR-77, the owner's decision:
    names are game data): the FNV-1a 64 of its UTF-8 in lower case, 16 hex digits - a site's file hash
    (`[key.site]`), the game profile's names, an evidence citation's file (`<hash>:<line>`, tools/gamenames.py)."""
    return f"{fnv1a64(name.lower().encode('utf-8')):016x}"


def key_hash(identity: str) -> str:
    """An asset key (spec/formats.toml `[key.asset]`) as the game profile names it: the FNV-1a 64 of its ASCII, 16 hex
    digits (a source key holds an archive's and an entry's name: ruling LR-77)."""
    return f"{fnv1a64(identity.encode('ascii')):016x}"
