# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""PSX/PSP "VAG" ADPCM (the format sceSasCore plays): encoder and reference decoder.

Each 16-byte block holds 28 samples: byte 0 = filter << 4 | shift, byte 1 = flags
(bit 0 loop end, bit 1 repeat, bit 2 loop start), 14 bytes of 4-bit residuals, low nibble
first. Decoding: s = sext4(n) << 12 >> shift, plus the prediction from the two previous
output samples with the coefficient pairs below (in 1/64), clamped to 16 bits.

A loop point has to sit on a block boundary. When the voice jumps from the loop end back to
the loop start, the decoder's history is the last two samples of the loop, not what came
before the loop start on the first pass. The encoder therefore encodes the loop-start block
against the loop end's decoded samples and iterates until that history is a fixed point:
then every pass through the loop decodes to identical samples and the seam is exact. (Only
the first entry into the loop, from silence or an intro, sees a different history.)
"""

from __future__ import annotations

import struct
from collections.abc import Sequence

import numpy as np
import numpy.typing as npt

from . import _native

COEF = ((0, 0), (60, 0), (115, -52), (98, -55), (122, -60))
SAMPLES_PER_BLOCK = 28

FLAG_LOOP_END = 0x01
FLAG_REPEAT = 0x02
FLAG_LOOP_START = 0x04


def _clamp16(v: int) -> int:
    return -32768 if v < -32768 else (32767 if v > 32767 else v)


def _predict(f: int, h1: int, h2: int) -> int:
    k0, k1 = COEF[f]
    return (h1 * k0 + h2 * k1) >> 6


def encode(
    pcm_in: Sequence[int] | npt.NDArray[np.integer], loop_start_block: int | None = None, loop: bool = False
) -> bytes:
    """Encodes mono int16 samples. The length is padded with zeros to whole blocks.

    loop=False: one-shot; the last block carries FLAG_LOOP_END (the voice ends there).
    loop=True: blocks from loop_start_block to the last repeat forever, seamlessly (see the
    module notes); raises if the loop history does not settle.
    Returns the raw ADPCM blocks (no VAG header). The search runs in the C extension (`_native.c`).
    """
    pcm = np.asarray(pcm_in, dtype=np.int64)
    if pcm.ndim != 1 or (pcm.size and (pcm.min() < -32768 or pcm.max() > 32767)):
        raise ValueError("VAG samples are one channel of 16-bit values")
    start = -1 if loop_start_block is None else loop_start_block
    return _native.vag_encode(pcm.astype(np.int16).tobytes(), start, loop)


def loop_passes(data: bytes, loop_start_block: int, passes: int = 3) -> list[list[int]]:
    """Decodes the loop region `passes` times with continuous history, as the SPU/SAS plays
    it after the first entry. Returns the list of decoded passes (int16 lists)."""
    out: list[list[int]] = []
    first = decode(data)
    h1, h2 = first[-1], first[-2]
    region = data[loop_start_block * 16 :]
    for _ in range(passes):
        dec = decode(region, h1, h2)
        out.append(dec)
        h1, h2 = dec[-1], dec[-2]
    return out


def decode(data: bytes, h1: int = 0, h2: int = 0) -> list[int]:
    """Reference decoder (plays once through, ignoring loop flags). Returns int16 list."""
    out: list[int] = []
    for b in range(0, len(data), 16):
        hdr = data[b]
        f = (hdr >> 4) & 0x0F
        shift = hdr & 0x0F
        if f > 4:
            raise ValueError(f"bad filter {f} in block {b // 16}")
        for i in range(14):
            byte = data[b + 2 + i]
            for nib in (byte & 0x0F, byte >> 4):
                n = nib - 16 if nib >= 8 else nib
                y = _clamp16(((n << 12) >> shift) + _predict(f, h1, h2))
                out.append(y)
                h2, h1 = h1, y
    return out


def vag_file(adpcm: bytes, sample_rate: int, name: str) -> bytes:
    """Standard 48-byte big-endian "VAGp" header (version 0x20) + the ADPCM blocks."""
    hdr = struct.pack(
        ">4sIIII12s16s",
        b"VAGp",
        0x20,
        0,
        len(adpcm),
        sample_rate,
        b"\0" * 12,
        name.encode("ascii")[:15].ljust(16, b"\0"),
    )
    return hdr + adpcm
