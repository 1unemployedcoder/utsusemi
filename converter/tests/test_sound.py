# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""BW headers and the Ogg page walk on hand-built streams (no game data)."""

import struct

import pytest

from encoders import fake_vorbis_ogg, ogg_page, vorbis_ident
from utsusemi.bgi import _native, sound


def test_bw_header_fields_and_loop() -> None:
    ogg = fake_vorbis_ogg(2, 44100, 88200)
    bw = sound.build_bw(ogg, frames=88200, rate=44100, channels=2, loop=1, loop_start=1234)
    h = sound.parse_bw(bw)
    assert (h.header_size, h.frames, h.rate, h.channels, h.loop_flag, h.loop_start, h.codec) == (
        0x40,
        88200,
        44100,
        2,
        1,
        1234,
        3,
    )
    assert h.duration == 2.0
    a = sound.analyse(bw)
    assert a["codec_name"] == "ogg-vorbis" and a["ogg_pages"] == 4 and a["loop_start"] == 1234
    hdr, payload = sound.ogg_payload(bw)
    assert payload == ogg and hdr.coded_bytes == len(ogg)


def test_bw_header_layout_offsets() -> None:
    bw = sound.build_bw(b"x" * 10, frames=5, rate=22050, channels=1, loop=1, loop_start=3)
    assert bw[4:8] == b"bw  "
    assert struct.unpack_from("<IIIIII", bw, 0x08) == (10, 5, 22050, 1, 1, 3)
    assert struct.unpack_from("<I", bw, 0x30)[0] == 3


@pytest.mark.parametrize(
    "kwargs,match",
    [
        ({"frames": 100, "loop": 1, "loop_start": 100}, "loop start"),
        ({"channels": 3}, "channels"),
        ({"rate": 0}, "rate"),
    ],
)
def test_bw_header_rejects(kwargs: dict[str, int], match: str) -> None:
    args = {"frames": 100, "rate": 44100, "channels": 2}
    args.update(kwargs)
    with pytest.raises(sound.SoundError, match=match):
        sound.parse_bw(sound.build_bw(b"\0" * 8, **args))


def test_bw_coded_size_must_match() -> None:
    bw = sound.build_bw(b"\0" * 8, frames=1, rate=44100, channels=2) + b"extra"
    with pytest.raises(sound.SoundError, match="coded bytes"):
        sound.parse_bw(bw)


def test_vorbis_ident_must_agree_with_bw() -> None:
    ogg = fake_vorbis_ogg(1, 22050, 1000)
    with pytest.raises(sound.SoundError, match="Vorbis 1 ch 22050"):
        sound.analyse(sound.build_bw(ogg, frames=1000, rate=44100, channels=1))


def test_granule_must_equal_frames() -> None:
    ogg = fake_vorbis_ogg(2, 44100, 1000)
    with pytest.raises(sound.SoundError, match="granule"):
        sound.analyse(sound.build_bw(ogg, frames=999, rate=44100, channels=2))


def test_ogg_crc_corruption_is_found() -> None:
    ogg = bytearray(fake_vorbis_ogg(2, 44100, 1000))
    ogg[40] ^= 0x01  # a byte in the first page's body (header 28 bytes)
    with pytest.raises(ValueError, match="CRC"):
        _native.ogg_scan(bytes(ogg))


def test_ogg_truncation_and_trailing_garbage() -> None:
    ogg = fake_vorbis_ogg(2, 44100, 1000)
    with pytest.raises(ValueError, match="truncated"):
        _native.ogg_scan(ogg[:-5])
    with pytest.raises(ValueError, match="no page"):
        _native.ogg_scan(ogg + b"junk")


def test_ogg_scan_counts_and_multi_segment_packet() -> None:
    big = vorbis_ident(2, 48000) + b"\0" * 600  # a first packet longer than one lacing segment
    ogg = ogg_page(big, 0, 1, 0, 0x02) + ogg_page(b"\0" * 10, 4800, 1, 1, 0x04)
    pages, gran, bos, eos, serials, first = _native.ogg_scan(ogg)
    assert (pages, gran, bos, eos, serials) == (2, 4800, 1, 1, 1)
    assert first == big


def test_non_vorbis_codec_is_reported() -> None:
    bw = sound.build_bw(b"\0" * 16, frames=4, rate=44100, channels=2, codec=0)
    with pytest.raises(sound.SoundError, match="codec 0"):
        sound.analyse(bw)
