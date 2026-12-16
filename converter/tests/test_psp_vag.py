# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (signals built here from integers).
"""The VAG ADPCM encoder (utsusemi.psp.vag, its search in the C extension `psp/_native.c`): byte for byte the
pure-Python encoder it replaced, on noise at every amplitude, full-scale squares, triangles, silence, impulses and
constants, one-shot and looping, at lengths around the 28-sample block; the refusals.

`GOLDEN` holds the first 16 hex digits of the SHA-256 of each case's blocks as the pure-Python encoder (`psp/vag.py`
at commit bc2be43) wrote them; the C encoder was also compared with that encoder on every voice of the game's copies
once (lane C5's report)."""

from __future__ import annotations

import hashlib

import pytest

from utsusemi.psp import vag

Case = tuple[str, list[int], int | None, bool]


def _noise(seed: int, n: int, amp: int) -> list[int]:
    out, s = [], seed
    for _ in range(n):
        s = (s * 1103515245 + 12345) & 0x7FFFFFFF
        out.append((s >> 8) % (2 * amp + 1) - amp)
    return out


def _triangle(n: int, period: int, amp: int) -> list[int]:
    half = period // 2
    return [amp * (2 * abs(i % period - half) - half) // half for i in range(n)]


def _square(n: int, run: int) -> list[int]:
    return [32767 if (i // run) % 2 else -32768 for i in range(n)]


def cases() -> list[Case]:
    """Every case: its name, samples, loop start block (None: one-shot) and whether it loops."""
    out: list[Case] = []
    for amp in (1, 7, 100, 3000, 20000, 32767):
        for n in (1, 27, 28, 29, 1013):
            out.append((f"noise-{amp}-{n}", _noise(amp * 7 + n, n, amp), None, False))
    for run in (1, 3, 28, 50):
        out.append((f"square-{run}", _square(700, run), None, False))
    for period in (4, 50, 333):
        for amp in (5000, 32767):
            out.append((f"triangle-{period}-{amp}", _triangle(2000, period, amp), None, False))
    out += [
        ("empty", [], None, False),
        ("silence-1", [0], None, False),
        ("silence-300", [0] * 300, None, False),
        ("impulses", [32767 if i % 97 == 0 else (-32768 if i % 89 == 0 else 0) for i in range(3000)], None, False),
        ("constant-high", [32767] * 100, None, False),
        ("constant-low", [-32768] * 100, None, False),
        ("constant-odd", [-12345] * 57, None, False),
    ]
    for start in (0, 7, 35):
        out.append((f"loop-noise-{start}", _noise(start + 1, 1008, 20000), start, True))
        out.append((f"loop-triangle-{start}", _triangle(1008, 48, 30000), start, True))
    out.append(("loop-square-end", _square(29, 2), 1, True))
    out.append(("loop-one-block", _noise(5, 28, 32767), 0, True))
    out.append(("loop-partial", _noise(6, 101, 9000), 2, True))
    out.append(("not-looping-with-a-start", _noise(8, 300, 2000), 3, False))
    return out


NO_FIXED_POINT = "no fixed point"  # the loop history did not settle within the passes
GOLDEN: dict[str, str] = {
    "noise-1-1": "7c8d355b11a596ae",
    "noise-1-27": "4d5beae5eeb901f1",
    "noise-1-28": "672ee5ed482cfcbd",
    "noise-1-29": "8ae3e2fff0c2bda3",
    "noise-1-1013": "6e42f51a79d5c006",
    "noise-7-1": "2d7fb854a93f7d61",
    "noise-7-27": "3abd686a3eea8db2",
    "noise-7-28": "401ed788764ba2f2",
    "noise-7-29": "3603f5aaf34732a5",
    "noise-7-1013": "276ba57ab358def6",
    "noise-100-1": "2d47c338198eaaa6",
    "noise-100-27": "24b875017785edf9",
    "noise-100-28": "40092a5214a359bd",
    "noise-100-29": "36af8dcfe8ce0969",
    "noise-100-1013": "c8d5c284ad93d41e",
    "noise-3000-1": "a8bf0ac3c08fe6e8",
    "noise-3000-27": "19c8396a26bde96f",
    "noise-3000-28": "ed85a3d736074b17",
    "noise-3000-29": "ece50739568d05dd",
    "noise-3000-1013": "de1467c4846875b8",
    "noise-20000-1": "56d20523bc6449c6",
    "noise-20000-27": "b8c64244fd63e4bd",
    "noise-20000-28": "840cc9bb93c0572f",
    "noise-20000-29": "b6bb24253964f281",
    "noise-20000-1013": "7d0f05a7dfebd48f",
    "noise-32767-1": "c7b02714705c0a5c",
    "noise-32767-27": "f242132390183fe3",
    "noise-32767-28": "a2020e4032d2078d",
    "noise-32767-29": "1a22729854ad3c2f",
    "noise-32767-1013": "25293849b955832e",
    "square-1": "63b97ef23a9c7845",
    "square-3": "13b970037ab84841",
    "square-28": "2d47354eaf614835",
    "square-50": "76633ea3d1f20820",
    "triangle-4-5000": "659002f2b58f5337",
    "triangle-4-32767": "1ee48bcba8b68fea",
    "triangle-50-5000": "654d84bba50bf421",
    "triangle-50-32767": "8bff815f0ee139ba",
    "triangle-333-5000": "be1b89ce9e1814b2",
    "triangle-333-32767": "fac05c5b7790013d",
    "empty": "e3b0c44298fc1c14",
    "silence-1": "e7fb981394fac299",
    "silence-300": "04b4f3d2a3512c68",
    "impulses": "c413a3113ef7109f",
    "constant-high": "0c8d758479753791",
    "constant-low": "84dcee5c3f7a4d0c",
    "constant-odd": "dffd70c26a4d716e",
    "loop-noise-0": "437ac7b5f7e86e97",
    "loop-triangle-0": "06ec145019baab4a",
    "loop-noise-7": "ac3f004e64796464",
    "loop-triangle-7": NO_FIXED_POINT,
    "loop-noise-35": "594c76045d2f784a",
    "loop-triangle-35": "542c6b7d8c073d7c",
    "loop-square-end": "926da30a1000b001",
    "loop-one-block": "6ba27a87e96c7bfd",
    "loop-partial": "2fb595a2e83a65ad",
    "not-looping-with-a-start": "d80a2830f4a25107",
}


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


@pytest.mark.parametrize("case", cases(), ids=lambda c: c[0])
def test_the_encoder_writes_the_bytes_of_the_python_encoder_it_replaced(case: Case) -> None:
    name, pcm, start, loop = case
    if GOLDEN[name] == NO_FIXED_POINT:  # the pure-Python encoder refused it too
        with pytest.raises(ValueError, match="did not converge"):
            vag.encode(pcm, start, loop)
        return
    got = vag.encode(pcm, start, loop)
    assert _digest(got) == GOLDEN[name], f"case {name}: blocks differ from the pure-Python encoder's"
    assert len(got) == 16 * -(-len(pcm) // 28), f"case {name}: not padded to whole blocks"


def test_a_loop_decodes_to_the_same_samples_on_every_pass() -> None:
    pcm = _triangle(1008, 48, 30000)
    blocks = vag.encode(pcm, 35, True)
    first, second = vag.loop_passes(blocks, 35, 2)
    assert first == second, "a loop's passes decode differently: the loop-start history is not the fixed point"


@pytest.mark.parametrize(
    ("pcm", "start", "loop", "what"),
    [
        ([0] * 56, None, True, "loop needs a loop_start_block inside the data"),
        ([0] * 56, 2, True, "loop needs a loop_start_block inside the data"),
        ([0] * 56, -1, True, "loop needs a loop_start_block inside the data"),
        ([], 0, True, "loop needs a loop_start_block inside the data"),
        ([32768], None, False, "one channel of 16-bit values"),
        ([-32769], None, False, "one channel of 16-bit values"),
        ([[0, 0]], None, False, "one channel of 16-bit values"),
    ],
)
def test_the_refusals(pcm: list[int], start: int | None, loop: bool, what: str) -> None:
    with pytest.raises(ValueError, match=what):
        vag.encode(pcm, start, loop)
