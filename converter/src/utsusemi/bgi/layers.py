# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: GARbro ArcBGI.cs (MIT); OpenBGI format documentation.
"""The layers an archive entry may sit under: DSC compression and BSE header
encryption. `unwrap` removes them in the order met and names them.

DSC FORMAT 1.00 (every build): Huffman + LZ, decoded natively.
BSE 1.00 / 1.01 (GARbro ArcBGI.cs): the first 0x40 bytes after a 0x10-byte
header are scrambled; the rest of the entry is plain.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass

from ..common import ConverterError, JsonObject
from . import _native

DSC_MAGIC = b"DSC FORMAT 1.00\0"
BSE_MAGIC = b"BSE 1."
BSE_HEADER = 0x10
BSE_BLOCK = 0x40


class LayerError(ConverterError):
    pass


def dsc_decode(data: bytes) -> bytes:
    return _native.dsc_decode(data)


def _i32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v & 0x80000000 else v


def _rotr32(v: int, n: int) -> int:
    v &= 0xFFFFFFFF
    return ((v >> n) | (v << (32 - n))) & 0xFFFFFFFF


def bse_keys(key: int, version: int) -> Iterator[int]:
    """The BSE key generator (C# int arithmetic: wrapping multiply, arithmetic shift)."""
    k = _i32(key)
    while True:
        if version == 0x100:
            v = ((_i32(k * 257) >> 8) + k * 97 + 23) & 0xFFFFFFFF
            v ^= 0xA6CD9B75
        elif version == 0x101:
            v = ((_i32(k * 127) >> 7) + k * 83 + 53) & 0xFFFFFFFF
            v ^= 0xB97A7E5C
        else:
            raise LayerError(f"unknown BSE version {version:#x}")
        k = _i32(_rotr32(v, 16))
        yield k & 0xFFFFFFFF


def _rotl8(b: int, n: int) -> int:
    n &= 7
    return ((b << n) | (b >> (8 - n))) & 0xFF


def _rotr8(b: int, n: int) -> int:
    n &= 7
    return ((b >> n) | (b << (8 - n))) & 0xFF


def _bse_walk(block: bytearray, key: int, version: int, encrypt: bool) -> None:
    keys = bse_keys(key, version)
    done = [False] * BSE_BLOCK
    for _ in range(BSE_BLOCK):
        dst = next(keys) & 0x3F
        while done[dst]:
            dst = (dst + 1) & 0x3F
        shift = next(keys) & 7
        right = (next(keys) & 1) == 0
        k = next(keys) & 0xFF
        if encrypt:
            plain = block[dst]
            rotated = _rotl8(plain, shift) if right else _rotr8(plain, shift)
            block[dst] = (rotated + k) & 0xFF
        else:
            sym = (block[dst] - k) & 0xFF
            block[dst] = _rotr8(sym, shift) if right else _rotl8(sym, shift)
        done[dst] = True


def is_bse(data: bytes) -> bool:
    return (
        len(data) >= BSE_HEADER + BSE_BLOCK
        and data.startswith(BSE_MAGIC)
        and struct.unpack_from("<H", data, 8)[0] in (0x100, 0x101)
    )


@dataclass(frozen=True)
class BseInfo:
    """What a BSE layer's header says: its version ("1.00", "1.01"), its checksum field and the 16-bit byte sum of
    the decrypted block (the checksum is reported, not enforced)."""

    version: str
    checksum_field: int
    byte_sum16: int

    def as_json(self) -> JsonObject:
        return {"version": self.version, "checksum_field": self.checksum_field, "byte_sum16": self.byte_sum16}


def bse_decrypt(data: bytes) -> tuple[bytes, BseInfo]:
    """Remove the BSE layer. The checksum field is reported, not enforced: no
    copy examined so far carries BSE, so its exact definition is unverified."""
    if not is_bse(data):
        raise LayerError("not a BSE 1.00/1.01 entry")
    version, checksum, key = struct.unpack_from("<HHI", data, 8)
    block = bytearray(data[BSE_HEADER : BSE_HEADER + BSE_BLOCK])
    _bse_walk(block, key, version, encrypt=False)
    info = BseInfo(f"{version >> 8}.{version & 0xFF:02x}", checksum, sum(block) & 0xFFFF)
    return bytes(block) + data[BSE_HEADER + BSE_BLOCK :], info


def bse_encrypt(plain: bytes, key: int, version: int = 0x101, checksum: int | None = None) -> bytes:
    """The inverse of bse_decrypt (tests)."""
    if len(plain) < BSE_BLOCK:
        raise LayerError("BSE needs at least 0x40 bytes of payload")
    block = bytearray(plain[:BSE_BLOCK])
    if checksum is None:
        checksum = sum(block) & 0xFFFF
    _bse_walk(block, key, version, encrypt=True)
    header = b"BSE 1.0\0" + struct.pack("<HHI", version, checksum, key & 0xFFFFFFFF)
    return header + bytes(block) + plain[BSE_BLOCK:]


def unwrap(data: bytes, max_layers: int = 4) -> tuple[bytes, list[str], BseInfo | None]:
    """Remove DSC and BSE layers; returns (payload, layer names, the BSE layer's info if there was one)."""
    layers: list[str] = []
    info: BseInfo | None = None
    for _ in range(max_layers):
        if data.startswith(DSC_MAGIC):
            data = dsc_decode(data)
            layers.append("DSC")
        elif is_bse(data):
            data, bse = bse_decrypt(data)
            layers.append("BSE " + bse.version)
            info = bse
        else:
            return data, layers, info
    raise LayerError(f"more than {max_layers} nested layers")
