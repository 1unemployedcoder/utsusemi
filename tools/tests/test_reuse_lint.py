# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/reuse_lint.py: a file whose encoding-detection prefix ends inside a multibyte character keeps
its header for reuse (G-SPDX-1)."""

from __future__ import annotations

import reuse.extract as extract

import reuse_lint

# text whose characters take two (Cyrillic) or three (em dash) bytes in UTF-8, built from code points
CYRILLIC = ("".join(chr(c) for c in range(0x430, 0x450)) + " ").encode()
EM_DASH = ("a design note " + chr(0x2014) + " with a dash ").encode()
A, YA, DASH = chr(0x430), chr(0x44F), chr(0x2014)


def _cut_after_lead(text: bytes, size: int) -> bytes:
    body = (text * (size // len(text) + 2))[:size]
    while body[-1] < 0xC0:  # move the boundary until the last byte opens a sequence
        body = body[:-1]
    return body


def test_whole_utf8_prefix_drops_only_an_incomplete_tail() -> None:
    assert reuse_lint.whole_utf8_prefix(b"abc") == b"abc"
    assert reuse_lint.whole_utf8_prefix((A + YA).encode()) == (A + YA).encode()
    assert reuse_lint.whole_utf8_prefix((A + YA).encode()[:-1]) == A.encode()
    assert reuse_lint.whole_utf8_prefix(("x" + DASH).encode()[:-1]) == b"x"
    assert reuse_lint.whole_utf8_prefix(("x" + DASH).encode()[:-2]) == b"x"
    assert reuse_lint.whole_utf8_prefix(("x" + DASH).encode()) == ("x" + DASH).encode()
    assert reuse_lint.whole_utf8_prefix(b"") == b""


def test_a_cut_character_defeats_reuse_and_the_fix_restores_utf8() -> None:
    chunk = _cut_after_lead(CYRILLIC, 2048)
    assert extract.detect_encoding(chunk) is None  # the failure the gate met, for the claimed reason
    assert reuse_lint.utf8_first(extract.detect_encoding, chunk) == "utf_8"


def test_valid_utf8_is_utf8_and_other_bytes_reach_the_detector() -> None:
    def detector(chunk: bytes) -> str:
        return "detector"

    assert reuse_lint.utf8_first(detector, _cut_after_lead(EM_DASH, 2048)) == "utf_8"  # charset_normalizer: mac_iceland
    assert reuse_lint.utf8_first(detector, CYRILLIC * 4) == "utf_8"  # and gb18030 here
    assert reuse_lint.utf8_first(detector, bytes([0x41, 0xE9, 0x42])) == "detector"  # Latin-1 e acute: not UTF-8
