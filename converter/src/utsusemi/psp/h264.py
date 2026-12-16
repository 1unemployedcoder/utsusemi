# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""H.264 Annex B elementary-stream helpers: NAL splitting, SPS and slice-header parsing,
access-unit splitting and the conservative checks the PSP Media Engine needs.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable

NAL_SLICE = 1
NAL_IDR = 5
NAL_SEI = 6
NAL_SPS = 7
NAL_PPS = 8
NAL_AUD = 9

SEI_USER_DATA_UNREGISTERED = 5


def split_nals_raw(es: bytes) -> list[tuple[bytes, bytes]]:
    """Splits an Annex B stream into (raw, nal) pairs: raw is the exact byte span of the NAL
    including its 3- or 4-byte start code (and any zero padding before the next one), nal
    the NAL unit itself without start code or trailing zeros. b"".join(raw) == es from the
    first start code on."""
    starts: list[int] = []
    i = 0
    while True:
        j = es.find(b"\x00\x00\x01", i)
        if j < 0:
            break
        starts.append(j - 1 if j > 0 and es[j - 1] == 0 else j)
        i = j + 3
    out: list[tuple[bytes, bytes]] = []
    for k, s in enumerate(starts):
        e = starts[k + 1] if k + 1 < len(starts) else len(es)
        raw = bytes(es[s:e])
        nal = raw[raw.index(b"\x00\x00\x01") + 3 :].rstrip(b"\x00")
        if nal:
            out.append((raw, nal))
    return out


def split_nals(es: bytes) -> list[bytes]:
    """The NAL units (without start codes) of an Annex B stream, in order."""
    return [nal for _, nal in split_nals_raw(es)]


def nal_type(nal: bytes) -> int:
    return nal[0] & 0x1F


def nal_ref_idc(nal: bytes) -> int:
    return (nal[0] >> 5) & 3


def unescape(payload: bytes) -> bytes:
    """Removes emulation-prevention bytes (00 00 03 -> 00 00)."""
    out = bytearray()
    zeros = 0
    for b in payload:
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


class BitReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def u(self, n: int) -> int:
        v = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]
            v = (v << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return v

    def ue(self) -> int:
        zeros = 0
        while self.u(1) == 0:
            zeros += 1
            if zeros > 31:
                raise ValueError("bad exp-Golomb code")
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self) -> int:
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)


def parse_sps(nal: bytes) -> dict[str, int]:
    """Fields of a (non-High) SPS needed for the PSP checks."""
    r = BitReader(unescape(nal[1:]))
    sps = {"profile_idc": r.u(8), "constraint_flags": r.u(8), "level_idc": r.u(8)}
    sps["sps_id"] = r.ue()
    if sps["profile_idc"] in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        raise ValueError(f"High-family profile {sps['profile_idc']}: the PSP needs Main")
    sps["log2_max_frame_num"] = r.ue() + 4
    poc_type = r.ue()
    sps["poc_type"] = poc_type
    if poc_type == 0:
        r.ue()
    elif poc_type == 1:
        r.u(1)
        r.se()
        r.se()
        for _ in range(r.ue()):
            r.se()
    sps["max_num_ref_frames"] = r.ue()
    r.u(1)
    w_mbs = r.ue() + 1
    h_map = r.ue() + 1
    frame_mbs_only = r.u(1)
    if not frame_mbs_only:
        r.u(1)
    r.u(1)  # direct_8x8_inference
    crop = [0, 0, 0, 0]
    if r.u(1):
        crop = [r.ue(), r.ue(), r.ue(), r.ue()]
    sps["frame_mbs_only"] = frame_mbs_only
    sps["width"] = w_mbs * 16 - 2 * (crop[0] + crop[1])
    sps["height"] = h_map * 16 * (2 - frame_mbs_only) - 2 * (2 - frame_mbs_only) * (crop[2] + crop[3])
    sps["vui"] = r.u(1)
    return sps


def slice_info(nal: bytes) -> tuple[int, int]:
    """(first_mb_in_slice, slice_type % 5) of a slice NAL: 0 P, 1 B, 2 I, 3 SP, 4 SI."""
    r = BitReader(unescape(nal[1:8]))
    return r.ue(), r.ue() % 5


def sei_payload_types(nal: bytes) -> list[int]:
    data = unescape(nal[1:])
    types: list[int] = []
    p = 0
    while p < len(data) and data[p] != 0x80:
        t = 0
        while data[p] == 0xFF:
            t += 255
            p += 1
        t += data[p]
        p += 1
        s = 0
        while data[p] == 0xFF:
            s += 255
            p += 1
        s += data[p]
        p += 1
        types.append(t)
        p += s
    return types


def split_access_units[T: (bytes, tuple[bytes, bytes])](nals: Iterable[T]) -> list[list[T]]:
    """Groups NALs (or (raw, nal) pairs) into access units; every AU must start with an AUD."""
    aus: list[list[T]] = []
    for item in nals:
        nal = item[1] if isinstance(item, tuple) else item
        if nal_type(nal) == NAL_AUD:
            aus.append([item])
        elif not aus:
            raise ValueError("stream does not start with an access unit delimiter (x264 --aud)")
        else:
            aus[-1].append(item)
    return aus


