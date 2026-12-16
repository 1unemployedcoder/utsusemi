# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (format facts as for the decoders under test).
"""Encoders written as the inverses of the decoders, for synthetic test data.

Nothing here comes from a game: every stream is built from values chosen in
the tests. The encoders follow the format descriptions independently of the
C decoders (their own bit writer, tree walk, CRC and generator)."""

from __future__ import annotations

import heapq
import struct
from collections import Counter
from dataclasses import dataclass

# ---- shared pieces --------------------------------------------------------------------------


def gen_bytes(key: int, n: int) -> list[int]:
    """The engine's generator (docs/dev/formats/archives.md), low output byte per step."""
    out = []
    for _ in range(n):
        lo = 20021 * (key & 0xFFFF)
        hi = 20021 * (key >> 16) + 346 * key
        hi = (hi + (lo >> 16)) & 0xFFFF
        key = ((hi << 16) + (lo & 0xFFFF) + 1) & 0xFFFFFFFF
        out.append(hi & 0xFF)
    return out


def varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


class BitWriter:
    """MSB-first bits, zero-padded to a byte."""

    def __init__(self) -> None:
        self.bits: list[int] = []

    def put(self, value: int, n: int) -> None:
        for i in range(n - 1, -1, -1):
            self.bits.append((value >> i) & 1)

    def put_code(self, code: str) -> None:
        self.bits.extend(int(c) for c in code)

    def align(self) -> None:
        while len(self.bits) % 8:
            self.bits.append(0)

    def bytes(self) -> bytes:
        bits = self.bits + [0] * (-len(self.bits) % 8)
        out = bytearray()
        for i in range(0, len(bits), 8):
            b = 0
            for bit in bits[i : i + 8]:
                b = (b << 1) | bit
            out.append(b)
        return bytes(out)


def _pick(weight: list[int], valid: list[bool], n: int, k: int, v2: bool) -> int:
    """The k-th pick among the first n nodes (-1: none valid)."""
    cand = -1
    if v2:
        for j in range(n):
            if valid[j]:
                cand = j
                break
        for j in range(k + 1, n):
            if valid[j] and cand >= 0 and weight[j] < weight[cand]:
                cand = j
    else:
        for j in range(n):
            if valid[j] and (cand < 0 or weight[j] < weight[cand]):
                cand = j
    return cand


def weight_tree_codes(weights: list[int], v2: bool) -> dict[int, str]:
    """Codes of the engine's weight-built trees (left = 0, right = 1; A-6 D2.4).

    v1: join the two lightest valid nodes, the lower index on ties.
    v2: per pick, the first valid node is the candidate and a strictly lighter
    one is searched from index k + 1 on (k = 0 for the first pick, 1 for the second).
    A parent keeps the sum of its children's weights in 32 bits; the first parent whose
    (unkept) sum reaches the total of the leaf weights is the root, else the last parent."""
    leaves = len(weights)
    weight = list(weights) + [0] * (leaves - 1)
    valid = [w != 0 for w in weights] + [False] * (leaves - 1)
    left = [-1] * (2 * leaves - 1)
    right = [-1] * (2 * leaves - 1)
    total = sum(weights)
    if total == 0:
        return {}
    root = 2 * leaves - 2
    for n in range(leaves, 2 * leaves - 1):
        picks = []
        s = 0
        for k in range(2):
            cand = _pick(weight, valid, n, k, v2)
            picks.append(cand)
            if cand >= 0:
                valid[cand] = False
                s += weight[cand]
        valid[n] = True
        weight[n] = s & 0xFFFFFFFF
        left[n], right[n] = picks
        if s >= total:
            root = n
            break
    codes: dict[int, str] = {}

    def walk(node: int, prefix: str) -> None:
        if node < 0:
            return
        if node < leaves:
            codes[node] = prefix
            return
        walk(left[node], prefix + "0")
        walk(right[node], prefix + "1")

    walk(root, "")
    return codes


# ---- DSC --------------------------------------------------------------------------------------


def _huffman_lengths(freq: dict[int, int]) -> dict[int, int]:
    if len(freq) == 1:
        return {next(iter(freq)): 1}
    heap = [(f, i, [s]) for i, (s, f) in enumerate(sorted(freq.items()))]
    heapq.heapify(heap)
    depth: Counter[int] = Counter()
    uid = len(heap)
    while len(heap) > 1:
        f1, _, s1 = heapq.heappop(heap)
        f2, _, s2 = heapq.heappop(heap)
        for s in s1 + s2:
            depth[s] += 1
        heapq.heappush(heap, (f1 + f2, uid, s1 + s2))
        uid += 1
    return dict(depth)


