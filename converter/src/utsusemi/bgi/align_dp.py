# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The alignment of one file (part of `utsusemi align`, see align.py): the length model and the
speaker map measured on the voice-anchored pairs, the anchors matched between the copies, and the
Gale-Church dynamic programme over the segments between them."""

from __future__ import annotations

import difflib
import math
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..common import JsonObject
from .align_units import Script, Unit

# Gale-Church move priors (their 1993 values; 3:1 and 1:3 added rarer than 2:2)
MOVES = {
    (1, 1): 0.89,
    (1, 0): 0.0099,
    (0, 1): 0.0099,
    (2, 1): 0.0445,
    (1, 2): 0.0445,
    (2, 2): 0.011,
    (3, 1): 0.003,
    (1, 3): 0.003,
}
MAX_LEN_COST = 30.0
STRONG_RUN = 3  # matched anchor runs at least this long bound segments even when their keys repeat

# ---- the length model and the speaker map ---------------------------------------------------------


def _norm_sf(z: float) -> float:
    """2 * (1 - Phi(|z|)): the two-sided tail of the standard normal."""
    return math.erfc(abs(z) / math.sqrt(2.0))


TAIL_SD = 3.0  # the broad component of the length model (the measured tail is heavier than a normal's)


@dataclass(frozen=True)
class Model:
    c: float = 2.5  # EN characters per JP character
    s2: float = 6.0  # variance of (l_en - c * l_jp) per JP character
    tail: float = 0.02  # weight of the broad component (sd TAIL_SD) in the two-normal mixture of z
    speakers: Mapping[str, str] = field(default_factory=dict)  # JP speaker -> EN speaker
    pairs: int = 0  # the voice-anchored pairs the model was measured on

    def z(self, l1: int, l2: int) -> float:
        mean = (l1 + l2 / self.c) / 2.0
        return (l2 - self.c * l1) / math.sqrt(max(mean, 1.0) * self.s2)

    def len_cost(self, l1: int, l2: int) -> tuple[float, float]:
        """(cost, p): -log of the two-sided tail probability of the length difference (Gale-Church's
        z, under a mixture of a unit normal and a broad normal for the outliers)."""
        if l1 == 0 and l2 == 0:
            return 0.0, 1.0
        z = self.z(l1, l2)
        p = (1.0 - self.tail) * _norm_sf(z) + self.tail * _norm_sf(z / TAIL_SD)
        return (min(-math.log(p), MAX_LEN_COST) if p > 0 else MAX_LEN_COST), p

    def as_json(self) -> JsonObject:
        return {
            "en_chars_per_jp_char": round(self.c, 4),
            "variance": round(self.s2, 4),
            "tail_weight": round(self.tail, 4),
            "measured_on_pairs": self.pairs,
            "speakers_mapped": len(self.speakers),
        }


def anchor_pairs(jp: Script, en: Script, hidden: frozenset[str] = frozenset()) -> list[tuple[int, int]]:
    """Matched anchors (JP index, EN index), monotone; voice anchors of hidden voices are left out."""

    def keys(sc: Script) -> tuple[list[tuple[Any, ...]], list[int]]:
        ks: list[tuple[Any, ...]] = []
        idx: list[int] = []
        for i, k in enumerate(sc.anchors):
            if k[0] == "voice" and k[1] in hidden:
                continue
            ks.append(k)
            idx.append(i)
        return ks, idx

    kj, ij = keys(jp)
    ke, ie = keys(en)
    cj, ce = Counter(kj), Counter(ke)
    sm = difflib.SequenceMatcher(None, kj, ke, autojunk=False)
    out = []
    for b in sm.get_matching_blocks():
        for t in range(b.size):
            k = kj[b.a + t]
            # a segment boundary only where the match is certain: a key used once on each side, or a run
            # of at least STRONG_RUN matched keys (a lone generic command may pair with the wrong one)
            if b.size >= STRONG_RUN or (cj[k] == 1 and ce[k] == 1):
                out.append((ij[b.a + t], ie[b.b + t]))
    return out


def voice_pairs(jp: Script, en: Script) -> list[tuple[int, int]]:
    """(JP unit, EN unit) message pairs that carry the same voice, the voice used once on each side."""
    cj = Counter(u.voice for u in jp.units if u.kind == "msg" and u.voice)
    ce = Counter(u.voice for u in en.units if u.kind == "msg" and u.voice)
    ej = {u.voice: i for i, u in enumerate(en.units) if u.kind == "msg" and u.voice and ce[u.voice] == 1}
    return [
        (i, ej[u.voice])
        for i, u in enumerate(jp.units)
        if u.kind == "msg" and u.voice and cj[u.voice] == 1 and u.voice in ej
    ]


def measure_model(scripts: list[tuple[Script, Script]]) -> Model:
    """The length ratio and its variance on the voice-anchored message pairs of every file; the
    speaker map from the same pairs (a JP name taken when one EN name has >= 60 % of its pairs)."""
    l1s, l2s = [], []
    sp: dict[str, Counter[str]] = defaultdict(Counter)
    for jp, en in scripts:
        for i, j in voice_pairs(jp, en):
            a, b = jp.units[i], en.units[j]
            if a.length and b.length:
                l1s.append(a.length)
                l2s.append(b.length)
            sp[a.speaker or ""][b.speaker or ""] += 1
    speakers: dict[str, str] = {}
    for k, cnt in sp.items():
        top, n = cnt.most_common(1)[0]
        if n >= 0.6 * sum(cnt.values()):
            speakers[k] = top
    if len(l1s) < 20:
        return Model(speakers=speakers)
    c = sum(l2s) / sum(l1s)
    s2 = max(sum((b - c * a) ** 2 / a for a, b in zip(l1s, l2s, strict=True)) / len(l1s), 0.5)
    m = Model(c, s2)
    # the tail weight: the share of |z| > 3 beyond a normal's, carried by the broad component
    over = sum(1 for a, b in zip(l1s, l2s, strict=True) if abs(m.z(a, b)) > 3) / len(l1s)
    tail = min(max((over - _norm_sf(3)) / (_norm_sf(3 / TAIL_SD) - _norm_sf(3)), 0.001), 0.2)
    return Model(c, s2, tail, speakers, len(l1s))


# ---- the alignment of one file --------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    kind: str
    jp: tuple[int, ...]  # unit indices
    en: tuple[int, ...]
    cls: str
    conf: float
    basis: str


LINE_BONUS = 4.0  # the source-line shift of a pair equal to that of an anchor bounding its segment


def _group_cost(
    m: Model, js: list[Unit], es: list[Unit], hidden: frozenset[str], deltas: frozenset[int] = frozenset()
) -> tuple[float, float]:
    """(cost, p) of aligning the JP units J with the EN units E (both non-empty); `deltas`: the
    source-line shifts (EN line - JP line) of the matched anchors around the segment."""
    cost, p = m.len_cost(sum(u.length for u in js), sum(u.length for u in es))
    if js[0].line >= 0 and es[0].line >= 0 and es[0].line - js[0].line in deltas:
        cost -= LINE_BONUS
    vj = js[0].voice if js[0].voice not in hidden else None
    ve = es[0].voice if es[0].voice not in hidden else None
    if vj and ve:
        cost += -8.0 if vj == ve else 8.0
    sj = {u.speaker or "" for u in js}
    se = {u.speaker or "" for u in es}
    if len(sj) == 1 and len(se) == 1:
        a, b = next(iter(sj)), next(iter(se))
        if a in m.speakers:
            cost += -1.0 if m.speakers[a] == b else 4.0
    else:
        cost += 6.0  # a message has one speaker: lines of two speakers do not merge into one
    for side in (js, es):  # a voice starting inside a group starts another line
        if any(u.voice and u.voice not in hidden for u in side[1:]):
            cost += 6.0
    if js[-1].flags and es[-1].flags and js[-1].flags[2:3] != es[-1].flags[2:3]:
        cost += 2.0  # the line end (ADV page / NVL line, backlog push) differs
    return cost, p


def _dp(
    m: Model, js: list[list[Unit]], es: list[list[Unit]], hidden: frozenset[str], deltas: frozenset[int] = frozenset()
) -> list[tuple[int, int, float]]:
    """Gale-Church dynamic programme over chunks (parts of one displayed line): the moves
    (n JP chunks, m EN chunks, p) covering J and E."""
    n, k = len(js), len(es)
    inf = float("inf")
    best = [[inf] * (k + 1) for _ in range(n + 1)]
    back: list[list[tuple[int, int, float] | None]] = [[None] * (k + 1) for _ in range(n + 1)]
    best[0][0] = 0.0
    prior = {mv: -math.log(p) for mv, p in MOVES.items()}
    for i in range(n + 1):
        for j in range(k + 1):
            b = best[i][j]
            if b == inf:
                continue
            for (di, dj), pc in prior.items():
                ii, jj = i + di, j + dj
                if ii > n or jj > k:
                    continue
                if di and dj:
                    c, p = _group_cost(
                        m, [u for ch in js[i:ii] for u in ch], [u for ch in es[j:jj] for u in ch], hidden, deltas
                    )
                else:
                    c, p = 0.0, 1.0
                t = b + pc + c
                if t < best[ii][jj]:
                    best[ii][jj] = t
                    back[ii][jj] = (di, dj, p)
    moves = []
    i, j = n, k
    while i or j:
        step = back[i][j]
        assert step is not None  # every cell on the way back was reached
        di, dj, p = step
        moves.append((di, dj, p))
        i, j = i - di, j - dj
    return moves[::-1]


def _chunks(units: tuple[Unit, ...], idx: list[int]) -> list[list[int]]:
    """Consecutive messages of one segment up to a line end (flags[2] == 1): the parts of one line."""
    out: list[list[int]] = []
    cur: list[int] = []
    for i in idx:
        cur.append(i)
        u = units[i]
        if u.kind != "msg" or not u.flags or u.flags[2] != 0:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _blank(units: tuple[Unit, ...], idx: list[int]) -> bool:
    return all(units[i].length == 0 for i in idx)


def _seg_of(after: int, bounds: list[int]) -> int:
    """The number of matched anchors at or before `after`: a unit's segment is its last anchor's."""
    lo, hi = 0, len(bounds)
    while lo < hi:
        mid = (lo + hi) // 2
        if bounds[mid] <= after:
            lo = mid + 1
        else:
            hi = mid
    return lo


Segments = dict[tuple[int, str], list[int]]  # (segment, kind) -> unit indices


def _segments(sc: Script, bounds: list[int]) -> Segments:
    segs: Segments = defaultdict(list)
    for i, u in enumerate(sc.units):
        if u.kind in ("msg", "backlog"):
            segs[(_seg_of(u.after, bounds), u.kind)].append(i)
    return segs


def _one_side(units: tuple[Unit, ...], idx: list[int], cls: str, conf: float, basis: str) -> list[Row]:
    """Units of one side alone (cls jp_only or en_only); a blank unit is layout."""
    out = []
    for i in idx:
        c, b = (1.0, "layout") if _blank(units, [i]) else (conf, basis)
        out.append(
            Row(units[i].kind, (i,), (), cls, c, b) if cls == "jp_only" else Row(units[i].kind, (), (i,), cls, c, b)
        )
    return out


@dataclass(frozen=True)
class _Pair:
    """The two scripts of one file, the length model, the hidden voices and the matched anchors."""

    jp: Script
    en: Script
    m: Model
    hidden: frozenset[str]
    pairs: list[tuple[int, int]]


def _line_deltas(c: _Pair, seg: int) -> frozenset[int]:
    """The source-line shifts of the matched anchors bounding a segment."""
    jp, en, pairs = c.jp, c.en, c.pairs
    return frozenset(
        en.anchor_lines[pairs[q][1]] - jp.anchor_lines[pairs[q][0]]
        for q in (seg - 1, seg)
        if 0 <= q < len(pairs) and jp.anchor_lines[pairs[q][0]] >= 0 and en.anchor_lines[pairs[q][1]] >= 0
    )


def _align_segment(c: _Pair, key: tuple[int, str], js: list[int], es: list[int]) -> list[Row]:
    """The free units (messages, backlog lines) of one segment, aligned by the dynamic programme."""
    jp, en = c.jp, c.en
    if not es:
        return _one_side(jp.units, js, "jp_only", 0.9, "structure")
    if not js:
        return _one_side(en.units, es, "en_only", 0.9, "structure")
    cj, ce = _chunks(jp.units, js), _chunks(en.units, es)
    moves = _dp(
        c.m,
        [[jp.units[i] for i in ch] for ch in cj],
        [[en.units[i] for i in ch] for ch in ce],
        c.hidden,
        _line_deltas(c, key[0]),
    )
    rows: list[Row] = []
    a = b = 0
    balanced = len(cj) == len(ce) and all(mv[:2] == (1, 1) for mv in moves)
    kind = key[1]
    for di, dj, p in moves:
        gj = [i for ch in cj[a : a + di] for i in ch]
        ge = [i for ch in ce[b : b + dj] for i in ch]
        a, b = a + di, b + dj
        if di and dj:
            u, w = jp.units[gj[0]], en.units[ge[0]]
            same_voice = bool(u.voice and u.voice == w.voice and u.voice not in c.hidden)
            basis, conf = (
                ("voice", 1.0)
                if same_voice
                else (("anchor", round(max(p, 0.9), 3)) if balanced else ("length", round(p, 3)))
            )
            if len(gj) == len(ge):  # the same parts on both sides: part by part
                rows += [Row(kind, (x,), (y,), "1:1", conf, basis) for x, y in zip(gj, ge, strict=True)]
            else:
                rows.append(Row(kind, tuple(gj), tuple(ge), "n:m", conf, basis))
        elif di:
            rows += _one_side(jp.units, gj, "jp_only", 0.5, "length")
        else:
            rows += _one_side(en.units, ge, "en_only", 0.5, "length")
    return rows


def _bound_rows(jp: Script, en: Script, a2e: dict[int, int]) -> list[Row]:
    """Units bound to a command: paired through their command's anchor (choice options by index)."""
    rows: list[Row] = []
    bound_e: dict[tuple[int, int | None], int] = {}
    for i, u in enumerate(en.units):
        if u.anchor is not None:
            bound_e[(u.anchor, u.option)] = i
    used_e = set()
    for i, u in enumerate(jp.units):
        if u.anchor is None:
            continue
        ea = a2e.get(u.anchor)
        j = bound_e.get((ea, u.option)) if ea is not None else None
        if j is not None and en.units[j].kind == u.kind:
            rows.append(Row(u.kind, (i,), (j,), "1:1", 1.0, "anchor"))
            used_e.add(j)
        else:
            rows.append(Row(u.kind, (i,), (), "jp_only", 1.0, "structure"))
    for j in bound_e.values():
        if j not in used_e:
            rows.append(Row(en.units[j].kind, (), (j,), "en_only", 1.0, "structure"))
    return rows


