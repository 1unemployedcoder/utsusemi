# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`reuse lint` (the gate's G-SPDX-1 step) with one fix at our boundary.

reuse guesses a file's encoding from a fixed-size prefix of its bytes with charset_normalizer. When
that prefix ends inside a multibyte UTF-8 character the detector finds no encoding, reuse reads no
header, and a file with a correct SPDX header is reported as unlicensed — depending only on where the
prefix boundary falls (measured with reuse 6.3.0: the Cyrillic of the owner's overview; em dashes in
three design documents when their boundary moves). The detector also names other encodings for valid
UTF-8 (gb18030 for Cyrillic, mac_iceland around an em dash). So the prefix is trimmed to its last whole
character, and a prefix that is valid UTF-8 is UTF-8; only other bytes reach the detector.

Usage: tools/reuse_lint.py [reuse lint options]
"""

from __future__ import annotations

import sys
from collections.abc import Callable

import reuse.extract as extract


def whole_utf8_prefix(chunk: bytes) -> bytes:
    """`chunk` without a trailing incomplete UTF-8 sequence (at most three bytes are dropped)."""
    for back in range(1, min(4, len(chunk)) + 1):
        byte = chunk[-back]
        if byte < 0x80:  # ASCII: no sequence is cut
            return chunk
        if byte >= 0xC0:  # the lead byte of the last sequence
            need = 2 if byte < 0xE0 else 3 if byte < 0xF0 else 4
            return chunk if back >= need else chunk[:-back]
    return chunk  # only continuation bytes: not UTF-8 at its end; leave it to the detector


def utf8_first(detect: Callable[[bytes], str | None], chunk: bytes) -> str | None:
    """UTF-8 for a chunk that is valid UTF-8 once trimmed to whole characters; `detect` for any other."""
    whole = whole_utf8_prefix(chunk)
    try:
        whole.decode("utf-8")
    except UnicodeDecodeError:
        return detect(whole)
    return "utf_8"


def main(argv: list[str]) -> None:
    detect = getattr(extract, "detect_encoding", None)
    if detect is None:  # the pinned reuse changed: re-check the fix before relying on it
        sys.exit("reuse_lint: reuse.extract.detect_encoding no longer exists; review tools/reuse_lint.py")

    def detect_encoding(chunk: bytes) -> str | None:
        return utf8_first(detect, chunk)

    extract.detect_encoding = detect_encoding
    from reuse.cli.main import main as reuse_main  # after the patch: reuse resolves the name at call time

    # the patch lives in this process only: reuse's worker processes would start fresh (spawn on macOS)
    sys.argv = ["reuse", "--no-multiprocessing", "lint", *argv]
    reuse_main()


if __name__ == "__main__":
    main(sys.argv[1:])
