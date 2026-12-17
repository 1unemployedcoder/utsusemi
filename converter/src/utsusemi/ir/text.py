# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 2 of the converter, `text` (docs/design/subsystems/converter.md section 3; text.md section 3): the text
each text unit of the IR shows, from the alignment of the copies.

Inputs, engine-neutral (the front end reads its alignment documents into them): the IR's text units (`Source`:
id, kind, the original text and speaker) and the alignment rows (`Row`: which copy, its class, the text unit ids
of the original side, the translated units with their text and speaker). Per file one copy translates it (the
front end chooses: the fan translation where the profile has it, ADR-0037, else the English release).

- 1:1: the unit shows the translated text, in English.
- n:m (text.md section 3, "n:m alignments"): one original unit with several translated units shows them all,
  one paragraph (page) each, under its one MSG, so its voice runs across them; several original units share the
  translated text, cut at the sentence or unit boundaries nearest the original units' length ratios, one piece
  per original unit (each MSG keeps its voice); where the boundaries run out, the remaining units show nothing
  new and their voices play on in sequence over the last piece's page (`continues`).
- Original only: a blank line stays blank; any other line shows the Japanese original (the owner's rule,
  ADR-0032), with its own speaker and ruby.
- Translated only: no original unit to show it; listed (`unmatched`) for the report, never shown (PLAN step 4:
  what does not match goes to a report).
- A unit no row covers, a covered unit whose row lacks its text, or two rows for one unit fail the pass.
- A translated text holding U+FFFD (a character the front end could not decode) is shown as decoded and listed
  as pending (`undecoded`), so nothing presents a lost character as known.
- Ruby (ADR-0033): the ruby of a Japanese fallback line is its own; a fan-translated line takes the ruby the
  translation gives for the original's ruby where its base occurs in the translated line (a ruby is drawn over
  its base; the fan translation kept the original's ruby commands, Japanese bases included, beside English
  lines that contain none of them: those show nothing and are counted, `ruby.base_not_in_line`); an English
  line has none.
- Placement (text.md section 3, "the EN position wins"): a translated unit carries the translation's own cursor
  placement (`Place`, or none when the translation places it in the flow); a Japanese line the original's,
  which the layout takes from the front end's directives.
- The save list's strings (`save_strings`; system.md section 1, ruling LR-74): the scene name or comment a
  `SAVE_INFO` sets is shown by the system's save dialog, not laid out into glyphs: its text as one line, the pieces
  joined by a space, keyed by the op's source offset.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from ..common import ConverterError
from ..gen import ops as g
from . import model as ir

KINDS = ("msg", "backlog", "option", "scene_name", "comment")
CLOSERS = frozenset("\"')]}") | {chr(c) for c in (0x201D, 0x2019, 0x300D, 0x300F)}  # closing quotes and brackets
ENDERS = frozenset(".!?") | {chr(0x2026)}  # sentence enders (the ellipsis included)
REPLACEMENT = chr(0xFFFD)  # what the front end's decoder puts for a character it could not read


class TextError(ConverterError):
    """A text unit the alignment does not cover, or covers without its text, with its id."""


@dataclass(frozen=True)
class Source:
    """A text unit of the IR: its id, kind, original text and speaker (game data: written outside the repository)."""

    id: str
    kind: str
    text: str
    speaker: str


@dataclass(frozen=True)
class Place:
    """A cursor placement normalised to the text area it was made in (engine-neutral; the front end converts the
    source's cells or pixels): `x` the pen's start as a share of the area's width, `y_adv` / `y_nvl` the line's
    top as a share of the area's free height (its height less one line pitch) in the bottom window / the full
    page, each in [0, 1], or None where the source refuses the placement in that style (the cursor stays);
    `grid` a placement in character cells (its line goes to the window's line grid)."""

    x: Fraction
    y_adv: Fraction | None
    y_nvl: Fraction | None
    grid: bool = False

    def y(self, style: str) -> Fraction | None:
        return self.y_adv if style == "adv" else self.y_nvl if style == "nvl" else None


@dataclass(frozen=True)
class Translated:
    """One translated unit of a row: its text, speaker and its own cursor placement (None: in the flow)."""

    text: str
    speaker: str
    place: Place | None = None


@dataclass(frozen=True)
class Row:
    """An alignment row: the copy that translates it (`en`, `kohd`), its class (`1:1`, `n:m`, `jp_only`,
    `en_only`), the text unit ids of its original units, its translated units, its place (document and line) for
    the report, and the kind of its units."""

    copy: str
    cls: str
    originals: tuple[str, ...]
    translated: tuple[Translated, ...]
    where: str
    kind: str = "msg"


