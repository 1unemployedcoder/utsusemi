# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (a unit generated from spec/bytecode.toml, invented asset names and pages).
"""The bytecode back end (utsusemi.psp.bytecode): a synthetic unit that uses every op of the spec becomes a unit
block whose words decode back to the ops with every symbol resolved (asset ids, page indices, units, curves, labels
as offsets from the next instruction), the site table, the asset keys, the pair and variant tables sorted by id, the
pages and glyphs, the name plates as runs; and the refusals (an asset id outside the classes, a page the layout did
not make)."""

from __future__ import annotations

import pytest

from utsusemi.cli import synthpkg
from utsusemi.gen import formats as gf
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.psp import bytecode as bc

PAGE_IDS = synthpkg.PAGE_IDS
every_op_unit = synthpkg.every_op_unit  # one of every op of the spec (the synthetic package's unit)


def asset_class(identity: str) -> int:
    """A class of the operand group a synthetic identity names as its archive (obj for any other)."""
    group = identity.split(":")[1].split("/")[0]
    return min(g.ASSET_GROUPS[group]) if group in g.ASSET_GROUPS else gf.PACK_CLASSES_OBJ


def _resolver(ids: dict[str, int]) -> bc.Resolver:
    def asset(identity: str) -> int:
        return ids.setdefault(identity, asset_class(identity) << 27 | len(ids) + 1)

    return bc.Resolver(asset, lambda name: 7, lambda identity: 3, lambda face, size, cp: cp)


PAGES = (
    bc.Page("p0", "adv", "en", (bc.Glyph("latin", "body", 0x41, 1, 20), bc.Glyph("latin", "body", 0x42, 9, 20, 2))),
    bc.Page("p1", "nvl", "jp", (bc.Glyph("cjk", "body", 0x3042, 0, 18),)),
    *synthpkg.choice_pages(),
)


def test_every_op_encodes_and_decodes_back_with_its_symbols_resolved() -> None:
    u = every_op_unit()
    ids: dict[str, int] = {}
    blk = bc.block(u, PAGES, _resolver(ids))
    sec = bc.sections(blk.data)
    words = [int.from_bytes(sec["code"][i : i + 4], "little") for i in range(0, len(sec["code"]), 4)]
    assert tuple(words) == blk.code
    pc, decoded = 0, []
    while pc < len(words):
        op, nxt = g.decode(words, pc)
        decoded.append((pc, nxt, op))
        pc = nxt
    assert [type(op).SPEC.name for _, _, op in decoded] == [o.name for o in u.ops()]
    end_pc = decoded[-1][0]  # the label `end` is the last instruction
    for _, nxt, op in decoded:
        for o in op.SPEC.fixed:
            v = getattr(op, g._ident(o.name))
            if o.type == "label":
                assert nxt + v == end_pc
            elif o.type == "asset":
                assert v in ids.values()
            elif o.type == "text":
                assert v == 1
            elif o.type in ("unit", "curve"):
                assert v == (7 if o.type == "unit" else 3)
        if op.SPEC.list_name:
            # the CHOICE's options: its choice pages, by their places among the unit's pages
            assert getattr(op, op.SPEC.list_name) == tuple([p.id for p in PAGES].index(i) for i in synthpkg.CHOICE_IDS)
    assert set(blk.assets) == set(ids.values())


def test_the_site_table_holds_every_op_with_a_site_kind_by_pc() -> None:
    """The resumable ops, SAVE_INFO (the info keys), CALL (its return point, kind 7: saves at call depth > 0,
    ruling LR-35) and BACKLOG_ADD (its backlog line found again at a load, ruling LR-53) have sites; every other op none
    outside an oracle build."""
    u = every_op_unit()
    blk = bc.block(u, PAGES, _resolver({}))
    raw = bc.sections(blk.data)["sites"]
    sites = [gf.UnitSite.unpack(raw, i) for i in range(0, len(raw), gf.UnitSite.FORMAT.size)]
    want = [o for o in u.ops() if o.spec.resumable or o.name in ("SAVE_INFO", "CALL", "BACKLOG_ADD")]
    assert {"CALL", "SAVE_INFO", "MSG", "WAIT", "BACKLOG_ADD"} <= {o.name for o in want}
    assert [s.src for s in sites] == [o.src for o in want], "a CALL, SAVE_INFO or BACKLOG_ADD without its site"
    assert [s.pc for s in sites] == sorted(s.pc for s in sites)
    oracle = bc.block(u, PAGES, _resolver({}), oracle=True)
    assert gf.UnitBlock.unpack(oracle.data).site_count == len(list(u.ops()))


