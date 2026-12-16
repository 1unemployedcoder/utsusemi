# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The DCT codec of `bgi._native` (CompressedBG version 2, the streamed BF_Movie) on the behaviours no game
file exercises (main-loop ruling N-8; analysis note A-6): AC magnitude bits past the block, the sixteen-zero
skip past it and the size-0 run symbol (D5, D2.8); marked alpha blocks (D6.3); the plain alpha form (D6.1);
the DC predictor's 16-bit wrap (D2.8); saturation of samples at and above 384 (D3.3); single-leaf trees
(D2.4); an LZ copy cut at the plane's end (D6.2); the tolerated cases of D9 (end bounds below a band's offset
or past the stream, bands in any order, bytes after a band's codes and after the plane, bitmap bits past the
columns and past the blocks, weights larger than needed); the root of a tree whose weights total more than
32 bits (measured, A-6 open item). Streams are built from the note by the test encoders (encoders.py).

Each case is checked twice: by the property the note states, and against the output of the decoder being
replaced (the extension built from f721a37, preserved as the T-DECODE-ID oracle), taken once as a black box
and embedded below as the SHA-256 of the output (synthetic data, no game byte)."""

from __future__ import annotations

import hashlib
import struct
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pytest

from encoders import (
    CodedBand,
    alpha_blocks_stream,
    alpha_lz_literals,
    cbg2_encode,
    cbg2_wrap,
    coded_frame,
    dct_stream,
)
from utsusemi.bgi import _native

FLAT = bytes([1] * 128)
RAMP = bytes(range(1, 129))
HIGH = bytes([255] * 64 + [1] * 64)


@dataclass(frozen=True)
class Case:
    """A picture (`cbg_decode(data)`) or a frame (`dct_frame` over `init`, zero bytes by default)."""

    data: bytes
    frame: tuple[int, int, int] | None = None  # w, h, alpha form
    init: bytes | None = None
    quant: bytes = FLAT


def decode(case: Case, native: object = _native) -> bytes:
    if case.frame is None:
        return native.cbg_decode(case.data)  # type: ignore[attr-defined,no-any-return]
    w, h, alpha = case.frame
    buf = bytearray(case.init if case.init is not None else bytes(((w + 7) & ~7) * ((h + 7) & ~7) * 4))
    native.dct_frame(case.data, case.quant, w, h, alpha, buf)  # type: ignore[attr-defined]
    return bytes(buf)


CASES: dict[str, Callable[[], Case]] = {}


def case(fn: Callable[[], Case]) -> Callable[[], Case]:
    CASES[fn.__name__] = fn
    return fn


def _gray(raw: bytes, w: int, h: int) -> np.ndarray:
    return np.frombuffer(raw, np.uint8, offset=16).reshape(h, w)


def _pattern(n: int, seed: int) -> bytes:
    return bytes((i * 37 + seed * 11 + (i >> 3) * 5) & 0xFF for i in range(n))


# ---- the cases ------------------------------------------------------------------------------------------------


@case
def past_block_bits() -> Case:
    # 32 x 8 gray, four blocks: block 0 reaches position 49 by three sixteen-zero skips, then a run of 15
    # with 4 magnitude bits passes 63 (the bits are read and dropped); block 1 is ordinary; block 2 ends by a
    # fourth skip past 63 (no bits); block 3 holds a size-0 run symbol (a zero at position 6), then a 3
    band = CodedBand(
        columns=(0, 1, 2, 3),
        dc=((5, 20), (4, 3), (0, 0), (3, 2)),
        ac=(
            ((0x0F, 0), (0x0F, 0), (0x0F, 0), (0x4F, 0b1010)),
            ((0x31, 5), (0x00, 0)),
            ((0x0F, 0), (0x0F, 0), (0x0F, 0), (0x0F, 0)),
            ((0x05, 0), (0x21, 3), (0x00, 0)),
        ),
    )
    return Case(cbg2_wrap(32, 8, 8, RAMP, coded_frame(32, 8, 1, [band], None)))


@case
def alpha_blocks_marked() -> Case:
    # 24 x 16: six blocks, 1 and 5 marked, bitmap bits 6 and 7 (past the blocks) set; no colour block
    blocks = {1: _pattern(64, 1), 5: _pattern(64, 5)}
    alpha = struct.pack("<I", 2) + alpha_blocks_stream(3, 2, blocks, bitmap_extra=0xC0)
    stream = dct_stream(24, 16, 3, [{}, {}], alpha)
    return Case(stream, frame=(24, 16, _native.ALPHA_MODE), init=_pattern(24 * 16 * 4, 9))


@case
def alpha_plain() -> Case:
    # the LZ plane with no mode word (type 0x10000 movies): literals, a copy from the row above, and bytes
    # after the completed plane
    plane = bytearray(_pattern(16, 3) + bytes(112))
    for i in range(16, 128):
        plane[i] = plane[i - 16]
    lz = alpha_lz_literals(bytes(plane), {16 + k: (0, -1, 16) for k in range(7)}) + b"\x55\xaa\x00"
    stream = dct_stream(16, 8, 3, [{0: [[0] * 64] * 3}], lz)
    return Case(stream, frame=(16, 8, _native.ALPHA_PLAIN), init=bytes([7]) * 512)


@case
def dc_wrap() -> Case:
    # 32 x 8 gray, DC differences +16000 three times (the predictor passes 32767 and wraps), then +17736
    band = CodedBand(
        columns=(0, 1, 2, 3),
        dc=((14, 16000), (14, 16000), (14, 16000), (15, 17736)),
        ac=(((0, 0),),) * 4,
    )
    return Case(cbg2_wrap(32, 8, 8, FLAT, coded_frame(32, 8, 1, [band], None)))


@case
def saturation() -> Case:
    # 16 x 8 gray: DC 2100 gives the sample 390 (at or above 384: saturated, not 0), DC -2100 gives -135
    def dc(v: int) -> list[int]:
        return [v] + [0] * 63

    return Case(cbg2_encode(16, 8, 8, FLAT, [{0: [dc(2100)], 1: [dc(-2100)]}]))


@case
def saturation_colour() -> Case:
    # 8 x 8 colour frame: Y at 390 with neutral chroma is white after the colour conversion
    blocks = [[2100] + [0] * 63, [0] * 64, [0] * 64]
    return Case(dct_stream(8, 8, 3, [{0: blocks}], None), frame=(8, 8, _native.ALPHA_NONE))


@case
def single_leaf_trees() -> Case:
    # 16 x 8 colour frame: every DC category 0 and every AC symbol the end (both trees one leaf, its code the
    # single bit 0); mode-2 alpha with no marked block (the alpha-block tree one leaf: the game frames' form)
    stream = dct_stream(
        16, 8, 3, [{0: [[0] * 64] * 3, 1: [[0] * 64] * 3}], struct.pack("<I", 2) + alpha_blocks_stream(2, 1, {})
    )
    return Case(stream, frame=(16, 8, _native.ALPHA_MODE), init=_pattern(512, 4))


@case
def lz_cut_at_plane_end() -> Case:
    # 8 x 8 frame, mode-1 alpha: 62 literals, then a copy of 10 from two pixels back that stops at the last pixel
    plane = bytearray(_pattern(64, 6))
    plane[62], plane[63] = plane[60], plane[61]
    lz = alpha_lz_literals(bytes(plane), {62: (-2, 0, 10)})
    return Case(dct_stream(8, 8, 3, [{}], struct.pack("<I", 1) + lz), frame=(8, 8, _native.ALPHA_MODE))


def _two_bands() -> list[CodedBand]:
    return [
        CodedBand(columns=(0,), dc=((6, 40), (2, 1), (3, 6)), ac=(((0x21, 2), (0, 0)), ((0, 0),), ((0x12, 1), (0, 0)))),
        CodedBand(columns=(0,), dc=((5, 9), (1, 0), (2, 3)), ac=(((0x11, 1), (0, 0)), ((0, 0),), ((0, 0),))),
    ]


@case
def bands_in_order() -> Case:
    # the reference for the tolerated layouts below: 8 x 16 colour, two bands in row order
    return Case(cbg2_wrap(8, 16, 24, RAMP, coded_frame(8, 16, 3, _two_bands(), None)))


@case
def bands_reversed() -> Case:
    # band 1 stored first: band 0's end bound (word 1) is below its offset and band 1's (word 2, 0xFFFFFFFF)
    # past the stream, so both run to the stream's end; band 1's bytes are followed by band 0's, band 0's
    # by trailing bytes
    bands = _two_bands()
    bands[0] = CodedBand(bands[0].columns, bands[0].dc, bands[0].ac, tail=b"\xff\x00\xff")
    return Case(cbg2_wrap(8, 16, 24, RAMP, coded_frame(8, 16, 3, bands, None, order=[1, 0])))


@case
def last_word_below() -> Case:
    # word `rows` of a 24-bit picture below the last band's offset: the band runs to the stream's end
    return Case(cbg2_wrap(8, 16, 24, RAMP, coded_frame(8, 16, 3, _two_bands(), None, last_word=4)))


@case
def bitmap_past_columns() -> Case:
    # the bitmap bits of columns 1..7 of a one-column picture are set and ignored
    bands = [CodedBand(b.columns, b.dc, b.ac, bitmap_extra=0xFE) for b in _two_bands()]
    return Case(cbg2_wrap(8, 16, 24, RAMP, coded_frame(8, 16, 3, bands, None)))


@case
def weights_larger() -> Case:
    # weights far above the symbol counts and weights for symbols never coded: another tree, the same picture
    dc, ac = [0] * 16, [0] * 176
    for b in _two_bands():
        for s, _ in b.dc:
            dc[s] += 1000
        for blk in b.ac:
            for s, _ in blk:
                ac[s] += 999
    dc[9], ac[100], ac[175] = 7, 3, 100000
    return Case(cbg2_wrap(8, 16, 24, RAMP, coded_frame(8, 16, 3, _two_bands(), None, weights=(dc, ac))))


@case
def tree_total_past_32_bits() -> Case:
    # DC weights totalling more than 32 bits: no parent's sum reaches the total, the last parent is the root
    # (a chain of single-child parents above the joins); 24 x 8 gray with DC categories 0, 1, 2
    dc = [0xFFFFFFFF, 0x7FFFFFFF, 1] + [0] * 13
    ac = [1] + [0] * 175
    band = CodedBand(columns=(0, 1, 2), dc=((2, 3), (1, 0), (0, 0)), ac=(((0, 0),),) * 3)
    return Case(cbg2_wrap(24, 8, 8, HIGH, coded_frame(24, 8, 1, [band], None, weights=(dc, ac))))


# The SHA-256 of each case's output from the f721a37 decoder (the T-DECODE-ID oracle), recorded once
# (2026-11-30) through its Python entry points.
ORACLE = {
    "past_block_bits": "8c562b008cf0439f85135b7d72745c02f361669711ff220073d858f3c229739a",
    "alpha_blocks_marked": "b294e55e96fc843d7a2ef32f146437156db13e6bda2a9358f858b86e423313ea",
    "alpha_plain": "bfbe4543c5f8dd84bdf40363871e9918b100a00249671e5b747f9627749662be",
    "dc_wrap": "90bbaa3b8948a2660279b842b646b695f28752b20ab8e9917ee959cfc5defed3",
    "saturation": "2eae1971c48aa42b29ba15302c9a1fe1c52b8b57157ccb7ff925cc8d94050051",
    "saturation_colour": "eb042ec4849465e7b97f6c023fab4bc2101e570672eaf875159b176f2bafabb8",
    "single_leaf_trees": "e11fb0709226ba564bbc2b7db4d9537471a1e4d814c6267d3eeba991a2ce07c7",
    "lz_cut_at_plane_end": "381480f33d4b01675911465302139197fc98f601fd4f48b04ee56e2ff01c1407",
    "bands_in_order": "5518bfa1f31e8f1d0f33bbe1f62dca7a7af322b002f5de7d57b6e5d18e5bc150",
    "bands_reversed": "5518bfa1f31e8f1d0f33bbe1f62dca7a7af322b002f5de7d57b6e5d18e5bc150",
    "last_word_below": "5518bfa1f31e8f1d0f33bbe1f62dca7a7af322b002f5de7d57b6e5d18e5bc150",
    "bitmap_past_columns": "5518bfa1f31e8f1d0f33bbe1f62dca7a7af322b002f5de7d57b6e5d18e5bc150",
    "weights_larger": "5518bfa1f31e8f1d0f33bbe1f62dca7a7af322b002f5de7d57b6e5d18e5bc150",
    "tree_total_past_32_bits": "407a7fe2de581654ac0ee4641f96cd47f30eb3ddf5af1e0bdb354a7cd2b807be",
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_output_equals_the_replaced_decoders(name: str) -> None:
    assert hashlib.sha256(decode(CASES[name]())).hexdigest() == ORACLE[name]


# ---- the properties A-6 states ----------------------------------------------------------------------------


def _ref_gray(blocks: list[list[int]], quant: bytes, w: int) -> np.ndarray:
    """The same coefficients through the coefficient encoder (one band of gray blocks)."""
    raw = _native.cbg_decode(cbg2_encode(w, 8, 8, quant, [dict(enumerate([b] for b in blocks))]))
    return _gray(raw, w, 8)


def test_ac_bits_past_the_block_are_consumed() -> None:
    # D5: block 1 decodes as written, so the 4 bits of block 0's last symbol were read; D2.8: the skip past
    # 63 ends block 2 with no bits, the size-0 run leaves a zero at position 6 and the 3 lands at position 8
    from encoders import ZIGZAG

    got = _gray(decode(CASES["past_block_bits"]()), 32, 8)
    b1, b3 = [0] * 64, [0] * 64
    b1[ZIGZAG[2]] = 5
    b3[ZIGZAG[8]] = 3
    dcs = [20, 20 - 12, 20 - 12, 20 - 12 - 5]  # EXTEND: 20 of 5 bits +20, 3 of 4 bits -12, none 0, 2 of 3 bits -5
    ref = _ref_gray([[dcs[0]] + [0] * 63, [dcs[1], *b1[1:]], [dcs[2]] + [0] * 63, [dcs[3], *b3[1:]]], RAMP, 32)
    assert (got == ref).all()


def test_marked_alpha_blocks_write_their_bytes_row_by_row() -> None:
    # D6.3: blocks 1 and 5 (of 3 x 2) take their 64 bytes in row-major order; every other byte is untouched
    c = CASES["alpha_blocks_marked"]()
    assert c.init is not None
    got = np.frombuffer(decode(c), np.uint8).reshape(16, 24, 4)
    want = np.frombuffer(c.init, np.uint8).reshape(16, 24, 4).copy()
    want[0:8, 8:16, 3] = np.frombuffer(_pattern(64, 1), np.uint8).reshape(8, 8)
    want[8:16, 16:24, 3] = np.frombuffer(_pattern(64, 5), np.uint8).reshape(8, 8)
    assert (got == want).all()


def test_plain_alpha_form_is_the_lz_plane_without_a_mode_word() -> None:
    # D6.1, D6.2: the alpha bytes are the plane (copies from the row above), the bytes after it are ignored
    got = decode(CASES["alpha_plain"]())
    plane = bytearray(_pattern(16, 3) + bytes(112))
    for i in range(16, 128):
        plane[i] = plane[i - 16]
    assert got[3::4] == bytes(plane)


def test_dc_predictor_wraps_at_16_bits() -> None:
    # D2.8: 16000, 32000, then 48000 stored as -17536 (sample 0), then 200 (sample 153)
    got = _gray(decode(CASES["dc_wrap"]()), 32, 8)
    assert [int(got[0, 8 * c]) for c in range(4)] == [255, 255, 0, 153]
    assert all((got[:, 8 * c : 8 * c + 8] == got[0, 8 * c]).all() for c in range(4))


def test_samples_at_and_above_384_saturate() -> None:
    # D3.3: floor(2100 / 8) + 128 = 390 -> 255 (GARbro's rule would give 0); -135 -> 0
    got = _gray(decode(CASES["saturation"]()), 16, 8)
    assert (got[:, :8] == 255).all() and (got[:, 8:] == 0).all()
    px = np.frombuffer(decode(CASES["saturation_colour"]()), np.uint8).reshape(8, 8, 4)
    assert (px[..., :3] == 255).all() and (px[..., 3] == 0).all()


def test_single_leaf_trees_code_their_leaf_with_one_bit() -> None:
    # D2.4: all blocks DC 0, AC empty -> Y = Cb = Cr = 128 -> gray 128; the alpha-block tree's single leaf
    # decodes the all-zero bitmap, so no alpha byte changes
    c = CASES["single_leaf_trees"]()
    assert c.init is not None
    px = np.frombuffer(decode(c), np.uint8).reshape(8, 16, 4)
    assert (px[..., :3] == 128).all()
    assert bytes(px[..., 3].tobytes()) == c.init[3::4]


def test_a_one_bit_in_a_single_leaf_tree_is_an_error() -> None:
    # D2.4, D9: a 1 bit leads to no node. The band's codes are all-0 bits: setting the first AC byte to 0xFF
    # (after the one byte of DC codes of the 6 blocks, aligned) sends a code down the missing child.
    stream = bytearray(CASES["single_leaf_trees"]().data)
    band = 192 + 8  # 192 one-byte weights, two offset words
    assert stream[band : band + 3] == b"\x03\x80\x03"  # bitmap 0b11, count 384 (varint 0x80 0x03)
    stream[band + 4] = 0xFF
    with pytest.raises(ValueError, match="leads nowhere"):
        decode(Case(bytes(stream), frame=(16, 8, _native.ALPHA_MODE)))


def test_lz_copy_is_cut_at_the_plane_end() -> None:
    # D6.2: the copy of 10 writes pixels 62 and 63 only and ends the plane
    got = decode(CASES["lz_cut_at_plane_end"]())
    plane = bytearray(_pattern(64, 6))
    plane[62], plane[63] = plane[60], plane[61]
    assert got[3::4] == bytes(plane)


@pytest.mark.parametrize("name", ["bands_reversed", "last_word_below", "bitmap_past_columns", "weights_larger"])
def test_tolerated_layouts_decode_as_the_plain_one(name: str) -> None:
    # D9's tolerated cases: the same picture as the bands in row order
    assert decode(CASES[name]()) == decode(CASES["bands_in_order"]())


def test_a_tree_past_32_bits_is_rooted_at_its_last_parent() -> None:
    # the codes of encoders.weight_tree_codes (the rule measured on the replaced decoder) decode the DC
    # categories 2 (raw 3: +3), 1 (raw 0: -1), 0: DC 3, 2, 2; times 255: samples 95 + 128, 63 + 128 twice
    got = _gray(decode(CASES["tree_total_past_32_bits"]()), 24, 8)
    assert [int(got[0, 8 * c]) for c in range(3)] == [223, 191, 191]
