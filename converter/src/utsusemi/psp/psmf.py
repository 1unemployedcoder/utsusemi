# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: analysis note A-7 (the hardware-verified pspautotests test.pmf); ISO/IEC 13818-1 (no code).
"""The PSMF container: the muxer that wraps H.264 access units for the PSP's `sceMpeg`, and the parser and
AU-table check its callers use. Written from docs/design/analysis/A-7.md alone (style.md L-CR-1); each part
names the section of the note it implements.

A PSMF file is a 2048-byte header followed by an MPEG-2 program stream of whole 2048-byte packs (A-7 section 3.2).
The access units are cut into pack groups (one per IDR by default); a group's first pack opens with the
system header and the group's AU table, its video bytes fill its packs in order, and its last pack ends in
header stuffing or a padding packet (section 3.3). PTS/DTS go into the first pack of every group and into later
packs at a cadence of at least 16 access units (section 3.3.5). The SCR schedule is the Stage 0 one the PSP decoded
(section 3.4.2, main-loop ruling N-1). The muxer reproduces the reference file byte for byte outside the SCR fields
(`tools/test_tools.py`) and the Stage 0 hardware files exactly.
"""

from __future__ import annotations

import bisect
import itertools
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from ..common import ConverterError
from ..gen.params import CONVERTER_PSP_PARAMS_PSMF_AU_MAX_BYTES as AU_MAX_BYTES

HEADER_SIZE = 0x800  # the PSMF header; the stream starts here (A-7 section 3.2)
PACK = 2048  # every pack of the program stream
MAGIC = b"PSMF"
VERSION = b"0014"
MUX_RATE = 25000  # program_mux_rate, units of 50 bytes/s (sections 3.2, 3.3.2)
CLOCK = 90000  # ticks per second of PTS, DTS and the SCR base
FIRST_PTS = 90000  # PTS of AU 0 (section 3.3.5)
TS_GAP = 16  # a later pack's timestamp needs its AU at least this many AUs after the last timestamped one
SCR_LEAD = 72000  # section 3.4.2: never more than 0.8 s ahead of the decode time of the AU being sent
PACK_TICKS = PACK * CLOCK // (MUX_RATE * 50)  # 147: one pack at the mux rate, rounded down
P_STD_SIZE = 85  # P-STD buffer size in units of 1024 bytes (scale 1): 87 040 bytes (sections 3.2, 3.3.2)
VIDEO_ID = 0xE0
PACK_HEADER = 14
SYSTEM_HEADER = 18
FIRST_HEADER_DATA = 13  # PTS, DTS, the extension byte and the P-STD field
TS_HEADER_DATA = 10
PES_HEADER = 9  # start code, stream id, length, two flag bytes, header data length
LATER_CAPACITY = PACK - PACK_HEADER - PES_HEADER  # 2025
TS_CAPACITY = LATER_CAPACITY - TS_HEADER_DATA  # 2015
MIN_PADDING = 6  # a padding packet's start code, id and length
REF_FLAG = 0x0080  # AU table flags of an AU whose first slice is a reference picture (section 3.3.3)
AU_DELIMITER = b"\x00\x00\x00\x01\x09"  # the start of every AU (sections 3.1, 3.6)


class PsmfError(ConverterError):
    pass


class AccessUnit(Protocol):
    """What the muxer reads of an access unit (`h264.AccessUnit`): its Annex B bytes, whether its slices are
    IDR, whether its first slice has nal_ref_idc != 0."""

    @property
    def data(self) -> bytes: ...

    @property
    def idr(self) -> bool: ...

    @property
    def ref(self) -> bool: ...


@dataclass(frozen=True)
class MuxFacts:
    """Layout facts of a muxed file (section 3.1)."""

    gop_first_pack: tuple[int, ...]  # the pack index where each group starts
    pts_aus: tuple[int, ...]  # the AUs that received a timestamp, in stream order
    frame_ticks: int  # D, the frame duration in 90 kHz ticks
    packs: int


@dataclass(frozen=True)
class Pack:
    """One parsed pack: its packets' stream ids in order, the video PES's PTS and DTS, the ES offset at its
    start (section 3.6)."""

    ids: tuple[int, ...]
    pts: int | None
    dts: int | None
    es_offset: int


@dataclass(frozen=True)
class AuTable:
    """One parsed AU table (private_stream_2, section 3.3.3)."""

    pack: int
    head: bytes
    end_packs: tuple[int, int, int, int]
    zero: int
    entries: tuple[tuple[int, int], ...]  # (flags, size) per AU
    es_offset: int