def dsc_encode(data: bytes, key: int = 0x12345678, lz: bool = True) -> bytes:
    """DSC FORMAT 1.00: greedy LZ (length 2..257, distance 2..4097), canonical Huffman."""
    syms: list[tuple[int, int]] = []  # (symbol, offset bits or -1)
    i = 0
    while i < len(data):
        best_len, best_dist = 0, 0
        if lz:
            for dist in range(2, min(4097, i) + 1):
                n = 0
                while n < 257 and i + n < len(data) and data[i + n] == data[i - dist + n]:
                    n += 1
                if n > best_len:
                    best_len, best_dist = n, dist
        if best_len >= 2:
            syms.append((256 + best_len - 2, best_dist - 2))
            i += best_len
        else:
            syms.append((data[i], -1))
            i += 1
    lengths = _huffman_lengths(Counter(s for s, _ in syms))
    order = sorted(lengths, key=lambda s: (lengths[s], s))
    codes: dict[int, str] = {}
    code, prev = 0, lengths[order[0]]
    for s in order:
        code <<= lengths[s] - prev
        prev = lengths[s]
        codes[s] = format(code, f"0{prev}b")
        code += 1
    table = bytearray(512)
    for s, d in lengths.items():
        table[s] = d
    g = gen_bytes(key, 512)
    obf = bytes((table[i] + g[i]) & 0xFF for i in range(512))
    bw = BitWriter()
    for s, off in syms:
        bw.put_code(codes[s])
        if off >= 0:
            bw.put(off, 12)
    head = b"DSC FORMAT 1.00\0" + struct.pack("<IIII", key, len(data), len(syms), 0)
    return head + obf + bw.bytes()


# ---- CompressedBG ------------------------------------------------------------------------------


def _cbg_header(
    w: int, h: int, bpp: int, extra: tuple[int, int], inter_len: int, key: int, table: bytes, version: int
) -> bytes:
    g = gen_bytes(key, len(table))
    enc = bytes((table[i] + g[i]) & 0xFF for i in range(len(table)))
    s = sum(table) & 0xFF
    x = 0
    for b in table:
        x ^= b
    hdr = b"CompressedBG___\0" + struct.pack(
        "<HHIIIIIIBBH", w, h, bpp, extra[0], extra[1], inter_len, key, len(table), s, x, version
    )
    return hdr + enc


def cbg1_encode(pixels: bytes, w: int, h: int, bpp: int, key: int = 0xC0FFEE, extra: tuple[int, int] = (0, 0)) -> bytes:
    """CompressedBG version 1 of tightly packed rows (B G R (A) or gray)."""
    bpx = bpp // 8
    stride = w * bpx
    assert len(pixels) == stride * h
    diff = bytearray(len(pixels))
    for y in range(h):
        for x in range(w):
            for c in range(bpx):
                i = y * stride + x * bpx + c
                if x and y:
                    pred = (pixels[i - bpx] + pixels[i - stride]) >> 1
                elif y:
                    pred = pixels[i - stride]
                elif x:
                    pred = pixels[i - bpx]
                else:
                    pred = 0
                diff[i] = (pixels[i] - pred) & 0xFF
    # zero runs: literal, zeros, literal, ...
    rle = bytearray()
    i, literal = 0, True
    while i < len(diff):
        j = i
        if literal:
            while j < len(diff) and diff[j] != 0:
                j += 1
            rle += varint(j - i) + diff[i:j]
        else:
            while j < len(diff) and diff[j] == 0:
                j += 1
            rle += varint(j - i)
        i = j
        literal = not literal
    freq = Counter(rle)
    weights = [freq.get(b, 0) for b in range(256)]
    codes = weight_tree_codes(weights, v2=False)
    bw = BitWriter()
    for b in rle:
        bw.put_code(codes[b])
    table = b"".join(varint(wt) for wt in weights)
    return _cbg_header(w, h, bpp, extra, len(rle), key, table, 1) + bw.bytes()


