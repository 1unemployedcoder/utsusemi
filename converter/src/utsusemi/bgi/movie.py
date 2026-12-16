# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work (ffprobe and ffmpeg run as external programs only).
"""Movies stored as plain entries: identified by magic, probed and fully
decoded by ffprobe / ffmpeg straight from the archive (the `subfile`
protocol), so nothing is copied out. Both run through `common.run` at their
pinned version (INV-CONV-2)."""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

from .. import common
from ..common import ConverterError, JsonObject, JsonValue

MPEG_PS = b"\x00\x00\x01\xba"


class MovieError(ConverterError):
    pass


def kind(head: bytes) -> str | None:
    if head.startswith(MPEG_PS):
        return "mpeg-ps"
    return None


def subfile(path: Path, offset: int, size: int) -> str:
    # subfile,,start,S,end,E,,:path  (E exclusive); the path may contain anything after ':'
    return f"subfile,,start,{offset},end,{offset + size},,:{path}"


def require_tools() -> None:
    """ffprobe and ffmpeg present at their pins (ToolMissingError / ToolVersionError otherwise)."""
    for tool in ("ffprobe", "ffmpeg"):
        common.resolve(tool)


def probe(path: Path, offset: int, size: int, full_decode: bool = True) -> JsonObject:
    """Streams, duration and frame count via ffprobe; with `full_decode`, every
    frame and audio packet decoded by ffmpeg with any error reported."""
    url = subfile(path, offset, size)
    cmd = [
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-count_packets",
        url,
    ]
    p = common.run("ffprobe", cmd, text=True)
    if p.returncode != 0:
        raise MovieError(f"ffprobe failed: {p.stderr.strip()[:300]}")
    info = json.loads(p.stdout)
    streams: list[JsonValue] = []
    for s in info.get("streams", []):
        d: JsonObject = {"type": s.get("codec_type"), "codec": s.get("codec_name")}
        if s.get("codec_type") == "video":
            rate = s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1"
            d.update(
                width=s.get("width"),
                height=s.get("height"),
                fps=float(Fraction(rate)) if rate != "0/0" else None,
                pix_fmt=s.get("pix_fmt"),
                packets=int(s["nb_read_packets"]) if "nb_read_packets" in s else None,
            )
        elif s.get("codec_type") == "audio":
            d.update(
                sample_rate=int(s.get("sample_rate", 0)),
                channels=s.get("channels"),
                bit_rate=int(s["bit_rate"]) if s.get("bit_rate") else None,
                packets=int(s["nb_read_packets"]) if "nb_read_packets" in s else None,
            )
        streams.append(d)
    fmt = info.get("format", {})
    out: JsonObject = {
        "container": fmt.get("format_name"),
        "duration_s": float(fmt["duration"]) if fmt.get("duration") else None,
        "bit_rate": int(fmt["bit_rate"]) if fmt.get("bit_rate") else None,
        "streams": streams,
    }
    if full_decode:
        dec = common.run("ffmpeg", ["-nostdin", "-v", "error", "-i", url, "-map", "0", "-f", "null", "-"], text=True)
        if dec.returncode != 0 or dec.stderr.strip():
            raise MovieError(f"ffmpeg decode reported errors: {dec.stderr.strip()[:300]}")
        out["full_decode"] = "clean"
    return out


def frame_png(path: Path, offset: int, size: int, at_ms: int, width: int, height: int) -> bytes:
    """The movie's frame shown at `at_ms` (the first decoded at or after it; past its end, its last), scaled to
    `width` x `height`, as a PNG: the framing review's preview (it exists only in memory and in the response)."""
    url = subfile(path, offset, size)
    args = ["-nostdin", "-v", "error", "-ss", f"{max(0, at_ms) / 1000:.3f}", "-i", url, "-an", "-frames:v", "1",
            "-vf", f"scale={width}:{height}:flags=bilinear", "-f", "image2pipe", "-c:v", "png", "pipe:1"]  # fmt: skip
    p = common.run("ffmpeg", args)
    if p.returncode != 0 or not p.stdout.startswith(b"\x89PNG"):
        tail = ["-sseof", "-1", "-i", url, "-an", "-frames:v", "1"]  # past its end: a frame of its last second
        p = common.run("ffmpeg", ["-nostdin", "-v", "error", *tail, "-vf", f"scale={width}:{height}:flags=bilinear",
                                  "-f", "image2pipe", "-c:v", "png", "pipe:1"])  # fmt: skip
    if p.returncode != 0 or not p.stdout.startswith(b"\x89PNG"):
        raise MovieError(f"ffmpeg gave no frame at {at_ms} ms")
    return bytes(p.stdout)


def decode_ogg_clean(ogg: bytes) -> str | None:
    """Decode an Ogg Vorbis stream to nowhere; None when clean, else ffmpeg's complaint."""
    p = common.run("ffmpeg", ["-nostdin", "-v", "error", "-f", "ogg", "-i", "pipe:0", "-f", "null", "-"], input=ogg)
    if p.returncode != 0 or p.stderr.strip():
        return p.stderr.decode("utf-8", "replace").strip()[:300] or f"ffmpeg exit {p.returncode}"
    return None