@dataclass(frozen=True)
class PsmfInfo:
    """A parsed PSMF file (section 3.6): the header fields, the demuxed video ES, the packs and the AU tables."""

    version: str
    offset: int
    size: int
    entries_length: int  # the field at 0x050
    first_pts: int
    end_pts: int
    mux_rate: int
    streams: int
    w16: int
    h16: int
    es: bytes
    packs: tuple[Pack, ...]
    tables: tuple[AuTable, ...]


# ---- the muxer (A-7 sections 3.1-3.4) -------------------------------------------------------------------


def _timestamp(prefix: int, ts: int) -> bytes:
    """The 13818-1 five-byte PTS/DTS: a 4-bit prefix, then 3 / 15 / 15 bits each followed by a marker."""
    return bytes(
        [
            (prefix << 4) | (((ts >> 30) & 7) << 1) | 1,
            (ts >> 22) & 0xFF,
            (((ts >> 15) & 0x7F) << 1) | 1,
            (ts >> 7) & 0xFF,
            ((ts & 0x7F) << 1) | 1,
        ]
    )


def _pack_header(scr: int) -> bytes:
    """Section 3.3.2: start code, the SCR (base `scr`, extension 0) with its markers, the mux rate, no stuffing."""
    b = scr & ((1 << 33) - 1)
    field = bytes(
        [
            0x44 | (((b >> 30) & 7) << 3) | ((b >> 28) & 3),
            (b >> 20) & 0xFF,
            0x04 | (((b >> 15) & 0x1F) << 3) | ((b >> 13) & 3),
            (b >> 5) & 0xFF,
            0x04 | ((b & 0x1F) << 3),  # SCR extension 0
            0x01,
        ]
    )
    return b"\x00\x00\x01\xba" + field + ((MUX_RATE << 2) | 3).to_bytes(3, "big") + b"\xf8"


def _system_header() -> bytes:
    """Section 3.3.2: the 18-byte system header of every group's first pack (constant)."""
    body = (
        ((1 << 23) | (MUX_RATE << 1) | 1).to_bytes(3, "big")  # marker, rate_bound, marker
        + bytes([32 << 2, 0xE0 | 16, 0x7F])  # audio bound; locks, marker, video bound; reserved
        + bytes([0xB9]) + (0xC000 | 0x2000 | P_STD_SIZE).to_bytes(2, "big")  # all video streams
        + bytes([0xBD]) + (0xC000 | 0x2000 | 8).to_bytes(2, "big")  # private_stream_1
    )  # fmt: skip
    return b"\x00\x00\x01\xbb" + struct.pack(">H", len(body)) + body


@dataclass(frozen=True)
class _Group:
    first: int  # global index of the group's first AU
    aus: tuple[AccessUnit, ...]
    es: bytes  # the group's ES: its AUs' bytes in order
    starts: tuple[int, ...]  # the ES offset of each AU's first byte


def _group(first: int, aus: Sequence[AccessUnit]) -> _Group:
    starts, pos = [], 0
    for au in aus:
        starts.append(pos)
        pos += len(au.data)
    return _Group(first, tuple(aus), b"".join(au.data for au in aus), tuple(starts))


@dataclass(frozen=True)
class _Slot:
    """One pack of a group before its bytes are written: payload range, timestamped AU, capacity."""

    start: int  # group ES offset of its payload
    length: int
    ts_au: int | None  # group-local index of the AU whose timestamps it carries
    capacity: int


def _slots(group: _Group) -> list[_Slot]:
    """Sections 3.3.4, 3.3.5: how the group's ES is cut into packs and which packs carry PTS/DTS."""
    es_len, starts, n = len(group.es), group.starts, len(group.aus)
    first_cap = PACK - PACK_HEADER - SYSTEM_HEADER - (24 + 4 * n) - (PES_HEADER + FIRST_HEADER_DATA)
    slots = [_Slot(0, min(first_cap, es_len), 0, first_cap)]
    last_ts, o = 0, slots[0].length
    while o < es_len:
        k = bisect.bisect_left(starts, o)  # the first AU starting at or after o
        if k < n and starts[k] - o < TS_CAPACITY and k - last_ts >= TS_GAP:
            slot = _Slot(o, min(TS_CAPACITY, es_len - o), k, TS_CAPACITY)
            last_ts = k
        else:
            slot = _Slot(o, min(LATER_CAPACITY, es_len - o), None, LATER_CAPACITY)
        slots.append(slot)
        o += slot.length
    return slots