ZIGZAG = [
    0,
    1,
    8,
    16,
    9,
    2,
    3,
    10,
    17,
    24,
    32,
    25,
    18,
    11,
    4,
    5,
    12,
    19,
    26,
    33,
    40,
    48,
    41,
    34,
    27,
    20,
    13,
    6,
    7,
    14,
    21,
    28,
    35,
    42,
    49,
    56,
    57,
    50,
    43,
    36,
    29,
    22,
    15,
    23,
    30,
    37,
    44,
    51,
    58,
    59,
    52,
    45,
    38,
    31,
    39,
    46,
    53,
    60,
    61,
    54,
    47,
    55,
    62,
    63,
]


def _magnitude(v: int) -> tuple[int, int]:
    """(size, bits) in the JPEG convention: negative values are v + 2^size - 1."""
    if v == 0:
        return 0, 0
    size = abs(v).bit_length()
    return size, v if v > 0 else v + (1 << size) - 1


def alpha_lz_literals(alpha: bytes, copies: dict[int, tuple[int, int, int]] | None = None) -> bytes:
    """Alpha mode-1 stream: flag byte per eight tokens; `copies` maps a token
    index to (dx, dy, count) copy tokens, every other token is a literal."""
    copies = copies or {}
    out = bytearray()
    tokens: list[tuple[bool, bytes]] = []
    pos = 0
    t = 0
    while pos < len(alpha):
        if t in copies:
            dx, dy, cnt = copies[t]
            v = (dx & 0x3F) | ((dy & 7) << 6) | ((cnt - 3) << 9)
            tokens.append((True, struct.pack("<H", v)))
            pos += cnt
        else:
            tokens.append((False, bytes([alpha[pos]])))
            pos += 1
        t += 1
    for i in range(0, len(tokens), 8):
        group = tokens[i : i + 8]
        flag = 0
        for k, (is_copy, _) in enumerate(group):
            if is_copy:
                flag |= 1 << k
        out.append(flag)
        for _, body in group:
            out += body
    return bytes(out)