def test_asset_keys_pairs_and_variants_are_sorted_tables() -> None:
    a, b, c = (ir.AssetRef(f"src:a/{n}:0123456789abcdef") for n in ("x", "y", "z"))
    body = (ir.op("BG_SET", 1, asset=a), ir.op("BG_SET", 2, asset=b), ir.op("END", 3))
    u = ir.Unit(
        "t", "0123456789abcdef", body, pairs=(ir.Pair(a, b, 0), ir.Pair(b, c, 1, (0, 0, 2, 3))),
        variants=(ir.Variant(a, 0, c), ir.Variant(b, 0, c)),
    )  # fmt: skip
    ids = {c.identity: 5 << 27 | 1, b.identity: 5 << 27 | 2, a.identity: 5 << 27 | 3}  # against the identities' order
    blk = bc.block(u, (), bc.Resolver(ids.__getitem__, int, int, lambda *x: 0))
    sec = bc.sections(blk.data)
    keys = [gf.UnitAssetKey.unpack(sec["asset_keys"], i) for i in range(0, len(sec["asset_keys"]), 16)]
    assert [k.key for k in keys] == sorted(r.key for r in (a, b, c)) and {k.asset for k in keys} == set(ids.values())
    pairs = [gf.UnitPair.unpack(sec["pairs"], i) for i in range(0, len(sec["pairs"]), 20)]
    assert [(p.from_, p.to, p.method) for p in pairs] == [
        (ids[b.identity], ids[c.identity], 1),
        (ids[a.identity], ids[b.identity], 0),
    ]
    assert (pairs[0].box_x1, pairs[0].box_y1) == (2, 3)
    variants = [gf.UnitVariant.unpack(sec["variants"], i) for i in range(0, len(sec["variants"]), 12)]
    assert [v.asset for v in variants] == [ids[b.identity], ids[a.identity]]


def test_pages_and_glyphs() -> None:
    blk = bc.block(every_op_unit(), PAGES, _resolver({}))
    sec = bc.sections(blk.data)
    pages = [gf.TextPage.unpack(sec["pages"], i) for i in range(0, len(sec["pages"]), 16)]
    assert [(p.first_glyph, p.glyphs, p.style, p.lang, p.speaker) for p in pages] == [
        (0, 2, 0, 0, 0xFF),
        (2, 1, 1, 1, 0xFF),
        (3, 3, 3, 0, 0xFF),  # the choice pages (synthpkg.choice_pages)
        (6, 2, 3, 0, 0xFF),
    ]
    glyphs = [gf.TextGlyph.unpack(sec["glyphs"], i) for i in range(0, len(sec["glyphs"]), 8)]
    assert [(gl.glyph, gl.x, gl.y, gl.flags) for gl in glyphs] == [
        (0x41, 1, 20, 0),
        (0x42, 9, 20, 2),
        (0x3042, 0, 18, 0),
        *((ord(c), 9 * k, 20, 0) for k, c in enumerate("Yes")),
        *((ord(c), 9 * k, 20, 0) for k, c in enumerate("No")),
    ]
    for name, raw in sec.items():
        assert bc.ALIGN and (blk.data.index(raw) % bc.ALIGN == 0 if raw else True), name