def _end_packs(group: _Group, slots: list[_Slot]) -> list[int]:
    """Section 3.3.3: per AU of the first four, the pack holding its last byte; missing ones repeat the last."""
    bounds = [s.start for s in slots]
    ends = [
        bisect.bisect_right(bounds, st + len(au.data) - 1) - 1 for st, au in zip(group.starts, group.aus, strict=True)
    ]
    ends = ends[:4]
    return ends + [ends[-1]] * (4 - len(ends))


def _au_table(group: _Group, slots: list[_Slot]) -> bytes:
    n = len(group.aus)
    data = b"\x01\xe0" + struct.pack(">4H", *_end_packs(group, slots)) + struct.pack(">IHH", 0, 2 + 4 * n, n)
    data += b"".join(struct.pack(">HH", REF_FLAG if au.ref else 0, len(au.data)) for au in group.aus)
    return b"\x00\x00\x01\xbf" + struct.pack(">H", len(data)) + data


def _video_pes(header_data: bytes, ts: bool, ext: bool, payload: bytes) -> bytes:
    flags = (0xC0 if ts else 0x00) | (0x01 if ext else 0x00)
    body = bytes([0x81, flags, len(header_data)]) + header_data + payload
    return b"\x00\x00\x01" + bytes([VIDEO_ID]) + struct.pack(">H", len(body)) + body


def _pack_body(group: _Group, slots: list[_Slot], i: int, frame_ticks: int) -> bytes:
    """Everything of pack i of the group after its pack header (sections 3.3.3-3.3.6)."""
    s, es = slots[i], group.es
    header_data = b""
    if s.ts_au is not None:
        pts = FIRST_PTS + (group.first + s.ts_au) * frame_ticks
        header_data = _timestamp(3, pts) + _timestamp(1, pts - frame_ticks)
    if i == 0:
        header_data += bytes([0x1E]) + (0x4000 | 0x2000 | P_STD_SIZE).to_bytes(2, "big")  # extension: P-STD
    free = s.capacity - s.length
    padding = b""
    if 1 <= free < MIN_PADDING:
        header_data += b"\xff" * free  # header stuffing (section 3.3.6)
    elif free >= MIN_PADDING:
        padding = b"\x00\x00\x01\xbe" + struct.pack(">H", free - MIN_PADDING) + b"\xff" * (free - MIN_PADDING)
    head = _system_header() + _au_table(group, slots) if i == 0 else b""
    return head + _video_pes(header_data, s.ts_au is not None, i == 0, es[s.start : s.start + s.length]) + padding


def _groups(aus: Sequence[AccessUnit], group_starts: Sequence[int] | None) -> list[_Group]:
    starts = list(group_starts) if group_starts is not None else [i for i, au in enumerate(aus) if au.idr]
    if not starts or starts[0] != 0:
        raise PsmfError(f"the first pack group must start at AU 0, not {starts[:1]}")
    for a, b in itertools.pairwise(starts):
        if b <= a:
            raise PsmfError(f"pack group starts must increase: {a} then {b}")
    if starts[-1] >= len(aus):
        raise PsmfError(f"pack group start {starts[-1]} past the last of {len(aus)} AUs")
    for s in starts:
        if not aus[s].idr:
            raise PsmfError(f"pack group start {s} is not an IDR access unit")
    bounds = [*starts, len(aus)]
    return [_group(bounds[g], aus[bounds[g] : bounds[g + 1]]) for g in range(len(starts))]


def _check_input(aus: Sequence[AccessUnit], fps_num: int, fps_den: int) -> int:
    """The refused inputs of section 3.1; returns D."""
    if not aus:
        raise PsmfError("no access units")
    if not aus[0].idr:
        raise PsmfError("access unit 0 is not an IDR")
    for i, au in enumerate(aus):
        if not au.data:
            raise PsmfError(f"access unit {i} has no bytes")
        if len(au.data) > AU_MAX_BYTES:
            raise PsmfError(f"access unit {i} has {len(au.data)} bytes, the AU table holds at most {AU_MAX_BYTES}")
    if fps_num <= 0 or fps_den <= 0 or (CLOCK * fps_den) % fps_num:
        raise PsmfError(f"frame duration {CLOCK} x {fps_den} / {fps_num} is not a whole number of 90 kHz ticks")
    return CLOCK * fps_den // fps_num


