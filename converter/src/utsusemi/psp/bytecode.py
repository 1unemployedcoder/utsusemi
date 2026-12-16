# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (the generated encoder and decoder, utsusemi.gen.ops), spec/formats.toml
# `[unit.*]`, `[text.page]`, `[text.glyph]`, script.md sections 2-3 (unit blocks, site keys), render.md sections 8.1
# and 9 (the variant and pair tables), ADR-0017, ADR-0085, ADR-0090.
"""Pass 11, bytecode: an IR unit as its unit block (docs/design/subsystems/converter.md section 4, `bytecode`;
script.md section 2; formats.toml `[unit.block]`).

The symbolic operands resolve through `Resolver` (the pack's ids): an asset by its identity to its id (class << 27 |
index; None to 0), a text reference to the page's index in the unit (None to 0xFFFFFFFF), a unit to its index, a curve
to its table's index, a label to the word offset from the next instruction to the label's instruction. Every op then
encodes through the generated encoder (`utsusemi.gen.ops.encode_unit`, which also checks that every label lands on an
instruction, INV-DATA-5), and the words are decoded back and compared op by op (INV-DATA-2's re-read).

The block (`[unit.block]`, each section aligned to `unit.block.section_align_bytes`): the code words; the site table
(`[unit.site]`, sorted by pc: every op whose kind has a site key, `ir.model.SITE_KINDS` - the resumable ops,
`SAVE_INFO`, `CALL`, whose site keys the return point after it, ruling LR-35, and `BACKLOG_ADD`, ruling LR-53 - with its
source offset, or every op with one in an oracle build); the seen rows (`[unit.seen]`, ruling W3-R31, ADR-0075: each
read of the seen flag of an original command or command-less statement, `Seen`, at the pc of the body item it is read
before, with its bit's rank in its file, rows of one pc in the order they run; where rows stand before a label at that
label's pc, a `JUMP` to the label separates them, so a jump there reads only the rows after the label, as the session
reads them, `ir.timeline`); the pages (`[text.page]`, in the layout's order, which is the text operands' page index) and
their glyphs (`[text.glyph]`, the glyph ids the atlas gives); the keys of every asset the unit references and of every
asset a save taken at one of its resumable sites can name (`[unit.asset_key]`, sorted by key: a save stores keys, never
ids; `saves`, `ir.saves`, ruling LR-35); the pair table (`[unit.pair]`, sorted by the two ids) and the variant table
(`[unit.variant]`, sorted by id and step). A page's name plate is a run (`[text.run]`, ruling LR-4) of glyphs after the
pages' own, one run per distinct plate of the unit, which the page's `speaker` indexes. A glyph's colour is the window
style's first (the layout gives none).

A unit's block is itself an asset of the script class, `unit:<unit name>:` (ADR-0090's grammar, `ir.model.unit_block`:
the middle's preload plan names it too, ruling LR-4), which a `PRELOAD` ahead of a `CALL` names.

A `CALL`'s mode (ADR-0018, `ir.calls`) is checked against the code: the VM's walk of its continuation from the word
after it (`continuation`: through `JUMP`s, over `PRELOAD … release` ops, to a `RET` or the code's end for a tail call,
an `END` for a terminal one) must give the mode the operand says, and the deferrals that walk collects (each seen row
of the words it passes and each release, which the VM defers to the level's return) are the block's `deferrals`."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import ops as g
from ..ir import model as ir
from ..ir.target import Face, Size

ALIGN = gf.UNIT_BLOCK_SECTION_ALIGN_BYTES
NO_TEXT = 0xFFFFFFFF
NO_SPEAKER = 0xFF
STYLES = {"adv": 0, "nvl": 1, "backlog": 2, "choice": 3}  # formats.toml [text.page] style
LANGS = {"en": 0, "jp": 1}  # formats.toml [text.page] lang
CLASSES: dict[str, Any] = {cls.SPEC.name: cls for cls in g.OPS.values()}


class BytecodeError(ConverterError):
    """An IR unit that does not become a block: an unresolved symbol, an op that does not encode or decode back to
    itself, two asset identities with one key, more name plates than a page's `speaker` can index."""


@dataclass(frozen=True)
class Resolver:
    """The pack's ids: an asset identity, a unit name, a curve identity and a glyph to the integers the words carry."""

    asset: Callable[[str], int]
    unit: Callable[[str], int]
    curve: Callable[[str], int]
    glyph: Callable[[Face, Size, int], int]


@dataclass(frozen=True, order=True)
class Glyph:
    """A glyph record of a page (the layout's: face, size, code point, pen position, flags)."""

    face: Face
    size: Size
    cp: int
    x: int
    y: int
    flags: int = 0


