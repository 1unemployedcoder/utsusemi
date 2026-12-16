# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (a movie of tools/gen_media.py, a tone built here) and the pspautotests reference PSMF
# read from the .tools checkout at test time (style.md L-CR-3: never copied into the repository).
"""The video smoke's package (engine/tests/psp/video/Makefile): every class's pack (formats.toml [pack]) through the
converter's packer, the movie class holding, in this order:

- [0] the synthetic movie of our muxer: tools/gen_media.py's mov25.pmf (750 frames at 25 fps, each showing its index
  in binary cells), as a movie asset ([asset.movie]) naming [1];
- [1] its track: a tone of the movie's length through the converter's MP3 encoder ([asset.stream]);
- [2] the pspautotests reference PSMF (190 frames at 30000/1001 fps, 144 x 80), a movie without a track;
- [3] the reference with its PSMF header's magic broken: the error path.

usage: package.py <gen_media folder> <reference PSMF> <output folder outside the repository>"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np

from utsusemi.gen import formats as gf
from utsusemi.psp import mp3
from utsusemi.psp import pack as pk

MOV25 = (750, (25, 1))  # gen_media's mov25: frames, rate
REFERENCE = (190, (30000, 1001))  # the reference PSMF's frames and rate (its 6.34 s of 29.97 fps)
TRACK_ID = pk.asset_id("movie", 1)
TONE_HZ, TONE_AMP = 440, 4000


def movie(psmf: bytes, frames: int, fps: tuple[int, int], audio: int) -> bytes:
    """A movie asset: its header, the PSMF from the next sector ([asset.movie]; the converter's `records.movie`), its
    play length its frames at its rate (a container of no other length)."""
    at = -(-gf.AssetMovie.FORMAT.size // gf.META_SECTOR) * gf.META_SECTOR
    length = frames * 1_000_000 * fps[1] // fps[0]
    head = gf.AssetMovie(
        psmf_offset=at,
        psmf_size=len(psmf),
        audio=audio,
        frames=frames,
        fps_num=fps[0],
        fps_den=fps[1],
        duration_us=length,
        crop=0,
    )
    return head.pack() + bytes(at - gf.AssetMovie.FORMAT.size) + psmf


def track(frames: int, fps: tuple[int, int]) -> bytes:
    """A stereo tone as long as the movie, as a stream asset."""
    n = frames * gf.META_PCM_RATE_HZ * fps[1] // fps[0]
    t = np.arange(n)
    tone = np.round(np.sin(2 * np.pi * TONE_HZ * t / gf.META_PCM_RATE_HZ) * TONE_AMP).astype(np.int16)
    length_us = -(-n * 1_000_000 // gf.META_PCM_RATE_HZ)  # its frames / rate in whole us, rounded up (ruling LR-66)
    return mp3.encode(np.stack([tone, tone], axis=1), gf.META_PCM_RATE_HZ, duration_us=length_us).blob()


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__.splitlines()[-1], file=sys.stderr)
        return 2
    media, reference, out = Path(argv[1]), Path(argv[2]), Path(argv[3])
    mov25 = (media / "mov25.pmf").read_bytes()
    ref = reference.read_bytes()
    broken = b"X" + ref[1:]
    assets = [
        ("movie", movie(mov25, *MOV25, TRACK_ID)),
        ("stream", track(*MOV25)),
        ("movie", movie(ref, *REFERENCE, 0)),
        ("movie", movie(broken, *REFERENCE, 0)),
    ]
    files: dict[str, bytes] = {}
    makers = [
        (kind, (lambda data=data: data), 0) for kind, data in assets
    ]  # the packer makes each asset when it lays it out (no picture here: no chain levels)
    for cls in sorted(gf.CLASSES):
        parts = pk._packs(cls, makers if cls == "movie" else [], pk.PART_MAX)
        files |= {name: b"".join(part.chunks()) for name, part in parts.items()}
    package_id = hashlib.sha256(b"".join(files[k] for k in sorted(files))).digest()[:16]
    out.mkdir(parents=True, exist_ok=True)
    for name, data in sorted(files.items()):
        (out / name).write_bytes(pk.stamp(data, package_id) + data[pk.HEADER :])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
