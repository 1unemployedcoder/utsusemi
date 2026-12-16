# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: video.md section 1 (the encoder settings, screen size), ADR-0010 (path A: H.264 in our PSMF),
# converter.md sections 4 and 5 (the pinned x264 with fixed arguments and one thread); moved from tools/gen_media.py
# (ruling LR-7), its output byte for byte the Stage 0 movies the PSP decoded (T-HW-MEDIA).
"""Pass 11, movies (docs/design/subsystems/converter.md section 4, `h264`, `psmf`; video.md section 1; ADR-0010): frames
of the screen's size, 4:2:0, as a PSMF the Media Engine plays.

`encode` runs x264 at its pin (`common.run`) with the Stage 0 settings, fixed (video.md section 1: Main profile up to
`h264_level_max`, no B-frames, `h264_ref_frames`, an AUD on every AU, SPS and PPS before every IDR, NAL HRD, a VBV that
keeps every AU under `psmf_au_max_bytes`, `--threads 1` for determinism, converter.md section 5) at a bit rate (the
start `h264_kbps_start`, Check 3 item 5 picks it per movie) on a YUV4MPEG2 file (`y4m` writes one); the stream is cut
into access units under the PSP's checks (`h264.psp_access_units`), muxed (`psmf.mux`) and parsed back, its AU tables
checked against the stream (`psmf.check_tables`). The movie's audio is a stream asset of its own (`mp3`)."""

from __future__ import annotations

import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ..common import ConverterError, run
from ..gen import params, vram
from . import h264, psmf
from .psmf import MuxFacts

W, H = vram.SCREEN
LEVEL = str(params.CONVERTER_PSP_PARAMS_H264_LEVEL_MAX)
LEVEL_IDC = round(params.CONVERTER_PSP_PARAMS_H264_LEVEL_MAX * 10)
REFS = str(params.CONVERTER_PSP_PARAMS_H264_REF_FRAMES)
AU_MAX = params.CONVERTER_PSP_PARAMS_PSMF_AU_MAX_BYTES
KBPS = params.CONVERTER_PSP_PARAMS_H264_KBPS_START
GOP = "30"  # frames between IDRs (each starts a PSMF pack group: a resume restarts at the last one, video.md section 2)
VBV = ("--vbv-maxrate", "1500", "--vbv-bufsize", "480")  # kbit/s and kbit: the Stage 0 VBV, every AU under AU_MAX


class MovieError(ConverterError):
    """Frames x264 or the PSP's checks refuse: another size, a stream past the PSP's profile, an AU count that is not
    the frame count."""


@dataclass(frozen=True)
class Movie:
    """An encoded movie: its PSMF, the muxer's layout facts, the access units with the SPS and PPS (the bench's raw-NAL
    container is made of them) and the AU sizes the PSMF's tables hold."""

    psmf: bytes
    facts: MuxFacts
    aus: tuple[h264.AccessUnit, ...]
    sps_nal: bytes
    pps_nal: bytes
    sizes: tuple[int, ...]


def x264_args(kbps: int = KBPS) -> list[str]:
    """x264's fixed arguments (see the module text), without the rate, the input and the output."""
    return [
        *("--profile", "main", "--level", LEVEL, "--preset", "medium"),
        *("--bframes", "0", "--ref", REFS, "--weightp", "0", "--keyint", GOP, "--min-keyint", GOP, "--no-scenecut"),
        *("--aud", "--nal-hrd", "vbr", *VBV, "--bitrate", str(kbps)),
        *("--threads", "1", "--sar", "1:1"),
    ]


def y4m(path: Path, frames: Iterable[bytes], fps: tuple[int, int]) -> int:
    """Write 4:2:0 frames of the screen's size (Y, then U, then V planes) as a YUV4MPEG2 file; the frame count."""
    size = W * H * 3 // 2
    count = 0
    with path.open("wb") as f:
        f.write(f"YUV4MPEG2 W{W} H{H} F{fps[0]}:{fps[1]} Ip A1:1 C420jpeg\n".encode("ascii"))
        for frame in frames:
            if len(frame) != size:
                raise MovieError(f"a frame of {len(frame)} bytes, the screen's 4:2:0 frame is {size}")
            f.write(b"FRAME\n" + frame)
            count += 1
    return count


def encode(source: Path, fps: tuple[int, int], frames: int, kbps: int = KBPS) -> Movie:
    """The movie of a YUV4MPEG2 file of `frames` frames of the screen's size at `fps` (see the module text)."""
    with tempfile.TemporaryDirectory(prefix="utsusemi-movie-") as tmp:
        es_path = Path(tmp) / "movie.264"
        args = ["--quiet", *x264_args(kbps), "--fps", f"{fps[0]}/{fps[1]}", "--demuxer", "y4m"]
        done = run("x264", [*args, "-o", str(es_path), str(source)])
        if done.returncode != 0 or not es_path.is_file():
            raise MovieError(f"x264 failed (exit {done.returncode}): {done.stderr.decode(errors='replace')[-400:]}")
        es = es_path.read_bytes()
    try:
        aus, sps, sps_nal, pps_nal = h264.psp_access_units(es, W, H, AU_MAX, LEVEL_IDC)
    except ValueError as e:
        raise MovieError(f"the stream is not the PSP's: {e}") from None
    if len(aus) != frames or (sps["width"], sps["height"]) != (W, H):
        raise MovieError(f"{len(aus)} AUs of {sps['width']}x{sps['height']}, expected {frames} of {W}x{H}")
    data, facts = psmf.mux(aus, fps[0], fps[1], W, H)
    sizes = psmf.check_tables(psmf.parse(data))
    if len(sizes) != frames:
        raise MovieError(f"the PSMF's tables hold {len(sizes)} AUs of {frames}")
    return Movie(data, facts, tuple(aus), sps_nal, pps_nal, tuple(sizes))