@dataclass(frozen=True)
class Ruby:
    """A ruby (base text, reading) of the original, at its source offset; `translated` the translation's ruby
    for it ("" when the copy gives none)."""

    unit: str  # the text unit id of the message it belongs to
    base: str
    reading: str
    translated: tuple[str, str] | None = None


@dataclass(frozen=True)
class Text:
    """What a text unit shows: its language (`en`, `jp`), where the text comes from (`en`, `kohd`, `jp`, `blank`),
    its paragraphs (each starts a page in the bottom window), the speaker shown, whether it only continues the
    previous unit's page (n:m with no boundary left), and its ruby."""

    id: str
    kind: str
    lang: str
    origin: str
    paragraphs: tuple[str, ...]
    speaker: str
    continues: bool = False
    ruby: tuple[tuple[str, str], ...] = ()
    place: Place | None = None  # a translated unit: the translation's own placement (None: in the flow)


@dataclass(frozen=True)
class Texts:
    """The pass's result: every text unit's text by id, the translated units no original shows, the ids pending a
    decoding fact, and the counts per origin and kind."""

    by_id: Mapping[str, Text]
    unmatched: tuple[Row, ...]
    undecoded: tuple[str, ...]
    counts: Mapping[str, int]


def sentence_cuts(text: str) -> list[int]:
    """The positions after which a sentence ends (an ender, then closers, then white space), as cut offsets."""
    cuts: list[int] = []
    for p in range(1, len(text)):
        if not text[p].isspace() or text[p - 1].isspace():
            continue
        q = p - 1
        while q > 0 and text[q] in CLOSERS:
            q -= 1
        if text[q] in ENDERS:
            cuts.append(p)
    return cuts


def _length(s: str) -> int:
    return len(s.strip())


def distribute(lengths: Sequence[int], units: Sequence[Translated]) -> list[list[tuple[str, str]]]:
    """The pieces of an n:m row: per original unit, its paragraphs as (text, speaker); see the module text. The
    joined translation is cut at unit boundaries and sentence ends nearest the originals' cumulative length
    ratios, in order; once the candidates run out, the remaining units get no paragraph."""
    if len(lengths) == 1:
        return [[(u.text, u.speaker) for u in units]]
    starts: list[int] = []
    pos = 0
    for u in units:
        starts.append(pos)
        pos += len(u.text) + 1
    total = pos - 1
    cands = sorted(set(starts[1:]) | {starts[i] + c for i, u in enumerate(units) for c in sentence_cuts(u.text)})
    whole = sum(lengths) or len(lengths)
    cuts: list[int] = []
    acc = 0
    for n in lengths[:-1]:
        acc += n if sum(lengths) else 1
        target = acc * total / whole
        left = [c for c in cands if not cuts or c > cuts[-1]]
        if not left:
            break
        cuts.append(min(left, key=lambda c: (abs(c - target), c)))
    bounds = [0, *cuts, total + 1]
    pieces: list[list[tuple[str, str]]] = []
    for k in range(len(lengths)):
        if k + 1 >= len(bounds):
            pieces.append([])
            continue
        a, b = bounds[k], bounds[k + 1]
        piece: list[tuple[str, str]] = []
        for u, s in zip(units, starts, strict=True):
            lo, hi = max(a, s), min(b, s + len(u.text))
            if lo < hi or (lo == hi == s and not u.text and a <= s < b):
                part = u.text[lo - s : hi - s].strip()
                if part or not u.text:
                    piece.append((part, u.speaker))
        pieces.append(piece)
    return pieces


def _covering(rows: Sequence[Row], ids: set[str]) -> dict[str, Row]:
    by: dict[str, Row] = {}
    for r in rows:
        for o in r.originals:
            if o in by:
                raise TextError(f"text unit {o}: two alignment rows ({by[o].where}, {r.where})")
            if o in ids:
                by[o] = r
    return by


def attach(sources: Sequence[Source], rows: Sequence[Row], rubies: Sequence[Ruby] = ()) -> Texts:
    """The text of every source (see the module text)."""
    src = {s.id: s for s in sources}
    by = _covering([r for r in rows if r.cls != "en_only"], set(src))
    ruby_of: dict[str, list[Ruby]] = {}
    for rb in rubies:
        ruby_of.setdefault(rb.unit, []).append(rb)
    out: dict[str, Text] = {}
    counts: Counter[str] = Counter()
    for s in sources:
        r = by.get(s.id)
        if r is None:
            raise TextError(f"text unit {s.id} ({s.kind}): no alignment row covers it")
        t = _one(s, r, src)
        if t.lang == "jp":
            t = replace(t, ruby=_own_ruby(ruby_of, s.id))
        elif r.copy != "en":
            given = _tr_ruby(ruby_of, s.id)
            shown = tuple(rb for rb in given if rb[0] and any(rb[0] in p for p in t.paragraphs))
            counts["ruby.base_not_in_line"] += len(given) - len(shown)
            t = replace(t, ruby=shown)
        out[s.id] = t
        counts[f"{t.kind}.{t.origin}"] += 1
    undecoded = tuple(sorted(i for i, t in out.items() if any(REPLACEMENT in p for p in t.paragraphs)))
    unmatched = tuple(r for r in rows if r.cls == "en_only")
    counts["unmatched_translated_units"] = sum(len(r.translated) for r in unmatched)
    counts["undecoded"] = len(undecoded)
    return Texts(out, unmatched, undecoded, dict(sorted(counts.items())))