def test_name_plates_are_runs_one_per_distinct_plate() -> None:
    a, b = (
        (bc.Glyph("latin", "body", 0x41, 0, 0),),
        (bc.Glyph("latin", "body", 0x42, 0, 0), bc.Glyph("cjk", "body", 1, 9, 0)),
    )
    pages = (
        bc.Page("p0", "adv", "en", PAGES[0].glyphs, speaker=b),
        bc.Page("p1", "adv", "en", (), speaker=a),
        bc.Page("p2", "adv", "en", PAGES[1].glyphs, speaker=b),
    )
    u = ir.Unit("t", "0123456789abcdef", (ir.op("PAGE", 1, page=ir.TextRef("p2"), select=ir.imm(0)), ir.op("END", 2)))
    sec = bc.sections(bc.block(u, pages, _resolver({})).data)
    recs = [gf.TextPage.unpack(sec["pages"], i) for i in range(0, len(sec["pages"]), 16)]
    runs = [gf.TextRun.unpack(sec["runs"], i) for i in range(0, len(sec["runs"]), 8)]
    glyphs = [gf.TextGlyph.unpack(sec["glyphs"], i).glyph for i in range(0, len(sec["glyphs"]), 8)]
    assert [p.speaker for p in recs] == [1, 0, 1]  # the plates in their glyphs' order: a before b
    assert [glyphs[r.first_glyph : r.first_glyph + r.glyphs] for r in runs] == [[0x41], [0x42, 1]]
    assert runs[0].first_glyph == sum(p.glyphs for p in recs)  # after the pages' own glyphs


def test_refusals() -> None:
    bad = bc.Resolver(lambda identity: 31 << 27, lambda name: 0, lambda identity: 0, lambda *x: 0)  # no class 31
    with pytest.raises(bc.BytecodeError, match="US_E_VM_BAD_OP"):
        bc.block(every_op_unit(), PAGES, bad)
    with pytest.raises(bc.BytecodeError, match="did not make"):
        bc.block(every_op_unit(), (PAGES[0],), _resolver({}))


# ---- seen rows (ruling W3-R31, ADR-0075) ----------------------------------------------------------------------------


def _seen_unit() -> ir.Unit:
    """A wait, a branch to label b, label a, a wait, label b, the end (the reads around them in `_READS`)."""
    one = ir.imm(1)
    return ir.Unit(
        "seen",
        synthpkg.REVISION,
        (
            ir.op("WAIT", 0x10, time=5, flags=0),
            ir.op("JUMP_IF", 0x20, a=one, cmp=min(g.ENUMS["cmp"]), b=one, target=ir.LabelRef("b")),
            ir.Label("a"),
            ir.op("WAIT", 0x30, time=5, flags=0),
            ir.Label("b"),
            ir.op("END", 0x40),
        ),
    )


# each op's flag before it; two commands the lowering folds, each read before a label (no op between it and the label)
_READS = ((0x10, 0), (0x20, 1), (0x28, 2), (0x30, 3), (0x38, 4), (0x40, 5))


def _decoded(blk: bc.Block) -> list[tuple[int, int, g.Op]]:
    pc, out = 0, []
    while pc < len(blk.code):
        op, nxt = g.decode(list(blk.code), pc)
        out.append((pc, nxt, op))
        pc = nxt
    return out


def _rows(blk: bc.Block) -> list[tuple[int, int]]:
    raw = bc.sections(blk.data)["seen"]
    rows = (gf.UnitSeen.unpack(raw, i) for i in range(0, len(raw), gf.UnitSeen.FORMAT.size))
    return [(r.pc, r.bit) for r in rows]


def test_seen_rows_are_read_before_their_items_and_rows_before_a_label_end_in_a_jump_to_it() -> None:
    # each read at the pc of the item it precedes with its rank in its file; a JUMP to a label separates the rows
    # before it, so a jump there reads only the rows after the label, as the timeline's session reads them
    u = _seen_unit()
    sites = tuple(sorted(s for s, _ in _READS))
    blk = bc.block(u, (), _resolver({}), seen=bc.Seen(sites, _READS))
    ops = _decoded(blk)
    assert [type(op).SPEC.name for _, _, op in ops] == ["WAIT", "JUMP_IF", "JUMP", "WAIT", "JUMP", "END"]
    pcs = [pc for pc, _, _ in ops]
    assert _rows(blk) == list(zip(pcs, range(6), strict=True))
    target = {pc: nxt + op.target for pc, nxt, op in ops if isinstance(op, g.JumpOp | g.JumpIfOp)}
    assert target == {pcs[1]: pcs[5], pcs[2]: pcs[3], pcs[4]: pcs[5]}  # the branch lands after the folded read
    assert gf.UnitBlock.unpack(blk.data).seen == 6


