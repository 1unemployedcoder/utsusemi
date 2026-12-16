# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: GARbro AudioBGI.cs (MIT); OpenBGI format documentation.
"""BW sound files: a 0x40-byte header, then the coded data.

Header (docs/dev/formats/sound.md, GARbro AudioBGI.cs), little-endian:
0x00 header size (0x40), 0x04 `bw  `, 0x08 coded bytes, 0x0C frames,
0x10 rate, 0x14 channels, 0x18 loop flag, 0x1C loop start (frames),
0x20 ADPCM loop states, 0x30 codec (3 = Ogg Vorbis), 0x38/0x3C codec-2 fields.
For codec 3 the Ogg stream is passed through untouched; only the loop flag
and start, which Ogg cannot carry, come from the header.
"""

from __future__ import annotations

import struct
from dataclasses import asdict, dataclass

from ..common import ConverterError, JsonObject, as_json_object
from . import _native

BW_MAGIC = b"bw  "
BW_HEADER = 0x40
CODECS = {0: "adpcm4", 1: "pcm16", 2: "huffman-adpcm8", 3: "ogg-vorbis"}


class SoundError(ConverterError):
    pass


@dataclass(frozen=True)
class BwHeader:
    header_size: int
    coded_bytes: int
    frames: int
    rate: int
    channels: int
    loop_flag: int
    loop_start: int
    codec: int
    codec2_loop_bit: int
    codec2_shift: int

    @property
    def duration(self) -> float:
        return self.frames / self.rate if self.rate else 0.0

    def as_dict(self) -> JsonObject:
        """The header as the inventory records it (a JSON document)."""
        d = as_json_object(asdict(self))
        d["codec_name"] = CODECS.get(self.codec, f"unknown-{self.codec}")
        d["duration_s"] = round(self.duration, 6)
        return d


def is_bw(data: bytes) -> bool:
    return len(data) >= BW_HEADER and data[4:8] == BW_MAGIC


def parse_bw(data: bytes) -> BwHeader:
    if not is_bw(data):
        raise SoundError("not a BW sound")
    hs, _, coded, frames, rate, ch, loop, loop_start = struct.unpack_from("<I4sIIIIII", data, 0)
    codec = struct.unpack_from("<I", data, 0x30)[0]
    c2bit, c2shift = struct.unpack_from("<II", data, 0x38)
    if hs != BW_HEADER:
        raise SoundError(f"BW header size {hs:#x}, expected 0x40")
    if ch not in (1, 2):
        raise SoundError(f"BW channels {ch}")
    if rate == 0:
        raise SoundError("BW sample rate 0")
    if coded != len(data) - BW_HEADER:
        raise SoundError(f"BW coded bytes {coded} != payload {len(data) - BW_HEADER}")
    if loop and loop_start >= frames:
        raise SoundError(f"BW loop start {loop_start} past the end ({frames} frames)")
    return BwHeader(hs, coded, frames, rate, ch, loop, loop_start, codec, c2bit, c2shift)


def vorbis_ident(packet: bytes) -> dict[str, int]:
    """The Vorbis identification header (first packet)."""
    if len(packet) < 30 or packet[:7] != b"\x01vorbis":
        raise SoundError("first Ogg packet is not a Vorbis identification header")
    version, channels, rate, _br_max, br_nom, _br_min = struct.unpack_from("<IBIiii", packet, 7)
    if version != 0 or channels == 0 or rate == 0 or not (packet[29] & 1):
        raise SoundError("invalid Vorbis identification header")
    return {"channels": channels, "rate": rate, "bitrate_nominal": br_nom}


def analyse(data: bytes) -> JsonObject:
    """Validate a BW file completely short of decoding PCM: header, every Ogg
    page (capture, CRC, completeness), the Vorbis identification header against
    the BW header, and the last granule position against the frame count."""
    h = parse_bw(data)
    if h.codec != 3:
        raise SoundError(
            f"BW codec {h.codec} ({CODECS.get(h.codec, '?')}) is not handled (only Ogg Vorbis seen so far)"
        )
    pages, last_granule, bos, eos, serials, first = _native.ogg_scan(data[BW_HEADER:])
    ident = vorbis_ident(first)
    if bos != 1 or eos != 1 or serials != 1:
        raise SoundError(f"Ogg stream structure: {bos} BOS, {eos} EOS, {serials} serials")
    if ident["channels"] != h.channels or ident["rate"] != h.rate:
        raise SoundError(f"Vorbis {ident['channels']} ch {ident['rate']} Hz vs BW {h.channels} ch {h.rate} Hz")
    if last_granule != h.frames:
        raise SoundError(f"last granule {last_granule} != BW frames {h.frames}")
    out = h.as_dict()
    out.update({"ogg_pages": pages, "vorbis_bitrate_nominal": ident["bitrate_nominal"]})
    return out


def ogg_payload(data: bytes) -> tuple[BwHeader, bytes]:
    """(header, the Ogg Vorbis stream) for passthrough."""
    h = parse_bw(data)
    if h.codec != 3:
        raise SoundError(f"BW codec {h.codec} is not Ogg Vorbis")
    return h, data[BW_HEADER:]


def build_bw(
    payload: bytes, frames: int, rate: int, channels: int, loop: int = 0, loop_start: int = 0, codec: int = 3
) -> bytes:
    """A BW file around `payload` (tests)."""
    hdr = bytearray(BW_HEADER)
    struct.pack_into("<I4sIIIIII", hdr, 0, BW_HEADER, BW_MAGIC, len(payload), frames, rate, channels, loop, loop_start)
    struct.pack_into("<I", hdr, 0x30, codec)
    return bytes(hdr) + payload
