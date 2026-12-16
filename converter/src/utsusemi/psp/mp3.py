# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: audio.md sections 1 and 4 (the decoder delay, the frame index, seeking), spec/formats.toml
# `[asset.stream]`, converter.md section 5 (pinned tools, fixed arguments); format facts: ISO/IEC 11172-3 (the MPEG-1
# audio frame header and Layer III side information) and LAME's documented Info tag (delay and padding, 12 bits each).
"""Pass 11, MP3 streams (docs/design/subsystems/converter.md section 4, `mp3`; audio.md sections 1 and 4; R-28).

`encode` turns 16-bit PCM (mono or stereo, as `ir.route` decides; at another rate resampled to `meta.pcm_rate_hz` by
`pcm`, a loop with it, INV-AUD-4) into a stream asset: LAME at its
pin (`common.run`, `tools/versions.toml`) with fixed arguments, CBR at `converter.psp.params.mp3_kbps`, joint stereo or
mono, the PCM fed raw on standard input; the file LAME writes holds its Info tag in a first frame of no audio, which
gives the encoder delay and the padding after the last sample, so `frames x 1152 = delay + samples + padding` is
checked, and the tag's frame is not stored. LAME has no switch that disables the padding bit: a frame is
`converter.psp.params.mp3_frame_bytes` bytes, one more with the bit set (audio.md section 4), so every frame is
parsed (MPEG-1 Layer III, the rate and bit rate above, no other size) and the asset carries a frame index:
- the asset: the 48-byte header, the index, then the frames from the next sector boundary (`data_offset`);
- the index (`index_offset`): one u32 per `asset.stream.index_every_frames` frames, the byte offset of the group's
  first frame from `data_offset`, then one bit per frame (least significant first) set when its padding bit is: a seek
  to frame k reads its group's offset and adds the sizes of the frames before k in the group (`seek`);
- `decoder_delay`: the encoder delay plus `asset.stream.decoder_delay_samples` (the ISO decoder's), the samples the
  runtime discards before the first PCM sample; `total_samples` the PCM's; a loop's start and end in PCM samples
  (`loop_start` 0xFFFFFFFF and `loop_end` 0 when the stream does not loop); `duration_us` the play length the caller
  gives, the timeline's (`ir.plan.Asset.length_us`, ruling LR-66), not the PCM's."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..common import ConverterError, run
from ..gen import formats as gf
from ..gen import params
from .pcm import resample

RATE = gf.META_PCM_RATE_HZ
KBPS = params.CONVERTER_PSP_PARAMS_MP3_KBPS
FRAME_BYTES = params.CONVERTER_PSP_PARAMS_MP3_FRAME_BYTES
SAMPLES_PER_FRAME = 1152  # MPEG-1 Layer III
EVERY = gf.ASSET_STREAM_INDEX_EVERY_FRAMES
ISO_DELAY = gf.ASSET_STREAM_DECODER_DELAY_SAMPLES
SECTOR = gf.META_SECTOR
HEADER = gf.AssetStream.FORMAT.size
NO_LOOP = 0xFFFFFFFF
U32 = 0xFFFFFFFF
BIT_RATES = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)  # MPEG-1 Layer III, kbit/s
RATE_INDEX = {44100: 0, 48000: 1, 32000: 2}
MONO_MODE = 3  # the header's channel mode of a single channel
TAG_SIDE = {True: 17, False: 32}  # Layer III side information bytes after the header: mono, otherwise


class Mp3Error(ConverterError):
    """PCM the stream cannot take (not 16-bit mono or stereo, a loop outside it, a play length outside its field) or an
    encoding that is not the PSP's stream (a frame of another kind or size, an Info tag that does not add up)."""


def lame_args(channels: int, out: Path) -> list[str]:
    """LAME's fixed arguments: raw signed 16-bit little-endian PCM on standard input, CBR at the spec's rate, joint
    stereo or mono, quality 2, no ID3 tag, the file written to `out` (so the Info tag is written)."""
    mode = "m" if channels == 1 else "j"
    raw = ["-r", "-s", str(RATE / 1000), "--signed", "--bitwidth", "16", "--little-endian"]
    return ["--quiet", *raw, "--cbr", "-b", str(KBPS), "-q", "2", "-m", mode, "--noreplaygain", "-", str(out)]


@dataclass(frozen=True)
class Frame:
    """An MP3 frame of the file: its offset and size, whether its padding bit is set, whether it is mono."""

    offset: int
    size: int
    padding: bool
    mono: bool


def frames(data: bytes) -> list[Frame]:
    """Every frame of an MP3 file (an ID3v2 tag at its start and an ID3v1 tag at its end skipped), each checked to be
    MPEG-1 Layer III at the stream's rate and bit rate, `FRAME_BYTES` plus its padding bit long."""
    p, end = 0, len(data)
    if data[:3] == b"ID3":
        p = 10 + (data[6] << 21 | data[7] << 14 | data[8] << 7 | data[9])
    if end - p >= 128 and data[end - 128 : end - 125] == b"TAG":
        end -= 128
    out = []
    while p < end:
        h = data[p : p + 4]
        if len(h) < 4 or h[0] != 0xFF or h[1] & 0xFE != 0xFA:  # sync, MPEG-1, Layer III
            raise Mp3Error(f"no MPEG-1 Layer III frame at byte {p}")
        if BIT_RATES[h[2] >> 4] != KBPS or (h[2] >> 2) & 3 != RATE_INDEX[RATE]:
            raise Mp3Error(f"a frame at byte {p} is not {KBPS} kbit/s at {RATE} Hz")
        padding = bool(h[2] >> 1 & 1)
        size = FRAME_BYTES + padding
        if p + size > end:
            raise Mp3Error(f"the frame at byte {p} is cut short")
        out.append(Frame(p, size, padding, h[3] >> 6 == MONO_MODE))
        p += size
    return out