@dataclass(frozen=True)
class Page:
    """A laid-out page: its id (what the text operands name), style, language, glyphs and name plate."""

    id: str
    style: str
    lang: str
    glyphs: tuple[Glyph, ...]
    speaker: tuple[Glyph, ...] = ()


@dataclass(frozen=True)
class Seen:
    """A unit's seen flags (ruling W3-R31; text.md section 7): the source offsets of its file's original commands and
    command-less statements, sorted (a flag's bit is its rank), and each read of a flag: (source offset, index of the
    body item it is read before), in the order they run (the front end's)."""

    sites: tuple[int, ...] = ()
    reads: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Block:
    """A unit block: its bytes and its counts, the code words, the asset ids it references and each tail or terminal
    `CALL`'s deferrals by its source offset (module text)."""

    data: bytes
    code: tuple[int, ...]
    assets: tuple[int, ...]
    deferrals: tuple[tuple[int, int], ...] = ()


def _size(o: ir.Op) -> int:
    n = len(o.spec.fixed)
    if o.spec.list_name:
        items = o.args[-1]
        n += len(items) if isinstance(items, tuple) else 0
    return 1 + n


class _Encoder:
    def __init__(self, u: ir.Unit, pages: Mapping[str, int], r: Resolver) -> None:
        self.u, self.pages, self.r = u, pages, r
        self.labels: dict[str, int] = {}
        self.assets: dict[str, int] = {}

    def value(self, o: ir.Op, operand: g.Operand, v: ir.Value, end: int) -> int:
        where = f"unit {self.u.file_hash:016x}: {o.name}.{operand.name} at {o.src}"
        if v is None:
            return NO_TEXT if operand.type == "text" else 0
        if isinstance(v, ir.Val):
            return v.word
        if isinstance(v, ir.AssetRef):
            aid = self.r.asset(v.identity)
            self.assets[v.identity] = aid
            return aid
        if isinstance(v, ir.TextRef):
            if v.unit not in self.pages:
                raise BytecodeError(f"{where}: a page the layout did not make")
            return self.pages[v.unit]
        if isinstance(v, ir.LabelRef):
            return self.labels[v.name] - end
        if isinstance(v, ir.UnitRef):
            return self.r.unit(v.name)
        if isinstance(v, ir.CurveRef):
            return self.r.curve(v.identity)
        if isinstance(v, int):
            return v
        raise BytecodeError(f"{where}: an operand {v!r} the words cannot carry")

    def op(self, o: ir.Op, pc: int) -> g.Op:
        spec = o.spec
        end = pc + _size(o)
        kw: dict[str, object] = {}
        for operand, v in zip(spec.fixed, o.args, strict=False):
            kw[g._ident(operand.name)] = self.value(o, operand, v, end)
        if spec.list_name:
            items = o.args[-1]
            assert isinstance(items, tuple)
            kw[spec.list_name] = tuple(
                self.value(o, g.Operand(spec.list_name, "text", False, type="text"), t, end) for t in items
            )
        op: g.Op = CLASSES[o.name](**kw)
        return op


def _place(u: ir.Unit, read: frozenset[int]) -> tuple[list[tuple[int, ir.Op]], dict[str, int], list[int]]:
    """Each op of the body with its pc, each label's pc, and the pc of each body index (and of the body's end); a
    `JUMP` to a label separates the seen rows of `read` (body indices) standing before it at its pc (module text); a
    label at the body's end (running off the end returns, as the IR's replay and the runtime's VM both have it) lands
    on a `RET` placed there, since every label lands on an instruction (INV-DATA-5)."""
    pc = 0
    placed: list[tuple[int, ir.Op]] = []
    labels: dict[str, int] = {}
    pcs: list[int] = []
    rows = False  # seen rows at this pc since its last op
    for i, it in enumerate(u.body):
        pcs.append(pc)
        rows = rows or i in read
        if isinstance(it, ir.Label):
            if rows:
                placed.append((pc, ir.op("JUMP", None, target=ir.LabelRef(it.name))))
                pc += _size(placed[-1][1])
                rows = False
            labels[it.name] = pc
            continue
        for o in it.ops() if isinstance(it, ir.Batch) else (it,):
            placed.append((pc, o))
            pc += _size(o)
        rows = False
    pcs.append(pc)
    if pc in labels.values():  # a jump to the body's end: the code's end returns like RET, which the label lands on
        placed.append((pc, ir.op("RET", None)))
    return placed, labels, pcs


