# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Print or check entries of a PSP PARAM.SFO (PSF) file.

sfo.py PARAM.SFO                 print every entry as KEY=value
sfo.py PARAM.SFO KEY=VALUE ...   exit 1 unless every KEY has exactly VALUE
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path


def _value(fmt: int, raw: bytes) -> str:
    if fmt == 0x0404:  # uint32
        return str(struct.unpack("<I", raw)[0])
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")  # utf-8, NUL-terminated or not


def read_sfo(path: str) -> dict[str, str]:
    data = Path(path).read_bytes()
    magic, _version, key_start, data_start, count = struct.unpack_from("<4sIIII", data, 0)
    if magic != b"\x00PSF":
        raise ValueError(f"{path}: not a PSF file")
    entries: dict[str, str] = {}
    for i in range(count):
        key_off, fmt, length, _max_len, data_off = struct.unpack_from("<HHIII", data, 20 + 16 * i)
        end = data.index(b"\x00", key_start + key_off)
        key = data[key_start + key_off : end].decode("ascii")
        raw = data[data_start + data_off : data_start + data_off + length]
        value = _value(fmt, raw)
        if key in entries:
            raise ValueError(f"{path}: duplicate key {key}")
        entries[key] = value
    return entries


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    entries = read_sfo(argv[1])
    if len(argv) == 2:
        for k, v in entries.items():
            print(f"{k}={v}")
        return 0
    ok = True
    for want in argv[2:]:
        key, _, value = want.partition("=")
        got = entries.get(key)
        if got != value:
            print(f"{argv[1]}: {key}={got!r}, expected {value!r}", file=sys.stderr)
            ok = False
        else:
            print(f"{argv[1]}: {key}={got} ok")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
