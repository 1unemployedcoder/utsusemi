# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/decode_id.py, the comparison of T-DECODE-ID (INV-CONV-5: the rewritten CompressedBG / BF_Movie
decoder equals the current one on every item), on a synthetic copy: the extension against itself is equal
on every item; a decoder that differs in one picture byte, in one frame's buffer or only in a frame's
padding is reported as differing on exactly those items; a decoder that raises is counted under errors;
the command line's exit codes and JSON document; the "decoder" digest is the converter's decode digest
(utsusemi.bgi.decode_digest), which the inventory computes in its own pass over the same copy."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest
from utsusemi.bgi import _native, bfmovie
from utsusemi.bgi.arc import build_archive

import decode_id

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "converter" / "tests"))
import synthetic
from encoders import alpha_blocks_stream, alpha_lz_literals, cbg1_encode, cbg2_encode, dct_stream

QUANT = bytes(range(1, 129))


def _block(dc: int, ac: int = 0) -> list[int]:
    b = [0] * 64
    b[0], b[9] = dc, ac
    return b


def _cbg2(bpp: int, dc: int) -> bytes:
    planes = 1 if bpp == 8 else 3
    bands = [{c: [_block(dc + 7 * c, 3 - c)] + [_block(-c)] * (planes - 1) for c in range(2)} for _ in range(2)]
    alpha = bytes((x * 3 + y) & 0xFF for y in range(16) for x in range(16)) if bpp == 32 else None
    return cbg2_encode(13, 11, bpp, QUANT, bands, alpha_plane=alpha)


def _movie() -> bytes:
    w, h = 12, 8  # padded to 16: the buffer holds 4 columns the cropped output does not show
    f0 = dct_stream(
        w, h, 3, [{0: [_block(5)] * 3, 1: [_block(-40, 2)] * 3}], struct.pack("<I", 1) + alpha_lz_literals(bytes(128))
    )
    f1 = dct_stream(
        w, h, 3, [{1: [_block(60)] * 3}], struct.pack("<I", 2) + alpha_blocks_stream(2, 1, {0: bytes(range(64))})
    )
    head = bytearray(0x40)
    head[:16] = bfmovie.BFM_MAGIC
    struct.pack_into("<7I", head, 0x10, 0x10001, w, h, 32, 2, 15, 2)
    first = 0xC0 + 8
    return bytes(head) + QUANT + struct.pack("<2I", first, first + len(f0)) + f0 + f1


def _copy(tmp: Path) -> Path:
    """Two archives in name order and a zero-filled placeholder: pictures of every kind, a payload twice
    (as a shadowed entry would be), a movie, and an entry no decoder takes."""
    folder = tmp / "copy"
    folder.mkdir()
    pic = _cbg2(24, 30)
    v1 = cbg1_encode(bytes(range(60)), 5, 4, 24)
    (folder / "a.arc").write_bytes(build_archive([("p0", pic), ("p1", _cbg2(32, -50)), ("v1", v1), ("txt", b"x" * 40)]))
    (folder / "b.arc").write_bytes(build_archive([("p0", pic), ("g", _cbg2(8, 90)), ("m", _movie())]))
    (folder / "c.arc").write_bytes(bytes(64))
    return folder


class Skewed:
    """The extension with one change: `pic` alters a version 2 picture's output, `frame` the buffer after
    a frame (index, byte offset), `fail` makes cbg_decode raise."""

    ALPHA_NONE, ALPHA_PLAIN, ALPHA_MODE = _native.ALPHA_NONE, _native.ALPHA_PLAIN, _native.ALPHA_MODE

    def __init__(self, pic: bool = False, frame: tuple[int, int] | None = None, fail: bool = False) -> None:
        self.pic, self.at, self.fail, self.frames = pic, frame, fail, 0

    def cbg_decode(self, data: bytes, /) -> bytes:
        if self.fail:
            raise ValueError("a synthetic failure")
        out = _native.cbg_decode(data)
        if self.pic and data[0x2E] == 2 and data[0x14] == 32:
            return out[:-1] + bytes([out[-1] ^ 1])
        return out

    def dct_frame(self, stream: bytes, quant: bytes, w: int, h: int, alpha: int, buf: bytearray, /) -> None:
        _native.dct_frame(stream, quant, w, h, alpha, buf)
        if self.at is not None and self.frames == self.at[0]:
            buf[self.at[1]] ^= 0x80
        self.frames += 1


def _counts(tallies: dict[str, decode_id.Tally]) -> dict[str, tuple[int, int, int, int, int]]:
    return {k: (t.entries, t.distinct, t.equal, t.differ, t.errors) for k, t in tallies.items()}