def code(
    u: ir.Unit, pages: Mapping[str, int], r: Resolver, read: frozenset[int] = frozenset()
) -> tuple[list[int], list[tuple[int, ir.Op]], dict[str, int], list[int]]:
    """The unit's words, each op with its pc, the asset identities it references with their ids, and the pc of each
    body index (`read`: the body indices seen flags are read before, `_place`)."""
    enc = _Encoder(u, pages, r)
    placed, enc.labels, pcs = _place(u, read)
    ops = [enc.op(o, at) for at, o in placed]
    try:
        words = g.encode_unit(ops)
    except g.OpsError as e:
        raise BytecodeError(f"unit {u.file_hash:016x}: {e}") from None
    at = 0
    for want in ops:  # the re-read: every instruction decodes back to the op encoded
        got, at = g.decode(words, at)
        if got != want:
            raise BytecodeError(
                f"unit {u.file_hash:016x}: {want.SPEC.name} at word {at} does not decode back to itself"
            )
    return words, placed, enc.assets, pcs


def _seen(u: ir.Unit, seen: Seen, pcs: Sequence[int]) -> list[tuple[int, int]]:
    """The seen rows (pc, rank) in the order they run, then sorted by pc keeping that order within a pc."""
    rank = {site: k for k, site in enumerate(seen.sites)}
    if list(seen.sites) != sorted(rank):
        raise BytecodeError(f"unit {u.file_hash:016x}: its file's seen sites are not sorted and distinct")
    rows = []
    for site, at in seen.reads:
        if site not in rank or not 0 <= at < len(pcs):
            raise BytecodeError(
                f"unit {u.file_hash:016x}: a seen read of {site:#x} before item {at}, not its file's or body's"
            )
        rows.append((pcs[at], rank[site]))
    return sorted(rows, key=lambda row: row[0])


def continuation(words: Sequence[int], rows: Mapping[int, int], pc: int) -> tuple[int, int]:
    """The VM's walk of the continuation from word `pc` (the word after a `CALL`; `rows`: the seen rows per pc): its
    mode (spec/bytecode.toml enums `call_mode`) and the deferrals it collects, each row of a word it passes and each
    release (none for a push)."""
    count, hops = 0, set()
    while True:
        count += rows.get(pc, 0)
        if pc >= len(words):
            return int(g.CallMode.TAIL), count
        op, nxt = g.decode(words, pc)
        if isinstance(op, g.JumpOp) and pc not in hops:
            hops.add(pc)
            pc = nxt + op.target
        elif isinstance(op, g.PreloadOp) and op.flags == int(g.PreloadFlags.RELEASE):
            count += 1
            pc = nxt
        elif isinstance(op, g.RetOp | g.EndOp):
            return int(g.CallMode.TAIL if isinstance(op, g.RetOp) else g.CallMode.TERMINAL), count
        else:
            return int(g.CallMode.PUSH), 0


def _deferrals(
    u: ir.Unit, words: Sequence[int], placed: Sequence[tuple[int, ir.Op]], rows: Sequence[tuple[int, int]]
) -> tuple[tuple[int, int], ...]:
    """Each tail or terminal `CALL`'s deferrals by its source offset, every `CALL`'s mode checked against its code."""
    per_pc: dict[int, int] = {}
    for pc, _ in rows:
        per_pc[pc] = per_pc.get(pc, 0) + 1
    out = []
    for pc, o in placed:
        if o.name != "CALL":
            continue
        mode, count = continuation(words, per_pc, pc + _size(o))
        if mode != o["mode"]:
            raise BytecodeError(
                f"unit {u.file_hash:016x}: the CALL at {o.src} says mode {o['mode']}, its continuation's is {mode} "
                "(ADR-0018, ir.calls.mark)"
            )
        if mode != int(g.CallMode.PUSH):
            out.append((o.src if o.src is not None else -1, count))
    return tuple(sorted(out))


def _section(parts: list[bytes]) -> bytes:
    data = b"".join(parts)
    return data + bytes(-len(data) % ALIGN)