def _own_ruby(ruby_of: Mapping[str, list[Ruby]], unit: str) -> tuple[tuple[str, str], ...]:
    return tuple((rb.base, rb.reading) for rb in ruby_of.get(unit, ()))


def _tr_ruby(ruby_of: Mapping[str, list[Ruby]], unit: str) -> tuple[tuple[str, str], ...]:
    return tuple(rb.translated for rb in ruby_of.get(unit, ()) if rb.translated is not None)


def _one(s: Source, r: Row, src: Mapping[str, Source]) -> Text:
    if r.cls == "jp_only":
        if not _length(s.text):
            return Text(s.id, s.kind, "jp", "blank", (s.text,), s.speaker)
        return Text(s.id, s.kind, "jp", "jp", (s.text,), s.speaker)
    if not r.translated:
        raise TextError(f"text unit {s.id}: its row ({r.where}, {r.cls}) has no translated unit")
    if r.cls == "1:1":
        u = r.translated[0]
        return Text(s.id, s.kind, "en", r.copy, (u.text,), u.speaker, place=u.place)
    if r.cls != "n:m":
        raise TextError(f"text unit {s.id}: alignment class {r.cls!r}")
    members = [src[o] for o in r.originals if o in src]
    if len(members) != len(r.originals):
        raise TextError(f"text unit {s.id}: its n:m row ({r.where}) names original units the IR lacks")
    pieces = distribute([_length(m.text) for m in members], r.translated)
    k = [m.id for m in members].index(s.id)
    piece = pieces[k]
    if not piece:
        return Text(s.id, s.kind, "en", r.copy, (), "", continues=True)
    place = r.translated[0].place if k == 0 else None  # a placement precedes the row's first translated unit
    return Text(s.id, s.kind, "en", r.copy, tuple(p for p, _ in piece), piece[0][1], place=place)


def blank_files(texts: Texts, files: frozenset[str]) -> Texts:
    """The texts with every unit of `files` (by the hash of its file's name, its id's first part) blank: no text, no
    speaker, no ruby (ruling LR-354: the KoHD chapter without the patch is unreachable, and its Japanese fallback would
    put glyphs nobody sees into the font); the counts per kind and origin follow."""
    counts: Counter[str] = Counter(texts.counts)
    out: dict[str, Text] = {}
    for i, t in texts.by_id.items():
        out[i] = t
        if i.split(":", 1)[0] in files and t.origin != "blank":
            counts[f"{t.kind}.{t.origin}"] -= 1
            counts[f"{t.kind}.blank"] += 1
            out[i] = Text(t.id, t.kind, t.lang, "blank", ("",), "")
    kept = {k: v for k, v in counts.items() if v or "." not in k}  # a per-origin count is written only when met
    return Texts(out, texts.unmatched, texts.undecoded, dict(sorted(kept.items())))


def origin_counts(texts: Texts, kind: str = "msg") -> dict[str, int]:
    """The count of `kind` units per origin (en, kohd, jp, blank)."""
    out: Counter[str] = Counter()
    for t in texts.by_id.values():
        if t.kind == kind:
            out[t.origin] += 1
    return dict(sorted(out.items()))


SAVE_TEXTS = frozenset({int(g.SaveInfo.SCENE_NAME), int(g.SaveInfo.COMMENT)})  # the SAVE_INFO kinds that set a text


def save_strings(unit: ir.Unit, texts: Texts) -> dict[int, str]:
    """The save list's strings of a unit (see the module text): per `SAVE_INFO` that sets a scene name or a comment, by
    its source offset, the text its text unit shows as one line (none where that is empty); a `SAVE_INFO` whose text
    unit the pass did not give fails."""
    out: dict[int, str] = {}
    for o in unit.ops():
        if o.name != "SAVE_INFO" or o["kind"] not in SAVE_TEXTS:
            continue
        assert o.src is not None
        t = texts.by_id.get(f"{unit.file_hash:016x}:{o.src:x}")
        if t is None:
            raise TextError(f"unit {unit.file_hash:016x} site {o.src:#x}: a SAVE_INFO whose text the pass did not give")
        line = " ".join(" ".join(p.split()) for p in t.paragraphs if p.strip())
        if line:
            out[o.src] = line
    return out
