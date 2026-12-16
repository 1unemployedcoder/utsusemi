# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The units and anchor keys of one scenario file (part of `utsusemi align`, see align.py): the text
commands, the unit and script records, and the extraction from the census simulation. The units' texts
are hashed only with the profile's key (utsusemi.bgi.profile, docs/design/profile.md section 3)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from . import census as census_mod
from . import openbgi, scenario
from .census import Val

# the text commands (token -> unit kind and the arguments holding text / speaker); everything else
# passes identifiers (pictures, sounds, scenario files) - verified per run (`text_audit`)
MSG, BACKLOG, RUBY, SCENE_NAME, SAVE_COMMENT, CHOICE = 0x140, 0x143, 0x14B, 0x118, 0x11C, 0x168
CURSOR_CELLS, CURSOR = 0x146, 0x147  # text cursor placements: (column, line) in cells; (unit, x, y)
VOICE_ARG = {0x1A5: 0, 0x1A4: 1}  # voice commands -> the argument holding the voice file
DEBUG_TEXT = {0x0F9}  # msgbox: the developer tool's (2e9216696d8447f0) only
FLAG_TOKENS = range(0xE0, 0xEB)  # work and flag variables: their numbers are structure, not timing
KINDS = ("msg", "backlog", "ruby", "scene_name", "save_comment", "choice")
CLASSES = ("1:1", "n:m", "jp_only", "en_only")
BASES = ("voice", "hash", "anchor", "length", "structure", "layout", "none")


@dataclass(frozen=True)
class Unit:
    kind: str
    offset: int  # the command's token offset in the file
    option: int | None = None  # choice option index
    text: str | None = None
    speaker: str | None = None
    voice: str | None = None
    flags: tuple[int, ...] = ()
    picture: str | None = None  # choice option picture
    anchor: int | None = None  # index into Script.anchors of the command a bound unit belongs to
    after: int = -1  # index of the last anchor before the unit (segment)
    ruby_of: int | None = None  # ruby: index (in Script.units) of the message it belongs to
    line: int = -1  # the source line of its statement (the `line` token before it; -1: none)
    # msg: the copy's own text cursor placement before it (the last 0x146 / 0x147 since the previous message):
    # (unit, x, y), unit 0 character cells, 1 pixels; an argument the simulation could not fold is None
    cursor: tuple[int | None, int | None, int | None] | None = None

    @property
    def length(self) -> int:
        return len((self.text or "").strip())


@dataclass(frozen=True)
class Script:
    name: str
    sha256: str
    units: tuple[Unit, ...] = ()
    anchors: tuple[tuple[Any, ...], ...] = ()  # keys
    anchor_offsets: tuple[int, ...] = ()
    anchor_lines: tuple[int, ...] = ()  # their source lines
    voices: tuple[tuple[int, str], ...] = ()  # (anchor index, voice) of voice anchors
    dynamic_text: tuple[int, ...] = ()  # offsets of text commands whose text is computed
    # non-ASCII strings by (token, argument) outside the text arguments
    audit: Mapping[tuple[str, int], int] = field(default_factory=Counter)


def _s(v: Val) -> str | None:
    return v.value if isinstance(v, Val) and v.kind == "str" else None


def _i(v: Val) -> int | None:
    return v.value if isinstance(v, Val) and v.kind == "int" else None


TEXT_ARGS = {MSG: (0, 1), BACKLOG: (1, 0), RUBY: (0, 1), SCENE_NAME: (0,), SAVE_COMMENT: (0,)}


def _line_map(f: scenario.ScnFile) -> dict[int, int]:
    """The source line of every token: both copies were compiled from the same source scripts (the EN
    one translated in place), so a statement's line moves only by the lines added or removed above it."""
    line_at: dict[int, int] = {}
    cur = -1
    for t in f.tokens:
        if t.token == scenario.LINE:
            cur = t.operands[1]
        elif t.token == scenario.LINEINFO or t.token == scenario.SRCINFO:
            cur = -1  # (other compiler styles: their markers are not read here)
        line_at[t.offset] = cur
    return line_at