def _header(packs: int, aus: int, frame_ticks: int, width: int, height: int) -> bytes:
    """Section 3.2: the 2048-byte PSMF header with one (video) stream entry."""
    n = 1
    start, end = FIRST_PTS.to_bytes(6, "big"), (FIRST_PTS + aus * frame_ticks).to_bytes(6, "big")
    entry = (
        bytes([VIDEO_ID, 0]) + struct.pack(">HII", 0x2000 | P_STD_SIZE, 0, 0) + bytes([width // 16, height // 16, 0, 0])
    )
    h = MAGIC + VERSION + struct.pack(">II", HEADER_SIZE, packs * PACK) + bytes(64)
    h += struct.pack(">I", 46 + 16 * n) + start + end + struct.pack(">IIBB", MUX_RATE, CLOCK, n, 1)
    h += struct.pack(">I", 20 + 16 * n) + start + end + struct.pack(">HIH", 1, 2 + 16 * n, n) + entry
    return h + bytes(HEADER_SIZE - len(h))


def mux(
    aus: Sequence[AccessUnit],
    fps_num: int,
    fps_den: int,
    width: int,
    height: int,
    group_starts: Sequence[int] | None = None,
) -> tuple[bytes, MuxFacts]:
    """The PSMF file of `aus` (decode order) at fps_num / fps_den, with pack groups at `group_starts` (by
    default every IDR AU), and its layout facts. PsmfError on a refused input (section 3.1)."""
    frame_ticks = _check_input(aus, fps_num, fps_den)
    groups = _groups(aus, group_starts)
    stream: list[bytes] = []
    first_packs: list[int] = []
    pts_aus: list[int] = []
    scr: int | None = None
    for group in groups:
        if 24 + 4 * len(group.aus) > PACK - PACK_HEADER - SYSTEM_HEADER - PES_HEADER - FIRST_HEADER_DATA - 1:
            raise PsmfError(f"pack group at AU {group.first}: {len(group.aus)} AUs do not fit its first pack's table")
        slots = _slots(group)
        first_packs.append(len(stream))
        starts = group.starts
        for i, s in enumerate(slots):
            holder = bisect.bisect_right(starts, s.start) - 1  # the AU holding the payload's first byte (section 3.4.2)
            dts = FIRST_PTS + (group.first + holder - 1) * frame_ticks
            scr = max(0, dts - SCR_LEAD) if scr is None else max(scr + PACK_TICKS, dts - SCR_LEAD)
            if s.ts_au is not None:
                pts_aus.append(group.first + s.ts_au)
            pack = _pack_header(scr) + _pack_body(group, slots, i, frame_ticks)
            assert len(pack) == PACK, len(pack)
            stream.append(pack)
    data = _header(len(stream), len(aus), frame_ticks, width, height) + b"".join(stream)
    return data, MuxFacts(tuple(first_packs), tuple(pts_aus), frame_ticks, len(stream))


# ---- the parser and the table check (A-7 section 3.6) --------------------------------------------------------


def _read_ts(b: bytes) -> int:
    return (((b[0] >> 1) & 7) << 30) | ((((b[1] << 8) | b[2]) >> 1) << 15) | (((b[3] << 8) | b[4]) >> 1)


@dataclass(frozen=True)
class _Walk:
    """The parser's accumulators over the packs (filled in place)."""

    es: bytearray
    packs: list[Pack]
    tables: list[AuTable]


def _video(pkt: bytes, where: str) -> tuple[int | None, int | None, bytes]:
    if len(pkt) < 3 or pkt[0] & 0xC0 != 0x80:
        raise PsmfError(f"{where}: video PES without the '10' marker")
    flags, hdl = pkt[1], pkt[2]
    if 3 + hdl > len(pkt):
        raise PsmfError(f"{where}: PES header data runs past the packet")
    hd = pkt[3 : 3 + hdl]
    pts = dts = None
    if flags & 0x80:
        if len(hd) < 5:
            raise PsmfError(f"{where}: PTS flagged but missing")
        pts = _read_ts(hd[0:5])
    if flags & 0x40:
        if len(hd) < 10:
            raise PsmfError(f"{where}: DTS flagged but missing")
        dts = _read_ts(hd[5:10])
    return pts, dts, pkt[3 + hdl :]


def _au_table_read(body: bytes, pack: int, es_offset: int, where: str) -> AuTable:
    if len(body) < 18:
        raise PsmfError(f"{where}: AU table of {len(body)} bytes")
    length, n = struct.unpack_from(">HH", body, 14)
    if len(body) != 18 + 4 * n or length != 2 + 4 * n:
        raise PsmfError(f"{where}: AU table of {len(body)} bytes, length field {length}, count {n}")
    e = struct.unpack_from(">4H", body, 2)
    entries = tuple(struct.unpack_from(">HH", body, 18 + 4 * i) for i in range(n))
    return AuTable(pack, body[0:2], (e[0], e[1], e[2], e[3]), struct.unpack_from(">I", body, 10)[0], entries, es_offset)


def _walk_pack(data: bytes, at: int, k: int, walk: _Walk) -> None:
    where = f"pack {k}"
    p = data[at : at + PACK]
    if p[0:4] != b"\x00\x00\x01\xba" or p[4] & 0xC0 != 0x40:
        raise PsmfError(f"{where}: no MPEG-2 pack header")
    pos, end = PACK_HEADER + (p[13] & 7), PACK
    ids: list[int] = []
    pts = dts = None
    es_offset = len(walk.es)
    while pos < end:
        if end - pos < 6 or p[pos : pos + 3] != b"\x00\x00\x01":
            raise PsmfError(f"{where}: no packet start code at byte {pos}")
        sid = p[pos + 3]
        (length,) = struct.unpack_from(">H", p, pos + 4)
        if pos + 6 + length > end:
            raise PsmfError(f"{where}: packet {sid:#x} at byte {pos} overruns the pack")
        body = p[pos + 6 : pos + 6 + length]
        if sid == VIDEO_ID:
            vpts, vdts, payload = _video(body, where)
            pts, dts = (vpts, vdts) if vpts is not None else (pts, dts)
            walk.es.extend(payload)
        elif sid == 0xBF:
            walk.tables.append(_au_table_read(body, k, es_offset, where))
        elif sid not in (0xBB, 0xBE):
            raise PsmfError(f"{where}: unexpected stream id {sid:#x}")
        ids.append(sid)
        pos += 6 + length
    walk.packs.append(Pack(tuple(ids), pts, dts, es_offset))


def parse(data: bytes) -> PsmfInfo:
    """The header fields, the demuxed video ES, the packs and the AU tables of a PSMF file (section 3.6)."""
    if len(data) < 0x90 or data[0:4] != MAGIC:
        raise PsmfError("not a PSMF file")
    offset, size = struct.unpack_from(">II", data, 8)
    if offset % PACK or size % PACK or offset + size > len(data):
        raise PsmfError(f"stream at {offset} of {size} bytes in a file of {len(data)}")
    walk = _Walk(bytearray(), [], [])
    for k in range(size // PACK):
        _walk_pack(data, offset + k * PACK, k, walk)
    return PsmfInfo(
        version=data[4:8].decode("ascii", "replace"),
        offset=offset,
        size=size,
        entries_length=struct.unpack_from(">I", data, 0x50)[0],
        first_pts=int.from_bytes(data[0x54:0x5A], "big"),
        end_pts=int.from_bytes(data[0x5A:0x60], "big"),
        mux_rate=struct.unpack_from(">I", data, 0x60)[0],
        streams=struct.unpack_from(">H", data, 0x80)[0],
        w16=data[0x8E],
        h16=data[0x8F],
        es=bytes(walk.es),
        packs=tuple(walk.packs),
        tables=tuple(walk.tables),
    )


def check_tables(info: PsmfInfo) -> list[int]:
    """The AU sizes: the ES cut at every AU delimiter must give the tables' sizes in order, and each table's
    first (up to) four end-pack indices must name the packs holding those AUs' last bytes (section 3.6)."""
    es = info.es
    cuts = []
    i = es.find(AU_DELIMITER)
    while i >= 0:
        cuts.append(i)
        i = es.find(AU_DELIMITER, i + 1)
    sizes = [b - a for a, b in zip(cuts, [*cuts[1:], len(es)], strict=True)]
    listed = [size for t in info.tables for _, size in t.entries]
    if sizes != listed:
        raise PsmfError(f"the ES holds {len(sizes)} AUs, the AU tables list {len(listed)} (or their sizes differ)")
    starts = [p.es_offset for p in info.packs]
    au = 0
    for t in info.tables:
        for j, (_, size) in enumerate(t.entries[:4]):
            last = cuts[au + j] + size - 1
            pack = bisect.bisect_right(starts, last) - 1 - t.pack
            if pack != t.end_packs[j]:
                raise PsmfError(
                    f"AU table of pack {t.pack}: AU {j} ends in pack {pack}, the table says {t.end_packs[j]}"
                )
        au += len(t.entries)
    return sizes