def _ruby_rows(jp: Script, en: Script, rows: list[Row]) -> list[Row]:
    """Ruby: with its message (paired 1:1) when the EN side has ruby for it, else JP-only."""
    out: list[Row] = []
    msg_pair = {r.jp[0]: r.en[0] for r in rows if r.kind == "msg" and r.cls == "1:1"}
    en_ruby: dict[int, list[int]] = defaultdict(list)
    for i, u in enumerate(en.units):
        if u.kind == "ruby" and u.ruby_of is not None:
            en_ruby[u.ruby_of].append(i)
    jp_ruby_rank: Counter[int | None] = Counter()
    used_r = set()
    for i, u in enumerate(jp.units):
        if u.kind != "ruby":
            continue
        rank = jp_ruby_rank[u.ruby_of]
        jp_ruby_rank[u.ruby_of] += 1
        cands = en_ruby.get(msg_pair.get(u.ruby_of, -1) if u.ruby_of is not None else -1, [])
        if rank < len(cands):
            out.append(Row("ruby", (i,), (cands[rank],), "1:1", 1.0, "anchor"))
            used_r.add(cands[rank])
        else:
            out.append(Row("ruby", (i,), (), "jp_only", 1.0, "none" if not en_ruby else "structure"))
    for i, u in enumerate(en.units):
        if u.kind == "ruby" and i not in used_r:
            out.append(Row("ruby", (), (i,), "en_only", 1.0, "structure"))
    return out