class _Extract:
    """One file's units and anchor keys, collected site by site (see extract)."""

    def __init__(self, f: scenario.ScnFile) -> None:
        self.line_at = _line_map(f)
        self.units: list[Unit] = []
        self.anchors: list[tuple[Any, ...]] = []
        self.anchor_offsets: list[int] = []
        self.anchor_lines: list[int] = []
        self.voices: list[tuple[int, str]] = []
        self.dynamic_text: list[int] = []
        self.audit_counts: Counter[tuple[str, int]] = Counter()
        self.mem: dict[tuple[int, int], Val] = {}  # what the stores before a site left in locals
        self.pending_voice: str | None = None
        self.pending_ruby: list[int] = []
        self.pending_cursor: tuple[int | None, int | None, int | None] | None = None

    def script(self, name: str, sha256: str) -> Script:
        return Script(
            name,
            sha256,
            tuple(self.units),
            tuple(self.anchors),
            tuple(self.anchor_offsets),
            tuple(self.anchor_lines),
            tuple(self.voices),
            tuple(self.dynamic_text),
            Counter(self.audit_counts),
        )

    def unit(self, kind: str, off: int, **fields: Any) -> None:
        self.units.append(Unit(kind, off, line=self.line_at.get(off, -1), **fields))

    def anchor(self, key: tuple[Any, ...], off: int) -> int:
        self.anchors.append(key)
        self.anchor_offsets.append(off)
        self.anchor_lines.append(self.line_at.get(off, -1))
        return len(self.anchors) - 1

    def audit(self, tok: int, a: Sequence[Val]) -> None:
        """Non-ASCII text outside the known text arguments."""
        for k, v in enumerate(a):
            s = _s(v)
            if s and not s.isascii() and k not in TEXT_ARGS.get(tok, ()) and tok not in DEBUG_TEXT:
                self.audit_counts[(f"0x{tok:03x}", k + 1)] += 1

    def msg(self, off: int, a: Sequence[Val], after: int) -> None:
        text = _s(a[0]) if a else None
        if text is None:
            self.dynamic_text.append(off)
            self.pending_cursor = None
            return
        sp = _s(a[1]) if len(a) > 1 else None
        flags = tuple(-1 if (v := _i(x)) is None else v for x in a[2:5])
        cur = self.pending_cursor
        self.unit("msg", off, text=text, speaker=sp, voice=self.pending_voice, flags=flags, after=after, cursor=cur)
        for ri in self.pending_ruby:
            self.units[ri] = replace(self.units[ri], ruby_of=len(self.units) - 1)
        self.pending_ruby, self.pending_voice, self.pending_cursor = [], None, None

    def cursor(self, tok: int, a: Sequence[Val]) -> None:
        """A cursor placement: the next message's position (0x146: column, line in cells; 0x147: unit, x, y)."""
        v = [*(_i(x) for x in a), None, None, None]  # an argument the simulation could not fold: None
        self.pending_cursor = (0, v[0], v[1]) if tok == CURSOR_CELLS else (v[0], v[1], v[2])

    def backlog(self, off: int, a: Sequence[Val], after: int) -> None:
        text = _s(a[1]) if len(a) > 1 else None
        if text is None:
            self.dynamic_text.append(off)
            return
        self.unit("backlog", off, text=text, speaker=_s(a[0]), after=after)

    def ruby(self, off: int, a: Sequence[Val], after: int) -> None:
        base = _s(a[0]) if a else None
        reading = _s(a[1]) if len(a) > 1 else None
        if base is None or reading is None:
            self.dynamic_text.append(off)
            return
        self.unit("ruby", off, text=f"{base}\x00{reading}", after=after)
        self.pending_ruby.append(len(self.units) - 1)

    def save_text(self, tok: int, off: int, a: Sequence[Val]) -> None:
        ai = self.anchor((tok,), off)
        text = _s(a[0]) if a else None
        if text is None:
            self.dynamic_text.append(off)
            return
        kind = "scene_name" if tok == SCENE_NAME else "save_comment"
        self.unit(kind, off, text=text, anchor=ai, after=ai)

    def choice(self, tok: int, off: int, a: Sequence[Val]) -> None:
        n = _i(a[0]) if a else None
        base = a[1].value if len(a) > 1 and isinstance(a[1], Val) and a[1].kind == "local" else None
        opts: list[tuple[str | None, str | None]] = []
        if n is not None and base is not None:
            for i in range(n):
                o = base[1] + 16 * i
                pic_val, label_val = self.mem.get((base[0], o)), self.mem.get((base[0], o + 12))
                opts.append((_s(pic_val) if pic_val else None, _s(label_val) if label_val else None))
        ai = self.anchor((tok, n, tuple(p for p, _ in opts)), off)
        for i, (pic, label) in enumerate(opts):
            self.unit("choice", off, option=i, text=label, picture=pic, anchor=ai, after=ai)
        if n is None or base is None or any(lb is None for _, lb in opts):
            self.dynamic_text.append(off)

    def voice(self, tok: int, off: int, a: Sequence[Val]) -> None:
        v = _s(a[VOICE_ARG[tok]]) if len(a) > VOICE_ARG[tok] else None
        ai = self.anchor(("voice", v), off)
        if v:
            self.voices.append((ai, v))
            self.pending_voice = v

    def site(self, tok: int, off: int, a: Sequence[Val]) -> None:
        self.audit(tok, a)
        after = len(self.anchors) - 1
        if tok == MSG:
            self.msg(off, a, after)
        elif tok == BACKLOG:
            self.backlog(off, a, after)
        elif tok == RUBY:
            self.ruby(off, a, after)
        elif tok in (SCENE_NAME, SAVE_COMMENT):
            self.save_text(tok, off, a)
        elif tok == CHOICE:
            self.choice(tok, off, a)
        elif tok in VOICE_ARG:
            self.voice(tok, off, a)
        else:
            if tok in (CURSOR_CELLS, CURSOR):
                self.cursor(tok, a)
            key: tuple[Any, ...] = (tok, *[x.value for x in a if x.kind == "str"])
            if tok in FLAG_TOKENS:
                key += tuple(x.value for x in a if x.kind == "int")
            self.anchor(key, off)


def extract(f: scenario.ScnFile, table: dict[int, openbgi.Command], name: str, sha256: str) -> Script:
    """The units and the anchor keys of one scenario file, in token order."""
    r = census_mod.simulate(f, table, name)
    ex = _Extract(f)
    stores = iter(sorted(r.stores, key=lambda s: s[0]))
    nxt = next(stores, None)
    for site in r.sites:
        while nxt is not None and nxt[0] < site.offset:
            ex.mem[nxt[1]] = nxt[2]
            nxt = next(stores, None)
        ex.site(site.token, site.offset, site.args)
    return ex.script(name, sha256)
