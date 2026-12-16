# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Raw pictures, CompressedBG v1 (full encoder) and v2 (golden tiny streams),
the alpha forms and the streamed BF_Movie, on synthetic data only."""

import random
import struct
from typing import Any

import numpy as np
import pytest

from encoders import (
    alpha_blocks_stream,
    alpha_lz_literals,
    cbg1_encode,
    cbg2_encode,
    dct_stream,
)
from utsusemi.bgi import _native, bfmovie, picture


def raw_picture(w: int, h: int, bpp: int, pixels: bytes, extra: tuple[int, int] = (0, 0)) -> bytes:
    return struct.pack("<HHIII", w, h, bpp, *extra) + pixels


# ---- raw ------------------------------------------------------------------------------------------


def test_raw_32bpp_with_part_offset() -> None:
    px = bytes([10, 20, 30, 40, 50, 60, 70, 80])  # two BGRA pixels
    p = picture.decode(raw_picture(2, 1, 32, px, extra=(1, (5 << 16) | 0xFFFE)))
    assert p.codec == "raw" and p.bpp == 32
    assert p.rgba.tolist() == [[[30, 20, 10, 40], [70, 60, 50, 80]]]
    assert p.offset == (-2, 5)


def test_raw_24_and_8bpp() -> None:
    p = picture.decode(raw_picture(1, 2, 24, bytes([1, 2, 3, 4, 5, 6])))
    assert p.rgba.tolist() == [[[3, 2, 1, 255]], [[6, 5, 4, 255]]]
    g = picture.decode(raw_picture(3, 1, 8, bytes([0, 128, 255])))
    assert g.rgba[0, :, 0].tolist() == [0, 128, 255] and g.rgba[0, :, 3].tolist() == [255] * 3
    assert g.offset is None


def test_raw_size_must_match() -> None:
    assert picture.raw_header(raw_picture(2, 2, 24, bytes(11))) is None
    assert picture.raw_header(raw_picture(2, 2, 16, bytes(8))) is None
    with pytest.raises(picture.PictureError):
        picture.decode(raw_picture(2, 2, 24, bytes(11)))


# ---- CompressedBG v1 ------------------------------------------------------------------------------


def _pixels(w: int, h: int, bpp: int, seed: int) -> bytes:
    rnd = random.Random(seed)
    bpx = bpp // 8
    out = bytearray()
    for y in range(h):
        for x in range(w):
            for c in range(bpx):
                # smooth gradients with noise and a flat area (zero runs after the filter)
                v = 0 if (x < w // 3 and y < h // 2) else (x * 3 + y * 5 + c * 40 + rnd.randrange(4)) & 0xFF
                out.append(v)
    return bytes(out)


@pytest.mark.parametrize("w,h,bpp", [(1, 1, 8), (7, 5, 8), (13, 9, 24), (16, 16, 32), (33, 3, 24)])
def test_cbg1_round_trip(w: int, h: int, bpp: int) -> None:
    px = _pixels(w, h, bpp, seed=w * 100 + h)
    enc = cbg1_encode(px, w, h, bpp, key=0x1234 + w, extra=(3, 4))
    raw = _native.cbg_decode(enc)
    assert raw[:16] == struct.pack("<HHIII", w, h, bpp, 3, 4)
    assert raw[16:] == px
    p = picture.decode(enc)
    assert p.codec == "cbg1" and (p.width, p.height, p.bpp) == (w, h, bpp)


def test_cbg1_checksum_and_truncation() -> None:
    px = _pixels(9, 9, 24, seed=1)
    enc = bytearray(cbg1_encode(px, 9, 9, 24))
    bad = bytearray(enc)
    bad[0x2C] ^= 0xFF
    with pytest.raises(ValueError, match="checksum"):
        _native.cbg_decode(bytes(bad))
    with pytest.raises(ValueError, match="ends"):
        _native.cbg_decode(bytes(enc[:-4]))


# ---- CompressedBG v2: golden tiny streams --------------------------------------------------------

AAN = [1.0, 1.387039845, 1.306562965, 1.175875602, 1.0, 0.785694958, 0.541196100, 0.275899379]


def _flat_quant(luma: int = 1, chroma: int = 1) -> bytes:
    return bytes([luma] * 64 + [chroma] * 64)


def _dc_block(dc: int) -> list[int]:
    b = [0] * 64
    b[0] = dc
    return b


def _expected_dc_sample(dc: int, q: int) -> int:
    # a DC-only block: every sample is ((int)(dc * q) >> 3) + 128, clamped
    v = int(np.float32(dc) * np.float32(q * AAN[0] * AAN[0]))
    return min(255, max(0, (v >> 3) + 128))


def test_cbg2_gray_dc_only_golden() -> None:
    # 16 x 8, 8-bit: two blocks of the one band, Y only
    q = _flat_quant(4, 1)
    bands = [{0: [_dc_block(40)], 1: [_dc_block(-100)]}]
    enc = cbg2_encode(16, 8, 8, q, bands)
    raw = _native.cbg_decode(enc)
    px = np.frombuffer(raw, np.uint8, offset=16).reshape(8, 16)
    assert (px[:, :8] == _expected_dc_sample(40, 4)).all()
    assert (px[:, 8:] == _expected_dc_sample(-100 + 0, 4)).all()


def test_cbg2_color_dc_only_is_gray_when_chroma_neutral() -> None:
    q = _flat_quant(2, 3)
    # Y DC = 50, Cb = Cr = 0 (128 after the level shift): B = G = R = Y
    bands = [{0: [_dc_block(50), _dc_block(0), _dc_block(0)]}]
    raw = _native.cbg_decode(cbg2_encode(8, 8, 24, q, bands))
    px = np.frombuffer(raw, np.uint8, offset=16).reshape(8, 8, 3)
    y = _expected_dc_sample(50, 2)
    assert (px == y).all()


def _idct_reference(coef: list[int], q: list[int]) -> Any:
    """Independent float64 matrix IDCT with the same scaling and sample rule."""
    c = np.array(coef, dtype=np.float64).reshape(8, 8)
    deq = c * np.array(q, dtype=np.float64).reshape(8, 8)
    k = np.arange(8)
    cos = np.cos((2 * k[:, None] + 1) * k[None, :] * np.pi / 16)  # [x, u]
    alpha = np.where(k == 0, 1 / np.sqrt(2), 1.0)
    # the AAN-prescaled table times 8 equals the orthonormal IDCT times 8 ... the engine's
    # output is (IDCT * 8) >> 3: compute the plain IDCT of deq and compare after rounding
    basis = cos * alpha[None, :] / 2
    spatial = basis @ deq @ basis.T
    return np.clip(np.floor(spatial) + 128, 0, 255)


def test_cbg2_ac_coefficients_match_reference() -> None:
    q = bytes(range(1, 65)) + bytes([2] * 64)
    rnd = random.Random(5)
    y = [0] * 64
    y[0] = 30
    for idx in (1, 8, 9, 2, 16, 27, 63, 40):
        y[idx] = rnd.choice([-7, -3, -1, 1, 2, 5, 9])
    bands = [{0: [y, _dc_block(0), _dc_block(0)]}]
    raw = _native.cbg_decode(cbg2_encode(8, 8, 24, q, bands))
    got = np.frombuffer(raw, np.uint8, offset=16).reshape(8, 8, 3)[..., 0].astype(int)
    ref = _idct_reference(y, list(q[:64]))
    # float32 AAN vs float64 matrix: equal up to one step of the >> 3 truncation
    assert np.abs(got - ref).max() <= 1
    assert np.abs(got - ref).mean() < 0.5


def test_cbg2_zero_run_symbol_and_last_coefficient() -> None:
    # a coefficient at zigzag 40 needs a 16-zero skip (0x0F); one at 63 ends without EOB
    from encoders import ZIGZAG

    y = [0] * 64
    y[0] = 8
    y[ZIGZAG[40]] = 3
    y[ZIGZAG[63]] = -2
    q = _flat_quant(1, 1)
    raw = _native.cbg_decode(cbg2_encode(8, 8, 24, q, [{0: [y, _dc_block(0), _dc_block(0)]}]))
    got = np.frombuffer(raw, np.uint8, offset=16).reshape(8, 8, 3)[..., 0].astype(int)
    ref = _idct_reference(y, [1] * 64)
    assert np.abs(got - ref).max() <= 1


def test_cbg2_32bpp_alpha_plane_and_odd_size() -> None:
    # 10 x 9: padded to 16 x 16 (2 x 2 blocks); the alpha plane covers the padded rows
    w, h = 10, 9
    q = _flat_quant(1, 1)
    bands = [{c: [_dc_block(16 * (r + 1) + c), _dc_block(0), _dc_block(0)] for c in range(2)} for r in range(2)]
    alpha = bytes((x * 13 + y * 7) & 0xFF for y in range(16) for x in range(16))
    enc = cbg2_encode(w, h, 32, q, bands, alpha_plane=alpha)
    p = picture.decode(enc)
    assert p.codec == "cbg2" and p.rgba.shape == (h, w, 4)
    exp_alpha = np.frombuffer(alpha, np.uint8).reshape(16, 16)[:h, :w]
    assert (p.rgba[..., 3] == exp_alpha).all()
    assert p.rgba[0, 0, 0] == _expected_dc_sample(16, 1)
    assert p.rgba[8, 9, 0] == _expected_dc_sample(33, 1)


def test_cbg2_band_count_must_match_bitmap() -> None:
    q = _flat_quant()
    enc = bytearray(cbg2_encode(8, 8, 24, q, [{0: [_dc_block(1), _dc_block(0), _dc_block(0)]}]))
    # the band's bitmap byte follows the weights (192 varints of 1 byte each, as all weights < 128)
    # and the two offsets; clearing the block bit leaves 192 coefficients for 0 blocks
    stream = 0x30 + 132
    band = stream + 192 + 8
    assert enc[band] == 1
    enc[band] = 0
    with pytest.raises(ValueError, match="coefficients for 0 blocks"):
        _native.cbg_decode(bytes(enc))


# ---- the alpha forms and the streamed BF_Movie -----------------------------------------------------


def test_alpha_lz_copy_tokens() -> None:
    # 8 x 8 picture, one block; tokens: 4 literals, then a copy of the previous row region
    w = h = 8
    plane = bytearray(64)
    for i in range(8):
        plane[i] = 10 + i
    for i in range(8, 64):
        plane[i] = plane[i - 8]  # every row repeats the first
    # literal first row (8 tokens), then 7 copies (dx=0, dy=-1, count=8)
    copies = {8 + k: (0, -1, 8) for k in range(7)}
    lz = alpha_lz_literals(bytes(plane), copies)
    stream = dct_stream(w, h, 3, [{0: [_dc_block(0), _dc_block(0), _dc_block(0)]}], struct.pack("<I", 1) + lz)
    buf = bytearray(w * h * 4)
    _native.dct_frame(stream, _flat_quant(), w, h, _native.ALPHA_MODE, buf)
    assert bytes(buf[3::4]) == bytes(plane)


def test_alpha_lz_forward_copy_is_an_error() -> None:
    lz = alpha_lz_literals(bytes(64), {0: (1, 0, 3)})  # copy from the future
    stream = dct_stream(8, 8, 3, [{0: [_dc_block(0)] * 3}], struct.pack("<I", 1) + lz)
    with pytest.raises(ValueError, match="outside the decoded plane"):
        _native.dct_frame(stream, _flat_quant(), 8, 8, _native.ALPHA_MODE, bytearray(256))


def test_partial_frame_keeps_blocks_and_alpha_blocks() -> None:
    # 16 x 8: a whole frame, then a frame that changes only block 1 and its alpha
    w, h = 16, 8
    q = _flat_quant()
    full_alpha = struct.pack("<I", 1) + alpha_lz_literals(bytes([200]) * 128)
    f0 = dct_stream(
        w, h, 3, [{0: [_dc_block(10)] + [_dc_block(0)] * 2, 1: [_dc_block(20)] + [_dc_block(0)] * 2}], full_alpha
    )
    blk_alpha = struct.pack("<I", 2) + alpha_blocks_stream(2, 1, {1: bytes(range(64))})
    f1 = dct_stream(w, h, 3, [{1: [_dc_block(-60)] + [_dc_block(0)] * 2}], blk_alpha)
    buf = bytearray(w * h * 4)
    _native.dct_frame(f0, q, w, h, _native.ALPHA_MODE, buf)
    px0 = np.frombuffer(bytes(buf), np.uint8).reshape(h, w, 4).copy()
    _native.dct_frame(f1, q, w, h, _native.ALPHA_MODE, buf)
    px1 = np.frombuffer(bytes(buf), np.uint8).reshape(h, w, 4)
    assert (px1[:, :8] == px0[:, :8]).all()  # block 0 untouched, alpha too
    assert (px1[:, 8:, 0] == _expected_dc_sample(-60, 1)).all()
    assert px1[:, 8:, 3].tolist() == np.arange(64, dtype=np.uint8).reshape(8, 8).tolist()


def _bfmovie(w: int, h: int, frames: list[bytes], typ: int = 0x10001, fps: int = 15, interval: int = 4) -> bytes:
    q = _flat_quant(1, 1)
    head = bytearray(0x40)
    head[:16] = bfmovie.BFM_MAGIC
    struct.pack_into("<7I", head, 0x10, typ, w, h, 32, 2, fps, len(frames))
    struct.pack_into("<I", head, 0x2C, interval)
    table_end = 0xC0 + 4 * len(frames)
    offs, pos = [], table_end
    for f in frames:
        offs.append(pos)
        pos += len(f)
    return bytes(head) + q + struct.pack(f"<{len(frames)}I", *offs) + b"".join(frames)


def test_bfmovie_streamed_frames() -> None:
    w, h = 16, 8
    alpha = struct.pack("<I", 1) + alpha_lz_literals(bytes([255]) * 128)
    f0 = dct_stream(w, h, 3, [{0: [_dc_block(0)] * 3, 1: [_dc_block(0)] * 3}], alpha)
    f1 = dct_stream(
        w, h, 3, [{0: [_dc_block(64)] + [_dc_block(0)] * 2}], struct.pack("<I", 2) + alpha_blocks_stream(2, 1, {})
    )
    data = _bfmovie(w, h, [f0, f1])
    hdr = bfmovie.parse(data)
    assert (hdr.width, hdr.height, hdr.frames, hdr.keyframe_interval, hdr.streamed) == (16, 8, 2, 4, True)
    frames = list(bfmovie.frames(data))
    assert len(frames) == 2
    assert (frames[0][..., :3] == 128).all() and (frames[0][..., 3] == 255).all()
    assert (frames[1][:, :8, 0] == _expected_dc_sample(64, 1)).all()
    assert (frames[1][:, 8:] == frames[0][:, 8:]).all()


def test_bfmovie_type0_is_refused_with_reason() -> None:
    data = _bfmovie(8, 8, [b"\0" * 16], typ=0)
    with pytest.raises(bfmovie.BfMovieError, match="type 0"):
        bfmovie.parse(data)


def test_png_writer_header() -> None:
    png = picture.png_bytes(np.zeros((2, 3, 4), np.uint8))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR"
    assert struct.unpack(">II", png[16:24]) == (3, 2)


def test_v2_tree_quirk_is_the_one_decoded() -> None:
    # DC sizes 0 x5, 1 x2, 2 x1 -> weights [5, 2, 1]: the v2 rule pairs node 2 with node 0
    # (its second scan starts at index 2), the textbook rule with node 1
    from encoders import weight_tree_codes

    weights = [5, 2, 1] + [0] * 13
    assert weight_tree_codes(weights, v2=True) != weight_tree_codes(weights, v2=False)
    dcs = [0, 0, 0, 0, 0, 1, 0, 2]
    bands = [{c: [_dc_block(dc)] for c, dc in enumerate(dcs)}]
    raw = _native.cbg_decode(cbg2_encode(64, 8, 8, _flat_quant(8, 1), bands))
    px = np.frombuffer(raw, np.uint8, offset=16).reshape(8, 64)
    assert [int(px[0, 8 * c]) for c in range(8)] == [_expected_dc_sample(dc, 8) for dc in dcs]
