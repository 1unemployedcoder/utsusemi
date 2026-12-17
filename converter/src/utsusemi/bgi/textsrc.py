# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bgi-coverage.toml (the folded text commands), the game profile's judgements of
# 0x141, 0x142, 0x146, 0x147, 0x14b, 0x14c (our words), the alignment of `utsusemi align`; no code.
"""The inputs of passes 2 and 3 from the front end's side tables (converter.md section 3): the engine-neutral
records `ir.text` and `ir.layout` read, so neither knows the original engine.

- Text units (`ir.text.Source`) from pass 1's texts; alignment rows (`ir.text.Row`) from the alignment's pairs
  (`pairs.jsonl`, and `cross-file.jsonl` for the files aligned across files to the fan translation, ADR-0037),
  each unit named as pass 1 names it (`<file hash>:<offset hex>[#option]`). A file the fan translation covers
  takes its rows; every other file the English release's. A translated unit carries its copy's own cursor
  placement (the alignment's `cursor`), normalised by that copy's text area: the English release's own
  window manager, the fan translation the JP copy's (it runs on the JP release). The English release's three
  custom characters become the characters the profile adopted for them (`procedures.EN_CUSTOM_CHARACTERS`,
  ruling W3-R8).
- Ruby (`ir.text.Ruby`): each 0x14b belongs to the next message of its unit (the judgement: "ruby for the next
  message"); a fan-translated file's ruby rows give the translation's ruby for it.
- Layout directives (`ir.layout.Directive`): 0x141 a page break, 0x142 a line break, 0x146 / 0x147 a cursor
  placement (`ir.text.Place`: the JP copy's text area of `profiles/subahibi/procedures.py`, for both window
  styles, None where the original's handler refuses it), 0x14c a font: a size class by the source size
  (`converter.bgi.params` `font_size_*_min`, provisional, decision D2 of wave 3) and the weight (bold, ruling
  W3-R7; the face argument has no counterpart).
- The text-flood (ruling W3-R7, `procedures.TEXT_FLOOD_*`): its message's directive carries every instance's
  exact pixel size (the source size scaled by the body size over the copy's message font) and placement, drawn
  by a generator seeded by the message's site key (splitmix64 over the FNV-1a 64 of the key; fixed per build,
  an adaptation listed for the trace oracle) from the copy's own formula; the size counter and the loop head are
  read from the lowered unit, which must show what the profile states (the counter set to the first size
  before the loop's head and stepped inside the loop, the count held at its maximum), or the conversion fails.
  Any other 0x14c or 0x147 whose arguments the lowering could not fold is listed as pending.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..common import ConverterError, fnv1a64
from ..gen import ops as g
from ..gen import params
from ..ir import layout as lay
from ..ir import model as ir
from ..ir import text as tx
from ..ir.target import SizeClass
from .lower_emit import Folded, TextUnit
from .profiles.subahibi import procedures as proc

KIND = {"msg": "msg", "backlog": "backlog", "choice": "option", "scene_name": "scene_name", "save_comment": "comment"}
RUBY_SEP = "\x00"  # the alignment joins a ruby's base and reading with it


class TextSourceError(ConverterError):
    """An alignment document that does not read, with its line."""


@dataclass(frozen=True)
class FileRows:
    """The alignment rows of one file as read, by copy, and the translation's ruby per original ruby offset."""

    file: str
    rows: Mapping[str, tuple[tx.Row, ...]]
    ruby: Mapping[str, Mapping[int, tuple[str, str]]]


def unit_id(file: str, off: int, opt: int | None = None) -> str:
    """The text unit id pass 1 gives a command's text (lower_emit.Emit.text)."""
    return f"{fnv1a64(file.lower().encode('ascii')):016x}:{off:x}" + (f"#{opt}" if opt is not None else "")