def strip_user_data_sei(au: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """Drops SEI NALs that carry only user_data_unregistered (x264's version string).
    au: list of (raw, nal) pairs."""
    return [
        (raw, nal)
        for raw, nal in au
        if not (nal_type(nal) == NAL_SEI and set(sei_payload_types(nal)) == {SEI_USER_DATA_UNREGISTERED})
    ]


class AccessUnit:
    """One access unit: .nals (without start codes), .data (its exact Annex B bytes as they
    were in the stream, minus stripped NALs), .idr, .ref (slices are reference pictures)."""

    def __init__(self, pairs: list[tuple[bytes, bytes]]) -> None:
        self.nals = [nal for _, nal in pairs]
        self.data = b"".join(raw for raw, _ in pairs)
        slices = [n for n in self.nals if nal_type(n) in (NAL_SLICE, NAL_IDR)]
        if not slices:
            raise ValueError("access unit without a slice")
        self.idr = nal_type(slices[0]) == NAL_IDR
        self.ref = nal_ref_idc(slices[0]) != 0
        self.slice_types = [slice_info(n)[1] for n in slices]


def psp_access_units(
    es: bytes,
    max_w: int = 480,
    max_h: int = 272,
    max_au_bytes: int = 65535,
    max_level: int = 21,
    headers_per_idr: bool = True,
) -> tuple[list[AccessUnit], dict[str, int], bytes, bytes]:
    """Parses an Annex B stream into AccessUnits and enforces the conservative PSP profile:
    Main profile, level <= 2.1, frames only, <= 480x272, one reference frame, no B slices,
    AUD on every AU, SPS+PPS before every IDR (unless headers_per_idr is False), every AU
    smaller than 64 KiB.
    Returns (aus, sps dict, sps nal, pps nal)."""
    aus: list[AccessUnit] = []
    sps: dict[str, int] | None = None
    sps_nal = pps_nal = b""
    for raw_pairs in split_access_units(split_nals_raw(es)):
        au = AccessUnit(strip_user_data_sei(raw_pairs))
        nals = au.nals
        types = [nal_type(n) for n in nals]
        if au.idr and (headers_per_idr or sps is None) and (NAL_SPS not in types or NAL_PPS not in types):
            raise ValueError(f"IDR access unit {len(aus)} without SPS/PPS in front")
        if NAL_SPS in types and NAL_PPS in types:
            sps_nal = nals[types.index(NAL_SPS)]
            pps_nal = nals[types.index(NAL_PPS)]
            s = parse_sps(sps_nal)
            if sps is not None and s != sps:
                raise ValueError("SPS changes in the stream")
            sps = s
        if sps is None:
            raise ValueError("stream does not start with an IDR")
        if 1 in au.slice_types:
            raise ValueError(f"B slice in access unit {len(aus)} (use --bframes 0)")
        if len(au.data) > max_au_bytes:
            raise ValueError(f"access unit {len(aus)} is {len(au.data)} bytes (> {max_au_bytes}): lower the VBV buffer")
        aus.append(au)
    if sps is None:
        raise ValueError("stream without an access unit")
    if sps["profile_idc"] != 77:
        raise ValueError(f"profile_idc {sps['profile_idc']}, the PSP path is Main (77)")
    if sps["level_idc"] > max_level:
        raise ValueError(f"level {sps['level_idc']} > {max_level}")
    if not sps["frame_mbs_only"]:
        raise ValueError("interlaced coding")
    if sps["width"] > max_w or sps["height"] > max_h:
        raise ValueError(f"{sps['width']}x{sps['height']} > {max_w}x{max_h}")
    if sps["max_num_ref_frames"] != 1:
        raise ValueError(f"max_num_ref_frames {sps['max_num_ref_frames']} (use --ref 1)")
    return aus, sps, sps_nal, pps_nal


def nalpack(
    aus: list[AccessUnit], sps_nal: bytes, pps_nal: bytes, fps_num: int, fps_den: int, width: int, height: int
) -> bytes:
    """Raw-NAL container for the sceMpegGetAvcNalAu path (our own format, little-endian):
      0x00 "SHNL", u32 version 1, u32 fps_num, u32 fps_den, u32 width, u32 height,
      u32 au_count, u32 sps_off, u32 sps_len, u32 pps_off, u32 pps_len, u32 index_off,
      u32 data_off; index: au_count x (u32 offset, u32 size, u32 flags: 1 IDR, 2 reference);
      AU data: the NAL units of each AU except AUD/SPS/PPS, each prefixed with its 4-byte
      big-endian length (the MP4 "avcC" form PMPlayer Advance feeds the decoder).
    SPS/PPS are stored once, raw (no start code, no length)."""
    head = 13 * 4
    sps_off = head
    pps_off = sps_off + len(sps_nal)
    index_off = (pps_off + len(pps_nal) + 3) & ~3
    data_off = (index_off + 12 * len(aus) + 63) & ~63
    index = bytearray()
    data = bytearray()
    for au in aus:
        payload = b"".join(
            struct.pack(">I", len(n)) + n for n in au.nals if nal_type(n) not in (NAL_AUD, NAL_SPS, NAL_PPS)
        )
        index += struct.pack("<III", len(data), len(payload), (1 if au.idr else 0) | (2 if au.ref else 0))
        data += payload
        data += b"\0" * (-len(data) % 4)
    out = bytearray(
        struct.pack(
            "<4s12I",
            b"SHNL",
            1,
            fps_num,
            fps_den,
            width,
            height,
            len(aus),
            sps_off,
            len(sps_nal),
            pps_off,
            len(pps_nal),
            index_off,
            data_off,
        )
    )
    out += sps_nal + pps_nal
    out += b"\0" * (index_off - len(out))
    out += index
    out += b"\0" * (data_off - len(out))
    out += data
    return bytes(out)
