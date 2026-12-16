# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Host tests for the media tools (VAG codec, H.264 parsing, PSMF muxer).

    test_tools.py <reference test.pmf>

The PSMF muxer is checked against a reference PSMF known to decode on a real PSP
(pspautotests tests/video/mpeg/test.pmf, part of the PPSSPP checkout in .tools/): its video
ES is demuxed and muxed again with our muxer, and the result must equal the reference
byte for byte except the pack SCR fields (our SCR schedule is our own).
"""

from __future__ import annotations

import hashlib
import math
import sys
from pathlib import Path

from utsusemi.psp import h264, psmf, vag

REFERENCE_MD5 = "1e5b50ee7f599df1a58326c01d5236d8"


class Tally:
    """Counts the checks and the failed ones; a failure prints its message."""

    def __init__(self) -> None:
        self.checks = 0
        self.failed = 0

    def __call__(self, cond: bool, msg: str) -> None:
        self.checks += 1
        if not cond:
            self.failed += 1
            print("FAIL: " + msg)


check = Tally()


def snr_db(a: list[int], b: list[int]) -> float:
    sig = sum(x * x for x in a)
    err = sum((x - y) * (x - y) for x, y in zip(a, b, strict=True)) or 1
    return 10 * math.log10(sig / err)


def test_vag() -> None:
    pcm = [int(8000 * math.sin(2 * math.pi * i / 100)) for i in range(2800)]
    one = vag.encode(pcm)
    check(len(one) == 100 * 16, "VAG block count")
    check(
        one[-15] == vag.FLAG_LOOP_END and all(one[16 * b + 1] == 0 for b in range(99)),
        "one-shot flags: only the last block ends",
    )
    dec = vag.decode(one)
    check(snr_db(pcm, dec) > 35, f"VAG sine SNR {snr_db(pcm, dec):.1f} dB")
    looped = vag.encode(pcm, loop_start_block=25, loop=True)  # loop = 75 blocks = 21 periods
    check(looped[25 * 16 + 1] == vag.FLAG_LOOP_START | vag.FLAG_REPEAT, "loop-start flags")
    check(looped[-15] == vag.FLAG_LOOP_END | vag.FLAG_REPEAT, "loop-end flags")
    # Seamless: every pass through the loop decodes to the same samples, and the seam
    # residual of the tone is at the level of the rest of the loop.
    passes = vag.loop_passes(looped, 25, 3)
    check(passes[0] == passes[1] == passes[2], "loop passes decode identically")
    c = 2 * math.cos(2 * math.pi / 100)
    seq = passes[0][-300:] + passes[1][:300]
    seam = max(abs(seq[i] - c * seq[i - 1] + seq[i - 2]) for i in range(2, len(seq)))
    body = max(abs(passes[0][i] - c * passes[0][i - 1] + passes[0][i - 2]) for i in range(2, len(passes[0])))
    check(seam <= body + 1, f"VAG loop seam residual {seam:.0f} vs body {body:.0f}")
    check(vag.decode(bytes([0x0C, 0, 0x77] + [0] * 13))[:2] == [7, 7], "shift 12 decodes nibbles 1:1")
    check(vag.decode(bytes([0x00, 0, 0x08] + [0] * 13))[0] == -32768, "nibble -8 at shift 0")


def test_h264_reference(es: bytes) -> list[h264.AccessUnit]:
    nals = h264.split_nals(es)
    sps = h264.parse_sps(next(n for n in nals if h264.nal_type(n) == h264.NAL_SPS))
    check(
        (sps["profile_idc"], sps["level_idc"], sps["width"], sps["height"], sps["max_num_ref_frames"])
        == (77, 21, 144, 80, 1),
        f"reference SPS parse: {sps!r}",
    )
    aus, _, _, _ = h264.psp_access_units(es, headers_per_idr=False)  # its AU 60 is an IDR reusing the SPS
    check(len(aus) == 190, f"reference has 190 access units, parsed {len(aus)}")
    check(h264.sei_payload_types(bytes([6, 0x05, 0x01, 0xAA, 0x80])) == [5], "SEI payload type parse")
    check(h264.unescape(b"\x00\x00\x03\x01") == b"\x00\x00\x01", "emulation prevention removal")
    return aus


def test_psmf_reference(path: str) -> None:
    data = Path(path).read_bytes()
    check(hashlib.md5(data).hexdigest() == REFERENCE_MD5, "reference PSMF is the expected file")
    ref = psmf.parse(data)
    sizes = psmf.check_tables(ref)
    check(len(sizes) == 190, "reference AU tables cover 190 AUs")
    aus = test_h264_reference(ref.es)
    starts: list[int] = []
    j = 0
    for t in ref.tables:
        starts.append(j)
        j += len(t.entries)
    out, _ = psmf.mux(aus, 30000, 1001, ref.w16 * 16, ref.h16 * 16, group_starts=starts)
    check(len(out) == len(data), f"remux size {len(out)} vs reference {len(data)}")
    if len(out) == len(data):
        diffs: list[int] = []
        for i in range(len(data)):
            if out[i] != data[i]:
                rel = (i - psmf.HEADER_SIZE) % psmf.PACK if i >= psmf.HEADER_SIZE else None
                if rel is not None and 4 <= rel <= 9:
                    continue  # SCR
                diffs.append(i)
        check(
            not diffs,
            f"remux differs from the reference at {len(diffs)} bytes outside SCR fields, first at "
            f"{[f'{d:#x}' for d in diffs[:8]]}",
        )
    again = psmf.parse(out)
    check(psmf.check_tables(again) == sizes, "remux AU tables")
    pts_packs = [k for k, p in enumerate(ref.packs) if p.pts is not None]
    our_pts_packs = [k for k, p in enumerate(again.packs) if p.pts is not None]
    check(pts_packs == our_pts_packs, f"PTS-bearing packs {our_pts_packs} vs reference {pts_packs}")
    scr_ok = True
    last = -1
    for k in range(len(again.packs)):
        b = out[psmf.HEADER_SIZE + k * psmf.PACK + 4 : psmf.HEADER_SIZE + k * psmf.PACK + 10]
        scr = (
            (((b[0] >> 3) & 7) << 30)
            | ((b[0] & 3) << 28)
            | (b[1] << 20)
            | ((b[2] >> 3) << 15)
            | ((b[2] & 3) << 13)
            | (b[3] << 5)
            | (b[4] >> 3)
        )
        dts = again.packs[k].dts
        if scr <= last or (dts is not None and scr > dts):
            scr_ok = False
        last = scr
    check(scr_ok, "SCR strictly increases and never passes a DTS in its pack")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    test_vag()
    test_psmf_reference(argv[1])
    print(f"test_tools: {check.checks} checks, {check.failed} failed")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