def block(
    u: ir.Unit,
    pages: Sequence[Page],
    r: Resolver,
    *,
    seen: Seen = Seen(),
    oracle: bool = False,
    saves: Sequence[str] = (),
) -> Block:
    """The unit block of a laid-out unit with its seen flags and the assets its saves can name besides those it
    references (`saves`; see the module text)."""
    index = {p.id: i for i, p in enumerate(pages)}
    words, placed, assets, pcs = code(u, index, r, frozenset(at for _, at in seen.reads))
    seen_rows = _seen(u, seen, pcs)
    sites = sorted((pc, o.src) for pc, o in placed if o.src is not None and (oracle or o.name in ir.SITE_KINDS))
    page_recs: list[bytes] = []
    glyph_recs: list[bytes] = []
    runs = sorted({p.speaker for p in pages if p.speaker})
    if len(runs) > NO_SPEAKER:
        raise BytecodeError(f"unit {u.file_hash:016x}: {len(runs)} name plates, a page's speaker indexes {NO_SPEAKER}")

    def glyphs(gs: tuple[Glyph, ...]) -> list[bytes]:
        return [
            gf.TextGlyph(glyph=r.glyph(gl.face, gl.size, gl.cp), x=gl.x, y=gl.y, color=0, flags=gl.flags).pack()
            for gl in gs
        ]

    for p in pages:
        page_recs.append(
            gf.TextPage(
                first_glyph=len(glyph_recs),
                glyphs=len(p.glyphs),
                style=STYLES[p.style],
                speaker=runs.index(p.speaker) if p.speaker else NO_SPEAKER,
                lang=LANGS[p.lang],
            ).pack()
        )
        glyph_recs += glyphs(p.glyphs)
    run_recs: list[bytes] = []
    for run in runs:
        run_recs.append(gf.TextRun(first_glyph=len(glyph_recs), glyphs=len(run)).pack())
        glyph_recs += glyphs(run)
    for pair in u.pairs:
        for ref in (pair.old, pair.new):
            assets[ref.identity] = r.asset(ref.identity)
    for v in u.variants:
        for ref in (v.asset, v.variant):
            assets[ref.identity] = r.asset(ref.identity)
    keyed = dict(assets)
    for identity in saves:
        keyed.setdefault(identity, r.asset(identity))
    keys: dict[int, tuple[str, int]] = {}
    for identity, aid in keyed.items():
        k = ir.AssetRef(identity).key
        if k in keys and keys[k][0] != identity:
            raise BytecodeError(f"unit {u.file_hash:016x}: two asset identities share the key {k:016x}")
        keys[k] = (identity, aid)
    key_recs = [gf.UnitAssetKey(key=k, asset=aid).pack() for k, (_, aid) in sorted(keys.items())]
    pair_recs = [
        gf.UnitPair(from_=a, to=b, method=m, box_x0=box[0], box_y0=box[1], box_x1=box[2], box_y1=box[3]).pack()
        for a, b, m, box in sorted((r.asset(p.old.identity), r.asset(p.new.identity), p.method, p.box) for p in u.pairs)
    ]
    variant_recs = [
        gf.UnitVariant(asset=a, step=s, variant=v).pack()
        for a, s, v in sorted((r.asset(x.asset.identity), x.step, r.asset(x.variant.identity)) for x in u.variants)
    ]
    header = gf.UnitBlock(
        code_words=len(words),
        site_count=len(sites),
        pages=len(page_recs),
        glyphs=len(glyph_recs),
        asset_keys=len(key_recs),
        pairs=len(pair_recs),
        variants=len(variant_recs),
        runs=len(run_recs),
        seen=len(seen_rows),
    ).pack()
    data = b"".join(
        _section(s)
        for s in (
            [header],
            [w.to_bytes(4, "little") for w in words],
            [gf.UnitSite(pc=pc, src=src).pack() for pc, src in sites],
            [gf.UnitSeen(pc=pc, bit=bit).pack() for pc, bit in seen_rows],
            page_recs,
            glyph_recs,
            run_recs,
            key_recs,
            pair_recs,
            variant_recs,
        )
    )
    return Block(data, tuple(words), tuple(sorted(set(assets.values()))), _deferrals(u, words, placed, seen_rows))


def sections(data: bytes) -> dict[str, bytes]:
    """A unit block's sections by name (the reader's view, for the pack's re-read and the tests)."""
    hd = gf.UnitBlock.unpack(data)
    sizes = [
        ("header", gf.UnitBlock.FORMAT.size),
        ("code", 4 * hd.code_words),
        ("sites", gf.UnitSite.FORMAT.size * hd.site_count),
        ("seen", gf.UnitSeen.FORMAT.size * hd.seen),
        ("pages", gf.TextPage.FORMAT.size * hd.pages),
        ("glyphs", gf.TextGlyph.FORMAT.size * hd.glyphs),
        ("runs", gf.TextRun.FORMAT.size * hd.runs),
        ("asset_keys", gf.UnitAssetKey.FORMAT.size * hd.asset_keys),
        ("pairs", gf.UnitPair.FORMAT.size * hd.pairs),
        ("variants", gf.UnitVariant.FORMAT.size * hd.variants),
    ]
    out, at = {}, 0
    for name, n in sizes:
        out[name] = data[at : at + n]
        at += n + (-n % ALIGN)
    if at != len(data):
        raise BytecodeError(f"a unit block of {len(data)} bytes whose sections take {at}")
    return out