def _read(path: Path) -> Iterator[tuple[int, dict[str, object]]]:
    with path.open(encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            try:
                doc = json.loads(line)
            except json.JSONDecodeError as exc:
                raise TextSourceError(f"{path}:{n}: {exc}") from exc
            if not isinstance(doc, dict):
                raise TextSourceError(f"{path}:{n}: not an alignment row")
            yield n, doc


def _units(doc: Mapping[str, object], side: str, where: str) -> list[Mapping[str, object]]:
    v = doc.get(side)
    if not isinstance(v, list) or not all(isinstance(u, dict) for u in v):
        raise TextSourceError(f"{where}: no {side} units")
    return v


def read_rows(paths: Sequence[Path]) -> dict[str, FileRows]:
    """The rows of the alignment documents per file (see the module text)."""
    rows: dict[str, dict[str, list[tx.Row]]] = {}
    ruby: dict[str, dict[str, dict[int, tuple[str, str]]]] = {}
    for path in paths:
        for n, doc in _read(path):
            where = f"{path.name}:{n}"
            file, copy, kind, cls = (str(doc.get(k)) for k in ("file", "copy", "kind", "class"))
            jp, en = _units(doc, "jp", where), _units(doc, "en", where)
            if kind == "ruby":
                if cls == "1:1" and en and isinstance(en[0].get("text"), str):
                    base, _, reading = str(en[0]["text"]).partition(RUBY_SEP)
                    ruby.setdefault(file, {}).setdefault(copy, {})[int(str(jp[0]["off"]))] = (base, reading)
                continue
            if kind not in KIND:
                raise TextSourceError(f"{where}: unit kind {kind!r}")
            ids = tuple(unit_id(file, int(str(u["off"])), _opt(u)) for u in jp)
            area = "en" if copy == "en" else "jp"  # the fan translation runs on the JP release's engine
            fix = _custom if copy == "en" else _same
            tr = tuple(
                tx.Translated(
                    fix(_str(u.get("text"), where)), fix(_str(u.get("speaker"), where)), _cursor(u, area, where)
                )
                for u in en
            )
            rows.setdefault(file, {}).setdefault(copy, []).append(tx.Row(copy, cls, ids, tr, where, KIND[kind]))
    return {f: FileRows(f, {c: tuple(r) for c, r in by.items()}, ruby.get(f, {})) for f, by in sorted(rows.items())}


_CUSTOM = {tx.REPLACEMENT + chr(code & 0xFF): chr(cp) for code, cp in proc.EN_CUSTOM_CHARACTERS.items()}


def _custom(text: str) -> str:
    """The English release's custom characters (`procedures.EN_CUSTOM_CHARACTERS`) in a text its decoder gave as
    U+FFFD and the trail byte."""
    for raw, ch in _CUSTOM.items():
        text = text.replace(raw, ch)
    return text


def _same(text: str) -> str:
    return text


def _cursor(u: Mapping[str, object], area: str, where: str) -> tx.Place | None:
    c = u.get("cursor")
    if c is None:
        return None
    if not (isinstance(c, list) and len(c) == 3 and all(v is None or isinstance(v, int) for v in c)):
        raise TextSourceError(f"{where}: a cursor that is not [unit, x, y]")
    return place(area, c[0], c[1], c[2])


def place(copy: str, unit: int | None, x: int | None, y: int | None) -> tx.Place | None:
    """A cursor placement of `copy` ("jp" or "en": whose text area) normalised for both window styles (see the
    module text); None when a coordinate is not known."""
    if unit not in (0, 1) or x is None or y is None:
        return None
    areas = proc.TEXT_AREAS[copy]
    a = areas["adv"]  # both styles share the width and the cell
    x_max = a.width // a.cell if unit == 0 else a.width - a.cell + 1
    if not 0 <= x < x_max:
        return tx.Place(Fraction(0), None, None, unit == 0)

    def top(style: str) -> Fraction | None:
        b = areas[style]
        y_max = b.height // b.pitch if unit == 0 else b.height - b.pitch + 1
        return Fraction(y * (b.pitch if unit == 0 else 1), b.height - b.pitch) if 0 <= y < y_max else None

    return tx.Place(Fraction(x * (a.cell if unit == 0 else 1), a.width), top("adv"), top("nvl"), unit == 0)


def _opt(u: Mapping[str, object]) -> int | None:
    v = u.get("opt")
    return v if isinstance(v, int) else None


def _str(v: object, where: str) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise TextSourceError(f"{where}: a text that is not a string")
    return v


def chosen_rows(files: Mapping[str, FileRows]) -> list[tx.Row]:
    """Per file the fan translation's rows where it has them, else the English release's."""
    out: list[tx.Row] = []
    for fr in files.values():
        out += fr.rows.get("kohd") or fr.rows.get("en", ())
    return out


def sources(texts: Sequence[TextUnit]) -> list[tx.Source]:
    return [tx.Source(t.id, t.kind, t.text, t.speaker) for t in texts]


def own_rows(sources: Sequence[tx.Source]) -> list[tx.Row]:
    """The Steam mode's rows (`bgi.copyset`, ruling LR-336): the lowered copy is the English release, so every text unit
    shows its own text, one to one, with the release's custom characters as the profile adopted them (`_custom`);
    its cursor placements are its own directives (`directives` with the copy "en"), so no row carries one."""
    return [
        tx.Row("en", "1:1", (s.id,), (tx.Translated(_custom(s.text), _custom(s.speaker)),), "own", s.kind)
        for s in sources
    ]


def rubies(unit: ir.Unit, folded: Sequence[Folded], file_rows: FileRows | None) -> list[tx.Ruby]:
    """Each 0x14b of the unit as the ruby of the next message in its body, with the translation's ruby where the
    fan translation gives one."""
    msgs = [(i, it.src) for i, it in enumerate(unit.body) if isinstance(it, ir.Op) and it.name == "MSG"]
    tr = (file_rows.ruby.get("kohd", {}) if file_rows else {}) or {}
    out: list[tx.Ruby] = []
    for f in folded:
        if f.token != 0x14B:
            continue
        nxt = next((src for i, src in msgs if i >= f.at), None)
        base, reading = f.args[0], f.args[1] if len(f.args) > 1 else None
        if nxt is None or not isinstance(base, str) or not isinstance(reading, str):
            continue
        out.append(tx.Ruby(f"{unit.file_hash:016x}:{nxt:x}", base, reading, tr.get(f.src)))
    return out


# The message procedure prefixes a control byte to a message when the backlog line it joins already holds a message
# and that line's first message opens with one of these (a99abe5292620a89:157-181, both copies: the
# English release's a99abe5292620a89:178-195), so auto mode counts one byte more for it (:202-209). The line is the
# backlog record the procedure builds (sub_0429, :73-124): each message joins it unless the backlog is off (0x144,
# :437, :74) and a message ending its line (arg 5, no trailing `&`) closes it; 0x143 adds a line and closes it
# (:427-433); a page break (0x141) closes it unless the window was just cleared (:380-394: a line-ending message in
# the bottom window, a window hide or a choice set that guard, :252, :634; a message clears it, :212); a line break
# (0x142) always closes it (sub_177f, :416-418, pushes the record as the page break does; ruling W3-R20 (vii)).
INDENT_OPENERS = (
    "\u300c",
    "\u3000",
    "\uff08",
    "\u201c",
    "\u300e",
)  # the corner brackets, ideographic space and paren, the quote


def line_firsts(unit: ir.Unit, folded: Sequence[Folded], texts: Mapping[int, str]) -> dict[int, int]:
    """Each message that joins a backlog line already holding a message: its source offset -> the offset of the
    line's first message (see INDENT_OPENERS), walked in the unit's order; `texts` the messages' source text."""
    breaks = {f.at for f in folded if f.token == 0x141}
    pushes = {f.at for f in folded if f.token == 0x142}
    out: dict[int, int] = {}
    first: int | None = None
    off = False
    guard = True
    for k, it in enumerate(unit.body):
        if k in breaks:
            if not off and not guard:
                first = None
            guard = True
        if k in pushes and not off:
            first = None
        for o in it.ops() if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else []:
            if o.name == "MODE" and o["mode"] == g.Mode.BACKLOG_OFF:
                off = o["value"] != 0
            elif o.name == "BACKLOG_ADD" and not off:
                first = None
            elif o.name in ("WINDOW_HIDE", "CHOICE", "MENU"):
                guard = True
            elif o.name == "MSG" and o.src is not None:
                flags = o["flags"]
                ends = isinstance(flags, int) and bool(flags & g.MsgFlags.LINE_END)
                ends = ends and not texts.get(o.src, "").endswith("&")
                guard = ends
                if off:
                    continue
                if first is not None:
                    out[o.src] = first
                else:
                    first = o.src
                if ends:
                    first = None
    return out


def size_class(size: int) -> SizeClass:
    """The size class of a source font size (px at the source canvas), by the provisional bounds."""
    if size >= params.CONVERTER_BGI_PARAMS_FONT_SIZE_TITLE_MIN:
        return "title"
    if size >= params.CONVERTER_BGI_PARAMS_FONT_SIZE_LARGE_MIN:
        return "large"
    if size >= params.CONVERTER_BGI_PARAMS_FONT_SIZE_BODY_MIN:
        return "body"
    return "small"


def directives(
    folded: Sequence[Folded],
    unit: ir.Unit | None = None,
    texts: tx.Texts | None = None,
    sources: Mapping[int, str] | None = None,
    copy: str = "jp",
) -> tuple[list[lay.Directive], list[tuple[int, str]]]:
    """The layout directives of a unit's folded commands, and the sites pending (see the module text); with the
    unit, its texts and its messages' source text, an `indent` for each message whose backlog line opens with one
    of INDENT_OPENERS in the text shown (the original's prefixed byte, counted by auto mode: ruling W3-R15 (6));
    `copy` the copy lowered (`bgi.copyset`), whose text area its cursor placements are in."""
    out: list[lay.Directive] = []
    pending: list[tuple[int, str]] = []
    flood = unit is not None and unit.file_hash == proc.TEXT_FLOOD_FILE
    if unit is not None and texts is not None and sources is not None:
        at = {it.src: k for k, it in enumerate(unit.body) if isinstance(it, ir.Op) and it.name == "MSG"}
        for src, first in line_firsts(unit, folded, sources).items():
            shown = texts.by_id.get(f"{unit.file_hash:016x}:{first:x}")
            if src in at and shown is not None and "".join(shown.paragraphs).startswith(INDENT_OPENERS):
                out.append(lay.Directive(at[src], src, "indent"))
    for f in folded:
        if f.token == 0x141:
            out.append(lay.Directive(f.at, f.src, "page_break"))
        elif f.token == 0x142:
            out.append(lay.Directive(f.at, f.src, "line_break"))
        elif flood and f.token in (0x147, 0x14C) and any(a is None for a in f.args):
            continue  # the text-flood's own font and cursor: its directive below carries both
        elif f.token in (0x146, 0x147, 0x14C) and any(a is None for a in f.args):
            pending.append((f.src, "text-flood"))
        elif f.token in (0x146, 0x147):
            a = [v if isinstance(v, int) else None for v in f.args]
            cur = place(copy, 0, a[0], a[1]) if f.token == 0x146 else place(copy, a[0], a[1], a[2])
            out.append(lay.Directive(f.at, f.src, "cursor", place=cur))
        elif f.token == 0x14C:
            size, weight = f.args[1], f.args[2] if len(f.args) > 2 else 0
            assert isinstance(size, int)
            out.append(lay.Directive(f.at, f.src, "font", size_class(size), bold=weight == 1))
    if flood:
        assert unit is not None
        out.append(text_flood(unit, texts, copy))
    return sorted(out, key=lambda d: d.at), pending


def _splitmix(seed: int) -> Iterator[int]:
    """splitmix64: a fixed, documented generator (the text-flood's placements; reproducible builds, ADR-0059)."""
    mask = (1 << 64) - 1
    state = seed & mask
    while True:
        state = (state + 0x9E3779B97F4A7C15) & mask
        z = state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & mask
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & mask
        yield z ^ (z >> 31)


def _flood_loop(unit: ir.Unit, src: int) -> tuple[int, str, ir.Val, ir.Val]:
    """(the message's body index, the loop head's label, the size counter, the loop's pass count) of the
    text-flood whose message is at source offset `src`, as the lowered unit shows them (see the module text): the count
    is what the loop's exit test compares with 0 and the loop decrements."""
    body = unit.body
    msg = [k for k, it in enumerate(body) if isinstance(it, ir.Op) and it.name == "MSG" and it.src == src]
    if len(msg) != 1:
        raise TextSourceError(f"unit {unit.file_hash:016x}: the text-flood's message {src:#x} is not one MSG")
    at = msg[0]
    back = {
        it["target"].name
        for it in body[at:]
        if isinstance(it, ir.Op) and it.name in ("JUMP", "JUMP_IF") and isinstance(it["target"], ir.LabelRef)
    }
    heads = [k for k, it in enumerate(body[:at]) if isinstance(it, ir.Label) and it.name in back]
    if not heads:
        raise TextSourceError(f"unit {unit.file_hash:016x}: no loop around the text-flood's message")
    head = heads[-1]
    first = ir.imm(proc.TEXT_FLOOD_SIZE_FIRST)
    sets = [it["dst"] for it in body[:head] if isinstance(it, ir.Op) and it.name == "SET" and it["src"] == first]
    counter = sets[-1] if sets else None
    stepped = counter is not None and any(
        isinstance(it, ir.Op)
        and it.name == "CALC"
        and it["op"] == g.Calc.ADD
        and it["a"] == counter
        and it["b"] == ir.imm(proc.TEXT_FLOOD_SIZE_STEP)
        for it in body[head:]
    )
    held = any(
        isinstance(it, ir.Op) and it.name == "SET" and it["src"] == ir.imm(proc.TEXT_FLOOD_COUNT) for it in body
    ) and any(
        isinstance(it, ir.Op) and it.name == "JUMP_IF" and ir.imm(proc.TEXT_FLOOD_COUNT + 1) in (it["a"], it["b"])
        for it in body
    )
    exits = [
        it["a"] if it["b"] == ir.imm(0) else it["b"]
        for it in body[head + 1 : at]
        if isinstance(it, ir.Op) and it.name == "JUMP_IF" and it["cmp"] == g.Cmp.EQ and ir.imm(0) in (it["a"], it["b"])
    ]
    count = exits[0] if exits else None
    counted = count is not None and any(
        isinstance(it, ir.Op) and it.name == "CALC" and it["op"] == g.Calc.SUB and it["a"] == count
        and it["b"] == ir.imm(1)
        for it in body[head:at]
    )  # fmt: skip
    if not isinstance(counter, ir.Val) or not isinstance(count, ir.Val) or not stepped or not held or not counted:
        raise TextSourceError(
            f"unit {unit.file_hash:016x}: the lowered text-flood does not show the profile's size counter and count"
        )
    label = body[head]
    assert isinstance(label, ir.Label)
    return at, label.name, counter, count


def text_flood(unit: ir.Unit, texts: tx.Texts | None, lowered: str = "jp") -> lay.Directive:
    """The text-flood's directive (see the module text); `lowered` the copy the unit was lowered from (`bgi.copyset`),
    whose message offset the profile gives."""
    src = proc.TEXT_FLOOD_MSG[lowered]
    at, head, counter, count = _flood_loop(unit, src)
    tid = f"{unit.file_hash:016x}:{src:x}"
    t = texts.by_id.get(tid) if texts is not None else None
    copy = "en" if t is not None and t.origin == "en" else "jp"
    key = ir.SiteKey(unit.file_hash, unit.revision, src, ir.SITE_KINDS["MSG"])
    rnd = _splitmix(fnv1a64(f"text-flood:{key.file:016x}:{key.revision}:{key.src:x}:{key.kind}".encode("ascii")))
    base, span = proc.TEXT_FLOOD_X[copy]
    font = proc.TEXT_AREAS[copy]["adv"].cell
    sizes: list[int] = []
    places: list[tx.Place] = []
    for k in range(proc.TEXT_FLOOD_COUNT):
        size = proc.TEXT_FLOOD_SIZE_FIRST + k * proc.TEXT_FLOOD_SIZE_STEP
        sizes.append((2 * size * params.CONVERTER_PSP_PARAMS_FONT_PX_BODY + font) // (2 * font))
        x = max(0, base - size + next(rnd) % span)  # the source's range check would refuse x < 0: held at the edge
        y = next(rnd) % proc.TEXT_FLOOD_Y
        pl = place(copy, 1, x, y)
        assert pl is not None
        places.append(pl)
    flood = lay.Flood(tuple(sizes), tuple(places), counter, proc.TEXT_FLOOD_SIZE_FIRST, head, count)
    return lay.Directive(at, src, "flood", flood=flood)
