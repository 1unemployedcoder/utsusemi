# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""X-FUZZ-1 (docs/design/style.md): every decoder of the converter is fed seeded random mutations of a
synthetic valid input - the count per decoder is spec/tests.toml check.X-FUZZ-1 (read through the
generated utsusemi.gen.tests) - and each result must be an output or the decoder's own error: never a
crash, a hang, another exception type or (in the gate's second run on the extension built with the
undefined-behaviour sanitizer, X-UB-1) a sanitizer trap. A crash or a trap ends the test process; a hang
ends it through faulthandler's watchdog.

The decoders' own errors: each Python module raises its own class (PictureError, LayerError, ...); the C
extension raises ValueError with the reason, and a wrapper that passes it on (picture, layers, sound)
counts as raising it when the exception comes from its call into `_native`."""

from __future__ import annotations

import faulthandler
import random
import struct
import traceback
import zlib
from collections.abc import Callable
from pathlib import Path

import pytest

from encoders import (
    alpha_lz_literals,
    cbg1_encode,
    cbg2_encode,
    dct_stream,
    dsc_encode,
    fake_vorbis_ogg,
)
from synthetic import scenario_file
from utsusemi.bgi import _native, bfmovie, layers, picture, scenario, sound
from utsusemi.bgi.arc import Archive, ArchiveError, build_archive
from utsusemi.gen.tests import CHECK_X_FUZZ_1_MUTATIONS_PER_DECODER as MUTATIONS

WATCHDOG_S = 120  # one decoder's whole run; a hang in any single call ends the process with tracebacks
EXTREMES = (0, 1, 0x7F, 0x80, 0xFF, 0x7FFF, 0xFFFF, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF)


def mutate(data: bytes, rng: random.Random) -> bytes:
    """One to three of: a flipped bit, a random byte, an extreme 32-bit value, a truncation, inserted or
    deleted bytes, a duplicated slice."""
    b = bytearray(data)
    for _ in range(rng.randint(1, 3)):
        op = rng.randrange(7)
        pos = rng.randrange(len(b)) if b else 0
        if op == 0 and b:
            b[pos] ^= 1 << rng.randrange(8)
        elif op == 1 and b:
            b[pos] = rng.randrange(256)
        elif op == 2 and len(b) >= 4:
            struct.pack_into("<I", b, rng.randrange(len(b) - 3), rng.choice(EXTREMES))
        elif op == 3:
            del b[rng.randrange(len(b) + 1) :]
        elif op == 4:
            b[pos:pos] = bytes(rng.randrange(256) for _ in range(rng.randint(1, 8)))
        elif op == 5 and b:
            del b[pos : pos + rng.randint(1, 16)]
        elif op == 6 and b:
            n = rng.randint(1, 32)
            b[pos:pos] = b[pos : pos + n]
    return bytes(b)


def _from_native(exc: BaseException) -> bool:
    """A plain ValueError raised by the C extension, passed on by the wrapper that called it."""
    frames = traceback.extract_tb(exc.__traceback__)
    return type(exc) is ValueError and bool(frames) and "_native." in (frames[-1].line or "")


# ---- the synthetic valid inputs ----------------------------------------------------------------------------


def _quant() -> bytes:
    return bytes([1] * 64 + [1] * 64)


def _block(dc: int, ac: int = 0) -> list[int]:
    b = [0] * 64
    b[0], b[1] = dc, ac
    return b


def _cbg2() -> bytes:
    bands = [{c: [_block(16 * (r + 1) + c, 3), _block(0), _block(0)] for c in range(2)} for r in range(2)]
    alpha = bytes((x * 13 + y * 7) & 0xFF for y in range(16) for x in range(16))
    return cbg2_encode(10, 9, 32, _quant(), bands, alpha_plane=alpha)


def _bfmovie() -> bytes:
    w, h = 16, 8
    alpha = struct.pack("<I", 1) + alpha_lz_literals(bytes([255]) * 128)
    frames = [dct_stream(w, h, 3, [{0: [_block(0)] * 3, 1: [_block(40, 2)] * 3}], alpha) for _ in range(2)]
    head = bytearray(0x40)
    head[:16] = bfmovie.BFM_MAGIC
    struct.pack_into("<7I", head, 0x10, 0x10001, w, h, 32, 2, 15, len(frames))
    struct.pack_into("<I", head, 0x2C, 4)
    offs, pos = [], 0xC0 + 4 * len(frames)
    for f in frames:
        offs.append(pos)
        pos += len(f)
    return bytes(head) + _quant() + struct.pack(f"<{len(frames)}I", *offs) + b"".join(frames)


def _raw_picture() -> bytes:
    return struct.pack("<HHIII", 4, 3, 24, 0, 0) + bytes((i * 5) & 0xFF for i in range(4 * 3 * 3))


def _scenario_input() -> bytes:
    return scenario_file([("a line", "Speaker"), ("two", 0)], ["one", "two"], "v_000001")


def _bw() -> bytes:
    return sound.build_bw(fake_vorbis_ogg(2, 44100, 4410), frames=4410, rate=44100, channels=2, loop=1, loop_start=0)


def _layers() -> bytes:
    return layers.bse_encrypt(dsc_encode(b"a payload under two layers " * 8), key=0x5555, version=0x101)


def _archive() -> bytes:
    return build_archive([("one", b"first entry"), ("two", dsc_encode(b"second entry " * 6)), ("three", b"")])


# ---- the decoders -----------------------------------------------------------------------------------------------


def _read_archive(data: bytes, _tmp: Path) -> None:
    with Archive.from_bytes(data) as a:
        for e in a.entries:
            a.read(e)


def _scenario(data: bytes) -> None:
    f = scenario.parse(data)
    list(scenario.iter_tokens(f))


Decoder = Callable[[bytes, Path], object]
CASES: dict[str, tuple[Callable[[], bytes], Decoder, type[Exception] | None]] = {
    # name: (valid input, decoder, its own error class; None: the C extension's ValueError)
    "dsc": (lambda: dsc_encode(bytes(range(256)) * 3), lambda d, _t: _native.dsc_decode(d), None),
    "cbg1": (lambda: cbg1_encode(bytes(range(96)), 8, 4, 24), lambda d, _t: picture.decode(d), picture.PictureError),
    "cbg2": (_cbg2, lambda d, _t: picture.decode(d), picture.PictureError),
    "raw_picture": (_raw_picture, lambda d, _t: picture.decode(d), picture.PictureError),
    "bf_movie": (_bfmovie, lambda d, _t: list(bfmovie.frames(d)), bfmovie.BfMovieError),
    "ogg_pages": (lambda: fake_vorbis_ogg(2, 44100, 9000), lambda d, _t: _native.ogg_scan(d), None),
    "sound": (_bw, lambda d, _t: sound.ogg_payload(d), sound.SoundError),
    "layers": (_layers, lambda d, _t: layers.unwrap(d), layers.LayerError),
    "archive": (_archive, _read_archive, ArchiveError),
    "scenario": (_scenario_input, lambda d, _t: _scenario(d), scenario.ScenarioError),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_decoder_survives_seeded_mutations(name: str, tmp_path: Path) -> None:
    make, decode, own = CASES[name]
    valid = make()
    decode(valid, tmp_path)  # the input is valid: it decodes
    rng = random.Random(zlib.crc32(name.encode()))
    outcomes = {"output": 0, "error": 0}
    faulthandler.dump_traceback_later(WATCHDOG_S, exit=True)
    try:
        for i in range(MUTATIONS):
            data = mutate(valid, rng)
            try:
                decode(data, tmp_path)
            except Exception as exc:
                if not ((own is not None and isinstance(exc, own)) or _from_native(exc)):
                    raise AssertionError(f"{name} mutation {i}: {type(exc).__name__}: {exc}") from exc
                outcomes["error"] += 1
            else:
                outcomes["output"] += 1
    finally:
        faulthandler.cancel_dump_traceback_later()
    assert outcomes["output"] + outcomes["error"] == MUTATIONS
    assert outcomes["error"] > 0  # the mutations reach the decoder's checks
