# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Archives and layers on synthetic data only."""

import struct
from pathlib import Path

import pytest

from encoders import dsc_encode
from utsusemi.bgi import arc, layers
from utsusemi.bgi.arc import Archive, ArchiveError, build_archive, sniff


@pytest.mark.parametrize("kind", ["ARC20", "PackFile"])
def test_archive_round_trip(tmp_path: Path, kind: str) -> None:
    items = [("first", b"alpha"), ("second", b""), ("third", bytes(range(256)) * 3)]
    if kind == "ARC20":
        items.append(("\u540d\u524d_\u30c6\u30b9\u30c8", b"shift-jis name"))
    p = tmp_path / "t.arc"
    p.write_bytes(build_archive(items, kind))
    assert sniff(p) == kind
    with Archive(p) as a:
        assert a.kind == kind
        assert [e.name for e in a.entries] == [n for n, _ in items]
        assert [a.read(e) for e in a.entries] == [d for _, d in items]
        rep = a.layout_report()
        assert rep == {
            "data_base": 16 + len(items) * (0x80 if kind == "ARC20" else 0x20),
            "overlapping_entries": 0,
            "gap_bytes": 0,
            "trailing_bytes": 0,
        }


def test_entry_past_end_is_rejected(tmp_path: Path) -> None:
    img = bytearray(build_archive([("a", b"0123456789")]))
    struct.pack_into("<I", img, 16 + 0x64, 1000)  # size of entry 0
    p = tmp_path / "bad.arc"
    p.write_bytes(bytes(img))
    with pytest.raises(ArchiveError, match="runs past the end"):
        Archive(p)


def test_index_past_end_is_rejected(tmp_path: Path) -> None:
    p = tmp_path / "bad.arc"
    p.write_bytes(arc.ARC20_MAGIC + struct.pack("<I", 1000))
    with pytest.raises(ArchiveError, match="index"):
        Archive(p)


def test_sniff_zero_dummy_and_unknown(tmp_path: Path) -> None:
    z = tmp_path / "zero.arc"
    z.write_bytes(bytes(3 << 20))
    assert sniff(z) == "zero-dummy"
    u = tmp_path / "unknown.arc"
    u.write_bytes(bytes(100) + b"x")
    assert sniff(u) == "unknown"


def test_name_too_long() -> None:
    with pytest.raises(ArchiveError):
        build_archive([("x" * 16, b"")], "PackFile")


# ---- DSC ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        b"A",
        b"ABBA",
        b"\x00" * 1000,
        bytes(range(256)),
        b"the quick brown fox jumps over the lazy dog " * 40,
        bytes((i * 7919 + (i >> 3)) & 0xFF for i in range(3000)),
    ],
)
def test_dsc_round_trip(data: bytes) -> None:
    enc = dsc_encode(data)
    assert enc.startswith(layers.DSC_MAGIC)
    assert layers.dsc_decode(enc) == data


def test_dsc_literals_only_and_key_matters() -> None:
    data = b"literal stream without back references"
    enc = dsc_encode(data, key=0xDEADBEEF, lz=False)
    assert layers.dsc_decode(enc) == data
    tampered = bytearray(enc)
    tampered[0x10] ^= 1  # another key: the code lengths de-obfuscate to garbage
    with pytest.raises(ValueError):
        layers.dsc_decode(bytes(tampered))


def test_dsc_golden_two_symbol_stream() -> None:
    # hand-built: symbols 'A' and 'B' at depth 1 -> codes A=0, B=1; four symbols "ABBA" = bits 0110
    key = 0x01020304
    from encoders import gen_bytes

    g = gen_bytes(key, 512)
    depths = bytearray(512)
    depths[ord("A")] = 1
    depths[ord("B")] = 1
    table = bytes((depths[i] + g[i]) & 0xFF for i in range(512))
    stream = b"DSC FORMAT 1.00\0" + struct.pack("<IIII", key, 4, 4, 0) + table + bytes([0b01100000])
    assert layers.dsc_decode(stream) == b"ABBA"


def test_dsc_errors() -> None:
    enc = bytearray(dsc_encode(b"hello hello hello hello"))
    with pytest.raises(ValueError, match="ends"):
        layers.dsc_decode(bytes(enc[:-3]))
    wrong = bytearray(enc)
    struct.pack_into("<I", wrong, 0x14, 1000)  # declared size larger than produced
    with pytest.raises(ValueError, match="produced"):
        layers.dsc_decode(bytes(wrong))
    with pytest.raises(ValueError, match="not a DSC"):
        layers.dsc_decode(b"nope" * 200)


def test_dsc_back_reference_before_start() -> None:
    from encoders import BitWriter, gen_bytes

    key = 7
    g = gen_bytes(key, 512)
    depths = bytearray(512)
    depths[256] = 1  # a match symbol of length 2
    depths[ord("x")] = 1
    table = bytes((depths[i] + g[i]) & 0xFF for i in range(512))
    bw = BitWriter()
    bw.put(0, 1)  # 'x' (symbol order: 'x' < 256, both depth 1 -> 'x' = 0, 256 = 1)
    bw.put(1, 1)  # the match
    bw.put(100, 12)  # distance 102 > 1 byte produced
    stream = b"DSC FORMAT 1.00\0" + struct.pack("<IIII", key, 3, 2, 0) + table + bw.bytes()
    with pytest.raises(ValueError, match="before the start"):
        layers.dsc_decode(stream)


# ---- BSE ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("version", [0x100, 0x101])
def test_bse_round_trip(version: int) -> None:
    plain = bytes(range(64)) + b"rest of the entry, unencrypted"
    enc = layers.bse_encrypt(plain, key=0x89ABCDEF, version=version)
    assert layers.is_bse(enc)
    assert enc[0x10:0x50] != plain[:64]
    assert enc[0x50:] == plain[64:]
    dec, info = layers.bse_decrypt(enc)
    assert dec == plain
    assert info.checksum_field == info.byte_sum16


def test_bse_wrong_key_does_not_decrypt() -> None:
    plain = bytes(range(64, 128)) + b"tail"
    enc = bytearray(layers.bse_encrypt(plain, key=1, version=0x101))
    struct.pack_into("<I", enc, 0xC, 2)
    dec, _ = layers.bse_decrypt(bytes(enc))
    assert dec != plain


def test_unwrap_bse_then_dsc() -> None:
    payload = b"payload under two layers " * 20
    dsc = dsc_encode(payload)
    wrapped = layers.bse_encrypt(dsc, key=0x5555, version=0x100)
    out, names, info = layers.unwrap(wrapped)
    assert out == payload
    assert names == ["BSE 1.00", "DSC"]
    assert info is not None and info.version == "1.00"


def test_unwrap_plain_is_untouched() -> None:
    out, names, _ = layers.unwrap(b"plain data")
    assert out == b"plain data" and names == []