def info_tag(data: bytes, first: Frame) -> tuple[int, int]:
    """(encoder delay, padding) from the Info tag LAME writes into the first frame."""
    fr = data[first.offset : first.offset + first.size]
    x = 4 + TAG_SIDE[first.mono]
    if fr[x : x + 4] not in (b"Info", b"Xing"):
        raise Mp3Error("the first frame holds no Info tag")
    flags = int.from_bytes(fr[x + 4 : x + 8], "big")
    p = x + 8 + 4 * bool(flags & 1) + 4 * bool(flags & 2) + 100 * bool(flags & 4) + 4 * bool(flags & 8)
    if fr[p : p + 4] != b"LAME":
        raise Mp3Error("the Info tag has no LAME extension")
    d = fr[p + 21 : p + 24]
    return d[0] << 4 | d[1] >> 4, (d[1] & 0xF) << 8 | d[2]


@dataclass(frozen=True)
class Stream:
    """A stream asset: its header and the bytes after it."""

    header: gf.AssetStream
    body: bytes

    def blob(self) -> bytes:
        return self.header.pack() + self.body


def frame_index(sizes: list[Frame]) -> bytes:
    """The index of the stored frames: the group offsets, then the padding bits (see the module text)."""
    offsets, at = [], 0
    bits = bytearray(-(-len(sizes) // 8))
    for i, f in enumerate(sizes):
        if i % EVERY == 0:
            offsets.append(at)
        if f.padding:
            bits[i >> 3] |= 1 << (i & 7)
        at += f.size
    return b"".join(o.to_bytes(4, "little") for o in offsets) + bytes(bits)


def encode(pcm: npt.NDArray[np.int16], rate: int, loop: tuple[int, int] | None = None, *, duration_us: int) -> Stream:
    """The stream asset of PCM (samples, channels) int16 at `rate` that plays for `duration_us` (see the module
    text)."""
    if pcm.ndim != 2 or pcm.shape[1] not in (1, 2) or pcm.dtype != np.int16 or not len(pcm):
        raise Mp3Error(f"not mono or stereo 16-bit PCM: {pcm.dtype} {pcm.shape}")
    if not 0 <= duration_us <= U32:
        raise Mp3Error(f"a play length of {duration_us} us outside its u32 field")
    if loop is not None and not 0 <= loop[0] < loop[1] <= len(pcm):
        raise Mp3Error(f"a loop {loop} outside the {len(pcm)} samples")
    pcm, loop = resample(pcm, rate, loop)
    n, channels = pcm.shape
    with tempfile.TemporaryDirectory(prefix="utsusemi-mp3-") as tmp:
        out = Path(tmp) / "stream.mp3"
        done = run("lame", lame_args(channels, out), input=pcm.astype("<i2").tobytes())
        if done.returncode != 0 or not out.is_file():
            raise Mp3Error(f"lame failed (exit {done.returncode}): {done.stderr.decode(errors='replace')[:200]}")
        data = out.read_bytes()
    all_frames = frames(data)
    if len(all_frames) < 2:
        raise Mp3Error("an encoding without audio frames")
    delay, padding = info_tag(data, all_frames[0])
    audio = all_frames[1:]
    if len(audio) * SAMPLES_PER_FRAME != delay + n + padding:
        raise Mp3Error(f"{len(audio)} frames do not hold delay {delay} + {n} samples + padding {padding}")
    if any(f.mono != (channels == 1) for f in audio):
        raise Mp3Error("a frame's channel mode is not the PCM's")
    index = frame_index(audio)
    data_at = -(-(HEADER + len(index)) // SECTOR) * SECTOR
    header = gf.AssetStream(
        rate=RATE,
        channels=channels,
        frames=len(audio),
        decoder_delay=delay + ISO_DELAY,
        total_samples=n,
        loop_start=loop[0] if loop is not None else NO_LOOP,
        loop_end=loop[1] if loop is not None else 0,
        index_offset=HEADER,
        data_offset=data_at,
        duration_us=duration_us,
    )
    body = index + bytes(data_at - HEADER - len(index)) + b"".join(data[f.offset : f.offset + f.size] for f in audio)
    return Stream(header, body)


def seek(blob: bytes, k: int) -> int:
    """The byte offset of frame k from the stream's `data_offset`, through the frame index (the runtime's seek)."""
    hd = gf.AssetStream.unpack(blob)
    if not 0 <= k <= hd.frames:
        raise Mp3Error(f"frame {k} of {hd.frames}")
    groups = -(-hd.frames // EVERY)
    g, at = divmod(k, EVERY)
    if g == groups:  # the end of the last group
        g, at = g - 1, EVERY
    base = int.from_bytes(blob[hd.index_offset + 4 * g : hd.index_offset + 4 * g + 4], "little")
    bits = blob[hd.index_offset + 4 * groups :]
    first = g * EVERY
    return base + sum(FRAME_BYTES + (bits[i >> 3] >> (i & 7) & 1) for i in range(first, first + at))