def alpha_blocks_stream(cols: int, rows: int, blocks: dict[int, bytes], bitmap_extra: int = 0) -> bytes:
    """Alpha mode-2 payload (after the mode word): count, 256 weights, Huffman bytes.
    `bitmap_extra`: bits OR-ed into the bitmap (bit k of byte k // 8) past the last block."""
    n = cols * rows
    bm = bytearray((n + 7) // 8)
    body = bytearray()
    for k in range(len(bm) * 8):
        if k in blocks or (k >= n and (bitmap_extra >> k) & 1):
            bm[k >> 3] |= 1 << (k & 7)
    for k in sorted(blocks):
        assert len(blocks[k]) == 64
        body += blocks[k]
    plain = bytes(bm) + bytes(body)
    freq = Counter(plain)
    weights = [freq.get(b, 0) for b in range(256)]
    codes = weight_tree_codes(weights, v2=True)
    bw = BitWriter()
    for b in plain:
        bw.put_code(codes[b])
    return struct.pack("<I", len(plain)) + b"".join(varint(x) for x in weights) + bw.bytes()


def _band_symbols(
    order: list[list[int]], dc_freq: Counter[int], ac_freq: Counter[int]
) -> tuple[list[tuple[int, int, int]], list[tuple[int, int, int]]]:
    """The DC and AC symbols (symbol, bits, size) of one band's blocks, counted into the frequencies."""
    pred = 0
    dcs, acs = [], []
    for blk in order:
        dc = blk[0]
        size, bits = _magnitude(dc - pred)
        pred = dc
        dcs.append((size, bits, size))
        dc_freq[size] += 1
        last = max((k for k in range(1, 64) if blk[ZIGZAG[k]]), default=0)
        k = 1
        run = 0
        while k <= last:
            v = blk[ZIGZAG[k]]
            if v == 0:
                run += 1
            else:
                while run >= 16:
                    acs.append((0x0F, 0, 0))
                    ac_freq[0x0F] += 1
                    run -= 16
                size, bits = _magnitude(v)
                assert size <= 10
                sym = (size << 4) | run
                acs.append((sym, bits, size))
                ac_freq[sym] += 1
                run = 0
            k += 1
        if last < 63:
            acs.append((0, 0, 0))
            ac_freq[0] += 1
    return dcs, acs


def dct_stream(w: int, h: int, planes: int, bands: list[dict[int, list[list[int]]]], alpha: bytes | None) -> bytes:
    """One frame of the DCT codec. `bands[r]` maps a block column to its planes'
    coefficient lists (natural order, 64 each); columns left out are not in the
    frame. `alpha`: the alpha section as it follows the last band (None: no plane)."""
    cols = (w + 7) // 8
    rows = (h + 7) // 8
    bm_bytes = (cols + 7) // 8
    assert len(bands) == rows
    dc_syms: list[list[tuple[int, int, int]]] = []
    ac_syms: list[list[tuple[int, int, int]]] = []
    dc_freq: Counter[int] = Counter()
    ac_freq: Counter[int] = Counter()
    for r in range(rows):
        cols_in = sorted(bands[r])
        dcs, acs = _band_symbols([bands[r][c][p] for p in range(planes) for c in cols_in], dc_freq, ac_freq)
        dc_syms.append(dcs)
        ac_syms.append(acs)
    wdc = [dc_freq.get(i, 0) for i in range(16)]
    wac = [ac_freq.get(i, 0) for i in range(176)]
    cdc = weight_tree_codes(wdc, v2=True)
    cac = weight_tree_codes(wac, v2=True)
    head = b"".join(varint(x) for x in wdc) + b"".join(varint(x) for x in wac)
    band_bytes = []
    for r in range(rows):
        bm = bytearray(bm_bytes)
        for c in bands[r]:
            bm[c >> 3] |= 1 << (c & 7)
        count = len(bands[r]) * planes * 64
        bw = BitWriter()
        for sym, bits, size in dc_syms[r]:
            bw.put_code(cdc[sym])
            bw.put(bits, size)
        bw.align()
        for sym, bits, size in ac_syms[r]:
            bw.put_code(cac[sym])
            bw.put(bits, size)
        band_bytes.append(bytes(bm) + varint(count) + bw.bytes())
    pos = len(head) + 4 * (rows + 1)
    offsets = []
    for b in band_bytes:
        offsets.append(pos)
        pos += len(b)
    offsets.append(pos if alpha is not None else 0xFFFFFFFF)
    return head + struct.pack(f"<{rows + 1}I", *offsets) + b"".join(band_bytes) + (alpha or b"")


@dataclass(frozen=True)
class CodedBand:
    """A band given symbol by symbol, for streams the coefficient encoder never writes (A-6 D2.6-D2.8).

    `dc`: per block (category, raw bits); `ac`: per block its AC symbols as (symbol, raw bits), the raw
    bit count being symbol >> 4 (none for the end symbol 0 and the sixteen zeros 0x0F)."""

    columns: tuple[int, ...]
    dc: tuple[tuple[int, int], ...]
    ac: tuple[tuple[tuple[int, int], ...], ...]
    bitmap_extra: int = 0  # bits OR-ed into the bitmap (bit c of byte c // 8), for columns past the last
    count: int | None = None  # the coefficient count; default 64 x blocks
    tail: bytes = b""  # bytes after the band's codes


def _ac_bits(sym: int) -> int:
    return 0 if sym in (0, 0x0F) else sym >> 4


def coded_frame(
    w: int,
    h: int,
    planes: int,
    bands: list[CodedBand],
    alpha: bytes | None,
    weights: tuple[list[int], list[int]] | None = None,
    order: list[int] | None = None,
    last_word: int | None = None,
) -> bytes:
    """One frame of the DCT codec from CodedBands. `weights`: the DC and AC weights (default: the symbol
    counts); `order`: the bands' places in the stream (default: in row order); `last_word`: word `rows`
    of the offset table when there is no alpha section (default 0xFFFFFFFF)."""
    rows = (h + 7) // 8
    cols = (w + 7) // 8
    bm_bytes = (cols + 7) // 8
    assert len(bands) == rows
    if weights is None:
        dc_freq = Counter(s for b in bands for s, _ in b.dc)
        ac_freq = Counter(s for b in bands for blk in b.ac for s, _ in blk)
        weights = ([dc_freq.get(i, 0) for i in range(16)], [ac_freq.get(i, 0) for i in range(176)])
    cdc = weight_tree_codes(weights[0], v2=True)
    cac = weight_tree_codes(weights[1], v2=True)
    head = b"".join(varint(x) for x in weights[0]) + b"".join(varint(x) for x in weights[1])
    coded = []
    for b in bands:
        bits = b.bitmap_extra
        for c in b.columns:
            bits |= 1 << c
        bw = BitWriter()
        for s, raw in b.dc:
            bw.put_code(cdc[s])
            bw.put(raw, s)
        bw.align()
        for blk in b.ac:
            for s, raw in blk:
                bw.put_code(cac[s])
                bw.put(raw, _ac_bits(s))
        count = 64 * planes * len(b.columns) if b.count is None else b.count
        coded.append(bits.to_bytes(bm_bytes, "little") + varint(count) + bw.bytes() + b.tail)
    order = order or list(range(rows))
    pos = len(head) + 4 * (rows + 1)
    offsets = [0] * rows
    body = b""
    for r in order:
        offsets[r] = pos + len(body)
        body += coded[r]
    word = pos + len(body) if alpha is not None else (0xFFFFFFFF if last_word is None else last_word)
    return head + struct.pack(f"<{rows + 1}I", *offsets, word) + body + (alpha or b"")


def cbg2_wrap(w: int, h: int, bpp: int, quant: bytes, stream: bytes, key: int = 0xBEEF) -> bytes:
    """CompressedBG version 2 around a ready DCT stream (its table: the two quantisation tables + 4 bytes)."""
    assert len(quant) == 128
    return _cbg_header(w, h, bpp, (0, 0), 0, key, quant + b"\0\0\0\0", 2) + stream


def cbg2_encode(
    w: int,
    h: int,
    bpp: int,
    quant: bytes,
    bands: list[dict[int, list[list[int]]]],
    alpha_plane: bytes | None = None,
    key: int = 0xBEEF,
) -> bytes:
    """CompressedBG version 2 around a DCT frame (alpha plane: the padded plane's bytes, mode 1)."""
    assert len(quant) == 128
    planes = 1 if bpp == 8 else 3
    alpha = None
    if bpp == 32:
        assert alpha_plane is not None
        alpha = struct.pack("<I", 1) + alpha_lz_literals(alpha_plane)
    stream = dct_stream(w, h, planes, bands, alpha)
    return _cbg_header(w, h, bpp, (0, 0), 0, key, quant + b"\0\0\0\0", 2) + stream


# ---- Ogg ---------------------------------------------------------------------------------------


def _ogg_crc(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else (crc << 1)
            crc &= 0xFFFFFFFF
    return crc


def ogg_page(packet: bytes, granule: int, serial: int, seq: int, flags: int) -> bytes:
    lacing = bytearray()
    n = len(packet)
    while n >= 255:
        lacing.append(255)
        n -= 255
    lacing.append(n)
    hdr = bytearray(
        b"OggS" + bytes([0, flags]) + struct.pack("<qIII", granule, serial, seq, 0) + bytes([len(lacing)]) + lacing
    )
    page = bytes(hdr) + packet
    crc = _ogg_crc(page)
    return page[:22] + struct.pack("<I", crc) + page[26:]


def vorbis_ident(channels: int, rate: int) -> bytes:
    return b"\x01vorbis" + struct.pack("<IBIiii", 0, channels, rate, 0, 96000, 0) + bytes([0xB8, 1])


def sine_vorbis_ogg() -> tuple[bytes, int]:
    """A decodable Ogg Vorbis stream of our own: a 440 Hz sine of 0.1 s at 44.1 kHz on two equal channels, encoded by
    the pinned ffmpeg's own Vorbis encoder (two channels only; bit-exact, a fixed serial: the same bytes every run),
    and its last granule (the frames a BW header names; its decode gives more, as real copies' sounds can)."""
    from utsusemi.bgi import _native
    from utsusemi.common import runner

    args = ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.1:sample_rate=44100",
            "-ac", "2", "-c:a", "vorbis", "-strict", "-2", "-serial_offset", "7", "-fflags", "+bitexact",
            "-flags:a", "+bitexact", "-f", "ogg", "pipe:1"]  # fmt: skip
    ogg = runner.run("ffmpeg", args).stdout
    granule = _native.ogg_scan(ogg)[1]
    assert isinstance(ogg, bytes) and ogg and isinstance(granule, int)
    return ogg, granule


def fake_vorbis_ogg(channels: int, rate: int, frames: int, serial: int = 7) -> bytes:
    """An Ogg stream with a valid identification header and a final granule of
    `frames`; the audio packets are filler (structure tests only, not decodable)."""
    return (
        ogg_page(vorbis_ident(channels, rate), 0, serial, 0, 0x02)
        + ogg_page(b"\x03vorbis" + b"\0" * 20, 0, serial, 1, 0)
        + ogg_page(b"\0" * 300, frames // 2, serial, 2, 0)
        + ogg_page(b"\0" * 40, frames, serial, 3, 0x04)
    )
