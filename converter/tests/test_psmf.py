# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The PSMF muxer and parser (`utsusemi.psp.psmf`) on synthetic access units, against analysis note A-7:
the worked examples of its section 3.3.7 with the note's values (main-loop ruling N-2: the reference file does
not exercise them), the corner rules of sections 3.3.5 and 3.3.6 (the first AU at or after a pack's start alone
decides, the 16-AU gap, the room check, header stuffing in a timestamped last pack), the end-pack repetition of
short groups (3.3.3), the SCR schedule of 3.4.2, the refused inputs of 3.1, and the parser and table check of
3.6 with their own error (`PsmfError`). The byte-for-byte reproduction of the hardware-verified reference is
`tools/test_tools.py` (the gate's `tool-media` step)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

import pytest

from utsusemi.common import ConverterError
from utsusemi.psp import psmf

AUD = b"\x00\x00\x00\x01\x09\x10"


@dataclass(frozen=True)
class Au:
    data: bytes
    idr: bool
    ref: bool


def au(size: int, idr: bool = False, ref: bool = True) -> Au:
    """An access unit of `size` bytes: a delimiter, then filler that holds no start code."""
    return Au(AUD + b"\x55" * (size - len(AUD)), idr, ref)


def packs(data: bytes) -> list[bytes]:
    return [data[i : i + psmf.PACK] for i in range(psmf.HEADER_SIZE, len(data), psmf.PACK)]


def scr(pack: bytes) -> int:
    b = pack[4:10]
    return (
        (((b[0] >> 3) & 7) << 30)
        | ((b[0] & 3) << 28)
        | (b[1] << 20)
        | ((b[2] >> 3) << 15)
        | ((b[2] & 3) << 13)
        | (b[3] << 5)
        | (b[4] >> 3)
    )


# ---- section 3.3.7, the worked examples --------------------------------------------------------------------------


def test_one_group_of_three_access_units() -> None:
    # section 3.3.7 example 1: 1000, 900, 2100 bytes at 25 fps
    data, facts = psmf.mux([au(1000, idr=True), au(900), au(2100, ref=False)], 25, 1, 144, 80)
    p = packs(data)
    assert len(p) == 3 and len(data) == psmf.HEADER_SIZE + 6144
    # pack 0: system header, the 36-byte AU table, the video PES at byte 68 with 13 bytes of header data
    assert p[0][32:36] == b"\x00\x00\x01\xbf" and struct.unpack(">H", p[0][36:38]) == (18 + 4 * 3,)
    assert p[0][68:72] == b"\x00\x00\x01\xe0" and p[0][75] == 0xC1 and p[0][76] == 13
    assert struct.unpack(">H", p[0][72:74])[0] - 3 - 13 == 1958
    # pack 1: no AU starts at or after byte 1958 of the ES (AU 2 starts at 1900): no timestamp, 2025 bytes
    assert p[1][21] == 0x00 and p[1][22] == 0 and struct.unpack(">H", p[1][18:20])[0] - 3 == 2025
    # pack 2: 17 bytes, then a padding packet at byte 40 with length 2002
    assert struct.unpack(">H", p[2][18:20])[0] - 3 == 17
    assert p[2][40:44] == b"\x00\x00\x01\xbe" and struct.unpack(">H", p[2][44:46]) == (2002,)
    assert p[2][46:] == b"\xff" * 2002
    info = psmf.parse(data)
    assert info.tables[0].end_packs == (0, 0, 2, 2)
    assert info.tables[0].entries == ((0x0080, 1000), (0x0080, 900), (0x0000, 2100))
    assert (info.first_pts, info.end_pts, info.size) == (90000, 100800, 6144)
    assert facts == psmf.MuxFacts(gop_first_pack=(0,), pts_aus=(0,), frame_ticks=3600, packs=3)
    assert psmf.check_tables(info) == [1000, 900, 2100]


@pytest.mark.parametrize(
    ("size", "header_data", "padding_at", "padding_len"),
    [(1963, 16, None, None), (1965, 14, None, None), (1960, 13, 2042, 0), (1959, 13, 2041, 1)],
)
def test_one_access_unit_ends_its_group(size: int, header_data: int, padding_at: int | None, padding_len: int) -> None:
    # section 3.3.7 example 2: capacity 1966 for one AU; 1-5 free bytes are header stuffing, 6 or more a padding packet
    data, _ = psmf.mux([au(size, idr=True)], 25, 1, 144, 80)
    (p,) = packs(data)
    pes = 14 + 18 + 28
    assert p[pes + 8] == header_data
    assert p[pes + 9 + 13 : pes + 9 + header_data] == b"\xff" * (header_data - 13)
    if padding_at is None:
        assert pes + 6 + struct.unpack(">H", p[pes + 4 : pes + 6])[0] == psmf.PACK
    else:
        assert p[padding_at : padding_at + 4] == b"\x00\x00\x01\xbe"
        assert struct.unpack(">H", p[padding_at + 4 : padding_at + 6]) == (padding_len,)
    assert psmf.check_tables(psmf.parse(data)) == [size]


def test_reference_group_shape() -> None:
    # section 3.3.7 example 3: 59 AUs (first payload 1970 - 4 x 59 = 1734), AUs of 3791, 1228, 1624, 1378 bytes end in
    # packs 2, 2, 3, 4
    aus = [au(3791, idr=True), au(1228), au(1624), au(1378)] + [au(1000) for _ in range(55)]
    data, _ = psmf.mux(aus, 30000, 1001, 144, 80)
    p0 = packs(data)[0]
    pes = 14 + 18 + 24 + 4 * 59
    assert struct.unpack(">H", p0[pes + 4 : pes + 6])[0] - 3 - 13 == 1734
    assert psmf.parse(data).tables[0].end_packs == (2, 2, 3, 4)


# ---- the corner rules ---------------------------------------------------------------------------------------


def test_only_the_first_access_unit_starting_in_a_pack_decides() -> None:
    # section 3.3.5: pack 1 starts at byte 1810; AU 15 (15 after the timestamped AU 0) starts first in it, AU 16 (16
    # after) starts in it too: no timestamp; AU 17, the first to start in pack 2, gets it
    aus = [au(121, idr=True)] + [au(121) for _ in range(14)] + [au(100), au(3000)] + [au(100) for _ in range(23)]
    data, facts = psmf.mux(aus, 25, 1, 144, 80)
    info = psmf.parse(data)
    assert info.packs[1].pts is None and facts.pts_aus[:2] == (0, 17)
    assert info.packs[2].pts == 90000 + 17 * 3600 and info.packs[2].dts == 90000 + 16 * 3600


@pytest.mark.parametrize(("size15", "stamped"), [(2404, 16), (2405, 17)])
def test_room_check(size15: int, stamped: int) -> None:
    # section 3.3.5 (b): pack 1 starts at byte 1890; AU 16 at 2014 bytes after it still fits the timestamped payload
    # of 2015 bytes, at 2015 bytes after it does not, and AU 17 in pack 2 gets the timestamp
    aus = [au(100, idr=True)] + [au(100) for _ in range(14)] + [au(size15)] + [au(100) for _ in range(4)]
    _, facts = psmf.mux(aus, 25, 1, 144, 80)
    assert facts.pts_aus[:2] == (0, stamped)


def test_a_timestamped_last_pack_takes_header_stuffing() -> None:
    # section 3.3.6: AU 16 starts in pack 1 (gap 16) and the group's last 2012 bytes leave 3 of its 2015 free: its
    # header data is the 10 timestamp bytes and 3 stuffing bytes, and no padding packet follows
    aus = [au(120, idr=True)] + [au(120) for _ in range(15)] + [au(1994)]
    data, facts = psmf.mux(aus, 25, 1, 144, 80)
    p1 = packs(data)[1]
    assert facts.pts_aus == (0, 16) and p1[21] == 0xC0 and p1[22] == 13 and p1[33:36] == b"\xff\xff\xff"
    assert 14 + 6 + struct.unpack(">H", p1[18:20])[0] == psmf.PACK


def test_groups_at_every_idr_and_short_groups_repeat_their_end_pack() -> None:
    # section 3.1: groups start at each IDR by default; section 3.3.3: a group of one AU repeats its end pack four times
    aus = [au(500, idr=True), au(400), au(2500, idr=True), au(700, idr=True)]
    data, facts = psmf.mux(aus, 25, 1, 144, 80)
    info = psmf.parse(data)
    assert facts.gop_first_pack == (0, 1, 3) and facts.pts_aus == (0, 2, 3)
    assert [t.end_packs for t in info.tables] == [(0, 0, 0, 0), (1, 1, 1, 1), (0, 0, 0, 0)]
    assert [t.pack for t in info.tables] == [0, 1, 3]
    assert [p.ids for p in info.packs][:2] == [(0xBB, 0xBF, 0xE0, 0xBE), (0xBB, 0xBF, 0xE0)]
    assert psmf.check_tables(info) == [500, 400, 2500, 700]


def test_scr_schedule() -> None:
    # section 3.4.2: SCR_0 = DTS_0 - 72 000 = 86 400 - 72 000; then max(previous + 147, DTS of the AU holding the
    # pack's first payload byte - 72 000): pack 1 starts in AU 2 (DTS 93 600), pack 2 too
    data, _ = psmf.mux([au(1000, idr=True), au(900), au(2100, ref=False)], 25, 1, 144, 80)
    assert [scr(p) for p in packs(data)] == [14400, 21600, 21747]
    assert all(p[9] == 0x01 and p[8] & 0x07 == 0x04 for p in packs(data))  # extension 0, markers


def test_header_fields() -> None:
    # section 3.2 at n = 1: offsets 0x050 / 0x06A / 0x07C, the stream entry, width and height / 16
    data, _ = psmf.mux([au(1000, idr=True)], 30000, 1001, 480, 272)
    assert data[0:8] == b"PSMF0014" and struct.unpack(">III", data[8:20]) == (2048, 2048, 0)
    assert struct.unpack(">I", data[0x50:0x54]) == (62,) and struct.unpack(">I", data[0x6A:0x6E]) == (36,)
    assert struct.unpack(">IIBB", data[0x60:0x6A]) == (25000, 90000, 1, 1)
    assert struct.unpack(">HIH", data[0x7A:0x82]) == (1, 18, 1)
    assert data[0x82:0x92] == bytes.fromhex("e0 00 2055 00000000 00000000 1e 11 0000")  # 480 / 16, 272 / 16
    assert data[0x92:0x800] == bytes(0x800 - 0x92)
    assert data[0x54:0x5A] == (90000).to_bytes(6, "big") and data[0x5A:0x60] == (93003).to_bytes(6, "big")


# ---- refused inputs and malformed files -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("aus", "fps", "starts", "reason"),
    [
        ([], (25, 1), None, "no access units"),
        ([au(100)], (25, 1), None, "not an IDR"),
        ([au(65536, idr=True)], (25, 1), None, "at most 65535"),
        ([au(100, idr=True)], (24000, 1001), None, "whole number"),
        ([au(100, idr=True), au(100, idr=True)], (25, 1), [1], "start at AU 0"),
        ([au(100, idr=True), au(100)], (25, 1), [0, 1], "not an IDR"),
        ([au(100, idr=True), au(100, idr=True)], (25, 1), [0, 0], "must increase"),
        ([au(100, idr=True)], (25, 1), [0, 1], "past the last"),
        ([au(100, idr=True), Au(b"", False, True)], (25, 1), None, "no bytes"),
        ([au(100, idr=True)] + [au(100) for _ in range(492)], (25, 1), None, "do not fit"),
    ],
)
def test_refused_inputs(aus: list[Au], fps: tuple[int, int], starts: list[int] | None, reason: str) -> None:
    with pytest.raises(psmf.PsmfError, match=reason):
        psmf.mux(aus, fps[0], fps[1], 144, 80, group_starts=starts)