def test_the_extension_equals_itself_on_every_item(tmp_path: Path) -> None:
    # T-DECODE-ID's denominators: every picture entry (the twice-stored payload counted as an entry, once as
    # distinct), every frame; the placeholder and the entry no decoder takes are not items
    tallies, outcomes = decode_id.compare_copy(_native, _native, _copy(tmp_path), workers=2)
    assert _counts(tallies) == {"cbg2": (4, 3, 4, 0, 0), "cbg1": (1, 1, 1, 0, 0), "bf_movie_frames": (2, 2, 2, 0, 0)}
    archive_0 = [(0, 0, -1), (0, 1, -1), (0, 2, -1)]  # the entry no decoder takes is no item
    archive_1 = [(1, 0, -1), (1, 1, -1), (1, 2, 0), (1, 2, 1)]  # the movie: one item per frame
    assert [(o.archive, o.entry, o.frame) for o in outcomes] == [*archive_0, *archive_1]


def test_a_differing_picture_is_reported(tmp_path: Path) -> None:
    tallies, outcomes = decode_id.compare_copy(_native, Skewed(pic=True), _copy(tmp_path), workers=2)
    assert _counts(tallies)["cbg2"] == (4, 3, 3, 1, 0)
    doc = decode_id.report("new", "skewed", {"jp": (tallies, outcomes)})
    assert doc["ok"] is False and doc["differences"] == [
        {"copy": "jp", "kind": "cbg2", "archive": 0, "entry": 1, "frame": -1}
    ]
    digest = doc["copies"]["jp"]["digest"]  # type: ignore[index]
    assert digest["decoder"] != digest["oracle"]


@pytest.mark.parametrize("offset", [0, 12 * 4 + 3], ids=["shown", "padding"])
def test_a_differing_frame_buffer_is_reported(tmp_path: Path, offset: int) -> None:
    # frame 0 differs, in a pixel the output shows (block 0's blue) or in the padding only (the alpha of
    # padded column 12; the whole buffer is compared); frame 1, decoded over that buffer, writes neither
    # byte (block 1's colour, block 0's alpha) and keeps the difference
    tallies, _ = decode_id.compare_copy(_native, Skewed(frame=(0, offset)), _copy(tmp_path), workers=1)
    assert _counts(tallies)["bf_movie_frames"] == (2, 2, 0, 2, 0)
    assert _counts(tallies)["cbg2"] == (4, 3, 4, 0, 0)


def test_a_failing_decoder_is_counted_under_errors(tmp_path: Path) -> None:
    tallies, outcomes = decode_id.compare_copy(Skewed(fail=True), _native, _copy(tmp_path), workers=2)
    assert _counts(tallies)["cbg2"] == (4, 3, 0, 0, 4) and _counts(tallies)["cbg1"] == (1, 1, 0, 0, 1)
    doc = decode_id.report("failing", "new", {"jp": (tallies, outcomes)})
    assert doc["ok"] is False and doc["errors_total"] == 5


def test_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    so = _native.__file__
    assert so is not None
    copy = _copy(tmp_path)
    assert decode_id.main(["--oracle", so, "--json", f"jp={copy}"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True and doc["copies"]["jp"]["cbg2"]["equal"] == 4
    assert decode_id.main(["--oracle", so, "--decoder", so, f"jp={copy}"]) == 0
    assert capsys.readouterr().out.endswith("decode_id: ok\n")
    assert decode_id.main(["--oracle", so, f"jp={tmp_path / 'absent'}"]) == 3
    assert decode_id.main(["--oracle", so, str(copy)]) == 2
    assert decode_id.main(["--json"]) == 2


def test_the_decoder_digest_is_the_inventorys_decode_digest(tmp_path: Path) -> None:
    # INV-CONV-5: one definition (utsusemi.bgi.decode_digest), two walks over the copy - this comparison's and
    # the inventory's decode pass, which data-check runs and `align --check` compares with the profile - give
    # the same items in the same order: the same counts and the same digest
    from utsusemi.bgi.inventory import run_inventory

    copy = _copy(tmp_path)
    tallies, outcomes = decode_id.compare_copy(_native, _native, copy, workers=2)
    doc = decode_id.report("new", "new", {"jp": (tallies, outcomes)})
    inv = run_inventory(copy, tmp_path / "inv", synthetic.key(), deep_audio=False, full_movie=False, workers=2)
    assert inv.totals.failures == 1  # the entry no decoder takes: no item in either walk
    assert dict(inv.decode.counts) == {k: t.entries for k, t in tallies.items()}
    assert inv.decode.sha256 == doc["copies"]["jp"]["digest"]["decoder"]  # type: ignore[index]