def test_without_rows_before_a_label_the_code_is_the_units_own() -> None:
    u = _seen_unit()
    reads = tuple(r for r in _READS if r[0] not in (0x28, 0x38))
    blk = bc.block(u, (), _resolver({}), seen=bc.Seen(tuple(s for s, _ in reads), reads))
    assert [type(op).SPEC.name for _, _, op in _decoded(blk)] == [o.name for o in u.ops()]
    assert [bit for _, bit in _rows(blk)] == [0, 1, 2, 3]
    assert _rows(blk)[-1][0] == _decoded(blk)[-1][0]  # the end's flag before the END


def test_seen_refusals() -> None:
    u = _seen_unit()
    with pytest.raises(bc.BytecodeError, match="not its file's"):
        bc.block(u, (), _resolver({}), seen=bc.Seen((0x10,), ((0x20, 1),)))
    with pytest.raises(bc.BytecodeError, match="not sorted"):
        bc.block(u, (), _resolver({}), seen=bc.Seen((0x20, 0x10), ((0x10, 0),)))


def test_a_label_at_the_bodys_end_lands_on_a_ret() -> None:
    """Running off a unit's end returns (the replay's paths, the VM's code end), and a jump may go there; every label
    lands on an instruction (INV-DATA-5), so a label at the body's end gets a RET to land on (seed: without it the
    generated encoder refuses the label)."""
    body = (ir.op("JUMP_IF", 1, a=ir.imm(1), cmp=0, b=ir.imm(1), target=ir.LabelRef("out")), ir.Label("out"))
    u = ir.Unit("tail", "0123456789abcdef", body)
    words = list(bc.block(u, (), _resolver({})).code)
    first, nxt = g.decode(words, 0)
    last, end = g.decode(words, nxt)
    assert type(last).SPEC.name == "RET" and end == len(words)
    assert isinstance(first, g.JumpIfOp) and first.target == 0  # the offset from the next instruction: the RET
    plain = ir.Unit("plain", "0123456789abcdef", (ir.op("END", 1),))
    assert [type(g.decode(list(bc.block(plain, (), _resolver({})).code), 0)[0]).SPEC.name] == ["END"]  # none added


def test_the_key_table_keys_the_assets_a_save_can_name() -> None:
    """A picture or a sound a returned callee started is keyed by the unit whose saves can name it (`saves`, ruling
    LR-35), besides every asset the unit references; nothing is keyed twice."""
    a, b, c = (ir.AssetRef(f"src:a/{n}:0123456789abcdef") for n in ("x", "y", "z"))
    body = (ir.op("BG_SET", 1, asset=a), ir.op("END", 3))
    u = ir.Unit("t", "0123456789abcdef", body)
    ids = {a.identity: 5 << 27 | 1, b.identity: 7 << 27 | 1, c.identity: 10 << 27 | 1}
    blk = bc.block(
        u, (), bc.Resolver(ids.__getitem__, int, int, lambda *x: 0), saves=(b.identity, c.identity, a.identity)
    )
    sec = bc.sections(blk.data)
    keys = {gf.UnitAssetKey.unpack(sec["asset_keys"], i).key for i in range(0, len(sec["asset_keys"]), 16)}
    assert keys == {a.key, b.key, c.key}, "a key the unit's saves can name is missing from its key table"
    assert gf.UnitBlock.unpack(blk.data).asset_keys == 3
    assert set(blk.assets) == {ids[a.identity]}  # the ids the unit's ops reference