def test_the_largest_group_fits() -> None:
    # 492 AUs: the AU table takes all but 2 bytes of the first pack's room
    data, _ = psmf.mux([au(100, idr=True)] + [au(100) for _ in range(491)], 25, 1, 144, 80)
    assert len(psmf.check_tables(psmf.parse(data))) == 492


def test_parser_and_table_check_raise_their_own_error() -> None:
    good, _ = psmf.mux([au(1000, idr=True), au(900)], 25, 1, 144, 80)
    assert issubclass(psmf.PsmfError, ConverterError)
    with pytest.raises(psmf.PsmfError, match="not a PSMF"):
        psmf.parse(b"PSMX" + good[4:])
    with pytest.raises(psmf.PsmfError, match="stream at"):
        psmf.parse(good[:-1])
    bad = bytearray(good)
    bad[psmf.HEADER_SIZE + 3] = 0xBB
    with pytest.raises(psmf.PsmfError, match="pack header"):
        psmf.parse(bytes(bad))
    bad = bytearray(good)
    bad[psmf.HEADER_SIZE + 32 + 6 + 2 + 1] = 1  # the AU table's first end pack: 0 -> 1
    with pytest.raises(psmf.PsmfError, match="ends in pack 0"):
        psmf.check_tables(psmf.parse(bytes(bad)))
    bad = bytearray(good)
    bad[psmf.HEADER_SIZE + 32 + 6 + 18 + 2 : psmf.HEADER_SIZE + 32 + 6 + 18 + 4] = struct.pack(">H", 999)
    with pytest.raises(psmf.PsmfError, match="AU tables list"):
        psmf.check_tables(psmf.parse(bytes(bad)))