def align_file(jp: Script, en: Script, m: Model, hidden: frozenset[str] = frozenset()) -> list[Row]:
    pairs = anchor_pairs(jp, en, hidden)
    c = _Pair(jp, en, m, hidden, pairs)
    # segments: the gaps between consecutive matched anchors
    segs_j = _segments(jp, [q[0] for q in pairs])
    segs_e = _segments(en, [q[1] for q in pairs])
    rows: list[Row] = []
    for key in sorted(set(segs_j) | set(segs_e)):
        rows += _align_segment(c, key, segs_j.get(key, []), segs_e.get(key, []))
    rows += _bound_rows(jp, en, dict(pairs))
    rows += _ruby_rows(jp, en, rows)
    # file order: by the first JP unit (EN-only rows after the JP unit before them in EN order)
    return _order(rows, jp, en)


def _order(rows: list[Row], jp: Script, en: Script) -> list[Row]:
    e2j: dict[int, int] = {}
    for r in rows:
        for e in r.en:
            if r.jp:
                e2j[e] = r.jp[0]

    def key(r: Row) -> tuple[int, int, int, int]:
        if r.jp:
            return (jp.units[r.jp[0]].offset, 0, r.jp[0], r.en[0] if r.en else -1)
        e = r.en[0]
        prev = max((x for x in e2j if x < e), default=None)
        base = jp.units[e2j[prev]].offset if prev is not None else -1
        return (base, 1, e, 0)

    return sorted(rows, key=key)
